# openstudio-tools

Python **OpenStudio Measures** that add EnergyPlus modelling options and model checks which the OpenStudio Application does not offer, or offers only in part. They were developed at the University of Navarra (School of Architecture) for teaching and research in building energy simulation.

| Measure | Type | What it adds |
|---|---|---|
| [`ground_characteristics`](ground_characteristics/) | EnergyPlus Measure | Realistic ground heat transfer: monthly ground temperatures, the F/C-factor method or Kiva, configured from the measure without editing the IDF |
| [`ideal_loads_all_params`](ideal_loads_all_params/) | EnergyPlus Measure | Heat recovery (sensible/enthalpy), outdoor-air economizer and demand-controlled ventilation for ideal loads air systems |
| [`transmittance_info`](transmittance_info/) | Model Measure (*Apply Measure Now*) | U-values of the constructions and glazing applied in the model, calculated before simulating and shown in an HTML report |
| [`thermal_bridges_ems`](thermal_bridges_ems/) | EnergyPlus Measure | Linear thermal bridges (ψ-values): junction lengths measured on the model, heat flow added with an EMS program or with an equivalent surface |

**Tested with:** OpenStudio 3.11.0 (EnergyPlus 25.2.0).
**Language:** English (arguments, run messages and reports).

---

## Installation and use

1. Copy the measure folder (for example `ground_characteristics/`) into your *My Measures* directory. In the OpenStudio Application, you can check or change it under *Preferences → Change My Measures Directory*.
2. How you run it depends on the measure type:
   - **EnergyPlus Measures** (`ground_characteristics`, `ideal_loads_all_params`, `thermal_bridges_ems`): open the **Measures** tab, drag the measure into the **EnergyPlus Measures** section of the workflow, set the arguments and run the simulation.
   - **`transmittance_info`**: use *Components & Measures → Apply Measure Now*. It runs immediately on the open model, without a simulation.

The EnergyPlus Measures edit the IDF that OpenStudio generates at run time, not the `.osm` model. Their changes therefore do not appear in the OpenStudio Application. To see what each measure did, check the measure messages in the run log or the `in.idf` of the run.

---

## Ground_characteristics

### Why

Ground contact strongly affects the heating and cooling demand of low-rise buildings, but default settings often handle it poorly:

- If a surface has the boundary condition `Ground` and the model does not define `Site:GroundTemperature:BuildingSurface`, EnergyPlus uses **18 °C all year**. A new OpenStudio model does not write this object, so many models silently run with that constant value.
- The undisturbed ground temperatures in the weather file are not appropriate for `Site:GroundTemperature:BuildingSurface`, as noted in the EnergyPlus Input/Output Reference.
- The better methods are tedious and error-prone to set up by hand:
  - The **F/C-factor method** needs one construction per slab with its area and exposed perimeter, and one per below-grade wall with its height.
  - **Kiva** needs several linked objects plus the exposed perimeter of every slab.

  The OpenStudio SDK includes these objects, but the OpenStudio Application offers limited support for them, especially for Kiva.

This measure lets the user choose the ground model from a drop-down list and computes all geometry-dependent inputs automatically. Students and practitioners can then compare methods without editing the IDF.

### What it does

The **`method`** drop-down selects one of three methods:

- **Ground** (`Site:GroundTemperature:BuildingSurface`): every ground-contact surface uses 12 monthly temperatures entered in the measure.
- **F/C-factor** (`Site:GroundTemperature:FCfactorMethod`):
  - **Slabs:** each slab gets its own `Construction:FfactorGroundFloor`, with its area and exposed perimeter computed from the geometry.
  - **Below-grade walls:** each wall gets a `Construction:CfactorUndergroundWall`, with its height computed from the geometry. The C-factor is either given by the user or calculated from the wall's own layered construction as C = 1/Σ(e/λ).
  - **Ground temperatures:** either taken from the **weather file at 0.5 m depth**, which is what EnergyPlus does when the `FCfactorMethod` object is absent, or entered manually.
  - **Slabs with no exposed perimeter** become adiabatic, because the F-factor method assigns all slab losses to the perimeter.
- **Kiva** (`Foundation:Kiva` + `Foundation:Kiva:Settings` + `SurfaceProperty:ExposedFoundationPerimeter`): a two-dimensional finite-difference calculation of the ground. Settings available from the measure:
  - soil properties and the deep-ground boundary condition;
  - perimeter insulation in four positions (interior/exterior, horizontal/vertical), defined by thickness and width or depth;
  - the foundation wall (height above grade, depth below the slab, thickness).

  Below-grade walls in zones that have a Kiva slab, such as basements, are included in the Kiva domain.

Common to all methods:

- **Exposed perimeter, computed automatically.** An edge of a ground-contact floor counts as interior when it is collinear with, and overlaps, an edge of another ground-contact floor. All other edges count as exposed. Zone origins and rotations in the IDF are taken into account.
- **Checks and automatic fixes:**
  - `Material:NoMass` and `Material:AirGap` layers, which Kiva does not accept, are replaced by an equivalent massive layer with the same thermal resistance.
  - Constructions with an internal heat source, such as radiant floors, are not accepted by Kiva or the F/C-factor method; those surfaces are kept with the `Ground` boundary condition and a warning.
  - Surfaces without a construction stop the measure with an explicit error.
  - If the weather file lacks 0.5 m ground temperatures and the F/C-factor method is set to use them, the measure stops with a clear error instead of letting EnergyPlus fail.
  - Wall vertices are re-ordered so that EnergyPlus computes their height correctly. This removes spurious "underground wall height" warnings.
- **Teaching information in the run log:**
  - area, exposed perimeter and A/P of every slab;
  - the equivalent U-value of each F-factor slab (U = F·P/A);
  - the ground temperatures found in the weather file.
- **Optional `Site:GroundTemperature:Shallow` and `:Deep`.** These objects are used only by some ground heat exchanger models. They do **not** affect floors or walls.

### Arguments

| Argument | Default | Description |
|---|---|---|
| `method` | `FCfactor` | `Ground`, `FCfactor` or `Kiva`. Only the arguments of the selected method are used. |
| `ground_temperatures` | 18 ×12 | Monthly temperatures for `Ground` (°C). Also used for any surface that the F/C-factor or Kiva method cannot handle. |
| `fc_source` | `EPW` | Source of the F/C-factor ground temperatures: weather file at 0.5 m, or `Manual`. |
| `fc_temperatures` | 15 ×12 | Manual F/C-factor ground temperatures (°C). |
| `fc_f_factor` | 1.264 W/m·K | Slab F-factor. The default is an uninsulated slab (ASHRAE 90.1, F-0.73). From a slab U-value that already includes the ground effect: F = U·A/P. |
| `fc_c_factor` | 0 | Below-grade wall C-factor in W/m²·K, without air films or soil. 0 means it is calculated from each wall's construction. |
| `kiva_soil` | 1.73, 1842, 419 | Soil conductivity (W/m·K), density (kg/m³) and specific heat (J/kg·K). The defaults are those of EnergyPlus. |
| `kiva_deep_ground_boundary` | `Autoselect` | Deep-ground boundary: `Autoselect`, `ZeroFlux` or `GroundWater`. |
| `kiva_insulation_conductivity` | 0.034 W/m·K | Conductivity of the perimeter insulation. |
| `kiva_interior_horizontal_insulation` | 0, 0 | Interior horizontal insulation: thickness, width (m). A thickness of 0 means no insulation. |
| `kiva_interior_vertical_insulation` | 0, 0 | Interior vertical insulation: thickness, depth (m). |
| `kiva_exterior_horizontal_insulation` | 0, 0, 0 | Exterior horizontal insulation: thickness, width, depth (m). |
| `kiva_exterior_vertical_insulation` | 0, 0 | Exterior vertical insulation: thickness, depth (m). |
| `kiva_foundation_wall` | 0.2, 0, 0.3 | Foundation wall: height above grade, depth below the slab, thickness (m). |
| `write_shallow_deep` | false | Also write `Site:GroundTemperature:Shallow` and `:Deep`. |
| `shallow_temperatures`, `deep_temperatures` | 13 ×12, 16 ×12 | Monthly values for those objects. |

Monthly values are entered as 12 comma-separated numbers with a decimal point (`2.5,3,...`), or separated by semicolons when a decimal comma is used (`2,5;3;...`).

### Example

The test model has 320 m² over two storeys, uninsulated slabs, ideal loads and the Chicago TMY3 weather file. All results come from EnergyPlus 25.2.

| Ground model | Annual heating demand (vs. 18 °C) | Mean slab heat flux, Jan / Jul (W/m², + into the zone) |
|---|---|---|
| `Ground`, 18 °C constant | 39.3 MWh (reference) | +3.7 / −17.2 |
| F/C-factor, weather file at 0.5 m | 43.8 MWh (+11 %) | −8.2 / −2.2 |
| Kiva, no insulation | 44.0 MWh (+12 %) | −9.1 / −1.1 |
| Kiva, 8 cm exterior vertical (1 m) + 5 cm interior horizontal (1.2 m) | 42.1 MWh (+7 %) | — |

With a constant 18 °C, the slab even supplies heat to the zone in winter and acts as a large heat sink in summer. The F/C-factor and Kiva methods reverse both effects. The magnitude depends on climate, geometry and insulation, so these figures are only an illustration.

### Limitations

- Only `BuildingSurface:Detailed` surfaces are modified. The OpenStudio translator always writes this object type.
- A single `Foundation:Kiva` object is applied to all Kiva slabs, so every slab gets the same insulation and foundation wall.
- The F-factor does not depend on the slab construction. It must be chosen to represent the actual slab, for example from a national-code U-value through F = U·A/P.
- Below-grade walls are handled by Kiva only in zones that have a Kiva slab. Other below-grade walls keep the `Ground` boundary condition and the `ground_temperatures` values.
- The exposed-perimeter rule assumes that slab edges shared with other ground-contact floors are interior. A slab bordering a crawl space or another non-ground floor at the same level is counted as exposed along that edge.

### Related work

The [Thermal Bridging & Derating (TBD)](https://rd2.github.io/tbd/pages/kiva.html) measure can also generate Kiva objects as part of its thermal-bridging workflow. `Ground_characteristics` is focused on ground modelling only. It switches among the BuildingSurface, F/C-factor and Kiva approaches, so the methods can be compared directly.

---

## Ideal_Loads_All_Params

### Why

Ideal loads air systems are widely used in early design and in teaching, because they give heating and cooling demand without modelling a real HVAC system. However, when ideal loads are enabled with the **"Ideal Air Loads"** checkbox in the *Thermal Zones* tab (checked with OpenStudio 3.11.0):

- OpenStudio writes an `HVACTemplate:Zone:IdealLoadsAirSystem` with **no heat recovery and no economizer**, and these fields cannot be edited from the interface.
- The zone outdoor-air requirement (`DesignSpecification:OutdoorAir`) is **not connected to the ideal loads system**. OpenStudio translates it into separate `ZoneVentilation:DesignFlowRate` objects, so even if heat recovery were enabled, it would have no ventilation air to act on.

As a result, the effect of a heat recovery unit or free cooling on demand cannot be studied with the standard ideal-loads workflow.

### What it does

- Sets the **heat recovery type** (`None`, `Sensible`, `Enthalpy`) and the **sensible and latent effectiveness**.
- Sets the **outdoor air economizer** (`NoEconomizer`, `DifferentialDryBulb`, `DifferentialEnthalpy`). When an economizer is used, the cooling air flow is limited and autosized, as EnergyPlus requires, and zone sizing is enabled.
- **Routes the outdoor air through the ideal loads system.** It assigns the zone's `DesignSpecification:OutdoorAir` and removes the `ZoneVentilation:DesignFlowRate` objects that OpenStudio generated from it. Without this step, heat recovery and the economizer have no effect.
- Sets **demand-controlled ventilation**. `OccupancySchedule` reproduces OpenStudio's default behaviour.
- Can be restricted to zones whose name contains a given text.
- Adds the relevant output variables at the chosen frequency: heat recovered, outdoor-air heating and cooling, and economizer and heat-recovery active time.
- Works both with the checkbox workflow (`HVACTemplate:Zone:IdealLoadsAirSystem`) and with `ZoneHVAC:IdealLoadsAirSystem` objects added from the HVAC library.

### Arguments

| Argument | Default | Description |
|---|---|---|
| `heat_recovery_type` | `Sensible` | `None`, `Sensible` or `Enthalpy`. |
| `sensible_effectiveness` | 0.70 | Sensible heat recovery effectiveness (0–1). |
| `latent_effectiveness` | 0.65 | Latent effectiveness, used only with `Enthalpy` (0–1). |
| `economizer_type` | `NoEconomizer` | `NoEconomizer`, `DifferentialDryBulb` or `DifferentialEnthalpy`. |
| `route_outdoor_air` | true | Connect the zone outdoor air to the ideal loads system and remove the OpenStudio-generated `ZoneVentilation` objects. |
| `dcv_type` | `OccupancySchedule` | `OccupancySchedule` or `None` (constant design flow). |
| `zone_name_filter` | empty | Apply only to zones whose name contains this text. Empty means all zones. |
| `output_frequency` | `Hourly` | Frequency of the added output variables, or `None`. |

### Notes and limitations

- Ideal loads give **thermal demand**, not equipment energy. The heat recovery model uses a constant effectiveness, with no fan energy, part-load or defrost effects.
- With an economizer, the cooling capacity of the ideal loads system is limited to the autosized flow. Check the unmet hours, and increase the cooling sizing factor if needed.
- The `route_outdoor_air` step relies on the names OpenStudio 3.11 gives to the generated `ZoneVentilation:DesignFlowRate` objects (for example, `<zone> Ventilation per Person`). Future OpenStudio versions may change this.

---

## Transmittance_info

### Why

Other softwares shows the U-value of every construction before a simulation. The OpenStudio Application does not: its SDK can compute a surface U-factor, but the interface does not display it, and the U-value of layered glazing is only known after running EnergyPlus. This measure fills that gap for teaching and for quick checks of a model. It reports U-values with the surface resistances of the Spanish Building Code (CTE) and with the values EnergyPlus reports. Placed side by side, they explain why different tools give different numbers for the same construction.

### What it does

Run with **Apply Measure Now**. The measure does not modify the model.

- **Constructions included.** Only the constructions actually applied in the model: the construction assigned to each surface or sub-surface if it has one, otherwise the one it receives from its default construction set. The **Origin** column says which case applies. Constructions in the library that are not used are ignored.
- **Opaque constructions:**
  - **U according to UNE-EN ISO 6946** (CTE DA DB-HE/1): U = 1/(Rsi + Σ e/λ + Rse). The surface resistances depend on the boundary condition and on the direction of heat flow, which is derived from the surface tilt.
  - **U with ASHRAE air films**, as published in the EnergyPlus *Envelope Summary* report. In tests it matches EnergyPlus 25.2 for walls, roofs, slabs and interior partitions.
  - **Layer-by-layer composition:** thickness, conductivity and resistance of each material.
- **Glazing:**
  - **Simple Glazing System:** the U-factor, SHGC and visible transmittance entered in the object.
  - **Layered glazing: center-of-glass U as EnergyPlus computes it.** ISO 15099, NFRC winter conditions: 21 °C inside, −18 °C outside, 26 W/m²K outside convection. Air, argon, krypton, xenon, custom gases and gas mixtures are supported. Across 11 tested compositions (single, double and triple glazing, low-e coatings, gas fills and a 90/10 argon-air mixture), the result is within 1 % of the *Glass U-Factor* reported by EnergyPlus 25.2.
  - **Layered glazing: Ug according to UNE-EN 673**, the value declared by glass manufacturers and required by the CTE. It reproduces published manufacturer values to within about 0.01 W/m²K.
- **Summary table** by element type (façades, roofs, ground floors, partitions, doors, windows), with total area and area-weighted U.
- **Report:** an HTML file saved to the chosen folder (or to the system temporary folder) and opened in the default web browser. It includes CSV export in two formats (comma separator with decimal point, or semicolon separator with decimal comma for Excel in locales such as Spanish) and a print/PDF button. The main results are also listed in the measure messages.

### Arguments

| Argument | Default | Description |
|---|---|---|
| `open_browser` | true | Open the report in the web browser when the measure finishes. |
| `output_folder` | empty | Folder where the report is saved. Empty means the system temporary folder; the path is shown in the measure messages. |
| `include_interior` | true | Include interior partitions, interior doors and interior windows. |

### Limitations

- **Ground-contact elements:** the U-value includes Rsi but not the ground. The CTE Us of slabs and basement walls depends on geometry and insulation and is not computed.
- **F/C-factor constructions:** reported as their equivalent value.
- **Glazing U-values** are center-of-glass. Frames and thermal bridges are not included; the report flags windows that have a frame defined.
- **Not computed:** constructions with shading layers, thermochromic glazing, air boundaries and window data files. They are listed as "not computable".
- **Interior partitions:** each pair of matched surfaces is counted once. Horizontal partitions show two values, for upward and for downward heat flow.

---

## Thermal_bridges_EMS

### Why

EnergyPlus has no object for linear thermal bridges. In well-insulated buildings their share of the heat loss can be large (slab fronts, roof eaves, window reveals, corners), but adding them means editing the IDF by hand or using workarounds whose side effects are easy to miss. This measure adds the steady-state heat flow of the linear thermal bridges of every zone from two inputs:

- the **linear thermal transmittance ψ** of each type of junction (W/m·K), for example calculated with THERM according to ISO 10211, or taken from a catalogue;
- the **length** of each junction, which the measure **measures on the model**.

Two methods are offered, so that they can be compared:

- an **EMS program**;
- an **equivalent surface**, a fictitious exterior wall per zone.

### What it does

For every zone, the measure computes

H = Σ ψⱼ · Lⱼ  [W/K]  and  Q = H · (T_outdoor − T_zone)

**Junction lengths, measured on the geometry.** An edge of an exterior wall that coincides with an edge of another surface is a junction. Its type depends on that other surface:

| Junction (argument) | Detected where an exterior wall meets… |
|---|---|
| `psi_roof_wall` | an exterior roof (eaves, parapets, gables) |
| `psi_ground_floor_wall` | a floor in contact with the ground |
| `psi_exposed_floor_wall` | a floor over outdoor air |
| `psi_intermediate_floor_wall` | an interior or adiabatic floor/ceiling (slab front) |
| `psi_corner_convex` / `psi_corner_concave` | another exterior wall, at an outside / inside corner |
| `psi_internal_wall` | an interior or adiabatic wall |
| `psi_window_lintel`, `psi_window_sill`, `psi_window_jamb` | head, sill and sides of its windows and doors (doors have no sill) |
| `psi_skylight` | perimeter of windows in exterior roofs |

- **Shared junctions are split.** A junction shared by two zones or spaces (a slab front, a corner between zones, an interior wall meeting the façade) counts half for each.
- **Coordinates are handled automatically.** Zone origins and rotations, and clockwise or counter-clockwise vertices, are taken into account.

**Method `EMS` (default).**

- **Object:** one `OtherEquipment` per zone, with no fuel and fully convective. It adds heat to or removes heat from the zone air, and consumes no energy.
- **Control:** an EMS program sets its power at every time step from the outdoor air temperature at the height of the zone (*Zone Outdoor Air Drybulb Temperature*) and the zone air temperature of the previous time step.
- **Sizing:** the program also runs during the sizing calculations, so the thermal bridges are included in the design loads.

**Method `Surface` (equivalent surface).**

- **Object:** one fictitious exterior wall per zone, `Outdoors`, `NoSun` and `NoWind`.
- **Construction:** no-mass, with fixed convection coefficients of 3 W/m²K inside and 25 W/m²K outside, so that U = 1 W/m²K including the air films. Its area in m² therefore equals H in W/K.
- **Absorptances:** solar and thermal absorptance are close to zero, so the wall exchanges heat only through those two coefficients.
- **Placement:** 1 km away from the building, centred at the height of the zone centroid. EnergyPlus computes that centroid from the surfaces and uses its height for the outdoor temperature and the wind speed of the zone (infiltration, ventilation). A surface below the building would lower it. At that distance the wall does not shade the building.
- **Zone volume:** fixed before the wall is added, so the wall does not change it.

**Per-zone values (optional CSV file).** Each row of the file is `zone,junction,psi,length`. It can:

- **override one zone:** change the ψ or the length of a junction type in that zone;
- **remove the thermal bridges of a zone:** `Attic,*,0`;
- **add bridges that the geometry cannot show:** for example `Zone 2,pillar,0.9,6`. Point bridges (χ) can be entered with the number of points as the length.

A `;` separator with decimal comma is accepted. See [`docs/zone_values_example.csv`](thermal_bridges_ems/docs/zone_values_example.csv).

**Outputs:**

- **Run log:** H and the lengths of every zone.
- **`thermal_bridges.csv`:** a table of zone, junction, ψ, length and H, written to the run folder of the measure.
- **IDF comment:** the same table is written as a comment of each object created (`! Thermal bridges: junction=psi*length; ...`), so that a reporting measure can show the heat lost by each type of junction.
- **Output variables:** the heat flow of the thermal bridges, at the chosen frequency.

### Arguments

| Argument | Default | Description |
|---|---|---|
| `method` | `EMS` | `EMS` or `Surface` (equivalent surface). |
| `psi_<junction>` (11 arguments) | 0 W/m·K | ψ of each junction type (see the table above). 0 means not considered. |
| `zone_csv` | empty | Path of the optional per-zone CSV file. |
| `output_frequency` | `Hourly` | Reporting frequency of the thermal bridge heat flow, or `None`. |

### Example

**Test model:**

- **Building:** L-shaped, two storeys of 3 m, four zones.
- **HVAC and weather:** ideal loads, Denver TMY3 weather file, EnergyPlus 25.2.
- **ψ-values (W/m·K):**

| Junction | ψ |
|---|---|
| Slab front | 0.7 |
| Ground floor | 0.6 |
| Roof | 0.5 |
| Lintel | 0.4 |
| Skylight | 0.4 |
| Sill | 0.3 |
| Jamb | 0.2 |
| Outside corner | 0.1 |
| Interior wall | 0.05 |
| Inside corner | −0.1 |

The total conductance is H = 87.0 W/K.

| Case | Annual heating demand (kWh) | Heating design load (W) |
|---|---|---|
| No thermal bridges | 8,013 | 4,390 |
| `EMS` | 16,042 | 7,003 |
| `Surface` | 16,044 | 7,003 |

- **Lengths:** the measured lengths match a hand calculation exactly in the four zones. They still match with rotated zones and with clockwise vertices.
- **Agreement between the methods:** the heat flow of both methods agrees within 0.06 % with H·ΔT computed from the temperatures reported by EnergyPlus.
- **Design load:** it increases by exactly H·ΔT = 87.0 W/K × 30 K. The ψ-values were chosen high on purpose, so these figures only illustrate the method.

### Limitations

- **Steady state only.** The thermal mass of the bridge and the local surface temperatures (condensation risk) are not modelled.
- **ψ-values must match the geometry.** They must refer to the same dimension system as the model geometry (external, internal or overall internal dimensions, ISO 14683). A ψ for external dimensions applied to a model drawn at the inner face, or the opposite, gives wrong results.
- **Ground floors.** Do not combine the ground floor junction with F/C-factor or Kiva floors, which already include the heat loss of the slab edge. The measure warns about it.
- **Attics.** The junction of a wall with a ceiling below an attic zone is classified as an intermediate floor. Check it in the CSV.
- **Surface types.** Only `BuildingSurface:Detailed` and `FenestrationSurface:Detailed` are read. The OpenStudio translator always writes these.
- **How the results appear in reports:**
  - With `EMS`, standard EnergyPlus reports show the thermal bridges as internal gains (`OtherEquipment`).
  - With `Surface`, the fictitious walls are added to the exterior wall area of the envelope reports.
  - The `Surface` method cannot represent a zone with a negative total H. That zone is skipped with a warning.

### Related work

The [Thermal Bridging & Derating (TBD)](https://github.com/rd2/tbd) measure follows a different approach. It detects the major thermal bridges and derates the constructions, which spreads the bridge over the surface. `Thermal_bridges_EMS` keeps the bridges separate from the constructions, so their heat flow can be reported on its own.

---

## Tests

Each measure includes unit tests that run without a simulation. Every measure's code is in a module named `measure`, so run each test folder in its own `pytest` call:

```bash
pip install openstudio==3.11.0 pytest
for m in ground_characteristics ideal_loads_all_params transmittance_info thermal_bridges_ems; do pytest $m/tests; done
```

## Compatibility with other versions

The EnergyPlus Measures read and write EnergyPlus fields **by name**, through the IDD that OpenStudio loads, so they do not depend on field order. `transmittance_info` uses only the OpenStudio model API. They should keep working in later OpenStudio/EnergyPlus versions unless an object, field or output variable is renamed, or the OpenStudio translation changes. The unit tests are the quickest way to check a new version.

## Citation

If you use these measures in research or teaching, please cite them. Use **"Cite this repository"** on the GitHub page, or see [`CITATION.cff`](CITATION.cff).

## License

[Apache License 2.0](LICENSE).

## Author

Germán Ramos Ruiz, Universidad de Navarra, School of Architecture, Department of Building Construction, Services and Structures. ORCID: [0000-0002-6585-2197](https://orcid.org/0000-0002-6585-2197)

AI Development Assistant: Claude Opus 5.5 (Anthropic) — Assisted in the development, implementation, and refinement of this project’s codebase.
