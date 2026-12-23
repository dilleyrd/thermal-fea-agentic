"""Engineering reference tools of the Workbench: libraries, correlations, HTC, units.

Pure and JSON-ready: every dimensional number carries a unit or an SI key suffix (``_K``,
``_m``). SI and kelvin inside; display conversion uses :mod:`thermalfea.core.units`. No Qt
and no HTTP. Refusals are :class:`~thermalfea.core.errors.ModelError`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

from ..convection import calculator
from ..convection.correlation_info import CORRELATION_INFO, H_FROM_NU, properties_at
from ..convection.correlations import CORRELATIONS, inclined_face_messages
from ..convection.fluid_props import fluid_props
from ..core.errors import ModelError
from ..core.functions import Constant, Function, Table
from ..core.units import (
    PRESETS,
    QUANTITIES,
    UnitSettings,
    from_si,
    label_of,
    si_label,
    to_si,
    unit_label,
    units_of,
)
from ..materials import library
from ..materials.material import Fluid, Material

#: Points of a sampled property curve.
CURVE_POINTS = 41
#: Sampling range [K] of a temperature-dependent expression (it has no range of its own).
EXPRESSION_RANGE_K = (200.0, 1500.0)
#: Quantities whose values may be given in the units of another one.
TEMPERATURES = ("temperature", "temperature_difference")

#: ``params`` key of a correlation -> (label, quantity, fixed unit of the stored number).
PARAM_META: dict[str, tuple[str, str | None, str]] = {
    "theta_deg": ("Inclination from vertical", None, "deg"),
    "x0": ("Leading edge x", "length", ""),
    "y0": ("Leading edge y", "length", ""),
    "dir_x": ("Flow direction x", None, "-"),
    "dir_y": ("Flow direction y", None, "-"),
    "C": ("Coefficient C", None, "-"),
    "n": ("Exponent n", None, "-"),
    "S": ("Plate spacing S", "length", ""),
    "W": ("Slot width W", "length", ""),
    "D": ("Nozzle diameter D", "length", ""),
    "H": ("Nozzle-to-surface distance H", "length", ""),
    "x_r": ("Half-width x_r averaged over", "length", ""),
    "r_r": ("Radius r_r averaged over", "length", ""),
}

_JET_PARAMS = {"slot_jet": ("W", "H", "x_r"), "round_jet": ("D", "H", "r_r")}
#: ``params`` keys each correlation reads in a boundary condition: (required, optional).
CORRELATION_PARAMS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "inclined_natural": (("theta_deg",), ()),
    "plate_forced_local": (("x0", "y0", "dir_x", "dir_y"), ()),
    "power_law": (("C", "n"), ()),
    "vchannel_natural": (("S",), ()),
    "vchannel_one_side_natural": (("S",), ()),
    "slot_jet": (("W", "H"), ("x_r",)),
    "round_jet": (("D", "H"), ("r_r",)),
}

#: Calculator input -> (label, quantity or None, unit of a dimensionless/fixed number).
INPUT_META: dict[str, tuple[str, str | None, str]] = {
    "length": ("Characteristic length", "length", ""),
    "velocity": ("Velocity", "velocity", ""),
    "x": ("Distance from leading edge", "length", ""),
    "mass_flow": ("Mass flow", "mass_flow", ""),
    "area": ("Flow area", "area", ""),
    "wetted_perimeter": ("Wetted perimeter", "length", ""),
    "multiplier": ("Multiplier", None, "-"),
    "diameter_ratio": ("Diameter ratio D_i/D_o", None, "-"),
    **{k: v for k, v in PARAM_META.items() if k not in ("x0", "y0", "dir_x", "dir_y")},
}

_SKETCHES: dict[str, str] = {
    "plate_forced_avg": "Flow along a flat plate; L is the plate length in the flow direction.",
    "plate_forced_local": "Flow along a flat plate; x is measured from the leading edge.",
    "cylinder_crossflow": "Flow across a long circular cylinder; D is its diameter.",
    "square_corner_crossflow": "Flow -> <> : a corner of the square faces the flow; D diagonal.",
    "square_face_crossflow": "Flow -> [] : a face of the square faces the flow; D side.",
    "hexagon_face_crossflow": "A face of the hexagon faces the flow; D is corner to corner.",
    "hexagon_corner_crossflow": "A corner of the hexagon faces the flow; D is face to face.",
    "plate_front_crossflow": "Flow -> | : the upstream face of a thin plate; D is its height.",
    "plate_back_crossflow": "Flow -> | : the downstream face of a thin plate; D is its height.",
    "sphere_forced": "Uniform stream past a sphere of diameter D.",
    "slot_jet": "Slot of width W, height H above the surface; average over |x| <= x_r.",
    "round_jet": "Round nozzle of diameter D, height H above the surface; average r <= r_r.",
    "duct_internal": "Fluid inside a duct; D_h = 4 A / P_wet. Use a stream in a model.",
    "vplate_natural": "Vertical surface of height L in still fluid.",
    "vplate_natural_laminar": "Vertical surface of height L in still fluid, laminar.",
    "inclined_natural": "Plate tilted theta from vertical; L along the slope.",
    "hplate_up_natural": "Horizontal surface, hot side up or cold side down; L = A_s / P.",
    "hplate_down_natural": "Horizontal surface, hot side down or cold side up; L = A_s / P.",
    "hcyl_natural": "Long horizontal cylinder of diameter D in still fluid.",
    "sphere_natural": "Sphere of diameter D in still fluid.",
    "vchannel_natural": "Two vertical isothermal plates S apart, channel height L.",
    "vchannel_one_side_natural": "This plate heated, opposite plate adiabatic, S apart, height L.",
    "power_law": "User law h = C |T_s - T_inf|^n; no geometry.",
}


# ------------------------------------------------------------------------ unit helpers


def settings_for(quantity: str, unit: str) -> UnitSettings:
    """Return unit settings in which ``quantity`` is shown in ``unit`` (identifier or label)."""
    if quantity not in QUANTITIES:
        raise ModelError(f"unknown quantity {quantity!r}; valid: {', '.join(QUANTITIES)}")
    key = "temperature" if quantity == "temperature_difference" else quantity
    wanted = str(unit).strip().replace("·", " ")
    for ident in units_of(quantity):
        if wanted in (ident, label_of(quantity, ident)):
            return UnitSettings(**{key: ident})
    offered = ", ".join(units_of(quantity))
    raise ModelError(f"unknown {quantity.replace('_', ' ')} unit {unit!r}; use one of {offered}")


def unit_info(quantity: str | None, settings: UnitSettings) -> dict[str, Any]:
    """The unit identifier, label and choices of a quantity (empty for ``None``)."""
    if quantity is None:
        return {"quantity": None, "unit": "", "unit_label": "", "unit_choices": []}
    return {
        "quantity": quantity,
        "unit": settings.unit(quantity),
        "unit_label": unit_label(quantity, settings),
        "unit_choices": [{"id": u, "label": label_of(quantity, u)} for u in units_of(quantity)],
    }


def shown(value: float, quantity: str | None, settings: UnitSettings) -> float:
    """An SI number in display units."""
    if quantity is None:
        return float(value)
    return float(from_si(float(value), quantity, settings))


def parse_quantity(value: Any, quantity: str | None, name: str) -> float:
    """Return the SI number of ``{"value", "unit"}``, ``"5 mm"`` or a bare dimensionless one.

    Parameters
    ----------
    value : Any
        The supplied value.
    quantity : str or None
        Quantity of the number; ``None`` for a dimensionless one.
    name : str
        Field name used in messages.

    Raises
    ------
    ModelError
        For a missing unit of a dimensional quantity, an unknown unit or a non-finite number.
    """
    unit: str | None = None
    number: Any = value
    if isinstance(value, Mapping):
        number, unit = value.get("value"), value.get("unit")
    elif isinstance(value, str):
        match = re.match(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*$", value)
        if match is None:
            raise ModelError(f"{name}: {value!r} is not a number with a unit")
        number, unit = match.group(1), match.group(2) or None
    if isinstance(number, bool):
        raise ModelError(f"{name}: a number is needed")
    try:
        out = float(number)
    except (TypeError, ValueError):
        raise ModelError(f"{name}: a number is needed, got {number!r}") from None
    if not math.isfinite(out):
        raise ModelError(f"{name}: the number must be finite")
    if quantity is None:
        if unit not in (None, "", "-"):
            raise ModelError(f"{name}: this number has no unit, got {unit!r}")
        return out
    if not unit:
        raise ModelError(f"{name}: give the unit, one of {', '.join(units_of(quantity))}")
    return float(to_si(out, quantity, settings_for(quantity, unit)))


def units_info(settings: UnitSettings | None = None) -> dict[str, Any]:
    """Unit presets, quantities with their units, and the overrides of ``settings``.

    ``preset`` is the preset equal to ``settings`` apart from temperature, else ``None``;
    ``custom_overrides`` lists the units that differ from the nearest preset (``base``).
    """
    settings = settings or UnitSettings()
    current = asdict(settings)
    presets = {name: asdict(value) for name, value in PRESETS.items()}

    def differing(name: str) -> dict[str, str]:
        return {
            q: u for q, u in current.items() if q != "temperature" and presets[name][q] != u
        }

    base = min(presets, key=lambda name: len(differing(name)))
    overrides = differing(base)
    quantities = []
    for quantity in QUANTITIES:
        info = unit_info(quantity, settings)
        quantities.append({
            "quantity": quantity,
            "label": quantity.replace("_", " ").capitalize(),
            "si_unit": units_of(quantity)[0],
            "si_label": si_label(quantity),
            "unit": info["unit"],
            "unit_label": info["unit_label"],
            "units": info["unit_choices"],
            "follows": "temperature" if quantity == "temperature_difference" else None,
        })
    return {
        "presets": presets,
        "quantities": quantities,
        "current": current,
        "preset": None if overrides else base,
        "base": base,
        "custom_overrides": overrides,
    }


def convert(
    value: float, quantity: str, from_unit: str, to_unit: str, difference: bool = False
) -> dict[str, Any]:
    """Convert a number between two units of one quantity.

    Parameters
    ----------
    value : float
        Number in ``from_unit``.
    quantity : str
        One of the core quantities.
    from_unit, to_unit : str
        Unit identifiers or labels.
    difference : bool
        Treat a temperature as a temperature difference (no offset).
    """
    if difference and quantity in TEMPERATURES:
        quantity = "temperature_difference"
    source = settings_for(quantity, from_unit)
    target = settings_for(quantity, to_unit)
    number = parse_quantity(float(value), None, "value")
    si = float(to_si(number, quantity, source))
    return {
        "quantity": quantity,
        "value": float(from_si(si, quantity, target)),
        "unit": target.unit(quantity),
        "unit_label": unit_label(quantity, target),
        "si": si,
        "si_unit": units_of(quantity)[0],
    }


# ------------------------------------------------------------------------- libraries


def _raw_builtin(filename: str) -> dict[str, dict[str, Any]]:
    """The built-in data records by name, with their reference text and notes."""
    return {row["name"]: row for row in library._read_builtin(filename)}


def builtin_reference(name: str) -> str | None:
    """Reference text of a built-in solid, ``None`` if there is no such entry."""
    return _raw_builtin("solids.json").get(name, {}).get("source")


def sample_function(
    fn: Function, quantity: str | None, settings: UnitSettings
) -> dict[str, Any] | None:
    """Plot data of a temperature-dependent property, ``None`` for one without a curve."""
    if not fn.depends_on_T:
        return None
    if isinstance(fn, Table):
        temps = np.asarray(fn.xs, dtype=float)
    else:
        temps = np.linspace(*EXPRESSION_RANGE_K, CURVE_POINTS)
    values = np.broadcast_to(np.asarray(fn(T=temps), dtype=float), temps.shape)
    good = np.isfinite(values)
    return {
        "T_K": [float(t) for t in temps[good]],
        "T": [shown(t, "temperature", settings) for t in temps[good]],
        "T_unit": unit_label("temperature", settings),
        "si": [float(v) for v in values[good]],
        "value": [shown(v, quantity, settings) for v in values[good]],
    }


def preview_function(
    raw: Any, quantity: str | None, variables: list[str] | None,
    settings: UnitSettings, box_m: list[float] | None = None,
) -> dict[str, Any]:
    """Check one entered value and sample it over its first variable for a preview plot.

    The other variables stay at t = 0 s, T = 300 K and the lower left of the model. ``box_m`` is
    the model's bounding box. A refused entry raises :class:`ModelError` with the reason.
    """
    from ..core.forms import FieldSpec
    from .native_values import function

    if quantity is not None and quantity not in QUANTITIES:
        raise ModelError(f"unknown quantity {quantity!r}")
    names = tuple(v for v in ("T", "t", "x", "y") if variables is None or v in variables)
    fn = function(raw, FieldSpec("value", "Value", "function", quantity=quantity,
                                 variables=names), "This value")
    if isinstance(fn, Constant):
        used = []
    elif isinstance(fn, Table):
        used = [fn.variable]
    else:
        used = [v for v in names if v in fn._names]  # noqa: SLF001 - parsed names
    out: dict[str, Any] = {"variable": used[0] if used else None, "x": [], "y": [],
                           "x_label": "", "uses": used, "note": "",
                           "y_label": unit_label(quantity, settings) if quantity else ""}
    if not used:
        value = float(np.asarray(fn(t=0.0, x=0.0, y=0.0, T=300.0)))
        return {**out, "value": shown(value, quantity, settings)}
    var = used[0]
    x0, y0, x1, y1 = box_m or (0.0, 0.0, 1.0, 1.0)
    if isinstance(fn, Table):
        at = np.asarray(fn.xs, dtype=float)
    else:
        low, high = {"T": EXPRESSION_RANGE_K, "t": (0.0, 3600.0), "x": (x0, x1),
                     "y": (y0, y1)}[var]
        at = np.linspace(low, high, CURVE_POINTS)
    fixed: dict[str, Any] = {"t": 0.0, "T": 300.0, "x": x0, "y": y0, var: at}
    values = np.broadcast_to(np.asarray(fn(**fixed), dtype=float), at.shape)
    good = np.isfinite(values)
    if not good.any():
        raise ModelError("This value has no finite result in the previewed range.")
    axis = {"T": "temperature", "t": "time"}.get(var, "length")
    label = {"T": "Temperature", "t": "Time"}.get(var, var)
    out.update(x=[shown(v, axis, settings) for v in at[good]],
               y=[shown(v, quantity, settings) for v in values[good]],
               x_label=f"{label} ({unit_label(axis, settings)})")
    if len(used) > 1:
        out["note"] = "The other variables are held: t = 0 s, T = 300 K, lower-left corner."
    return out


def _property(
    fn: Function, label: str, quantity: str, settings: UnitSettings
) -> dict[str, Any]:
    out: dict[str, Any] = {"label": label, **unit_info(quantity, settings)}
    constant = isinstance(fn, Constant)
    out["mode"] = "constant" if constant else ("table" if isinstance(fn, Table) else "expression")
    out["si"] = float(fn.value) if constant else None
    out["value"] = shown(fn.value, quantity, settings) if constant else None
    out["expression"] = getattr(fn, "text", None)
    out["curve"] = sample_function(fn, quantity, settings)
    return out


def _material_entry(
    material: Material, origin: str, record: dict[str, Any], settings: UnitSettings
) -> dict[str, Any]:
    specs = (("k", "Conductivity", "conductivity"), ("rho", "Density", "density"),
             ("cp", "Specific heat", "specific_heat"),
             ("k2", "Conductivity across axis", "conductivity"))  # fmt: skip
    props = {
        name: _property(getattr(material, name), label, quantity, settings)
        for name, label, quantity in specs
        if getattr(material, name) is not None
    }
    tables = [fn for fn in (material.k, material.rho, material.cp, material.k2)
              if isinstance(fn, Table) and fn.variable == "T"]  # fmt: skip
    pc = material.phase_change
    return {
        "name": material.name,
        "library": origin,
        "reference": record.get("source") if isinstance(record.get("source"), str) else None,
        "note": record.get("note"),
        "orthotropic": material.orthotropic,
        "properties": props,
        "range_K": [max(t.xs[0] for t in tables), min(t.xs[-1] for t in tables)]
        if tables else None,  # fmt: skip
        "phase_change": None if pc is None else {
            "T_sol_K": pc.T_sol, "T_liq_K": pc.T_liq, "latent_heat_J_per_kg": pc.latent_heat,
        },  # fmt: skip
    }


def _user_library(user_path: Path | None, warnings: list[str]) -> tuple[dict, dict]:
    try:
        return library.load_user_library(user_path)
    except ModelError as exc:
        warnings.append(str(exc))
        return {}, {}


def materials_library(
    units: UnitSettings | None = None, user_path: Path | None = None
) -> dict[str, Any]:
    """Built-in and user solids with values, reference text, ranges and property curves."""
    settings = units or UnitSettings()
    warnings: list[str] = []
    records = _raw_builtin("solids.json")
    out = [
        _material_entry(m, "builtin", records.get(name, {}), settings)
        for name, m in library.solids().items()
    ]
    user, _ = _user_library(user_path, warnings)
    out += [_material_entry(m, "user", {}, settings) for m in user.values()]
    return {"materials": out, "warnings": warnings}


def _fluid_entry(
    fluid: Fluid, origin: str, record: dict[str, Any], settings: UnitSettings
) -> dict[str, Any]:
    temps = np.asarray(fluid.T, dtype=float)
    shown_t = [shown(t, "temperature", settings) for t in temps]
    props = fluid_props(fluid, temps)
    columns = (
        ("rho", "Density", "density", "", props.rho),
        ("cp", "Specific heat", "specific_heat", "", props.cp),
        ("mu", "Dynamic viscosity", None, "Pa s", props.mu),
        ("k", "Conductivity", "conductivity", "", props.k),
        ("beta", "Expansion coefficient", None, "1/K", props.beta),
        ("Pr", "Prandtl number", None, "-", props.Pr),
    )
    out: dict[str, Any] = {}
    for name, label, quantity, fixed, values in columns:
        info = unit_info(quantity, settings)
        if quantity is None:
            info.update(unit=fixed, unit_label=fixed)
        out[name] = {
            "label": label,
            **info,
            "curve": {
                "T_K": [float(t) for t in temps],
                "T": shown_t,
                "T_unit": unit_label("temperature", settings),
                "si": [float(v) for v in values],
                "value": [shown(v, quantity, settings) for v in values],
            },
        }
    return {
        "name": fluid.name,
        "library": origin,
        "ideal_gas": fluid.ideal_gas,
        "reference": record.get("source"),
        "note": record.get("note"),
        "range_K": [float(temps[0]), float(temps[-1])],
        "properties": out,
    }


def fluids_library(
    units: UnitSettings | None = None, user_path: Path | None = None
) -> dict[str, Any]:
    """Built-in and user fluids with their property tables as plottable curves."""
    settings = units or UnitSettings()
    warnings: list[str] = []
    records = _raw_builtin("fluids.json")
    builtin = library.fluids()
    out = [
        _fluid_entry(f, "builtin", records.get(name, {}), settings)
        for name, f in builtin.items()
    ]
    _, user = _user_library(user_path, warnings)
    taken = {name.casefold() for name in builtin}
    for name, fluid in user.items():
        if name.casefold() in taken:
            warnings.append(f"user fluid {name!r} has a built-in name and is not used")
            continue
        out.append(_fluid_entry(fluid, "user", {}, settings))
    return {"fluids": out, "warnings": warnings}


# ---------------------------------------------------------------------- correlations


def _calculator_inputs(cid: str) -> list[dict[str, Any]]:
    info = CORRELATION_INFO[cid]
    names = list(info.inputs)
    optional: list[str] = []
    if cid.startswith("hplate") or cid == "inclined_natural":
        optional.append("face_direction")
    if cid == "duct_internal":
        optional += ["cross_section", "diameter_ratio", "wall", "option"]
    optional.append("multiplier")
    out = []
    for name in [*names, *optional]:
        label, quantity, fixed = INPUT_META.get(
            name, (name.replace("_", " ").capitalize(), None, "")
        )
        out.append({
            "name": name,
            "label": label,
            "quantity": quantity,
            "unit": units_of(quantity)[0] if quantity else fixed,
            "required": name not in optional,
        })
    return out


def correlations() -> dict[str, Any]:
    """Every native correlation with inputs, units, validity, sketch text and ``params``."""
    out = []
    for cid, core in CORRELATIONS.items():
        info = CORRELATION_INFO[cid]
        required, optional = CORRELATION_PARAMS.get(cid, ((), ()))
        boundary = core.kind != "internal"
        out.append({
            "id": cid,
            "title": info.title,
            "kind": core.kind,
            "formula": info.formula,
            "validity": info.validity,
            "validity_ranges": {k: [lo, hi] for k, (lo, hi) in core.validity.items()},
            "conditional_ranges": [b.condition_text() for b in core.conditional],
            "length": info.length,
            "geometry_sketch": _SKETCHES[cid],
            "properties_at": properties_at(cid),
            "reference": core.source,
            "theory": info.source,
            "needs_fluid": info.needs_fluid,
            "inputs": _calculator_inputs(cid),
            "params": {"required": list(required), "optional": list(optional)},
            "boundary_condition": boundary,
            "load_types": ["correlation_convection", "convection"] if boundary
            else ["convection"],  # fmt: skip
        })
    return {"relation": H_FROM_NU, "correlations": out}


# ------------------------------------------------------------------------ calculator


def htc(spec: Mapping[str, Any], units: UnitSettings | None = None) -> dict[str, Any]:
    """Standalone heat-transfer coefficient through the native calculator.

    Parameters
    ----------
    spec : mapping
        ``correlation``, ``fluid``, ``T_surface``, ``T_inf`` and ``inputs`` (name ->
        quantity). Dimensional numbers need a unit (``{"value", "unit"}`` or ``"5 mm"``).
    units : UnitSettings, optional
        Display units of the returned ``h`` and film temperature.
    """
    settings = units or UnitSettings()
    cid = str(spec.get("correlation") or "")
    if cid not in CORRELATIONS:
        raise ModelError(f"unknown correlation {cid!r}; choose one of the listed correlations")
    info = CORRELATION_INFO[cid]
    for key in ("T_surface", "T_inf"):
        if spec.get(key) is None:
            raise ModelError(f"enter {key} with its unit")
    T_s = parse_quantity(spec["T_surface"], "temperature", "T_surface")
    T_i = parse_quantity(spec["T_inf"], "temperature", "T_inf")
    inputs: dict[str, Any] = {}
    for name, value in (spec.get("inputs") or {}).items():
        if value is None or value == "":
            continue
        if name in ("face_direction", "cross_section", "wall", "option"):
            inputs[name] = str(value)
            continue
        meta = INPUT_META.get(name)
        if meta is None:
            raise ModelError(f"unknown input {name!r} of the heat-transfer calculator")
        if name == "theta_deg" and isinstance(value, Mapping):
            # the calculator takes degrees; an angle in radians is converted
            unit = value.get("unit") or "deg"
            angle = parse_quantity(value.get("value"), None, name)
            radians = parse_quantity({"value": angle, "unit": unit}, "angle", name)
            inputs[name] = math.degrees(radians)
        else:
            inputs[name] = parse_quantity(value, meta[1], name)
    fluid = spec.get("fluid") or None
    try:
        result = calculator.htc(cid, fluid if info.needs_fluid else None, T_s, T_i, **inputs)
    except (TypeError, ValueError) as exc:
        raise ModelError(f"cannot compute h: {exc}") from None
    warnings = list(result.warnings)
    if cid == "inclined_natural" and "face_direction" not in inputs:
        warnings += [m for m in inclined_face_messages(None, T_s - T_i) if m not in warnings]

    def quantity(si: float, name: str) -> dict[str, Any]:
        return {
            "value": shown(si, name, settings),
            "unit": settings.unit(name),
            "unit_label": unit_label(name, settings),
            "si": float(si),
        }

    def number(value: float | None) -> float | None:
        return None if value is None else float(value)

    return {
        "correlation": cid,
        "title": info.title,
        "fluid": fluid if info.needs_fluid else None,
        "h": quantity(result.h, "htc"),
        "h_W_per_m2K": float(result.h),
        "Nu": number(result.Nu),
        "Re": number(result.Re),
        "Ra": number(result.Ra),
        "Pr": number(result.Pr),
        "regime": result.regime,
        "T_film": quantity(result.T_film, "temperature"),
        "T_film_K": float(result.T_film),
        "T_surface_K": T_s,
        "T_inf_K": T_i,
        "length_m": number(result.length),
        "inputs_si": inputs,
        "warnings": warnings,
        "validity": info.validity,
        "formula": info.formula,
        "reference": CORRELATIONS[cid].source,
    }


def as_load(
    spec: Mapping[str, Any],
    result: Mapping[str, Any],
    *,
    load_type: str | None = None,
    selection: str = "",
) -> dict[str, Any]:
    """Operation arguments that turn a calculation into a load.

    Parameters
    ----------
    spec : mapping
        The specification given to :func:`htc`. ``params`` may add boundary-condition
        inputs the calculator has no field for (``x0, y0, dir_x, dir_y``, in m).
    result : mapping
        The answer of :func:`htc`.
    load_type : {"convection", "correlation_convection"}, optional
        Default: the correlation load, or a fixed ``h`` for internal duct flow.
    selection : str
        Boundary selection of the new load.

    Returns
    -------
    dict
        ``type``, ``fields`` (quantities with units, SI) and ``warnings``.
    """
    cid = result["correlation"]
    internal = CORRELATIONS[cid].kind == "internal"
    load_type = load_type or ("convection" if internal else "correlation_convection")
    T_inf = {"value": float(result["T_inf_K"]), "unit": "K"}
    out: dict[str, Any] = {"selection": selection, "T_inf": T_inf}
    notes: list[str] = []
    if load_type == "convection":
        out["h"] = {"value": float(result["h_W_per_m2K"]), "unit": "W/(m^2 K)"}
        notes.append(
            f"h is fixed at the value for T_surface = {result['T_surface_K']:g} K; it does "
            "not follow the wall temperature"
        )
    elif load_type == "correlation_convection":
        if internal:
            raise ModelError(
                "internal duct flow is modelled with a stream; use a convection load for a "
                "fixed h"
            )
        inputs = result["inputs_si"]
        required, optional = CORRELATION_PARAMS.get(cid, ((), ()))
        given = {**inputs, **(spec.get("params") or {})}
        params = {k: float(given[k]) for k in (*required, *optional) if k in given}
        missing = [k for k in required if k not in params]
        if missing:
            notes.append(f"the load still needs the extra inputs {', '.join(missing)}")
        out.update(correlation=cid, fluid=result["fluid"] or "", params=params)
        if "velocity" in inputs:
            out["velocity"] = {"value": float(inputs["velocity"]), "unit": "m/s"}
        if "length" in inputs:
            out["char_length"] = {"value": float(inputs["length"]), "unit": "m"}
        if "face_direction" in inputs:
            out["face_direction"] = inputs["face_direction"]
        if "multiplier" in inputs:
            out["multiplier"] = float(inputs["multiplier"])
    else:
        raise ModelError("the load type must be 'convection' or 'correlation_convection'")
    return {"type": load_type, "fields": out, "warnings": notes}
