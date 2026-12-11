"""Compile a supported HFSS terminal setup against an audited geometry bundle."""
import argparse
import copy
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from bridge import BridgeError, LENGTHS, file_hash, geometry_path, material_record, read_json, write_json

CONTACT_TOLERANCE_M = 1e-8
C0_M_S = 299792458
DEFAULT_CLEARANCE_M = 0.0005
VACUUM_PROPERTIES = {"epsilon_r": 1, "mu_r": 1, "loss_tangent": 0, "magnetic_loss": 0,
                     "conductivity_S_m": 0}
FREQUENCIES = {"Hz": 1, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9}
DIMENSIONED = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([\w]*)")
FIELD_NAMES = {"epsilon_r": "permittivity", "loss_tangent": "dielectric_loss_tangent",
               "mu_r": "permeability", "magnetic_loss": "magnetic_loss_tangent",
               "conductivity_S_m": "conductivity"}


def require(condition, message):
    if not condition:
        raise BridgeError(message)


def quantity(value, units):
    match = DIMENSIONED.fullmatch(str(value).strip())
    require(match and match[2] in units, f"Unsupported unit or expression {value!r}")
    result = float(match[1]) * units[match[2]]
    require(math.isfinite(result), f"Nonfinite value {value!r}")
    return result


def read_setup(project, design_name):
    # PyAEDT decodes the saved setup tree but keeps only one repeated SourceEntry.
    from pyaedt.generic.LoadAEDTFile import load_entire_aedt_file

    root = load_entire_aedt_file(str(project))["AnsoftProject"]
    designs = root["HFSSModel"]
    if isinstance(designs, dict):
        designs = [designs]
    design = next((item for item in designs if item["Name"] == design_name), None)
    require(design is not None, f"HFSS setup not found: {design_name}")
    text = project.read_bytes().decode("latin-1")
    for block in re.split(r"(?m)^\t\$begin 'HFSSModel'\s*$", text)[1:]:
        name = re.search(r"(?m)^\t\tName='([^']+)'", block)
        if not name or name[1] != design_name:
            continue
        solutions = re.search(r"(?ms)^\t\t\$begin 'Solutions'\s*$(.*?)^\t\t\$end 'Solutions'\s*$", block)
        require(solutions, "Saved HFSS Solutions block is absent")
        entries = []
        for row in re.findall(r"(?m)^[ \t]*SourceEntry\(([^\r\n]*)\)[ \t]*$", solutions[1]):
            entry = {}
            for value in row.split(","):
                key, field = value.strip().split("=", 1)
                entry[key] = field.strip().strip("'")
            entries.append(entry)
        return root, design, entries
    raise BridgeError(f"Cannot read saved source entries for {design_name}")


def sweep_plan(design, option):
    setup = design["AnalysisSetup"]["SolveSetups"][option["setup"]]
    sweep = setup["Sweeps"][option["sweep"]]
    require(setup["IsEnabled"] and sweep["IsEnabled"] and sweep["Type"] == "Discrete"
            and sweep["RangeType"] == "LinearStep", "Only an enabled discrete linear-step sweep is supported")
    require(not sweep.get("SweepRanges"), "HFSS sweep contains additional subranges")
    start, stop, step = (quantity(sweep[key], FREQUENCIES)
                         for key in ("RangeStart", "RangeEnd", "RangeStep"))
    require(0 < start <= stop and step > 0, "Invalid frequency range")
    intervals = (stop - start) / step
    require(math.isclose(intervals, round(intervals), rel_tol=0, abs_tol=1e-8),
            "Sweep endpoints do not lie on a uniform grid")
    return {"start_hz": start, "stop_hz": stop, "step_hz": step, "count": round(intervals) + 1,
            "source_setup": option["setup"], "source_sweep": option["sweep"],
            "adaptive_frequency_hz": quantity(setup["Frequency"], FREQUENCIES),
            "source_solver": setup["DrivenSolverType"], "source_setup_properties": setup}


def material_properties(root, name, band):
    if name.casefold() in {"vacuum", "air", "free space"} and name not in root["Definitions"]["Materials"]:
        return VACUUM_PROPERTIES.copy(), {}
    definition = root["Definitions"]["Materials"][name]
    require(definition["CoordinateSystemType"] == "Cartesian" and not definition.get("ModifierData"),
            f"{name}: anisotropy or modifiers require a separate translation")
    datasets = root["ProjectDatasets"]["DatasetDefinitions"]
    numeric, originals = {}, {}
    for key, field in FIELD_NAMES.items():
        token = definition.get(field, VACUUM_PROPERTIES[key])
        originals[field] = {"expression": token}
        match = re.fullmatch(r"pwl\((\$[\w]+),\s*Freq\)", str(token), flags=re.I)
        if not match:
            numeric[key] = quantity(token, {"": 1})
            continue
        data = datasets[match[1]]["Coordinates"]
        points = data["Points"]
        require(len(points) >= 4 and len(points) % 2 == 0, f"{name}: malformed {field} frequency data")
        x = [float(v) for v in points[::2]]
        y = [float(v) for v in points[1::2]]
        factor = FREQUENCIES.get(data["DimUnits"][0] or "Hz")
        require(factor and x[0] * factor <= band["start_hz"] <= band["stop_hz"] <= x[-1] * factor,
                f"{name}: {field} does not cover the sweep")
        require(all(math.isfinite(v) for v in x + y) and all(a < b for a, b in zip(x, x[1:])),
                f"{name}: invalid {field} frequency data")
        require(len(set(y)) == 1, f"{name}: nonconstant {field} frequency table needs native tabulated media support")
        numeric[key] = y[0]
        originals[field]["dataset"] = {"name": match[1], "frequency_hz": [v * factor for v in x], "values": y}
    return numeric, originals


def vertex_positions(editor, ids):
    return [[float(value) for value in editor.GetVertexPosition(int(identifier))] for identifier in ids]


def substrate_layers(root, source_layers, band, nominal_m):
    require(math.isfinite(nominal_m) and 0 < nominal_m < min(0.001, C0_M_S / band["stop_hz"]),
            "The nominal ground clearance must be positive, under 1 mm and below the shortest free-space wavelength")
    layers, removed_pec = [], []
    for index in range(1, len(source_layers) + 1):
        layer = source_layers[f"Layer{index}"]
        bottom = index == len(source_layers)
        name = layer.get("Material", "")
        termination = layer.get("LayerType")
        if name.casefold() == "pec" or (bottom and termination in (2, "PerfectE")):
            removed_pec.append({"index": index, "source": layer})
            if bottom:
                # The removed termination defines no medium below it.
                layers.append({"source_name": "vacuum", "half_space": True, "thickness_m": None,
                               "properties": VACUUM_PROPERTIES.copy(), "source_properties": {}})
            continue
        require((bottom and termination in (1, "Infinite")) or
                (not bottom and termination is None), f"Unsupported HFSS ground termination at layer {index}")
        material, originals = material_properties(root, name, band)
        record = material_record(name, {**material, "coordinate_model": "Cartesian", "modifiers": {}})
        require(record["kind"] == "isotropic_dielectric" or material == VACUUM_PROPERTIES,
                f"Unsupported ground material {name}")
        thickness = None if bottom else quantity(layer["Thickness"], LENGTHS)
        require(bottom or thickness > 0, f"Invalid thickness at layer {index}")
        layers.append({"source_name": name, "properties": material,
                       "source_properties": originals, "thickness_m": thickness,
                       "source_raw_thickness": layer.get("Thickness"), "half_space": bottom})
    require(layers, "No ground medium remains after removing PEC")
    cap = None
    if not layers[0]["half_space"] and layers[0]["properties"] == VACUUM_PROPERTIES:
        cap = layers.pop(0)
    require(layers and layers[-1]["half_space"] and any(layer["properties"] != VACUUM_PROPERTIES for layer in layers),
            "No physical layered dielectric remains after removing the top vacuum layer and PEC")
    return layers, cap["thickness_m"] if cap else nominal_m, cap, removed_pec


def ground_plan(root, boundaries, hfss, option, band):
    name = option["boundary"]
    boundary = boundaries[name]
    require(boundary["BoundType"] == "Layered Impedance" and boundary["InfGroundPlane"]
            and not boundary["IsTwoSided"] and quantity(boundary["Roughness"], LENGTHS) == 0
            and len(boundary["Faces"]) == 1, "Ground must be one smooth, one-sided infinite layered face")
    face = int(boundary["Faces"][0])
    editor = hfss.modeler.oeditor
    enclosure = option["face_object"]
    require(face in {int(item) for item in editor.GetFaceIDs(enclosure)}, "Ground face ownership differs")
    vertices = vertex_positions(editor, editor.GetVertexIDsFromFace(face))
    require(len(vertices) >= 3 and max(v[2] for v in vertices) - min(v[2] for v in vertices) <= CONTACT_TOLERANCE_M,
            "Ground face is not in a horizontal plane")
    elevation = vertices[0][2]
    require(abs(elevation - hfss.modeler[enclosure].bounding_box[2]) <= CONTACT_TOLERANCE_M,
            "Ground face does not sit at the HFSS enclosure bottom")
    layers, lift, cap, removed = substrate_layers(
        root, boundary["Layers"], band, option.get("nominal_clearance_m", DEFAULT_CLEARANCE_M))
    return {"source_boundary": name, "face_id": face, "elevation_m": elevation, "layers": layers,
            "model_lift_m": lift, "removed_vacuum_cap": cap, "removed_pec_layers": removed,
            "source_properties": boundary}


def contact_points(sheet, pin, shell, radial_axis):
    """Locate measured contact vertices on the same radial ray in the port plane."""
    spans = [max(axis) - min(axis) for axis in zip(*sheet)]
    normal_axes = [index for index, span in enumerate(spans) if span < CONTACT_TOLERANCE_M]
    require(len(normal_axes) == 1 and radial_axis in {0, 1, 2} - set(normal_axes),
            "Only an axis-aligned planar port and in-plane radial axis are supported")
    centre = [(min(axis) + max(axis)) / 2 for axis in zip(*sheet)]
    require(all(abs((min(axis) + max(axis)) / 2 - centre[i]) <= CONTACT_TOLERANCE_M
                for i, axis in enumerate(zip(*pin))), "Pin terminal and port sheet are not concentric")
    def positive_radius(points):
        return sorted(p[radial_axis] for p in points if p[radial_axis] > centre[radial_axis]
                      and all(abs(p[i] - centre[i]) <= CONTACT_TOLERANCE_M for i in range(3) if i != radial_axis))
    pin_radius = positive_radius(pin)
    shell_radius = positive_radius(shell)
    require(pin_radius and len(shell_radius) >= 2 and shell_radius[0] > pin_radius[-1] + CONTACT_TOLERANCE_M,
            "No verified pin-to-inner-shell gap on the selected ray")
    points = [centre.copy(), centre.copy()]
    points[0][radial_axis] = pin_radius[-1]
    points[1][radial_axis] = shell_radius[0]
    return centre, points


def coax_aperture(hfss, object_rows, sheet_vertices, centre, contacts, name):
    """Find the physical insulator end face whose two rims meet the pin and shell."""
    axis = next(i for i, values in enumerate(zip(*sheet_vertices)) if max(values) - min(values) < CONTACT_TOLERANCE_M)
    plane = centre[axis]
    radii = [math.dist(centre, point) for point in contacts]
    matched = []
    editor = hfss.modeler.oeditor
    for row in object_rows.values():
        if (row["status"] != "exported" or row.get("representation") != "solid"
                or row.get("reference_only_reason") or row.get("motion")):
            continue
        box = row["reference_bbox"]
        if (min(abs(box[axis] - plane), abs(box[axis + 3] - plane)) > CONTACT_TOLERANCE_M
                or any(not box[i] - CONTACT_TOLERANCE_M <= centre[i] <= box[i + 3] + CONTACT_TOLERANCE_M
                       for i in range(3))):
            continue
        part = hfss.modeler[row["source_name"]]
        for face in part.faces:
            vertices = vertex_positions(editor, editor.GetVertexIDsFromFace(face.id))
            if len(vertices) < 6 or any(abs(p[axis] - plane) > CONTACT_TOLERANCE_M for p in vertices):
                continue
            ring_counts = [sum(abs(math.dist(p, centre) - radius) <= CONTACT_TOLERANCE_M for p in vertices)
                           for radius in radii]
            if min(ring_counts) < 3 or sum(ring_counts) != len(vertices):
                continue
            if not all(any(math.dist(point, vertex) <= CONTACT_TOLERANCE_M for vertex in vertices)
                       for point in contacts):
                continue
            matched.append({"dielectric": row["source_name"], "face_id": face.id, "axis": axis,
                            "plane_m": plane, "face_area_m2": face.area, "inner_radius_m": radii[0],
                            "outer_radius_m": radii[1], "rim_vertex_counts": ring_counts})
    require(len(matched) == 1, f"{name}: could not identify one annular coax end face; candidates {matched}")
    return matched[0]


def lumped_contacts(modeler, face_id, conductors, object_rows, name):
    editor = modeler.oeditor
    midpoints = []
    for edge in editor.GetEdgeIDsFromFace(face_id):
        vertices = vertex_positions(editor, editor.GetVertexIDsFromEdge(int(edge)))
        require(len(vertices) == 2, f"{name}: lumped port needs two measured vertices per sheet edge")
        midpoints.append([(a + b) / 2 for a, b in zip(*vertices)])
    require(len(midpoints) == 4, f"{name}: lumped wire conversion requires a quadrilateral port sheet")
    contacts = []
    for conductor in conductors:
        bounds = object_rows[conductor]["reference_bbox"]
        candidates = [point for point in midpoints if
                      all(bounds[i] - CONTACT_TOLERANCE_M <= point[i] <= bounds[i + 3] + CONTACT_TOLERANCE_M
                          for i in range(3)) and modeler.get_faceid_from_position(point, conductor)]
        require(len(candidates) == 1, f"{name}: could not confirm a unique port-sheet edge on {conductor}")
        contacts.append(candidates[0])
    require(math.dist(*contacts) > CONTACT_TOLERANCE_M, f"{name}: lumped port contacts coincide")
    return contacts


def incident_excitation(solutions, entry, resistance):
    require(solutions["UseIncidentVoltage"] and not solutions["UseSpecifiedIncidentPower"],
            "Only saved incident-voltage sources without additional system-power normalization are supported")
    volts = quantity(entry["Magnitude"], {"V": 1})
    require(volts >= 0, "Incident voltage magnitude must be nonnegative")
    return volts, volts ** 2 / (2 * resistance)


def ports_plan(design, boundaries, sources, hfss, configured, object_rows):
    solutions = design["Solutions"]
    require(not solutions["IncludePortPostProcessing"] and solutions["FieldType"] == "NoIncidentWave",
            "Extra HFSS port postprocessing or field scaling needs manual review")
    editor = hfss.modeler.oeditor
    ports = []
    for option in configured:
        name, sheet, pin, shell = (option[key] for key in ("boundary", "sheet", "pin", "shell"))
        boundary = boundaries[name]
        kind = boundary["BoundType"]
        require(kind in {"Wave Port", "Lumped Port"} and
                (kind == "Wave Port" and boundary["WavePortType"] == "Terminal" and boundary["NumModes"] == 1
                 or kind == "Lumped Port" and boundary["LumpedPortType"] == "Terminal")
                and not boundary.get("DoDeembed")
                and len(boundary["Faces"]) == 1 and len(boundary["TerminalIDList"]) == 1,
                f"{name}: requires a single terminal wave or lumped port without de-embedding")
        terminal_id = boundary["TerminalIDList"][0]
        terminal = next(b for b in boundaries.values() if isinstance(b, dict) and b.get("ID") == terminal_id)
        require(terminal["BoundType"] == "Terminal" and terminal["ParentBndID"] == boundary["ID"],
                f"{name}: inconsistent terminal reference")
        faces = {part: {int(face) for face in editor.GetFaceIDs(part)} for part in (sheet, pin, shell)}
        port_face = int(boundary["Faces"][0])
        require(port_face in faces[sheet], f"{name}: source sheet does not own the port face")
        terminal_faces = set(map(int, terminal.get("Faces", [])))
        terminal_edges = set(map(int, terminal.get("Edges", [])))
        if kind == "Wave Port":
            require(len(terminal_faces) == 1 and terminal_faces <= faces[pin], f"{name}: the pin terminal face differs")
        else:
            pin_edges = {int(edge) for edge in editor.GetEdgeIDsFromObject(pin)}
            require((terminal_faces or terminal_edges) and terminal_faces <= faces[pin] and terminal_edges <= pin_edges,
                    f"{name}: the measured pin does not own its lumped terminal faces or edges")
        require(object_rows[sheet].get("reference_only_reason") and
                all(hfss.modeler[n].material_name.casefold() == "pec" for n in (pin, shell)),
                f"{name}: verified PEC contacts and an inactive port sheet are required")
        for other in boundaries.values():
            if isinstance(other, dict) and other.get("BoundType") not in (None, "Terminal", "Wave Port", "Lumped Port"):
                require(not faces[pin].intersection(other.get("Faces") or []) and
                        object_rows[pin]["source_id"] not in (other.get("Objects") or []),
                        f"{name}: an additional HFSS boundary affects the pin")
        require(all(object_rows[part]["status"] == "exported" and not object_rows[part].get("motion")
                    for part in (sheet, pin, shell)), f"{name}: port crosses missing or moving geometry")
        if kind == "Wave Port":
            sheet_vertices = vertex_positions(editor, editor.GetVertexIDsFromFace(port_face))
            centre, (pin_point, shell_point) = contact_points(
                sheet_vertices,
                vertex_positions(editor, editor.GetVertexIDsFromFace(next(iter(terminal_faces)))),
                vertex_positions(editor, editor.GetVertexIDsFromObject(shell)), option["radial_axis"])
        else:
            require(hfss.modeler[sheet].material_name.casefold() in {"", "pec", "vacuum", "air"},
                    f"{name}: the lumped port sheet has physical dielectric properties")
            pin_point, shell_point = lumped_contacts(hfss.modeler, port_face, (pin, shell), object_rows, name)
            centre = [(a + b) / 2 for a, b in zip(pin_point, shell_point)]
            require(bool(hfss.modeler.get_faceid_from_position(centre, sheet)),
                    f"{name}: the proposed feed does not cross its HFSS port sheet")
        entries = [s for s in sources if int(s["ID"]) == boundary["ID"] and s["Index"] == "0"]
        require(len(entries) == 2 and {s["Terminal"] for s in entries} == {"true", "false"}
                and all(s["Terminated"] == "false" for s in entries), f"{name}: unsupported saved source state")
        incident = next(s for s in entries if s["Terminal"] == "false")
        impedance = next(s for s in entries if s["Terminal"] == "true")
        phase = quantity(incident["Phase"], {"deg": 1, "rad": 180 / math.pi})
        resistance = quantity(impedance["Resistance"], {"ohm": 1})
        require(resistance > 0 and quantity(impedance["Reactance"], {"ohm": 1}) == 0
                and resistance == quantity(terminal["TerminalResistance"], {"ohm": 1}),
                f"{name}: requires the same real positive source and terminal impedance")
        volts, watts = incident_excitation(solutions, incident, resistance)
        gap = math.dist(pin_point, shell_point)
        port = {"source_name": name, "source_boundary_type": kind, "sheet": sheet, "pin": pin, "shell": shell,
                "sheet_face_id": port_face, "terminal_face_ids": sorted(terminal_faces),
                "terminal_edge_ids": sorted(terminal_edges), "centre_m": centre,
                "pin_point_m": pin_point, "shell_point_m": shell_point, "gap_m": gap,
                "incident_peak_v": volts, "incident_power_w": watts, "phase_deg": phase,
                "resistance_ohm": resistance, "source_entries": entries}
        if kind == "Wave Port":
            aperture = coax_aperture(hfss, object_rows, sheet_vertices, centre, (pin_point, shell_point), name)
            port.update(kind="coax_waveguide", aperture=aperture, modal_amplitude=math.sqrt(2 * watts),
                        terminal_face_id=next(iter(terminal_faces)))
        else:
            # Conservatively reject any non-contact solid whose box spans any portion of the wire.
            for other_name, row in object_rows.items():
                if (other_name in (pin, shell) or row["status"] != "exported" or
                        row.get("representation") != "solid" or row.get("reference_only_reason")):
                    continue
                bounds = row["reference_bbox"]
                segments = [(min(a, b), max(a, b)) for a, b in zip(pin_point, shell_point)]
                intersects = all(lo <= bounds[i + 3] + CONTACT_TOLERANCE_M and
                                 hi >= bounds[i] - CONTACT_TOLERANCE_M for i, (lo, hi) in enumerate(segments))
                require(not intersects or hfss.modeler[other_name].material_name.casefold() in {"vacuum", "air"},
                        f"{name}: possible dielectric or conductor {other_name} along the wire; manual review needed")
            radius = float(option["wire_radius_m"])
            require(0 < radius < gap / 10, f"{name}: feed wire radius is too large for the measured gap")
            port.update(kind="wire", wire_radius_m=radius, source_peak_v=2 * volts)
        ports.append(port)
    require(ports and {int(s["ID"]) for s in sources} == {boundaries[p["source_name"]]["ID"] for p in ports}
            and len({p["source_name"] for p in ports}) == len(ports), "Saved sources and configured ports differ")
    return ports


def mesh_plan(design, manifest):
    rows = {o["source_id"]: o for o in manifest["objects"]}
    operations, limits = [], {}
    for name, raw in design["MeshSetup"]["MeshOperations"].items():
        if not isinstance(raw, dict):
            continue
        row = {"name": name, "source": raw, "applied_objects": [], "omitted": []}
        operations.append(row)
        if (raw["Type"] != "LengthBased" or not raw["Enabled"] or not raw["RestrictLength"]
                or raw["RefineInside"] or not raw.get("Objects")):
            row["omitted"].append("Requires an enabled object-based surface length refinement")
            continue
        expression = raw["MaxLength"].strip()
        variable = re.fullmatch(r"([$\w]+)(?:\s*\*\s*(\d+(?:\.\d+)?))?", expression)
        if variable and variable[1] in manifest["reference_state"]:
            state = manifest["reference_state"][variable[1]]
            length = state["evaluated"] * LENGTHS[state["unit"]] * float(variable[2] or 1)
        else:
            length = quantity(expression, LENGTHS)
        require(math.isfinite(length) and length > 0, f"{name}: invalid mesh length")
        row["max_length_m"] = length
        for object_id in raw["Objects"]:
            target = rows[object_id]
            target_name = target["source_name"]
            if target["status"] != "exported" or target.get("reference_only_reason"):
                row["omitted"].append(target_name + " is excluded from simulation geometry")
            else:
                limits[target_name] = min(limits.get(target_name, length), length)
                row["applied_objects"].append(target_name)
    return {"strategy": "auto_standard_with_surface_limits", "operations": operations, "surface_limits_m": limits}


def update_material(manifest, row, material_name, source_boundary):
    row["material"] = material_name
    row["converted_boundary"] = source_boundary
    row.pop("material_reason", None)
    manifest["warnings"] = [w for w in manifest["warnings"] if not
                            (w["code"] == "material_manual" and w["message"].startswith(row["source_name"] + ":"))]


def coating_plan(root, boundaries, hfss, option, band, manifest, rows):
    for name, object_name in option.items():
        source = boundaries[name]
        obj = hfss.modeler[object_name]
        require(source["BoundType"] == "Finite Conductivity" and source["UseMaterial"] and source["UseThickness"]
                and not source["InfGroundPlane"] and not source["IsTwoSided"]
                and quantity(source["Roughness"], LENGTHS) == 0 and obj.material_name.casefold() == "vacuum"
                and set(map(int, source["Faces"])) == {face.id for face in obj.faces},
                f"{name}: only a smooth finite-thickness coating on every face of a vacuum solid is supported")
        material, originals = material_properties(root, source["Material"], band)
        thickness = quantity(source["Thickness"], LENGTHS)
        record = material_record(source["Material"], {**material, "coordinate_model": "Cartesian", "modifiers": {}},
                                 surface_metal=True)
        require(record["kind"] == "surface_metal" and thickness > 0, f"{name}: unsupported surface metal")
        record.update(thickness_m=thickness, source_boundary=source, source_material_expressions=originals)
        key = "surface_boundary_" + name
        manifest["materials"][key] = record
        update_material(manifest, rows[object_name], key, name)


def compile_setup(project, manifest, hfss, option):
    require(manifest["source"]["metres_per_unit"] == 1, "Electromagnetic transfer currently requires a metre model")
    root, design, sources = read_setup(project, manifest["source"]["design"])
    boundaries = design["BoundarySetup"]["Boundaries"]
    band = sweep_plan(design, option)
    ground = ground_plan(root, boundaries, hfss, option["ground"], band)
    rows = {o["source_name"]: o for o in manifest["objects"]}
    ports = ports_plan(design, boundaries, sources, hfss, option["ports"], rows)
    mesh = mesh_plan(design, manifest)
    for port in ports:
        update_material(manifest, rows[port["pin"]], "pec", port["source_name"])
        if port["kind"] == "coax_waveguide":
            fill = rows[port["aperture"]["dielectric"]]
            material = manifest["materials"].get(fill.get("material"), {})
            require(material.get("kind") == "isotropic_dielectric",
                    f"{port['source_name']}: the measured aperture is not a supported dielectric region")
    coating_plan(root, boundaries, hfss, option.get("surface_coatings", {}), band, manifest, rows)
    coax = any(port["kind"] == "coax_waveguide" for port in ports)
    manifest["simulation"] = {"kind": "hfss_ports_multilayer", "ground": ground, "ports": ports,
                              "frequency": band, "mesh": mesh,
                              "solver": "MoM_SEP_FEM" if coax else "MoM_SEP",
                              "source_settings": {key: value for key, value in design["Solutions"].items()
                                                  if key != "SourceEntry"},
                              "limitations": [
                                  "HFSS domain decomposition, adaptive tetrahedral passes, Delta S target, and field caching have no direct FEKO settings transfer.",
                                  "The FEKO planar Green function represents the same ground stack; HFSS's layered-impedance boundary uses a different field formulation.",
                                  "Frequency-independent FEKO ground media preserve constant HFSS dataset values over the sweep.",
                              ]}
    if coax:
        manifest["simulation"]["limitations"].extend([
            "HFSS coax wave ports use FEM modal apertures with power-normalized sources and saved phase. The HFSS terminal reference is used to compute incident power.",
            "FEKO uses native modal S-parameter references. Confirm the reference impedance before comparing to HFSS's renormalized S-parameters.",
        ])


def extend_bundle(config_path, geometry_manifest, out):
    import logging
    from pyaedt import Hfss, settings
    from hfss_export import ROOT
    from validate_bridge import validate_bundle

    validated = validate_bundle(geometry_manifest)
    config = read_json(config_path)
    project = (config_path.parent / config["project"]).resolve()
    require(config["design"] == validated["source"]["design"] and file_hash(project) == validated["source"]["sha256"],
            "The source project or design differs from the audited geometry bundle")
    require(not out.exists() and out.is_relative_to(ROOT) and not out.is_relative_to(ROOT / "inputs"),
            "Choose a fresh bundle directory inside the workspace and outside inputs")
    scratch_root = ROOT / "scratch"
    scratch_root.mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="hfss-em-", dir=scratch_root))
    scratch_project = scratch / project.name
    shutil.copyfile(project, scratch_project)
    require(file_hash(scratch_project) == validated["source"]["sha256"], "Copied HFSS project digest differs")
    manifest = copy.deepcopy(validated)
    previous = Path.cwd()
    os.chdir(scratch)
    try:
        settings.enable_global_log_file = False
        hfss = Hfss(projectname=str(scratch_project), designname=config["design"],
                    specified_version=config["aedt_version"], new_desktop_session=True,
                    non_graphical=True, close_on_exit=True)
        try:
            require(Path(hfss.project_file).resolve() == scratch_project and hfss.design_name == config["design"],
                    "AEDT did not open the intended scratch design")
            from hfss_export import set_variables
            overrides = {name: row["expression"] for name, row in manifest["reference_state"].items()
                         if row["expression"] != manifest["variables"][name]["expression"]}
            set_variables(hfss, overrides, manifest["variables"])
            compile_setup(project, manifest, hfss, config["simulation"])
        finally:
            hfss.release_desktop(close_projects=True, close_desktop=True)
    finally:
        os.chdir(previous)
    require(file_hash(project) == validated["source"]["sha256"], "Original HFSS project digest changed")
    out.mkdir(parents=True, exist_ok=False)
    (out / "geometry").mkdir()
    ledger = read_json(geometry_manifest.with_name("geometry-integrity.json"))
    for relative in ledger:
        shutil.copyfile(geometry_path(geometry_manifest, relative), out / relative)
    write_json(out / "geometry-integrity.json", ledger)
    write_json(out / "model.json", manifest)
    validate_bundle(out / "model.json")
    logging.getLogger(__name__).info("Validated extended bundle %s", out / "model.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--geometry-manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    try:
        extend_bundle(options.config.resolve(), options.geometry_manifest.resolve(), options.out.resolve())
        print(f"Saved and validated the electromagnetic manifest in {options.out}")
    except (BridgeError, OSError, ValueError, KeyError, RuntimeError, StopIteration) as exc:
        print(f"Electromagnetic export stopped: {exc}", file=sys.stderr)
        sys.exit(1)
