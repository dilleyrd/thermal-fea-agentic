"""2C.2A.2 Check 2 (WB-42): the optional context block is measured exactly once.

Each configuration's captured provider body is compared with the recorded estimate for the
same call: the block message appears once, its UTF-8 content bytes equal the estimate's
``context_block`` category, and preview, admission and trace agree. Capacity checks use the
same estimate before every dispatch. Offline: recording transports and temporary stores.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from test_workbench_2c2a_context import EX, Q1_SCRIPT, _ask
from wb2c2a import RecordingTransport, answer, import_controller, share_approve, tool_call, tools

from thermalfea.study import workbench_live
from thermalfea.study.workbench import export_model_file_snapshot
from thermalfea.study.workbench_context import BLOCK_HEADER
from thermalfea.study.workbench_events import TOOL_HEADROOM_TOKENS
from thermalfea.study.workbench_trace import estimate_input_context

VECTORS = json.loads(
    (Path(__file__).parent / "golden" / "regression_cases_2c2a2.json").read_text(encoding="utf-8")
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture(scope="module")
def snap(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    paths = EX.write_examples(tmp_path_factory.mktemp("ctx42") / "ex")
    return export_model_file_snapshot(paths["model"])


CONFIGS = {
    "directory_off": {"prior_tool_information": "none"},
    "previously_discovered": {"object_directory": "referenced", "prior_tool_information": "none"},
    "all_objects": {"object_directory": "all", "prior_tool_information": "none"},
    "selected_results": {"prior_tool_information": "selected"},
    "all_compatible": {"prior_tool_information": "all_compatible"},
}


def _block_msgs(body: dict[str, Any]) -> list[str]:
    return [m["content"] for m in body["messages"]
            if m["role"] == "user" and str(m["content"]).startswith(BLOCK_HEADER)]


def _cat(ctx: dict[str, Any], key: str) -> dict[str, Any] | None:
    return next((c for c in ctx["categories"] if c["key"] == key), None)


def _two_questions(tmp: Path, snap: dict[str, Any], settings: dict[str, Any],
                   q2_script: list[Any]) -> tuple[Any, str, str, RecordingTransport, dict]:
    t = RecordingTransport([*Q1_SCRIPT, *q2_script])
    ctrl, h, _ = import_controller(tmp, snap, t, approve=False, **settings)
    conv = share_approve(ctrl, h)["conversation_id"]
    st, r1 = _ask(ctrl, h, conv, "q1", "What is on the fin block?")
    assert st == 200 and r1["status"] == "answer_ready", r1
    if settings.get("prior_tool_information") == "selected":
        st, _ = ctrl.select_evidence({"conversation_id": conv, "inspection_id": "inspection-1",
                                      "include": True})
        assert st == 200
    st, prev = ctrl.preview_context(conversation_id=conv, snapshot_handle=h,
                                    question="Is anything on the fin side not applied?")
    assert st == 200
    return ctrl, h, conv, t, prev


@pytest.mark.parametrize("name", list(CONFIGS))
def test_wb42_block_counted_once_in_preview_admission_trace_and_followup(
    tmp_path: Path, snap: dict[str, Any], name: str,
) -> None:
    q2 = [tools(tool_call("c", "list_objects", {"kind": "part", "limit": 1})),
          answer("Q2 answer.")]
    ctrl, h, conv, t, prev = _two_questions(tmp_path, snap, CONFIGS[name], q2)
    st, r2 = _ask(ctrl, h, conv, "q2", "Is anything on the fin side not applied?")
    assert st == 200 and r2["status"] == "answer_ready", r2
    q2_bodies = t.bodies[-2:]  # call 1 and the follow-up call 2 of q2
    st, exp = ctrl.export_investigation(conversation_id=conv, fmt="json")
    q2rec = next(q for q in exp["export"]["questions"] if q["question_id"] == "q2")
    recorded = {c["invocation_index"]: c for c in q2rec["context"]}
    assert set(recorded) == {1, 2}

    if name == "directory_off":
        for body in q2_bodies:
            assert _block_msgs(body) == []
        for ctx in [prev["estimated_context"], *recorded.values()]:
            assert _cat(ctx, "context_block") is None and "context_block" not in ctx
        return

    for inv, body in zip((1, 2), q2_bodies, strict=True):
        (block,) = _block_msgs(body)  # exactly once, in both the first and follow-up call
        nbytes = len(block.encode("utf-8"))
        ctx = recorded[inv]
        assert _cat(ctx, "context_block")["bytes"] == nbytes
        assert ctx["context_block"]["content_bytes"] == nbytes
        assert ctx["context_block"]["counted_once_per_invocation"] is True
        # Never inside history or the stored question text: the block is the message right
        # before the question, and no earlier or later message carries it.
        msgs = body["messages"]
        i = next(k for k, m in enumerate(msgs) if m.get("content") == block)
        assert msgs[i + 1]["role"] == "user" and BLOCK_HEADER not in msgs[i + 1]["content"]
        for m in msgs[:i] + msgs[i + 1:]:
            assert BLOCK_HEADER not in str(m.get("content") or "")
        # The delta against the same estimate without the block is the content plus one
        # message frame; nothing is counted twice.
        without = estimate_input_context(
            system_prompt_text=body["messages"][0]["content"], tool_schemas=body["tools"],
            engineering_header="", history_exchanges=[], current_question="x",
            intermediate_assistant_messages=[], intermediate_tool_messages=[],
            reported_prompt_tokens=None)
        with_block = estimate_input_context(
            system_prompt_text=body["messages"][0]["content"], tool_schemas=body["tools"],
            engineering_header="", history_exchanges=[], current_question="x",
            intermediate_assistant_messages=[], intermediate_tool_messages=[],
            reported_prompt_tokens=None, context_block_text=block)
        assert with_block["total_bytes"] - without["total_bytes"] == nbytes + 34
    # Preview (next send) and the actual first call agree on the block.
    pctx = prev["estimated_context"]
    assert pctx["context_block"]["content_bytes"] == recorded[1]["context_block"]["content_bytes"]
    assert prev["context_block"]["block_bytes"] == recorded[1]["context_block"]["content_bytes"]
    # Admission record in the trace (context_assembled) agrees, and the review estimate,
    # the admission check and the first call's recorded estimate measure the same input.
    acc = next(e for e in q2rec["events"] if e["type"] == "context_assembled")
    assert acc["payload"]["context_block"]["block_bytes"] == pctx["context_block"]["content_bytes"]
    assert acc["payload"]["total_bytes"] == pctx["total_bytes"] == recorded[1]["total_bytes"]
    # No phantom calls: 2 for q1 (tools then answer) + 2 for q2.
    assert len(t.bodies) == 4


def test_wb42_utf8_probe_and_empty_block() -> None:
    probe = VECTORS["context"]["utf8_probe"]
    assert len(probe.encode("utf-8")) == VECTORS["context"]["probe_bytes"]
    kw: dict[str, Any] = dict(system_prompt_text="s", tool_schemas=[], engineering_header="",
                              history_exchanges=[], current_question="q",
                              intermediate_assistant_messages=[],
                              intermediate_tool_messages=[], reported_prompt_tokens=None)
    base = estimate_input_context(**kw)
    est = estimate_input_context(**kw, context_block_text=probe)
    assert est["context_block"]["content_bytes"] == VECTORS["context"]["probe_bytes"]
    assert _cat(est, "context_block")["bytes"] == VECTORS["context"]["probe_bytes"]
    # An empty or absent block leaves the pre-2C.2A.2 estimate byte-for-byte unchanged.
    assert estimate_input_context(**kw, context_block_text="") == base
    assert estimate_input_context(**kw, context_block_text=None) == base
    # Allocation of a reported total includes the block category exactly once.
    est_tok = estimate_input_context(**{**kw, "reported_prompt_tokens": 1000},
                                     context_block_text=probe)
    assert sum(c["estimated_tokens"] for c in est_tok["categories"]) == 1000
    assert [c["key"] for c in est_tok["categories"]].count("context_block") == 1


def _capacity_between(prev: dict[str, Any], max_out: int) -> int:
    """A capacity that fits the input without the block and fails with it."""
    total = prev["estimated_context"]["total_bytes"]
    block = prev["estimated_context"]["context_block"]["content_bytes"]
    without = total - block - 34
    cap = math.ceil(without / 4.0) + max_out + TOOL_HEADROOM_TOKENS
    assert math.ceil(total / 4.0) + max_out + TOOL_HEADROOM_TOKENS > cap
    return cap


def test_wb42_capacity_counts_the_block_at_admission(tmp_path: Path,
                                                     snap: dict[str, Any]) -> None:
    settings = {"object_directory": "all", "prior_tool_information": "none"}
    ctrl, h, conv, t, prev = _two_questions(tmp_path, snap, settings, [answer("unused")])
    assert prev["capacity"]["capacity_known"] is False  # unknown capacity: no local cap
    max_out = int(ctrl.active_profile_snapshot()["settings"]["max_output_tokens"])
    cap = _capacity_between(prev, max_out)
    st, res = ctrl.apply_profile(ad_hoc_name="tight", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], context_capacity_tokens=cap))
    assert st == 200, res
    share_approve(ctrl, h, conversation_id=conv)
    calls_before = len(t.bodies)
    st, prev2 = ctrl.preview_context(conversation_id=conv, snapshot_handle=h,
                                     question="Is anything on the fin side not applied?")
    assert prev2["capacity"]["exceeds_capacity"] is True  # preview and admission agree
    st, r2 = _ask(ctrl, h, conv, "q2", "Is anything on the fin side not applied?")
    assert st == 400 and r2["error_code"] == "context_budget_exceeded"
    assert len(t.bodies) == calls_before  # no dispatch


def test_wb42_followup_call_that_cannot_fit_is_not_sent(tmp_path: Path,
                                                        snap: dict[str, Any]) -> None:
    settings = {"object_directory": "all", "prior_tool_information": "none"}
    big = tools(tool_call("c", "list_objects", {"kind": "part", "limit": 50}))
    ctrl, h, conv, t, prev = _two_questions(tmp_path, snap, settings, [big, answer("never")])
    max_out = int(ctrl.active_profile_snapshot()["settings"]["max_output_tokens"])
    total = prev["estimated_context"]["total_bytes"]
    cap = math.ceil(total / 4.0) + max_out + TOOL_HEADROOM_TOKENS + 5  # call 1 just fits
    st, _ = ctrl.apply_profile(ad_hoc_name="tight2", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], context_capacity_tokens=cap))
    assert st == 200
    share_approve(ctrl, h, conversation_id=conv)
    n0 = len(t.bodies)
    st, r2 = _ask(ctrl, h, conv, "q2", "Is anything on the fin side not applied?")
    assert len(t.bodies) == n0 + 1  # the follow-up was not dispatched
    assert r2["termination"] == "context_budget_exceeded"
    assert r2["status"] == "partial"  # the completed tool evidence is retained
    st, exp = ctrl.export_investigation(conversation_id=conv, fmt="json")
    q2rec = next(q for q in exp["export"]["questions"] if q["question_id"] == "q2")
    assert q2rec["inspection_ids"]  # evidence kept
    assert any(e["type"] == "context_capacity_exhausted" for e in q2rec["events"])
    per_q = {u["question_id"]: u for u in exp["export"]["usage"]["per_question"]}
    assert per_q["q2"]["prompt_tokens"] is not None  # usage of the completed call kept


def test_wb42_independent_block_limit(tmp_path: Path, snap: dict[str, Any],
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    settings = {"object_directory": "all", "prior_tool_information": "none"}
    ctrl, h, conv, t, prev = _two_questions(tmp_path, snap, settings, [answer("unused")])
    assert VECTORS["context"]["block_limit_bytes"] == workbench_live.MAX_BLOCK_BYTES
    monkeypatch.setattr(workbench_live, "MAX_BLOCK_BYTES", 64)
    n0 = len(t.bodies)
    st, r2 = _ask(ctrl, h, conv, "q2", "Anything?")
    assert st == 413 and r2["error_code"] == "context_block_too_large"
    assert len(t.bodies) == n0


# ---------------------------------------------------------------------------
# WB-43: the next-send preview follows question outcomes (server side)
# ---------------------------------------------------------------------------


def test_wb43_preview_follows_admission_completion_and_failure(
    tmp_path: Path, snap: dict[str, Any],
) -> None:
    import threading

    held, go = threading.Event(), threading.Event()

    def slow(req: dict[str, Any]) -> Any:
        held.set()
        go.wait(10.0)
        return answer("Q1 done.")

    t = RecordingTransport([slow, ({"content": None}, "stop")])
    ctrl, h, _ = import_controller(tmp_path, snap, t, approve=False)
    conv = share_approve(ctrl, h)["conversation_id"]
    th = threading.Thread(target=_ask, args=(ctrl, h, conv, "q1", "First?"))
    th.start()
    assert held.wait(10.0)
    st, during = ctrl.preview_context(conversation_id=conv, snapshot_handle=h, question="Next?")
    ex = during["history_projection"]["excluded_questions"]
    assert [(e["question_id"], e["reason"]) for e in ex] == [("q1", "excluded_in_progress")]
    go.set()
    th.join(10.0)
    st, after = ctrl.preview_context(conversation_id=conv, snapshot_handle=h, question="Next?")
    proj = after["history_projection"]
    assert proj["included_question_ids"] == ["q1"] and proj["excluded_questions"] == []
    # A failed (empty) reply follows the existing exclusion rule, not "in progress".
    st, r2 = _ask(ctrl, h, conv, "q2", "Second?")
    assert r2["termination"] == "empty_reply"
    st, later = ctrl.preview_context(conversation_id=conv, snapshot_handle=h, question="Third?")
    reasons = {e["question_id"]: e["reason"]
               for e in later["history_projection"]["excluded_questions"]}
    assert "q2" in reasons and reasons["q2"] != "excluded_in_progress"
    assert later["history_projection"]["included_question_ids"] == ["q1"]
    # Preview never called the provider.
    assert len(t.bodies) == 2
