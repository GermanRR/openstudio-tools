"""Thermal_bridges_EMS: linear thermal bridges (psi values) in an EnergyPlus model. EnergyPlus Measure (Python) for
OpenStudio 3.11 (EnergyPlus 25.2).

Copyright (c) 2026 Germán Ramos Ruiz. SPDX-License-Identifier: Apache-2.0

EnergyPlus has no object for linear thermal bridges. This measure adds, for every thermal zone, the steady-state
heat flow of its junctions,

    Q_zone = H_zone · (T_outdoor − T_zone),   H_zone = Σ psi_j · L_j   [W/K]

with one of two methods, selected from a drop-down list, so that both can be compared:

  * EMS: an OtherEquipment object per zone whose power is set every time step by an EMS program
    (OtherEquipment does not consume energy: it only adds or removes heat from the zone air).
  * Equivalent surface: one fictitious exterior wall per zone (Outdoors, NoSun, NoWind, fixed convection coefficients
    of 3 and 25 W/m²K, no-mass construction with U = 1 W/m²K including the films), whose area in m² equals H_zone in
    W/K. Solar and thermal absorptances are close to zero (no sun, no long-wave exchange with the sky or the room),
    and the surface is placed 1 km away from the building at the height of the zone centroid: EnergyPlus computes
    that centroid from the surfaces and uses its height for the outdoor temperature and wind speed of the zone
    (infiltration, ventilation), so a surface below the building would change them.

Lengths L_j are computed from the geometry of the IDF (BuildingSurface:Detailed and FenestrationSurface:Detailed):
an edge of an exterior wall that coincides with an edge of a roof, a floor, another wall... is a junction of that
type. Junctions shared by two zones or spaces (slab fronts, corners between zones, interior walls meeting the
facade) are split half and half between them. The psi values are entered per junction type; a CSV file can give different
values or lengths per zone and add other bridges (pillars...).

The psi values and lengths of each zone are written as a comment of the object created for the zone
("! Thermal bridges: junction=psi*length; ..."), so that a reporting measure (Info_Building_Energy_Demand) can show
the heat lost by each type of junction. The same table is written to thermal_bridges.csv in the run folder of the
measure.

Tested with OpenStudio 3.11.0 (EnergyPlus 25.2.0).
"""

import math
import os
from collections import OrderedDict, defaultdict

import openstudio

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

METHODS = [
    ("EMS", "EMS: heat flow psi·L·ΔT applied with OtherEquipment (recommended)"),
    ("Surface", "Equivalent surface: one fictitious exterior wall per zone"),
]

# key, display name, description (the order is the order of the arguments and of the report)
JUNCTIONS = [
    ("roof_wall", "Roof – wall", "Edges shared by an exterior wall and an exterior roof (eaves, parapets, gables)."),
    ("ground_floor_wall", "Ground floor – wall",
     "Edges shared by an exterior wall and a floor in contact with the ground. Do not use it with F-factor or Kiva "
     "floors: they already include the heat loss of the slab edge."),
    ("exposed_floor_wall", "Exposed floor – wall", "Edges shared by an exterior wall and a floor over outdoor air."),
    ("intermediate_floor_wall", "Intermediate floor – wall (slab front)",
     "Edges shared by an exterior wall and an interior or adiabatic floor/ceiling (half of the length on each side)."),
    ("corner_convex", "Wall – wall, outside corner", "Convex corners between two exterior walls."),
    ("corner_concave", "Wall – wall, inside corner", "Concave (re-entrant) corners between two exterior walls."),
    ("internal_wall", "Interior or party wall – facade",
     "Edges shared by an exterior wall and an interior or adiabatic wall (half of the length on each side)."),
    ("window_lintel", "Window or door head (lintel)", "Top edge of windows and doors in exterior walls."),
    ("window_sill", "Window sill", "Bottom edge of windows in exterior walls (not of doors)."),
    ("window_jamb", "Window or door jamb", "Side edges of windows and doors in exterior walls."),
    ("skylight", "Skylight perimeter", "Perimeter of windows in exterior roofs."),
]
KEYS = [k for k, _, _ in JUNCTIONS]
LABELS = {k: lab for k, lab, _ in JUNCTIONS}

OUTPUT_FREQUENCIES = ["None", "Timestep", "Hourly", "Daily", "Monthly", "RunPeriod"]

GROUND_BCS = {
    "GROUND", "GROUNDFCFACTORMETHOD", "FOUNDATION",
    "GROUNDSLABPREPROCESSORAVERAGE", "GROUNDSLABPREPROCESSORCORE", "GROUNDSLABPREPROCESSORPERIMETER",
    "GROUNDBASEMENTPREPROCESSORAVERAGEWALL", "GROUNDBASEMENTPREPROCESSORAVERAGEFLOOR",
    "GROUNDBASEMENTPREPROCESSORUPPERWALL", "GROUNDBASEMENTPREPROCESSORLOWERWALL",
}
INTERIOR_BCS = {"SURFACE", "ZONE", "ADIABATIC"}
DOOR_TYPES = {"DOOR", "GLASSDOOR"}
SIMPLE_GEOMETRY = ["Wall:Exterior", "Wall:Adiabatic", "Wall:Underground", "Wall:Interzone", "Roof", "Ceiling:Adiabatic",
                   "Ceiling:Interzone", "Floor:GroundContact", "Floor:Adiabatic", "Floor:Interzone", "Wall:Detailed",
                   "RoofCeiling:Detailed", "Floor:Detailed", "Window", "Door", "GlazedDoor", "Window:Interzone",
                   "Door:Interzone", "GlazedDoor:Interzone"]

TOL = 1e-3          # m, minimum length
LINE_TOL = 0.01     # m, maximum distance between collinear edges
CORNER_MIN_ANGLE = 20.0  # degrees between the normals of two walls below which their junction is not a corner

# Equivalent surface: U = 1 / (1/3 + R + 1/25) = 1 W/m²K, so its area in m² equals the conductance in W/K
H_IN, H_OUT = 3.0, 25.0
R_EQUIV = 1.0 - 1.0 / H_IN - 1.0 / H_OUT
THERMAL_ABSORPTANCE = 0.001  # almost no long-wave exchange: only the fixed convection coefficients act
SURFACE_HEIGHT = 1.0         # m
FAR_AWAY = 1000.0            # m, distance between the building and the equivalent surfaces

PREFIX = "TB"  # prefix of every object created by the measure


# ---------------------------------------------------------------------------
# Workspace helpers (fields by NAME, not by index)
# ---------------------------------------------------------------------------


def _iot(name):
    return openstudio.IddObjectType(name)


def _idx(obj, field):
    opt = obj.iddObject().getFieldIndex(field)
    if not opt.is_initialized():
        raise KeyError(f"{obj.iddObject().name()} has no field '{field}'")
    return opt.get()


def _get(obj, field):
    i = _idx(obj, field)
    if i >= obj.numFields():
        return ""
    v = obj.getString(i)
    return v.get().strip() if v.is_initialized() else ""


def _set(obj, field, value):
    return obj.setString(_idx(obj, field), str(value))


def _num(v):
    return f"{v:.10g}"


def _new(workspace, type_name, values, extensible=None):
    """Adds an object with {field: value} values (and extensible groups) and returns it."""
    obj = openstudio.IdfObject(_iot(type_name))
    for field, value in values.items():
        obj.setString(_idx(obj, field), str(value))
    for group in extensible or []:
        obj.pushExtensibleGroup(openstudio.StringVector([str(v) for v in group]))
    return workspace.addObject(obj).get()


def _float(text, default=0.0):
    try:
        return float(text) if text not in ("", None) else default
    except ValueError:
        return default


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def newell_normal(pts):
    """Not normalised Newell normal (its length is twice the area)."""
    nx = ny = nz = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1, z1 = pts[i]
        x2, y2, z2 = pts[(i + 1) % n]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    return (nx, ny, nz)


def polygon_area(pts):
    n = newell_normal(pts)
    return 0.5 * math.sqrt(_dot(n, n))


def unit_normal(pts, clockwise=False):
    n = newell_normal(pts)
    length = math.sqrt(_dot(n, n))
    if length < 1e-12:
        return (0.0, 0.0, 0.0)
    s = -1.0 if clockwise else 1.0
    return (s * n[0] / length, s * n[1] / length, s * n[2] / length)


def centroid(pts):
    k = len(pts)
    return (sum(p[0] for p in pts) / k, sum(p[1] for p in pts) / k, sum(p[2] for p in pts) / k)


def segments(pts):
    return [(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]


def shared_length(seg, others):
    """Length of the segment that coincides (collinear and overlapping) with any of the other segments."""
    (ax, ay, az), (bx, by, bz) = seg
    dx, dy, dz = bx - ax, by - ay, bz - az
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length < TOL:
        return 0.0
    ux, uy, uz = dx / length, dy / length, dz / length
    intervals = []
    for (p, q) in others:
        ok, ts = True, []
        for (px, py, pz) in (p, q):
            vx, vy, vz = px - ax, py - ay, pz - az
            t = vx * ux + vy * uy + vz * uz
            ex, ey, ez = vx - t * ux, vy - t * uy, vz - t * uz
            if math.sqrt(ex * ex + ey * ey + ez * ez) > LINE_TOL:
                ok = False
                break
            ts.append(t)
        if ok:
            lo, hi = max(0.0, min(ts)), min(length, max(ts))
            if hi - lo > TOL:
                intervals.append((lo, hi))
    intervals.sort()
    covered, cur_lo, cur_hi = 0.0, None, None
    for lo, hi in intervals:
        if cur_hi is None or lo > cur_hi:
            if cur_hi is not None:
                covered += cur_hi - cur_lo
            cur_lo, cur_hi = lo, hi
        else:
            cur_hi = max(cur_hi, hi)
    if cur_hi is not None:
        covered += cur_hi - cur_lo
    return min(covered, length)


def junction_length(a_segs, b_segs):
    """Total length of the edges of polygon A that coincide with edges of polygon B, and the midpoint of the longest
    shared piece (used to tell convex from concave corners)."""
    total, best, mid = 0.0, 0.0, None
    for seg in a_segs:
        s = shared_length(seg, b_segs)
        total += s
        if s > best:
            best, mid = s, tuple((seg[0][i] + seg[1][i]) / 2 for i in range(3))
    return total, mid


def zone_transforms(workspace):
    """Zone (upper case) -> (to_absolute, to_relative) functions, according to GlobalGeometryRules."""
    ggr = workspace.getObjectsByType(_iot("GlobalGeometryRules"))
    relative = not ggr or _get(ggr[0], "Coordinate System").upper() not in ("WORLD", "ABSOLUTE")
    out = {}
    for z in workspace.getObjectsByType(_iot("Zone")):
        if relative:
            ang = -math.radians(_float(_get(z, "Direction of Relative North")))
            ox, oy, oz = (_float(_get(z, f)) for f in ("X Origin", "Y Origin", "Z Origin"))
            c, s = math.cos(ang), math.sin(ang)

            def to_abs(p, c=c, s=s, ox=ox, oy=oy, oz=oz):
                return (p[0] * c - p[1] * s + ox, p[0] * s + p[1] * c + oy, p[2] + oz)

            def to_rel(p, c=c, s=s, ox=ox, oy=oy, oz=oz):
                x, y = p[0] - ox, p[1] - oy
                return (x * c + y * s, -x * s + y * c, p[2] - oz)

            out[z.nameString().upper()] = (to_abs, to_rel)
        else:
            out[z.nameString().upper()] = (lambda p: p, lambda p: p)
    return out


def _vertices(obj):
    pts = []
    for g in obj.extensibleGroups():
        try:
            pts.append(tuple(float(g.getString(i).get()) for i in range(3)))
        except (ValueError, RuntimeError):
            continue
    return pts


def read_geometry(workspace):
    """Surfaces and fenestration of the IDF in absolute coordinates."""
    ggr = workspace.getObjectsByType(_iot("GlobalGeometryRules"))
    clockwise = bool(ggr) and _get(ggr[0], "Vertex Entry Direction").upper() == "CLOCKWISE"
    tfs = zone_transforms(workspace)
    surfaces, by_name = [], {}
    for o in workspace.getObjectsByType(_iot("BuildingSurface:Detailed")):
        zone = _get(o, "Zone Name")
        to_abs = tfs.get(zone.upper(), (lambda p: p, None))[0]
        pts = [to_abs(p) for p in _vertices(o)]
        if len(pts) < 3:
            continue
        s = {
            "name": o.nameString(), "type": _get(o, "Surface Type").upper(), "bc": _get(o, "Outside Boundary Condition").upper(),
            "zone": zone.upper(), "space": _get(o, "Space Name"), "cons": _get(o, "Construction Name"),
            "pts": pts, "segs": segments(pts),
            "n": unit_normal(pts, clockwise), "c": centroid(pts), "area": polygon_area(pts),
        }
        surfaces.append(s)
        by_name[s["name"].upper()] = s
    fens = []
    for o in workspace.getObjectsByType(_iot("FenestrationSurface:Detailed")):
        base = by_name.get(_get(o, "Building Surface Name").upper())
        if base is None:
            continue
        to_abs = tfs.get(base["zone"], (lambda p: p, None))[0]
        pts = [to_abs(p) for p in _vertices(o)]
        if len(pts) < 3:
            continue
        fens.append({"name": o.nameString(), "type": _get(o, "Surface Type").upper(), "base": base, "pts": pts,
                     "mult": max(1.0, _float(_get(o, "Multiplier"), 1.0))})
    return surfaces, fens, clockwise


def junction_lengths(surfaces, fens):
    """{zone (upper): {junction key: length}} from the geometry."""
    lengths = defaultdict(lambda: defaultdict(float))
    # surfaces grouped by space (zone if the IDF has no spaces): a partition between two spaces of the same zone is
    # two matched surfaces, and each space must see only its own one, or the junction would be counted twice
    by_space = defaultdict(list)
    for s in surfaces:
        by_space[(s["zone"], s["space"].upper())].append(s)
    ext_walls = [s for s in surfaces if s["type"] == "WALL" and s["bc"] == "OUTDOORS"]

    # exterior wall with roofs, floors, ceilings and interior walls of its own space
    for w in ext_walls:
        for o in by_space[(w["zone"], w["space"].upper())]:
            if o is w:
                continue
            t, bc = o["type"], o["bc"]
            if t in ("ROOF", "CEILING"):
                key, f = ("roof_wall", 1.0) if bc == "OUTDOORS" else ("intermediate_floor_wall", 0.5) if bc in INTERIOR_BCS else (None, 0)
            elif t == "FLOOR":
                key, f = (("ground_floor_wall", 1.0) if bc in GROUND_BCS else ("exposed_floor_wall", 1.0) if bc == "OUTDOORS"
                          else ("intermediate_floor_wall", 0.5) if bc in INTERIOR_BCS else (None, 0))
            elif t == "WALL":
                key, f = ("internal_wall", 0.5) if bc in INTERIOR_BCS else (None, 0)
            else:
                key = None
            if key is None:
                continue
            length, _ = junction_length(w["segs"], o["segs"])
            if length > TOL:
                lengths[w["zone"]][key] += f * length

    # corners between two exterior walls (any zones): each pair once
    cos_min = math.cos(math.radians(CORNER_MIN_ANGLE))
    for i, a in enumerate(ext_walls):
        for b in ext_walls[i + 1:]:
            if _dot(a["n"], b["n"]) > cos_min:  # (almost) coplanar walls: not a corner
                continue
            length, mid = junction_length(a["segs"], b["segs"])
            if length <= TOL:
                continue
            convex = _dot(_sub(b["c"], mid), a["n"]) < 0
            key = "corner_convex" if convex else "corner_concave"
            if a["zone"] == b["zone"]:
                lengths[a["zone"]][key] += length
            else:
                lengths[a["zone"]][key] += length / 2
                lengths[b["zone"]][key] += length / 2

    # windows and doors
    for f in fens:
        base = f["base"]
        if base["bc"] != "OUTDOORS":
            continue
        zone, mult = base["zone"], f["mult"]
        if base["type"] in ("ROOF", "CEILING"):
            lengths[zone]["skylight"] += mult * sum(math.dist(a, b) for a, b in segments(f["pts"]))
            continue
        if base["type"] != "WALL":
            continue
        zc = centroid(f["pts"])[2]
        for a, b in segments(f["pts"]):
            length = math.dist(a, b)
            if length < TOL:
                continue
            if abs(b[2] - a[2]) / length > 0.5:
                lengths[zone]["window_jamb"] += mult * length
            elif (a[2] + b[2]) / 2 > zc:
                lengths[zone]["window_lintel"] += mult * length
            elif f["type"] not in DOOR_TYPES:
                lengths[zone]["window_sill"] += mult * length
    return lengths


def space_volume(surfaces):
    """Volume enclosed by the surfaces (divergence theorem), or None if they do not form a closed shell."""
    vol, flux, total = 0.0, [0.0, 0.0, 0.0], 0.0
    for s in surfaces:
        n, a = s["n"], s["area"]
        vol += a * _dot(s["c"], n) / 3.0
        for i in range(3):
            flux[i] += a * n[i]
        total += a
    if total <= 0 or vol <= 0 or math.sqrt(sum(v * v for v in flux)) > 1e-3 * total:
        return None
    return vol


def zone_centroid_z(surfaces):
    """Area-weighted height of the surface centroids: what EnergyPlus reports as the zone centroid."""
    area = sum(s["area"] for s in surfaces)
    return sum(s["area"] * s["c"][2] for s in surfaces) / area if area > 0 else 0.0


def inside_visible_absorptance(workspace, surfaces, default=0.7):
    """Area-weighted visible absorptance of the inner layer of the opaque surfaces of a zone."""
    total = weight = 0.0
    for s in surfaces:
        cons = workspace.getObjectByTypeAndName(_iot("Construction"), s.get("cons", ""))
        if not cons.is_initialized() or not cons.get().extensibleGroups():
            continue
        groups = cons.get().extensibleGroups()
        layer = groups[len(groups) - 1].getString(0)
        mat = _find(workspace, layer.get() if layer.is_initialized() else "", ["Material", "Material:NoMass"])
        if mat is None:
            continue
        va = _float(_get(mat, "Visible Absorptance"), 0.7)
        total += s["area"] * va
        weight += s["area"]
    return total / weight if weight > 0 else default


def _find(workspace, name, types):
    for t in types:
        o = workspace.getObjectByTypeAndName(_iot(t), name)
        if o.is_initialized():
            return o.get()
    return None


# ---------------------------------------------------------------------------
# Per-zone CSV
# ---------------------------------------------------------------------------


def parse_csv(text):
    """Rows (zone, junction, psi or None, length or None) of the per-zone CSV.

    Separator ',' with decimal point, or ';' with decimal point or comma. A first row whose third cell is not a
    number is taken as a header. Lines starting with '#' are comments."""
    rows, first = [], True
    for ln, line in enumerate(text.splitlines(), 1):
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        sep = ";" if ";" in line else ","
        cells = [c.strip().strip('"') for c in line.split(sep)]
        cells += [""] * (4 - len(cells))
        zone, junction, psi, length = cells[:4]

        def number(v):
            v = v.replace(",", ".") if sep == ";" else v
            return float(v) if v else None

        try:
            psi_v, len_v = number(psi), number(length)
        except ValueError:
            if first:  # header row
                first = False
                continue
            raise ValueError(f"line {ln}: '{line}' has a value that is not a number")
        first = False
        if not zone or not junction:
            raise ValueError(f"line {ln}: zone and junction are required")
        rows.append((zone, junction, psi_v, len_v))
    return rows


# ---------------------------------------------------------------------------
# Measure
# ---------------------------------------------------------------------------


class ThermalBridgesEMS(openstudio.measure.EnergyPlusMeasure):
    """Linear thermal bridges with EMS or with an equivalent surface."""

    def name(self):
        return "Thermal_bridges_EMS"

    def description(self):
        return ("Adds the heat loss of linear thermal bridges (junctions of roofs, floors, corners, windows...) to the "
                "energy model, from their linear thermal transmittance (psi, W/m·K), calculated for example with THERM. "
                "The lengths of the junctions are measured on the model, and the method can be chosen to compare "
                "them: an EMS program, or a fictitious surface per zone.")

    def modeler_description(self):
        return (
            "For every zone, H = sum(psi_j * L_j) [W/K] and Q = H * (T_outdoor - T_zone_air). EMS method: an "
            "OtherEquipment per zone (fuel None, 100 % convective) whose Power Level is set by an EMS program at "
            "BeginTimestepBeforePredictor from the sensors Zone Outdoor Air Drybulb Temperature (outdoor air at the height "
            "of the zone centroid, as EnergyPlus uses for exterior surfaces) and Zone Mean Air Temperature (previous "
            "time step). Surface method: one BuildingSurface:Detailed per zone, Outdoors, NoSun, "
            "NoWind, 1 km away from the building and centred at the height of the zone centroid (so that the outdoor "
            "temperature and wind speed of the zone do not change), with a Material:NoMass of R = 0.6267 m2K/W, solar "
            "absorptance 0, thermal absorptance 0.001, visible absorptance equal to the mean of the zone, and "
            "SurfaceProperty:ConvectionCoefficients of 3 (inside) and 25 (outside) W/m2K, so U = 1 W/m2K and its area "
            "equals H; the volume of the space that receives it is set explicitly. Its area is added to the exterior "
            "wall area of the envelope reports. Lengths are measured on BuildingSurface:Detailed / FenestrationSurface:Detailed edges: exterior "
            "wall edges that coincide with edges of roofs, floors, ceilings and walls; junctions shared by two zones "
            "count half for each. IMPORTANT: psi values must refer to the same dimension system as the geometry "
            "(external, internal or overall internal dimensions, ISO 14683); a psi for external dimensions on a model "
            "drawn at the inner face (or the opposite) gives wrong results. Do not use the ground floor junction with "
            "F-factor or Kiva floors, which already include the slab edge. Steady state only: the thermal mass of the "
            "bridge and the local surface temperatures are not modelled."
        )

    def arguments(self, workspace: openstudio.Workspace):
        args = openstudio.measure.OSArgumentVector()

        a = openstudio.measure.OSArgument.makeChoiceArgument(
            "method", openstudio.StringVector([k for k, _ in METHODS]), openstudio.StringVector([v for _, v in METHODS]), True)
        a.setDisplayName("Method")
        a.setDescription("How the thermal bridges are added to the model. Run the model twice to compare the two methods.")
        a.setDefaultValue("EMS")
        args.append(a)

        for key, label, desc in JUNCTIONS:
            a = openstudio.measure.OSArgument.makeDoubleArgument(f"psi_{key}", True)
            a.setDisplayName(f"Psi {label} (W/m·K)")
            a.setDescription(desc + " 0 = not considered.")
            a.setUnits("W/m-K")
            a.setDefaultValue(0.0)
            args.append(a)

        a = openstudio.measure.OSArgument.makeStringArgument("zone_csv", False)
        a.setDisplayName("Per-zone CSV file (optional)")
        a.setDescription(
            "Path of a CSV with rows zone,junction,psi,length. With a junction key from the list above (roof_wall, "
            "window_sill...), psi and/or length replace the values of that zone (leave a cell empty to keep it). "
            "Junction * sets every psi of the zone (e.g. Attic,*,0). Any other junction name (e.g. pillar) is an extra "
            "bridge and needs psi and length. ';' separator with decimal comma is accepted. The thermal bridges table "
            "of the Info_Building_Energy_Demand report lists the zones, junctions and lengths measured.")
        a.setDefaultValue("")
        args.append(a)

        a = openstudio.measure.OSArgument.makeChoiceArgument(
            "output_frequency", openstudio.StringVector(OUTPUT_FREQUENCIES), True)
        a.setDisplayName("Output variables of the thermal bridges")
        a.setDescription("Reporting frequency of the heat flow of the thermal bridges (None = not requested).")
        a.setDefaultValue("Hourly")
        args.append(a)

        return args

    # ------------------------------------------------------------------ run
    def run(self, workspace: openstudio.Workspace, runner: openstudio.measure.OSRunner,
            user_arguments: openstudio.measure.OSArgumentMap):
        super().run(workspace, runner, user_arguments)  # Do **NOT** remove this line
        if not runner.validateUserArguments(self.arguments(workspace), user_arguments):
            return False

        method = runner.getStringArgumentValue("method", user_arguments)
        psi = {k: runner.getDoubleArgumentValue(f"psi_{k}", user_arguments) for k in KEYS}
        csv_path = runner.getOptionalStringArgumentValue("zone_csv", user_arguments)
        csv_path = csv_path.get().strip().strip('"') if csv_path.is_initialized() else ""
        frequency = runner.getStringArgumentValue("output_frequency", user_arguments)

        zones = OrderedDict((z.nameString().upper(), z) for z in workspace.getObjectsByType(_iot("Zone")))
        if not zones:
            runner.registerAsNotApplicable("The model has no thermal zones.")
            return True
        for t in SIMPLE_GEOMETRY:
            if workspace.getObjectsByType(_iot(t)):
                runner.registerWarning(f"{t} objects are not read by this measure: their junctions are not measured "
                                       "(OpenStudio always writes BuildingSurface:Detailed and FenestrationSurface:Detailed).")
        runner.registerInitialCondition(f"The model has {len(zones)} thermal zones and no thermal bridges.")

        # ---- lengths from the geometry
        surfaces, fens, clockwise = read_geometry(workspace)
        lengths = junction_lengths(surfaces, fens)

        # ---- per-zone values
        zone_psi = {z: dict(psi) for z in zones}
        extras = defaultdict(list)
        if csv_path:
            path = csv_path
            if not os.path.isabs(path):
                found = runner.workflow().findFile(path)
                path = str(found.get()) if found.is_initialized() else path
            try:
                with open(path, encoding="utf-8-sig") as f:
                    rows = parse_csv(f.read())
            except OSError as e:
                runner.registerError(f"The per-zone CSV '{csv_path}' cannot be read: {e}")
                return False
            except ValueError as e:
                runner.registerError(f"Per-zone CSV '{csv_path}': {e}")
                return False
            for zone, junction, p, length in rows:
                z = zone.upper()
                if z not in zones:
                    runner.registerWarning(f"CSV: zone '{zone}' is not in the model; row ignored.")
                    continue
                j = junction.strip()
                if j in ("*", "all", "ALL"):
                    if p is None:
                        runner.registerWarning(f"CSV: '{zone},{junction}' without psi; row ignored.")
                        continue
                    for k in KEYS:
                        zone_psi[z][k] = p
                elif j.lower() in KEYS:
                    if p is not None:
                        zone_psi[z][j.lower()] = p
                    if length is not None:
                        lengths[z][j.lower()] = length
                else:
                    if p is None or length is None:
                        runner.registerWarning(f"CSV: the extra bridge '{zone},{junction}' needs psi and length; row ignored.")
                        continue
                    extras[z].append((j, p, length))
            runner.registerInfo(f"Per-zone CSV read: {len(rows)} rows ({csv_path}).")

        # ---- conductance per zone and report table
        table, conductance = [], OrderedDict()
        for z, zobj in zones.items():
            hz = 0.0
            for k in KEYS:
                length = lengths.get(z, {}).get(k, 0.0)
                if length <= 0 and zone_psi[z][k] == 0:
                    continue
                h = zone_psi[z][k] * length
                hz += h
                if length > 0:
                    table.append((zobj.nameString(), k, zone_psi[z][k], length, h))
            for name, p, length in extras.get(z, []):
                hz += p * length
                table.append((zobj.nameString(), name, p, length, p * length))
            if abs(hz) > 1e-9:
                conductance[z] = hz

        try:
            with open("thermal_bridges.csv", "w", encoding="utf-8") as f:
                f.write("zone,junction,psi_W_mK,length_m,H_W_K\n")
                for zone, k, p, length, h in table:
                    f.write(f"{zone},{k},{p:.4g},{length:.3f},{h:.4f}\n")
            runner.registerInfo(f"Lengths and conductances written to {os.path.abspath('thermal_bridges.csv')}")
        except OSError:
            pass

        for z, zobj in zones.items():
            rows = [r for r in table if r[0].upper() == z and r[3] > 0]
            if rows:
                detail = "; ".join(f"{LABELS.get(k, k)} {length:.2f} m × {p:g} = {h:.2f} W/K" for _, k, p, length, h in rows)
                runner.registerInfo(f"{zobj.nameString()}: H = {conductance.get(z, 0.0):.2f} W/K ({detail})")

        if any(s["bc"] in ("GROUNDFCFACTORMETHOD", "FOUNDATION") for s in surfaces if s["type"] == "FLOOR") and \
                any(zone_psi[z]["ground_floor_wall"] != 0 and lengths.get(z, {}).get("ground_floor_wall", 0) > 0 for z in zones):
            runner.registerWarning("Some ground floors use the F-factor method or Kiva, which already include the heat loss "
                                   "of the slab edge: the 'Ground floor – wall' psi counts it twice.")

        total = sum(conductance.values())
        runner.registerValue("thermal_bridges_conductance", total, "W/K")
        if not conductance:
            runner.registerAsNotApplicable("All the conductances are zero (enter psi values): nothing was added.")
            return True

        # ---- spaces of each zone (EnergyPlus splits zone loads between spaces; the bridge goes to one of them)
        zone_space = {}
        for sp in workspace.getObjectsByType(_iot("Space")):
            zone_space.setdefault(_get(sp, "Zone Name").upper(), sp)

        if method == "EMS":
            names = self._add_ems(workspace, zones, conductance, zone_space, frequency)
        else:
            names = self._add_surfaces(workspace, runner, zones, conductance, zone_space, surfaces, frequency)
            if names is None:
                return False
        # junctions of each zone as a comment of its object, for the reporting measures
        junctions = defaultdict(list)
        for zone, k, p, length, h in table:
            if h != 0:
                junctions[zone.upper()].append(f"{k.replace(';', ',').replace('=', '-')}={p:.6g}*{length:.4f}")
        obj_type = "OtherEquipment" if method == "EMS" else "BuildingSurface:Detailed"
        for n in names:
            obj = workspace.getObjectByTypeAndName(_iot(obj_type), n)
            zone = n[len(PREFIX) + 1:].upper()
            if obj.is_initialized() and junctions.get(zone):
                obj.get().setComment("Thermal bridges: " + "; ".join(junctions[zone]))
        runner.registerFinalCondition(
            f"Thermal bridges added with the {method} method to {len(names)} zones: total conductance {total:.2f} W/K.")
        return True

    # ------------------------------------------------------------------ EMS
    def _add_ems(self, workspace, zones, conductance, zone_space, frequency):
        sched = f"{PREFIX} Always On"
        _new(workspace, "ScheduleTypeLimits", {"Name": f"{PREFIX} Fraction", "Lower Limit Value": 0,
                                               "Upper Limit Value": 1, "Numeric Type": "Continuous"})
        _new(workspace, "Schedule:Constant", {"Name": sched, "Schedule Type Limits Name": f"{PREFIX} Fraction",
                                              "Hourly Value": 1})
        lines, names = [], []
        for i, (z, h) in enumerate(conductance.items(), 1):
            zname = zones[z].nameString()
            obj = f"{PREFIX} {zname}"
            host = zone_space[z].nameString() if z in zone_space else zname
            _new(workspace, "OtherEquipment", {
                "Name": obj, "Fuel Type": "None", "Zone or ZoneList or Space or SpaceList Name": host,
                "Schedule Name": sched, "Design Level Calculation Method": "EquipmentLevel", "Design Level": 0,
                "Fraction Latent": 0, "Fraction Radiant": 0, "Fraction Lost": 0, "End-Use Subcategory": "Thermal bridges"})
            _new(workspace, "EnergyManagementSystem:Sensor", {
                "Name": f"{PREFIX}_Tz_{i}", "Output:Variable or Output:Meter Index Key Name": zname,
                "Output:Variable or Output:Meter Name": "Zone Mean Air Temperature"})
            _new(workspace, "EnergyManagementSystem:Sensor", {
                "Name": f"{PREFIX}_To_{i}", "Output:Variable or Output:Meter Index Key Name": zname,
                "Output:Variable or Output:Meter Name": "Zone Outdoor Air Drybulb Temperature"})
            _new(workspace, "EnergyManagementSystem:Actuator", {
                "Name": f"{PREFIX}_Q_{i}", "Actuated Component Unique Name": obj,
                "Actuated Component Type": "OtherEquipment", "Actuated Component Control Type": "Power Level"})
            lines.append(f"SET {PREFIX}_Q_{i} = {_num(h)} * ({PREFIX}_To_{i} - {PREFIX}_Tz_{i})")
            names.append(obj)
        _new(workspace, "EnergyManagementSystem:Program", {"Name": f"{PREFIX}_Program"}, [[ln] for ln in lines])
        _new(workspace, "EnergyManagementSystem:ProgramCallingManager", {
            "Name": f"{PREFIX} Calling Manager", "EnergyPlus Model Calling Point": "BeginTimestepBeforePredictor"},
            [[f"{PREFIX}_Program"]])
        if frequency != "None":
            for n in names:
                _new(workspace, "Output:Variable", {"Key Value": n, "Variable Name": "Other Equipment Total Heating Energy",
                                                   "Reporting Frequency": frequency})
                _new(workspace, "Output:Variable", {"Key Value": n, "Variable Name": "Other Equipment Total Heating Rate",
                                                   "Reporting Frequency": frequency})
        return names

    # ------------------------------------------------------------------ equivalent surface
    def _add_surfaces(self, workspace, runner, zones, conductance, zone_space, surfaces, frequency):
        clockwise = False
        ggr = workspace.getObjectsByType(_iot("GlobalGeometryRules"))
        if ggr:
            clockwise = _get(ggr[0], "Vertex Entry Direction").upper() == "CLOCKWISE"
        tfs = zone_transforms(workspace)
        xmin = min((p[0] for s in surfaces for p in s["pts"]), default=0.0)
        ymin = min((p[1] for s in surfaces for p in s["pts"]), default=0.0)

        names, k = [], 0
        for z, h in conductance.items():
            zname = zones[z].nameString()
            if h <= 0:
                runner.registerWarning(f"{zname}: the total conductance is negative ({h:.2f} W/K) and cannot be modelled "
                                       "with a surface; the zone was skipped (use the EMS method).")
                continue
            zone_surfs = [s for s in surfaces if s["zone"] == z]
            space = zone_space.get(z)
            # 1) volume of the space (or zone) that receives the surface, fixed before adding it
            host = space if space is not None else zones[z]
            own = [s for s in zone_surfs if space is None or s["space"].upper() == space.nameString().upper()]
            if _get(host, "Volume").lower() in ("", "autocalculate"):
                v = space_volume(own)
                if v is None and space is not None and len([1 for sp in workspace.getObjectsByType(_iot("Space"))
                                                            if _get(sp, "Zone Name").upper() == z]) == 1:
                    v = space_volume(zone_surfs)
                if v is None:
                    runner.registerWarning(f"{zname}: the volume could not be computed (open geometry); EnergyPlus will "
                                           "estimate it and the fictitious surface may change it. Check the zone volume "
                                           "in the .eio file.")
                else:
                    _set(host, "Volume", _num(v))
            # 2) material: same visible absorptance as the zone (daylighting uses the mean reflectance of its surfaces)
            mat, cons = f"{PREFIX} Equivalent Layer {zname}", f"{PREFIX} Equivalent Construction {zname}"
            _new(workspace, "Material:NoMass", {
                "Name": mat, "Roughness": "Smooth", "Thermal Resistance": _num(R_EQUIV),
                "Thermal Absorptance": THERMAL_ABSORPTANCE, "Solar Absorptance": 0,
                "Visible Absorptance": _num(inside_visible_absorptance(workspace, zone_surfs))})
            _new(workspace, "Construction", {"Name": cons}, [[mat]])
            # 3) vertical wall, 1 m high and H metres long (U = 1 W/m2K), facing -y, 1 km away from the building and
            #    with its centre at the height of the zone centroid: EnergyPlus evaluates the outdoor air temperature
            #    and the wind speed of the zone (infiltration, ventilation) at that height, which an area-weighted
            #    centroid would otherwise move; so far away it casts no shadow on the building.
            zc = zone_centroid_z(zone_surfs)
            length = h / SURFACE_HEIGHT
            y = ymin - FAR_AWAY - 5.0 * k
            z0, z1 = zc - SURFACE_HEIGHT / 2, zc + SURFACE_HEIGHT / 2
            x0, x1 = xmin, xmin + length
            abs_pts = [(x0, y, z1), (x0, y, z0), (x1, y, z0), (x1, y, z1)]  # upper-left, counterclockwise from outside
            if clockwise:
                abs_pts = [abs_pts[0]] + abs_pts[:0:-1]
            to_rel = tfs.get(z, (None, lambda p: p))[1]
            pts = [to_rel(p) for p in abs_pts]
            sname = f"{PREFIX} {zname}"
            _new(workspace, "BuildingSurface:Detailed", {
                "Name": sname, "Surface Type": "Wall", "Construction Name": cons, "Zone Name": zname,
                "Space Name": space.nameString() if space is not None else "", "Outside Boundary Condition": "Outdoors",
                "Outside Boundary Condition Object": "", "Sun Exposure": "NoSun", "Wind Exposure": "NoWind",
                "View Factor to Ground": 0.5, "Number of Vertices": 4},
                [[_num(c) for c in p] for p in pts])
            _new(workspace, "SurfaceProperty:ConvectionCoefficients", {
                "Surface Name": sname,
                "Convection Coefficient 1 Location": "Inside", "Convection Coefficient 1 Type": "Value",
                "Convection Coefficient 1": H_IN,
                "Convection Coefficient 2 Location": "Outside", "Convection Coefficient 2 Type": "Value",
                "Convection Coefficient 2": H_OUT})
            names.append(sname)
            k += 1
        if frequency != "None":
            for n in names:
                _new(workspace, "Output:Variable", {"Key Value": n, "Variable Name": "Surface Inside Face Conduction Heat Transfer Energy",
                                                   "Reporting Frequency": frequency})
                _new(workspace, "Output:Variable", {"Key Value": n, "Variable Name": "Surface Inside Face Conduction Heat Transfer Rate",
                                                   "Reporting Frequency": frequency})
        if not names:
            runner.registerAsNotApplicable("No zone has a positive conductance: nothing was added.")
        return names


# register the measure to be used by the application
ThermalBridgesEMS().registerWithApplication()
