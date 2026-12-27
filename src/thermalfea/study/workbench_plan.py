"""The study plan and the assistant log of an open study (3F).

:class:`StudyPlan` extends the study service. It owns the two private files beside the study
manifest, ``plan.json`` (:mod:`~thermalfea.study.investigation`) and ``assistant-log.jsonl``
(:mod:`~thermalfea.study.assistant_log`), and answers one question for the assistant: which
part of the plan may be sent now. That answer rests on the capabilities in force at the moment
of sending. The plan itself never carries a permission from one revision to the next.

``ost.plan`` is replaced, never changed in place, so a request can read it without the study
lock (the live controller holds its own lock there and must not wait for a study).
"""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..core.errors import ThermalFEAError
from ..model.compare import model_changes
from ..model.model import Model
from ..model.serialize import from_json
from . import assistant_log, run_identity
from . import decision_history as dh
from . import design_cases as dc
from . import investigation as inv
from . import native_view as nview
from .comparison import RULES, heat_reading, heat_rows
from .record import StudyRecord
from .revision_label import rev_name
from .workbench_cases import CASE_ACTIONS, DesignCases
from .workbench_trace import redact_text

if TYPE_CHECKING:
    from .workbench_study import OpenStudy

log = logging.getLogger(__name__)

#: plan entries the assistant may suggest; the decision criterion is the engineer's own
SUGGESTED = tuple(k for k in inv.FIELDS if k != "criterion")


def _members(model: Model, where: str) -> dict[str, str]:
    """What the build really selected, read from the model and not from the request."""
    kind, _, name = where.partition(":")
    sel = model.selections.get(name) if kind == "selection" else None
    if sel is None:
        return {}
    n, word = len(sel.tags), ("point", "boundary", "surface")[sel.dim]
    many = {"boundary": "boundaries"}.get(word, word + "s")
    return {"found": f"{n} {word if n == 1 else many}"}


def _rules_changed(before: Model, after: Model) -> list[dict[str, str]]:
    """Mesh rules of ``after`` that are new or differ, under the addresses of the Explorer."""
    def rows(model: Model) -> dict[str, tuple[str, Any]]:
        ms = model.mesh_settings
        out = {f"meshrule:{t}:{n}": (n, v) for t in (
            "part_sizes", "curve_sizes", "point_sizes", "curve_divisions")
            for n, v in getattr(ms, t).items()}
        out |= {f"meshrule:structured:{n}": (n, True) for n in ms.structured_surfaces}
        return out | {f"meshrule:refinement:{i}": (r.selection, repr(r))
                      for i, r in enumerate(ms.refinements)}

    old = rows(before)
    return [{"address": a, "label": row[0]} for a, row in rows(after).items() if old.get(a) != row]


class StudyPlan(DesignCases):
    """Mixin for :class:`thermalfea.study.workbench_study.WritableStudyService`."""

    # ------------------------------------------------------------------ the private log
    def _log(self, ost: OpenStudy, kind: str, **facts: Any) -> None:
        if ost.log is not None:
            ost.log.append({"kind": kind, "study_revision": ost.study.session.revision(), **facts})

    def assistant_record(self, study_key: str, entry: dict[str, Any]) -> bool:
        """Add an entry of the live controller to the log of an open study.

        ``False`` when the study is closed: another process may own it then, so the entry stays
        only in the conversation. Takes no study lock.
        """
        with self._lock:
            ost = next((o for o in self._open.values() if o.study_id == study_key), None)
            if ost is None or ost.log is None:
                return False
            scope = ost.assistant_scope
            if (entry.get("kind") == "request" and (entry.get("plan") or {}).get("text")
                    and scope is not None and (scope.get("grants") or {}).get("once")):
                scope.setdefault("once_question", entry["question_id"])  # the plan is sent now
            return ost.log.append(entry)

    # ------------------------------------------------------------------ reading the plan
    def _load_plan(self, ost: OpenStudy) -> None:
        ost.plan, ost.plan_problem = inv.load(ost.path)
        ost.plan_notes = {}

    def _changes_since(self: Any, ost: OpenStudy, revision: int) -> list[str]:
        """What the saved model changed after ``revision`` (cached; revisions never change)."""
        rev = ost.study.session.revision()
        if revision >= rev:
            return []
        if revision == 0:
            return [f"{rev_name(rev)} was saved after this"]
        units = self._units(ost, Model())
        key = (revision, rev, repr(units))
        hit = ost.plan_cache.get(key)
        if hit is None:
            rec = ost.study.record
            entry = run_identity.baseline_revisions(rec.data).get(revision) or {}
            try:
                # a rule that finds other members follows from a change that is listed itself
                hit = [c for c in model_changes(
                    rec.get_model(entry["model_hash"]),
                    rec.get_model(rec.data["baseline"]["model_hash"]), units)
                    if not c.endswith(": rule unchanged, members changed")]
            except (ThermalFEAError, OSError, KeyError, ValueError):
                hit = ["the earlier model could not be read"]
            ost.plan_cache[key] = hit
        return hit

    def _evidence(self, ost: OpenStudy, run_ids: Any) -> dict[str, str | None] | None:
        """Identity of the verified results of each run now, or ``None`` for a run without any.

        A fresh reading of the study's own record and files, with the shared evidence rule, so a
        file that changed after the last look counts. Takes no study lock and writes nothing.
        ``None`` for all when the record cannot be read at this moment.
        """
        wanted = list(dict.fromkeys(run_ids))
        if not wanted:
            return {}
        try:
            record = StudyRecord.open(ost.path)
            runs = record.data.get("runs") or {}
            return {rid: runs[rid].get("results_run_id") if rid in runs and (
                run_identity.classify_run(record.data, runs[rid], record=record)[
                    "solution_available"]) else None for rid in wanted}
        except (ThermalFEAError, OSError, KeyError, ValueError, TypeError) as exc:
            log.warning("the stored results could not be checked (%s)", type(exc).__name__)
            return None

    def _plan_evidence(self, ost: OpenStudy, plan: dict[str, Any]
                       ) -> dict[str, str | None] | None:
        """:meth:`_evidence` of every run that an entry of the plan rests on."""
        return self._evidence(ost, [
            *(r["run_id"] for o in plan["observations"] for r in o["runs"]),
            *(c["run_id"] for c in dc.cases_of(plan)),
            *(r["run_id"] for f in plan["fields"].values()
              for r in inv.basis_runs(f.get("basis")))])

    def _plan_notes(self, ost: OpenStudy, plan: dict[str, Any],
                    evidence: dict[str, str | None] | None
                    ) -> tuple[dict[str, str], dict[str, list[str]]]:
        """``(notes, causes)`` of entries that should be checked again. Study lock held.

        The notes are for the engineer. The causes (``model``, ``objective``, ``evidence``,
        ``rules``) are what the program decides with, so no decision reads a sentence.
        """
        notes, causes, fields = {}, {}, plan["fields"]
        goal = max((fields[k]["time"] for k in ("question", "quantity") if k in fields),
                   default=0.0)
        for key, f in fields.items():
            why, found = [], []
            if key in inv.AGING:
                if changes := self._changes_since(ost, f["revision"]):
                    more = f" and {len(changes) - 3} more" if len(changes) > 3 else ""
                    why.append("the model changed: " + "; ".join(changes[:3]) + more)
                    found.append("model")
                if goal > f["time"]:
                    why.append("the question or quantity was changed later")
                    found.append("objective")
            if inv.lost_runs(inv.basis_runs(f.get("basis")), evidence):
                why.append("stored results that it may repeat are no longer the verified ones")
                found.append("evidence")
            if why:
                notes[key] = f"Written at {rev_name(f['revision'])}. Check it again: " \
                             + ", and ".join(why) + "."
                causes[key] = found
        rev = ost.study.session.revision()
        for o in plan["observations"]:
            newest = max(r["revision"] for r in o["runs"])
            if lost := inv.lost_runs(o["runs"], evidence):
                notes[o["id"]] = ("The stored results of " + " and ".join(
                    rev_name(r["revision"]) for r in lost) + " no longer pass verification. Do "
                    "not rely on this reading.")
                causes[o["id"]] = ["evidence"]
            elif inv.unchecked(o):
                notes[o["id"]] = ("This comparison was made under earlier rules. Until it is "
                                  "checked, it gives no change and is not sent. To check it, "
                                  "choose Open in Evaluate and keep the load again under Compare."
                                  )
                causes[o["id"]] = ["rules"]
            elif self._changes_since(ost, newest):
                notes[o["id"]] = (f"A reading of {rev_name(newest)}. The current model is "
                                  f"{rev_name(rev)}, which differs from it.")
                causes[o["id"]] = ["model"]
        return notes, causes

    def plan_view(self, ost: OpenStudy, plan: dict[str, Any] | None = None) -> dict[str, Any]:
        """The plan for the page, with its recheck notes. Study lock held.

        With ``plan`` it shows a changed plan before that is stored.
        """
        plan = ost.plan if plan is None else plan
        notes, causes = self._plan_notes(ost, plan, self._plan_evidence(ost, plan))
        if plan is ost.plan:
            ost.plan_notes = causes
        fields = [{"key": k, "label": label, "note": notes.get(k), **{
            n: copy.deepcopy(plan["fields"][k].get(n)) for n in (
                "text", "by", "revision", "time", "source", "edited_from")}}
            for k, label in inv.FIELDS.items() if k in plan["fields"]]
        s = plan["suggestion"]
        return {
            "fields": fields, "labels": inv.FIELDS, "problem": ost.plan_problem,
            "empty": not (fields or plan["observations"] or dc.limits_of(plan)["items"]
                          or dc.cases_of(plan)),
            "suggestion": s and {**{k: copy.deepcopy(s[k]) for k in (
                "suggestion_id", "fields", "keep", "revision", "time", "source")},
                "late": s["revision"] != ost.study.session.revision()},
            "limits": copy.deepcopy(dc.limits_of(plan)),
            "limit_texts": [dc.limit_text(i) for i in dc.limits_of(plan)["items"]],
            "cases": copy.deepcopy(dc.cases_of(plan)),
            "observations": [{"id": o["id"], "text": inv.observation_text(o),
                              "runs": copy.deepcopy(o["runs"]), "load": o["load"]["name"],
                              "place": copy.deepcopy(o.get("target")),
                              "time": o["time"], "note": notes.get(o["id"])}
                             for o in plan["observations"]],
            "changes": len(plan["history"])}

    # ------------------------------------------------------------------ changing the plan
    def plan_change(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The engineer edits the plan: no revision, approval, job or stale result follows."""
        with self._held(body) as ost:
            rev, act = ost.study.session.revision(), body.get("action")
            if ost.plan_problem:
                raise self._refusal(409, "plan_unreadable", ost.plan_problem)
            plan = copy.deepcopy(ost.plan)
            try:
                if act == "set":
                    inv.set_fields(plan, body.get("fields"), rev)
                elif act == "confirm":
                    inv.confirm(plan, body.get("field"), rev)
                elif act == "use":
                    used = inv.use(plan, body.get("suggestion_id"), body.get("fields"), rev)
                    for name in (used.get("keep") or {}).get("loads") or []:
                        inv.keep_observation(plan, self._observation(
                            ost, used["keep"]["runs"], name), rev)
                elif act == "dismiss":
                    inv.dismiss(plan, body.get("suggestion_id"), rev)
                elif act == "keep":
                    inv.keep_observation(plan, self._observation(
                        ost, body.get("run_ids"), body.get("load"), body.get("pair")), rev)
                elif act == "remove":
                    inv.remove_observation(plan, body.get("observation_id"), rev)
                elif act in CASE_ACTIONS:
                    self.case_change(ost, plan, body, rev)
                else:
                    raise inv.PlanError("Unknown plan action.")
            except inv.PlanError as exc:
                raise self._refusal(422, "invalid_plan", f"{exc} Nothing was changed.") from exc
            # an entry that cannot be shown must not be stored: it would block the whole study
            self.plan_view(ost, plan)
            self._store_plan(ost, plan)
            return 200, {"plan": self.plan_view(ost)}

    def _store_plan(self, ost: OpenStudy, plan: dict[str, Any]) -> None:
        try:
            inv.store(ost.path, plan)
        except OSError as exc:
            raise self._refusal(500, "plan_not_saved", "The plan could not be written to disk. "
                                "Nothing was changed.") from exc
        ost.plan = plan

    def _observation(self, ost: OpenStudy, run_ids: Any, load: Any, pair: Any = None
                     ) -> dict[str, Any]:
        """Read one heat rate, or its change between two runs, from the stored results.

        ``pair`` holds the names of the load in the baseline and in the comparison (``None``
        where it is absent), as Evaluate shows them. A name alone can mean two loads: it may
        have passed from one to another between the revisions. Then no reading is taken.
        """
        from .workbench_results import RunUnusable

        ids = run_ids if isinstance(run_ids, list) else []
        if not 1 <= len(ids) <= 2 or len(set(map(str, ids))) != len(ids):
            raise inv.PlanError("Choose one run, or a baseline and a comparison.")
        reads, runs = [], []
        for rid in ids:
            try:
                res = self._open_run(ost, rid)
            except RunUnusable as exc:
                raise inv.PlanError(f"The run has no verified results: {'; '.join(exc.reasons)}."
                                    ) from exc
            reads.append(heat_reading(res))
            runs.append({"run_id": rid, "revision": self.result_source(ost, rid)["revision"],
                         "results_run_id": res.run_id})
        rows = heat_rows(reads[0], reads[-1], [str(load)])
        if len(ids) == 2 and isinstance(pair, list) and len(pair) == 2:
            rows = [r for r in rows if [r["baseline_name"], r["comparison_name"]] == pair]
        if len(rows) > 1:
            meant = "; ".join(f"{r['baseline_name'] or 'none'} → {r['comparison_name'] or 'none'}"
                              for r in rows)
            raise inv.PlanError(f"{str(load)!r} names different loads in the two runs: {meant}. "
                                "Keep the row that you mean from Compare in Evaluate, or use the "
                                "other name of the load.")
        row = rows[0] if rows else None
        if row is None or (row["baseline"] is None and row["comparison"] is None):
            raise inv.PlanError(f"These runs have no heat rate at {load!r}.")
        place = row["comparison_target"] or row["baseline_target"] or {}
        two = len(ids) == 2
        return {"runs": runs, **({"rules": RULES} if two else {}),
                "read_by": "ThermalFEA", "quantity": "heat rate into the solid [W]",
                "load": {"name": row["name"], "uid": place.get("uid") or None,
                         **({"baseline_name": row["baseline_name"]} if two and row[
                             "baseline_name"] not in (None, row["name"]) else {})},
                "time_s": reads[-1]["basis"]["time_s"],
                "target": {k: place.get(k) for k in ("owner_names", "extent_m", "area_m2")},
                "values": {"baseline": row["baseline"] if two else None,
                           "comparison": row["comparison"],
                           "difference": row["difference"] if two else None,
                           "percent": row["percent"] if two else None,
                           "reason": row["reason"] if two else None,
                           "reason_code": row["reason_code"] if two else None}}

    # ------------------------------------------------------------------ what may be sent
    def shared_plan(self, scope_id: str, question_id: str) -> dict[str, Any] | None:
        """The plan text for one question under the scope that is in force now.

        Called by the live controller when it admits a question, after it checked the scope.
        The stored results are checked at this moment, not when the page last looked.
        """
        with self._lock:
            ost = next((o for o in self._open.values() if o.assistant_scope is not None
                        and o.assistant_scope["scope_id"] == scope_id), None)
            scope = ost.assistant_scope if ost is not None else None
            if ost is None or scope is None:
                return None
            grants = scope.get("grants") or {}
            if grants.get("once") and scope.get("once_question", question_id) != question_id:
                grants = {}  # allowed for one earlier question only
            plan, causes = ost.plan, ost.plan_notes
        return inv.shared_context(plan, grants, causes, self._plan_evidence(ost, plan))

    def plan_context(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Preview: exactly what the next request would carry with the chosen capabilities.

        Uses the same builders as a real request. Grants nothing and records nothing.
        """
        from .workbench_engineering import make_engineering_source, scoped_disclosure

        with self._held(body) as ost:
            grants = self.scope_grants(ost, body)
            rev = ost.study.session.revision()
            evidence = self._plan_evidence(ost, ost.plan)
            _notes, ost.plan_notes = self._plan_notes(ost, ost.plan, evidence)
            shared = inv.shared_context(ost.plan, grants, ost.plan_notes, evidence)
            source = make_engineering_source(
                {"study_key": ost.study_id, "saved_revision": rev,
                 **({"grants": grants} if grants else {})})
            more = scoped_disclosure({"grants": grants}, sorted(source.catalog.names)) if (
                grants) else {}
            return 200, {
                "revision": rev, "header": source.header(), "plan": shared, "grants": grants,
                "runs": copy.deepcopy((grants or {}).get("results") or []),
                "tools": sorted(source.catalog.names), "powers": more.get("powers") or [],
                "not_sent": more.get("not_sent") or [
                    "the saved model or geometry", "results", "the study plan", "file paths"],
                "note": "The assistant also gets your question, and earlier questions and replies "
                        "of the same conversation. A saved revision starts a new conversation."}

    # ------------------------------------------------------------------ the assistant's part
    def _tool_suggest_plan(self: Any, ost: OpenStudy, grants: dict[str, Any],
                           args: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        """Put suggested plan entries beside the plan; the engineer uses or dismisses them."""
        loads = args.get("keep_loads") or []
        fields = {k: v for k, v in args.items() if k != "keep_loads"}
        runs = [r["run_id"] for r in grants.get("results") or []]
        if loads and not runs:
            raise self._refusal(403, "not_authorized", "keep_loads needs access to results.")
        if not isinstance(loads, list) or len(loads) > 6 or not all(
                isinstance(x, str) for x in loads):
            raise self._refusal(400, "invalid_plan", "keep_loads is a list of load names.")
        with ost.lock:
            scope = ost.assistant_scope
            if scope is None or scope["scope_id"] != body["_scope_id"] or (
                    self.scope_problem({"scope_id": scope["scope_id"]}) is not None):
                raise self._refusal(409, "engineering_scope_expired", "The assistant's permission "
                                    "for this study has expired. Nothing was recorded.")
            if ost.plan_problem:
                raise self._refusal(409, "plan_unreadable", "The study's plan cannot be changed "
                                    "now.")
            plan = copy.deepcopy(ost.plan)
            try:
                for name in loads:
                    self._observation(ost, runs, name)
                s = inv.suggest(plan, fields, revision=ost.study.session.revision(),
                                grants=grants, evidence=self._evidence(ost, runs),
                                keep={"runs": runs, "loads": loads} if loads else None,
                                source={k: body["_initiator"].get(k) for k in (
                                    "conversation_id", "question_id", "call_id")})
            except inv.PlanError as exc:
                raise self._refusal(400, "invalid_plan", str(exc)) from exc
            self.plan_view(ost, plan)
            self._store_plan(ost, plan)
        return {"outcome": "suggested", "entries": sorted(s["fields"]), "keep_loads": loads,
                "note": "The engineer sees these entries and can use, edit or dismiss them. The "
                        "plan gives no permission and starts nothing."}

    # ------------------------------------------------------------------ decision history
    def _touched(self, ost: OpenStudy, review: dict[str, Any]) -> list[dict[str, str]]:
        """The objects a review changes, with their names (cached; a review never changes)."""
        hit = ost.touched_cache.get(review["id"])
        if hit is None:
            rec = ost.study.record
            base = run_identity.baseline_revisions(rec.data).get(review.get("base_revision")) or {}
            try:
                after = from_json(rec.get_model(review["after_hash"]))
                before = from_json(rec.get_model(base["model_hash"])) if base else Model()
                hit = [{"address": a, "label": nview.object_label(after, a), **_members(after, a)}
                       for a in nview.touched(before, after)] + _rules_changed(before, after)
            except (ThermalFEAError, OSError, KeyError, ValueError, TypeError):
                hit = []
            ost.touched_cache[review["id"]] = hit
        return hit

    def _history(self, ost: OpenStudy, body: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        """The filtered chronology and the number of unreadable log lines. Study lock held."""
        entries, bad = assistant_log.read(ost.path)
        verdicts = {r["run_id"]: r for r in self._runs(ost)}
        events = dh.build(ost.study.record.data, entries, ost.plan, verdicts,
                          lambda p: self._touched(ost, p))
        want = {k: body[k] for k in ("revision", "run_id", "address", "label", "proposal_id")
                if body.get(k) not in (None, "")}
        if want:
            hits = {e["id"] for e in events if dh.matches(e, **want)}
            if body.get("sources") is True:
                hits = dh.trace(events, hits)
            events = [e for e in events if e["id"] in hits]
        return events, bad

    def history(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The decision history: entries without details, or one entry with them."""
        with self._held(body, lease=False) as ost:
            one = body.get("event_id")
            events, bad = self._history(ost, {} if one else body)
            if one is not None:
                hit = next((e for e in events if e["id"] == one), None)
                if hit is None:
                    raise self._refusal(404, "unknown_entry", "The history has no such entry.")
                return 200, {"event": hit}
            return 200, {
                "events": [{k: v for k, v in e.items() if k != "details"} for e in events],
                "revision": ost.study.session.revision(), "unreadable_lines": bad,
                "labels": dh.LABELS, "has_log": ost.log is not None and ost.log.path.is_file()}

    def history_export(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The same chronology as a file, without paths, credentials or editing handles."""
        from .native_files import _scrub

        kind = body.get("format")
        if kind not in ("json", "markdown"):
            raise self._refusal(400, "invalid_format", "Choose json or markdown.")
        with self._held(body, lease=False) as ost:
            events, bad = self._history(ost, body)
            doc = _scrub({
                "schema": dh.SCHEMA, "study_key": ost.study_id,
                "title": ost.study.record.data.get("title"),
                "revision": ost.study.session.revision(),
                "filter": {k: body[k] for k in ("revision", "run_id", "address", "proposal_id",
                                                "sources") if body.get(k) not in (None, "")},
                "filter_text": str(body.get("filter_text") or "")[:200],
                "unreadable_lines": bad, "labels": dh.LABELS,
                "note": "This file contains the engineer's questions and the assistant's original "
                        "replies and arguments. Paths and credentials are removed. The study's "
                        "own records stay the authority.", "events": events})
        text = (json.dumps(doc, ensure_ascii=False, indent=1) if kind == "json"
                else dh.render_markdown(doc))
        return 200, {"format": kind, "text": redact_text(text), "entries": len(events),
                     "filename": f"decision-history-{ost.study_id}."
                                 + ("json" if kind == "json" else "md")}

    def plan_routes(self) -> dict[str, Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]]:
        return {"plan": self.plan_change, "plan/context": self.plan_context,
                "cases": self.cases, "cases/export": self.cases_export,
                "history": self.history, "history/export": self.history_export}
