-- Import a validated bridge manifest. CADFEKO's Lua interpreter supplies cf.
local job = assert(bridge_job, "Launch through feko_import.py, or supply bridge_job.")
local json = dofile(job.script_dir .. "/lua/json.lua")
local function read(path)
    local handle = assert(io.open(path, "rb"))
    local data = handle:read("*a")
    handle:close()
    return data
end

local report = {schema_version = "1.0", status = "failed", objects = {}, variables = {}, poses = {}}
local function close_enough(a, b, tolerance)
    return type(a) == "number" and type(b) == "number"
        and math.abs(a - b) <= tolerance + 1e-9 * math.max(math.abs(a), math.abs(b))
end

local function point(coordinates)
    return cf.Point(coordinates[1], coordinates[2], coordinates[3])
end

local function bounds(part)
    local box = part.BoundingBox
    local a, b = box.Corner1, box.Corner2
    return {math.min(a.X, b.X), math.min(a.Y, b.Y), math.min(a.Z, b.Z),
            math.max(a.X, b.X), math.max(a.Y, b.Y), math.max(a.Z, b.Z)}
end

local function check_bounds(actual, expected, tolerance, context)
    for index = 1, 6 do
        assert(close_enough(actual[index], expected[index], tolerance),
               ("%s bounding coordinate %d: FEKO %.12g, HFSS %.12g")
               :format(context, index, actual[index], expected[index]))
    end
end

local function check_enclosure(actual, expected, tolerance, context)
    for index = 1, 3 do
        assert(actual[index] <= expected[index] + tolerance
               and actual[index + 3] >= expected[index + 3] - tolerance,
               context .. " transformed bounding box does not enclose the HFSS geometry")
    end
end

local function read_face_centres(part)
    local centres = {}
    for index = 1, part.Faces.Count do
        local centre = part.Faces[index].CentreOfGravity
        centres[index] = {centre.X, centre.Y, centre.Z}
    end
    return centres
end

local function check_centres(actual, expected, tolerance, context)
    local matched = {}
    assert(#actual >= #expected and #expected >= 3, context .. " requires at least three face centres")
    for _, centre in ipairs(expected) do
        local selected
        for index, point in ipairs(actual) do
            if not matched[index] and close_enough(point[1], centre[1], tolerance)
                and close_enough(point[2], centre[2], tolerance)
                and close_enough(point[3], centre[3], tolerance) then
                selected = index
                break
            end
        end
        assert(selected, ("%s did not find transformed face centre %.12g, %.12g, %.12g")
               :format(context, centre[1], centre[2], centre[3]))
        matched[selected] = true
    end
end

local function assign_material(part, entry, definitions, media, cached)
    if entry.material_reason then
        return {status = "manual", reason = entry.material_reason}
    end
    local material = assert(definitions[entry.material], "Missing material definition")
    local medium = cached[entry.material]
    if material.kind == "pec" then
        medium = media.PerfectElectricConductor
    elseif material.kind == "isotropic_dielectric" then
        if not medium then
            medium = media.Dielectric:AddDielectric()
            medium.Label = entry.label .. "_media"
            local modelling = medium.DielectricModelling
            modelling.DefinitionMethod = cf.Enums.MediumDielectricDefinitionMethodEnum.FrequencyIndependent
            modelling.RelativePermittivity = material.epsilon_r
            if material.conductivity_S_m > 0 then
                modelling.ConductivityType = cf.Enums.MediumDielectricConductivityTypeEnum.Conductivity
                modelling.Conductivity = material.conductivity_S_m
            else
                modelling.ConductivityType = cf.Enums.MediumDielectricConductivityTypeEnum.LossTangent
                modelling.LossTangent = material.loss_tangent
            end
        end
    elseif material.kind == "surface_metal" then
        if not medium then
            medium = media.Metallic:AddMetal(material.mu_r, material.magnetic_loss, material.conductivity_S_m)
            medium.Label = entry.label .. "_media"
        end
    else
        error("Unexpected material kind " .. tostring(material.kind))
    end
    cached[entry.material] = medium
    if material.kind == "surface_metal" then
        -- A closed solid's default PEC region prevents assignment of metallic faces.
        for index = 1, part.Regions.Count do
            part.Regions[index].Medium = media.FreeSpace
            assert(part.Regions[index].Medium.Label == media.FreeSpace.Label,
                   "Surface-metal backing region is not free space on " .. entry.source_name)
        end
    end
    local targets = material.kind == "isotropic_dielectric" and part.Regions or part.Faces
    assert(targets.Count > 0, "No applicable face or volume region on " .. entry.source_name)
    for index = 1, targets.Count do
        targets[index].Medium = medium
        local actual = targets[index].Medium.Label
        assert(actual == medium.Label, ("Medium readback on %s entity %d was %s, expected %s")
               :format(entry.source_name, index, actual, medium.Label))
        if material.thickness_m then
            targets[index].Thickness = material.thickness_m
            local properties = targets[index]:GetProperties()
            assert(properties.ThicknessEnabled and
                   close_enough(tonumber(tostring(properties.Thickness)), material.thickness_m, 0),
                   "Surface thickness readback differs")
        end
    end
    local result = {status = "assigned", kind = material.kind, count = targets.Count,
                    target = material.kind == "isotropic_dielectric" and "regions" or "faces",
                    medium = medium.Label}
    if material.kind == "isotropic_dielectric" then
        local modelling = medium.DielectricModelling
        local sigma = material.conductivity_S_m > 0 and tonumber(tostring(modelling.Conductivity)) or 0
        local loss = material.conductivity_S_m == 0 and tonumber(tostring(modelling.LossTangent)) or 0
        local epsilon = tonumber(tostring(modelling.RelativePermittivity))
        assert(close_enough(epsilon, material.epsilon_r, 0) and close_enough(loss, material.loss_tangent, 0)
            and close_enough(sigma, material.conductivity_S_m, 0), "Dielectric constant or loss readback differs")
        result.epsilon_r, result.loss_tangent, result.conductivity_S_m = epsilon, loss, sigma
    elseif material.kind == "surface_metal" then
        result.backing = media.FreeSpace.Label
        result.conductivity_S_m = tonumber(tostring(medium.Conductivity))
        result.mu_r = tonumber(tostring(medium.RelativePermeability))
        result.magnetic_loss = tonumber(tostring(medium.LossTangent))
        result.thickness_m = material.thickness_m
        assert(close_enough(result.conductivity_S_m, material.conductivity_S_m, 0)
            and close_enough(result.mu_r, material.mu_r, 0)
            and close_enough(result.magnetic_loss, material.magnetic_loss, 0), "Metal readback differs")
    end
    return result
end

local function add_motion(part, entry)
    for _, operation in ipairs(entry.feko_motion or {}) do
        if operation.kind == "rotate" then
            local axis = operation.axis
            part.Transforms:AddRotate(point(operation.pivot), point(axis),
                                      operation.angle_deg)
        elseif operation.kind == "translate" then
            local transform = part.Transforms:AddTranslate(cf.Point(0, 0, 0), cf.Point(1, 1, 1))
            -- LocalCoordinate fields accept expressions. The fresh operator uses the global workplane.
            local properties = transform:GetProperties()
            properties.To.U = operation.delta[1]
            properties.To.V = operation.delta[2]
            properties.To.N = operation.delta[3]
            transform:SetProperties(properties)
        else
            error("Unknown transform kind " .. tostring(operation.kind))
        end
    end
end

local function run()
    local manifest = json.decode(read(job.manifest))
    report.warnings = manifest.warnings
    assert(manifest.schema_version == "1.0", "Unsupported manifest schema")
    assert(not io.open(job.output, "rb"), "Output exists. Choose a fresh directory.")
    local app = cf.Application.GetInstance()
    local project = app:NewProject()
    local geometry = project.Contents.Geometry
    local importer = project.Importer.Geometry
    local unit = manifest.source.model_units
    local scale = manifest.source.metres_per_unit
    local tolerance = job.tolerance_metres / scale
    local units = {meter = "Metres", m = "Metres", mm = "Millimetres",
                   cm = "Centimetres", ["in"] = "Inches", ft = "Feet"}
    local unit_options = cf.Enums.ModelUnitEnum
    if units[unit] then
        project.ModelAttributes.Unit = unit_options[units[unit]]
    else
        project.ModelAttributes.Unit = unit_options.Specified
        project.ModelAttributes.UnitFactor = scale
    end
    importer.HealingType = cf.Enums.ImportHealingTypeEnum.None
    importer.SimplifyModelEnabled = false
    importer.StitchTrimmedFacesEnabled = false
    importer.AutoStitchFaces = false
    importer.AutoMergeWires = false
    importer.ImportScaleFactor = 1 / scale
    report.model_units = unit
    report.healing = "disabled"
    local variables, expressions = {}, {}
    for _, entry in ipairs(manifest.feko_variables) do
        local variable = project.Definitions.Variables:Add(entry.label, entry.expression)
        assert(close_enough(variable.EvaluatedValue, entry.value, 0.0),
               "Variable evaluation differs for " .. entry.source_name)
        variables[entry.label] = variable
        expressions[entry.label] = entry.expression
        report.variables[#report.variables + 1] = {
            source_name = entry.source_name, label = entry.label, evaluated = variable.EvaluatedValue,
            expression = entry.expression, frozen = entry.frozen,
        }
    end
    local parts, media_cache = {}, {}
    local media = project.Definitions.Media
    for _, entry in ipairs(manifest.objects) do
        local result = {source_name = entry.source_name, status = entry.status, reason = entry.reason}
        report.objects[#report.objects + 1] = result
        if entry.status == "exported" then
            local filename = job.bundle .. "/" .. entry.geometry_file
            local count_before = geometry.Count
            local imported, parts_or_error = pcall(function() return importer:ImportFile(filename) end)
            if not imported and filename:sub(-5) == ".step" and geometry.Count == count_before then
                result.import_retry = "CADFEKO legacy two-step import"
                result.initial_import_error = tostring(parts_or_error)
                importer.UseTwoStepImportEnabled = true
                imported, parts_or_error = pcall(function() return importer:ImportFile(filename) end)
                importer.UseTwoStepImportEnabled = false
            end
            assert(imported, tostring(parts_or_error))
            local count_after = geometry.Count
            result.part_count = count_after - count_before
            assert(result.part_count == entry.expected_parts,
                   ("%s created %d top-level parts, expected %d")
                   :format(entry.source_name, result.part_count, entry.expected_parts))
            assert(type(parts_or_error) == "table" and #parts_or_error == entry.expected_parts,
                   "CADFEKO returned unexpected part handles for " .. entry.source_name)
            -- The tree collection can reorder when an imported part or a prior part is renamed.
            local part = parts_or_error[1]
            part.Label = entry.label
            parts[entry.source_name] = part
            result.label = part.Label
            result.reference_bbox = bounds(part)
            result.face_count = part.Faces.Count
            result.region_count = part.Regions.Count
            assert((entry.representation == "solid" and result.region_count >= 1)
                or (entry.representation == "sheet" and result.region_count == 0),
                "Unexpected volume topology for " .. entry.source_name)
            assert(result.face_count == entry.source_face_count,
                   "Face count changed during CAD import of " .. entry.source_name)
            assert(not part.Faulty, "CADFEKO reports faulty geometry: " .. entry.source_name)
            check_bounds(result.reference_bbox, entry.reference_bbox, tolerance, entry.source_name .. " reference")
            add_motion(part, entry)
            result.transform_count = #(entry.feko_motion or {})
            if entry.reference_only_reason then
                part.Included = false
                result.included = part.Included
                assert(result.included == false, "Could not inactivate reference geometry " .. entry.source_name)
                result.material = {status = "reference_only", reason = entry.reference_only_reason}
            else
                result.material = assign_material(part, entry, manifest.materials, media, media_cache)
            end
            result.status = "imported"
        end
    end
    for _, pose in ipairs(manifest.validation_poses) do
        for _, entry in ipairs(manifest.feko_variables) do
            local name = entry.label
            local value = pose.variable_values[name]
            variables[name].Expression = value == nil and expressions[name] or value
        end
        local sample = {name = pose.name, feko_bounds = {}, feko_face_centres = {}}
        report.poses[#report.poses + 1] = sample
        for _, entry in ipairs(manifest.objects) do
            local part = parts[entry.source_name]
            if part then
                local actual = bounds(part)
                sample.feko_bounds[entry.source_name] = actual
                local context = pose.name .. " " .. entry.source_name
                local expected_centres = pose.hfss_face_centres[entry.source_name]
                if expected_centres then
                    -- CADFEKO can return a conservative enclosing box for transformed imported CAD.
                    check_enclosure(actual, pose.hfss_bounds[entry.source_name], tolerance, context)
                    local centres = read_face_centres(part)
                    sample.feko_face_centres[entry.source_name] = centres
                    check_centres(centres, expected_centres, tolerance, context)
                else
                    check_bounds(actual, pose.hfss_bounds[entry.source_name], tolerance, context)
                end
            end
        end
    end
    for _, entry in ipairs(manifest.feko_variables) do
        variables[entry.label].Expression = expressions[entry.label]
    end
    for _, result in ipairs(report.objects) do
        if result.status == "imported" then
            local part = parts[result.source_name]
            assert(not part.Faulty, "Faulty geometry after the target motion: " .. result.source_name)
            result.target_bbox = bounds(part)
        end
    end
    if manifest.simulation then
        local apply_simulation = dofile(job.script_dir .. "/feko_em.lua")
        report.simulation = apply_simulation(project, manifest, parts)
    end
    app:SaveAs(job.output)
    local output = assert(io.open(job.output, "rb"), "CADFEKO did not save the CFX")
    local size = output:seek("end")
    output:close()
    assert(size and size > 0, "CADFEKO saved an empty CFX")
    report.status = "saved"
    report.output = job.output
end

local success, reason = xpcall(run, debug.traceback)
if not success then
    report.error = tostring(reason)
end
local destination = assert(io.open(job.report, "wb"))
destination:write(json.encode(report), "\n")
destination:close()
if not success then
    error(reason)
end
