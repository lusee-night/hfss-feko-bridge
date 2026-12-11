"""Versioned manifest, variable conversion, and rigid-motion planning."""

import ast
import hashlib
import json
import math
import re
from pathlib import Path, PurePosixPath

SCHEMA = "1.0"
LENGTHS = {"m": 1.0, "meter": 1.0, "mm": 0.001, "cm": 0.01,
           "um": 1e-6, "nm": 1e-9, "in": 0.0254, "mil": 0.0000254, "ft": 0.3048}
UNITS = {
    **{name: ("length", scale) for name, scale in LENGTHS.items()},
    "deg": ("angle", 1), "rad": ("angle", 180 / math.pi),
    "Hz": ("frequency", 1), "kHz": ("frequency", 1e3),
    "MHz": ("frequency", 1e6), "GHz": ("frequency", 1e9),
    "": ("scalar", 1),
}
NUMBER = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
TOKEN = re.compile(rf"(?P<number>{NUMBER})(?:\s*(?P<unit>[A-Za-z]+))?"
                   r"|(?P<name>\$?[A-Za-z_]\w*)|(?P<operator>[-+*/()])", re.ASCII)
SAFE_STEM = re.compile(r"[a-z][a-z0-9_]*_[a-f0-9]{16}", re.ASCII)
FALLBACK_SCHEMAS = ("AP242", "AP214", "AP203")


class BridgeError(ValueError):
    """An input or conversion condition which requires action."""


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, data):
    with Path(path).open("x", encoding="utf-8", newline="\n") as output:
        json.dump(data, output, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
        output.write("\n")


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def label(name, prefix="cad"):
    cleaned = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40]
    return f"{prefix}_{cleaned}_{hashlib.sha256(name.encode()).hexdigest()[:16]}"


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def step_protocol(path):
    with path.open("rb") as handle:
        header = handle.read(65536).split(b"ENDSEC;", 1)[0].upper()
    schema = re.search(rb"FILE_SCHEMA\s*\(\((.*?)\)\)\s*;", header, re.S)
    if not header.lstrip().startswith(b"ISO-10303-21;") or not schema:
        return "unknown"
    value = schema[1]
    if b"AP242" in value or re.search(rb"\{\s*1\s+0\s+10303\s+442\b", value):
        return "AP242"
    if b"AUTOMOTIVE_DESIGN" in value:
        return "AP214"
    if b"CONFIG_CONTROL_DESIGN" in value:
        return "AP203"
    return "unknown"


def material_record(name, raw, surface_metal=False):
    if name.casefold() == "pec":
        return {"kind": "pec"}
    if name.casefold() in {"vacuum", "air"}:
        return {"kind": "unsupported", "reason": "Review simulation volumes and surrounding medium."}
    result = {"kind": "unsupported", "raw": raw}
    if name.casefold().startswith("pml"):
        return {**result, "reason": "HFSS absorbing layer requires operator review."}
    try:
        if raw["coordinate_model"] != "Cartesian" or raw["modifiers"]:
            raise ValueError
        epsilon, loss, conductivity, mu, magnetic_loss = (
            float(raw[key]) for key in ("epsilon_r", "loss_tangent", "conductivity_S_m",
                                        "mu_r", "magnetic_loss")
        )
        if not all(map(finite, (epsilon, loss, conductivity, mu, magnetic_loss))):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return {**result, "reason": "Material lacks verified constant isotropic properties."}
    if epsilon == 1 and loss == 0 and conductivity > 0 and mu > 0 and magnetic_loss >= 0:
        if surface_metal:
            return {"kind": "surface_metal", "conductivity_S_m": conductivity,
                    "mu_r": mu, "magnetic_loss": magnetic_loss, "raw": raw}
        return {**result, "reason": "Finite conductor requires explicit approval of a surface-metal approximation."}
    if epsilon > 1 and loss >= 0 and conductivity >= 0 and mu == 1 and magnetic_loss == 0:
        if conductivity > 0 and loss > 0:
            return {**result, "reason": "FEKO's frequency-independent dielectric requires one loss representation."}
        return {"kind": "isotropic_dielectric", "epsilon_r": epsilon, "loss_tangent": loss,
                "conductivity_S_m": conductivity, "raw": raw}
    return {**result, "reason": "Material is outside the supported isotropic models."}


def variable_plan(variables, frozen=()):
    """Build CADFEKO arithmetic expressions in metres, degrees, Hz and scalars."""
    ordered, failed, active = {}, {}, []

    def translate(name):
        if name in ordered:
            return ordered[name]
        if name in failed:
            raise BridgeError(failed[name])
        if name in active:
            raise BridgeError("Cyclic dependency: " + " -> ".join([*active, name]))
        if name not in variables:
            raise BridgeError(f"Unknown variable or unsupported function: {name}")
        active.append(name)
        try:
            entry = variables[name]
            dimension, factor = UNITS[entry["unit"]]
            if not finite(entry.get("evaluated")):
                raise BridgeError("No finite HFSS value available for checking")
            value = entry["evaluated"] * factor
            dependencies = []
            if name in frozen:
                expression = repr(value)
            else:
                expression, inferred = convert(entry["expression"], dependencies)
                if inferred != dimension:
                    raise BridgeError(f"Expression dimension {inferred} differs from {dimension}")
            ordered[name] = {"source_name": name, "label": label(name, "var"),
                             "expression": expression, "value": value, "dimension": dimension,
                             "dependencies": list(dict.fromkeys(dependencies)), "frozen": name in frozen}
            return ordered[name]
        except (BridgeError, KeyError, SyntaxError, OverflowError, RecursionError) as exc:
            failed[name] = str(exc) or "Unsupported unit or expression"
            raise BridgeError(failed[name]) from exc
        finally:
            active.pop()

    def convert(expression, dependencies):
        atoms, parts = {}, []
        position = 0
        expression = expression.strip()
        while position < len(expression):
            if expression[position].isspace():
                position += 1
                continue
            match = TOKEN.match(expression, position)
            if not match:
                raise BridgeError(f"Unsupported expression syntax near {expression[position:]!r}")
            if match["operator"]:
                parts.append(match["operator"])
            else:
                key = f"atom{len(atoms)}"
                atoms[key] = match
                parts.append(key)
            position = match.end()

        def render(node):
            if isinstance(node, ast.Name):
                token = atoms[node.id]
                if token["name"]:
                    dependency = token["name"]
                    item = translate(dependency)
                    dependencies.append(dependency)
                    return item["label"], item["dimension"]
                dimension, factor = UNITS[token["unit"] or ""]
                converted = float(token["number"]) * factor
                if not finite(converted):
                    raise BridgeError("Nonfinite literal")
                return repr(converted), dimension
            if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
                content, dimension = render(node.operand)
                sign = "-" if isinstance(node.op, ast.USub) else "+"
                return f"({sign}{content})", dimension
            if isinstance(node, ast.BinOp):
                left, left_type = render(node.left)
                right, right_type = render(node.right)
                if isinstance(node.op, (ast.Add, ast.Sub)) and left_type == right_type:
                    op = "+" if isinstance(node.op, ast.Add) else "-"
                    return f"({left}{op}{right})", left_type
                if isinstance(node.op, ast.Mult) and "scalar" in (left_type, right_type):
                    dimension = right_type if left_type == "scalar" else left_type
                    return f"({left}*{right})", dimension
                if isinstance(node.op, ast.Div) and (right_type == "scalar" or left_type == right_type):
                    dimension = "scalar" if left_type == right_type else left_type
                    return f"({left}/{right})", dimension
            raise BridgeError("Only dimension-compatible +, -, *, / and parentheses are supported")

        return render(ast.parse(" ".join(parts), mode="eval").body)

    if set(frozen) - variables.keys():
        raise BridgeError("freeze_variables contains an undeclared variable")
    for name in sorted(variables):
        try:
            translate(name)
        except BridgeError:
            continue
    return list(ordered.values()), failed


def motion_plan(operations, target, reference, unit_scale):
    """Undo baked world-axis operations in reverse, then apply the target sequence."""
    active = {"operator_verified", "verified"}
    forward, reverse = [], []

    def motion_value(operand, dimension):
        if finite(operand):
            return repr(operand), operand
        if not isinstance(operand, str) or operand not in target or operand not in reference:
            raise BridgeError(f"Motion operand {operand!r} needs a supported declared variable")
        nominal, baked = target[operand], reference[operand]
        if nominal["dimension"] != dimension or baked["dimension"] != dimension:
            raise BridgeError(f"Wrong units for motion variable {operand!r}, expected {dimension}")
        if nominal["frozen"]:
            raise BridgeError(f"Motion variable {operand!r} is frozen")
        factor = unit_scale if dimension == "length" else 1.0
        return f"({nominal['label']}/{factor!r})", baked["value"] / factor

    for order, operation in enumerate(operations, start=1):
        if (operation.get("confidence") not in active or operation.get("frame") != "world"
                or operation.get("order") != order):
            raise BridgeError("Motion requires consecutive order, world axes and operator verification")
        kind = operation.get("kind")
        if kind == "rotate":
            pivot = operation.get("pivot")
            axis = operation.get("axis")
            if not all(isinstance(vector, list) and len(vector) == 3 and all(map(finite, vector))
                       for vector in (pivot, axis)) or not any(axis):
                raise BridgeError("Rotation requires a finite three-coordinate pivot and nonzero axis")
            angle, baked = motion_value(operation.get("angle_deg"), "angle")
            fixed = {"kind": kind, "pivot": pivot, "axis": axis}
            forward.append({**fixed, "angle_deg": angle})
            if baked:
                reverse.append({**fixed, "angle_deg": repr(-baked)})
        elif kind == "translate":
            vector = operation.get("delta")
            if not isinstance(vector, list) or len(vector) != 3:
                raise BridgeError("Translation requires three displacement operands")
            values = [motion_value(operand, "length") for operand in vector]
            forward.append({"kind": kind, "delta": [expression for expression, _ in values]})
            if any(baked for _, baked in values):
                reverse.append({"kind": kind, "delta": [repr(-baked) for _, baked in values]})
        else:
            raise BridgeError(f"Unsupported transform kind {kind!r}")
    return list(reversed(reverse)) + forward


def geometry_path(manifest_path, relative):
    if not isinstance(relative, str) or "\\" in relative:
        raise BridgeError("Geometry path must use forward slashes")
    path = PurePosixPath(relative)
    if (path.as_posix() != relative or len(path.parts) != 2 or path.parts[0] != "geometry"
            or path.suffix not in (".x_t", ".step") or not SAFE_STEM.fullmatch(path.stem)):
        raise BridgeError(f"Invalid geometry path {relative!r}")
    root = manifest_path.resolve().parent
    resolved = (root / relative).resolve()
    if not resolved.is_relative_to(root):
        raise BridgeError(f"Geometry resolves outside its bundle: {relative}")
    return resolved
