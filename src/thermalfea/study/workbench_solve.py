"""Submission of one saved revision, shared by the browser and the command line (3B).

The verification command (:mod:`thermalfea.study.workbench_verify`) and the Workbench's
**Run RevN** action start a job through the same two functions:

* :func:`recorded_outcome` answers "is there already a job or result for this revision?"
  from the shared run binding and evidence rule, so nothing is ever solved twice by accident;
* :func:`submit_saved` rechecks revision, saved model and physical basis under the held
  writer, records the analyst confirmation and the owner's authorization with its channel,
  and calls ``JobQueue.submit`` with the explicit revision, operation id and basis.

:func:`plan` describes that one job for the owner's decision and starts nothing.
:func:`job_view` reports a recorded run truthfully: a worker that finished is not "solved"
until its stored results are verified.
"""

from __future__ import annotations

import json
import math
from typing import Any

from ..core.errors import ModelError
from ..model.model import Model, part_name
from ..model.serialize import to_json
from . import analyst, authority, run_identity
from .jobs import FINAL_STATES
from .record import StudyRecord, digest, physical_digest
from .revision_label import rev_name

#: Time limit of one browser-authorized job [s]; also bounded by the study's remaining time.
RUN_WALL_TIME_S = 600.0
#: What the owner may set in the browser: (label, lowest, highest). Always finite.
OWNER_LIMITS = {"solve_attempts": ("Solve attempts", 1, 1000),
                "wall_time_s": ("Study solve time", 1.0, 30 * 86400.0),
                authority.JOB_LIMIT: ("Time per job", 1.0, 7 * 86400.0)}
CLI_EVENT, RUN_EVENT = "workbench_verify_authorized", "workbench_run_authorized"
AUTHORIZATION_EVENTS = (CLI_EVENT, RUN_EVENT)
#: Settled attempts that may be followed by a new, explicitly authorized one.
RETRYABLE = ("failed", "cancelled", "timeout", "interrupted")


def recorded_outcome(record: StudyRecord, revision: int) -> dict[str, Any] | None:
    """What the study already records for ``revision``, or ``None`` if a job may start.

    ``status`` is ``already_solved``, ``evidence_invalid`` or ``in_progress``.
    """
    data = record.data
    done = run_identity.solved_run_for(data, revision, record=record)
    if done is not None:
        return {"status": "already_solved", "run_id": done["run_id"]}
    bad = run_identity.invalid_run_for(data, revision, record=record)
    if bad is not None:
        return {"status": "evidence_invalid", "run_id": bad[0]["run_id"],
                "evidence": bad[1]["evidence"], "problems": bad[1]["evidence_problems"]}
    active = run_identity.active_run_for(data, revision)
    if active is not None:
        return {"status": "in_progress", "run_id": active["run_id"]}
    return None


def submit_saved(st: Any, *, revision: int, model_hash: str, basis: str, channel: str,
                 event: str, operation_id: str, label: str, purpose: str,
                 wall_time_s: float | None = None, restart_from: str | None = None,
                 **facts: Any) -> dict[str, Any]:
    """Authorize and start exactly one job for the saved baseline ``revision``.

    The caller holds the study's writer. ``operation_id`` identifies the owner's decision:
    repeating it records no second authorization and returns the same job. ``restart_from``
    names a stored run whose last step starts this one; its files are copied, never changed.
    """
    data = st.record.data
    prior = next((r for r in data["runs"].values()
                  if r.get("operation_id") == operation_id), None)
    if prior is not None:
        return prior
    if (st.session.revision() != revision or st.session.current_digest() != basis
            or data["baseline"].get("model_hash") != model_hash):
        raise ModelError(
            f"{rev_name(revision)} is no longer the saved baseline (now "
            f"{rev_name(st.session.revision())}); only "
            "the current revision can be solved. Nothing was run.")
    model, rev_now = st.session.snapshot()
    case = to_json(model)
    if physical_digest(case) != basis or rev_now != revision:
        raise ModelError("the saved model changed during submission; nothing was run")
    if data.get("status") == "draft":
        analyst.confirm_model(st.session, channel=channel)
    if not any(h.get("kind") == event and h.get("operation_id") == operation_id
               for h in st.record.data["history"]):
        st.record.event(event, channel=channel, revision=revision, basis_physical=basis,
                        model_hash=model_hash, operation_id=operation_id,
                        **({"continued_from": restart_from} if restart_from else {}), **facts)
    return st.jobs.submit(case, label=label, basis_physical=basis, operation_id=operation_id,
                          purpose=purpose, revision=revision, wall_time_s=wall_time_s,
                          restart_from=restart_from)


# ------------------------------------------------------------------ the browser's one decision
def allowance(record: StudyRecord, job_default_s: float = RUN_WALL_TIME_S) -> dict[str, Any]:
    """Limits, use and rest of local solving in this study, as the owner sees and sets them."""
    b = authority.budget_state(record)
    own = b[authority.JOB_LIMIT]
    return {
        **{k: {"limit": b["limits"][k], "used": b["used"].get(k, 0),
               "left": max(0, b["remaining"][k]), "default": authority.DEFAULT_BUDGET[k]}
           for k in ("solve_attempts", "wall_time_s")},
        authority.JOB_LIMIT: {"limit": job_default_s if own is None else own,
                              "default": job_default_s},
        "highest": {k: v[2] for k, v in OWNER_LIMITS.items()}, "stopped": b["stopped"]}


def checked_limits(raw: Any) -> dict[str, float]:
    """The owner's complete new limits (finite, in range), or a :class:`ModelError`."""
    if not isinstance(raw, dict) or set(raw) != set(OWNER_LIMITS):
        raise ModelError("enter solve attempts, study solve time and the time of one job")
    out: dict[str, float] = {}
    for key, (label, low, high) in OWNER_LIMITS.items():
        value = raw[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not (
                math.isfinite(value) and low <= value <= high):
            raise ModelError(f"{label}: enter a number from {low:g} to {high:,.0f}")
        if key == "solve_attempts" and value != int(value):
            raise ModelError(f"{label}: enter a whole number")
        out[key] = int(value) if key == "solve_attempts" else float(value)
    return out


def attempts(data: dict[str, Any], revision: int) -> list[dict[str, Any]]:
    """Every recorded baseline run of ``revision``, oldest first."""
    return sorted((r for r in (data.get("runs") or {}).values()
                   if r.get("variant") is None and r.get("revision") == revision),
                  key=lambda r: r.get("submitted") or 0.0)


def plate_settings(norm: dict[str, Any], edges: list[dict[str, Any]]) -> dict[str, Any]:
    """The plate rows of a plan (3B)."""
    return {
        "width_m": norm["width_m"], "height_m": norm["height_m"], "depth_m": norm["depth_m"],
        "mesh_target_m": norm["mesh_size_m"], "material": norm["material"]["name"],
        "k_W_mK": norm["material"]["k_W_mK"],
        "edges": [{"edge": e["edge"], "label": e["label"], "kind": e["kind"],
                   "temperature_K": e["temperature_K"]} for e in edges],
        "element_type": "linear triangle (T3)", "analysis": "steady planar conduction"}


def model_settings(model: Model, mesh_plan: dict[str, Any] | None) -> dict[str, Any]:
    """The saved inputs of any model, as the owner reads them before authorizing (3C)."""
    from . import native_view

    units, sol = model.display_units, model.solution
    transient = sol.kind == "transient"
    out: dict[str, Any] = {
        "analysis": f"{sol.kind} {model.analysis}",
        "parts": [{"name": part_name(r), "material": r.material, "thickness_m": r.thickness,
                   "angle_rad": r.material_angle} for r in model.regions],
        "loads": [{"name": b.name, "text": native_view._load_summary(b, units),
                   "active": b.active} for b in model.bcs],
        "contacts": [{"name": c.name, "text": native_view._load_summary(c, units)}
                     for c in model.contacts],
        "streams": [s.name for s in model.streams],
        "network": None if model.network is None else {
            "nodes": len(model.network.nodes), "branches": len(model.network.branches)},
        "solution": {k: v for k, v in sorted(vars(sol).items())
                     if isinstance(v, (int, float, str, bool)) or v is None},
        "initial": (model.initial_condition.kind if transient else None),
        "mesh": None if mesh_plan is None else {
            "settings": mesh_plan["settings"], "rules": [
                {k: r[k] for k in ("label", "kind", "text", "status", "reason")}
                for r in mesh_plan["rules"]], "estimate": mesh_plan["estimate"]["cells"]}}
    return out


def plan(record: StudyRecord, *, revision: int, settings: dict[str, Any],
         definition: dict[str, Any] | None, problems: list[dict[str, Any]],
         warnings: list[dict[str, Any]] | None = None,
         continuation: dict[str, Any] | None = None,
         wall_time_s: float = RUN_WALL_TIME_S) -> dict[str, Any]:
    """The exact job the owner may authorize (a description; nothing is started or written).

    ``problems`` are blocking preflight findings (``code``, ``message``, ``stage``) already
    known to the caller; budget problems are added here.
    """
    data = record.data
    base = data["baseline"]
    past = attempts(data, revision)
    n = len(past) + 1
    budget = authority.budget_state(record)
    problems = list(problems)
    left = budget["remaining"]
    if budget["stopped"]:
        problems.append({"code": "study_stopped", "stage": "solve",
                         "message": "New jobs are stopped for this study: "
                                    f"{budget['stopped']['reason']}."})
    elif left["solve_attempts"] < 1 or left["wall_time_s"] <= 0:
        used, most = budget["used"], budget["limits"]
        spent = [text for key, text in (
            ("solve_attempts", f"all {most['solve_attempts']:g} solve attempts"),
            ("wall_time_s", f"{used['wall_time_s']:.0f} s of {most['wall_time_s']:g} s of "
                            "solve time")) if left[key] <= 0]
        problems.append({"code": "budget_exhausted", "stage": "solve",
                         "message": f"This study has used {' and '.join(spent)}. Set a higher "
                                    "limit below to run again."})
    allowed = allowance(record, float(wall_time_s))
    limit = max(0.0, min(float(allowed[authority.JOB_LIMIT]["limit"]),
                         float(left["wall_time_s"])))
    out = {
        "study_key": data["study_id"], "title": data.get("title"), "revision": revision,
        "attempt": n, "model_hash": base["model_hash"], "basis_physical": base.get("physical"),
        "operation_id": f"wb-r{revision}-{str(base.get('physical'))[:16]}-a{n}",
        "settings": {
            **settings,
            "execution": "one local worker process on this computer",
            "meshing": "the worker builds and meshes the saved model itself; an inspection mesh "
                       "is never used"},
        "definition": definition, "wall_time_s": limit,
        "attempts_left": max(0, int(left["solve_attempts"])), "allowance": allowed,
        "previous_attempts": [{"run_id": r["run_id"], "state": r["state"]} for r in past],
        "problems": problems, "ready": not problems, "warnings": list(warnings or []),
        "continuation": continuation,
    }
    out["plan_digest"] = digest({k: out[k] for k in (
        "study_key", "revision", "attempt", "model_hash", "basis_physical", "settings",
        "wall_time_s", "continuation")})
    return out


def job_view(record: StudyRecord, jobs: Any, run: dict[str, Any]) -> dict[str, Any]:
    """One recorded run as a job: phase, native stage, measured time, reason (no percentages).

    ``phase`` is ``queued``, ``active``, ``cancelling``, ``verifying`` (the worker finished
    and its results are not verified yet), ``verified``, ``unusable`` (recorded complete, but
    the stored results failed verification) or the recorded final state.
    """
    state = run.get("state")
    cls = run_identity.classify_run(record.data, run, record=record)
    if state == "running":
        phase = ("verifying" if run.get("stage") == "done" else
                 "cancelling" if run.get("cancel_requested") is not None else "active")
    elif state == "complete":
        phase = "verified" if cls["evidence"] == run_identity.VERIFIED else "unusable"
    else:
        phase = {"queued": "queued"}.get(str(state), str(state))
    final = state in FINAL_STATES
    elapsed = run.get("elapsed_s") if final else jobs.elapsed_s(run)
    if elapsed is None and run.get("started") and run.get("ended"):
        elapsed = float(run["ended"]) - float(run["started"])
    auth = next((h for h in record.data["history"] if h.get("kind") in AUTHORIZATION_EVENTS
                 and h.get("operation_id") == run.get("operation_id")), {})
    return {
        "run_id": run["run_id"], "revision": run.get("revision"), "phase": phase, "final": final,
        "state": state, "stage": run.get("stage"), "elapsed_s": elapsed,
        "wall_time_s": run.get("wall_time_s"), "submitted": run.get("submitted"),
        "ended": run.get("ended"), "operation_id": run.get("operation_id"),
        "channel": auth.get("channel"), "cancel_requested": run.get("cancel_requested"),
        "reason": run.get("reason") or run.get("error")
        or ("; ".join(cls["evidence_problems"]) or None),
        "mesh": run.get("mesh"), "results_run_id": run.get("results_run_id"),
        "current": cls["current"], "evidence": cls["evidence"],
        "continued_from": run.get("continued_from"), "progress": run.get("progress"),
        "time_s": run.get("time"), "steps": run.get("n_steps"),
        "solver": solver_progress(record, run["run_id"]),
    }


def solver_progress(record: StudyRecord, run_id: str) -> dict[str, Any] | None:
    """What the worker last reported: step, time [s], dt [s], iterations, residual [W].

    ``trace`` holds ``[step, time, dt, iterations, residual]`` rows of the whole run (thinned
    for a long one). ``None`` before the first step, or while the file is being replaced.
    """
    try:
        st = json.loads((record.run_dir(run_id) / "status.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if "dt" not in st:
        return None
    return {"step": st.get("step"), "time_s": st.get("time"), "dt_s": st["dt"],
            "iterations": st.get("iterations"), "residual_W": st.get("residual"),
            "converged": st.get("converged"), "trace": st.get("trace") or []}
