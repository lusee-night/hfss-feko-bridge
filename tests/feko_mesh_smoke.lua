-- Mesh a new copy of a configured model and export solver inputs. This launches no solver.
local job = assert(bridge_mesh_job)
local app = cf.Application.GetInstance()
local model = app:Load({job.input})
local geometry = model.Contents.Geometry
local ports = model.Contents.Ports
assert(ports.Count > 0, "No native ports found")
local audit = {status = "meshing", port_mesh = {}, surface_triangles = 0, tetrahedra = 0}
local json = dofile(job.root .. "/lua/json.lua")
local function record()
    local report = assert(io.open(job.report, "wb"))
    report:write(json.encode(audit), "\n")
    report:close()
end
local function run()
    model.Mesher:Mesh()
    for i = 1, geometry.Count do
        local item = geometry[i]
        if item.Included and item.Faces.Count > 0 then
            local info = item.SimulationMeshInfo
            audit.surface_triangles = audit.surface_triangles + info.TriangleCount
            audit.tetrahedra = audit.tetrahedra + info.TetrahedronCount
        end
    end
    assert(audit.surface_triangles > 0, "No surface triangles were generated")
    local expected_wires = 0
    for i = 1, ports.Count do
        if ports[i].Type == "WirePort" then expected_wires = expected_wires + 1 end
    end
    for i = 1, ports.Count do
        local port = ports[i]
        if port.Type == "FEMModalPort" then
            local assembly = assert(geometry["converted_assembly"])
            assert(audit.tetrahedra > 0, "No tetrahedra around the modal feed")
            local ground = model.Contents.SolutionSettings.GroundPlane
            local z = tonumber(tostring(ground.ZValue))
            local box = assembly.BoundingBox
            audit.minimum_ground_clearance_m = math.min(box.Corner1.Z, box.Corner2.Z) - z
            assert(audit.minimum_ground_clearance_m > 1e-8, "The assembly touches the substrate")
            assert(ground.Layers:Get(1).GroundBottom == cf.Enums.GroundBottomTypeEnum.None, "Unexpected top PEC")
            audit.port_mesh[i] = {port = port.Label, type = port.Type, assembly = assembly.Label}
            print("Modal feed", port.Label, assembly.Label)
        else
            local suffix = port.Label:gsub("^wire_port_", "")
            local assembly = geometry["converted_assembly"]
            local line = assembly or geometry["connected_feed_" .. suffix] or geometry["feed_wire_" .. suffix]
            local info = line.SimulationMeshInfo
            local count = math.max(info.SegmentCount, info.CurvilinearSegmentCount)
            if assembly then
                assert(count == expected_wires, "The wire ports did not each mesh as one feed segment")
            else
                assert(count == 1, port.Label .. " did not mesh as a single feed segment")
            end
            audit.port_mesh[i] = {port = port.Label, line = line.Label, segments = count,
                                  mesh_status = tostring(line.SimulationMeshStatus)}
            print("Feed mesh", port.Label, count, tostring(line.SimulationMeshStatus))
        end
    end
    local existing = io.open(job.output, "rb")
    if existing then
        existing:close()
        error("Choose a new mesh output filename")
    end
    app:SaveAs(job.output)
    audit.status = "mesh_saved"
    local exported, failure = pcall(function() return app:ExportSolverInputFiles() end)
    audit.solver_input_export = exported and failure ~= false
    if not exported then
        audit.solver_input_error = tostring(failure)
        print("Solver input export failed: " .. tostring(failure))
    end
    if job.mesh_export then
        model.Exporter.Mesh.ExportFileFormat = cf.Enums.ExportMeshFileFormatEnum.NASTRAN
        model.Exporter.Mesh:Export(job.mesh_export)
    end
end
local ok, failure = xpcall(run, debug.traceback)
if not ok then
    audit.status = "failed"
    audit.error = tostring(failure)
end
record()
if not ok then error(failure) end
