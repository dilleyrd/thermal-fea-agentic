"""Model construction from supplied engineering facts (M1, A05, A08, A09).

Every physical value arrives as ``{"value": v, "unit": "..."}`` and is converted with the core
unit tables; a bare number or an unknown unit is rejected (units are checked at entry, §7 M1).
Geometric targets are *engineering selectors* turned into durable selection recipes:

``{"part": "HotSlab", "status": "exterior", "x": [0, 0], "unit": "mm"}``
``{"between": ["HotSlab", "ColdSlab"]}`` (the shared boundary of two parts)

Part names are resolved to part identities here, so recipes survive renames and rebuilds.
"""

from __future__ import annotations

import math
import re
from typing import Any

from ..core.errors import ModelError
from ..core.functions import Constant
from ..core.units import UnitSettings, to_si, units_of
from ..materials import library
from ..materials.material import Material
from ..model import bcs
from ..model.identity import create_part, ensure_ids
from ..model.model import Model, RegionAssignment
from ..model.selections import Selection
from .assistant_log import note_conversion

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-\.\(\)/]{0,63}$")


def check_name(name: Any, what: str) -> str:
    """Names are data: printable, bounded, no control characters."""
    if not isinstance(name, str) or not _NAME.match(name):
        raise ModelError(
            f"{what} {name!r} is not an acceptable name (letters, digits, space, _-.()/; "
            "at most 64 characters)"
        )
    return name


def si(value: Any, quantity: str, what: str) -> float:
    """Convert ``{"value": v, "unit": u}`` of ``quantity`` to SI; reject anything else."""
    if not isinstance(value, dict) or "value" not in value or "unit" not in value:
        raise ModelError(
            f"{what}: give a value with its unit, e.g. {{\"value\": 10, \"unit\": "
            f"\"{units_of(quantity)[0]}\"}}; supported units: {', '.join(units_of(quantity))}"
        )
    v, unit = value["value"], value["unit"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ModelError(f"{what}: value must be a finite number")
    if unit not in units_of(quantity):
        raise ModelError(
            f"{what}: unit {unit!r} is not a {quantity.replace('_', ' ')} unit; "
            f"use one of {', '.join(units_of(quantity))}"
        )
    out = float(to_si(float(v), quantity, UnitSettings(**{quantity: unit})))
    note_conversion(what, v, unit, quantity, out)
    return out


def length(value: Any, unit: str | None, what: str) -> float:
    """A coordinate given either as ``{"value","unit"}`` or as a number in ``unit``."""
    if isinstance(value, dict):
        return si(value, "length", what)
    if unit is None:
        raise ModelError(f"{what}: give a length unit")
    return si({"value": value, "unit": unit}, "length", what)


def part_uid(model: Model, name: str) -> str:
    for part in model.parts:
        if part.name == name or part.uid == name:
            return part.uid
    names = ", ".join(p.name for p in model.parts) or "none"
    raise ModelError(f"unknown part {name!r}; parts are: {names}")


def part_name(model: Model, uid: str) -> str:
    return next((p.name for p in model.parts if p.uid == uid), uid)


def selector_recipe(model: Model, selector: dict[str, Any]) -> dict[str, Any]:
    """Turn an engineering selector into a declarative curve recipe (dim 1)."""
    if not isinstance(selector, dict):
        raise ModelError("a target selector must be an object")
    unit = selector.get("unit")
    recipe: dict[str, Any] = {}
    if "between" in selector:
        pair = selector["between"]
        if not (isinstance(pair, list) and len(pair) == 2):
            raise ModelError("'between' needs exactly two part names")
        recipe.update(status="shared", owner=part_uid(model, pair[0]),
                      adjacent_owner=part_uid(model, pair[1]))
    else:
        if "part" in selector:
            recipe["owner"] = part_uid(model, selector["part"])
        status = selector.get("status", "exterior")
        if status not in ("exterior", "shared"):
            raise ModelError("status must be 'exterior' or 'shared'")
        recipe["status"] = status
        if "adjacent_part" in selector:
            recipe["adjacent_owner"] = part_uid(model, selector["adjacent_part"])
    for axis in ("x", "y", "radius"):
        if axis in selector:
            rng = selector[axis]
            if not (isinstance(rng, list) and len(rng) == 2):
                raise ModelError(f"{axis} must be a [min, max] range")
            recipe[axis] = [length(rng[0], unit, axis), length(rng[1], unit, axis)]
    recipe["tolerance"] = 1e-6 if "tolerance" not in selector else length(
        selector["tolerance"], unit, "tolerance")
    if set(recipe) <= {"status", "tolerance"}:
        raise ModelError("the selector is too broad: name a part, a part pair or coordinates")
    return recipe


def add_curve_selection(model: Model, name: str, recipe: dict[str, Any]) -> Selection:
    existing = model.selections.get(name)
    sel = Selection(name=name, dim=1, tags=[], fingerprints=[],
                    uid=existing.uid if existing else "", recipe=dict(recipe))
    model.selections[name] = sel
    return sel


def make_material(spec: Any, where: str) -> Material:
    """A library solid by name, or supplied properties ``{name, k, rho?, cp?}``."""
    if isinstance(spec, str):
        return library.solid(spec)
    if not isinstance(spec, dict) or "name" not in spec or "k" not in spec:
        raise ModelError(f"{where}: material must be a library name or {{name, k, rho, cp}}")
    name = check_name(spec["name"], "material name")
    k = si(spec["k"], "conductivity", f"{where} conductivity")
    rho = si(spec["rho"], "density", f"{where} density") if "rho" in spec else 1000.0
    cp = si(spec["cp"], "specific_heat", f"{where} specific heat") if "cp" in spec else 1000.0
    if k <= 0 or rho <= 0 or cp <= 0:
        raise ModelError(f"{where}: properties must be positive")
    return Material(name, k=Constant(k), rho=Constant(rho), cp=Constant(cp))


def _segments_intersect(p1: tuple[float, float], p2: tuple[float, float],
                        p3: tuple[float, float], p4: tuple[float, float]) -> bool:
    """Whether closed segments p1p2 and p3p4 share any point (orientation test)."""

    def orient(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def on_seg(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
        return (min(a[0], b[0]) <= c[0] <= max(a[0], b[0])
                and min(a[1], b[1]) <= c[1] <= max(a[1], b[1]))

    d1, d2 = orient(p3, p4, p1), orient(p3, p4, p2)
    d3, d4 = orient(p1, p2, p3), orient(p1, p2, p4)
    if ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4)):
        return True
    return ((d1 == 0 and on_seg(p3, p4, p1)) or (d2 == 0 and on_seg(p3, p4, p2))
            or (d3 == 0 and on_seg(p1, p2, p3)) or (d4 == 0 and on_seg(p1, p2, p4)))


def _polygon_vertices(p: dict[str, Any], name: str, unit: str,
                      analysis: str) -> list[tuple[float, float]]:
    """Validated polygon vertices in metres (>= 3, finite, nonzero area, simple)."""
    pts = p.get("points")
    if not isinstance(pts, list) or len(pts) < 3:
        raise ModelError(f"{name}: a polygon needs 'points', a list of at least 3 [x, y] vertices")
    verts: list[tuple[float, float]] = []
    for k, pt in enumerate(pts):
        if not (isinstance(pt, (list, tuple)) and len(pt) == 2):
            raise ModelError(f"{name}: point {k + 1} must be an [x, y] pair")
        verts.append((length(pt[0], unit, f"{name} point {k + 1} x"),
                      length(pt[1], unit, f"{name} point {k + 1} y")))
    n = len(verts)
    area2 = sum(verts[k][0] * verts[(k + 1) % n][1] - verts[(k + 1) % n][0] * verts[k][1]
                for k in range(n))
    if abs(area2) / 2.0 <= 1e-18:
        raise ModelError(f"{name}: the polygon has zero area (degenerate or collinear points)")
    if analysis == "axisymmetric" and any(v[0] < 0 for v in verts):
        raise ModelError(f"{name}: in an axisymmetric model every x (radius) must be nonnegative")
    for a in range(n):
        for b in range(a + 1, n):
            if b == a + 1 or (a == 0 and b == n - 1):
                continue  # adjacent edges share a vertex by construction
            if _segments_intersect(verts[a], verts[(a + 1) % n], verts[b], verts[(b + 1) % n]):
                raise ModelError(f"{name}: the polygon edges {a + 1} and {b + 1} intersect; "
                                 "the outline must not cross itself")
    return verts


def _circle_params(p: dict[str, Any], name: str, unit: str,
                   analysis: str) -> tuple[float, float, float]:
    """Validated circle centre and radius in metres."""
    if analysis == "axisymmetric":
        raise ModelError(f"{name}: a circle is not allowed in an axisymmetric model because a "
                         "full disc does not represent an axisymmetric section; use a "
                         "rectangle or polygon with x as the radius")
    for key in ("cx", "cy", "radius"):
        if key not in p:
            raise ModelError(f"{name}: a circle needs 'cx', 'cy' and 'radius'")
    cx, cy = length(p["cx"], unit, f"{name} cx"), length(p["cy"], unit, f"{name} cy")
    radius = length(p["radius"], unit, f"{name} radius")
    if radius <= 0:
        raise ModelError(f"{name}: the radius must be positive")
    return cx, cy, radius


def create_from_dimensions(spec: dict[str, Any]) -> tuple[Model, list[dict[str, Any]]]:
    """Parts from supplied dimensions; return the model and its assumptions.

    ``spec``: ``analysis`` (planar | axisymmetric), ``name``, ``length_unit``, ``depth``
    (planar out-of-plane thickness, ``{value, unit}``), ``parts`` = list of
    ``{name, x, y, width, height, material, material_source}`` and optional ``mesh_size``.
    A part may carry ``shape``: ``rectangle`` (default), ``polygon`` (``points`` =
    ``[[x, y], ...]``) or ``circle`` (``cx``, ``cy``, ``radius``; planar only).
    In an axisymmetric model x is the radius and heat flows are for the full 360° ring.
    """
    analysis = spec.get("analysis", "planar")
    if analysis not in ("planar", "axisymmetric"):
        raise ModelError("analysis must be 'planar' or 'axisymmetric'")
    unit = spec.get("length_unit")
    if unit not in units_of("length"):
        raise ModelError(f"length_unit must be one of {', '.join(units_of('length'))}")
    parts = spec.get("parts")
    if not isinstance(parts, list) or not parts:
        raise ModelError("give at least one part")
    model = Model(name=check_name(spec.get("name", "Study model"), "model name"),
                  analysis=analysis)
    assumptions: list[dict[str, Any]] = []
    depth = None
    if analysis == "planar":
        if "depth" not in spec:
            raise ModelError("a planar model needs its out-of-plane depth (thickness)")
        depth = si(spec["depth"], "length", "depth")
        if depth <= 0:
            raise ModelError("depth must be positive")
    from .. import api

    geo = api.Geometry(model)
    seen: set[str] = set()
    char_dims: list[float] = []
    for i, p in enumerate(parts):
        if not isinstance(p, dict):
            raise ModelError(f"part {i + 1} must be an object")
        name = check_name(p.get("name"), "part name")
        if name in seen:
            raise ModelError(f"duplicate part name {name!r}")
        seen.add(name)
        shape = p.get("shape", "rectangle")
        if shape not in ("rectangle", "polygon", "circle"):
            raise ModelError(f"{name}: unknown shape {shape!r}; use rectangle, polygon or circle")
        if shape == "polygon":
            op_id = f"poly_{i + 1}"
            verts = _polygon_vertices(p, name, unit, analysis)
            geo.polygon(vertices=verts, id=op_id)
            xs, ys = [v[0] for v in verts], [v[1] for v in verts]
            char_dims.append(min(max(xs) - min(xs), max(ys) - min(ys)))
        elif shape == "circle":
            op_id = f"circle_{i + 1}"
            cx, cy, radius = _circle_params(p, name, unit, analysis)
            geo.circle(cx, cy, radius, id=op_id)
            char_dims.append(2.0 * radius)
        else:
            x, y = length(p.get("x", 0.0), unit, f"{name} x"), length(p.get("y", 0.0), unit,
                                                                      f"{name} y")
            w, h = length(p.get("width"), unit, f"{name} width"), length(p.get("height"), unit,
                                                                         f"{name} height")
            if w <= 0 or h <= 0:
                raise ModelError(f"{name}: width and height must be positive")
            if analysis == "axisymmetric" and x < 0:
                raise ModelError(f"{name}: the radius must be nonnegative")
            op_id = f"rect_{i + 1}"
            geo.rectangle(x, y, w, h, id=op_id)
            char_dims.extend((w, h))
        sel_name = f"{name} body"
        model.selections[sel_name] = Selection(name=sel_name, dim=2, tags=[], fingerprints=[],
                                               recipe={"op": op_id})
        material = make_material(p.get("material"), name)
        model.materials.setdefault(material.name, material)
        model.regions.append(RegionAssignment(sel_name, material.name,
                                              depth if depth is not None else 1.0, 0.0))
        create_part(model, name, [sel_name])
        source = p.get("material_source", "supplied")
        if source not in ("supplied", "retrieved", "derived", "assumed"):
            raise ModelError(f"{name}: material_source must be supplied, retrieved, derived or "
                             "assumed")
        if source == "assumed":
            assumptions.append({"subject": f"material of {name}", "value": material.name,
                                "source": "assumed", "consequential": True})
        if not isinstance(p.get("material"), dict) or "rho" not in p.get("material", {}):
            assumptions.append({
                "subject": f"density and heat capacity of {name}",
                "value": "placeholder (steady results do not depend on them)",
                "source": "assumed", "consequential": False,
            } if isinstance(p.get("material"), dict) else {
                "subject": f"properties of {name}", "value": f"library entry {material.name}",
                "source": "retrieved", "consequential": False,
            })
    if "mesh_size" in spec:
        model.mesh_settings.global_size = si(spec["mesh_size"], "length", "mesh_size")
    else:
        model.mesh_settings.global_size = min(char_dims) / 4.0
        assumptions.append({"subject": "mesh size", "value": model.mesh_settings.global_size,
                            "unit": "m", "source": "derived",
                            "consequential": False, "note": "a quarter of the smallest dimension"})
    if analysis == "planar":
        assumptions.append({"subject": "out-of-plane depth", "value": depth, "unit": "m",
                            "source": "supplied", "consequential": True})
    else:
        assumptions.append({"subject": "revolution", "value": "full 360° ring",
                            "source": "derived", "consequential": True})
    ensure_ids(model)
    return model, assumptions


BC_KINDS = {
    "fixed_temperature": ("temperature", "T"),
    "heat_flux": ("heat_flux", "q"),
    "heat_flow": ("power", "P"),
    "convection": ("htc", "h"),
    "adiabatic": (None, None),
}


def make_bc(name: str, kind: str, selection: str, value: Any = None,
            ambient: Any = None) -> bcs.BoundaryCondition:
    """A boundary condition with unit-checked values (convection needs an ambient)."""
    if kind not in BC_KINDS:
        raise ModelError(f"unsupported boundary condition {kind!r}; use one of "
                         f"{', '.join(BC_KINDS)}")
    if kind == "fixed_temperature":
        return bcs.FixedTemperature(name, selection, T=Constant(si(value, "temperature", name)))
    if kind == "heat_flux":
        return bcs.HeatFlux(name, selection, q=Constant(si(value, "heat_flux", name)))
    if kind == "heat_flow":
        return bcs.HeatFlow(name, selection, P=Constant(si(value, "power", name)))
    if kind == "convection":
        h = si(value, "htc", name)
        if h <= 0:
            raise ModelError(f"{name}: the film coefficient must be positive")
        return bcs.Convection(name, selection, h=Constant(h),
                              T_inf=Constant(si(ambient, "temperature", f"{name} ambient")))
    return bcs.Adiabatic(name, selection)
