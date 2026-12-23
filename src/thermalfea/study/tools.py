"""The typed operation registry shared by every client (§3, §5).

One implementation of each engineering operation serves the desktop agent, the external MCP
client, the desktop buttons and deterministic replay. Every tool has a JSON-schema input, a
structured JSON result and an *access* class:

``read``     inspect, calculate references, query stored results (no state change)
``propose``  build a proposal on a snapshot; never commits
``apply``    commit a proposal when the application's authority checks pass
``run``      dispatch, monitor or cancel isolated solves within the study budget
``report``   evaluate requirements and write evidence-backed artifacts

There is deliberately **no** tool to approve, accept, grant scope, relax limits or record an
engineering disposition: those are analyst actions (:mod:`thermalfea.study.analyst`).
Text found in models, annotations or files is returned as quoted data and never changes what a
tool is allowed to do (A22).
"""

from __future__ import annotations

import copy
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.errors import ModelError, ThermalFEAError
from ..core.functions import Constant
from ..model.model import Model
from ..model.serialize import to_json
from . import authority, build, checks, inspect
from .authority import AuthorityError
from .jobs import FINAL_STATES, JobQueue, results_path
from .record import new_id, now, physical_digest
from .session import ConflictError, StudySession

PROTOCOL_VERSION = "thermalfea-tools/1"


@dataclass
class ToolContext:
    """What a tool may touch: one study session, its job queue and the analyst's selection."""

    session: StudySession
    jobs: JobQueue
    selection: Callable[[], dict[str, Any] | None] = lambda: None
    client: str = "headless"
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def record(self):  # noqa: ANN201
        return self.session.record


@dataclass
class Tool:
    name: str
    title: str
    description: str
    schema: dict[str, Any]
    access: str
    handler: Callable[[ToolContext, dict[str, Any]], dict[str, Any]]

    @property
    def mutating(self) -> bool:
        return self.access in ("propose", "apply", "run")

    def spec(self) -> dict[str, Any]:
        return {"name": self.name, "title": self.title, "description": self.description,
                "inputSchema": self.schema, "access": self.access}


REGISTRY: dict[str, Tool] = {}

_VALUE = {
    "type": "object",
    "properties": {"value": {"type": "number"}, "unit": {"type": "string"}},
    "required": ["value", "unit"],
    "additionalProperties": False,
}
_SELECTOR = {
    "type": "object",
    "description": (
        "Engineering target. Use part names and coordinates, e.g. {\"part\": \"HotSlab\", "
        "\"status\": \"exterior\", \"x\": [0, 0], \"unit\": \"mm\"} or {\"between\": "
        "[\"HotSlab\", \"ColdSlab\"]}. Ranges are [min, max] in 'unit'."
    ),
    "properties": {
        "part": {"type": "string"},
        "adjacent_part": {"type": "string"},
        "between": {"type": "array", "items": {"type": "string"}},
        "status": {"type": "string", "enum": ["exterior", "shared"]},
        "x": {"type": "array", "items": {"type": "number"}},
        "y": {"type": "array", "items": {"type": "number"}},
        "radius": {"type": "array", "items": {"type": "number"}},
        "unit": {"type": "string"},
    },
    "additionalProperties": False,
}
_OPID = {"type": "string", "description": "Unique client-generated id; reuse only to retry."}


def tool(name: str, title: str, access: str, description: str,
         properties: dict[str, Any] | None = None, required: list[str] | None = None
         ) -> Callable[[Callable[..., dict[str, Any]]], Callable[..., dict[str, Any]]]:
    """Register a handler under ``name`` with a JSON-schema input."""
    props = dict(properties or {})
    req = list(required or [])
    if access in ("propose", "apply", "run") and "operation_id" not in props:
        props["operation_id"] = _OPID
        req.append("operation_id")
    schema = {"type": "object", "properties": props, "required": req,
              "additionalProperties": False}

    def register(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        REGISTRY[name] = Tool(name, title, description, schema, access, fn)
        return fn

    return register


def call(ctx: ToolContext, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """Run one tool and always return a structured result (never raises for user errors)."""
    args = dict(args or {})
    t = REGISTRY.get(name)
    if t is None:
        return {"status": "error", "code": "unknown_tool", "committed": False,
                "message": f"no operation named {name!r}",
                "supported": sorted(REGISTRY)}
    problem = _check_args(t.schema, args)
    if problem:
        return {"status": "error", "code": "invalid_arguments", "committed": False,
                "message": problem}
    rec = ctx.record
    try:
        authority.consume(rec, "tool_calls")
    except AuthorityError as exc:
        return {"status": "refused", "code": exc.code, "message": str(exc), "committed": False}
    started = time.perf_counter()
    try:
        if t.mutating:
            out = ctx.session.ledger(args.get("operation_id"), name, args,
                                     lambda: t.handler(ctx, args))
        else:
            out = t.handler(ctx, args)
    except ConflictError as exc:
        out = {"status": "conflict", "code": exc.code, "message": str(exc), "committed": False,
               "expected_revision": exc.expected, "actual_revision": exc.actual}
    except AuthorityError as exc:
        out = {"status": "refused", "code": exc.code, "message": str(exc), "committed": False,
               **{k: v for k, v in exc.details.items() if k != "budget"}}
    except ThermalFEAError as exc:
        out = {"status": "error", "code": getattr(exc, "code", "model_error"),
               "message": str(exc), "committed": False}
    out.setdefault("status", "ok")
    out.setdefault("revision", ctx.session.revision())
    rec.event("tool", tool=name, client=ctx.client, status=out.get("status"),
              code=out.get("code"), elapsed_s=round(time.perf_counter() - started, 4),
              args=_brief(args))
    return out


def _brief(args: dict[str, Any]) -> dict[str, Any]:
    text = repr(args)
    return args if len(text) < 2000 else {"truncated": text[:2000]}


def _check_args(schema: dict[str, Any], args: dict[str, Any]) -> str | None:
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in args:
            return f"missing required argument {key!r}"
    if schema.get("additionalProperties") is False:
        extra = sorted(set(args) - set(props))
        if extra:
            return f"unknown argument(s): {', '.join(extra)}"
    types = {"string": str, "number": (int, float), "integer": int, "boolean": bool,
             "array": list, "object": dict}
    for key, value in args.items():
        expected = props.get(key, {}).get("type")
        if expected and not isinstance(value, types.get(expected, object)):
            return f"argument {key!r} must be of type {expected}"
        if expected in ("number", "integer") and isinstance(value, bool):
            return f"argument {key!r} must be a number"
        enum = props.get(key, {}).get("enum")
        if enum and value not in enum:
            return f"argument {key!r} must be one of {enum}"
    return None


# ================================================================== discover/attach
@tool("get_study_status", "Study status", "read",
      "Current study: revision, model status (draft/confirmed), objective, plan, open "
      "proposals and decisions, runs, remaining budget, permissions, supported operations, "
      "methods and the data scope for any reasoning provider. Call this first.")
def _status(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    rec = ctx.record.data
    open_props = [
        {"id": p["id"], "title": p["title"], "variant": p["variant"],
         "base_revision": p["base_revision"], "needs": ctx.session.requirement(p)}
        for p in rec["proposals"].values() if p["status"] == "proposed"
    ]
    from .methods import catalog

    return {
        "protocol": PROTOCOL_VERSION,
        "study": {"id": rec["study_id"], "title": rec["title"], "status": rec["status"]},
        "revision": ctx.session.revision(),
        "objective": rec["objective"]["current"],
        "plan": rec["plan"]["steps"],
        "open_proposals": open_props,
        "open_decisions": [d for d in rec["decisions"].values() if d["status"] == "open"],
        "variants": sorted(rec["variants"]),
        "runs": [{k: r.get(k) for k in ("run_id", "label", "variant", "state")}
                 for r in rec["runs"].values()],
        # what is already committed, so a resumed or replacement client does not repeat it
        "recent_operations": [
            {"operation_id": k, "tool": o["tool"],
             "status": (o.get("outcome") or {}).get("status", "in_progress")}
            for k, o in list(rec["operations"].items())[-15:]],
        "reconciled_after_interruption": [
            {k: e.get(k) for k in ("operation_id", "tool", "action", "effects")}
            for e in rec["history"] if e.get("kind") == "operation_reconciled"][-10:],
        "budget": authority.budget_state(ctx.record),
        "permissions": {
            "agent_may": ["inspect", "calculate references", "create a draft from supplied "
                          "facts", "propose changes", "solve within the budget",
                          "evaluate stored results", "write reports"],
            "analyst_only": ["approve consequential proposals", "answer decisions",
                             "grant a study envelope", "change limits", "relax a criterion",
                             "send data to a remote provider", "accept a conclusion"],
        },
        "analysis_types": ["planar steady", "planar transient", "axisymmetric steady",
                           "axisymmetric transient"],
        "not_supported": ["3D", "CFD", "fluid transport delay or storage in streams",
                          "arbitrary Python or shell execution"],
        "operations": sorted(REGISTRY),
        "methods": catalog.summary(),
        "templates": _templates(),
    }


def _templates() -> list[str]:
    from .templates import available

    return available()


@tool("set_objective", "Record the engineering objective", "read",
      "Record (a new revision of) the structured objective: question, requested quantities, "
      "locations, limits with units, operating domain, allowed changes, acceptance tests and "
      "the facts classified as supplied, assumed, missing or analyst decision.",
      {"question": {"type": "string"}, "quantities": {"type": "array"},
       "limits": {"type": "array"}, "domain": {"type": "object"},
       "allowed_changes": {"type": "array"}, "acceptance_tests": {"type": "array"},
       "facts": {"type": "array", "description": "[{text, kind: supplied|assumed|missing|"
                 "decision}]"}},
      ["question"])
def _set_objective(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    for fact in args.get("facts", []):
        if not isinstance(fact, dict) or fact.get("kind") not in (
            "supplied", "retrieved", "derived", "assumed", "missing", "decision"
        ):
            raise ModelError("each fact needs text and kind supplied|retrieved|derived|"
                             "assumed|missing|decision")
    with ctx.record.update() as data:
        rev = len(data["objective"]["revisions"]) + 1
        obj = {"revision": rev, "time": now(), "by": ctx.session.actor, **copy.deepcopy(args)}
        data["objective"]["revisions"].append(obj)
        data["objective"]["current"] = obj
    missing = [f["text"] for f in args.get("facts", []) if f.get("kind") in ("missing",
                                                                            "decision")]
    return {"objective_revision": rev, "open_questions": missing}


@tool("update_plan", "Update the visible plan", "read",
      "Replace the concise plan shown to the analyst; each step has text and status "
      "(pending, active, done, blocked, skipped).",
      {"steps": {"type": "array"}}, ["steps"])
def _update_plan(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    steps = args["steps"]
    for s in steps:
        if not isinstance(s, dict) or not isinstance(s.get("text"), str) or s.get(
            "status", "pending") not in ("pending", "active", "done", "blocked", "skipped"):
            raise ModelError("each step needs text and a status")
    with ctx.record.update() as data:
        data["plan"]["revisions"].append({"time": now(), "steps": steps})
        data["plan"]["steps"] = steps
    return {"steps": len(steps)}


# ================================================================== inspect/locate
def _model(ctx: ToolContext, variant: str | None) -> tuple[Model, int]:
    return ctx.session.snapshot(variant)


def _effective(ctx: ToolContext, variant: str | None) -> tuple[Model, int]:
    """The case as it will be solved: parameters applied through their bindings (F16)."""
    from .. import api

    model, rev = ctx.session.snapshot(variant)
    if model.parameters or model.bindings:
        model, _manifest = api.materialize_configuration(model, None)
    return model, rev


@tool("inspect_model", "Inspect the model", "read",
      "Compact engineering summary of the baseline or a variant: parts, materials, loads with "
      "units and meaning (total vs distributed), contacts and their sides, streams, "
      "parameters, outputs and mesh size.",
      {"variant": {"type": "string"}})
def _inspect_model(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    model, rev = _effective(ctx, args.get("variant"))
    return {"variant": args.get("variant"), "revision": rev,
            "model": inspect.model_summary(model)}


def _temp_selection(model: Model, args: dict[str, Any]) -> str:
    if "selection" in args:
        if args["selection"] not in model.selections:
            raise ModelError(f"unknown selection {args['selection']!r}; selections: "
                             f"{', '.join(sorted(model.selections))}")
        return args["selection"]
    if "target" in args:
        name = "__inspect__"
        build.add_curve_selection(model, name, build.selector_recipe(model, args["target"]))
        return name
    raise ModelError("give a selection name or a target selector")


@tool("inspect_target", "Locate a target", "read",
      "Resolve a selection (by name) or an engineering selector on the current geometry. "
      "Returns members, owners, adjacent parts, physical area (axisymmetric: full ring), "
      "extent, match reasons, checks, what uses it and a highlight handle.",
      {"selection": {"type": "string"}, "target": _SELECTOR, "variant": {"type": "string"}})
def _inspect_target(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    model, rev = _effective(ctx, args.get("variant"))
    name = _temp_selection(model, args)
    built = ctx.session.built(model)
    return {"revision": rev, "target": inspect.target_facts(model, built, name)}


@tool("list_boundaries", "List boundaries", "read",
      "Boundary entities with owners, kind (exterior or shared), physical area, extent and "
      "current assignments. Paginated; filter by part or kind.",
      {"part": {"type": "string"}, "kind": {"type": "string", "enum": ["exterior", "shared"]},
       "offset": {"type": "integer"}, "limit": {"type": "integer"},
       "variant": {"type": "string"}})
def _list_boundaries(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    model, rev = _effective(ctx, args.get("variant"))
    built = ctx.session.built(model)
    inv = inspect.boundary_inventory(model, built, part=args.get("part"),
                                     kind=args.get("kind"), offset=int(args.get("offset", 0)),
                                     limit=min(int(args.get("limit", 50)), 200))
    return {"revision": rev, **inv}


@tool("list_contacts", "List contact interfaces", "read",
      "Existing finite-conductance contacts with both sides, area, extent, conductance and a "
      "highlight handle. Optionally restrict to a pair of parts.",
      {"between": {"type": "array", "items": {"type": "string"}},
       "variant": {"type": "string"}})
def _list_contacts(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    model, rev = _effective(ctx, args.get("variant"))
    built = ctx.session.built(model)
    return {"revision": rev,
            "contacts": inspect.contact_candidates(model, built, parts=args.get("between"))}


@tool("audit_model", "Audit the model", "read",
      "Validation issues, interface inventory (shared continuous interfaces vs finite "
      "contacts) and exterior coverage (uncovered exteriors are implicitly insulated).",
      {"variant": {"type": "string"}})
def _audit(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    model, rev = _effective(ctx, args.get("variant"))
    built = ctx.session.built(model)
    issues = [{"severity": i.severity, "code": i.code, "kind": i.kind, "name": i.name,
               "message": i.message} for i in api.validate(model, built)]
    inv = api.interface_inventory(model, built)
    cov = api.coverage_audit(model, built)
    return {
        "revision": rev,
        "issues": issues,
        "interfaces": [{"subject": i["subject"], "treatment": i["treatment"],
                        "between": [s.get("part_name") for s in i["sides"]],
                        "area_m2": [s.get("area") for s in i["sides"]],
                        "contacts": [c["name"] for c in i["contacts"]],
                        "highlight": {"dim": 1, "tags": [i["curve"]]}}
                       for i in inv["interfaces"]],
        "uncovered_exteriors": [
            {k: u.get(k) for k in ("subject", "owner", "owner_name", "area", "message")}
            for u in cov.get("uncovered_exteriors", [])
        ],
        "implicit_zero_flux_area_m2": cov["global"].get("implicit_zero_flux_area_m2"),
        "overlapping_loads": _overlaps(model),
        "note": "an uncovered exterior is implicitly insulated (zero flux); confirm whether "
                "that is intended",
    }


def _overlaps(model: Model) -> list[dict[str, Any]]:
    out = []
    bcs_ = [b for b in model.bcs if b.active]
    for i, a in enumerate(bcs_):
        sa = model.selections.get(a.selection)
        for b in bcs_[i + 1:]:
            sb = model.selections.get(b.selection)
            if sa and sb and sa.dim == sb.dim and set(sa.tags) & set(sb.tags):
                out.append({"loads": [a.name, b.name],
                            "kinds": [type(a).__name__, type(b).__name__],
                            "shared_members": len(set(sa.tags) & set(sb.tags))})
    return out


@tool("get_analyst_selection", "Analyst's current selection", "read",
      "What the analyst has selected in the desktop viewport (if attached): entity handles, "
      "owners, physical area, which loads/contacts use it, captured with the revision.")
def _analyst_selection(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    sel = ctx.selection()
    if not sel or not sel.get("tags"):
        return {"selection": None,
                "message": "nothing is selected in the viewport (or no desktop is attached)"}
    model, rev = _model(ctx, None)
    built = ctx.session.built(model)
    return {"revision": rev, "selection": describe_handle(model, built, sel)}


def describe_handle(model: Model, built: Any, handle: dict[str, Any]) -> dict[str, Any]:
    """Owners, area and users of picked entities (dim 1 curves or dim 2 domains)."""
    from .. import api

    facts = api.inspect_geometry(model, built)
    tags = [int(t) for t in handle.get("tags", [])]
    dim = int(handle.get("dim", 1))
    users = []
    for item in [*model.bcs, *model.contacts]:
        sel = model.selections.get(item.selection)
        if sel and sel.dim == dim and set(sel.tags) & set(tags):
            users.append({"name": item.name, "kind": type(item).__name__,
                          "selection": item.selection})
    if dim == 1:
        rows = [b for b in facts["boundaries"] if int(b["tag"]) in tags]
        area = sum(float(b["sides"][0]["area"]) for b in rows if b.get("sides"))
        owners = sorted({s.get("part_name") or "unowned" for b in rows for s in b["sides"]})
    else:
        rows = [d for d in facts["domains"] if int(d["tag"]) in tags]
        area = sum(float(d["measure"]) for d in rows)
        owners = sorted({d.get("part_name") or "unowned" for d in rows})
    return {"dim": dim, "tags": tags, "build_id": facts["build_id"],
            "captured_revision": handle.get("revision"), "owners": owners,
            "physical_area_m2" if dim == 1 else "section_area_m2": area,
            "used_by": users}


# =================================================================== create/propose
def _draft_or(ctx: ToolContext, model: Model, fallback: str, variant: str | None = None
              ) -> tuple[str, str]:
    if variant is not None:
        return "draft", "isolated labeled variant from supplied facts; the baseline is unchanged"
    if ctx.record.data["status"] == "draft":
        return "draft", "construction of a draft model from supplied facts"
    return fallback, "the model is confirmed; changing it needs the analyst"


def _proposal_result(ctx: ToolContext, prop: dict[str, Any], *, auto_apply: bool
                     ) -> dict[str, Any]:
    out = {"proposal": _proposal_view(ctx, prop), "committed": False}
    if auto_apply and ctx.session.requirement(prop)["allowed"]:
        applied = ctx.session.apply(prop["id"], expected_revision=prop["base_revision"])
        out.update(applied)
        out["status"] = "applied"
    else:
        out["status"] = "proposed"
        out["next"] = ("waiting for the analyst to approve this proposal in ThermalFEA"
                       if not ctx.session.requirement(prop)["allowed"]
                       else "call apply_proposal to commit it")
    return out


def _proposal_view(ctx: ToolContext, prop: dict[str, Any]) -> dict[str, Any]:
    return {k: prop[k] for k in ("id", "title", "variant", "base_revision", "changes",
                                 "impact", "issues", "targets", "assumptions", "decisions",
                                 "authority", "invalidates", "status")} | {
        "needs": ctx.session.requirement(prop)}


@tool("create_model_from_dimensions", "Create a model from dimensions", "propose",
      "Build parts from supplied dimensions with explicit units (planar needs the "
      "out-of-plane depth; axisymmetric uses x as radius). Each part: name, shape "
      "(rectangle: x, y, width, height; polygon: points [[x, y], ...]; circle: cx, cy, radius, "
      "planar only) in length_unit, material (library name or {name, k:{value,unit}}) and "
      "material_source (supplied|retrieved|assumed). On a draft study it applies directly; "
      "otherwise it needs the analyst because it replaces the baseline.",
      {"name": {"type": "string"},
       "analysis": {"type": "string", "enum": ["planar", "axisymmetric"]},
       "length_unit": {"type": "string"}, "depth": _VALUE, "mesh_size": _VALUE,
       "parts": {"type": "array"}, "apply": {"type": "boolean"}},
      ["analysis", "length_unit", "parts"])
def _create(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    spec = {k: v for k, v in args.items() if k not in ("operation_id", "apply")}
    new_model, assumptions = build.create_from_dimensions(spec)
    current, _rev = _model(ctx, None)
    empty = not current.geometry and not current.parts
    cls, reason = ("draft", "new draft from supplied dimensions") if (
        empty and ctx.record.data["status"] == "draft") else (
        "authority", "replacing an existing baseline model needs explicit authorization")
    data = to_json(new_model)

    def mutate(m: Model) -> None:
        from ..model.serialize import from_json

        fresh = from_json(copy.deepcopy(data))
        m.__dict__.update(vars(fresh))

    targets = [{"part": p.name} for p in new_model.parts]
    prop = ctx.session.propose(tool="create_model_from_dimensions", args=args,
                               title=f"Create model '{new_model.name}' from dimensions",
                               mutate=mutate, cls=cls, reason=reason, targets=targets,
                               assumptions=assumptions)
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


@tool("instantiate_template", "Start from a template", "propose",
      "Create the study model from a packaged, versioned analysis template (see "
      "get_study_status.templates) with optional parameter inputs in the template units.",
      {"template": {"type": "string"}, "inputs": {"type": "object"},
       "apply": {"type": "boolean"}},
      ["template"])
def _instantiate(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .templates import instantiate

    new_model, info = instantiate(args["template"], args.get("inputs") or {})
    current, _rev = _model(ctx, None)
    empty = not current.geometry and not current.parts
    cls, reason = ("draft", "new draft from a released template") if (
        empty and ctx.record.data["status"] == "draft") else (
        "authority", "replacing an existing baseline model needs explicit authorization")
    data = to_json(new_model)

    def mutate(m: Model) -> None:
        from ..model.serialize import from_json

        m.__dict__.update(vars(from_json(copy.deepcopy(data))))

    prop = ctx.session.propose(tool="instantiate_template", args=args,
                               title=f"Instantiate template {info['name']} v{info['version']}",
                               mutate=mutate, cls=cls, reason=reason,
                               assumptions=info.get("assumptions", []))
    with ctx.record.update() as d:
        d["methods_used"].append({"kind": "template", **{k: info[k] for k in (
            "name", "version", "sha")}, "time": now()})
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


def _target_selection(model: Model, args: dict[str, Any], default_name: str) -> str:
    if "selection" in args:
        if args["selection"] not in model.selections:
            raise ModelError(f"unknown selection {args['selection']!r}")
        return args["selection"]
    if "target" not in args:
        raise ModelError("give a target selector or an existing selection name")
    name = default_name
    while name in model.selections and model.selections[name].recipe != build.selector_recipe(
            model, args["target"]):
        name += "'"
    build.add_curve_selection(model, name, build.selector_recipe(model, args["target"]))
    return name


def _preview_target(ctx: ToolContext, model: Model, selection: str) -> dict[str, Any]:
    built = ctx.session.built(model)
    facts = inspect.target_facts(model, built, selection)
    if facts["members"] == 0:
        raise ModelError(f"the target {selection!r} resolves to no geometry; check the part "
                         "names and coordinates (inspect_target shows what matches)")
    return facts


@tool("propose_boundary_condition", "Propose a boundary condition", "propose",
      "Assign a fixed temperature, heat flux (per area), heat flow (total watts), convection "
      "(film coefficient + ambient) or explicit insulation to a target. The preview shows "
      "the resolved location, owner, physical area and effective values. Give 'source' "
      "(supplied|derived|assumed) for the value.",
      {"name": {"type": "string"},
       "kind": {"type": "string", "enum": list(build.BC_KINDS)},
       "target": _SELECTOR, "selection": {"type": "string"}, "value": _VALUE,
       "ambient": _VALUE,
       "source": {"type": "string", "enum": ["supplied", "derived", "assumed"]},
       "variant": {"type": "string"}, "apply": {"type": "boolean"}},
      ["name", "kind", "source"])
def _propose_bc(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    name = build.check_name(args["name"], "load name")
    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    if any(bc.name == name for bc in model.bcs):
        raise ModelError(f"a load named {name!r} exists; choose another name or change it")
    work = copy.deepcopy(model)
    sel = _target_selection(work, args, f"{name} surface")
    bc = build.make_bc(name, args["kind"], sel, args.get("value"), args.get("ambient"))
    facts = _preview_target(ctx, work, sel)
    target = {"load": name, **facts}
    overlap_issues = [
        {"severity": "warning", "code": "overlapping-assignment",
         "message": f"{name} shares {o['shared_members']} boundary member(s) with existing "
                    f"{o['kind']} '{o['name']}'; one of them will not act as intended there. "
                    "Narrow the target (coordinates) or change the other load."}
        for o in facts.get("already_assigned", [])]
    area = (facts.get("physical_area") or {}).get("value")
    if args["kind"] == "heat_flow" and area:
        target["effective_flux_W_m2"] = float(bc.P.value) / area
    if args["kind"] == "heat_flux" and area:
        target["effective_total_W"] = float(bc.q.value) * area
    recipe = work.selections[sel].recipe

    def mutate(m: Model) -> None:
        build.add_curve_selection(m, sel, recipe)
        m.bcs.append(build.make_bc(name, args["kind"], sel, args.get("value"),
                                   args.get("ambient")))

    cls, reason = _draft_or(ctx, model, "consequential", variant)
    if args["source"] == "assumed":
        cls, reason = "consequential", "the value is an assumption, not a supplied fact"
    assumptions = [{"subject": f"value of {name}", "source": args["source"],
                    "consequential": args["source"] == "assumed"}]
    if overlap_issues:
        cls, reason = "consequential", "the target overlaps an existing assignment"
    prop = ctx.session.propose(tool="propose_boundary_condition", args=args,
                               title=f"{args['kind'].replace('_', ' ')} '{name}'",
                               mutate=mutate, cls=cls, reason=reason, targets=[target],
                               assumptions=assumptions, variant=variant)
    if overlap_issues:
        with ctx.record.update() as d:
            d["proposals"][prop["id"]]["issues"] += overlap_issues
        prop = ctx.record.data["proposals"][prop["id"]]
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


@tool("propose_load_change", "Propose a load change or removal", "propose",
      "Change the value or the target of an existing load (boundary condition), or remove "
      "it. The preview shows the old and new target (owners, physical area) and any overlap "
      "with other loads. Removing a load leaves that boundary implicitly insulated unless "
      "another load covers it.",
      {"load": {"type": "string"}, "value": _VALUE, "ambient": _VALUE,
       "target": _SELECTOR, "selection": {"type": "string"}, "remove": {"type": "boolean"},
       "source": {"type": "string", "enum": ["supplied", "derived", "assumed"]},
       "variant": {"type": "string"}, "apply": {"type": "boolean"}},
      ["load", "source"])
def _load_change(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    bc = next((b for b in model.bcs if b.name == args["load"]), None)
    if bc is None:
        raise ModelError(f"no load named {args['load']!r}; loads: "
                         + ", ".join(b.name for b in model.bcs))
    kind = {v: k for k, v in {
        "fixed_temperature": "FixedTemperature", "heat_flux": "HeatFlux",
        "heat_flow": "HeatFlow", "convection": "Convection", "adiabatic": "Adiabatic",
    }.items()}.get(type(bc).__name__)
    if kind is None:
        raise ModelError(f"{bc.name} is a {type(bc).__name__}; change it in the desktop editor")
    built = ctx.session.built(model)
    before = inspect.target_facts(model, built, bc.selection)
    work = copy.deepcopy(model)
    remove = bool(args.get("remove"))
    sel = bc.selection
    if not remove and ("target" in args or "selection" in args):
        sel = _target_selection(work, args, f"{bc.name} surface")
    after = None if remove else _preview_target(ctx, work, sel)
    recipe = None if remove or sel not in work.selections else work.selections[sel].recipe

    def current(attr: str) -> Any:
        fn = getattr(bc, attr, None)
        return None if fn is None else {"value": float(fn(0.0)), "unit": {
            "T": "K", "T_inf": "K", "q": "W/m^2", "P": "W", "h": "W/(m^2 K)"}[attr]}

    attr = {"fixed_temperature": "T", "heat_flux": "q", "heat_flow": "P",
            "convection": "h"}.get(kind)
    value = args.get("value") or (current(attr) if attr else None)
    ambient = args.get("ambient") or (current("T_inf") if kind == "convection" else None)
    build.make_bc(bc.name, kind, sel, value, ambient)  # validates units before proposing

    def mutate(m: Model) -> None:
        if remove:
            m.bcs = [b for b in m.bcs if b.name != bc.name]
            return
        if recipe is not None and sel != bc.selection:
            build.add_curve_selection(m, sel, recipe)
        m.bcs = [build.make_bc(bc.name, kind, sel, value, ambient) if b.name == bc.name else b
                 for b in m.bcs]

    targets = [{"load": bc.name, "before": before, "after": after or "removed"}]
    issues_note = []
    if after and after.get("already_assigned"):
        issues_note = after["already_assigned"]
    cls, reason = _draft_or(ctx, model, "consequential", variant)
    if args["source"] == "assumed" or remove:
        cls, reason = "consequential", ("removing a load changes the boundary law"
                                        if remove else "the new value is assumed")
    prop = ctx.session.propose(
        tool="propose_load_change", args=args,
        title=(f"Remove load '{bc.name}'" if remove else f"Change load '{bc.name}'"),
        mutate=mutate, cls=cls, reason=reason, targets=targets, variant=variant,
        decisions=[{"overlaps": issues_note}] if issues_note else [])
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


@tool("propose_contact", "Propose a joint treatment", "propose",
      "Treat the shared boundary between two parts either as a finite contact conductance "
      "(temperature jump allowed; give conductance with units) or as perfect continuity "
      "(continuity: true, no jump). Optionally restrict the region with a target selector. "
      "The preview shows both sides, area and direction. If the parts share several separate "
      "regions the result asks which one.",
      {"name": {"type": "string"}, "between": {"type": "array", "items": {"type": "string"}},
       "conductance": _VALUE, "continuity": {"type": "boolean"}, "target": _SELECTOR,
       "source": {"type": "string", "enum": ["supplied", "derived", "assumed"]},
       "variant": {"type": "string"}, "apply": {"type": "boolean"}},
      ["name", "between", "source"])
def _propose_contact(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from ..model import bcs

    name = build.check_name(args["name"], "contact name")
    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    pair = args["between"]
    if len(pair) != 2:
        raise ModelError("a joint is between exactly two parts")
    a, b = build.part_uid(model, pair[0]), build.part_uid(model, pair[1])
    work = copy.deepcopy(model)
    selector = dict(args.get("target") or {})
    selector["between"] = pair
    sel_name = f"{name} interface"
    build.add_curve_selection(work, sel_name, build.selector_recipe(work, selector))
    facts = _preview_target(ctx, work, sel_name)
    continuity = bool(args.get("continuity"))
    if continuity == ("conductance" in args):
        raise ModelError("give either a conductance or continuity: true")
    existing = [c for c in model.contacts if sorted(c.sides) == sorted([a, b])]
    target = {"joint": name, "between": pair, "direction": f"from {pair[0]} to {pair[1]}",
              **facts}
    if continuity:
        target["treatment"] = "perfect continuity (shared nodes, no temperature jump)"
    else:
        h = build.si(args["conductance"], "htc", "conductance")
        if h <= 0:
            raise ModelError("contact conductance must be positive")
        area = (facts.get("physical_area") or {}).get("value")
        target["treatment"] = "finite contact conductance"
        target["conductance_W_m2K"] = h
        if area:
            target["joint_resistance_K_W"] = 1.0 / (h * area)
    recipe = work.selections[sel_name].recipe

    def mutate(m: Model) -> None:
        names = {c.name for c in existing}
        m.contacts = [c for c in m.contacts if c.name not in names]
        if continuity:
            return
        build.add_curve_selection(m, sel_name, recipe)
        m.contacts.append(bcs.Contact(name, sel_name,
                                      Constant(build.si(args["conductance"], "htc", "h")),
                                      sides=[a, b]))

    cls, reason = _draft_or(ctx, model, "consequential", variant)
    if args["source"] == "assumed":
        cls, reason = "consequential", "the joint treatment is assumed"
    prop = ctx.session.propose(tool="propose_contact", args=args,
                               title=(f"Perfect continuity between {pair[0]} and {pair[1]}"
                                      if continuity else
                                      f"Contact '{name}' between {pair[0]} and {pair[1]}"),
                               mutate=mutate, cls=cls, reason=reason, targets=[target],
                               variant=variant,
                               assumptions=[{"subject": "joint treatment",
                                             "source": args["source"],
                                             "consequential": True}])
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


def _open_decision(ctx: ToolContext, *, code: str, question: str,
                   candidates: list[dict[str, Any]], tool_name: str,
                   request: dict[str, Any], variant: str | None) -> dict[str, Any]:
    dec = {
        "id": new_id("dec"), "code": code, "question": question, "candidates": candidates,
        "tool": tool_name, "request": request, "variant": variant,
        "revision": ctx.session.revision() if variant is None else
        ctx.session.variant(variant)["revision"],
        "status": "open", "created": now(), "created_by": ctx.session.actor,
    }
    with ctx.record.update() as data:
        data["decisions"][dec["id"]] = dec
        data["history"].append({"time": now(), "kind": "decision_opened", "id": dec["id"],
                                "code": code})
    return {"status": "needs_decision", "code": code, "decision_id": dec["id"],
            "question": question, "candidates": candidates, "committed": False,
            "next": "the analyst answers in ThermalFEA (select a candidate or point at the "
                    "geometry); then call get_decision and repeat the request with decision_id"}


def _decided(ctx: ToolContext, decision_id: str) -> dict[str, Any]:
    dec = ctx.record.data["decisions"].get(decision_id)
    if dec is None:
        raise ModelError(f"unknown decision {decision_id!r}")
    if dec["status"] != "answered":
        raise AuthorityError("decision_open",
                             f"decision {decision_id} is {dec['status']}; wait for the analyst")
    return dec


@tool("propose_contact_change", "Propose a contact conductance change", "propose",
      "Change the conductance of an existing contact, chosen by name or by the pair of parts "
      "it joins. Give a new conductance with units or a factor. If several contacts join the "
      "same parts the result asks the analyst which one (never guess).",
      {"contact": {"type": "string"},
       "between": {"type": "array", "items": {"type": "string"}},
       "conductance": _VALUE, "factor": {"type": "number"},
       "decision_id": {"type": "string"}, "variant": {"type": "string"},
       "apply": {"type": "boolean"}})
def _contact_change(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    built = ctx.session.built(model)
    if ("factor" in args) == ("conductance" in args):
        raise ModelError("give either a new conductance or a factor")
    if "decision_id" in args:
        dec = _decided(ctx, args["decision_id"])
        chosen = dec["answer"]["candidate"]
    elif "contact" in args:
        chosen = args["contact"]
    elif "between" in args:
        cands = inspect.contact_candidates(model, built, parts=args["between"])
        if not cands:
            raise ModelError(f"no contact joins {args['between']}")
        if len(cands) > 1:
            return _open_decision(
                ctx, code="interface_role_ambiguous",
                question=("Several contacts join " + " and ".join(args["between"]) +
                          ". Which highlighted interface should receive the change?"),
                candidates=[{"id": c["contact"], **c} for c in cands],
                tool_name="propose_contact_change", request=args, variant=variant)
        chosen = cands[0]["contact"]
    else:
        raise ModelError("name the contact, the parts it joins, or a decision")
    contact = next((c for c in model.contacts if c.name == chosen), None)
    if contact is None:
        raise ModelError(f"contact {chosen!r} no longer exists; refresh the candidates")
    old = float(contact.conductance(0.0))
    new = old * float(args["factor"]) if "factor" in args else build.si(
        args["conductance"], "htc", "conductance")
    if not (math.isfinite(new) and new > 0):
        raise ModelError("the new conductance must be positive")
    facts = inspect.target_facts(model, built, contact.selection)
    others = [c for c in inspect.contact_candidates(model, built) if c["contact"] != chosen]

    def mutate(m: Model) -> None:
        for c in m.contacts:
            if c.name == chosen:
                c.conductance = Constant(new)

    prop = ctx.session.propose(
        tool="propose_contact_change", args=args,
        title=f"Contact '{chosen}' conductance {old:g} -> {new:g} W/(m^2 K)",
        mutate=mutate, cls=_draft_or(ctx, model, "consequential", variant)[0],
        reason="changing an existing physical assignment needs the analyst",
        targets=[{"contact": chosen, "current_W_m2K": old, "proposed_W_m2K": new,
                  **facts}],
        assumptions=[], variant=variant,
        decisions=[{"unchanged": [o["contact"] for o in others]}])
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


@tool("propose_parameter_change", "Propose a parameter change", "propose",
      "Change an independent model parameter (e.g. a diameter or a flow) with its unit. "
      "Dependent quantities are recomputed and shown before and after. Inside an analyst-"
      "granted study envelope this applies directly; otherwise the analyst decides.",
      {"name": {"type": "string"}, "value": _VALUE, "variant": {"type": "string"},
       "apply": {"type": "boolean"}},
      ["name", "value"])
def _param_change(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    params = model.parameters or {}
    spec = params.get(args["name"])
    if spec is None or spec.get("expression") is not None:
        raise ModelError(f"{args['name']!r} is not an independent parameter; independent: "
                         + ", ".join(k for k, v in params.items() if v.get("expression") is None))
    if args["value"]["unit"] != spec["unit"]:
        raise ModelError(f"give {args['name']} in its declared unit {spec['unit']!r}")
    value = float(args["value"]["value"])
    before = api.evaluate_parameters(model)
    after = api.evaluate_parameters(model, {args["name"]: value})
    changed = {k: {"before": before[k], "after": after[k]} for k in after
               if not math.isclose(before[k], after[k], rel_tol=1e-15, abs_tol=0.0)}

    def mutate(m: Model) -> None:
        m.parameters[args["name"]]["default"] = value

    in_envelope = authority.envelope_covers(ctx.record, {args["name"]: value})
    cls = "envelope" if in_envelope else "consequential"
    args_env = dict(args, envelope_values={args["name"]: value})
    prop = ctx.session.propose(tool="propose_parameter_change", args=args_env,
                               title=f"{args['name']} = {value:g} {spec['unit']}",
                               mutate=mutate, cls=cls,
                               reason="outside any granted study envelope",
                               targets=[{"parameter": args["name"], "unit": spec["unit"],
                                         "dependent_SI": changed}],
                               variant=variant)
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


@tool("create_variant", "Create an isolated variant", "propose",
      "Copy the baseline (or another variant) into a named variant for an alternative "
      "assumption. The baseline is preserved; later proposals can target the variant.",
      {"name": {"type": "string"}, "source": {"type": "string"},
       "description": {"type": "string"}},
      ["name"])
def _create_variant(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    build.check_name(args["name"], "variant name")
    var = ctx.session.create_variant(args["name"], source=args.get("source"),
                                     description=args.get("description", ""))
    return {"status": "created", "variant": var["name"], "committed": True,
            "source": var["source"], "baseline_preserved": True}


@tool("apply_proposal", "Apply a proposal", "apply",
      "Commit an open proposal at its expected revision. Succeeds only if the application's "
      "policy allows it or the analyst approved exactly this proposal; otherwise returns "
      "decision_required with nothing committed. A changed model returns a conflict.",
      {"proposal_id": {"type": "string"}, "expected_revision": {"type": "integer"}},
      ["proposal_id", "expected_revision"])
def _apply(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return ctx.session.apply(args["proposal_id"], expected_revision=args["expected_revision"])


@tool("ask_analyst", "Ask the analyst", "read",
      "Ask for a consequential missing decision (e.g. an unknown material, a boundary law, "
      "which of several plausible targets). Lists options; the analyst answers in ThermalFEA.",
      {"question": {"type": "string"}, "options": {"type": "array"},
       "code": {"type": "string"}},
      ["question"])
def _ask(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    cands = [{"id": f"option-{i + 1}", "label": str(o)} for i, o in enumerate(
        args.get("options", []))]
    return _open_decision(ctx, code=args.get("code", "analyst_question"),
                          question=args["question"], candidates=cands, tool_name="ask_analyst",
                          request=args, variant=None)


@tool("get_decision", "Read a decision", "read",
      "State of a decision request: open, answered (with the analyst's answer) or stale.",
      {"decision_id": {"type": "string"}}, ["decision_id"])
def _get_decision(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    dec = ctx.record.data["decisions"].get(args["decision_id"])
    if dec is None:
        raise ModelError(f"unknown decision {args['decision_id']!r}")
    return {"decision": dec}


@tool("get_proposal", "Read a proposal", "read",
      "Current state of a proposal, including whether the analyst approved, declined or the "
      "model changed (stale).",
      {"proposal_id": {"type": "string"}}, ["proposal_id"])
def _get_proposal(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    prop = ctx.record.data["proposals"].get(args["proposal_id"])
    if prop is None:
        raise ModelError(f"unknown proposal {args['proposal_id']!r}")
    return {"proposal": _proposal_view(ctx, prop)}


# ===================================================================== validate/run
@tool("validate_case", "Validate a case", "read",
      "Pre-solve checks of the baseline or a variant: validation issues, coverage and "
      "compiled-assignment expectations. Errors block a solve.",
      {"variant": {"type": "string"}})
def _validate(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    model, rev = _effective(ctx, args.get("variant"))
    built = ctx.session.built(model)
    issues = api.validate(model, built)
    return {"revision": rev, "ok": not any(i.severity == "error" for i in issues),
            "issues": [{"severity": i.severity, "code": i.code, "name": i.name,
                        "message": i.message} for i in issues]}


@tool("run_case", "Solve a case", "run",
      "Solve the baseline or a variant as an immutable case in an isolated worker. Consumes "
      "one solve attempt from the study budget. Returns the run id; wait up to wait_s seconds "
      "(max 120) for completion.",
      {"variant": {"type": "string"}, "label": {"type": "string"},
       "purpose": {"type": "string"}, "wait_s": {"type": "number"}},
      ["label"])
def _run_case(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    variant = args.get("variant")
    model, rev = _model(ctx, variant)
    basis = physical_digest(to_json(model))
    if model.parameters or model.bindings:
        # solve the effective case: parameters applied through their bindings (F16)
        model, _manifest = api.materialize_configuration(model, None)
    errors = [i for i in api.validate(model, ctx.session.built(model)) if i.severity == "error"]
    if errors:
        return {"status": "blocked", "code": "validation_failed", "committed": False,
                "issues": [{"code": i.code, "name": i.name, "message": i.message}
                           for i in errors],
                "message": "the case has validation errors; no solve was started"}
    gate = ctx.jobs.admit(variant)
    if not gate["admit"]:
        return {"status": "refused", "code": "budget_insufficient", "committed": False,
                "message": gate["reason"], "planner": gate}
    same = [r for r in ctx.record.data["runs"].values()
            if r.get("case_physical") == physical_digest(to_json(model))
            and r.get("state") in ("failed", "timeout")]
    if len(same) >= 2 and same[-1].get("error") == same[-2].get("error"):
        return {"status": "refused", "code": "repeated_failure", "committed": False,
                "message": ("this exact case failed twice with the same error; it is paused. "
                            "Diagnose the cause and change the model (or ask the analyst) "
                            "before another attempt"),
                "failures": [{k: r.get(k) for k in ("run_id", "error")} for r in same[-2:]]}
    data = to_json(model)
    run = ctx.jobs.submit(data, label=args["label"], variant=variant,
                          basis_physical=basis,
                          operation_id=args["operation_id"], purpose=args.get("purpose", ""),
                          fault=ctx.extra.get("run_fault"))  # test fixture hook
    with ctx.record.update() as d:
        d["runs"][run["run_id"]]["revision"] = rev
    wait = min(float(args.get("wait_s", 0.0)), 120.0)
    if wait > 0:
        run = ctx.jobs.wait(run["run_id"], timeout=wait)
    return {"run": _run_view(ctx, run["run_id"]), "committed": True}


def _run_view(ctx: ToolContext, run_id: str) -> dict[str, Any]:
    run = ctx.jobs.status(run_id)
    view = {k: run.get(k) for k in ("run_id", "label", "variant", "state", "stage", "progress",
                                    "mesh", "error", "reason", "elapsed_s", "revision",
                                    "results_run_id")}
    view["current"] = run.get("basis_physical") == ctx.session.current_digest(run.get("variant"))
    view["budget_remaining"] = authority.budget_state(ctx.record)["remaining"]
    view["planner"] = ctx.jobs.admit(run.get("variant"))
    return view


@tool("run_status", "Run status", "read",
      "State, stage, progress, mesh size, errors and whether the run still matches the "
      "current model (otherwise it is historical evidence).",
      {"run_id": {"type": "string"}, "wait_s": {"type": "number"}}, ["run_id"])
def _run_status(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    wait = min(float(args.get("wait_s", 0.0)), 120.0)
    if wait > 0:
        ctx.jobs.wait(args["run_id"], timeout=wait)
    return {"run": _run_view(ctx, args["run_id"])}


@tool("list_runs", "List runs", "read", "All runs of the study with state and lineage.")
def _list_runs(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return {"runs": [_run_view(ctx, r) for r in ctx.record.data["runs"]]}


@tool("cancel_run", "Cancel a run", "run",
      "Request cooperative cancellation of a queued or running solve; stored steps are kept "
      "and marked partial.",
      {"run_id": {"type": "string"}}, ["run_id"])
def _cancel(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    run = ctx.jobs.cancel(args["run_id"])
    return {"run": {k: run.get(k) for k in ("run_id", "state", "reason")}, "committed": True}


# ================================================================ evaluate/report
def _results(ctx: ToolContext, run_id: str) -> tuple[dict[str, Any], Any, Model]:
    from .. import api

    run = ctx.jobs.status(run_id)
    if run["state"] not in FINAL_STATES:
        raise ModelError(f"run {run_id} is still {run['state']}")
    path = results_path(ctx.record, run)
    if path is None:
        raise ModelError(f"run {run_id} has no stored results ({run['state']})")
    model = api.load(ctx.record.run_dir(run_id) / "case.tfea")
    return run, api.Results(path), model


def _request(model: Model, spec: dict[str, Any]) -> dict[str, Any]:
    """Translate an engineering quantity request (names) to a stored-results request."""
    req = {k: v for k, v in spec.items() if k in ("name", "quantity", "source", "selection",
                                                  "unit", "time", "step", "method")}
    if "quantity" not in req:
        raise ModelError("a measurement needs a quantity")
    if "side" in spec:
        req["side"] = build.part_uid(model, spec["side"])
    if "target" in spec:
        name = f"__measure_{len(model.selections)}"
        build.add_curve_selection(model, name, build.selector_recipe(model, spec["target"]))
        req["selection"] = name
    return req


_QUANTITIES = ["min_temperature", "max_temperature", "mean_temperature", "contact_heat",
               "boundary_heat", "outlet_temperature", "duty", "energy_balance"]
_UNIT_FAMILY = {"min_temperature": "temperature", "max_temperature": "temperature",
                "mean_temperature": "temperature", "outlet_temperature": "temperature",
                "contact_heat": "power", "boundary_heat": "power", "duty": "power"}


def validate_measure(model: Model, spec: Any, unit: str | None, where: str) -> None:
    """Refuse a measurement request that cannot be evaluated, before any solve (owner, E06)."""
    from ..core.units import units_of

    if not isinstance(spec, dict):
        raise ModelError(f"{where}: 'quantity' must be an object such as "
                         "{\"quantity\": \"outlet_temperature\", \"source\": \"Oil\"}")
    q = spec.get("quantity")
    if q not in _QUANTITIES:
        raise ModelError(f"{where}: quantity {q!r} is not one of {', '.join(_QUANTITIES)}")
    unknown = sorted(set(spec) - {"quantity", "source", "selection", "side", "target", "time",
                                  "step", "unit", "method", "name"})
    if unknown:
        raise ModelError(f"{where}: unknown measurement field(s) {', '.join(unknown)}")
    src = spec.get("source")
    sources = {"outlet_temperature": [s.name for s in model.streams],
               "duty": [s.name for s in model.streams],
               "contact_heat": [c.name for c in model.contacts],
               "boundary_heat": [b.name for b in model.bcs]}
    if q in sources and src not in sources[q]:
        raise ModelError(f"{where}: {q} needs a source among {', '.join(sources[q]) or 'none'}; "
                         f"got {src!r}")
    if q in ("min_temperature", "max_temperature", "mean_temperature") and not (
            spec.get("selection") or spec.get("target")):
        raise ModelError(f"{where}: {q} needs a selection (e.g. 'all') or a target")
    if spec.get("selection") and spec["selection"] not in model.selections \
            and spec["selection"] != "all":
        raise ModelError(f"{where}: unknown selection {spec['selection']!r}")
    if spec.get("side"):
        build.part_uid(model, spec["side"])
    if spec.get("target"):
        build.selector_recipe(model, spec["target"])
    fam = _UNIT_FAMILY.get(q)
    if unit is not None and fam is not None and unit not in units_of(fam):
        raise ModelError(f"{where}: unit {unit!r} is not a {fam} unit; use one of "
                         f"{', '.join(units_of(fam))}")


@tool("measure", "Measure a stored result", "read",
      "One quantity from a stored run without solving: temperatures (min/max/mean on a "
      "selection, optionally one part side of a contact), contact heat (positive leaving the "
      "named side), boundary heat, stream outlet temperature or duty, energy balance. Units "
      "can be changed freely (K, degC, degF; W, kW...).",
      {"run_id": {"type": "string"},
       "quantity": {"type": "string", "enum": _QUANTITIES},
       "source": {"type": "string"}, "selection": {"type": "string"},
       "side": {"type": "string"}, "unit": {"type": "string"}, "time": {"type": "number"}},
      ["run_id", "quantity"])
def _measure(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    run, results, model = _results(ctx, args["run_id"])
    req = _request(model, {k: v for k, v in args.items() if k != "run_id"})
    if "selection" in req and req["selection"] not in model.selections:
        raise ModelError(f"unknown selection {req['selection']!r} in run {args['run_id']}")
    out = api.measure(results, req, run_id=results.run_id)
    return {"run_id": args["run_id"], "solves": 0, "current": run.get("basis_physical") ==
            ctx.session.current_digest(run.get("variant")),
            "measurement": {k: out.get(k) for k in (
                "value", "unit", "value_si", "si_unit", "quantity", "sign", "method",
                "aggregation", "location", "side", "time", "step", "owners", "run_status",
                "segment")}}


def _verify(ctx: ToolContext, run_id: str) -> list[dict[str, Any]]:
    run = ctx.jobs.status(run_id)
    return checks.run_findings(run, run.get("energy_balance"))


@tool("verify_run", "Verify a run", "read",
      "Separate findings for model validity, solver convergence and global energy "
      "conservation of one run, each with test, criterion, observed value and source. A "
      "converged solve is not an engineering acceptance.",
      {"run_id": {"type": "string"}}, ["run_id"])
def _verify_run(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    found = _verify(ctx, args["run_id"])
    with ctx.record.update() as d:
        d["evidence"].setdefault(args["run_id"], {})["findings"] = found
    return {"run_id": args["run_id"], "findings": found}


@tool("check_reference", "Independent reference check", "read",
      "Compute an independent analytical reference from the run's effective inputs (not its "
      "solution) and compare the solved values: 'series_slabs' (two slabs with a joint) or "
      "'counterflow_entu' (constant-film counterflow cooler).",
      {"run_id": {"type": "string"},
       "method": {"type": "string", "enum": ["series_slabs", "counterflow_entu"]}},
      ["run_id", "method"])
def _check_reference(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .methods import refcheck

    run, results, model = _results(ctx, args["run_id"])
    out = refcheck.check(args["method"], model, results)
    with ctx.record.update() as d:
        d["evidence"].setdefault(args["run_id"], {}).setdefault("references", []).append(out)
    return {"run_id": args["run_id"], "solves": 0, **out}


def _requirement_to_criterion(model: Model, req: dict[str, Any], i: int
                              ) -> tuple[dict[str, Any], dict[str, Any]]:
    name = req.get("name") or f"requirement {i + 1}"
    q = dict(req["quantity"]) if isinstance(req.get("quantity"), dict) else None
    if q is None:
        raise ModelError(f"{name}: 'quantity' must describe what to measure")
    q["name"] = f"__req_{i}"
    request = _request(model, q)
    request.pop("unit", None)
    crit = {"name": name, "request": request["name"], "operator": req["operator"],
            "limit": req["limit"], "unit": req.get("unit"),
            "reference_type": req.get("reference_type"),
            "required": bool(req.get("required", True))}
    if req.get("tolerance") is not None:
        crit["tolerance"] = req["tolerance"]
    return request, crit


@tool("evaluate_requirements", "Evaluate requirements", "report",
      "Evaluate requirements against stored runs without solving: each requirement has name, "
      "quantity (a measure request), operator (<, <=, >, >=, ==), limit, unit and optional "
      "uncertainty half-width. Returns the requirement table per run and the application's "
      "recommendation status (verdicts come only from the application).",
      {"run_ids": {"type": "array", "items": {"type": "string"}},
       "requirements": {"type": "array"}},
      ["run_ids"])
def _evaluate(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    registered = ctx.record.data["requirements"]["current"]
    if "requirements" not in args:
        if not registered:
            raise ModelError("no requirements are registered; give them or use "
                             "set_requirements")
        args = dict(args, requirements=copy.deepcopy(registered))
    elif registered:
        changed = _relaxations(registered, args["requirements"])
        if changed:
            raise AuthorityError("criterion_change_requires_analyst",
                                 "these requirements differ from the registered ones: "
                                 + "; ".join(changed) + ". Use set_requirements; a relaxation "
                                 "needs the analyst")
    tables = []
    for run_id in args["run_ids"]:
        run, results, model = _results(ctx, run_id)
        pairs = [_requirement_to_criterion(model, r, i) for i, r in
                 enumerate(args["requirements"])]
        evaluation = api.evaluate_criteria(results, [p[0] for p in pairs],
                                           [p[1] for p in pairs], run_id=results.run_id)
        stale = run.get("basis_physical") != ctx.session.current_digest(run.get("variant"))
        verdicts = {v["name"]: v for v in evaluation["required"] + evaluation["optional"]}
        rows = [checks.requirement_row({**pairs[i][1], "request": r["quantity"]},
                                       verdicts.get(pairs[i][1]["name"]),
                                       uncertainty=r.get("uncertainty"), stale=stale)
                for i, r in enumerate(args["requirements"])]
        found = _verify(ctx, run_id)
        roles = [{"evidence_id": r.get("evidence_id"), "role": r.get("evidence_role"),
                  "requirement": r.get("name")} for r in args["requirements"]
                 if r.get("evidence_id") and r.get("evidence_role")]
        overall = checks.overall_recommendation(rows, found, stale=stale,
                                                open_issues=checks.independence_issues(roles))
        record = {"id": new_id("verdict"), "time": now(), "run_id": run_id,
                  "requirements": copy.deepcopy(args["requirements"]), "rows": rows,
                  "findings": found, "overall": overall, "issued_by": "application"}
        with ctx.record.update() as d:
            d["verdicts"].append(record)
        tables.append({"run_id": run_id, "label": run.get("label"), "rows": rows,
                       "overall": overall, "verdict_id": record["id"]})
    return {"solves": 0, "tables": tables}


@tool("compare_runs", "Compare runs", "read",
      "Tabulate the same quantity across runs (compatible quantity, unit and time), with "
      "each run's lineage, so alternatives can be compared without solving.",
      {"run_ids": {"type": "array", "items": {"type": "string"}},
       "quantity": {"type": "object"}, "unit": {"type": "string"}},
      ["run_ids", "quantity"])
def _compare(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    rows = []
    for run_id in args["run_ids"]:
        run, results, model = _results(ctx, run_id)
        spec = dict(args["quantity"])
        if args.get("unit"):
            spec["unit"] = args["unit"]
        out = api.measure(results, _request(model, spec), run_id=results.run_id)
        rows.append({"run_id": run_id, "label": run.get("label"), "variant": run.get("variant"),
                     "value": out["value"], "unit": out["unit"], "value_si": out["value_si"],
                     "sign": out.get("sign"), "time": out.get("time")})
    units = {r["unit"] for r in rows}
    return {"solves": 0, "rows": rows, "compatible": len(units) <= 1}


@tool("write_report", "Write the assessment", "report",
      "Generate the Markdown assessment, CSV table and evidence manifest from stored "
      "objective, inputs, assumptions, runs, findings and verdicts. Every number comes from "
      "stored evidence. An optional narrative is checked against the verdict table and "
      "refused if it contradicts it.",
      {"title": {"type": "string"}, "run_ids": {"type": "array", "items": {"type": "string"}},
       "narrative": {"type": "string"}},
      ["title"])
def _report(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .report import write_report

    return write_report(ctx.session, ctx.jobs, title=args["title"],
                        run_ids=args.get("run_ids"), narrative=args.get("narrative"))


# ======================================================================== methods
@tool("list_methods", "List engineering methods", "read",
      "Versioned engineering methods (applicability, inputs, approved tools, checks, limits).")
def _list_methods(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .methods import catalog

    return {"methods": catalog.summary()}


@tool("get_method", "Read an engineering method", "read",
      "Full instructions, applicability, checks and limits of one method version; records the "
      "version as used by this study.",
      {"method": {"type": "string"}, "mode": {"type": "string",
                                              "enum": ["established", "exploratory"]}},
      ["method"])
def _get_method(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .methods import catalog

    m = catalog.get(args["method"])
    with ctx.record.update() as d:
        d["methods_used"].append({"kind": "method", "id": m["id"], "version": m["version"],
                                  "sha": m["sha"], "mode": args.get("mode", "established"),
                                  "time": now()})
    return {"method": m}


@tool("threshold_search", "Search a parameter threshold", "run",
      "Find where a requirement (e.g. oil outlet <= 325 K) changes from met to not met as one "
      "independent parameter varies over [lo, hi]. Evaluates both ends, the baseline and "
      "interior samples, then bisects each crossing on solved points to target_width within "
      "the authorized solve budget. Omit max_attempts to use the authorized recommended plan, "
      "or set allow_reduced=true if intentionally running fewer attempts than estimated for "
      "target_width. Failed samples are kept and never bridged. Needs a single active, "
      "unexpired analyst-granted study envelope covering [lo, hi] and solves.",
      {"parameter": {"type": "string"}, "unit": {"type": "string"},
       "lo": {"type": "number"}, "hi": {"type": "number"},
       "include": {"type": "array", "items": {"type": "number"}},
       "requirement": {"type": "object"}, "target_width": {"type": "number"},
       "max_attempts": {"type": "integer"}, "allow_reduced": {"type": "boolean"},
       "interior": {"type": "integer"}, "uncertainty": {"type": "number"},
       "variant": {"type": "string"}, "scenario": {"type": "string"},
       "planned_searches": {"type": "integer"}},
      ["parameter", "unit", "lo", "hi", "requirement", "target_width"])
def _threshold(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api
    from .threshold import search

    variant = args.get("variant")
    model, rev = _model(ctx, variant)
    name = args["parameter"]
    spec = (model.parameters or {}).get(name)
    if spec is None or spec.get("expression") is not None:
        raise ModelError(f"{name!r} is not an independent parameter of this model")
    if args["unit"] != spec["unit"]:
        raise ModelError(f"give {name} in its declared unit {spec['unit']!r}")
    lo, hi = float(args["lo"]), float(args["hi"])
    if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
        raise ModelError("threshold_search requires finite bounds with lo < hi")
    target_width = float(args["target_width"])
    if not (math.isfinite(target_width) and target_width > 0):
        raise ModelError("threshold_search requires a finite positive target_width")
    raw_attempts = args.get("max_attempts")
    if raw_attempts is not None:
        if isinstance(raw_attempts, bool) or not isinstance(raw_attempts, int) or raw_attempts < 1:
            raise ModelError("max_attempts must be a positive integer when provided")
    allow_reduced = bool(args.get("allow_reduced", False))
    req0 = args["requirement"]
    for key in ("quantity", "operator", "limit"):
        if key not in req0:
            raise ModelError(f"the requirement needs {key!r}")
    if req0["operator"] not in ("<", "<=", ">", ">="):
        raise ModelError("a threshold requirement needs an inequality (<, <=, >, >=)")
    if not isinstance(req0["limit"], (int, float)) or not math.isfinite(req0["limit"]):
        raise ModelError("the requirement limit must be a finite number")
    validate_measure(model, req0["quantity"], req0.get("unit"), "requirement")
    from .budget import search_solves

    need = search_solves(lo=lo, hi=hi, target_width=target_width,
                         include=[float(v) for v in args.get("include", [])],
                         interior=int(args.get("interior", 2)))
    planned = max(1, int(args.get("planned_searches", 1)))
    per_search_rec = math.ceil(need["solves"] * 1.25) + 2
    recommended = math.ceil(need["solves"] * planned * 1.25) + 2
    env = authority.envelope_covers_interval(ctx.record, name, lo, hi, min_remaining=1)
    if env is None:
        state = authority.budget_state(ctx.record)
        note = (f"Estimated need: {need['solves']} solves per search ({need['basis']}) x "
                f"{planned} planned search(es), plus 25 % contingency and 2 retries = "
                f"{recommended}. The study now allows {state['remaining']['solve_attempts']:g} "
                "more solves; granting raises the study limit to fit exactly the solves you "
                "grant.")
        cands = [{"id": "grant_recommended", "solves": recommended,
                  "label": f"Grant {name} {lo:g}-{hi:g} {spec['unit']}, {recommended} solves "
                           "(recommended)"}]
        if raw_attempts is not None and raw_attempts * planned != recommended:
            cands.append({"id": "grant_requested", "solves": raw_attempts * planned,
                          "label": f"Grant {name} {lo:g}-{hi:g} {spec['unit']}, "
                                   f"{raw_attempts * planned} solves (as requested)"})
        cands.append({"id": "decline", "label": "Do not grant"})
        out = _open_decision(
            ctx, code="envelope_required",
            question=(f"May the assistant vary {name} over {lo:g} to {hi:g} {spec['unit']}? "
                      + note),
            candidates=cands, tool_name="threshold_search",
            request={"parameter": name, "range": [lo, hi], "solves": recommended,
                     "unit": spec["unit"], "estimate": need, "planned_searches": planned,
                     "recommended_per_search": per_search_rec},
            variant=variant)
        out["estimate"] = need
        out["recommended_solves"] = recommended
        out["recommended_per_search"] = per_search_rec
        out["code"] = "envelope_required"
        out["next"] = (
            "the analyst decides in ThermalFEA; after they grant it, call threshold_search "
            f"again omitting max_attempts (or with max_attempts >= {need['solves']}) to execute "
            "the authorized plan, or pass allow_reduced=true for an intentionally reduced search"
        )
        return out
    env_left = env["max_solves"] - env["solves_used"]
    if raw_attempts is not None and raw_attempts < need["solves"] and not allow_reduced:
        raise ModelError(
            f"max_attempts={raw_attempts} is below the {need['solves']} solves estimated to "
            f"reach target_width={target_width:g} {spec['unit']} ({need['basis']}). "
            f"Envelope {env['id']} has {env_left} solve(s) remaining. Omit max_attempts "
            f"(or set max_attempts >= {need['solves']}) to execute the authorized plan, "
            "or pass allow_reduced=true to intentionally run a reduced investigation."
        )
    meta = env.get("metadata") or {}
    if raw_attempts is None:
        per_search_cap = int(meta.get("recommended_per_search") or per_search_rec)
        requested_attempts = max(need["solves"], per_search_cap)
    else:
        requested_attempts = raw_attempts
    budget_left = int(authority.budget_state(ctx.record)["remaining"]["solve_attempts"])
    allowed = max(0, min(requested_attempts, env_left, budget_left))
    req = req0
    scenario = args.get("scenario") or (variant or "baseline")
    base_json = to_json(model)
    measure_req = dict(req["quantity"])
    if req.get("unit"):
        measure_req["unit"] = req["unit"]

    def evaluate(x: float, purpose: str) -> dict[str, Any]:
        try:
            authority.verify_envelope_sample(ctx.record, env["id"], {name: x})
        except AuthorityError as exc:
            return {
                "ok": False,
                "error": str(exc),
                "skipped": True,
                "stop_search": True,
                "authorization_error": exc.code,
            }
        gate = ctx.jobs.admit(variant)
        if not gate["admit"]:
            return {"ok": False, "error": gate["reason"], "skipped": True}
        try:
            case, _manifest = api.materialize_configuration(model, None, overrides={name: x})
        except ThermalFEAError as exc:
            return {"ok": False, "error": f"invalid combination: {exc}"}
        faults = ctx.extra.get("fault_samples", ())  # test fixture hook, not agent-reachable
        run = ctx.jobs.submit(to_json(case), label=f"{scenario}: {name} = {x:.6g}",
                              variant=variant, basis_physical=physical_digest(base_json),
                              purpose=f"threshold {purpose}", sample={name: x},
                              fault="solver_failure" if any(
                                  math.isclose(x, f, rel_tol=1e-9) for f in faults) else None)
        with ctx.record.update() as d:
            d["runs"][run["run_id"]]["revision"] = rev
            for e in d["envelopes"]:
                if e["id"] == env["id"]:
                    e["solves_used"] += 1
        run = ctx.jobs.wait(run["run_id"], timeout=max(60.0, float(run["wall_time_s"])))
        if run["state"] != "complete":
            return {"ok": False, "run_id": run["run_id"],
                    "error": run.get("error") or run.get("reason") or run["state"]}
        results = api.Results(results_path(ctx.record, run))
        case_model = api.load(ctx.record.run_dir(run["run_id"]) / "case.tfea")
        out = api.measure(results, _request(case_model, measure_req), run_id=results.run_id)
        return {"ok": True, "observed": float(out["value"]), "run_id": run["run_id"]}

    result = search(
        evaluate, lo=lo, hi=hi, include=[float(v) for v in args.get("include", [])],
        operator=req["operator"], limit=float(req["limit"]),
        target_width=target_width, max_attempts=allowed,
        interior=int(args.get("interior", 2)), uncertainty=float(args.get("uncertainty", 0.0)),
        should_stop=lambda: bool(authority.budget_state(ctx.record)["stopped"]),
    )
    reduced = bool(allow_reduced and raw_attempts is not None and raw_attempts < need["solves"])
    result.update(parameter=name, unit=spec["unit"], scenario=scenario, variant=variant,
                  requested_attempts=requested_attempts, granted_attempts=allowed,
                  reduced_investigation=reduced,
                  envelope_id=env["id"], observed_unit=req.get("unit"),
                  revision=rev, fixed_inputs="all other model inputs as in the case")
    if allowed < requested_attempts:
        result["notes"].append(f"only {allowed} of {requested_attempts} requested solves were "
                               "available (envelope or study budget)")
    if reduced:
        result["notes"].append(f"reduced investigation explicitly requested: max_attempts "
                               f"{raw_attempts} is below the {need['solves']} solves estimated "
                               "for the target width")
    result["estimate"] = need
    with ctx.record.update() as d:
        d["evidence"].setdefault("searches", []).append({"time": now(), **result})
    return {"search": result, "committed": True, "solves": result["attempts"]}


@tool("propose_stream_change", "Propose a stream change", "propose",
      "Change a coupled stream's constant film coefficient (value with units, or a factor on "
      "the current one) or its inlet temperature. Mass flows bound to a parameter are changed "
      "with propose_parameter_change instead. Usually applied to a named variant to keep the "
      "baseline.",
      {"stream": {"type": "string"}, "film": _VALUE, "film_factor": {"type": "number"},
       "inlet": _VALUE, "source": {"type": "string", "enum": ["supplied", "derived", "assumed"]},
       "variant": {"type": "string"}, "apply": {"type": "boolean"}},
      ["stream", "source"])
def _stream_change(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    stream = next((s for s in model.streams if s.name == args["stream"]), None)
    if stream is None:
        raise ModelError(f"no stream named {args['stream']!r}; streams: "
                         + ", ".join(s.name for s in model.streams))
    changes: dict[str, Any] = {}
    if "film" in args or "film_factor" in args:
        if stream.h_override is None or not isinstance(stream.h_override, Constant):
            raise ModelError(f"{stream.name} uses a correlation, not a constant film; changing "
                             "the film law is a separate, consequential decision")
        old = float(stream.h_override.value)
        new = (old * float(args["film_factor"]) if "film_factor" in args
               else build.si(args["film"], "htc", "film"))
        if not (math.isfinite(new) and new > 0):
            raise ModelError("the film coefficient must be positive")
        changes["film_W_m2K"] = {"before": old, "after": new}
    if "inlet" in args:
        changes["inlet_K"] = {"before": float(stream.T_inlet(0.0)),
                              "after": build.si(args["inlet"], "temperature", "inlet")}
    if not changes:
        raise ModelError("give a film, a film factor or an inlet temperature")

    def mutate(m: Model) -> None:
        s = next(x for x in m.streams if x.name == stream.name)
        if "film_W_m2K" in changes:
            s.h_override = Constant(changes["film_W_m2K"]["after"])
        if "inlet_K" in changes:
            s.T_inlet = Constant(changes["inlet_K"]["after"])

    cls, reason = _draft_or(ctx, model, "consequential", variant)
    if args["source"] == "assumed":
        cls, reason = "consequential", "the new value is assumed"
    prop = ctx.session.propose(tool="propose_stream_change", args=args,
                               title=f"Stream {stream.name}: " + ", ".join(
                                   f"{k} {v['before']:.6g} -> {v['after']:.6g}"
                                   for k, v in changes.items()),
                               mutate=mutate, cls=cls, reason=reason,
                               targets=[{"stream": stream.name, "walls": list(stream.walls),
                                         **changes}], variant=variant)
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


@tool("check_applicability", "Check correlation applicability", "read",
      "For each coupled stream of the baseline or a variant: Reynolds and Prandtl numbers at "
      "the inlet, flow regime, annulus diameter ratio and the documented laminar fully "
      "developed correlation ranges. A constant-film case is flagged as not validating any "
      "correlation outside its range.",
      {"variant": {"type": "string"}})
def _applicability(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from . import references

    model, rev = _effective(ctx, args.get("variant"))
    rows = []
    for s in model.streams:
        mdot = s.mass_flow(0.0) if s.mass_flow is not None else None
        info = references.stream_reynolds(m_dot=float(mdot), fluid=s.fluid,
                                          temperature=float(s.T_inlet(0.0)),
                                          area=s.flow_area, perimeter=s.wetted_perimeter)
        findings = [checks.finding(
            "physical_applicability", "passed" if info["Re"] < 2300 else "failed",
            test=f"{s.name} laminar regime", criterion="Re < 2300 for the laminar correlations",
            observed=info["Re"], unit="1")]
        if s.cross_section == "annulus_inner" and s.diameter_ratio is not None:
            ok = 0.05 <= float(s.diameter_ratio) <= 1.0
            findings.append(checks.finding(
                "physical_applicability", "passed" if ok else "failed",
                test=f"{s.name} annulus diameter ratio", criterion="0.05 <= D_i/D_o <= 1.0 "
                "(range of the tabulated Nu)", observed=float(s.diameter_ratio), unit="1"))
        rows.append({"stream": s.name, "film": "constant (override)" if s.h_override is not
                     None else "correlation", **info, "findings": findings})
    return {"revision": rev, "streams": rows, "note": (
        "with constant films the solved case checks the heat-exchanger model, not a "
        "correlation; a correlation run needs these checks at its operating point")}


@tool("propose_partition", "Propose a partition of a part", "propose",
      "Split a rectangular part into two rectangles, keeping one part, its material and every "
      "engineering-role target (which then resolve to both segments). Give either a "
      "coordinate 'at' (with units) or a 'fraction' (0-1) along the axis. A parameter-driven "
      "part is split parametrically: the segment lengths become derived parameters, so later "
      "dimension changes still propagate. Remeshing follows; divisions apply per segment.",
      {"part": {"type": "string"}, "axis": {"type": "string", "enum": ["x", "y"]},
       "at": _VALUE, "fraction": {"type": "number"}, "variant": {"type": "string"},
       "apply": {"type": "boolean"}},
      ["part", "axis"])
def _partition(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from ..model.geometry_ops import Rectangle

    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    uid = build.part_uid(model, args["part"])
    part = next(p for p in model.parts if p.uid == uid)
    rect = _part_rectangle(model, part)
    if rect is None:
        raise ModelError(f"{part.name} is not a single rectangle; only rectangular parts can "
                         "be partitioned by this operation")
    if ("at" in args) == ("fraction" in args):
        raise ModelError("give either a coordinate 'at' or a 'fraction' along the axis")
    pos, size_f = ("x", "width") if args["axis"] == "x" else ("y", "height")
    bindings = {str(b.get("target")): b.get("parameter") for b in (model.bindings or [])
                if str(b.get("target", "")).startswith(f"geometry/{rect.id}/")}
    lo, size = getattr(rect, pos), getattr(rect, size_f)
    if "fraction" in args:
        frac = float(args["fraction"])
        if not 0.0 < frac < 1.0:
            raise ModelError("the fraction must lie strictly between 0 and 1")
        at = lo + frac * size
    else:
        at = build.si(args["at"], "length", "partition coordinate")
        frac = (at - lo) / size
        if not lo + 1e-9 < at < lo + size - 1e-9:
            raise ModelError(f"the partition coordinate must lie strictly inside {part.name}")
    a_id, b_id = f"{rect.id}_a", f"{rect.id}_b"
    fields = {"x": rect.x, "y": rect.y, "width": rect.width, "height": rect.height}
    a = Rectangle(id=a_id, **{**fields, size_f: at - lo})
    b = Rectangle(id=b_id, **{**fields, pos: at, size_f: lo + size - at})
    new_params: dict[str, dict[str, Any]] = {}
    new_bindings: list[dict[str, Any]] = []
    parametric = bool(bindings)
    if parametric:
        size_p = bindings.get(f"geometry/{rect.id}/{size_f}")
        pos_p = bindings.get(f"geometry/{rect.id}/{pos}")
        if size_p is None:
            raise ModelError(f"{part.name}'s {size_f} is not parameter-driven while other "
                             "dimensions are; split it with a coordinate on a copy instead")
        if pos_p is None and abs(lo) > 1e-15:
            raise ModelError(f"{part.name} starts at a fixed {pos} = {lo:g} m while its {size_f} "
                             "is parameter-driven; a parametric split needs the start bound to "
                             "a parameter or at zero")
        cut, rest = f"{rect.id}_{size_f}_a", f"{rect.id}_{size_f}_b"
        new_params[cut] = {"unit": "m", "expression": f"{frac!r} * {size_p}"}
        new_params[rest] = {"unit": "m", "expression": f"{size_p} - {cut}"}
        start_b = f"{rect.id}_{pos}_b"
        new_params[start_b] = {"unit": "m", "expression": cut if pos_p is None
                               else f"{pos_p} + {cut}"}
        for field, param in bindings.items():
            name = field.rsplit("/", 1)[1]
            if name in (pos, size_f):
                continue
            new_bindings += [{"target": f"geometry/{a_id}/{name}", "parameter": param},
                             {"target": f"geometry/{b_id}/{name}", "parameter": param}]
        new_bindings += [{"target": f"geometry/{a_id}/{size_f}", "parameter": cut},
                         {"target": f"geometry/{b_id}/{size_f}", "parameter": rest},
                         {"target": f"geometry/{b_id}/{pos}", "parameter": start_b}]
        if pos_p is not None:
            new_bindings.append({"target": f"geometry/{a_id}/{pos}", "parameter": pos_p})
    body_sel = next((s_ for s_ in part.selections
                     if (model.selections[s_].recipe or {}).get("op") == rect.id), None)

    def mutate(m: Model) -> None:
        i = next(k for k, op in enumerate(m.geometry) if getattr(op, "id", None) == rect.id)
        m.geometry[i:i + 1] = [a, b]
        if body_sel is not None:
            m.selections[body_sel].recipe = {"union": [{"op": a_id}, {"op": b_id}]}
        if parametric:
            m.parameters = {**(m.parameters or {}), **new_params}
            m.bindings = [x for x in (m.bindings or [])
                          if not str(x.get("target", "")).startswith(f"geometry/{rect.id}/")]
            m.bindings += new_bindings

    cls, reason = _draft_or(ctx, model, "consequential", variant)
    prop = ctx.session.propose(
        tool="propose_partition", args=args,
        title=f"Partition {part.name} at {args['axis']} = {at:g} m"
              + (f" ({frac:g} of its {size_f}, parametric)" if parametric else ""),
        mutate=mutate, cls=cls, reason=reason, variant=variant,
        targets=[{"part": part.name, "axis": args["axis"], "at_m": at, "fraction": frac,
                  "parametric": parametric, "new_parameters": new_params,
                  "consequence": "geometry rebuild and remesh (divisions apply per segment); "
                                 "targets defined by role resolve to both segments; earlier "
                                 "results become historical"}])
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


def _part_rectangle(model: Model, part: Any) -> Any:
    """The single rectangle that forms a part (by its body recipe or as the only surface op)."""
    from ..model.geometry_ops import Rectangle
    from .methods.refcheck import _rect

    try:
        return _rect(model, part.name)
    except (ModelError, StopIteration):
        pass
    rects = [op for op in model.geometry if isinstance(op, Rectangle)]
    if len(model.parts) == 1 and len(rects) == 1 and len(model.geometry) == 1:
        return rects[0]
    return None


@tool("propose_exclusion", "Propose excluding part of a load's target", "propose",
      "Remove a region (a selector, or the analyst's viewport pick) from an existing load's "
      "target, e.g. a face covered by an insulating collar. The preview gives the affected "
      "length and area before and after and the boundary left uncovered. Removing a film is "
      "not the same as insulating: the result asks which law applies to the excluded region. "
      "If the region is not a whole segment, the result asks for a partition first.",
      {"load": {"type": "string"}, "exclude": _SELECTOR, "use_selection": {"type": "boolean"},
       "variant": {"type": "string"}, "apply": {"type": "boolean"}},
      ["load"])
def _exclusion(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    bc = next((b for b in model.bcs if b.name == args["load"]), None)
    if bc is None:
        raise ModelError(f"no load named {args['load']!r}")
    built = ctx.session.built(model)
    before = inspect.target_facts(model, built, bc.selection)
    work = copy.deepcopy(model)
    if args.get("use_selection"):
        picked = ctx.selection()
        if not picked or not picked.get("tags"):
            raise ModelError("nothing is selected in the viewport")
        tags = {int(t) for t in picked["tags"]}
        if not tags <= set(before["highlight"]["tags"]):
            raise ModelError("the selected geometry is not part of this load's target")
        facts = api_inspect(model, built)
        sub = {"union": [_entity_recipe(facts, t) for t in sorted(tags)]}
    elif "exclude" in args:
        sub = build.selector_recipe(work, args["exclude"])
    else:
        raise ModelError("say what to exclude: a selector or the viewport selection")
    old = model.selections[bc.selection].recipe
    if not old:
        raise ModelError(f"{bc.name}'s target is a fixed list of entities, not a rule")
    probe = "__exclude_probe__"
    build.add_curve_selection(work, probe, sub)
    removed = inspect.target_facts(work, ctx.session.built(work), probe)
    if removed["members"] == 0:
        if "exclude" in args:
            ex = args["exclude"]
            return {"status": "needs_decision", "code": "partition_required", "committed": False,
                    "message": ("the region to exclude is not a whole boundary segment of "
                                f"{bc.name}; a partition of the owning part at the region's "
                                "end is needed first (propose_partition), which rebuilds the "
                                "geometry and remeshes"),
                    "region": ex, "current_target": before}
        raise ModelError("the selection does not match any segment of the load")
    new_recipe = {"difference": [old, sub]}
    build.add_curve_selection(work, bc.selection, new_recipe)
    after = inspect.target_facts(work, ctx.session.built(work), bc.selection)

    def mutate(m: Model) -> None:
        build.add_curve_selection(m, bc.selection, new_recipe)

    a0 = (before.get("physical_area") or {}).get("value") or 0.0
    a1 = (after.get("physical_area") or {}).get("value") or 0.0
    target = {"load": bc.name, "kind": type(bc).__name__,
              "area_before_m2": a0, "area_after_m2": a1, "removed_area_m2": a0 - a1,
              "length_before_m": (before.get("geometric_measure") or {}).get("value"),
              "length_after_m": (after.get("geometric_measure") or {}).get("value"),
              "removed": removed, "highlight": removed["highlight"],
              "left_uncovered": "the excluded region gets no load; without another "
                                "assignment it is implicitly insulated (zero flux)"}
    prop = ctx.session.propose(
        tool="propose_exclusion", args=args,
        title=f"Exclude {a0 - a1:.4g} m^2 from '{bc.name}'", mutate=mutate,
        cls="consequential", reason="changing where a boundary law applies needs the analyst",
        targets=[target], variant=variant,
        decisions=[{"question": "What law applies on the excluded region (e.g. under an "
                                "insulating collar): adiabatic, a contact to a modeled collar, "
                                "or a reduced film? Excluding the film does not by itself "
                                "approve insulation."}])
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


def api_inspect(model: Model, built: Any) -> dict[str, Any]:
    from .. import api

    return api.inspect_geometry(model, built)


def _entity_recipe(facts: dict[str, Any], tag: int) -> dict[str, Any]:
    b = next(e for e in facts["boundaries"] if int(e["tag"]) == tag)
    x0, y0, _z0, x1, y1, _z1 = b["bounds"]
    return {"status": "shared" if len(b.get("domains", [])) > 1 else "exterior",
            "x": [x0, x1], "y": [y0, y1], "tolerance": 1e-9}


CAPABILITIES = {
    "fluid_front_arrival": {
        "supported": False,
        "why": ("the coupled streams are quasi-steady 1-D energy balances: the fluid has no "
                "transport storage or delay, so a temperature front reaches every point of the "
                "stream instantly; a smaller time step cannot supply the missing physics"),
        "can_compute": "the wall and solid temperature response to instantaneous fluid "
                       "temperatures (transient conduction with quasi-steady streams)",
        "needs": "a transport (advection) model with fluid storage, or an independent "
                 "residence-time estimate L*A*rho/m_dot labelled as such (only on request)",
    },
    "time_step_refinement_for_missing_physics": {
        "supported": False,
        "why": "time refinement reduces temporal discretization error of the equations solved; "
               "it does not add physics the formulation lacks",
        "can_compute": "temporal convergence of the modeled quantities (M2)",
        "needs": "a formulation that contains the phenomenon",
    },
    "contact_width_change": {
        "supported": True,
        "why": "",
        "can_compute": ("a seated contact's width changed by moving polygon vertices with "
                        "propose_vertex_edit: the preview lists every target whose area "
                        "changes, targets that follow the moved boundary, and any newly "
                        "uncovered boundary; loads, contacts and materials keep their laws"),
        "needs": "",
    },
    "3d": {"supported": False, "why": "the solver is 2D planar or axisymmetric",
           "can_compute": "2D sections with stated depth or revolution", "needs": "a 3D model"},
    "cfd": {"supported": False, "why": "flow fields are not solved; films come from values or "
            "correlations", "can_compute": "conduction with film or stream boundary models",
            "needs": "a CFD analysis"},
    "phase_change": {"supported": False, "why": "phase change is on hold in this build",
                     "can_compute": "sensible heating only", "needs": "a later release"},
    "steady_conduction": {"supported": True, "why": "", "can_compute": "steady temperatures, "
                          "heat flows, contact jumps", "needs": ""},
    "transient_conduction": {"supported": True, "why": "", "can_compute": "temperature and heat "
                             "flow histories, stored energy", "needs": ""},
}


@tool("check_capability", "Can the model answer this?", "read",
      "Ask whether ThermalFEA's formulation can answer a kind of question before trying. "
      "Keys: " + ", ".join(sorted(CAPABILITIES)) + ". Returns supported, why, what it can "
      "compute instead and what extra physics or evidence would be needed.",
      {"phenomenon": {"type": "string", "enum": sorted(CAPABILITIES)}}, ["phenomenon"])
def _capability(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return {"phenomenon": args["phenomenon"], **CAPABILITIES[args["phenomenon"]],
            "solves": 0}


@tool("refinement_study", "Mesh or time refinement study", "run",
      "Solve the same case at three or more systematically refined levels and judge the "
      "sequence of one quantity (M2): spatial (mesh sizes scaled by each factor, divisions "
      "scaled inversely) or temporal (fixed time step dt0 x factor). Counts the refinement "
      "budget. Returns the verdict with element counts and the underlying data.",
      {"kind": {"type": "string", "enum": ["spatial", "temporal"]},
       "factors": {"type": "array", "items": {"type": "number"}},
       "quantity": {"type": "object"}, "tolerance": {"type": "number"},
       "unit": {"type": "string"}, "dt0": _VALUE, "variant": {"type": "string"}},
      ["kind", "factors", "quantity", "tolerance", "unit"])
def _refinement(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    factors = [float(f) for f in args["factors"]]
    if len(factors) < 3 or any(f <= 0 for f in factors):
        raise ModelError("give at least three positive refinement factors (coarse to fine)")
    if any(b >= a for a, b in zip(factors, factors[1:], strict=False)):
        raise ModelError("factors must decrease (each level finer than the previous)")
    variant = args.get("variant")
    model, rev = _effective(ctx, variant)
    validate_measure(model, args["quantity"], args["unit"], "refinement quantity")
    authority.consume(ctx.record, "refinements", len(factors) - 1)
    basis = physical_digest(to_json(_model(ctx, variant)[0]))
    if args["kind"] == "temporal":
        if model.solution.kind != "transient" or "dt0" not in args:
            raise ModelError("a temporal study needs a transient case and dt0")
        dt0 = build.si(args["dt0"], "time", "dt0")
    levels = []
    for i, f in enumerate(factors):
        case = copy.deepcopy(model)
        ms = case.mesh_settings
        if args["kind"] == "spatial":
            ms.global_size *= f
            ms.curve_sizes = {k: v * f for k, v in ms.curve_sizes.items()}
            ms.part_sizes = {k: v * f for k, v in ms.part_sizes.items()}
            ms.point_sizes = {k: v * f for k, v in ms.point_sizes.items()}
            ms.curve_divisions = {k: max(1, int(round(v / f)))
                                  for k, v in ms.curve_divisions.items()}
        else:
            case.solution.auto_timestep = False
            case.solution.initial_dt = dt0 * f
            case.solution.dt_max = dt0 * f
        gate = ctx.jobs.admit(variant)
        if not gate["admit"]:
            levels.append({"factor": f, "status": "not_run", "reason": gate["reason"]})
            break
        run = ctx.jobs.submit(to_json(case), label=f"{args['kind']} level {i + 1} (x{f:g})",
                              variant=variant, basis_physical=basis,
                              purpose=f"{args['kind']} refinement", sample={"factor": f})
        run = ctx.jobs.wait(run["run_id"], timeout=max(60.0, float(run["wall_time_s"])))
        level = {"factor": f, "run_id": run["run_id"], "state": run["state"],
                 "elements": (run.get("mesh") or {}).get("elements")}
        if run["state"] == "complete":
            res = api.Results(results_path(ctx.record, run))
            case_m = api.load(ctx.record.run_dir(run["run_id"]) / "case.tfea")
            q = dict(args["quantity"])
            q["unit"] = args["unit"]
            out = api.measure(res, _request(case_m, q), run_id=res.run_id)
            level.update(value=float(out["value"]), location=out.get("location"),
                         time=out.get("time"))
        levels.append(level)
    ok = [lv for lv in levels if lv.get("value") is not None]
    seq = [{"resolution": (lv["elements"] if args["kind"] == "spatial" else 1.0 / lv["factor"]),
            "value": lv["value"], "location": None} for lv in ok]
    verdict = checks.sequence_verdict(seq, tolerance=float(args["tolerance"]),
                                      unit=args["unit"], kind=args["kind"])
    if len(ok) < len(factors):
        verdict["status"] = "unresolved"
        verdict["observed"]["reason"] = "not every level produced a result"
    with ctx.record.update() as d:
        d["evidence"].setdefault("refinements", []).append(
            {"time": now(), "kind": args["kind"], "levels": levels, "verdict": verdict,
             "revision": rev})
    return {"levels": levels, "verdict": verdict, "solves": len(levels), "committed": True}


@tool("check_method_domain", "Check a method's domain", "read",
      "Compare inputs with a method's declared applicability domain in established or "
      "exploratory mode. Established: outside the domain pauses for the analyst. "
      "Exploratory: proceed only as a labelled experimental variant.",
      {"method": {"type": "string"}, "values": {"type": "object"},
       "mode": {"type": "string", "enum": ["established", "exploratory"]}},
      ["method", "values"])
def _method_domain(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .methods.governance import domain_check

    return domain_check(args["method"], {k: float(v) for k, v in args["values"].items()},
                        mode=args.get("mode", "established"))


@tool("propose_method_feedback", "Propose a method improvement", "read",
      "Record a correction to a method as a proposed improvement with the case evidence. It is "
      "kept apart from the released method and never generalized without a reviewed version.",
      {"method": {"type": "string"}, "correction": {"type": "string"},
       "evidence": {"type": "object"}}, ["method", "correction", "evidence"])
def _feedback(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .methods.governance import record_feedback

    return {"feedback": record_feedback(ctx.record, method=args["method"],
                                        correction=args["correction"],
                                        evidence=args["evidence"], by=ctx.session.actor)}


def _relaxations(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[str]:
    by_new = {r.get("name"): r for r in new}
    out = []
    for r in old:
        n = by_new.get(r.get("name"))
        if n is None:
            out.append(f"{r.get('name')} removed")
            continue
        if n.get("operator") != r.get("operator") or n.get("unit") != r.get("unit") or \
                n.get("quantity") != r.get("quantity"):
            out.append(f"{r.get('name')} redefined")
            continue
        lo, ln = float(r["limit"]), float(n["limit"])
        if (r["operator"] in ("<", "<=") and ln > lo) or (r["operator"] in (">", ">=")
                                                         and ln < lo):
            out.append(f"{r.get('name')} limit relaxed from {lo:g} to {ln:g} {r.get('unit')}")
        if float(n.get("tolerance") or 0) > float(r.get("tolerance") or 0):
            out.append(f"{r.get('name')} tolerance widened")
    return out


@tool("set_requirements", "Record the study requirements", "read",
      "Register (a new version of) the study's acceptance requirements: name, quantity, "
      "operator, limit, unit, optional tolerance and required flag. Adding or tightening "
      "applies; relaxing, redefining or removing a requirement waits for the analyst, and the "
      "earlier version and its verdicts are kept.",
      {"requirements": {"type": "array"}, "reason": {"type": "string"}}, ["requirements"])
def _set_requirements(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    new = copy.deepcopy(args["requirements"])
    for r in new:
        for key in ("name", "quantity", "operator", "limit"):
            if key not in r:
                raise ModelError(f"each requirement needs {key!r}")
    cur = ctx.record.data["requirements"]["current"]
    relaxed = _relaxations(cur, new)
    entry = {"id": new_id("reqs"), "time": now(), "requirements": new,
             "reason": args.get("reason", ""), "by": ctx.session.actor, "relaxes": relaxed}
    with ctx.record.update() as d:
        if relaxed:
            entry["status"] = "pending_analyst"
            d["requirements"].setdefault("pending", []).append(entry)
        else:
            entry["status"] = "current"
            d["requirements"]["revisions"].append(entry)
            d["requirements"]["current"] = new
    if relaxed:
        return {"status": "needs_decision", "code": "criterion_relaxation", "committed": False,
                "pending_id": entry["id"], "relaxes": relaxed,
                "message": "relaxing a criterion needs explicit analyst authorization; the "
                           "current requirements stay in force"}
    return {"status": "recorded", "version": len(ctx.record.data["requirements"]["revisions"])}


@tool("propose_analysis_settings", "Propose analysis settings", "propose",
      "Set steady or transient analysis; a transient needs the end time and a uniform initial "
      "temperature (with units). Time stepping stays automatic unless a refinement study "
      "fixes it.",
      {"kind": {"type": "string", "enum": ["steady", "transient"]}, "end_time": _VALUE,
       "initial_temperature": _VALUE,
       "source": {"type": "string", "enum": ["supplied", "derived", "assumed"]},
       "variant": {"type": "string"}, "apply": {"type": "boolean"}},
      ["kind", "source"])
def _analysis(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from ..model.model import InitialCondition

    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    if args["kind"] == "transient":
        if "end_time" not in args or "initial_temperature" not in args:
            raise ModelError("a transient analysis needs end_time and initial_temperature")
        end = build.si(args["end_time"], "time", "end time")
        t0 = build.si(args["initial_temperature"], "temperature", "initial temperature")
        if end <= 0:
            raise ModelError("the end time must be positive")

    def mutate(m: Model) -> None:
        m.solution.kind = args["kind"]
        if args["kind"] == "transient":
            m.solution.end_time = end
            m.initial_condition = InitialCondition("uniform", value=Constant(t0))

    cls, reason = _draft_or(ctx, model, "consequential", variant)
    if args["source"] == "assumed":
        cls, reason = "consequential", "assumed analysis settings"
    prop = ctx.session.propose(tool="propose_analysis_settings", args=args,
                               title=f"{args['kind']} analysis", mutate=mutate, cls=cls,
                               reason=reason, variant=variant,
                               targets=[{"analysis": args["kind"]}])
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


@tool("estimate_budget", "Estimate the computational budget", "read",
      "Estimate the solves (and time, when run history exists) an investigation needs: "
      "threshold searches per scenario (lo, hi, target_width, include, interior, crossings), "
      "single runs and refinement studies, with contingency. Returns the recommended "
      "authorization and any limitation of the current study limits. Changes nothing.",
      {"searches": {"type": "array"}, "single_runs": {"type": "integer"},
       "refinements": {"type": "array"}, "contingency": {"type": "number"},
       "retries": {"type": "integer"}})
def _estimate_budget(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .budget import estimate

    return {"estimate": estimate(args, per_solve_s=ctx.jobs.estimate_s(),
                                 state=authority.budget_state(ctx.record)),
            "budget": authority.budget_state(ctx.record), "solves": 0}


@tool("plot_quantity", "Plot a stored quantity", "report",
      "Plot one quantity from stored runs without solving: against time for transient runs "
      "(x='time'), across runs (x='run'), or against a varied parameter (x='parameter' with "
      "'parameter'). Units, location and time are changed by replotting. Writes a PNG and a "
      "CSV in which every point carries its run id.",
      {"run_ids": {"type": "array", "items": {"type": "string"}}, "quantity": {"type": "object"},
       "unit": {"type": "string"}, "x": {"type": "string", "enum": ["time", "run", "parameter"]},
       "parameter": {"type": "string"}, "title": {"type": "string"}, "limit": {"type": "number"}},
      ["run_ids", "quantity", "x"])
def _plot_quantity(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api
    from .plots import history, plot_series

    series: list[dict[str, Any]] = []
    flat: list[dict[str, Any]] = []
    for k, run_id in enumerate(args["run_ids"]):
        run, results, model = _results(ctx, run_id)
        validate_measure(model, args["quantity"], args.get("unit"), "plot quantity")
        req = _request(model, dict(args["quantity"]))
        req.pop("unit", None)
        if args["x"] == "time":
            pts = history(results, req, unit=args.get("unit"))
            for pt in pts:  # trace to the study run id (the file's own id is kept)
                pt["results_run_id"], pt["run_id"] = pt["run_id"], run_id
            series.append({"label": run.get("label") or run_id, "points": pts})
            continue
        m = api.measure(results, {**req, **({"unit": args["unit"]} if args.get("unit") else {})},
                        run_id=results.run_id)
        if args["x"] == "parameter":
            pname = args.get("parameter")
            x = (run.get("sample") or {}).get(pname)
            if x is None and pname:
                x = (model.parameters or {}).get(pname, {}).get("default")
            if x is None:
                raise ModelError(f"run {run_id} has no value for parameter {pname!r}")
        else:
            x = float(k + 1)
        flat.append({"x": float(x), "y": float(m["value"]), "run_id": run_id,
                     "time": m.get("time"), "label": run.get("label")})
    if flat:
        flat.sort(key=lambda p: p["x"])
        series.append({"label": args["quantity"].get("quantity", "value"), "points": flat})
    name = new_id("plot")
    out = plot_series(ctx.record.root / "reports" / "plots", series, name=name,
                      title=args.get("title") or str(args["quantity"].get("quantity")),
                      x_label={"time": "time [s]", "run": "run (order given)",
                               "parameter": str(args.get("parameter"))}[args["x"]],
                      y_label=f"{args['quantity'].get('quantity')} [{args.get('unit') or 'SI'}]",
                      limit=args.get("limit"))
    with ctx.record.update() as d:
        d["reports"].append({"id": name, "title": f"Plot: {args.get('title') or name}",
                             "time": now(), "path": "reports/plots", "kind": "plot",
                             "files": [Path(out["png"]).name, Path(out["csv"]).name]})
    return {"solves": 0, "plot": {"png": Path(out["png"]).name, "csv": Path(out["csv"]).name,
                                  "rows": out["rows"], "n_points": out["n_points"]}}


@tool("continue_run", "Continue a transient run", "run",
      "Extend a completed transient run to a later end time through the solver's supported "
      "restart checks (same model and mesh). The continuation is a new run that records the "
      "run it continues; the original results are unchanged. Consumes one solve attempt.",
      {"run_id": {"type": "string"}, "end_time": _VALUE, "label": {"type": "string"},
       "wait_s": {"type": "number"}},
      ["run_id", "end_time"])
def _continue_run(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api

    run, results, model = _results(ctx, args["run_id"])
    if run["state"] != "complete":
        raise ModelError(f"run {args['run_id']} is {run['state']}; only a complete run can be "
                         "continued")
    if model.solution.kind != "transient":
        raise ModelError("only a transient run can be continued")
    end = build.si(args["end_time"], "time", "end time")
    stored_end = float(results.times[-1])
    if end <= stored_end * (1 + 1e-12):
        raise ModelError(f"the new end time must be after the stored end ({stored_end:g} s)")
    gate = ctx.jobs.admit(run.get("variant"))
    if not gate["admit"]:
        return {"status": "refused", "code": "budget_insufficient", "committed": False,
                "message": gate["reason"], "planner": gate}
    case = api.load(ctx.record.run_dir(args["run_id"]) / "case.tfea")
    case.solution.end_time = end
    new = ctx.jobs.submit(to_json(case), label=args.get("label") or
                          f"{run.get('label')} continued to {end:g} s",
                          variant=run.get("variant"), basis_physical=run.get("basis_physical"),
                          operation_id=args["operation_id"], purpose="continuation",
                          restart_from=args["run_id"])
    wait = min(float(args.get("wait_s", 0.0)), 120.0)
    if wait > 0:
        ctx.jobs.wait(new["run_id"], timeout=wait)
    return {"run": _run_view(ctx, new["run_id"]), "continued_from": args["run_id"],
            "committed": True}


@tool("propose_vertex_edit", "Propose moving polygon vertices", "propose",
      "Move existing vertices of a polygon geometry operation (e.g. narrow a seat by moving "
      "the casing step). Give the operation id and moves [{from: [x, y], to: [x, y]}] in "
      "'unit'. The outline must stay simple. The preview rebuilds the geometry and lists every "
      "target whose members or physical area change, boundaries left uncovered (their law "
      "needs a decision) and assignments carried over unchanged. Remeshing follows.",
      {"op": {"type": "string"}, "moves": {"type": "array"}, "unit": {"type": "string"},
       "variant": {"type": "string"}, "apply": {"type": "boolean"}},
      ["op", "moves", "unit"])
def _vertex_edit(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from .. import api
    from ..model.geometry_ops import Polygon
    from ..model.serialize import from_json

    variant = args.get("variant")
    model, _rev = _model(ctx, variant)
    op = next((o for o in model.geometry if getattr(o, "id", None) == args["op"]), None)
    if not isinstance(op, Polygon):
        polys = [o.id for o in model.geometry if isinstance(o, Polygon)]
        raise ModelError(f"{args['op']!r} is not a polygon operation; polygons: "
                         + (", ".join(polys) or "none"))
    unit = args["unit"]
    verts = [tuple(v) for v in op.vertices]
    new = list(verts)
    tol = 1e-9 * max(1.0, max(abs(c) for v in verts for c in v))
    moved = []
    for k, mv in enumerate(args["moves"]):
        if not (isinstance(mv, dict) and "from" in mv and "to" in mv):
            raise ModelError(f"move {k + 1} needs 'from' and 'to' points")
        fx, fy = (build.length(c, unit, f"move {k + 1} from") for c in mv["from"])
        tx, ty = (build.length(c, unit, f"move {k + 1} to") for c in mv["to"])
        hits = [i for i, v in enumerate(verts) if abs(v[0] - fx) <= tol and abs(v[1] - fy) <= tol]
        if len(hits) != 1:
            raise ModelError(f"move {k + 1}: no single vertex of {op.id} at "
                             f"({mv['from'][0]}, {mv['from'][1]}) {unit}")
        new[hits[0]] = (tx, ty)
        moved.append({"vertex": hits[0], "from_m": [fx, fy], "to_m": [tx, ty]})
    build._polygon_vertices({"points": [list(v) for v in new]}, op.id, "m",
                            model.analysis)  # simple, nonzero area, axisymmetric radius

    # refreshed-geometry preview: every used target before and after, and coverage
    before_m, _ = _effective(ctx, variant)
    b_built = api.build(before_m)
    after_m = from_json(copy.deepcopy(to_json(before_m)))
    next(o for o in after_m.geometry if getattr(o, "id", None) == op.id).vertices = list(new)
    a_built0 = api.build(after_m)
    remap, unresolved = _reidentify(before_m, b_built, after_m, a_built0,
                                    [(tuple(m_["from_m"]), tuple(m_["to_m"])) for m_ in moved])
    if unresolved:
        raise ModelError("these geometry-bound targets cannot be followed through the edit: "
                         + ", ".join(unresolved) + "; define them by role (a recipe) first")

    def mutate(m: Model) -> None:
        o = next(o for o in m.geometry if getattr(o, "id", None) == op.id)
        o.vertices = list(new)
        for name, (tags, fps) in remap.items():
            if name in m.selections:
                m.selections[name].tags = list(tags)
                m.selections[name].fingerprints = list(fps)

    after_m = from_json(copy.deepcopy(to_json(before_m)))
    mutate(after_m)
    b_facts = {n: inspect.target_facts(before_m, b_built, n) for n in _used_selections(before_m)}
    b_cov = api.coverage_audit(before_m, b_built)
    a_built = api.build(after_m)
    a_facts = {n: inspect.target_facts(after_m, a_built, n) for n in _used_selections(after_m)}
    a_cov = api.coverage_audit(after_m, a_built)
    ctx.session._built_key = None  # the session cache now holds an unrelated build
    changed = []
    for n in sorted(set(b_facts) | set(a_facts)):
        b, a = b_facts.get(n) or {}, a_facts.get(n) or {}
        ab = (b.get("physical_area") or {}).get("value")
        aa = (a.get("physical_area") or {}).get("value")
        if b.get("members") != a.get("members") or (
                ab is not None and aa is not None and not math.isclose(ab, aa, rel_tol=1e-9)):
            changed.append({"selection": n, "used_by": a.get("used_by") or b.get("used_by"),
                            "members": [b.get("members"), a.get("members")],
                            "physical_area_m2": [ab, aa], "highlight": a.get("highlight")})
    empty = [n for n, f in a_facts.items() if f.get("members") == 0]
    gap_before = b_cov["global"].get("implicit_zero_flux_area_m2") or 0.0
    gap_after = a_cov["global"].get("implicit_zero_flux_area_m2") or 0.0
    targets = [{"operation": op.id, "moves": moved, "unit": "m",
                "reidentified": sorted(remap), "changed_targets": changed,
                "targets_now_empty": empty,
                "uncovered_exterior_area_m2": [gap_before, gap_after],
                "carried_over": "every load, contact and material keeps its law and value; "
                                "targets defined by role and coordinates re-resolve"}]
    decisions = []
    if gap_after > gap_before * (1 + 1e-9) + 1e-12:
        decisions.append({"question": (f"The edit exposes {gap_after - gap_before:.4g} m^2 of "
                                       "new uncovered boundary (implicitly insulated). Which "
                                       "law applies there (adiabatic gap, a film, a contact)?")})
    for c in changed:
        if c["selection"] in remap and c["physical_area_m2"][0] is not None \
                and c["physical_area_m2"][1] is not None:
            a0, a1 = c["physical_area_m2"]
            decisions.append({"question": (
                f"Target {c['selection']} (used by {', '.join(c.get('used_by') or []) or 'none'})"
                f" follows the moved boundary and its area changes from {a0:.4g} to {a1:.4g} "
                "m^2. Does the same law apply over the changed boundary?")})
    if empty:
        raise ModelError("the edit leaves target(s) with no geometry: " + ", ".join(empty)
                         + "; adjust the move or update those targets first")
    cls, reason = _draft_or(ctx, model, "consequential", variant)
    prop = ctx.session.propose(tool="propose_vertex_edit", args=args,
                               title=f"Move {len(moved)} vertex/vertices of {op.id}",
                               mutate=mutate, cls=cls, reason=reason, targets=targets,
                               decisions=decisions, variant=variant)
    return _proposal_result(ctx, prop, auto_apply=args.get("apply", True))


def _reidentify(before: Model, b_built: Any, after: Model, a_built: Any,
                moves: list[tuple[tuple[float, float], tuple[float, float]]]
                ) -> tuple[dict[str, tuple[list[int], list[Any]]], list[str]]:
    """Follow geometry-bound (fingerprint) selections through a vertex edit.

    Domains follow the geometry operations that produce them; boundaries follow their end
    points mapped through the moves. Recipe-defined selections re-resolve by themselves.
    """
    from .. import api

    bf, af = api.inspect_geometry(before, b_built), api.inspect_geometry(after, a_built)
    tol = 1e-9 * max(1.0, abs(b_built.bbox[3]), abs(b_built.bbox[4]))

    def key(pt: Any) -> tuple[float, float]:
        return (round(pt[0] / tol) * tol, round(pt[1] / tol) * tol)

    move = {key(f): t for f, t in moves}
    bv = {int(v["tag"]): v["center"][:2] for v in bf["vertices"]}
    av = {int(v["tag"]): v["center"][:2] for v in af["vertices"]}
    a_edges = {}
    for b in af["boundaries"]:
        ends = frozenset(key(av[int(t)]) for t in b["vertices"])
        a_edges[ends] = int(b["tag"])
    b_edges = {int(b["tag"]): b for b in bf["boundaries"]}
    a_dom = {}
    for d in af["domains"]:
        a_dom.setdefault(frozenset(d["contributors"]), []).append(int(d["tag"]))
    b_dom = {int(d["tag"]): frozenset(d["contributors"]) for d in bf["domains"]}
    remap: dict[str, tuple[list[int], list[Any]]] = {}
    unresolved: list[str] = []
    for name, sel in before.selections.items():
        if name == "all" or sel.recipe or not sel.tags:
            continue
        new_tags: list[int] = []
        for t in sel.tags:
            if sel.dim == 2:
                hits = a_dom.get(b_dom.get(int(t), frozenset()), [])
            else:
                e = b_edges.get(int(t))
                ends = frozenset(key(move.get(key(bv[int(v)]), bv[int(v)]))
                                 for v in (e["vertices"] if e else []))
                hits = [a_edges[ends]] if ends in a_edges else []
            if len(hits) != 1:
                unresolved.append(name)
                break
            new_tags.append(hits[0])
        else:
            store = a_built.surfaces if sel.dim == 2 else a_built.curves
            remap[name] = (new_tags, [store[t] for t in new_tags])
    return remap, sorted(set(unresolved))


def _used_selections(model: Model) -> list[str]:
    used = {i.selection for i in [*model.bcs, *model.contacts]}
    used |= {w for s in model.streams for w in s.walls}
    return sorted(n for n in used if n in model.selections)
