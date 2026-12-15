"""Inspect saved results and replay a study deterministically (A34, §5.2, E22, E23).

Two distinct actions:

* :func:`inspect_saved` reads the existing evidence with **zero solves** and reports any gap
  (a missing results file, a method that changed since).
* :func:`plan` + :func:`replay` re-execute the committed operations of a study in an *isolated
  new study* without any reasoning provider. Each operation is re-run through the same typed
  tool, its resulting physical model is compared with the recorded one, and recorded runs are
  solved again when the replayed model reaches the state they were solved from.

Policy: the analyst authorizes the replay plan once (bound to its digest, with an expiry);
no prior approval or spending authority is transferred; present limits, checks and budgets
apply; prior human decisions are applied as recorded context and listed. Replay stops before
the affected action on an unknown operation, a changed template or method, a manual step whose
starting state differs, an exhausted budget, an expired authorization or a failed expectation,
and records the exact checkpoint. New runs carry new ids and the original study is unchanged.
"""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any

from ..core.errors import ModelError
from . import authority
from .authority import AuthorityError
from .record import StudyRecord, digest, new_id, now, physical_digest
from .tools import REGISTRY

#: Comparison tolerances (E02 for slab references, E05 for the cooler).
TOLERANCES = {
    "heat_flow_W": ("rel", 1e-6), "jump_K": ("abs", 1e-6),
    "T_hot_out_K": ("abs", 0.01), "T_cold_out_K": ("abs", 0.01),
    "duty_hot_W": ("rel", 5e-4), "duty_cold_W": ("rel", 5e-4),
    "observed": ("rel", 1e-6),
}


def inspect_saved(record: StudyRecord) -> dict[str, Any]:
    """What the saved study supports, read without solving."""
    from .methods import catalog

    data = record.data
    runs = []
    for run in data["runs"].values():
        res = record.run_dir(run["run_id"]) / (run.get("results") or "case.tfea.h5")
        runs.append({"run_id": run["run_id"], "label": run.get("label"),
                     "state": run.get("state"), "variant": run.get("variant"),
                     "results_available": res.is_file(),
                     "gap": None if res.is_file() or run.get("state") != "complete" else
                     "the results file is missing; this evidence cannot be inspected"})
    methods = []
    for m in data["methods_used"]:
        if m.get("kind") == "method":
            try:
                methods.append(catalog.check_compatible(f"{m['id']}@{m['version']}", m["sha"]))
            except ModelError as exc:
                methods.append({"method": m["id"], "compatible": False, "message": str(exc)})
    return {"solves": 0, "runs": runs, "verdicts": data["verdicts"],
            "references": {k: v.get("references") for k, v in data["evidence"].items()
                           if isinstance(v, dict) and v.get("references")},
            "decisions": [{k: d.get(k) for k in ("id", "question", "answer")}
                          for d in data["decisions"].values() if d["status"] == "answered"],
            "dispositions": data["dispositions"], "methods": methods,
            "gaps": [r["gap"] for r in runs if r["gap"]]}


def _template_sha(name: str) -> str | None:
    from .templates import path

    try:
        return hashlib.sha256(path(name).read_bytes()).hexdigest()[:16]
    except ModelError:
        return None


def plan(source: StudyRecord) -> dict[str, Any]:
    """The ordered replay sequence with its checks, missing inputs and estimated work."""
    steps: list[dict[str, Any]] = []
    blockers: list[str] = []
    used_templates = {m["name"]: m["sha"] for m in source.data["methods_used"]
                      if m.get("kind") == "template"}
    for entry in source.data["journal"]:
        step = {"seq": entry["seq"], "kind": entry["kind"]}
        if entry["kind"] == "operation":
            step.update(tool=entry["tool"], variant=entry.get("variant"),
                        expect=entry["after_physical"], actor=entry.get("actor"))
            if entry["tool"] not in REGISTRY:
                step["blocked"] = f"unknown operation {entry['tool']!r} in this version"
            if entry["tool"] == "instantiate_template":
                name = entry["args"]["template"]
                current = _template_sha(name)
                if current is None or (used_templates.get(name)
                                       and used_templates[name] != current):
                    step["blocked"] = (f"template {name} changed or is missing (recorded sha "
                                       f"{used_templates.get(name)}, installed {current})")
        elif entry["kind"] in ("manual", "undo"):
            step.update(expect=entry["after_physical"], start=entry["before_physical"],
                        description=entry.get("description"),
                        snapshot_available=source.has_model(entry["model_hash"]))
            if not step["snapshot_available"]:
                step["blocked"] = "the manual edit's resulting model snapshot is missing"
        elif entry["kind"] == "variant":
            step.update(name=entry["name"], source=entry.get("source"))
        if step.get("blocked"):
            blockers.append(f"step {entry['seq']}: {step['blocked']}")
        steps.append(step)
    runs = [{"run_id": r["run_id"], "label": r.get("label"), "variant": r.get("variant"),
             "basis": r.get("basis_physical"), "elapsed_s": r.get("elapsed_s")}
            for r in source.data["runs"].values()
            if r.get("state") == "complete" and not r.get("sample")]
    searches = len(source.data["evidence"].get("searches", []) or [])
    decisions = [{"id": d["id"], "question": d["question"], "answer": d.get("answer")}
                 for d in source.data["decisions"].values() if d["status"] == "answered"]
    body = {"source": source.data["study_id"], "steps": steps, "runs": runs}
    est = [r["elapsed_s"] for r in runs if r.get("elapsed_s")]
    return {**body, "digest": digest(body), "blockers": blockers,
            "prior_decisions": decisions,
            "estimate": {"solves": len(runs), "wall_time_s": sum(est) if est else None},
            "note": "prior approvals and spending authority are not transferred",
            "not_replayed": ([f"{searches} threshold search(es): re-run them under present "
                              "authority with threshold_search"] if searches else [])}


def authorize(target: StudyRecord, plan_: dict[str, Any], *, channel: str,
              expires_s: float = 3600.0) -> dict[str, Any]:
    """Analyst authorization of exactly this replay plan in the target study."""
    if channel not in authority.ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "only the analyst authorizes a replay")
    grant = {"id": new_id("replay-auth"), "digest": plan_["digest"], "channel": channel,
             "time": now(), "expires": now() + expires_s}
    with target.update() as data:
        data["replay"]["authorization"] = grant
        data["history"].append({"time": now(), "kind": "replay_authorized", **grant})
    return grant


def _compare(name: str, new: float, old: float) -> dict[str, Any]:
    mode, tol = TOLERANCES.get(name, ("rel", 1e-6))
    diff = new - old
    ok = abs(diff) <= (tol * max(abs(old), 1e-300) if mode == "rel" else tol)
    return {"quantity": name, "original": old, "replayed": new, "difference": diff,
            "tolerance": f"{mode} {tol:g}", "within": ok}


def replay(source_root: str | Path, target: Any, plan_: dict[str, Any]) -> dict[str, Any]:
    """Re-execute ``plan_`` from the source study into the opened ``target`` Study."""
    from . import tools

    source = StudyRecord.open(source_root)
    rec = target.record
    grant = rec.data["replay"].get("authorization")
    out: dict[str, Any] = {"status": "running", "steps": [], "runs": [], "deviations": [],
                           "checkpoint": None}

    def stop(code: str, message: str, seq: Any) -> dict[str, Any]:
        out.update(status="stopped", checkpoint={"seq": seq, "code": code, "message": message})
        with rec.update() as data:
            data["replay"]["deviations"].append(out["checkpoint"])
        return out

    if grant is None or grant["digest"] != plan_["digest"]:
        return stop("replay_not_authorized", "the analyst has not authorized this replay plan",
                    None)
    if grant["expires"] < now():
        return stop("authorization_expired", "the replay authorization expired; authorize "
                    "the plan again", None)
    if plan_["digest"] != plan(source)["digest"]:
        return stop("plan_changed", "the source study changed since the plan was made", None)
    with rec.update() as data:
        data["replay"]["source_study"] = str(Path(source_root))
        data["replay"]["source_id"] = source.data["study_id"]
    done = {e.get("replay_of") for e in rec.data["journal"]}
    session = target.session
    session.actor = "replay"
    pending_runs = list(plan_["runs"])
    decided = {d["id"]: d["answer"] for d in plan_["prior_decisions"]}
    source_journal = {e["seq"]: e for e in source.data["journal"]}
    for step in plan_["steps"]:
        seq = step["seq"]
        if seq in done:
            continue
        if step.get("blocked"):
            return stop("blocked", step["blocked"], seq)
        if authority.budget_state(rec)["stopped"]:
            return stop("stopped", "replay was stopped by the analyst", seq)
        entry = source_journal[seq]
        if step["kind"] == "variant":
            if step["name"] not in rec.data["variants"]:
                session.create_variant(step["name"], source=step["source"])
        elif step["kind"] == "operation":
            args = copy.deepcopy(entry["args"])
            args.pop("envelope_values", None)
            args["operation_id"] = f"replay-{seq}-{args.get('operation_id', '')}"
            args["apply"] = False
            if "decision_id" in args:  # apply the recorded human decision as context
                answer = decided.get(args.pop("decision_id")) or {}
                if not answer.get("candidate"):
                    return stop("missing_dependency", "a recorded decision has no answer", seq)
                args["contact"] = answer["candidate"]
            res = tools.call(target.context, entry["tool"], args)
            prop = res.get("proposal")
            if res.get("status") not in ("proposed", "applied") or prop is None:
                return stop("operation_failed", res.get("message") or res.get("code", "?"), seq)
            with rec.update() as data:
                p = data["proposals"][prop["id"]]
                p["authority"] = {"class": "draft", "reason": f"replay authorized by "
                                  f"{grant['channel']} ({grant['id']})"}
            applied = session.apply(prop["id"])
            got = session.current_digest(step.get("variant"))
            if got != step["expect"]:
                out["deviations"].append({"seq": seq, "tool": entry["tool"],
                                          "message": "the replayed model differs from the "
                                                     "recorded one"})
                return stop("failed_expectation", "the replayed model differs from the "
                            "recorded one after this operation", seq)
            with rec.update() as data:
                data["journal"][-1]["replay_of"] = seq
            out["steps"].append({"seq": seq, "tool": entry["tool"],
                                 "revision": applied["revision"]})
        elif step["kind"] in ("manual", "undo"):
            if session.current_digest(None) != step["start"]:
                return stop("manual_step_not_replayable",
                            f"the {step['kind']} edit '{step.get('description')}' starts from a "
                            "different model here", seq)
            after = source.get_model(entry["model_hash"])
            _data, rev = session.store.read()
            session.store.commit(rev, after, f"replayed {step['kind']}: "
                                 f"{step.get('description')}")
            session.record_manual_edit(_data, after, f"replay of step {seq}", kind=step["kind"])
            with rec.update() as data:
                data["journal"][-1]["replay_of"] = seq
            out["steps"].append({"seq": seq, "kind": step["kind"]})
        # solve the recorded runs whose model state has now been reached
        for run in [r for r in pending_runs
                    if (r["variant"] is None or r["variant"] in rec.data["variants"])
                    and r["basis"] == session.current_digest(r["variant"])]:
            pending_runs.remove(run)
            res = _rerun(target, source, run)
            out["runs"].append(res)
            if res.get("status") == "stopped":
                return stop(res["code"], res["message"], seq)
    for run in pending_runs:
        out["runs"].append({"original": run["run_id"], "status": "not_reached",
                            "message": "the replay never reached this run's model state"})
    out["status"] = "complete" if all(r.get("status") == "reproduced" for r in out["runs"]) \
        else "complete_with_differences"
    with rec.update() as data:
        data["replay"]["result"] = {k: out[k] for k in ("status", "runs", "deviations")}
    return out


def _rerun(target: Any, source: StudyRecord, run: dict[str, Any]) -> dict[str, Any]:
    from . import tools

    args = {"operation_id": f"replay-run-{run['run_id']}", "label": f"replay of {run['label']}",
            "purpose": f"replay of {run['run_id']}", "wait_s": 120}
    if run["variant"] is not None:
        args["variant"] = run["variant"]
    res = tools.call(target.context, "run_case", args)
    if res.get("status") != "ok":
        return {"original": run["run_id"], "status": "stopped",
                "code": res.get("code", "run_failed"), "message": res.get("message", "")}
    new_id_ = res["run"]["run_id"]
    if res["run"]["state"] != "complete":
        return {"original": run["run_id"], "new": new_id_, "status": "failed",
                "message": res["run"].get("error") or res["run"]["state"]}
    comparisons = []
    old_ev = source.data["evidence"].get(run["run_id"], {})
    for ref in old_ev.get("references", []) or []:
        new_ref = tools.call(target.context, "check_reference",
                             {"run_id": new_id_, "method": ref["method"]})
        for key, old in ref["solved"].items():
            if isinstance(old, (int, float)):
                comparisons.append(_compare(key, float(new_ref["solved"][key]), float(old)))
    for verdict in [v for v in source.data["verdicts"] if v["run_id"] == run["run_id"]][-1:]:
        new_v = tools.call(target.context, "evaluate_requirements",
                           {"run_ids": [new_id_], "requirements": verdict["requirements"]})
        for old_row, new_row in zip(verdict["rows"], new_v["tables"][0]["rows"], strict=False):
            if old_row.get("observed") is not None and new_row.get("observed") is not None:
                c = _compare("observed", float(new_row["observed"]), float(old_row["observed"]))
                c["requirement"] = old_row["requirement"]
                c["status_original"], c["status_replayed"] = old_row["status"], new_row["status"]
                c["within"] = c["within"] and old_row["status"] == new_row["status"]
                comparisons.append(c)
    return {"original": run["run_id"], "new": new_id_, "label": run["label"],
            "status": "reproduced" if all(c["within"] for c in comparisons) else "different",
            "comparisons": comparisons,
            "note": "new run ids are expected; differences are reported even when both pass"}


__all__ = ["authorize", "inspect_saved", "plan", "replay", "physical_digest"]
