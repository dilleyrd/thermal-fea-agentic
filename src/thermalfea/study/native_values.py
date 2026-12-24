"""Entered engineering values -> SI (one parser for direct controls and the assistant).

A number of a physical quantity always needs its unit: ``{"value": 5, "unit": "mm"}`` or the
text ``"5 mm"``. A field that accepts a function also takes an expression of ``t`` [s],
``x``, ``y`` [m] and ``T`` [K], or a table. Nothing is guessed: an unreadable entry raises
:class:`~thermalfea.core.errors.ModelError` with the reason.
"""

from __future__ import annotations

import math
import re
from typing import Any

from ..core.errors import ModelError
from ..core.forms import FieldSpec
from ..core.functions import Constant, Expression, Function, Table
from ..core.units import UnitSettings, si_label, to_si, units_of
from .assistant_log import note_conversion

_NUMBER = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*$", re.S)
#: "1,000" is a thousand to one reader and one to another, so it is never guessed.
_GROUPED = re.compile(r"^\s*[-+]?[1-9]\d{0,2}(,\d{3})+(?!\d)")


def _plain(unit: str) -> str:
    """Spelling of a unit without the characters people vary (dots, superscripts, spaces)."""
    text = unit.strip()
    for a, b in (("·", " "), ("*", " "), ("²", "^2"), ("³", "^3"), ("°", "deg"),
                 ("deg ", "deg"), ("º", "deg")):
        text = text.replace(a, b)
    text = re.sub(r"[\s()\^]", "", text)
    return text.lower() if text.lower() in _LOWER else text


_LOWER = {"mm", "m", "in", "s", "min", "h", "pa", "kpa", "mpa", "bar", "psi", "rad", "deg",
          "degc", "degf", "w", "kw"}
_ALIASES = {
    "temperature": {"c": "degC", "f": "degF", "celsius": "degC", "fahrenheit": "degF",
                    "kelvin": "K", "k": "K"},
    "length": {"inch": "in", "\"": "in"},
    "time": {"sec": "s", "minutes": "min", "hours": "h", "hr": "h"},
    "angle": {"degrees": "deg", "deg": "deg", "radians": "rad"},
}


def unit_id(unit: str, quantity: str) -> str:
    """The unit identifier of ``quantity`` that ``unit`` spells.

    Raises
    ------
    ModelError
        If it is not a unit of that quantity; the message lists the accepted ones.
    """
    if unit in units_of(quantity):
        return unit
    wanted = _plain(str(unit))
    for u in units_of(quantity):
        if _plain(u) == wanted:
            return u
    family = "temperature" if quantity == "temperature_difference" else quantity
    alias = _ALIASES.get(family, {}).get(wanted.lower())
    if alias is not None:
        return alias
    raise ModelError(f"{unit!r} is not a unit of {quantity.replace('_', ' ')}; use one of "
                     f"{', '.join(units_of(quantity))}")


def convert(value: float, quantity: str, unit: str, where: str = "") -> float:
    """``value`` given in ``unit``, in SI."""
    u = unit_id(unit, quantity)
    field = "temperature" if quantity == "temperature_difference" else quantity
    out = float(to_si(float(value), quantity, UnitSettings(**{field: u})))
    if where:  # an entered value, not the scale of an expression
        note_conversion(where, value, u, quantity, out)
    return out


def _finite(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelError(f"{where}: enter a number (got {value!r})")
    if not math.isfinite(value):
        raise ModelError(f"{where}: the number must be finite")
    return float(value)


def number(raw: Any, quantity: str | None, where: str) -> float:
    """One entered number in SI.

    Parameters
    ----------
    raw : dict, str, int or float
        ``{"value", "unit"}``, text with a unit, or (dimensionless only) a bare number.
    quantity : str, optional
        Quantity of :data:`thermalfea.core.units.QUANTITIES`; ``None`` is dimensionless.
    where : str
        What the number is, for messages.
    """
    unit = ""
    if isinstance(raw, dict):
        extra = set(raw) - {"value", "unit"}
        if "value" not in raw or extra:
            raise ModelError(f"{where}: give a value with its unit")
        value, unit = raw["value"], str(raw.get("unit") or "")
        if isinstance(value, str):
            raw = f"{value} {unit}"
    if isinstance(raw, str):
        m = _NUMBER.match(raw)
        if _GROUPED.match(raw):
            typed = raw.split()[0]
            or_point = f" or {typed.replace(',', '.')}" if typed.count(",") == 1 else ""
            raise ModelError(f"{where}: {typed!r} is ambiguous; type "
                             f"{typed.replace(',', '')}{or_point}")
        if m is None:
            raise ModelError(f"{where}: {raw.strip()!r} is not a number" if raw.strip()
                             else f"{where}: enter a value")
        value, unit = float(m.group(1)), m.group(2)
    elif not isinstance(raw, dict):
        value = raw
    value = _finite(value, where)
    if quantity is None:
        if unit:
            raise ModelError(f"{where}: this value has no unit (got {unit!r})")
        return value
    if not unit:
        raise ModelError(f"{where}: give the unit ({', '.join(units_of(quantity))})")
    try:
        return convert(value, quantity, unit, where)
    except ModelError as exc:
        raise ModelError(f"{where}: {exc}") from None


def _limits(value: float, spec: FieldSpec, where: str) -> None:
    unit = f" {si_label(spec.quantity)}" if spec.quantity else ""
    if spec.minimum is not None and value < spec.minimum:
        raise ModelError(f"{where}: must be at least {spec.minimum:g}{unit}")
    if spec.maximum is not None and value > spec.maximum:
        raise ModelError(f"{where}: must be at most {spec.maximum:g}{unit}")


def function(raw: Any, spec: FieldSpec, where: str) -> Function:
    """A constant, expression or table of a ``function`` field, in SI."""
    if isinstance(raw, dict) and "expression" in raw:
        text = str(raw["expression"]).strip()
        f = Expression(text)
        unit = raw.get("unit")
        if spec.quantity is not None:
            if not unit:
                raise ModelError(f"{where}: give the unit of the expression's result")
            zero = convert(0.0, spec.quantity, unit)
            scale = convert(1.0, "temperature_difference" if spec.quantity == "temperature"
                            else spec.quantity, unit)
            if scale != 1.0 or zero:
                f = Expression(f"({text})" + (f"*{scale!r}" if scale != 1.0 else "")
                               + (f" + {zero!r}" if zero else ""))
        elif unit:
            raise ModelError(f"{where}: this value has no unit (got {unit!r})")
        _variables(f, spec, where)
        return f
    if isinstance(raw, dict) and "table" in raw:
        return _table(raw["table"], spec, where)
    value = number(raw, spec.quantity, where)
    _limits(value, spec, where)
    return Constant(value)


def _table(t: Any, spec: FieldSpec, where: str) -> Table:
    if not isinstance(t, dict) or not {"variable", "x", "y"} <= set(t):
        raise ModelError(f"{where}: a table needs variable, x and y")
    variable = t["variable"]
    if variable not in ("t", "T"):
        raise ModelError(f"{where}: a table depends on t (time) or T (temperature)")
    axis = "time" if variable == "t" else "temperature"
    xs = [number({"value": v, "unit": t.get("x_unit")}, axis, f"{where} table {variable}")
          for v in t["x"]]
    unit = {"unit": t.get("unit")} if spec.quantity else {}
    ys = [number({"value": v, **unit}, spec.quantity, f"{where} table value") for v in t["y"]]
    for y in ys:
        _limits(y, spec, where)
    f = Table(xs, ys, variable, t.get("extrapolate", "hold"))
    _variables(f, spec, where)
    return f


def _variables(f: Function, spec: FieldSpec, where: str) -> None:
    if spec.variables is None:
        return
    if isinstance(f, Expression):
        used = {n for n in f._names if n in "txyT"}  # noqa: SLF001 - parsed names
    else:
        used = {f.variable} if isinstance(f, Table) else set()
    bad = sorted(used - set(spec.variables))
    if bad:
        raise ModelError(f"{where}: may depend on {', '.join(spec.variables)} only, not on "
                         f"{', '.join(bad)}")


def field_value(raw: Any, spec: FieldSpec, where: str) -> Any:
    """The stored SI value of one form field from its entry.

    Raises
    ------
    ModelError
        If the entry cannot be read, has the wrong unit or is outside the field's limits.
    """
    if raw is None or raw == "" or raw == {"value": ""}:
        if spec.optional:
            return None
        raise ModelError(f"{where}: enter a value")
    kind = spec.kind
    if kind == "function":
        return function(raw, spec, where)
    if kind == "float":
        value = number(raw, spec.quantity, where)
        _limits(value, spec, where)
        return value
    if kind == "int":
        value = number(raw, None, where)
        if value != int(value):
            raise ModelError(f"{where}: enter a whole number")
        _limits(value, spec, where)
        return int(value)
    if kind == "bool":
        if not isinstance(raw, bool):
            raise ModelError(f"{where}: choose yes or no")
        return raw
    if kind == "choice":
        match = [c for c in spec.choices or () if c == raw or str(c) == str(raw)]
        if not match:
            raise ModelError(f"{where}: choose one of "
                             f"{', '.join(str(c) for c in spec.choices or ())}")
        return match[0]
    if kind in ("str", "selection"):
        if not isinstance(raw, str):
            raise ModelError(f"{where}: enter text")
        return raw.strip()
    if kind in ("selection_list", "str_list"):
        items = [raw] if isinstance(raw, str) else raw
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            raise ModelError(f"{where}: give a list of names")
        return list(items)
    if kind == "str_lists":
        if not isinstance(raw, list) or not all(isinstance(i, list) for i in raw):
            raise ModelError(f"{where}: give a list of lists of names")
        return [[str(v) for v in i] for i in raw]
    if kind == "float_list":
        values, unit = (raw["values"], raw.get("unit")) if isinstance(raw, dict) else (raw, None)
        return [number({"value": v, "unit": unit} if spec.quantity and not isinstance(
            v, (dict, str)) else v, spec.quantity, where) for v in values]
    if kind == "xy_list":
        return points(raw, where)
    if kind == "dict":
        if not isinstance(raw, dict):
            raise ModelError(f"{where}: give named values")
        return {str(k): number(v, spec.quantity, f"{where} {k}") for k, v in raw.items()}
    raise ModelError(f"{where}: this field cannot be edited")


def points(raw: Any, where: str) -> list[tuple[float, float]]:
    """``{"points": [[x, y], ...], "unit": "mm"}`` or a list of quantity pairs, in m."""
    unit = raw.get("unit") if isinstance(raw, dict) else None
    pairs = raw.get("points") if isinstance(raw, dict) else raw
    if not isinstance(pairs, list) or not all(
            isinstance(p, (list, tuple)) and len(p) == 2 for p in pairs):
        raise ModelError(f"{where}: give points as [x, y] pairs with a unit")

    def one(v: Any) -> float:
        return number(v if isinstance(v, (dict, str)) else {"value": v, "unit": unit},
                      "length", where)

    return [(one(x), one(y)) for x, y in pairs]
