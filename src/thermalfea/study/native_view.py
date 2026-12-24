"""Read model of the native ``Model`` for the Workbench: tree, properties, drawing, issues.

Every function is pure (apart from the identity normalisation :func:`ensure_ids`, which
the desktop and the builder apply too) and returns JSON-ready data. SI and kelvin inside;
display values use :mod:`thermalfea.core.units`. No Qt, no HTTP, no gmsh.

Objects are named by addresses ``"<kind>:<key>"`` (docs/3c/architecture.md).
"""

from __future__ import annotations

import dataclasses
import math
import os
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ..core import registry
from ..core.errors import ModelError
from ..core.forms import FieldSpec, FormSpec, form_for
from ..core.functions import Constant, Expression, Function, Table
from ..core.units import PRESETS, UnitSettings, si_label, unit_label
from ..geometry.loops import surface_loops
from ..materials import library
from ..materials.material import Material
from ..model import geometry_ops as ops
from ..model.audit import coverage_audit
from ..model.bcs import NetBranch
from ..model.compare import normalised_pair
from ..model.geometry_edit import REF_RULES, TRANSFORM_PARAMS, candidate_ids, dependents
from ..model.identity import ensure_ids
from ..model.model import Model, part_name
from ..model.selections import (
    ALL_SELECTION,
    StaleSelectionError,
    resolve,
    selection_users,
)
from ..model.serialize import to_json
from ..model.settings import MeshSettings
from ..model.solution_forms import (
    OUTPUT_EVERY_FIELD,
    OUTPUT_TIMES_FIELD,
    TRANSIENT_ONLY_FIELDS,
)
from ..model.validate import validate, validate_model
from ..model.vocabulary import entity_word
from . import native_tools as tools
from . import native_words as words

if TYPE_CHECKING:
    from ..geometry.builder import BuiltGeometry

SETTINGS_ADDRESSES = ("mesh:settings", "analysis:settings", "initial:settings", "model:settings")
RULE_TABLES = {"part_sizes": 2, "curve_sizes": 1, "point_sizes": 0, "curve_divisions": 1}
_STRUCTURED = "structured"
_REFINEMENT = "refinement"
_STATE_RANK = {"ok": 0, "warning": 1, "error": 2, "unresolved": 3}
_ALL_VARIABLES = ("t", "x", "y", "T")
_OP_WORDS = {
    ops.Point: "point", ops.Line: "line", ops.Arc: "arc", ops.Spline: "spline",
    ops.Rectangle: "rectangle", ops.Circle: "circle", ops.Polygon: "polygon",
    ops.SurfaceFromCurves: "surface_from_curves", ops.Boolean: "boolean",
    ops.Transform: "transform", ops.ImportFile: "import_file", ops.Delete: "delete",
}  # fmt: skip
_SYMBOLS = {"T_inf": "T∞", "emissivity": "ε", "conductance": "h"}

_CHOICE_TEXTS: dict[str, dict[Any, str]] = {
    "analysis": {"planar": "Planar", "axisymmetric": "Axisymmetric"},
    "output": {"all": "All steps", "every_n": "Every n-th step", "times": "At given times"},
    "order": {1: "Linear (1)", 2: "Quadratic (2)"},
    "element_shape": {"tri": "Triangles", "quad": "Quadrilaterals (quad-dominant)"},
    "mode": {"in_plane": "Along a path in the plane", "through_plane": "Through the plane"},
    "face_direction": {None: "(automatic)", "up": "Facing up", "down": "Facing down"},
    "wall_T_mode": {"local": "Local wall temperature", "average": "Mean wall temperature"},
}
_EMPTY_TEXTS = {
    "initial_dt": "suggested from the mesh", "dt_max": "no limit",
    "max_dT_per_step": "no limit", "char_length": "from the geometry", "velocity": "not used",
    "n_cells": "one per wall edge", "diameter_ratio": "required for an annulus",
    "mass_flow": "from network", "h_override": "use the correlation", "k2": "isotropic",
    "results_path": "results file (.h5)",
}  # fmt: skip
_ADVANCED = frozenset({
    "initial_dt", "dt_min", "time_tol", "max_dT_per_step", "theta", "lumped_capacitance",
    "rtol", "ttol", "max_iterations", "line_search", "algorithm", "smoothing_passes",
    "char_length", "face_direction", "wall_T_mode", "multiplier", "roughness", "n_cells",
    "nu_option", "h_multiplier", "h_override", "uid", "part_id", "legacy", "sides",
    "phase_change", "strict",
})  # fmt: skip
_READ_ONLY = frozenset({"id", "uid", "part_id", "source", "legacy", "tags", "fingerprints",
                        "dim"})  # fmt: skip
#: Variables a solver actually accepts where the form leaves them open.
_VARIABLE_LIMITS = {
    ("Contact", "conductance"): ("t", "x", "y"),
    ("Stream", "T_inlet"): ("t",),
    ("Stream", "mass_flow"): ("t",),
    ("Stream", "h_override"): ("t",),
    ("InitialCondition", "value"): ("x", "y"),
}

_NODE_FORM = FormSpec(
    "Network node",
    [
        FieldSpec("id", "Name", "str"),
        FieldSpec("pressure", "Fixed pressure", "float", quantity="pressure", optional=True,
                  tooltip="Empty: the pressure is solved."),
        FieldSpec("inflow", "External inflow", "float", quantity="mass_flow", optional=True,
                  tooltip="Mass flow entering the network here."),
    ],
    category="flow",
    description="A node of the flow network.",
)  # fmt: skip
_BRANCH_FORM = FormSpec(
    "Network branch",
    [
        FieldSpec("id", "Name", "str"),
        FieldSpec("node_from", "From node", "choice", choices=("",)),
        FieldSpec("node_to", "To node", "choice", choices=("",)),
        FieldSpec("kind", "Kind", "choice", choices=("duct", "loss")),
        FieldSpec("length", "Length", "float", quantity="length", minimum=0.0),
        FieldSpec("K_minor", "Minor-loss coefficient", "float", minimum=0.0),
        FieldSpec("stream", "Stream", "str", optional=True,
                  tooltip="Stream supplying area, hydraulic diameter and roughness."),
    ],
    category="flow",
    description="A branch of the flow network.",
)  # fmt: skip


# ----------------------------------------------------------------------------- addresses


def address(kind: str, obj: Any = None) -> str:
    """The address of an object of ``kind``.

    Objects built by a script need identities first (:func:`~thermalfea.model.identity.ensure_ids`;
    :func:`tree` and :func:`find` apply it).

    Parameters
    ----------
    kind : str
        A kind of the architecture contract.
    obj : Any
        The object (or its key). Settings kinds need none. For ``meshrule`` it is
        ``(table, selection)`` or ``("refinement", index)``.
    """
    if kind in ("mesh", "analysis", "initial", "model"):
        return f"{kind}:settings"
    if kind == "meshrule":
        table, key = obj
        return f"meshrule:{table}:{key}"
    if isinstance(obj, (str, int)):
        return f"{kind}:{obj}"
    attr = {"geometry": "id", "selection": "name", "material": "name", "node": "id",
            "branch": "id", "part": "uid", "load": "uid", "contact": "uid",
            "stream": "uid"}.get(kind)  # fmt: skip
    if attr is None:
        raise ModelError(f"unknown object kind {kind!r}")
    return f"{kind}:{getattr(obj, attr)}"


def _missing(where: str) -> ModelError:
    return ModelError(f"there is no object {where!r}; reload the model tree and select it again")


def find(model: Model, where: str) -> Any:
    """The object at address ``where``.

    Returns the dataclass (``model`` for ``model:settings``); for a mesh rule the size,
    division count, selection name or :class:`Refinement`.

    Raises
    ------
    ModelError
        If the address names nothing in ``model``.
    """
    ensure_ids(model)
    kind, _, key = str(where).partition(":")
    if where in SETTINGS_ADDRESSES:
        return {"mesh:settings": model.mesh_settings, "analysis:settings": model.solution,
                "initial:settings": model.initial_condition, "model:settings": model}[where]
    if kind == "selection" and key in model.selections:
        return model.selections[key]
    if kind == "material" and key in model.materials:
        return model.materials[key]
    net = model.network
    lists = {
        "geometry": (model.geometry, "id"),
        "part": (model.regions, "uid"),
        "load": (model.bcs, "uid"),
        "contact": (model.contacts, "uid"),
        "stream": (model.streams, "uid"),
        "node": (net.nodes if net else [], "id"),
        "branch": (net.branches if net else [], "id"),
    }
    if kind in lists:
        items, attr = lists[kind]
        for obj in items:
            if getattr(obj, attr) == key:
                return obj
    if kind == "meshrule":
        table, _, name = key.partition(":")
        mesh = model.mesh_settings
        if table in RULE_TABLES:
            values = getattr(mesh, table, None) or {}
            if name in values:
                return values[name]
        elif table == _STRUCTURED and name in mesh.structured_surfaces:
            return name
        elif table == _REFINEMENT and name.isdigit() and int(name) < len(mesh.refinements):
            return mesh.refinements[int(name)]
    raise _missing(where)


# ------------------------------------------------------------------------------- helpers


def _unresolved_map(unresolved: Sequence[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for entry in unresolved or ():
        where, _, name = str(entry).rpartition("/")
        if not where:
            where, name = name, ""
        out.setdefault(where, []).append(name)
    return out


def _plain(value: Any) -> Any:
    """JSON-ready copy of nested values (non-finite numbers become ``None``)."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (bool, str)) or value is None:
        return value
    if isinstance(value, (Constant, Table, Expression)):
        return _plain(dataclasses.asdict(value))
    if dataclasses.is_dataclass(value):
        return _plain(dataclasses.asdict(value))
    if isinstance(value, int):
        return int(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return number if math.isfinite(number) else None


def _number_text(value: float, quantity: str | None, units: UnitSettings) -> str:
    text = f"{tools.shown(value, quantity, units):.6g}"
    label = unit_label(quantity, units)
    return f"{text} {label}" if label else text


def _value_text(value: Any, quantity: str | None, units: UnitSettings) -> str:
    if value is None:
        return ""
    if isinstance(value, Table):
        return f"table({value.variable})"
    if isinstance(value, Expression):
        return value.text
    if isinstance(value, Constant):
        value = value.value
    return _number_text(value, quantity, units)


def _tags(model: Model, built: BuiltGeometry, name: str) -> list[int]:
    """Current tags of a selection; empty when unknown, stale or ambiguous."""
    selection = model.selections.get(name)
    if selection is None:
        return []
    report = built.selection_resolution.get(name)
    if report is not None:
        return [int(t) for t in report["tags"]] if report["state"] == "resolved" else []
    try:
        return [int(t) for t in resolve(selection, built)]
    except StaleSelectionError:
        return []


def _address_of_use(model: Model, where: tuple) -> str | None:
    """Contract address of a ``selection_users`` address tuple."""
    head = where[0]
    lists = {"regions": ("part", model.regions), "bcs": ("load", model.bcs),
             "contacts": ("contact", model.contacts), "streams": ("stream", model.streams)}
    if head in lists:
        kind, items = lists[head]
        return address(kind, items[where[1]])
    if head == "mesh_settings":
        return "mesh:settings"
    if head == "initial_condition":
        return "initial:settings"
    if head == "selections":
        return address("selection", where[1])
    return None


def _use_name(model: Model, use: Any) -> str:
    """The user's own name of an object that uses a selection, else the stored label."""
    where = _address_of_use(model, use.address)
    if where is None or where in SETTINGS_ADDRESSES:
        return use.label
    obj = find(model, where)
    return part_name(obj) if where.startswith("part:") else str(getattr(obj, "name", use.label))


def _op_ref_text(op: ops.GeometryOp, units: UnitSettings) -> str:
    def length(v: float) -> str:
        return f"{tools.shown(v, 'length', units):.4g}"

    lu = unit_label("length", units)
    if isinstance(op, ops.Rectangle):
        return f"rectangle {length(op.width)} × {length(op.height)} {lu}"
    if isinstance(op, ops.Circle):
        return f"circle r {length(op.radius)} {lu}"
    if isinstance(op, ops.Polygon):
        return f"polygon {len(op.vertices)} vertices"
    if isinstance(op, ops.Line):
        return f"line {op.p1} → {op.p2}"
    if isinstance(op, ops.Arc):
        return f"arc {op.p_start} → {op.p_end}"
    if isinstance(op, ops.Boolean):
        return f"{op.kind} {', '.join(op.objects)} / {', '.join(op.tools)}"
    if isinstance(op, ops.Transform):
        return f"{op.kind} {', '.join(op.targets)}"
    if isinstance(op, ops.ImportFile):
        return f"import {os.path.basename(op.path)}"
    if isinstance(op, ops.Point):
        return f"point ({length(op.x)}, {length(op.y)}) {lu}"
    if isinstance(op, ops.Spline):
        return f"spline {len(op.points)} points"
    if isinstance(op, ops.SurfaceFromCurves):
        return f"surface from {len(op.curves)} curves"
    if isinstance(op, ops.Delete):
        return f"delete {len(op.targets)}"
    return type(op).__name__.lower()


def _load_summary(obj: Any, units: UnitSettings) -> str:
    form = form_for(type(obj))
    parts = []
    for spec in form.fields:
        if spec.kind not in ("function", "float"):
            continue
        text = _value_text(getattr(obj, spec.name, None), spec.quantity, units)
        if text:
            parts.append(f"{_SYMBOLS.get(spec.name, spec.name)} {text}")
    out = form.title + (" · " + ", ".join(parts) if parts else "")
    if getattr(obj, "selection", ""):
        out += f" → {obj.selection}"
    if getattr(obj, "active", True) is False:
        out += " · suppressed"
    return out


def _material_summary(material: Material, units: UnitSettings) -> str:
    state = library.source_state(material)[0]
    if state == "custom":
        return f"k {_value_text(material.k, 'conductivity', units)} · custom"
    label = {"library": "library", "edited": "edited", "missing": "library entry not found"}
    return f"{material.source.entry} · {label[state]}"


def _action(name: str, reason: str = "") -> dict[str, Any]:
    return {"action": name, "enabled": not reason, "reason": reason}


def _actions(model: Model, where: str) -> list[dict[str, Any]]:
    """The actions of one object, with the reason of every disabled one."""
    kind, _, key = where.partition(":")
    if where in SETTINGS_ADDRESSES:
        return [_action("edit")]
    if kind == "meshrule":
        return [_action("edit"), _action("remove")]
    if kind == "geometry":
        users = dependents(model.geometry, key)
        return [
            _action("edit"),
            _action("rename"),
            _action("copy", "Geometry steps are not duplicated; use a Transform with copy."),
            _action("suppress", "Geometry steps cannot be suppressed."),
            _action("remove", f"Used by {', '.join(users)}; remove those first." if users else ""),
        ]
    if kind == "selection":
        reserved = ""
        if key == ALL_SELECTION:
            reserved = f"{ALL_SELECTION!r} is rebuilt from all surfaces."
        used = ", ".join(_use_name(model, u) for u in selection_users(model, key))
        return [
            _action("edit", reserved),
            _action("rename", reserved),
            _action("remove", reserved or (f"Used by {used}." if used else "")),
        ]
    if kind == "part":
        return [
            _action("edit"),
            _action("rename"),
            _action("copy", "A copy would assign the same surfaces twice; add a part instead."),
            _action("remove"),
        ]
    if kind == "load":
        return [_action(n) for n in ("edit", "rename", "copy", "suppress", "remove")]
    if kind == "node":
        used = [b.id for b in (model.network.branches if model.network else [])
                if key in (b.node_from, b.node_to)]  # fmt: skip
        return [
            _action("edit"),
            _action("rename"),
            _action("remove", f"Used by branch {', '.join(used)}." if used else ""),
        ]
    if kind == "branch":
        return [_action("edit"), _action("rename"), _action("remove")]
    return [_action(n) for n in ("edit", "rename", "copy", "remove")]


# --------------------------------------------------------------------------------- tree


def tree(
    model: Model,
    unresolved: Sequence[str] = (),
    found: Sequence[dict[str, Any]] | None = None,
    built: BuiltGeometry | None = None,
) -> dict[str, Any]:
    """The model tree.

    Parameters
    ----------
    model : Model
    unresolved : sequence of str
        ``"address/field"`` entries of the working draft.
    found : sequence of dict, optional
        Result of :func:`issues` with a built geometry; by default only the checks that
        need no geometry color the nodes.
    built : BuiltGeometry, optional
        The build whose selections decide whether a target has members.

    Returns
    -------
    dict
        ``name``, ``analysis`` and ``groups``; each node has ``key``, ``address``,
        ``label``, ``summary``, ``state``, ``children`` and ``actions``. For display, a node
        also has ``type`` (the engineering type, for its symbol), ``value`` (one short value),
        ``alias`` (readable form of an automatic name) and ``target`` ``{address, label, ok}``,
        ``ok`` being ``None`` before a build. ``stored`` is the entered value of a condition
        whose target is missing: it is kept and not applied.
    """
    ensure_ids(model)
    units = model.display_units
    missing = _unresolved_map(unresolved)
    if found is None:
        found = issues(model, None, unresolved)["issues"]
    worst: dict[str, str] = {}
    for issue in found:
        where = issue["address"]
        if where:
            state = issue["severity"]
            if _STATE_RANK[state] > _STATE_RANK[worst.get(where, "ok")]:
                worst[where] = state

    matched = words.resolutions(model, built) if built is not None else {}

    def target_of(kind: str, obj: Any) -> dict[str, Any] | None:
        if kind not in ("load", "contact", "part"):
            return None
        name = obj.selection
        known = name in model.selections
        ok = None if known and name not in matched else (
            known and matched[name]["state"] == "resolved")
        return {"address": address("selection", name) if known else None, "label": name,
                "ok": ok, "why": matched[name]["text"] if name in matched else
                ("" if known else "No selection is chosen")}  # fmt: skip

    def node(where: str, label: str, summary: str, value: str = "") -> dict[str, Any]:
        state = "unresolved" if where in missing else worst.get(where, "ok")
        obj = find(model, where)
        if getattr(obj, "active", True) is False:
            state = "suppressed"
        kind, _, key = where.partition(":")
        target, stored = target_of(kind, obj), value
        if where in missing:
            value = "Not entered"
        elif target and target["ok"] is False:
            value = "Missing target"
            state = "error" if state in ("ok", "warning") else state
        return {
            "key": where, "address": where, "label": label, "summary": summary,
            "state": state, "children": [], "actions": _actions(model, where),
            "type": words.type_of(kind, obj, key), "value": value, "target": target,
            "stored": stored if stored != value and where not in missing else None,
            "alias": words.alias(label) if kind in ("geometry", "selection") else None,
        }  # fmt: skip

    def group(
        key: str, label: str, children: list[dict[str, Any]], summary: str | None = None,
        add: str | None = "", **extra: Any,
    ) -> dict[str, Any]:  # fmt: skip
        states = [c["state"] for c in children if c["state"] in _STATE_RANK]
        return {
            "key": key, "address": None, "label": label,
            "summary": str(len(children)) if summary is None else summary,
            "state": max(states, key=_STATE_RANK.__getitem__, default="ok"),
            "children": children,
            "actions": [] if add is None else [_action("add", add)],
            **extra,
        }  # fmt: skip

    geometry = [node(address("geometry", op), op.id, _op_ref_text(op, units),
                     words.geometry_value(op, units))
                for op in model.geometry]  # fmt: skip
    selections = []
    for name in sorted(model.selections, key=lambda n: n == ALL_SELECTION):
        selection = model.selections[name]
        n = len(selection.tags)
        users = ", ".join(u.label for u in selection_users(model, name)) or "unused"
        word = entity_word(selection.dim, model, plural=n != 1)
        value = (matched[name]["text"] if name in matched
                 else words.count_text(n, selection.dim) if n else "Not evaluated")
        selections.append(node(address("selection", name), name, f"{n} {word} · {users}", value))
    parts = []
    for region in model.regions:
        text = region.material or "no material"
        if not region.selection:
            text += " · no selection"
        if model.analysis == "planar":
            known = "thickness" not in missing.get(address("part", region), ())
            depth = _number_text(region.thickness, "length", units) if known else "not entered"
            text += f" · t {depth}"
        value = region.material or "No material"
        if region.material and model.analysis == "planar":
            value = f"{words.number(region.thickness, 'length', units)} deep"
        parts.append(node(address("part", region), part_name(region), text, value))
    materials = [node(address("material", name), name, _material_summary(m, units),
                      words.material_value(m, units))
                 for name, m in model.materials.items()]  # fmt: skip
    loads = [node(address("load", bc), bc.name, _load_summary(bc, units),
                  words.load_value(bc, units)) for bc in model.bcs]
    contacts = [node(address("contact", c), c.name, _load_summary(c, units),
                     words.contact_value(c, units))
                for c in model.contacts]  # fmt: skip
    streams = [
        node(address("stream", s), s.name,
             f"{s.fluid or 'no fluid'} · {len(s.walls)} wall{'' if len(s.walls) == 1 else 's'}",
             words.stream_value(s, units))
        for s in model.streams
    ]
    net = model.network
    nodes = []
    for item in net.nodes if net else []:
        text = [
            f"{label} {_number_text(value, quantity, units)}"
            for label, value, quantity in (("p", item.pressure, "pressure"),
                                           ("inflow", item.inflow, "mass_flow"))
            if value is not None
        ]  # fmt: skip
        value = (words.number(item.pressure, "pressure", units) if item.pressure is not None
                 else words.number(item.inflow, "mass_flow", units) if item.inflow is not None
                 else "Junction")
        nodes.append(node(address("node", item), item.id, ", ".join(text) or "junction", value))
    branches = [
        node(address("branch", b), b.id, f"{b.node_from} → {b.node_to} · {b.kind}",
             words.branch_value(b))
        for b in (net.branches if net else [])
    ]
    flow = [
        group("streams", "Streams", streams),
        group("nodes", "Nodes", nodes),
        group("branches", "Branches", branches),
    ]

    mesh = model.mesh_settings
    kind = {("tri", 1): "T3", ("tri", 2): "T6", ("quad", 1): "Q4", ("quad", 2): "Q8"}
    mesh_text = (f"{kind[(mesh.element_shape, mesh.order)]} · "
                 f"{_number_text(mesh.global_size, 'length', units)}")  # fmt: skip
    rules = []
    for table in RULE_TABLES:
        for name, value in (getattr(mesh, table, None) or {}).items():
            divisions = table == "curve_divisions"
            text = f"{value} divisions" if divisions else _number_text(value, "length", units)
            rules.append(node(address("meshrule", (table, name)), name, text, text))
    for name in mesh.structured_surfaces:
        rules.append(node(address("meshrule", (_STRUCTURED, name)), name, "structured",
                          "Mapped"))
    for i, ref in enumerate(mesh.refinements):
        text = (f"{_number_text(ref.size_min, 'length', units)} to "
                f"{_number_text(ref.size_max, 'length', units)}")  # fmt: skip
        rules.append(node(address("meshrule", (_REFINEMENT, i)), f"Refine {ref.selection}", text,
                          text))
    mesh_children = [node("mesh:settings", "Target size", mesh_text,
                          words.number(mesh.global_size, "length", units)),
                     group("meshrules", "Rules", rules)]  # fmt: skip

    s = model.solution
    kind_text = "steady" if s.kind == "steady" else (
        f"transient 0–{_number_text(s.end_time, 'time', units)}"
    )
    ic = model.initial_condition
    ic_text = ic.kind.replace("_", " ")
    if ic.kind == "uniform":
        ic_text += f" {_value_text(ic.value, 'temperature', units)}"
    analysis = [
        node("analysis:settings", "Analysis", f"{model.analysis} · {kind_text}",
             kind_text[:1].upper() + kind_text[1:]),
        node("initial:settings", "Initial state", ic_text, ic_text[:1].upper() + ic_text[1:]),
        node("model:settings", "Model and units", f"{model.name} · "
             f"{unit_label('length', units)}, {unit_label('temperature', units)}",
             f"{unit_label('length', units)}, {unit_label('temperature', units)}"),
        {"key": "solution", "address": None, "label": "Solution",
         "summary": "Results belong to verified runs", "state": "ok", "children": [],
         "actions": []},
    ]  # fmt: skip
    load_kinds = [{"type": tag, "label": form_for(registry.bc_info(tag).cls).title}
                  for tag in registry.bc_tags()]  # fmt: skip
    groups = [
        group("geometry", "Geometry", geometry),
        group("selections", "Selections", selections),
        group("parts", "Parts", parts),
        group("materials", "Materials", materials),
        group("loads", "Loads and boundary conditions", loads, add_kinds=load_kinds),
        group("contacts", "Contacts", contacts),
        group("flow", "Flow", flow, add=None,
              summary=f"{len(streams)} stream{'' if len(streams) == 1 else 's'}"),
        group("mesh", "Mesh", mesh_children, summary=mesh_text, add=None),
        group("analysis", "Analysis", analysis, summary=kind_text, add=None),
    ]
    return {"name": model.name, "analysis": model.analysis, "groups": groups}


# -------------------------------------------------------------------------- properties


def _form_and_object(model: Model, where: str) -> tuple[FormSpec, Any]:
    """The form and the dataclass (or dict of values) shown for an address."""
    obj = find(model, where)
    kind, _, key = where.partition(":")
    if kind == "node":
        return _NODE_FORM, obj
    if kind == "branch":
        return _BRANCH_FORM, obj
    if kind == "model":
        fields = [FieldSpec("name", "Model name", "str"),
                  FieldSpec("units", "Display units", "dict"),
                  FieldSpec("strict", "Strict engineering checks", "bool")]  # fmt: skip
        values = {"name": model.name, "units": None, "strict": model.strict}
        return FormSpec("Model", fields, "settings", "Name and display units."), values
    if kind == "selection":
        fields = [
            FieldSpec("name", "Name", "str"),
            FieldSpec("dim", "Dimension", "int"),
            FieldSpec("tags", "Entities", "float_list"),
            FieldSpec("fingerprints", "Geometric signatures", "float_list"),
            FieldSpec("uid", "Identifier", "str"),
            FieldSpec("recipe", "Selection rule", "dict"),
            FieldSpec("expectations", "Expectations", "dict"),
        ]
        return FormSpec("Selection", fields, "selection", "A named set of entities."), obj
    if kind == "meshrule":
        table, _, name = key.partition(":")
        if table == _REFINEMENT:
            specs = [FieldSpec("selection", "Boundary or point", "selection",
                               selection_dims=(0, 1))]  # fmt: skip
            specs += [
                FieldSpec(n, label, "float", quantity="length", minimum=0.0)
                for n, label in (("size_min", "Smallest size"), ("size_max", "Largest size"),
                                 ("dist_min", "Inner distance"), ("dist_max", "Outer distance"))
            ]
            return FormSpec("Mesh refinement", specs, "mesh"), obj
        dim = 2 if table == _STRUCTURED else RULE_TABLES[table]
        specs = [FieldSpec("selection", "Selection", "selection", selection_dims=(dim,))]
        values: dict[str, Any] = {"selection": name}
        if table == "curve_divisions":
            specs.append(FieldSpec("divisions", "Divisions", "int", minimum=1.0))
            values["divisions"] = obj
        elif table != _STRUCTURED:
            specs.append(FieldSpec("size", "Element size", "float", quantity="length",
                                   minimum=0.0))  # fmt: skip
            values["size"] = obj
        return FormSpec("Mesh rule", specs, "mesh"), values
    return form_for(type(obj)), obj


def _extra_spec(name: str, value: Any) -> FieldSpec:
    """Form entry of a dataclass field that the registered form does not list."""
    labels = {
        "name": "Name", "active": "Active", "uid": "Identifier", "id": "Identifier",
        "part_id": "Owning part", "phase_change": "Phase change", "source": "Library source",
        "sides": "Declared parts", "legacy": "Legacy contact", "refinements": "Refinements",
        "part_sizes": "Part sizes", "fluid": "Fluid",
    }  # fmt: skip
    label = labels.get(name, name.replace("_", " ").capitalize())
    if name == "part_sizes":
        return FieldSpec(name, label, "dict", quantity="length",
                         tooltip="Surface selection and element size.")  # fmt: skip
    kind = "bool" if isinstance(value, bool) else "str"
    if isinstance(value, list):
        kind = "str_list"
    return FieldSpec(name, label, kind, optional=value is None)


def _field_specs(form: FormSpec, obj: Any) -> list[FieldSpec]:
    specs = {f.name: f for f in form.fields}
    names = list(specs)
    if dataclasses.is_dataclass(obj):
        own = [f.name for f in dataclasses.fields(obj) if f.init and not f.name.startswith("_")]
        if isinstance(obj, MeshSettings) and "part_sizes" not in own:
            own.append("part_sizes")
        names = [n for n in ("id", "name", "active") if n in own and n not in specs] + names
        names += [n for n in own if n not in names]
    return [specs.get(n) or _extra_spec(n, getattr(obj, n, None)) for n in names]


def _function_value(
    fn: Function, quantity: str | None, units: UnitSettings
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A function as (display value, SI value)."""
    si_unit = si_label(quantity) if quantity else ""
    unit = units.unit(quantity) if quantity else ""
    if isinstance(fn, Constant):
        return ({"mode": "constant", "value": tools.shown(fn.value, quantity, units),
                 "unit": unit},
                {"mode": "constant", "value": fn.value, "unit": si_unit})  # fmt: skip
    if isinstance(fn, Expression):
        out = {"mode": "expression", "expression": fn.text, "unit": si_unit}
        return out, out
    x_quantity = "time" if fn.variable == "t" else "temperature"

    def table(shown_units: UnitSettings, x_unit: str, y_unit: str) -> dict[str, Any]:
        return {
            "mode": "table", "variable": fn.variable, "extrapolate": fn.extrapolate,
            "x": [tools.shown(v, x_quantity, shown_units) for v in fn.xs],
            "y": [tools.shown(v, quantity, shown_units) for v in fn.ys],
            "x_unit": x_unit, "unit": y_unit,
        }  # fmt: skip

    return (table(units, units.unit(x_quantity), unit),
            table(UnitSettings(), si_label(x_quantity), si_unit))  # fmt: skip


def _display(spec: FieldSpec, value: Any, units: UnitSettings) -> tuple[Any, Any]:
    """A stored value as (display value, SI value)."""
    q = spec.quantity
    if value is None:
        return None, None
    if isinstance(value, (Constant, Table, Expression)):
        return _function_value(value, q, units)
    if q is None:
        plain = _plain(value)
        return plain, plain
    if spec.kind == "dict":
        return ({k: tools.shown(v, q, units) for k, v in value.items()}, _plain(value))
    if spec.kind == "float_list":
        return ([tools.shown(v, q, units) for v in value], _plain(value))
    if spec.kind == "xy_list":
        return ([[tools.shown(x, q, units), tools.shown(y, q, units)] for x, y in value],
                _plain(value))
    return tools.shown(value, q, units), float(value)


def _default(obj: Any, name: str) -> tuple[bool, Any]:
    if not dataclasses.is_dataclass(obj):
        return False, None
    if name == "part_sizes":
        return True, {}
    for f in dataclasses.fields(obj):
        if f.name != name:
            continue
        if f.default is not dataclasses.MISSING:
            return True, f.default
        if f.default_factory is not dataclasses.MISSING:
            return True, f.default_factory()
    return False, None


def _selection_choices(model: Model, dims: tuple[int, ...] | None) -> list[dict[str, Any]]:
    return [{"value": name, "label": name} for name, s in model.selections.items()
            if dims is None or s.dim in dims]  # fmt: skip


def _named(values: Sequence[str]) -> list[dict[str, Any]]:
    return [{"value": v, "label": v} for v in values]


def _geometry_choices(model: Model, op: ops.GeometryOp, name: str) -> list[dict[str, Any]] | None:
    for (cls, field), allowed in REF_RULES.items():
        if isinstance(op, cls) and field == name:
            index = next(i for i, other in enumerate(model.geometry) if other.id == op.id)
            return _named(candidate_ids(model.geometry[:index], allowed))
    return None


def _choices(model: Model, obj: Any, spec: FieldSpec) -> list[dict[str, Any]] | None:
    name = spec.name
    if spec.kind in ("selection", "selection_list"):
        return _selection_choices(model, spec.selection_dims)
    if isinstance(obj, ops.GeometryOp):
        found = _geometry_choices(model, obj, name)
        if found is not None:
            return found
    if name == "material":
        return _named(list(model.materials))
    if name == "fluid":
        return _named(library.fluid_names())
    if name == "correlation":
        return [
            {"value": c["id"], "label": c["title"]}
            for c in tools.correlations()["correlations"] if c["boundary_condition"]
        ]  # fmt: skip
    if isinstance(obj, NetBranch):
        if name in ("node_from", "node_to"):
            return _named([n.id for n in model.network.nodes])
        if name == "stream":
            return [{"value": None, "label": "(none)"}, *_named([s.name for s in model.streams])]
    if spec.choices:
        texts = _CHOICE_TEXTS.get(name, {})
        return [
            {"value": v, "label": texts.get(v, "(none)" if v is None else str(v))}
            for v in spec.choices
        ]
    return None


def _visibility(model: Model, obj: Any, name: str) -> list[dict[str, Any]]:
    """Conditions (all must hold) under which a field applies."""

    def on(field: str, values: Sequence[Any], where: str | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {"field": field, "in": list(values)}
        if where:
            out["address"] = where
        return out

    out: list[dict[str, Any]] = []
    cls = type(obj).__name__
    if cls == "SolutionSettings":
        if name in TRANSIENT_ONLY_FIELDS:
            out.append(on("kind", ["transient"]))
        if name == OUTPUT_EVERY_FIELD:
            out.append(on("output", ["every_n"]))
        if name == OUTPUT_TIMES_FIELD:
            out.append(on("output", ["times"]))
    elif cls == "InitialCondition":
        kinds = {"value": ["uniform", "expression"], "per_region": ["per_region"],
                 "results_path": ["from_results"]}  # fmt: skip
        if name in kinds:
            out.append(on("kind", kinds[name]))
    elif cls == "Stream":
        if name == "diameter_ratio":
            out.append(on("cross_section", ["annulus_inner", "annulus_outer"]))
        if name == "path":
            out.append(on("mode", ["in_plane"]))
    elif cls == "RegionAssignment":
        if name == "thickness":
            out.append(on("analysis", ["planar"], "analysis:settings"))
        if name == "material_angle" and obj.material in model.materials:
            out.append(on("orthotropic", [True], address("material", obj.material)))
    elif cls == "Material" and name == "k2":
        out.append(on("orthotropic", [True]))
    elif cls == "CorrelationConvection":
        all_ids = tools.correlations()["correlations"]
        ids = {c["id"]: c for c in all_ids if c["boundary_condition"]}
        if name == "velocity":
            out.append(on("correlation", [i for i, c in ids.items() if c["kind"] == "forced"]))
        elif name == "face_direction":
            out.append(on("correlation", [i for i in ids
                                          if i.startswith("hplate") or i == "inclined_natural"]))
        elif name == "char_length":
            out.append(on("correlation", [i for i in ids if i not in (
                "power_law", "slot_jet", "round_jet", "plate_forced_local")]))  # fmt: skip
        elif name == "fluid":
            out.append(on("correlation", [i for i, c in ids.items() if c["needs_fluid"]]))
        elif name == "params":
            out.append(on("correlation", list(tools.CORRELATION_PARAMS)))
    return out


def _holds(model: Model, obj: Any, condition: dict[str, Any]) -> bool:
    where, name = condition.get("address"), condition["field"]
    target = find(model, where) if where else obj
    if where == "analysis:settings" and name == "analysis":
        return model.analysis in condition["in"]
    value = getattr(target, name, None)
    # a load without a correlation yet shows every field
    if name == "correlation" and not value:
        return True
    return value in condition["in"]


def _param_entries(
    model: Model, obj: Any, value: dict[str, float], units: UnitSettings
) -> list[dict[str, Any]]:
    """One entry per key of a ``params`` mapping, with its unit."""
    if isinstance(obj, ops.Transform):
        required = [k for k, _ in TRANSFORM_PARAMS[obj.kind]]
        optional: list[str] = []
        meta = {k: (label.split(" [")[0], None if k == "factor" else
                    ("angle" if k == "angle" else "length"), "") for k, label in
                TRANSFORM_PARAMS[obj.kind]}  # fmt: skip
    else:
        req, opt = tools.CORRELATION_PARAMS.get(obj.correlation, ((), ()))
        required, optional, meta = list(req), list(opt), tools.PARAM_META
    out = []
    for key in [*required, *optional, *(k for k in value if k not in (*required, *optional))]:
        label, quantity, fixed = meta.get(key, (key, None, ""))
        si = value.get(key)
        out.append({
            "key": key, "label": label, "required": key in required,
            "quantity": quantity,
            "unit": units.unit(quantity) if quantity else fixed,
            "unit_label": unit_label(quantity, units) if quantity else fixed,
            "value": None if si is None else tools.shown(si, quantity, units),
            "si": None if si is None else float(si),
        })  # fmt: skip
    return out


def _field(
    model: Model, obj: Any, spec: FieldSpec, units: UnitSettings, missing: list[str]
) -> dict[str, Any]:
    name = spec.name
    if isinstance(obj, dict):
        value = obj.get(name)
    elif name == "part_sizes":
        value = getattr(obj, name, {})
    else:
        value = getattr(obj, name)
    info = tools.unit_info(spec.quantity, units)
    shown_value, si = _display(spec, value, units)
    out: dict[str, Any] = {
        "name": name,
        "label": spec.label,
        "kind": spec.kind,
        **info,
        "value": shown_value,
        "si": si,
        "choices": None,
        "optional": spec.optional,
        "tooltip": spec.tooltip,
        "advanced": name in _ADVANCED,
        "read_only": name in _READ_ONLY,
        "empty_text": _EMPTY_TEXTS.get(name, ""),
        "unresolved": name in missing,
    }
    if out["unresolved"]:
        out["value"] = out["si"] = None
    for key in ("minimum", "maximum"):
        limit = getattr(spec, key)
        out[key] = None if limit is None else tools.shown(limit, spec.quantity, units)
        out[f"{key}_si"] = limit
    has_default, default = _default(obj, name)
    out["has_default"] = has_default
    out["default"] = _display(spec, default, units)[0] if has_default else None
    choices = _choices(model, obj, spec)
    if choices is not None:
        out["choices"] = choices
        if spec.kind == "str":
            out["kind"] = "choice"
    if spec.kind == "function":
        variables = _VARIABLE_LIMITS.get((type(obj).__name__, name), spec.variables)
        out["variables"] = list(variables or _ALL_VARIABLES)
        modes = ["constant", "expression"]
        if {"t", "T"} & set(out["variables"]):
            modes.append("table")
        out["modes"] = modes
        out["si_unit"] = si_label(spec.quantity) if spec.quantity else ""
    conditions = _visibility(model, obj, name)
    out["visible_when"] = conditions
    out["visible"] = all(_holds(model, obj, c) for c in conditions)
    return out


def _special_fields(
    model: Model, obj: Any, where: str, fields: list[dict[str, Any]], units: UnitSettings
) -> None:
    """Add the structured editors that no form kind describes."""
    by_name = {f["name"]: f for f in fields}
    if where == "analysis:settings":
        analysis = FieldSpec("analysis", "Geometry type", "choice",
                             choices=("planar", "axisymmetric"))  # fmt: skip
        fields.insert(0, _field(model, {"analysis": model.analysis}, analysis, units, []))
        by_name["theta"]["suggestions"] = [
            {"value": 1.0, "label": "Backward Euler (θ = 1)"},
            {"value": 2.0 / 3.0, "label": "Galerkin (θ = 2/3)"},
            {"value": 0.5, "label": "Crank-Nicolson (θ = 1/2)"},
        ]
    if "units" in by_name and where == "model:settings":
        info = tools.units_info(model.display_units)
        by_name["units"].update(
            kind="units", value=info["current"], si=None, quantities=info["quantities"],
            presets=list(PRESETS), preset=info["preset"],
            custom_overrides=info["custom_overrides"],
        )  # fmt: skip
    if "params" in by_name:
        entries = _param_entries(model, obj, obj.params, units)
        by_name["params"]["entries"] = entries
    if isinstance(obj, Material):
        flag = FieldSpec("orthotropic", "Directional (orthotropic)", "bool")
        entry = _field(model, {"orthotropic": obj.orthotropic}, flag, units, [])
        entry["virtual"] = True
        index = next(i for i, f in enumerate(fields) if f["name"] == "k2")
        fields.insert(index, entry)
        pc = obj.phase_change
        temperature = tools.unit_info("temperature", units)
        by_name["phase_change"].update(
            kind="object", read_only=True, optional=True,
            value=None if pc is None else {
                "T_sol": tools.shown(pc.T_sol, "temperature", units),
                "T_liq": tools.shown(pc.T_liq, "temperature", units),
                "latent_heat_J_per_kg": pc.latent_heat,
                "unit": temperature["unit"],
            },
            tooltip="Phase change cannot be solved in this version.",
        )  # fmt: skip
        by_name["source"].update(kind="object")
    if "refinements" in by_name:
        by_name["refinements"].update(
            kind="table",
            columns=["selection", "size_min", "size_max", "dist_min", "dist_max"],
            **tools.unit_info("length", units),
            value=[
                {"selection": r.selection,
                 **{n: tools.shown(getattr(r, n), "length", units)
                    for n in ("size_min", "size_max", "dist_min", "dist_max")}}
                for r in obj.refinements
            ],
            si=_plain(obj.refinements), default=[],
        )  # fmt: skip
    if "per_region" in by_name:
        by_name["per_region"]["choices"] = _named([r.selection for r in model.regions])


def _consumers(model: Model, where: str) -> list[dict[str, Any]]:
    kind, _, key = where.partition(":")
    out: list[dict[str, Any]] = []

    def add(target: str | None, label: str) -> None:
        entry = {"address": target, "label": label}
        if entry not in out:
            out.append(entry)

    if kind == "selection":
        for use in selection_users(model, key):
            add(_address_of_use(model, use.address), use.label)
    elif kind == "part":
        for use in selection_users(model, find(model, where).selection):
            target = _address_of_use(model, use.address)
            if target != where:
                add(target, use.label)
    elif kind == "material":
        for region in model.regions:
            if region.material == key:
                add(address("part", region), f"part {part_name(region)}")
    elif kind == "geometry":
        for other in dependents(model.geometry, key):
            add(address("geometry", other), f"geometry {other}")
    elif kind == "stream":
        name = find(model, where).name
        for branch in model.network.branches if model.network else []:
            if branch.stream == name:
                add(address("branch", branch), f"branch {branch.id}")
    elif kind == "node":
        for branch in model.network.branches if model.network else []:
            if key in (branch.node_from, branch.node_to):
                add(address("branch", branch), f"branch {branch.id}")
    return out


def _source(model: Model, obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, Material):
        return None
    state, _, differing = library.source_state(obj)
    out: dict[str, Any] = {"state": state, "differing": differing, "library": None,
                           "entry": None, "reference": None}  # fmt: skip
    if obj.source is not None:
        out.update(library=obj.source.library, entry=obj.source.entry)
        if obj.source.library == "builtin":
            out["reference"] = tools.builtin_reference(obj.source.entry)
    return out


def properties(
    model: Model,
    where: str,
    units: UnitSettings | None = None,
    unresolved: Sequence[str] = (),
) -> dict[str, Any]:
    """Editable fields of one object, derived from the native form specifications.

    Parameters
    ----------
    model : Model
    where : str
        Object address.
    units : UnitSettings, optional
        Display units; the model's by default.
    unresolved : sequence of str
        ``"address/field"`` entries of the working draft.
    """
    units = units or model.display_units
    form, obj = _form_and_object(model, where)
    missing = _unresolved_map(unresolved).get(where, [])
    fields = [_field(model, obj, spec, units, missing) for spec in _field_specs(form, obj)]
    _special_fields(model, obj, where, fields, units)
    if where in SETTINGS_ADDRESSES:
        label = form.title
    elif not isinstance(obj, dict):
        label = str(getattr(obj, "name", "") or getattr(obj, "id", "") or form.title)
        if where.startswith("part:"):
            label = part_name(obj)
    else:
        label = str(obj.get("selection", form.title))
    out = {
        "address": where,
        "kind": where.partition(":")[0],
        "type": _OP_WORDS.get(type(obj)),
        "title": form.title,
        "label": label,
        "description": form.description,
        "fields": fields,
        "unresolved": missing,
        "consumers": _consumers(model, where),
        "source": _source(model, obj),
        "actions": _actions(model, where),
    }
    kind, _, key = where.partition(":")
    if kind == "load":
        out["type"] = registry.tag_of(registry.BC_FAMILY, type(obj))
        out["meaning"] = words.load_meaning(obj)
    if kind == "selection":
        out["selection"] = words.selection_words(model, key, units)
    out["alias"] = words.alias(label) if kind in ("geometry", "selection") else None
    return out


def touched(before: Model, after: Model) -> list[str]:
    """Addresses of the objects of ``after`` that are new or differ physically from ``before``.

    The comparison is that of :func:`thermalfea.model.compare.normalised`, object by object, so
    names, cached members and other presentation data do not count.
    """

    for model in (before, after):
        ensure_ids(model)

    def rows(model: Model, data: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        lists = (("geometry", "geometry", model.geometry), ("load", "bcs", model.bcs),
                 ("contact", "contacts", model.contacts), ("stream", "streams", model.streams),
                 ("part", "regions", model.regions))  # fmt: skip
        for kind, key, objects in lists:
            for obj, record in zip(objects, data.get(key) or [], strict=False):
                out[address(kind, obj)] = record
        for kind, key in (("selection", "selections"), ("material", "materials")):
            for name, record in (data.get(key) or {}).items():
                out[address(kind, name)] = record
        out["mesh:settings"] = data.get("mesh_settings")
        return out

    was, now = normalised_pair(to_json(before), to_json(after))
    old, new = rows(before, was), rows(after, now)
    return [where for where, record in new.items() if old.get(where) != record]


def rule_changes(before: Model, after: Model, where: Sequence[str],
                 drawn: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """The new and redefined selections among ``where`` in words, for the review of a draft.

    The words are those of the Selection pane (:func:`native_words.selection_words`), in the
    display units of ``after``. ``drawn`` is the resolver's word on the current members.
    """
    rows = []
    for address_ in where:
        kind, _, name = address_.partition(":")
        if kind == "selection" and name in after.selections:
            rows.append({
                "selection": name, "address": address_,
                "before": words.selection_words(before, name, after.display_units)
                if name in before.selections else None,
                "after": words.selection_words(after, name, after.display_units),
                "matches": ((drawn or {}).get(name) or {}).get("text"),
            })  # fmt: skip
    return rows


# ------------------------------------------------------------------------------- drawing


def _sign(bc: Any) -> int | None:
    """Direction of a prescribed heat input: 1 into the body, -1 out, ``None`` not fixed."""
    for name in ("q", "P", "Q"):
        value = getattr(bc, name, None)
        if value is not None:
            return int(math.copysign(1, value.value)) if (
                isinstance(value, Constant) and value.value) else None
    return None


def _level(bc: Any) -> float | None:
    """A constant prescribed temperature [K], for the relative warm and cool cue."""
    value = getattr(bc, "T", None)
    return float(value.value) if isinstance(value, Constant) else None


def drawing(model: Model, built: BuiltGeometry) -> dict[str, Any]:
    """Canvas data of the built geometry (the contract of docs/3c/architecture.md).

    Besides the contract keys, ``paths`` holds the stream paths ``{"object", "label",
    "points"}`` [m], ``selections`` the resolver's word on every selection and ``parts`` the
    material and depth of each part. A symbol also has ``name``, ``value``, ``sign`` and
    ``level`` (a constant prescribed temperature [K]).
    """
    ensure_ids(model)
    order = {op.id: i for i, op in enumerate(model.geometry)}
    owners: dict[tuple[int, int], list[str]] = {}
    for op_id in sorted(built.op_entities, key=lambda k: order.get(k, len(order))):
        for dim, tag in built.op_entities[op_id]:
            owners.setdefault((int(dim), int(tag)), []).append(op_id)

    def ops_of(dim: int, tag: int) -> list[str]:
        found = owners.get((dim, tag), [])
        if not found and dim == 1:
            found = [o for s in built.curve_surfaces.get(tag, []) for o in ops_of(2, s)]
        if not found and dim == 0:
            found = [o for c in built.point_curves.get(tag, []) for o in ops_of(1, c)]
        return list(dict.fromkeys(found))

    part_of: dict[int, str] = {}
    for region in model.regions:
        for tag in _tags(model, built, region.selection):
            part_of.setdefault(tag, address("part", region))
    points = [{"tag": int(t), "x": float(fp.center[0]), "y": float(fp.center[1]),
               "ops": ops_of(0, t)} for t, fp in sorted(built.points.items())]  # fmt: skip
    curves = []
    for tag, fp in sorted(built.curves.items()):
        poly = built.curve_polylines.get(tag)
        parents = [int(s) for s in built.curve_surfaces.get(tag, [])]
        curves.append({
            "tag": int(tag),
            "points": [] if poly is None else [[float(p[0]), float(p[1])] for p in poly],
            "length_m": float(fp.measure),
            "surfaces": parents,
            "exterior": len(parents) == 1,
            "ops": ops_of(1, tag),
        })  # fmt: skip
    loops = surface_loops(built)
    surfaces = [{
        "tag": int(tag), "loops": loops.get(int(tag), []),
        "center_m": [float(fp.center[0]), float(fp.center[1])],
        "area_m2": float(fp.measure), "part": part_of.get(int(tag)), "ops": ops_of(2, tag),
    } for tag, fp in sorted(built.surfaces.items())]  # fmt: skip

    entities: dict[str, dict[str, Any]] = {}

    def put(where: str, dim: int, tags: Sequence[int]) -> None:
        if tags:
            entities[where] = {"dim": dim, "tags": sorted({int(t) for t in tags})}

    for op in model.geometry:
        owned = built.op_entities.get(op.id, [])
        if owned:
            top = max(int(d) for d, _ in owned)
            put(address("geometry", op), top, [t for d, t in owned if d == top])
    for name, selection in model.selections.items():
        put(address("selection", name), selection.dim, _tags(model, built, name))
    for region in model.regions:
        put(address("part", region), 2, _tags(model, built, region.selection))
    for name in model.materials:
        put(address("material", name), 2,
            [t for r in model.regions if r.material == name
             for t in _tags(model, built, r.selection)])  # fmt: skip

    symbols: list[dict[str, Any]] = []
    units = model.display_units

    def symbol(where: str, kind: str, dim: int, tags: list[int], label: str,
               active: bool = True, **shown: Any) -> None:  # fmt: skip
        if tags:
            symbols.append({"object": where, "kind": kind, "dim": dim, "tags": tags,
                            "label": label, "active": active, **shown})  # fmt: skip

    for bc in model.bcs:
        selection = model.selections.get(bc.selection)
        if selection is None:
            continue
        where, tags = address("load", bc), _tags(model, built, bc.selection)
        put(where, selection.dim, tags)
        symbol(where, registry.tag_of(registry.BC_FAMILY, type(bc)), selection.dim, tags,
               f"{bc.name}: {_load_summary(bc, units)}", bc.active, name=bc.name,
               value=words.load_value(bc, units), sign=_sign(bc),
               level=_level(bc))  # fmt: skip
    for contact in model.contacts:
        where, tags = address("contact", contact), _tags(model, built, contact.selection)
        put(where, 1, tags)
        symbol(where, "contact", 1, tags, f"{contact.name}: {_load_summary(contact, units)}",
               name=contact.name, value=words.contact_value(contact, units))
    paths = []
    for stream in model.streams:
        where = address("stream", stream)
        tags = sorted({t for wall in stream.walls for t in _tags(model, built, wall)})
        put(where, 1, tags)
        symbol(where, "stream", 1, tags, stream.name, name=stream.name,
               value=words.stream_value(stream, units))
        if stream.path:
            paths.append({"object": where, "label": stream.name,
                          "points": [[float(x), float(y)] for x, y in stream.path]})  # fmt: skip
    mesh = model.mesh_settings
    for table, dim in RULE_TABLES.items():
        for name in getattr(mesh, table, None) or {}:
            put(address("meshrule", (table, name)), dim, _tags(model, built, name))
    for name in mesh.structured_surfaces:
        put(address("meshrule", (_STRUCTURED, name)), 2, _tags(model, built, name))
    for i, ref in enumerate(mesh.refinements):
        selection = model.selections.get(ref.selection)
        if selection is not None:
            put(address("meshrule", (_REFINEMENT, i)), selection.dim,
                _tags(model, built, ref.selection))  # fmt: skip

    construction = [{
        "object": f"geometry:{c.op_id}", "kind": "point" if c.dim == 0 else "curve",
        "points": [[float(p[0]), float(p[1])] for p in c.line],
        "length_m": float(c.length) if c.dim else None,
    } for c in built.construction]  # fmt: skip
    xy = [p for c in curves for p in c["points"]] + [[p["x"], p["y"]] for p in points] \
        + [p for c in construction for p in c["points"]]
    if xy:
        bbox = [min(p[0] for p in xy), min(p[1] for p in xy),
                max(p[0] for p in xy), max(p[1] for p in xy)]  # fmt: skip
    else:
        bbox = [float(built.bbox[i]) for i in (0, 1, 3, 4)]
    return {
        "bbox_m": bbox, "axisymmetric": model.axisymmetric, "points": points,
        "curves": curves, "surfaces": surfaces, "entities": entities, "symbols": symbols,
        "paths": paths, "construction": construction,
        "selections": words.resolutions(model, built),
        "parts": [{"object": address("part", r), "name": part_name(r), "material": r.material,
                   "value": words.material_value(model.materials[r.material], units)
                   if r.material in model.materials else "",
                   "depth": None if model.axisymmetric else
                   words.number(r.thickness, "length", units)}
                  for r in model.regions],
    }  # fmt: skip


# -------------------------------------------------------------------------------- issues


_REMEDIES = {
    "unresolved-input": "Enter the value in the object's properties.",
    "stale-selection": "Select the entities of this selection again.",
    "unknown-selection": "Choose an existing selection.",
    "wrong-selection": "Choose a selection of the required dimension.",
    "empty-selection": "Add entities to the selection or choose another one.",
    "missing-material": "Add the material or choose another one for the part.",
    "no-region": "Add a part that assigns a material to this surface.",
    "multiple-regions": "Keep the surface in one part only.",
    "bad-thickness": "Enter a positive thickness.",
    "missing-fluid": "Choose a library fluid.",
    "no-temperature-reference": "Add a fixed temperature, convection, radiation or a stream.",
    "double-fixed-temperature": "Keep one fixed temperature on the boundary.",
    "duplicate-name": "Rename one of the objects.",
    "bad-conductivity": "Enter a positive conductivity.",
    "bad-capacity": "Enter positive density and specific heat.",
    "bad-end-time": "Enter an end time greater than zero.",
    "bad-time-step": "Correct the time-step settings.",
    "bad-tolerance": "Enter a positive tolerance.",
    "negative-radius": "Move the geometry to x >= 0.",
    "not-implemented": "Remove the unsupported feature.",
}
_GROUP_OF_KIND = {
    "geometry": "geometry", "selection": "selections", "part": "parts",
    "material": "materials", "load": "loads", "contact": "contacts", "stream": "flow",
    "node": "flow", "branch": "flow", "mesh": "mesh", "meshrule": "mesh",
    "analysis": "analysis", "initial": "analysis", "model": "analysis",
}  # fmt: skip
_ISSUE_GROUP = {
    "region": "parts", "part": "parts", "bc": "loads", "boundary condition": "loads",
    "boundary": "loads", "interface": "contacts", "network": "flow", "solution": "analysis",
    "enclosure": "loads",
}  # fmt: skip


def _named_uid(items: Sequence[Any], kind: str, name: str) -> str | None:
    return next((address(kind, o) for o in items if o.name == name), None)


def _issue_address(model: Model, kind: str, name: str, code: str) -> str | None:
    if kind in ("bc", "boundary condition"):
        return _named_uid(model.bcs, "load", name)
    if kind == "stream":
        return _named_uid(model.streams, "stream", name)
    if kind == "contact":
        return _named_uid(model.contacts, "contact", name)
    if kind == "material" and name in model.materials:
        return address("material", name)
    if kind == "region" and code != "no-region":
        for region in model.regions:
            if region.selection == name:
                return address("part", region)
    if kind == "part":
        for part in model.parts:
            if part.name != name:
                continue
            for region in model.regions:
                if region.part_id == part.uid:
                    return address("part", region)
            for selection in part.selections:
                if selection in model.selections:
                    return address("selection", selection)
    if kind == "selection" and name in model.selections:
        return address("selection", name)
    if kind == "mesh":
        return "mesh:settings"
    if kind == "solution":
        return "analysis:settings"
    if kind == "network" and model.network is not None:
        if any(n.id == name for n in model.network.nodes):
            return address("node", name)
        if any(b.id == name for b in model.network.branches):
            return address("branch", name)
    if kind == "model" and name.startswith("initial condition"):
        return "initial:settings"
    return None


def object_label(model: Model, where: str) -> str:
    """The owner's name of the object at an address (never its internal identity)."""
    kind, _, key = where.partition(":")
    rows = {"part": model.regions, "load": model.bcs, "contact": model.contacts,
            "stream": model.streams}.get(kind)  # fmt: skip
    if rows is None:
        return key if key != "settings" else kind
    found = next((r for r in rows if address(kind, r) == where), None)
    if found is None:
        return kind
    return part_name(found) if kind == "part" else found.name or kind


def _entry(unresolved: Any, key: Any) -> Mapping[str, Any]:
    return unresolved[key] if isinstance(unresolved, Mapping) else {}


def open_entry_text(model: Model, key: str, entry: Mapping[str, Any]) -> str:
    """Say which input of which object is open, and why a typed value cannot be used."""
    where, _, name = key.rpartition("/")
    typed, reason = entry.get("text"), entry.get("message")
    lead = object_label(model, where)
    if typed in (None, "", {}) or not reason:
        return f"{lead}: {name.replace('_', ' ')} is not entered"
    if isinstance(typed, Mapping):
        typed = f"{typed.get('value', typed.get('expression', ''))} {typed.get('unit') or ''}"
    label = entry.get("label") or name.replace("_", " ")
    return f"{lead}: {label} {str(typed).strip()[:60]!r} cannot be used: {reason}"


def issues(
    model: Model,
    built: BuiltGeometry | None,
    unresolved: Sequence[str] | Mapping[str, Any] = (),
) -> dict[str, Any]:
    """Validation findings mapped to addresses, remedies and tree groups.

    Parameters
    ----------
    model : Model
    built : BuiltGeometry or None
        ``None`` runs only the checks that need no geometry.
    unresolved : sequence of str, or mapping
        ``"address/field"`` entries of the working draft, with what was typed when it is a
        mapping (``OpContext.unresolved``); each is a blocking error.

    Returns
    -------
    dict
        ``issues`` (errors first) each ``severity, code, message, address, remedy, stage``
        (``stage`` is the tree group) and, without an owning object, possibly ``entity``
        ``{"dim", "tags"}``; ``errors``, ``warnings``, ``checked_geometry``.
    """
    ensure_ids(model)
    out: list[dict[str, Any]] = []
    for entry in unresolved or ():
        where, _, name = str(entry).rpartition("/")
        out.append({
            "severity": "error", "code": "unresolved-input",
            "message": open_entry_text(model, str(entry), _entry(unresolved, entry)),
            "address": where or None, "remedy": _REMEDIES["unresolved-input"],
            "stage": _GROUP_OF_KIND.get(where.partition(":")[0], "analysis"),
        })  # fmt: skip
    try:
        found = validate_model(model) if built is None else validate(model, built)
    except ModelError as exc:
        found = []
        out.append({
            "severity": "error", "code": "validation-failed", "message": str(exc),
            "address": None, "remedy": "Correct the object named in the message.",
            "stage": "analysis",
        })  # fmt: skip
    for issue in found:
        where = _issue_address(model, issue.kind, issue.name, issue.code)
        group = _GROUP_OF_KIND.get(where.partition(":")[0]) if where else None
        if group is None:
            group = _ISSUE_GROUP.get(issue.kind, "analysis")
            if issue.code == "no-temperature-reference":
                group = "loads"
        row: dict[str, Any] = {
            "severity": issue.severity, "code": issue.code, "message": issue.message,
            "address": where, "remedy": issue.guidance or _REMEDIES.get(issue.code, ""),
            "stage": group,
        }  # fmt: skip
        curves = [int(s.split(":")[1]) for s in issue.subject_ids if s.startswith("curve:")]
        surface = re.search(r"the area (\d+) ", issue.message)
        if curves:
            row["entity"] = {"dim": 1, "tags": curves}
        elif surface:
            row["entity"] = {"dim": 2, "tags": [int(surface.group(1))]}
        out.append(row)
    out.sort(key=lambda r: r["severity"] != "error")
    errors = sum(r["severity"] == "error" for r in out)
    return {
        "issues": out, "errors": errors, "warnings": len(out) - errors,
        "checked_geometry": built is not None,
    }  # fmt: skip


def coverage(model: Model, built: BuiltGeometry) -> dict[str, Any]:
    """Which exterior curves and surfaces have explicit data (areas in m^2).

    ``natural`` lists exterior curves without any explicit condition (insulated by
    default); ``overlaps`` curves with several conditions (``effect`` says whether they add
    or a fixed temperature overrides them); ``conflicts`` differing fixed temperatures.
    """
    ensure_ids(model)
    audit = coverage_audit(model, built)
    loads = {bc.name: bc for bc in model.bcs}
    streams = {s.name: s for s in model.streams}

    def objects(names: Sequence[str]) -> list[str]:
        out = []
        for name in names:
            if name.startswith("stream:") and name[7:] in streams:
                out.append(address("stream", streams[name[7:]]))
            elif name in loads:
                out.append(address("load", loads[name]))
        return out

    part_of: dict[int, list[str]] = {int(t): [] for t in built.surfaces}
    for region in model.regions:
        for tag in _tags(model, built, region.selection):
            part_of.setdefault(tag, []).append(address("part", region))

    def curve(entry: dict[str, Any]) -> dict[str, Any]:
        tag, surface = int(entry["curve"]), int(entry["domain"])
        owners = part_of.get(surface, [])
        return {
            "curve": tag, "surface": surface, "part": owners[0] if owners else None,
            "length_m": float(built.curves[tag].measure), "area_m2": _plain(entry["area"]),
            "classification": entry["classification"],
            "objects": objects(entry["contributors"] + entry["adiabatic"]),
        }  # fmt: skip

    exterior = [curve(e) for e in audit["exteriors"]]
    overlaps = []
    for row in audit["additive_overlaps"]:
        fixed = any(
            type(loads.get(n)).__name__ == "FixedTemperature" for n in row["contributors"]
        )
        overlaps.append({
            "curve": int(row["curve"]), "objects": objects(row["contributors"]),
            "effect": "fixed temperature overrides" if fixed else "additive",
        })  # fmt: skip

    def surface(tag: int) -> dict[str, Any]:
        fp = built.surfaces[tag]
        return {"surface": int(tag), "area_m2": float(fp.measure),
                "center_m": [float(fp.center[0]), float(fp.center[1])]}  # fmt: skip

    return {
        "natural": [e for e in exterior if e["classification"] == "implicit_zero_flux"],
        "exterior": exterior,
        "overlaps": overlaps,
        "conflicts": _plain(audit["conflicting_temperatures"]),
        "surfaces_without_part": [surface(t) for t in built.surfaces if not part_of[t]],
        "surfaces_in_several_parts": [
            {**surface(t), "parts": part_of[t]} for t in built.surfaces if len(part_of[t]) > 1
        ],
        "totals": _plain(audit["global"]),
        "natural_meaning": "no explicit condition: zero heat flux (insulated)",
    }


# -------------------------------------------------------------------------- entity facts


def entity_facts(model: Model, built: BuiltGeometry, dim: int, tag: int) -> dict[str, Any]:
    """Everything known about one entity of the current build.

    Physical measures: a boundary has one area per adjacent surface (planar
    ``length * thickness``, axisymmetric ``2 pi r length``); a surface has a volume
    (``area * thickness`` or ``2 pi r area``).

    Raises
    ------
    ModelError
        If the geometry has no such entity.
    """
    ensure_ids(model)
    if dim not in (0, 1, 2) or tag not in built.entities(dim):
        raise ModelError(f"the built geometry has no entity of dimension {dim} with tag {tag}")
    fp = built.entities(dim)[tag]
    if dim == 2:
        surfaces, curves = [tag], sorted(
            c for c, parents in built.curve_surfaces.items() if tag in parents
        )
    elif dim == 1:
        surfaces, curves = list(built.curve_surfaces.get(tag, [])), [tag]
    else:
        curves = list(built.point_curves.get(tag, []))
        surfaces = sorted({s for c in curves for s in built.curve_surfaces.get(c, [])})
    regions: dict[int, Any] = {}
    parts = []
    for region in model.regions:
        hit = set(_tags(model, built, region.selection)) & set(surfaces)
        if hit:
            parts.append({"address": address("part", region), "label": part_name(region),
                          "material": region.material})  # fmt: skip
            for surface in hit:
                regions.setdefault(surface, region)
    selections = [name for name, s in model.selections.items()
                  if s.dim == dim and tag in _tags(model, built, name)]  # fmt: skip
    loads: list[dict[str, Any]] = []
    for name in selections:
        for use in selection_users(model, name):
            where = _address_of_use(model, use.address)
            if where and where.partition(":")[0] in ("load", "contact", "stream"):
                active = getattr(find(model, where), "active", True)
                loads.append({"address": where, "label": use.label, "suppressed": not active,
                              "selection": name})  # fmt: skip
    units = model.display_units
    out: dict[str, Any] = {
        "dim": dim, "tag": int(tag),
        "role": entity_word(dim, model),
        "title": f"{entity_word(dim, model).capitalize()} {tag}",
        "axisymmetric": model.axisymmetric,
        "center_m": [float(fp.center[0]), float(fp.center[1])],
        "bbox_m": [float(fp.bbox[i]) for i in (0, 1, 3, 4)],
        "length_m": float(fp.measure) if dim == 1 else None,
        "area_m2": float(fp.measure) if dim == 2 else None,
        "exterior": len(surfaces) == 1 if dim == 1 else None,
        "adjacent_surfaces": [int(s) for s in surfaces if dim != 2],
        "adjacent_curves": [int(c) for c in curves if dim != 1],
        "endpoints": [
            {"tag": int(p), "x_m": float(built.points[p].center[0]),
             "y_m": float(built.points[p].center[1])}
            for p, ends in built.point_curves.items() if dim == 1 and tag in ends
        ],
        "parts": parts,
        "selections": [address("selection", n) for n in selections],
        "loads": loads,
        "physical": [],
    }  # fmt: skip
    around = 2.0 * math.pi * float(fp.center[0])
    for surface in surfaces if dim in (1, 2) else []:
        region = regions.get(surface)
        if model.axisymmetric:
            factor, rule = around, "2 π r"
        elif region is not None:
            factor, rule = float(region.thickness), "thickness"
        else:
            factor, rule = None, "thickness unknown (no part)"
        row: dict[str, Any] = {"surface": int(surface), "rule": rule}
        row["area_m2" if dim == 1 else "volume_m3"] = (
            None if factor is None else float(fp.measure) * factor
        )
        out["physical"].append(row)
    text = [f"centre ({_number_text(fp.center[0], 'length', units)}, "
            f"{_number_text(fp.center[1], 'length', units)})"]  # fmt: skip
    if dim == 1:
        text.append(f"length {_number_text(fp.measure, 'length', units)}")
    if dim == 2:
        text.append(f"area {_number_text(fp.measure, 'area', units)}")
    out["display"] = text
    return out
