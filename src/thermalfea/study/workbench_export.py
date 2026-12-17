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
import platform
import subprocess
from pathlib import Path
from typing import Any

from .workbench_analytical import build_tool_catalog_snapshot
from .workbench_trace import EVENT_SCHEMA, redact_text, utc_now_iso

EXPORT_SCHEMA = "thermalfea-investigation/1"
REDACTION_POLICY_VERSION = "workbench-redaction/1"
INSTRUCTION_VERSION = "workbench-wall-system/2c0"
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


def _git_metadata() -> tuple[str | None, bool | None]:
    """Return ``(git_sha, git_dirty)`` if available, else ``(None, None)``."""
    repo_root = Path(__file__).resolve().parents[3]
    if not (repo_root / ".git").exists():
        return None, None
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root),
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            text=True,
        ).strip()
        porcelain = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=str(repo_root),
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            text=True,
        ).strip()
        return (sha or None), bool(porcelain)
    except Exception:  # noqa: BLE001
        return None, None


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
) -> dict[str, Any]:
    """Assemble a complete, sanitized ``thermalfea-investigation/1`` JSON document."""
    exported_at = utc_now_iso()
    app_version = _pkg_version("thermalfea") or "0.1.0"
    git_sha, git_dirty = _git_metadata()
    prompt_sha256 = hashlib.sha256(system_prompt_text.encode("utf-8")).hexdigest()
    catalog = build_tool_catalog_snapshot()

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
    if meta.get("study_id") is None:
        availability.append({
            "path": "source.study_id",
            "reason": "Source was loaded without a persistent study identifier.",
        })

    cutoff_by_q: dict[str, int] = {}
    any_incomplete = False
    changed_providers: list[dict[str, Any]] = []
    questions_out: list[dict[str, Any]] = []
    for q in questions_data:
        qid = str(q["question_id"])
        evs = q.get("events") or []
        last_seq = int(evs[-1]["seq"]) if evs else 0
        cutoff_by_q[qid] = last_seq
        if q.get("incomplete"):
            any_incomplete = True
            availability.append({
                "path": f"questions[{qid}].events",
                "reason": (
                    f"Question {qid} ended in status={q.get('status')!r} "
                    f"(cutoff seq={last_seq}); stream may be incomplete."
                ),
            })
        for inv in q.get("invocations") or []:
            if inv.get("model_mismatch"):
                changed_providers.append({
                    "question_id": qid,
                    "invocation_index": inv.get("invocation_index"),
                    "requested_model": inv.get("requested_model"),
                    "actual_model": inv.get("actual_model"),
                })
            if inv.get("cost_usd") is None:
                availability.append({
                    "path": f"questions[{qid}].invocations[{inv.get('invocation_index')}].cost_usd",
                    "reason": "Provider response omitted usage.cost.",
                })
            if inv.get("upstream_provider") is None:
                availability.append({
                    "path": (
                        f"questions[{qid}].invocations[{inv.get('invocation_index')}]"
                        ".upstream_provider"
                    ),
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
        "ThermalFEA Workbench 2C.0 analytical calculations use 1D steady series conduction and "
        "do not represent finite-element (FEM) solutions.",
        "Input context category token counts are UTF-8 byte-proportional largest-remainder "
        "allocations of reported prompt tokens, not independent vendor tokenization.",
    ]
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
                "version": INSTRUCTION_VERSION,
                "sha256": prompt_sha256,
                "template_id": INSTRUCTION_TEMPLATE_ID,
                "repository_revision": git_sha,
                "reconstruction_reference": (
                    f"{INSTRUCTION_TEMPLATE_ID} @ {git_sha or 'local-checkout'}"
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

    return _sanitize_export_obj(doc, api_key)


def validate_investigation_export(doc: Any) -> list[str]:
    """Validate required sections, referential integrity, and redaction boundaries (C15)."""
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
    if not isinstance(exp, dict) or not exp.get("export_id") or not exp.get("exported_at_utc"):
        errors.append("export metadata must include export_id and exported_at_utc.")

    # Verify environment excludes host/user/path leakage
    env = doc["environment"]
    for forbidden in ("username", "hostname", "home_dir", "local_path"):
        if forbidden in env:
            errors.append(f"environment must not include {forbidden!r}.")

    # Verify instructions never expose private prompt body
    inst_ids: set[str] = set()
    for inst in doc["instructions"]:
        inst_ids.add(str(inst.get("instruction_id") or ""))
        if "body" in inst or "content" in inst or "prompt" in inst:
            errors.append("instructions[] must not include raw prompt body.")

    # Index profiles, catalogs, and evidence for referential integrity
    prof_keys: set[str] = {
        f"{p.get('profile_id')}:v{p.get('revision')}" for p in doc["profiles"]
    }
    cat_ids: set[str] = {str(c.get("catalog_id") or "") for c in doc["tool_catalogs"]}
    ev_by_id: dict[str, dict[str, Any]] = {
        str(e.get("calculation_id") or ""): e for e in doc["evidence"]
    }

    # Verify no access handles leaked into source or authority
    src = doc["source"]
    if "snapshot_handle" in src:
        errors.append("source must not contain transient snapshot_handle.")
    auth = doc["authority"]
    for forbidden in ("csrf_token", "api_key", "bearer_token", "snapshot_handle"):
        if forbidden in auth:
            errors.append(f"authority must not contain {forbidden!r}.")

    # Verify per-question sequence ordering and cross-references
    completed_attempt_calc_ids: set[str] = set()
    for q in doc["questions"]:
        qid = str(q.get("question_id") or "")
        pref = q.get("profile_ref")
        if pref and pref not in prof_keys:
            errors.append(f"Question {qid} references unknown profile_ref {pref!r}.")
        seqs = [int(ev.get("seq", -1)) for ev in q.get("events") or []]
        if seqs != sorted(seqs) or len(seqs) != len(set(seqs)):
            errors.append(f"Question {qid} events are not strictly ordered and unique.")
        for inv in q.get("invocations") or []:
            if inv.get("instruction_id") and inv["instruction_id"] not in inst_ids:
                errors.append(f"Invocation in {qid} references unknown instruction_id.")
            if inv.get("catalog_id") and inv["catalog_id"] not in cat_ids:
                errors.append(f"Invocation in {qid} references unknown catalog_id.")
        for att in q.get("attempts") or []:
            cid = att.get("calculation_id")
            if cid:
                if cid not in ev_by_id:
                    errors.append(f"Attempt in {qid} references missing evidence {cid!r}.")
                elif att.get("status") == "ok":
                    completed_attempt_calc_ids.add(str(cid))
        for cid in q.get("evidence_ids") or []:
            if cid not in ev_by_id:
                errors.append(f"Question {qid} references missing evidence {cid!r}.")

    for cid in ev_by_id:
        if cid not in completed_attempt_calc_ids:
            errors.append(f"Evidence {cid!r} does not resolve to a completed tool attempt.")

    usage = doc["usage"]
    if not isinstance(usage.get("server_aggregate"), dict) or not (
        "real" in usage["server_aggregate"] and "simulated" in usage["server_aggregate"]
    ):
        errors.append("usage.server_aggregate must separate 'real' and 'simulated' counters.")

    return errors


def _md_escape_cell(text: Any) -> str:
    """Escape pipe delimiters, newlines, and HTML brackets for safe Markdown tables."""
    s = str(text if text is not None else "—")
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = s.replace("|", "\\|").replace("\r\n", " ").replace("\n", " ")
    return s


def _md_code_fence(text: str, lang: str = "json") -> str:
    fence = "````" if "```" in text else "```"
    return f"{fence}{lang}\n{text}\n{fence}"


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
        f"- **Source:** `{src.get('source_identity')}` ({src.get('model_name')}, "
        f"revision `r{src.get('revision')}`)"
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
            f"**Source rev:** `r{q.get('source_revision')}` · "
            f"**References:** `{', '.join(q.get('attached_object_ids') or []) or 'none'}`"
        )
        if q.get("invocations"):
            lines.append("")
            lines.append(
                "| Call # | Requested → Actual model | Finish | Input "
                "| Output (Reason / Other) | Cost USD | Time |"
            )
            lines.append("| ---: | --- | --- | ---: | ---: | ---: | ---: |")
            for inv in q["invocations"]:
                m_str = (
                    f"{inv.get('requested_model')} → {inv.get('actual_model')}"
                    if inv.get("actual_model") != inv.get("requested_model")
                    else str(inv.get("actual_model") or inv.get("requested_model"))
                )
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
    lines.append("")
    return "\n".join(lines)
