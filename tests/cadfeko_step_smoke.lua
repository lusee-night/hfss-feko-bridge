-- Run with bridge_file and bridge_output set to absolute file paths.
local application = cf.Application.GetInstance()
local project = application:NewProject()
project.ModelAttributes.Unit = cf.Enums.ModelUnitEnum.Metres
local importer = project.Importer.Geometry
local source = assert(bridge_file, "Supply the path to the STEP fixture")
local output = assert(bridge_output, "Supply a new CFX path")
local existing = io.open(output, "rb")
if existing then
    existing:close()
    error("Choose an unused CFX path")
end
local geometry = project.Contents.Geometry
local function import()
    return importer:ImportFile(source)
end
local imported, detail = pcall(import)
if not imported and geometry.Count == 0 then
    print("Default translator failed: " .. tostring(detail))
    importer.UseTwoStepImportEnabled = true
    imported, detail = pcall(import)
end
assert(imported, tostring(detail))
assert(geometry.Count > 0, "STEP translator returned no parts")
for index = 1, geometry.Count do
    local part = geometry[index]
    print("STEP part", index, part.Label, part.Faces.Count, part.Regions.Count, part.Faulty)
    assert(not part.Faulty, "CADFEKO found faulty geometry")
end
application:SaveAs(output)
print("STEP fixture saved as native CADFEKO geometry")
