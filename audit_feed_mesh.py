"""Audit the four feed junctions and the ground interface from a CADFEKO NASTRAN mesh."""
import argparse
import math
from pathlib import Path

from bridge import BridgeError, read_json, write_json


def read_mesh(path):
    lines = path.read_text(encoding="ascii").splitlines()
    nodes, triangles, wires = {}, [], []
    for index, line in enumerate(lines):
        if line.startswith("GRID*"):
            nodes[int(line[8:24])] = tuple(map(float, (line[40:56], line[56:72], lines[index + 1][8:24])))
        elif line.startswith(("CTRIA3", "CTRIA6")):
            triangles.append(tuple(int(line[start:start + 8]) for start in (24, 32, 40)))
        elif line.startswith(("CBAR", "CBEAM")):
            wires.append(tuple(int(line[start:start + 8]) for start in (24, 32)))
    if not nodes or not triangles or not wires:
        raise BridgeError("Expected CADFEKO large-field NASTRAN nodes, surface triangles and wire segments")
    return nodes, triangles, wires


def audit(mesh, manifest):
    nodes, triangles, wires = mesh
    simulation = manifest["simulation"]
    triangle_nodes = {node for triangle in triangles for node in triangle}
    tolerance = 1e-9
    row_list = []
    for port in simulation["ports"]:
        shell, pin = port["shell_point_m"], port["pin_point_m"]
        found = [wire for wire in wires if math.dist(nodes[wire[0]], shell) < tolerance
                 and math.dist(nodes[wire[1]], pin) < tolerance]
        if len(found) != 1 or not set(found[0]) <= triangle_nodes:
            raise BridgeError(f"{port['source_name']}: expected a shell-to-pin segment sharing both surface nodes")
        row_list.append({"port": port["source_name"], "shell_node_id": found[0][0], "pin_node_id": found[0][1],
                         "both_endpoints_share_surface_mesh_nodes": True})
    if len(wires) != len(row_list):
        raise BridgeError("Unexpected additional segments in the LuSEE feed mesh")
    ground_z = simulation["ground"]["elevation_m"]
    dielectric_bounds = {}
    for row in manifest["objects"]:
        material = manifest["materials"].get(row.get("material"))
        if (row["status"] == "exported" and not row.get("reference_only_reason") and not row.get("motion")
                and material and material["kind"] == "isotropic_dielectric"):
            bounds = row["reference_bbox"]
            if bounds[2] - tolerance <= ground_z <= bounds[5] + tolerance:
                dielectric_bounds[row["source_name"]] = bounds
    by_dielectric_object, coplanar, unclassified = {}, 0, 0
    for triangle in triangles:
        points = [nodes[i] for i in triangle]
        if any(abs(point[2] - ground_z) >= tolerance for point in points):
            continue
        coplanar += 1
        owners = [name for name, box in dielectric_bounds.items()
                  if all(box[i] - tolerance <= point[i] <= box[i + 3] + tolerance
                         for point in points for i in (0, 1))]
        if len(owners) == 1:
            name = owners[0]
            by_dielectric_object[name] = by_dielectric_object.get(name, 0) + 1
        else:
            unclassified += 1
    return {"ports": row_list, "ground_elevation_m": ground_z, "coplanar_ground_triangles": coplanar,
            "coplanar_triangles_by_dielectric_bounds": by_dielectric_object,
            "unclassified_coplanar_triangles": unclassified,
            "surface_triangles": len(triangles), "wire_segments": len(wires)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("nastran_mesh", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        results = audit(read_mesh(args.nastran_mesh), read_json(args.manifest))
        write_json(args.out, results)
        print(f"Verified shared surface nodes for {len(results['ports'])} shell-to-pin wire ports.")
        print(f"Triangles lying on the ground interface: {results['coplanar_ground_triangles']}.")
    except (OSError, ValueError, KeyError, IndexError) as exc:
        parser.exit(1, f"Mesh audit failed: {exc}\n")
