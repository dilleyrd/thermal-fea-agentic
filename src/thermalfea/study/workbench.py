"""Read-only Workbench snapshot exporter and localhost viewer server (Increment 1.1).

Exports a versioned JSON snapshot (``workbench-snapshot/1``) from a real ThermalFEA
:class:`~thermalfea.model.model.Model` (and optional study folder), keeping engineering
data, build-scoped geometry handles, evidence-backed study state and browser presentation
cleanly separated with zero third-party web dependencies.

Nonmutating study inspection (WB-01)
------------------------------------
Opening a ``.tfstudy`` folder for Workbench export or HTTP serving reads ``study.json``
and ``models/<sha>.tfea`` directly from disk without acquiring ``writer.lock``, creating
a live :class:`~thermalfea.study.session.StudySession`, reconnecting or dispatching
:class:`~thermalfea.study.jobs.JobQueue` workers, charging budgets, or writing files.

Future concurrency note
-----------------------
Increment 1.x runs ``api.build()`` synchronously inside one snapshot builder or single-user
localhost server. Process-wide :class:`~thermalfea.geometry.gmsh_session.GmshSession`
ownership and multi-request concurrency remain an open architectural item for later live
server increments.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import http.server
import json
import logging
import math
import mimetypes
import os
import secrets
import socketserver
import sys
import tempfile
import threading
import urllib.parse
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import api
from ..core.errors import ModelError
from ..core.functions import Constant
from ..geometry.builder import BuiltGeometry
from ..geometry.loops import surface_loops
from ..model.identity import ensure_ids
from ..model.model import Model
from ..model.serialize import from_json, to_json
from . import Study, authority, inspect, open_study
from .openrouter_adapter import (
    DEFAULT_TIMEOUT_S,
    HttpTransport,
    OpenRouterConfig,
    load_openrouter_config,
    stdlib_https_transport,
)
from .record import SCHEMA as STUDY_SCHEMA
from .record import now, physical_digest
from .revision_label import rev_name
from .samples import SAMPLES, build_sample
from .workbench_agents import fetch_openrouter_catalog
from .workbench_inspection import build_inspection_facts
from .workbench_live import (
    LiveWorkbenchController,
    SnapshotCache,
    make_offline_fixture_config,
    make_offline_fixture_transport,
)
from .workbench_native import MAX_EDIT_BODY, MAX_UPLOAD_BODY
from .workbench_runner import RunnerService, default_runner_output_root
from .workbench_spend import SpendError, SpendGuard, SpendLedger
from .workbench_study import WritableStudyService, default_studies_root
from .workbench_suites import SuiteStore

log = logging.getLogger(__name__)

SCHEMA_VERSION = "workbench-snapshot/1"
#: Wait of ``--live`` for one reply [s]. A reasoning model that uses a whole output allowance of
#: 8,192 tokens can need more than the 45 s default, and a reply that is given up is still billed.
LIVE_TIMEOUT_S = 180.0
_PART_PALETTE = ("#e97a51", "#368cc3", "#4ca68a", "#8d74c7", "#d98f2b", "#4e8fa6")
_BC_COLORS = {
    "FixedTemperature": "#c4452b",
    "HeatFlux": "#d96b27",
    "HeatFlow": "#d96b27",
    "Convection": "#2c7fb8",
    "Adiabatic": "#2d6073",
    "Radiation": "#a64d79",
}
_BLOCKED_RUN_STATES = ("timeout", "interrupted", "failed", "error", "cancelled")
_ACTIVE_RUN_STATES = ("queued", "running")


def _repo_web_dir() -> Path:
    """Locate ``web/workbench`` next to the repository root."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "web" / "workbench"
        if cand.is_dir():
            return cand
    raise FileNotFoundError("web/workbench directory was not found")


def _const_float(value: Any) -> float | None:
    if isinstance(value, Constant):
        v = float(value.value)
        return v if math.isfinite(v) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _field(
    label: str,
    value: Any,
    *,
    unit: str | None = None,
    kind: str = "text",
    si_K: float | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    if value is None:
        return {
            "label": label,
            "value": None,
            "unit": unit,
            "kind": kind,
            "unavailable": True,
            "reason": reason or "Unavailable",
        }
    out: dict[str, Any] = {
        "label": label,
        "value": value,
        "unit": unit,
        "kind": kind,
        "unavailable": False,
    }
    if si_K is not None:
        out["si_K"] = float(si_K)
    return out


def _selection_status(preview: dict[str, Any] | None) -> str:
    if preview is None:
        return "not_evaluated"
    state = str(preview.get("state") or "").lower()
    if state in ("resolved", "ok", "valid") and preview.get("tags"):
        return "resolved"
    if state == "empty" or (state in ("resolved", "ok", "valid") and not preview.get("tags")):
        return "empty"
    if state in ("stale", "invalid", "unresolved", "missing", "error"):
        return "stale"
    return "resolved" if preview.get("tags") else "not_evaluated"


def _safe_preview(model: Model, built: BuiltGeometry, selection_name: str) -> dict[str, Any] | None:
    if not selection_name or selection_name not in model.selections:
        return {"state": "stale", "dim": 1, "tags": [], "issues": ["missing selection"]}
    try:
        return api.preview_selection(model, built, selection_name)
    except Exception as exc:  # noqa: BLE001 (surface stale/broken selection honestly)
        log.debug("preview_selection failed for %s: %s", selection_name, exc)
        sel = model.selections[selection_name]
        return {"state": "stale", "dim": sel.dim, "tags": [], "issues": [str(exc)]}


def _readonly_budget_state(study_data: dict[str, Any]) -> dict[str, Any]:
    """Compute budget summary directly from study JSON without mutating ``study_data``."""
    budget = study_data.get("budget") or {}
    limits = {**authority.DEFAULT_BUDGET, **(budget.get("limits") or {})}
    used = {k: 0 for k in authority.DEFAULT_BUDGET} | (budget.get("used") or {})
    remaining = {k: limits[k] - used.get(k, 0) for k in limits}
    return {
        "limits": limits,
        "used": used,
        "remaining": remaining,
        "exhausted": [k for k, v in remaining.items() if v <= 0],
        "stopped": budget.get("stopped"),
    }


def _read_study_readonly(path: Path) -> tuple[Model, dict[str, Any], dict[str, Any], int]:
    """Read a ``.tfstudy`` folder strictly read-only (zero writes, locks, or job calls).

    Returns ``(model, model_json, study_data, baseline_revision)``.
    """
    study_file = path / "study.json"
    if not study_file.is_file():
        raise ModelError(f"study manifest not found: {study_file}")
    try:
        data = json.loads(study_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModelError(f"cannot read study manifest {study_file}: {exc}") from None
    if not isinstance(data, dict) or data.get("schema") != STUDY_SCHEMA:
        raise ModelError(f"unsupported or corrupt study manifest in {path}")

    revs = [r for r in (data.get("revisions") or []) if isinstance(r, dict)]
    baseline_revs = [r for r in revs if r.get("variant") is None]
    revision = max((int(r.get("revision", 0)) for r in baseline_revs), default=0)

    model_hash = None
    for entry in reversed(baseline_revs):
        if entry.get("model_hash"):
            model_hash = str(entry["model_hash"])
            break
    if not model_hash:
        model_hash = (data.get("baseline") or {}).get("model_hash")
    if not model_hash:
        raise ModelError(f"study {path.name!r} has no stored baseline model snapshot")

    model_file = path / "models" / f"{model_hash}.tfea"
    if not model_file.is_file():
        raise ModelError(f"stored model snapshot missing: {model_file.name}")
    try:
        model_json = json.loads(model_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModelError(f"cannot read stored model snapshot {model_file.name}: {exc}") from None

    model = from_json(copy.deepcopy(model_json))
    return model, model_json, data, revision


def _proposal_resistance(target: dict[str, Any]) -> dict[str, Any]:
    """Compute contact resistance R = 1/(hA) [K/W] only with positive resolved area and h."""
    area = None
    pa = target.get("physical_area")
    if isinstance(pa, dict):
        area = _const_float(pa.get("value"))
    curr_h = _const_float(target.get("current_W_m2K"))
    prop_h = _const_float(target.get("proposed_W_m2K"))
    if curr_h is None or prop_h is None:
        return {}
    if area is None or area <= 0:
        return {
            "current_R_K_W": None,
            "proposed_R_K_W": None,
            "resistance_unavailable_reason": "Resolved positive contact area is unavailable.",
        }
    if curr_h <= 0 or prop_h <= 0:
        return {
            "current_R_K_W": None,
            "proposed_R_K_W": None,
            "resistance_unavailable_reason": "Positive finite constant conductance is required.",
        }
    return {
        "current_R_K_W": round(1.0 / (curr_h * area), 6),
        "proposed_R_K_W": round(1.0 / (prop_h * area), 6),
        "resistance_basis": (
            "Calculated contact property R = 1/(hA). Total wall resistance, heat rate, "
            "and temperature jump require a separate thermal analysis (analytical or "
            "finite-element)."
        ),
    }


def _study_state(
    model: Model,
    study_data: dict[str, Any] | None,
    model_json: dict[str, Any],
    revision: int | None,
    audit_issues: list[dict[str, Any]],
    contact_uid_by_name: dict[str, str],
    *,
    has_stale_assignments: bool = False,
    uncovered_count: int = 0,
    evidence_record: Any = None,
) -> dict[str, Any]:
    """Build a strictly nonmutating, evidence-backed study and workflow projection (WB-02).

    ``evidence_record`` (a read-only ``StudyRecord`` view of the same folder) lets editor
    studies verify each complete run's stored results with the shared header-only check
    (3A.1 C4); without it a complete run is "recorded complete, verification pending".
    """
    if study_data is None:
        return {
            "present": False,
            "read_only": True,
            "title": model.name or "Standalone model",
            "status": "standalone",
            "revision": None,
            "objective": None,
            "plan": [],
            "proposals": [],
            "open_proposals": [],
            "stale_proposals": [],
            "decisions": [],
            "runs": [],
            "historical_runs": [],
            "verdicts": [],
            "historical_verdicts": [],
            "dispositions": [],
            "budget": None,
            "audit_issues": audit_issues,
            "workflow": _derive_workflow(
                present=False,
                has_parts=bool(model.parts),
                status="standalone",
                open_proposals=[],
                stale_proposals=[],
                open_decisions=[],
                current_runs=[],
                current_verdicts=[],
                dispositions=[],
                audit_issues=audit_issues,
                has_stale_assignments=has_stale_assignments,
                uncovered_count=uncovered_count,
            ),
        }

    baseline_rev = int(revision or 0)
    variant_revs: dict[str | None, int] = {None: baseline_rev}
    current_digests: dict[str | None, str | None] = {None: physical_digest(model_json)}
    for vname, vinfo in (study_data.get("variants") or {}).items():
        if isinstance(vinfo, dict):
            variant_revs[vname] = int(vinfo.get("revision", 0))
            current_digests[vname] = vinfo.get("physical")

    # Collect ALL unresolved proposals before trimming display history (WB-02).
    raw_props = list((study_data.get("proposals") or {}).values())
    raw_props.sort(key=lambda x: float(x.get("created") or 0.0))

    def _serialize_proposal(p: dict[str, Any]) -> dict[str, Any]:
        var = p.get("variant")
        target_rev = variant_revs.get(var)
        p_status = str(p.get("status") or "proposed")
        base_rev = p.get("base_revision")
        applicable = (
            p_status == "proposed"
            and target_rev is not None
            and base_rev is not None
            and int(base_rev) == int(target_rev)
        )
        effective_status = (
            "stale" if (p_status == "proposed" and not applicable) else p_status
        )
        stale_reason = p.get("stale_reason")
        if effective_status == "stale" and not stale_reason and p_status == "proposed":
            stale_reason = (
                f"Built on {rev_name(base_rev)}; current model is at {rev_name(target_rev)}."
            )
        targets = []
        for t in p.get("targets") or []:
            tcopy = dict(t)
            cname = tcopy.get("contact")
            if cname and cname in contact_uid_by_name:
                tcopy["object_id"] = contact_uid_by_name[cname]
            tcopy.update(_proposal_resistance(tcopy))
            targets.append(tcopy)
        return {
            "id": p.get("id"),
            "tool": p.get("tool"),
            "title": p.get("title"),
            "status": effective_status,
            "recorded_status": p_status,
            "applicable": applicable,
            "variant": var,
            "base_revision": base_rev,
            "changes": p.get("changes"),
            "targets": targets,
            "assumptions": p.get("assumptions") or [],
            "invalidates": p.get("invalidates") or [],
            "authority": p.get("authority"),
            "stale_reason": stale_reason,
            "created": p.get("created"),
        }

    all_serialized = [_serialize_proposal(p) for p in raw_props]
    open_proposals = [p for p in all_serialized if p["status"] == "proposed"]
    stale_proposals = [p for p in all_serialized if p["status"] == "stale"]
    non_open = [p for p in all_serialized if p["status"] != "proposed"]
    trimmed_history = non_open[-25:]
    seen_ids: set[str] = set()
    proposals_out: list[dict[str, Any]] = []
    for p in [*trimmed_history, *open_proposals]:
        pid = str(p.get("id") or "")
        if pid and pid in seen_ids:
            continue
        if pid:
            seen_ids.add(pid)
        proposals_out.append(p)
    proposals_out.sort(key=lambda x: float(x.get("created") or 0.0))

    # Open decisions: collect ALL applicable open decisions before any trimming.
    open_decisions = [
        d for d in (study_data.get("decisions") or {}).values()
        if isinstance(d, dict) and d.get("status") == "open"
    ]

    # Runs: preserve chronological order, distinguish current vs historical by physical digest.
    raw_runs = list((study_data.get("runs") or {}).values())
    raw_runs.sort(
        key=lambda r: float(
            r.get("completed") or r.get("updated") or r.get("submitted") or r.get("time") or 0.0
        )
    )
    runs_out: list[dict[str, Any]] = []
    # 3A.1: editor studies carry revision identity; use the shared binding rule there
    # (a run of an older revision is historical even when its physics match).
    bound = (study_data.get("workbench") or {}).get("origin") == "workbench-writable/1"
    for r in raw_runs:
        var = r.get("variant")
        expected_phys = current_digests.get(var)
        if bound:
            from .run_identity import classify_run

            binding = classify_run(study_data, r, record=evidence_record)
            is_current = binding["current"] and int(binding["revision"] or -1) == baseline_rev
        else:
            is_current = bool(expected_phys and r.get("basis_physical") == expected_phys)
        runs_out.append({
            "run_id": r["run_id"],
            "label": r.get("label"),
            "variant": var,
            "revision": r.get("revision"),
            "state": r.get("state"),
            "progress": r.get("progress"),
            "current": is_current,
            **({"binding": binding["binding"], "binding_reasons": binding["reasons"],
                "evidence": binding["evidence"],
                "evidence_problems": binding["evidence_problems"],
                "verified": binding["evidence"] == "verified"}
               if bound else {}),
            "error": r.get("error") or r.get("reason"),
            "time": r.get("completed") or r.get("submitted") or r.get("time"),
        })

    current_runs = [r for r in runs_out if r["current"]]
    historical_runs = [r for r in runs_out if not r["current"]]
    current_complete_ids = {r["run_id"] for r in current_runs if r.get("state") == "complete"}
    run_labels = {r["run_id"]: r.get("label") for r in runs_out}

    # Verdicts: match strictly by run_id to current complete runs (WB-02).
    latest_verdict_by_run: dict[str, dict[str, Any]] = {}
    for v in study_data.get("verdicts") or []:
        if isinstance(v, dict) and v.get("run_id"):
            latest_verdict_by_run[str(v["run_id"])] = v

    dispositions = [
        d for d in (study_data.get("dispositions") or []) if isinstance(d, dict)
    ]
    disp_by_verdict = {
        str(d["verdict_id"]): d for d in dispositions if d.get("verdict_id")
    }

    current_verdicts: list[dict[str, Any]] = []
    historical_verdicts: list[dict[str, Any]] = []
    for rid, v in latest_verdict_by_run.items():
        entry = {
            "verdict_id": v["id"],
            "run_id": rid,
            "label": run_labels.get(rid),
            "overall": v.get("overall"),
            "rows": v.get("rows") or [],
            "current": rid in current_complete_ids,
            "disposition": disp_by_verdict.get(str(v["id"])),
        }
        if entry["current"]:
            current_verdicts.append(entry)
        else:
            historical_verdicts.append(entry)

    workflow = _derive_workflow(
        present=True,
        has_parts=bool(model.parts),
        status=str(study_data.get("status") or "draft"),
        open_proposals=open_proposals,
        stale_proposals=stale_proposals,
        open_decisions=open_decisions,
        current_runs=current_runs,
        current_verdicts=current_verdicts,
        dispositions=dispositions,
        audit_issues=audit_issues,
        has_stale_assignments=has_stale_assignments,
        uncovered_count=uncovered_count,
    )
    return {
        "present": True,
        "read_only": True,
        "title": study_data.get("title") or model.name,
        "status": study_data.get("status"),
        "revision": baseline_rev,
        "objective": (study_data.get("objective") or {}).get("current"),
        "plan": (study_data.get("plan") or {}).get("steps") or [],
        "proposals": proposals_out,
        "open_proposals": open_proposals,
        "stale_proposals": stale_proposals,
        "decisions": open_decisions,
        "runs": runs_out,
        "current_runs": current_runs,
        "historical_runs": historical_runs,
        "verdicts": current_verdicts,
        "historical_verdicts": historical_verdicts,
        "dispositions": dispositions,
        "budget": _readonly_budget_state(study_data),
        "audit_issues": audit_issues,
        "workflow": workflow,
    }


def _interpret_verdict(overall: Any) -> dict[str, str]:
    """Map ``checks.overall_recommendation()`` status vocabulary conservatively (WB-05)."""
    status = ""
    if isinstance(overall, dict):
        status = str(overall.get("status") or "").strip()
    elif isinstance(overall, str):
        status = overall.strip()

    if status == "supported_within_evaluated_domain":
        return {
            "status": status,
            "label": "supported within evaluated domain",
            "owner": "Your judgment",
            "tone": "teal",
            "headline": "Requirements supported · acceptance pending",
            "summary": (
                "Automated checks are supported within the evaluated domain; "
                "engineering acceptance is reserved for the analyst."
            ),
            "next_action": (
                "Review the evidence and record your judgment in the desktop application."
            ),
            "eval_note": "Supported",
        }
    if status == "criterion_exceeded":
        return {
            "status": status,
            "label": "criterion exceeded",
            "owner": "Criterion exceeded",
            "tone": "red",
            "headline": "Requirement criterion exceeded",
            "summary": "One or more evaluated requirements failed on the current baseline run.",
            "next_action": "Inspect exceeded criteria and revise the design in ThermalFEA.",
            "eval_note": "Exceeded",
        }
    if status == "insufficient_evidence":
        return {
            "status": status,
            "label": "insufficient evidence",
            "owner": "Insufficient evidence",
            "tone": "amber",
            "headline": "Insufficient verification evidence",
            "summary": (
                "Required checks, measurements, or verification evidence are missing, "
                "failed, or unresolved."
            ),
            "next_action": (
                "Resolve missing or failed verification evidence before accepting the result."
            ),
            "eval_note": "Insufficient",
        }
    if status == "nominal_only":
        return {
            "status": status,
            "label": "nominal only",
            "owner": "Nominal only",
            "tone": "amber",
            "headline": "Nominal pass · margin unresolved",
            "summary": (
                "Nominal values meet limits, but numerical uncertainty leaves margin unresolved."
            ),
            "next_action": (
                "Reduce numerical uncertainty or review the unresolved margin in ThermalFEA."
            ),
            "eval_note": "Nominal only",
        }
    shown = status or "missing"
    return {
        "status": shown,
        "label": f"unrecognized ({shown})",
        "owner": "Unverified verdict",
        "tone": "amber",
        "headline": "Verdict status unrecognized",
        "summary": (
            f"Recorded verdict status {shown!r} is not recognized; treat the automated "
            "evaluation as unverified."
        ),
        "next_action": "Inspect the verdict record in ThermalFEA before accepting.",
        "eval_note": "Unverified",
    }


def _derive_workflow(
    *,
    present: bool,
    has_parts: bool,
    status: str,
    open_proposals: list[dict[str, Any]],
    stale_proposals: list[dict[str, Any]],
    open_decisions: list[dict[str, Any]],
    current_runs: list[dict[str, Any]],
    current_verdicts: list[dict[str, Any]],
    dispositions: list[dict[str, Any]],
    audit_issues: list[dict[str, Any]],
    has_stale_assignments: bool,
    uncovered_count: int,
) -> dict[str, Any]:
    """Derive active stage and per-stage states strictly from current evidence (WB-02)."""
    has_errors = any(i.get("severity") == "error" for i in audit_issues)

    # Standalone model: zero implied study history.
    if not present:
        inspect_attention = bool(has_errors or has_stale_assignments or uncovered_count > 0)
        inspect_note = (
            "Issues" if (has_errors or has_stale_assignments)
            else ("Uncovered edge" if uncovered_count > 0 else "Current")
        )
        stages = [
            {"id": "define", "label": "Define", "state": "complete" if has_parts else "upcoming",
             "note": "Model loaded" if has_parts else "Empty"},
            {
                "id": "inspect",
                "label": "Inspect",
                "state": "current",
                "note": inspect_note,
                "attention": inspect_attention,
            },
            {"id": "review", "label": "Review", "state": "upcoming", "note": "No study"},
            {"id": "solve", "label": "Solve", "state": "upcoming", "note": "No study"},
            {"id": "evaluate", "label": "Evaluate", "state": "upcoming", "note": "No study"},
        ]
        return {
            "active_stage": "inspect",
            "owner": "Your inspection",
            "tone": (
                "amber"
                if (has_errors or has_stale_assignments or uncovered_count > 0)
                else "teal"
            ),
            "headline": "Inspect standalone model",
            "summary": "Review geometry, materials, interfaces, and boundary coverage.",
            "next_action": "Open this model inside a ThermalFEA study to propose or solve changes.",
            "stages": stages,
        }

    # Only baseline runs (variant is None) establish baseline solve/evaluation status (WB-05).
    baseline_runs = [r for r in current_runs if r.get("variant") is None]
    variant_runs = [r for r in current_runs if r.get("variant") is not None]
    active_baseline_runs = [r for r in baseline_runs if r.get("state") in _ACTIVE_RUN_STATES]
    latest_baseline = baseline_runs[-1] if baseline_runs else None
    latest_state = str(latest_baseline.get("state") or "") if latest_baseline else ""
    latest_verdict = (
        next((v for v in current_verdicts if v["run_id"] == latest_baseline["run_id"]), None)
        if latest_baseline and latest_state == "complete"
        else None
    )
    latest_disp = latest_verdict.get("disposition") if latest_verdict else None
    verdict_info = _interpret_verdict(latest_verdict.get("overall")) if latest_verdict else None

    # Determine active stage, owner, tone, headline, summary, next_action.
    if active_baseline_runs:
        active_stage = "solve"
        owner = "Solver active"
        tone = "blue"
        st_word = (
            "queued"
            if all(r.get("state") == "queued" for r in active_baseline_runs)
            else "running"
        )
        headline = f"Solve {st_word} ({len(active_baseline_runs)} job)"
        summary = "A solver job is recorded on the current baseline revision."
        next_action = "Wait for the job to finish in ThermalFEA, then refresh."
    elif open_proposals or open_decisions:
        active_stage = "review"
        owner = "Your review"
        tone = "amber"
        if open_proposals:
            headline = "Review the proposed change"
            summary = open_proposals[0].get("title") or "A model change awaits review."
        else:
            headline = "Analyst decision needed"
            summary = open_decisions[0].get("question") or "An open study decision awaits input."
        next_action = (
            "Review the highlighted interface here. Use the desktop application to decide."
        )
    elif latest_state in _BLOCKED_RUN_STATES:
        active_stage = "solve"
        tone = "red"
        state_copy = {
            "timeout": ("Blocked · timed out", "Latest run timed out"),
            "interrupted": ("Blocked · interrupted", "Latest run was interrupted"),
            "cancelled": ("Paused · cancelled", "Latest run was cancelled"),
            "failed": ("Blocked · run failed", "Latest run failed"),
            "error": ("Blocked · run error", "Latest run failed with an error"),
        }
        owner, headline = state_copy.get(latest_state, ("Blocked", "Latest run did not complete"))
        err_msg = latest_baseline.get("error") if latest_baseline else None
        summary = (
            f"{err_msg} Do not rely on older results for this revision."
            if err_msg
            else "No valid solved result exists for the current baseline revision."
        )
        next_action = "Inspect the error and rerun from the desktop application."
    elif latest_state == "complete" and latest_baseline is not None and (
            latest_baseline.get("evidence") not in (None, "verified")):
        # 3A.1 C4: binding, lifecycle and evidence stay distinct; unverified is not solved
        active_stage = "solve"
        tone = "amber"
        if latest_baseline.get("evidence") == "pending":
            owner = "Verification pending"
            headline = "Recorded complete · verification pending"
            summary = ("The current revision has a run recorded complete; its stored results "
                       "have not been verified in this view.")
        else:
            owner = "Result evidence failed"
            headline = "Recorded complete · result evidence failed"
            summary = ("The current revision's run is recorded complete, but its stored "
                       "results failed verification: "
                       + "; ".join(latest_baseline.get("evidence_problems") or [])
                       + ". It is not used as a solution.")
        next_action = "Inspect the run with the verification read command; nothing was repaired."
    elif latest_state == "complete":
        active_stage = "evaluate"
        if latest_verdict is None or verdict_info is None:
            owner = "Your evaluation"
            tone = "teal"
            headline = "Solve complete · not yet verified"
            summary = (
                "A solved baseline run exists for the current revision, with no requirement "
                "verdict yet."
            )
            next_action = "Run verification and requirement checks before accepting the result."
        elif latest_disp:
            raw_dec = str(latest_disp.get("decision") or "").strip()
            vlabel = verdict_info["label"]
            if raw_dec == "accepted":
                owner = "Accepted"
                tone = (
                    "teal"
                    if verdict_info["status"] == "supported_within_evaluated_domain"
                    else "amber"
                )
                headline = "Analyst accepted result"
                summary = (
                    f"Analyst recorded acceptance; automated recommendation was {vlabel}."
                )
                next_action = "Analyst disposition is recorded for this baseline revision."
            elif raw_dec == "accepted_with_deviation":
                owner = "Accepted with deviation"
                tone = "amber"
                headline = "Analyst accepted with deviation"
                summary = (
                    f"Analyst accepted with a recorded deviation; automated recommendation "
                    f"was {vlabel}."
                )
                next_action = "Review the recorded deviation rationale in ThermalFEA."
            elif raw_dec == "rejected":
                owner = "Rejected"
                tone = "red"
                headline = "Analyst rejected result"
                summary = (
                    f"Analyst rejected this evaluation; automated recommendation was {vlabel}."
                )
                next_action = "Revise the model or investigation in ThermalFEA."
            elif raw_dec == "needs_more_work":
                owner = "Needs more work"
                tone = "amber"
                headline = "Analyst requested more work"
                summary = (
                    f"Analyst marked this evaluation as needing more work; automated "
                    f"recommendation was {vlabel}."
                )
                next_action = "Complete the requested follow-up work in ThermalFEA."
            else:
                shown_dec = raw_dec or "unrecognized"
                owner = "Disposition recorded"
                tone = "amber"
                headline = f"Analyst disposition unrecognized ({shown_dec})"
                summary = (
                    f"Recorded disposition {shown_dec!r} is unrecognized; automated "
                    f"recommendation was {vlabel}."
                )
                next_action = "Inspect the analyst disposition in ThermalFEA."
        else:
            owner = verdict_info["owner"]
            tone = verdict_info["tone"]
            headline = verdict_info["headline"]
            summary = verdict_info["summary"]
            next_action = verdict_info["next_action"]
    elif stale_proposals:
        active_stage = "review"
        owner = "Out of date"
        tone = "red"
        headline = "Previous proposal is out of date"
        summary = stale_proposals[-1].get("stale_reason") or "The model changed after the proposal."
        next_action = "Inspect the current model and create a fresh proposal in ThermalFEA."
    elif status == "confirmed":
        active_stage = "solve"
        owner = "Idle · ready"
        tone = "teal"
        headline = "Confirmed baseline · unsolved"
        if variant_runs:
            summary = (
                f"Baseline is unsolved ({len(variant_runs)} variant run(s) exist separately "
                "and do not verify the baseline)."
            )
        else:
            summary = "No pending proposals and no solver run on the current baseline revision."
        next_action = "Run a baseline solve from the desktop application when ready."
    else:
        active_stage = "inspect"
        owner = "Draft model"
        tone = "amber" if (has_errors or has_stale_assignments or uncovered_count > 0) else "teal"
        headline = "Inspect draft model"
        summary = "Confirm geometry, materials, and boundary conditions before solving."
        next_action = "Confirm the baseline in ThermalFEA once inputs are verified."

    # Compute each stage independently from actual evidence (never infer from active_stage!).
    define_state = "complete" if has_parts else "upcoming"
    define_note = "Complete" if has_parts else "Empty"

    inspect_attention = bool(has_errors or has_stale_assignments or uncovered_count > 0)
    if has_errors or has_stale_assignments:
        inspect_state = "current" if active_stage == "inspect" else "complete"
        inspect_note = "Issues"
    elif uncovered_count > 0:
        inspect_state = "current" if active_stage == "inspect" else "complete"
        inspect_note = "Uncovered edge"
    else:
        inspect_state = "current" if active_stage == "inspect" else "complete"
        inspect_note = "Complete" if active_stage != "inspect" else owner

    if open_proposals or open_decisions:
        review_state, review_note = "current", "Your review"
    elif stale_proposals and active_stage == "review":
        review_state, review_note = "current", "Out of date"
    elif status == "confirmed":
        review_state, review_note = "complete", "Confirmed"
    else:
        review_state, review_note = "upcoming", "Pending"

    if active_baseline_runs:
        solve_state, solve_note = "current", "Active"
    elif latest_state in _BLOCKED_RUN_STATES:
        solve_state, solve_note = "current", "Blocked"
    elif latest_state == "complete" and latest_baseline is not None and (
            latest_baseline.get("evidence") not in (None, "verified")):
        solve_state, solve_note = "current", "Not verified"
    elif latest_state == "complete":
        solve_state, solve_note = "complete", "Complete"
    elif active_stage == "solve":
        solve_state, solve_note = "current", "Pending"
    else:
        solve_state, solve_note = "upcoming", "Pending"

    if latest_state == "complete" and latest_disp:
        raw_dec = str(latest_disp.get("decision") or "").strip()
        if raw_dec == "accepted":
            eval_state, eval_note = "complete", "Accepted"
        elif raw_dec == "accepted_with_deviation":
            eval_state, eval_note = "complete", "With deviation"
        elif raw_dec == "rejected":
            eval_state, eval_note = "current", "Rejected"
        elif raw_dec == "needs_more_work":
            eval_state, eval_note = "current", "More work"
        else:
            eval_state, eval_note = "current", "Unverified"
    elif latest_state == "complete" and verdict_info is not None:
        eval_state, eval_note = "current", verdict_info["eval_note"]
    elif latest_state == "complete":
        eval_state, eval_note = "current", "Unverified"
    else:
        eval_state, eval_note = "upcoming", "Pending"

    stages = [
        {"id": "define", "label": "Define", "state": define_state, "note": define_note},
        {
            "id": "inspect",
            "label": "Inspect",
            "state": inspect_state,
            "note": inspect_note,
            "attention": inspect_attention,
        },
        {"id": "review", "label": "Review", "state": review_state, "note": review_note},
        {"id": "solve", "label": "Solve", "state": solve_state, "note": solve_note},
        {"id": "evaluate", "label": "Evaluate", "state": eval_state, "note": eval_note},
    ]

    return {
        "active_stage": active_stage,
        "owner": owner,
        "tone": tone,
        "headline": headline,
        "summary": summary,
        "next_action": next_action,
        "stages": stages,
    }


def _edge_side_label(curve: dict[str, Any], bbox: list[float]) -> str:
    pts = curve.get("points") or []
    if not pts:
        return "Exterior"
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    tol_x = max(1e-6, 1e-3 * (bbox[2] - bbox[0]))
    tol_y = max(1e-6, 1e-3 * (bbox[3] - bbox[1]))
    if all(abs(y - bbox[3]) <= tol_y for y in ys):
        return "Top"
    if all(abs(y - bbox[1]) <= tol_y for y in ys):
        return "Bottom"
    if all(abs(x - bbox[0]) <= tol_x for x in xs):
        return "Left"
    if all(abs(x - bbox[2]) <= tol_x for x in xs):
        return "Right"
    return "Exterior"


def build_workbench_snapshot(
    model: Model,
    built: BuiltGeometry | None = None,
    *,
    study: Study | None = None,
    study_data: dict[str, Any] | None = None,
    model_json: dict[str, Any] | None = None,
    revision: int | None = None,
    source: dict[str, Any] | None = None,
    evidence_record: Any = None,
) -> dict[str, Any]:
    """Export a versioned, JSON-serializable Workbench snapshot from real backend data."""
    ensure_ids(model)
    if built is None:
        built = api.build(model)
    if model_json is None:
        model_json = to_json(model)
    if study is not None and study_data is None:
        study_data = study.record.data
        if revision is None:
            revision = study.session.revision()
    if study is not None and evidence_record is None:
        evidence_record = study.record

    facts = api.inspect_geometry(model, built)
    summary = inspect.model_summary(model)
    cov = api.coverage_audit(model, built)
    raw_issues = api.validate(model, built)
    audit_issues = [
        {
            "severity": i.severity,
            "code": i.code,
            "kind": i.kind,
            "name": i.name,
            "message": i.message,
        }
        for i in raw_issues
    ]

    loops_by_surf = surface_loops(built)
    domain_by_tag = {int(d["tag"]): d for d in facts.get("domains", [])}
    boundary_by_tag = {int(b["tag"]): b for b in facts.get("boundaries", [])}
    region_by_sel = {r.selection: r for r in model.regions}

    part_color: dict[str, str] = {}
    surf_owner: dict[int, dict[str, Any]] = {}
    for idx, part in enumerate(model.parts):
        part_color[part.uid] = _PART_PALETTE[idx % len(_PART_PALETTE)]
        for sel_name in part.selections:
            prev = _safe_preview(model, built, sel_name)
            reg = region_by_sel.get(sel_name)
            for tag in (prev or {}).get("tags", []):
                surf_owner[int(tag)] = {
                    "part_uid": part.uid,
                    "part_name": part.name,
                    "material": reg.material if reg else None,
                    "thickness_m": (
                        float(reg.thickness) if (reg and not model.axisymmetric) else None
                    ),
                }

    surfaces_geo = []
    for stag in sorted(built.surfaces):
        d = domain_by_tag.get(stag, {})
        fp = built.surfaces[stag]
        own = surf_owner.get(stag, {})
        loops = loops_by_surf.get(stag, [])
        pts = [pt for lp in loops for pt in lp]
        if pts:
            s_bbox = [
                min(p[0] for p in pts),
                min(p[1] for p in pts),
                max(p[0] for p in pts),
                max(p[1] for p in pts),
            ]
        else:
            s_bbox = [float(fp.bbox[0]), float(fp.bbox[1]), float(fp.bbox[3]), float(fp.bbox[4])]
        surfaces_geo.append({
            "tag": int(stag),
            "loops": loops,
            "area_m2": float(fp.measure),
            "center_m": [float(fp.center[0]), float(fp.center[1])],
            "bbox_m": s_bbox,
            "part_uid": own.get("part_uid"),
            "part_name": own.get("part_name") or d.get("part_name"),
            "material": own.get("material"),
        })

    curves_geo = []
    curve_geo_by_tag: dict[int, dict[str, Any]] = {}
    for ctag in sorted(built.curves):
        b = boundary_by_tag.get(ctag, {})
        poly = built.curve_polylines.get(ctag)
        pts = (
            [[float(p[0]), float(p[1])] for p in poly[:, :2]]
            if poly is not None and len(poly) >= 2
            else []
        )
        sides = b.get("sides") or []
        owners = [s.get("part_name") or "unowned" for s in sides]
        area = float(sides[0]["area"]) if sides and sides[0].get("area") is not None else None
        shared = len(b.get("domains", [])) > 1
        c_entry = {
            "tag": int(ctag),
            "points": pts,
            "length_m": float(built.curves[ctag].measure),
            "physical_area_m2": area,
            "kind": "shared" if shared else "exterior",
            "owners": owners,
            "domain_tags": [int(dt) for dt in b.get("domains", [])],
        }
        curves_geo.append(c_entry)
        curve_geo_by_tag[int(ctag)] = c_entry

    all_pts = [pt for c in curves_geo for pt in c["points"]]
    if all_pts:
        geo_bbox = [
            min(p[0] for p in all_pts),
            min(p[1] for p in all_pts),
            max(p[0] for p in all_pts),
            max(p[1] for p in all_pts),
        ]
    else:
        geo_bbox = [
            float(built.bbox[0]),
            float(built.bbox[1]),
            float(built.bbox[3]),
            float(built.bbox[4]),
        ]

    objects: list[dict[str, Any]] = []
    surface_entity_map: dict[str, list[str]] = {}
    curve_entity_map: dict[str, list[str]] = {}
    contact_uid_by_name: dict[str, str] = {}
    has_stale_assignments = False

    def _register_entity(dim: int, tags: list[int], obj_id: str) -> None:
        target_map = surface_entity_map if dim == 2 else curve_entity_map
        for t in tags:
            bucket = target_map.setdefault(str(int(t)), [])
            if obj_id not in bucket:
                bucket.append(obj_id)

    # 1. Parts (persistent Part.uid)
    depths: set[float] = set()
    for part in model.parts:
        all_tags: list[int] = []
        statuses: list[str] = []
        regs = [region_by_sel[s] for s in part.selections if s in region_by_sel]
        mats = sorted({r.material for r in regs if r.material})
        part_depths = sorted({float(r.thickness) for r in regs}) if not model.axisymmetric else []
        depths.update(part_depths)
        for sel_name in part.selections:
            prev = _safe_preview(model, built, sel_name)
            statuses.append(_selection_status(prev))
            all_tags.extend(int(t) for t in (prev or {}).get("tags", []))
        all_tags = sorted(set(all_tags))
        part_status = (
            "stale" if "stale" in statuses else
            "resolved" if all_tags else
            "empty" if "empty" in statuses else "not_evaluated"
        )
        if part_status in ("stale", "empty"):
            has_stale_assignments = True
        loop_pts = [
            pt
            for t in all_tags
            for loop in loops_by_surf.get(t, [])
            for pt in loop
        ]
        if loop_pts:
            x0 = min(pt[0] for pt in loop_pts)
            y0 = min(pt[1] for pt in loop_pts)
            x1 = max(pt[0] for pt in loop_pts)
            y1 = max(pt[1] for pt in loop_pts)
            dx_mm = round((x1 - x0) * 1000.0, 4)
            dy_mm = round((y1 - y0) * 1000.0, 4)
            dim_text = f"{dx_mm:g} × {dy_mm:g} mm"
            section_area = sum(float(built.surfaces[t].measure) for t in all_tags)
        else:
            dx_mm = 0.0
            dim_text = None
            section_area = None

        k_items = []
        for mname in mats:
            mat = model.materials.get(mname)
            kv = _const_float(mat.k) if mat else None
            k_items.append(
                f"{mname} ({kv:g} W/(m·K))" if kv is not None else f"{mname} (non-constant)"
            )

        fields = [
            _field("Dimensions (x × y)", dim_text, reason="Geometry not resolved"),
            _field(
                "Depth",
                round(part_depths[0] * 1000.0, 6) if len(part_depths) == 1 else None,
                unit="mm",
                kind="number",
                reason="Axisymmetric model" if model.axisymmetric else "Not uniformly assigned",
            ),
            _field(
                "Section area",
                round(section_area, 9) if section_area is not None else None,
                unit="m²",
                kind="number",
                reason="Geometry not resolved",
            ),
            _field(
                "Material",
                ", ".join(k_items) if k_items else None,
                reason="No material assigned",
            ),
            _field("Selections", ", ".join(part.selections) if part.selections else None,
                   reason="No selections"),
        ]
        single_mat = mats[0] if len(mats) == 1 else None
        single_k = (
            _const_float(model.materials[single_mat].k)
            if (single_mat and single_mat in model.materials)
            else None
        )
        part_meta: dict[str, Any] = {
            "width_m": round(x1 - x0, 9) if loop_pts else None,
            "height_m": round(y1 - y0, 9) if loop_pts else None,
            "bbox_m": [round(x0, 9), round(y0, 9), round(x1, 9), round(y1, 9)]
            if loop_pts
            else None,
            "depth_m": part_depths[0] if len(part_depths) == 1 else None,
            "section_area_m2": round(section_area, 9) if section_area is not None else None,
            "material": single_mat,
            "k_W_mK": single_k,
        }
        objects.append({
            "id": part.uid,
            "id_kind": "persistent_uid",
            "group": "Parts",
            "name": part.name,
            "kind": "Part",
            "subtitle": f"{dx_mm:g} mm" if loop_pts else part_status,
            "swatch_color": part_color[part.uid],
            "status": part_status,
            "meta": part_meta,
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": 2,
                "tags": all_tags,
            },
            "inspector": fields,
        })
        _register_entity(2, all_tags, part.uid)

    # 2. Interfaces / Contacts (persistent Contact.uid — highest curve priority)
    for contact in model.contacts:
        contact_uid_by_name[contact.name] = contact.uid
        prev = _safe_preview(model, built, contact.selection)
        cstatus = _selection_status(prev)
        if cstatus in ("stale", "empty"):
            has_stale_assignments = True
        tags = sorted(int(t) for t in (prev or {}).get("tags", []))
        entries = [boundary_by_tag[t] for t in tags if t in boundary_by_tag]
        markers = inspect.side_markers(facts, entries) if entries else []
        between = [inspect.part_name(model, s) for s in contact.sides]
        h_val = _const_float(contact.conductance)
        area_val = None
        if cstatus == "resolved":
            if prev and isinstance(prev.get("physical_area"), dict):
                area_val = _const_float(prev["physical_area"].get("value"))
            elif entries:
                s0 = entries[0].get("sides") or []
                if s0 and s0[0].get("area") is not None:
                    area_val = sum(
                        float(e["sides"][0]["area"]) for e in entries if e.get("sides")
                    )
        r_val = (
            1.0 / (h_val * area_val)
            if (h_val and area_val and h_val > 0 and area_val > 0)
            else None
        )
        derived: list[str] = []
        if not between and entries:
            # 2C.2A: a contact without declared sides still has geometry-derived sides.
            pids = sorted({str(sd.get("part_id")) for e in entries for sd in e.get("sides") or []
                           if sd.get("part_id")})
            derived = [inspect.part_name(model, pid) for pid in pids]
        fields = [
            _field(
                "Connected parts",
                " ↔ ".join(between) if between
                else (" ↔ ".join(derived) + " (from built geometry; sides not declared)"
                      if derived else None),
                reason="Sides not declared and not found in the built geometry",
            ),
            *([_field("Sides basis", "Derived from built geometry (not declared in the model)",
                      reason="Unavailable")] if derived else []),
            _field(
                "Physical area",
                round(float(area_val), 9) if (area_val is not None and area_val > 0) else None,
                unit="m²",
                kind="number",
                reason="Area unavailable for unresolved interface",
            ),
            _field(
                "Conductance h",
                h_val,
                unit="W/(m²·K)",
                kind="number",
                reason="Non-constant conductance function",
            ),
            _field(
                "Joint resistance 1/(hA)",
                round(r_val, 6) if r_val is not None else None,
                unit="K/W",
                kind="number",
                reason="Requires positive constant conductance and resolved area",
            ),
            _field("Selection", contact.selection),
            _field("Resolution", cstatus),
        ]
        contact_meta: dict[str, Any] = {
            "conductance_W_m2K": h_val,
            "area_m2": (
                round(float(area_val), 9)
                if (area_val is not None and area_val > 0)
                else None
            ),
            "resistance_K_W": round(r_val, 9) if r_val is not None else None,
            "between": between,
        }
        objects.append({
            "id": contact.uid,
            "id_kind": "persistent_uid",
            "group": "Interfaces",
            "name": contact.name,
            "kind": "Contact",
            "subtitle": f"{h_val:,.0f} W/(m²·K)" if (h_val is not None and h_val >= 100)
            else (f"{h_val:g} W/(m²·K)" if h_val is not None else "expression"),
            "swatch_color": "#d29210",
            "status": cstatus,
            "meta": contact_meta,
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": 1,
                "tags": tags,
                "side_markers": markers,
            },
            "inspector": fields,
        })
        _register_entity(1, tags, contact.uid)

    # 3. Explicit Boundary Conditions (active vs suppressed separated for WB-03!)
    active_bc_refs: list[tuple[list[int], str]] = []
    suppressed_bc_refs: list[tuple[list[int], str]] = []
    for bc in model.bcs:
        kind_cls = type(bc).__name__
        prev = _safe_preview(model, built, bc.selection)
        raw_status = _selection_status(prev)
        is_active = bool(bc.active)
        bstatus = raw_status if is_active else ("stale" if raw_status == "stale" else "suppressed")
        if raw_status in ("stale", "empty") and is_active:
            has_stale_assignments = True
        tags = sorted(int(t) for t in (prev or {}).get("tags", []))
        area_val = (
            _const_float(prev["physical_area"].get("value"))
            if (raw_status == "resolved" and prev and isinstance(prev.get("physical_area"), dict))
            else None
        )
        owners = (prev or {}).get("owner_names") or []
        color = _BC_COLORS.get(kind_cls, "#617f8c")
        kind_label = {
            "FixedTemperature": "Fixed temperature",
            "HeatFlux": "Heat flux",
            "HeatFlow": "Heat flow",
            "Convection": "Convection",
            "Adiabatic": "Explicit adiabatic",
            "Radiation": "Radiation",
        }.get(kind_cls, kind_cls)

        fields = [
            _field("Assignment type", kind_label),
            _field("Status", "Active" if is_active else "Suppressed (not applied to model)"),
            _field("Owners", ", ".join(owners) if owners else None, reason="Unresolved selection"),
            _field(
                "Physical area",
                round(float(area_val), 9) if (area_val is not None and area_val > 0) else None,
                unit="m²",
                kind="number",
                reason="Area unavailable for unresolved boundary",
            ),
        ]
        subtitle = kind_label
        bc_sides = {
            _edge_side_label(curve_geo_by_tag[t], geo_bbox)
            for t in tags
            if t in curve_geo_by_tag
        }
        bc_meta: dict[str, Any] = {
            "bc_kind": kind_cls,
            "active": is_active,
            "area_m2": (
                round(float(area_val), 9)
                if (area_val is not None and area_val > 0)
                else None
            ),
            "owners": owners,
            "side": next(iter(bc_sides)) if len(bc_sides) == 1 else None,
        }

        if kind_cls == "FixedTemperature":
            t_val = _const_float(bc.T)
            if t_val is not None and t_val <= 320.0:
                color = "#135f95"
            fields.append(
                _field(
                    "Temperature",
                    t_val,
                    unit="K",
                    kind="temperature",
                    si_K=t_val,
                    reason="Non-constant temperature function",
                )
            )
            subtitle = f"{t_val:g} K" if t_val is not None else "T(x,y)"
            bc_meta["temperature_K"] = t_val
        elif kind_cls == "Adiabatic":
            fields.append(_field("Heat flux", 0.0, unit="W/m²", kind="number"))
            fields.append(
                _field(
                    "Thermal basis",
                    "Explicitly assigned adiabatic condition (q = 0 W/m²)"
                    if is_active
                    else "Suppressed explicit adiabatic assignment (currently inactive)",
                )
            )
            subtitle = "explicit q = 0"
        elif kind_cls == "HeatFlux":
            q_val = _const_float(bc.q)
            fields.append(_field("Heat flux", q_val, unit="W/m²", kind="number",
                                 reason="Non-constant heat flux"))
            subtitle = f"{q_val:g} W/m²" if q_val is not None else "q(x,y)"
            bc_meta["flux_W_m2"] = q_val
        elif kind_cls == "HeatFlow":
            p_val = _const_float(bc.P)
            fields.append(_field("Total heat flow", p_val, unit="W", kind="number",
                                 reason="Non-constant heat flow"))
            subtitle = f"{p_val:g} W" if p_val is not None else "P(t)"
            bc_meta["power_W"] = p_val
        elif kind_cls == "Convection":
            h_val = _const_float(bc.h)
            tinf = _const_float(bc.T_inf)
            fields.append(_field("Film coefficient h", h_val, unit="W/(m²·K)", kind="number",
                                 reason="Non-constant film coefficient"))
            fields.append(_field("Ambient temperature", tinf, unit="K", kind="temperature",
                                 si_K=tinf, reason="Non-constant ambient temperature"))
            subtitle = f"{h_val:g} W/(m²·K)" if h_val is not None else "convection"

        fields.append(_field("Selection", bc.selection))
        fields.append(_field("Resolution", raw_status))
        objects.append({
            "id": bc.uid,
            "id_kind": "persistent_uid",
            "group": "Loads & conditions",
            "name": bc.name,
            "kind": kind_label,
            "subtitle": "suppressed" if not is_active
            else (subtitle if raw_status == "resolved" else raw_status),
            "swatch_color": "#9aa8b4" if not is_active else color,
            "status": bstatus,
            "meta": bc_meta,
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": 1,
                "tags": tags,
            },
            "inspector": fields,
        })
        if is_active and raw_status == "resolved":
            active_bc_refs.append((tags, bc.uid))
        elif tags:
            suppressed_bc_refs.append((tags, bc.uid))

    # WB-03: Register ACTIVE BCs before uncovered exteriors, and SUPPRESSED BCs AFTER!
    for tags, uid in active_bc_refs:
        _register_entity(1, tags, uid)

    # 4. Uncovered exteriors (implicit zero-flux — effective when no active BC covers the curve!)
    uncovered_sides: set[str] = set()
    for idx, uncov in enumerate(cov.get("uncovered_exteriors", []), start=1):
        ctag = int(uncov["curve"]) if "curve" in uncov else None
        if ctag is None and isinstance(uncov.get("subject"), str):
            parts_s = uncov["subject"].split()
            if len(parts_s) >= 2 and parts_s[-1].isdigit():
                ctag = int(parts_s[-1])
        uid = f"uncovered:exterior:{ctag if ctag is not None else idx}"
        area_val = _const_float(uncov.get("area"))
        owner_name = uncov.get("owner_name") or uncov.get("part_name")
        if not owner_name and ctag is not None and ctag in boundary_by_tag:
            sides = boundary_by_tag[ctag].get("sides") or []
            if sides and sides[0].get("part_name"):
                owner_name = sides[0]["part_name"]
        owner_name = owner_name or "unowned"
        side_label = (
            _edge_side_label(curve_geo_by_tag[ctag], geo_bbox)
            if ctag is not None and ctag in curve_geo_by_tag
            else "Exterior"
        )
        uncovered_sides.add(side_label)
        display_name = (
            f"{side_label} · {owner_name} (c{ctag})" if ctag is not None
            else f"{side_label} · {owner_name}"
        )
        fields = [
            _field("Thermal treatment", "Implicit zero-flux (no active BC assigned)"),
            _field("Caution", "Not an explicitly assigned adiabatic condition"),
            _field("Owner part", owner_name),
            _field("Location", f"{side_label} exterior"),
            _field(
                "Physical area",
                round(float(area_val), 9) if (area_val is not None and area_val > 0) else None,
                unit="m²",
                kind="number",
                reason="Area unavailable",
            ),
            _field("Audit note", uncov.get("message") or "Uncovered exterior surface"),
        ]
        objects.append({
            "id": uid,
            "id_kind": "derived",
            "group": "Uncovered exteriors",
            "name": display_name,
            "kind": "Uncovered exterior (implicit zero-flux)",
            "subtitle": "implicit q = 0",
            "swatch_color": "#d97706",
            "status": "implicit_zero_flux",
            "meta": {"side": side_label, "owner": owner_name},
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": 1,
                "tags": [ctag] if ctag is not None else [],
            },
            "inspector": fields,
        })
        if ctag is not None:
            _register_entity(1, [ctag], uid)

    # Register suppressed BCs last so they never overshadow active BCs or uncovered exteriors.
    for tags, uid in suppressed_bc_refs:
        _register_entity(1, tags, uid)

    # 5. Named regions / Selections (persistent Selection.uid)
    for sel_name, sel in model.selections.items():
        if sel_name == "all":
            continue
        prev = _safe_preview(model, built, sel_name)
        sstatus = _selection_status(prev)
        tags = sorted(int(t) for t in (prev or {}).get("tags", []))
        uses = [str(u) for u in (prev or {}).get("uses", [])]
        area_val = (
            _const_float(prev["physical_area"].get("value"))
            if (sstatus == "resolved" and prev and isinstance(prev.get("physical_area"), dict))
            else None
        )
        fields = [
            _field("Dimension", "Surface (2D)" if sel.dim == 2 else "Boundary curve (1D)"),
            _field("Resolution status", sstatus),
            _field("Resolved members", len(tags) if sstatus == "resolved" else 0, kind="number"),
            _field(
                "Physical area",
                round(float(area_val), 9) if (area_val is not None and area_val > 0) else None,
                unit="m²",
                kind="number",
                reason="Not applicable or unavailable",
            ),
            _field("Used by", ", ".join(uses) if uses else "Unused"),
            _field("Rule", "Associative recipe" if sel.recipe else "Stored entity tags"),
        ]
        objects.append({
            "id": sel.uid,
            "id_kind": "persistent_uid",
            "group": "Named regions",
            "name": sel.name,
            "kind": "Named selection",
            "subtitle": f"{len(tags)} {('surface' if sel.dim == 2 else 'curve')}"
                        f"{'' if len(tags) == 1 else 's'}"
                        if sstatus == "resolved" else sstatus,
            "swatch_color": "#617f8c",
            "status": sstatus,
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": int(sel.dim),
                "tags": tags,
            },
            "inspector": fields,
        })

    # 6. Materials
    is_steady = str(model.solution.kind).lower() == "steady"
    for mname, mat in sorted(model.materials.items()):
        kv = _const_float(mat.k)
        rhov = _const_float(mat.rho)
        cpv = _const_float(mat.cp)
        users = sorted({r.name or r.selection for r in model.regions if r.material == mname})
        mat_fields = [
            _field("Thermal conductivity k", kv, unit="W/(m·K)", kind="number",
                   reason="Temperature-dependent or expression"),
            _field("Density ρ", rhov, unit="kg/m³", kind="number",
                   reason="Non-constant or unspecified"),
            _field("Specific heat c_p", cpv, unit="J/(kg·K)", kind="number",
                   reason="Non-constant or unspecified"),
            _field("Assigned parts", ", ".join(users) if users else "Unused"),
        ]
        if is_steady and (rhov is not None or cpv is not None):
            mat_fields.append(
                _field(
                    "Steady conduction note",
                    "Illustrative ρ and c_p are unused in steady conduction",
                )
            )
        objects.append({
            "id": f"material:{mname}",
            "id_kind": "derived",
            "group": "Materials",
            "name": mname,
            "kind": "Material",
            "subtitle": f"{kv:g} W/(m·K)" if kv is not None else "non-constant",
            "swatch_color": "#7a71ad",
            "status": "resolved",
            "meta": {
                "k_W_mK": kv,
                "rho_kg_m3": rhov,
                "cp_J_kgK": cpv,
                "steady_unused_rho_cp": is_steady,
            },
            "geometry_ref": None,
            "inspector": mat_fields,
        })

    # 7. Setup & Results
    depth_val = next(iter(depths)) if len(depths) == 1 else None
    uncov_count = len(cov.get("uncovered_exteriors", []))
    objects.append({
        "id": "setup:analysis",
        "id_kind": "derived",
        "group": "Setup",
        "name": "Analysis settings",
        "kind": "Settings",
        "subtitle": f"{model.solution.kind}, {model.analysis}",
        "swatch_color": "#658392",
        "status": "resolved",
        "geometry_ref": None,
        "inspector": [
            _field("Basis", model.analysis),
            _field("Solution type", model.solution.kind),
            _field(
                "Planar depth",
                round(depth_val * 1000.0, 6) if depth_val is not None else None,
                unit="mm",
                kind="number",
                reason="Axisymmetric or varies by region",
            ),
            _field("Target mesh size", model.mesh_settings.global_size * 1000.0, unit="mm",
                   kind="number"),
            _field("Internal units", "SI (m, K, W)"),
        ],
    })
    objects.append({
        "id": "setup:mesh",
        "id_kind": "derived",
        "group": "Setup",
        "name": "Mesh",
        "kind": "Mesh",
        "subtitle": "Unavailable",
        "swatch_color": "#658392",
        "status": "unavailable",
        "geometry_ref": None,
        "inspector": [
            _field("Mesh status", None, reason="No finite-element mesh is loaded in this view"),
            _field("Global target size", model.mesh_settings.global_size * 1000.0, unit="mm",
                   kind="number"),
            _field("Element shape", model.mesh_settings.element_shape),
            _field("Element order", model.mesh_settings.order, kind="number"),
        ],
    })
    err_count = sum(1 for i in audit_issues if i["severity"] == "error")
    warn_count = sum(1 for i in audit_issues if i["severity"] == "warning")
    objects.append({
        "id": "setup:checks",
        "id_kind": "derived",
        "group": "Setup",
        "name": "Model audit",
        "kind": "Validation",
        "subtitle": (
            f"{err_count} error{'' if err_count == 1 else 's'} · "
            f"{warn_count} warning{'' if warn_count == 1 else 's'}"
        ),
        "swatch_color": "#c4452b" if err_count else ("#d97706" if (warn_count or uncov_count)
                                                    else "#008577"),
        "status": "resolved",
        "geometry_ref": None,
        "inspector": [
            _field("Validation errors", err_count, kind="number"),
            _field("Validation warnings", warn_count, kind="number"),
            _field("Uncovered exterior segments", uncov_count, kind="number"),
            _field("Uncovered physical edges", len(uncovered_sides), kind="number"),
            _field(
                "Implicit zero-flux area",
                round(float(cov["global"].get("implicit_zero_flux_area_m2", 0.0)), 9),
                unit="m²",
                kind="number",
            ),
        ],
    })

    study_payload = _study_state(
        model,
        study_data,
        model_json,
        revision,
        audit_issues,
        contact_uid_by_name,
        has_stale_assignments=has_stale_assignments,
        uncovered_count=uncov_count,
        evidence_record=evidence_record,
    )
    runs = study_payload["runs"]
    current_complete = [
        r
        for r in runs
        if r.get("current") and r.get("variant") is None and r.get("state") == "complete"
        and r.get("verified", True)  # 3A.1 C4: editor studies need verified evidence
    ]
    variant_complete = [
        r
        for r in runs
        if r.get("current") and r.get("variant") is not None and r.get("state") == "complete"
    ]
    objects.append({
        "id": "results:summary",
        "id_kind": "derived",
        "group": "Results",
        "name": "FEM results",
        "kind": "Results",
        "subtitle": f"{len(current_complete)} current" if current_complete
        else (f"{len(variant_complete)} variant" if variant_complete
              else (f"{len(runs)} historical" if runs else "Unavailable")),
        "swatch_color": "#008577" if current_complete else "#658392",
        "status": "resolved" if current_complete else "unavailable",
        "geometry_ref": None,
        "inspector": [
            _field(
                "Current solved runs",
                len(current_complete) if current_complete else None,
                kind="number",
                reason=(
                    f"Baseline is unsolved ({len(variant_complete)} variant run(s) recorded)"
                    if variant_complete
                    else "No completed finite-element run exists for the current baseline revision"
                ),
            ),
            _field(
                "Field visualization",
                None,
                reason="Temperature contour rendering requires a loaded HDF5 result file",
            ),
        ],
    })

    # 2C.1: typed facts and relationships for read-only inspection, recorded now while the
    # typed model and the built topology are available (never re-derived from display data).
    inspection_facts = build_inspection_facts(
        model,
        built,
        geometry_facts=facts,
        coverage=cov,
        preview=lambda name: _safe_preview(model, built, name),
        object_status={str(o["id"]): str(o.get("status") or "") for o in objects},
    )

    active_bcs = sum(1 for bc in model.bcs if bc.active)
    suppressed_bcs = sum(1 for bc in model.bcs if not bc.active)
    phys_source_json = model_json if isinstance(model_json, dict) else to_json(model)
    phys_digest = physical_digest(phys_source_json)
    study_id_val = (
        str(study_data.get("study_id"))
        if isinstance(study_data, dict) and study_data.get("study_id")
        else None
    )
    return {
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "read_only": True,
            "exported_at": now(),
            "source": source or {"kind": "model", "label": model.name},
            "model_name": model.name,
            "model_id": getattr(model, "uid", None) or f"model-{phys_digest[:12]}",
            "study_id": study_id_val,
            "physical_digest": phys_digest,
            "physical_digest_algorithm": "sha256-canonical-physical-view/1",
            "analysis": model.analysis,
            "depth_m": depth_val,
            "solution_kind": model.solution.kind,
            "internal_units": "SI (m, K, W)",
            "display_temperature_unit": model.display_units.temperature,
            "counts": {
                "parts": len(model.parts),
                "contacts": len(model.contacts),
                "bcs": len(model.bcs),
                "active_bcs": active_bcs,
                "suppressed_bcs": suppressed_bcs,
                "uncovered_exteriors": uncov_count,
                "uncovered_edge_groups": len(uncovered_sides),
            },
        },
        "geometry": {
            "build_id": built.build_id,
            "serial": built.serial,
            "bbox_m": geo_bbox,
            "surfaces": surfaces_geo,
            "curves": curves_geo,
        },
        "objects": objects,
        "entity_map": {
            "build_id": built.build_id,
            "surfaces": surface_entity_map,
            "curves": curve_entity_map,
        },
        "study": study_payload,
        "summary": summary,
        "inspection": inspection_facts,
    }


def export_sample_snapshot(sample_key: str = "wall") -> dict[str, Any]:
    """Build a fresh real ThermalFEA sample in a temporary study and return its snapshot."""
    if sample_key not in SAMPLES:
        names = ", ".join(sorted(SAMPLES))
        raise ValueError(f"unknown sample {sample_key!r}; expected one of: {names}")
    with tempfile.TemporaryDirectory(prefix="thermalfea_wb_") as td:
        st = open_study(
            Path(td) / f"{sample_key}.tfstudy",
            create=True,
            title=SAMPLES[sample_key]["label"],
        )
        try:
            build_sample(st, sample_key)
            model, _rev = st.session.snapshot()
            built = st.session.built(model)
            return build_workbench_snapshot(
                model,
                built,
                study=st,
                source={
                    "kind": "sample",
                    "sample_key": sample_key,
                    "label": SAMPLES[sample_key]["label"],
                    "description": SAMPLES[sample_key]["description"],
                },
            )
        finally:
            st.close()


def export_model_file_snapshot(path: str | Path) -> dict[str, Any]:
    """Load a ``.tfea`` file, build real geometry via Gmsh, and export its snapshot."""
    p = Path(path).resolve()
    model = api.load(p)
    built = api.build(model)
    return build_workbench_snapshot(
        model,
        built,
        study=None,
        source={"kind": "tfea", "label": p.name, "path": str(p)},
    )


def export_study_snapshot(path: str | Path) -> dict[str, Any]:
    """Read an existing ``.tfstudy`` folder strictly read-only without mutating it (WB-01)."""
    p = Path(path).resolve()
    model, model_json, study_data, revision = _read_study_readonly(p)
    built = api.build(model)
    from .record import StudyRecord

    return build_workbench_snapshot(
        model,
        built,
        study_data=study_data,
        model_json=model_json,
        revision=revision,
        # read-only view of the same folder: results are opened for reading only
        evidence_record=StudyRecord(p, study_data),
        source={"kind": "tfstudy", "label": p.name, "path": str(p)},
    )


class _ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True


_MAX_LIVE_POST_BYTES = 16 * 1024
_MAX_SUITE_POST_BYTES = 512 * 1024  # suite save only (up to 200 prompts x 2,000 chars)


def create_workbench_server(
    snapshot_loader: Callable[[str | None], dict[str, Any]],
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    web_dir: Path | None = None,
    available_samples: list[dict[str, str]] | None = None,
    default_sample: str | None = None,
    live_config: OpenRouterConfig | None = None,
    live_transport: HttpTransport | None = None,
    profile_store_path: Path | None = None,
    runner_output_root: Path | None = None,
    suite_store_path: Path | None = None,
    catalog_fetcher: Callable[[], list[dict[str, str]]] | None | str = "default",
    studies_root: Path | None = None,
    read_only_label: str | None = None,
    live_timeout_s: float = DEFAULT_TIMEOUT_S,
) -> _ReusableTCPServer:
    """Create a localhost-only stdlib HTTP server for ``web/workbench`` and Workbench APIs.

    ``runner_output_root`` (default: the user config folder) holds Investigation Runner
    folders; it must lie outside the static web directory. ``catalog_fetcher`` defaults to
    the real OpenRouter catalog lookup for live configurations and to none (offline) for the
    simulated fixture; pass a callable or None to override. ``studies_root`` (default: the
    user config folder) is the only place where the 3A editor creates writable studies.
    ``read_only_label`` names the model or study given at launch (a file name, never a path).
    """
    static_root = (web_dir or _repo_web_dir()).resolve()
    samples_payload = available_samples or []
    sample_keys = {s.get("key") for s in samples_payload if s.get("key")}
    effective_default = (
        default_sample if (default_sample in sample_keys)
        else (samples_payload[0]["key"] if samples_payload else None)
    )
    build_lock = threading.Lock()
    csrf_token = secrets.token_urlsafe(24)
    snapshot_cache = SnapshotCache()
    live_controller = LiveWorkbenchController(
        live_config if live_config is not None else load_openrouter_config(),
        snapshot_cache,
        transport=live_transport if live_transport is not None else stdlib_https_transport,
        profile_store_path=profile_store_path,
        timeout_s=live_timeout_s,
    )

    # Built-in samples are immutable: build each once per server process and reuse it, so
    # object IDs (which suite references bind to) stay stable across page reloads, and no
    # concurrent geometry rebuilds happen (2C.0.4). Imported files are always re-read.
    sample_memo: dict[str, dict[str, Any]] = {}

    def _load_snapshot(sample_q: str | None) -> dict[str, Any]:
        with build_lock:
            memo = sample_memo.get(sample_q or "")
            if memo is not None:
                return memo
            snap = snapshot_loader(sample_q)
            src = (snap.get("meta") or {}).get("source") or {}
            if src.get("kind") == "sample":
                sample_memo[sample_q or ""] = snap
                sample_memo.setdefault(str(src.get("sample_key") or ""), snap)
            return snap

    def _runner_snapshot(sample_key: str) -> dict[str, Any]:
        """The process-wide built snapshot of a built-in sample (built once, reused)."""
        with build_lock:
            memo = sample_memo.get(sample_key)
            if memo is not None:
                return memo
            snap = export_sample_snapshot(sample_key)
            sample_memo[sample_key] = snap
        snapshot_cache.put(snap)
        return snap

    runner = RunnerService(
        manual=live_controller,
        suite_store=SuiteStore(suite_store_path),
        profile_store=live_controller.profile_store,
        output_root=runner_output_root or default_runner_output_root(),
        snapshot_provider=_runner_snapshot,
        transport=live_controller.transport,
        timeout_s=live_controller.timeout_s,
        static_root=static_root,
        catalog_fetcher=(
            (None if live_controller.config.is_fixture else fetch_openrouter_catalog)
            if catalog_fetcher == "default"
            else catalog_fetcher
        ),
    )
    runner_routes: dict[str, Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]] = {
        "/api/live/runner/suites": lambda b: runner.list_suites(),
        "/api/live/runner/suites/save": runner.save_suite,
        "/api/live/runner/suites/duplicate": runner.duplicate_suite,
        "/api/live/runner/plan": runner.make_plan,
        "/api/live/runner/start": runner.start,
        "/api/live/runner/status": runner.status,
        "/api/live/runner/stop": runner.stop,
        "/api/live/runner/events": runner.run_events,
        "/api/live/runner/record": runner.record,
        "/api/live/runner/agents": runner.agents_list,
        "/api/live/runner/agents/preview": runner.agents_preview,
        "/api/live/runner/agents/add": runner.agents_add,
        "/api/live/runner/agents/edit": runner.agents_edit,
        "/api/live/runner/agents/remove": runner.agents_remove,
        "/api/live/runner/agents/restore": runner.agents_restore,
        "/api/live/runner/catalog": runner.catalog,
        "/api/live/inspect": live_controller.inspect_local,
        "/api/live/requests": live_controller.request_records,
        "/api/live/evidence/select": live_controller.select_evidence,
        "/api/live/share/preview": live_controller.share_preview,
        "/api/live/share/approve": live_controller.share_approve,
        "/api/live/share/decline": live_controller.share_decline,
    }
    # 3A: writable local studies created by the editor (the one exception to read-only).
    study_service = WritableStudyService(
        studies_root or default_studies_root(), build_lock=build_lock,
        snapshot_builder=lambda m, b, src: build_workbench_snapshot(m, b, source=src),
        proposal_lookup=live_controller.proposal_record,
        decision_sink=live_controller.record_proposal_decision,
        source_factory=live_controller.engineering_handle,
        proposal_authority=live_controller.proposal_authority,
        require_freshness=True,  # browser writes carry draft_seq and the displayed definition
    )
    study_service.read_only_sources = (
        [{"kind": "file", "label": read_only_label, "href": "/"}] if read_only_label else
        [{"kind": "example", "label": f"{x.get('label') or x['key']} example",
          "href": f"/?sample={urllib.parse.quote(str(x['key']))}"}
         for x in samples_payload if x.get("key")])
    runner_routes.update(study_service.routes())
    live_controller.set_engineering_guard(study_service.scope_problem)
    live_controller.set_engineering_operations(study_service.assistant_operation)
    live_controller.set_study_records(study_service.assistant_record, study_service.shared_plan)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            log.debug("workbench http: " + format, *args)

        def _expected_hosts(self) -> set[str]:
            actual_port = int(self.server.server_address[1])
            return {f"127.0.0.1:{actual_port}", f"localhost:{actual_port}"}

        def _expected_origins(self) -> set[str]:
            return {f"http://{h}" for h in self._expected_hosts()}

        def _check_same_origin(self, *, require_token: bool) -> tuple[bool, int, str]:
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            if host_hdr not in self._expected_hosts():
                return False, 403, "Rejected request with unexpected Host header."

            origin_hdr = (self.headers.get("Origin") or "").strip().lower()
            if origin_hdr and origin_hdr not in self._expected_origins():
                return False, 403, "Rejected cross-origin request."

            fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if fetch_site and fetch_site not in ("same-origin", "none"):
                return False, 403, "Rejected cross-site request."

            if require_token:
                supplied = (self.headers.get("X-ThermalFEA-Token") or "").strip()
                if not supplied or not secrets.compare_digest(supplied, csrf_token):
                    return False, 403, "Missing or invalid X-ThermalFEA-Token header."
            return True, 200, ""

        def _read_json_body(
            self, max_bytes: int = _MAX_LIVE_POST_BYTES
        ) -> tuple[dict[str, Any] | None, int, str]:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return None, 415, "Content-Type must be application/json."
            raw_len = self.headers.get("Content-Length")
            if raw_len is None:
                return None, 411, "Content-Length header is required."
            try:
                length = int(raw_len)
            except ValueError:
                return None, 400, "Invalid Content-Length header."
            if length < 0 or length > max_bytes:
                return None, 413, f"Request body exceeds {max_bytes} bytes."
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                obj = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001
                return None, 400, "Request body must be valid UTF-8 JSON."
            if not isinstance(obj, dict):
                return None, 400, "JSON request body must be an object."
            return obj, 200, ""

        def _drain_small_body(self) -> None:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None:
                return
            try:
                length = int(raw_len)
            except ValueError:
                return
            if 0 < length <= 64 * 1024:
                try:
                    self.rfile.read(length)
                except Exception:  # noqa: BLE001
                    pass

        def _send_bytes(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            # Chunk writes at 16 KiB to avoid Windows loopback stalls on single >64 KiB sends.
            view = memoryview(body)
            for offset in range(0, len(view), 16384):
                self.wfile.write(view[offset : offset + 16384])
            self.wfile.flush()

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
            self._send_bytes(code, raw, "application/json; charset=utf-8")

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            route = parsed.path
            if route == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if route == "/api/snapshot":
                qs = urllib.parse.parse_qs(parsed.query)
                sample_q = qs.get("sample", [None])[0]
                try:
                    snap = _load_snapshot(sample_q)
                    handle = snapshot_cache.put(snap)
                    out_snap = dict(snap)
                    out_meta = dict(snap.get("meta") or {})
                    out_meta["snapshot_handle"] = handle
                    out_snap["meta"] = out_meta
                    self._send_json(200, out_snap)
                except Exception as exc:  # noqa: BLE001
                    log.exception("failed to build workbench snapshot")
                    self._send_json(500, {"error": str(exc)})
                return
            if route == "/api/samples":
                self._send_json(
                    200,
                    {"samples": samples_payload, "default_sample": effective_default},
                )
                return
            if route == "/api/live/status":
                ok, code, msg = self._check_same_origin(require_token=False)
                if not ok:
                    self._send_json(code, {"error": msg})
                    return
                self._send_json(200, live_controller.status_payload(csrf_token))
                return
            rel = "index.html" if route in ("", "/") else route.lstrip("/")
            target = (static_root / rel).resolve()
            # WB-29: component-aware containment (a sibling such as web/workbench-old must
            # not pass a string-prefix test); only regular files inside the root are served.
            if not target.is_relative_to(static_root) or not target.is_file():
                self._send_json(404, {"error": f"not found: {route}"})
                return
            ctype, _ = mimetypes.guess_type(str(target))
            if target.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            elif target.suffix == ".css":
                ctype = "text/css; charset=utf-8"
            elif target.suffix == ".html":
                ctype = "text/html; charset=utf-8"
            elif target.suffix == ".mjs":
                ctype = "application/javascript; charset=utf-8"
            elif target.suffix in (".woff2", ".woff", ".ttf"):
                # Local vendored math fonts (WB-26); explicit types independent of the OS
                # registry so offline loading behaves the same on every platform.
                ctype = {".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf"}[
                    target.suffix
                ]
            self._send_bytes(200, target.read_bytes(), ctype or "application/octet-stream")

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            route = parsed.path
            if not (route.startswith("/api/live/") or route.startswith("/api/study/")):
                self._drain_small_body()
                self._send_json(404, {"error": f"not found: {route}"})
                return
            ok, code, msg = self._check_same_origin(require_token=True)
            if not ok:
                self._drain_small_body()
                self._send_json(code, {"error_code": "forbidden", "error": msg})
                return
            body, bcode, bmsg = self._read_json_body(
                _MAX_SUITE_POST_BYTES
                if route == "/api/live/runner/suites/save"
                else MAX_UPLOAD_BODY if route == "/api/study/files/upload"
                else MAX_EDIT_BODY if route.startswith("/api/study/")
                else _MAX_LIVE_POST_BYTES
            )
            if body is None:
                self._drain_small_body()
                self._send_json(bcode, {"error_code": "invalid_body", "error": bmsg})
                return

            if route in runner_routes:
                status_code, payload = runner_routes[route](body)
                self._send_json(status_code, payload)
                return
            if route == "/api/live/runner/download":
                status_code, data, fname = runner.download(body)
                if status_code != 200:
                    self._send_json(status_code, data)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                view = memoryview(data)
                for offset in range(0, len(view), 16384):
                    self.wfile.write(view[offset : offset + 16384])
                self.wfile.flush()
                return

            if route == "/api/live/authorize":
                consent = body.get("engineering_consent")
                status_code, payload = live_controller.authorize(
                    str(body.get("snapshot_handle") or ""),
                    consent if isinstance(consent, dict) else None,
                )
                self._send_json(status_code, payload)
                return
            if route == "/api/live/revoke":
                cid = body.get("conversation_id")
                status_code, payload = live_controller.revoke(
                    str(cid) if isinstance(cid, str) and cid.strip() else None,
                )
                self._send_json(status_code, payload)
                return
            if route == "/api/live/stop":
                rid = body.get("request_id")
                status_code, payload = live_controller.stop(
                    str(rid) if isinstance(rid, str) and rid.strip() else None,
                )
                self._send_json(status_code, payload)
                return
            if route == "/api/live/offline":
                status_code, payload = live_controller.go_offline()
                self._send_json(status_code, payload)
                return
            if route == "/api/live/reconcile":
                status_code, payload = live_controller.reconcile_unknown_charge()
                self._send_json(status_code, payload)
                return
            if route == "/api/live/ask":
                attached = body.get("attached_object_id")
                attached_ids = body.get("attached_object_ids")
                att_id = (
                    attached if ("attached_object_id" in body and attached is not None) else None
                )
                att_ids = (
                    attached_ids
                    if ("attached_object_ids" in body and attached_ids is not None)
                    else None
                )
                status_code, payload = live_controller.ask(
                    conversation_id=str(body.get("conversation_id") or ""),
                    snapshot_handle=str(body.get("snapshot_handle") or ""),
                    request_id=str(body.get("request_id") or ""),
                    question=str(body.get("question") or ""),
                    attached_object_id=att_id,
                    attached_object_ids=att_ids,
                )
                self._send_json(status_code, payload)
                return
            if route == "/api/live/events":
                rid = body.get("request_id")
                after_seq = body.get("after_seq", 0)
                status_code, payload = live_controller.get_events(
                    conversation_id=str(body.get("conversation_id") or ""),
                    request_id=str(rid).strip() if isinstance(rid, str) and rid.strip() else None,
                    after_seq=after_seq,
                    since_token=(
                        str(body.get("since_token"))[:64]
                        if isinstance(body.get("since_token"), str)
                        else None
                    ),
                )
                self._send_json(status_code, payload)
                return
            if route == "/api/live/context_preview":
                cid = body.get("conversation_id")
                cid_opt = str(cid).strip() if isinstance(cid, str) and cid.strip() else None
                status_code, payload = live_controller.preview_context(
                    conversation_id=cid_opt,
                    snapshot_handle=str(body.get("snapshot_handle") or ""),
                    question=str(body.get("question") or ""),
                    attached_object_ids=body.get("attached_object_ids"),
                )
                self._send_json(status_code, payload)
                return
            if route == "/api/live/profiles/list":
                status_code, payload = live_controller.list_profiles()
                self._send_json(status_code, payload)
                return
            if route == "/api/live/profiles/save":
                status_code, payload = live_controller.save_profile(body)
                self._send_json(status_code, payload)
                return
            if route == "/api/live/profiles/apply":
                pid = body.get("profile_id")
                pid_opt = str(pid).strip() if isinstance(pid, str) and pid.strip() else None
                cid = body.get("conversation_id")
                exp_v = body.get("expected_active_version")
                exp_opt = (
                    int(exp_v)
                    if isinstance(exp_v, int) and not isinstance(exp_v, bool)
                    else None
                )
                exp_rev = body.get("expected_profile_revision")
                exp_fp = body.get("expected_settings_fingerprint")
                if pid_opt is not None:
                    if (
                        isinstance(exp_rev, bool)
                        or not isinstance(exp_rev, int)
                        or exp_rev < 1
                        or not isinstance(exp_fp, str)
                        or not exp_fp.strip()
                    ):
                        self._send_json(
                            400,
                            {
                                "error_code": "missing_review_binding",
                                "error": (
                                    "Activating a saved profile requires "
                                    "expected_profile_revision and expected_settings_fingerprint "
                                    "from the reviewed configuration. Refresh and review again."
                                ),
                            },
                        )
                        return
                cid_opt = str(cid).strip() if isinstance(cid, str) and cid.strip() else None
                status_code, payload = live_controller.apply_profile(
                    profile_id=pid_opt,
                    expected_profile_revision=exp_rev if pid_opt is not None else None,
                    expected_settings_fingerprint=(
                        exp_fp.strip() if isinstance(exp_fp, str) and exp_fp.strip() else None
                    ),
                    ad_hoc_settings=body.get("ad_hoc_settings"),
                    ad_hoc_name=body.get("ad_hoc_name"),
                    clear_conversation=body.get("clear_conversation", False),
                    expected_active_version=exp_opt,
                    conversation_id=cid_opt,
                )
                self._send_json(status_code, payload)
                return
            if route == "/api/live/clear":
                cid = body.get("conversation_id")
                cid_opt = str(cid).strip() if isinstance(cid, str) and cid.strip() else None
                status_code, payload = live_controller.clear_conversation(
                    conversation_id=cid_opt,
                )
                self._send_json(status_code, payload)
                return
            if route == "/api/live/export":
                cid = body.get("conversation_id")
                cid_opt = str(cid).strip() if isinstance(cid, str) and cid.strip() else None
                status_code, payload = live_controller.export_investigation(
                    conversation_id=cid_opt,
                    fmt=str(body.get("format") or "json"),
                    display_temp_unit=str(body.get("display_temp_unit") or "K"),
                )
                self._send_json(status_code, payload)
                return
            self._send_json(404, {"error": f"not found: {route}"})

    server = _ReusableTCPServer((host, port), Handler)
    server.csrf_token = csrf_token  # type: ignore[attr-defined]
    server.live_controller = live_controller  # type: ignore[attr-defined]
    server.runner = runner  # type: ignore[attr-defined]  # test seam (WB-46 browser checks)
    server.study_service = study_service  # type: ignore[attr-defined]  # 3A seam
    return server


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: export a Workbench JSON snapshot and/or serve the read-only viewer."""
    parser = argparse.ArgumentParser(
        prog="python -m thermalfea.study.workbench",
        description="Export a ThermalFEA Workbench snapshot and/or serve the read-only viewer.",
    )
    src = parser.add_mutually_exclusive_group()
    src.add_argument(
        "--sample",
        choices=sorted(SAMPLES),
        default="wall",
        help="Built-in real ThermalFEA sample model (default: wall).",
    )
    src.add_argument("--model", help="Path to a .tfea model file.")
    src.add_argument("--study", help="Path to an existing .tfstudy folder.")
    parser.add_argument("--out", help="Write the exported JSON snapshot to this file path.")
    parser.add_argument("--serve", action="store_true", help="Serve the Workbench on 127.0.0.1.")
    parser.add_argument("--port", type=int, default=8765, help="Localhost port (default: 8765).")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open the browser.")
    parser.add_argument(
        "--live-fixture",
        action="store_true",
        help="Offline test harness: use a simulated OpenRouter transport (no network or API key).",
    )
    parser.add_argument(
        "--runner-output-root",
        help="Folder for Investigation Runner output (default: user config folder).",
    )
    parser.add_argument(
        "--studies-root",
        help="Folder where the 3A editor creates writable local studies (default: user "
             "config folder). Imported models and studies always stay read-only.",
    )
    parser.add_argument(
        "--studies",
        action="store_true",
        help="Print and open the local studies page (study.html) instead of the read-only "
             "viewer.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Use OpenRouter with OPENROUTER_API_KEY. Nothing is sent until you apply a "
             "profile, give consent and ask a question.",
    )
    parser.add_argument(
        "--live-budget",
        metavar="FOLDER",
        help="With --live: enforce the ceiling of this budget folder (see "
             "thermalfea.study.workbench_spend).",
    )
    args = parser.parse_args(argv)
    if args.live and args.live_fixture:
        parser.error("choose --live or --live-fixture, not both")
    if args.live_budget and not args.live:
        parser.error("--live-budget needs --live")

    is_sample_mode = not (args.model or args.study)

    def _load(sample_override: str | None = None) -> dict[str, Any]:
        if args.model:
            return export_model_file_snapshot(args.model)
        if args.study:
            return export_study_snapshot(args.study)
        key = sample_override if sample_override in SAMPLES else args.sample
        return export_sample_snapshot(key)

    if args.out:
        snap = _load()
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(snap, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        sys.stdout.write(f"Exported {SCHEMA_VERSION} snapshot to {out_path}\n")
        if not args.serve:
            return 0

    if args.serve or not args.out:
        sample_list = (
            [{"key": k, "label": v["label"], "description": v["description"]}
             for k, v in SAMPLES.items()]
            if is_sample_mode
            else []
        )
        # the study page's offline assistant has the limits of a profile made in the page
        live_cfg = make_offline_fixture_config(
            max_provider_calls_per_ask=20, max_tool_calls_per_ask=50) if (
                args.live_fixture) else None
        live_tr = make_offline_fixture_transport() if args.live_fixture else None
        guard = None
        if args.live:
            live_cfg = load_openrouter_config()
            if not live_cfg.api_key:
                parser.error("--live needs OPENROUTER_API_KEY in this process environment")
            if args.live_budget:
                try:
                    guard = SpendGuard(SpendLedger(args.live_budget))
                except SpendError as exc:
                    parser.error(str(exc))
                live_tr = guard
                live_cfg = dataclasses.replace(live_cfg, request_options=guard.request_options)
        server = create_workbench_server(
            _load,
            host="127.0.0.1",
            port=args.port,
            available_samples=sample_list,
            default_sample=args.sample if is_sample_mode else None,
            live_config=live_cfg,
            live_transport=live_tr,
            runner_output_root=Path(args.runner_output_root) if args.runner_output_root else None,
            studies_root=Path(args.studies_root) if args.studies_root else None,
            read_only_label=None if is_sample_mode else Path(args.model or args.study).name,
            live_timeout_s=LIVE_TIMEOUT_S if args.live else DEFAULT_TIMEOUT_S,
        )
        host, port = server.server_address[:2]
        url = (
            f"http://{host}:{port}/?sample={urllib.parse.quote(args.sample)}"
            if is_sample_mode
            else f"http://{host}:{port}/"
        )
        if args.studies:
            url = f"http://{host}:{port}/study.html"
        mode_note = (
            "read-only + OFFLINE LIVE TEST FIXTURE (no network)"
            if args.live_fixture
            else ("LIVE OpenRouter" + (", enforced budget" if guard else "")) if args.live
            else "read-only"
        )
        sys.stdout.write(f"ThermalFEA Workbench ({mode_note}) serving at {url}\n")
        sys.stdout.write("New local studies (3A editor) are created in: "
                         f"{server.study_service.root}\n")
        sys.stdout.write("Press Ctrl+C to stop.\n")
        sys.stdout.flush()
        if not args.no_open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.study_service.shutdown()  # release every study writer lock
            server.server_close()
            if guard is not None:
                guard.ledger.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
