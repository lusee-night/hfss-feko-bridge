-- CADFEKO-only smoke test using Altair's installed example CAD.
local app = cf.Application.GetInstance()
local project = app:NewProject()
local geometry = project.Contents.Geometry
project.ModelAttributes.Unit = cf.Enums.ModelUnitEnum.Metres
local importer = project.Importer.Geometry
importer.HealingType = cf.Enums.ImportHealingTypeEnum.None
local imported = importer:ImportFile(FEKO_HOME .. "/shared/Resources/Automation/car_geometry.x_b")
assert(geometry.Count > 0, "Geometry collection is empty after import")
print("Importer returned " .. type(imported) .. " and created " .. geometry.Count .. " tree entries")

local box = geometry:AddCuboid(cf.Point(2, 1, 1), 1, 2, 1)
local vars = project.Definitions.Variables
local theta = vars:Add("smoketheta", 30)
local travel = vars:Add("smoketravel", 2)
local rotation = box.Transforms:AddRotate(cf.Point(1, 1, 0), cf.Point(0, 0, 1), "smoketheta")
assert(rotation, "Missing rotation")
local translation = box.Transforms:AddTranslate(cf.Point(0, 0, 0), cf.Point(1, 0, 0))
translation.To.U = "smoketravel"
local start = box.BoundingBox.Corner1.X
theta.Expression = 90
travel.Expression = 3
local finish = box.BoundingBox.Corner1.X
assert(math.abs(finish - start) > 0.1, "Variable edit did not move geometry")

local media = project.Definitions.Media
local dielectric = media.Dielectric:AddDielectric()
dielectric.DielectricModelling.RelativePermittivity = 4.2
dielectric.DielectricModelling.LossTangent = 0.002
box.Regions[1].Medium = dielectric
assert(box.Regions[1].Medium.Label == dielectric.Label, "Dielectric assignment failed")
box.Faces[1].Medium = media.PerfectElectricConductor
assert(box.Faces[1].Medium.Label == media.PerfectElectricConductor.Label, "PEC assignment failed")
local metal = media.Metallic:AddMetal(1, 0, 5.8e7)
box.Faces[1].Medium = metal
assert(box.Faces[1].Medium.Label == metal.Label, "Metal assignment failed")
assert(bridge_smoke_output, "Supply a fresh output path with --configure-script")
assert(not io.open(bridge_smoke_output, "rb"), "Output already exists")
app:SaveAs(bridge_smoke_output)
local saved = assert(io.open(bridge_smoke_output, "rb"))
assert(saved:seek("end") > 0, "Empty CADFEKO output")
saved:close()
print("PASS CADFEKO synthetic API smoke")
