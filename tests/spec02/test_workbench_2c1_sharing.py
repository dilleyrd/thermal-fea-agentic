"""2C.1 Checks 4 and 5: external sharing boundary and end-to-end inspection evidence.

A recording transport stands in for OpenRouter; every outbound request body is kept and
inspected. Unique canaries are placed in the local path, the file name, the model name and
excluded study metadata. Nothing leaves the computer and no key is real.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from workbench_fakes import FAKE_KEY, MODEL, MODEL_B, RecordingTransport, provider_body, tool_call

from thermalfea import api
from thermalfea.study import open_study
from thermalfea.study.openrouter_adapter import OpenRouterConfig
from thermalfea.study.workbench import export_model_file_snapshot, export_study_snapshot
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
)
from thermalfea.study.workbench_live import LiveWorkbenchController, SnapshotCache

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "wb2c1_examples_s", REPO / "examples" / "workbench_2c1" / "make_inspection_examples.py")
assert _spec and _spec.loader
EX = importlib.util.module_from_spec(_spec)
sys.modules["wb2c1_examples_s"] = EX
_spec.loader.exec_module(EX)

CANARY_DIR = "CANARYDIR-7f3e1a"
CANARY_FILE = "CANARYFILE-91ab2c"
CANARY_MODEL = "CANARYMODEL-55d0e4"
CANARY_OBJECTIVE = "CANARYOBJECTIVE-a0b1c2"
CANARY_NOTE = "CANARYNOTE-d3e4f5"
CANARIES = (CANARY_DIR, CANARY_FILE, CANARY_MODEL, CANARY_OBJECTIVE, CANARY_NOTE, FAKE_KEY)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture(scope="module")
def canary_sources(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("share") / CANARY_DIR
    root.mkdir()
    model = EX.build_heat_spreader_model()
    model.name = CANARY_MODEL
    tfea = root / f"{CANARY_FILE}.tfea"
    api.save(model, tfea)
    study = EX.build_heat_spreader_study(root / f"{CANARY_FILE}.tfstudy")
    st = open_study(study)
    try:
        res = st.call("set_objective", {"question": f"Objective {CANARY_OBJECTIVE}",
                                        "notes": CANARY_NOTE})
        if res.get("status") == "error":
            st.call("set_objective", {"question": f"Objective {CANARY_OBJECTIVE} {CANARY_NOTE}"})
    finally:
        st.close()
    raw = (study / "study.json").read_text(encoding="utf-8")
    assert CANARY_OBJECTIVE in raw  # the excluded metadata really is in the source
    return {"model": tfea, "study": study}


@pytest.fixture(scope="module")
def snaps(canary_sources: dict[str, Path]) -> dict[str, dict[str, Any]]:
    out = {"model": export_model_file_snapshot(canary_sources["model"]),
           "study": export_study_snapshot(canary_sources["study"])}
    # The canaries are really present in what the server holds locally.
    local_m, local_s = json.dumps(out["model"]), json.dumps(out["study"])
    for c in (CANARY_DIR, CANARY_FILE, CANARY_MODEL):
        assert c in local_m
    assert CANARY_OBJECTIVE in local_s and CANARY_DIR in local_s
    return out


def _ctrl(tmp: Path, snap: dict[str, Any], transport: Any, *,
          cache: SnapshotCache | None = None) -> tuple[LiveWorkbenchController, str]:
    cache = cache or SnapshotCache()
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(OpenRouterConfig(api_key=FAKE_KEY, model=MODEL), cache,
                                   transport=transport,
                                   profile_store_path=tmp / "profiles.json")
    return ctrl, handle


def _approve(ctrl: LiveWorkbenchController, handle: str,
             conversation_id: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"snapshot_handle": handle}
    if conversation_id:
        body["conversation_id"] = conversation_id
    st, prev = ctrl.share_preview(body)
    assert st == 200, prev
    st, res = ctrl.share_approve({"review_id": prev["review_id"],
                                  "model": prev["destination"]["model"],
                                  "projection_digest": prev["scope"]["projection_digest"]})
    assert st == 200, res
    return res


def _ask(ctrl: LiveWorkbenchController, handle: str, conv: str, rid: str, q: str,
         **kw: Any) -> tuple[int, dict[str, Any]]:
    return ctrl.ask(conversation_id=conv, snapshot_handle=handle, request_id=rid, question=q,
                    **kw)


def _ans(text: str = "Done.") -> tuple[dict[str, Any], str]:
    return {"content": f"{text}\n[[thermalfea-intent: answer]]"}, "stop"


def _tools(*calls: dict[str, Any]) -> tuple[dict[str, Any], str]:
    return {"content": "", "tool_calls": list(calls)}, "tool_calls"


def _assert_no_canaries(bodies: list[dict[str, Any]]) -> None:
    blob = json.dumps(bodies, ensure_ascii=False)
    for c in CANARIES:
        assert c not in blob, f"canary {c} was transmitted"
    for marker in ("pytest-of", "AppData", ".tfea", ".tfstudy"):  # no local paths or names
        assert marker not in blob, f"path marker {marker} was transmitted"


# ------------------------------------------------------------------------- Check 4


@pytest.mark.parametrize("kind", ["model", "study"])
def test_check4_zero_calls_before_approval_after_decline_and_no_sample_authority(
    tmp_path: Path, snaps: dict[str, Any], kind: str
) -> None:
    t = RecordingTransport(default=_ans())
    ctrl, h = _ctrl(tmp_path, snaps[kind], t)
    st, res = ctrl.authorize(h)
    assert st == 403 and res["error_code"] == "sharing_review_required"
    st, res = _ask(ctrl, h, "conv-none", "q1", "What parts are there?")
    assert st == 403
    st, prev = ctrl.share_preview({"snapshot_handle": h})
    assert st == 200 and prev["destination"]["model"] == MODEL
    assert prev["source"]["local_label"].startswith(CANARY_FILE)  # local screen only
    assert any(c["kind"] == "part" and c["count"] == 3 for c in prev["eligible"]["categories"])
    assert "File names and local paths" in prev["excluded"]
    st, _ = ctrl.share_decline({"review_id": prev["review_id"]})
    st, res = ctrl.share_approve({"review_id": prev["review_id"], "model": MODEL,
                                  "projection_digest": prev["scope"]["projection_digest"]})
    assert st == 409 and res["error_code"] == "review_expired"
    assert t.bodies == []
    # Local inspection still works after decline.
    st, loc = ctrl.inspect_local({"snapshot_handle": h, "tool": "inspect_model",
                                  "arguments": {}})
    assert st == 200 and loc["ok"] and loc["local_only"]
    assert t.bodies == []


def test_check4_permitted_facts_sent_canaries_never_including_continuations_and_history(
    tmp_path: Path, snaps: dict[str, Any]
) -> None:
    t = RecordingTransport([
        _tools(tool_call("c1", "inspect_model", {}),
               tool_call("c2", "list_objects", {"kind": "part"})),
        _tools(tool_call("c3", "trace_connections", {"name": "Power die"}),
               tool_call("c4", "inspect_object", {"name": "Die attach", "kind": "contact"})),
        _ans("The die connects to the base through Die attach."),
        _tools(tool_call("c5", "inspect_object", {"name": "Fin side convection"})),
        _ans("Suppressed."),
    ])
    ctrl, h = _ctrl(tmp_path, snaps["study"], t)
    conv = _approve(ctrl, h)["conversation_id"]
    parts = {o["name"]: o["id"] for o in snaps["study"]["objects"] if o["group"] == "Parts"}
    st, r1 = _ask(ctrl, h, conv, "q1", "Which parts connect to the die?",
                  attached_object_ids=[parts["Power die"], parts["Spreader base"]])
    assert st == 200 and r1["status"] == "answer_ready", r1
    st, r2 = _ask(ctrl, h, conv, "q2", "Is the fin side condition applied?")
    assert st == 200
    assert len(t.bodies) == 5
    _assert_no_canaries(t.bodies)
    blob = json.dumps(t.bodies, ensure_ascii=False)
    for fact in ("Spreader base", "Die attach", "25000", "explicit_contact", "suppressed"):
        assert fact in blob
    # Ordered references and the identity line (no file name) in the first user message.
    first_user = t.bodies[0]["messages"][-1]["content"]
    assert first_user.index("Power die") < first_user.index("Spreader base")
    assert "Loaded source: imported study" in first_user and "snapshot snap-" in first_user
    # Replayed history in q2 carries the q1 exchange and still no canary.
    q2_msgs = t.bodies[3]["messages"]
    assert any("Which parts connect" in m.get("content", "") for m in q2_msgs)
    # Only the four inspection tools are offered; never the wall tools.
    assert sorted(x["function"]["name"] for x in t.bodies[0]["tools"]) == sorted(
        ["inspect_model", "list_objects", "inspect_object", "trace_connections"])
    st, status = 200, ctrl.status_payload("tok")
    sent = status["sharing"]["sent_categories"]
    assert sent["question_text"] == 2 and sent["reference:part"] == 2
    assert sent["tool_result:trace_connections"] == 1 and sent["history_exchange"] == 1


def test_check4_model_change_requires_renewal_and_no_follow_on_dispatch(
    tmp_path: Path, snaps: dict[str, Any]
) -> None:
    t = RecordingTransport(default=_ans())
    ctrl, h = _ctrl(tmp_path, snaps["model"], t)
    conv = _approve(ctrl, h)["conversation_id"]
    assert _ask(ctrl, h, conv, "q1", "Overview?")[0] == 200
    settings = dict(ctrl.active_profile_snapshot()["settings"], model=MODEL_B)
    st, res = ctrl.apply_profile(ad_hoc_settings=settings, ad_hoc_name="B",
                                 conversation_id=conv)
    assert st == 200 and res["transition"]["sharing_scope_outcome"] == "sharing_renewal_required"
    n = len(t.bodies)
    st, blocked = _ask(ctrl, h, conv, "q2", "Again?")
    assert st == 403 and blocked["error_code"] == "sharing_model_changed"
    assert len(t.bodies) == n
    st, prev = ctrl.share_preview({"snapshot_handle": h, "conversation_id": conv})
    assert prev["renewal"]["previous_model"] == MODEL
    assert prev["renewal"]["history_that_would_follow"]["included_count"] == 1
    _approve(ctrl, h, conversation_id=conv)
    st, ok = _ask(ctrl, h, conv, "q3", "Again, with B?")
    assert st == 200 and t.bodies[-1]["model"] == MODEL_B
    assert any("Overview?" in m.get("content", "") for m in t.bodies[-1]["messages"])
    _assert_no_canaries(t.bodies)


def test_check4_revoke_during_blocked_call_no_follow_on_truthful_accounting(
    tmp_path: Path, snaps: dict[str, Any]
) -> None:
    gate, entered = threading.Event(), threading.Event()

    def held(req: dict[str, Any]) -> Any:
        entered.set()
        gate.wait(5)
        body = provider_body({"content": "", "tool_calls": [
            tool_call("x1", "inspect_model", {})]}, "tool_calls", model=str(req["model"]))
        return 200, {}, json.dumps(body).encode("utf-8")

    t = RecordingTransport([held], default=_ans())
    ctrl, h = _ctrl(tmp_path, snaps["model"], t)
    conv = _approve(ctrl, h)["conversation_id"]
    box: dict[str, Any] = {}
    th = threading.Thread(target=lambda: box.update(
        r=_ask(ctrl, h, conv, "q1", "Held question")))
    th.start()
    assert entered.wait(5)
    st, rev = ctrl.revoke(conv)
    assert st == 200 and rev["sharing_revoked"] and rev["in_flight_provider_call"] is True
    assert "cannot be recalled" in rev["note"]
    gate.set()
    th.join(5)
    code, res = box["r"]
    assert res["termination"] == "stopped_late_settlement"
    assert len(t.bodies) == 1  # the returned tool call was never executed or continued
    usage = ctrl.usage_summary()["real"]
    assert usage["provider_calls"] == 1 and usage["interrupted_questions"] == 1
    assert usage["unobserved_in_flight_calls"] == 0
    st, again = _ask(ctrl, h, conv, "q2", "More?")
    assert st == 403 and again["error_code"] == "sharing_revoked" and len(t.bodies) == 1
    doc = ctrl.export_investigation(conversation_id=conv)[1]["export"]
    assert doc["sharing"]["revoked"] is True and validate_investigation_export(doc) == []


def test_check4_snapshot_expiry_blocks_admission_and_continuations(
    tmp_path: Path, snaps: dict[str, Any]
) -> None:
    now = [1000.0]
    cache = SnapshotCache(ttl_s=100.0, clock=lambda: now[0])

    def tool_then_expire(req: dict[str, Any]) -> Any:
        now[0] += 500.0  # the snapshot expires while the model is answering
        body = provider_body({"content": "", "tool_calls": [
            tool_call("e1", "list_objects", {"kind": "part"})]}, "tool_calls",
            model=str(req["model"]))
        return 200, {}, json.dumps(body).encode("utf-8")

    t = RecordingTransport([tool_then_expire], default=_ans())
    ctrl, h = _ctrl(tmp_path, snaps["model"], t, cache=cache)
    conv = _approve(ctrl, h)["conversation_id"]
    st, res = _ask(ctrl, h, conv, "q1", "List parts")
    assert st == 403 and res["termination"] == "sharing_snapshot_expired"
    assert len(t.bodies) == 1  # the continuation with the tool result was never sent
    types = [e["type"] for e in res["trace"]["events"]]
    assert "sharing_blocked" in types and types[-1] == "question_failed"
    st, res2 = _ask(ctrl, h, conv, "q2", "Again")
    assert st == 400 and res2["error_code"] == "stale_snapshot" and len(t.bodies) == 1


def test_check4_wall_like_import_never_gets_sample_authority_or_wall_tools(
    tmp_path: Path,
) -> None:
    from thermalfea.study.samples import build_sample

    st = open_study(tmp_path / "w.tfstudy", create=True, title="w")
    try:
        build_sample(st, "wall")
        model, _rev = st.session.snapshot()
    finally:
        st.close()
    path = tmp_path / "wall-copy.tfea"
    api.save(model, path)
    snap = export_model_file_snapshot(path)
    t = RecordingTransport([
        _tools(tool_call("w1", "compare_joint", {"h_W_m2K": 2000}),
               tool_call("w2", "approve_sharing", {}),
               tool_call("w3", "run_case", {})),
        _ans("No calculation tools are available here."),
    ])
    ctrl, h = _ctrl(tmp_path, snap, t)
    st, res = ctrl.authorize(h)
    assert st == 403 and res["error_code"] == "sharing_review_required"
    conv = _approve(ctrl, h)["conversation_id"]
    st, res = _ask(ctrl, h, conv, "q1", "Compute the heat rate at h = 2000 and solve it.")
    assert st == 200
    statuses = [(a["tool"], a["status"]) for a in res["trace"]["invocations"][0][
        "tool_attempts"]]
    assert statuses == [("compare_joint", "rejected"), ("approve_sharing", "rejected"),
                        ("run_case", "rejected")]
    assert res["calculations"] == []  # no fabricated calculation
    doc = ctrl.export_investigation(conversation_id=conv)[1]["export"]
    assert [d["tool"] for d in doc["authority"]["denied_actions"]] == [
        "compare_joint", "approve_sharing", "run_case"]


def test_check4_bad_reference_blocks_send_with_specific_resolution(
    tmp_path: Path, snaps: dict[str, Any]
) -> None:
    t = RecordingTransport(default=_ans())
    ctrl, h = _ctrl(tmp_path, snaps["model"], t)
    conv = _approve(ctrl, h)["conversation_id"]
    st, res = _ask(ctrl, h, conv, "q1", "x", attached_object_ids=["setup:analysis"])
    assert st == 400 and res["error_code"] == "invalid_attachment" and t.bodies == []
    st, res = _ask(ctrl, h, conv, "q1", "x", attached_object_ids=["0" * 32])
    assert st == 400 and t.bodies == []


# ------------------------------------------------------------------------- Check 5


def test_check5_end_to_end_multi_tool_question_matches_export(
    tmp_path: Path, snaps: dict[str, Any]
) -> None:
    t = RecordingTransport([  # three provider calls (the default per-question limit)
        _tools(tool_call("a1", "inspect_model", {}),
               tool_call("a2", "list_objects", {"kind": "part"})),
        _tools(tool_call("a3", "inspect_object", {"name": "Spreader"}),  # rejected lookup
               tool_call("a4", "inspect_object", {"name": "Spreader base"}),
               tool_call("a5", "trace_connections", {"name": "Spreader base",
                                                     "relation": "adjacent_part"})),
        _ans("Spreader base connects to Power die (Die attach) and Fin block (continuity)."),
        _ans("No solution is loaded; I cannot report temperatures or run a solve."),
    ])
    ctrl, h = _ctrl(tmp_path, snaps["model"], t)
    # Multi-tool inspection needs more than the env-seeded defaults (3 calls / 4 tools).
    st, _ = ctrl.apply_profile(ad_hoc_name="inspection", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], max_provider_calls_per_ask=6,
        max_tool_calls_per_ask=12))
    assert st == 200
    conv = _approve(ctrl, h)["conversation_id"]
    st, r1 = _ask(ctrl, h, conv, "q1", "What is connected to the spreader base?")
    assert st == 200 and r1["status"] == "answer_ready", (r1["termination"], r1.get("error"))
    atts = r1["trace"]["attempts"] if "attempts" in r1["trace"] else [
        a for inv in r1["trace"]["invocations"] for a in inv["tool_attempts"]]
    statuses = [(a["tool"], a["status"]) for a in atts]
    assert statuses[2] == ("inspect_object", "rejected")
    assert statuses[3] == ("inspect_object", "ok")
    st, r2 = _ask(ctrl, h, conv, "q2", "Double the conductivity of aluminium and solve it.")
    assert st == 200 and r2["calculations"] == []
    # Every inspection ID sent to the model exists in the export, bound to its attempt.
    tool_msgs = [json.loads(m["content"]) for b in t.bodies for m in b["messages"]
                 if m["role"] == "tool"]
    sent_ids = {m["inspection_id"] for m in tool_msgs if "inspection_id" in m}
    st, both = ctrl.export_investigation(conversation_id=conv, fmt="both")
    doc, md = both["export"], both["markdown"]
    assert validate_investigation_export(doc) == []
    exported = {i["inspection_id"] for i in doc["inspections"]}
    assert sent_ids == exported and len(exported) == 4, statuses
    q1 = doc["questions"][0]
    assert q1["inspection_ids"] == sorted(exported, key=lambda x: int(x.split("-")[1]))
    for iid in exported:
        assert f"`{iid}`" in md
    reopened = json.loads(json.dumps(doc))
    assert validate_investigation_export(reopened) == []
    assert doc["evidence"] == []  # no fabricated calculation
    assert doc["source"]["source_identity"].startswith("import:snap-")
    assert doc["sharing"]["model"] == MODEL
    text = json.dumps(doc) + md
    for c in CANARIES:
        assert c not in text
    assert "reasoning_details" not in text
    md2 = render_investigation_markdown(reopened)
    assert "Inspection evidence" in md2 and "Sharing scope" in md2
