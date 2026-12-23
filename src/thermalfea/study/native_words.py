"""Plain words for the objects of a native model: type, short value, selection rule.

Presentation only: every function reads the stored model (SI, kelvin) and returns text in the
display units, next to the exact stored representation. Nothing here resolves a selection or
decides what is applied; the resolver's own report (``built.selection_resolution``) does.
"""

from __future__ import annotations

import math
import re
from numbers import Real
from typing import TYPE_CHECKING, Any

from ..core import registry
from ..core.functions import Constant, Expression, Table
from ..core.units import UnitSettings, unit_label
from ..materials.material import Material
from ..model import geometry_ops as ops
from ..model.bcs import NetBranch
from ..model.model import Model
from ..model.selections import ALL_SELECTION
from . import native_tools as tools

if TYPE_CHECKING:
    from ..geometry.builder import BuiltGeometry

_SHAPE = {0: "Point", 1: "Boundary (curve)", 2: "Part (surface)"}
_NOUN = {0: ("point", "points"), 1: ("boundary", "boundaries"), 2: ("surface", "surfaces")}
_STATUS = {
    "exterior": "Exterior boundary", "shared": "Boundary shared by two surfaces",
    "partition": "Boundary inside one part", "cross_part": "Boundary between two parts",
    "unconnected": "Boundary that belongs to no surface",
}  # fmt: skip
_RAISED = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")
_SIGNED = {"heat_flux", "heat_flow", "heat_power", "heat_generation"}
_AUTOMATIC = re.compile(r"^(rect|circle|circ|poly|polygon|hole|cut|rectangle)_?(\d+)$")
_ALIAS = {"rect": "Rectangle", "rectangle": "Rectangle", "circle": "Circle", "circ": "Circle",
          "poly": "Polygon", "polygon": "Polygon", "hole": "Hole", "cut": "Cut"}  # fmt: skip
#: Recipe entries this module can put into words.
_KNOWN = {
    "ref", "union", "intersection", "difference", "dim", "tolerance", "extent_mode", "frame",
    "x", "y", "radius", "owner", "owners", "adjacent_owner", "op", "contributor", "status",
    "adjacent", "type", "geometry_type", "attribute", "normal", "angle_tol", "include",
    "exclude",
}  # fmt: skip


def pretty(text: str) -> str:
    """A unit label with typographic signs: ``W/(m^2 K)`` becomes ``W/(m²·K)``."""
    text = str(text).replace("^2", "²").replace("^3", "³")
    return re.sub(r"\(([^()]*)\)", lambda m: "(" + m[1].replace(" ", "·") + ")", text)


def number(value: float, quantity: str | None, units: UnitSettings, digits: int = 6) -> str:
    """An SI value in display units with its unit."""
    text = f"{tools.shown(value, quantity, units):.{digits}g}"
    if "e" in text:
        mantissa, power = text.split("e")
        text = f"{mantissa}×10{str(int(power)).translate(_RAISED)}"
    text = text.replace("-", "−")
    label = pretty(unit_label(quantity, units)) if quantity else ""
    return f"{text} {label}" if label else text


def _function(fn: Any, quantity: str | None, units: UnitSettings, sign: bool = False) -> str:
    if isinstance(fn, Table):
        return "Time table" if fn.variable == "t" else "Temperature table"
    if isinstance(fn, Expression):
        return "Expression"
    value = fn.value if isinstance(fn, Constant) else fn
    text = number(value, quantity, units)
    return f"+{text}" if sign and value > 0 else text


# ------------------------------------------------------------------------ type and value


def alias(name: str) -> str | None:
    """A readable form of an automatic identifier (``rect_1``), else ``None``."""
    if name == ALL_SELECTION:
        return "All surfaces"
    hit = _AUTOMATIC.match(name)
    return f"{_ALIAS[hit[1]]} {hit[2]}" if hit else None


def type_of(kind: str, obj: Any, key: str = "") -> str:
    """The engineering type of an object, from the object itself and never from its name.

    ``kind`` is the address kind; ``key`` is the remainder of a mesh-rule address.
    """
    if kind == "load":
        return registry.tag_of(registry.BC_FAMILY, type(obj))
    if kind == "geometry":
        words = {
            ops.Point: "point", ops.Line: "line", ops.Arc: "arc", ops.Spline: "spline",
            ops.Rectangle: "rectangle", ops.Circle: "circle", ops.Polygon: "polygon",
            ops.SurfaceFromCurves: "surface_from_curves", ops.Boolean: "boolean",
            ops.Transform: "transform", ops.ImportFile: "import_file", ops.Delete: "delete",
        }  # fmt: skip
        return words.get(type(obj), "geometry")
    if kind == "selection":
        return f"selection_{obj.dim}"
    if kind == "meshrule":
        return "refinement" if key.startswith("refinement:") else "meshrule"
    return kind


def geometry_value(op: ops.GeometryOp, units: UnitSettings) -> str:
    """Dimensions of a feature in one short text."""

    def length(v: float) -> str:
        return f"{tools.shown(v, 'length', units):.5g}"

    lu = unit_label("length", units)
    if isinstance(op, ops.Rectangle):
        return f"{length(op.width)} × {length(op.height)} {lu}"
    if isinstance(op, ops.Circle):
        return f"radius {length(op.radius)} {lu}"
    if isinstance(op, ops.Polygon):
        return f"{len(op.vertices)} corners"
    if isinstance(op, ops.Point):
        return f"({length(op.x)}, {length(op.y)}) {lu}"
    if isinstance(op, ops.Spline):
        return f"{len(op.points)} points"
    if isinstance(op, ops.SurfaceFromCurves):
        return f"{len(op.curves)} curves"
    if isinstance(op, ops.Boolean):
        return {"cut": "Cut", "union": "Union", "intersect": "Intersection"}.get(op.kind, op.kind)
    if isinstance(op, ops.Transform):
        return {"translate": "Move", "rotate": "Rotate", "mirror": "Mirror",
                "scale": "Scale"}.get(op.kind, op.kind)  # fmt: skip
    if isinstance(op, ops.ImportFile):
        return "Imported file"
    if isinstance(op, ops.Delete):
        return f"{len(op.targets)} removed"
    return ""


def material_value(material: Material, units: UnitSettings) -> str:
    """Conductivity of a material (two values for a directional one)."""
    k = _function(material.k, "conductivity", units)
    if not isinstance(material.k, Constant):
        return f"k: {k.lower()}"
    if material.orthotropic:
        k2 = material.k2
        if isinstance(k2, Constant):
            first = f"{tools.shown(material.k.value, 'conductivity', units):.6g}"
            return f"{first} / {_function(k2, 'conductivity', units)}"
        return "Directional"
    return k


def load_value(bc: Any, units: UnitSettings) -> str:
    """The prescribed quantity of a condition, with its sign and unit."""
    tag = registry.tag_of(registry.BC_FAMILY, type(bc))
    if tag == "adiabatic":
        return "Insulated"
    if tag == "symmetry":
        return "Symmetry"
    if tag == "fixed_temperature":
        return _function(bc.T, "temperature", units)
    if tag == "convection":
        text = _function(bc.h, "htc", units)
        return f"h = {text}" if isinstance(bc.h, Constant) else f"h: {text.lower()}"
    if tag == "correlation_convection":
        return "h from correlation"
    if tag == "radiation_ambient":
        text = _function(bc.emissivity, None, units)
        return f"ε = {text}" if isinstance(bc.emissivity, Constant) else f"ε: {text.lower()}"
    name, quantity = {
        "heat_flux": ("q", "heat_flux"), "heat_flow": ("P", "power"),
        "heat_generation": ("Q", "heat_gen"), "heat_power": ("P", "power"),
    }.get(tag, ("", None))  # fmt: skip
    if not name:
        return ""
    text = _function(getattr(bc, name), quantity, units, sign=tag in _SIGNED)
    return f"{text} total" if tag in ("heat_flow", "heat_power") else text


def load_meaning(bc: Any) -> str:
    """One sentence on what a condition does; a sign is explained only for a constant."""
    tag = registry.tag_of(registry.BC_FAMILY, type(bc))
    fixed = {
        "adiabatic": "Insulated: the heat flux normal to this boundary is zero.",
        "symmetry": "Symmetry plane: the heat flux normal to this boundary is zero.",
        "fixed_temperature": "The boundary is held at this temperature. The heat it takes or "
                             "gives is a result.",
        "convection": "Heat flux = h × (surface temperature − fluid temperature), out of the "
                      "body.",
        "correlation_convection": "The film coefficient follows from the correlation at the "
                                  "solved wall temperature.",
        "radiation_ambient": "Radiation exchange with surroundings at one temperature.",
    }  # fmt: skip
    if tag in fixed:
        return fixed[tag]
    name = {"heat_flux": "q", "heat_flow": "P", "heat_generation": "Q", "heat_power": "P"}[tag]
    what = {
        "heat_flux": "Heat flux per unit area of the boundary",
        "heat_flow": "Total heat rate over the whole boundary, spread evenly",
        "heat_generation": "Heat generated per unit volume of the part",
        "heat_power": "Total heat generated in the part, spread evenly",
    }[tag]
    value = getattr(bc, name)
    if isinstance(value, Constant) and value.value:
        way = "into the body" if value.value > 0 else "out of the body"
        return f"{what}; the sign means {way}."
    return f"{what}; positive means into the body."


def contact_value(contact: Any, units: UnitSettings) -> str:
    """Conductance of a contact."""
    text = _function(contact.conductance, "htc", units)
    return f"h = {text}" if isinstance(contact.conductance, Constant) else f"h: {text.lower()}"


def stream_value(stream: Any, units: UnitSettings) -> str:
    """Mass flow of a stream."""
    if stream.mass_flow is None:
        return "Flow from network"
    return _function(stream.mass_flow, "mass_flow", units)


def branch_value(branch: NetBranch) -> str:
    """Ends of a network branch."""
    return f"{branch.node_from} → {branch.node_to}"


# ------------------------------------------------------------------------ selection rules


def _part_text(model: Model, ref: Any) -> str:
    for part in model.parts:
        if part.uid == ref or part.name == ref:
            return part.name
    return f"a part that is not in this model ({ref})"


def _feature_text(refs: Any) -> str:
    names = [refs] if isinstance(refs, str) else list(refs)
    return ", ".join(alias(str(n)) or str(n) for n in names)


def _selection_ref(model: Model, ref: Any) -> str:
    for name, selection in model.selections.items():
        if ref in (name, selection.uid):
            return f"“{name}”"
    return f"a selection that is not in this model ({ref})"


def _is_number(value: Any) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)


def _range_text(axis: str, raw: Any, center: bool, units: UnitSettings) -> str | None:
    """Words for one coordinate interval, or ``None`` when it is not made of numbers."""
    pair = [raw, raw] if _is_number(raw) else raw
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        return None
    if any(v is not None and not _is_number(v) for v in pair):
        return None
    lo, hi = pair
    subject = f"with its center {axis}" if center else axis
    if lo is None and hi is None:
        return ""
    if lo is None:
        return f"{subject} ≤ {number(hi, 'length', units)}"
    if hi is None:
        return f"{subject} ≥ {number(lo, 'length', units)}"
    if lo == hi:
        return (f"with its center at {axis} = {number(lo, 'length', units)}" if center
                else f"at {axis} = {number(lo, 'length', units)}")  # fmt: skip
    low = f"{tools.shown(lo, 'length', units):.6g}".replace("-", "−")
    return f"{subject} from {low} to {number(hi, 'length', units)}"


def rule_words(
    model: Model, node: Any, dim: int, units: UnitSettings
) -> tuple[str, bool]:
    """A selection rule in one sentence, and whether that sentence says all of it.

    Parameters
    ----------
    model : Model
    node : str or dict
        A recipe or one of its nodes.
    dim : int
        Dimension of the selected entities.
    units : UnitSettings
    """
    if isinstance(node, str):
        return f"The members of {_selection_ref(model, node)}", True
    if not isinstance(node, dict):
        return "A rule that cannot be put into words", False
    if "ref" in node:
        return rule_words(model, node["ref"], dim, units)
    for key, joint in (("union", " or "), ("intersection", " and also ")):
        if isinstance(node.get(key), list):
            items = [rule_words(model, n, dim, units) for n in node[key]]
            return joint.join(f"[{t}]" for t, _ in items), all(ok for _, ok in items)
    if isinstance(node.get("difference"), list):
        items = [rule_words(model, n, dim, units) for n in node["difference"]]
        rest = " and ".join(f"[{t}]" for t, _ in items[1:])
        return f"[{items[0][0]}] without {rest}", all(ok for _, ok in items)

    complete = not set(node) - _KNOWN
    head = {0: "Points", 1: "Boundary", 2: "Surface"}[dim]
    if "status" in node:
        head = _STATUS.get(str(node["status"]), "")
        complete = complete and bool(head)
        head = head or f"Boundary with status {node['status']}"
    kind = node.get("geometry_type", node.get("type"))
    if kind is not None:
        head += f" of shape {kind}"
    bits: list[str] = []
    owners = node.get("owners", node.get("owner"))
    if owners is not None and "adjacent_owner" in node:
        first = owners if isinstance(owners, str) else owners[0]
        bits.append(f"between part {_part_text(model, first)} and part "
                    f"{_part_text(model, node['adjacent_owner'])}")
    elif "adjacent_owner" in node:
        bits.append(f"next to part {_part_text(model, node['adjacent_owner'])}")
    if "adjacent" in node:
        bits.append(f"next to {_selection_ref(model, node['adjacent'])}")
    center = node.get("extent_mode", "full") == "center"
    names = ("R", "Z") if model.axisymmetric else ("X", "Y")
    places = []
    for key, axis in (("x", names[0]), ("y", names[1]), ("radius", "distance from the origin")):
        if key in node:
            text = _range_text(axis, node[key], center, units)
            if text is None:
                complete = False
                text = f"{axis} by a parameter"
            if text:
                places.append(text)
    if places:
        bits.append(" and ".join(places))
    if node.get("frame", "global") != "global":
        complete = False
        bits.append("in a moved or turned coordinate system")
    if "normal" in node:
        n = node["normal"]
        side = {(1, 0): f"+{names[0]}", (-1, 0): f"−{names[0]}", (0, 1): f"+{names[1]}",
                (0, -1): f"−{names[1]}"}  # fmt: skip
        try:
            text = side.get((float(n[0]), float(n[1])))
        except (TypeError, ValueError, IndexError):
            text = None
        complete = complete and text is not None
        bits.append(f"facing {text or 'a given direction'}")
    if "attribute" in node:
        pairs = node["attribute"].items() if isinstance(node["attribute"], dict) else []
        bits.append("with " + ", ".join(f"{k} = {v}" for k, v in pairs))
    for key, word in (("include", "plus"), ("exclude", "without")):
        if node.get(key):
            bits.append(f"{word} {len(node[key])} separately named member(s)")
            complete = False
    return " ".join([head, *bits]), complete


def _defined_by(model: Model, selection: Any) -> str:
    rule = selection.recipe
    if selection.name == ALL_SELECTION:
        return "Every surface of the model"
    if not rule:
        return "Members picked in the drawing"
    if isinstance(rule, dict):
        if {"union", "intersection", "difference", "ref"} & set(rule):
            return "Combination of other selections"
        owners = rule.get("owners", rule.get("owner"))
        if owners is not None and "adjacent_owner" not in rule:
            refs = [owners] if isinstance(owners, str) else owners
            return "Geometric rule on " + ", ".join(_part_text(model, r) for r in refs)
        wanted = rule.get("op", rule.get("contributor"))
        if wanted:
            return f"Geometric rule on feature {_feature_text(wanted)}"
    return "Geometric rule"


def _expectation_words(expected: dict[str, Any]) -> list[str]:
    out = []
    if expected.get("nonempty"):
        out.append("At least one member")
    if "count" in expected:
        out.append(f"Member count {expected['count']}")
    if expected.get("connected"):
        out.append("Members form one connected set")
    if "owners" in expected:
        out.append("Members belong to named parts")
    for key in ("span", "area", "volume"):
        if key in expected:
            out.append(f"Required {key}")
    return out


def count_text(n: int, dim: int) -> str:
    """``1 boundary``, ``3 surfaces``."""
    return f"{n} {_NOUN[dim][n != 1]}"


def resolution(report: dict[str, Any] | None, dim: int) -> dict[str, Any]:
    """The resolver's report on one selection as a state, a count and a sentence.

    States: ``resolved``, ``none`` (evaluated, nothing matches), ``ambiguous``, ``missing``
    (picked members no longer found), ``error`` (the rule cannot be evaluated) and
    ``unevaluated``.
    """
    if report is None:
        return {"state": "unevaluated", "count": None,
                "text": "Not evaluated yet: the geometry has not been built"}  # fmt: skip
    issues = report.get("issues") or []
    message = str(issues[0]["message"]) if issues else ""
    code = issues[0].get("code") if issues else ""
    state = report["state"]
    n = len(report["tags"])
    if state == "resolved":
        return {"state": "resolved", "count": n, "text": count_text(n, dim), "detail": ""}
    if state == "ambiguous" or report.get("change") == "ambiguous":
        return {"state": "ambiguous", "count": 0, "detail": message,
                "text": "Ambiguous: more than one candidate fits"}  # fmt: skip
    if state == "missing":
        return {"state": "missing", "count": 0, "detail": message,
                "text": "The picked members no longer exist"}  # fmt: skip
    if state == "empty" or code == "empty-selection":
        return {"state": "none", "count": 0, "detail": message,
                "text": f"No {_NOUN[dim][0]} matches"}  # fmt: skip
    return {"state": "error", "count": 0, "detail": message,
            "text": "The rule cannot be evaluated"}  # fmt: skip


def resolutions(model: Model, built: BuiltGeometry) -> dict[str, dict[str, Any]]:
    """:func:`resolution` of every selection of a built model, by name."""
    return {name: resolution(built.selection_resolution.get(name), s.dim)
            for name, s in model.selections.items()}  # fmt: skip


def selection_words(model: Model, name: str, units: UnitSettings) -> dict[str, Any]:
    """How a selection is defined, in words, with the exact stored representation.

    The stored member list is only what the last build wrote down. The current members are the
    resolver's (:func:`resolutions`), which the drawing carries.
    """
    selection = model.selections[name]
    rule = selection.recipe or None
    text, complete, tolerance = "", True, None
    if name == ALL_SELECTION:
        text = "Rebuilt from all surfaces at every change"
    elif rule:
        text, complete = rule_words(model, rule, selection.dim, units)
        stored = rule.get("tolerance") if isinstance(rule, dict) else None
        if _is_number(stored):
            tolerance = {"text": number(stored, "length", units), "si": float(stored)}
    return {
        "type": _SHAPE[selection.dim], "noun": list(_NOUN[selection.dim]),
        "mode": "all" if name == ALL_SELECTION else "rule" if rule else "picked",
        "defined_by": _defined_by(model, selection), "rule": text, "complete": complete,
        "tolerance": tolerance, "expects": _expectation_words(selection.expectations or {}),
    }  # fmt: skip


__all__ = ["alias", "branch_value", "contact_value", "count_text", "geometry_value",
           "load_meaning", "load_value", "material_value", "number", "pretty", "resolution",
           "resolutions", "rule_words", "selection_words", "stream_value",
           "type_of"]  # fmt: skip
