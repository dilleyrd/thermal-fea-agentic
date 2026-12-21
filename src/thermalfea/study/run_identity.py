"""Which saved revision a run belongs to, and whether it solves the current one (3A.1, R3).

One rule, shared by the browser editor's status and history, its invalidation preview, the
offline verification command (``read`` and repeat-solve decisions) and the read-only
Workbench projection of editor studies.

Physics alone cannot identify a revision: restoring k = 50 W/(m K) at r3 reproduces the
physical digest of r1, yet only r1 was authorized and solved. A run is therefore *current*
only when every recorded identity agrees with the current saved baseline:

* baseline scope (no variant) and a recorded revision that exists in the study;
* the run's revision equals the current saved revision;
* the run's ``case_hash`` equals that revision's ``model_hash`` (the saved model itself);
* the run's ``basis_physical`` equals that revision's physical digest and the baseline's.

A run whose identity matches an older revision is *historical* even when its physics match.
Missing identity is ``unbound`` (legacy record: never current, never relinked) and
disagreeing identity is ``conflict``. Lifecycle (queued, running, complete, failed ...) is
reported separately.

Evidence is a third, separate axis (3A.1 correction, C4). A *recorded* complete run solves a
revision only when its stored results are **verified** by :func:`check_evidence`: the results
file opens, names the job's own results run ID, reports a complete and converged last step,
stores a nonempty mesh with an aligned temperature field and a heat-flow reaction for every
fixed-temperature condition, and the run folder's ``case.tfea`` is byte-identical to the
recorded case hash with the recorded physical basis. Unreadable, substituted or failed
evidence never contributes to solved status, while the run keeps its revision binding.
The header, dataset shapes and last convergence flag are checked first (preliminary); only
then are the mesh, the final temperature row and the named reactions actually decoded, once
per result and case file identity (cached), so a refresh never re-reads field data and a
damaged compressed chunk behind a valid header is never called verified. Without
a study record (metadata-only projection) evidence is ``pending``: "recorded complete,
verification pending", never solved.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from typing import Any

from .jobs import results_path
from .record import StudyRecord, physical_digest

#: binding values
CURRENT, HISTORICAL, UNBOUND, CONFLICT, VARIANT = (
    "current", "historical", "unbound", "conflict", "variant")
#: evidence values (separate from binding and lifecycle)
VERIFIED, INVALID, UNAVAILABLE, PENDING, NOT_APPLICABLE = (
    "verified", "invalid", "unavailable", "pending", "not_applicable")

#: the required readback checks shared by the editor, the CLI and repeat-solve decisions
EVIDENCE_CHECKS = ("results_readable", "job_matches_file_run_id", "complete", "converged",
                   "stored_case_matches_hash", "basis_matches_case", "mesh_nonempty",
                   "field_aligned", "reactions_present", "required_data_readable")

_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 512


def _stat_key(path: Any) -> tuple[Any, ...] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    # change time and file index too: a copy that preserves size and mtime is still new
    return (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)


def _header_checks(h5: Any, case_text: str | None, run: dict[str, Any]
                   ) -> tuple[dict[str, bool], list[str]]:
    """Header-only checks of one open results file (no field array is read)."""
    import h5py  # local: keeps this module cheap to import

    checks: dict[str, bool] = dict.fromkeys(EVIDENCE_CHECKS, False)
    problems: list[str] = []
    with h5py.File(h5, "r") as f:
        attrs = f["meta"].attrs
        int(attrs["schema_version"])
        checks["results_readable"] = True
        file_rid = str(attrs["run_id"]) if "run_id" in attrs else ""
        job_rid = run.get("results_run_id") or ""
        checks["job_matches_file_run_id"] = bool(file_rid) and bool(job_rid) and (
            file_rid == job_rid)
        if not checks["job_matches_file_run_id"]:
            problems.append("the results file belongs to a different run" if file_rid and job_rid
                            else "the run or the results file names no results run ID")
        checks["complete"] = str(attrs.get("status", "")) == "complete"
        if not checks["complete"]:
            problems.append(f"the results file status is {str(attrs.get('status', 'unknown'))!r}")
        conv = f["steps/converged"]
        n_steps = int(conv.shape[0])
        checks["converged"] = n_steps > 0 and bool(conv[n_steps - 1])
        if not checks["converged"]:
            problems.append("the last stored step did not converge" if n_steps
                            else "the results file stores no step")
        n_nodes = int(f["mesh/nodes"].shape[0])
        n_elems = sum(int(g["conn"].shape[0]) for g in f["mesh/blocks"].values())
        checks["mesh_nonempty"] = n_nodes > 0 and n_elems > 0
        if not checks["mesh_nonempty"]:
            problems.append("the stored mesh is empty")
        temp = f["steps/fields"].get("T")
        checks["field_aligned"] = (temp is not None and len(temp.shape) == 2
                                   and int(temp.shape[0]) == n_steps
                                   and int(temp.shape[1]) == n_nodes and n_nodes > 0)
        if not checks["field_aligned"]:
            problems.append("the stored temperature field does not match the mesh and steps")
        stored = {str(ds.attrs.get("name")): int(ds.shape[0]) for ds in f["reactions"].values()}
    case = None
    if case_text is not None:
        sha = hashlib.sha256(case_text.encode("utf-8")).hexdigest()[:20]
        checks["stored_case_matches_hash"] = bool(run.get("case_hash")) and (
            sha == run.get("case_hash"))
        try:
            case = json.loads(case_text)
        except ValueError:
            case = None
    if not checks["stored_case_matches_hash"]:
        problems.append("the run folder's stored case is missing or is not the recorded case")
    if case is not None:
        checks["basis_matches_case"] = bool(run.get("basis_physical")) and (
            physical_digest(case) == run.get("basis_physical"))
        fixed = [b.get("name") for b in case.get("bcs") or []
                 if b.get("type") == "fixed_temperature" and b.get("active", True)]
        checks["reactions_present"] = bool(fixed) and all(
            stored.get(str(n)) == n_steps for n in fixed)
    if not checks["basis_matches_case"]:
        problems.append("the stored case does not have the run's physical basis")
    if not checks["reactions_present"]:
        problems.append("a fixed-temperature reaction is missing from the results")
    return checks, problems


def _read_required(path: Any, case_text: str | None) -> list[str]:
    """Read the data a solution claim rests on, through the normal results reader.

    3A.1 correction (C4, second review): a valid header can hide an unreadable compressed
    field. The mesh, the final temperature row and the final heat flow of every named
    fixed-temperature condition are decoded once (the caller caches the outcome per result
    and case file identity), so a refresh never re-reads them.
    """
    import numpy as np

    from ..post.results import Results

    res = Results(path)
    problems: list[str] = []
    mesh = res.mesh
    if mesh.n_nodes <= 0:
        problems.append("the stored mesh could not be read")
    temp = res.temperature(-1)
    if temp.shape[0] != mesh.n_nodes or not np.all(np.isfinite(temp)):
        problems.append("the final temperature field is not finite or not aligned")
    case = json.loads(case_text) if case_text else {}
    for bc in case.get("bcs") or []:
        if bc.get("type") == "fixed_temperature" and bc.get("active", True):
            q = res.heat_flow(str(bc.get("name")))
            if not np.isfinite(q[-1]):
                problems.append(f"the heat flow of {bc.get('name')} is not finite")
    return problems


def check_evidence(record: StudyRecord, run: dict[str, Any]) -> dict[str, Any]:
    """Validate one recorded complete run's stored results (header only, cached).

    Returns ``{"status": verified | invalid | unavailable | not_applicable, "checks",
    "problems"}``. Never repairs, relinks or writes anything.
    """
    if run.get("state") != "complete":
        return {"status": NOT_APPLICABLE, "checks": {}, "problems": []}
    path = results_path(record, run) if run.get("results") else None
    if path is None:
        return {"status": UNAVAILABLE, "checks": {"results_readable": False},
                "problems": ["the stored results file is missing"]}
    case_path = record.run_dir(run["run_id"]) / "case.tfea"
    key = (_stat_key(path), _stat_key(case_path), run.get("run_id"),
           run.get("results_run_id"), run.get("case_hash"), run.get("basis_physical"))
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return json.loads(json.dumps(hit))
    try:
        case_text = case_path.read_text("utf-8") if case_path.is_file() else None
    except (OSError, UnicodeDecodeError):
        case_text = None
    try:
        checks, problems = _header_checks(path, case_text, run)
    except Exception as exc:  # noqa: BLE001 - any unreadable file is invalid evidence
        checks = dict.fromkeys(EVIDENCE_CHECKS, False)
        problems = [f"the stored results could not be read ({type(exc).__name__})"]
    if all(v for k, v in checks.items() if k != "required_data_readable"):
        # the header is only preliminary: decode the required data before "verified"
        try:
            data_problems = _read_required(path, case_text)
        except Exception as exc:  # noqa: BLE001 - e.g. a corrupted compressed chunk
            data_problems = ["the stored mesh, temperature field or reactions could not be "
                             f"decoded ({type(exc).__name__})"]
        checks["required_data_readable"] = not data_problems
        problems.extend(data_problems)
    out = {"status": VERIFIED if all(checks.values()) else INVALID,
           "checks": checks, "problems": problems}
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[key] = out
    return json.loads(json.dumps(out))


def baseline_revisions(data: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Saved baseline revisions by number (variants excluded)."""
    return {int(r["revision"]): r for r in data.get("revisions") or []
            if r.get("variant") is None and isinstance(r.get("revision"), int)}


def current_revision(data: dict[str, Any]) -> int:
    return max(baseline_revisions(data), default=0)


def revision_physical(data: dict[str, Any], revision: int) -> str | None:
    """Physical digest of one saved revision, from the journal entry that created it."""
    entry = baseline_revisions(data).get(revision)
    if entry is None:
        return None
    pid = entry.get("proposal_id")
    for j in data.get("journal") or []:
        if j.get("variant") is None and (
                (pid and j.get("proposal_id") == pid) or j.get("after_revision") == revision):
            return j.get("after_physical")
    if revision == current_revision(data):
        return (data.get("baseline") or {}).get("physical")
    return None


def classify_run(data: dict[str, Any], run: dict[str, Any], *,
                 record: StudyRecord | None = None) -> dict[str, Any]:
    """Classify one run record against the study's saved revisions (see module docstring).

    Parameters
    ----------
    data : dict
        The study manifest.
    run : dict
        One entry of ``data["runs"]``.
    record : StudyRecord, optional
        When given, a complete run's stored results are verified (:func:`check_evidence`)
        and only verified evidence can solve a revision. Without it (metadata-only views)
        evidence is ``pending`` and nothing is reported as solved.
    """
    reasons: list[str] = []
    lifecycle = run.get("state")
    rev = run.get("revision")
    binding = HISTORICAL
    revs = baseline_revisions(data)
    current = current_revision(data)
    if run.get("variant") is not None:
        binding = VARIANT
        reasons.append("the run belongs to a variant, not the saved baseline")
    elif not isinstance(rev, int) or isinstance(rev, bool):
        binding = UNBOUND
        reasons.append("insufficient identity: the run record names no saved revision")
    elif not run.get("case_hash") or not run.get("basis_physical"):
        binding = UNBOUND
        reasons.append(f"insufficient identity: the run names r{rev} but records no case "
                       "hash or physical basis")
    elif rev not in revs:
        binding = CONFLICT
        reasons.append(f"the run names r{rev}, which is not a saved revision of this study")
    else:
        entry = revs[rev]
        phys = revision_physical(data, rev)
        if run.get("case_hash") != entry.get("model_hash"):
            binding = CONFLICT
            reasons.append(f"the solved case is not the saved model of r{rev} (case hash "
                           "differs from the revision's model hash)")
        if phys is not None and run.get("basis_physical") != phys:
            binding = CONFLICT
            reasons.append(f"the run's physical basis differs from saved r{rev}")
        if binding != CONFLICT:
            base = data.get("baseline") or {}
            if (rev == current and entry.get("model_hash") == base.get("model_hash")
                    and run.get("basis_physical") == base.get("physical")):
                binding = CURRENT
            else:
                binding = HISTORICAL
                reasons.append(f"solved r{rev}; the current saved revision is r{current}")
    complete = lifecycle == "complete"
    recorded = bool(run.get("results")) and bool(run.get("results_run_id"))
    problems: list[str] = []
    checks: dict[str, bool] = {}
    if not complete:
        evidence = NOT_APPLICABLE
        reasons.append(f"lifecycle {lifecycle}: no solution claimed")
    elif record is None:
        evidence = PENDING if recorded else UNAVAILABLE
        reasons.append("recorded complete, verification pending" if recorded else
                       "complete, but no stored results are recorded")
    else:
        ev = check_evidence(record, run)
        evidence, problems, checks = ev["status"], ev["problems"], ev["checks"]
        if evidence == UNAVAILABLE:
            reasons.append("complete, but the stored results are unavailable")
        elif evidence == INVALID:
            reasons.append("recorded complete, but the stored results failed verification: "
                           + "; ".join(problems))
    results_ok = evidence == VERIFIED
    usable = complete and results_ok and binding in (CURRENT, HISTORICAL)
    return {
        "run_id": run.get("run_id"), "revision": rev if isinstance(rev, int) else None,
        "lifecycle": lifecycle, "binding": binding, "current": binding == CURRENT,
        "evidence": evidence, "evidence_problems": problems, "evidence_checks": checks,
        "recorded_complete": complete and recorded,
        "solution_available": usable, "solves_current": usable and binding == CURRENT,
        "results_available": results_ok, "reasons": reasons,
    }


def classify_runs(data: dict[str, Any], *, record: StudyRecord | None = None
                  ) -> list[dict[str, Any]]:
    return [classify_run(data, r, record=record) for r in (data.get("runs") or {}).values()]


def solved_run_for(data: dict[str, Any], revision: int, *,
                   record: StudyRecord | None = None) -> dict[str, Any] | None:
    """A complete run with VERIFIED stored results bound to ``revision``."""
    for run in (data.get("runs") or {}).values():
        c = classify_run(data, run, record=record)
        if c["revision"] == revision and c["solution_available"]:
            return run
    return None


def invalid_run_for(data: dict[str, Any], revision: int, *,
                    record: StudyRecord) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """A run bound to ``revision`` recorded complete whose evidence failed (or is missing)."""
    for run in (data.get("runs") or {}).values():
        c = classify_run(data, run, record=record)
        if (c["revision"] == revision and c["binding"] in (CURRENT, HISTORICAL)
                and c["lifecycle"] == "complete" and c["evidence"] in (INVALID, UNAVAILABLE)):
            return run, c
    return None


def active_run_for(data: dict[str, Any], revision: int) -> dict[str, Any] | None:
    """A queued or running baseline run already submitted for ``revision``."""
    for run in (data.get("runs") or {}).values():
        if (run.get("variant") is None and run.get("revision") == revision
                and run.get("state") in ("queued", "running")):
            return run
    return None
