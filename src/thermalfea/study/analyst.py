"""Analyst actions. These are never exposed as agent tools (§6, A11, A25, A35).

The desktop calls them from buttons (channel ``desktop``), an MCP client from an elicitation
the human answered (``elicitation``), a terminal user through ``thermalfea study``
(``cli``) and tests through ``analyst_api``. Each action is recorded with its channel.
"""

from __future__ import annotations

from typing import Any

from ..core.errors import ModelError
from . import authority
from .authority import AuthorityError
from .record import new_id, now
from .session import StudySession


def approve(session: StudySession, proposal_id: str, *, channel: str, note: str = "",
            apply: bool = True) -> dict[str, Any]:
    """Approve exactly this proposal at its revision and (by default) commit it."""
    authority.grant_approval(session.record, proposal_id, channel=channel, note=note)
    if not apply:
        return {"status": "approved", "proposal_id": proposal_id}
    return session.apply(proposal_id)


def decline(session: StudySession, proposal_id: str, *, channel: str, reason: str = ""
            ) -> dict[str, Any]:
    return session.reject(proposal_id, channel=channel, reason=reason)


def answer_decision(
    session: StudySession,
    decision_id: str,
    *,
    channel: str,
    candidate: str | None = None,
    picked: dict[str, Any] | None = None,
    text: str | None = None,
    grant_kind: str | None = None,
    replaces_envelope_id: str | None = None,
) -> dict[str, Any]:
    """Resolve one decision by choosing a candidate, pointing at geometry or typing a reply.

    A pick is matched against the candidates' highlight handles at the *current* revision; if
    the model changed since the question was asked, the candidates are refreshed first and an
    answer that no longer matches is refused.
    """
    if channel not in authority.ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "only the analyst answers a decision")
    rec = session.record
    dec = rec.data["decisions"].get(decision_id)
    if dec is None:
        raise ModelError(f"unknown decision {decision_id!r}")
    if dec["status"] != "open":
        raise AuthorityError("decision_closed", f"decision {decision_id} is {dec['status']}")
    candidates = dec["candidates"]
    current_rev = session.revision() if dec["variant"] is None else \
        session.variant(dec["variant"])["revision"]
    if current_rev != dec["revision"] and dec["tool"] == "propose_contact_change":
        from . import inspect

        model, _ = session.snapshot(dec["variant"])
        built = session.built(model)
        parts = dec["request"].get("between")
        candidates = [{"id": c["contact"], **c}
                      for c in inspect.contact_candidates(model, built, parts=parts)]
    chosen = None
    if candidate is not None:
        chosen = next((c for c in candidates if c["id"] == candidate), None)
        if chosen is None:
            raise ModelError(f"{candidate!r} is not one of the current candidates")
    elif picked is not None:
        tags = {int(t) for t in picked.get("tags", [])}
        hits = [c for c in candidates
                if tags and tags <= set(c.get("highlight", {}).get("tags", []))]
        if len(hits) != 1:
            raise ModelError("the selected geometry does not identify exactly one candidate; "
                             "select an entity of one highlighted interface")
        chosen = hits[0]
    elif text is None:
        raise ModelError("answer with a candidate, a geometry pick or text")
    answer = {"candidate": chosen["id"] if chosen else None, "text": text,
              "picked": picked, "channel": channel, "time": now(),
              "revision": current_rev}
    if dec["code"] == "envelope_required" and answer["candidate"] in (
            "grant", "grant_recommended", "grant_requested"):
        req = dict(dec["request"])
        chosen_c = next(c for c in candidates if c["id"] == answer["candidate"])
        req["solves"] = int(chosen_c.get("solves", req["solves"]))
        effective_kind = (
            grant_kind or chosen_c.get("grant_kind") or req.get("grant_kind") or "supplemental"
        )
        effective_replaces = (
            replaces_envelope_id
            or chosen_c.get("replaces_envelope_id")
            or req.get("replaces_envelope_id")
        )
        meta: dict[str, Any] = {
            "decision_id": decision_id,
            "grant_mode": "recommended" if answer["candidate"] == "grant_recommended"
            else "requested",
        }
        if isinstance(req.get("estimate"), dict) and "solves" in req["estimate"]:
            meta["estimated_per_search"] = int(req["estimate"]["solves"])
        if req.get("recommended_per_search") is not None:
            meta["recommended_per_search"] = int(req["recommended_per_search"])
        if req.get("planned_searches") is not None:
            meta["planned_searches"] = int(req["planned_searches"])
        env = authority.grant_envelope(
            rec, channel=channel, parameters={req["parameter"]: {
                "min": req["range"][0], "max": req["range"][1], "unit": req.get("unit")}},
            max_solves=int(req["solves"]), purpose="granted from a decision",
            base_revision=session.revision(), grant_kind=effective_kind,
            replaces_envelope_id=effective_replaces, metadata=meta)
        state = authority.budget_state(rec)
        acct = authority.envelope_accounting(rec)
        target_limit = state["used"]["solve_attempts"] + acct["active_remaining_solves"]
        if effective_kind == "replacement" or state["limits"]["solve_attempts"] < target_limit:
            authority.set_limits(rec, {"solve_attempts": target_limit}, channel=channel)
        answer["envelope_id"] = env["id"]
        answer["granted_solves"] = req["solves"]
        answer["grant_kind"] = effective_kind
        if effective_replaces:
            answer["replaces_envelope_id"] = effective_replaces
        if "recommended_per_search" in meta:
            answer["recommended_per_search"] = meta["recommended_per_search"]
        if "estimated_per_search" in meta:
            answer["estimated_per_search"] = meta["estimated_per_search"]
    with rec.update() as data:
        d = data["decisions"][decision_id]
        d.update(status="answered", answer=answer, candidates=candidates)
        data["history"].append({"time": now(), "kind": "decision_answered",
                                "id": decision_id, "answer": answer})
    session._notify("decision")
    return {"status": "answered", "decision_id": decision_id, "answer": answer}


def grant_envelope(session: StudySession, **kwargs: Any) -> dict[str, Any]:
    env = authority.grant_envelope(session.record, base_revision=session.revision(), **kwargs)
    session._notify("envelope")
    return env


def set_limits(session: StudySession, limits: dict[str, float], *, channel: str
               ) -> dict[str, Any]:
    out = authority.set_limits(session.record, limits, channel=channel)
    session._notify("budget")
    return out


def confirm_model(session: StudySession, *, channel: str) -> None:
    session.confirm_model(channel=channel)


def record_disposition(
    session: StudySession, *, channel: str, analyst: str, subject: str, decision: str,
    rationale: str, verdict_id: str | None = None,
) -> dict[str, Any]:
    """Attributed engineering judgment; the original failed checks stay visible (A25)."""
    if channel not in authority.ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "dispositions are analyst actions")
    if decision not in ("accepted", "accepted_with_deviation", "rejected", "needs_more_work"):
        raise ModelError("decision must be accepted, accepted_with_deviation, rejected or "
                         "needs_more_work")
    disp = {"id": new_id("disp"), "time": now(), "channel": channel, "analyst": analyst,
            "subject": subject, "decision": decision, "rationale": rationale,
            "verdict_id": verdict_id}
    with session.record.update() as data:
        data["dispositions"].append(disp)
        data["history"].append({"time": now(), "kind": "disposition", **disp})
    session._notify("disposition")
    return disp


def stop(session: StudySession, jobs: Any, *, channel: str, reason: str = "analyst stop"
         ) -> list[str]:
    """Stop new dispatch and cancel running work (the visible Stop control)."""
    if channel not in authority.ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "stop is an analyst control here")
    ids = jobs.cancel_all(reason)
    session._notify("stopped")
    return ids


def resume(session: StudySession, *, channel: str) -> None:
    authority.resume(session.record, channel=channel)
    session._notify("resumed")


def approve_requirement_change(session: StudySession, pending_id: str, *, channel: str,
                               note: str = "") -> dict[str, Any]:
    """Authorize a relaxed or redefined requirement set; the earlier version stays on record."""
    if channel not in authority.ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "only the analyst relaxes a criterion")
    with session.record.update() as data:
        reqs = data["requirements"]
        entry = next((e for e in reqs.get("pending", []) if e["id"] == pending_id), None)
        if entry is None or entry["status"] != "pending_analyst":
            raise ModelError(f"no pending requirement change {pending_id!r}")
        entry.update(status="current", approved_by=channel, approval_note=note, time=now())
        reqs["revisions"].append(entry)
        reqs["current"] = entry["requirements"]
        data["history"].append({"time": now(), "kind": "criterion_change_approved",
                                "id": pending_id, "relaxes": entry["relaxes"],
                                "channel": channel})
    session._notify("requirements")
    return {"status": "approved", "version": len(session.record.data["requirements"][
        "revisions"])}
