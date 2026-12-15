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
(``desktop``, ``elicitation``, ``cli`` or ``analyst_api``). No agent-visible tool can call it.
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
ANALYST_CHANNELS = ("desktop", "elicitation", "cli", "analyst_api")

#: Default study limits shown before any execution (§6: finite and editable).
DEFAULT_BUDGET = {
    "solve_attempts": 12,
    "refinements": 3,
    "wall_time_s": 1800.0,
    "model_turns": 40,
    "tool_calls": 200,
}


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
) -> dict[str, Any]:
    """Authorize bounded variation once (§6 row 3): parameter ranges and a solve allowance.

    ``parameters`` maps a parameter or target name to ``{"min", "max", "unit"}``.
    """
    if channel not in ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "an envelope needs an analyst channel")
    if max_solves < 0:
        raise ModelError("max_solves must be nonnegative")
    for name, rng in parameters.items():
        lo, hi = rng.get("min"), rng.get("max")
        if not (isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo <= hi):
            raise ModelError(f"envelope range for {name!r} must have numeric min <= max")
    env = {
        "id": new_id("env"),
        "parameters": parameters,
        "max_solves": int(max_solves),
        "solves_used": 0,
        "channel": channel,
        "analyst": analyst,
        "purpose": purpose,
        "base_revision": base_revision,
        "time": now(),
        "active": True,
    }
    with record.update() as data:
        data["envelopes"].append(env)
        data["history"].append({"time": now(), "kind": "envelope", "envelope": env})
    return env


def envelope_covers(
    record: StudyRecord, values: dict[str, float], envelope_id: str | None = None
) -> dict[str, Any] | None:
    """The active envelope that admits every value in ``values`` (in the envelope units)."""
    for env in reversed(record.data["envelopes"]):
        if not env["active"] or (envelope_id and env["id"] != envelope_id):
            continue
        ok = True
        for name, value in values.items():
            rng = env["parameters"].get(name)
            if rng is None or not (rng["min"] - 1e-12 * abs(rng["min"]) <= value
                                   <= rng["max"] + 1e-12 * abs(rng["max"])):
                ok = False
                break
        if ok:
            return env
    return None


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
    }


def set_limits(record: StudyRecord, limits: dict[str, float], *, channel: str) -> dict[str, Any]:
    """Edit study limits (analyst action)."""
    if channel not in ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "only the analyst can change limits")
    for key, value in limits.items():
        if key not in DEFAULT_BUDGET:
            raise ModelError(f"unknown budget limit {key!r}")
        if not (isinstance(value, (int, float)) and math.isfinite(value) and value >= 0):
            raise ModelError(f"budget limit {key!r} must be a nonnegative number")
    with record.update() as data:
        b = data.setdefault("budget", {})
        b.setdefault("limits", {}).update(limits)
        b["stopped"] = None
        data["history"].append({"time": now(), "kind": "budget_limits", "limits": limits,
                                "channel": channel})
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
