# HFSS-to-FEKO bridge — instructions for Codex

> **Purpose:** Develop, install, test, and document a reusable converter from an Ansys HFSS 3D model to a native Altair CADFEKO model. Transfer CAD geometry through Parasolid; transfer auxiliary metadata through JSON; reconstruct supported materials, variables, and parametric rigid-body motions using CADFEKO Lua. An HFSS/FEKO user will supervise, but may be new to Codex.
>
> **Working rule:** Act as the project's implementation agent. Prefer terminal/API automation over GUI clicking. Do not silently guess missing engineering information, claim untested functionality, or modify the original HFSS project.

## 0. For the human operator — start here

1. On the **Windows computer with HFSS** (and preferably FEKO) installed, create a working folder, for example `C:\work\hfss-feko-bridge`.
2. Save this file as **`AGENTS.md`** inside that folder. Put the HFSS project **outside this folder** or under `inputs/` as a read-only reference; keep an independent backup.
3. Open that folder with Codex (Codex CLI in PowerShell, or a supported Codex editor/app workflow). If using the CLI and it is already installed:

   ```powershell
   cd C:\work\hfss-feko-bridge
   codex
   ```

   If `codex` is not recognized, use the official installation instructions for your Codex client; do not copy unknown third-party install commands. Log in using the approved account. Codex recognizes `AGENTS.md` in its working-directory hierarchy.
4. Paste this **initial message** into Codex:

   > Read AGENTS.md carefully and follow it. Begin with Phase 0 (read-only environment and model discovery). Fill in the configuration table with facts you can verify locally, and list the few items the operator must supply. After discovery, implement the converter incrementally and validate it with a small test before touching the complete model. Never edit the original HFSS project. Ask approval before installations, changes outside this working folder, license-consuming solves, or other consequential operations.

5. Review the initial discovery report. Supply paths or model-specific decisions only when Codex cannot determine them. Approve only software installations and file operations you recognize. Keep HFSS/FEKO licenses available if live testing is desired.
6. **GUI automation is optional.** A Codex CLI session can operate PowerShell and scripts; it cannot be assumed to see or click the HFSS GUI. If the chosen Codex client supports desktop computer use, it may help inspect dialogs. Otherwise, Codex should give the operator precise manual GUI steps and use PyAEDT/FEKO Lua for actual automation.

### Fill these placeholders if known (leave `TBD` otherwise)

| Setting | Value |
|---|---|
| Windows edition / architecture | Windows 10 Pro 22H2, x64, build 19045.6466 |
| Ansys Electronics Desktop / HFSS version | AEDT 2023 R2 (`2023.2.0.1`) used for the synthetic test. AEDT 2021 R1 is also installed. |
| HFSS project path (`.aedt`) | `inputs\LuSEE_BGL_V16_terminal.aedt` |
| HFSS design name (if multiple designs) | `02_50-75MHz`, selected after the six-design comparison. [Design audit](reports/design-audit.md) |
| HFSS solution type (Driven Modal / Terminal / other) | Driven Terminal (`HFSS Terminal Network` in all six design headers) |
| Altair FEKO / CADFEKO version | CADFEKO 2026.1 build 8642 |
| Location of FEKO installation / `cadfeko.exe` | `C:\Program Files\Altair\2026.1\feko\bin\cadfeko.exe` |
| Python environment / whether PyAEDT is installed | Workspace `.venv` uses 64-bit Ansys CPython 3.10.9 with PyAEDT 0.8.11. |
| Geometry units (mm, m, etc.) | `meter` in the supplied project. Synthetic test fixture uses millimetres. |
| Important design variables and typical values | Examples from the first design include `CommLegRot=15deg`, `AntennaLength=3meter`, and `TurntableRadius=20cm`. |
| Independently moving components (object names/groups) | `TBD`. Persisted `CommLeg` history references `CommLegRot`. |
| Rotation axes, centers, order of operations, reference pose | `TBD` |
| Material types beyond PEC/simple isotropic dielectrics | PML media, model-specific materials, and finite-conductivity and layered-impedance boundary records. |
| Whether FEKO is on the same machine | Yes |
| Whether GUI automation is available in this Codex client | Host lists computer-use capability. Editor GUI control remains untested. |
| Permission for package installations (yes/no/ask each time) | `ASK EACH TIME` |

**If a required detail is unknown:** discover it read-only when practical, record it as `TBD` otherwise, and proceed with the subset that can be built and tested. Never invent file paths, object names, material constants, license details, or API methods.

## 1. Goal and expected deliverables

The output must be a **reusable tool**, not a one-off hand-converted file.

Target pipeline:

```text
Original HFSS .aedt (read-only)
       |
       | PyAEDT / Python
       v
  export/geometry/<component>.x_t    export/model.json
       |                                |
       +---------------+----------------+
                       | CADFEKO Lua
                       v
             output/<model>.cfx
                       + conversion/validation report
```

Create these (adjust names if justified, documenting changes):

```text
hfss-feko-bridge/
  AGENTS.md
  README.md                # simple instructions for a non-programmer
  requirements.txt         # pinned or bounded compatible packages
  pyproject.toml           # optional, if useful
  config.example.json      # operator-editable paths and preferences
  hfss_export.py           # extract variables/materials/objects and Parasolid
  feko_import.lua          # create a CADFEKO model from the export
  lua/                     # vendored small JSON parser if required, with license
  tests/                   # unit tests + optional live integration tests
  examples/                # tiny synthetic fixture + sample metadata
  logs/                    # scripts' logs (not checked into version control)
  export/                  # generated .x_t files + JSON (not checked in)
  output/                  # generated .cfx (not checked in)
  reports/
    environment.md
    migration.md
    validation.md
```

Implement as much as possible without assuming any specific geometry or commercial software is available. If licenses or applications are unavailable, supply useful dry-run tests and report what needs live verification.

## 2. Scope and deliberate exclusions

**Required for the first supported version:**

- HFSS 3D geometry in Parasolid `.x_t` where supported; **STEP AP242 fallback** if needed.
- Stable mapping of separately imported CAD components to their HFSS object names/IDs.
- Explicit CAD/model units; record units and verify the scale after import.
- HFSS design/project variables used by geometry, including expressions and evaluated reference values, when accessible.
- Basic materials: PEC, finite-conductivity isotropic metal where meaningful, and simple isotropic dielectrics (relative permittivity, loss tangent, relevant conductivity if supported). Preserve original values and units in metadata.
- Material-to-object mapping, with face/region assignments in FEKO as appropriate.
- **Rigid-body transformations** (rotation and translation), including explicit axes, pivot points, variable expressions, order, and reference state, when recoverable or manually specified.
- Deterministic output, explicit warnings for unsupported features, and a validation report.

**Do not promise automatic conversion** of: arbitrary HFSS feature/construction history; geometry dimensions dependent on parameters; booleans/topological changes; arbitrary coordinate system hierarchies; custom or anisotropic/dispersive materials; nontrivial impedance boundaries; lumped elements; ports/excitations; mesh/solution setup; or HFSS-specific radiation/open boundaries. Inventory these for future implementation rather than losing them silently.

A Parasolid file encodes **evaluated geometry**, not HFSS parametric history. FEKO does not automatically inherit HFSS variables or material definitions. Retaining editable FEKO rotations requires reconstructing them in Lua and validating the geometry at several parameter settings.

## 3. Safety, approvals, and operating constraints

1. **Never change, overwrite, or save over the original `.aedt` project.** Start by copying it into a dedicated scratch directory and open the copy. Never edit the original in place, even temporarily to set a neutral angle.
2. Never delete or overwrite unrelated files. Generated directories can be cleaned only with explicit operator consent; protect any existing `output/` results.
3. Request approval before installing/upgrading Python, PyAEDT, Node, Codex, FEKO, Ansys, system-wide packages, or changing environment variables/Windows registry. Prefer an isolated Python virtual environment **inside the working directory**.
4. Do not bypass licensing, disable antivirus or security policies, or obtain credentials. Ask before launching expensive HFSS/FEKO solver jobs; discovery and model import normally need no electromagnetic solve.
5. Do not upload proprietary `.aedt`, `.x_t`, or other project content to public websites or third-party services. Treat online help/API references separately from model data. Follow the operator's institutional data policies.
6. Never assume GUI control is available. If the CLI can't access dialogs, ask the human to perform a short, clearly described action instead of pretending to have clicked it.
7. Write file paths with Windows-safe handling (prefer `pathlib` in Python). Quote paths with spaces. Use separate input/scratch/output locations.
8. Record every fallback and uncertainty. Distinguish **tested locally**, **static/API review**, and **not tested**.
9. Keep messages to the inexperienced operator practical: say what you are doing, why, whether approval is needed, and how to inspect the result; avoid unnecessary jargon.

## 4. Implementation plan — execute in order

### Phase 0 — read-only discovery and plan

- Inspect OS, accessible HFSS/FEKO versions and executable paths, Python versions, available licenses only as far as non-intrusive checks permit.
- Locate the designated HFSS project and designs. If the project is not supplied, create a small synthetic example and continue developing against it; do **not** substitute this as validation of the real model.
- Read model metadata (if possible) **without modifying the original**: design names, model units, named objects and groups, object material assignments, variables, coordinate systems, history/transform steps, and unusual electromagnetic attributes.
- Assess whether each rotation can be reconstructed as a rigid transform of a fixed-shape component. Identify parameters that **change dimensions or topology**, which cannot be preserved simply by Parasolid export.
- Record findings in `reports/environment.md` and an implementation plan. Identify only truly blocking questions for the operator.
- Check version-specific API signatures against installed docs or official documentation before writing conversion code.

**Gate 0:** Make a short table of discovered facts, important unknowns, initial risks, and the next proposed test. Proceed with safe local coding even if some facts remain unknown.

### Phase 1 — minimal, version-verified proof of concept

- Make or copy (never destructively edit) a tiny HFSS design with: a conductor, a dielectric, and a separate object capable of rotating around an offset pivot.
- Confirm PyAEDT connects to the installed HFSS application and can enumerate objects, their materials, and variables.
- Confirm HFSS exports the intended selected geometry to Parasolid with no empty files; test STEP fallback if Parasolid is unavailable.
- Confirm CADFEKO can import that exact Parasolid file, create a variable, attach a parameterized transformation and save a `.cfx` project.
- Prefer FEKO's documented **`--run-script`** and **`--non-interactive`** options for automated Lua smoke tests if available in the installed version.
- Assert orientation, dimensions, and object count against a known reference case; photograph/screenshot only when useful and permitted.

**Gate 1:** Report exactly what succeeded in HFSS and FEKO and any API/version problems. Do not declare the converter working merely because scripts have no syntax errors.

### Phase 2 — Python/PyAEDT exporter

Implement `hfss_export.py` with CLI options such as `--config`, `--project`, `--design`, `--out`, `--dry-run`, and `--verbose` (adapt if justified). Required behavior:

- Open a **scratch copy** of the HFSS project. Where safe, connect to an existing session without accidentally operating on the original project.
- Export named objects or logically movable groups **individually** to Parasolid where practical. Respect booleans/united solids; warn if an HFSS object cannot be isolated as separate CAD geometry.
- Generate stable, collision-safe filenames and a manifest mapping original names to filenames and imported object grouping. Do not depend on FEKO preserving CAD labels.
- Record original model units, export units, object type, material assignment, reference bounding box/position, and optional source hashes or file sizes.
- Enumerate variables with original text expressions, evaluated values, and units; preserve a dependency graph where feasible. Detect unsupported expressions/functions rather than silently evaluating incorrectly.
- Record applicable material models, parameters, and units as received. Mark unknown material classes as **unsupported** (do not quietly map all unknown conductors to PEC).
- Inspect PyAEDT object history when available, but **do not claim a history node represents a usable FEKO transform without checking**. Complex coordinate-system or nested-transform semantics need explicit handling.
- For moving objects, export at a defined **reference pose** from the scratch copy. Record reference variable values and the exact transformation needed to reach the original/target pose. Never double-apply a rotation already baked into the CAD export.
- If the model contains dimension-changing parameters, export at fixed reference values and flag them as nonparametric in FEKO unless separately reconstructed.
- Produce `export/model.json`, `export/geometry/*`, logs, and warnings. Include a schema version.

### Phase 3 — CADFEKO Lua importer

Implement `feko_import.lua` that reads `model.json` and creates a new `.cfx`:

- Parse JSON using a documented, bundled dependency (or also produce a Lua data file). Do not rely on an arbitrary global Lua installation.
- Create a new CADFEKO project, establish units, import each geometry file, and associate the resulting FEKO object(s) with the manifest entry; verify actual importer return values/tree behavior in the installed FEKO version.
- Recreate supported variables and dependency expressions, preserving unit semantics. If an expression has no FEKO equivalent, report it and use an explicit value only if authorized.
- Recreate supported material definitions and assign them to the correct FEKO regions/faces, **not indiscriminately to CAD objects**. Check FEKO electromagnetic semantics (PEC and dielectric volumes may require different representations).
- Recreate supported rotations/translations in the correct order, with pivot, axis orientation and angle units. Account for the reference pose, e.g. using an appropriate *difference relative to the exported pose*, not blindly applying the absolute HFSS angle again.
- Use stable labels/groups and save to a configured output path. Never overwrite an existing model without a deliberate, documented option.
- Emit a concise import report: imported/missing geometry, material assignments, variable expressions, transformations, and items needing manual intervention.

**Important:** Do not fabricate Lua API names or rely on examples from incompatible FEKO versions. Check installed Feko scripting reference (or current official API docs); make a tiny working script for each API family before combining them.

### Phase 4 — integration and validation

Create a validator and `reports/validation.md` with the following checks, as supported by each API:

1. **Static consistency:** every manifest file exists; every object has a material or explicit reason not to; all referenced parameters are declared; no unsupported operation is silently dropped.
2. **Geometry:** compare independent object/component counts, bounding boxes, coordinates, distances, orientations, and overall dimensions in matching units; assess import/healing changes.
3. **Materials:** compare intended permittivity, loss tangent, conductivity, PEC/finite conductor interpretation, and affected regions/faces; flag any manual substitutions.
4. **Parametric behavior:** compare at least three configurations: the export/reference pose, a nonzero rotation, and a second independent setting. Detect sign errors, wrong pivots, order errors, and double rotations. Explicitly state which configurations were *actually evaluated* in both packages.
5. **Round-trip usability:** edit the relevant variable in CADFEKO and verify the geometry changes without reimporting, for genuinely supported rigid-motion parameters.
6. **Basic model sanity:** inspect collisions/gaps/non-manifold geometry; report CAD-healing changes. Check whether FEKO accepts a mesh only if useful and licensed, but do not perform a full EM solve without approval.
7. **Reproducibility:** rerun the process into a separate output directory and verify identical manifests and consistent geometry.

Never claim EM-equivalence between HFSS and FEKO from CAD matching alone. Full electromagnetic comparisons require comparable excitations, materials, frequency, meshing, solver physics and boundary conditions, which are outside the first version's scope.

### Phase 5 — operator-friendly packaging

- Write `README.md` for a person familiar with HFSS/FEKO but unfamiliar with Codex or Python.
- Give exact commands to run the exporter and importer in **PowerShell**; include the command-line syntax for the *installed* FEKO version.
- Supply `config.example.json`, a sample `model.json`, and an example for manually annotating a rotation if HFSS history extraction is inadequate.
- Add `--dry-run` and meaningful exit codes where feasible. Ensure error messages tell the human how to proceed.
- Add automated tests for JSON format, path mapping, variable dependency validation and missing/unsupported features that do not need commercial licenses.
- Provide a final status summary with three lists: **working and tested**, **implemented but untested**, **requires manual work**.

## 5. JSON data contract (illustrative, revise as needed)

The exporter/importer should agree on a versioned schema. The following is an **example**, not evidence that these exact material and transform APIs have been tested:

```json
{
  "schema_version": "1.0",
  "source": {
    "application": "HFSS",
    "project": "example.aedt",
    "design": "HFSSDesign1",
    "model_units": "mm"
  },
  "reference_state": {
    "theta": {"expression": "0deg", "evaluated": 0, "unit": "deg"}
  },
  "variables": {
    "theta": {"expression": "20deg", "unit": "deg", "scope": "design"}
  },
  "materials": {
    "substrate": {"kind": "isotropic_dielectric", "epsilon_r": 4.2, "loss_tangent": 0.002},
    "perfect_conductor": {"kind": "pec"}
  },
  "objects": [
    {
      "source_name": "rotating_arm",
      "geometry_file": "geometry/rotating_arm.x_t",
      "material": "perfect_conductor",
      "geometry_representation": "solid",
      "transforms": [
        {
          "kind": "rotate",
          "axis_point_1": [0, 0, 0],
          "axis_point_2": [0, 0, 1],
          "axis_units": "mm",
          "angle_variable": "theta",
          "reference_angle": "0deg",
          "order": 1,
          "confidence": "operator_verified"
        }
      ]
    }
  ],
  "warnings": []
}
```

The exporter should record whether the rotation is **verified**, **inferred**, **manually annotated**, or **unknown**. Treat an unknown transform as a warning requiring operator action, rather than a silently trusted value.

## 6. Version-specific technical pointers (verify locally)

- Codex automatically reads `AGENTS.md` from applicable directory levels; no special `@` command is needed. Official guide: https://developers.openai.com/cookbook/examples/codex/iterating-development-workflows-with-codex
- PyAEDT HFSS 3D export API (`Hfss.export_3d_model`; supports selecting objects; format behavior varies by version): https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.hfss.Hfss.export_3d_model.html
- PyAEDT object history API (`Object3d.history()`, not a guarantee of recoverable CAD parametric semantics): https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.modeler.cad.object_3d.Object3d.history.html
- CADFEKO importer example (`project.Importer.Geometry:ImportFile(...)` in current API): https://help.altair.com/feko/topics/feko/user_guide/appendix/api_cadfeko_auto_generated/object/importer.htm
- FEKO CAD geometry formats and supported Parasolid versions: https://help.altair.com/feko/topics/feko/user_guide/cadfeko/import_geometry_formats_versions_feko_r-cadfeko.htm
- CADFEKO command-line Lua automation (`--run-script`, `--non-interactive`): https://2025.help.altair.com/2025/feko/topics/feko/user_guide/cadfeko/command_line_options_feko_r-cadfeko.htm

Prefer the installed version's bundled API documentation for discrepancies. A past example must **not** substitute for running a smoke test.

## 7. Definition of done

The first release is complete only when:

- [ ] A non-programmer can follow `README.md` to run the converter on Windows.
- [ ] The original HFSS project remains untouched and an export from a scratch copy is reproducible.
- [ ] At least one successful live geometry transfer from HFSS to CADFEKO is demonstrated (or explicitly marked untested for lack of access/license).
- [ ] At least one supported conductor and dielectric are mapped correctly, with audited assignments.
- [ ] At least one parametric rotation works in FEKO and matches HFSS at reference and non-reference values (or is explicitly untested).
- [ ] Unsupported geometry/history/material/solver features produce explicit warnings.
- [ ] Reports show exactly what was verified and what remains manual.
- [ ] Dependencies, exact commands, versions and known limitations are documented.

**Final instruction to Codex:** Keep proceeding through safe, testable work instead of asking the operator for every implementation choice. Ask only for essential model-specific facts, approvals, or irreversible actions. Surface roadblocks plainly, leave useful files even if live HFSS/FEKO integration cannot be completed, and never describe a speculative API call as tested.
