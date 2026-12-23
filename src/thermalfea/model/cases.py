"""Dimensioned parameters, configuration overlays and versioned templates.

Parameter values and ranges are entered in their declared units. Expressions and
resolved model fields use SI. Expressions admit numbers, named parameters, pi (or π),
parentheses, unary signs, +, -, *, / and literal integer powers from -12 to 12.
Absolute temperatures can be subtracted from each other or shifted by differences.
Use quantity="temperature_difference" (or a delta_ unit prefix) for differences.
"""

from __future__ import annotations

import ast
import hashlib
import json
import keyword
import math
import operator
import os
import tempfile
import unicodedata
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, fields, replace
from graphlib import CycleError, TopologicalSorter
from numbers import Real
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..core.errors import ModelError
from ..core.forms import FieldSpec, form_for
from ..core.functions import Constant
from ..core.units import QUANTITIES, UnitSettings, to_si, units_of
from ..materials import library
from .bcs import Stream
from .geometry_edit import TRANSFORM_PARAMS, validate_op
from .geometry_ops import GeometryOp, ImportFile, Transform
from .identity import duplicate, ensure_ids
from .model import Model, RegionAssignment
from .serialize import from_json, to_json
from .settings import MeshSettings, Refinement, SolutionSettings

# Mass, length, time, temperature and angle. Angle is tracked independently so
# a rotation cannot accidentally be driven by a dimensionless scale factor.
_Dim = tuple[int, int, int, int, int]
_DIMENSIONS: dict[str | None, _Dim] = {
    None: (0, 0, 0, 0, 0),
    "length": (0, 1, 0, 0, 0),
    "area": (0, 2, 0, 0, 0),
    "volume": (0, 3, 0, 0, 0),
    "temperature": (0, 0, 0, 1, 0),
    "temperature_difference": (0, 0, 0, 1, 0),
    "conductivity": (1, 1, -3, -1, 0),
    "htc": (1, 0, -3, -1, 0),
    "heat_flux": (1, 0, -3, 0, 0),
    "heat_gen": (1, -1, -3, 0, 0),
    "power": (1, 2, -3, 0, 0),
    "density": (1, -3, 0, 0, 0),
    "specific_heat": (0, 2, -2, -1, 0),
    "time": (0, 0, 1, 0, 0),
    "mass_flow": (1, 0, -1, 0, 0),
    "pressure": (1, -1, -2, 0, 0),
    "velocity": (0, 1, -1, 0, 0),
    "angle": (0, 0, 0, 0, 1),
}
_DIMENSIONLESS = _DIMENSIONS[None]
_PI = {"pi", "π"}
_TEMPERATURE_UNITS = {"°C": "degC", "°F": "degF", "Δ°C": "delta_degC",
                      "Δ°F": "delta_degF", "ΔK": "delta_K"}
_UNIT_QUANTITY = {
    unit: quantity
    for quantity in QUANTITIES
    if quantity != "temperature_difference"
    for unit in units_of(quantity)
}
_MAX_EXPRESSION_LENGTH = 2048
_MAX_EXPRESSION_NODES = 128
_MAX_POWER = 12
_TEMPLATE_FORMAT = 1


def _mapping(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not all(isinstance(k, str) for k in value):
        raise ModelError(f"{where}: expected a mapping with string keys")
    return value


def _number(value: Any, where: str) -> float:
    try:
        if isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value):
            return float(value)
    except OverflowError:
        pass
    raise ModelError(f"{where}: expected a finite number")


@dataclass(frozen=True)
class _Value:
    number: float | None
    dim: _Dim = _DIMENSIONLESS
    absolute: bool = False

    def check(self, quantity: str | None, where: str) -> None:
        if self.dim != _DIMENSIONS[quantity]:
            raise ModelError(f"{where}: incompatible dimension, expected {quantity or 'unitless'}")
        if self.absolute != (quantity == "temperature"):
            expected = ("an absolute temperature" if quantity == "temperature"
                        else "a temperature difference explicitly designated as such")
            raise ModelError(f"{where}: expected {expected}")


def _quantity(spec: Mapping[str, Any], where: str) -> tuple[str | None, str]:
    raw_unit = spec.get("unit", "1")
    if not isinstance(raw_unit, str):
        raise ModelError(f"{where}: unit must be a string")
    unit = _TEMPERATURE_UNITS.get(raw_unit, raw_unit)
    quantity = spec.get("quantity")
    has_delta = unit.startswith("delta_")
    if has_delta:
        if quantity not in (None, "temperature_difference"):
            raise ModelError(f"{where}: a delta unit requires temperature_difference")
        quantity, unit = "temperature_difference", unit.removeprefix("delta_")
    elif quantity == "temperature_difference" and unit in ("degC", "degF"):
        raise ModelError(
            f"{where}: {raw_unit!r} as a temperature difference requires an explicit delta "
            "designation (such as 'delta_degC', 'Δ°C', 'delta_degF', or 'delta_K')"
        )
    if unit in ("", "1") and quantity in (None, "dimensionless"):
        return None, "1"
    if unit == "m^3" and quantity in (None, "volume"):
        return "volume", unit
    inferred = _UNIT_QUANTITY.get(unit)
    if quantity is None:
        quantity = inferred
    if quantity not in QUANTITIES or unit not in units_of(quantity):
        raise ModelError(f"{where}: invalid unit {unit!r} for quantity {quantity!r}")
    return quantity, unit


def _convert(value: Any, quantity: str | None, unit: str, where: str) -> float:
    result = _number(value, where)
    if quantity not in (None, "volume"):
        field = "temperature" if quantity == "temperature_difference" else quantity
        result = _number(to_si(result, quantity, UnitSettings(**{field: unit})), where)
    if quantity == "temperature" and result < 0:
        raise ModelError(f"{where}: absolute temperature is below 0 K")
    return result


_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _power(node: ast.expr, where: str) -> int:
    sign = 1
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        sign = -1 if isinstance(node.op, ast.USub) else 1
        node = node.operand
    if isinstance(node, ast.Constant) and type(node.value) is int and abs(node.value) <= _MAX_POWER:
        return sign * node.value
    raise ModelError(f"{where}: powers must be literal integers from -{_MAX_POWER} to {_MAX_POWER}")


def _parse(expression: Any, where: str) -> tuple[ast.expr, set[str]]:
    if not isinstance(expression, str) or len(expression) > _MAX_EXPRESSION_LENGTH:
        raise ModelError(f"{where}: expected an expression of up to {_MAX_EXPRESSION_LENGTH} chars")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except (SyntaxError, RecursionError, ValueError) as exc:
        raise ModelError(f"{where}: invalid parameter expression") from exc
    names: set[str] = set()
    for index, node in enumerate(ast.walk(tree)):
        if index >= _MAX_EXPRESSION_NODES:
            raise ModelError(f"{where}: parameter expression has too many terms")
        if isinstance(node, ast.Name) and node.id not in _PI:
            names.add(node.id)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            _power(node.right, where)
        elif isinstance(node, ast.Constant):
            _number(node.value, where)
        elif not isinstance(node, (ast.Expression, ast.Name, ast.Load, ast.UnaryOp, ast.BinOp,
                                   ast.Pow, *_BINARY, *_UNARY)):
            raise ModelError(f"{where}: unsupported syntax {type(node).__name__}")
    return tree.body, names


def _expression(node: ast.expr, values: Mapping[str, _Value], where: str) -> _Value:
    if isinstance(node, ast.Name):
        return _Value(math.pi) if node.id in _PI else values[node.id]
    if isinstance(node, ast.Constant):
        return _Value(_number(node.value, where))
    if isinstance(node, ast.UnaryOp):
        value = _expression(node.operand, values, where)
        if value.absolute and isinstance(node.op, ast.USub):
            raise ModelError(f"{where}: cannot negate an absolute temperature")
        number = None if value.number is None else _UNARY[type(node.op)](value.number)
        return replace(value, number=number)
    if not isinstance(node, ast.BinOp):
        raise ModelError(f"{where}: invalid arithmetic expression")
    a = _expression(node.left, values, where)
    if isinstance(node.op, ast.Pow):
        if a.absolute:
            raise ModelError(f"{where}: cannot raise an absolute temperature to a power")
        exponent = _power(node.right, where)
        number = None if a.number is None else _number(a.number**exponent, where)
        return _Value(number, tuple(dim * exponent for dim in a.dim))
    b = _expression(node.right, values, where)
    if isinstance(node.op, (ast.Add, ast.Sub)):
        if a.dim != b.dim:
            raise ModelError(f"{where}: incompatible dimensions in addition or subtraction")
        if isinstance(node.op, ast.Add):
            if a.absolute and b.absolute:
                raise ModelError(f"{where}: cannot add two absolute temperatures")
            absolute = a.absolute or b.absolute
        else:
            if b.absolute and not a.absolute:
                raise ModelError(
                    f"{where}: cannot subtract an absolute temperature from a difference"
                )
            absolute = a.absolute and not b.absolute
        dim = a.dim
    else:
        if a.absolute or b.absolute:
            raise ModelError(f"{where}: cannot multiply or divide an absolute temperature")
        combine = operator.add if isinstance(node.op, ast.Mult) else operator.sub
        dim = tuple(combine(i, j) for i, j in zip(a.dim, b.dim, strict=True))
        absolute = False
    number = None
    if a.number is not None and b.number is not None:
        number = _number(_BINARY[type(node.op)](a.number, b.number), where)
    return _Value(number, dim, absolute)


def _evaluate(
    model: Model, overrides: Mapping[str, Any], *, allow_missing: bool = False
) -> dict[str, _Value]:
    parameters = _mapping(model.parameters, "parameters")
    unknown = sorted(overrides.keys() - parameters.keys())
    if unknown:
        raise ModelError(f"unknown parameter override(s): {', '.join(unknown)}")
    units: dict[str, tuple[str | None, str]] = {}
    expressions: dict[str, ast.expr] = {}
    graph: dict[str, set[str]] = {}
    for name, spec in parameters.items():
        where = f"parameter {name!r}"
        if (not name.isidentifier() or keyword.iskeyword(name)
                or unicodedata.normalize("NFKC", name) != name or name in _PI):
            raise ModelError(f"{where}: use a named identifier other than pi or π")
        spec = _mapping(spec, where)
        units[name] = _quantity(spec, where)
        graph[name] = set()
        if spec.get("expression") is not None:
            if name in overrides:
                raise ModelError(f"{where}: derived values cannot be overridden")
            expressions[name], graph[name] = _parse(spec["expression"], where)
            missing = sorted(graph[name] - parameters.keys())
            if missing:
                raise ModelError(f"{where}: unknown parameter(s) {', '.join(missing)}")
    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ModelError(f"parameter cycle: {' -> '.join(exc.args[1])}") from exc

    values: dict[str, _Value] = {}
    missing_inputs = []
    for name in order:
        where = f"parameter {name!r}"
        spec = parameters[name]
        quantity, unit = units[name]
        bounds = {
            key: _convert(spec[key], quantity, unit, f"{where} {key}")
            for key in ("min", "max") if spec.get(key) is not None
        }
        low, high = bounds.get("min", -math.inf), bounds.get("max", math.inf)
        if low > high:
            raise ModelError(f"{where}: min exceeds max")
        if name in expressions:
            try:
                value = _expression(expressions[name], values, where)
            except ArithmeticError as exc:
                raise ModelError(f"{where}: invalid arithmetic domain ({exc})") from exc
            value.check(quantity, where)
        else:
            raw = overrides.get(name, spec.get("default"))
            if raw is None and name not in overrides:
                missing_inputs.append(name)
                number = None
            else:
                number = _convert(raw, quantity, unit, where)
            value = _Value(number, _DIMENSIONS[quantity], quantity == "temperature")
        if value.number is not None:
            if value.absolute and value.number < 0:
                raise ModelError(f"{where}: absolute temperature is below 0 K")
            if not low <= value.number <= high:
                raise ModelError(
                    f"{where}: value {value.number:g} SI is outside its declared range"
                )
        values[name] = value
    if missing_inputs and not allow_missing:
        raise ModelError(f"missing required parameter input(s): {', '.join(missing_inputs)}")
    return values


def evaluate_parameters(
    model: Model, overrides: Mapping[str, float] | None = None
) -> dict[str, float]:
    """Evaluate the independent and derived parameters in SI without editing the model.

    Supply numeric overrides in each independent parameter's declared units.
    """
    supplied = {} if overrides is None else _mapping(overrides, "parameter overrides")
    return {name: _number(value.number, name) for name, value in _evaluate(model, supplied).items()}


def _lookup(records: Sequence[Any], key: str, where: str, *labels: str) -> Any:
    def field(record: Any, name: str) -> Any:
        return record.get(name) if isinstance(record, Mapping) else getattr(record, name, None)

    ids = [record for record in records if key in (field(record, "uid"), field(record, "id"))]
    matches = ids or [
        record for record in records if any(key == field(record, label) for label in labels)
    ]
    if not matches:
        raise ModelError(f"{where}: no record matching {key!r}")
    if len(matches) > 1:
        raise ModelError(f"{where}: ambiguous reference {key!r}, use a durable ID")
    return matches[0]


_BINDING_GROUPS = {
    "geometry": ("geometry", ()),
    "loads": ("bcs", ("name",)),
    "bcs": ("bcs", ("name",)),
    "contacts": ("contacts", ("name",)),
    "streams": ("streams", ("name",)),
    "regions": ("regions", ("name", "selection")),
}
_REGION_FIELDS = {
    "thickness": FieldSpec("thickness", "Thickness", "float", quantity="length"),
    "material_angle": FieldSpec("material_angle", "Material angle", "float", quantity="angle"),
}
_POSITIVE = {
    "global_size", "conductance", "flow_area", "wetted_perimeter", "h_multiplier", "mass_flow",
    "width", "height", "radius", "scale", "factor", "thickness", "end_time", "initial_dt",
    "dt_min", "dt_max", "time_tol", "max_dT_per_step", "theta", "rtol", "ttol",
    "part_sizes", "curve_sizes", "point_sizes", "size_min", "size_max",
}


def _field_spec(owner: Any, name: str, where: str) -> FieldSpec:
    if isinstance(owner, RegionAssignment):
        spec = _REGION_FIELDS.get(name)
    elif isinstance(owner, Refinement) and name in ("size_min", "size_max", "dist_min", "dist_max"):
        spec = FieldSpec(name, name, "float", quantity="length", minimum=0.0)
    else:
        spec = next((spec for spec in form_for(type(owner)).fields if spec.name == name), None)
    if spec is None:
        raise ModelError(f"{where}: unknown editable field {name!r}")
    return spec


def _target(model: Model, target: str) -> tuple[Any, FieldSpec, list[str]]:
    group, *path = target.split("/")
    if not path or not all(path):
        raise ModelError(f"binding target {target!r}: use a slash-delimited field path")
    if group in ("mesh", "mesh_settings", "solution", "initial_condition"):
        attr = "mesh_settings" if group == "mesh" else group
        owner = getattr(model, attr)
        if isinstance(owner, MeshSettings) and path[0] == "refinements":
            if len(path) < 3:
                raise ModelError(f"binding target {target!r}: missing refinement or field")
            path.pop(0)
            key = path.pop(0)
            if key.isascii() and key.isdecimal():
                owner = owner.refinements[_index(key, len(owner.refinements), target)]
            else:
                owner = _lookup(owner.refinements, key, target, "selection")
    elif group in _BINDING_GROUPS:
        if len(path) < 2:
            raise ModelError(f"binding target {target!r}: missing record or field")
        attr, labels = _BINDING_GROUPS[group]
        owner = _lookup(getattr(model, attr), path.pop(0), target, *labels)
    else:
        raise ModelError(f"binding target {target!r}: unknown group {group!r}")
    return owner, _field_spec(owner, path.pop(0), target), path


def _limits(value: float, spec: FieldSpec, where: str) -> None:
    if spec.name in _POSITIVE and value <= 0:
        raise ModelError(f"{where}: must be positive")
    if spec.minimum is not None and value < spec.minimum:
        raise ModelError(f"{where}: must be at least {spec.minimum:g} SI")
    if spec.maximum is not None and value > spec.maximum:
        raise ModelError(f"{where}: must be at most {spec.maximum:g} SI")


def _index(key: str, size: int, where: str) -> int:
    if not key.isascii() or not key.isdecimal() or len(key) > len(str(size)) or int(key) >= size:
        raise ModelError(f"{where}: invalid index {key!r}")
    return int(key)


def _bound_field(
    owner: Any, spec: FieldSpec, path: list[str], where: str
) -> tuple[str | None, FieldSpec, tuple[int | str, ...]]:
    """Normalize an allowed path to one scalar leaf (and its distinct physical type)."""
    stored = getattr(owner, spec.name)
    if spec.kind in ("float", "int", "function") and not path:
        return spec.quantity, spec, ()
    if spec.kind == "function" and path == ["value"] and isinstance(stored, Constant):
        return spec.quantity, spec, ()
    if isinstance(owner, Transform) and spec.name == "params" and len(path) == 1:
        key = path[0]
        if key in dict(TRANSFORM_PARAMS[owner.kind]):
            quantity = {"angle": "angle", "factor": None}.get(key, "length")
            return quantity, FieldSpec(key, key, "float", quantity=quantity), (key,)
    if spec.kind == "dict" and len(path) == 1 and isinstance(stored, dict) and path[0] in stored:
        key = path[0]
        if spec.quantity or spec.name == "curve_divisions":
            kind = "int" if spec.name == "curve_divisions" else "float"
            minimum = 1.0 if kind == "int" else spec.minimum
            return spec.quantity, replace(spec, kind=kind, minimum=minimum), (key,)
    if isinstance(stored, list):
        if spec.kind == "float_list" and len(path) == 1:
            index = _index(path[0], len(stored), where)
            return spec.quantity, replace(spec, kind="float"), (index,)
        if spec.kind == "xy_list" and len(path) == 2:
            index = _index(path[0], len(stored), where)
            xy = _index(path[1], len(stored[index]), where)
            return spec.quantity, replace(spec, kind="float"), (index, xy)
    raise ModelError(f"{where}: binding must identify one supported numeric field")


def _write_leaf(current: Any, path: tuple[int | str, ...], value: Any) -> Any:
    if not path:
        return value
    key, *rest = path
    if isinstance(current, tuple):
        out = list(current)
        out[key] = _write_leaf(out[key], tuple(rest), value)
        return tuple(out)
    current[key] = _write_leaf(current[key], tuple(rest), value)
    return current


def _check_refinement(refinement: Refinement, where: str) -> None:
    size_min = _number(refinement.size_min, f"{where} size_min")
    size_max = _number(refinement.size_max, f"{where} size_max")
    dist_min = _number(refinement.dist_min, f"{where} dist_min")
    dist_max = _number(refinement.dist_max, f"{where} dist_max")
    if size_min <= 0 or size_max <= 0:
        raise ModelError(f"{where}: size_min and size_max must be positive")
    if size_min > size_max:
        raise ModelError(f"{where}: size_min exceeds size_max")
    if dist_min < 0:
        raise ModelError(f"{where}: dist_min cannot be negative")
    if dist_min > dist_max:
        raise ModelError(f"{where}: dist_min exceeds dist_max")


def _check_bound_owners(model: Model, owners: Sequence[Any]) -> None:
    for owner in owners:
        if isinstance(owner, GeometryOp):
            index = next(i for i, op in enumerate(model.geometry) if op is owner)
            try:
                validate_op(owner, model.geometry[:index], check_files=False)
            except ModelError as exc:
                raise ModelError(f"geometry {owner.id!r}: {exc}") from exc
        elif isinstance(owner, (Stream, MeshSettings, SolutionSettings)):
            owner.__post_init__()
        elif isinstance(owner, Refinement):
            _check_refinement(owner, f"mesh refinement {owner.selection!r}")


def _bind(model: Model, values: Mapping[str, _Value]) -> None:
    used: set[tuple[int, str, tuple[int | str, ...]]] = set()
    changed: dict[int, Any] = {}
    if not isinstance(model.bindings, list):
        raise ModelError("bindings: expected a list")
    for index, binding in enumerate(model.bindings):
        binding = _mapping(binding, f"binding {index + 1}")
        target, name = binding.get("target"), binding.get("parameter")
        if not isinstance(target, str) or not isinstance(name, str):
            raise ModelError(f"binding {index + 1}: provide a target path and parameter name")
        if name not in values:
            raise ModelError(f"binding {target!r}: unknown parameter {name!r}")
        owner, field, path = _target(model, target)
        quantity, scalar, canonical = _bound_field(owner, field, path, target)
        key = id(owner), field.name, canonical
        if key in used:
            raise ModelError(f"{target}: more than one binding for this field")
        used.add(key)
        value = values[name]
        value.check(quantity, f"{target} bound to {name!r}")
        if value.number is None:
            continue   # Required template input. The target and its dimensions are still checked.
        _limits(value.number, scalar, target)
        final: int | float | Constant = value.number
        if scalar.kind == "int":
            if not value.number.is_integer():
                raise ModelError(f"{target}: must be an integer")
            final = int(value.number)
        elif scalar.kind == "function":
            final = Constant(value.number)
        setattr(owner, field.name, _write_leaf(getattr(owner, field.name), canonical, final))
        changed[id(owner)] = owner
    _check_bound_owners(model, list(changed.values()))


_RECIPE_QUANTITIES = {
    "x": "length", "y": "length", "radius": "length", "tolerance": "length",
}
_EXPECTATION_QUANTITIES = {
    "span": "length",
    "range": "length",
    "area": "area",
    "volume": "volume",
    "count": None,
    "tolerance": None,
}


def _recipe_values(
    item: Any, values: Mapping[str, _Value], where: str, quantities: Mapping[str, str | None]
) -> Any:
    def substitute(value: Any, path: str, quantity: str | None) -> Any:
        if isinstance(value, str) and value.startswith("$"):
            if value[1:] not in values:
                raise ModelError(f"{path}: unknown parameter {value!r}")
            resolved = values[value[1:]]
            resolved.check(quantity, path)
            return value if resolved.number is None else resolved.number
        if isinstance(value, (list, tuple)):
            return [substitute(v, f"{path}/{i}", quantity) for i, v in enumerate(value)]
        return _number(value, path)

    if isinstance(item, dict):
        result = {}
        for key, value in item.items():
            path = f"{where}/{key}"
            if key not in quantities or (key == "span" and isinstance(value, dict)):
                result[key] = _recipe_values(value, values, path, quantities)
                continue
            resolved = substitute(value, path, quantities[key])
            if key in ("x", "y", "radius", "span", "range") or (
                key == "count" and isinstance(resolved, list)
            ):
                if not isinstance(resolved, list) or len(resolved) != 2:
                    raise ModelError(f"{path}: supply lower and upper bounds")
                if (
                    all(isinstance(bound, float) for bound in resolved)
                    and resolved[0] > resolved[1]
                ):
                    raise ModelError(f"{path}: lower bound exceeds upper bound")
            if key in ("radius", "count", "area", "volume", "tolerance"):
                for element in resolved if isinstance(resolved, list) else [resolved]:
                    if isinstance(element, float) and (element < 0 or
                            (key == "count" and not element.is_integer())):
                        raise ModelError(f"{path}: invalid {key} value {element:g}")
            if key == "count":
                if isinstance(resolved, list):
                    resolved = [int(v) if isinstance(v, float) else v for v in resolved]
                elif isinstance(resolved, float):
                    resolved = int(resolved)
            result[key] = resolved
        return result
    if isinstance(item, list):
        return [_recipe_values(v, values, f"{where}/{i}", quantities) for i, v in enumerate(item)]
    if isinstance(item, str) and item.startswith("$"):
        raise ModelError(f"{where}: parameter reference needs a supported numeric bound")
    return item


def _resolve_recipes(model: Model, values: Mapping[str, _Value]) -> None:
    for key, selection in model.selections.items():
        selection.recipe = _recipe_values(
            selection.recipe, values, f"selection {key!r} recipe", _RECIPE_QUANTITIES
        )
        selection.expectations = _recipe_values(
            selection.expectations,
            values,
            f"selection {key!r} expectations",
            _EXPECTATION_QUANTITIES,
        )


def apply_parameters(
    model: Model, overrides: Mapping[str, float] | None = None
) -> Model:
    """Return a copy of ``model`` with parameters evaluated, bound, and applied to recipes."""
    supplied = {} if overrides is None else _mapping(overrides, "parameter overrides")
    copy = deepcopy(model)
    values = _evaluate(copy, supplied)
    _bind(copy, values)
    _resolve_recipes(copy, values)
    return copy


def _nonempty_str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ModelError(f"{where}: expected a non-empty string")
    return value.strip()


def _bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ModelError(f"{where}: expected a boolean")
    return value


def _int_value(value: Any, where: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ModelError(f"{where}: expected an integer")
    if value < minimum:
        raise ModelError(f"{where}: must be at least {minimum}")
    return value


def _sequence(value: Any, where: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ModelError(f"{where}: expected a sequence")
    return value


def _canonical_region_map(model: Model) -> dict[Any, str]:
    counts: dict[str, int] = {}
    for region in model.regions:
        counts[region.selection] = counts.get(region.selection, 0) + 1
    return {
        id(region): (region.selection if counts[region.selection] == 1 else region.uid)
        for region in model.regions
    }


def _canonical_bc_map(model: Model) -> dict[Any, str]:
    counts: dict[str, int] = {}
    for bc in model.bcs:
        counts[bc.name] = counts.get(bc.name, 0) + 1
    return {
        id(bc): (bc.name if counts[bc.name] == 1 else bc.uid)
        for bc in model.bcs
    }


def _inheritance_chain(model: Model, name: str | None) -> list[str]:
    if name is None:
        return []
    configs = _mapping(model.configurations, "configurations")
    if name not in configs:
        raise ModelError(f"unknown configuration {name!r}")
    trail: list[str] = []
    current: str | None = name
    while current is not None:
        if current in trail:
            cycle = [*trail, current]
            raise ModelError(f"configuration inheritance cycle: {' -> '.join(cycle)}")
        if current not in configs:
            parent_of = trail[-1]
            raise ModelError(
                f"configuration {parent_of!r}: unknown base configuration {current!r}"
            )
        trail.append(current)
        cfg = _mapping(configs[current], f"configuration {current!r}")
        base = cfg.get("base")
        if base is not None and not isinstance(base, str):
            raise ModelError(f"configuration {current!r}: base must be a string or null")
        current = base
    trail.reverse()
    return trail


def _merge_records(
    base_items: list[dict[str, Any]], overlay_items: Sequence[Any], where: str
) -> list[dict[str, Any]]:
    merged = [deepcopy(item) for item in base_items]
    for index, raw in enumerate(overlay_items):
        entry = deepcopy(dict(_mapping(raw, f"{where}[{index}]")))
        uid = entry.get("uid")
        target_idx: int | None = None
        if isinstance(uid, str) and uid:
            uid_matches = [i for i, item in enumerate(merged) if item.get("uid") == uid]
            if uid_matches:
                target_idx = uid_matches[0]
        if target_idx is None:
            rec_name = entry.get("name")
            if isinstance(rec_name, str) and rec_name:
                name_matches = [
                    i for i, item in enumerate(merged) if item.get("name") == rec_name
                ]
                if len(name_matches) > 1:
                    raise ModelError(
                        f"{where}[{index}]: ambiguous name {rec_name!r}, use a durable uid"
                    )
                if len(name_matches) == 1:
                    target_idx = name_matches[0]
        if target_idx is not None:
            existing_uid = merged[target_idx].get("uid")
            if not entry.get("uid") and existing_uid:
                entry["uid"] = existing_uid
            merged[target_idx] = entry
        else:
            merged.append(entry)
    return merged


def _effective_configuration(
    model: Model,
    name: str | None = None,
    *,
    extra_overrides: Mapping[str, Any] | None = None,
    allow_missing: bool = False,
) -> dict[str, Any]:
    chain = _inheritance_chain(model, name)
    parameters_spec = _mapping(model.parameters, "parameters")
    parameters_input: dict[str, float] = {}
    for param_name, spec in parameters_spec.items():
        spec_map = _mapping(spec, f"parameter {param_name!r}")
        if spec_map.get("expression") is None and spec_map.get("default") is not None:
            parameters_input[param_name] = _number(
                spec_map["default"], f"parameter {param_name!r} default"
            )

    region_keys = _canonical_region_map(model)
    bc_keys = _canonical_bc_map(model)
    materials = {region_keys[id(r)]: r.material for r in model.regions}
    active = {bc_keys[id(bc)]: bool(bc.active) for bc in model.bcs}
    mesh_settings = to_json(model.mesh_settings)
    solution = to_json(model.solution)
    requests = [deepcopy(item) for item in model.requests]
    criteria = [deepcopy(item) for item in model.criteria]

    allowed_mesh = {f.name for f in fields(MeshSettings)}
    allowed_solution = {f.name for f in fields(SolutionSettings)}

    for cfg_name in chain:
        where = f"configuration {cfg_name!r}"
        cfg = _mapping(model.configurations[cfg_name], where)

        if cfg.get("parameters") is not None:
            for p_name, p_val in _mapping(cfg["parameters"], f"{where} parameters").items():
                parameters_input[p_name] = _number(p_val, f"{where} parameter {p_name!r}")

        if cfg.get("materials") is not None:
            for r_key, mat_name in _mapping(cfg["materials"], f"{where} materials").items():
                region = _lookup(model.regions, r_key, f"{where} materials", "selection")
                materials[region_keys[id(region)]] = _nonempty_str(
                    mat_name, f"{where} materials[{r_key!r}]"
                )

        if cfg.get("active") is not None:
            for bc_key, flag in _mapping(cfg["active"], f"{where} active").items():
                bc = _lookup(model.bcs, bc_key, f"{where} active", "name")
                active[bc_keys[id(bc)]] = _bool(flag, f"{where} active[{bc_key!r}]")

        if cfg.get("mesh_settings") is not None:
            for m_key, m_val in _mapping(cfg["mesh_settings"], f"{where} mesh_settings").items():
                if m_key not in allowed_mesh:
                    raise ModelError(f"{where} mesh_settings: unknown field {m_key!r}")
                if m_key == "refinements":
                    mesh_settings[m_key] = [
                        to_json(r) if isinstance(r, Refinement) else deepcopy(r)
                        for r in _sequence(m_val, f"{where} mesh_settings.refinements")
                    ]
                else:
                    mesh_settings[m_key] = deepcopy(m_val)

        if cfg.get("solution") is not None:
            for s_key, s_val in _mapping(cfg["solution"], f"{where} solution").items():
                if s_key not in allowed_solution:
                    raise ModelError(f"{where} solution: unknown field {s_key!r}")
                solution[s_key] = deepcopy(s_val)

        if cfg.get("requests") is not None:
            requests = _merge_records(
                requests,
                _sequence(cfg["requests"], f"{where} requests"),
                f"{where} requests",
            )

        if cfg.get("criteria") is not None:
            criteria = _merge_records(
                criteria,
                _sequence(cfg["criteria"], f"{where} criteria"),
                f"{where} criteria",
            )

    eval_inputs = dict(parameters_input)
    if extra_overrides:
        for p_name, p_val in extra_overrides.items():
            eval_inputs[p_name] = _number(p_val, f"override {p_name!r}")

    evaluated = _evaluate(model, eval_inputs, allow_missing=allow_missing)
    parameters_si = {
        k: v.number for k, v in evaluated.items() if v.number is not None
    }
    return {
        "name": name,
        "inheritance": chain,
        "parameters_input": eval_inputs,
        "parameters_si": parameters_si,
        "materials": materials,
        "active": active,
        "mesh_settings": mesh_settings,
        "solution": solution,
        "requests": requests,
        "criteria": criteria,
    }


def effective_configuration(model: Model, name: str | None = None) -> dict[str, Any]:
    """Resolve configuration inheritance and return effective inputs in JSON-compatible form."""
    return _effective_configuration(model, name)


def _record_diff_keys(items: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    names = [item.get("name") for item in items if isinstance(item.get("name"), str)]
    name_counts = {n: names.count(n) for n in names}
    keyed: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(items):
        rec_name = item.get("name")
        rec_uid = item.get("uid")
        if isinstance(rec_name, str) and rec_name and name_counts.get(rec_name, 0) == 1:
            key = rec_name
        elif isinstance(rec_uid, str) and rec_uid:
            key = rec_uid
        else:
            key = f"#{index}"
        keyed[key] = dict(item)
    return keyed


def compare_configurations(
    model: Model, left: str | None, right: str | None
) -> dict[str, Any]:
    """Compare two effective configurations across all override categories."""
    left_eff = effective_configuration(model, left)
    right_eff = effective_configuration(model, right)
    differences: dict[str, dict[str, Any]] = {}

    for category in ("parameters_si", "materials", "active", "mesh_settings", "solution"):
        l_map = left_eff[category]
        r_map = right_eff[category]
        cat_diff = {
            key: {"left": l_map.get(key), "right": r_map.get(key)}
            for key in sorted(l_map.keys() | r_map.keys())
            if key not in l_map or key not in r_map or l_map[key] != r_map[key]
        }
        if cat_diff:
            differences[category] = cat_diff

    for category in ("requests", "criteria"):
        l_map = _record_diff_keys(left_eff[category])
        r_map = _record_diff_keys(right_eff[category])
        cat_diff = {
            key: {"left": l_map.get(key), "right": r_map.get(key)}
            for key in sorted(l_map.keys() | r_map.keys())
            if key not in l_map or key not in r_map or l_map[key] != r_map[key]
        }
        if cat_diff:
            differences[category] = cat_diff

    return {"left": left, "right": right, "differences": differences}


def define_configuration(
    model: Model,
    name: str,
    *,
    parameters: Mapping[str, float] | None = None,
    base: str | None = None,
    materials: Mapping[str, str] | None = None,
    active: Mapping[str, bool] | None = None,
    mesh_settings: Mapping[str, Any] | None = None,
    solution: Mapping[str, Any] | None = None,
    requests: Sequence[Mapping[str, Any]] | None = None,
    criteria: Sequence[Mapping[str, Any]] | None = None,
    description: str = "",
) -> dict[str, Any]:
    """Create or update a named configuration after validating it on a working copy."""
    clean_name = _nonempty_str(name, "configuration name")
    if not isinstance(description, str):
        raise ModelError(f"configuration {clean_name!r}: description must be a string")
    if base is not None:
        base = _nonempty_str(base, f"configuration {clean_name!r} base")

    existing = model.configurations.get(clean_name)
    uid = (
        existing["uid"]
        if isinstance(existing, Mapping)
        and isinstance(existing.get("uid"), str)
        and existing["uid"]
        else uuid4().hex
    )
    where = f"configuration {clean_name!r}"
    config: dict[str, Any] = {
        "uid": uid,
        "name": clean_name,
        "description": description,
        "base": base,
        "parameters": (
            {
                k: _number(v, f"{where} parameter {k!r}")
                for k, v in _mapping(parameters, f"{where} parameters").items()
            }
            if parameters is not None
            else {}
        ),
        "materials": (
            {
                k: _nonempty_str(v, f"{where} materials[{k!r}]")
                for k, v in _mapping(materials, f"{where} materials").items()
            }
            if materials is not None
            else {}
        ),
        "active": (
            {
                k: _bool(v, f"{where} active[{k!r}]")
                for k, v in _mapping(active, f"{where} active").items()
            }
            if active is not None
            else {}
        ),
        "mesh_settings": (
            deepcopy(dict(_mapping(mesh_settings, f"{where} mesh_settings")))
            if mesh_settings is not None
            else {}
        ),
        "solution": (
            deepcopy(dict(_mapping(solution, f"{where} solution")))
            if solution is not None
            else {}
        ),
        "requests": (
            [
                deepcopy(dict(_mapping(item, f"{where} requests[{i}]")))
                for i, item in enumerate(_sequence(requests, f"{where} requests"))
            ]
            if requests is not None
            else []
        ),
        "criteria": (
            [
                deepcopy(dict(_mapping(item, f"{where} criteria[{i}]")))
                for i, item in enumerate(_sequence(criteria, f"{where} criteria"))
            ]
            if criteria is not None
            else []
        ),
    }

    probe = deepcopy(model)
    probe.configurations[clean_name] = deepcopy(config)
    _materialize_configuration(probe, clean_name, allow_missing=True)

    model.configurations[clean_name] = config
    return config


def clone_configuration(model: Model, source: str, target: str) -> dict[str, Any]:
    """Clone an existing configuration to ``target`` with a fresh uid."""
    if source not in model.configurations:
        raise ModelError(f"unknown configuration {source!r}")
    clean_target = _nonempty_str(target, "target configuration name")
    if clean_target in model.configurations:
        raise ModelError(f"configuration {clean_target!r} already exists")

    cloned = deepcopy(dict(_mapping(model.configurations[source], f"configuration {source!r}")))
    cloned["uid"] = uuid4().hex
    cloned["name"] = clean_target

    probe = deepcopy(model)
    probe.configurations[clean_target] = deepcopy(cloned)
    _materialize_configuration(probe, clean_target, allow_missing=True)

    model.configurations[clean_target] = cloned
    return cloned


def _coerce_refinement(item: Any, where: str) -> Refinement:
    if isinstance(item, Refinement):
        refinement = deepcopy(item)
    elif isinstance(item, Mapping):
        allowed = {"selection", "size_min", "size_max", "dist_min", "dist_max"}
        unknown = sorted(set(item) - allowed)
        missing = sorted(allowed - set(item))
        if unknown or missing:
            raise ModelError(
                f"{where}: refinement requires {sorted(allowed)} "
                f"(missing={missing}, unknown={unknown})"
            )
        refinement = Refinement(
            selection=_nonempty_str(item["selection"], f"{where} selection"),
            size_min=_number(item["size_min"], f"{where} size_min"),
            size_max=_number(item["size_max"], f"{where} size_max"),
            dist_min=_number(item["dist_min"], f"{where} dist_min"),
            dist_max=_number(item["dist_max"], f"{where} dist_max"),
        )
    else:
        raise ModelError(f"{where}: expected a Refinement or mapping")
    _check_refinement(refinement, where)
    return refinement


def _apply_mesh_settings_overlay(
    mesh: MeshSettings, overlay: Mapping[str, Any], where: str
) -> None:
    allowed = {f.name for f in fields(MeshSettings)}
    for key, val in overlay.items():
        if key not in allowed:
            raise ModelError(f"{where}: unknown mesh_settings field {key!r}")
        if key == "global_size":
            num = _number(val, f"{where}.global_size")
            if num <= 0:
                raise ModelError(f"{where}.global_size: must be positive")
            mesh.global_size = num
        elif key == "order":
            mesh.order = _int_value(val, f"{where}.order", minimum=1)  # type: ignore[assignment]
        elif key in ("element_shape", "algorithm"):
            setattr(mesh, key, _nonempty_str(val, f"{where}.{key}"))
        elif key in ("part_sizes", "curve_sizes", "point_sizes"):
            mapping = _mapping(val, f"{where}.{key}")
            sizes: dict[str, float] = {}
            for sel, size in mapping.items():
                s_val = _number(size, f"{where}.{key}[{sel!r}]")
                if s_val <= 0:
                    raise ModelError(f"{where}.{key}[{sel!r}]: must be positive")
                sizes[sel] = s_val
            setattr(mesh, key, sizes)
        elif key == "curve_divisions":
            mapping = _mapping(val, f"{where}.curve_divisions")
            mesh.curve_divisions = {
                sel: _int_value(count, f"{where}.curve_divisions[{sel!r}]", minimum=1)
                for sel, count in mapping.items()
            }
        elif key == "structured_surfaces":
            seq = _sequence(val, f"{where}.structured_surfaces")
            mesh.structured_surfaces = [
                _nonempty_str(item, f"{where}.structured_surfaces[{i}]")
                for i, item in enumerate(seq)
            ]
        elif key == "refinements":
            seq = _sequence(val, f"{where}.refinements")
            mesh.refinements = [
                _coerce_refinement(item, f"{where}.refinements[{i}]")
                for i, item in enumerate(seq)
            ]
        elif key == "smoothing_passes":
            mesh.smoothing_passes = _int_value(val, f"{where}.smoothing_passes", minimum=0)
    mesh.__post_init__()


def _apply_solution_overlay(
    solution: SolutionSettings, overlay: Mapping[str, Any], where: str
) -> None:
    allowed = {f.name for f in fields(SolutionSettings)}
    optional_positive = {"initial_dt", "dt_max", "max_dT_per_step"}
    required_positive = {"end_time", "dt_min", "time_tol", "theta", "rtol", "ttol"}
    for key, val in overlay.items():
        if key not in allowed:
            raise ModelError(f"{where}: unknown solution field {key!r}")
        if key in ("kind", "output"):
            setattr(solution, key, _nonempty_str(val, f"{where}.{key}"))
        elif key in required_positive:
            num = _number(val, f"{where}.{key}")
            if num <= 0:
                raise ModelError(f"{where}.{key}: must be positive")
            setattr(solution, key, num)
        elif key in optional_positive:
            if val is None:
                setattr(solution, key, None)
            else:
                num = _number(val, f"{where}.{key}")
                if num <= 0:
                    raise ModelError(f"{where}.{key}: must be positive")
                setattr(solution, key, num)
        elif key in ("auto_timestep", "lumped_capacitance", "line_search"):
            setattr(solution, key, _bool(val, f"{where}.{key}"))
        elif key in ("output_every", "max_iterations"):
            setattr(solution, key, _int_value(val, f"{where}.{key}", minimum=1))
        elif key == "output_times":
            seq = _sequence(val, f"{where}.output_times")
            times: list[float] = []
            for i, item in enumerate(seq):
                t_val = _number(item, f"{where}.output_times[{i}]")
                if t_val < 0:
                    raise ModelError(f"{where}.output_times[{i}]: cannot be negative")
                times.append(t_val)
            solution.output_times = times
    solution.__post_init__()


def _external_dependencies(model: Model, base_dir: Path | None) -> list[dict[str, Any]]:
    refs: list[tuple[str, str]] = []
    for op in model.geometry:
        if isinstance(op, ImportFile) and op.path:
            refs.append(("import_file", op.path))
    if model.initial_condition.results_path:
        refs.append(("initial_condition", model.initial_condition.results_path))

    deps: list[dict[str, Any]] = []
    for kind, raw_path in refs:
        path = Path(raw_path)
        if not path.is_absolute() and base_dir is not None:
            resolved = (Path(base_dir) / path).resolve()
        else:
            resolved = path.resolve()
        exists = resolved.is_file()
        sha256: str | None = None
        if exists:
            with resolved.open("rb") as fh:
                sha256 = hashlib.file_digest(fh, "sha256").hexdigest()
        deps.append(
            {
                "kind": kind,
                "path": raw_path,
                "resolved": str(resolved),
                "exists": exists,
                "sha256": sha256,
            }
        )
    return deps


def _materialize_configuration(
    model: Model,
    name: str | None = None,
    *,
    overrides: Mapping[str, float] | None = None,
    base_dir: Path | None = None,
    allow_missing: bool = False,
) -> tuple[Model, dict[str, Any]]:
    supplied = {} if overrides is None else _mapping(overrides, "parameter overrides")
    eff = _effective_configuration(
        model, name, extra_overrides=supplied, allow_missing=allow_missing
    )
    copy = deepcopy(model)

    for region_key, mat_name in eff["materials"].items():
        region = _lookup(copy.regions, region_key, "materials", "selection")
        if mat_name not in copy.materials:
            mat = library.solid(mat_name)
            copy.materials[mat.name] = mat
            region.material = mat.name
        else:
            region.material = mat_name

    for bc_key, flag in eff["active"].items():
        bc = _lookup(copy.bcs, bc_key, "active", "name")
        bc.active = flag

    _apply_mesh_settings_overlay(copy.mesh_settings, eff["mesh_settings"], "mesh_settings")
    _apply_solution_overlay(copy.solution, eff["solution"], "solution")

    copy.requests = deepcopy(eff["requests"])
    copy.criteria = deepcopy(eff["criteria"])
    ensure_ids(copy)

    values = _evaluate(copy, eff["parameters_input"], allow_missing=allow_missing)
    _bind(copy, values)
    _resolve_recipes(copy, values)

    for p_name, p_val in eff["parameters_input"].items():
        if p_name in copy.parameters and copy.parameters[p_name].get("expression") is None:
            copy.parameters[p_name]["default"] = p_val

    manifest = {
        "configuration": name,
        "inheritance": eff["inheritance"],
        "parameters_si": eff["parameters_si"],
        "overrides": {k: _number(v, f"override {k!r}") for k, v in supplied.items()},
        "external_dependencies": _external_dependencies(copy, base_dir),
    }
    return copy, manifest


def materialize_configuration(
    model: Model,
    name: str | None = None,
    *,
    overrides: Mapping[str, float] | None = None,
    base_dir: Path | None = None,
) -> tuple[Model, dict[str, Any]]:
    """Produce a standalone solvable copy of ``model`` preserving base identities."""
    return _materialize_configuration(
        model, name, overrides=overrides, base_dir=base_dir, allow_missing=False
    )


def save_template(
    model: Model,
    path: str | Path,
    *,
    name: str | None = None,
    version: str = "1.0.0",
    required_inputs: Sequence[str] | None = None,
    constraints: Mapping[str, Any] | None = None,
    vocabulary: Mapping[str, Any] | None = None,
    description: str = "",
) -> dict[str, Any]:
    """Validate and atomically write a versioned analysis template."""
    template_name = _nonempty_str(model.name if name is None else name, "template name")
    clean_version = _nonempty_str(version, "template version")
    if not isinstance(description, str):
        raise ModelError("template description must be a string")

    parameters = _mapping(model.parameters, "parameters")
    if required_inputs is None:
        req_list = [
            p_name
            for p_name, spec in parameters.items()
            if _mapping(spec, f"parameter {p_name!r}").get("expression") is None
            and spec.get("default") is None
        ]
    else:
        raw_reqs = _sequence(required_inputs, "required_inputs")
        req_list = list(
            dict.fromkeys(_nonempty_str(r, "required_inputs") for r in raw_reqs)
        )
        for req in req_list:
            if req not in parameters:
                raise ModelError(f"required_inputs: unknown parameter {req!r}")
            if _mapping(parameters[req], f"parameter {req!r}").get("expression") is not None:
                raise ModelError(
                    f"required_inputs: derived parameter {req!r} cannot be a required input"
                )

    constraints_dict = (
        deepcopy(dict(_mapping(constraints, "template constraints")))
        if constraints is not None
        else {}
    )
    vocabulary_dict = (
        deepcopy(dict(_mapping(vocabulary, "template vocabulary")))
        if vocabulary is not None
        else {}
    )

    probe = deepcopy(model)
    ensure_ids(probe)
    values = _evaluate(probe, {}, allow_missing=True)
    _bind(probe, values)
    _resolve_recipes(probe, values)

    saved_copy = deepcopy(model)
    ensure_ids(saved_copy)
    payload: dict[str, Any] = {
        "template_format": _TEMPLATE_FORMAT,
        "name": template_name,
        "version": clean_version,
        "description": description,
        "required_inputs": req_list,
        "constraints": constraints_dict,
        "vocabulary": vocabulary_dict,
        "model": to_json(saved_copy),
    }

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, sort_keys=True, indent=2, allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(text + "\n", encoding="utf-8")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return payload


def _validate_template(data: Any, where: str = "template") -> dict[str, Any]:
    mapping = _mapping(data, where)
    fmt = mapping.get("template_format")
    if isinstance(fmt, bool) or not isinstance(fmt, int):
        raise ModelError(f"{where}: missing or invalid template_format")
    if fmt < 1 or fmt > _TEMPLATE_FORMAT:
        raise ModelError(
            f"{where}: unsupported template_format {fmt} (supported: 1..{_TEMPLATE_FORMAT})"
        )
    _nonempty_str(mapping.get("name"), f"{where} name")
    _nonempty_str(mapping.get("version"), f"{where} version")
    reqs = _sequence(mapping.get("required_inputs"), f"{where} required_inputs")
    for i, req in enumerate(reqs):
        _nonempty_str(req, f"{where} required_inputs[{i}]")
    if mapping.get("constraints") is not None:
        _mapping(mapping["constraints"], f"{where} constraints")
    if mapping.get("vocabulary") is not None:
        _mapping(mapping["vocabulary"], f"{where} vocabulary")
    if not isinstance(mapping.get("model"), Mapping):
        raise ModelError(f"{where}: missing model payload")
    from_json(dict(mapping["model"]))
    return deepcopy(dict(mapping))


def load_template(path: str | Path) -> dict[str, Any]:
    """Load and validate an analysis template file."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModelError(f"cannot read template file {path}: {exc}") from None
    return _validate_template(data, f"template {path}")


def instantiate_template(
    template_or_path: dict[str, Any] | str | Path,
    inputs: Mapping[str, float] | None = None,
    *,
    name: str | None = None,
    configuration: str | None = None,
) -> Model:
    """Instantiate an independent editable model from a template with fresh IDs."""
    if isinstance(template_or_path, (str, Path)):
        source_ref: str | None = str(Path(template_or_path))
        template = load_template(template_or_path)
    else:
        source_ref = None
        template = _validate_template(template_or_path, "template")

    supplied = {} if inputs is None else _mapping(inputs, "template inputs")
    embedded = from_json(template["model"])

    eff = _effective_configuration(
        embedded,
        configuration,
        extra_overrides=supplied,
        allow_missing=True,
    )
    missing = [
        req for req in template["required_inputs"] if req not in eff["parameters_input"]
    ]
    if missing:
        raise ModelError(f"missing required template input(s): {', '.join(missing)}")

    instance = duplicate(embedded)
    instance.template = {
        "name": template["name"],
        "version": template["version"],
        "format": template["template_format"],
        "source": source_ref,
    }
    if name is not None:
        instance.name = _nonempty_str(name, "instance name")

    materialized, _ = materialize_configuration(
        instance, configuration, overrides=supplied
    )
    return materialized
