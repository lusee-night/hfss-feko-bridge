# HFSS-to-FEKO environment

Read-only discovery on December 10, 2026. The supplied AEDT file was inspected as text. CAD object counts, geometry history, and assignments for that file still need verification in AEDT. The bridge was then tested with a separate synthetic design. [Validation results](validation.md)

| Setting | Verified locally or pending |
|---|---|
| Windows | Windows 10 Pro 22H2, build 19045.6466, x64 |
| AEDT / HFSS | AEDT 2023 R2 (`2023.2.0.1`) at `C:\Program Files\AnsysEM\v232\Win64\ansysedt.exe`. AEDT 2021 R1 is also installed. The input project identifies AEDT 2023 R2. |
| HFSS reference file | `inputs\LuSEE_BGL_V16_terminal.aedt` (10,581,292 bytes). Baseline SHA-256 `0870dee431b5b892f219c97320a0503ff9c3ffbd4cfe667e441495339e1e4216`. |
| HFSS design | Selected `02_50-75MHz` after comparing evaluated geometry with `02_25-50MHz`, `02_12-25MHz`, `02_06-12MHz`, `02_03-06MHz`, and `02_01-03MHz`. [Design audit](design-audit.md) |
| HFSS solution type | All six record `HFSS Terminal Network` (Driven Terminal). |
| CADFEKO | Same machine. `C:\Program Files\Altair\2026.1\feko\bin\cadfeko.exe --version` reported 2026.1 build 8642. This install includes its HTML and PDF scripting references. |
| Python | AEDT's embedded 64-bit CPython 3.10.9 at `C:\Program Files\AnsysEM\v232\Win64\commonfiles\CPython\3_10\winx64\Release\python\python.exe`. The approved workspace `.venv` has PyAEDT 0.8.11. The PATH `python.exe` is a WindowsApps alias. |
| Geometry units | `meter` in the HFSS `GeometryCore` record. Import scale must be measured. |
| Design variables | In the first design, examples include `AntennaLength=3meter`, `TurntableRadius=20cm`, `CommLegRot=15deg`, and `wavelength=c0/freq_low`. Dimension-linked variables become fixed CAD dimensions. |
| Moving components | TBD. `CommLeg` is a history candidate. The surrounding history and any downstream copies or booleans need validation. |
| Axis, pivot, order, reference state | TBD for production. The `CommLeg` history has a Z rotation using `CommLegRot` with reference coordinate-system ID 1. That record alone is insufficient to approve a full assembly motion. |
| Materials beyond basic PEC/dielectric | Geometry records reference `teflon_based`, `Polyflon Copper-Clad ULTEM (tm)`, vacuum, PML media, and blank assignments. Face and object boundary records include finite conductivity, layered impedance, radiation, wave ports and terminals. |
| GUI automation | Computer-use capability is listed in the host. GUI control was unnecessary for discovery and remains untested for these editors. |
| Licensing | The approved synthetic CAD-only sessions successfully launched both editors. No solver license was exercised. |
| Install approval | Ask each time. |

The first design has 78 serialized geometry attribute entries with material records, including construction or simulation-only entries. This count is not a count of eligible export bodies. Face-based coordinate systems and serialized groups including `LanderForHFSS1` and `FeetForHFSS` were found. The file records fixed rotations and a variable-dependent rotation. The pivot, affected parts, and parameter independence must be checked at multiple poses.

## Gate 0

| Finding | Risk | Next check |
|---|---|---|
| Installed AEDT 2023 R2 and CADFEKO 2026.1 match the target workflow | API behavior and licenses are unconfirmed | Create and transfer three synthetic bodies with no solver setup. |
| STEP export protocol varies with AEDT release | A `.step` extension alone cannot establish AP242 | Inspect the STEP `FILE_SCHEMA` header. |
| Full model contains HFSS-specific boundaries and PML bodies | CAD import alone cannot preserve those EM assignments | Record unsupported assignments and obtain exclusions and manual mapping decisions before production import. |
| `CommLegRot` appears in persisted history | A local history angle may feed later geometry operations | Compare reference, nonzero and independent poses on a scratch copy after the synthetic gate. |

The follow-up examined all six designs in a scratch copy and verified which objects comprise the frequency-dependent enclosure. The migration uses `02_50-75MHz` with the physical configuration fixed at its saved pose. Editable production motion requires independent moving bodies and verified world-coordinate motions. [Design audit](design-audit.md)

The implementation uses the tagged PyAEDT selected-object export API and the bundled CADFEKO 2026.1 HTML reference. It first tests the schema, namespace, materials and transforms offline, then checks the same operations against the installed editors when authorized. [PyAEDT v0.8.11 export source](https://github.com/ansys/pyaedt/blob/v0.8.11/pyaedt/application/Analysis3D.py) · [CADFEKO geometry importer](https://help.altair.com/feko/topics/feko/user_guide/appendix/api_cadfeko_auto_generated/object/geometryimporter.htm) · [CADFEKO command-line options](https://2025.help.altair.com/2025/feko/topics/feko/user_guide/cadfeko/command_line_options_feko_r-cadfeko.htm)
