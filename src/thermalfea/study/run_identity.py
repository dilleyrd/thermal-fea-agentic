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
reported separately; only a complete run with stored results can solve a revision. Only
inexpensive metadata (record fields and a file existence check) is used here; result arrays
are validated on readback (:func:`thermalfea.study.workbench_verify.read_run`).
"""

from __future__ import annotations

from typing import Any

from .jobs import results_path
from .record import StudyRecord

#: binding values
CURRENT, HISTORICAL, UNBOUND, CONFLICT, VARIANT = (
    "current", "historical", "unbound", "conflict", "variant")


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
        When given, the stored results file must exist for a complete run to count.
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
    results_ok = bool(run.get("results")) and bool(run.get("results_run_id"))
    if record is not None and results_ok:
        results_ok = results_path(record, run) is not None
    complete = lifecycle == "complete"
    if complete and not results_ok:
        reasons.append("complete, but the stored results are unavailable")
    elif not complete:
        reasons.append(f"lifecycle {lifecycle}: no solution claimed")
    usable = complete and results_ok and binding in (CURRENT, HISTORICAL)
    return {
        "run_id": run.get("run_id"), "revision": rev if isinstance(rev, int) else None,
        "lifecycle": lifecycle, "binding": binding, "current": binding == CURRENT,
        "solution_available": usable, "solves_current": usable and binding == CURRENT,
        "results_available": results_ok, "reasons": reasons,
    }


def classify_runs(data: dict[str, Any], *, record: StudyRecord | None = None
                  ) -> list[dict[str, Any]]:
    return [classify_run(data, r, record=record) for r in (data.get("runs") or {}).values()]


def solved_run_for(data: dict[str, Any], revision: int, *,
                   record: StudyRecord | None = None) -> dict[str, Any] | None:
    """A complete run with stored results bound to ``revision`` (current or historical)."""
    for run in (data.get("runs") or {}).values():
        c = classify_run(data, run, record=record)
        if c["revision"] == revision and c["solution_available"]:
            return run
    return None


def active_run_for(data: dict[str, Any], revision: int) -> dict[str, Any] | None:
    """A queued or running baseline run already submitted for ``revision``."""
    for run in (data.get("runs") or {}).values():
        if (run.get("variant") is None and run.get("revision") == revision
                and run.get("state") in ("queued", "running")):
            return run
    return None
