import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from bridge import (BridgeError, file_hash, geometry_path, label, material_record, motion_plan,
                    step_protocol, variable_plan, write_json)
from hfss_export import boundary_assignments, export_geometry, file_designs
from hfss_em import contact_points, incident_excitation, material_properties, substrate_layers
from validate_bridge import validate_bundle


def variable(expression, unit, value, scope="design"):
    return {"expression": expression, "unit": unit, "evaluated": value, "scope": scope}


class VariablesAndMotion(unittest.TestCase):
    def test_unit_conversion_and_dependency_order(self):
        source = {"derived": variable("2 * $width + 3mm", "mm", 23),
                  "$width": variable("1cm", "cm", 1, "project")}
        plan, rejected = variable_plan(source)
        self.assertEqual(rejected, {})
        self.assertEqual([item["source_name"] for item in plan], ["$width", "derived"])
        self.assertEqual(plan[1]["dependencies"], ["$width"])
        self.assertIn(label("$width", "var"), plan[1]["expression"])
        self.assertAlmostEqual(plan[1]["value"], 0.023)

    def test_unsupported_missing_and_cyclic_expressions(self):
        source = {"x": variable("y", "", 1), "y": variable("x", "", 1),
                  "wrong": variable("1mm+1deg", "mm", 1),
                  "missing": variable("$undeclared + 1", "", 2),
                  "fn": variable("sqrt(4)", "", 2)}
        plan, reasons = variable_plan(source)
        self.assertEqual(plan, [])
        self.assertEqual(set(reasons), set(source))
        self.assertIn("Cyclic dependency", reasons["x"])
        frozen, reasons = variable_plan(source, ["fn"])
        self.assertEqual(frozen[0]["expression"], "2")
        self.assertTrue(frozen[0]["frozen"])
        self.assertNotIn("fn", reasons)

    def test_reference_motion_inverts_operations_in_reverse_order(self):
        state = {"angle": {"dimension": "angle", "value": 15, "label": "var_angle", "frozen": False},
                 "travel": {"dimension": "length", "value": 0.002, "label": "var_travel", "frozen": False}}
        trusted = {"confidence": "operator_verified", "frame": "world"}
        steps = [{**trusted, "order": 1, "kind": "rotate",
                  "pivot": [3, -2, 0], "axis": [0, 0, 1], "angle_deg": "angle"},
                 {**trusted, "order": 2, "kind": "translate", "delta": ["travel", 0, 0]}]
        result = motion_plan(steps, state, state, 0.001)
        self.assertEqual([item["kind"] for item in result], ["translate", "rotate", "rotate", "translate"])
        self.assertEqual(result[0]["delta"][0], "-2.0")
        self.assertEqual(result[1]["angle_deg"], "-15.0")
        self.assertEqual(result[3]["delta"][0], "(var_travel/0.001)")
        steps[0]["confidence"] = "inferred"
        with self.assertRaises(BridgeError):
            motion_plan(steps, state, state, 0.001)


class BundleFiles(unittest.TestCase):
    def test_boundary_assignments_accept_names_and_ids(self):
        boundaries = [{"properties": {"Objects": "Enclosure", "Faces": [42, "53"]}},
                      {"properties": {"Objects": [11, "Arm"], "Faces": 64}},
                      {"properties": {}}]
        self.assertEqual(boundary_assignments(boundaries, "Objects"), {"Enclosure", "11", "Arm"})
        self.assertEqual(boundary_assignments(boundaries, "Faces"), {"42", "53", "64"})

    def test_paths_and_windows_collisions(self):
        self.assertNotEqual(label("Body-a"), label("BODY a"))
        self.assertNotEqual(label("CON"), "CON")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.json"
            good = "geometry/" + label("Arm") + ".x_t"
            self.assertEqual(geometry_path(path, good), Path(tmp).resolve() / good)
            for invalid in (f"../{good}", f"C:/{good}", good.replace("/", "\\"), f"geometry//{label('Arm')}.x_t"):
                with self.subTest(invalid=invalid), self.assertRaises(BridgeError):
                    geometry_path(path, invalid)

    def test_step_schema_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            hfss, warn = Mock(), Mock()

            def export(stem, target, suffix, object_list):
                self.assertEqual(object_list, ["Box"])
                if suffix == ".x_t":
                    return False
                Path(target, stem + suffix).write_bytes(
                    b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING'));ENDSEC;")
                return True

            hfss.export_3d_model.side_effect = export
            geometry, protocol = export_geometry(hfss, "Box", label("Box"), directory,
                                                 {"format": "parasolid", "allow_other_step_protocols": False}, warn)
            self.assertEqual(protocol, "AP242")
            self.assertEqual(step_protocol(geometry), "AP242")
            self.assertIn("step_fallback", [call.args[0] for call in warn.call_args_list])

    def test_manifest_missing_geometry_and_unreported_material(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            geometry_dir = directory / "geometry"
            geometry_dir.mkdir()
            stem = label("Body")
            cad = geometry_dir / f"{stem}.x_t"
            cad.write_bytes(b"**PARASOLID test header")
            relative = cad.relative_to(directory).as_posix()
            write_json(directory / "geometry-integrity.json",
                       {relative: {"size": cad.stat().st_size, "sha256": file_hash(cad)}})
            manifest = {"schema_version": "1.0", "source": {"model_units": "mm", "metres_per_unit": 0.001},
                        "variables": {}, "reference_state": {}, "feko_variables": [], "validation_poses": [],
                        "warnings": [],
                        "materials": {"pec": {"kind": "pec"}},
                        "objects": [{"source_name": "Body", "status": "exported", "representation": "solid",
                                     "geometry_file": relative, "geometry_format": "Parasolid",
                                     "label": stem, "expected_parts": 1, "source_face_count": 6,
                                     "material": "pec", "reference_bbox": [0, 0, 0, 1, 1, 1], "motion": []}]}
            write_json(directory / "model.json", manifest)
            self.assertEqual(validate_bundle(directory / "model.json"), manifest)
            manifest["objects"][0]["material_reason"] = "Unmapped"
            write_json(directory / "bad.json", manifest)
            with self.assertRaisesRegex(BridgeError, "Unreported manual material"):
                validate_bundle(directory / "bad.json")
            entry = manifest["objects"][0]
            entry.pop("material_reason")
            entry.pop("material")
            entry["reference_only_reason"] = "Retain a feed cross-section"
            manifest["warnings"] = [{"code": "reference_only", "severity": "warning",
                                     "message": "Body: Retain a feed cross-section"}]
            write_json(directory / "reference.json", manifest)
            self.assertEqual(validate_bundle(directory / "reference.json"), manifest)
            cad.unlink()
            with self.assertRaisesRegex(BridgeError, "Missing or empty geometry"):
                validate_bundle(directory / "model.json")

    def test_reads_design_headers_without_aedt(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sample.aedt"
            source.write_bytes(b"\t$begin 'HFSSModel'\r\n\t\tRepRewriteV2=true\r\n\t\tName='Tiny'\r\n")
            self.assertEqual(file_designs(source), ["Tiny"])


class Materials(unittest.TestCase):
    def test_ground_drops_leading_vacuum_and_pec_and_preserves_halfspace(self):
        soil = {"CoordinateSystemType": "Cartesian", "permittivity": 3.7}
        root = {"Definitions": {"Materials": {"soil": soil}}, "ProjectDatasets": {"DatasetDefinitions": {}}}
        band = {"start_hz": 50e6, "stop_hz": 75e6}
        ground = {"Layer1": {"Material": "vacuum", "Thickness": "0.2mm"},
                  "Layer2": {"Material": "pec", "Thickness": "1um"},
                  "Layer3": {"Material": "soil", "LayerType": "Infinite"}}
        layers, lift, cap, pec = substrate_layers(root, ground, band, 0.0005)
        self.assertAlmostEqual(lift, 0.0002)
        self.assertEqual(cap["source_name"], "vacuum")
        self.assertEqual([row["index"] for row in pec], [2])
        self.assertEqual(len(layers), 1)
        self.assertEqual(layers[0]["properties"]["epsilon_r"], 3.7)
        self.assertTrue(layers[0]["half_space"])
        _, lift, cap, pec = substrate_layers(root, {"Layer1": ground["Layer3"]}, band, 0.0005)
        self.assertEqual(lift, 0.0005)
        self.assertIsNone(cap)
        self.assertEqual(pec, [])
        source = {"Layer1": {"Material": "soil", "Thickness": "2m"}, "Layer2": {"LayerType": 2}}
        layers, _, _, pec = substrate_layers(root, source, band, 0.0005)
        self.assertEqual(pec, [{"index": 2, "source": {"LayerType": 2}}])
        self.assertEqual(layers[-1]["source_name"], "vacuum")
        self.assertTrue(layers[-1]["half_space"])
        with self.assertRaisesRegex(BridgeError, "under 1 mm"):
            substrate_layers(root, ground, band, 0.001)

    def test_terminal_excitation_converts_peak_voltage_to_incident_power(self):
        voltage = {"UseIncidentVoltage": True, "UseSpecifiedIncidentPower": False}
        power = {"UseIncidentVoltage": False, "UseSpecifiedIncidentPower": True}
        self.assertEqual(incident_excitation(voltage, {"Magnitude": "1V"}, 50), (1, 0.01))
        with self.assertRaisesRegex(BridgeError, "system-power normalization"):
            incident_excitation(power, {"Magnitude": "10mW"}, 50)
        self.assertEqual(incident_excitation(voltage, {"Magnitude": "0V"}, 50), (0, 0))
        with self.assertRaises(BridgeError):
            incident_excitation(voltage, {"Magnitude": "-1V"}, 50)

    def test_flat_ground_datasets_keep_values_and_reject_nonconstant_media(self):
        material = {"CoordinateSystemType": "Cartesian", "permittivity": "pwl($epsilon,Freq)",
                    "dielectric_loss_tangent": "0.01"}
        coords = {"Points": [0, 3.7, 100e6, 3.7], "DimUnits": ["", ""]}
        root = {"Definitions": {"Materials": {"ground": material}},
                "ProjectDatasets": {"DatasetDefinitions": {"$epsilon": {"Coordinates": coords}}}}
        band = {"start_hz": 50e6, "stop_hz": 75e6}
        values, raw = material_properties(root, "ground", band)
        self.assertEqual(values["epsilon_r"], 3.7)
        self.assertEqual(raw["permittivity"]["dataset"]["frequency_hz"], [0, 100e6])
        coords["Points"][-1] = 4.1
        with self.assertRaisesRegex(BridgeError, "nonconstant"):
            material_properties(root, "ground", band)

    def test_wire_uses_inner_shell_surface_and_requires_measured_pin_vertex(self):
        sheet = [[0, -3, 0], [0, 3, 0], [0, 0, -3], [0, 0, 3]]
        pin = [[0, 0, -1], [0, 0, 1], [0, -1, 0], [0, 1, 0]]
        shell = [[0, 0, 2], [0, 0, 3], [1, 0, 1.5]]
        centre, contacts = contact_points(sheet, pin, shell, 2)
        self.assertEqual(centre, [0, 0, 0])
        self.assertEqual(contacts, [[0, 0, 1], [0, 0, 2]])
        with self.assertRaises(BridgeError):
            contact_points(sheet, pin, [[0, 0, 3]], 2)
    def test_unknown_conductor_needs_explicit_surface_permission(self):
        raw = {"coordinate_model": "Cartesian", "modifiers": None, "epsilon_r": "1",
               "loss_tangent": "0", "conductivity_S_m": "5.8e7", "mu_r": "1", "magnetic_loss": "0"}
        self.assertEqual(material_record("test", raw)["kind"], "unsupported")
        self.assertEqual(material_record("test", raw, True)["conductivity_S_m"], 5.8e7)
        dispersive = {**raw, "epsilon_r": "pwl(dataset, Freq)"}
        self.assertEqual(material_record("test", dispersive, True)["kind"], "unsupported")
        two_kinds_of_loss = {**raw, "epsilon_r": "2.1", "loss_tangent": "0.01"}
        self.assertEqual(material_record("test", two_kinds_of_loss)["kind"], "unsupported")


if __name__ == "__main__":
    unittest.main()
