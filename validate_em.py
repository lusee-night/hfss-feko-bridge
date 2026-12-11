"""Independently validate the optional electromagnetic plan and native CADFEKO audit."""
import math

from bridge import BridgeError, finite


def require(condition, message):
    if not condition:
        raise BridgeError(message)


def validate_simulation(manifest):
    sim = manifest.get("simulation")
    if sim is None:
        return
    legacy = sim["kind"] == "terminal_wire_multilayer"
    require(manifest["source"]["metres_per_unit"] == 1
            and (legacy and sim["solver"] == "MoM_SEP" or sim["kind"] == "hfss_ports_multilayer"
                 and sim["solver"] in {"MoM_SEP", "MoM_SEP_FEM"}), "Unsupported simulation plan or units")
    frequency = sim["frequency"]
    start, stop, step, count = [frequency[k] for k in ("start_hz", "stop_hz", "step_hz", "count")]
    require(all(map(finite, (start, stop, step))) and type(count) is int and
            0 < start <= stop and step > 0 and count >= 1 and math.isclose(stop, start + step * (count - 1)),
            "Inconsistent sweep")
    ground = sim["ground"]
    layers = ground["layers"]
    require(finite(ground["elevation_m"]) and bool(layers), "Invalid planar ground")
    if not legacy:
        cap, lift = ground["removed_vacuum_cap"], ground["model_lift_m"]
        require(finite(lift) and (lift == cap["thickness_m"] > 0 if cap else
                0 < lift < min(0.001, 299792458 / stop)), "Invalid whole-model ground clearance")
    for index, layer in enumerate(layers):
        p = layer["properties"]
        thickness = layer["thickness_m"]
        bottom = index == len(layers) - 1
        require(layer["half_space"] is bottom and
                ((bottom and thickness is None) or (not bottom and finite(thickness) and thickness > 0)),
                "Invalid ground layer thickness or termination")
        require(all(map(finite, p.values())) and p["epsilon_r"] >= 1 and p["mu_r"] == 1
                and p["magnetic_loss"] == 0 and min(p["loss_tangent"], p["conductivity_S_m"]) >= 0
                and min(p["loss_tangent"], p["conductivity_S_m"]) == 0,
                "Unsupported dielectric ground parameters")
    by_name = {o["source_name"]: o for o in manifest["objects"]}
    names = set()
    for port in sim["ports"]:
        name = port["source_name"]
        require(name not in names, f"Duplicate port {name}")
        names.add(name)
        sheet, pin, shell = [by_name[port[k]] for k in ("sheet", "pin", "shell")]
        require(all(row["status"] == "exported" for row in (sheet, pin, shell)) and
                bool(sheet.get("reference_only_reason")) and
                all(manifest["materials"][part["material"]]["kind"] == "pec" for part in (pin, shell)),
                f"{name}: missing inactive sheet or verified PEC contacts")
        points = [port[k] for k in ("pin_point_m", "shell_point_m")]
        require(all(len(p) == 3 and all(map(finite, p)) for p in points)
                and math.isclose(port["gap_m"], math.dist(*points)), f"{name}: invalid contact geometry")
        bb = sheet["reference_bbox"]
        require(all(bb[i] - 1e-8 <= p[i] <= bb[3 + i] + 1e-8 for p in points for i in range(3)),
                f"{name}: feed wire extends beyond the source sheet bounds")
        volts, resistance, phase = (port[k] for k in ("incident_peak_v", "resistance_ohm", "phase_deg"))
        require(all(map(finite, (volts, resistance, phase))) and resistance > 0 and volts >= 0,
                f"{name}: inconsistent incident-voltage excitation")
        if not legacy:
            power = port["incident_power_w"]
            require(finite(power) and power >= 0 and math.isclose(power, volts ** 2 / (2 * resistance)),
                    f"{name}: inconsistent incident-power excitation")
        if not legacy and port["kind"] == "coax_waveguide":
            aperture = port["aperture"]
            axis = aperture["axis"]
            fill = by_name[aperture["dielectric"]]
            require(port["source_boundary_type"] == "Wave Port" and sim["solver"] == "MoM_SEP_FEM"
                    and fill["status"] == "exported" and fill["representation"] == "solid"
                    and not fill.get("reference_only_reason") and not fill.get("motion")
                    and manifest["materials"][fill["material"]]["kind"] == "isotropic_dielectric"
                    and axis in {0, 1, 2} and aperture["face_area_m2"] > 0
                    and 0 < aperture["inner_radius_m"] < aperture["outer_radius_m"]
                    and all(math.isclose(p[axis], aperture["plane_m"], abs_tol=1e-8) for p in points)
                    and math.isclose(port["modal_amplitude"], math.sqrt(2 * power)),
                    f"{name}: invalid FEM coax aperture or mode excitation")
        else:
            require((legacy or port["kind"] == "wire" and port["source_boundary_type"] == "Lumped Port")
                    and 0 < port["wire_radius_m"] < port["gap_m"] / 10
                    and port["source_peak_v"] == 2 * volts, f"{name}: invalid wire port")
    require(bool(names), "Simulation plan has no ports")
    for name, length in sim["mesh"]["surface_limits_m"].items():
        require(by_name[name]["status"] == "exported" and not by_name[name].get("reference_only_reason")
                and finite(length) and length > 0, f"Invalid local mesh limit on {name}")


def compare_simulation(manifest, report):
    sim = manifest.get("simulation")
    if sim is None:
        return
    audit = report["simulation"]

    def same(a, b):
        return finite(a) and finite(b) and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)

    require(all(same(audit["frequency"][k], sim["frequency"][k]) for k in ("start_hz", "stop_hz", "count")),
            "CADFEKO sweep readback differs")
    require(same(audit["ground"]["elevation_m"], sim["ground"]["elevation_m"])
            and len(audit["ground"]["layers"]) == len(sim["ground"]["layers"]), "CADFEKO ground geometry differs")
    for layer, actual in zip(sim["ground"]["layers"], audit["ground"]["layers"]):
        require(layer["source_name"] == actual["source_name"] and layer["half_space"] == actual["half_space"],
                "CADFEKO ground media order differs")
        if not layer["half_space"]:
            require(same(layer["thickness_m"], actual["thickness_m"]), "CADFEKO ground layer thickness differs")
        for key in ("epsilon_r", "loss_tangent", "conductivity_S_m"):
            require(same(layer["properties"][key], actual[key]), f"CADFEKO ground {key} differs")
    legacy = sim["kind"] == "terminal_wire_multilayer"
    if not legacy:
        ground, assembly = audit["ground"], audit["assembly"]
        require(ground["top_pec"] is False and all(row["pec"] is False for row in ground["layers"])
                and ground["bottom_medium"] == ground["layers"][-1]["medium"], "Unexpected PEC or bottom medium")
        lift = sim["ground"]["model_lift_m"]
        require(audit["solver"] == sim["solver"] and assembly["label"] == "converted_assembly"
                and same(assembly["lift_m"], lift) and assembly["minimum_ground_clearance_m"] > 1e-8,
                "CADFEKO assembly or ground clearance differs")
        require(all(same(end - start, lift if axis % 3 == 2 else 0)
                    for axis, (start, end) in enumerate(zip(assembly["before_bounds_m"], assembly["after_bounds_m"]))),
                "The union did not translate rigidly by the chosen offset")
    require(len(sim["ports"]) == len(audit["ports"]), "CADFEKO port count differs")
    for port, actual in zip(sim["ports"], audit["ports"]):
        require(port["source_name"] == actual["source_name"] and bool(actual["port"]), "CADFEKO port mapping differs")
        if not legacy:
            require(actual["kind"] == port["kind"] and actual["connected_assembly"] == assembly["label"],
                    "CADFEKO port is not attached to the expected union")
        if not legacy and port["kind"] == "coax_waveguide":
            aperture = port["aperture"]
            axis = aperture["axis"]
            box = actual["translated_aperture_bounds_m"]
            plane = aperture["plane_m"] + (lift if axis == 2 else 0)
            require(actual["port_type"] == "FEMModalPort" and actual["source_type"] == "FEMModalSource"
                    and actual["dielectric"] == aperture["dielectric"] and actual["medium"] in assembly["fem_regions_by_medium"]
                    and abs(box[axis] - plane) <= 1e-8 and abs(box[axis + 3] - plane) <= 1e-8
                    and same(actual["source_amplitude"], port["modal_amplitude"])
                    and same(actual["incident_power_w"], port["incident_power_w"])
                    and same(actual["phase_deg"], port["phase_deg"]), "CADFEKO coax modal port or source differs")
            continue
        require((not legacy or actual["connected_assembly"] == "connected_feed_" + port["source_name"])
                and bool(actual.get("source")) == (port["source_peak_v"] != 0), "CADFEKO port mapping differs")
        for key in ("pin_point_m", "shell_point_m"):
            require(all(same(a, b) for a, b in zip(actual[key], port[key])), f"CADFEKO wire contact differs: {key}")
        require(max(actual["pin_distance_m"], actual["shell_distance_m"]) <= 1e-8
                and same(actual["wire_length_m"], port["gap_m"])
                and same(actual["wire_radius_m"], port["wire_radius_m"])
                and same(actual["source_peak_v"], port["source_peak_v"])
                and same(actual["phase_deg"], port["phase_deg"])
                and same(actual["series_ohm"], port["resistance_ohm"]), "CADFEKO feed readback differs")
    require(bool(audit["s_parameter_configuration"]) and bool(audit["driven_configuration"]),
            "CADFEKO solution configurations are missing")
    actual_limits = audit["mesh"]["surface_limits_m"]
    expected = sim["mesh"]["surface_limits_m"]
    require(actual_limits.keys() == expected.keys() and all(same(v, actual_limits[k]) for k, v in expected.items()),
            "CADFEKO local mesh size readback differs")
