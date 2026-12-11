"""Check a bridge bundle and optionally a CADFEKO import report."""
import argparse
import json
import math
import sys
from pathlib import Path
from validate_em import compare_simulation, validate_simulation

from bridge import (BridgeError, FALLBACK_SCHEMAS, LENGTHS, SCHEMA, UNITS, file_hash, finite,
                    geometry_path, label, motion_plan, read_json, step_protocol, variable_plan)


def require(condition, message):
    if not condition:
        raise BridgeError(message)


def valid_box(box):
    return (isinstance(box, list) and len(box) == 6 and all(map(finite, box))
            and all(a <= b for a, b in zip(box, box[3:])))


def valid_point(point):
    return isinstance(point, list) and len(point) == 3 and all(map(finite, point))


def noncollinear(points):
    origin = points[0]
    vectors = [tuple(a - b for a, b in zip(point, origin)) for point in points[1:]]
    longest = max(vectors, key=lambda vector: math.hypot(*vector))
    x, y, z = longest
    limit = math.hypot(*longest) ** 2 * 1e-10
    return any(math.hypot(y*w - z*v, z*u - x*w, x*v - y*u) > limit for u, v, w in vectors)


def validate_bundle(path):
    manifest = read_json(path)
    require(manifest["schema_version"] == SCHEMA, "Unsupported schema_version")
    unit = manifest["source"]["model_units"]
    scale = manifest["source"]["metres_per_unit"]
    require(unit in LENGTHS and scale == LENGTHS[unit], "Model units and scale do not agree")
    warnings = manifest["warnings"]
    for warning in warnings:
        require(warning["severity"] in ("warning", "manual") and bool(warning["message"]),
                "Invalid warning entry")
    variables = manifest["variables"]
    for name, entry in variables.items():
        require(entry["scope"] == ("project" if name.startswith("$") else "design")
                and isinstance(entry["expression"], str), f"Invalid variable record for {name}")
    frozen = [item["source_name"] for item in manifest["feko_variables"] if item["frozen"]]
    plan, unsupported = variable_plan(variables, frozen)
    require(plan == manifest["feko_variables"], "CADFEKO variable plan differs from declared variables")
    for name in unsupported:
        require(any(item["code"] == "variable_untranslated" and item["message"].startswith(name + ":")
                    for item in warnings), f"Unreported unsupported variable {name}")
    target = {item["source_name"]: item for item in plan}
    reference = {}
    for name, entry in manifest["reference_state"].items():
        if entry["unit"] in UNITS and finite(entry["evaluated"]):
            dimension, factor = UNITS[entry["unit"]]
            reference[name] = {"dimension": dimension, "value": entry["evaluated"] * factor}

    integrity = read_json(path.with_name("geometry-integrity.json"))
    files, names, exported, moving = set(), set(), set(), set()
    materials = manifest["materials"]
    for entry in manifest["objects"]:
        name = entry["source_name"]
        require(name not in names, f"Duplicate object {name}")
        names.add(name)
        require(entry["label"] == label(name), f"Invalid CAD label for {name}")
        if entry["status"] in ("excluded", "missing"):
            require(bool(entry.get("reason")), f"Missing status reason for {name}")
            require(any(w["message"].startswith(name + ":") for w in warnings),
                    f"Unreported {entry['status']} object {name}")
            continue
        require(entry["status"] == "exported", f"Unknown object status for {name}")
        exported.add(name)
        relative = entry["geometry_file"]
        geometry = geometry_path(path, relative)
        require(geometry.stem == entry["label"] and relative not in files, f"Invalid CAD mapping for {name}")
        files.add(relative)
        require(geometry.is_file() and geometry.stat().st_size > 0, f"Missing or empty geometry {relative}")
        record = integrity[relative]
        require(geometry.stat().st_size == record["size"] and file_hash(geometry) == record["sha256"],
                f"Geometry hash or size mismatch: {relative}")
        protocol = entry["geometry_format"]
        if geometry.suffix == ".step":
            require(protocol in FALLBACK_SCHEMAS and step_protocol(geometry) == protocol,
                    f"Unexpected STEP protocol in {relative}")
        else:
            require(protocol == "Parasolid", f"Expected Parasolid metadata for {relative}")
            with geometry.open("rb") as handle:
                require(b"**PARASOLID" in handle.read(512), f"Missing Parasolid text header in {relative}")
        require(valid_box(entry["reference_bbox"]), f"Invalid reference bounds for {name}")
        require(type(entry["expected_parts"]) is int and entry["expected_parts"] == 1
                and type(entry["source_face_count"]) is int and entry["source_face_count"] >= 1
                and entry["representation"] in ("solid", "sheet"), f"Invalid topology record for {name}")
        if entry.get("reference_only_reason"):
            require(not entry.get("material_reason") and not entry.get("material")
                    and any(w["code"] == "reference_only" and w["message"].startswith(name + ":")
                            for w in warnings), f"Invalid inactive reference metadata on {name}")
        elif entry.get("material_reason"):
            require(any(w["code"] == "material_manual" and w["message"].startswith(name + ":")
                        for w in warnings), f"Unreported manual material for {name}")
        else:
            material = materials[entry["material"]]
            kind = material["kind"]
            require(kind in ("pec", "surface_metal", "isotropic_dielectric"),
                    f"Unsupported material without a manual reason on {name}")
            if kind == "surface_metal":
                sigma = material["conductivity_S_m"]
                mu = material["mu_r"]
                loss = material["magnetic_loss"]
                require(all(map(finite, (sigma, mu, loss))) and sigma > 0 and mu > 0 and loss >= 0,
                        f"Invalid surface metal on {name}")
            if kind == "isotropic_dielectric":
                epsilon = material["epsilon_r"]
                loss = material["loss_tangent"]
                sigma = material["conductivity_S_m"]
                require(entry["representation"] == "solid" and all(map(finite, (epsilon, loss, sigma)))
                        and epsilon > 1 and loss >= 0 and sigma >= 0 and (loss == 0 or sigma == 0),
                        f"Invalid dielectric values or representation on {name}")
        require(entry.get("feko_motion", []) == motion_plan(entry["motion"], target, reference, scale),
                f"Motion plan differs from declared transforms on {name}")
        if entry["motion"]:
            moving.add(name)
    require(bool(exported) and files == integrity.keys(), "Incorrect geometry integrity file list")
    editable = {item["label"] for item in plan if not item["frozen"]}
    sample_names = set()
    for pose in manifest["validation_poses"]:
        require(pose["name"] not in sample_names, "Duplicate validation pose")
        sample_names.add(pose["name"])
        require(pose["variable_values"].keys() <= editable and all(map(finite, pose["variable_values"].values())),
                f"Invalid variable overrides for {pose['name']}")
        require(pose["hfss_bounds"].keys() == exported and all(map(valid_box, pose["hfss_bounds"].values())),
                f"Invalid HFSS measurements for {pose['name']}")
        centres = pose["hfss_face_centres"]
        require(centres.keys() == moving, f"Missing moving-object face centres for {pose['name']}")
        for name, points in centres.items():
            require(isinstance(points, list) and len(points) >= 3 and all(map(valid_point, points))
                    and noncollinear(points), f"Insufficient independent face centres on {name}")
    validate_simulation(manifest)
    return manifest


def compare_report(manifest, report, tolerance_metres):
    require(report["status"] == "saved", report.get("error", "CADFEKO import failed"))
    compare_simulation(manifest, report)
    require(report["model_units"] == manifest["source"]["model_units"], "CADFEKO reported wrong model units")
    tolerance = tolerance_metres / manifest["source"]["metres_per_unit"]

    def match_box(actual, expected, context):
        require(valid_box(actual) and valid_box(expected), f"{context}: missing or invalid bounds")
        require(all(math.isclose(a, b, abs_tol=tolerance, rel_tol=1e-9) for a, b in zip(actual, expected)),
                f"{context}: CADFEKO bounds {actual} differ from HFSS bounds {expected}")

    observed = {row["source_name"]: row for row in report["objects"]}
    require(len(observed) == len(report["objects"]) == len(manifest["objects"]),
            "CADFEKO object audit count differs from manifest")
    for entry in manifest["objects"]:
        name = entry["source_name"]
        actual = observed[name]
        if entry["status"] != "exported":
            require(actual["status"] == entry["status"], f"Unexpected CADFEKO status for {name}")
            continue
        require(actual["status"] == "imported" and actual["label"] == entry["label"]
                and actual["part_count"] == entry["expected_parts"]
                and actual["face_count"] == entry["source_face_count"], f"CAD topology audit failed for {name}")
        match_box(actual["reference_bbox"], entry["reference_bbox"], f"{name} export reference")
        require(actual["transform_count"] == len(entry.get("feko_motion", [])),
                f"Transform count differs for {name}")
        assignment = actual["material"]
        if entry.get("reference_only_reason"):
            require(actual.get("included") is False and assignment["status"] == "reference_only",
                    f"CADFEKO did not exclude reference geometry from simulation on {name}")
        elif entry.get("material_reason"):
            require(assignment["status"] == "manual", f"Missing manual material status on {name}")
        else:
            kind = manifest["materials"][entry["material"]]["kind"]
            count_key = "region_count" if kind == "isotropic_dielectric" else "face_count"
            require(assignment["status"] == "assigned" and assignment["kind"] == kind
                    and assignment["count"] == actual[count_key] and assignment["count"] > 0,
                    f"Material assignment audit failed for {name}")
            material = manifest["materials"][entry["material"]]
            for key in ("epsilon_r", "loss_tangent", "conductivity_S_m", "mu_r", "magnetic_loss", "thickness_m"):
                if key in material:
                    require(math.isclose(assignment[key], material[key], abs_tol=0, rel_tol=1e-9),
                            f"Material {key} readback differs on {name}")
    actual_variables = {row["source_name"]: row for row in report["variables"]}
    require(len(actual_variables) == len(report["variables"]) == len(manifest["feko_variables"]),
            "CADFEKO variable audit count differs from manifest")
    for item in manifest["feko_variables"]:
        actual = actual_variables[item["source_name"]]
        require(actual["label"] == item["label"] and actual["expression"] == item["expression"]
                and math.isclose(actual["evaluated"], item["value"], abs_tol=0, rel_tol=1e-9),
                f"CADFEKO variable audit failed for {item['source_name']}")
    expected_poses = manifest["validation_poses"]
    require(len(report["poses"]) == len(expected_poses), "CADFEKO pose count differs from HFSS")
    for pose, result in zip(expected_poses, report["poses"]):
        require(result["name"] == pose["name"] and result["feko_bounds"].keys() == pose["hfss_bounds"].keys(),
                "CADFEKO pose audit does not match the manifest")
        expected_centres = pose["hfss_face_centres"]
        observed_centres = result["feko_face_centres"]
        require(set(observed_centres) == expected_centres.keys(), "CADFEKO pose centre audit differs from HFSS")
        for name, box in pose["hfss_bounds"].items():
            context = f"{pose['name']} {name}"
            bounds = result["feko_bounds"][name]
            if name not in expected_centres:
                match_box(bounds, box, context)
                continue
            require(valid_box(bounds) and all(bounds[i] <= box[i] + tolerance and
                    bounds[i + 3] >= box[i + 3] - tolerance for i in range(3)),
                    f"{context}: FEKO enclosing box does not contain the HFSS bounds")
            unmatched = list(observed_centres[name])
            require(all(map(valid_point, unmatched)), f"{context}: invalid CADFEKO face centres")
            for point in expected_centres[name]:
                match = next((q for q in unmatched if all(math.isclose(a, b, abs_tol=tolerance, rel_tol=1e-9)
                              for a, b in zip(point, q))), None)
                require(match is not None, f"{context}: missing CADFEKO face centre {point}")
                unmatched.remove(match)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--feko-report", type=Path)
    parser.add_argument("--compare", type=Path, help="Second independently exported manifest")
    parser.add_argument("--tolerance-metres", type=float, default=1e-6)
    args = parser.parse_args()
    try:
        require(finite(args.tolerance_metres) and args.tolerance_metres > 0, "Tolerance must be positive")
        manifest = validate_bundle(args.manifest)
        if args.compare:
            second = validate_bundle(args.compare)
            require(manifest == second, "The two manifests differ")
            print("Reproducibility check passed for the two manifests and their referenced CAD payloads.")
        if args.feko_report:
            compare_report(manifest, read_json(args.feko_report), args.tolerance_metres)
            print(f"CADFEKO audit passed for {len(manifest['validation_poses'])} measured pose(s).")
        manual = [w for w in manifest["warnings"] if w["severity"] == "manual"]
        for item in manifest["warnings"]:
            print(f"{item['severity'].upper()} {item['code']}: {item['message']}")
        print(f"Static validation passed with {len(manual)} manual item(s).")
        return 2 if manual else 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Validation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
