"""Create a fresh 3-body HFSS project with no solution setup."""
import argparse
from pathlib import Path


def create(path):
    from pyaedt import Hfss, settings

    settings.enable_global_log_file = False
    if path.suffix.lower() != ".aedt" or path.exists():
        raise ValueError("Choose a new .aedt filename")
    hfss = Hfss(designname="BridgeFixture", specified_version="2023.2",
                new_desktop_session=True, non_graphical=True, close_on_exit=True)
    try:
        modeler = hfss.modeler
        modeler.model_units = "mm"
        if not hfss.variable_manager.set_variable("arm_angle", expression="15deg"):
            raise RuntimeError("Could not set the rotation variable")
        if not hfss.variable_manager.set_variable("$angle_trim", expression="0deg"):
            raise RuntimeError("Could not create the project trim variable")
        if not hfss.variable_manager.set_variable("arm_total", expression="arm_angle+$angle_trim"):
            raise RuntimeError("Could not create the dependent rotation expression")
        if not hfss.variable_manager.set_variable("travel", expression="2mm"):
            raise RuntimeError("Could not set the translation variable")
        dielectric = hfss.materials.add_material("bridge_dielectric")
        dielectric.permittivity = 4.2
        dielectric.dielectric_loss_tangent = 0.002
        parts = (
            modeler.create_box([-25, -2, 0], [5, 4, 2], name="Conductor", material="copper"),
            modeler.create_box([-15, -2, 0], [3, 4, 5], name="Dielectric", material="bridge_dielectric"),
            modeler.create_box([8, 1, 0], [7, 3, 2], name="Arm", material="pec"),
        )
        if not all(parts):
            raise RuntimeError("Could not create all fixture solids")
        if not modeler.create_coordinate_system([3, -2, 0], name="FixturePivot"):
            raise RuntimeError("Could not create offset pivot")
        if not modeler.set_working_coordinate_system("FixturePivot"):
            raise RuntimeError("Could not activate offset pivot")
        if not modeler.rotate("Arm", "Z", "arm_total"):
            raise RuntimeError("Could not rotate the arm")
        if not modeler.set_working_coordinate_system("Global"):
            raise RuntimeError("Could not return to the global frame")
        if not modeler.move("Arm", ["travel", 0, 0]):
            raise RuntimeError("Could not translate the arm")
        if not hfss.save_project(str(path)) or not path.is_file():
            raise RuntimeError("Could not save the fixture")
        print(f"Saved fixture: {path}")
    finally:
        hfss.release_desktop(close_projects=True, close_desktop=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    create(parser.parse_args().path.resolve())
