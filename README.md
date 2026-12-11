# HFSS-to-FEKO bridge

The bridge exports one HFSS 3D design from a scratch copy and creates a native CADFEKO project. It transfers selected CAD objects, supported material assignments, compatible variables, and verified rigid motions. [Environment and project discovery](reports/environment.md) · [Validation results](reports/validation.md)

## Run the small example first

Open PowerShell in this folder. You can paste these commands as written on the discovered Windows machine. Both editors need normal CAD licenses. The commands run no electromagnetic solve.

~~~powershell
Set-Location 'K:\SaliwanchikSims\hfss-feko_bridge'
$bridgePython = '.\.venv\Scripts\python.exe'
& $bridgePython -B -m unittest discover -s tests -v
~~~

The original test fixture was generated in `scratch\bridge-fixture-clean.aedt`. If that file is absent, create it once with the following commands. The generator protects any existing file.

~~~powershell
New-Item -ItemType Directory -Path scratch -Force | Out-Null
& $bridgePython -B .\examples\make_hfss_fixture.py .\scratch\bridge-fixture-clean.aedt
~~~

Use new directory names on every run. The first command is a read-only check. The second starts HFSS with the scratch copy. The third starts CADFEKO and saves the converted model. The fourth independently checks the files and the import report.

~~~powershell
& $bridgePython -B .\hfss_export.py --config .\examples\fixture.config.json --out .\export\example-01 --dry-run
& $bridgePython -B .\hfss_export.py --config .\examples\fixture.config.json --out .\export\example-01
& $bridgePython -B .\feko_import.py .\export\example-01\model.json --out .\output\example-01
& $bridgePython -B .\validate_bridge.py .\export\example-01\model.json --feko-report .\output\example-01\import-report.json
~~~

Open `output\example-01\converted.cfx` in CADFEKO. The import report lists the original and CADFEKO variable names. To try the offset pivot, edit the variable mapped from `arm_angle` from 15 to 90. The arm should move while the other two parts stay fixed. Rotation variables use degrees. Length variables use metres, so a travel of 2 mm is entered as `0.002`.

The tested fixture manifest is available as a metadata example. Use the export commands above to produce a new bundle with its geometry files. [Sample model.json](examples/model.json)

### Set up a new workspace

The tested PyAEDT version is pinned in `requirements.txt`. For a fresh checkout on this computer, run these commands once with installation approval. The first command sets a PowerShell variable for this window. Adjust the path for a different supported Python 3.10 installation.

~~~powershell
$bridgeBasePython = 'C:\Program Files\AnsysEM\v232\Win64\commonfiles\CPython\3_10\winx64\Release\python\python.exe'
& $bridgeBasePython -m venv .venv
$bridgePython = '.\.venv\Scripts\python.exe'
& $bridgePython -m pip --disable-pip-version-check --no-cache-dir install -r .\requirements.txt
~~~

The importer uses CADFEKO's built-in Lua interpreter and the bundled MIT-licensed JSON parser. The Python launcher supplies absolute paths and captures CADFEKO's exit code and log. CADFEKO 2026.1 uses the following command-line options. [JSON parser](lua/json.lua)

~~~powershell
$bridgeCADFEKO = 'C:\Program Files\Altair\2026.1\feko\bin\cadfeko.exe'
$bridgeJob = (Resolve-Path '.\output\example-01\run-import.lua').Path
# For a new job file pointing to a fresh .cfx path:
& $bridgeCADFEKO --non-interactive --run-script $bridgeJob | Out-Host
~~~

A previously completed job points to an existing `converted.cfx` and the script will stop to protect it. Use the Python launcher with a fresh output directory for another import.

## Convert another design

1. Keep the original project backed up. Copy `config.example.json` to `config.json`. Fill in `project` and `design`. Relative project paths are relative to the configuration file. For JSON on Windows, use forward slashes, for example `"K:/path/my project.aedt"`.
2. Add objects to `exclude_objects` only after deciding they can be omitted. Include a reason for each. Common cases include a simulation airbox, absorbing PML geometry, and port-only construction sheets. This is a source-specific decision.
3. Run the same four commands from the example, replacing the config and using fresh export and output directories. Read `export.log` and `model.json` for exclusions, HFSS features, unsupported material, and variable warnings. Keep `model.json`, `geometry-integrity.json`, and `geometry` together.
4. The import stops by default when the manifest has manual items. To save a CAD review model while deliberately accepting those gaps, rerun the importer with a new output directory and `--allow-incomplete`. Inspect `import-report.json` for incomplete items and geometry and material readback. CADFEKO's default media may still appear on an unresolved interface. Treat that interface as unassigned by the bridge.

Use `reference_only_objects` to retain a source object's shape and exclude it from FEKO's simulation geometry. Give each object a reason. The LuSEE configuration uses this for the four wave-port sheets and omits the proven HFSS enclosure. [LuSEE design audit](reports/design-audit.md) · [LuSEE configuration](config.lusee-50-75.json)

## Add the LuSEE ground, ports, and solution settings

The `simulation` section in `config.lusee-50-75.json` selects the HFSS setup and identifies the layered ground, coating and coax contacts to transfer. Running `hfss_export.py` with this configuration writes the optional simulation plan together with the geometry. To reuse the existing audited CAD files on this machine, run the commands below with fresh output directories. The first command opens an HFSS scratch copy to verify the contact and ground geometry. The second configures and saves CADFEKO without running a solve.

~~~powershell
$bridgePython = '.\.venv\Scripts\python.exe'
& $bridgePython -B .\hfss_em.py --config .\config.lusee-50-75.json --geometry-manifest .\export\lusee-50-75\model.json --out .\export\lusee-em-new
& $bridgePython -B .\feko_import.py .\export\lusee-em-new\model.json --out .\output\lusee-em-new --allow-incomplete
& $bridgePython -B .\validate_bridge.py .\export\lusee-em-new\model.json --feko-report .\output\lusee-em-new\import-report.json
~~~

The conversion uses the annular dielectric end face of each LuSEE coax feed as a FEM modal port. It applies the saved phase and incident power through a modal source. CADFEKO unions the physical parts and lifts them by the thickness of a leading vacuum layer, or by `ground.nominal_clearance_m` when the source has no vacuum cap. LuSEE uses 0.5 mm. The converted soil stack has no PEC layers. [LuSEE electromagnetic report](reports/lusee-em.md)

The port configuration names the HFSS boundary, reference sheet and two PEC contacts. For a verified free-space terminal lumped port, set `wire_radius_m` to the intended value. The bridge uses the two confirmed contact edges of the quadrilateral HFSS sheet to place the wire and checks for possible dielectric along the gap. For a coax terminal wave port, `radial_axis` selects a model axis in the port plane for measuring its two rims. Other port shapes, de-embedding and system-wide source scaling require manual setup.

Exit codes are `0` for a completed check, `2` for a manifest or review model with manual items, and `1` for an error. A failed import leaves its diagnostic log and any available report in the requested run directory. If the exporter stops before publishing `model.json`, start another run with a fresh directory after resolving the log error.

## Configure rigid motion

See [fixture.config.json](examples/fixture.config.json) for a rotation about an offset pivot followed by a translation. Use HFSS object names in `motions`. A common rigid group can share the same annotation across its member objects while each object retains its material mapping.

- Enter a pivot in the manifest's HFSS model units and an axis as a direction vector. Rotation is right-handed and uses degrees. A motion can use a declared HFSS variable or a numeric constant.
- For translation, enter three displacement operands. A numeric operand uses the HFSS model units. A variable operand must represent a length.
- Use `frame: "world"`, consecutive order starting at 1, and `confidence: "operator_verified"` only after verifying the sequence and the fixed world axes. The annotated sequence must apply after any shape construction that precedes it. If a later feature changes dimensions or topology, that feature needs separate handling.
- `reference_overrides` applies only to the exporter scratch copy. CADFEKO undoes the baked reference sequence in reverse order and then applies the nominal editable sequence. Leave this mapping empty to export at the saved HFSS values.
- Provide three distinct `validation_poses`, including the reference and two independent settings. Each override uses the HFSS expression and unit spelling. Motion validation requires three noncollinear planar face centres. CADFEKO's transformed part bounds can be broader than HFSS's tight bounds, so the bridge checks enclosure plus those face centres.
- Simple dimension-compatible arithmetic is translated using metres, degrees, hertz, and dimensionless scalars. Unsupported expressions retain their original text and get a warning. Use `freeze_variables` only to authorize explicit numeric substitution. A frozen variable cannot be a motion operand.

## Geometry and materials

Parasolid text (`.x_t`) is attempted first. HFSS STEP export is the fallback. The bridge reads the actual STEP protocol from the file header and prefers AP242. This AEDT build writes AP214. Allow AP214 or AP203 explicitly with `--allow-other-step-protocols` or `"allow_other_step_protocols": true`. To request a STEP-only test, add `--format step` to the export command. See the validation report for results on this installation. [STEP validation](reports/validation.md#step-fallback)

HFSS PEC is applied to CADFEKO faces. Constant isotropic dielectric properties are applied to volume regions. CADFEKO selects either loss tangent or conductivity for a frequency-independent dielectric. When both HFSS loss inputs are nonzero, the bridge requests manual review. A finite-conductivity material is assigned to faces only when you list its name in `surface_metal_materials` and accept that surface approximation. Add a named surface material to `reviewed_thermal_surfaces` only when you have confirmed its role and recorded a reason. Source boundaries that may override the bulk material are flagged separately.

The optional electromagnetic setup path covers the documented LuSEE ground, terminal port, sweep, mesh-rule, and coating subset. Other boundary types, solver-specific adaptive settings, feature history, and arbitrary coordinate hierarchies require individual review. Electromagnetic comparison requires solved results. [Migration details](reports/migration.md)
