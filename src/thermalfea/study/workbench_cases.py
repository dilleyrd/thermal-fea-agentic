"""Limits and design cases of an open study: the service side of 3G.

:class:`DesignCases` is part of :class:`~thermalfea.study.workbench_plan.StudyPlan`. It reads
the runs of the named cases with the same checked reading as every other result, gives the page
one table, and writes the summary and the case file. The verdicts are the native ones
(:mod:`thermalfea.study.design_cases`).

The table is for the engineer's page. The assistant has no tool for it: it reads the runs it was
given, one or two at a time, and gets a verdict only while the plan is shared as well.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..model.model import Model
from . import design_cases as dc
from . import investigation as inv
from . import native_results as nres
from .comparison import basis, basis_reason
from .record import now
from .workbench_compare import input_changes
from .workbench_trace import redact_text

if TYPE_CHECKING:
    from .workbench_study import OpenStudy

#: actions of ``POST /api/study/plan`` that this module answers
CASE_ACTIONS = ("limits", "case", "case_remove", "cases_import")


class DesignCases:
    """Mixin; the plan and the lock are those of the study service."""

    # ------------------------------------------------------------------ changing them
    def _case_run(self: Any, ost: OpenStudy, run_id: Any) -> tuple[dict[str, Any], Any]:
        """``(identity, results)`` of a run whose stored results pass verification now."""
        from .workbench_results import RunUnusable

        try:
            res = self._open_run(ost, run_id)
        except RunUnusable as exc:
            raise inv.PlanError(f"The run has no verified results: {'; '.join(exc.reasons)}."
                                ) from exc
        return {"run_id": run_id, "results_run_id": res.run_id,
                "revision": self.result_source(ost, run_id)["revision"]}, res

    def _assess(self: Any, ost: OpenStudy, plan: dict[str, Any], cases: list[dict[str, Any]],
                revision: int) -> None:
        """Write the native verdict of each usable case to the history of the plan."""
        limits = dc.limits_of(plan)
        for case in cases if limits["items"] else ():
            try:
                run, res = self._case_run(ost, case["run_id"])
            except inv.PlanError:
                continue  # the table says why; an unusable run gets no verdict
            if run["results_run_id"] == case["results_run_id"]:
                dc.record(plan, case, dc.judge(res, limits), revision)

    def case_change(self: Any, ost: OpenStudy, plan: dict[str, Any], body: dict[str, Any],
                    revision: int) -> None:
        """One change by the engineer. It saves no revision and gives no permission."""
        act = body["action"]
        if act == "case_remove":
            return dc.remove_case(plan, body.get("case_id"), revision)
        if act == "cases_import":
            return self._import_cases(ost, plan, body.get("document"), revision)
        if act == "limits":
            changed = dc.set_limits(plan, body.get("limits"), ost.study.session.snapshot()[0],
                                    revision)
            return self._assess(ost, plan, dc.cases_of(plan) if changed else [], revision)
        run, _res = self._case_run(ost, body.get("run_id"))
        case = dc.set_case(plan, run, name=body.get("name"), reference=body.get("reference"),
                           case_id=body.get("case_id"), revision=revision)
        return self._assess(ost, plan, [case], revision)

    def _import_cases(self: Any, ost: OpenStudy, plan: dict[str, Any], doc: Any, revision: int
                      ) -> None:
        """Take limits and case names from a case file. Its numbers are never used.

        Only the links are read. A run must be in this study with the same results, and every
        value and verdict is taken again from those results.
        """
        if not isinstance(doc, dict) or doc.get("schema") != dc.SCHEMA:
            raise inv.PlanError("This is not a case file of ThermalFEA.")
        if dc.cases_of(plan) or dc.limits_of(plan)["items"]:
            raise inv.PlanError("This study already has limits or design cases. A case file is "
                                "only for a copy without them.")
        rows, items = doc.get("cases"), (doc.get("limits") or {}).get("items")
        if not isinstance(rows, list) or not isinstance(items, list) or not all(
                isinstance(r, dict) for r in rows):
            raise inv.PlanError("The case file is incomplete.")
        if items:
            dc.set_limits(plan, items, ost.study.session.snapshot()[0], revision,
                          source="case file")
        new: dict[str, str] = {}
        waiting = list(rows)
        while waiting:
            ready = [r for r in waiting if not (r.get("reference") or {}).get("id")
                     or r["reference"]["id"] in new]
            if not ready:
                raise inv.PlanError("The case file names a reference that it does not hold.")
            for r in ready:
                run, _res = self._case_run(ost, r.get("run_id"))
                if run["results_run_id"] != r.get("results_run_id"):
                    raise inv.PlanError(f"{r.get('name')}: the stored results of this study are "
                                        "not those of the case file.")
                case = dc.set_case(plan, run, name=r.get("name"), revision=revision,
                                   reference=new.get((r.get("reference") or {}).get("id")))
                new[str(r.get("id"))] = case["id"]
            waiting = [r for r in waiting if r not in ready]
        self._assess(ost, plan, dc.cases_of(plan), revision)

    # ------------------------------------------------------------------ reading them
    def case_table(self: Any, ost: OpenStudy) -> dict[str, Any]:
        """Every named case read now, under the limits in force. Study lock held."""
        plan, record = ost.plan, ost.study.record
        limits, saved = dc.limits_of(plan), ost.study.session.snapshot()[0]
        units = self._units(ost, saved)
        rows: dict[str, dict[str, Any]] = {}
        opened: dict[str, Any] = {}
        for case in dc.cases_of(plan):
            row = rows[case["id"]] = {**copy.deepcopy(case), "reference": case["reference"],
                                      "mesh_check": False, "input_differences": [],
                                      "changes": []}
            try:
                run, res = self._case_run(ost, case["run_id"])
                source = self.result_source(ost, case["run_id"])
                row.update(current=source["current"], case_hash=source["case_hash"])
                if run["results_run_id"] != case["results_run_id"]:
                    raise inv.PlanError("The run now has other stored results than the ones "
                                        "that were named.")
                # the run was verified again just now; the same file gives the same reading
                file = Path(res.path).stat()
                key = (run["results_run_id"], file.st_mtime_ns, file.st_size, limits["version"],
                       repr(units))
                if key not in ost.case_cache:
                    ost.case_cache = dict([*ost.case_cache.items()][-2 * dc.MAX_CASES:])
                    ost.case_cache[key] = dc.read_run(res, limits, units)
                reading = copy.deepcopy(ost.case_cache[key])
                opened[case["id"]] = (basis(res), {"parts": reading["peaks"]})
                row.update(reading)
            except inv.PlanError as exc:
                row["reason"] = str(exc)
        for row in rows.values():
            ref = rows.get(row["reference"] or "")
            row["reference"] = ref and {k: ref.get(k) for k in (
                "id", "name", "run_id", "revision", "verdict")}
            if ref is None or row["id"] not in opened or ref["id"] not in opened:
                continue
            a, b = opened[ref["id"]], opened[row["id"]]
            why = basis_reason(a[0], b[0])
            row["changes"] = nres.part_changes(a[1], b[1], why[1] if why else None, units)
            row["input_differences"] = input_changes(record, ref["run_id"], row["run_id"], units)
            models = [record.get_model(record.data["runs"][r]["case_hash"])
                      for r in (ref["run_id"], row["run_id"])]
            row["mesh_check"] = dc.mesh_only(*models)
            if row["mesh_check"]:
                row["refinement"] = dc.refinement_words(row)
        good = [r for r in rows.values() if not r.get("reason")]
        texts: dict[str, set[str]] = {}
        for r in good:
            for i in r["inputs"]:
                texts.setdefault(i["name"], set()).add(i["text"])
        everywhere = {n for n in texts if all(any(i["name"] == n for i in r["inputs"])
                                              for r in good)}
        varying = [n for n in texts if len(texts[n]) > 1 or n not in everywhere]
        spans = [r["range"] for r in good if None not in r["range"]]
        return {
            "limits": copy.deepcopy(limits), "cases": list(rows.values()), "varying": varying,
            "same": [i for i in (good[0]["inputs"] if good else []) if i["name"] not in varying],
            "parts": self._limit_parts(saved),
            "range": {"min": min(s[0] for s in spans), "max": max(s[1] for s in spans),
                      "unit": good[0]["unit"], "cases": len(spans)} if spans else None,
            "earlier_verdicts": [
                {"time": h["time"], **copy.deepcopy(h["assessment"])} for h in plan["history"]
                if h.get("action") == "assessed"
                and h["assessment"]["limits_version"] != limits["version"]]}

    @staticmethod
    def _limit_parts(model: Model) -> list[dict[str, Any]]:
        """The parts of the saved model that a limit can name."""
        found: dict[str, dict[str, Any]] = {}
        names = {p.uid: p.name for p in model.parts}
        for r in model.regions:
            if r.part_id in names:
                found.setdefault(r.part_id, {"part_id": r.part_id, "name": names[r.part_id],
                                             "address": f"part:{r.uid}"})
        return list(found.values())

    def cases(self: Any, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """``POST /api/study/cases``: the table for the page. Reads only."""
        with self._held(body, lease=False) as ost:
            if ost.plan_problem:
                raise self._refusal(409, "plan_unreadable", ost.plan_problem)
            return 200, self.case_table(ost)

    def run_verdict(self: Any, ost: OpenStudy, run_id: str) -> dict[str, Any] | None:
        """The verdict of one run under the limits in force, for a caller that may have both."""
        with ost.lock:
            limits = copy.deepcopy(dc.limits_of(ost.plan))
            if not limits["items"]:
                return None
            try:
                _run, res = self._case_run(ost, run_id)
            except inv.PlanError as exc:
                raise self._refusal(409, "run_not_usable", f"{exc} No value was returned."
                                    ) from exc
        verdict = dc.judge(res, limits)
        return {**verdict, "limiting": dc.limiting(verdict),
                "note": "margin_K is the limit minus the peak. ThermalFEA compared the numbers; "
                        "it does not confirm the design."}

    # ------------------------------------------------------------------ files
    def cases_export(self: Any, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The engineering summary (markdown), or the case file for a copy of the study (json).

        A portable study leaves the plan here. These files are the separate, explicit export of
        the limits, the cases and what was measured; they hold no conversation and no path.
        """
        from .native_files import _scrub

        kind = body.get("format")
        if kind not in ("json", "markdown"):
            raise self._refusal(400, "invalid_format", "Choose json or markdown.")
        with self._held(body, lease=False) as ost:
            table = self.case_table(ost)
            if not table["cases"]:
                raise self._refusal(409, "no_cases", "Name at least one design case first.")
            view = self.plan_view(ost)
            doc = _scrub({
                "schema": dc.SCHEMA, "created": now(), "study_key": ost.study_id,
                "title": ost.study.record.data.get("title"),
                "revision": ost.study.session.revision(),
                "note": "Limits, design cases and measured values of one study. The portable "
                        "study does not contain them. Load this file in a copy of the study to "
                        "name the cases there; the values are then read again from its results.",
                # the page shows these entries to the engineer; assistant text keeps its mark
                "plan": [{k: f[k] for k in ("key", "label", "text", "by", "revision")}
                         for f in view["fields"]], **table})
        text = (dc.render_summary(doc) if kind == "markdown"
                else json.dumps(doc, ensure_ascii=False, indent=1))
        return 200, {"format": kind, "text": redact_text(text), "cases": len(doc["cases"]),
                     "filename": f"design-cases-{ost.study_id}."
                                 + ("json" if kind == "json" else "md")}


__all__ = ["CASE_ACTIONS", "DesignCases"]
