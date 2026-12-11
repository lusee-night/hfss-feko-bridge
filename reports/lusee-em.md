# LuSEE electromagnetic conversion

## Source and target

The source is the verified `02_50-75MHz` HFSS design. The converter reuses the audited Parasolid geometry and reads the saved setup and face data from the original file and a new HFSS scratch copy. The manifest includes the source ground datasets, terminal source values, aperture measurements, frequency plan, and mesh rules. [HFSS electromagnetic manifest](../export/lusee-50-75-modal/model.json)

## Lunar ground

The saved `LunarSoil` assignment is on HFSS face 84675 at the bottom of the enclosure, `z = −2.833 m`. Its first layer is 3 m of `Cheese3.7`. The saved stack contains neither a finite vacuum cap nor a PEC ground plane. The vacuum enclosure and PML solids were excluded. The converter explicitly disables CADFEKO's default PEC plane at the top and verifies that none of the finite layers has a PEC boundary. It sets the separately exposed lower half-space to `Cheese6.1`. The earlier export inherited a PEC top-plane flag and represented `Cheese6.1` as a finite layer over free space. The corrected deck records all ground-plane flags as zero and `Cheese6.1` as the bottom half-space. [CADFEKO layer controls](https://help.altair.com/feko/topics/feko/user_guide/cadfeko/plane_infinite_feko_t-cadfeko.htm) · [Solver input audit](../output/lusee-50-75-modal-meshed/solver-input-audit.json)

| Layer from surface | Thickness | Relative permittivity |
|---|---:|---:|
| Cheese3.7 | 3 m | 3.7 |
| Cheese4.1 | 3 m | 4.1 |
| Cheese4.5 | 4 m | 4.5 |
| Cheese4.9 | 10 m | 4.9 |
| Cheese5.0 | 10 m | 5.0 |
| Cheese5.5 | 30 m | 5.5 |
| Cheese5.6 | 40 m | 5.6 |
| Cheese6.1 | Half-space | 6.1 |

All eight HFSS layers use PWL datasets whose samples are constant across their full tabulated spans. The converter preserves dielectric loss tangent 0.01, zero conductivity, relative permeability 1, and zero magnetic loss. A genuine frequency-varying dataset needs a separate tabulated media conversion. FEKO's multilayer Green function and the HFSS layered-impedance boundary use different electromagnetic formulations. [Altair multilayer substrate](https://help.altair.com/feko/topics/feko/user_guide/cadfeko/plane_infinite_feko_t-cadfeko.htm)

The converter applies a rigid upward translation to the union. A finite leading vacuum cap, when present, is dropped and its thickness becomes the translation. This LuSEE design used the configured nominal 0.5 mm instead. The converter strips explicit source PEC layers. When the source terminates in PEC and gives no material below it, the converted lower half-space uses free space and the manifest records the removal. HFSS 2023 R2's numeric PEC termination flag was verified in a synthetic project. The CADFEKO mesh's lowest node is at `z = −2.8325 m`, 0.5 mm clear of the first soil layer. [Solver input and mesh audit](../output/lusee-50-75-modal-meshed/solver-input-audit.json)

## Ports and excitations

HFSS records four single-terminal wave ports on the planar coax ends. Each dielectric end face has two concentric 12-sided rims, with radii 0.465 mm and 1.532675 mm. The converter uses each measured annulus as a native CADFEKO FEM modal port and solves its coax fill with FEM. The exterior keeps the planar ground and MoM/SEP. FEKO documents a restriction for the standard waveguide port with a planar multilayer substrate. The FEM modal port lets FEKO determine the mode on the actual dielectric cross-section. The exported mesh has zero wire segments. [FEKO substrate limitations](https://help.altair.com/2024/feko/topics/feko/user_guide/cadfeko/limitations_substrate_feko_r-cadfeko.htm) · [FEKO FEM modal port](https://help.altair.com/feko/topics/feko/user_guide/appendix/api_cadfeko_auto_generated/object/femmodalport.htm)

| Feed | Saved HFSS incident voltage | FEKO incident power | Phase |
|---|---:|---:|---:|
| North | 1 V peak | 10 mW | 0° |
| East | 0 V | 0 mW | 0° |
| South | 0 V | 0 mW | 0° |
| West | 0 V | 0 mW | 0° |

The HFSS terminal reference is 50 Ω. The converter computes incident power as `Vpeak²/(2R)` and sets the FEKO modal amplitude to `sqrt(2P)`, which gives 0.1414213562 for North. The zero-amplitude sources define passive modal terminations. The separate four-port S-parameter configuration uses FEKO's native modal reference impedances. Check the S-parameter reference impedance before comparing exported data with the renormalized HFSS data. Mode and phase agreement between solvers remains untested. [HFSS source convention](https://ansyshelp.ansys.com/public/views/secured/electronics/v252/en/subsystems/hfss/Content/ReportsandPostProc/ScalingaSourcesMagnitudeandPhase.htm) · [FEKO modal excitation and power](https://help.altair.com/feko/topics/feko/user_guide/appendix/editfeko_cards/control/card_ab_feko_r.htm) · [FEKO S-parameter references](https://help.altair.com/2024/feko/topics/feko/user_guide/cadfeko/configuration_add_sparameter_feko_t.htm)

## Solver and mesh translation

The FEKO frequency plan has 51 discrete points from 50 to 75 MHz in 0.5 MHz steps. The bridge maps 11 active HFSS length-based mesh rules to local FEKO surface targets on 33 hardware objects, with values of 30, 50, or 100 mm. The four active modal apertures use a local 0.356 mm target, one third of the measured radial dielectric gap. CADFEKO uses standard automatic mesh sizing elsewhere. The final union joins all 33 physical components. The four original port sheets follow its translation as inactive references.

HFSS's saved 150 MHz adaptive setup, Domain Decomposition FEM, `MaxDeltaS=0.02`, maximum 20 passes, 30% tetrahedral refinement and field caching do not translate directly to the FEKO MoM setup. HFSS field and far-field report definitions, display controls, and radiation/PML settings are not transferred. No electromagnetic solve or cross-solver result comparison was performed. [FEKO multilayer method limitations](https://2024.help.altair.com/2024/feko/topics/feko/user_guide/cadfeko/limitations_substrate_feko_r-cadfeko.htm)

The finite-conductivity BGL blanket was assigned to the 219 original faces with free-space backing. The united solver deck contains 225 coated faces after splitting at intersections, with the original 12.7 µm thickness and 25,000,000 S/m conductivity. The four pins retained their PEC material. [CADFEKO setup audit](../output/lusee-50-75-modal-v3/import-report.json)

## Model and validation status

CADFEKO 2026.1 saved and reopened the union with four modal feeds. It generated 34,616 surface triangles and 13,412 tetrahedra. PREFEKO successfully created the solver input file. The original HFSS project's SHA-256 still matches the discovery baseline. Electromagnetic solving and validation against HFSS field data were outside this run. [Meshed CADFEKO model](../output/lusee-50-75-modal-meshed/meshed.cfx) · [Mesh report](../output/lusee-50-75-modal-meshed/mesh-report.json) · [PREFEKO log](../output/lusee-50-75-modal-meshed/prefeko.log)

The separate free-space lumped-port path was tested with two PEC blocks. HFSS returned a lumped terminal and its edge assignment. The bridge measured both contact edge midpoints and read the saved 1 V peak at 19°. CADFEKO meshed the source wire as one segment with shared surface nodes at both ends. [Synthetic FEKO project](../output/wire-port-regression/wire.cfx) · [Shared-node audit](../output/wire-port-regression/shared-node-audit.json)
