-- Translate the supported electromagnetic subset after importing the audited CAD.
local function number(value)
    return assert(tonumber(tostring(value)), "Expected a numeric CADFEKO value")
end

local function match(value, expected, context)
    assert(math.abs(number(value) - expected) <= 1e-12 + math.abs(expected) * 1e-9,
           "CADFEKO readback differs for " .. context)
end

local function point(p)
    return cf.Point(p[1], p[2], p[3])
end

local function setup_ground(project, spec)
    local media = project.Definitions.Media
    local dielectrics = {}
    for index, layer in ipairs(spec.layers) do
        local properties = layer.properties
        if properties.epsilon_r == 1 and properties.conductivity_S_m == 0 and properties.loss_tangent == 0 then
            dielectrics[index] = media.FreeSpace
        else
            local medium = media.Dielectric:AddDielectric()
            medium.Label = "lunar_layer_" .. index
            local dielectric = medium.DielectricModelling
            dielectric.DefinitionMethod = cf.Enums.MediumDielectricDefinitionMethodEnum.FrequencyIndependent
            dielectric.RelativePermittivity = properties.epsilon_r
            if properties.conductivity_S_m > 0 then
                dielectric.ConductivityType = cf.Enums.MediumDielectricConductivityTypeEnum.Conductivity
                dielectric.Conductivity = properties.conductivity_S_m
            else
                dielectric.ConductivityType = cf.Enums.MediumDielectricConductivityTypeEnum.LossTangent
                dielectric.LossTangent = properties.loss_tangent
            end
            dielectrics[index] = medium
        end
    end
    local ground = project.Contents.SolutionSettings.GroundPlane
    ground.DefinitionMethod = cf.Enums.GroundPlaneDefinitionMethodEnum.MultilayerSubstrate
    ground.ZValue = spec.elevation_m
    match(ground.ZValue, spec.elevation_m, "ground interface elevation")
    local none = cf.Enums.GroundBottomTypeEnum.None
    ground.Layers:Get(1).GroundBottom = none
    for index = 1, #spec.layers - 1 do
        local layer = ground.Layers:Append()
        layer.Medium = dielectrics[index]
        layer.GroundBottom = none
        layer.Thickness = spec.layers[index].thickness_m
    end
    local properties = ground:GetProperties()
    -- The list appends finite layers. Set the separately represented lower half-space explicitly.
    properties.BottomLayer.Medium = dielectrics[#dielectrics]
    ground:SetProperties(properties)
    local layers = ground.Layers
    local top = layers:Get(1)
    assert(top.Medium.Label == media.FreeSpace.Label and top.GroundBottom == none,
           "Substrate requires free space above it and no PEC plane at its surface")
    local final_properties = ground:GetProperties()
    local final_bottom = final_properties.BottomLayer.Medium
    assert(tostring(final_bottom) == dielectrics[#dielectrics].Label,
           "CADFEKO did not apply the source half-space medium")
    local result = {elevation_m = number(ground.ZValue), top = top.Medium.Label,
                    top_pec = false, bottom_medium = tostring(final_bottom), layers = {}}
    for index, source in ipairs(spec.layers) do
        local medium = dielectrics[index]
        local thickness
        if not source.half_space then
            local layer = layers:Get(index + 1)
            match(layer.Thickness, source.thickness_m, "ground layer thickness")
            assert(layer.Medium.Label == medium.Label and layer.GroundBottom == none,
                   "Substrate finite-layer medium or ground-plane setting differs")
            thickness = number(layer.Thickness)
        end
        local modelling = medium.DielectricModelling
        local values = source.properties
        if medium.Label ~= media.FreeSpace.Label then
            match(modelling.RelativePermittivity, values.epsilon_r, source.source_name)
            if values.conductivity_S_m > 0 then
                match(modelling.Conductivity, values.conductivity_S_m, source.source_name)
            else
                match(modelling.LossTangent, values.loss_tangent, source.source_name)
            end
        end
        result.layers[index] = {source_name = source.source_name, medium = medium.Label,
                                epsilon_r = values.epsilon_r, pec = false,
                                loss_tangent = values.loss_tangent, conductivity_S_m = values.conductivity_S_m,
                                half_space = source.half_space, thickness_m = thickness}
    end
    -- CADFEKO 2026.1 exposes the upper layer and finite layers in this list.
    -- The lower half-space is verified separately via BottomLayer.
    assert(layers:Count() == #spec.layers, "Unexpected number of layers in the resulting stack")
    return result
end

local function face_distance(part, p)
    local distance = math.huge
    for i = 1, part.Faces.Count do
        distance = math.min(distance, part.Faces[i]:ShortestDistanceTo(p))
    end
    return distance
end

local function add_wire(project, item, parts, configuration)
    local geometry = project.Contents.Geometry
    local pin, shell = assert(parts[item.pin]), assert(parts[item.shell])
    local pin_point, shell_point = point(item.pin_point_m), point(item.shell_point_m)
    local pin_error = face_distance(pin, pin_point)
    local shell_error = face_distance(shell, shell_point)
    assert(pin_error <= 1e-8 and shell_error <= 1e-8, "Wire endpoint misses its CAD contact: " .. item.source_name)
    for _, contact in ipairs({{item.pin, pin, pin_point}, {item.shell, shell, shell_point}}) do
        local imprinted = geometry:ImprintPoints(contact[2], {contact[3]})
        assert(not imprinted.Faulty, "Could not imprint the wire endpoint on " .. contact[1])
        parts[contact[1]] = imprinted
    end
    local wire = geometry:AddLine(shell_point, pin_point)
    wire.Label = "feed_wire_" .. item.source_name
    local edge = wire.Wires[1]
    match(edge.Length, item.gap_m, "feed length")
    edge.LocalWireRadius = item.wire_radius_m
    edge.LocalMeshSize = item.gap_m * 1.001
    match(edge.LocalWireRadius, item.wire_radius_m, "feed wire radius")
    local port = project.Contents.Ports:AddWirePort(edge)
    port.Label = "wire_port_" .. item.source_name
    port.Location = cf.Enums.WirePortLocationEnum.Middle
    assert(port.Wire.Label == edge.Label and port.Location == cf.Enums.WirePortLocationEnum.Middle,
           "Wire-port association or centre setting differs: " .. item.source_name)
    local load = configuration.Loads:AddComplex(port, item.resistance_ohm, 0)
    load.Label = "termination_" .. item.source_name
    match(load.ImpedanceReal, item.resistance_ohm, "port termination")
    match(load.ImpedanceImaginary, 0, "port reactance")
    local source
    if item.source_peak_v ~= 0 then
        source = configuration.Sources:AddVoltageSource(port)
        source.Label = "excitation_" .. item.source_name
        source.Magnitude = item.source_peak_v
        source.Phase = item.phase_deg
        source.Impedance = item.resistance_ohm
        match(source.Magnitude, item.source_peak_v, "port voltage")
        match(source.Phase, item.phase_deg, "port phase")
    end
    return port, {source_name = item.source_name, kind = "wire", port = port.Label, wire = wire.Label,
                  pin_point_m = item.pin_point_m, shell_point_m = item.shell_point_m,
                  pin_distance_m = pin_error, shell_distance_m = shell_error,
                  wire_radius_m = number(edge.LocalWireRadius), wire_length_m = edge.Length,
                  source = source and source.Label or nil, source_peak_v = source and number(source.Magnitude) or 0,
                  phase_deg = source and number(source.Phase) or item.phase_deg,
                  incident_peak_v = item.incident_peak_v, series_ohm = number(load.ImpedanceReal)}
end

local function box_coordinates(entity)
    local box = entity.BoundingBox
    local a, b = box.Corner1, box.Corner2
    return {math.min(a.X, b.X), math.min(a.Y, b.Y), math.min(a.Z, b.Z),
            math.max(a.X, b.X), math.max(a.Y, b.Y), math.max(a.Z, b.Z)}
end

local function aperture_matches(entity, item, lift)
    local aperture = item.aperture
    local box, axis = box_coordinates(entity), aperture.axis + 1
    for i = 1, 3 do
        local centre = item.centre_m[i] + (i == 3 and lift or 0)
        if math.abs((box[i] + box[i + 3]) / 2 - centre) > 1e-8 then return false end
        local width = box[i + 3] - box[i]
        local radius = aperture.outer_radius_m
        if (i == axis and width > 1e-8) or (i ~= axis and (width <= radius or width > 2 * radius + 1e-8)) then
            return false
        end
    end
    return true
end

local function add_coax(project, item, part, configuration)
    assert(part.Regions.Count == 1, "A coax fill must have one dielectric region")
    local region = part.Regions[1]
    region.SolutionMethod = cf.Enums.RegionSolutionMethodEnum.FEM
    assert(region.SolutionMethod == cf.Enums.RegionSolutionMethodEnum.FEM, "Could not select FEM for coax fill")
    local aperture
    for i = 1, part.Faces.Count do
        local face = part.Faces[i]
        if aperture_matches(face, item, 0) then
            assert(not aperture, "Found multiple candidate dielectric end faces: " .. item.source_name)
            aperture = face
        end
    end
    assert(aperture, "Could not find the measured annular end face: " .. item.source_name)
    local mesh_size = item.gap_m / 3
    aperture.LocalMeshSize = mesh_size
    match(aperture.LocalMeshSize, mesh_size, "aperture mesh size")
    local port = project.Contents.Ports:AddFEMModalPort({aperture})
    port.Label = "coax_port_" .. item.source_name
    local source = configuration.Sources:AddFEMModalSource(port)
    source.Label = "excitation_" .. item.source_name
    source.Magnitude = item.modal_amplitude
    source.Phase = item.phase_deg
    match(source.Magnitude, item.modal_amplitude, "modal source amplitude")
    match(source.Phase, item.phase_deg, "modal source phase")
    return port, {source_name = item.source_name, kind = "coax_waveguide", port = port.Label,
                  port_type = port.Type, source_type = source.Type, source = source.Label,
                  source_amplitude = number(source.Magnitude), incident_power_w = number(source.Magnitude)^2 / 2,
                  phase_deg = number(source.Phase), mesh_size_m = mesh_size,
                  dielectric = item.aperture.dielectric, medium = region.Medium.Label}
end

local function finish_assembly(project, ground, items, ports, audit)
    local geometry = project.Contents.Geometry
    local components, references = {}, {}
    local lift = ground.model_lift_m
    for i = 1, geometry.Count do
        local part = geometry[i]
        local list = part.Included and components or references
        list[#list + 1] = part
    end
    local function translate(part)
        part.Transforms:AddTranslate(cf.Point(0, 0, 0), cf.Point(0, 0, lift))
    end
    local assembly = #components > 1 and geometry:Union(components) or assert(components[1])
    assembly.Label = "converted_assembly"
    assert(not assembly.Faulty, "Whole-model union produced faulty geometry")
    local before = box_coordinates(assembly)
    translate(assembly)
    for _, part in ipairs(references) do translate(part) end
    local after = box_coordinates(assembly)
    for i = 1, 6 do match(after[i] - before[i], i % 3 == 0 and lift or 0, "assembly translation") end
    assert(after[3] > ground.elevation_m + 1e-8, "Assembly still touches or crosses the ground")
    assert(geometry.Count == 1 + #references and project.Contents.Ports.Count == #items,
           "Whole-model union did not retain the expected assembly, references, or ports")

    local modal_media = {}
    for i = 1, assembly.Regions.Count do
        local region = assembly.Regions[i]
        if region.SolutionMethod == cf.Enums.RegionSolutionMethodEnum.FEM then
            local label = region.Medium.Label
            modal_media[label] = (modal_media[label] or 0) + 1
        end
    end
    for i, item in ipairs(items) do
        local entry = audit[i]
        if item.kind == "coax_waveguide" then
            assert(aperture_matches(ports[i], item, lift), "Modal port lost the translated aperture: " .. item.source_name)
            assert(modal_media[entry.medium], "Coax fill lost its FEM region after union: " .. item.source_name)
            entry.translated_aperture_bounds_m = box_coordinates(ports[i])
        else
            local edge = ports[i].Wire
            match(edge.Length, item.gap_m, "wire length after assembly union")
            match(edge.LocalWireRadius, item.wire_radius_m, "wire radius after assembly union")
        end
        entry.connected_assembly = assembly.Label
    end
    return {label = assembly.Label, input_components = #components, inactive_references = #references,
            lift_m = lift, before_bounds_m = before, after_bounds_m = after,
            minimum_ground_clearance_m = after[3] - ground.elevation_m,
            faces = assembly.Faces.Count, regions = assembly.Regions.Count,
            fem_regions_by_medium = modal_media}
end

return function(project, manifest, parts)
    local spec = manifest.simulation
    assert(spec.kind == "hfss_ports_multilayer", "Regenerate the electromagnetic manifest for this importer")
    local results = {limitations = spec.limitations, mesh = {status = "configured", surface_limits_m = {}}}
    results.ground = setup_ground(project, spec.ground)
    local contents = project.Contents
    local configurations = contents.SolutionConfigurations
    configurations:SetLoadsPerConfiguration()
    configurations:SetSourcesPerConfiguration()
    local frequency = configurations.GlobalFrequency
    local props = frequency:GetProperties()
    local f = spec.frequency
    props.RangeType = cf.Enums.FrequencyRangeTypeEnum.LinearSpacedDiscrete
    props.Start, props.End, props.NumberOfDiscreteValues = f.start_hz, f.stop_hz, f.count
    frequency:SetProperties(props)
    match(frequency.Start, f.start_hz, "sweep start")
    match(frequency.End, f.stop_hz, "sweep end")
    match(frequency.NumberOfDiscreteValues, f.count, "sweep points")
    results.frequency = {start_hz = number(frequency.Start), stop_hz = number(frequency.End),
                         count = number(frequency.NumberOfDiscreteValues)}

    for _, item in ipairs(manifest.objects) do
        local part = parts[item.source_name]
        if part and not item.reference_only_reason then
            local medium = manifest.materials[item.material]
            if medium and medium.kind == "isotropic_dielectric" then
                for i = 1, part.Regions.Count do
                    part.Regions[i].SolutionMethod = cf.Enums.RegionSolutionMethodEnum.SEP
                    assert(part.Regions[i].SolutionMethod == cf.Enums.RegionSolutionMethodEnum.SEP,
                           "Could not select MoM/SEP dielectric region")
                end
            end
            local limit = spec.mesh.surface_limits_m[item.source_name]
            if limit then
                for i = 1, part.Faces.Count do
                    part.Faces[i].LocalMeshSize = limit
                    match(part.Faces[i].LocalMeshSize, limit, "surface mesh limit")
                end
                results.mesh.surface_limits_m[item.source_name] = limit
            end
        end
    end
    project.Mesher.Settings.MeshSizeOption = cf.Enums.MeshSizeOptionEnum.Standard
    results.mesh.strategy = "CADFEKO standard sizing with audited local surface and wire limits"
    results.solver = spec.solver

    for i = 1, configurations.Count do
        configurations[i].Included = false
    end
    local driven = configurations:AddStandardConfiguration()
    driven.Label = "HFSS_incident_excitation"
    local ports, port_audit = {}, {}
    for i, item in ipairs(spec.ports) do
        if item.kind == "coax_waveguide" then
            ports[i], port_audit[i] = add_coax(project, item, assert(parts[item.aperture.dielectric]), driven)
        else
            assert(item.kind == "wire", "Unsupported electromagnetic port kind")
            ports[i], port_audit[i] = add_wire(project, item, parts, driven)
        end
    end
    results.ports = port_audit
    results.driven_configuration = driven.Label
    local network = configurations:AddMultiportSParameter(ports)
    network.Label = "HFSS_port_network"
    local ports_table = network.SParameter.PortProperties
    assert(ports_table:Count() == #ports, "Unexpected number of S-parameter ports")
    for i, item in ipairs(spec.ports) do
        local settings = ports_table:Get(i)
        assert(settings.Terminal.Label == ports[i].Label, "S-parameter port order differs")
        settings.Active = true
        if item.kind == "wire" then
            settings.Impedance = item.resistance_ohm
            match(settings.Impedance, item.resistance_ohm, "network reference impedance")
            port_audit[i].network_reference_ohm = number(settings.Impedance)
        else
            port_audit[i].network_reference = "native FEM modal normalization"
        end
    end
    network.SParameter.TouchstoneExportEnabled = true
    results.s_parameter_configuration = network.Label
    results.assembly = finish_assembly(project, spec.ground, spec.ports, ports, port_audit)
    return results
end
