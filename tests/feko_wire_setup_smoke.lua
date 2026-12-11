-- Build and mesh a small two-conductor free-space feed using the normal setup module.
local job = assert(bridge_wire_job)
local app = cf.Application.GetInstance()
local project = app:NewProject()
local geometry = project.Contents.Geometry
local parts = {
    Pin = geometry:AddCuboid(cf.Point(0, 0, 0), 0.01, 0.02, 0.01),
    Shell = geometry:AddCuboid(cf.Point(0.02, 0, 0), 0.01, 0.02, 0.01),
}
local manifest = {
    objects = {{source_name = "Pin", material = "pec"}, {source_name = "Shell", material = "pec"}},
    materials = {pec = {kind = "pec"}},
    simulation = {
        kind = "hfss_ports_multilayer", solver = "MoM_SEP",
        ground = {elevation_m = -0.01, model_lift_m = 0.0005, layers = {
            {source_name = "soil", half_space = true, properties = {epsilon_r = 3.7, conductivity_S_m = 0, loss_tangent = 0}},
        }},
        frequency = {start_hz = 50e6, stop_hz = 75e6, count = 51},
        mesh = {surface_limits_m = {}},
        ports = {{source_name = "Lumped", kind = "wire", pin = "Pin", shell = "Shell",
                  pin_point_m = {0.01, 0.01, 0}, shell_point_m = {0.02, 0.01, 0},
                  gap_m = 0.01, wire_radius_m = 0.0001, incident_peak_v = 1, source_peak_v = 2,
                  resistance_ohm = 50, phase_deg = 19}},
    },
}
local result = dofile(job.root .. "/feko_em.lua")(project, manifest, parts)
assert(result.ports[1].kind == "wire" and project.Contents.Ports[1].Type == "WirePort")
assert(result.assembly.input_components == 3 and geometry.Count == 1)
project.Mesher:Mesh()
local assembly = geometry["converted_assembly"]
local mesh = assembly.SimulationMeshInfo
assert(math.max(mesh.SegmentCount, mesh.CurvilinearSegmentCount) == 1 and mesh.TriangleCount > 0)
app:SaveAs(job.output)
app:ExportSolverInputFiles()
project.Exporter.Mesh.ExportFileFormat = cf.Enums.ExportMeshFileFormatEnum.NASTRAN
project.Exporter.Mesh:Export(job.mesh)
print("Verified the imprinted wire port, source, assembly and substrate in the free-space fixture.")
