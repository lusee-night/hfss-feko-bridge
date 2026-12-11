# Migration and data contract

## Geometry and source audit

One selected object per CAD file preserves the mapping independently of the CAD labels. The manifest records the HFSS name, ID, group, representation, unit, reference bounds, face count, and material. Slugs and a name hash avoid Windows case and reserved-name collisions. Components whose shape is united are treated as one evaluated object. Entries explicitly excluded by the operator and HFSS non-model entries remain in the manifest with their reasons.

The bundle uses `schema_version: "1.0"`. `model.json` holds deterministic metadata. `geometry-integrity.json` holds sizes and SHA-256 digests for the actual CAD files. The latter is run-specific because vendor CAD headers may vary. `feko_variables` contains a dependency-ordered expression plan and measured source values. `reference_state` records evaluated values and expressions at export. `feko_motion` contains inverse reference operations followed by the target operations, all with fixed world axes. Warnings with severity `manual` require review before saving a complete model.

CADFEKO reads geometry with healing, automatic merging, and simplification disabled. Object associations use the handles returned by each import. CADFEKO checks new top-level parts, topology, faults, raw reference bounds, variable evaluations, and face or region assignment readback. For moving geometry, the CADFEKO bounding box can enclose the transformed reference box, so the validator uses transformed planar face centres for precise position and orientation. Finite-conductivity surface metal uses free-space backing for closed solids as required by CADFEKO. [CADFEKO metallic-face rules](https://help.altair.com/feko/topics/feko/user_guide/cadfeko/face_metal_feko_t-cadfeko.htm)

The HFSS original is hashed, copied into a new session directory under `scratch`, and hashed again before publishing a successful export. AEDT launches as a new desktop session. The script checks the actual project path before applying reference or validation changes. Each run uses a new output directory, keeping existing CFX files and diagnostics. The Lua importer handles JSON only. Its generated job file selects the input and output paths.

## Supplied project

The six Driven Terminal designs returned identical geometry measurements outside the HFSS vacuum enclosure and absorbing layers. The project configuration selects `02_50-75MHz`, removes the enclosure and absorbing solids, and retains four inactive sheets as feed references. The electromagnetic setup uses each coax's dielectric aperture as a FEM modal port, preserves the finite-thickness BGL blanket, and builds the layered ground without PEC planes. It unions the physical components and raises them 0.5 mm above the lunar surface. [Design audit](design-audit.md) · [Electromagnetic conversion](lusee-em.md)

A serialized `CommLegRot` rotation occurs within the `CommLeg` history. Confirm whether downstream geometry depends on this history, which bodies should move together, and which geometry is used for shape or topology changes. Approve any world-frame motion annotation only after verifying the sequence on a scratch copy. The synthetic fixture annotation is for its three purpose-built bodies.

## Dependency

`lua/json.lua` is rxi's version 0.1.2 distributed with Altair Feko 2026.1. The source includes its MIT license. No standalone Lua installation is required. [Upstream parser](https://github.com/rxi/json.lua)
