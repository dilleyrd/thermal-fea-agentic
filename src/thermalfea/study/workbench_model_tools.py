"""General-model tools of the study assistant (3C): the same services as the direct controls.

Every tool here calls the study service through the scope the owner opened. The service owns the
study, revision, lease and grants; the model can only name objects, operations and granted runs.

* Always available (no study data is returned): the operation catalog, the public material, fluid
  and correlation libraries, unit conversion, the film calculator, a typed proposal, a request for
  more access, and navigation of the owner's page.
* With the owner's ``model`` permission: read the draft model, one object, and the topology.
* With ``results`` for named runs: stored readings of those runs, in the owner's order.

No tool saves, approves, starts, cancels or exports. A proposal is checked on a scratch copy and
recorded; it reaches the draft only when the owner adopts it.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from typing import Any

from ..core.errors import ThermalFEAError
from ..model.compare import model_changes
from ..model.serialize import from_json, to_json
from . import native_files as nf
from . import native_ops, workbench_mesh
from . import native_tools as ntools
from . import native_view as nview
from .native_draft import NativeDraft
from .workbench_tools import ToolResult, ToolSpec

__all__ = ["AssistantModelTools", "MODEL_TOOL_NAMES", "compact_reading", "model_tool_specs"]

log = logging.getLogger(__name__)

SCOPED_CLASS = "owner_scoped_operation"
MAX_LIST = 60
MAX_ROWS = 200
RESTRICTIONS = (
    "works through the study service with the owner's permissions",
    "no save, approval, submit, cancel, export, file, path, handle or permission operation",
)
READINGS = ("info", "probe", "nodal_probe", "path", "history", "heat_flows", "contacts",
            "energy", "films", "streams", "stream_curves", "network", "summary",
            "part_temperatures")
STAGES = ("define", "inspect", "review", "solve", "evaluate")
EXPORTS = ("nodal_csv", "vtu", "contour_image", "vector_image", "chart_image", "chart_csv",
           "report_html", "animation", "model", "model_schema1", "portable")
GRANTS = ("plan", "model", "mesh", "prepare", "results")

_STR = {"type": "string"}
_NUM = {"type": "number"}
_RUN = {"type": "string", "description": "A run ID listed in the study header."}
_ADDRESS = {"type": "string", "description": "An object address from ThermalFEA, for example "
            "part:..., load:..., geometry:left or meshrule:part_sizes:Left part."}

#: name -> (grant or None, description, properties, required)
_TOOLS: dict[str, tuple[str | None, str, dict[str, Any], tuple[str, ...]]] = {
    "describe_operations": (None, (
        "Exact arguments of the operations propose_changes accepts. Name operations or a group "
        "(geometry, selection, part, material, load, contact, flow, mesh, analysis, object or "
        "model). "
        "Without arguments it lists every operation with one line."),
        {"operations": {"type": "array", "items": _STR}, "group": _STR}, ()),
    "propose_changes": (None, (
        "Propose one complete change of the study's draft as a list of typed operations, in "
        "order. ThermalFEA checks the whole list on a copy and records it for the engineer, who "
        "corrects, uses or declines it. Nothing is applied, saved or solved. Each item is {op, "
        "...arguments}; read describe_operations for the arguments first. Dimensional values "
        "need a unit: {value, unit}. State every value you assumed in assumptions; ask instead "
        "of inventing a property, dimension or condition."),
        {"purpose": {"type": "string", "description": "One sentence for the engineer."},
         "operations": {"type": "array", "items": {
             "type": "object", "properties": {"op": _STR}, "required": ["op"]}},
         "assumptions": {"type": "array", "items": _STR}}, ("purpose", "operations")),
    "look_up": (None, (
        "Built-in library data: materials, fluids, correlations or units. name selects one "
        "entry; without it the names are listed."),
        {"library": {"type": "string",
                     "enum": ["materials", "fluids", "correlations", "units"]}, "name": _STR},
        ("library",)),
    "convert_units": (None, (
        "Convert one value with ThermalFEA. difference is true for a temperature difference."),
        {"value": _NUM, "quantity": _STR, "from": _STR, "to": _STR,
         "difference": {"type": "boolean"}}, ("value", "quantity", "from", "to")),
    "calculate_film": (None, (
        "Calculate a heat-transfer coefficient with a native correlation: spec {correlation, "
        "fluid, inputs...} as look_up correlations describes. Returns h, the dimensionless "
        "numbers, the valid range and warnings."), {"spec": {"type": "object"}}, ("spec",)),
    "request_access": (None, (
        "Ask the engineer for access you need: plan (the study plan), model (read the draft), "
        "mesh, prepare or results "
        "(name run IDs, baseline first). The engineer decides; nothing is granted by asking."),
        {"need": {"type": "array", "items": {"type": "string", "enum": list(GRANTS)}},
         "runs": {"type": "array", "items": _STR}, "reason": _STR}, ("need", "reason")),
    "suggest_plan": (None, (
        "Suggest entries for the study plan that stays with the study when a revision is saved. "
        "Give only the entries you want to add or change, each in one to three sentences: the "
        "engineering question, the quantity of interest, assumptions, the next step, the "
        "decision you need from the engineer, or a difference you found between the objective "
        "and the model. keep_loads names loads of the permitted runs; ThermalFEA then keeps "
        "their stored heat rates, or the change between the two runs, with the plan. The "
        "engineer uses, edits or dismisses the entries. A plan gives no permission."),
        {"question": _STR, "quantity": _STR, "assumptions": _STR, "next_step": _STR,
         "decision": _STR, "discrepancy": _STR,
         "keep_loads": {"type": "array", "items": _STR}}, ()),
    "show_in_workbench": (None, (
        "Show something on the engineer's page: an object by address, a stage, or a quantity of "
        "a permitted run (temperature, flux_magnitude, flux_x, flux_y) at a step."),
        {"address": _ADDRESS, "stage": {"type": "string", "enum": list(STAGES)}, "run_id": _RUN,
         "quantity": _STR, "step": {"type": "integer"}}, ()),
    "prepare_export": (None, (
        "Prepare a file for the engineer to download: options as the export dialog. A chart "
        "names its reading (path or history) and spec as in read_results; its numbers come from "
        "the stored run. You never receive the file."),
        {"kind": {"type": "string", "enum": list(EXPORTS)}, "run_id": _RUN,
         "options": {"type": "object"}}, ("kind",)),
    "read_model": ("model", (
        "Read the current draft: its objects with addresses, issues, open entries, mesh rules "
        "with their effect, load groups, uploaded files that import_geometry can use, and what "
        "differs from the saved revision."),
        {"group": {"type": "string", "description": "Only one Explorer group."}}, ()),
    "read_object": ("model", (
        "Read every property of one object, with units, defaults, allowed values, source and "
        "what uses it."), {"address": _ADDRESS}, ("address",)),
    "inspect_topology": ("model", (
        "Points (dim 0), boundaries (dim 1) or surfaces (dim 2) of the draft geometry with "
        "position, size, parts, sets and loads. target restricts them with the same selector "
        "operations use, for example {part, status: exterior, x: [0, 0], unit: mm}, and shows "
        "what a selector would match."),
        {"dim": {"type": "integer", "enum": [0, 1, 2]}, "target": {"type": "object"}},
        ("dim",)),
    "read_results": ("results", (
        "Read stored results of one permitted run. reading is info, probe {x_m, y_m}, "
        "nodal_probe, path {spec}, history {spec}, heat_flows, contacts, energy, films, streams, "
        "stream_curves {stream}, network, summary (text) or part_temperatures (highest and "
        "lowest temperature of each part with its place; while the study plan is shared also "
        "the verdict against the engineer's limits). step -1 is the last. Heat is positive "
        "into the solid; contact heat has its stated direction. Ask info first for names, times "
        "and convergence."),
        {"run_id": _RUN, "reading": {"type": "string", "enum": list(READINGS)},
         "step": {"type": "integer"}, "options": {"type": "object"}}, ("run_id", "reading")),
    "compare_results": ("results", (
        "Compare the two permitted runs, in the engineer's order, as comparison minus baseline: "
        "extremes, the peak of each part, probes [[x_m, y_m], ...] and heat of named "
        "loads (default all), with the percentage of the baseline. Says why a difference has "
        "no meaning when it has none."),
        {"quantity": _STR, "probes": {"type": "array", "items": {"type": "array", "items": _NUM}},
         "loads": {"type": "array", "items": _STR}}, ()),
}
MODEL_TOOL_NAMES = tuple(_TOOLS)


# --------------------------------------------------------------------------- catalog entries
def _executor(name: str, props: dict[str, Any], required: tuple[str, ...]) -> Any:
    def execute(ctx: Any, args: Any, _next_id: Callable[[], str]) -> ToolResult:
        given = args if isinstance(args, dict) else {}
        wrong = sorted(set(given) - set(props))
        missing = [k for k in required if k not in given]
        if not isinstance(args, dict) or wrong or missing:
            text = "; ".join([f"missing {', '.join(missing)}"] * bool(missing)
                             + [f"does not take {', '.join(wrong)}"] * bool(wrong))
            return ToolResult(ok=False, summary=f"{name}: invalid arguments", payload={
                "outcome": "invalid_arguments",
                "unknown_fields": wrong, "missing_fields": missing,
                "error": f"{name} {text or 'takes an object of arguments'}."})
        try:
            out = ctx.operations(name, copy.deepcopy(given))
        except Exception as exc:  # noqa: BLE001 - a refusal or native failure, never a crash
            known = getattr(exc, "status", None) or isinstance(exc, ThermalFEAError)
            if not known:
                log.exception("assistant tool %s failed", name)
            code = getattr(exc, "code", None) or (
                "invalid_request" if known else "operation_failed")
            text = str(exc) if known else "The operation failed. No value was returned."
            return ToolResult(
                ok=False, payload={"outcome": "refused", "error_code": code, "error": text},
                summary=f"{name} refused: {code}",
                operation={"tool": name, "outcome": "refused", "error_code": code,
                           "error": text, "result": None})
        proposal = out.pop("_proposal", None)
        outcome = str(out.get("outcome") or "completed")
        if name == "propose_changes":
            return ToolResult(ok=proposal is not None, payload=out, proposal=proposal,
                              summary=("Change recorded for review" if proposal else
                                       "Proposal needs correction"))
        return ToolResult(
            ok=True, payload={**out, "computed_by": "ThermalFEA"}, summary=f"{name}: {outcome}",
            operation={"tool": name, "outcome": outcome, "result": copy.deepcopy(out)})
    return execute


def _target(args: Any) -> str:
    keys = ("address", "run_id", "reading", "kind", "library", "name", "group", "purpose", "stage")
    return " ".join(str(args[k])[:80] for k in keys if isinstance(args.get(k), str))


def model_tool_specs(grants: dict[str, Any] | None = None) -> list[ToolSpec]:
    """The tools of a scope: the ones without study data, plus those of its grants."""
    grants = grants or {}
    specs = []
    for name, (grant, text, props, required) in _TOOLS.items():
        if grant is not None and not grants.get(grant):
            continue
        if name == "compare_results" and len(grants.get("results") or []) != 2:
            continue
        definition = {"type": "function", "function": {
            "name": name, "description": text, "parameters": {
                "type": "object", "properties": copy.deepcopy(props),
                "required": list(required), "additionalProperties": False}}}
        specs.append(ToolSpec(
            name=name, definition=definition,
            version=f"{name}/{ {'compare_results': 3, 'read_results': 2}.get(name, 1)}",
            execute=_executor(name, props, required), target_desc=_target,
            units="each value carries its unit; stored values are SI",
            restrictions=RESTRICTIONS, authority_class=SCOPED_CLASS))
    return specs


def _place(target: dict[str, Any] | None) -> dict[str, Any] | None:
    """Owner, extent and area of a compared load, without identifiers."""
    if not target:
        return None
    return {k: target[k] for k in ("owner_names", "extent_m", "length_m", "area_m2")
            if target.get(k) is not None}


def compact_reading(value: Any, limit: int = MAX_LIST) -> Any:
    """A reading with long lists thinned evenly; every thinned list says so beside it.

    First and last entries are kept. Lists that belong together keep the same positions because
    they have the same length.
    """
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            out[key] = compact_reading(item, limit)
            if isinstance(item, list) and len(item) > limit:
                out[f"{key}_shown"] = f"{len(out[key])} of {len(item)} entries, evenly spaced"
        return out
    if isinstance(value, list):
        if len(value) > limit:
            keep = sorted({round(i * (len(value) - 1) / (limit - 1)) for i in range(limit)})
            value = [value[i] for i in keep]
        return [compact_reading(v, limit) for v in value]
    return value


def compact_mesh(general: dict[str, Any]) -> dict[str, Any]:
    """Statistics of a general inspection mesh for the assistant (no arrays)."""
    return copy.deepcopy({k: v for k, v in general.items() if k != "arrays"})


def _flat(tree: list[dict[str, Any]], group: str | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def walk(node: dict[str, Any], top: str) -> None:
        where = node.get("address")
        if where and (group is None or group.lower() in top.lower()):
            rows.append({"group": top, "address": where, "label": node.get("label"),
                         "summary": node.get("summary"), "state": node.get("state")})
        for child in node.get("children") or []:
            walk(child, top or str(node.get("label") or ""))

    for item in tree:
        walk(item, str(item.get("label") or ""))
    return rows


# --------------------------------------------------------------------------- service side
class AssistantModelTools:
    """The study-service side of the tools above (mixed into the writable service).

    ``_model_tool`` is called by ``assistant_operation`` after the scope was found valid. Grants
    are checked here again, on every call.
    """

    def _model_tool(self: Any, ost: Any, scope: dict[str, Any], name: str, args: dict[str, Any],
                    body: dict[str, Any]) -> dict[str, Any]:
        grants = scope.get("grants") or {}
        grant = _TOOLS[name][0]
        runs = [r["run_id"] for r in grants.get("results") or []]
        if grant is not None and not grants.get(grant):
            what = {"model": "read this study's model", "results": "read results"}[grant]
            raise self._refusal(403, "not_authorized",
                                f"The owner did not allow the assistant to {what}.")
        rid = args.get("run_id")
        if rid is not None and rid not in runs:
            raise self._refusal(403, "not_authorized",
                                "The owner did not allow the assistant to read that run.")
        return getattr(self, f"_tool_{name}")(ost, grants, args, body)

    # ------------------------------------------------------------- no study data
    def _tool_describe_operations(self: Any, ost: Any, grants: dict[str, Any],
                                  args: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        rows = native_ops.catalog()
        names, group = args.get("operations"), args.get("group")
        if not names and not group:
            return {"operations": [{"op": r["op"], "group": r["group"], "title": r["title"]}
                                   for r in rows],
                    "next": "Name operations or a group to read their arguments."}
        if names and (not isinstance(names, list) or set(names) - {r["op"] for r in rows}):
            raise self._refusal(400, "unknown_operation", "Use operation names from the list.")
        picked = [r for r in rows if (names and r["op"] in names) or (
            group and r["group"] == group)]
        if not picked:
            raise self._refusal(400, "unknown_group", "Groups are " + ", ".join(
                dict.fromkeys(r["group"] for r in rows)) + ".")
        return {"operations": picked}

    def _tool_look_up(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                      body: dict[str, Any]) -> dict[str, Any]:
        library, name = args["library"], args.get("name")
        read = {"materials": lambda: ntools.materials_library(None),
                "fluids": ntools.fluids_library, "correlations": ntools.correlations,
                "units": ntools.units_info}.get(library)
        if read is None:
            raise self._refusal(400, "unknown_library",
                                "Libraries are materials, fluids, correlations and units.")
        data = read()
        if library == "units":
            return compact_reading(data, MAX_ROWS)
        rows = data[library]

        def label(row: dict[str, Any]) -> str:
            return str(row.get("name") or row.get("id"))
        if name is None:
            return {"library": library, "names": [
                {k: r[k] for k in ("id", "name", "label") if r.get(k)} for r in rows]}
        hit = [r for r in rows if str(name).casefold() in (
            label(r).casefold(), str(r.get("id")).casefold())]
        if not hit:
            raise self._refusal(404, "not_in_library", f"There is no {name!r} in the {library}.")
        return {"library": library, "entry": compact_reading(hit[0], 24)}

    def _tool_convert_units(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                            body: dict[str, Any]) -> dict[str, Any]:
        return dict(ntools.convert(args["value"], str(args["quantity"]), str(args["from"]),
                                   str(args["to"]), difference=args.get("difference") is True))

    def _tool_calculate_film(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                             body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(args["spec"], dict):
            raise self._refusal(400, "invalid_spec", "spec is an object of inputs.")
        return {"result": compact_reading(ntools.htc(args["spec"], None))}

    def _tool_request_access(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                             body: dict[str, Any]) -> dict[str, Any]:
        need, runs = args["need"], args.get("runs") or []
        if not isinstance(need, list) or not need or set(need) - set(GRANTS):
            raise self._refusal(400, "invalid_request", "need names " + ", ".join(GRANTS) + ".")
        need, runs = [g for g in GRANTS if g in need], [str(r)[:80] for r in runs][:2]
        shared = {r["run_id"] for r in grants.get("results") or []}
        held = [g for g in need if grants.get(g) and (g != "results" or set(runs) <= shared)]
        if held == need:
            return {"outcome": "already_allowed", "need": need, "runs": runs,
                    "note": "The engineer has allowed this already and nothing is pending. Use "
                            "the tools for it now."}
        return {"outcome": "requested", "need": need, "runs": runs,
                "reason": str(args["reason"])[:400], "already_allowed": held,
                "note": "The engineer sees this request. Not allowed yet: "
                        + ", ".join(g for g in need if g not in held) + "."}

    def _tool_show_in_workbench(self: Any, ost: Any, grants: dict[str, Any],
                                args: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        given = [k for k in ("address", "stage", "run_id") if args.get(k)]
        if len(given) != 1:
            raise self._refusal(400, "invalid_view", "Name one address, stage or run.")
        shown = {k: args[k] for k in ("address", "stage", "run_id", "quantity", "step")
                 if args.get(k) is not None}
        if given == ["address"]:
            with ost.lock:
                model = self._which(ost, "draft")[0]
            try:
                nview.find(model, args["address"])
            except ThermalFEAError as exc:
                raise self._refusal(404, "unknown_object", str(exc) if grants.get(
                    "model") else "The draft has no such object.") from exc
        if given == ["stage"] and args["stage"] not in STAGES:
            raise self._refusal(400, "invalid_view", "Stages are " + ", ".join(STAGES) + ".")
        if given == ["run_id"]:
            self._read({**body, "run_id": args["run_id"]}, lambda o, r: {})
        return {"outcome": "shown", **shown,
                "note": "The page follows this unless the engineer has moved on."}

    def _tool_prepare_export(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                             body: dict[str, Any]) -> dict[str, Any]:
        kind, options = args["kind"], args.get("options") or {}
        if kind not in EXPORTS:
            raise self._refusal(400, "invalid_export", "Kinds are " + ", ".join(EXPORTS) + ".")
        needs_run = kind not in ("model", "model_schema1", "portable")
        if needs_run and not args.get("run_id"):
            raise self._refusal(400, "run_required", f"{kind} needs a permitted run.")
        if not isinstance(options, dict) or set(options) & {
                "study_handle", "lease", "run_id", "draft_seq", "asset"}:
            raise self._refusal(400, "invalid_export", "options holds the export settings only.")
        request = {**options, **({"run_id": args["run_id"]} if needs_run else {})}
        if kind in ("chart_image", "chart_csv"):
            if "series" in options or options.get("reading") not in (
                    "path", "history") or not isinstance(options.get("spec"), dict):
                raise self._refusal(400, "invalid_export", "A chart takes reading (path or "
                                    "history) and spec; its numbers are read from the run.")
            if args["run_id"] in [r["run_id"] for r in grants.get("results") or []]:
                _s, out = self.result_route(options["reading"])({**body, **request})
                self._usable(out)
        return {"outcome": "prepared", "kind": kind, "body": request,
                "summary": f"{kind.replace('_', ' ')}" + (
                    f" of {args['run_id']}" if needs_run else " of this study"),
                "note": "The engineer downloads it with one button. Nothing was written."}

    # ---------------------------------------------------------------- proposals
    def _tool_propose_changes(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                              body: dict[str, Any]) -> dict[str, Any]:
        """Check the whole batch on a scratch copy and record it; the draft is not touched."""
        purpose, assumptions = args["purpose"], args.get("assumptions") or []
        if not isinstance(purpose, str) or not purpose.strip() or not isinstance(
                assumptions, list):
            raise self._refusal(400, "invalid_proposal", "purpose is one sentence of text.")
        with ost.lock:
            if ost.recovery is not None:
                raise self._refusal(409, "recovery_pending", "The engineer must first decide "
                                    "about unsaved work of an earlier session.")
            before = copy.deepcopy(ost.native.model_json)
            open_before, key = ost.native.unresolved, ost.native.current
            find, rev = self._asset(ost), ost.study.session.revision()
            groups = self._load_groups(ost)
            units = self._units(ost, ost.native.model())
        blank = not before.get("geometry") and not before.get("materials")
        readable = blank or bool(grants.get("model"))
        scratch = NativeDraft(before, rev, open_before)
        try:
            with self._build_lock, self._gmsh():
                out = scratch.apply(args["operations"], label=purpose, actor="assistant",
                                    build=self._build, asset=find, strict=True,
                                    load_groups=groups)
        except native_ops.OperationError as exc:
            text = str(exc)
            if not readable and exc.code != "unknown_operation":
                text = ("This operation does not fit the current draft. Request access to the "
                        "model to read its objects.")
            fields = {f"{k}_fields": v for k, v in (("unknown", exc.unknown),
                                                    ("missing", exc.missing)) if v}
            return {"outcome": "needs_correction", "operation_index": exc.index, "op": exc.op,
                    **fields, "error": text,
                    "next": "Correct this operation, or ask the engineer for a missing value. "
                            "Nothing was recorded."}
        payload = self.model_payload(scratch.model(), scratch.unresolved)
        changes = model_changes(before, scratch.model_json, units)
        if any(c.endswith("members changed") for c in changes):
            # the draft may not hold the members of its rules yet: find them before saying so
            base = from_json(copy.deepcopy(before))
            try:
                with self._build_lock, self._gmsh():
                    self._build(base)
                changes = model_changes(to_json(base), scratch.model_json, units)
            except ThermalFEAError:
                log.debug("the draft before the proposal does not build")
        issues = [{k: i.get(k) for k in ("severity", "code", "message", "address")}
                  for i in payload["issues"]]
        proposal = {
            "tool": "propose_changes", "tool_version": "propose_changes/1",
            "purpose": purpose.strip()[:400], "operations": copy.deepcopy(args["operations"]),
            "results": out["results"], "notes": [n["text"] for n in out["notes"]],
            "changes": changes, "issues": issues, "checked": True,
            "assumptions": [str(a)[:300] for a in assumptions][:20],
            "geometry_ok": payload["build"]["ok"],
            "base": {"revision": rev, "draft_key": key}, "study_key": ost.study_id,
            "study_revision": rev, "scope_id": ost.assistant_scope["scope_id"], "decisions": []}
        reply = {"outcome": "proposed_for_review", "operations": len(out["results"]),
                 "results": [{"op": r["op"], "address": r.get("address"),
                              "label": r.get("label")} for r in out["results"]],
                 "conversions_and_defaults": proposal["notes"],
                 "note": "Recorded for the engineer, who can correct, use or decline it. Nothing "
                         "was applied, saved or solved.", "_proposal": proposal}
        if readable:
            reply["issues"] = issues[:MAX_LIST]
        else:
            reply["issues_withheld"] = "You have no permission to read this model."
        return reply

    def adopt_changes(self: Any, ost: Any, rec: dict[str, Any], *, auto: bool,
                      on_newer: bool) -> tuple[int, dict[str, Any]]:
        """One undoable draft step from a recorded proposal, then its review. Lock held."""
        if rec["base"]["draft_key"] != ost.native.current and not on_newer:
            raise self._refusal(
                409, "draft_changed", "The draft changed after this proposal was made. Use the "
                "proposal on top of your newer draft, or keep the draft as it is.")
        source = {"proposal_id": rec["proposal_id"], "conversation_id": ost.assistant[
            "conversation_id"], "request_id": ost.assistant["request_id"],
            "adoption": ost.assistant["adoption"], "assumptions": rec["assumptions"]}
        self.edit_draft(ost, rec["operations"], label=rec["purpose"], actor="assistant",
                        strict=True, source=source)
        self._changed(ost, "an assistant proposal was added to the draft")
        return self.review_draft(ost, built_by="application" if auto else "owner")

    # ------------------------------------------------------------- model reading
    def _tool_read_model(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                         body: dict[str, Any]) -> dict[str, Any]:
        with ost.lock:
            p = self._payload(ost, "draft")
            saved = to_json(ost.study.session.snapshot()[0])
            now_json = copy.deepcopy(ost.native.model_json)
        rows = _flat(p["tree"]["groups"], args.get("group"))
        out = {"saved_revision": p["revision"], "draft_differs": p["dirty"],
               "changes_since_saved": model_changes(saved, now_json, ntools_units(p))[:MAX_ROWS]
               if p["dirty"] else [],
               "analysis": p["analysis"], "display_units": p["units"], "objects": rows[:MAX_ROWS],
               "issues": p["issues"][:MAX_LIST],
               "open_entries": [{k: u[k] for k in ("address", "field", "label", "message")}
                                for u in p["unresolved"]],
               "geometry": p["build"], "load_groups": p["load_groups"],
               "mesh_rules": [{k: r[k] for k in ("address", "label", "text", "status", "reason")}
                              for r in (p["mesh_plan"] or {}).get("rules", [])]}
        files = nf.asset_names(ost.path / "assets")
        out["uploaded_files"] = [{"asset": k, "name": v} for k, v in files.items()][:MAX_LIST]
        if len(rows) > MAX_ROWS:
            out["objects_shown"] = f"{MAX_ROWS} of {len(rows)}; name a group to read the rest"
        return out

    def _tool_read_object(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                          body: dict[str, Any]) -> dict[str, Any]:
        _s, out = self.model_object({**body, "address": args["address"], "which": "draft"})
        return compact_reading(out)

    def _tool_inspect_topology(self: Any, ost: Any, grants: dict[str, Any],
                               args: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        dim, where = args["dim"], args.get("target")
        if dim not in (0, 1, 2) or isinstance(dim, bool):
            raise self._refusal(400, "invalid_dimension", "dim is 0, 1 or 2.")
        with ost.lock:
            model = ost.native.model()
        with self._build_lock, self._gmsh():
            ctx = native_ops.OpContext(model, self._build, strict=True)
            built = ctx.geometry()
            tags = sorted(built.entities(dim))
            facts_model = ost.native.model()
            if where is not None:
                name = native_ops.target(ctx, where, (dim,), "target")
                from .native_mesh import _tags

                built = ctx.geometry()
                tags = sorted(_tags(model, built, name, (dim,)))
            rows = [nview.entity_facts(facts_model, built, dim, t) for t in tags[:MAX_LIST]]
        keep = ("tag", "center_m", "bbox_m", "length_m", "area_m2", "exterior",
                "adjacent_surfaces", "parts", "selections", "loads")
        out = {"dim": dim, "matches": len(tags),
               "entities": [{k: r[k] for k in keep if r.get(k) not in (None, [])} for r in rows]}
        if len(tags) > MAX_LIST:
            out["entities_shown"] = f"{MAX_LIST} of {len(tags)}; restrict them with target"
        return out

    # ----------------------------------------------------------- result reading
    def _tool_read_results(self: Any, ost: Any, grants: dict[str, Any], args: dict[str, Any],
                           body: dict[str, Any]) -> dict[str, Any]:
        options, reading = args.get("options") or {}, args["reading"]
        if reading not in READINGS or not isinstance(options, dict) or set(options) & {
                "study_handle", "lease", "run_id", "asset", "run_ids"}:
            raise self._refusal(400, "invalid_reading", "Readings are " + ", ".join(READINGS)
                                + ", with their own options.")
        _s, out = self.result_route(reading)(
            {**options, **body, "run_id": args["run_id"], "step": args.get("step")})
        self._usable(out)
        return {"reading": reading, "result": compact_reading(out["result"]),
                "source": out["source"],
                **(self._limits_for(ost, grants, args["run_id"], args.get("step"))
                   if reading == "part_temperatures" else {})}

    def _limits_for(self: Any, ost: Any, grants: dict[str, Any], run_id: str,
                    step: Any = None) -> dict[str, Any]:
        """The native verdict of a permitted run; the limits belong to the plan's permission."""
        if not grants.get("plan"):
            return {"limits": "The study plan is not shared, so no limit is given here."}
        if step not in (None, -1, 0):
            return {"limits": "Limits are checked at the final step."}
        verdict = self.run_verdict(ost, run_id)
        return {"limits": verdict or "The engineer has set no limit."}

    def _tool_compare_results(self: Any, ost: Any, grants: dict[str, Any],
                              args: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        ids = [r["run_id"] for r in grants["results"]]
        if [r.get("role") for r in grants["results"]] != ["baseline", "comparison"]:
            raise self._refusal(403, "not_authorized", "Comparing needs two permitted runs.")
        loads = args.get("loads")
        if loads is None:  # every load either run has; one that is missing says so
            loads = []
            for rid in ids:
                _s, flows = self.result_route("heat_flows")({**body, "run_id": rid})
                self._usable(flows)
                loads += [f["name"] for f in flows["result"]["flows"] if f["name"] not in loads]
        _s, out = self.result_route("compare")(
            {**body, **{k: args[k] for k in ("quantity", "probes") if k in args},
             "loads": loads, "run_ids": ids})
        self._usable(out)
        if [out["baseline"]["run_id"], out["comparison"]["run_id"]] != ids:
            raise self._refusal(409, "comparison_order", "The comparison did not follow the "
                                "order the owner allowed; no value was returned.")
        for load in out["result"]["loads"]:  # the place once, and both only when they differ
            a, b = load.pop("baseline_target"), load.pop("comparison_target")
            load["place"] = _place(b or a)
            if load.get("reason") and a and b:
                load["baseline_place"] = _place(a)
        return {**{k: compact_reading(out[k])
                   for k in ("result", "input_differences", "baseline", "comparison")},
                **({"limits": {side: self._limits_for(ost, grants, rid)["limits"]
                               for side, rid in zip(("baseline", "comparison"), ids, strict=True)}}
                   if grants.get("plan") else {})}

    def _usable(self: Any, out: dict[str, Any]) -> None:
        if not out["eligible"]:
            raise self._refusal(409, "run_not_usable", "The stored results failed verification: "
                                + "; ".join(out["reasons"]) + ". No value was returned.")

    @staticmethod
    def _refusal(status: int, code: str, text: str) -> Exception:
        from .workbench_study import StudyRouteError

        return StudyRouteError(status, code, text)


def ntools_units(payload: dict[str, Any]) -> Any:
    """Display units of a model payload as native settings."""
    from ..core.units import UnitSettings

    return UnitSettings(**payload["units"])


def mesh_summary(current: dict[str, Any]) -> dict[str, Any]:
    """The inspection mesh for the assistant: plate summary when it is a plate, else general."""
    summary = current["summary"]
    if "boundaries" in summary and "triangles" in summary:
        try:
            return {**workbench_mesh.compact(summary), "general": compact_mesh(
                current["general"])}
        except KeyError:
            pass
    return compact_mesh(current["general"])
