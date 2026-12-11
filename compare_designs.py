"""Compare evaluated HFSS geometry between designs in an isolated project copy."""
import argparse
import json
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

from bridge import BridgeError, file_hash, write_json
from hfss_export import ROOT, file_designs

TOLERANCE_METRES = 1e-8
GROUPS = ("Solids", "Sheets", "Lines", "Unclassified")


def inspect_design(hfss, name, detail_exclusions):
    hfss.set_active_design(name)
    modeler = hfss.modeler
    if hfss.design_name != name or modeler.model_units not in ("m", "meter"):
        raise BridgeError(f"Didn't find {name} with the expected metre model units")
    editor = modeler.oeditor
    if not modeler.set_working_coordinate_system("Global"):
        raise BridgeError(f"Could not select global coordinates for {name}")
    groups = {name: set(editor.GetObjectsInGroup(name) or []) for name in GROUPS}
    objects = {}
    for group in GROUPS:
        for object_name in sorted(groups[group]):
            obj = modeler[object_name]
            bounds = list(obj.bounding_box) if group != "Unclassified" else None
            item = {
                "kind": group,
                "model": obj.model,
                "material": obj.material_name,
                "bounds_m": bounds,
            }
            if group != "Unclassified":
                face_ids = [int(value) for value in editor.GetFaceIDs(object_name)]
                vertex_ids = [int(value) for value in editor.GetVertexIDsFromObject(object_name)]
                item.update(face_count=len(face_ids), vertex_count=len(vertex_ids),
                            edge_count=len(editor.GetEdgeIDsFromObject(object_name)))
                if object_name not in detail_exclusions and obj.model:
                    item["face_areas_m2"] = sorted(float(editor.GetFaceArea(face)) for face in face_ids)
                    item["vertices_m"] = sorted([float(x) for x in editor.GetVertexPosition(vertex)]
                                               for vertex in vertex_ids)
                    if group == "Solids":
                        item["volume_m3"] = float(editor.GetObjectVolume(object_name))
            objects[object_name] = item
    boundary_names = {item.name: item.type for item in hfss.boundaries}
    print(f"{name}: measured {len(objects)} objects", flush=True)
    return {"objects": objects, "boundary_types": boundary_names}


def deltas(reference, test):
    close = lambda a, b: math.isclose(a, b, abs_tol=TOLERANCE_METRES, rel_tol=0)
    differences = {}
    for name in sorted(reference.keys() | test.keys()):
        if name not in reference or name not in test:
            differences[name] = ["object membership"]
            continue
        original, other = reference[name], test[name]
        changed = [key for key in ("kind", "model", "face_count", "vertex_count", "edge_count")
                   if original.get(key) != other.get(key)]
        first, second = original["bounds_m"], other["bounds_m"]
        if ((first is None) != (second is None)
                or (first is not None and second is not None and not all(map(close, first, second)))):
            changed.append("global bounds")
        first, second = original.get("vertices_m", []), other.get("vertices_m", [])
        canonical = lambda points: sorted({tuple(round(c / TOLERANCE_METRES) for c in p) for p in points})
        if len(first) != len(second) or canonical(first) != canonical(second):
            changed.append("vertex positions")
        first, second = original.get("face_areas_m2", []), other.get("face_areas_m2", [])
        if len(first) != len(second) or not all(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
                                                for a, b in zip(first, second)):
            changed.append("face areas")
        if not math.isclose(original.get("volume_m3", 0), other.get("volume_m3", 0),
                            rel_tol=1e-9, abs_tol=1e-12):
            changed.append("volume")
        if original["material"] != other["material"]:
            changed.append("bulk material")
        if changed:
            differences[name] = changed
    return differences


def compare(project, out, reference, exclusions):
    from pyaedt import Hfss, settings

    if out.exists() or not out.is_relative_to(ROOT) or out.is_relative_to(ROOT / "inputs"):
        raise BridgeError("Choose a fresh audit path inside the workspace and outside inputs")
    names = file_designs(project)
    if len(names) < 2 or reference not in names:
        raise BridgeError("Supply a project with at least two HFSS designs and name its reference")
    source_hash = file_hash(project)
    out.parent.mkdir(parents=True, exist_ok=True)
    scratch_root = ROOT / "scratch"
    scratch_root.mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="design-audit-", dir=scratch_root))
    copy = scratch / project.name
    shutil.copyfile(project, copy)
    if file_hash(copy) != source_hash:
        raise BridgeError("Scratch copy did not match the original project")
    previous = Path.cwd()
    os.chdir(scratch)
    try:
        settings.enable_global_log_file = False
        hfss = Hfss(projectname=str(copy), designname=reference, specified_version="2023.2",
                    new_desktop_session=True, non_graphical=True, close_on_exit=True)
        try:
            if Path(hfss.project_file).resolve() != copy.resolve():
                raise BridgeError("AEDT did not open the requested scratch project")
            measured = {name: inspect_design(hfss, name, exclusions) for name in names}
        finally:
            hfss.release_desktop(close_projects=True, close_desktop=True)
    finally:
        os.chdir(previous)
    if file_hash(project) != source_hash:
        raise BridgeError("Source project digest changed during the audit")
    baseline = measured[reference]["objects"]
    if exclusions - baseline.keys():
        raise BridgeError(f"Unknown comparison exclusions: {sorted(exclusions - baseline.keys())}")
    differences = {name: deltas(baseline, row["objects"]) for name, row in measured.items()}
    physical_differences = {name: {obj: fields for obj, fields in entries.items() if obj not in exclusions}
                            for name, entries in differences.items()}
    write_json(out, {"source_sha256": source_hash, "reference_design": reference,
                     "coordinate_tolerance_m": TOLERANCE_METRES, "compared_designs": measured,
                     "enclosure_objects": sorted(exclusions), "differences": differences,
                     "retained_object_differences": physical_differences})
    print(json.dumps(physical_differences, indent=2))
    return 2 if any(physical_differences.values()) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--ignore-enclosure", action="append", default=[])
    parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        sys.exit(compare(arguments.project.resolve(), arguments.out.resolve(), arguments.reference,
                         set(arguments.ignore_enclosure)))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Design audit stopped: {exc}\n")
