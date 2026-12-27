"""The engineering decision history: one readable chronology of a study (3F).

:func:`build` joins records that already exist and copies none of them into a new store:

* the study manifest: reviews, approvals, saved revisions, run authorizations and jobs;
* the private assistant log: requests, original replies and arguments, checks, decisions;
* the study plan's own list of changes.

An entry names its records by their identifiers and says which entry it came from. A record
that an older study never kept is reported as unavailable. It is never rebuilt from what came
later. Roles are what the record says: the engineer, the assistant (a model), ThermalFEA
(checks and conversions) or the solver. ``operator`` replaces "Engineer" when the server was
started for a test, so a test action is never shown as the engineer's own.
"""

from __future__ import annotations

import bisect
import json
import math
import re
from collections.abc import Callable
from typing import Any

from .revision_label import rev_name
from .workbench_solve import AUTHORIZATION_EVENTS

SCHEMA = "thermalfea-decision-history/1"
ROLES = {"engineer": "Engineer", "assistant": "Assistant", "application": "ThermalFEA",
         "solver": "Solver"}
LABELS = {
    "engineer_supplied": "engineer supplied", "engineer_changed": "engineer changed",
    "assistant_proposed": "assistant proposed", "assistant_derived": "assistant derived",
    "converted": "application converted", "verified": "verified from run", "unknown": "unknown"}
NOT_KEPT = ("Not available. This study has no record of the original message: it was made before "
            "the assistant log existed, or this is a copy without the private log.")
_REVIEWS = ("workbench_plate_definition", "workbench_model")
_DECISIONS = {
    "auto_previewed": "Showed the assistant's proposal for review",
    "adopted_for_review": "Took the assistant's proposal into the draft",
    "previewed": "Built the review of the proposal", "applied": "Saved the reviewed proposal",
    "discarded": "Discarded the proposal", "kept_owner_draft": "Kept the own draft",
    "refused": "Refused to load the proposal", "refused_stale": "Refused an outdated proposal",
    "auto_preview_refused": "Did not show the proposal by itself"}
#: decisions that the study's own review and save entries already tell
_REPEATS = ("previewed", "applied")
_PLAN = {"set": "Wrote", "cleared": "Cleared", "used": "Used the suggested",
         "confirmed": "Checked again", "kept": "Kept a reading",
         "rechecked": "Checked a kept reading again", "removed": "Removed a reading",
         "dismissed": "Dismissed a suggestion", "suggested": "Suggested plan entries",
         "limits_set": "Set the limits", "case_set": "Named a design case",
         "case_removed": "Removed a design case", "assessed": "Checked a case against the limits"}


# ------------------------------------------------------------------------------ values
def _flat(value: Any, path: str = "") -> list[tuple[str, Any, str | None]]:
    """``(path, value, unit)`` of every entered value inside one operation."""
    if isinstance(value, dict):
        if set(value) <= {"value", "unit"} and "value" in value:
            return [(path, value["value"], value.get("unit"))]
        unit = value.get("unit") if isinstance(value.get("unit"), str) else None
        out = []
        for k, v in value.items():
            if k in ("op", "unit"):
                continue
            here = f"{path} {k}".strip()
            if unit and isinstance(v, list) and all(isinstance(x, (int, float)) for x in v):
                out.append((here, v, unit))
            else:
                out += _flat(v, here)
        return out
    if isinstance(value, list) and any(isinstance(x, (dict, list)) for x in value):
        return [r for i, x in enumerate(value) for r in _flat(x, f"{path} {i + 1}")]
    return [] if value is None else [(path, value, None)]


def _number(value: Any) -> str:
    return f"{value:.10g}" if isinstance(value, float) else str(value)


def _show(value: Any, unit: str | None) -> str:
    text = " to ".join(map(_number, value)) if isinstance(value, list) and len(value) == 2 else (
        ", ".join(map(_number, value)) if isinstance(value, list) else _number(value))
    return f"{text} {unit}" if unit else text


def _stated(value: Any, unit: str | None, text: str) -> bool:
    """Whether the same number (with its unit, if it has one) stands in ``text``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    after = r"\s*" + re.escape(unit) if unit else r"(?![\w.])"
    return any(math.isclose(float(m[1].replace(",", "")), value, rel_tol=1e-12, abs_tol=1e-15)
               for m in re.finditer(r"(?<![\w.])([-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?)" + after,
                                    text.replace("−", "-")) if m[1].strip(","))


def _numbers(value: Any) -> list[Any]:
    rows = value if isinstance(value, list) else [value]
    good = all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in rows)
    return rows if good else []


def _target(op: dict[str, Any]) -> tuple[str, str]:
    """The kind of operation target and its name, to tell whether two steps meet."""
    for key in ("name", "id", "load", "part", "contact", "material", "address", "selection"):
        if isinstance(op.get(key), str):
            return key, op[key]
    where = op.get("target")
    if isinstance(where, dict) and isinstance(where.get("name"), str):
        return "name", where["name"]
    return "op", str(op.get("op"))


def value_rows(operations: Any, *, actor: str, request: str | None = None,
               assumptions: Any = (), earlier: Any = ()) -> list[dict[str, Any]]:
    """Every entered value of some operations, with who put it there.

    An equal number elsewhere proves nothing about who chose it. A value that also stands in the
    engineer's request keeps the label "assistant proposed"; ``note`` tells the reader what was
    found. ``earlier`` are the assistant's operations of the same review.
    """
    met = {_target(o) for o in earlier if isinstance(o, dict)}
    said = " ".join(str(a) for a in assumptions or ())
    out = []
    for i, op in enumerate(operations if isinstance(operations, list) else []):
        if not isinstance(op, dict):
            continue
        for path, value, unit in _flat(op):
            note = None
            if actor == "assistant":
                label = "assistant_proposed"
                if _stated(value, unit, said):
                    label, note = "assistant_derived", "The assistant names it in its assumptions."
                elif request is None:
                    note = "The request is not available."
                elif (seen := _numbers(value)):
                    note = ("The same value stands in the request." if all(
                        _stated(x, unit, request) for x in seen) else
                        "The request does not state this value.")
            elif actor == "owner":
                label = "engineer_changed" if _target(op) in met else "engineer_supplied"
            else:
                label = "unknown"
            out.append({"operation": i + 1, "op": op.get("op"), "object": _target(op)[1],
                        "field": path, "value": _show(value, unit), "label": label,
                        "note": note})
    return out


# ------------------------------------------------------------------------------ building
class _Builder:
    def __init__(self, data: dict[str, Any], entries: list[dict[str, Any]],
                 plan: dict[str, Any], runs: dict[str, dict[str, Any]],
                 touched: Callable[[dict[str, Any]], list[dict[str, str]]]) -> None:
        self.data, self.entries, self.plan, self.runs = data, entries, plan, runs
        self.touched = touched
        self.events: list[dict[str, Any]] = []
        self.by_id: dict[str, dict[str, Any]] = {}
        opened = sorted(((h["time"], h.get("operator")) for h in data.get("history") or []
                         if h.get("kind") in ("workbench_created", "workbench_opened")
                         and h.get("time")), key=lambda x: x[0])
        self._times, self._operators = [t for t, _o in opened], [o for _t, o in opened]

    def add(self, eid: str, when: Any, role: str, title: str, *, kind: str,
            source: str | None = None, **more: Any) -> dict[str, Any]:
        when = float(when or 0.0)
        i = bisect.bisect_right(self._times, when) - 1
        operator = self._operators[i] if role == "engineer" and i >= 0 else None
        ev = {"id": eid, "time": when, "role": role, "who": operator or ROLES[role],
              "kind": kind, "title": title, "revision": None, "runs": [], "objects": [],
              "routine": role == "application" and kind == "access",
              "refs": {}, "state": None, "from": [source] if source else [], "details": {},
              **more}
        self.events.append(ev)
        self.by_id[eid] = ev
        return ev

    # .................................................... the assistant's conversations
    def assistant(self) -> None:
        questions: dict[tuple[Any, Any], dict[str, Any]] = {}
        self.calls: dict[tuple[Any, Any, Any], tuple[str, dict[str, Any]]] = {}
        self.proposals: dict[str, str] = {}
        self.requests: dict[str, str | None] = {}
        consent: dict[Any, str] = {}
        allowed = None
        for e in self.entries:
            eid, q = f"log:{e['n']}", (e.get("conversation_id"), e.get("question_id"))
            refs = {k: e[k] for k in ("conversation_id", "question_id", "call_id",
                                      "proposal_id") if e.get(k)}
            common = {"revision": e.get("study_revision"), "refs": refs}
            kind = e["kind"]
            if kind == "permission":
                given = e.get("event") == "given"
                g = e.get("grants") or {}
                ev = self.add(eid, e["time"], "engineer" if given else "application",
                              f"Access given for {rev_name(e.get('granted_for'))}" if given else
                              f"Access ended: {e.get('reason')}", kind="access",
                              source=None if given else allowed, **common,
                              details={"access": _access(g) if given else None})
                ev["runs"] = [r["run_id"] for r in g.get("results") or []]
                allowed = eid if given else None
            elif kind == "consent":
                given = e.get("event") == "given"
                local = given and not e.get("remote")
                self.add(eid, e["time"], "application" if local else "engineer",
                         "Started an offline session; nothing leaves this computer" if local else
                         f"Sending to {e.get('destination')} allowed" if given else
                         "Ended the assistant session", kind="access",
                         source=allowed if given else consent.get(q[0]), **common, details={
                             k: e.get(k) for k in ("model", "decision", "sent", "not_sent",
                                                   "in_flight_provider_call")
                             if e.get(k) is not None})
                if given:
                    consent[q[0]] = eid
            elif kind == "request":
                text = (e.get("question") or {}).get("text")
                questions[q] = self.add(
                    eid, e["time"], "engineer", f"Asked: {_short(text)}", kind="request",
                    source=consent.get(q[0]) or allowed, **common, details={
                        "question": e.get("question"), "header": e.get("header"),
                        "access": _access(e.get("grants")), "plan": e.get("plan"),
                        "instructions": e.get("instruction"), "tools": e.get("catalog"),
                        "model": e.get("model"), "transport": e.get("transport"),
                        "earlier_questions": e.get("history_questions")})
            elif kind == "reply":
                calls = e.get("calls") or []
                text = (e.get("content") or {}).get("text")
                title = ("Called " + ", ".join(c["tool"] for c in calls)) if calls else (
                    f"Replied: {_short(text)}")
                src = questions.get(q)
                self.add(eid, e["time"], "assistant", title, kind="reply",
                         source=src and src["id"], **common,
                         state="late" if e.get("late") else None, routine=bool(calls), details={
                             "original": e.get("content"), "calls": calls,
                             "model": e.get("model"), "finish_reason": e.get("finish_reason")})
                for call in calls:
                    self.calls[(*q, call["call_id"])] = (eid, call)
            elif kind == "tool":
                self._tool(eid, e, q, questions, common)
            elif kind == "decision":
                what = str(e.get("decision"))
                owner = e.get("actor") == "owner"
                self.add(eid, e["time"], "engineer" if owner else "application",
                         _DECISIONS.get(what, what.replace("_", " ").capitalize()),
                         kind="decision", source=self.proposals.get(e.get("proposal_id")),
                         routine=what in _REPEATS,
                         **common, details={k: e.get(k) for k in (
                             "reason", "owner_corrections", "native_proposal_id", "approval_id")
                             if e.get(k)})
            elif kind == "end" and e.get("status") not in ("answer_ready",
                                                           "clarification_needed"):
                src = questions.get(q)
                self.add(eid, e["time"], "application",
                         f"The question ended without a full answer ({e.get('termination')})",
                         kind="end", source=src and src["id"], **common,
                         state=e.get("status"), details={"error": e.get("error")})

    def _tool(self, eid: str, e: dict[str, Any], q: tuple[Any, Any],
              questions: dict[tuple[Any, Any], dict[str, Any]], common: dict[str, Any]) -> None:
        reply, call = self.calls.get((*q, e.get("call_id")), (None, None))
        prop, res, ok = e.get("proposal"), e.get("result") or {}, e.get("status") == "ok"
        asked = questions.get(q)
        request = ((asked or {}).get("details", {}).get("question") or {}).get("text")
        before = self.events_of(e.get("retry_of"), q)
        if not ok:
            title = {"skipped": f"Did not run {e['tool']}: the limit of calls was reached"}.get(
                e.get("status"), f"Refused {e['tool']}: "
                f"{_short(res.get('error') or e.get('parse_error'))}")
        elif prop:
            title = f"Checked and recorded the proposal: {_short(prop.get('purpose') or 'plate')}"
        else:
            title = f"Ran {e['tool']}"
        details = {
            "original_arguments": (call or {}).get("arguments") or NOT_KEPT,
            "outcome": res, "conversions": e.get("conversions") or [],
            "returned": e.get("returned"), "tool_version": e.get("tool_version")}
        if prop:
            ops = prop.get("operations")
            details = {
                "values": value_rows(ops if ops is not None else [prop.get("definition") or {}],
                                     actor="assistant", request=request,
                                     assumptions=prop.get("assumptions")),
                "assumptions": prop.get("assumptions") or [], "changes": prop.get("changes"),
                "conversions_and_defaults": prop.get("notes") or [], **details}
            self.proposals[prop["proposal_id"]] = eid
            self.requests[prop["proposal_id"]] = request
        ev = self.add(eid, e["time"], "application", title, kind="proposal" if prop else "check",
                      source=reply, state="refused" if e.get("status") == "rejected" else
                      e.get("status"), details=details,
                      routine=ok and not prop, **common)
        if before:
            ev["from"].append(before)
        if prop:
            ev["refs"]["proposal_id"] = prop["proposal_id"]
            ev["objects"] = [{"address": r["address"], "label": r.get("label") or r["address"]}
                             for r in prop.get("results") or [] if r.get("address")]
        ev["runs"] = _runs_in(e.get("returned"), self.runs)

    def events_of(self, call_id: Any, q: tuple[Any, Any]) -> str | None:
        return next((e["id"] for e in reversed(self.events) if call_id and e["kind"] in (
            "check", "proposal") and e["refs"].get("call_id") == call_id and (
                e["refs"].get("conversation_id"), e["refs"].get("question_id")) == q), None)

    # ............................................................... the study itself
    def study(self) -> None:
        d = self.data
        saved = {r.get("proposal_id"): r for r in d.get("revisions") or []
                 if r.get("variant") is None and r.get("proposal_id")}
        approved = {h["approval"]["proposal_id"]: h["approval"] for h in d.get("history") or []
                    if h.get("kind") == "approval" and isinstance(h.get("approval"), dict)}
        approved |= {a["proposal_id"]: a for a in d.get("approvals") or []}
        for h in d.get("history") or []:
            if h.get("kind") == "workbench_created":
                self.add("study:created", h.get("time"), "engineer", "Created the study",
                         kind="study", revision=0)
        saves: dict[int, str] = {}
        for p in (d.get("proposals") or {}).values():
            if p.get("tool") not in _REVIEWS:
                continue
            args = p.get("args") or {}
            org = args.get("origin") or {}
            pid, apid = p["id"], org.get("proposal_id")
            rid, base = f"review:{pid}", p.get("base_revision")
            objects = self.touched(p)
            by_app = org.get("built_by") == "application"
            steps = [{"by": ROLES["assistant" if s.get("actor") == "assistant" else "engineer"],
                      "label": s.get("label"), "time": s.get("time")}
                     for s in args.get("steps") or []]
            self.add(rid, p.get("created"), "application" if by_app else "engineer",
                     f"Opened the review of a change based on {rev_name(base)}", kind="review",
                     source=self.proposals.get(apid), revision=base, objects=objects,
                     state=p.get("status"), refs={"review_id": pid, **(
                         {"proposal_id": apid} if apid else {})},
                     details={"changes": p.get("changes"), "steps": steps,
                              "values": self._review_values(args, apid),
                              "engineer_corrections": org.get("owner_corrections") or [],
                              "found_by_ThermalFEA": [f"{o['label']}: {o['found']}"
                                                      for o in objects if o.get("found")],
                              "issues": [i.get("message") for i in p.get("issues") or []],
                              **({"original_message": NOT_KEPT}
                                 if apid and apid not in self.proposals else {})})
            if pid in saved:
                r, a = saved[pid], approved.get(pid) or {}
                n = int(r["revision"])
                saves[n] = f"save:{n}"
                self.add(saves[n], r.get("time"), "engineer",
                         f"Approved the review and saved {rev_name(n)}", kind="save", source=rid,
                         revision=n, objects=objects, refs={
                             "review_id": pid, **({"approval_id": a["id"]} if a.get("id") else {})},
                         details={"model_hash": r.get("model_hash"),
                                  "approval": a.get("id") or "Not available in this copy.",
                                  "changes": p.get("changes")})
        allowed: dict[Any, str] = {}
        for i, h in enumerate(d.get("history") or []):
            if h.get("kind") in AUTHORIZATION_EVENTS:
                eid = f"authorized:{h.get('operation_id')}"
                allowed[h.get("operation_id")] = eid
                n, by = h.get("revision"), h.get("prepared_by") or {}
                self.add(eid, h.get("time"), "engineer", f"Authorized the run of {rev_name(n)}",
                         kind="run", source=saves.get(n), revision=n,
                         refs={"plan_id": h.get("plan_id"), "operation_id": h.get("operation_id")},
                         details={"prepared_by": ROLES["assistant" if by.get(
                             "kind") == "assistant" else "engineer"], "channel": h.get("channel")})
                prepared = self.events_of(by.get("call_id"), (by.get("conversation_id"),
                                                              by.get("question_id")))
                if prepared:
                    self.by_id[eid]["from"].append(prepared)
            elif h.get("kind") == "workbench_apply_failed":
                self.add(f"failed:{i}", h.get("time"), "application",
                         "A save failed; nothing was committed", kind="save", state="failed",
                         source=f"review:{h.get('proposal_id')}", details={
                             "error": h.get("error_type")})
            elif h.get("kind") == "budget_limits":
                self.add(f"limits:{i}", h.get("time"), "engineer", "Changed the solve limits",
                         kind="run", details={"limits": h.get("limits"),
                                              "previous": h.get("previous")})
        for rid, r in (d.get("runs") or {}).items():
            c = self.runs.get(rid) or {}
            good = bool(c.get("solution_available"))
            state = "verified" if good else (
                "invalid" if r.get("state") == "complete" else r.get("state"))
            name = rev_name(r.get("revision"))
            self.add(f"job:{rid}", r.get("ended") or r.get("submitted"), "solver",
                     f"Solved {name}; the stored results are verified" if good else
                     f"The job of {name}: {state}", kind="run",
                     source=allowed.get(r.get("operation_id")), revision=r.get("revision"),
                     runs=[rid], state=state, refs={"run_id": rid},
                     details={"mesh": r.get("mesh"), "elapsed_s": r.get("elapsed_s"),
                              "energy_balance_W": r.get("energy_balance"),
                              "results_id": r.get("results_run_id"),
                              "problems": c.get("evidence_problems") or [],
                              "error": r.get("error"),
                              "label": LABELS["verified"] if good else LABELS["unknown"]})

    def _review_values(self, args: dict[str, Any], apid: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        proposed: list[Any] = []
        for s in args.get("steps") or []:
            who = "assistant" if s.get("actor") == "assistant" else "owner"
            src = s.get("source") or {}
            out += value_rows(s.get("operations"), actor=who, earlier=proposed,
                              request=self.requests.get(src.get("proposal_id")),
                              assumptions=src.get("assumptions"))
            if who == "assistant":
                proposed += s.get("operations") or []
        if not args.get("steps") and args.get("definition"):
            out = value_rows([args["definition"]], actor="assistant" if apid else "owner",
                             request=self.requests.get(apid))
            changed = (args.get("origin") or {}).get("owner_corrections") or []
            for row in out:
                if any(row["field"].startswith(c.replace(".", " ")) for c in changed):
                    row.update(label="engineer_changed", note=None)
        return out

    # ......................................................................... the plan
    def plan_changes(self) -> None:
        from .investigation import FIELDS, lost_runs, observation_text, unchecked

        waiting = None
        rechecked = {old: h for h in self.plan.get("history") or []
                     for old in h.get("replaces") or []}
        entries: dict[str, str] = {}  # reading -> the entry that kept it
        named: dict[str, str] = {}  # design case -> the entry that named it
        version: dict[Any, str] = {}  # version of the limits -> the entry that set it
        for i, h in enumerate(self.plan.get("history") or []):
            act, by = h.get("action"), h.get("by")
            title = _PLAN.get(act, str(act))
            if h.get("field"):
                title += f": {FIELDS.get(h['field'], h['field'])}"
            obs = h.get("observation")
            src = None
            if act == "suggested":
                s = h.get("source") or {}
                src = (self.calls.get((s.get("conversation_id"), s.get("question_id"),
                                       s.get("call_id"))) or (None,))[0]
            elif act in ("used", "dismissed"):
                src = waiting
            ev = self.add(f"plan:{i + 1}", h.get("time"),
                          by if by in ("assistant", "application") else "engineer", title,
                          kind="plan",
                          source=src, revision=h.get("revision"),
                          details={k: h[k] for k in ("text", "before", "fields", "keep")
                                   if h.get(k)})
            if act == "suggested":
                waiting = ev["id"]
            self._cases(ev, h, named, version)
            if obs:
                uid = obs["load"].get("uid")
                ev["runs"] = [r["run_id"] for r in obs["runs"]]
                entries[obs.get("id") or ""] = ev["id"]
                ev["from"] = [f"job:{r}" for r in ev["runs"]] + [
                    entries[x] for x in h.get("replaces") or [] if x in entries]
                ev["objects"] = [{"address": f"load:{uid}", "label": obs["load"]["name"]}] if (
                    uid) else []
                lost = lost_runs(obs["runs"], {
                    rid: c.get("results_run_id") if c.get("solution_available") else None
                    for rid, c in self.runs.items()})
                old = unchecked(obs)
                words, original = observation_text(obs), observation_text(obs, as_recorded=True)
                problems = []
                if old:
                    later = rechecked.get(obs.get("id"))
                    problems.append("This comparison was made under earlier rules. " + (
                        "It was checked again at " + rev_name(later["revision"]) + ". The later "
                        "entry replaces it." if later else "It was not checked since. Do not rely "
                        "on its change."))
                ev["details"] = {
                    "reading": words, "originally_recorded": original if original != words else "",
                    "recorded_values" if old else "values": obs["values"],
                    "target": obs.get("target"),
                    "label": LABELS["unknown"] if lost or old else LABELS["verified"],
                    # what was read then stays; whether it can be relied on now is said beside it
                    "problems": [*problems, *(
                        f"The stored results of {rev_name(r['revision'])} no longer pass "
                        "verification. Do not rely on this reading." for r in lost)]}


    def _cases(self, ev: dict[str, Any], h: dict[str, Any], named: dict[str, str],
               version: dict[Any, str]) -> None:
        """Limits, design cases and their verdicts, linked to the runs and parts (3G)."""
        from .design_cases import limit_text

        act = h["action"]
        if act == "limits_set":
            now_ = h["limits"]
            ev["title"] += f", version {now_['version']}"
            ev["from"] = [version[now_["version"] - 1]] if now_["version"] - 1 in version else []
            ev["objects"] = [{"address": i["address"], "label": i["part"]} for i in now_["items"]]
            ev["details"] = {"limits": [f"{limit_text(i)}. Source: {i['basis']}"
                                        for i in now_["items"]] or ["No limit"],
                             **({"taken_from": h["source"]} if h.get("source") else {})}
            version[now_["version"]] = ev["id"]
        elif act in ("case_set", "case_removed"):
            case, old = h["case"], h.get("before")
            ev["title"] += f": {case['name']} ({rev_name(case['revision'])})"
            ev["runs"] = [case["run_id"]]
            ev["from"] = [f"job:{case['run_id']}"] + [
                named[c] for c in (case["id"], case["reference"]) if c in named]
            ev["details"] = {"before": f"{old['name']} ({rev_name(old['revision'])})"} if (
                old) else {}
            if act == "case_set":
                named[case["id"]] = ev["id"]
        elif act == "assessed":
            a = h["assessment"]
            case, run = a["case"], self.runs.get(a["case"]["run_id"]) or {}
            good = run.get("solution_available") and run.get("results_run_id") == case[
                "results_run_id"]
            ev["title"] = (f"Checked {case['name']} ({rev_name(case['revision'])}) against the "
                           f"limits, version {a['limits_version']}")
            ev["runs"] = [case["run_id"]]
            ev["from"] = [f"job:{case['run_id']}"] + [
                x for x in (version.get(a["limits_version"]), named.get(case["id"])) if x]
            ev["objects"] = [{"address": p["address"], "label": p["part"]} for p in a["parts"]]
            ev["details"] = {
                "verdicts": [_verdict_text(p) for p in a["parts"]],
                "label": LABELS["verified" if good else "unknown"],
                "problems": [] if good else [
                    f"The stored results of {rev_name(case['revision'])} no longer pass "
                    "verification. Do not rely on this verdict."]}


def _verdict_text(p: dict[str, Any]) -> str:
    """One recorded verdict with its own limit, in SI and with the place of the peak."""
    limit = f"limit {p['limit']:g} {'°C' if p['unit'] == 'degC' else p['unit']}"
    if p["margin_K"] is None:
        return f"{p['part']}: {p['state']}, {limit} ({p.get('reason') or 'no value'})"
    x, y = p["location"]["coordinates_si"][:2]
    place = f"at ({x * 1000:g}, {y * 1000:g}) mm"
    if (p.get("equal_nodes") or 1) > 1:
        place += f", one of {p['equal_nodes']} equal places"
    return (f"{p['part']}: {p['state']}, peak {p['peak_K']:.6g} K {place}, {limit}, margin "
            f"{p['margin_K']:+.6g} K").replace("-", "−")


def _access(grants: dict[str, Any] | None) -> list[str]:
    from .workbench_engineering import scoped_powers

    return scoped_powers(grants) if grants else ["propose changes for your review"]


def _short(text: Any, limit: int = 110) -> str:
    line = re.sub(r"\[\[thermalfea-intent:.*?\]\]", "", str(text or "")).split()
    out = " ".join(line)
    return (out[: limit - 1].rstrip() + "…") if len(out) > limit else out or "(no text)"


def _runs_in(returned: Any, runs: dict[str, Any]) -> list[str]:
    return [r for r in runs if isinstance(returned, str) and f'"{r}"' in returned]


def build(data: dict[str, Any], entries: list[dict[str, Any]], plan: dict[str, Any],
          runs: dict[str, dict[str, Any]],
          touched: Callable[[dict[str, Any]], list[dict[str, str]]] = lambda _p: []
          ) -> list[dict[str, Any]]:
    """Every entry in time order, each with ``from`` (its sources) and ``to`` (what followed).

    ``routine`` marks steps that a reader can skip at first: a call and its successful check,
    and what another entry already tells. A refusal is never routine.

    Parameters
    ----------
    data : dict
        The study manifest.
    entries, plan : list, dict
        The assistant log and the study plan.
    runs : dict
        Verdict of every run by its identifier (``solution_available``, ``evidence_problems``).
    touched : callable
        ``review -> [{address, label}]``: the objects a review changes.
    """
    b = _Builder(data, entries, plan, runs, touched)
    b.assistant()
    b.study()
    b.plan_changes()
    rank = {"access": 0, "request": 1, "reply": 2}
    order = sorted(range(len(b.events)), key=lambda i: (
        b.events[i]["time"], rank.get(b.events[i]["kind"], 3), i))
    events = [b.events[i] for i in order]
    known = {e["id"] for e in events}
    for e in events:
        e["from"] = [x for x in dict.fromkeys(e["from"]) if x in known]
        e["to"] = []
    for e in events:
        for x in e["from"]:
            b.by_id[x]["to"].append(e["id"])
    return events


def matches(event: dict[str, Any], *, revision: Any = None, run_id: Any = None,
            address: Any = None, label: Any = None, proposal_id: Any = None) -> bool:
    """Whether an entry belongs to the chosen revision, run, object or proposal."""
    if revision is not None and event["revision"] != revision:
        return False
    if run_id is not None and run_id not in event["runs"]:
        return False
    if proposal_id is not None and proposal_id not in event["refs"].values():
        return False
    if address is not None:
        kind = str(address).partition(":")[0]
        return any(o["address"] == address or (label and o["label"] == label and o[
            "address"].partition(":")[0] == kind) for o in event["objects"])
    return True


def trace(events: list[dict[str, Any]], start: set[str]) -> set[str]:
    """``start`` and every entry it came from, back to the first request."""
    by_id, seen, todo = {e["id"]: e for e in events}, set(), list(start)
    while todo:
        x = todo.pop()
        if x not in seen:
            seen.add(x)
            todo += by_id[x]["from"]
    return seen


# ------------------------------------------------------------------------------ Markdown
def _fence(text: str) -> str:
    ticks = "`" * max(3, 1 + max((len(m) for m in re.findall(r"`+", text)), default=0))
    return f"{ticks}text\n{text}\n{ticks}"


def _inline(text: Any) -> str:
    """Record text as inert Markdown: no links, images, HTML or emphasis can form."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join(str(text).split()))


def render_markdown(doc: dict[str, Any]) -> str:
    """The same chronology as the JSON document, for reading."""
    import datetime

    out = [f"# Engineering decision history: {_inline(doc['title'])}", "",
           f"{len(doc['events'])} entries. Current revision: {rev_name(doc['revision'])}. "
           f"{_inline(doc['filter_text'])}", "", doc["note"], ""]
    numbers = {e["id"]: i for i, e in enumerate(doc["events"], 1)}
    for i, e in enumerate(doc["events"], 1):
        when = datetime.datetime.fromtimestamp(e["time"], datetime.UTC)
        head = [e["who"], rev_name(e["revision"]) if e["revision"] is not None else "",
                e["state"] or ""]
        out += [f"## {i}. {_inline(e['title'])}", "",
                f"{when:%Y-%m-%d %H:%M:%S} UTC · " + " · ".join(_inline(x) for x in head if x)]
        links = [f"{word} {', '.join(str(numbers[x]) for x in e[key] if x in numbers)}"
                 for key, word in (("from", "comes from"), ("to", "led to"))
                 if any(x in numbers for x in e[key])]
        if links:
            out.append("Entry " + "; ".join(links) + ".")
        if e["runs"]:
            out.append("Runs: " + ", ".join(map(_inline, e["runs"])))
        if e["objects"]:
            out.append("Objects: " + ", ".join(_inline(o["label"]) for o in e["objects"]))
        out.append("")
        for key, value in e["details"].items():
            if value in (None, [], {}, ""):
                continue
            name = key.replace("_", " ").capitalize()
            if key == "values" and isinstance(value, list):
                out += [f"**{name}**", "", "| Object | Field | Value | Source | Note |",
                        "| --- | --- | --- | --- | --- |"]
                out += ["| " + " | ".join(_inline(x) for x in (
                    v["object"], v["field"], v["value"], LABELS[v["label"]], v["note"] or "")
                    ) + " |" for v in value]
                out.append("")
            elif isinstance(value, str) and "\n" not in value and len(value) < 300:
                out += [f"**{name}**: {_inline(value)}", ""]
            else:
                text = value if isinstance(value, str) else json.dumps(
                    value, indent=1, ensure_ascii=False)
                out += [f"**{name}**", "", _fence(text), ""]
    return "\n".join(out).rstrip() + "\n"
