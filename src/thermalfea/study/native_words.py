"""Plain words for the objects of a native model: type, short value, selection rule.

Presentation only: every function reads the stored model (SI, kelvin) and returns text in the
display units, next to the exact stored representation. Nothing here decides what is applied: the
resolver's own report (``built.selection_resolution``) does, and the solver's check of members
that were picked by hand.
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
from ..model.selections import ALL_SELECTION, StaleSelectionError, resolve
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
    "dim", "tolerance", "extent_mode", "frame",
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


def _refs(raw: Any) -> list[str]:
    return [str(r) for r in ([raw] if isinstance(raw, str) else raw or [])]


def _part_text(model: Model, ref: str, noun: str = "part ") -> tuple[str, bool]:
    """``part Left``, and whether that names exactly one part (never an identifier)."""
    found = [p for p in model.parts if p.uid == ref] or [p for p in model.parts if p.name == ref]
    if len(found) != 1:
        return "a part that is not in this model" if not found else "one of several parts", False
    name = found[0].name
    if not name:
        return "an unnamed part", False
    twins = sum(p.name == name for p in model.parts)
    return (f"{noun}{name}", True) if twins == 1 else (f"one of {twins} parts named {name}", False)


def _feature_text(model: Model, ref: str) -> tuple[str, bool]:
    ids = [op.id for op in model.geometry]
    if ref not in ids:
        return "a feature that is not in this model", False
    text = alias(ref) or ref
    alone = [alias(i) or i for i in ids].count(text) == 1
    return f"feature {text if alone else ref}", True


def _either(items: list[tuple[str, bool]]) -> tuple[str, bool]:
    """Alternatives in words; an empty list matches nothing."""
    return " or ".join(t for t, _ in items) or "nothing", all(ok for _, ok in items)


def _scope(model: Model, node: dict[str, Any], noun: str = "part ") -> tuple[list[str], bool]:
    """The parts and features a predicate is limited to; every entry limits it further."""
    out = []
    owners = node.get("owners", node.get("owner"))
    if owners is not None and "adjacent_owner" not in node:
        out.append(_either([_part_text(model, r, noun) for r in _refs(owners)]))
    wanted = node.get("op", node.get("contributor"))
    if wanted is not None:
        out.append(_either([_feature_text(model, r) for r in _refs(wanted)]))
    return [t for t, _ in out], all(ok for _, ok in out)


def _selection_ref(model: Model, ref: Any) -> tuple[str, bool]:
    names = [ref] if ref in model.selections else [
        n for n, s in model.selections.items() if s.uid and s.uid == ref]  # fmt: skip
    if len(names) == 1:
        return f"“{names[0]}”", True
    return "a selection that is not in this model", False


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


_JOINTS = {"ref": "", "union": " or ", "intersection": " and also ", "difference": " without "}


def _joint(node: Any) -> str | None:
    """The key that combines other rules, in the order the resolver looks for it."""
    return next((k for k in _JOINTS if k in node), None) if isinstance(node, dict) else None


def _parts_of(node: dict[str, Any], key: str) -> list[Any]:
    return [node["ref"]] if key == "ref" else node[key] if isinstance(node[key], list) else []


def _leaves(node: Any) -> list[Any]:
    """The predicates and selection names a rule is made of."""
    key = _joint(node)
    return [node] if key is None else [x for n in _parts_of(node, key) for x in _leaves(n)]


def _tolerances(rule: Any) -> list[Any]:
    """Distinct tolerances of the predicates that compare coordinates (``None``: default)."""
    out: list[Any] = []
    for leaf in _leaves(rule):
        if isinstance(leaf, dict) and {"x", "y", "radius"} & set(leaf):
            if leaf.get("tolerance") not in out:
                out.append(leaf.get("tolerance"))
    return out


def rule_words(
    model: Model, node: Any, dim: int, units: UnitSettings, *, scoped: bool = True,
    tolerance: bool | None = None,
) -> tuple[str, bool]:  # fmt: skip
    """A selection rule in one sentence, and whether that sentence says all of it.

    Parameters
    ----------
    model : Model
    node : str or dict
        A recipe or one of its nodes.
    dim : int
        Dimension of the selected entities.
    units : UnitSettings
    scoped : bool
        Name the parts and features a single predicate is limited to. ``False`` only where
        the caller shows them beside the sentence. Nested predicates always name them.
    tolerance : bool, optional
        State the tolerance of each predicate; by default when the predicates differ.
    """
    if tolerance is None:
        tolerance = len(_tolerances(node)) > 1
    if isinstance(node, str):
        name, ok = _selection_ref(model, node)
        return f"The members of {name}", ok
    if not isinstance(node, dict):
        return "A rule that cannot be put into words", False
    key = _joint(node)
    if key is not None:
        items = [rule_words(model, n, dim, units, tolerance=tolerance)
                 for n in _parts_of(node, key)]  # fmt: skip
        # what else is written beside the combination is not evaluated; the full rule shows it
        complete = set(node) <= {key, "dim"} and all(ok for _, ok in items)
        if len(items) < (2 if key == "difference" else 1):
            return "A combination of too few rules", False
        if key == "ref":
            return items[0][0], complete
        if key == "difference":
            rest = " and ".join(f"[{t}]" for t, _ in items[1:])
            return f"[{items[0][0]}] without {rest}", complete
        return _JOINTS[key].join(f"[{t}]" for t, _ in items), complete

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
    if scoped:
        scope, ok = _scope(model, node)
        complete = complete and ok
        if scope:
            bits.append("of " + " and of ".join(scope))
    if "adjacent_owner" in node:
        other, ok = _part_text(model, str(node["adjacent_owner"]))
        owners = node.get("owners", node.get("owner"))
        if owners is None:
            bits.append(f"next to {other}")
        else:
            first, known = _either([_part_text(model, r) for r in _refs(owners)])
            ok = ok and known
            bits.append(f"between {first} and {other}")
        complete = complete and ok
    if "adjacent" in node:
        name, ok = _selection_ref(model, node["adjacent"])
        complete = complete and ok
        bits.append(f"next to {name}")
    center = node.get("extent_mode", "full") == "center"
    local = node.get("frame", "global") != "global"
    names = ("R", "Z") if model.axisymmetric else ("X", "Y")
    # the resolver's radius: the distance from the axis, or in a planar model from the origin
    radius = names[0] if model.axisymmetric else (
        f"distance from the {'local ' if local else ''}origin")
    places = []
    for key, axis in (("x", names[0]), ("y", names[1]), ("radius", radius)):
        if key in node:
            text = _range_text(axis, node[key], center, units)
            if text is None:
                complete = False
                text = f"{axis} by a parameter"
            if text:
                places.append(text)
    if places:
        bits.append(" and ".join(places))
    if local:
        complete = False
        bits.append("in a moved or turned coordinate system")
    if tolerance and {"x", "y", "radius"} & set(node):
        given = node.get("tolerance")
        complete = complete and (given is None or _is_number(given))
        bits.append("(matching tolerance: " + (
            number(given, "length", units) if _is_number(given)
            else "by default" if given is None else "a parameter") + ")")
    if "normal" in node:
        n = node["normal"]
        side = {(1, 0): f"+{names[0]}", (-1, 0): f"−{names[0]}", (0, 1): f"+{names[1]}",
                (0, -1): f"−{names[1]}"}  # fmt: skip
        try:
            text = side.get((float(n[0]), float(n[1])))
        except (TypeError, ValueError, IndexError):
            text = None
        complete = complete and text is not None and "angle_tol" not in node
        bits.append(f"facing {text or 'a given direction'}")
    if "attribute" in node:
        pairs = node["attribute"].items() if isinstance(node["attribute"], dict) else []
        bits.append("with " + ", ".join(f"{k} = {v}" for k, v in pairs))
    for key, word in (("include", "plus"), ("exclude", "without")):
        if node.get(key):
            bits.append(f"{word} {len(node[key])} separately named member(s)")
            complete = False
    return " ".join([head, *bits]), complete


def _defined_by(model: Model, selection: Any) -> tuple[str, bool]:
    """Where a selection comes from, and whether the parts and features are all named."""
    rule = selection.recipe
    if selection.name == ALL_SELECTION:
        return "Every surface of the model", True
    if not rule:
        return "A fixed list of members, without a rule", True
    if _joint(rule) is not None:
        kinds = {isinstance(leaf, str) for leaf in _leaves(rule)}
        return ("Combination of other selections" if kinds == {True}
                else "Combination of geometric rules" if True not in kinds
                else "Combination of geometric rules and other selections"), True  # fmt: skip
    scope, ok = _scope(model, rule, "") if isinstance(rule, dict) else ([], True)
    return "Geometric rule" + (" on " + " and on ".join(scope) if scope else ""), ok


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
    """:func:`resolution` of every selection of a built model, by name.

    The resolver only runs for a model with a rule. Without its report the members picked by hand
    are checked against the build in the way the solver checks them.
    """
    out = {}
    for name, s in model.selections.items():
        report = built.selection_resolution.get(name)
        if report is None and not s.recipe:
            try:
                report = {"state": "resolved" if s.tags else "empty",
                          "tags": resolve(s, built)}
            except StaleSelectionError as exc:
                report = {"state": "missing", "tags": [], "issues": [{"message": str(exc)}]}
        out[name] = resolution(report, s.dim)
    return out


def selection_words(model: Model, name: str, units: UnitSettings) -> dict[str, Any]:
    """How a selection is defined, in words, with the exact stored representation.

    The stored member list is only what the last build wrote down. The current members are the
    resolver's (:func:`resolutions`), which the drawing carries.
    """
    selection = model.selections[name]
    rule = selection.recipe or None
    defined_by, named = _defined_by(model, selection)
    text, complete, tolerance = "", True, None
    if name == ALL_SELECTION:
        text = "Rebuilt from all surfaces at every change"
    elif rule:
        # "Defined by" names the parts and features of a single rule, the sentence does not
        text, complete = rule_words(model, rule, selection.dim, units, scoped=False)
        complete = complete and named
        used = _tolerances(rule) if _joint(rule) else [rule.get("tolerance")] if (
            isinstance(rule, dict)) else []
        if len(used) == 1 and _is_number(used[0]):
            tolerance = {"text": number(used[0], "length", units), "si": float(used[0])}
        elif len(used) == 1 and used[0] is not None:
            complete = False
    return {
        "type": _SHAPE[selection.dim], "noun": list(_NOUN[selection.dim]),
        "mode": "all" if name == ALL_SELECTION else "rule" if rule else "picked",
        "defined_by": defined_by, "rule": text, "complete": complete,
        "tolerance": tolerance, "expects": _expectation_words(selection.expectations or {}),
    }  # fmt: skip


__all__ = ["alias", "branch_value", "contact_value", "count_text", "geometry_value",
           "load_meaning", "load_value", "material_value", "number", "pretty", "resolution",
           "resolutions", "rule_words", "selection_words", "stream_value",
           "type_of"]  # fmt: skip
