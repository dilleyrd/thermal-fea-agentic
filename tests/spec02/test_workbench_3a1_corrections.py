"""3A.1 corrective pass: server ordering (C1/C3) and profile-bound consent (C5).

Requests "delayed before arrival" are sent later with the sequence they had when the browser
created them. The remote branch uses the isolated recording fake transport (fake key, no
network, never a live endpoint); provider attempts are counted as transport bodies.
Numerical evidence (C4) is covered with real jobs in ``test_workbench_3a_numerical.py``.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a_assistant import REQUEST, Client, serve, stop
from test_workbench_3a_study import PLATE
from wb2c2a import RecordingTransport, answer, tool_call, tools

from thermalfea.study.workbench_export import validate_investigation_export
from thermalfea.study.workbench_fixture import (
    FIXTURE_PLATE_PROPOSAL,
    make_offline_fixture_transport,
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def wide(mm: float) -> dict[str, Any]:
    d = copy.deepcopy(PLATE)
    d["width"] = {"value": mm, "unit": "mm"}
    return d


def new_study(c: Client) -> dict[str, str]:
    v = c.ok("/api/study/create", {"title": "Correction plate"})
    return {"study_handle": v["study"]["handle"], "lease": v["lease"]}


def state(c: Client, auth: dict[str, str]) -> dict[str, Any]:
    return c.ok("/api/study/state", auth)


# ------------------------------------------------------------------ C1/C3 ordering
def test_c1_preview_delayed_before_arrival_never_revives_a_dismissed_draft(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        a = new_study(c)
        p1 = c.ok("/api/study/preview", {**a, "definition": wide(100), "draft_seq": 1})
        # the browser sent preview #2 (120 mm), then Discard #3; #2 reaches the server last
        c.ok("/api/study/discard", {**a, "proposal_id": p1["preview"]["proposal_id"],
                                    "draft_seq": 3})
        st, out = c.post("/api/study/preview", {**a, "definition": wide(120), "draft_seq": 2})
        assert st == 409 and out["error_code"] == "stale_draft"
        s = state(c, a)
        assert s["preview"] is None and s["study"]["saved_revision"] == 0
        assert s["study"]["journal_count"] == 0
        # a newer edit after the Discard is accepted normally
        assert c.ok("/api/study/preview", {**a, "definition": wide(130), "draft_seq": 4})[
            "preview"]["definition"]["width"] == {"value": 130, "unit": "mm"}
    finally:
        stop(server)


def test_c1_preview_delayed_across_adoption_and_stale_discard_keep_the_newer_review(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        a = new_study(c)
        src = c.ok("/api/study/assistant", a)
        conv = c.ok("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
        res = c.ok("/api/live/ask", {"conversation_id": conv["conversation_id"],
                                     "snapshot_handle": src["snapshot_handle"],
                                     "request_id": "q1", "question": REQUEST})
        (prop,) = res["proposals"]
        c.ok("/api/study/preview", {**a, "definition": wide(130), "draft_seq": 1})
        adopted = c.ok("/api/study/adopt", {**a, "conversation_id": conv["conversation_id"],
                                            "proposal_id": prop["proposal_id"],
                                            "draft_seq": 3})["preview"]
        st, out = c.post("/api/study/preview", {**a, "definition": wide(140), "draft_seq": 2})
        assert st == 409 and out["error_code"] == "stale_draft"
        s = state(c, a)
        assert s["preview"]["proposal_id"] == adopted["proposal_id"]
        assert s["preview"]["definition"]["width"] == {"value": 100, "unit": "mm"}
        # an owner edit after the adoption replaces it; a Discard naming the adopted
        # (older) review is refused and never clears the newer one
        newer = c.ok("/api/study/preview", {**a, "definition": wide(120), "draft_seq": 4})[
            "preview"]
        st, out = c.post("/api/study/discard", {**a, "proposal_id": adopted["proposal_id"],
                                                "draft_seq": 5})
        assert st == 409 and out["error_code"] == "stale_discard"
        assert out["current_proposal_id"] == newer["proposal_id"]
        assert state(c, a)["preview"]["proposal_id"] == newer["proposal_id"]
        # an older adoption request arriving late is refused too (nothing written)
        st, out = c.post("/api/study/adopt", {**a, "conversation_id": conv["conversation_id"],
                                              "proposal_id": prop["proposal_id"],
                                              "draft_seq": 2})
        assert st == 409 and out["error_code"] == "stale_draft"
        assert state(c, a)["preview"]["proposal_id"] == newer["proposal_id"]
    finally:
        stop(server)


def test_c1_browser_writes_require_freshness_and_the_displayed_definition(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        a = new_study(c)
        for route in ("/api/study/preview", "/api/study/discard"):
            st, out = c.post(route, {**a, "definition": wide(100), "draft_seq": None})
            assert st == 400 and out["error_code"] == "draft_seq_required", route
        pv = c.ok("/api/study/preview", {**a, "definition": wide(100)})["preview"]
        body = {**a, "proposal_id": pv["proposal_id"], "expected_revision": 0,
                "candidate_hash": pv["candidate_hash"], "operation_id": "op-fresh-0001"}
        st, out = c.post("/api/study/apply", body)  # no displayed definition
        assert st == 400 and out["error_code"] == "definition_required"
        st, out = c.post("/api/study/apply", {**body, "definition": wide(120)})
        assert st == 409 and out["error_code"] == "candidate_mismatch"  # not the reviewed one
        assert state(c, a)["study"]["journal_count"] == 0
    finally:
        stop(server)


@pytest.mark.parametrize("lost", ["after_commit", "before_commit"])
def test_c3_status_check_resolves_a_lost_apply_with_one_approval_and_journal_entry(
        tmp_path: Path, lost: str) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        a = new_study(c)
        pv = c.ok("/api/study/preview", {**a, "definition": wide(100), "draft_seq": 1})[
            "preview"]
        body = {**a, "proposal_id": pv["proposal_id"], "expected_revision": 0,
                "candidate_hash": pv["candidate_hash"], "definition": wide(100),
                "operation_id": f"op-lost-{lost}", "draft_seq": 2}
        if lost == "after_commit":
            c.post("/api/study/apply", body)  # committed; the browser never saw the reply
        first = c.ok("/api/study/apply", body)  # "Check save status": the same request
        again = c.ok("/api/study/apply", body)
        assert first["revision"] == again["revision"] == 1
        assert first["replayed"] is (lost == "after_commit") and again["replayed"] is True
        assert first["approval_id"] == again["approval_id"]
        data = json.loads(next(server.study_service.root.glob("*.tfstudy")).joinpath(
            "study.json").read_text("utf-8"))
        assert len(data["journal"]) == 1 and len(data["approvals"]) == 1
        assert data["revisions"][-1]["revision"] == 1
        # a NEW Apply with an older sequence than the last accepted action is refused
        pv2 = c.ok("/api/study/preview", {**a, "definition": wide(120), "draft_seq": 3})[
            "preview"]
        st, out = c.post("/api/study/apply", {**body, "proposal_id": pv2["proposal_id"],
                                              "expected_revision": 1,
                                              "candidate_hash": pv2["candidate_hash"],
                                              "definition": wide(120),
                                              "operation_id": "op-new-older", "draft_seq": 2})
        assert st == 409 and out["error_code"] == "stale_draft"
        assert len(json.loads(next(server.study_service.root.glob("*.tfstudy")).joinpath(
            "study.json").read_text("utf-8"))["journal"]) == 1
    finally:
        stop(server)


# ------------------------------------------------------------------ C5 consent
def _profiles(ctrl: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    settings = dict(ctrl.active_profile_snapshot()["settings"])
    def mk(name: str, **kw: Any) -> dict[str, Any]:
        return ctrl.save_profile({"name": name, "settings": dict(settings, **kw)})[1]["profile"]

    return mk("Profile A"), mk("Profile B"), mk("Profile X", model="vendor-x/other-model")


def _activate(ctrl: Any, pid: str) -> None:
    st, out = ctrl.apply_profile(profile_id=pid)
    assert st == 200, out


def _consent(d: dict[str, Any]) -> dict[str, Any]:
    return {"acknowledged": True, **{k: d[k] for k in d["consent_fields"]}}


def _authorized(c: Client, auth: dict[str, str]) -> tuple[str, str]:
    src = c.ok("/api/study/assistant", auth)
    st, out = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
    assert st == 428
    conv = c.ok("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"],
                                        "engineering_consent": _consent(out["disclosure"])})
    return src["snapshot_handle"], conv["conversation_id"]


def test_c5_consent_is_bound_to_the_actual_profile_activation(tmp_path: Path) -> None:
    t = RecordingTransport([], default=answer("ok"))
    server, c = serve(tmp_path, t)
    try:
        ctrl = server.live_controller
        pa, pb, px = _profiles(ctrl)
        _activate(ctrl, pa["profile_id"])
        auth = new_study(c)
        # 1. a disclosure shown for A, submitted after switching to B (same model ID)
        src = c.ok("/api/study/assistant", auth)
        st, out = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
        d_a = out["disclosure"]
        assert d_a["profile_id"] == pa["profile_id"] and d_a["model"] == pb["settings"]["model"]
        assert {"profile_id", "profile_revision", "activation"} <= set(d_a["consent_fields"])
        _activate(ctrl, pb["profile_id"])
        st, out = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"],
                                                 "engineering_consent": _consent(d_a)})
        assert st == 428 and out["disclosure"]["profile_id"] == pb["profile_id"]
        # 2. an active grant under A, then B (same model): no dispatch
        _activate(ctrl, pa["profile_id"])
        handle, conv = _authorized(c, auth)
        st, out = c.post("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                           "request_id": "q-a", "question": "Hello"})
        assert st == 200
        n = len(t.bodies)
        _activate(ctrl, pb["profile_id"])
        st, out = c.post("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                           "request_id": "q-b", "question": "Hello again"})
        assert st == 403 and out["error_code"] == "engineering_consent_stale"
        # 3. A -> different model -> A: the old authorization stays expired
        _activate(ctrl, pa["profile_id"])
        handle, conv = _authorized(c, auth)
        _activate(ctrl, px["profile_id"])
        _activate(ctrl, pa["profile_id"])
        st, out = c.post("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                           "request_id": "q-axa", "question": "Hello A"})
        assert st == 403 and out["error_code"] == "engineering_consent_stale"
        assert len(t.bodies) == n  # zero provider attempts for every stale request
        # valid fresh consent succeeds and its request carries no stale history
        handle, conv = _authorized(c, auth)
        c.ok("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                               "request_id": "q-fresh", "question": "Fresh question"})
        assert len(t.bodies) == n + 1
        sent = json.dumps(t.bodies[-1]["messages"])
        assert "Fresh question" in sent and "Hello again" not in sent and "Hello A" not in sent
    finally:
        stop(server)


def test_c5_adoption_rechecks_live_authorization_and_records_the_refusal(
        tmp_path: Path) -> None:
    t = RecordingTransport([tools(tool_call("c1", "propose_plate", FIXTURE_PLATE_PROPOSAL)),
                            answer("Proposed; nothing applied.")], default=answer("ok"))
    server, c = serve(tmp_path, t)
    try:
        ctrl = server.live_controller
        pa, _pb, px = _profiles(ctrl)
        _activate(ctrl, pa["profile_id"])
        auth = new_study(c)
        handle, conv = _authorized(c, auth)
        res = c.ok("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                     "request_id": "q1", "question": REQUEST})
        (prop,) = res["proposals"]
        assert prop["study_revision"] == 0
        _activate(ctrl, px["profile_id"])  # model change, conversation NOT cleared
        n = len(t.bodies)
        st, out = c.post("/api/study/adopt", {**auth, "conversation_id": conv,
                                              "proposal_id": prop["proposal_id"]})
        assert st == 409 and out["error_code"] == "proposal_stale"
        assert "authorization is no longer valid" in out["error"]
        assert state(c, auth)["preview"] is None and len(t.bodies) == n  # no candidate/call
        exp = c.ok("/api/live/export", {"conversation_id": conv, "format": "json"})["export"]
        assert validate_investigation_export(exp) == []
        (eprop,) = exp["proposals"]
        assert [x["decision"] for x in eprop["decisions"]] == ["refused_stale"]
        assert exp["questions"][0]["attempts"][0]["submitted_args"]["width"] == {
            "value": 100, "unit": "mm"}  # the original evidence is preserved
        scope = exp["authority"]["engineering_scope"]
        assert scope["valid_now"] is False and scope["profile_id"] == pa["profile_id"]
        (tr,) = [x for x in exp["transitions"] if x.get("engineering_consent")]
        assert tr["engineering_consent"].startswith("expired")
        # revocation: the record stays readable, adoption and dispatch are refused
        _activate(ctrl, pa["profile_id"])
        handle, conv2 = _authorized(c, auth)
        t.script.extend([tools(tool_call("c2", "propose_plate", FIXTURE_PLATE_PROPOSAL)),
                         answer("Proposed again.")])
        (prop2,) = c.ok("/api/live/ask", {"conversation_id": conv2, "snapshot_handle": handle,
                                          "request_id": "q2", "question": REQUEST})["proposals"]
        assert c.ok("/api/live/revoke", {"conversation_id": conv2})[
            "engineering_consent_revoked"] is True
        n = len(t.bodies)
        st, out = c.post("/api/study/adopt", {**auth, "conversation_id": conv2,
                                              "proposal_id": prop2["proposal_id"]})
        assert st == 409 and out["error_code"] == "proposal_stale" and "revoked" in out["error"]
        st, out = c.post("/api/live/ask", {"conversation_id": conv2, "snapshot_handle": handle,
                                           "request_id": "q3", "question": "After revoke"})
        assert st == 403 and out["error_code"] == "engineering_consent_revoked"
        assert len(t.bodies) == n
        exp2 = c.ok("/api/live/export", {"conversation_id": conv2, "format": "json"})["export"]
        assert [x["decision"] for x in exp2["proposals"][0]["decisions"]] == ["refused_stale"]
    finally:
        stop(server)


def test_c5_offline_fixture_needs_no_consent_and_adoption_still_works(tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        auth = new_study(c)
        src = c.ok("/api/study/assistant", auth)
        conv = c.ok("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
        assert conv["engineering_scope"]["decision"] == "not_required_offline_fixture"
        (prop,) = c.ok("/api/live/ask", {"conversation_id": conv["conversation_id"],
                                         "snapshot_handle": src["snapshot_handle"],
                                         "request_id": "q1", "question": REQUEST})["proposals"]
        view = c.ok("/api/study/adopt", {**auth, "conversation_id": conv["conversation_id"],
                                         "proposal_id": prop["proposal_id"]})
        assert view["preview"]["origin"]["proposal_id"] == prop["proposal_id"]
    finally:
        stop(server)
