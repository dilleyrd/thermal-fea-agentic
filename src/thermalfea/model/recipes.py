"""Typed attributes, declarative selection recipes, expectations and unified mapping (F06–F10).

One resolver evaluates geometric facts, part ownership, typed attributes and selection
recipes in dependency order, verifies expectations (counts, owners, connectivity, spans,
physical measures), maps to mesh entities and checks ordered stream paths.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from numbers import Real
from typing import TYPE_CHECKING, Any

import numpy as np

from ..core.errors import ModelError
from ..core.mesh import Mesh
from ..core.units import QUANTITIES, UnitSettings, to_si, units_of
from ..flow.stream import path_coordinate
from ..physics.kernel import facet_geometry, gfactor
from ..physics.kernel import geometry as elem_geometry
from .cases import (
    _EXPECTATION_QUANTITIES,
    _RECIPE_QUANTITIES,
    _evaluate,
    _recipe_values,
)
from .identity import ensure_ids
from .model import Model
from .selections import (
    ALL_SELECTION,
    Fingerprint,
    Selection,
    StaleSelectionError,
    fingerprint_matches,
    selection_users,
)
from .selections import (
    resolve as resolve_explicit,
)

if TYPE_CHECKING:
    from ..geometry.builder import BuiltGeometry
    from ..geometry.topology import EntityFacts, Topology

POINT_DIM, CURVE_DIM, SURFACE_DIM = 0, 1, 2
_VALID_ATTR_KINDS = ("text", "bool", "enum", "number")
_VALID_ATTR_SOURCES = ("analyst", "measured", "case_input", "template", "legacy", "unknown")
_VALID_REVIEWS = ("unreviewed", "reviewed", "approved", "unknown")
_DEFAULT_ANGLE_TOL = 1e-3


@dataclass(frozen=True)
class ResolvedAttribute:
    """One validated attribute record attached to a part, selection or entity target."""

    uid: str
    name: str
    kind: str
    value: Any
    si_value: Any
    unit: str | None
    quantity: str | None
    source: str
    scope: str
    review_status: str
    target_kind: str
    target_ref: str


@dataclass
class CaseResolution:
    """Unified resolution output for one model against one geometry build (and optional mesh)."""

    build_id: str
    serial: int
    selections: dict[str, dict[str, Any]] = field(default_factory=dict)
    attributes: dict[tuple[int, int, str], ResolvedAttribute] = field(default_factory=dict)
    attribute_conflicts: list[dict[str, Any]] = field(default_factory=list)
    streams: dict[str, dict[str, Any]] = field(default_factory=dict)
    issues: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(issue.get("severity") == "error" for issue in self.issues)


# ------------------------------------------------------------------ attribute parsing (F06)


def _infer_attr_kind(raw: dict[str, Any]) -> str:
    kind = raw.get("kind")
    if kind is not None:
        if kind not in _VALID_ATTR_KINDS:
            raise ModelError(f"attribute {raw.get('name')!r}: invalid kind {kind!r}")
        return str(kind)
    val = raw.get("value")
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, Real):
        return "number"
    if raw.get("allowed") is not None:
        return "enum"
    return "text"


def _parse_attribute(raw: dict[str, Any]) -> ResolvedAttribute:
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ModelError("attribute requires a non-empty string 'name'")
    name = name.strip()
    kind = _infer_attr_kind(raw)
    val = raw.get("value")
    unit: str | None = raw.get("unit")
    quantity: str | None = raw.get("quantity")
    si_value: Any = val

    if kind == "bool":
        if not isinstance(val, bool):
            raise ModelError(f"attribute {name!r}: expected bool value, got {val!r}")
    elif kind == "text":
        if not isinstance(val, str):
            raise ModelError(f"attribute {name!r}: expected text value, got {val!r}")
    elif kind == "enum":
        allowed = raw.get("allowed")
        if not isinstance(allowed, list) or not all(isinstance(a, str) for a in allowed):
            raise ModelError(f"attribute {name!r}: enum requires a list of string 'allowed' values")
        if val not in allowed:
            raise ModelError(f"attribute {name!r}: value {val!r} not in allowed {allowed!r}")
    elif kind == "number":
        if isinstance(val, bool) or not isinstance(val, Real) or not math.isfinite(float(val)):
            raise ModelError(f"attribute {name!r}: expected finite numeric value, got {val!r}")
        num = float(val)
        if unit in (None, "", "1") and quantity in (None, "dimensionless"):
            unit, quantity, si_value = "1", None, num
        else:
            if quantity is None:
                inferred = next(
                    (
                        q
                        for q in QUANTITIES
                        if q != "temperature_difference" and unit in units_of(q)
                    ),
                    None,
                )
                quantity = inferred
            if quantity not in QUANTITIES or unit not in units_of(quantity):
                raise ModelError(
                    f"attribute {name!r}: invalid unit {unit!r} for quantity {quantity!r}"
                )
            field_name = "temperature" if quantity == "temperature_difference" else quantity
            si_value = float(to_si(num, quantity, UnitSettings(**{field_name: unit})))

    source = str(raw.get("source", "analyst"))
    if source not in _VALID_ATTR_SOURCES:
        raise ModelError(f"attribute {name!r}: invalid source {source!r}")
    review_status = str(raw.get("review_status", "unreviewed"))
    if review_status not in _VALID_REVIEWS:
        raise ModelError(f"attribute {name!r}: invalid review_status {review_status!r}")

    target = raw.get("target")
    if isinstance(target, dict):
        if "part" in target:
            target_kind, target_ref = "part", str(target["part"])
        elif "selection" in target:
            target_kind, target_ref = "selection", str(target["selection"])
        else:
            raise ModelError(f"attribute {name!r}: target must specify 'part' or 'selection'")
    elif "owner" in raw and raw["owner"]:
        target_kind, target_ref = "part", str(raw["owner"])
    elif "selection" in raw and raw["selection"]:
        target_kind, target_ref = "selection", str(raw["selection"])
    else:
        raise ModelError(f"attribute {name!r}: missing target ('part'/'owner' or 'selection')")

    scope = str(raw.get("scope", "part" if target_kind == "part" else "boundary"))
    return ResolvedAttribute(
        uid=str(raw.get("uid", "")),
        name=name,
        kind=kind,
        value=val,
        si_value=si_value,
        unit=unit,
        quantity=quantity,
        source=source,
        scope=scope,
        review_status=review_status,
        target_kind=target_kind,
        target_ref=target_ref,
    )


def set_attribute(
    model: Model,
    name: str,
    value: Any,
    *,
    owner: str | None = None,
    selection: str | None = None,
    kind: str | None = None,
    unit: str | None = None,
    quantity: str | None = None,
    allowed: list[str] | None = None,
    source: str = "analyst",
    scope: str | None = None,
    review_status: str = "unreviewed",
) -> dict[str, Any]:
    """Create or update a typed attribute on a part or selection target (F06)."""
    ensure_ids(model)
    if (owner is None) == (selection is None):
        raise ModelError("specify exactly one of 'owner' (part uid) or 'selection'")
    record: dict[str, Any] = {
        "name": name,
        "value": value,
        "source": source,
        "review_status": review_status,
    }
    if kind is not None:
        record["kind"] = kind
    if unit is not None:
        record["unit"] = unit
    if quantity is not None:
        record["quantity"] = quantity
    if allowed is not None:
        record["allowed"] = list(allowed)
    if owner is not None:
        record["owner"] = owner
        record["scope"] = scope or "part"
    else:
        record["selection"] = selection
        sel = model.selections.get(selection or "")
        default_scope = "domain" if sel and sel.dim == SURFACE_DIM else "boundary"
        record["scope"] = scope or default_scope
    _parse_attribute(record)  # validate before mutating
    # Replace matching attribute on the exact same target & name, preserving uid.
    for i, existing in enumerate(model.attributes):
        same_target = (
            existing.get("owner") == record.get("owner")
            and existing.get("selection") == record.get("selection")
        )
        if existing.get("name") == name and same_target:
            if existing.get("uid"):
                record["uid"] = existing["uid"]
            model.attributes[i] = record
            ensure_ids(model)
            return record
    model.attributes.append(record)
    ensure_ids(model)
    return record


# ------------------------------------------------------------------ dependency graph (F07)


def _recipe_dependencies(recipe: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Return (referenced_selection_names, referenced_attribute_names) inside a recipe."""
    sel_deps: set[str] = set()
    attr_deps: set[str] = set()
    if not isinstance(recipe, dict):
        return sel_deps, attr_deps
    for key, val in recipe.items():
        if key in ("ref", "selection", "adjacent") and isinstance(val, str):
            sel_deps.add(val)
        elif key == "attribute" and isinstance(val, dict):
            attr_deps.update(str(k) for k in val)
        elif key in ("union", "intersection", "difference", "include", "exclude"):
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        sel_deps.add(item)
                    elif isinstance(item, dict):
                        s, a = _recipe_dependencies(item)
                        sel_deps |= s
                        attr_deps |= a
        elif isinstance(val, dict):
            s, a = _recipe_dependencies(val)
            sel_deps |= s
            attr_deps |= a
    return sel_deps, attr_deps


def _resolve_selection_key(model: Model, ref: str) -> str | None:
    if ref in model.selections:
        return ref
    matches = [name for name, sel in model.selections.items() if sel.uid and sel.uid == ref]
    return matches[0] if len(matches) == 1 else None


def _resolve_part_uid(model: Model, ref: str) -> str | None:
    by_uid = [p.uid for p in model.parts if p.uid == ref]
    if by_uid:
        return by_uid[0]
    by_name = [p.uid for p in model.parts if p.name == ref]
    if len(by_name) == 1:
        return by_name[0]
    return None


def _topological_plan(
    model: Model, parsed_attrs: list[ResolvedAttribute]
) -> list[tuple[str, str]]:
    """Build dependency order over selections and attributes; detect full cycle paths."""
    graph: dict[tuple[str, str], set[tuple[str, str]]] = {}

    attr_by_name: dict[str, list[str]] = defaultdict(list)
    for attr in parsed_attrs:
        node = ("attr", attr.uid or f"{attr.name}:{attr.target_ref}")
        attr_by_name[attr.name].append(node[1])
        deps: set[tuple[str, str]] = set()
        if attr.target_kind == "selection":
            target_name = _resolve_selection_key(model, attr.target_ref)
            if target_name is not None:
                deps.add(("sel", target_name))
        elif attr.target_kind == "part":
            part_uid = _resolve_part_uid(model, attr.target_ref)
            part = next((p for p in model.parts if p.uid == part_uid), None)
            if part is not None:
                for sel_ref in part.selections:
                    skey = _resolve_selection_key(model, sel_ref)
                    if skey is not None:
                        deps.add(("sel", skey))
        graph[node] = deps

    for name, sel in model.selections.items():
        node = ("sel", name)
        deps = set()
        if sel.recipe:
            sel_deps, attr_deps = _recipe_dependencies(sel.recipe)
            for ref in sel_deps:
                skey = _resolve_selection_key(model, ref)
                if skey is not None:
                    deps.add(("sel", skey))
            for aname in attr_deps:
                for a_id in attr_by_name.get(aname, ()):
                    deps.add(("attr", a_id))
            # Owner predicates depend on the part's domain selections.
            for owner_ref in _recipe_owner_refs(sel.recipe):
                puid = _resolve_part_uid(model, owner_ref)
                part = next((p for p in model.parts if p.uid == puid), None)
                if part is not None:
                    for sref in part.selections:
                        skey = _resolve_selection_key(model, sref)
                        if skey is not None and skey != name:
                            deps.add(("sel", skey))
        graph[node] = deps

    try:
        return list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        cycle_nodes = exc.args[1]
        path = " -> ".join(f"{kind}:{key}" for kind, key in cycle_nodes)
        raise ModelError(f"cyclic selection/attribute dependency: {path}") from exc


def _recipe_owner_refs(recipe: dict[str, Any]) -> set[str]:
    refs: set[str] = set()
    if not isinstance(recipe, dict):
        return refs
    for key, val in recipe.items():
        if key in ("owner", "owners", "adjacent_owner") and isinstance(val, str):
            refs.add(val)
        elif key == "owners" and isinstance(val, list):
            refs.update(v for v in val if isinstance(v, str))
        elif isinstance(val, dict):
            refs |= _recipe_owner_refs(val)
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, dict):
                    refs |= _recipe_owner_refs(item)
    return refs


# ------------------------------------------------------------------ predicate evaluator (F07)


def _entity_map(topo: Topology, dim: int) -> dict[int, EntityFacts]:
    return {e.tag: e for e in topo.entities(dim)}


def _frame_coords(
    entity: EntityFacts, frame: Any
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], bool]:
    """Return ((x_min, x_max), (y_min, y_max), (cx, cy), bounds_exact) in ``frame``."""
    ox, oy, angle = 0.0, 0.0, 0.0
    if isinstance(frame, dict):
        origin = frame.get("origin", (0.0, 0.0))
        ox, oy = float(origin[0]), float(origin[1])
        angle = float(frame.get("angle", 0.0))
    cx, cy = entity.center[0] - ox, entity.center[1] - oy
    if angle == 0.0:
        b = entity.bounds
        return (
            (b[0] - ox, b[3] - ox),
            (b[1] - oy, b[4] - oy),
            (cx, cy),
            entity.bounds_exact,
        )
    c, s = math.cos(-angle), math.sin(-angle)
    rcx, rcy = c * cx - s * cy, s * cx + c * cy
    b = entity.bounds
    corners = [
        (b[0] - ox, b[1] - oy),
        (b[3] - ox, b[1] - oy),
        (b[3] - ox, b[4] - oy),
        (b[0] - ox, b[4] - oy),
    ]
    xs = [c * x - s * y for x, y in corners]
    ys = [s * x + c * y for x, y in corners]
    return (min(xs), max(xs)), (min(ys), max(ys)), (rcx, rcy), False


def _in_interval(
    lo_hi: list[float | None],
    val_min: float,
    val_max: float,
    center: float,
    tol: float,
    mode: str,
) -> bool:
    lo, hi = lo_hi[0], lo_hi[1]
    if mode == "center":
        if lo is not None and center < float(lo) - tol:
            return False
        if hi is not None and center > float(hi) + tol:
            return False
        return True
    # Default "full" extent check: complete entity extent must lie within [lo - tol, hi + tol].
    if lo is not None and val_min < float(lo) - tol:
        return False
    if hi is not None and val_max > float(hi) + tol:
        return False
    return True


def _curve_radii(entity: EntityFacts, built: BuiltGeometry, ox: float, oy: float
                 ) -> tuple[float, float]:
    """Least and greatest distance [m] of a planar curve from ``(ox, oy)``.

    Exact for lines, circles and arcs (OpenCASCADE circles arrive as kind "Ellipse"; the sampled
    points tell). For any other curve these are the bounds of its box: they
    may be wider than the curve, never narrower, so a full-extent rule cannot match too much.
    """
    line = built.curve_polylines.get(entity.tag)
    pts = None if line is None else np.asarray(line, dtype=float)[:, :2] - (ox, oy)
    if pts is not None and len(pts) >= 2:
        ends = [math.hypot(*pts[0]), math.hypot(*pts[-1])]
        kind = entity.kind.lower()
        if kind == "line":
            d = pts[-1] - pts[0]
            t = float(np.clip(-(pts[0] @ d) / (d @ d), 0.0, 1.0)) if d @ d else 0.0
            return math.hypot(*(pts[0] + t * d)), max(ends)
        circle = _circle_through(pts) if kind in ("circle", "ellipse") else None
        if circle is not None:
            center, r = circle
            away = math.hypot(*center)
            if away <= 1e-12 * r:  # one distance all around
                return min(ends), max(ends)
            turn = np.unwrap(np.arctan2(pts[:, 1] - center[1], pts[:, 0] - center[0]))
            lo, hi = sorted((float(turn[0]), float(turn[-1])))
            out = math.atan2(center[1], center[0])

            def on_arc(angle: float) -> bool:
                k = math.ceil((lo - 1e-12 - angle) / (2.0 * math.pi))
                return angle + 2.0 * math.pi * k <= hi + 1e-12

            return (abs(away - r) if on_arc(out + math.pi) else min(ends),
                    away + r if on_arc(out) else max(ends))
    return _box_radii(entity, ox, oy)


def _circle_through(pts: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Center and radius of the circle all sampled points lie on, else ``None``."""
    p, q, r = pts[0], pts[len(pts) // 3], pts[2 * len(pts) // 3]
    system = 2.0 * np.array([q - p, r - p])
    if abs(np.linalg.det(system)) <= 1e-14 * float(np.abs(system).max()) ** 2:
        return None
    center = p + np.linalg.solve(system, [(q - p) @ (q - p), (r - p) @ (r - p)])
    radii = np.hypot(*(pts - center).T)
    radius = float(radii.mean())
    return (center, radius) if float(np.ptp(radii)) <= 1e-9 * radius else None


def _box_radii(entity: EntityFacts, ox: float, oy: float) -> tuple[float, float]:
    """Bounds of the distance of anything inside the entity's box from ``(ox, oy)`` [m]."""
    b = entity.bounds
    x0, x1, y0, y1 = b[0] - ox, b[3] - ox, b[1] - oy, b[4] - oy
    return (math.hypot(max(x0, 0.0, -x1), max(y0, 0.0, -y1)),
            math.hypot(max(abs(x0), abs(x1)), max(abs(y0), abs(y1))))


def _radii(entity: EntityFacts, dim: int, built: BuiltGeometry, frame: Any
           ) -> tuple[float, float]:
    """Distances [m] of a planar entity from the frame origin (its turn does not matter)."""
    ox, oy = 0.0, 0.0
    if isinstance(frame, dict):
        ox, oy = (float(v) for v in frame.get("origin", (0.0, 0.0))[:2])
    if dim == CURVE_DIM:
        return _curve_radii(entity, built, ox, oy)
    near, far = _box_radii(entity, ox, oy)
    if dim == SURFACE_DIM:  # the farthest point of a surface is on its boundary
        curves = _entity_map(built.topology, CURVE_DIM)
        outer = [_curve_radii(curves[t], built, ox, oy)[1] for t in entity.children
                 if t in curves]
        far = min(far, max(outer)) if outer else far
    return near, far


def _resolve_interval_pair(raw: Any, where: str) -> list[float | None]:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        v = float(raw)
        return [v, v]
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        lo = None if raw[0] is None else float(raw[0])
        hi = None if raw[1] is None else float(raw[1])
        if lo is not None and hi is not None and lo > hi:
            raise ModelError(f"{where}: lower bound {lo:g} exceeds upper bound {hi:g}")
        return [lo, hi]
    raise ModelError(f"{where}: expected a number or [min, max] pair")


def _domain_part_map(
    model: Model, built: BuiltGeometry, resolved_sels: dict[str, set[int]]
) -> dict[int, set[str]]:
    """Map surface tag -> set of owning part uids using already-resolved selections."""
    owners: dict[int, set[str]] = defaultdict(set)
    for part in model.parts:
        for sref in part.selections:
            skey = _resolve_selection_key(model, sref)
            if skey == ALL_SELECTION:
                tags = set(built.surfaces)
            elif skey is not None and skey in resolved_sels:
                tags = resolved_sels[skey]
            elif skey is not None and skey in model.selections:
                tags = set(model.selections[skey].tags)
            else:
                tags = set()
            for t in tags:
                owners[t].add(part.uid)
    return owners


def _entity_owners(
    entity: EntityFacts, dim: int, domain_parts: dict[int, set[str]]
) -> set[str]:
    if dim == SURFACE_DIM:
        return set(domain_parts.get(entity.tag, ()))
    if dim == CURVE_DIM:
        out: set[str] = set()
        for parent in entity.parents:
            out |= domain_parts.get(parent, set())
        return out
    return set()


def _boundary_status(entity: EntityFacts, domain_parts: dict[int, set[str]]) -> str:
    n = len(entity.parents)
    if n == 0:
        return "unconnected"
    if n == 1:
        return "exterior"
    if n > 2:
        return "unsupported"
    p0 = domain_parts.get(entity.parents[0], set())
    p1 = domain_parts.get(entity.parents[1], set())
    if len(p0) == 1 and len(p1) == 1:
        return "partition" if p0 == p1 else "cross_part"
    return "shared"


def _eval_recipe_node(
    node: Any,
    dim: int,
    model: Model,
    built: BuiltGeometry,
    resolved_sels: dict[str, set[int]],
    domain_parts: dict[int, set[str]],
    attr_values: dict[tuple[int, int, str], ResolvedAttribute],
    attr_conflicts: set[tuple[int, int, str]],
    reasons: dict[int, list[str]],
) -> set[int]:
    """Evaluate a recipe AST node and return deduplicated entity tags of dimension ``dim``."""
    if isinstance(node, str):
        skey = _resolve_selection_key(model, node)
        if skey is None or skey not in resolved_sels:
            raise ModelError(f"recipe references unknown or unresolved selection {node!r}")
        if model.selections[skey].dim != dim:
            raise ModelError(
                f"recipe references selection {node!r} of dimension {model.selections[skey].dim}, "
                f"expected {dim}"
            )
        tags = set(resolved_sels[skey])
        for t in tags:
            reasons[t].append(f"ref({skey})")
        return tags

    if not isinstance(node, dict):
        raise ModelError(f"invalid recipe node {node!r}")

    if "ref" in node:
        return _eval_recipe_node(
            node["ref"], dim, model, built, resolved_sels, domain_parts,
            attr_values, attr_conflicts, reasons,
        )

    if "union" in node:
        items = node["union"]
        if not isinstance(items, list):
            raise ModelError("recipe 'union' requires a list")
        out: set[int] = set()
        for item in items:
            out |= _eval_recipe_node(
                item, dim, model, built, resolved_sels, domain_parts,
                attr_values, attr_conflicts, reasons,
            )
        return out

    if "intersection" in node:
        items = node["intersection"]
        if not isinstance(items, list) or not items:
            raise ModelError("recipe 'intersection' requires a non-empty list")
        sets = [
            _eval_recipe_node(
                item, dim, model, built, resolved_sels, domain_parts,
                attr_values, attr_conflicts, reasons,
            )
            for item in items
        ]
        return set.intersection(*sets)

    if "difference" in node:
        items = node["difference"]
        if not isinstance(items, list) or len(items) < 2:
            raise ModelError("recipe 'difference' requires [base, subtract, ...]")
        base = _eval_recipe_node(
            items[0], dim, model, built, resolved_sels, domain_parts,
            attr_values, attr_conflicts, reasons,
        )
        for sub in items[1:]:
            base -= _eval_recipe_node(
                sub, dim, model, built, resolved_sels, domain_parts,
                attr_values, attr_conflicts, reasons,
            )
        return base

    # Predicate evaluation over all entities of `dim` in built.topology.
    if "dim" in node and int(node["dim"]) != dim:
        raise ModelError(f"recipe predicate dim={node['dim']} mismatches selection dim={dim}")

    entities = _entity_map(built.topology, dim)
    tol = float(node.get("tolerance", 1e-9 * max(1.0, built.diagonal)))
    if tol < 0.0 or not math.isfinite(tol):
        raise ModelError(f"invalid recipe tolerance {tol!r}")
    extent_mode = str(node.get("extent_mode", "full"))
    if extent_mode not in ("full", "center"):
        raise ModelError(f"invalid recipe extent_mode {extent_mode!r}")
    frame = node.get("frame", "global")

    x_range = _resolve_interval_pair(node["x"], "recipe x") if "x" in node else None
    y_range = _resolve_interval_pair(node["y"], "recipe y") if "y" in node else None
    r_range = _resolve_interval_pair(node["radius"], "recipe radius") if "radius" in node else None

    owner_filter: set[str] | None = None
    if "owner" in node or "owners" in node:
        raw_owners = node["owners"] if "owners" in node else [node["owner"]]
        if isinstance(raw_owners, str):
            raw_owners = [raw_owners]
        if not isinstance(raw_owners, (list, tuple)) or not raw_owners:
            raise ModelError("recipe 'owners' needs a part or a non-empty list of parts")
        owner_filter = set()
        for oref in raw_owners:
            uid = _resolve_part_uid(model, str(oref))
            if uid is None:
                raise ModelError(f"recipe references unknown or ambiguous part owner {oref!r}")
            owner_filter.add(uid)

    adj_owner_filter: set[str] | None = None
    if "adjacent_owner" in node:
        uid = _resolve_part_uid(model, str(node["adjacent_owner"]))
        if uid is None:
            raise ModelError(f"recipe references unknown adjacent_owner {node['adjacent_owner']!r}")
        adj_owner_filter = {uid}

    adj_tags: set[int] | None = None
    adj_dim: int | None = None
    if "adjacent" in node:
        skey = _resolve_selection_key(model, str(node["adjacent"]))
        if skey is None or skey not in resolved_sels:
            raise ModelError(f"recipe adjacent references unknown selection {node['adjacent']!r}")
        adj_tags = resolved_sels[skey]
        adj_dim = model.selections[skey].dim

    matched: set[int] = set()
    for tag, entity in entities.items():
        tag_reasons: list[str] = []

        if owner_filter is not None:
            e_owners = _entity_owners(entity, dim, domain_parts)
            if not (e_owners & owner_filter):
                continue
            tag_reasons.append(f"owner={sorted(e_owners & owner_filter)}")

        if adj_owner_filter is not None:
            e_owners = _entity_owners(entity, dim, domain_parts)
            if not (e_owners & adj_owner_filter):
                continue
            tag_reasons.append(f"adjacent_owner={sorted(adj_owner_filter)}")

        if "op" in node or "contributor" in node:
            wanted_ops = node.get("op", node.get("contributor"))
            wanted_set = {wanted_ops} if isinstance(wanted_ops, str) else set(wanted_ops)
            if not (set(entity.contributors) & wanted_set):
                continue
            tag_reasons.append(f"contributor={sorted(set(entity.contributors) & wanted_set)}")

        if "status" in node:
            if dim != CURVE_DIM:
                raise ModelError("recipe 'status' predicate applies only to boundary selections")
            st = _boundary_status(entity, domain_parts)
            wanted = str(node["status"])
            if wanted == "shared":
                ok = len(entity.parents) >= 2
            else:
                ok = st == wanted
            if not ok:
                continue
            tag_reasons.append(f"status={st}")

        if adj_tags is not None and adj_dim is not None:
            if adj_dim == dim + 1:
                ok = bool(set(entity.parents) & adj_tags)
            elif adj_dim == dim - 1:
                ok = bool(set(entity.children) & adj_tags)
            elif adj_dim == dim:
                # Share a boundary (for domains) or vertex (for curves)
                other_ents = _entity_map(built.topology, dim)
                other_children = set().union(
                    *(set(other_ents[t].children) for t in adj_tags if t in other_ents)
                )
                ok = tag not in adj_tags and bool(set(entity.children) & other_children)
            else:
                ok = False
            if not ok:
                continue
            tag_reasons.append(f"adjacent({node['adjacent']})")

        if "type" in node or "geometry_type" in node:
            wanted_type = str(node.get("geometry_type", node.get("type"))).lower()
            if entity.kind.lower() != wanted_type:
                continue
            tag_reasons.append(f"type={entity.kind}")

        if "attribute" in node:
            attr_pred = node["attribute"]
            if not isinstance(attr_pred, dict):
                raise ModelError("recipe 'attribute' predicate must be a mapping {name: value}")
            ok = True
            for aname, expected in attr_pred.items():
                if (dim, tag, aname) in attr_conflicts:
                    raise ModelError(
                        f"contradictory attribute {aname!r} on entity ({dim}, {tag}); "
                        "resolve the attribute conflict before selecting"
                    )
                resolved_attr = attr_values.get((dim, tag, aname))
                if resolved_attr is None:
                    ok = False
                    break
                if resolved_attr.kind == "number":
                    if not isinstance(expected, Real) or not math.isclose(
                        float(resolved_attr.si_value), float(expected), rel_tol=1e-9, abs_tol=1e-12
                    ):
                        ok = False
                        break
                elif resolved_attr.value != expected:
                    ok = False
                    break
            if not ok:
                continue
            tag_reasons.append(f"attribute={attr_pred}")

        if x_range is not None or y_range is not None or r_range is not None:
            (xmin, xmax), (ymin, ymax), (cx, cy), _ = _frame_coords(entity, frame)
            if x_range is not None and not _in_interval(
                x_range, xmin, xmax, cx, tol, extent_mode
            ):
                continue
            if y_range is not None and not _in_interval(
                y_range, ymin, ymax, cy, tol, extent_mode
            ):
                continue
            if r_range is not None:
                if model.axisymmetric:
                    rmin, rmax, rc = xmin, xmax, cx
                else:
                    rmin, rmax = _radii(entity, dim, built, frame)
                    rc = math.hypot(cx, cy)
                if not _in_interval(r_range, rmin, rmax, rc, tol, extent_mode):
                    continue
            tag_reasons.append("coords")

        if "normal" in node:
            if dim != CURVE_DIM:
                raise ModelError("recipe 'normal' predicate applies only to boundary selections")
            target_n = np.asarray(node["normal"], dtype=float)
            n_norm = float(np.linalg.norm(target_n))
            if n_norm <= 0.0:
                raise ModelError("recipe 'normal' vector must be nonzero")
            target_n = target_n / n_norm
            angle_tol = float(node.get("angle_tol", _DEFAULT_ANGLE_TOL))
            side_match = False
            for side in entity.sides:
                if side.normal is None:
                    continue
                if owner_filter is not None:
                    p_owners = domain_parts.get(side.domain, set())
                    if not (p_owners & owner_filter):
                        continue
                sn = np.asarray(side.normal[: len(target_n)], dtype=float)
                dot = float(np.clip(np.dot(sn, target_n), -1.0, 1.0))
                if math.acos(dot) <= angle_tol:
                    side_match = True
                    break
            if not side_match:
                continue
            tag_reasons.append("normal")

        matched.add(tag)
        reasons[tag].append("predicate(" + ", ".join(tag_reasons or ["all"]) + ")")

    # Named corrections: include / exclude (F08)
    for key, op in (("include", "add"), ("exclude", "sub")):
        if key in node:
            corr_items = node[key]
            if not isinstance(corr_items, list):
                raise ModelError(f"recipe {key!r} must be a list")
            for item in corr_items:
                if isinstance(item, dict) and "center" in item and "measure" in item:
                    fp = Fingerprint(
                        dim, tuple(item["center"]), float(item["measure"]),
                        tuple(item.get("bbox", (*item["center"], *item["center"]))),
                    )
                    ents = built.entities(dim)
                    hits = [
                        t
                        for t, efp in ents.items()
                        if fingerprint_matches(fp, efp, built.diagonal)
                    ]
                    if len(hits) != 1:
                        raise ModelError(f"recipe {key} fingerprint matched {len(hits)} entities")
                    corr_tags = {hits[0]}
                else:
                    corr_tags = _eval_recipe_node(
                        item, dim, model, built, resolved_sels, domain_parts,
                        attr_values, attr_conflicts, reasons,
                    )
                if op == "add":
                    matched |= corr_tags
                    for t in corr_tags:
                        reasons[t].append("manual_include")
                else:
                    matched -= corr_tags

    return matched


# ------------------------------------------------------------------ expectations (F09)


def _is_connected(tags: set[int], dim: int, topo: Topology) -> bool:
    if len(tags) <= 1:
        return True
    ents = _entity_map(topo, dim)
    adj: dict[int, set[int]] = {t: set() for t in tags}
    by_child: dict[int, list[int]] = defaultdict(list)
    for t in tags:
        e = ents.get(t)
        if e is not None:
            for c in e.children:
                by_child[c].append(t)
    for shared_list in by_child.values():
        for a in shared_list:
            for b in shared_list:
                if a != b:
                    adj[a].add(b)
    start = next(iter(tags))
    visited = {start}
    queue = deque([start])
    while queue:
        cur = queue.popleft()
        for nxt in adj[cur]:
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return len(visited) == len(tags)


def _check_span(
    tags: set[int], dim: int, topo: Topology, span_spec: Any, diagonal: float
) -> dict[str, Any]:
    """Verify exact gap-free, non-overlapping coverage of a coordinate interval."""
    if isinstance(span_spec, list) and len(span_spec) == 2:
        axis, lo, hi = "y", float(span_spec[0]), float(span_spec[1])
        no_gaps, no_overlap = True, True
        tol = 1e-6 * max(1.0, diagonal)
    elif isinstance(span_spec, dict):
        axis = str(span_spec.get("axis", "y")).lower()
        rng = span_spec.get("range")
        if not isinstance(rng, (list, tuple)) or len(rng) != 2:
            raise ModelError("expectation 'span' requires 'range': [lo, hi]")
        lo, hi = float(rng[0]), float(rng[1])
        no_gaps = bool(span_spec.get("no_gaps", True))
        no_overlap = bool(span_spec.get("no_overlap", True))
        tol = float(span_spec.get("tolerance", 1e-6 * max(1.0, diagonal)))
    else:
        raise ModelError(f"invalid span expectation {span_spec!r}")
    if lo > hi:
        raise ModelError(f"span expectation lower bound {lo:g} exceeds upper bound {hi:g}")

    idx = {"x": 0, "r": 0, "y": 1, "z": 1}.get(axis)
    if idx is None:
        raise ModelError(f"unsupported span axis {axis!r}")
    ents = _entity_map(topo, dim)
    intervals: list[tuple[float, float, int]] = []
    for t in sorted(tags):
        e = ents.get(t)
        if e is None:
            continue
        intervals.append((e.bounds[idx], e.bounds[idx + 3], t))
    if not intervals:
        return {
            "code": "span",
            "passed": False,
            "expected": [lo, hi],
            "observed": None,
            "message": "empty selection cannot satisfy span expectation",
        }
    intervals.sort(key=lambda iv: (iv[0], iv[1]))
    # Check zero-width / extra orthogonal segments (e.g. an extra end face on an axial span!).
    zero_span = [t for a, b, t in intervals if abs(b - a) <= tol]
    if zero_span:
        return {
            "code": "span",
            "passed": False,
            "expected": [lo, hi],
            "observed": [(a, b) for a, b, _ in intervals],
            "message": f"entity(ies) {zero_span} have zero extent along {axis!r} (extra end face?)",
        }
    start, end = intervals[0][0], intervals[0][1]
    for a, b, t in intervals[1:]:
        if no_gaps and a > end + tol:
            return {
                "code": "span",
                "passed": False,
                "expected": [lo, hi],
                "observed": [start, end, a, b],
                "message": f"gap in {axis!r} span between {end:g} and {a:g} m",
            }
        if no_overlap and a < end - tol:
            return {
                "code": "span",
                "passed": False,
                "expected": [lo, hi],
                "observed": [start, end, a, b],
                "message": f"overlapping {axis!r} coverage at entity {t} ({a:g} < {end:g} m)",
            }
        end = max(end, b)
    covered = abs(start - lo) <= tol and abs(end - hi) <= tol
    return {
        "code": "span",
        "passed": covered,
        "expected": [lo, hi],
        "observed": [start, end],
        "message": (
            f"span along {axis!r} covers [{start:g}, {end:g}] m"
            if covered
            else f"span along {axis!r} is [{start:g}, {end:g}] m, expected [{lo:g}, {hi:g}] m"
        ),
    }


def _evaluate_expectations(
    selection: Selection,
    tags: set[int],
    model: Model,
    built: BuiltGeometry,
    owners: set[str],
    phys_area: float | None,
    phys_volume: float | None,
    expectations: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    exp = (selection.expectations if expectations is None else expectations) or {}
    checks: list[dict[str, Any]] = []
    if exp.get("nonempty", False):
        passed = len(tags) > 0
        checks.append({
            "code": "nonempty",
            "passed": passed,
            "observed": len(tags),
            "expected": ">= 1",
            "message": "selection is non-empty" if passed else "selection resolved to empty set",
        })
    if "count" in exp:
        spec = exp["count"]
        if isinstance(spec, (list, tuple)) and len(spec) == 2:
            lo, hi = int(spec[0]), int(spec[1])
            passed = lo <= len(tags) <= hi
        else:
            lo = hi = int(spec)
            passed = len(tags) == lo
        checks.append({
            "code": "count",
            "passed": passed,
            "observed": len(tags),
            "expected": spec,
            "message": f"member count {len(tags)} vs expected {spec}",
        })
    if "owners" in exp:
        raw_owners = exp["owners"]
        expected_uids = set()
        for oref in raw_owners:
            uid = _resolve_part_uid(model, str(oref))
            expected_uids.add(uid if uid is not None else str(oref))
        mode = str(exp.get("owners_mode", "exact"))
        passed = owners == expected_uids if mode == "exact" else expected_uids <= owners
        checks.append({
            "code": "owners",
            "passed": passed,
            "observed": sorted(owners),
            "expected": sorted(expected_uids),
            "message": f"owners {sorted(owners)} vs expected {sorted(expected_uids)}",
        })
    if exp.get("connected"):
        passed = _is_connected(tags, selection.dim, built.topology)
        checks.append({
            "code": "connected",
            "passed": passed,
            "observed": passed,
            "expected": True,
            "message": (
                "entities form one connected group" if passed else "entities are disconnected"
            ),
        })
    if "span" in exp:
        checks.append(_check_span(tags, selection.dim, built.topology, exp["span"], built.diagonal))
    if "area" in exp:
        target = float(exp["area"])
        rel_tol = float(exp.get("rel_tol", exp.get("tolerance", 1e-6)))
        abs_tol = float(exp.get("abs_tol", 0.0))
        if phys_area is None:
            passed = False
            msg = "physical area is unknown (assign region thickness first)"
        else:
            passed = math.isclose(phys_area, target, rel_tol=rel_tol, abs_tol=abs_tol)
            msg = f"physical area {phys_area:.8g} m^2 vs expected {target:.8g} m^2"
        checks.append({
            "code": "physical-area",
            "passed": passed,
            "observed": phys_area,
            "expected": target,
            "unit": "m^2",
            "message": msg,
        })
    if "volume" in exp:
        target = float(exp["volume"])
        rel_tol = float(exp.get("rel_tol", exp.get("tolerance", 1e-6)))
        abs_tol = float(exp.get("abs_tol", 0.0))
        if phys_volume is None:
            passed = False
            msg = "physical volume is unknown (assign region thickness first)"
        else:
            passed = math.isclose(phys_volume, target, rel_tol=rel_tol, abs_tol=abs_tol)
            msg = f"physical volume {phys_volume:.8g} m^3 vs expected {target:.8g} m^3"
        checks.append({
            "code": "physical-volume",
            "passed": passed,
            "observed": phys_volume,
            "expected": target,
            "unit": "m^3",
            "message": msg,
        })
    return checks


# ------------------------------------------------------------------ mesh & stream mapping (F10)


def _fe_measure(
    model: Model, mesh: Mesh, dim: int, tags: list[int]
) -> dict[str, Any]:
    """Compute mesh entity counts and FE-integrated physical measure for a resolved selection."""
    if not tags:
        return {"entity_count": 0, "node_count": 0, "measure": 0.0, "basis": "fe_mesh"}
    thickness_by_region: dict[int, float] = {}
    for region in model.regions:
        sel = model.selections.get(region.selection)
        if sel is not None:
            for t in sel.tags:
                thickness_by_region[int(t)] = float(region.thickness)

    if dim == CURVE_DIM:
        facets = mesh.facets_on(tags)
        if not facets:
            return {"entity_count": 0, "node_count": 0, "measure": 0.0, "basis": "fe_mesh_facets"}
        # Build parent element -> region map to look up planar thickness.
        max_eid = max((int(b.elem_ids.max()) for b in mesh.blocks if b.elem_ids.size), default=-1)
        elem_thick = np.ones(max_eid + 1, dtype=float)
        if not mesh.axisymmetric:
            for block in mesh.blocks:
                for eid, reg in zip(block.elem_ids, block.region, strict=True):
                    elem_thick[int(eid)] = thickness_by_region.get(int(reg), 1.0)
        area = 0.0
        n_facets = 0
        node_chunks = []
        for fb in facets:
            n_facets += fb.conn.shape[0]
            node_chunks.append(fb.conn.ravel())
            geom = facet_geometry(fb, mesh.nodes)
            thick = elem_thick[fb.parent_elem, None] if not mesh.axisymmetric else np.ones(
                (fb.conn.shape[0], 1)
            )
            g = gfactor(geom.xgp, mesh.axisymmetric, thick, mesh.dim)
            area += float((g * geom.dS).sum())
        nodes = np.unique(np.concatenate(node_chunks)) if node_chunks else np.empty(0, dtype=int)
        return {
            "entity_count": n_facets,
            "node_count": int(nodes.size),
            "measure": area,
            "unit": "m^2",
            "basis": "fe_mesh_facets",
        }
    if dim == SURFACE_DIM:
        tag_set = set(tags)
        vol = 0.0
        n_elems = 0
        node_chunks = []
        for block in mesh.blocks:
            mask = np.isin(block.region, list(tag_set))
            if not mask.any():
                continue
            sub_conn = block.conn[mask]
            sub_reg = block.region[mask]
            n_elems += sub_conn.shape[0]
            node_chunks.append(sub_conn.ravel())
            from ..core.mesh import ElementBlock

            sub = ElementBlock(block.etype, sub_conn, sub_reg, block.elem_ids[mask])
            geom = elem_geometry(sub, mesh.nodes)
            thick = (
                np.array([thickness_by_region.get(int(r), 1.0) for r in sub_reg])[:, None]
                if not mesh.axisymmetric
                else np.ones((sub_conn.shape[0], 1))
            )
            g = gfactor(geom.xgp, mesh.axisymmetric, thick, mesh.dim)
            vol += float((g * geom.dV).sum())
        nodes = np.unique(np.concatenate(node_chunks)) if node_chunks else np.empty(0, dtype=int)
        return {
            "entity_count": n_elems,
            "node_count": int(nodes.size),
            "measure": vol,
            "unit": "m^3",
            "basis": "fe_mesh_elements",
        }
    nodes = [mesh.point_nodes[t] for t in tags if t in mesh.point_nodes]
    return {"entity_count": len(nodes), "node_count": len(set(nodes)), "basis": "fe_mesh_nodes"}


def _verify_streams(
    model: Model,
    built: BuiltGeometry,
    resolved_sels: dict[str, set[int]],
    issues: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Verify ordered path continuity, inlet alignment and coverage for every in-plane stream."""
    reports: dict[str, dict[str, Any]] = {}
    curve_map = _entity_map(built.topology, CURVE_DIM)
    tol = 1e-5 * max(1.0, built.diagonal)

    for stream in model.streams:
        wall_tags: list[int] = []
        for w in stream.walls:
            wall_tags.extend(sorted(resolved_sels.get(w, set())))
        wall_tags = list(dict.fromkeys(wall_tags))
        if stream.mode != "in_plane" or not stream.path:
            reports[stream.name] = {
                "mode": stream.mode, "wall_tags": wall_tags, "state": "ok",
            }
            continue
        poly = np.asarray(stream.path, dtype=float)
        seg_lengths = np.linalg.norm(poly[1:] - poly[:-1], axis=1)
        total_len = float(seg_lengths.sum())
        if not wall_tags:
            issues.append({
                "severity": "error",
                "code": "stream-empty-walls",
                "kind": "stream",
                "name": stream.name,
                "message": f"stream {stream.name!r} has no resolved wall curves",
            })
            reports[stream.name] = {
                "mode": stream.mode, "wall_tags": [], "state": "blocked",
            }
            continue
        # Order wall curves by projected midpoint s along stream.path (inlet -> outlet).
        ordered: list[tuple[float, float, float, int]] = []
        vertex_map = _entity_map(built.topology, POINT_DIM)
        for t in wall_tags:
            e = curve_map.get(t)
            if e is None:
                continue
            mid = np.asarray([e.center[:2]])
            s_mid = float(path_coordinate(mid, poly)[0])
            end_pts = [vertex_map[v].center[:2] for v in e.children if v in vertex_map]
            if end_pts:
                s_ends = path_coordinate(np.asarray(end_pts), poly)
                s_lo, s_hi = float(s_ends.min()), float(s_ends.max())
            else:
                s_lo, s_hi = s_mid, s_mid
            ordered.append((s_lo, s_hi, s_mid, t))
        ordered.sort(key=lambda item: (item[0], item[2]))
        inlet_ok = bool(ordered) and ordered[0][0] <= tol
        outlet_ok = bool(ordered) and abs(max(iv[1] for iv in ordered) - total_len) <= tol
        # Check continuous coverage from 0 to total_len along s (allowing parallel walls).
        gaps: list[tuple[float, float]] = []
        cur_end = ordered[0][1] if ordered else 0.0
        for s_lo, s_hi, _, _ in ordered[1:]:
            if s_lo > cur_end + tol:
                gaps.append((cur_end, s_lo))
            cur_end = max(cur_end, s_hi)
        ok = inlet_ok and outlet_ok and not gaps
        if not ok:
            issues.append({
                "severity": "error",
                "code": "stream-path-coverage",
                "kind": "stream",
                "name": stream.name,
                "message": (
                    f"stream {stream.name!r} wall coverage does not continuously span inlet to "
                    f"outlet (inlet_ok={inlet_ok}, outlet_ok={outlet_ok}, gaps={gaps})"
                ),
            })
        reports[stream.name] = {
            "mode": stream.mode,
            "wall_tags": wall_tags,
            "ordered_tags": [t for _, _, _, t in ordered],
            "inlet": list(stream.path[0]),
            "outlet": list(stream.path[-1]),
            "path_length": total_len,
            "inlet_covered": inlet_ok,
            "outlet_covered": outlet_ok,
            "gaps": gaps,
            "state": "ok" if ok else "blocked",
        }
    return reports


# ------------------------------------------------------------------ main unified resolver


def _physical_totals(
    model: Model,
    built: BuiltGeometry,
    dim: int,
    tags: set[int],
    domain_parts: dict[int, set[str]],
) -> tuple[float, float | None, float | None, str]:
    """Compute geometric measure and physical area/volume for resolved tags."""
    ents = _entity_map(built.topology, dim)
    geom_total = sum(ents[t].measure for t in tags if t in ents)
    basis = (
        "geometry_axisymmetric_revolution"
        if model.axisymmetric
        else "geometry_planar_thickness"
    )

    # Build domain -> thickness lookup from model.regions.
    domain_thickness: dict[int, float] = {}
    if not model.axisymmetric:
        for reg in model.regions:
            sel = model.selections.get(reg.selection)
            if sel is None:
                continue
            rtags = built.selection_resolution.get(sel.name, {}).get("tags", sel.tags)
            for t in rtags:
                if math.isfinite(float(reg.thickness)) and float(reg.thickness) > 0.0:
                    domain_thickness[int(t)] = float(reg.thickness)

    if dim == CURVE_DIM:
        area = 0.0
        for t in tags:
            e = ents.get(t)
            if e is None:
                return geom_total, None, None, basis
            if model.axisymmetric:
                area += e.measure * math.tau * e.center[0]
            else:
                thicks = [domain_thickness.get(p) for p in e.parents]
                if not thicks or any(th is None for th in thicks):
                    return geom_total, None, None, basis
                if len(thicks) == 2 and not math.isclose(thicks[0], thicks[1], rel_tol=1e-12):
                    return geom_total, None, None, basis
                area += e.measure * float(thicks[0])  # type: ignore[arg-type]
        return geom_total, area, None, basis

    if dim == SURFACE_DIM:
        vol = 0.0
        for t in tags:
            e = ents.get(t)
            if e is None:
                return geom_total, None, None, basis
            if model.axisymmetric:
                vol += e.measure * math.tau * e.center[0]
            else:
                th = domain_thickness.get(t)
                if th is None:
                    return geom_total, None, None, basis
                vol += e.measure * th
        return geom_total, None, vol, basis

    return geom_total, None, None, basis


def _classify_change(
    old_tags: list[int], new_tags: list[int], is_recipe: bool
) -> str:
    if not old_tags and not new_tags:
        return "empty"
    if not new_tags:
        return "missing"
    if not old_tags:
        return "changed"
    if set(old_tags) == set(new_tags):
        return "unchanged"
    if len(new_tags) > len(old_tags):
        return "split"
    if len(new_tags) < len(old_tags):
        return "merged"
    return "changed"


def resolve_case(
    model: Model,
    built: BuiltGeometry,
    mesh: Mesh | None = None,
    *,
    apply: bool = True,
) -> CaseResolution:
    """Resolve attributes, selection recipes, expectations and mesh/stream mappings (F06–F10).

    Parameters
    ----------
    model : Model
    built : BuiltGeometry
    mesh : Mesh, optional
        When supplied, maps every resolved selection to mesh entities and FE measures.
    apply : bool
        When ``True`` (default), updates ``built.selection_resolution`` and refreshes
        ``selection.tags`` / ``selection.fingerprints`` for cleanly resolved selections
        without overwriting failed/ambiguous selections.
    """
    ensure_ids(model)
    result = CaseResolution(build_id=built.build_id, serial=built.serial)
    param_values = _evaluate(model, {}) if model.parameters else None

    parsed_attrs = [_parse_attribute(raw) for raw in model.attributes]
    attr_by_id = {
        (a.uid or f"{a.name}:{a.target_ref}"): a for a in parsed_attrs
    }
    order = _topological_plan(model, parsed_attrs)

    resolved_sels: dict[str, set[int]] = {}
    if ALL_SELECTION in model.selections:
        resolved_sels[ALL_SELECTION] = set(built.surfaces)
    attr_values: dict[tuple[int, int, str], ResolvedAttribute] = {}
    attr_conflicts: set[tuple[int, int, str]] = set()

    # Pass 1: evaluate selections and attributes in topological dependency order.
    pending_records: dict[str, dict[str, Any]] = {}
    for kind, key in order:
        if kind == "attr":
            attr = attr_by_id[key]
            domain_parts = _domain_part_map(model, built, resolved_sels)
            targets: list[tuple[int, int]] = []
            if attr.target_kind == "part":
                puid = _resolve_part_uid(model, attr.target_ref)
                if puid is not None:
                    dom_tags = {t for t, ps in domain_parts.items() if puid in ps}
                    targets.extend((SURFACE_DIM, t) for t in dom_tags)
                    for e in built.topology.boundaries:
                        if set(e.parents) & dom_tags:
                            targets.append((CURVE_DIM, e.tag))
            else:
                skey = _resolve_selection_key(model, attr.target_ref)
                if skey is not None and skey in resolved_sels:
                    sdim = model.selections[skey].dim
                    targets.extend((sdim, t) for t in resolved_sels[skey])
            for edim, etag in targets:
                slot = (edim, etag, attr.name)
                existing = attr_values.get(slot)
                if existing is not None and existing.si_value != attr.si_value:
                    attr_conflicts.add(slot)
                    conflict = {
                        "dim": edim,
                        "tag": etag,
                        "attribute": attr.name,
                        "values": [existing.value, attr.value],
                        "sources": [existing.uid, attr.uid],
                    }
                    result.attribute_conflicts.append(conflict)
                    result.issues.append({
                        "severity": "error",
                        "code": "attribute-conflict",
                        "kind": "attribute",
                        "name": attr.name,
                        "message": (
                            f"conflicting values for attribute {attr.name!r} on entity "
                            f"({edim}, {etag}): {existing.value!r} vs {attr.value!r}"
                        ),
                    })
                else:
                    attr_values[slot] = attr
            continue

        # Selection evaluation
        sel = model.selections[key]
        old_tags = list(sel.tags)
        reasons: dict[int, list[str]] = defaultdict(list)
        domain_parts = _domain_part_map(model, built, resolved_sels)
        uses = selection_users(model, key)

        if key == ALL_SELECTION:
            tags = sorted(built.surfaces)
            resolved_sels[key] = set(tags)
            pending_records[key] = {
                "selection": key,
                "selection_uid": sel.uid,
                "dim": sel.dim,
                "build_id": built.build_id,
                "state": "resolved",
                "tags": tags,
                "previous_tags": old_tags,
                "change": _classify_change(old_tags, tags, True),
                "reasons": {str(t): ["all_surfaces"] for t in tags},
                "uses": uses,
                "issues": [],
            }
            continue

        if sel.recipe:
            try:
                recipe_spec = (
                    _recipe_values(
                        sel.recipe, param_values, f"selection {key!r} recipe", _RECIPE_QUANTITIES
                    )
                    if param_values is not None
                    else sel.recipe
                )
                tag_set = _eval_recipe_node(
                    recipe_spec, sel.dim, model, built, resolved_sels, domain_parts,
                    attr_values, attr_conflicts, reasons,
                )
                tags = sorted(tag_set)
                resolved_sels[key] = tag_set
                state = "resolved" if tags else "empty"
                sel_issues: list[dict[str, Any]] = []
                if not tags and (uses or sel.expectations.get("nonempty")):
                    state = "blocked"
                    sel_issues.append({
                        "severity": "error",
                        "code": "empty-selection",
                        "kind": "selection",
                        "name": key,
                        "message": f"selection recipe {key!r} resolved to no entities",
                    })
                pending_records[key] = {
                    "selection": key,
                    "selection_uid": sel.uid,
                    "dim": sel.dim,
                    "build_id": built.build_id,
                    "state": state,
                    "tags": tags,
                    "previous_tags": old_tags,
                    "change": _classify_change(old_tags, tags, True),
                    "reasons": {str(t): reasons[t] for t in tags},
                    "uses": uses,
                    "issues": sel_issues,
                }
            except ModelError as exc:
                resolved_sels[key] = set()
                err = {
                    "severity": "error",
                    "code": "recipe-error",
                    "kind": "selection",
                    "name": key,
                    "message": str(exc),
                }
                result.issues.append(err)
                pending_records[key] = {
                    "selection": key,
                    "selection_uid": sel.uid,
                    "dim": sel.dim,
                    "build_id": built.build_id,
                    "state": "blocked",
                    "tags": [],
                    "previous_tags": old_tags,
                    "change": "ambiguous" if "conflict" in str(exc) else "missing",
                    "reasons": {},
                    "uses": uses,
                    "issues": [err],
                    "repair_options": [
                        "Edit the selection recipe or resolve conflicting attributes.",
                    ],
                }
        else:
            # Explicit selection resolved by fingerprint with strict ambiguity rejection.
            try:
                tags = resolve_explicit(sel, built)
                resolved_sels[key] = set(tags)
                state = "resolved" if tags else "empty"
                pending_records[key] = {
                    "selection": key,
                    "selection_uid": sel.uid,
                    "dim": sel.dim,
                    "build_id": built.build_id,
                    "state": state,
                    "tags": tags,
                    "previous_tags": old_tags,
                    "change": _classify_change(old_tags, tags, False),
                    "reasons": {str(t): ["explicit_fingerprint"] for t in tags},
                    "uses": uses,
                    "issues": [],
                }
            except StaleSelectionError as exc:
                resolved_sels[key] = set()
                is_ambig = "ambiguous" in str(exc).lower()
                err = {
                    "severity": "error",
                    "code": "ambiguous-selection" if is_ambig else "stale-selection",
                    "kind": "selection",
                    "name": key,
                    "message": str(exc),
                }
                result.issues.append(err)
                pending_records[key] = {
                    "selection": key,
                    "selection_uid": sel.uid,
                    "dim": sel.dim,
                    "build_id": built.build_id,
                    "state": "ambiguous" if is_ambig else "missing",
                    "tags": [],
                    "previous_tags": old_tags,
                    "change": "ambiguous" if is_ambig else "missing",
                    "reasons": {},
                    "uses": uses,
                    "issues": [err],
                    "repair_options": [
                        "Re-pick the explicit geometry or convert to a declarative recipe.",
                    ],
                }

    # Apply resolved tags to built.selection_resolution first so region thicknesses are known!
    if apply:
        for key, rec in pending_records.items():
            built.selection_resolution[key] = rec
            if rec["state"] == "resolved":
                sel = model.selections[key]
                ents = built.entities(sel.dim)
                sel.tags = list(rec["tags"])
                sel.fingerprints = [ents[t] for t in rec["tags"] if t in ents]

    # Pass 2: enrich every selection record with owners, physical measures, expectations & mesh.
    domain_parts = _domain_part_map(model, built, resolved_sels)
    part_names = {p.uid: p.name for p in model.parts}
    for key, rec in pending_records.items():
        sel = model.selections[key]
        tag_set = set(rec["tags"])
        ents = _entity_map(built.topology, sel.dim)
        owners: set[str] = set()
        for t in tag_set:
            if t in ents:
                owners |= _entity_owners(ents[t], sel.dim, domain_parts)
        geom_val, phys_area, phys_vol, basis = _physical_totals(
            model, built, sel.dim, tag_set, domain_parts
        )
        geom_unit = {POINT_DIM: None, CURVE_DIM: "m", SURFACE_DIM: "m^2"}.get(sel.dim)
        checks: list[dict[str, Any]] = []
        if rec["state"] in ("resolved", "empty"):
            exp_spec = (
                _recipe_values(
                    sel.expectations,
                    param_values,
                    f"selection {key!r} expectations",
                    _EXPECTATION_QUANTITIES,
                )
                if param_values is not None and sel.expectations
                else sel.expectations
            )
            checks = _evaluate_expectations(
                sel, tag_set, model, built, owners, phys_area, phys_vol, expectations=exp_spec
            )
            failed = [c for c in checks if not c["passed"]]
            if failed:
                rec["state"] = "blocked"
                for c in failed:
                    err = {
                        "severity": "error",
                        "code": f"expectation-{c['code']}",
                        "kind": "selection",
                        "name": key,
                        "message": f"selection {key!r}: {c['message']}",
                    }
                    rec["issues"].append(err)
                    result.issues.append(err)
        elif rec["issues"]:
            for err in rec["issues"]:
                if err not in result.issues:
                    result.issues.append(err)

        rec["owners"] = sorted(owners)
        rec["owner_names"] = [part_names.get(u, u) for u in sorted(owners)]
        rec["member_count"] = len(rec["tags"])
        rec["geometric_measure"] = {"value": geom_val, "unit": geom_unit}
        rec["physical_area"] = (
            {"value": phys_area, "unit": "m^2", "basis": basis}
            if sel.dim == CURVE_DIM
            else None
        )
        rec["physical_volume"] = (
            {"value": phys_vol, "unit": "m^3", "basis": basis}
            if sel.dim == SURFACE_DIM
            else None
        )
        rec["checks"] = checks
        if mesh is not None and rec["state"] == "resolved":
            rec["mesh"] = _fe_measure(model, mesh, sel.dim, rec["tags"])
        result.selections[key] = rec
        if apply:
            built.selection_resolution[key] = rec

    result.attributes = attr_values
    result.streams = _verify_streams(model, built, resolved_sels, result.issues)
    return result


def preview_selection(
    model: Model, built: BuiltGeometry, name: str, mesh: Mesh | None = None
) -> dict[str, Any]:
    """Preview one selection's resolved members, reasons, measures and uses without mutating."""
    res = resolve_case(model, built, mesh, apply=False)
    if name not in res.selections:
        raise ModelError(f"unknown selection {name!r}")
    return res.selections[name]
