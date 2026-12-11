-- Reopen a converted synthetic model and change its saved variables in memory.
local app = cf.Application.GetInstance()
local project = app:Load({assert(bridge_fixture_cfx)})
local definitions = project.Definitions
local vars = definitions.Variables
local geometry = project.Contents.Geometry
assert(geometry.Count == 3, "Expected three native CADFEKO parts")
local arm = geometry["cad_arm_d5cb968264a5023e"]
local conductor = geometry["cad_conductor_14116bf4372e81a3"]
local dielectric = geometry["cad_dielectric_ded59a2865b5751c"]
assert(arm.Transforms.Count == 4, "Expected the inverse reference and target operations")
assert(arm.Faces[1].Medium.Label == definitions.Media.PerfectElectricConductor.Label, "PEC was not saved")
assert(conductor.Faces[1].Medium.Label == "cad_conductor_14116bf4372e81a3_media", "Metal was not saved")
assert(dielectric.Regions[1].Medium.Label == "cad_dielectric_ded59a2865b5751c_media", "Dielectric was not saved")

local function assert_point(actual, x, y, z)
    assert(math.abs(actual.X - x) < 1e-8 and math.abs(actual.Y - y) < 1e-8
        and math.abs(actual.Z - z) < 1e-8, "Unexpected saved or edited conductor face centre")
end

local reference_front = arm.Faces[1].CentreOfGravity.X
local stationary = conductor.Faces[1].CentreOfGravity
vars["var_arm_angle_e1809e43ad5fe662"].Expression = 80
vars["var_angle_trim_abf71b7c223481ec"].Expression = 10
vars["var_travel_0209442e115ad7bc"].Expression = -0.001
assert(vars["var_arm_total_f48991a1c119906d"].EvaluatedValue == 90, "Saved expression dependency is missing")
local top
for index = 1, arm.Faces.Count do
    local point = arm.Faces[index].CentreOfGravity
    if math.abs(point.Z - 2) < 1e-8 then top = point end
end
assert_point(top, -2.5, 6.5, 2)
assert_point(conductor.Faces[1].CentreOfGravity, stationary.X, stationary.Y, stationary.Z)
assert(math.abs(reference_front - arm.Faces[1].CentreOfGravity.X) > 0.1, "Arm did not move")
app:CloseProject()
print("PASS reopened CFX, audited materials, and edited dependent rotation and translation without reimport")
