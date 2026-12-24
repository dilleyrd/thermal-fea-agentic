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
file opens, names the job's own results run ID, reports a complete run whose stored steps all
converged, holds the same number of steps in every per-step dataset
(:mod:`thermalfea.solver.step_data`), stores a nonempty mesh with an aligned temperature
field, a heat flow for every active load that exchanges heat, a transfer for every contact and
an outlet for every stream (3C: :func:`required_terms`), and the run folder's
``case.tfea`` is byte-identical to the recorded case hash with the recorded physical basis.
Unreadable, substituted or failed evidence never contributes to solved status, while the run
keeps its revision binding.
The header, dataset shapes and last convergence flag are checked first (preliminary); only
then are the mesh, every stored step and the named terms actually decoded, once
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
from .revision_label import rev_name

#: binding values
CURRENT, HISTORICAL, UNBOUND, CONFLICT, VARIANT = (
    "current", "historical", "unbound", "conflict", "variant")
#: evidence values (separate from binding and lifecycle)
VERIFIED, INVALID, UNAVAILABLE, PENDING, NOT_APPLICABLE = (
    "verified", "invalid", "unavailable", "pending", "not_applicable")

#: the required readback checks shared by the editor, the CLI and repeat-solve decisions
EVIDENCE_CHECKS = ("results_readable", "job_matches_file_run_id", "complete", "converged",
                   "stored_case_matches_hash", "basis_matches_case", "mesh_nonempty",
                   "steps_aligned", "field_aligned", "reactions_present", "required_data_readable")

#: Conditions that exchange no heat by definition, so the solver stores none for them.
_NO_HEAT = ("adiabatic", "symmetry")
#: Stream values every step has; mass flow, Re and pressure drop may not apply (NaN).
_STREAM_VALUES = ("T_in", "T_out", "h_mean", "heat")
#: Relative tolerance of the end time a complete transient run must reach.
_TIME_REL = 1e-9
#: Rows of a large temperature history decoded at once.
_ROWS = 64

#: Part of the finding about a transient that stopped early (:func:`check_partial`).
_UNFINISHED = "not at the end time"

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


def required_terms(case: dict[str, Any]) -> dict[str, list[str]]:
    """Names of the stored quantities a complete run of ``case`` must contain.

    ``heat``: one heat flow per active load that exchanges heat and per stream; ``terms``: the
    transfer of every contact and the mean coefficient of every correlation film; ``fluid``:
    every stream.
    """
    loads = [b for b in case.get("bcs") or [] if b.get("active", True)]
    streams = [str(s.get("name")) for s in case.get("streams") or []]
    return {
        "heat": [str(b.get("name")) for b in loads if b.get("type") not in _NO_HEAT] + streams,
        "terms": [f"contact_heat:{c.get('name')}" for c in case.get("contacts") or []]
        + [f"h_mean:{b.get('name')}" for b in loads if b.get("type") == "correlation_convection"],
        "fluid": streams,
    }


def _header_checks(h5: Any, case_text: str | None, run: dict[str, Any]
                   ) -> tuple[dict[str, bool], list[str]]:
    """Header-only checks of one open results file (no field array is read)."""
    import h5py  # local: keeps this module cheap to import

    from ..solver.step_data import alignment_problems, step_count, step_lengths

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
        n_steps = step_count(step_lengths(f))
        uneven = alignment_problems(f)
        checks["steps_aligned"] = not uneven
        problems.extend(uneven)
        failed = [i for i, ok in enumerate(conv[()]) if not ok]
        checks["converged"] = n_steps > 0 and not failed
        if not checks["converged"]:
            problems.append("the results file stores no step" if not n_steps else
                            "the last stored step did not converge" if failed[-1] == len(conv) - 1
                            else f"stored step {failed[0]} did not converge")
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

        def named(group: str) -> set[str]:
            return {str(x.attrs.get("name")) for x in f[group].values()} if group in f else set()

        stored = {"heat": named("reactions"), "terms": named("terms"), "fluid": named("fluid")}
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
        missing = [(kind, n) for kind, names in required_terms(case).items() for n in names
                   if n not in stored[kind]]
        checks["reactions_present"] = not missing
    if not checks["basis_matches_case"]:
        problems.append("the stored case does not have the run's physical basis")
    if case is None:
        problems.append("the terms the run must contain could not be determined")
    elif not checks["reactions_present"]:
        what = {"heat": "the heat flow of", "terms": "the stored result", "fluid": "the stream"}
        problems.append("missing from the results: " + ", ".join(
            f"{what[kind]} {n}" for kind, n in missing))
    return checks, problems


def _read_required(path: Any, case_text: str | None) -> list[str]:
    """Read the data a solution claim rests on, through the normal results reader.

    3A.1 correction (C4, second review): a valid header can hide an unreadable compressed
    field. 3C: every stored step is decoded (not only the last one), with the times, the energy
    balance and every term the case requires. The caller caches the outcome per result and
    case file identity, so a refresh never re-reads them.
    """
    import h5py
    import numpy as np

    from ..post.results import Results

    res = Results(path)
    problems: list[str] = []
    mesh = res.mesh
    if mesh.n_nodes <= 0:
        problems.append("the stored mesh could not be read")
    with h5py.File(path, "r") as f:
        temp = f["steps/fields/T"]
        bad = []
        for i in range(0, temp.shape[0], _ROWS):
            rows = temp[i:i + _ROWS]
            bad += [i + int(k) for k in np.flatnonzero(~np.isfinite(rows).all(axis=1))]
    if temp_problem := (mesh.n_nodes != res.temperature(-1).shape[0] or bool(bad)):
        last = res.n_steps - 1
        problems.append("the final temperature field is not finite or not aligned"
                        if not bad or last in bad else
                        f"the temperature field of stored step {bad[0]} is not finite")
    case = json.loads(case_text) if case_text else {}
    solution = case.get("solution") or {}
    transient = solution.get("kind") == "transient"
    times = np.asarray(res.times, dtype=float)
    ordered = bool(np.all(np.isfinite(times)) and not np.any(np.diff(times) <= 0.0))
    if not ordered:
        at = next((i for i in range(times.size) if not np.isfinite(times[i])
                   or (i and not times[i] > times[i - 1])), 0)
        problems.append(f"the stored times do not increase (steps/time, step {at})")
    dt = np.asarray(res.dt, dtype=float)
    if (bad_dt := np.flatnonzero(~(np.isfinite(dt) & (dt >= 0.0)))).size:
        problems.append(f"the time step is not valid (steps/dt, step {bad_dt[0]})")
    if transient and ordered and not temp_problem:
        end = float(solution.get("end_time") or 0.0)
        if times.size == 0:
            problems.append("no step is stored")
        elif abs(times[-1] - end) > _TIME_REL * max(1.0, abs(end)):
            problems.append(f"the stored steps end at {times[-1]:g} s, {_UNFINISHED} "
                            f"{end:g} s")
    if case and (res.model is None or physical_digest(json.loads(res._attr("meta", "model")))
                 != physical_digest(case)):
        problems.append("the results file was computed for a different model")
    # a transient file starts with the initial state, which has no completed heat balance
    start = 1 if transient and times.size > 1 else 0

    def check(values: Any, what: str, lo: int, hi: int) -> None:
        part = np.asarray(values, dtype=float)[lo:hi]
        if (bad := np.flatnonzero(~np.isfinite(part))).size:
            problems.append(f"{what} is not finite at step {lo + int(bad[0])}")

    # a continued run: each earlier part must hold what its own model required (a load added
    # later has no value there), the last part what this case requires
    segments, begin = [], 0
    for part in res.run_manifest.get("history") or []:
        lo, hi = (int(v) for v in part["step_range"])
        if lo != begin or not lo < hi <= times.size:
            problems.append(f"the recorded parts of this continued run do not fit its "
                            f"{times.size} steps (part {lo} to {hi})")
            return problems
        segments.append((lo, hi, json.loads(part["model"]) if part.get("model") else None))
        begin = hi
    if segments and begin >= times.size:
        problems.append("the continued run stores no step of its own")
        return problems
    segments.append((begin, times.size, case))
    balance = res.energy_balance()
    for lo, hi, model in segments:
        lo, last_part = max(lo, start), hi == times.size
        for column, values in balance.items():
            check(values, f"the energy balance ({column})", lo, hi)
        need = required_terms(model or {})
        for name in need["heat"]:
            check(res.heat_flow(name), f"the heat flow of {name}", lo, hi)
        for name in need["terms"]:
            # files written before term results existed keep NaN in all their old steps
            if not last_part and (name not in res.term_result_names or np.all(
                    np.isnan(res.term_result(name)[lo:hi]))):
                continue
            check(res.term_result(name), f"the stored result {name}", lo, hi)
        for name in need["fluid"]:
            stream = res.stream(name)
            for key in _STREAM_VALUES:
                if key not in stream:
                    problems.append(f"the stream {name} has no stored {key}")
                else:
                    check(stream[key], f"{key} of stream {name}", lo, hi)
            if (field := f"T_fluid:{name}") in res.fields:
                for k in range(lo, hi):
                    if not np.all(np.isfinite(res.field(field, k))):
                        problems.append(f"the fluid temperature of stream {name} is not finite "
                                        f"at step {k}")
                        break
            elif stream["mode"] == "in_plane":
                problems.append(f"the stream {name} has no stored fluid temperature")
    return problems


def check_evidence(record: StudyRecord, run: dict[str, Any]) -> dict[str, Any]:
    """Validate one recorded complete run's stored results (every stored step, cached).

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


def check_partial(record: StudyRecord, run: dict[str, Any]) -> list[str]:
    """Why the stored steps of a cancelled run cannot be shown; empty when they can (3C).

    Every check of :func:`check_evidence` applies except the two that say the run finished:
    the file status and the end time. The steps are never a solution of the revision.
    """
    path = results_path(record, run) if run.get("results") else None
    if run.get("state") != "cancelled" or path is None:
        return ["the run has no stored steps"]
    try:
        case_text = (record.run_dir(run["run_id"]) / "case.tfea").read_text("utf-8")
        checks, problems = _header_checks(path, case_text, run)
        if all(v for k, v in checks.items() if k not in ("complete", "required_data_readable")):
            problems = [p for p in _read_required(path, case_text) if _UNFINISHED not in p]
    except Exception as exc:  # noqa: BLE001 - any unreadable file is refused
        problems = [f"the stored steps could not be read ({type(exc).__name__})"]
    return problems


def baseline_revisions(data: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Saved baseline revisions by number (variants excluded)."""
    return {int(r["revision"]): r for r in data.get("revisions") or []
            if r.get("variant") is None and isinstance(r.get("revision"), int)}


def ordered_runs(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The runs by revision number, then by time of submission.

    The record is a mapping by run identifier, and its order says nothing: an imported study
    may hold Rev4 before Rev3.
    """
    return sorted((data.get("runs") or {}).values(),
                  key=lambda r: (r.get("revision") or 0, r.get("submitted") or 0.0))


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
        reasons.append(f"insufficient identity: the run names {rev_name(rev)} but records no case "
                       "hash or physical basis")
    elif rev not in revs:
        binding = CONFLICT
        reasons.append(f"the run names {rev_name(rev)}, which is not a saved revision of this "
                       "study")
    else:
        entry = revs[rev]
        phys = revision_physical(data, rev)
        if run.get("case_hash") != entry.get("model_hash"):
            binding = CONFLICT
            reasons.append(f"the solved case is not the saved model of {rev_name(rev)} (case hash "
                           "differs from the revision's model hash)")
        if phys is not None and run.get("basis_physical") != phys:
            binding = CONFLICT
            reasons.append(f"the run's physical basis differs from saved {rev_name(rev)}")
        if binding != CONFLICT:
            base = data.get("baseline") or {}
            if (rev == current and entry.get("model_hash") == base.get("model_hash")
                    and run.get("basis_physical") == base.get("physical")):
                binding = CURRENT
            else:
                binding = HISTORICAL
                reasons.append(f"solved {rev_name(rev)}; the current saved revision is "
                               f"{rev_name(current)}")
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
