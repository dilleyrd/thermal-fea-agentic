"""Authority policy (§6, A11), analyst approvals and study budgets (§6, A27).

The application, not the language model, decides what an operation needs:

==========================  ===================================================================
class                       policy
==========================  ===================================================================
``inspect``                 proceed (read data, reference calculations, stored results)
``draft``                   proceed on a draft study; inferred assumptions are marked visibly
``mechanical``              proceed (mesh, validate, solve a frozen case within the budget)
``envelope``                proceed only inside an analyst-granted study envelope
``consequential``           wait for an analyst decision (interface choice, unknown material,
                            boundary law, fidelity, correlation outside range, any change to
                            an existing physical assignment of a confirmed model)
``authority``               explicit analyst authorization (replace baseline, widen scope,
                            remote transmission, relax a criterion, modified method)
``acceptance``              human analyst only; never granted to an agent
==========================  ===================================================================

Approvals are created only by :func:`grant_approval`, which requires an *analyst channel*
(``desktop``, ``elicitation``, ``cli``, ``analyst_api`` or ``workbench``). No agent-visible tool
can call it. ``workbench`` (3A) is the owner's **Apply and save** in the local browser editor
for studies that editor created; the server records it only from that token-protected route.
An approval binds the proposal digest, the base revision and the scope; a changed proposal,
another revision or an expired approval cannot reuse it. Approvals are never copied into a
replayed study.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ..core.errors import ModelError
from .record import StudyRecord, new_id, now

CLASSES = ("inspect", "draft", "mechanical", "envelope", "consequential", "authority",
           "acceptance")
ANALYST_CHANNELS = ("desktop", "elicitation", "cli", "analyst_api", "workbench")

#: Default study limits shown before any execution (§6: finite and editable).
DEFAULT_BUDGET = {
    "solve_attempts": 12,
    "refinements": 3,
    "wall_time_s": 1800.0,
    "model_turns": 40,
    "tool_calls": 200,
}
#: Optional limit of one job [s], stored beside the study limits; it is never used up.
JOB_LIMIT = "job_wall_time_s"


class AuthorityError(ModelError):
    """An operation was refused by the authority policy (nothing was committed)."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details


@dataclass(frozen=True)
class Requirement:
    """What an operation needs before it may commit."""

    cls: str
    reason: str


def grant_approval(
    record: StudyRecord,
    proposal_id: str,
    *,
    channel: str,
    analyst: str = "analyst",
    note: str = "",
    expires_s: float | None = 3600.0,
) -> dict[str, Any]:
    """Record an analyst approval bound to the proposal's current digest and base revision."""
    if channel not in ANALYST_CHANNELS:
        raise AuthorityError(
            "approval_channel_invalid",
            f"approvals come only from an analyst channel ({', '.join(ANALYST_CHANNELS)})",
        )
    proposal = record.data["proposals"].get(proposal_id)
    if proposal is None:
        raise ModelError(f"unknown proposal {proposal_id!r}")
    if proposal["status"] != "proposed":
        raise AuthorityError(
            "proposal_not_open", f"proposal {proposal_id} is {proposal['status']}"
        )
    approval = {
        "id": new_id("appr"),
        "proposal_id": proposal_id,
        "digest": proposal["digest"],
        "base_revision": proposal["base_revision"],
        "scope": proposal.get("scope", "model"),
        "channel": channel,
        "analyst": analyst,
        "note": note,
        "time": now(),
        "expires": None if expires_s is None else now() + float(expires_s),
        "used": False,
    }
    with record.update() as data:
        data["approvals"].append(approval)
        data["history"].append({"time": now(), "kind": "approval", "approval": approval})
    return approval


def matching_approval(record: StudyRecord, proposal: dict[str, Any]) -> dict[str, Any] | None:
    """The unused, unexpired approval bound to exactly this proposal content and revision."""
    t = now()
    for appr in reversed(record.data["approvals"]):
        if (
            appr["proposal_id"] == proposal["id"]
            and appr["digest"] == proposal["digest"]
            and appr["base_revision"] == proposal["base_revision"]
            and not appr["used"]
            and (appr["expires"] is None or appr["expires"] >= t)
        ):
            return appr
    return None


def grant_envelope(
    record: StudyRecord,
    *,
    channel: str,
    parameters: dict[str, dict[str, Any]],
    max_solves: int,
    analyst: str = "analyst",
    purpose: str = "",
    base_revision: int | None = None,
    expires_s: float | None = None,
    grant_kind: str = "supplemental",
    replaces_envelope_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Authorize bounded variation once (§6 row 3): parameter ranges and a solve allowance.

    ``parameters`` maps a parameter or target name to ``{"min", "max", "unit"}``.
    ``grant_kind`` is ``"supplemental"`` (adds allowance) or ``"replacement"`` (deactivates
    ``replaces_envelope_id`` and releases its unused solves).
    """
    if channel not in ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "an envelope needs an analyst channel")
    if isinstance(max_solves, bool) or not isinstance(max_solves, int) or max_solves < 0:
        raise ModelError("max_solves must be a nonnegative integer")
    if expires_s is not None and (
        isinstance(expires_s, bool)
        or not isinstance(expires_s, (int, float))
        or not math.isfinite(expires_s)
    ):
        raise ModelError("expires_s must be a finite number or None")
    if grant_kind not in ("supplemental", "replacement"):
        raise ModelError("grant_kind must be 'supplemental' or 'replacement'")
    if grant_kind == "replacement" and not replaces_envelope_id:
        raise ModelError("replacement grants must specify replaces_envelope_id")
    for name, rng in parameters.items():
        lo, hi = rng.get("min"), rng.get("max")
        if (
            isinstance(lo, bool)
            or isinstance(hi, bool)
            or not isinstance(lo, (int, float))
            or not isinstance(hi, (int, float))
            or not (math.isfinite(lo) and math.isfinite(hi) and lo <= hi)
        ):
            raise ModelError(f"envelope range for {name!r} must have finite numeric min <= max")
    t = now()
    env: dict[str, Any] = {
        "id": new_id("env"),
        "parameters": parameters,
        "max_solves": int(max_solves),
        "solves_used": 0,
        "channel": channel,
        "analyst": analyst,
        "purpose": purpose,
        "base_revision": base_revision,
        "time": t,
        "expires": None if expires_s is None else t + float(expires_s),
        "grant_kind": grant_kind,
        "replaces_envelope_id": replaces_envelope_id if grant_kind == "replacement" else None,
        "active": True,
    }
    if metadata:
        env["metadata"] = dict(metadata)
    with record.update() as data:
        if grant_kind == "replacement":
            target = next(
                (e for e in data["envelopes"] if e["id"] == replaces_envelope_id),
                None,
            )
            if target is None:
                raise ModelError(f"unknown envelope {replaces_envelope_id!r} to replace")
            if not target.get("active", False):
                raise ModelError(
                    f"envelope {replaces_envelope_id!r} is already inactive and cannot be replaced"
                )
            target["active"] = False
            target["replaced_by"] = env["id"]
            target["replaced_time"] = t
        data["envelopes"].append(env)
        data["history"].append({"time": t, "kind": "envelope", "envelope": env})
    return env


def _envelope_is_expired(env: dict[str, Any], *, at: float | None = None) -> bool:
    exp = env.get("expires")
    if exp is None:
        return False
    return float(exp) < (now() if at is None else at)


def _envelope_is_applicable(
    env: dict[str, Any], *, at: float | None = None, min_remaining: int = 0
) -> bool:
    if not env.get("active", False):
        return False
    if _envelope_is_expired(env, at=at):
        return False
    remaining = int(env.get("max_solves", 0)) - int(env.get("solves_used", 0))
    return remaining >= min_remaining


def _range_contains(rng: dict[str, Any], value: float) -> bool:
    lo = float(rng["min"])
    hi = float(rng["max"])
    return lo - 1e-12 * abs(lo) <= value <= hi + 1e-12 * abs(hi)


def envelope_covers(
    record: StudyRecord,
    values: dict[str, float],
    envelope_id: str | None = None,
    *,
    min_remaining: int = 0,
) -> dict[str, Any] | None:
    """The active, unexpired envelope that admits every value in ``values``."""
    t = now()
    for env in reversed(record.data["envelopes"]):
        if envelope_id and env["id"] != envelope_id:
            continue
        if not _envelope_is_applicable(env, at=t, min_remaining=min_remaining):
            continue
        ok = True
        for name, value in values.items():
            rng = env["parameters"].get(name)
            if rng is None or not _range_contains(rng, float(value)):
                ok = False
                break
        if ok:
            return env
    return None


def envelope_covers_interval(
    record: StudyRecord,
    parameter: str,
    lo: float,
    hi: float,
    *,
    envelope_id: str | None = None,
    min_remaining: int = 1,
) -> dict[str, Any] | None:
    """Return one active, unexpired envelope whose range covers the entire interval ``[lo, hi]``."""
    if not (math.isfinite(lo) and math.isfinite(hi) and lo <= hi):
        return None
    t = now()
    for env in reversed(record.data["envelopes"]):
        if envelope_id and env["id"] != envelope_id:
            continue
        if not _envelope_is_applicable(env, at=t, min_remaining=min_remaining):
            continue
        rng = env["parameters"].get(parameter)
        if rng is None:
            continue
        if _range_contains(rng, lo) and _range_contains(rng, hi):
            return env
    return None


def verify_envelope_sample(
    record: StudyRecord, envelope_id: str, values: dict[str, float]
) -> dict[str, Any]:
    """Verify ``envelope_id`` is active, unexpired, non-exhausted, and covers ``values``."""
    env = next((e for e in record.data["envelopes"] if e["id"] == envelope_id), None)
    if env is None:
        raise AuthorityError("envelope_not_found", f"envelope {envelope_id!r} was not found")
    if not env.get("active", False):
        raise AuthorityError("envelope_inactive", f"envelope {envelope_id!r} is no longer active")
    if _envelope_is_expired(env):
        raise AuthorityError("envelope_expired", f"envelope {envelope_id!r} has expired")
    if int(env.get("max_solves", 0)) - int(env.get("solves_used", 0)) < 1:
        raise AuthorityError(
            "envelope_exhausted",
            f"envelope {envelope_id!r} solve allowance is exhausted "
            f"({env.get('solves_used', 0)} of {env.get('max_solves', 0)} used)",
        )
    for name, value in values.items():
        rng = env["parameters"].get(name)
        if rng is None or not _range_contains(rng, float(value)):
            raise AuthorityError(
                "envelope_out_of_range",
                f"sample {name}={value:g} is outside authorized envelope {envelope_id!r}",
            )
    return env


def envelope_accounting(
    record: StudyRecord, *, replaces_envelope_id: str | None = None
) -> dict[str, int]:
    """Cumulative solve accounting across all envelopes in ``record``.

    Inactive or expired envelopes retain their consumed ``solves_used`` while their unused
    remainder can no longer be dispatched. When ``replaces_envelope_id`` names an active,
    unexpired envelope, ``released_solves`` is its unused remainder and
    ``committed_after_release`` is the cumulative commitment once that envelope is replaced.
    """
    t = now()
    used_solves = 0
    active_remaining = 0
    released = 0
    for env in record.data.get("envelopes", []):
        used = int(env.get("solves_used", 0))
        used_solves += used
        if _envelope_is_applicable(env, at=t, min_remaining=0):
            rem = max(0, int(env.get("max_solves", 0)) - used)
            active_remaining += rem
            if replaces_envelope_id and env["id"] == replaces_envelope_id:
                released = rem
    committed = used_solves + active_remaining
    return {
        "used_solves": used_solves,
        "active_remaining_solves": active_remaining,
        "committed_solves": committed,
        "released_solves": released,
        "committed_after_release": committed - released,
    }


# ---------------------------------------------------------------------- budgets
def budget_state(record: StudyRecord) -> dict[str, Any]:
    """Limits, consumption and remaining allowance (A27); unknown limits are reported."""
    budget = record.data.setdefault("budget", {})
    limits = {**DEFAULT_BUDGET, **budget.get("limits", {})}
    used = {k: 0 for k in DEFAULT_BUDGET} | budget.get("used", {})
    remaining = {k: limits[k] - used.get(k, 0) for k in limits}
    return {
        "limits": limits,
        "used": used,
        "remaining": remaining,
        "exhausted": [k for k, v in remaining.items() if v <= 0],
        "stopped": budget.get("stopped"),
        JOB_LIMIT: budget.get(JOB_LIMIT),
    }


def set_limits(record: StudyRecord, limits: dict[str, float], *, channel: str) -> dict[str, Any]:
    """Edit study limits (analyst action).

    What was used stays used, and a stop stays in force: only :func:`resume` lifts it. The
    history keeps the earlier and the new values.
    """
    if channel not in ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "only the analyst can change limits")
    for key, value in limits.items():
        if key not in DEFAULT_BUDGET and key != JOB_LIMIT:
            raise ModelError(f"unknown budget limit {key!r}")
        if isinstance(value, bool) or not (
                isinstance(value, (int, float)) and math.isfinite(value) and value >= 0):
            raise ModelError(f"budget limit {key!r} must be a nonnegative number")
    before = budget_state(record)
    previous = {k: before[JOB_LIMIT] if k == JOB_LIMIT else before["limits"][k] for k in limits}
    with record.update() as data:
        b = data.setdefault("budget", {})
        b.setdefault("limits", {}).update({k: v for k, v in limits.items() if k != JOB_LIMIT})
        if JOB_LIMIT in limits:
            b[JOB_LIMIT] = limits[JOB_LIMIT]
        data["history"].append({"time": now(), "kind": "budget_limits", "limits": dict(limits),
                                "previous": previous, "channel": channel})
    return budget_state(record)


def consume(record: StudyRecord, key: str, amount: float = 1.0) -> dict[str, Any]:
    """Count consumption; raise when the limit is already exhausted (checked *before* use)."""
    state = budget_state(record)
    if key not in state["limits"]:
        raise ModelError(f"unknown budget item {key!r}")
    if state["remaining"][key] < amount - 1e-12:
        raise AuthorityError(
            "budget_exhausted",
            f"study budget for {key} is exhausted "
            f"({state['used'][key]:g} of {state['limits'][key]:g} used)",
            budget=state,
        )
    with record.update() as data:
        used = data.setdefault("budget", {}).setdefault("used", {})
        used[key] = used.get(key, 0) + amount
    return budget_state(record)


def stop(record: StudyRecord, reason: str, *, channel: str = "system") -> None:
    """Stop new dispatch for the study (cancellation or exhausted allowance)."""
    with record.update() as data:
        data.setdefault("budget", {})["stopped"] = {"reason": reason, "channel": channel,
                                                   "time": now()}
        data["history"].append({"time": now(), "kind": "stop", "reason": reason,
                                "channel": channel})


def resume(record: StudyRecord, *, channel: str) -> None:
    if channel not in ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "only the analyst can resume")
    with record.update() as data:
        data.setdefault("budget", {})["stopped"] = None
        data["history"].append({"time": now(), "kind": "resume", "channel": channel})
