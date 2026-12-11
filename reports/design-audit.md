# LuSEE design comparison

This audit records the CAD-only transfer. A later revision includes the lunar ground, native wire ports, excitations, and mesh and solver settings. [Electromagnetic conversion](lusee-em.md)

## Physical geometry

HFSS 2023 R2 evaluated all six designs in an isolated copy of `LuSEE_BGL_V16_terminal.aedt`. All 37 objects outside the HFSS enclosure returned identical measurements in all six designs. The 37 objects consist of 33 physical solids and four wave-port sheets. The comparison checked global bounds, topology counts, 2,056 vertex positions per design, sorted face areas, solid volumes, and bulk material names. The maximum reported difference in any of the 37 bounding boxes was 0 m. The common hardware extents are 6.2632 × 6.2632 × 2.9190 m. A solver was not run.

Every design has 55 live modeler objects. The difference from the 78 serialized geometry entries in the earlier read-only discovery reflects the difference between saved history entries and live modeler objects. The original file still matches SHA-256 `0870dee431b5b892f219c97320a0503ff9c3ffbd4cfe667e441495339e1e4216`. [Full AEDT measurements](../export/lusee-design-audit/hfss-designs.json)

## Frequency-dependent enclosure

The five other designs differ from the 50–75 MHz design in the bounds of `SimVolume` and `PML_SimVolume_1` through `PML_SimVolume_17`. The PML material identifiers also differ. The saved `SimVolume` box expressions use `wavelength / vol_factor`. The only differing design-variable expression was `freq_low`.

| HFSS design | SimVolume width × depth × height, m |
|---|---:|
| 02_01-03MHz | 156.1594 × 156.1594 × 77.8671 |
| 02_03-06MHz | 56.2286 × 56.2286 × 27.9017 |
| 02_06-12MHz | 31.2459 × 31.2459 × 15.4104 |
| 02_12-25MHz | 18.7546 × 18.7546 × 9.1647 |
| 02_25-50MHz | 12.2590 × 12.2590 × 5.9169 |
| 02_50-75MHz | 9.2611 × 9.2611 × 4.4180 |

The bridge configuration selects `02_50-75MHz`. That source selection neither establishes a FEKO solution frequency nor limits the imported CAD to that band. CADFEKO's automatic mesh sizing can account for the specified frequency and solution method. [LuSEE bridge configuration](../config.lusee-50-75.json) · [Altair automatic mesh sizing](https://help.altair.com/2025/feko/topics/feko/user_guide/cadfeko/mesh_automatic_feko_c-cadfeko.htm)

## What transfers from the HFSS setup

| HFSS item | Role in the transfer |
|---|---|
| `SimVolume` | This is the vacuum space created in HFSS around the hardware. It is omitted from the FEKO CAD model. Its omission includes the CAD face that carried the HFSS `LunarSoil` layered-impedance condition. Recreate the lunar-ground representation in FEKO before a physics comparison. |
| `PML_SimVolume_1` through `PML_SimVolume_17` | These absorbing solids surround the HFSS vacuum enclosure. They are omitted as HFSS open-region geometry. [Ansys PML setup](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v252/en/Subsystems/HFSS/Content/HFSS/AssigningPMLBoundaries.htm) |
| Four `Port_*` sheets | These are the sections where HFSS places wave ports. The configuration retains their geometry as inactive CADFEKO references, so feed locations remain available. Actual FEKO excitations still need to be defined. |
| `BGL`, antennas, feeds, payload, turntable, feet and other solids | These are retained. In particular, `BGL` has an HFSS vacuum bulk entry and a separate finite-conductivity blanket boundary. Its bulk entry alone is insufficient for an equivalent FEKO material assignment. |

## CADFEKO result

The selected design produced 37 Parasolid files from a new scratch copy. PyAEDT returned Windows code `0xC0000374` during shutdown after publishing the bundle. The independent validator checked all 37 CAD files against their recorded sizes and SHA-256 digests before launching CADFEKO separately.

The first import rejected an antenna position because it had looked up the object by its index in the CADFEKO tree. CADFEKO returns the imported object handles directly. Using those handles preserved the association for all 37 objects, including the rotated antenna copies. The same change passed the three-pose synthetic regression test.

CADFEKO saved and reopened a review CFX with 33 hardware solids and four inactive wave-port references. It verified every imported object's reference bounds and face count. The largest reported difference between HFSS and the CADFEKO reference bounds was about `3.02e-14 m` against a 1 µm acceptance tolerance. Twenty hardware solids received PEC and eight received bulk dielectric. The BGL blanket and the terminal-related face treatment on four coax pins remain marked for review. The project carries the evaluated HFSS pose. Simulation setup, editable source motion, the lunar ground, and the excitations remain separate work. [Native review CFX](../output/lusee-50-75-verified/converted.cfx) · [CADFEKO assignments and geometry checks](../output/lusee-50-75-verified/import-report.json) · [Reopen log](../output/lusee-50-75-verified/reopen.log) · [Selected HFSS export manifest](../export/lusee-50-75/model.json)
