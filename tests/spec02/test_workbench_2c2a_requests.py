"""2C.2A Check 3: request and response fidelity (recording transport, offline).

Every outbound request body is captured at the transport boundary (raw bytes) and compared
with the sanitized per-call record built from the adapter's own serialization. Replies with
tricky text are compared across the stored original, the displayed text, the next-turn
history payload, the JSON export and the Markdown export.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from wb2c2a import FAKE_KEY, answer, import_controller, tool_call, tools
from workbench_fakes import provider_body

from thermalfea.study.workbench import export_model_file_snapshot
from thermalfea.study.workbench_export import (
    validate_investigation_export,
    validate_markdown_correspondence,
)
from thermalfea.study.workbench_live import SnapshotCache

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "wb2c2a_ex_r", REPO / "examples" / "workbench_2c1" / "make_inspection_examples.py")
assert _spec and _spec.loader
EX = importlib.util.module_from_spec(_spec)
sys.modules["wb2c2a_ex_r"] = EX
_spec.loader.exec_module(EX)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture(scope="module")
def snap(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    paths = EX.write_examples(tmp_path_factory.mktemp("rq") / "ex")
    return export_model_file_snapshot(paths["model"])


class RawTransport:
    """Records the exact request bytes; replies are scripted (message, finish[, usage])."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.raw: list[bytes] = []

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(b) for b in self.raw]

    def __call__(self, method, url, headers, body, timeout_s):  # noqa: ANN001
        self.raw.append(body)
        req = json.loads(body)
        reply = self.script.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            return reply(req)
        msg, finish, *rest = reply
        out = provider_body(msg, finish, model=req["model"],
                            usage=rest[0] if rest else None)
        return 200, {}, json.dumps(out).encode("utf-8")


def _records(ctrl: Any, conv: str, rid: str) -> dict[str, Any]:
    st, rec = ctrl.request_records({"conversation_id": conv, "request_id": rid})
    assert st == 200, rec
    return rec


def _ask(ctrl: Any, h: str, conv: str, rid: str, q: str) -> tuple[int, dict[str, Any]]:
    return ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id=rid, question=q)


def _compare(body: dict[str, Any], raw: bytes, rec: dict[str, Any],
             content: dict[str, Any]) -> None:
    """The sanitized record states exactly what the serialized request carried."""
    assert rec["byte_counts"]["body_bytes"] == len(raw)
    msgs = body["messages"]
    assert [m["role"] for m in msgs] == [r["role"] for r in rec["messages"]]
    assert [r["ordinal"] for r in rec["messages"]] == list(range(1, len(msgs) + 1))
    for m, r in zip(msgs, rec["messages"], strict=True):
        e = content[r["entry_id"]]
        assert r["bytes"] == len(json.dumps(m, ensure_ascii=False).encode("utf-8"))
        if m["role"] == "system":
            assert e["text"] is None and r["availability"] == "withheld"
        elif m["role"] in ("user", "tool"):
            assert e["text"] == m["content"]
        elif m["role"] == "assistant":
            assert e["text"] == (m.get("content") or "")
            assert [c["call_id"] for c in e.get("tool_calls", [])] == [
                c["id"] for c in m.get("tool_calls") or []]
    # Tools are their own field, in transmitted order.
    assert [t["name"] for t in rec["tools"]] == [t["function"]["name"] for t in body["tools"]]
    assert set(rec["settings"]) == set(body) - {"messages", "tools"}


TRICKY = (
    "  Leading spaces\n\n```python\nx = 1\n```\n````\nnested ```fence```\n````\n"
    "Unicode: ΔT = 25 K · 25 µm · 温度\nLaTeX: $$R = \\frac{1}{hA}$$ and \\(q''\\)\n"
    "<script>alert('x')</script> <b>bold?</b> ID part:abc123\n   \n"
    "[[thermalfea-intent: answer]]\n\n"
)


def test_three_calls_siblings_rejection_and_revision_match_the_wire(
    tmp_path: Path, snap: dict[str, Any]
) -> None:
    t = RawTransport([
        tools(tool_call("a1", "inspect_model", {}),
              tool_call("a2", "list_objects", {"kind": "part"})),
        ({"content": "Checking the die.", "tool_calls": [
            tool_call("b1", "inspect_object", {"name": "Spreader"}),
            tool_call("b2", "inspect_object", {"name": "Power die"})]}, "tool_calls"),
        ({"content": TRICKY}, "stop", {}),  # usage omitted: must stay unavailable, not 0
        answer("Second question answered."),
    ])
    ctrl, h, conv = import_controller(tmp_path, snap, t)
    st, r1 = _ask(ctrl, h, conv, "q1", "What is connected to the die?")
    assert st == 200 and r1["status"] == "answer_ready", r1.get("error")
    st, r2 = _ask(ctrl, h, conv, "q2", "And the fin block?")
    assert st == 200
    rec1, rec2 = _records(ctrl, conv, "q1"), _records(ctrl, conv, "q2")
    reqs = rec1["requests"] + rec2["requests"]
    content = {**rec1["content"], **rec2["content"]}
    assert len(reqs) == 4 == len(t.raw)
    for body, raw, rec in zip(t.bodies, t.raw, reqs, strict=True):
        _compare(body, raw, rec, content)
        assert rec["state"] == "returned"
    # Grouping and chronology: call 1 has no tool results; call 2 carries the two sibling
    # requests grouped in one assistant message followed by their results in order.
    c1, c2, c3 = rec1["requests"]
    assert not [m for m in c1["messages"] if m["role"] == "tool"]
    a = [m for m in c2["messages"] if m["role"] == "assistant"]
    assert len(a) == 1 and a[0]["tool_call_ids"] == ["a1", "a2"]
    assert [m["tool_call_id"] for m in c2["messages"] if m["role"] == "tool"] == ["a1", "a2"]
    tool3 = [m for m in c3["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool3] == ["a1", "a2", "b1", "b2"]
    assert all(m["inclusion"] == "repeated" for m in tool3[:2])
    assert all(m["inclusion"] == "new" for m in tool3[2:])
    assert [m.get("evidence_ids") for m in tool3] == [["inspection-1"], ["inspection-2"], [],
                                                     ["inspection-3"]]
    # Visible text accompanying tool requests is kept with the request.
    asst2 = [m for m in c3["messages"] if m["role"] == "assistant"][1]
    assert content[asst2["entry_id"]]["text"] == "Checking the die."
    # Missing usage is unavailable, never zero.
    assert c3["usage"]["prompt_tokens"] is None and c3["usage"]["basis"] == "unavailable"
    # Repeated content across questions: q1's question is the same entry in q2's history.
    q1_user = c1["messages"][-1]
    q2_hist = rec2["requests"][0]["messages"][1]
    assert q2_hist["entry_id"] == q1_user["entry_id"] and q2_hist["inclusion"] == "repeated"
    assert q2_hist["source_question_id"] == "q1" and q2_hist["origin"] == "history"


def test_original_display_history_and_exports_agree(tmp_path: Path,
                                                    snap: dict[str, Any]) -> None:
    t = RawTransport([({"content": TRICKY}, "stop"), answer("ok")])
    ctrl, h, conv = import_controller(tmp_path, snap, t)
    st, r1 = _ask(ctrl, h, conv, "q1", "Describe the die.")
    assert st == 200 and r1["status"] == "answer_ready"
    orig = r1["original_response"]
    assert orig["original"]["text"] == TRICKY  # whitespace, fences, Unicode, marker kept
    assert orig["original"]["availability"] == "present"
    assert "[[thermalfea-intent" not in orig["display_text"]
    assert orig["display_text"] == r1["text"]
    assert any("Intent marker" in x for x in orig["transformations"])
    assert any("whitespace" in x for x in orig["transformations"])
    # History payload for the next question is the recorded history text, not the original.
    st, _ = _ask(ctrl, h, conv, "q2", "Next?")
    hist_asst = t.bodies[1]["messages"][2]
    assert hist_asst["role"] == "assistant" and hist_asst["content"] == orig["history_text"]
    st, doc = ctrl.export_investigation(conversation_id=conv, fmt="both")
    assert st == 200
    assert validate_investigation_export(doc["export"]) == []
    assert validate_markdown_correspondence(doc["export"], doc["markdown"]) == []
    q1 = doc["export"]["questions"][0]
    assert q1["responses"][0]["original"]["text"] == TRICKY
    # Corrupt the Markdown copy: correspondence fails.
    bad = doc["markdown"].replace("温度", "temp")
    assert validate_markdown_correspondence(doc["export"], bad)


def test_marker_only_redaction_and_no_hidden_reasoning(tmp_path: Path,
                                                       snap: dict[str, Any]) -> None:
    t = RawTransport([
        ({"content": "  [[thermalfea-intent: answer]]  ",
          "reasoning_details": [{"type": "reasoning.text", "text": "PRIVATE-THOUGHT-77"}]},
         "stop"),
        ({"content": f"Key leaked: {FAKE_KEY} end"}, "stop"),
    ])
    ctrl, h, conv = import_controller(tmp_path, snap, t)
    st, r1 = _ask(ctrl, h, conv, "q1", "Hello?")
    assert r1["termination"] == "empty_reply"
    o1 = r1["original_response"]
    assert o1["original"]["text"] == "  [[thermalfea-intent: answer]]  "
    assert o1["display_text"] is None and o1["history_text"] is None
    st, r2 = _ask(ctrl, h, conv, "q2", "Again?")
    o2 = r2["original_response"]
    assert o2["original"]["availability"] == "redacted"
    assert FAKE_KEY not in json.dumps(o2) and "[REDACTED]" in o2["original"]["text"]
    st, doc = ctrl.export_investigation(conversation_id=conv, fmt="both")
    blob = json.dumps(doc, ensure_ascii=False)
    assert "PRIVATE-THOUGHT-77" not in blob and FAKE_KEY not in blob
    # The marker-only reply did not enter history.
    assert all("thermalfea-intent" not in m.get("content", "") for m in t.bodies[1]["messages"]
               if m["role"] == "assistant")


def test_timeout_cancellation_and_blocked_dispatch_states(tmp_path: Path,
                                                         snap: dict[str, Any]) -> None:
    t = RawTransport([TimeoutError("read timed out")])
    ctrl, h, conv = import_controller(tmp_path, snap, t)
    st, r = _ask(ctrl, h, conv, "q1", "Slow?")
    rec = _records(ctrl, conv, "q1")["requests"][0]
    assert rec["state"] == "receipt_unknown" and len(t.raw) == 1

    # Snapshot expiry between calls: the continuation is blocked and lists no contents.
    now = [1000.0]
    cache = SnapshotCache(ttl_s=100.0, clock=lambda: now[0])

    def expire(req: dict[str, Any]) -> Any:
        now[0] += 500.0
        body = provider_body({"content": "", "tool_calls": [
            tool_call("e1", "inspect_model", {})]}, "tool_calls", model=req["model"])
        return 200, {}, json.dumps(body).encode("utf-8")

    t2 = RawTransport([expire])
    from wb2c2a import share_approve
    from workbench_fakes import MODEL

    from thermalfea.study.openrouter_adapter import OpenRouterConfig
    from thermalfea.study.workbench_live import LiveWorkbenchController
    h2 = cache.put(snap)
    ctrl2 = LiveWorkbenchController(OpenRouterConfig(api_key=FAKE_KEY, model=MODEL), cache,
                                    transport=t2, profile_store_path=tmp_path / "p2.json")
    conv2 = share_approve(ctrl2, h2)["conversation_id"]
    st, r = _ask(ctrl2, h2, conv2, "q1", "List")
    assert st == 403
    reqs = _records(ctrl2, conv2, "q1")["requests"]
    assert [x["state"] for x in reqs] == ["returned", "blocked_before_dispatch"]
    assert reqs[1]["messages"] == [] and len(t2.raw) == 1


def test_stop_during_call_records_returned_after_stop(tmp_path: Path,
                                                      snap: dict[str, Any]) -> None:
    holder: dict[str, Any] = {}

    def stop_then_answer(req: dict[str, Any]) -> Any:
        holder["ctrl"].stop()
        body = provider_body({"content": "late"}, "stop", model=req["model"])
        return 200, {}, json.dumps(body).encode("utf-8")

    t = RawTransport([stop_then_answer])
    ctrl, h, conv = import_controller(tmp_path, snap, t)
    holder["ctrl"] = ctrl
    st, r = _ask(ctrl, h, conv, "q1", "Stop me")
    assert r["termination"] in ("stopped_late_settlement", "stopped")
    rec = _records(ctrl, conv, "q1")["requests"][0]
    assert rec["state"] == "returned_after_stop"
