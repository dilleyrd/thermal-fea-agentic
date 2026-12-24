"""Canonical JSON and Markdown investigation export (``thermalfea-investigation/1``, 2C.0).

Exports one server-owned conversation snapshot for offline developer inspection and
experiment reconstruction (AD-08, AD-13, C15). Never executes tools, never contacts
providers, never includes cleared conversations, and never includes credentials,
hidden system prompt bodies, private reasoning, or transient access handles.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.metadata
import math
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .openrouter_adapter import MODEL_IDENTITY_STATUSES, classify_model_identity
from .revision_label import rev_name
from .workbench_analytical import build_tool_catalog_snapshot
from .workbench_intent import INTENT_BASES, INTENT_VALUES, NEXT_ACTIONS, SIGNAL_STATUSES
from .workbench_profiles import (
    ProfileValidationError,
    settings_fingerprint,
    validate_profile_settings,
)
from .workbench_trace import EVENT_SCHEMA, redact_text, utc_now_iso

EXPORT_SCHEMA = "thermalfea-investigation/1"
REDACTION_POLICY_VERSION = "workbench-redaction/1"
INSTRUCTION_VERSION = "workbench-wall-system/2c02"
INSTRUCTION_TEMPLATE_ID = "thermalfea.study.workbench_live.WALL_SYSTEM_PROMPT"

REQUIRED_TOP_LEVEL_SECTIONS: tuple[str, ...] = (
    "schema",
    "export",
    "environment",
    "source",
    "profiles",
    "transitions",
    "instructions",
    "tool_catalogs",
    "questions",
    "evidence",
    "usage",
    "authority",
    "availability",
    "redactions",
    "limitations",
)


def _pkg_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except Exception:  # noqa: BLE001
        return None


_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _git_metadata(repo_root: Path | None = None) -> tuple[str | None, bool | None]:
    """Return ``(git_sha, git_dirty)`` for the checkout this module was loaded from.

    WB-39: the revision comes from the actual source checkout (located from this file, not
    the launch directory). It is reported only when Git is available, the checkout's
    top level is that same folder and the SHA is well formed; otherwise ``(None, None)``
    (explicitly unknown, never fabricated). No path is returned or logged.
    """
    root = repo_root if repo_root is not None else Path(__file__).resolve().parents[3]
    if not (root / ".git").exists():
        return None, None

    git_exe = shutil.which("git")
    if git_exe is None:
        return None, None

    def _git(*args: str, timeout: float = 10.0) -> str:
        return subprocess.check_output(
            [git_exe, *args], cwd=str(root), stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, timeout=timeout, text=True,
        ).strip()

    try:
        top = _git("rev-parse", "--show-toplevel")
        if not top or Path(top).resolve() != root.resolve():
            return None, None
        sha = _git("rev-parse", "HEAD").lower()
        if not _SHA_RE.match(sha):
            return None, None
    except Exception:  # noqa: BLE001 (git missing, timeout, not a repository)
        return None, None
    try:
        # 2C.2A: the commit is known even when the (slower) working-tree scan is not;
        # an undeterminable dirty state is reported as None, never as clean.
        porcelain = _git("status", "--porcelain", timeout=10.0)
        return sha, bool(porcelain)
    except Exception:  # noqa: BLE001
        return sha, None


def _usd_decimal(val: float | None) -> str | None:
    if val is None:
        return None
    return f"{float(val):.6f}"


def _sanitize_export_obj(obj: Any, api_key: str | None) -> Any:
    """Recursively redact secrets across all strings in an export document."""
    if isinstance(obj, str):
        return redact_text(obj, api_key=api_key)
    if isinstance(obj, list):
        return [_sanitize_export_obj(v, api_key) for v in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_export_obj(v, api_key) for k, v in obj.items()}
    return obj


def build_investigation_export(
    *,
    export_id: str,
    conversation_id: str,
    mode: str,
    is_simulated: bool,
    source_snapshot: dict[str, Any],
    used_profiles: list[dict[str, Any]],
    transitions: list[dict[str, Any]],
    questions_data: list[dict[str, Any]],
    evidence_records: list[dict[str, Any]],
    usage_data: dict[str, Any],
    authority_data: dict[str, Any],
    system_prompt_text: str,
    display_temp_unit: str = "K",
    api_key: str | None = None,
    tool_catalog: dict[str, Any] | None = None,
    instruction_template_id: str | None = None,
    instruction_version: str | None = None,
    source_override: dict[str, Any] | None = None,
    extra_sections: dict[str, Any] | None = None,
    extra_limitations: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble a complete, sanitized ``thermalfea-investigation/1`` JSON document.

    2C.1 additive options for imported sources: the conversation's own ``tool_catalog``
    and instruction identity, a projection-only ``source_override`` (no file name or path),
    and ``extra_sections`` such as ``sharing`` and ``inspections``.
    """
    exported_at = utc_now_iso()
    app_version = _pkg_version("thermalfea") or "0.1.0"
    git_sha, git_dirty = _git_metadata()
    prompt_sha256 = hashlib.sha256(system_prompt_text.encode("utf-8")).hexdigest()
    catalog = tool_catalog if tool_catalog is not None else build_tool_catalog_snapshot()
    template_id = instruction_template_id or INSTRUCTION_TEMPLATE_ID
    instr_version = instruction_version or INSTRUCTION_VERSION

    meta = source_snapshot.get("meta") or {}
    src = meta.get("source") or {}
    study = source_snapshot.get("study") or {}
    geom = source_snapshot.get("geometry") or {}
    sample_key = str(src.get("sample_key") or "")
    source_kind = str(src.get("kind") or "sample")
    source_identity = (
        f"builtin-sample:{sample_key}" if source_kind == "sample" and sample_key
        else str(src.get("label") or meta.get("model_name") or "unknown")
    )

    availability: list[dict[str, str]] = []
    if git_sha is None:
        availability.append({
            "path": "export.git_sha",
            "reason": "Git repository metadata unavailable in current runtime environment.",
        })
    if meta.get("physical_digest") is None:
        availability.append({
            "path": "source.physical_digest",
            "reason": "Snapshot did not include a precomputed physical digest.",
        })
    if meta.get("study_id") is None and source_override is None:
        availability.append({
            "path": "source.study_id",
            "reason": "Source was loaded without a persistent study identifier.",
        })

    cutoff_by_q: dict[str, int] = {}
    any_incomplete = False
    changed_providers: list[dict[str, Any]] = []
    unreported_model_calls = 0
    questions_out: list[dict[str, Any]] = []
    for q in questions_data:
        qid = str(q["question_id"])
        evs = q.get("events") or []
        last_seq = int(evs[-1]["seq"]) if evs else 0
        cutoff_by_q[qid] = last_seq
        q_incomplete = bool(q.get("incomplete")) or (
            str(q.get("status") or "") not in ("answer_ready", "clarification_needed")
        )
        if q_incomplete:
            any_incomplete = True
            availability.append({
                "path": f"questions[{qid}].events",
                "reason": (
                    f"Question {qid} ended in status={q.get('status')!r} "
                    f"(cutoff seq={last_seq}); stream may be incomplete."
                ),
            })
        for inv in q.get("invocations") or []:
            inv_i = inv.get("invocation_index")
            req_m = str(inv.get("requested_model") or "")
            rep_m = (
                inv.get("provider_reported_model")
                if "provider_reported_model" in inv
                else inv.get("actual_model")
            )
            id_status = inv.get("model_identity_status") or classify_model_identity(req_m, rep_m)
            if inv.get("model_mismatch") or id_status == "mismatch":
                changed_providers.append({
                    "question_id": qid,
                    "invocation_index": inv_i,
                    "requested_model": req_m,
                    "provider_reported_model": rep_m,
                    "actual_model": rep_m,
                })
            if rep_m is None or id_status == "unreported":
                unreported_model_calls += 1
                availability.append({
                    "path": f"questions[{qid}].invocations[{inv_i}].provider_reported_model",
                    "reason": (
                        "Provider response omitted or returned unusable model metadata; "
                        "requested model was not confirmed by provider."
                    ),
                })
            if inv.get("cost_usd") is None:
                availability.append({
                    "path": f"questions[{qid}].invocations[{inv_i}].cost_usd",
                    "reason": "Provider response omitted usage.cost.",
                })
            if inv.get("upstream_provider") is None:
                availability.append({
                    "path": f"questions[{qid}].invocations[{inv_i}].upstream_provider",
                    "reason": "Gateway response did not report an upstream provider name.",
                })
        questions_out.append(q)

    reconstruction_instructions = (
        f"Checkout git revision {git_sha or '<unknown>'} and build sample {sample_key!r} via "
        f"`python -m thermalfea.study.workbench --sample {sample_key}`."
        if source_kind == "sample" and sample_key
        else "Supply the matching authorized engineering file matching source.physical_digest."
    )

    limitations = [
        "Observational export only: opening this file never executes tools, changes models, "
        "or grants consent/authority.",
        "Remote LLM outputs, hidden vendor model weights/versions, upstream OpenRouter routing, "
        "and exact billed USD charges are inherently non-deterministic and may not be "
        "reproducible.",
        "Provider-reported model identifiers reflect gateway metadata and do not constitute "
        "independent proof of which physical model implementation executed a request.",
        "ThermalFEA Workbench 2C.0 analytical calculations use 1D steady series conduction and "
        "do not represent finite-element (FEM) solutions.",
        "Input context category token counts are UTF-8 byte-proportional largest-remainder "
        "allocations of reported prompt tokens, not independent vendor tokenization.",
    ]
    if unreported_model_calls > 0:
        limitations.append(
            f"Provider-reported model identity was absent or malformed on {unreported_model_calls} "
            "invocation(s); requested model identifiers were preserved without fabricating "
            "provider confirmation."
        )
    if any_incomplete:
        limitations.append(
            "One or more questions were in progress, stopped, truncated, or failed at export "
            "cutoff; post-cutoff accounting adjustments belong to a subsequent export."
        )

    doc: dict[str, Any] = {
        "schema": EXPORT_SCHEMA,
        "export": {
            "schema": EXPORT_SCHEMA,
            "export_id": export_id,
            "exported_at_utc": exported_at,
            "app_version": app_version,
            "git_sha": git_sha,
            "git_dirty": git_dirty,
            "execution_schema_version": EVENT_SCHEMA,
            "mode": mode,
            "is_simulated": bool(is_simulated),
            "conversation_id": conversation_id,
            "cutoff_sequences_by_question": cutoff_by_q,
            "complete": not any_incomplete,
            "redaction_policy_version": REDACTION_POLICY_VERSION,
        },
        "environment": {
            "os_family": platform.system() or "unknown",
            "python_version": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "app_version": app_version,
            "packages": {
                "numpy": _pkg_version("numpy"),
                "scipy": _pkg_version("scipy"),
                "gmsh": _pkg_version("gmsh"),
                "PySide6": _pkg_version("PySide6"),
                "matplotlib": _pkg_version("matplotlib"),
            },
            "solver_backend": "workbench_1d_analytical_only (no FEM dispatched)",
            "geometry_backend": f"gmsh {_pkg_version('gmsh') or 'unknown'}",
            "numerical_settings": {
                "conduction_model": "1d_steady_series_resistance",
                "min_conductance_W_m2K": 1e-3,
                "max_conductance_W_m2K": 1e6,
            },
            "unit_conventions": {
                "internal": "SI (m, K, W)",
                "temperature_differences": "K",
            },
            "display_preferences": {
                "temperature_unit": display_temp_unit,
            },
        },
        "source": {
            "source_kind": source_kind,
            "sample_key": sample_key or None,
            "source_identity": source_identity,
            "model_name": meta.get("model_name"),
            "model_id": meta.get("model_id"),
            "study_id": meta.get("study_id"),
            "revision": study.get("revision"),
            "physical_digest": meta.get("physical_digest"),
            "physical_digest_algorithm": meta.get("physical_digest_algorithm")
            or "sha256-canonical-physical-view/1",
            "variant": sample_key or None,
            "analysis_basis": {
                "analysis": meta.get("analysis"),
                "solution_kind": meta.get("solution_kind"),
                "depth_m": meta.get("depth_m"),
            },
            "snapshot_schema": meta.get("schema_version"),
            "geometry_build_id": geom.get("build_id"),
            "reconstruction_instructions": reconstruction_instructions,
        },
        "profiles": copy.deepcopy(used_profiles),
        "transitions": copy.deepcopy(transitions),
        "instructions": [
            {
                "instruction_id": f"inst-{prompt_sha256[:12]}",
                "version": instr_version,
                "sha256": prompt_sha256,
                "template_id": template_id,
                "repository_revision": git_sha,
                "reconstruction_reference": (
                    f"{template_id} @ {git_sha or 'local-checkout'}"
                ),
                "body_omitted": True,
            }
        ],
        "tool_catalogs": [catalog],
        "questions": questions_out,
        "evidence": copy.deepcopy(evidence_records),
        "usage": copy.deepcopy(usage_data),
        "authority": copy.deepcopy(authority_data),
        "availability": availability,
        "redactions": {
            "policy_version": REDACTION_POLICY_VERSION,
            "redacted_field_classes": [
                "api_credentials_and_authorization_headers",
                "private_reasoning_text_and_opaque_continuation_signatures",
                "hidden_system_prompt_body",
                "unsupported_tool_argument_values",
                "transient_snapshot_handles_and_csrf_tokens",
                "local_usernames_hostnames_and_filesystem_paths",
            ],
            "sharing_warning": (
                "Sanitization removes credentials, private reasoning, hidden prompt bodies, "
                "and transient handles, but legitimate engineering parameters and user-entered "
                "free text remain present and may be sensitive. Review before sharing externally."
            ),
        },
        "limitations": limitations,
    }
    if changed_providers:
        doc["limitations"].append(
            f"Unexpected provider model mismatch occurred on {len(changed_providers)} call(s); "
            "see questions[].invocations[] for requested vs. actual model IDs."
        )
    # 2C.2A: build identity with explicit reasons, and evidence counted by kind.
    doc["build"] = {
        "app_version": app_version,
        "commit": git_sha,
        "dirty": git_dirty,
        "commit_unavailable_reason": None if git_sha else (
            "Git metadata could not be read for this checkout (no repository, Git not "
            "available, or another checkout); no remote lookup is made."),
        "dirty_unavailable_reason": None if git_dirty is not None else (
            "Working-tree state could not be determined; it is not reported as clean."),
    }
    is_import = source_override is not None
    if is_import:
        doc["source"] = copy.deepcopy(source_override)
        # An imported inspection never claims the wall solver or series-resistance model.
        doc["environment"]["solver_backend"] = (
            "none (study assistant; no solver executed in this conversation)"
            if (extra_sections or {}).get("native_operations") is not None else
            "none (proposal-only assistant; no solver executed in this conversation)"
            if source_override.get("source_kind") == "engineering_study"
            else "none (read-only inspection; no solver executed)")
        doc["environment"]["numerical_settings"] = None
        doc["limitations"] = [x for x in doc["limitations"]
                              if not x.startswith("ThermalFEA Workbench 2C.0 analytical")]
    doc["solver_execution"] = {
        "finite_element": "not executed",
        "analytical": "none" if is_import
        else "1D steady series conduction by the sample tools (compare_joint) only",
    }
    for key, val in (extra_sections or {}).items():
        doc[key] = copy.deepcopy(val)
    calc_ids = [str(e.get("id") or e.get("calculation_id")) for e in doc["evidence"]]
    insp_ids = [str(i.get("inspection_id")) for i in doc.get("inspections") or []]
    doc["evidence_summary"] = {
        "schema": "workbench-evidence-summary/1",
        "calculations": {"count": len(calc_ids), "ids": calc_ids},
        "inspections": {"count": len(insp_ids), "ids": insp_ids},
        "any_recorded": bool(calc_ids or insp_ids),
        "legacy_note": "questions[].evidence_generated (2C.0.2) counts calculations only; "
                       "inspection evidence is listed in questions[].inspection_ids. A contact "
                       "resistance returned by inspect_object is an inspection-derived field, "
                       "not a separate calculation.",
    }
    doc["limitations"].extend(extra_limitations or [])

    return _sanitize_export_obj(doc, api_key)


_TERMINAL_EVENT_TYPES: frozenset[str] = frozenset({
    "question_completed",
    "question_partial",
    "question_stopped",
    "question_refused",
    "question_failed",
})

_STATUS_ALLOWED_TERMINAL_EVENTS: dict[str, frozenset[str]] = {
    "answer_ready": frozenset({"question_completed"}),
    "clarification_needed": frozenset({"question_completed"}),
    "partial": frozenset({"question_partial", "question_failed"}),
    "stopped": frozenset({"question_stopped"}),
    "refusal": frozenset({"question_refused"}),
    "error": frozenset({"question_failed"}),
}

_USD_TOL = 1e-5

_EXPECTED_NEXT_ACTION = {"clarification": "user_input", "answer": "none", "unknown": "unknown"}


def _check_intent_fields(
    q: dict[str, Any],
    qid: str,
    status: str,
    is_success: bool,
    incomplete: bool,
    errors: list[str],
) -> None:
    """Validate additive WB-25 intent fields when present (legacy records omit them)."""
    if "intent" not in q:
        return
    intent = q.get("intent")
    basis = q.get("intent_basis")
    nxt = q.get("next_action")
    if intent is None:
        if status != "running":
            errors.append(f"Question {qid}: finished question has null intent.")
        return
    if intent not in INTENT_VALUES:
        errors.append(f"Question {qid}: invalid intent {intent!r}.")
        return
    if basis not in INTENT_BASES:
        errors.append(f"Question {qid}: invalid intent_basis {basis!r}.")
    if nxt not in NEXT_ACTIONS:
        errors.append(f"Question {qid}: invalid next_action {nxt!r}.")
    elif nxt != _EXPECTED_NEXT_ACTION[intent]:
        errors.append(f"Question {qid}: next_action {nxt!r} contradicts intent {intent!r}.")
    if is_success and not incomplete and not str(q.get("response_text") or "").strip():
        errors.append(f"Question {qid}: completed status {status!r} has blank response_text.")
    if (status == "clarification_needed") != (intent == "clarification"):
        errors.append(
            f"Question {qid}: status {status!r} contradicts recorded intent {intent!r}."
        )
    if "clarification" in q and bool(q.get("clarification")) != (intent == "clarification"):
        errors.append(f"Question {qid}: clarification flag contradicts intent {intent!r}.")
    sig = q.get("intent_signal")
    sig_status = sig.get("status") if isinstance(sig, dict) else None
    if sig is not None and sig_status not in SIGNAL_STATUSES:
        errors.append(f"Question {qid}: invalid intent_signal.status {sig_status!r}.")
    if not is_success or incomplete:
        if intent != "unknown" or basis != "unknown":
            errors.append(
                f"Question {qid}: unfinished status {status!r} cannot claim intent "
                f"{intent!r} ({basis!r})."
            )
        if sig_status not in (None, "not_evaluated"):
            errors.append(
                f"Question {qid}: intent signal must be not_evaluated for status {status!r}."
            )
    if basis == "explicit_signal" and not (
        sig_status == "valid" and isinstance(sig, dict) and sig.get("value") == intent
    ):
        errors.append(f"Question {qid}: explicit_signal basis lacks a matching valid signal.")
    if "evidence_generated" in q:
        ev_ids = q.get("evidence_ids") if isinstance(q.get("evidence_ids"), list) else []
        if bool(q.get("evidence_generated")) != bool(ev_ids):
            errors.append(f"Question {qid}: evidence_generated contradicts evidence_ids.")
    for ev in q.get("events") or []:
        if not isinstance(ev, dict) or ev.get("type") not in _TERMINAL_EVENT_TYPES:
            continue
        pay = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if "intent" in pay and (
            pay.get("intent") != intent or pay.get("intent_basis") != basis
        ):
            errors.append(f"Question {qid}: terminal event intent disagrees with question.")


def _check_history_projection(q: dict[str, Any], qid: str, errors: list[str]) -> None:
    """An executed turn can never claim prior raw tool payloads were sent (WB-23)."""
    projections: list[Any] = [q.get("history_projection")]
    for ctx in q.get("context") or []:
        if isinstance(ctx, dict):
            projections.append(ctx.get("history_projection"))
    for proj in projections:
        if not isinstance(proj, dict) or "prior_tool_payloads" not in proj:
            continue  # legacy record: effective retention was not recorded
        ptp = proj.get("prior_tool_payloads")
        if not isinstance(ptp, dict) or ptp.get("effective") is not False:
            errors.append(
                f"Question {qid}: history projection claims prior tool payloads were sent."
            )
        if proj.get("retain_prior_tool_payloads") not in (False, None):
            errors.append(
                f"Question {qid}: retain_prior_tool_payloads must record effective False."
            )


def _is_nonneg_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _is_pos_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 1


def _is_finite_nonneg_num(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(float(val))
        and float(val) >= 0.0
    )


#: 3A owner decisions that may be linked to an assistant proposal (application actions).
_PROPOSAL_DECISIONS = frozenset({"adopted_for_review", "previewed", "applied", "discarded",
                                 "refused_stale",
                                 # 3A.2: application auto-preview and its refusal, and the
                                 # owner's choice to keep their own draft
                                 "auto_previewed", "auto_preview_refused", "kept_owner_draft"})


def validate_investigation_export(doc: Any) -> list[str]:
    """Validate structural, cross-record, and redaction consistency (C15, WB-22).

    Returns a list of human-readable validation error strings (empty when valid).
    Malformed nested structures produce explicit validation errors rather than exceptions.
    Structural consistency does NOT imply independent physical/numerical verification.
    """
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["Export document must be a JSON object."]

    if doc.get("schema") != EXPORT_SCHEMA:
        errors.append(f"Unexpected schema {doc.get('schema')!r}; expected {EXPORT_SCHEMA!r}.")

    for sec in REQUIRED_TOP_LEVEL_SECTIONS:
        if sec not in doc:
            errors.append(f"Missing required top-level section: {sec!r}.")

    if errors:
        return errors

    exp = doc["export"]
    env = doc["environment"]
    src = doc["source"]
    profiles = doc["profiles"]
    transitions = doc["transitions"]
    instructions = doc["instructions"]
    tool_catalogs = doc["tool_catalogs"]
    questions = doc["questions"]
    evidence = doc["evidence"]
    usage = doc["usage"]
    authority = doc["authority"]
    availability = doc["availability"]
    redactions = doc["redactions"]
    limitations = doc["limitations"]

    # 1. Top-level type validation (defensive against malformed nested structures)
    for name, obj in (
        ("export", exp),
        ("environment", env),
        ("source", src),
        ("usage", usage),
        ("authority", authority),
        ("redactions", redactions),
    ):
        if not isinstance(obj, dict):
            errors.append(f"Section {name!r} must be a JSON object.")
    for name, obj in (
        ("profiles", profiles),
        ("transitions", transitions),
        ("instructions", instructions),
        ("tool_catalogs", tool_catalogs),
        ("questions", questions),
        ("evidence", evidence),
        ("availability", availability),
        ("limitations", limitations),
    ):
        if not isinstance(obj, list):
            errors.append(f"Section {name!r} must be a JSON list.")
    if errors:
        return errors

    if not exp.get("export_id") or not exp.get("exported_at_utc"):
        errors.append("export metadata must include export_id and exported_at_utc.")
    if not isinstance(exp.get("complete"), bool):
        errors.append("export.complete must be a boolean.")
    cutoffs = exp.get("cutoff_sequences_by_question")
    if not isinstance(cutoffs, dict):
        errors.append("export.cutoff_sequences_by_question must be a JSON object.")
        cutoffs = {}

    # 2. Redaction & privacy checks
    for forbidden in ("username", "hostname", "home_dir", "local_path"):
        if forbidden in env:
            errors.append(f"environment must not include {forbidden!r}.")
    if "snapshot_handle" in src:
        errors.append("source must not contain transient snapshot_handle.")
    for forbidden in ("csrf_token", "api_key", "bearer_token", "snapshot_handle"):
        if forbidden in authority:
            errors.append(f"authority must not contain {forbidden!r}.")

    # 3. Instructions & tool catalogs
    inst_ids: set[str] = set()
    for i, inst in enumerate(instructions):
        if not isinstance(inst, dict):
            errors.append(f"instructions[{i}] must be a JSON object.")
            continue
        iid = str(inst.get("instruction_id") or "").strip()
        if not iid:
            errors.append(f"instructions[{i}] is missing instruction_id.")
        elif iid in inst_ids:
            errors.append(f"Duplicate instruction_id {iid!r} in instructions[].")
        else:
            inst_ids.add(iid)
        if "body" in inst or "content" in inst or "prompt" in inst:
            errors.append(f"instructions[{i}] must not include raw prompt body.")

    cat_ids: set[str] = set()
    for i, cat in enumerate(tool_catalogs):
        if not isinstance(cat, dict):
            errors.append(f"tool_catalogs[{i}] must be a JSON object.")
            continue
        cid = str(cat.get("catalog_id") or "").strip()
        if not cid:
            errors.append(f"tool_catalogs[{i}] is missing catalog_id.")
        elif cid in cat_ids:
            errors.append(f"Duplicate catalog_id {cid!r} in tool_catalogs[].")
        else:
            cat_ids.add(cid)

    # 4. Profiles: immutable revision & canonical fingerprint verification
    prof_keys: set[str] = set()
    for i, prof in enumerate(profiles):
        if not isinstance(prof, dict):
            errors.append(f"profiles[{i}] must be a JSON object.")
            continue
        pid = str(prof.get("profile_id") or "").strip()
        rev = prof.get("revision")
        if not pid or not _is_pos_int(rev):
            errors.append(f"profiles[{i}] must include profile_id and positive integer revision.")
            continue
        pref = f"{pid}:v{rev}"
        if pref in prof_keys:
            errors.append(f"Duplicate profile snapshot reference {pref!r} in profiles[].")
        prof_keys.add(pref)
        st_obj = prof.get("settings")
        fp = prof.get("settings_fingerprint")
        if not isinstance(st_obj, dict):
            errors.append(f"profiles[{pref}] is missing a valid settings object.")
        else:
            try:
                resolved = validate_profile_settings(st_obj)
                expected_fp = settings_fingerprint(resolved)
                if not isinstance(fp, str) or fp != expected_fp:
                    errors.append(
                        f"profiles[{pref}] settings_fingerprint mismatch "
                        f"(recorded {fp!r}, computed {expected_fp!r})."
                    )
            except ProfileValidationError as exc:
                errors.append(f"profiles[{pref}] settings failed validation: {exc}")

    # 5. Availability index
    avail_paths: set[str] = set()
    for i, av in enumerate(availability):
        if not isinstance(av, dict) or not av.get("path") or not av.get("reason"):
            errors.append(f"availability[{i}] must be an object with 'path' and 'reason'.")
        else:
            avail_paths.add(str(av["path"]))

    # 6. Evidence index (defensive)
    ev_by_id: dict[str, dict[str, Any]] = {}
    for i, ev_rec in enumerate(evidence):
        if not isinstance(ev_rec, dict):
            errors.append(f"evidence[{i}] must be a JSON object.")
            continue
        cid = str(ev_rec.get("calculation_id") or "").strip()
        if not cid:
            errors.append(f"evidence[{i}] is missing calculation_id.")
            continue
        if cid in ev_by_id:
            errors.append(f"Duplicate calculation_id {cid!r} in evidence[].")
            continue
        ev_by_id[cid] = ev_rec

    # 6b. Inspection evidence (2C.1, optional and additive)
    ins_by_id: dict[str, dict[str, Any]] = {}
    raw_ins = doc.get("inspections")
    if raw_ins is not None:
        if not isinstance(raw_ins, list):
            errors.append("Section 'inspections' must be a list when present.")
            raw_ins = []
        for i, ins in enumerate(raw_ins):
            iid = str((ins or {}).get("inspection_id") or "").strip() if isinstance(
                ins, dict) else ""
            if not iid:
                errors.append(f"inspections[{i}] is missing inspection_id.")
            elif iid in ins_by_id:
                errors.append(f"Duplicate inspection_id {iid!r} in inspections[].")
            else:
                ins_by_id[iid] = ins
    for q in questions if isinstance(questions, list) else []:
        if not isinstance(q, dict) or "inspection_ids" not in q:
            continue
        qid = str(q.get("question_id") or "")
        for iid in q.get("inspection_ids") or []:
            ins = ins_by_id.get(str(iid))
            if ins is None:
                errors.append(f"Question {qid}: inspection_ids references missing {iid!r}.")
            elif ins.get("source_question_id") != qid:
                errors.append(f"Question {qid}: inspection {iid!r} belongs to another question.")
            elif not any(
                a.get("attempt_index") == ins.get("source_attempt_index")
                and a.get("status") == "ok" and a.get("tool") == ins.get("tool")
                for a in q.get("attempts") or [] if isinstance(a, dict)
            ):
                errors.append(f"Question {qid}: inspection {iid!r} has no matching ok attempt.")
    # 6d. 3A assistant proposals (optional and additive; never applied by the assistant)
    prop_by_id: dict[str, dict[str, Any]] = {}
    raw_props = doc.get("proposals")
    if raw_props is not None:
        if not isinstance(raw_props, list):
            errors.append("Section 'proposals' must be a list when present.")
            raw_props = []
        for i, pr in enumerate(raw_props):
            pid = str((pr or {}).get("proposal_id") or "").strip() if isinstance(
                pr, dict) else ""
            if not pid:
                errors.append(f"proposals[{i}] is missing proposal_id.")
            elif pid in prop_by_id:
                errors.append(f"Duplicate proposal_id {pid!r} in proposals[].")
            else:
                prop_by_id[pid] = pr
                for d in pr.get("decisions") or []:
                    if not isinstance(d, dict) or d.get("decision") not in _PROPOSAL_DECISIONS:
                        errors.append(f"proposals[{i}] has an unknown decision.")
    for q in questions if isinstance(questions, list) else []:
        if not isinstance(q, dict) or "proposal_ids" not in q:
            continue
        qid = str(q.get("question_id") or "")
        for pid in q.get("proposal_ids") or []:
            pr = prop_by_id.get(str(pid))
            if pr is None:
                errors.append(f"Question {qid}: proposal_ids references missing {pid!r}.")
            elif pr.get("source_question_id") != qid:
                errors.append(f"Question {qid}: proposal {pid!r} belongs to another question.")
            elif not any(
                a.get("attempt_index") == pr.get("source_attempt_index")
                and a.get("status") == "ok" and a.get("tool") == pr.get("tool")
                for a in q.get("attempts") or [] if isinstance(a, dict)
            ):
                errors.append(f"Question {qid}: proposal {pid!r} has no matching ok attempt.")
    # 6e. 3B native operations of an owner-scoped session (optional and additive).
    op_ids: set[str] = set()
    raw_ops = doc.get("native_operations")
    if raw_ops is not None and not isinstance(raw_ops, list):
        errors.append("Section 'native_operations' must be a list when present.")
        raw_ops = []
    by_q = {str(q.get("question_id")): q for q in questions if isinstance(q, dict)} if (
        isinstance(questions, list)) else {}
    for i, op in enumerate(raw_ops or []):
        oid = str(op.get("native_operation_id") or "") if isinstance(op, dict) else ""
        if not oid or oid in op_ids:
            errors.append(f"native_operations[{i}] has a missing or repeated identifier.")
            continue
        op_ids.add(oid)
        q = by_q.get(str(op.get("source_question_id"))) or {}
        if not any(a.get("native_operation_id") == oid and a.get("tool") == op.get("tool")
                   for a in q.get("attempts") or [] if isinstance(a, dict)):
            errors.append(f"native_operations[{i}] {oid!r} has no matching tool attempt.")
        if op.get("outcome") == "refused" and op.get("result") is not None:
            errors.append(f"native_operations[{i}] was refused but carries a result.")
    # 6c. 2C.2A.2 evidence visibility links (optional; older records have none).
    for q in questions if isinstance(questions, list) else []:
        if not isinstance(q, dict):
            continue
        qid = str(q.get("question_id") or "")
        for rq in q.get("requests") or []:
            vis = rq.get("evidence_visibility") if isinstance(rq, dict) else None
            if vis is None:
                continue
            if not isinstance(vis, dict):
                errors.append(f"Question {qid}: evidence_visibility must be an object.")
                continue
            linked = list(vis.get("current_turn") or []) + list(vis.get("supplied_prior") or [])
            for g in vis.get("excluded_prior") or []:
                linked.extend((g or {}).get("ids") or [])
            for iid in linked:
                ins = ins_by_id.get(str(iid))
                if ins is None:
                    errors.append(f"Question {qid}: evidence_visibility references missing "
                                  f"inspection {iid!r}.")
            for iid in vis.get("current_turn") or []:
                ins = ins_by_id.get(str(iid))
                if ins is not None and ins.get("source_question_id") != qid:
                    errors.append(f"Question {qid}: current-turn evidence {iid!r} belongs to "
                                  "another question.")
            for iid in vis.get("supplied_prior") or []:
                ins = ins_by_id.get(str(iid))
                if ins is not None and ins.get("source_question_id") == qid:
                    errors.append(f"Question {qid}: supplied prior evidence {iid!r} is from "
                                  "the same question.")

    # 7. Per-question validation & cross-record tracking
    seen_qids: set[str] = set()
    seen_orders: list[int] = []
    q_inv_map: dict[str, list[dict[str, Any]]] = {}
    q_att_ok_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    q_calc_owner: dict[str, tuple[str, int]] = {}
    expected_complete = True

    for qi, q in enumerate(questions):
        if not isinstance(q, dict):
            errors.append(f"questions[{qi}] must be a JSON object.")
            continue
        qid = str(q.get("question_id") or "").strip()
        q_order = q.get("order")
        if not qid:
            errors.append(f"questions[{qi}] is missing a non-empty question_id.")
            continue
        if qid in seen_qids:
            errors.append(f"Duplicate question_id {qid!r} in questions[].")
            continue
        seen_qids.add(qid)
        if not _is_pos_int(q_order):
            errors.append(f"Question {qid}: order must be a positive integer (got {q_order!r}).")
        else:
            seen_orders.append(q_order)

        status = str(q.get("status") or "").strip()
        incomplete = q.get("incomplete")
        if not isinstance(incomplete, bool):
            errors.append(f"Question {qid}: incomplete must be a boolean.")
            incomplete = True
        is_success = status in ("answer_ready", "clarification_needed")
        if incomplete or not is_success:
            expected_complete = False
        if is_success and incomplete:
            errors.append(
                f"Question {qid}: successful status {status!r} contradicts incomplete=True."
            )
        if status == "running" and not incomplete:
            errors.append(f"Question {qid}: running question must have incomplete=True.")

        _check_intent_fields(q, qid, status, is_success, incomplete, errors)
        _check_history_projection(q, qid, errors)

        pref = q.get("profile_ref")
        if not isinstance(pref, str) or pref not in prof_keys:
            errors.append(f"Question {qid}: unknown or missing profile_ref {pref!r}.")

        # Events: monotonic unique seq, terminal event count/kind, cutoff reconciliation
        raw_events = q.get("events")
        if not isinstance(raw_events, list):
            errors.append(f"Question {qid}: events must be a list.")
            raw_events = []
        seqs: list[int] = []
        terminal_events: list[str] = []
        completed_ev_inv_idxs: set[int] = set()
        for ei, ev in enumerate(raw_events):
            if not isinstance(ev, dict):
                errors.append(f"Question {qid}: events[{ei}] must be a JSON object.")
                continue
            s_val = ev.get("seq")
            if not _is_pos_int(s_val):
                errors.append(
                    f"Question {qid}: events[{ei}] seq must be a positive integer (got {s_val!r})."
                )
            else:
                seqs.append(s_val)
            ev_type = str(ev.get("type") or "").strip()
            if ev_type in _TERMINAL_EVENT_TYPES:
                terminal_events.append(ev_type)
            if ev_type == "provider_completed" and _is_pos_int(ev.get("invocation_index")):
                completed_ev_inv_idxs.add(int(ev["invocation_index"]))

        if seqs and (seqs != sorted(seqs) or len(seqs) != len(set(seqs))):
            errors.append(f"Question {qid}: events seq values are not strictly monotonic/unique.")

        if is_success and not raw_events:
            errors.append(f"Question {qid}: completed status {status!r} cannot have empty events.")
        if status == "running":
            if terminal_events:
                errors.append(
                    f"Question {qid}: in-progress question cannot contain terminal events "
                    f"{terminal_events!r}."
                )
        else:
            allowed_terms = _STATUS_ALLOWED_TERMINAL_EVENTS.get(status)
            if len(terminal_events) != 1:
                errors.append(
                    f"Question {qid} (status={status!r}): expected exactly 1 terminal event, "
                    f"found {len(terminal_events)} ({terminal_events!r})."
                )
            elif allowed_terms and terminal_events[0] not in allowed_terms:
                errors.append(
                    f"Question {qid} (status={status!r}): incompatible terminal event "
                    f"{terminal_events[0]!r}."
                )

        # Cutoff reconciliation
        actual_last_seq = seqs[-1] if seqs else 0
        if qid not in cutoffs:
            errors.append(f"export.cutoff_sequences_by_question is missing entry for {qid!r}.")
        elif not _is_nonneg_int(cutoffs[qid]) or int(cutoffs[qid]) != actual_last_seq:
            errors.append(
                f"Question {qid}: export cutoff seq {cutoffs[qid]!r} does not match "
                f"actual last event seq {actual_last_seq}."
            )

        # Invocations & Context cross-check
        raw_invs = q.get("invocations")
        if not isinstance(raw_invs, list):
            errors.append(f"Question {qid}: invocations must be a list.")
            raw_invs = []
        inv_idxs: list[int] = []
        inv_idx_set: set[int] = set()
        valid_invs: list[dict[str, Any]] = []
        for ii, inv in enumerate(raw_invs):
            if not isinstance(inv, dict):
                errors.append(f"Question {qid}: invocations[{ii}] must be a JSON object.")
                continue
            valid_invs.append(inv)
            i_idx = inv.get("invocation_index")
            if not _is_pos_int(i_idx):
                errors.append(
                    f"Question {qid}: invocations[{ii}] invocation_index must be a positive int."
                )
            elif i_idx in inv_idx_set:
                errors.append(f"Question {qid}: duplicate invocation_index {i_idx}.")
            else:
                inv_idxs.append(i_idx)
                inv_idx_set.add(i_idx)
            if inv.get("instruction_id") and inv["instruction_id"] not in inst_ids:
                errors.append(f"Question {qid}: invocation #{i_idx} has unknown instruction_id.")
            if inv.get("catalog_id") and inv["catalog_id"] not in cat_ids:
                errors.append(f"Question {qid}: invocation #{i_idx} has unknown catalog_id.")
            if inv.get("profile_ref") and inv["profile_ref"] not in prof_keys:
                errors.append(f"Question {qid}: invocation #{i_idx} has unknown profile_ref.")
            # Model identity consistency
            id_st = inv.get("model_identity_status")
            if id_st is not None and id_st not in MODEL_IDENTITY_STATUSES:
                errors.append(
                    f"Question {qid}: invocation #{i_idx} has invalid model_identity_status "
                    f"{id_st!r}."
                )
            rep_m = (
                inv.get("provider_reported_model")
                if "provider_reported_model" in inv
                else inv.get("actual_model")
            )
            if (rep_m is None or id_st == "unreported") and (
                f"questions[{qid}].invocations[{i_idx}].provider_reported_model" not in avail_paths
            ):
                errors.append(
                    f"Question {qid}: invocation #{i_idx} has unreported model identity without "
                    f"availability disclosure for "
                    f"questions[{qid}].invocations[{i_idx}].provider_reported_model."
                )
            if inv.get("cost_usd") is None and (
                f"questions[{qid}].invocations[{i_idx}].cost_usd" not in avail_paths
            ):
                errors.append(
                    f"Question {qid}: invocation #{i_idx} has unknown cost_usd without "
                    "a matching availability disclosure."
                )

        if inv_idxs and inv_idxs != sorted(inv_idxs):
            errors.append(f"Question {qid}: invocation_index values are not sorted.")
        if is_success and not valid_invs:
            errors.append(
                f"Question {qid}: completed status {status!r} cannot have empty invocations."
            )
        for ev_inv_idx in sorted(completed_ev_inv_idxs):
            if ev_inv_idx not in inv_idx_set:
                errors.append(
                    f"Question {qid}: provider_completed event references missing invocation "
                    f"#{ev_inv_idx}."
                )
        q_inv_map[qid] = valid_invs

        raw_ctx = q.get("context")
        if not isinstance(raw_ctx, list):
            errors.append(f"Question {qid}: context must be a list.")
            raw_ctx = []
        ctx_idxs: list[int] = []
        for ci, ctx in enumerate(raw_ctx):
            if not isinstance(ctx, dict):
                errors.append(f"Question {qid}: context[{ci}] must be a JSON object.")
                continue
            c_idx = ctx.get("invocation_index")
            if not _is_pos_int(c_idx):
                errors.append(
                    f"Question {qid}: context[{ci}] invocation_index must be a positive int."
                )
            elif c_idx not in inv_idx_set:
                errors.append(
                    f"Question {qid}: context[{ci}] references nonexistent invocation #{c_idx}."
                )
            else:
                ctx_idxs.append(c_idx)
        if len(ctx_idxs) != len(set(ctx_idxs)):
            errors.append(f"Question {qid}: duplicate invocation_index in context[].")
        if is_success and set(ctx_idxs) != inv_idx_set:
            errors.append(
                f"Question {qid}: context invocation indexes {sorted(ctx_idxs)} do not match "
                f"recorded invocations {sorted(inv_idx_set)}."
            )
        elif valid_invs and set(ctx_idxs) != inv_idx_set:
            errors.append(
                f"Question {qid}: recorded invocations {sorted(inv_idx_set)} are missing "
                f"matching context records (found {sorted(ctx_idxs)})."
            )

        # Attempts: unique index, valid invocation_index within question, evidence binding
        raw_atts = q.get("attempts")
        if not isinstance(raw_atts, list):
            errors.append(f"Question {qid}: attempts must be a list.")
            raw_atts = []
        seen_att_idxs: set[int] = set()
        q_ok_calc_ids: set[str] = set()
        for ai, att in enumerate(raw_atts):
            if not isinstance(att, dict):
                errors.append(f"Question {qid}: attempts[{ai}] must be a JSON object.")
                continue
            a_idx = att.get("attempt_index")
            a_inv = att.get("invocation_index")
            if not _is_pos_int(a_idx):
                errors.append(f"Question {qid}: attempts[{ai}] attempt_index must be positive int.")
                continue
            if a_idx in seen_att_idxs:
                errors.append(f"Question {qid}: duplicate attempt_index #{a_idx}.")
                continue
            seen_att_idxs.add(a_idx)
            if not _is_pos_int(a_inv) or a_inv not in inv_idx_set:
                errors.append(
                    f"Question {qid}: attempt #{a_idx} references nonexistent invocation #{a_inv}."
                )
            cid = att.get("calculation_id")
            if cid is not None:
                cid_s = str(cid)
                if cid_s not in ev_by_id:
                    errors.append(
                        f"Question {qid}: attempt #{a_idx} references missing evidence {cid_s!r}."
                    )
                elif att.get("status") != "ok":
                    errors.append(
                        f"Question {qid}: non-ok attempt #{a_idx} cannot reference "
                        f"evidence {cid_s!r}."
                    )
                else:
                    q_att_ok_by_key[(qid, a_idx)] = att
                    q_ok_calc_ids.add(cid_s)
                    q_calc_owner[cid_s] = (qid, a_idx)

        raw_ev_ids = q.get("evidence_ids")
        if not isinstance(raw_ev_ids, list):
            errors.append(f"Question {qid}: evidence_ids must be a list.")
            raw_ev_ids = []
        q_ev_id_set = {str(x) for x in raw_ev_ids}
        if len(q_ev_id_set) != len(raw_ev_ids):
            errors.append(f"Question {qid}: duplicate entries in evidence_ids.")
        for cid_s in raw_ev_ids:
            if str(cid_s) not in ev_by_id:
                errors.append(f"Question {qid}: evidence_ids references missing {cid_s!r}.")
            elif str(cid_s) not in q_ok_calc_ids:
                errors.append(
                    f"Question {qid}: evidence_ids includes {cid_s!r} without a matching "
                    "completed attempt in this question."
                )
        for cid_s in q_ok_calc_ids:
            if cid_s not in q_ev_id_set:
                errors.append(
                    f"Question {qid}: completed attempt produced {cid_s!r} missing from "
                    "question.evidence_ids."
                )

    if seen_orders and (
        seen_orders != sorted(seen_orders) or len(seen_orders) != len(set(seen_orders))
    ):
        errors.append(
            f"Question order values are not strictly increasing/unique: {seen_orders!r}."
        )

    for extra_qid in set(cutoffs.keys()) - seen_qids:
        errors.append(
            f"export.cutoff_sequences_by_question contains unknown question_id {extra_qid!r}."
        )

    if isinstance(exp.get("complete"), bool) and exp["complete"] != expected_complete:
        errors.append(
            f"export.complete is {exp['complete']!r}, contradicting question statuses "
            f"(expected {expected_complete!r})."
        )

    # 8. Evidence reverse ownership check (exact question + attempt match)
    for cid, ev_rec in ev_by_id.items():
        sqid = str(ev_rec.get("source_question_id") or "")
        satt = ev_rec.get("source_attempt_index")
        if cid not in q_calc_owner:
            errors.append(f"Evidence {cid!r} does not resolve to any completed tool attempt.")
            continue
        owner_qid, owner_att = q_calc_owner[cid]
        if sqid != owner_qid:
            errors.append(
                f"Evidence {cid!r} declares source_question_id={sqid!r}, "
                f"but belongs to question {owner_qid!r}."
            )
        if satt is not None and (not _is_pos_int(satt) or int(satt) != owner_att):
            errors.append(
                f"Evidence {cid!r} declares source_attempt_index={satt!r}, "
                f"but belongs to attempt #{owner_att} in {owner_qid!r}."
            )

    # 9. Usage reconciliation (per_invocation, per_question, conversation, server_aggregate)
    srv_agg = usage.get("server_aggregate")
    if not isinstance(srv_agg, dict) or not ("real" in srv_agg and "simulated" in srv_agg):
        errors.append("usage.server_aggregate must separate 'real' and 'simulated' counters.")

    per_inv = usage.get("per_invocation")
    per_q = usage.get("per_question")
    conv_u = usage.get("conversation")
    if not isinstance(per_inv, list):
        errors.append("usage.per_invocation must be a list.")
        per_inv = []
    if not isinstance(per_q, list):
        errors.append("usage.per_question must be a list.")
        per_q = []
    if not isinstance(conv_u, dict):
        errors.append("usage.conversation must be a JSON object.")
        conv_u = {}

    expected_inv_keys = [
        (qid, int(inv["invocation_index"]))
        for qid, invs in q_inv_map.items()
        for inv in invs
        if _is_pos_int(inv.get("invocation_index"))
    ]
    actual_inv_keys: list[tuple[str, int]] = []
    for idx_u, row in enumerate(per_inv):
        if not isinstance(row, dict):
            errors.append(f"usage.per_invocation[{idx_u}] must be a JSON object.")
            continue
        if _is_pos_int(row.get("invocation_index")):
            actual_inv_keys.append(
                (str(row.get("question_id") or ""), int(row["invocation_index"]))
            )
    if len(per_inv) != len(expected_inv_keys) or sorted(actual_inv_keys) != sorted(
        expected_inv_keys
    ):
        errors.append(
            f"usage.per_invocation ({len(per_inv)} entries) does not match recorded question "
            f"invocations ({len(expected_inv_keys)} entries)."
        )

    per_q_by_id: dict[str, dict[str, Any]] = {}
    for idx_q, row in enumerate(per_q):
        if not isinstance(row, dict):
            errors.append(f"usage.per_question[{idx_q}] must be a JSON object.")
            continue
        rqid = str(row.get("question_id") or "")
        if not rqid or rqid not in seen_qids:
            errors.append(f"usage.per_question[{idx_q}] references unknown question_id {rqid!r}.")
            continue
        if rqid in per_q_by_id:
            errors.append(f"Duplicate question_id {rqid!r} in usage.per_question[].")
            continue
        per_q_by_id[rqid] = row

    for qid in seen_qids:
        if qid not in per_q_by_id:
            errors.append(f"usage.per_question is missing entry for question {qid!r}.")
            continue
        row = per_q_by_id[qid]
        invs = q_inv_map.get(qid, [])
        if row.get("provider_calls") != len(invs):
            errors.append(
                f"Question {qid}: usage.per_question.provider_calls={row.get('provider_calls')!r} "
                f"does not match recorded invocations ({len(invs)})."
            )
        _check_usage_rollup(errors, f"usage.per_question[{qid}]", row, invs, zero_when_empty=False)

    all_invs = [inv for invs in q_inv_map.values() for inv in invs]
    if conv_u:
        if conv_u.get("provider_calls") != len(all_invs):
            errors.append(
                f"usage.conversation.provider_calls={conv_u.get('provider_calls')!r} "
                f"does not match total recorded invocations ({len(all_invs)})."
            )
        _check_usage_rollup(errors, "usage.conversation", conv_u, all_invs, zero_when_empty=True)

    _validate_requests(doc, errors)
    return errors


_REQUEST_STATES = frozenset({"attempted", "returned", "failed", "cancelled", "receipt_unknown",
                             "returned_after_stop", "blocked_before_dispatch"})
_ORIGINAL_AVAIL = frozenset({"present", "empty", "absent", "redacted", "withheld",
                             "unavailable"})


def _validate_requests(doc: dict[str, Any], errors: list[str]) -> None:
    """2C.2A additive checks; exports without request records stay valid (older files)."""
    content = doc.get("request_content")
    if content is not None and not isinstance(content, dict):
        errors.append("request_content must be a JSON object.")
        return
    questions = doc.get("questions")
    for q in questions if isinstance(questions, list) else []:
        if not isinstance(q, dict):
            continue
        qid = q.get("question_id")
        reqs = q.get("requests")
        if reqs is None:
            continue
        if not isinstance(reqs, list) or not all(isinstance(x, dict) for x in reqs):
            errors.append(f"Question {qid}: requests must be a list of objects.")
            continue
        if content is None and reqs:
            errors.append("request records present but request_content is missing.")
            return
        invs = [r.get("invocation_index") for r in reqs]
        if invs != sorted(invs) or len(set(invs)) != len(invs):
            errors.append(f"Question {qid}: request records are not in call order.")
        for rq in reqs:
            if rq.get("state") not in _REQUEST_STATES:
                errors.append(f"{rq.get('request_record_id')}: unknown state {rq.get('state')!r}.")
            msgs = rq.get("messages") or []
            if [m.get("ordinal") for m in msgs] != list(range(1, len(msgs) + 1)):
                errors.append(f"{rq.get('request_record_id')}: message ordinals are not 1..n.")
            for m in msgs + (rq.get("tools") or []):
                if m.get("entry_id") not in (content or {}):
                    errors.append(f"{rq.get('request_record_id')}: entry {m.get('entry_id')!r} "
                                  "is not in request_content.")
            calls: set[str] = set()
            for m in msgs:
                calls.update(m.get("tool_call_ids") or [])
                if m.get("role") == "tool" and m.get("tool_call_id") not in calls:
                    errors.append(f"{rq.get('request_record_id')}: tool result "
                                  f"{m.get('tool_call_id')!r} precedes its request.")
            if rq.get("state") == "blocked_before_dispatch" and msgs:
                errors.append(f"{rq.get('request_record_id')}: a blocked request lists contents.")
        for rs in q.get("responses") or []:
            if not isinstance(rs, dict):
                errors.append(f"Question {qid}: response records must be objects.")
                continue
            orig = rs.get("original") or {}
            if orig.get("availability") not in _ORIGINAL_AVAIL:
                errors.append(f"Question {qid}: response availability "
                              f"{orig.get('availability')!r} is unknown.")
            if orig.get("availability") in ("present", "redacted", "empty") and not isinstance(
                    orig.get("text"), str):
                errors.append(f"Question {qid}: original response text is missing.")
    ev = doc.get("evidence_summary")
    if isinstance(ev, dict):
        n_ins = len(doc.get("inspections") or [])
        if ev.get("inspections", {}).get("count") != n_ins:
            errors.append("evidence_summary.inspections.count does not match inspections[].")
        if ev.get("calculations", {}).get("count") != len(doc.get("evidence") or []):
            errors.append("evidence_summary.calculations.count does not match evidence[].")


def _check_usage_rollup(
    errors: list[str],
    label: str,
    row: dict[str, Any],
    invs: list[dict[str, Any]],
    *,
    zero_when_empty: bool,
) -> None:
    """Verify token, coverage-count, and USD totals against ``invs`` (distinguishing None vs 0)."""
    for field_name, cov_name, inv_key in (
        ("prompt_tokens", "prompt_tokens_calls", "prompt_tokens"),
        ("completion_tokens", "completion_tokens_calls", "completion_tokens"),
        ("reasoning_tokens", "reasoning_tokens_calls", "reasoning_tokens"),
        (
            "non_reasoning_completion_tokens",
            "non_reasoning_calls",
            "non_reasoning_completion_tokens",
        ),
    ):
        vals = [inv[inv_key] for inv in invs if _is_nonneg_int(inv.get(inv_key))]
        expected_cov = len(vals)
        if cov_name in row and row.get(cov_name) != expected_cov:
            errors.append(
                f"{label}.{cov_name}={row.get(cov_name)!r} contradicts invocation count "
                f"({expected_cov})."
            )
        if expected_cov > 0:
            expected_sum: int | None = sum(vals)
        elif zero_when_empty and not invs and field_name in ("prompt_tokens", "completion_tokens"):
            expected_sum = 0
        else:
            expected_sum = None
        actual_val = row.get(field_name)
        if actual_val is None and expected_sum is not None:
            errors.append(f"{label}.{field_name} is null, expected {expected_sum}.")
        elif actual_val is not None and expected_sum is None:
            errors.append(
                f"{label}.{field_name} is {actual_val!r}, expected null (unavailable metadata)."
            )
        elif actual_val is not None and expected_sum is not None and actual_val != expected_sum:
            errors.append(
                f"{label}.{field_name}={actual_val!r} contradicts summed invocations "
                f"({expected_sum})."
            )

    costs = [float(inv["cost_usd"]) for inv in invs if _is_finite_nonneg_num(inv.get("cost_usd"))]
    expected_cost_cov = len(costs)
    if "cost_known_calls" in row and row.get("cost_known_calls") != expected_cost_cov:
        errors.append(
            f"{label}.cost_known_calls={row.get('cost_known_calls')!r} contradicts invocations "
            f"({expected_cost_cov})."
        )
    expected_usd: float | None = (
        round(sum(costs), 6)
        if expected_cost_cov > 0
        else (0.0 if (zero_when_empty and not invs) else None)
    )
    actual_usd = row.get("reported_usd")
    if actual_usd is None and expected_usd is not None:
        errors.append(f"{label}.reported_usd is null, expected {expected_usd:.6f}.")
    elif actual_usd is not None and expected_usd is None:
        errors.append(f"{label}.reported_usd is {actual_usd!r}, expected null (unknown cost).")
    elif actual_usd is not None and expected_usd is not None:
        if (
            not _is_finite_nonneg_num(actual_usd)
            or abs(float(actual_usd) - expected_usd) > _USD_TOL
        ):
            errors.append(
                f"{label}.reported_usd={actual_usd!r} contradicts summed invocations "
                f"({expected_usd:.6f})."
            )


def _md_escape_cell(text: Any) -> str:
    """Escape pipe delimiters, newlines, and HTML brackets for safe Markdown tables."""
    s = str(text if text is not None else "—")
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = s.replace("|", "\\|").replace("\r\n", " ").replace("\n", " ")
    return s


def _md_code_fence(text: str, lang: str = "json") -> str:
    fence = "````" if "```" in text else "```"
    return f"{fence}{lang}\n{text}\n{fence}"


def _md_outcome_line(q: dict[str, Any]) -> str:
    """Separate execution outcome, conversational intent/basis and evidence (WB-25)."""
    ev_n = len(q.get("evidence_ids") or [])
    parts = [
        f"execution `{q.get('status')}` / `{q.get('termination')}`",
    ]
    if "intent" in q and q.get("intent") is not None:
        sig = q.get("intent_signal") if isinstance(q.get("intent_signal"), dict) else {}
        parts.append(
            f"intent `{q.get('intent')}` (basis `{q.get('intent_basis')}`, "
            f"signal `{sig.get('status', 'unrecorded')}`) · next action "
            f"`{q.get('next_action')}`"
        )
        inf = q.get("intent_inference") if isinstance(q.get("intent_inference"), dict) else None
        if q.get("intent_basis") == "inferred" and inf:
            parts.append(f"inference rule `{inf.get('rule')}` (approximate)")
    else:
        parts.append("intent not recorded (legacy record)")
    parts.append(f"new ThermalFEA evidence: {ev_n}")
    return " · ".join(_md_escape_cell(p) for p in parts)


def _md_history_line(q: dict[str, Any]) -> str:
    """Describe the recorded history projection without retrofitting legacy claims (WB-23)."""
    proj = q.get("history_projection")
    if not isinstance(proj, dict):
        ctx = q.get("context") or []
        proj = next(
            (c.get("history_projection") for c in ctx if isinstance(c, dict)
             and isinstance(c.get("history_projection"), dict)),
            None,
        )
    if not isinstance(proj, dict):
        return "not recorded"
    mode = proj.get("history_mode")
    inc = proj.get("included_count")
    ptp = proj.get("prior_tool_payloads")
    if isinstance(ptp, dict):
        req = "on" if ptp.get("requested") else "off"
        tool_txt = (
            f"prior raw tool payloads requested {req}, effective excluded "
            f"(`{ptp.get('exclusion_reason')}`)"
        )
    else:
        req = "on" if proj.get("retain_prior_tool_payloads") else "off"
        tool_txt = f"prior raw tool payloads requested {req}, effective not recorded"
    return _md_escape_cell(f"`{mode}` · {inc} earlier exchange(s) · {tool_txt}")


def render_investigation_markdown(doc: dict[str, Any]) -> str:
    """Render a human-readable Markdown report strictly from the canonical JSON export."""
    exp = doc.get("export") or {}
    env = doc.get("environment") or {}
    src = doc.get("source") or {}
    auth = doc.get("authority") or {}
    usage = doc.get("usage") or {}
    lines: list[str] = []

    lines.append("# ThermalFEA Workbench Investigation Export")
    lines.append("")
    lines.append(f"- **Schema:** `{exp.get('schema', EXPORT_SCHEMA)}`")
    lines.append(
        f"- **Export ID:** `{exp.get('export_id')}` · **UTC:** `{exp.get('exported_at_utc')}`"
    )
    lines.append(
        f"- **Mode:** `{exp.get('mode')}` · **Simulated:** `{exp.get('is_simulated')}` · "
        f"**Complete:** `{exp.get('complete')}`"
    )
    lines.append(
        f"- **Conversation ID:** `{exp.get('conversation_id')}` · "
        f"**App version:** `{exp.get('app_version')}` · "
        f"**Git SHA:** `{exp.get('git_sha') or 'unavailable'}`"
    )
    lines.append("")

    lines.append("## 1. Experiment Setup & Prerequisites")
    lines.append("")
    lines.append(
        f"- **Source:** `{src.get('source_identity')}` "
        f"({src.get('model_name') or 'name withheld'}, "
        f"revision `{rev_name(src.get('revision'))}`)"
    )
    lines.append(
        f"- **Physical digest:** `{src.get('physical_digest') or 'unavailable'}` "
        f"(`{src.get('physical_digest_algorithm')}`)"
    )
    unit_int = env.get("unit_conventions", {}).get("internal")
    lines.append(
        f"- **Environment:** {env.get('os_family')} · Python `{env.get('python_version')}` · "
        f"Geometry `{env.get('geometry_backend')}` · Units `{unit_int}`"
    )
    lines.append(f"- **Reconstruction:** {src.get('reconstruction_instructions')}")
    lines.append(
        f"- **Authority:** `{', '.join(auth.get('powers') or ['read_only'])}` · "
        f"Tools: `{', '.join(auth.get('tool_allowlist') or [])}` · "
        f"Consent UTC: `{auth.get('consent_timestamp_utc') or 'none'}`"
    )
    lines.append("")

    profiles = doc.get("profiles") or []
    lines.append("## 2. Profiles Used")
    lines.append("")
    if profiles:
        lines.append(
            "| Profile ref | Name | Model | Effort | Max out | History "
            "| Guard (calls/tools/repeat) |"
        )
        lines.append("| --- | --- | --- | --- | ---: | --- | --- |")
        for p in profiles:
            st = p.get("settings") or {}
            pref = f"{p.get('profile_id')}:v{p.get('revision')}"
            lines.append(
                f"| `{_md_escape_cell(pref)}` | {_md_escape_cell(p.get('name'))} "
                f"| `{_md_escape_cell(st.get('model'))}` "
                f"| {_md_escape_cell(st.get('reasoning_effort') or 'provider default')} "
                f"| {st.get('max_output_tokens')} "
                f"| {_md_escape_cell(st.get('history_mode'))} "
                f"| {st.get('max_provider_calls_per_ask')}/"
                f"{st.get('max_tool_calls_per_ask')}/{st.get('repeated_failure_guard')} |"
            )
    else:
        lines.append("_No profiles recorded in this conversation._")
    lines.append("")

    transitions = doc.get("transitions") or []
    lines.append("## 3. Model & Settings Transitions")
    lines.append("")
    if transitions:
        lines.append("| UTC | Effective Q | Old model | New model | Action | Mode |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for t in transitions:
            lines.append(
                f"| `{_md_escape_cell(t.get('ts_utc'))}` | Q{t.get('effective_question_order')} "
                f"| `{_md_escape_cell(t.get('old_model') or 'none')}` "
                f"| `{_md_escape_cell(t.get('new_model'))}` "
                f"| {_md_escape_cell(t.get('user_action'))} "
                f"| {_md_escape_cell(t.get('continuation_mode'))} |"
            )
    else:
        lines.append("_No mid-conversation profile switches occurred._")
    lines.append("")

    lines.append("## 4. Per-Question Timeline & Tool Outcomes")
    lines.append("")
    questions = doc.get("questions") or []
    if not questions:
        lines.append("_No questions recorded in this conversation._")
        lines.append("")
    for q in questions:
        lines.append(
            f"### Q{q.get('order')} · `{q.get('question_id')}` ({q.get('status')})"
        )
        lines.append("")
        lines.append(f"- **Question:** {_md_escape_cell(q.get('user_text'))}")
        lines.append(
            f"- **Profile:** `{q.get('profile_ref')}` · "
            f"**Source rev:** `{rev_name(q.get('source_revision'))}` · "
            f"**References:** `{', '.join(q.get('attached_object_ids') or []) or 'none'}`"
        )
        lines.append(f"- **Outcome:** {_md_outcome_line(q)}")
        lines.append(f"- **History sent:** {_md_history_line(q)}")
        if q.get("invocations"):
            lines.append("")
            lines.append(
                "| Call # | Requested → Actual model | Finish | Input "
                "| Output (Reason / Other) | Cost USD | Time |"
            )
            lines.append("| ---: | --- | --- | ---: | ---: | ---: | ---: |")
            for inv in q["invocations"]:
                req_m = str(inv.get("requested_model") or "")
                rep_m = (
                    inv.get("provider_reported_model")
                    if "provider_reported_model" in inv
                    else inv.get("actual_model")
                )
                id_st = inv.get("model_identity_status") or classify_model_identity(req_m, rep_m)
                if not rep_m or id_st == "unreported":
                    m_str = f"Requested: {req_m} (provider unreported)" if req_m else "unreported"
                elif id_st == "mismatch":
                    m_str = f"{req_m} → {rep_m} (mismatch)"
                elif id_st == "accepted_canonical_variant":
                    m_str = f"{req_m} → {rep_m} (canonical variant)"
                else:
                    m_str = str(rep_m)
                r_tok = inv.get("reasoning_tokens")
                nr_tok = inv.get("non_reasoning_completion_tokens")
                ct_v = inv.get("completion_tokens")
                pt_v = inv.get("prompt_tokens")
                out_str = (
                    f"{ct_v} ({r_tok} / {nr_tok})"
                    if ct_v is not None and r_tok is not None
                    else str(ct_v if ct_v is not None else "unavailable")
                )
                pt_str = str(pt_v) if pt_v is not None else "unavailable"
                cost_s = _usd_decimal(inv.get("cost_usd")) or "unknown"
                lines.append(
                    f"| {inv.get('invocation_index')} | `{_md_escape_cell(m_str)}` "
                    f"| {_md_escape_cell(inv.get('finish_reason'))} "
                    f"| {pt_str} | {_md_escape_cell(out_str)} | {cost_s} "
                    f"| {inv.get('elapsed_ms')} ms |"
                )
        if q.get("attempts"):
            lines.append("")
            lines.append(
                "| Attempt # | Call # | Tool | Outcome | Summary / Recovery | Evidence ID |"
            )
            lines.append("| ---: | ---: | --- | --- | --- | --- |")
            for att in q["attempts"]:
                rec = att.get("recovery") or {}
                note = att.get("summary") or ""
                if rec.get("summary"):
                    note = f"{note} — {rec['summary']}"
                lines.append(
                    f"| {att.get('attempt_index')} | {att.get('invocation_index')} "
                    f"| `{_md_escape_cell(att.get('tool'))}` "
                    f"| {_md_escape_cell(att.get('status'))} "
                    f"| {_md_escape_cell(note)} "
                    f"| `{_md_escape_cell(att.get('calculation_id') or '—')}` |"
                )
        if q.get("response_text"):
            lines.append("")
            lines.append("**Assistant response (model interpretation; not tool evidence):**")
            lines.append("")
            lines.append(_md_code_fence(str(q["response_text"]), lang="text"))
        lines.append("")

    lines.append("## 5. Verified Tool Evidence (SI Units)")
    lines.append("")
    ev_list = doc.get("evidence") or []
    if ev_list:
        lines.append(
            "| Evidence ID | Executed case (literal) | Heat rate `Q` | Joint drop `ΔT` "
            "| Total `R` | Assistant applicability note |"
        )
        lines.append("| --- | --- | ---: | ---: | ---: | --- |")
        for ev in ev_list:
            out = ev.get("si_outputs") or {}
            lines.append(
                f"| `{_md_escape_cell(ev.get('calculation_id'))}` "
                f"| {_md_escape_cell(ev.get('executed_case'))} "
                f"| {out.get('Q_W'):.2f} W "
                f"| {out.get('dT_joint_K'):.2f} K "
                f"| {out.get('R_total_K_W'):.6f} K/W "
                f"| {_md_escape_cell(ev.get('applicability') or '—')} |"
            )
    else:
        lines.append("_No ThermalFEA tool calculations recorded in this conversation._")
    lines.append("")
    ins_list = doc.get("inspections") or []
    if doc.get("sharing") is not None or ins_list:
        lines.append("### Inspection evidence (recorded model facts, not calculations)")
        lines.append("")
        if ins_list:
            lines.append(
                "| Inspection ID | Question | Attempt | Tool | Matched objects | Complete |"
            )
            lines.append("| --- | --- | ---: | --- | --- | --- |")
            for ins in ins_list:
                matched = ", ".join(str(m) for m in (ins.get("matched_ids") or [])[:6])
                more = len(ins.get("matched_ids") or []) - 6
                lines.append(
                    f"| `{_md_escape_cell(ins.get('inspection_id'))}` "
                    f"| `{_md_escape_cell(ins.get('source_question_id'))}` "
                    f"| {ins.get('source_attempt_index')} "
                    f"| `{_md_escape_cell(ins.get('tool'))}` "
                    f"| {_md_escape_cell(matched)}{f' (+{more})' if more > 0 else ''} "
                    f"| {'yes' if ins.get('complete') else 'partial'} |"
                )
        else:
            lines.append("_No inspection evidence recorded._")
        lines.append("")
    props = doc.get("proposals")
    if props is not None:
        lines.append("### Assistant proposals (owner review and decisions)")
        lines.append("")
        if props:
            lines.append("| Proposal ID | Question | Attempt | Tool | Study | Owner decisions |")
            lines.append("| --- | --- | ---: | --- | --- | --- |")
            for pr in props:
                decs = "; ".join(_md_decision(d) for d in pr.get("decisions") or []) or (
                    "none recorded")
                lines.append(
                    f"| `{_md_escape_cell(pr.get('proposal_id'))}` "
                    f"| `{_md_escape_cell(pr.get('source_question_id'))}` "
                    f"| {pr.get('source_attempt_index')} "
                    f"| `{_md_escape_cell(pr.get('tool'))}` "
                    f"| `{_md_escape_cell(pr.get('study_key'))}` "
                    f"| {_md_escape_cell(decs)} |")
        else:
            lines.append("_No assistant proposals recorded._")
        lines.append("")
    ops = doc.get("native_operations")
    if ops is not None:
        lines += ["### ThermalFEA operations requested by the assistant", ""]
        if ops:
            lines += ["| Operation | Question | Attempt | Tool | Revision | Outcome "
                      "| Computed by |", "| --- | --- | ---: | --- | --- | --- | --- |"]
            for op in ops:
                outcome = str(op.get("outcome")) + (
                    f" ({op.get('error_code')})" if op.get("error_code") else "")
                lines.append(
                    f"| `{_md_escape_cell(op.get('native_operation_id'))}` "
                    f"| `{_md_escape_cell(op.get('source_question_id'))}` "
                    f"| {op.get('source_attempt_index')} | `{_md_escape_cell(op.get('tool'))}` "
                    f"| {rev_name(op.get('study_revision'))} | {_md_escape_cell(outcome)} "
                    f"| {_md_escape_cell(op.get('computed_by'))} |")
        else:
            lines.append("_No operations requested._")
        lines.append("")
    sharing = doc.get("sharing")
    if sharing is not None:
        lines.append("### Sharing scope (imported source)")
        lines.append("")
        lines.append(
            f"- **Grant:** `{sharing.get('grant_id')}` · scope `{sharing.get('scope_id')}` "
            f"v{sharing.get('scope_version')} · destination {sharing.get('destination')} · "
            f"model `{sharing.get('model')}` · revoked: {sharing.get('revoked')}"
        )
        lines.append(
            f"- **Snapshot:** `{sharing.get('snapshot_id')}` · projection digest "
            f"`{str(sharing.get('projection_digest') or '')[:16]}…`"
        )
        cats = sharing.get("sent_categories") or {}
        lines.append(
            "- **Actually sent:** "
            + (", ".join(f"{k} ×{v}" for k, v in cats.items()) if cats else "nothing")
        )
        lines.append("")

    lines.append("## 6. Usage & Coverage Summary")
    lines.append("")
    conv_u = usage.get("conversation") or {}
    srv = usage.get("server_aggregate") or {}
    nrt_c = conv_u.get("non_reasoning_completion_tokens")
    lines.append(
        f"- **Conversation totals:** {conv_u.get('provider_calls', 0)} model call(s) · "
        f"Input: `{conv_u.get('prompt_tokens')}` · Completion: `{conv_u.get('completion_tokens')}` "
        f"(Reasoning: `{conv_u.get('reasoning_tokens')}`, Non-reasoning: `{nrt_c}`) · "
        f"Reported USD: `{conv_u.get('reported_usd_decimal') or 'unknown'}`"
    )
    sim_srv = srv.get("simulated", {})
    lines.append(
        f"- **Server real aggregate:** calls={srv.get('real', {}).get('provider_calls', 0)}, "
        f"reported USD=`{srv.get('real', {}).get('reported_usd_decimal') or 'unknown'}`, "
        f"interrupted={srv.get('real', {}).get('interrupted_questions', 0)}, "
        f"unobserved={srv.get('real', {}).get('unobserved_in_flight_calls', 0)}"
    )
    lines.append(
        f"- **Server simulated aggregate:** calls={sim_srv.get('provider_calls', 0)}, "
        f"reported USD=`{sim_srv.get('reported_usd_decimal') or 'unknown'}`, "
        f"interrupted={sim_srv.get('interrupted_questions', 0)}, "
        f"unobserved={sim_srv.get('unobserved_in_flight_calls', 0)}"
    )
    lines.append("")

    lines.append("## 7. Redactions, Availability & Limitations")
    lines.append("")
    red = doc.get("redactions") or {}
    lines.append(f"- **Sharing notice:** {red.get('sharing_warning')}")
    for lim in doc.get("limitations") or []:
        lines.append(f"- {lim}")
    if doc.get("availability"):
        lines.append("")
        lines.append("### Missing / Unavailable Fields")
        for av in doc["availability"][:40]:
            p_cell = _md_escape_cell(av.get("path"))
            r_cell = _md_escape_cell(av.get("reason"))
            lines.append(f"- `{p_cell}`: {r_cell}")
    lines.append("")

    lines.append("## 8. JSON ID Crosswalk")
    lines.append("")
    lines.append("| Entity | ID | JSON path |")
    lines.append("| --- | --- | --- |")
    for p in profiles:
        pref = f"{p.get('profile_id')}:v{p.get('revision')}"
        lines.append(f"| Profile | `{_md_escape_cell(pref)}` | `profiles[]` |")
    for q in questions:
        qid_c = _md_escape_cell(q.get("question_id"))
        lines.append(f"| Question Q{q.get('order')} | `{qid_c}` | `questions[]` |")
    for ev in ev_list:
        lines.append(
            f"| Evidence | `{_md_escape_cell(ev.get('calculation_id'))}` | `evidence[]` |"
        )
    for ins in doc.get("inspections") or []:
        lines.append(
            f"| Inspection | `{_md_escape_cell(ins.get('inspection_id'))}` | `inspections[]` |"
        )
    for pr in doc.get("proposals") or []:
        lines.append(
            f"| Proposal | `{_md_escape_cell(pr.get('proposal_id'))}` | `proposals[]` |"
        )
    lines.append("")
    lines.extend(_md_requests_sections(doc))
    return "\n".join(lines)


def _md_decision(d: dict[str, Any]) -> str:
    """One owner decision on an assistant proposal, with its native links."""
    parts = [str(d.get("decision"))]
    for key, label in (("native_proposal_id", "review"), ("revision", ""),
                       ("approval_id", "approval"), ("journal_seq", "journal")):
        if d.get(key) is not None:
            parts.append(f"{label} {d[key]}" if label else rev_name(d[key]))
    if d.get("owner_corrections"):
        parts.append("owner corrected " + ", ".join(d["owner_corrections"]))
    return " ".join(parts)


def _md_ids(xs: Any) -> str:
    return ", ".join(f"`{_md_escape_cell(x)}`" for x in xs or []) or "none"


def _md_requests_sections(doc: dict[str, Any]) -> list[str]:
    """2C.2A sections: ordered model calls, original replies, shared content, build."""
    from .workbench_requests import fence_for

    out: list[str] = ["## 9. Model Calls (as sent) & Original Responses", ""]
    out.append("Each call lists the request in array order. Message text is stored once in "
               "section 10 and referenced by entry ID; *new* means first sent in this "
               "conversation, *repeated* means sent again. The JSON is canonical.")
    out.append("")
    for q in doc.get("questions") or []:
        reqs = q.get("requests") or []
        resps = {r.get("invocation_index"): r for r in q.get("responses") or []}
        if not reqs and not resps:
            continue
        out.append(f"### Q{q.get('order')} · `{q.get('question_id')}`")
        out.append("")
        for rq in reqs:
            inv = rq.get("invocation_index")
            bc = rq.get("byte_counts") or {}
            out.append(
                f"#### Call #{inv} · `{rq.get('request_record_id')}` · state `{rq.get('state')}`"
                f" · model `{rq.get('model')}` · transport `{rq.get('transport')}`"
                f" · body {bc.get('body_bytes', 'n/a')} bytes")
            out.append("")
            for m in rq.get("messages") or []:
                extra = []
                if m.get("tool_call_ids"):
                    extra.append("tool calls " + ", ".join(m["tool_call_ids"]))
                if m.get("tool_call_id"):
                    extra.append(f"result for {m['tool_call_id']}")
                if m.get("evidence_ids"):
                    extra.append("evidence " + ", ".join(m["evidence_ids"]))
                if m.get("source_question_id"):
                    extra.append(f"from {m['source_question_id']}")
                out.append(
                    f"{m.get('ordinal')}. `{m.get('role')}` · {m.get('origin')} · "
                    f"{m.get('inclusion')} · {m.get('availability')} · {m.get('bytes')} bytes · "
                    f"entry `{m.get('entry_id')}`" + (f" · {'; '.join(extra)}" if extra else ""))
            if rq.get("tools"):
                out.append("")
                out.append("Tools field: " + ", ".join(
                    f"`{t.get('name')}` (`{t.get('entry_id')}`, {t.get('inclusion')})"
                    for t in rq["tools"]))
            for ex in rq.get("exclusions") or []:
                out.append(f"- Excluded: {_md_escape_cell(ex.get('kind'))} "
                           f"`{_md_escape_cell(ex.get('id') or ex.get('question_id'))}` "
                           f"({_md_escape_cell(ex.get('reason'))})")
            vis = rq.get("evidence_visibility")
            if isinstance(vis, dict):  # 2C.2A.2; older records have none (stated as unknown)
                out.append("- Evidence in this call: current question "
                           f"{_md_ids(vis.get('current_turn'))}; earlier results supplied "
                           f"{_md_ids(vis.get('supplied_prior'))}")
                for g in vis.get("excluded_prior") or []:
                    out.append(f"- Earlier results recorded locally, not sent "
                               f"({_md_escape_cell(g.get('reason'))}): {_md_ids(g.get('ids'))}")
            elif doc.get("inspections"):
                out.append("- Evidence visibility: not recorded (record predates 2C.2A.2)")
            out.append("")
            rs = resps.get(inv)
            if rs is not None:
                orig = rs.get("original") or {}
                out.append(f"Original response for call #{inv}: availability "
                           f"`{orig.get('availability')}`, {orig.get('bytes')} bytes"
                           + (" · transformations: " + "; ".join(rs.get("transformations") or [])
                              if rs.get("transformations") else ""))
                if isinstance(orig.get("text"), str):
                    f = fence_for(orig["text"])
                    out.append("")
                    out.append(f"{f}text original q={q.get('question_id')} call={inv}")
                    out.append(orig["text"])
                    out.append(f)
                out.append("")
    out.append("## 10. Request Content (shared entries)")
    out.append("")
    for eid, e in sorted((doc.get("request_content") or {}).items()):
        out.append(f"### `{eid}` · {e.get('kind')} · {e.get('role')}")
        if e.get("text") is None:
            out.append("")
            out.append(f"_Text withheld ({e.get('availability') or 'not stored'})._"
                       + (f" Instruction `{e.get('instruction_id')}`." if e.get('instruction_id')
                          else ""))
        else:
            f = fence_for(e["text"])
            out.append("")
            out.append(f"{f}text entry={eid}")
            out.append(e["text"])
            out.append(f)
        out.append("")
    b = doc.get("build") or {}
    ev = doc.get("evidence_summary") or {}
    out.append("## 11. Build & Evidence Summary")
    out.append("")
    out.append(f"- **Commit:** `{b.get('commit') or 'unavailable'}` · dirty: "
               f"`{b.get('dirty') if b.get('dirty') is not None else 'unknown'}`"
               + (f" ({b['commit_unavailable_reason']})" if b.get("commit_unavailable_reason")
                  else ""))
    se = doc.get("solver_execution") or {}
    out.append(f"- **Solver execution:** finite element {se.get('finite_element')}; "
               f"analytical {se.get('analytical')}")
    out.append(f"- **Evidence:** {ev.get('calculations', {}).get('count', 0)} calculation(s), "
               f"{ev.get('inspections', {}).get('count', 0)} inspection(s)")
    out.append("")
    return out


def _md_fenced_blocks(md: str, tag: str) -> dict[str, str]:
    """Extract exact text of fenced blocks whose info string starts with ``text <tag>``."""
    found: dict[str, str] = {}
    lines = md.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip("`")
        n = len(line) - len(stripped)
        if n >= 3 and stripped.startswith(f"text {tag}"):
            fence = "`" * n
            j = i + 1
            while j < len(lines) and lines[j] != fence:
                j += 1
            found[stripped[len("text "):]] = "\n".join(lines[i + 1:j])
            i = j + 1
            continue
        i += 1
    return found


def validate_markdown_correspondence(doc: dict[str, Any], md: str) -> list[str]:
    """2C.2A: every stored original reply and content entry round-trips exactly."""
    errors: list[str] = []
    origs = _md_fenced_blocks(md, "original")
    for q in doc.get("questions") or []:
        for rs in q.get("responses") or []:
            text = (rs.get("original") or {}).get("text")
            if not isinstance(text, str):
                continue
            key = f"original q={q.get('question_id')} call={rs.get('invocation_index')}"
            if origs.get(key) != text:
                errors.append(f"Markdown original response differs from JSON at {key}.")
        for rq in q.get("requests") or []:
            if f"`{rq.get('request_record_id')}`" not in md:
                errors.append(f"Markdown is missing request {rq.get('request_record_id')}.")
    entries = _md_fenced_blocks(md, "entry")
    for eid, e in (doc.get("request_content") or {}).items():
        if isinstance(e.get("text"), str) and entries.get(f"entry={eid}") != e["text"]:
            errors.append(f"Markdown content entry {eid} differs from JSON.")
    return errors
