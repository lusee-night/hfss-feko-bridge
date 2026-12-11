# Validation

## Live synthetic transfer

Tested on December 10, 2026 with 64-bit Ansys CPython 3.10.9, PyAEDT 0.8.11, AEDT 2023 R2 and CADFEKO 2026.1 build 8642. HFSS created the sample without a solution setup and exported three individual Parasolid files from a new scratch copy. CADFEKO saved a 57,163-byte native model and issued a successful import audit. [Generated native model](../output/fixture-validated/converted.cfx) · [Import report](../output/fixture-validated/import-report.json) · [HFSS export log](../export/fixture-parasolid/export.log)

| Check | Live result |
|---|---|
| CAD geometry and scale | Three HFSS solids mapped to three parts. Each has six faces and one volume region. Positions and extents matched at import in mm. The translator ran with healing, simplification and automatic stitching disabled. CADFEKO reported no geometry fault. |
| PEC | Applied to all six faces of the rotating arm and read back from CADFEKO. |
| Finite conductor | Six faces received the explicitly scoped surface-metal approximation. Readback showed conductivity `58,000,000 S/m`, relative permeability `0.999991`, magnetic loss tangent `0`, and free-space backing. |
| Dielectric | One volume region received relative permittivity `4.2`, loss tangent `0.002`, and zero conductivity. |
| Variable dependencies | Four editable CADFEKO variables were created with audited values. The arm angle expression depends on a design variable and a project trim variable. |
| Pose and topology | HFSS was evaluated at each pose below. CADFEKO varied the same imported model's variable expressions, then restored the nominal expressions before saving. The first import exposed a conservative CADFEKO transformed bounding box. The importer checks enclosure plus transformed planar face centres and verifies the as-imported reference dimensions within tolerance. |
| Saved-model usability | Reopened the CFX, audited the three material assignments, and edited both source angles and translation in memory. The dependent angle evaluated to 90 degrees and the arm reached the expected face centre. The stationary conductor remained in place. [Reopen log](../output/fixture-validated/round-trip.log) |
| Separation | The minimum pairwise axis-aligned bounding-box gap across all three poses was 5 mm in HFSS and CADFEKO. This fixture gives a direct separation check. Precise collision detection and topology healing on arbitrary geometry remain manual. |

Both packages evaluated these three poses for the same CAD files. The pivot was `[3, -2, 0]` mm around +Z. Translation followed rotation. The bridge cross-checks six planar face centres and enclosing bounds for the arm, and exact bounds for the stationary solids. The independent analytic check used the original box's eight corners.

| Pose | HFSS and CADFEKO angle | X translation | Maximum matched face-centre difference |
|---|---:|---:|---:|
| Export reference | 15° | +2 mm | 5.1 × 10⁻¹³ mm |
| Quarter turn | 90° | −1 mm | 1.0 × 10⁻¹⁵ mm |
| Independent setting | −30° | +5 mm | 3.1 × 10⁻¹³ mm |

The configured comparison tolerance is 1 µm. The very small fixture differences are numerical agreement on simple boxes and do not establish general CAD accuracy.

## Reproducibility

An independent HFSS scratch export produced a byte-identical `model.json` with SHA-256 `31606841020c842965449a9cd05295ae2f8da994c7df2d59e9713c0500f2f2be`. Each bundle passed its own CAD payload hash checks. The second CADFEKO import independently matched the same reference geometry, material readback and pose checks. [Repeat manifest](../export/fixture-repeat/model.json) · [Repeat CADFEKO audit](../output/fixture-repeat/import-report.json)

## STEP fallback

AEDT 2023 R2 wrote AP214 in all three STEP headers. Default STEP policy correctly rejected that output and published no manifest for the rejected bundle. Explicit AP214 opt-in produced a consistent HFSS export bundle. CADFEKO's `cad_converter.exe` then exited with code `-1073740791` (CADFEKO errors 26403 and 26716). The documented legacy two-step retry failed with the same converter exit code and saved no model. Parasolid is the tested transfer format on this installation. [STEP retry log](../output/fixture-step-retry/cadfeko.log) · [Altair's advanced geometry import options](https://2025.help.altair.com/2025/feko/topics/feko/user_guide/cadfeko/import_geometry_options_feko_r-cadfeko.htm)

AP242 header detection and the Parasolid-to-AP242 fallback decision were tested with a mocked exporter. A follow-up verified the AP242 header of NIST's public CTC-01 fixture, `nist_ctc_01_asme1_ap242-e1.stp`, SHA-256 `036683e8358ac27d51a92c35362e175c91bc44d3b600a5c605fb496865edcd37`. In a clean CADFEKO project in metres, the normal and two-step import modes both hit the same converter exit code `-1073740791` and produced no CAD part. This reproduces the STEP converter failure with an independent AP242 file. Installed AEDT 2023 R2 emits AP214 in the tested path. Ansys documents AP242 export in AEDT 2026 R1. [NIST test cases](https://www.nist.gov/ctl/smart-connected-systems-division/smart-connected-manufacturing-systems-group/mbe-pmi-0) · [Exact public test file](https://github.com/mycr0ft/step242/blob/main/tests/fixtures/nist/nist_ctc_01_asme1_ap242-e1.stp) · [AP242 import log](../output/ap242-nist/cadfeko.log) · [Ansys 2026 R1 export reference](https://ansyshelp.ansys.com/public/views/secured/electronics/v261/en/Subsystems/HFSS/Content/Variables/Exporting3DModelFiles.htm)

## Offline validation and original project

Eight automated tests passed for unit conversion, dependency order and cycles, unsupported expressions and explicit fixed values, inverse motion order, safe filenames, geometry integrity, export selection, material classification, and STEP fallback. The installed Python environment also passed `pip check`.

The original `inputs/LuSEE_BGL_V16_terminal.aedt` file's SHA-256 matched its discovery baseline, `0870dee431b5b892f219c97320a0503ff9c3ffbd4cfe667e441495339e1e4216`. The follow-up live comparison evaluated the full model from a scratch copy. [LuSEE design and transfer audit](design-audit.md)

## LuSEE electromagnetic setup

The updated converter passed 13 offline tests and the native CADFEKO setup audit. The mesh of the unified LuSEE model has four annular FEM modal ports, zero wire segments, and a 0.5 mm minimum gap above the dielectric ground. The generated solver deck passed PREFEKO preprocessing. Electromagnetic solving and cross-solver comparison remain untested. [Electromagnetic setup and mesh validation](lusee-em.md)
