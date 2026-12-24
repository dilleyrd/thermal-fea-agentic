"""3A.1 C5: assistant consent, scope and authority for the proposal-only engineering source.

The remote branch uses an isolated recording fake transport (no network, fake key, never a
live endpoint); the offline fixture is checked for the happy path without consent friction.
Provider attempts (transport bodies) are counted separately from logical questions.
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a_assistant import REQUEST, Client, ask, authorize, serve, stop
from test_workbench_3a_study import PLATE
from wb2c2a import MODEL, STUDY_TOOLS, RecordingTransport, answer, tool_call, tools

from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
    validate_markdown_correspondence,
)
from thermalfea.study.workbench_fixture import (
    FIXTURE_PLATE_PROPOSAL,
    make_offline_fixture_transport,
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def new_study(c: Client, title: str = "Scope plate") -> tuple[dict[str, Any], dict[str, str]]:
    view = c.ok("/api/study/create", {"title": title})
    return view, {"study_handle": view["study"]["handle"], "lease": view["lease"]}


def save(c: Client, auth: dict[str, str], definition: dict[str, Any], rev: int,
         op: str) -> dict[str, Any]:
    pv = c.ok("/api/study/preview", {**auth, "definition": definition})["preview"]
    return c.ok("/api/study/apply", {**auth, "proposal_id": pv["proposal_id"],
                                     "expected_revision": rev,
                                     "candidate_hash": pv["candidate_hash"],
                                     "definition": definition, "operation_id": op})


def no_secrets(text: str, *secrets: str) -> None:
    for s in secrets:
        assert s and s not in text, s


def test_c5_remote_consent_shows_scope_and_nothing_is_sent_without_it(tmp_path: Path) -> None:
    t = RecordingTransport([tools(tool_call("c1", "propose_plate", FIXTURE_PLATE_PROPOSAL)),
                            answer("Proposed for your review; nothing was applied.")])
    server, c = serve(tmp_path, t)
    try:
        view, auth = new_study(c)
        src = c.ok("/api/study/assistant", auth)
        status, out = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
        assert status == 428 and out["error_code"] == "engineering_consent_required"
        d = out["disclosure"]
        assert d["remote"] is True and d["model"] == MODEL and "OpenRouter" in d["destination"]
        assert d["study_key"] == view["study"]["study_key"] and d["saved_revision"] == 0
        assert d["powers"] == ["proposal_only"] and set(d["allowed_tools"]) == STUDY_TOOLS
        assert d["may_contain_engineering_values"] is True and "billed" in d["cost"]
        assert "file paths" in d["not_sent"] and "credentials" in d["not_sent"]
        # declined / omitted / outdated consent: zero transport attempts
        stale = {"acknowledged": True, **{k: d[k] for k in (
            "study_key", "model", "destination")}, "saved_revision": 7}
        for consent in (None, {**stale, "saved_revision": 0, "acknowledged": False}, stale):
            body: dict[str, Any] = {"snapshot_handle": src["snapshot_handle"]}
            if consent is not None:
                body["engineering_consent"] = consent
            status, _ = c.post("/api/live/authorize", body)
            assert status == 428
        status, _ = c.post("/api/live/ask", {"conversation_id": "conv-none",
                                             "snapshot_handle": src["snapshot_handle"],
                                             "request_id": "q0", "question": REQUEST})
        assert status == 403
        assert t.bodies == []
        # explicit consent permits exactly the scoped request
        conv = authorize(c, src["snapshot_handle"])
        assert conv["engineering_scope"]["decision"] == "owner_approved"
        res = ask(c, src["snapshot_handle"], conv["conversation_id"], "q1", REQUEST)
        assert res["status"] == "answer_ready" and len(res["proposals"]) == 1
        assert len(t.bodies) == 2  # provider attempts for ONE logical question
        assert {x["function"]["name"] for x in t.bodies[0]["tools"]} == STUDY_TOOLS
        wire = json.dumps(t.bodies)
        no_secrets(wire, auth["lease"], auth["study_handle"], str(tmp_path),
                   res["proposals"][0]["scope_id"], view["study"]["title"])
        assert view["study"]["study_key"] in wire  # the minimal header remains
    finally:
        stop(server)


def test_c5_save_expires_scope_stale_ask_and_adoption_are_refused(tmp_path: Path) -> None:
    t = RecordingTransport([tools(tool_call("c1", "propose_plate", FIXTURE_PLATE_PROPOSAL)),
                            answer("Proposed; nothing was applied."),
                            answer("Fresh conversation reply.")])
    server, c = serve(tmp_path, t)
    try:
        view, auth = new_study(c)
        src = c.ok("/api/study/assistant", auth)
        conv = authorize(c, src["snapshot_handle"])["conversation_id"]
        res = ask(c, src["snapshot_handle"], conv, "q1", REQUEST)
        (prop,) = res["proposals"]
        assert prop["study_revision"] == 0
        # the owner saves r1 directly: same study key, but r0 -> r1
        save(c, auth, PLATE, 0, "op-scope-r1")
        calls = len(t.bodies)
        status, out = c.post("/api/live/ask", {"conversation_id": conv,
                                               "snapshot_handle": src["snapshot_handle"],
                                               "request_id": "q2", "question": "Again"})
        assert status == 403 and out["error_code"] == "engineering_scope_expired"
        assert len(t.bodies) == calls  # no new transport call
        status, out = c.post("/api/study/adopt", {**auth, "conversation_id": conv,
                                                  "proposal_id": prop["proposal_id"]})
        assert status == 409 and out["error_code"] == "proposal_stale"
        assert "Rev0" in out["error"] and "Rev1" in out["error"]
        state = c.ok("/api/study/state", auth)
        assert state["preview"] is None and state["assistant_scope"]["active"] is False
        # evidence before replacing the conversation: original arguments and the refusal
        exp = c.ok("/api/live/export", {"conversation_id": conv, "format": "json"})["export"]
        assert validate_investigation_export(exp) == []
        md = render_investigation_markdown(json.loads(json.dumps(exp)))
        assert validate_markdown_correspondence(exp, md) == []
        (eprop,) = exp["proposals"]
        assert [x["decision"] for x in eprop["decisions"]] == ["refused_stale"]
        scope = exp["authority"]["engineering_scope"]
        assert scope["valid_now"] is False and scope["saved_revision"] == 0
        assert exp["questions"][0]["attempts"][0]["submitted_args"]["width"] == {
            "value": 100, "unit": "mm"}
        no_secrets(json.dumps(exp), auth["lease"], auth["study_handle"], str(tmp_path))
        # a fresh scope and conversation work and exclude the expired history
        src2 = c.ok("/api/study/assistant", auth)
        assert src2["saved_revision"] == 1
        conv2 = authorize(c, src2["snapshot_handle"])["conversation_id"]
        assert conv2 != conv
        ask(c, src2["snapshot_handle"], conv2, "q3", "Is the plate saved?")
        last = t.bodies[-1]["messages"]
        assert [m["role"] for m in last] == ["system", "user"]
        assert REQUEST not in json.dumps(last)
        assert "Study revision Rev1 is the current" in last[-1]["content"]
    finally:
        stop(server)


def test_c5_takeover_and_profile_change_block_dispatch(tmp_path: Path) -> None:
    t = RecordingTransport([answer("ok")], default=answer("ok"))
    server, c = serve(tmp_path, t)
    try:
        view, auth = new_study(c)
        src = c.ok("/api/study/assistant", auth)
        conv = authorize(c, src["snapshot_handle"])["conversation_id"]
        ask(c, src["snapshot_handle"], conv, "q1", "Hello")
        n = len(t.bodies)
        # profile (model) change after consent
        ctrl = server.live_controller
        st, _res = ctrl.apply_profile(ad_hoc_name="other", ad_hoc_settings=dict(
            ctrl.active_profile_snapshot()["settings"], model="vendor-b/other-model"))
        assert st == 200
        status, out = c.post("/api/live/ask", {"conversation_id": conv,
                                               "snapshot_handle": src["snapshot_handle"],
                                               "request_id": "q2", "question": "Hello"})
        assert status == 403 and out["error_code"] == "engineering_consent_stale"
        # explicit takeover in another tab rotates the lease and expires the scope
        src2 = c.ok("/api/study/assistant", auth)
        conv2 = authorize(c, src2["snapshot_handle"])["conversation_id"]
        key = view["study"]["study_key"]
        status, warn = c.post("/api/study/reopen", {"study_key": key})  # 3A.2: warned first
        assert status == 409 and warn["error_code"] == "study_open_elsewhere"
        c.ok("/api/study/reopen", {"study_key": key, "take_over": True,
                                   "transfer_token": warn["transfer_token"]})
        status, out = c.post("/api/live/ask", {"conversation_id": conv2,
                                               "snapshot_handle": src2["snapshot_handle"],
                                               "request_id": "q3", "question": "Hello"})
        assert status == 403 and out["error_code"] == "engineering_scope_expired"
        assert len(t.bodies) == n
    finally:
        stop(server)


def test_c5_late_reply_stays_attributable_and_cannot_affect_the_current_draft(
        tmp_path: Path) -> None:
    entered, release = threading.Event(), threading.Event()

    def slow_tool_call(_req: dict[str, Any]) -> Any:
        entered.set()
        assert release.wait(30)
        return tools(tool_call("c1", "propose_plate", FIXTURE_PLATE_PROPOSAL))

    t = RecordingTransport([slow_tool_call, answer("unused continuation")])
    server, c = serve(tmp_path, t)
    try:
        view, auth = new_study(c)
        src = c.ok("/api/study/assistant", auth)
        conv = authorize(c, src["snapshot_handle"])["conversation_id"]
        out: dict[str, Any] = {}
        th = threading.Thread(target=lambda: out.update(res=c.post("/api/live/ask", {
            "conversation_id": conv, "snapshot_handle": src["snapshot_handle"],
            "request_id": "q1", "question": REQUEST})))
        th.start()
        assert entered.wait(30)
        save(c, auth, copy.deepcopy(PLATE), 0, "op-late-r1")  # saved while the call is open
        release.set()
        th.join(60)
        status, res = out["res"]
        assert len(t.bodies) == 1  # the continuation after the tool result was not sent
        assert res.get("error_code") == "engineering_scope_expired" or res.get(
            "status") != "answer_ready"
        exp = c.ok("/api/live/export", {"conversation_id": conv, "format": "json"})["export"]
        (late,) = exp["proposals"]
        assert late["study_revision"] == 0  # attributable to its original context
        status, body = c.post("/api/study/adopt", {**auth, "conversation_id": conv,
                                                   "proposal_id": late["proposal_id"]})
        assert status == 409 and body["error_code"] == "proposal_stale"
        assert c.ok("/api/study/state", auth)["study"]["saved_revision"] == 1
    finally:
        release.set()
        stop(server)


def test_c5_offline_fixture_needs_no_consent_and_records_its_local_scope(tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        _view, auth = new_study(c)
        src = c.ok("/api/study/assistant", auth)
        status, conv = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
        assert status == 200
        scope = conv["engineering_scope"]
        assert scope["decision"] == "not_required_offline_fixture" and scope["remote"] is False
        res = ask(c, src["snapshot_handle"], conv["conversation_id"], "q1", REQUEST)
        (prop,) = res["proposals"]
        view = c.ok("/api/study/adopt", {**auth, "conversation_id": conv["conversation_id"],
                                         "proposal_id": prop["proposal_id"]})
        assert view["preview"]["origin"]["proposal_id"] == prop["proposal_id"]
        # adoption alone changed no counts: the owner still has to Apply
        assert view["study"]["journal_count"] == 0 and view["study"]["saved_revision"] == 0
    finally:
        stop(server)
