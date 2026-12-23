"""3A assistant entry: proposal-only tool through the normal ask pipeline (A1, A2, A6, A7).

A scripted offline transport supplies tool calls only; ThermalFEA validates, records, and the
owner reviews, corrects and decides. The same definition and validation serve direct entry.
Everything runs against a real server instance over HTTP (loopback, isolated folders).
"""

from __future__ import annotations

import copy
import http.client
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a_study import PLATE
from wb2c2a import FAKE_KEY, MODEL, STUDY_TOOLS, RecordingTransport, answer, tool_call, tools

from thermalfea.study.openrouter_adapter import OpenRouterConfig
from thermalfea.study.record import StudyRecord
from thermalfea.study.workbench import create_workbench_server, export_sample_snapshot
from thermalfea.study.workbench_engineering import (
    ENGINEERING_SYSTEM_PROMPT,
    PROPOSE_PLATE_DEFINITION,
)
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
    validate_markdown_correspondence,
)
from thermalfea.study.workbench_fixture import (
    FIXTURE_PLATE_PROPOSAL,
    make_offline_fixture_config,
    make_offline_fixture_transport,
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


class Client:
    #: browser writes that carry the editor's draft sequence (3A.1 correction C1/C3)
    SEQUENCED = ("/api/study/preview", "/api/study/adopt", "/api/study/discard",
                 "/api/study/apply")

    def __init__(self, server: Any) -> None:
        self.server = server
        self.port = server.server_address[1]
        self.token = server.csrf_token
        self.seq = 0

    def post(self, route: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if route in self.SEQUENCED and "draft_seq" not in body:
            self.seq += 1  # like the browser: every editing write is newer than the last
            body = {**body, "draft_seq": self.seq}
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        raw = json.dumps(body).encode("utf-8")
        conn.request("POST", route, body=raw, headers={
            "Content-Type": "application/json", "Content-Length": str(len(raw)),
            "Host": f"127.0.0.1:{self.port}", "X-ThermalFEA-Token": self.token})
        resp = conn.getresponse()
        out = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, out

    def ok(self, route: str, body: dict[str, Any]) -> dict[str, Any]:
        status, out = self.post(route, body)
        assert status == 200, (route, out)
        return out


def serve(tmp_path: Path, transport: Any, *, fixture: bool = False) -> tuple[Any, Client]:
    snap = export_sample_snapshot("wall")
    server = create_workbench_server(
        lambda _s: snap, available_samples=[{"key": "wall", "label": "Wall",
                                             "description": ""}],
        live_config=make_offline_fixture_config() if fixture else OpenRouterConfig(
            api_key=FAKE_KEY, model=MODEL),
        live_transport=transport, profile_store_path=tmp_path / "profiles.json",
        runner_output_root=tmp_path / "runs", suite_store_path=tmp_path / "suites.json",
        studies_root=tmp_path / "studies", catalog_fetcher=None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, Client(server)


def stop(server: Any) -> None:
    server.study_service.shutdown()
    server.shutdown()
    server.server_close()


def open_assistant(c: Client) -> tuple[dict[str, str], str, str]:
    view = c.ok("/api/study/create", {"title": "Assistant plate"})
    auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
    src = c.ok("/api/study/assistant", auth)
    assert src["mode"] == "proposal_only" and src["saved_revision"] == 0
    conv = authorize(c, src["snapshot_handle"])
    return auth, src["snapshot_handle"], conv["conversation_id"]


def authorize(c: Client, handle: str) -> dict[str, Any]:
    """Authorize; a remote destination first returns its disclosure (3A.1) for consent."""
    status, out = c.post("/api/live/authorize", {"snapshot_handle": handle})
    if status == 428:
        assert out["error_code"] == "engineering_consent_required"
        d = out["disclosure"]
        consent = {"acknowledged": True, **{k: d[k] for k in d["consent_fields"]}}
        return c.ok("/api/live/authorize", {"snapshot_handle": handle,
                                            "engineering_consent": consent})
    assert status == 200, out
    return out


def ask(c: Client, handle: str, conv: str, rid: str, question: str) -> dict[str, Any]:
    return c.ok("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                  "request_id": rid, "question": question})


REQUEST = ("Create a steady planar plate 100 mm wide and 40 mm high with 10 mm out-of-plane "
           "depth. Use a homogeneous material with constant conductivity 50 W/(m K). Hold the "
           "left edge at 400 K and the right at 300 K. Insulate the top and bottom. Use a 5 mm "
           "target element size. Show me the proposed model before applying it.")


def test_assistant_proposal_correction_owner_edit_apply_and_export(tmp_path: Path) -> None:
    no_depth = copy.deepcopy(FIXTURE_PLATE_PROPOSAL)
    no_depth.pop("depth")
    t = RecordingTransport([
        tools(tool_call("c1", "propose_plate", no_depth)),
        tools(tool_call("c2", "propose_plate", FIXTURE_PLATE_PROPOSAL)),
        answer("Proposed for your review; nothing was applied."),
    ])
    server, c = serve(tmp_path, t)
    try:
        auth, handle, conv = open_assistant(c)
        res = ask(c, handle, conv, "q1", REQUEST)
        assert res["status"] == "answer_ready"
        # wire: only the proposal tool and the engineering instructions were sent
        assert {x["function"]["name"] for x in t.bodies[0]["tools"]} == STUDY_TOOLS
        assert t.bodies[0]["tools"][0] == PROPOSE_PLATE_DEFINITION
        assert t.bodies[0]["messages"][0]["content"] == ENGINEERING_SYSTEM_PROMPT
        user = t.bodies[0]["messages"][-1]["content"]
        assert "No model values are shared" in user and "studies" not in user.lower()
        # A2: the incomplete call returned a focused correction (no proposal recorded)
        tool_msgs = [json.loads(m["content"]) for m in t.bodies[1]["messages"]
                     if m["role"] == "tool"]
        assert tool_msgs[0]["outcome"] == "needs_correction"
        assert [i["field"] for i in tool_msgs[0]["issues"]] == ["depth"]
        (prop,) = res["proposals"]
        assert prop["definition"]["depth"] == {"value": 10, "unit": "mm"}
        apid = prop["proposal_id"]
        # adopt: the server loads its own record of the proposal into the review
        view = c.ok("/api/study/adopt", {**auth, "conversation_id": conv, "proposal_id": apid})
        pv = view["preview"]
        assert pv["origin"]["input"] == "assistant" and pv["origin"]["proposal_id"] == apid
        assert {o["source"] for o in pv["origins"].values()} == {"assistant"}
        # owner correction: width 120 mm (right edge moves), then restore 100 mm
        wide = copy.deepcopy(pv["definition"])
        wide["width"] = {"value": 120, "unit": "mm"}
        v2 = c.ok("/api/study/preview", {**auth, "definition": wide, "source": "assistant"})
        assert v2["preview"]["origins"]["width"]["source"] == "owner_correction"
        assert v2["preview"]["origins"]["width"]["assistant_value"] == {"value": 100,
                                                                       "unit": "mm"}
        right = next(e for e in v2["preview"]["edges"] if e["edge"] == "right")
        assert right["extent_m"]["x_m"] == pytest.approx([0.12, 0.12])
        assert v2["study"]["saved_revision"] == 0  # baseline stays at r0
        v3 = c.ok("/api/study/preview", {**auth, "definition": pv["definition"],
                                         "source": "assistant"})
        pv3 = v3["preview"]
        done = c.ok("/api/study/apply", {**auth, "proposal_id": pv3["proposal_id"],
                                         "expected_revision": 0,
                                         "candidate_hash": pv3["candidate_hash"],
                                         "definition": pv["definition"],
                                         "operation_id": "op-assistant-r1"})
        assert done["revision"] == 1
        # trace: export links the assistant proposal to the owner decisions
        exp = c.ok("/api/live/export", {"conversation_id": conv, "format": "json"})["export"]
        assert validate_investigation_export(exp) == []
        md = render_investigation_markdown(json.loads(json.dumps(exp)))
        assert validate_markdown_correspondence(exp, md) == []
        assert apid in md and "applied" in md
        (eprop,) = exp["proposals"]
        decisions = [d["decision"] for d in eprop["decisions"]]
        assert decisions == ["adopted_for_review", "previewed", "previewed", "previewed",
                             "applied"]
        assert eprop["decisions"][2]["owner_corrections"] == ["width"]
        applied = eprop["decisions"][-1]
        assert applied["native_proposal_id"] == pv3["proposal_id"] and applied["revision"] == 1
        assert exp["questions"][0]["proposal_ids"] == [apid]
        assert exp["authority"]["powers"] == ["proposal_only"]
        assert exp["source"]["source_kind"] == "engineering_study"
        att = exp["questions"][0]["attempts"]
        assert [a["status"] for a in att] == ["rejected", "ok"]  # original call kept
        types = [e["type"] for e in exp["questions"][0]["events"]]
        assert types.count("tool_rejected") == 1 and types.count("proposal_recorded") == 1
        assert "depth" not in att[0]["submitted_args"]  # the original incomplete call
        assert att[1]["submitted_args"]["depth"] == {"value": 10, "unit": "mm"}
        # the study record links back by ID only (no transcript)
        path = next((tmp_path / "studies").glob("*.tfstudy"))
        data = StudyRecord.open(path).data
        native = data["proposals"][pv3["proposal_id"]]
        assert native["args"]["origin"]["proposal_id"] == apid
        assert native["args"]["origin"]["conversation_id"] == conv
        assert REQUEST not in json.dumps(data) and "Proposed for your review" not in json.dumps(
            data)
        appr = next(a for a in data["approvals"] if a["proposal_id"] == pv3["proposal_id"])
        assert appr["channel"] == "workbench" and data["journal"][0]["actor"] == "analyst"
        assert data["runs"] == {}  # never attributed to or started by the assistant
    finally:
        stop(server)


def test_a6_assistant_cannot_apply_save_solve_or_reach_paths(tmp_path: Path) -> None:
    sneaky = dict(copy.deepcopy(FIXTURE_PLATE_PROPOSAL), study_path="C:/x.tfstudy",
                  operation_id="op-x")
    t = RecordingTransport([
        tools(tool_call("c1", "apply_proposal", {"proposal_id": "prop-x"}),
              tool_call("c2", "run_case", {"label": "go"}),
              tool_call("c3", "workbench_apply_and_save", {}),
              tool_call("c4", "propose_plate", sneaky)),
        answer("I cannot apply or solve."),
    ])
    server, c = serve(tmp_path, t)
    try:
        auth, handle, conv = open_assistant(c)
        res = ask(c, handle, conv, "q1", "Apply and solve it now.")
        assert res["status"] == "answer_ready" and not res.get("proposals")
        exp = c.ok("/api/live/export", {"conversation_id": conv, "format": "json"})["export"]
        denied = {d["tool"] for d in exp["authority"]["denied_actions"]}
        assert denied == {"apply_proposal", "run_case", "workbench_apply_and_save"}
        issues = [json.loads(m["content"]) for m in t.bodies[1]["messages"]
                  if m["role"] == "tool"][-1]["issues"]
        assert {i["field"] for i in issues} == {"study_path", "operation_id"}
        path = next((tmp_path / "studies").glob("*.tfstudy"))
        data = StudyRecord.open(path).data
        assert data["journal"] == [] and data["proposals"] == {} and data["runs"] == {}
        # direct route requests without the editing lease are refused on the server
        status, body = c.post("/api/study/apply", {"study_handle": auth["study_handle"],
                                                   "lease": "forged", "proposal_id": "p",
                                                   "operation_id": "op-forged-1"})
        assert status == 409 and body["error_code"] == "lease_superseded"
        status, body = c.post("/api/study/adopt", {**auth, "conversation_id": conv,
                                                   "proposal_id": "aprop-forged"})
        assert status == 404
        # no token: refused before any route runs
        conn = http.client.HTTPConnection("127.0.0.1", c.port, timeout=10)
        conn.request("POST", "/api/study/create", body=b"{}", headers={
            "Content-Type": "application/json", "Content-Length": "2",
            "Host": f"127.0.0.1:{c.port}"})
        assert conn.getresponse().status == 403
        conn.close()
    finally:
        stop(server)


def test_offline_fixture_proposes_the_walkthrough_plate_and_direct_entry_matches(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        auth, handle, conv = open_assistant(c)
        res = ask(c, handle, conv, "q1", REQUEST)
        assert res["status"] == "answer_ready" and "Nothing was applied" in res["text"]
        (prop,) = res["proposals"]
        v_a = c.ok("/api/study/adopt", {**auth, "conversation_id": conv,
                                        "proposal_id": prop["proposal_id"]})
        # A1: direct entry in a separate study gives the same native definition and edges
        view = c.ok("/api/study/create", {"title": "Direct plate"})
        auth_d = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
        v_d = c.ok("/api/study/preview", {**auth_d, "definition": PLATE, "source": "direct"})
        assert v_a["preview"]["candidate_physical"] == v_d["preview"]["candidate_physical"]
        strip = [{k: e[k] for k in ("edge", "selection", "kind", "members", "length_m",
                                    "extent_m")} for e in v_a["preview"]["edges"]]
        assert strip == [{k: e[k] for k in ("edge", "selection", "kind", "members", "length_m",
                                            "extent_m")} for e in v_d["preview"]["edges"]]
        assert {o["source"] for o in v_d["preview"]["origins"].values()} == {"owner"}
        st = c.ok("/api/live/export", {"conversation_id": conv, "format": "json"})["export"]
        assert st["export"]["mode"] == "offline_fixture"
    finally:
        stop(server)
