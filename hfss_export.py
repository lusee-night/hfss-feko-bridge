"""Export one HFSS 3D design through a new scratch copy."""
import argparse
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from bridge import (BridgeError, FALLBACK_SCHEMAS, LENGTHS, SCHEMA, UNITS, file_hash, finite,
                    label, material_record, motion_plan, read_json, step_protocol, variable_plan,
                    write_json)

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("hfss_export")
FIELDS = {"epsilon_r": "permittivity", "loss_tangent": "dielectric_loss_tangent",
          "conductivity_S_m": "conductivity", "mu_r": "permeability",
          "magnetic_loss": "magnetic_loss_tangent"}
DEFAULTS = {"reference_overrides": {}, "motions": {}, "exclude_objects": {},
            "reference_only_objects": {},
            "reviewed_thermal_surfaces": {},
            "surface_metal_materials": [], "freeze_variables": [], "validation_poses": [],
            "allow_other_step_protocols": False, "format": "parasolid", "aedt_version": "2023.2"}


def file_designs(path):
    """Read AEDT 2023 R2 text design headers without opening it in the editor."""
    data = path.read_bytes()
    return [match.decode("utf-8", "replace") for match in re.findall(
        rb"^[\t ]+\$begin 'HFSSModel'\r?\n(?:^[\t ]+(?!Name=)[^\r\n]*\r?\n){0,5}"
        rb"^[\t ]+Name='([^'\r\n]+)'", data, re.M)]


def resolve_config(args):
    config = {**DEFAULTS, **(read_json(args.config) if args.config else {})}
    config_base = args.config.resolve().parent if args.config else Path.cwd()
    project = args.project or config.get("project")
    if not project:
        raise BridgeError("Set project in the config or supply --project")
    source = ((Path.cwd() if args.project else config_base) / project).resolve()
    if source.suffix.lower() != ".aedt" or not source.is_file():
        raise BridgeError(f"Supply an existing HFSS .aedt file: {source}")
    designs = file_designs(source)
    design = args.design or config.get("design")
    if not design and len(designs) == 1:
        design = designs[0]
    if not design or (designs and design not in designs):
        raise BridgeError("Select the HFSS design using --design or config design. Found: "
                          + (", ".join(designs) or "No readable HFSS design headers"))
    config.update(project=source, design=design, format=args.format or config["format"])
    if args.allow_other_step_protocols:
        config["allow_other_step_protocols"] = True
    if config["format"] not in ("parasolid", "step"):
        raise BridgeError("format must be parasolid or step")
    if not isinstance(config["allow_other_step_protocols"], bool):
        raise BridgeError("allow_other_step_protocols must be true or false")
    for key in ("reference_overrides", "motions", "exclude_objects", "reference_only_objects",
                "reviewed_thermal_surfaces"):
        if not isinstance(config[key], dict):
            raise BridgeError(f"{key} must be a JSON object")
    for key in ("surface_metal_materials", "freeze_variables", "validation_poses"):
        if not isinstance(config[key], list):
            raise BridgeError(f"{key} must be a JSON array")
    if set(config["exclude_objects"]) & (set(config["motions"]) | set(config["reference_only_objects"])):
        raise BridgeError("An excluded object cannot also be configured to move or retained as a reference")
    for key in ("exclude_objects", "reference_only_objects", "reviewed_thermal_surfaces"):
        if any(not isinstance(reason, str) or not reason.strip() for reason in config[key].values()):
            raise BridgeError(f"Every entry in {key} needs a reason")
    if any(not isinstance(steps, list) or not steps or any(not isinstance(s, dict) for s in steps)
           for steps in config["motions"].values()):
        raise BridgeError("Each motion entry needs a nonempty array of transform objects")
    poses = config["validation_poses"]
    if any(not isinstance(pose, dict) or not isinstance(pose.get("name"), str)
           or not pose["name"].strip() or not isinstance(pose.get("overrides"), dict) for pose in poses):
        raise BridgeError("Each validation pose needs a name and an overrides object")
    if len({pose["name"] for pose in poses}) != len(poses):
        raise BridgeError("Validation pose names must be unique")
    return config, designs


def json_value(value):
    """Retain properties as received, allowing vendor-defined value types."""
    return json.loads(json.dumps(value, default=str))


def get_variables(hfss, warn):
    manager = hfss.variable_manager
    result = {}
    for name in sorted(manager.variable_names):
        variable = manager.variables.get(name)
        expression = manager.get_expression(name)
        try:
            value, unit = variable.numeric_value, variable.units
        except Exception as exc:
            value, unit = None, ""
            warn("variable_evaluation", f"{name}: {exc}")
        result[name] = {"expression": str(expression), "evaluated": value if finite(value) else None,
                        "unit": unit or "", "scope": "project" if name.startswith("$") else "design"}
    return result


def set_variables(hfss, overrides, known):
    for name, expression in sorted(overrides.items()):
        if name not in known:
            raise BridgeError(f"Override uses undeclared variable {name!r}")
        if not isinstance(expression, str) or not expression.strip():
            raise BridgeError(f"Override for {name!r} must be an HFSS expression string")
        manager = hfss.variable_manager
        if not manager.set_variable(name, expression=expression):
            raise BridgeError(f"HFSS rejected the reference or sample override for {name}")
        actual = str(manager.get_expression(name))
        if "".join(actual.split()) != "".join(expression.split()):
            raise BridgeError(f"HFSS reported {name}={actual!r} after setting {expression!r}")


def material_from_hfss(hfss, name, surface_metal):
    if name.casefold() in ("pec", "air", "vacuum"):
        return material_record(name, {})
    try:
        material = hfss.materials[name]
        props = material._props  # Pinned PyAEDT: retain raw values including unit and modifier records.
        raw = {"coordinate_model": material.coordinate_system,
               "modifiers": props.get("ModifierData"), "units": {"conductivity_S_m": "S/m"},
               "source_properties": json_value(props)}
        for key, aedt_key in FIELDS.items():
            parameter = getattr(material, aedt_key)
            raw[key] = json_value(parameter.value if parameter.type == "simple" else props.get(aedt_key))
        return material_record(name, raw, surface_metal)
    except Exception as exc:
        return {"kind": "unsupported", "reason": f"Cannot read material definition: {exc}"}


def inventory(hfss, warn):
    def inspect_group(key, query):
        try:
            return query()
        except Exception as exc:
            warn("inventory_incomplete", f"Cannot inspect {key}: {exc}.", "manual")
            return []

    def boundary(item):
        return {"name": item.name, "type": item.type, "properties": json_value(dict(item.props))}

    groups = {
        "boundaries": lambda: [boundary(item) for item in hfss.boundaries],
        "excitations": lambda: list(hfss.excitations),
        "solution_setups": lambda: list(hfss.setup_names),
        "mesh_operations": lambda: [item.name for item in hfss.mesh.meshoperations],
        "parametric_setups": lambda: [item.name for item in hfss.parametrics.setups],
        "coordinate_systems": lambda: [item.name for item in hfss.modeler.coordinate_systems],
        "native_components": lambda: list(hfss.modeler.user_defined_component_names),
    }
    result = {}
    for key, query in groups.items():
        result[key] = inspect_group(key, query)
        if result[key]:
            warn("source_feature", f"{key}: {len(result[key])} source item(s) recorded.",
                 "warning" if key == "coordinate_systems" else "manual")
    return result


def boundary_assignments(boundaries, key):
    assignments = set()
    for boundary in boundaries:
        values = boundary["properties"].get(key)
        if values is not None:
            assignments.update(map(str, values if isinstance(values, (tuple, list)) else [values]))
    return assignments


def bounding_box(obj):
    values = [float(value) for value in obj.bounding_box]
    if len(values) != 6 or not all(map(finite, values)) or any(a > b for a, b in zip(values, values[3:])):
        raise BridgeError(f"HFSS returned an invalid bounding box for {obj.name}")
    return values


def face_centres(obj):
    points = []
    for face in obj.faces:
        if not face.is_planar:
            continue
        centre = face.center
        if not isinstance(centre, (list, tuple)) or len(centre) != 3 or not all(map(finite, centre)):
            raise BridgeError(f"Cannot measure HFSS face {face.id} on {obj.name} at a validation pose")
        points.append(list(centre))
    if len(points) < 3:
        raise BridgeError(f"{obj.name} needs at least three comparable planar face centres for automated motion validation")
    return sorted(points)


def export_geometry(hfss, name, stem, directory, config, warn):
    formats = [".step"] if config["format"] == "step" else [".x_t", ".step"]
    for suffix in formats:
        path = directory / (stem + suffix)
        try:
            success = hfss.export_3d_model(stem, str(directory), suffix, object_list=[name])
        except Exception as exc:
            success = False
            warn("cad_export_api", f"{name} ({suffix}): {exc}")
        if not success or not path.is_file() or not path.stat().st_size:
            warn("cad_export_failed", f"{name}: HFSS did not produce usable {suffix} geometry.")
            continue
        protocol = step_protocol(path) if suffix == ".step" else "Parasolid"
        if suffix == ".step" and protocol != "AP242":
            if protocol not in FALLBACK_SCHEMAS or not config["allow_other_step_protocols"]:
                warn("step_schema", f"{name}: {protocol} STEP requires an approved fallback protocol.", "manual")
                continue
            warn("step_schema", f"{name}: using explicitly authorized {protocol} STEP.")
        if suffix == ".step" and config["format"] == "parasolid":
            warn("step_fallback", f"{name}: fell back to STEP {protocol}.")
        return path, protocol
    return None, None


def history_inventory(obj, variables, warn, motion):
    try:
        history = obj.history()
        if history is False or history is None:
            raise ValueError("API did not return a history tree")
        tree = json_value(history.jsonalize_tree())
        if not isinstance(tree, dict) or not tree:
            raise ValueError("API did not return history properties")
    except Exception as exc:
        warn("history_unavailable", f"{obj.name}: {exc}.")
        return None, []
    text = json.dumps(tree, ensure_ascii=False)
    var_names = sorted(set(re.findall(r"(?<![\w$])\$?[A-Za-z_]\w*", text)) & variables.keys())
    if var_names:
        warn("history_evaluated",
             f"{obj.name}: history references {', '.join(var_names)}. "
             + ("Review features outside the annotated rigid motion." if motion else
                "Geometry is fixed at the export reference values."))
    return tree, var_names


def export_bundle(hfss, config, bundle, source_hash, scratch):
    warnings = []
    def warn(code, message, severity="warning"):
        warnings.append({"code": code, "message": message, "severity": severity})
        LOG.warning(message)

    unit = hfss.modeler.model_units
    if unit not in LENGTHS:
        raise BridgeError(f"Unsupported HFSS model unit {unit!r}")
    nominal = get_variables(hfss, warn)
    target_plan, unsupported = variable_plan(nominal, config["freeze_variables"])
    for name, reason in sorted(unsupported.items()):
        warn("variable_untranslated", f"{name}: {reason}. Original expression is in the manifest.")
    for item in target_plan:
        if item["frozen"]:
            warn("variable_frozen", f"{item['source_name']}: explicitly authorized fixed value.")
    set_variables(hfss, config["reference_overrides"], nominal)
    reference = get_variables(hfss, warn)
    # An explicitly supplied reference override may use an HFSS-only expression.
    # Motion needs its measured value, independent of expression translation.
    reference_lookup = {}
    for name, entry in reference.items():
        if entry["unit"] in UNITS and finite(entry["evaluated"]):
            dimension, factor = UNITS[entry["unit"]]
            reference_lookup[name] = {"dimension": dimension, "value": entry["evaluated"] * factor}
    target_lookup = {item["source_name"]: item for item in target_plan}
    features = inventory(hfss, warn)
    names = set(hfss.modeler.object_names)
    unknown = (set(config["motions"]) | set(config["exclude_objects"])
               | set(config["reference_only_objects"])) - names
    if unknown:
        raise BridgeError(f"Config lists unknown HFSS objects: {', '.join(sorted(unknown))}")
    if not names:
        raise BridgeError("The selected HFSS design has no modeler objects")
    # Native component children can require material overrides and a different export mechanism.
    boundaries = features["boundaries"]
    unknown_boundaries = any(item["code"] == "inventory_incomplete" and
                             item["message"].startswith("Cannot inspect boundaries") for item in warnings)
    boundary_objects = boundary_assignments(boundaries, "Objects")
    boundary_faces = boundary_assignments(boundaries, "Faces")
    geometry = bundle / "geometry"
    geometry.mkdir()
    objects, materials, integrity = [], {}, {}
    accepted_metals = {name.casefold() for name in config["surface_metal_materials"]}
    thermal_surfaces = {name.casefold(): reason for name, reason in config["reviewed_thermal_surfaces"].items()}
    for name in sorted(names):
        obj = hfss.modeler[name]
        cad_label = label(name)
        material_name = obj.material_name
        representation = str(obj.object_type).lower()
        surface_name = (obj.surface_material_name or "").strip().strip('"')
        entry = {"source_name": name, "source_id": obj.id, "source_group": obj.group_name,
                 "source_material": material_name, "source_surface_material": surface_name,
                 "representation": representation, "label": cad_label}
        objects.append(entry)
        excluded = config["exclude_objects"].get(name)
        if excluded or not obj.model:
            entry.update(status="excluded", reason=excluded or "HFSS non-model object")
            warn("object_excluded", f"{name}: {entry['reason']}.")
            continue
        if representation not in ("solid", "sheet") or "," in name:
            entry.update(status="missing", reason="Unsupported representation or selected-object name")
            warn("object_unsupported", f"{name}: {entry['reason']}.", "manual")
            continue
        entry["reference_bbox"] = bounding_box(obj)
        entry["source_face_count"] = len(obj.faces)
        boundary_override = (unknown_boundaries or name in boundary_objects or str(obj.id) in boundary_objects
                             or any(str(face.id) in boundary_faces for face in obj.faces))
        reference_reason = config["reference_only_objects"].get(name)
        if reference_reason:
            entry["reference_only_reason"] = reference_reason
            warn("reference_only", f"{name}: {reference_reason}")
        elif boundary_override:
            entry["material_reason"] = "An HFSS boundary may override the material. Review face/region assignments."
        elif surface_name.casefold() not in ("", "none") and surface_name.casefold() not in thermal_surfaces:
            entry["material_reason"] = "HFSS surface material requires manual review."
        elif not material_name:
            entry["material_reason"] = "HFSS did not specify a bulk material."
        else:
            key = material_name.casefold()
            if key not in materials:
                materials[key] = material_from_hfss(hfss, material_name, key in accepted_metals)
            entry["material"] = key
            if materials[key]["kind"] == "unsupported":
                entry["material_reason"] = materials[key]["reason"]
            elif materials[key]["kind"] == "isotropic_dielectric" and representation != "solid":
                entry["material_reason"] = "Dielectric sheet has no volume region to assign."
        if "material_reason" in entry:
            warn("material_manual", f"{name}: {entry['material_reason']}", "manual")
        if surface_name.casefold() in thermal_surfaces:
            entry["thermal_surface_review"] = thermal_surfaces[surface_name.casefold()]
            warn("thermal_surface_metadata", f"{name}: {surface_name} recorded as thermal-only by the operator.")
        operations = config["motions"].get(name, [])
        entry["history"], entry["history_variables"] = history_inventory(obj, nominal, warn, operations)
        entry["motion"] = operations
        if operations:
            try:
                entry["feko_motion"] = motion_plan(operations, target_lookup, reference_lookup, LENGTHS[unit])
            except BridgeError as exc:
                raise BridgeError(f"{name}: {exc}") from exc
        path, protocol = export_geometry(hfss, name, cad_label, geometry, config, warn)
        if path is None:
            entry.update(status="missing", reason="No acceptable geometry file")
            warn("missing_geometry", f"{name}: no acceptable CAD file was produced.", "manual")
            continue
        relative = "geometry/" + path.name
        entry.update(status="exported", geometry_file=relative, geometry_format=protocol,
                     export_units="embedded CAD units",
                     expected_parts=1)
        integrity[relative] = {"size": path.stat().st_size, "sha256": file_hash(path)}

    if not integrity:
        raise BridgeError("No objects were exported. Review the warnings and your object exclusions.")
    poses = []
    exported_names = [entry["source_name"] for entry in objects if entry["status"] == "exported"]
    moving = [name for name in exported_names if name in config["motions"]]
    if moving and len(config["validation_poses"]) < 3:
        warn("motion_poses_unverified", "Indicate at least three HFSS validation poses for the annotated motion.",
             "manual")
    changed = set(config["reference_overrides"]) | {n for p in config["validation_poses"] for n in p["overrides"]}
    for pose in config["validation_poses"]:
        overrides = pose["overrides"]
        set_variables(hfss, {name: nominal[name]["expression"] for name in changed if name in nominal}, nominal)
        set_variables(hfss, overrides, nominal)
        measured = get_variables(hfss, warn)
        values = {}
        for name in overrides:
            if name not in target_lookup or name in config["freeze_variables"]:
                raise BridgeError(f"Validation override requires editable CADFEKO variable {name!r}")
            entry = measured[name]
            dimension, scale = UNITS[entry["unit"]]
            if dimension != target_lookup[name]["dimension"] or not finite(entry["evaluated"]):
                raise BridgeError(f"Invalid validation value for {name!r}")
            values[target_lookup[name]["label"]] = entry["evaluated"] * scale
        if set(hfss.modeler.object_names) != names:
            raise BridgeError(f"HFSS object names changed at {pose['name']}; review non-rigid geometry.")
        poses.append({"name": pose["name"], "variable_values": values,
                      "hfss_bounds": {name: bounding_box(hfss.modeler[name]) for name in exported_names},
                      "hfss_face_centres": {name: face_centres(hfss.modeler[name]) for name in moving}})

    if file_hash(config["project"]) != source_hash:
        raise BridgeError("Source file changed externally during the run; bundle was not published.")
    source = {"application": "HFSS", "project": config["project"].name, "sha256": source_hash,
              "design": hfss.design_name, "model_units": unit, "metres_per_unit": LENGTHS[unit],
              "solution_type": hfss.solution_type, "aedt_version": config["aedt_version"]}
    manifest = {"schema_version": SCHEMA, "source": source, "reference_state": reference,
                "variables": nominal, "feko_variables": target_plan, "features": features,
                "materials": materials, "objects": objects, "validation_poses": poses, "warnings": warnings}
    if config.get("simulation"):
        from hfss_em import compile_setup

        if poses:
            set_variables(hfss, {name: reference[name]["expression"] for name in changed}, nominal)
        compile_setup(config["project"], manifest, hfss, config["simulation"])
    write_json(bundle / "geometry-integrity.json", integrity)
    write_json(bundle / "model.json", manifest)
    LOG.info("Published %s from scratch copy %s", bundle / "model.json", scratch)
    return any(item["severity"] == "manual" for item in manifest["warnings"])


def run_export(config, out):
    try:
        from pyaedt import Hfss, settings
    except ImportError as exc:
        raise BridgeError(f"PyAEDT could not load. Use the workspace environment in README.md: {exc}") from exc
    out.mkdir(parents=True, exist_ok=False)
    scratch_root = ROOT / "scratch"
    scratch_root.mkdir(exist_ok=True)
    session = Path(tempfile.mkdtemp(prefix="hfss-", dir=scratch_root))
    source = config["project"]
    digest = file_hash(source)
    copy = session / source.name
    shutil.copyfile(source, copy)
    if file_hash(copy) != digest:
        raise BridgeError("Scratch copy differs from the source baseline")
    handler = logging.FileHandler(out / "export.log", mode="x", encoding="utf-8")
    LOG.addHandler(handler)
    previous_directory = Path.cwd()
    try:
        os.chdir(session)
        settings.enable_global_log_file = False
        LOG.info("Source SHA-256 %s. Opening scratch copy %s", digest, copy)
        hfss = Hfss(projectname=str(copy), designname=config["design"], specified_version=config["aedt_version"],
                    new_desktop_session=True, non_graphical=True, close_on_exit=True)
        try:
            if (Path(hfss.project_file).resolve() != copy.resolve() or hfss.design_name != config["design"]
                    or hfss.design_type != "HFSS"):
                raise BridgeError("AEDT did not select the requested HFSS design in the scratch copy")
            return export_bundle(hfss, config, out, digest, copy)
        finally:
            hfss.release_desktop(close_projects=True, close_desktop=True)
    except Exception:
        LOG.exception("Export failed")
        raise
    finally:
        os.chdir(previous_directory)
        LOG.removeHandler(handler)
        handler.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--design")
    parser.add_argument("--out", type=Path, default=ROOT / "export" / "run")
    parser.add_argument("--format", choices=("parasolid", "step"))
    parser.add_argument("--allow-other-step-protocols", action="store_true",
                        help="Explicitly accept recognized STEP AP203 or AP214 output from AEDT")
    parser.add_argument("--dry-run", action="store_true", help="Read and print the plan without opening HFSS")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")
    try:
        config, designs = resolve_config(args)
        out = args.out.resolve()
        if not out.is_relative_to(ROOT) or out.is_relative_to(ROOT / "inputs"):
            raise BridgeError("Choose a fresh export directory inside the workspace and outside inputs.")
        if out.exists():
            raise BridgeError(f"Choose a new --out directory; this one exists: {out}")
        if args.dry_run:
            print(json.dumps({**config, "project": str(config["project"]), "output": str(out),
                              "detected_designs": designs}, indent=2))
            return 0
        return 2 if run_export(config, out) else 0
    except (BridgeError, OSError, KeyError, TypeError, RuntimeError) as exc:
        print(f"Export stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
