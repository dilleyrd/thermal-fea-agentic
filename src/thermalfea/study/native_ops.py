"""Typed operations on the native model: the one way a Workbench draft changes (3C).

The Properties panel, the drawing tools and an assistant proposal all send the same
operations. Each has a name, a JSON schema, native validation and a plain result. A batch is
all or nothing. Nothing here saves, approves, meshes or solves.

Unresolved inputs
-----------------
A direct edit may leave a required value empty or unreadable. The entry is then kept as text
in ``OpContext.unresolved`` under ``"<address>/<field>"`` and the native field keeps its last
readable value. Review shows it and Solve is blocked until it is set. An assistant proposal
(``strict``) must be complete instead: a missing value is an error, never a guess.
"""

from __future__ import annotations

import copy
import dataclasses
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.errors import ModelError, ThermalFEAError
from ..core.forms import FieldSpec, FormSpec, default_instance, form_for
from ..core.functions import Constant
from ..core.registry import BC_FAMILY, class_by_tag
from ..core.units import QUANTITIES
from ..materials import library
from ..materials.material import Material, MaterialSource
from ..model import geometry_edit as gedit
from ..model import geometry_ops as g
from ..model.bcs import Contact, FlowNetwork, NetBranch, NetNode, Stream
from ..model.identity import ensure_ids
from ..model.model import InitialCondition, Model, RegionAssignment, check_part_name, part_name
from ..model.selections import (
    ALL_SELECTION,
    Selection,
    check_new_selection_name,
    delete_selection,
    rename_selection,
    selection_users,
)
from ..model.settings import MeshSettings, Refinement, SolutionSettings
from . import native_values as nv

_NAME = re.compile(r"^[^\x00-\x1f<>]{1,80}$")
LOAD_KINDS = ("fixed_temperature", "heat_flux", "heat_flow", "heat_generation", "heat_power",
              "convection", "correlation_convection", "radiation_ambient", "symmetry",
              "adiabatic")
_DIM = {"point": 0, "curve": 1, "surface": 2}
_WORD = {0: "points", 1: "boundaries", 2: "parts"}


class OperationError(ModelError):
    """One operation of a batch was refused; nothing of the batch was applied."""

    def __init__(self, index: int, op: str, message: str, code: str = "invalid_operation", *,
                 unknown: Sequence[str] = (), missing: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.index, self.op, self.code = index, op, code
        #: argument names the operation does not take, and required ones that were not given
        self.unknown, self.missing = list(unknown), list(missing)


@dataclass
class OpContext:
    """The working copy an operation changes, with what it may look up.

    Parameters
    ----------
    model : Model
        Working copy (never the saved model).
    build : callable
        ``model -> BuiltGeometry``; called only when an operation needs entities.
    strict : bool
        Refuse incomplete values instead of keeping them as unresolved entries.
    unresolved : dict
        ``"address/field" -> {"text", "message", "label"}``.
    asset : callable, optional
        ``asset id -> {"path", "name", "format"}`` of an uploaded file.
    load_groups : dict
        Named collections of existing loads, ``name -> load uids``.
    """

    model: Model
    build: Callable[[Model], Any]
    strict: bool = False
    unresolved: dict[str, dict[str, Any]] = field(default_factory=dict)
    asset: Callable[[str], dict[str, Any]] | None = None
    load_groups: dict[str, list[str]] = field(default_factory=dict)
    notes: list[dict[str, Any]] = field(default_factory=list)
    _built: Any = None

    def geometry(self) -> Any:
        """The built geometry of the working copy (built once per geometry change)."""
        if self._built is None:
            self._built = self.build(self.model)
        return self._built

    def geometry_changed(self) -> None:
        self._built = None

    def note(self, text: str, **facts: Any) -> None:
        """Record a default used or a value transformed, for review and the Inspector."""
        self.notes.append({"text": text, **facts})


@dataclass(frozen=True)
class Operation:
    """One registered operation (its schema also describes it to an assistant)."""

    name: str
    title: str
    group: str
    description: str
    properties: dict[str, Any]
    required: tuple[str, ...]
    run: Callable[[OpContext, dict[str, Any]], dict[str, Any]]

    def schema(self) -> dict[str, Any]:
        return {"type": "object", "properties": copy.deepcopy(self.properties),
                "required": list(self.required), "additionalProperties": False}


OPERATIONS: dict[str, Operation] = {}


def _op(name: str, title: str, group: str, description: str, properties: dict[str, Any],
        required: Sequence[str] = ()) -> Callable[[Callable[..., dict[str, Any]]],
                                                  Callable[..., dict[str, Any]]]:
    def register(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        OPERATIONS[name] = Operation(name, title, group, description, properties,
                                     tuple(required), fn)
        return fn
    return register


# ------------------------------------------------------------------------- schema pieces
_STR = {"type": "string"}
_BOOL = {"type": "boolean"}
_LIST = {"type": "array", "items": {"type": "string"}}
_QTY = {"description": "A value with its unit: {\"value\": 5, \"unit\": \"mm\"}",
        "type": "object", "properties": {"value": {"type": ["number", "string"]},
                                         "unit": {"type": "string"}}, "required": ["value"]}
_POINTS = {"type": "object", "description": "{\"points\": [[x, y], ...], \"unit\": \"mm\"}",
           "properties": {"points": {"type": "array"}, "unit": _STR},
           "required": ["points", "unit"]}
_VALUES = {"type": "object", "description":
           "Field values by name. Quantities as {value, unit}; functions also as "
           "{expression, unit} of t [s], x, y [m], T [K] or {table: {variable, x, y, x_unit, "
           "unit}}. null clears a field."}
_TARGET = {
    "description": "What it applies to. A selection name, or one of: {\"selection\": name}; "
    "{\"dim\": 0|1|2, \"entities\": [tags]}; {\"geometry\": [operation ids]} (surfaces); "
    "{\"part\": name, \"status\": \"exterior\"|\"shared\", \"x\": [min, max], \"y\": [min, max], "
    "\"radius\": [min, max], \"unit\"}; {\"between\": [part, part]}; or coordinates alone. "
    "x, y and radius bound where the entity lies; radius is its distance from the coordinate "
    "origin, not its own radius. "
    "A target can carry \"name\" for the selection it creates.",
    "type": ["string", "object"]}


# --------------------------------------------------------------------------------- lookup
def _name(raw: Any, what: str) -> str:
    text = raw.strip() if isinstance(raw, str) else ""
    if not _NAME.match(text):
        raise ModelError(f"{what}: enter a name of 1 to 80 printable characters")
    return text


def _free(name: str, used: Sequence[str]) -> str:
    out, i = name, 2
    while out in used:
        out, i = f"{name} {i}", i + 1
    return out


def split(address: str) -> tuple[str, str]:
    """``"load:abc" -> ("load", "abc")``."""
    kind, sep, key = str(address).partition(":")
    if not sep:
        raise ModelError(f"{address!r} is not an object address")
    return kind, key


def _member(items: Sequence[Any], key: str, what: str, names: Callable[[Any], str]) -> int:
    key = key.split(":", 1)[1] if key.startswith(f"{what}:") else key
    for i, item in enumerate(items):
        if getattr(item, "uid", None) == key:
            return i
    found = [i for i, item in enumerate(items) if names(item) == key]
    if len(found) == 1:
        return found[0]
    listed = ", ".join(names(i) for i in items) or "none"
    raise ModelError(f"there is no {what} {key!r}; the model has: {listed}" if not found
                     else f"more than one {what} is called {key!r}; use its address")


def part_index(model: Model, key: str) -> int:
    """Index of a part (region assignment) by address, uid or name."""
    return _member(model.regions, key, "part", part_name)


def load_index(model: Model, key: str) -> int:
    return _member(model.bcs, key, "load", lambda b: b.name)


def contact_index(model: Model, key: str) -> int:
    return _member(model.contacts, key, "contact", lambda c: c.name)


def stream_index(model: Model, key: str) -> int:
    return _member(model.streams, key, "stream", lambda s: s.name)


def geometry_index(model: Model, key: str) -> int:
    key = key.split(":", 1)[1] if key.startswith("geometry:") else key
    for i, op in enumerate(model.geometry):
        if op.id == key:
            return i
    raise ModelError(f"there is no geometry feature {key!r}; the model has: "
                     f"{', '.join(o.id for o in model.geometry) or 'none'}")


def material_key(model: Model, key: str) -> str:
    key = key.split(":", 1)[1] if key.startswith("material:") else key
    if key not in model.materials:
        raise ModelError(f"there is no material {key!r} in the model; it has: "
                         f"{', '.join(model.materials) or 'none'}")
    return key


# --------------------------------------------------------------------------------- fields
def set_fields(ctx: OpContext, obj: Any, form: FormSpec, values: dict[str, Any],
               address: str, *, required: bool = False) -> None:
    """Set the named form fields of ``obj`` from their entries.

    With ``required`` every non-optional physical field that is not named is marked
    unresolved (a new object must not silently get a neutral number).
    """
    specs = {f.name: f for f in form.fields}
    unknown = sorted(set(values) - set(specs))
    if unknown:
        raise ModelError(f"{form.title} has no field {', '.join(unknown)}; it has "
                         f"{', '.join(specs)}")
    for name, raw in values.items():
        _set_one(ctx, obj, specs[name], raw, address)
    if required:
        for spec in form.fields:
            if spec.name in values or spec.optional or spec.kind not in ("function", "float"):
                continue
            f = next(f for f in dataclasses.fields(obj) if f.name == spec.name)
            if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
                _keep(ctx, address, spec, "", "enter a value")


#: Stored for a part whose thickness is not entered or not used [m].
PLACEHOLDER_THICKNESS = 1.0


def _keep(ctx: OpContext, address: str, spec: FieldSpec, text: Any, message: str) -> None:
    if ctx.strict:
        raise ModelError(f"{spec.label}: {message}")
    ctx.unresolved[f"{address}/{spec.name}"] = {
        "text": text, "message": message, "label": spec.label}


def _set_one(ctx: OpContext, obj: Any, spec: FieldSpec, raw: Any, address: str) -> None:
    before = getattr(obj, spec.name)
    try:
        value = nv.field_value(raw, spec, spec.label)
        setattr(obj, spec.name, value)
        post = getattr(obj, "__post_init__", None)
        if post is not None and not isinstance(obj, Model):
            post()
    except ModelError as exc:
        setattr(obj, spec.name, before)
        message = str(exc)
        lead = f"{spec.label}: "
        _keep(ctx, address, spec, raw, message[len(lead):] if message.startswith(lead)
              else message)
        return
    ctx.unresolved.pop(f"{address}/{spec.name}", None)


def _forget(ctx: OpContext, address: str) -> None:
    for key in [k for k in ctx.unresolved if k.startswith(f"{address}/")]:
        del ctx.unresolved[key]


def _readdress(ctx: OpContext, old: str, new: str) -> None:
    for key in [k for k in ctx.unresolved if k.startswith(f"{old}/")]:
        ctx.unresolved[f"{new}/{key[len(old) + 1:]}"] = ctx.unresolved.pop(key)


# -------------------------------------------------------------------------------- targets
def target(ctx: OpContext, raw: Any, dims: tuple[int, ...], name: str) -> str:
    """The selection a target names, created when it describes entities (returns its name)."""
    m = ctx.model
    if isinstance(raw, str):
        raw = {"selection": raw.split(":", 1)[1] if raw.startswith("selection:") else raw}
    if not isinstance(raw, dict):
        raise ModelError("choose what this applies to")
    if "selection" in raw:
        key = raw["selection"]
        if key == ALL_SELECTION and 2 in dims:
            return key
        if key not in m.selections:
            parts = [r for r in m.regions if part_name(r) == key]
            if len(parts) == 1 and 2 in dims:
                return parts[0].selection
            raise ModelError(f"there is no selection {key!r}")
        if m.selections[key].dim not in dims:
            raise ModelError(f"the selection {key!r} holds {_WORD[m.selections[key].dim]}; "
                             f"choose {' or '.join(_WORD[d] for d in dims)}")
        return key
    given = raw.get("name")
    new = _name(given, "selection") if given else _free(name, list(m.selections))
    return add_selection(ctx, new, raw, dims[-1] if len(dims) > 1 else dims[0], dims)


def add_selection(ctx: OpContext, name: str, raw: dict[str, Any], dim: int,
                  dims: tuple[int, ...] = (0, 1, 2)) -> str:
    """Create a selection from entities, geometry features or a rule."""
    m = ctx.model
    name = check_new_selection_name(m, _name(name, "selection"))
    dim = int(raw.get("dim", 2 if "geometry" in raw and 2 in dims else dim))
    if dim not in dims:
        raise ModelError(f"choose {' or '.join(_WORD[d] for d in dims)}")
    if "entities" in raw:
        m.selections[name] = _picked(ctx, name, dim, raw["entities"])
    else:
        m.selections[name] = Selection(name, dim, recipe=_rule(ctx, raw, dim))
        ctx.geometry_changed()  # resolved by the next build
        ensure_ids(m)
        _resolved(ctx, name)
    ensure_ids(m)
    return name


def _resolved(ctx: OpContext, name: str) -> None:
    ctx.geometry()
    if not ctx.model.selections[name].tags:
        raise ModelError(f"nothing in the geometry matches the target {name!r}")


def _picked(ctx: OpContext, name: str, dim: int, tags: Any) -> Selection:
    if not isinstance(tags, list) or not tags:
        raise ModelError(f"pick at least one of the {_WORD[dim]}")
    built = ctx.geometry()
    entities = built.entities(dim)
    chosen = list(dict.fromkeys(int(t) for t in tags))
    missing = [t for t in chosen if t not in entities]
    if missing:
        raise ModelError(f"the geometry changed: {_WORD[dim]} {missing} no longer exist; pick "
                         "again")
    return Selection(name, dim, chosen, [entities[t] for t in chosen])


def _rule(ctx: OpContext, raw: dict[str, Any], dim: int) -> dict[str, Any]:
    """A native selection recipe from an engineering selector."""
    m = ctx.model
    known = {"name", "dim", "geometry", "part", "between", "status", "x", "y", "radius", "unit",
             "tolerance"}
    if set(raw) - known:
        raise ModelError(f"unknown target entries {', '.join(sorted(set(raw) - known))}")
    rule: dict[str, Any] = {}

    def owner(key: str) -> str:
        return m.regions[part_index(m, key)].part_id

    ensure_ids(m)
    if "geometry" in raw:
        ids = [raw["geometry"]] if isinstance(raw["geometry"], str) else list(raw["geometry"])
        rule["op"] = [m.geometry[geometry_index(m, i)].id for i in ids]
    if "between" in raw:
        pair = raw["between"]
        if not isinstance(pair, list) or len(pair) != 2:
            raise ModelError("'between' names two parts")
        rule.update(status="shared", owner=owner(pair[0]), adjacent_owner=owner(pair[1]))
    if "part" in raw:
        rule["owner"] = owner(raw["part"])
    if raw.get("status") in ("exterior", "shared"):
        rule["status"] = raw["status"]
    elif raw.get("status") is not None:
        raise ModelError("status is 'exterior' or 'shared'")
    unit = raw.get("unit")
    for axis in ("x", "y", "radius"):
        if axis in raw:
            pair = raw[axis] if isinstance(raw[axis], list) else [raw[axis], raw[axis]]
            if len(pair) != 2:
                raise ModelError(f"{axis} is a [min, max] range")
            rule[axis] = [None if v is None else nv.number(
                v if isinstance(v, (dict, str)) else {"value": v, "unit": unit}, "length", axis)
                for v in pair]
    if not rule:
        raise ModelError("the target is empty: name a part, geometry or coordinates")
    rule["tolerance"] = nv.number(raw["tolerance"], "length", "tolerance") if (
        "tolerance" in raw) else 1e-6
    if dim != 1:
        rule.pop("status", None)
    return rule


# ------------------------------------------------------------------------------- geometry
_GEOMETRY: dict[str, type] = {
    "point": g.Point, "line": g.Line, "arc": g.Arc, "spline": g.Spline,
    "rectangle": g.Rectangle, "circle": g.Circle, "polygon": g.Polygon,
    "surface_from_curves": g.SurfaceFromCurves, "boolean": g.Boolean, "delete": g.Delete,
}
_NO_DEFAULT = {"x", "y", "width", "height", "xc", "yc", "radius", "vertices", "points", "curves",
               "p1", "p2", "p_start", "p_center", "p_end", "kind", "objects", "tools", "targets"}


def _feature_id(m: Model, raw: Any, stem: str) -> str:
    used = [o.id for o in m.geometry]
    if raw:
        name = _name(raw, "feature")
        if name in used:
            raise ModelError(f"the geometry feature name {name!r} is already used")
        return name
    i = 1
    while f"{stem}{i}" in used:
        i += 1
    return f"{stem}{i}"


def _transform_params(kind: str, raw: dict[str, Any]) -> dict[str, float]:
    if kind not in gedit.TRANSFORM_PARAMS:
        raise ModelError(f"transform kind is one of {', '.join(gedit.TRANSFORM_PARAMS)}")
    out = {}
    for key, _label in gedit.TRANSFORM_PARAMS[kind]:
        quantity = {"angle": "angle", "factor": None}.get(key, "length")
        if key not in raw:
            raise ModelError(f"{kind}: enter {key}")
        out[key] = nv.number(raw[key], quantity, key)
    extra = set(raw) - set(out)
    if extra:
        raise ModelError(f"{kind} does not use {', '.join(sorted(extra))}")
    return out


def _geometry_values(cls: type, fields: dict[str, Any]) -> dict[str, Any]:
    form = form_for(cls)
    specs = {f.name: f for f in form.fields}
    unknown = sorted(set(fields) - set(specs))
    if unknown:
        raise ModelError(f"{form.title.lower()} has no field {', '.join(unknown)}")
    out = {}
    for name, raw in fields.items():
        if cls is g.Transform and name == "params":
            continue
        out[name] = nv.field_value(raw, specs[name], specs[name].label)
    return out


def _check_history(m: Model) -> None:
    for i, op in enumerate(m.geometry):
        try:
            gedit.validate_op(op, m.geometry[:i])
        except ModelError as exc:
            raise ModelError(f"geometry feature {op.id!r}: {exc}") from None


def _append(ctx: OpContext, op: g.GeometryOp) -> dict[str, Any]:
    gedit.validate_op(op, ctx.model.geometry)
    ctx.model.geometry.append(op)
    ctx.geometry_changed()
    return {"address": f"geometry:{op.id}", "label": op.id}


@_op("add_geometry", "Add geometry", "geometry",
     "Add one geometry feature. kind and its fields: point (x, y); line (p1, p2: point ids); arc "
     "(p_start, p_center, p_end: point ids); spline (points: point ids); rectangle (x, y lower-"
     "left corner, width, height, corner_radius optional); circle (xc, yc, radius); polygon "
     "(vertices: {points, unit}); surface_from_curves (curves: curve ids, holes: lists of curve "
     "ids); boolean (kind: union|cut|intersect, objects, tools: surface ids); delete (targets).",
     {"kind": {"type": "string", "enum": list(_GEOMETRY)}, "id": _STR, "fields": _VALUES},
     ("kind", "fields"))
def _add_geometry(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    cls = _GEOMETRY.get(a["kind"])
    if cls is None:
        raise ModelError(f"geometry kind is one of {', '.join(_GEOMETRY)}")
    values = _geometry_values(cls, a["fields"])
    missing = [f.name for f in dataclasses.fields(cls) if f.name in _NO_DEFAULT
               and f.name not in values]
    if missing:
        raise ModelError(f"{a['kind']}: enter {', '.join(missing)}")
    return _append(ctx, cls(_feature_id(ctx.model, a.get("id"), a["kind"].split("_")[0]),
                            **values))


@_op("transform_geometry", "Move, rotate, mirror or scale", "geometry",
     "Transform or copy surfaces, curves or points. kind and params: translate (dx, dy); rotate "
     "(angle, cx, cy); mirror (x0, y0, x1, y1); scale (factor, cx, cy).",
     {"kind": {"type": "string", "enum": list(gedit.TRANSFORM_PARAMS)}, "targets": _LIST,
      "params": _VALUES, "copy": _BOOL, "id": _STR}, ("kind", "targets", "params"))
def _transform(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    return _append(ctx, g.Transform(
        _feature_id(ctx.model, a.get("id"), a["kind"]), a["kind"], list(a["targets"]),
        _transform_params(a["kind"], a["params"]), bool(a.get("copy", False))))


@_op("cut_hole", "Cut a circular hole", "geometry",
     "Cut a round through-hole out of a surface: center x, y and radius.",
     {"object": {"type": "string", "description": "Geometry feature that is cut."}, "x": _QTY,
      "y": _QTY, "radius": _QTY, "id": _STR}, ("object", "x", "y", "radius"))
def _cut_hole(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    tool = _feature_id(m, None, "hole")
    _append(ctx, g.Circle(tool, nv.number(a["x"], "length", "center x"),
                          nv.number(a["y"], "length", "center y"),
                          nv.number(a["radius"], "length", "radius")))
    owner = m.geometry[geometry_index(m, a["object"])].id
    return _append(ctx, g.Boolean(_feature_id(m, a.get("id"), "cut"), "cut", [owner], [tool]))


@_op("import_geometry", "Import CAD geometry", "geometry",
     "Add an uploaded STEP, BREP or DXF file. scale multiplies its coordinates to give meters "
     "(0.001 for a file in millimeters).",
     {"asset": {"type": "string", "description": "Uploaded file id."},
      "scale": {"type": "number"}, "id": _STR}, ("asset", "scale"))
def _import(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    if ctx.asset is None:
        raise ModelError("no uploaded files are available here")
    info = ctx.asset(a["asset"])
    if info.get("format") not in ("step", "brep", "dxf"):
        raise ModelError(f"{info.get('name')} is not a geometry file")
    return _append(ctx, g.ImportFile(_feature_id(ctx.model, a.get("id"), "import"), info["path"],
                                     info["format"], nv.number(a["scale"], None, "scale")))


@_op("edit_geometry", "Edit a geometry feature", "geometry",
     "Change fields of one feature; later features rebuild from it. For a transform, params "
     "are its lengths, angle or factor.",
     {"feature": _STR, "fields": _VALUES}, ("feature", "fields"))
def _edit_geometry(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    i = geometry_index(m, a["feature"])
    old = m.geometry[i]
    fields = dict(a["fields"])
    values = _geometry_values(type(old), fields)
    if isinstance(old, g.Transform) and ("params" in fields or "kind" in fields):
        kind = values.get("kind", old.kind)
        given = dict(fields.get("params") or {})
        if kind == old.kind:  # keep the parameters that were not named
            for key, val in old.params.items():
                unit = {"angle": "rad", "factor": ""}.get(key, "m")
                given.setdefault(key, {"value": val, **({"unit": unit} if unit else {})})
        values["params"] = _transform_params(kind, given)
    m.geometry[i] = dataclasses.replace(old, **values)
    _check_history(m)
    ctx.geometry_changed()
    return {"address": f"geometry:{old.id}", "label": old.id}


@_op("remove_geometry", "Remove a geometry feature", "geometry",
     "Remove a feature. If later features use it, name cascade true to remove them too.",
     {"feature": _STR, "cascade": _BOOL}, ("feature",))
def _remove_geometry(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    gone = [m.geometry[geometry_index(m, a["feature"])].id]
    for op_id in gone:
        gone.extend(d for d in gedit.dependents(m.geometry, op_id) if d not in gone)
    if len(gone) > 1 and not a.get("cascade"):
        raise ModelError(f"{gone[0]!r} is used by {', '.join(gone[1:])}; remove them together "
                         "or edit them first")
    m.geometry[:] = [o for o in m.geometry if o.id not in gone]
    ctx.geometry_changed()
    return {"address": None, "label": ", ".join(gone), "removed": gone}


# ----------------------------------------------------------------------------- selections
@_op("add_selection", "Name a selection", "selection",
     "Create a named set of points (dim 0), boundaries (dim 1) or parts (dim 2) from picked "
     "entities, geometry features or a rule by part and coordinates.",
     {"name": _STR, "target": _TARGET}, ("name", "target"))
def _add_selection(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(a["target"], dict) or "selection" in a["target"]:
        raise ModelError("describe the entities of the new selection")
    name = add_selection(ctx, a["name"], a["target"], 1)
    return {"address": f"selection:{name}", "label": name}


@_op("edit_selection", "Change a selection", "selection",
     "Replace, add or remove members of a named selection by picked entities, or give a new "
     "rule. Everything that uses the selection follows.",
     {"selection": _STR, "mode": {"type": "string", "enum": ["replace", "add", "remove"]},
      "target": _TARGET}, ("selection", "target"))
def _edit_selection(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    name = a["selection"].removeprefix("selection:")
    if name == ALL_SELECTION or name not in m.selections:
        raise ModelError(f"the selection {name!r} cannot be edited")
    old, raw, mode = m.selections[name], a["target"], a.get("mode", "replace")
    if not isinstance(raw, dict) or "selection" in raw:
        raise ModelError("describe the new members")
    if int(raw.get("dim", old.dim)) != old.dim:
        raise ModelError(f"{name!r} holds {_WORD[old.dim]}; make a new selection for other kinds")
    if "entities" in raw:
        ctx.geometry()
        base = list(m.selections[name].tags) if mode != "replace" else []
        if mode == "add":
            tags = base + list(raw["entities"])
        elif mode == "remove":
            tags = [t for t in base if t not in set(raw["entities"])]
        else:
            tags = list(raw["entities"])
        if mode != "replace" and old.recipe:
            ctx.note(f"{name}: the rule was replaced by a picked set")
        new = _picked(ctx, name, old.dim, tags)
    elif mode == "replace":
        new = Selection(name, old.dim, recipe=_rule(ctx, raw, old.dim))
    else:
        raise ModelError("add and remove need picked entities")
    new.uid = old.uid
    m.selections[name] = new
    if new.recipe:
        ctx.geometry_changed()
        _resolved(ctx, name)
    return {"address": f"selection:{name}", "label": name}


# ---------------------------------------------------------------------------------- parts
@_op("add_part", "Assign a part", "part",
     "Assign a material and thickness (depth) to surfaces. material is a name in the model or "
     "the library, or omitted to decide later. material_angle turns an orthotropic axis.",
     {"name": _STR, "target": _TARGET, "material": _STR, "thickness": _QTY,
      "material_angle": _QTY}, ("name", "target"))
def _add_part(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    name = check_part_name(m, _name(a["name"], "part"))
    sel = target(ctx, a["target"], (2,), name)
    if any(r.selection == sel for r in m.regions):
        raise ModelError(f"the selection {sel!r} is already a part; edit that part instead")
    region = RegionAssignment(sel, "", name=name)
    m.regions.append(region)
    ensure_ids(m)
    address = f"part:{region.uid}"
    values = {k: a[k] for k in ("material", "thickness", "material_angle") if k in a}
    _part_values(ctx, region, values, address)
    if "material" not in values:
        _keep(ctx, address, FieldSpec("material", "Material", "str"), "", "choose a material")
    if "thickness" not in values and not m.axisymmetric:
        _keep(ctx, address, FieldSpec("thickness", "Thickness", "float", quantity="length"), "",
              "enter the depth of the model in this part")
    ctx.geometry_changed()  # rules may use the new part
    return {"address": address, "label": name}


def _part_values(ctx: OpContext, region: RegionAssignment, values: dict[str, Any],
                 address: str) -> None:
    m = ctx.model
    values = dict(values)
    if "material" in values:
        key = values.pop("material")
        if key:
            region.material = _material_name(ctx, key)
            ctx.unresolved.pop(f"{address}/material", None)
        else:
            region.material = ""
            _keep(ctx, address, FieldSpec("material", "Material", "str"), "", "choose a material")
    if "name" in values:
        index = next(i for i, r in enumerate(m.regions) if r is region)
        region.name = check_part_name(m, _name(values.pop("name"), "part"), index)
    if "selection" in values:
        region.selection = target(ctx, values.pop("selection"), (2,), part_name(region))
        ctx.geometry_changed()
    set_fields(ctx, region, form_for(RegionAssignment), values, address)
    if region.thickness <= 0:
        region.thickness = PLACEHOLDER_THICKNESS
        _keep(ctx, address, FieldSpec("thickness", "Thickness", "float", quantity="length"), "",
              "the depth must be positive")
    ensure_ids(m)


def _library_solid(name: str) -> Material:
    """A copy of a library solid: the owner's own entries first, then the built-in ones."""
    try:
        user, _fluids = library.load_user_library()
    except ThermalFEAError as exc:
        user, unreadable = {}, exc
    else:
        unreadable = None
    if name in user:
        mat = copy.deepcopy(user[name])
        mat.source = MaterialSource("user", name)
        return mat
    try:
        mat = copy.deepcopy(library.solid(name))
    except ThermalFEAError:
        if unreadable is not None:
            raise unreadable from None  # the name may well be in the file that cannot be read
        raise
    mat.source = MaterialSource("builtin", mat.name)
    return mat


def _material_name(ctx: OpContext, key: str) -> str:
    m = ctx.model
    key = key.removeprefix("material:")
    if key in m.materials:
        return key
    try:
        mat = _library_solid(key)
    except ThermalFEAError as exc:
        raise ModelError(f"{key!r} is neither a material of this model nor in the library "
                         f"(model: {', '.join(m.materials) or 'none'}): {exc}") from None
    if mat.name not in m.materials:
        m.materials[mat.name] = copy.deepcopy(mat)
        ctx.note(f"{mat.name}: values copied from the library")
    return mat.name


@_op("edit_part", "Edit a part", "part",
     "Change a part's name, material, thickness, material_angle or selection.",
     {"part": _STR, "fields": _VALUES}, ("part", "fields"))
def _edit_part(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    region = ctx.model.regions[part_index(ctx.model, a["part"])]
    address = f"part:{region.uid}"
    _part_values(ctx, region, a["fields"], address)
    return {"address": address, "label": part_name(region)}


# ------------------------------------------------------------------------------ materials
@_op("add_material", "Add a material", "material",
     "Add a material: from the library by name, as a copy, or custom with fields k, rho, cp and "
     "k2 (conductivity across the axis, orthotropic). A steady analysis uses only k.",
     {"name": _STR, "library": _STR, "copy_of": _STR, "fields": _VALUES}, ())
def _add_material(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    if a.get("library"):
        mat = _library_solid(a["library"])
    elif a.get("copy_of"):
        mat = copy.deepcopy(m.materials[material_key(m, a["copy_of"])])
    else:
        # neutral placeholders; required fields that are not given stay unresolved
        mat = Material("new", k=Constant(1.0), rho=Constant(1000.0), cp=Constant(1000.0))
    name = _name(a.get("name") or mat.name, "material")
    if name in m.materials:
        if not a.get("copy_of") and not a.get("library"):
            raise ModelError(f"the material name {name!r} is already used")
        name = _free(name, list(m.materials))
    mat.name = name
    m.materials[name] = mat
    address = f"material:{name}"
    values = dict(a.get("fields") or {})
    if not (a.get("library") or a.get("copy_of")):
        if "k" not in values:
            _keep(ctx, address, form_for(Material).field("k"), "", "enter the conductivity")
        for key in ("rho", "cp"):
            if key not in values:
                if m.solution.kind == "transient":
                    _keep(ctx, address, form_for(Material).field(key), "", "enter a value")
                else:
                    ctx.note(f"{name}: {key} is not used by a steady analysis; the placeholder "
                             f"{getattr(mat, key).value:g} (SI) is stored", field=key)
    set_fields(ctx, mat, form_for(Material), values, address)
    return {"address": address, "label": name}


@_op("edit_material", "Edit a material", "material",
     "Change k, rho, cp or k2 of a material of this model, or restore its library values.",
     {"material": _STR, "fields": _VALUES, "restore": _BOOL}, ("material",))
def _edit_material(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    key = material_key(m, a["material"])
    mat, address = m.materials[key], f"material:{key}"
    if a.get("restore"):
        entry = library.source_entry(mat) if mat.source else None
        if entry is None:
            raise ModelError(f"{key!r} was not copied from a library entry that still exists")
        new = copy.deepcopy(entry)
        new.name = key
        new.source = MaterialSource(mat.source.library, mat.source.entry)
        m.materials[key] = mat = new
        _forget(ctx, address)
    set_fields(ctx, mat, form_for(Material), a.get("fields") or {}, address)
    return {"address": address, "label": key}


# ---------------------------------------------------------------------------------- loads
@_op("add_load", "Add a load or boundary condition", "load",
     "Kinds and fields: fixed_temperature (T); heat_flux (q, positive into the body); heat_flow "
     "(P total); heat_generation (Q per volume, on parts); heat_power (P total, on parts); "
     "convection (h, T_inf); correlation_convection (correlation, fluid, T_inf, velocity, "
     "char_length, face_direction, wall_T_mode, multiplier, params); radiation_ambient "
     "(emissivity, T_inf); symmetry; adiabatic (insulated).",
     {"kind": {"type": "string", "enum": list(LOAD_KINDS)}, "name": _STR, "target": _TARGET,
      "fields": _VALUES}, ("kind", "target"))
def _add_load(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    if a["kind"] not in LOAD_KINDS:
        raise ModelError(f"load kind is one of {', '.join(LOAD_KINDS)}")
    cls = class_by_tag(BC_FAMILY, a["kind"])
    form = form_for(cls)
    names = [b.name for b in m.bcs]
    name = _name(a["name"], "load") if a.get("name") else _free(form.title, names)
    if name in names:
        raise ModelError(f"the load name {name!r} is already used")
    dims = form.field("selection").selection_dims or (0, 1, 2)
    sel = target(ctx, a["target"], dims, name)
    bc = default_instance(cls, name=name, selection=sel)
    m.bcs.append(bc)
    ensure_ids(m)
    address = f"load:{bc.uid}"
    set_fields(ctx, bc, form, a.get("fields") or {}, address, required=True)
    if a["kind"] == "correlation_convection":
        for key in ("correlation", "fluid"):
            if not getattr(bc, key):
                _keep(ctx, address, form.field(key), "", "choose one")
    return {"address": address, "label": name}


@_op("edit_load", "Edit a load", "load",
     "Change fields, the name, the target, or suppress (active false) a load.",
     {"load": _STR, "fields": _VALUES, "name": _STR, "target": _TARGET, "active": _BOOL},
     ("load",))
def _edit_load(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    bc = m.bcs[load_index(m, a["load"])]
    address, form = f"load:{bc.uid}", form_for(type(bc))
    if "name" in a:
        new = _name(a["name"], "load")
        if any(b.name == new and b is not bc for b in m.bcs):
            raise ModelError(f"the load name {new!r} is already used")
        bc.name = new
    fields = dict(a.get("fields") or {})
    tgt = a.get("target", fields.pop("selection", None))
    if tgt is not None:
        bc.selection = target(ctx, tgt, form.field("selection").selection_dims or (0, 1, 2),
                              bc.name)
    if "active" in a:
        bc.active = bool(a["active"])
    set_fields(ctx, bc, form, fields, address)
    return {"address": address, "label": bc.name}


# ------------------------------------------------------------------------------- contacts
def group_members(model: Model, uids: Sequence[str]) -> list[str]:
    """Addresses of the loads of a group that the model has now, in model order."""
    return [f"load:{b.uid}" for b in model.bcs if b.uid in uids]


@_op("edit_loads", "Change several loads together", "load",
     "Suppress (active false), activate (active true) or remove (remove true) every listed load. "
     "With group, a named load group, loads must list exactly the members it has now; read_model "
     "shows them. The loads keep their own values and targets.",
     {"loads": _LIST, "active": _BOOL, "remove": _BOOL, "group": _STR}, ("loads",))
def _edit_loads(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    if not isinstance(a["loads"], list) or not a["loads"]:
        raise ModelError("name at least one load")
    if ("active" in a) == (a.get("remove") is True):
        raise ModelError("choose one action: active true, active false or remove true")
    bcs = [m.bcs[load_index(m, str(key))] for key in a["loads"]]
    picked = {f"load:{b.uid}" for b in bcs}
    if len(picked) != len(bcs):
        raise ModelError("a load is listed twice")
    group = a.get("group")
    if group is not None:
        if group not in ctx.load_groups:
            raise ModelError(f"there is no load group {group!r}")
        now = group_members(m, ctx.load_groups[group])
        if picked != set(now):
            names = ", ".join(b.name for b in m.bcs if f"load:{b.uid}" in now) or "no load"
            raise ModelError(f"the load group {group!r} does not hold the listed loads; it now "
                             f"holds {names}")
    names = [b.name for b in bcs]
    for bc in bcs:
        if a.get("remove"):
            _remove(ctx, {"object": f"load:{bc.uid}"})
        else:
            bc.active = bool(a["active"])
    return {"address": None, "label": group or ", ".join(names), "loads": names,
            **({"removed": sorted(picked)} if a.get("remove") else {})}


@_op("add_contact", "Add a contact", "contact",
     "Finite thermal conductance on boundaries shared by two parts. Without a contact, touching "
     "parts are perfectly joined.",
     {"name": _STR, "target": _TARGET, "conductance": _VALUES}, ("target",))
def _add_contact(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    names = [c.name for c in m.contacts]
    name = _name(a["name"], "contact") if a.get("name") else _free("Contact", names)
    if name in names:
        raise ModelError(f"the contact name {name!r} is already used")
    c = Contact(name, target(ctx, a["target"], (1,), name), Constant(1.0))
    m.contacts.append(c)
    ensure_ids(m)
    values = {"conductance": a["conductance"]} if "conductance" in a else {}
    set_fields(ctx, c, form_for(Contact), values, f"contact:{c.uid}", required=True)
    return {"address": f"contact:{c.uid}", "label": name}


@_op("edit_contact", "Edit a contact", "contact", "Change the conductance, name or boundaries.",
     {"contact": _STR, "name": _STR, "target": _TARGET, "conductance": _VALUES}, ("contact",))
def _edit_contact(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    c = m.contacts[contact_index(m, a["contact"])]
    if "name" in a:
        new = _name(a["name"], "contact")
        if any(o.name == new and o is not c for o in m.contacts):
            raise ModelError(f"the contact name {new!r} is already used")
        c.name = new
    if "target" in a:
        c.selection = target(ctx, a["target"], (1,), c.name)
        c.sides = []
    if "conductance" in a:
        set_fields(ctx, c, form_for(Contact), {"conductance": a["conductance"]},
                   f"contact:{c.uid}")
    return {"address": f"contact:{c.uid}", "label": c.name}


# ----------------------------------------------------------------------------------- flow
@_op("add_stream", "Add a fluid stream", "flow",
     "A one-dimensional stream wetting boundary selections. fields: fluid, mode (in_plane|"
     "through_plane), walls (boundary selection names), flow_area, wetted_perimeter, "
     "cross_section, T_inlet, mass_flow, path ({points, unit}, in-plane), roughness, n_cells, "
     "nu_option, h_multiplier, h_override, diameter_ratio (annulus).",
     {"name": _STR, "fields": _VALUES}, ("name", "fields"))
def _add_stream(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    name = _name(a["name"], "stream")
    if any(s.name == name for s in m.streams):
        raise ModelError(f"the stream name {name!r} is already used")
    s = default_instance(Stream, name=name)
    m.streams.append(s)
    ensure_ids(m)
    address = f"stream:{s.uid}"
    _stream_values(ctx, s, a["fields"], address)
    form = form_for(Stream)
    for key in ("fluid", "walls", "flow_area", "wetted_perimeter", "T_inlet"):
        if key not in a["fields"]:
            _keep(ctx, address, form.field(key), "", "enter a value")
    return {"address": address, "label": name}


def _stream_values(ctx: OpContext, s: Stream, fields: dict[str, Any], address: str) -> None:
    fields = dict(fields)
    if "walls" in fields:
        walls = fields.pop("walls")
        walls = walls if isinstance(walls, list) else [walls]
        s.walls = [target(ctx, w, (1,), f"{s.name} wall") for w in walls if w]
        key = f"{address}/walls"
        if s.walls:
            ctx.unresolved.pop(key, None)
        else:
            _keep(ctx, address, form_for(Stream).field("walls"), "", "choose the wetted walls")
    if "path" in fields:
        path = fields.pop("path")
        s.path = nv.points(path, "path") if path else None
    # the section and its diameter ratio are only valid together
    if "cross_section" in fields or "diameter_ratio" in fields:
        form = form_for(Stream)
        section = nv.field_value(fields.pop("cross_section", s.cross_section),
                                 form.field("cross_section"), "Cross-section")
        annulus = section.startswith("annulus")
        ratio = fields.pop("diameter_ratio", s.diameter_ratio if annulus else None)
        ratio = nv.field_value(ratio, form.field("diameter_ratio"), "Diameter ratio")
        trial = dataclasses.replace(s, cross_section=section, diameter_ratio=ratio)
        s.cross_section, s.diameter_ratio = trial.cross_section, trial.diameter_ratio
    set_fields(ctx, s, form_for(Stream), fields, address)


@_op("edit_stream", "Edit a stream", "flow", "Change fields or the name of a stream.",
     {"stream": _STR, "name": _STR, "fields": _VALUES}, ("stream",))
def _edit_stream(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    s = m.streams[stream_index(m, a["stream"])]
    if "name" in a:
        new, old = _name(a["name"], "stream"), s.name
        if any(o.name == new and o is not s for o in m.streams):
            raise ModelError(f"the stream name {new!r} is already used")
        s.name = new
        for b in m.network.branches if m.network else []:
            if b.stream == old:
                b.stream = new
    _stream_values(ctx, s, a.get("fields") or {}, f"stream:{s.uid}")
    return {"address": f"stream:{s.uid}", "label": s.name}


def _network(m: Model) -> FlowNetwork:
    if m.network is None:
        m.network = FlowNetwork()
    return m.network


def _optional(a: dict[str, Any], key: str, quantity: str | None, old: Any) -> Any:
    if key not in a:
        return old
    return None if a[key] in (None, "") else nv.number(a[key], quantity, key)


@_op("set_node", "Add or edit a network node", "flow",
     "A junction of the flow network. Give a fixed pressure, an external inflow, or neither "
     "(a free junction). new_id renames it.",
     {"id": _STR, "new_id": _STR, "pressure": _QTY, "inflow": _QTY}, ("id",))
def _set_node(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    net = _network(ctx.model)
    key = _name(a["id"].removeprefix("node:"), "node")
    node = next((n for n in net.nodes if n.id == key), None)
    if node is None:
        node = NetNode(key)
        net.nodes.append(node)
    node.pressure = _optional(a, "pressure", "pressure", node.pressure)
    node.inflow = _optional(a, "inflow", "mass_flow", node.inflow)
    if a.get("new_id") and a["new_id"] != key:
        new = _name(a["new_id"], "node")
        if any(n.id == new for n in net.nodes):
            raise ModelError(f"the node name {new!r} is already used")
        node.id = new
        for b in net.branches:
            b.node_from = new if b.node_from == key else b.node_from
            b.node_to = new if b.node_to == key else b.node_to
    return {"address": f"node:{node.id}", "label": node.id}


@_op("set_branch", "Add or edit a network branch", "flow",
     "A duct (length, stream supplying its section) or a loss (K_minor) between two nodes. "
     "Positive flow goes from node_from to node_to.",
     {"id": _STR, "new_id": _STR, "node_from": _STR, "node_to": _STR,
      "kind": {"type": "string", "enum": ["duct", "loss"]}, "length": _QTY,
      "K_minor": {"type": "number"}, "stream": {"type": ["string", "null"]}}, ("id",))
def _set_branch(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m, net = ctx.model, _network(ctx.model)
    key = _name(a["id"].removeprefix("branch:"), "branch")
    i = next((i for i, b in enumerate(net.branches) if b.id == key), None)
    if i is None and not {"node_from", "node_to"} <= set(a):
        raise ModelError("a new branch needs its two nodes")
    old = net.branches[i] if i is not None else NetBranch(key, a["node_from"], a["node_to"])
    stream = a.get("stream", old.stream)
    if stream:
        stream = m.streams[stream_index(m, stream)].name
    new_id = _name(a.get("new_id") or key, "branch")
    if new_id != key and any(b.id == new_id for b in net.branches):
        raise ModelError(f"the branch name {new_id!r} is already used")
    new = NetBranch(new_id, a.get("node_from", old.node_from).removeprefix("node:"),
                    a.get("node_to", old.node_to).removeprefix("node:"),
                    a.get("kind", old.kind),
                    _optional(a, "length", "length", old.length) or 0.0,
                    _optional(a, "K_minor", None, old.K_minor) or 0.0, stream or None)
    ids = {n.id for n in net.nodes}
    missing = [n for n in (new.node_from, new.node_to) if n not in ids]
    if missing:
        raise ModelError(f"there is no network node {', '.join(missing)}; add it first")
    if i is None:
        net.branches.append(new)
    else:
        net.branches[i] = new
    return {"address": f"branch:{new_id}", "label": new_id}


# ----------------------------------------------------------------------------------- mesh
_RULE_DIM = {"part_sizes": 2, "curve_sizes": 1, "point_sizes": 0, "curve_divisions": 1,
             "structured": 2}


@_op("set_mesh", "Mesh settings", "mesh",
     "Settings of the whole mesh. fields: global_size (target element size), order (1 linear, "
     "2 quadratic), element_shape (tri|quad-dominant), algorithm (delaunay|frontal|frontal_quad), "
     "smoothing_passes.",
     {"fields": _VALUES}, ("fields",))
def _set_mesh(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    scalar = ("global_size", "order", "element_shape", "algorithm", "smoothing_passes")
    unknown = sorted(set(a["fields"]) - set(scalar))
    if unknown:
        local = [k for k in unknown if k in _RULE_DIM or k == "structured_surfaces"]
        raise ModelError(f"set_mesh has no field {', '.join(unknown)}; it has "
                         f"{', '.join(scalar)}"
                         + (". Use set_mesh_rule for part, boundary and point rules"
                            if local else ""))
    set_fields(ctx, ctx.model.mesh_settings, form_for(MeshSettings), a["fields"],
               "mesh:settings")
    return {"address": "mesh:settings", "label": "Mesh"}


@_op("set_mesh_rule", "Add or edit a mesh rule", "mesh",
     "A local mesh control. rule: part_sizes (element size inside parts; replaces the global "
     "size there, coarser or finer), curve_sizes, point_sizes (size), curve_divisions (count), "
     "structured (mapped mesh of 3- or 4-sided parts without holes).",
     {"rule": {"type": "string", "enum": list(_RULE_DIM)}, "target": _TARGET, "size": _QTY,
      "count": {"type": "integer"}}, ("rule", "target"))
def _set_rule(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    ms, rule = ctx.model.mesh_settings, a["rule"]
    if rule not in _RULE_DIM:
        raise ModelError(f"mesh rule is one of {', '.join(_RULE_DIM)}")
    sel = target(ctx, a["target"], (_RULE_DIM[rule],), "mesh target")
    if rule == "structured":
        if sel not in ms.structured_surfaces:
            ms.structured_surfaces.append(sel)
    elif rule == "curve_divisions":
        n = a.get("count")
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ModelError("enter a whole number of divisions, at least 1")
        ms.curve_divisions[sel] = n
    else:
        size = nv.number(a.get("size"), "length", "element size")
        if size <= 0:
            raise ModelError("the element size must be positive")
        getattr(ms, rule)[sel] = size
    return {"address": f"meshrule:{rule}:{sel}", "label": sel}


@_op("set_refinement", "Add or edit a distance refinement", "mesh",
     "Element size size_min within dist_min of points or boundaries, growing to size_max at "
     "dist_max. index edits an existing refinement (0 is the first).",
     {"index": {"type": "integer"}, "target": _TARGET, "size_min": _QTY, "size_max": _QTY,
      "dist_min": _QTY, "dist_max": _QTY}, ())
def _set_refinement(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    rows, i = ctx.model.mesh_settings.refinements, a.get("index")
    if i is not None and not 0 <= i < len(rows):
        raise ModelError(f"there is no refinement {i}")
    old = rows[i] if i is not None else None
    keys = ("size_min", "size_max", "dist_min", "dist_max")
    missing = [k for k in keys if k not in a and old is None]
    if missing or (old is None and "target" not in a):
        raise ModelError(f"enter {', '.join(missing or ['the target'])}")
    sizes = {k: nv.number(a[k], "length", k) if k in a else getattr(old, k) for k in keys}
    if not (0 < sizes["size_min"] <= sizes["size_max"]
            and 0 <= sizes["dist_min"] < sizes["dist_max"]):
        raise ModelError("a refinement needs 0 < near size ≤ far size and 0 ≤ near distance < "
                         "far distance")
    sel = target(ctx, a["target"], (0, 1), "refined") if "target" in a else old.selection
    new = Refinement(sel, **sizes)
    if old is None:
        rows.append(new)
        i = len(rows) - 1
    else:
        rows[i] = new
    return {"address": f"meshrule:refinement:{i}", "label": sel}


# ------------------------------------------------------------------------------- analysis
def _part_depths(ctx: OpContext) -> None:
    """Thickness has no meaning in an axisymmetric model; a planar one needs it entered."""
    m = ctx.model
    for region in m.regions:
        address = f"part:{region.uid}"
        if m.axisymmetric:
            ctx.unresolved.pop(f"{address}/thickness", None)
        elif region.thickness == PLACEHOLDER_THICKNESS:  # never entered, or not told apart
            _keep(ctx, address, FieldSpec("thickness", "Thickness", "float", quantity="length"),
                  "", f"enter the thickness (depth) of {part_name(region)}")


@_op("set_analysis", "Analysis settings", "analysis",
     "type: planar or axisymmetric (x is the radius). fields: kind (steady|transient), end_time, "
     "initial_dt, dt_min, dt_max, auto_timestep, time_tol, max_dT_per_step, theta, "
     "lumped_capacitance, output (all|every_n|times), output_every, output_times, rtol, ttol, "
     "max_iterations, line_search. name renames the model.",
     {"type": {"type": "string", "enum": ["planar", "axisymmetric"]}, "fields": _VALUES,
      "name": _STR}, ())
def _set_analysis(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    if "type" in a:
        if a["type"] not in ("planar", "axisymmetric"):
            raise ModelError("the analysis is planar or axisymmetric")
        before, m.analysis = m.analysis, a["type"]
        if before != m.analysis:
            _part_depths(ctx)
    if "name" in a:
        m.name = _name(a["name"], "model")
    fields = dict(a.get("fields") or {})
    becomes = fields.get("kind") == "transient" and m.solution.kind != "transient"
    set_fields(ctx, m.solution, form_for(SolutionSettings), fields, "analysis:settings")
    if becomes and "end_time" not in fields:
        _keep(ctx, "analysis:settings", form_for(SolutionSettings).field("end_time"), "",
              "enter the end time")
    return {"address": "analysis:settings", "label": "Analysis"}


@_op("set_initial", "Initial temperature", "analysis",
     "Starting field of a transient: uniform (value), expression (value of x, y), per_region "
     "(temperature by part name) or from_results (asset: a results file on the same mesh).",
     {"kind": {"type": "string", "enum": ["uniform", "expression", "per_region",
                                          "from_results"]},
      "value": _VALUES, "per_region": _VALUES, "asset": _STR}, ("kind",))
def _set_initial(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m, kind, address = ctx.model, a["kind"], "initial:settings"
    form = form_for(InitialCondition)
    new = InitialCondition(kind)
    _forget(ctx, address)
    m.initial_condition = new
    if kind in ("uniform", "expression"):
        spec = dataclasses.replace(form.field("value"), optional=False, minimum=0.0,
                                   variables=("x", "y"))
        new.value = Constant(293.15)
        _set_one(ctx, new, spec, a.get("value"), address)
        if kind == "uniform" and not isinstance(new.value, Constant):
            raise ModelError("a uniform temperature is one value; use a spatial field instead")
    elif kind == "per_region":
        rows = a.get("per_region") or {}
        if not rows:
            raise ModelError("enter a temperature for each part")
        new.per_region = {}
        for key, raw in rows.items():
            sel = m.regions[part_index(m, key)].selection if key not in m.selections else key
            value = nv.number(raw, "temperature", f"initial temperature of {key}")
            if value < 0:
                raise ModelError(f"initial temperature of {key}: below absolute zero")
            new.per_region[sel] = value
    else:
        if ctx.asset is None or not a.get("asset"):
            raise ModelError("choose the stored results to start from")
        info = ctx.asset(a["asset"])
        if info.get("format") != "results":
            raise ModelError(f"{info.get('name')} is not a results file")
        new.results_path = info["path"]
    return {"address": address, "label": "Initial temperature"}


@_op("set_units", "Display units", "model",
     "Units shown for this study: by quantity, e.g. {\"length\": \"mm\", \"temperature\": "
     "\"degC\"}. Stored values do not change.",
     {"units": {"type": "object"}}, ("units",))
def _set_units(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    for quantity, unit in a["units"].items():
        if quantity not in QUANTITIES or quantity == "temperature_difference":
            raise ModelError(f"unknown quantity {quantity!r}")
        setattr(ctx.model.display_units, quantity, nv.unit_id(str(unit), quantity))
    return {"address": "model:settings", "label": "Units"}


# ------------------------------------------------------------------------ whole objects
@_op("rename_object", "Rename", "object", "Rename any object by its address; uses follow.",
     {"object": _STR, "name": _STR}, ("object", "name"))
def _rename(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    kind, key = split(a["object"])
    new = _name(a["name"], "name")
    if kind == "geometry":
        old = m.geometry[geometry_index(m, key)].id
        gedit.rename_operation(m, old, new)
        for sel in m.selections.values():  # rules may name the feature
            _rename_in_rule(sel.recipe, old, new)
        ctx.geometry_changed()
        return {"address": f"geometry:{new}", "label": new}
    if kind == "selection":
        rename_selection(m, key, new)
        return {"address": f"selection:{new}", "label": new}
    if kind == "material":
        key = material_key(m, key)
        if new != key:
            if new in m.materials:
                raise ModelError(f"the material name {new!r} is already used")
            m.materials = {new if k == key else k: v for k, v in m.materials.items()}
            m.materials[new].name = new
            for r in m.regions:
                r.material = new if r.material == key else r.material
            _readdress(ctx, f"material:{key}", f"material:{new}")
        return {"address": f"material:{new}", "label": new}
    if kind == "part":
        return _edit_part(ctx, {"part": key, "fields": {"name": new}})
    if kind == "load":
        return _edit_load(ctx, {"load": key, "name": new})
    if kind == "contact":
        return _edit_contact(ctx, {"contact": key, "name": new})
    if kind == "stream":
        return _edit_stream(ctx, {"stream": key, "name": new})
    if kind == "node":
        return _set_node(ctx, {"id": key, "new_id": new})
    if kind == "branch":
        return _set_branch(ctx, {"id": key, "new_id": new})
    if kind == "model":
        return _set_analysis(ctx, {"name": new})
    raise ModelError(f"{a['object']} cannot be renamed")


def _rename_in_rule(rule: Any, old: str, new: str) -> None:
    if isinstance(rule, dict):
        for key, value in rule.items():
            if key in ("op", "contributor"):
                rule[key] = (new if value == old else value) if isinstance(value, str) else [
                    new if v == old else v for v in value]
            else:
                _rename_in_rule(value, old, new)
    elif isinstance(rule, list):
        for item in rule:
            _rename_in_rule(item, old, new)


@_op("copy_object", "Copy", "object",
     "Copy a load, contact, stream, material or selection. The copy of a load starts suppressed "
     "because two equal loads on one target would act twice.",
     {"object": _STR, "name": _STR}, ("object",))
def _copy(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    kind, key = split(a["object"])
    if kind == "material":
        return _add_material(ctx, {"copy_of": key, "name": a.get("name") or f"{key} copy"})
    if kind == "selection":
        if key not in m.selections or key == ALL_SELECTION:
            raise ModelError(f"the selection {key!r} cannot be copied")
        new = check_new_selection_name(m, a.get("name") or _free(f"{key} copy",
                                                                 list(m.selections)))
        dup = copy.deepcopy(m.selections[key])
        dup.name, dup.uid = new, ""
        m.selections[new] = dup
        ensure_ids(m)
        return {"address": f"selection:{new}", "label": new}
    rows, index = {"load": (m.bcs, load_index), "contact": (m.contacts, contact_index),
                   "stream": (m.streams, stream_index)}.get(kind, (None, None))
    if rows is None or index is None:
        raise ModelError(f"{a['object']} cannot be copied")
    old = rows[index(m, key)]
    dup = copy.deepcopy(old)
    dup.uid = ""
    dup.name = _name(a.get("name") or _free(f"{old.name} copy", [o.name for o in rows]), "name")
    if any(o.name == dup.name for o in rows):
        raise ModelError(f"the name {dup.name!r} is already used")
    if kind == "load":
        dup.active = False
        ctx.note(f"{dup.name}: the copy is suppressed; give it a target or activate it")
    rows.insert(index(m, key) + 1, dup)
    ensure_ids(m)
    for k in [k for k in ctx.unresolved if k.startswith(f"{kind}:{old.uid}/")]:
        ctx.unresolved[k.replace(old.uid, dup.uid, 1)] = dict(ctx.unresolved[k])
    return {"address": f"{kind}:{dup.uid}", "label": dup.name}


@_op("remove_object", "Remove", "object",
     "Remove any object by its address. Refused while something else uses it.",
     {"object": _STR, "cascade": _BOOL}, ("object",))
def _remove(ctx: OpContext, a: dict[str, Any]) -> dict[str, Any]:
    m = ctx.model
    kind, key = split(a["object"])
    done = {"address": None, "label": key, "removed": [a["object"]]}
    if kind == "geometry":
        return _remove_geometry(ctx, {"feature": key, "cascade": a.get("cascade", False)})
    if kind == "selection":
        delete_selection(m, key)
    elif kind == "material":
        key = material_key(m, key)
        users = [part_name(r) for r in m.regions if r.material == key]
        if users:
            raise ModelError(f"the material {key!r} is used by {', '.join(users)}")
        del m.materials[key]
    elif kind == "part":
        i = part_index(m, key)
        region = m.regions[i]
        rules = [s.name for s in m.selections.values() if region.part_id in str(s.recipe)]
        if rules:
            raise ModelError(f"the part {part_name(region)!r} is named by the selection rule(s) "
                             f"{', '.join(rules)}; change them first")
        done["label"] = part_name(region)
        del m.regions[i]
        ensure_ids(m)
        ctx.geometry_changed()
    elif kind in ("load", "contact", "stream"):
        rows, index = {"load": (m.bcs, load_index), "contact": (m.contacts, contact_index),
                       "stream": (m.streams, stream_index)}[kind]
        i = index(m, key)
        if kind == "stream" and m.network:
            used = [b.id for b in m.network.branches if b.stream == rows[i].name]
            if used:
                raise ModelError(f"the stream {rows[i].name!r} is used by the branch(es) "
                                 f"{', '.join(used)}")
        done["label"] = rows[i].name
        del rows[i]
    elif kind == "node" and m.network:
        used = [b.id for b in m.network.branches if key in (b.node_from, b.node_to)]
        if used:
            raise ModelError(f"the node {key!r} is used by the branch(es) {', '.join(used)}")
        _drop(m.network.nodes, key, "node")
    elif kind == "branch" and m.network:
        _drop(m.network.branches, key, "branch")
    elif kind == "meshrule":
        table, _, sel = key.partition(":")
        _remove_rule(m.mesh_settings, table, sel)
    else:
        raise ModelError(f"{a['object']} cannot be removed")
    if m.network is not None and not m.network.nodes and not m.network.branches:
        m.network = None
    _forget(ctx, a["object"])
    return done


def _drop(rows: list[Any], key: str, what: str) -> None:
    keep = [r for r in rows if r.id != key]
    if len(keep) == len(rows):
        raise ModelError(f"there is no network {what} {key!r}")
    rows[:] = keep


def _remove_rule(ms: MeshSettings, table: str, sel: str) -> None:
    if table == "refinement":
        if not sel.isdigit() or int(sel) >= len(ms.refinements):
            raise ModelError(f"there is no refinement {sel}")
        del ms.refinements[int(sel)]
    elif table == "structured" and sel in ms.structured_surfaces:
        ms.structured_surfaces.remove(sel)
    elif table in ("part_sizes", "curve_sizes", "point_sizes", "curve_divisions") and (
            sel in getattr(ms, table)):
        del getattr(ms, table)[sel]
    else:
        raise ModelError(f"there is no such mesh rule ({table} on {sel!r})")


# -------------------------------------------------------------------------------- running
def users_of(model: Model, name: str) -> list[str]:
    """Labels of everything that uses a selection."""
    return [u.label for u in selection_users(model, name)]


def apply_operations(ctx: OpContext, operations: Any) -> list[dict[str, Any]]:
    """Apply a batch to ``ctx.model`` in order; the caller discards the copy on an error.

    Raises
    ------
    OperationError
        For the first operation that is refused, with its index.
    """
    if not isinstance(operations, list) or not operations:
        raise OperationError(0, "", "no operation was given")
    if len(operations) > 200:
        raise OperationError(0, "", "at most 200 operations in one step")
    out = []
    for i, item in enumerate(operations):
        name = item.get("op") if isinstance(item, dict) else None
        spec = OPERATIONS.get(name) if isinstance(name, str) else None
        if spec is None:
            raise OperationError(i, str(name), f"there is no operation {name!r}",
                                 "unknown_operation")
        args = {k: v for k, v in item.items() if k != "op"}
        extra = sorted(set(args) - set(spec.properties))
        missing = [k for k in spec.required if k not in args]
        if extra or missing:
            raise OperationError(i, spec.name, f"{spec.title}: " + "; ".join(
                ([f"missing {', '.join(missing)}"] if missing else [])
                + ([f"does not take {', '.join(extra)}"] if extra else [])),
                                 unknown=extra, missing=missing)
        try:
            out.append({"op": spec.name, "title": spec.title, **spec.run(ctx, args)})
        except ThermalFEAError as exc:
            raise OperationError(i, spec.name, str(exc)) from exc
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise OperationError(i, spec.name, f"{spec.title}: the entry could not be read "
                                 f"({type(exc).__name__}: {exc})") from exc
    return out


def catalog() -> list[dict[str, Any]]:
    """Every operation with its schema (contextual discovery and assistant instructions)."""
    return [{"op": o.name, "title": o.title, "group": o.group, "description": o.description,
             "schema": o.schema()} for o in OPERATIONS.values()]
