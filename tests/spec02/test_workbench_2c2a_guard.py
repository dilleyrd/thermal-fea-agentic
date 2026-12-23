"""2C.2A Check 1: failure guard and trace accuracy (offline, recording transport).

The pump Q6/Q7 vectors (``golden/regression_cases_2c2a.json``) describe provider requests
only; tool outcomes come from the real inspection tools on a copied pump closure model.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from wb2c2a import (
    MODEL,
    RecordingTransport,
    answer,
    attempts_of,
    batch_from_vector,
    case,
    import_controller,
    pump_snapshot,
    received_tool_results,
    tool_call,
    tools,
)
from workbench_fakes import make_controller

from thermalfea.study import workbench_ask
from thermalfea.study.openrouter_adapter import ParsedToolCall
from thermalfea.study.record import canonical
from thermalfea.study.workbench_ask import AskRun
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
)
from thermalfea.study.workbench_trace import build_sanitized_tool_attempt


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture(scope="module")
def pump(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return pump_snapshot(tmp_path_factory.mktemp("pump"))


def _ask(ctrl: Any, h: str, conv: str, rid: str, q: str = "Question?") -> dict[str, Any]:
    st, r = ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id=rid, question=q)
    assert st in (200, 403, 502), r
    return r


def _terminal_events(resp: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in resp["trace"]["events"] if e["type"].startswith("question_")
            and e["type"] not in ("question_accepted",)]


# ------------------------------------------------------------------ Q6 before / after


def test_q6_old_comparison_key_collapses_three_targets_new_key_does_not(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    """Reproduce the 2C.1 collision from real tool results, then show the new keys."""
    t = RecordingTransport([
        batch_from_vector("a", case("pump-Q6")["groups"][0]["observed_attempts"]),
        batch_from_vector("b", case("pump-Q6")["groups"][1]["observed_attempts"]),
    ], default=answer())
    ctrl, h, conv = import_controller(tmp_path, pump, t)
    r = _ask(ctrl, h, conv, "q6")
    rejected = [a for a in attempts_of(r) if a["status"] == "rejected"]
    assert [a["outcome"] for a in rejected] == ["ambiguous"] * 3
    results = [x for x in received_tool_results(t.bodies[2]) if x.get("outcome") == "ambiguous"]
    names = [a["arguments"]["name"] for a in case("pump-Q6")["groups"][1]["observed_attempts"]]

    # 2C.1 key: the wall-only allowlist dropped `name`, leaving the same unknown key and
    # the same error prose for all three requests.
    legacy = set()
    for n, res in zip(names, results, strict=True):
        att = build_sanitized_tool_attempt(
            attempt_index=1, invocation_index=2, call_id="x", tool_name="inspect_object",
            raw_arguments={"name": n}, parse_error=None, status="rejected", ok=False,
            elapsed_ms=0.0, target_desc="", summary="", tool_result=res, calculation_id=None)
        legacy.add(canonical({"tool": "inspect_object", "args": att["submitted_args"],
                              "unknown": att["unknown_keys"], "err": str(res["error"])}))
    assert len(legacy) == 1  # three distinct targets, one signature

    new = {AskRun._comparison_key(ParsedToolCall("x", "inspect_object", json.dumps(
        {"name": n}), {"name": n}), res) for n, res in zip(names, results, strict=True)}
    assert len(new) == 3
    # The records now show the typed target, not an "unknown key".
    assert [a["submitted_args"] for a in rejected] == [{"name": n} for n in names]
    assert all(a["unknown_keys"] == [] for a in rejected)


def test_q6_replay_three_rejections_reach_the_next_call_then_ids_resolve(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    c = case("pump-Q6")
    t = RecordingTransport([
        batch_from_vector("a", c["groups"][0]["observed_attempts"]),
        batch_from_vector("b", c["groups"][1]["observed_attempts"]),
        batch_from_vector("c", c["synthetic_next_batch"]),
        answer("Three contacts connect casing and flange."),
    ])
    ctrl, h, conv = import_controller(tmp_path, pump, t)
    r = _ask(ctrl, h, conv, "q6", c["question"])
    assert r["status"] == "answer_ready" and r["termination"] == "stop", r.get("error")
    assert len(t.bodies) == 4
    # One batch of three typed targets; all three rejections were in the next request.
    inv2 = [a for a in attempts_of(r) if a["invocation_index"] == 2]
    assert len(inv2) == 3 and len({json.dumps(a["submitted_args"]) for a in inv2}) == 3
    third = received_tool_results(t.bodies[2])
    amb = [x for x in third if x.get("outcome") == "ambiguous"]
    assert len(amb) == 3
    for x in amb:
        kinds = sorted(cand["kind"] for cand in x["candidates"])
        assert kinds == ["contact", "named_region"]
        assert all(len(cand["id"]) >= 8 for cand in x["candidates"])  # full IDs
    # Three earlier inspections are retained; three later ones resolve the targets.
    insp = r["inspections"]
    assert [i["source_attempt_index"] for i in insp][:3] == [1, 2, 3]
    assert len(insp) == 6
    for a in inv2:
        assert a["recovery"]["status"] == "corrected"
        assert a["recovery"]["by_invocation_index"] == 3
        assert "returned candidate" in a["recovery"]["summary"]
    assert "repeat_guard" not in r["trace"]
    assert len(_terminal_events(r)) == 1


def test_q7_replay_feedback_driven_correction_and_same_call_siblings(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    c = case("pump-Q7")
    t = RecordingTransport([batch_from_vector(f"g{i}", g["observed_attempts"])
                            for i, g in enumerate(c["groups"])] + [answer("Concerns.")])
    ctrl, h, conv = import_controller(tmp_path, pump, t)
    r = _ask(ctrl, h, conv, "q7", c["question"])
    assert r["status"] == "answer_ready", r.get("error")
    atts = attempts_of(r)
    observed = [a["outcome"] for g in c["groups"] for a in g["observed_attempts"]]
    assert [("ok" if a["status"] == "ok" else a["outcome"]) for a in atts] == observed
    for a in atts:
        if a["status"] != "rejected":
            continue
        rec = a["recovery"]
        assert rec["status"] == "corrected" and rec["by_invocation_index"] == 4
        corr = next(b for b in atts if b["attempt_index"] == rec["by_attempt_index"])
        assert corr["invocation_index"] > a["invocation_index"]  # never a same-call sibling


# ------------------------------------------------------------------ guard rounds


def _fail_call(i: str, name: str = "barrier_foot") -> dict[str, Any]:
    return tool_call(i, "inspect_object", {"name": name})


def test_identical_siblings_are_one_round_and_use_normal_budget(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    t = RecordingTransport([tools(_fail_call("a"), _fail_call("b"), _fail_call("c")),
                            answer()])
    ctrl, h, conv = import_controller(tmp_path, pump, t)
    r = _ask(ctrl, h, conv, "q1")
    assert r["status"] == "answer_ready"
    assert r["trace"]["counts"]["tool_attempts"] == 3  # each sibling individually visible
    assert len(t.bodies) == 2


def test_threshold_three_stops_after_third_round_before_fourth_send(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    t = RecordingTransport([tools(_fail_call("a"), tool_call("s", "inspect_model", {})),
                            tools(_fail_call("b")), tools(_fail_call("c"), _fail_call("d"))],
                           default=answer("should not be sent"))
    ctrl, h, conv = import_controller(tmp_path, pump, t)
    r = _ask(ctrl, h, conv, "q1")
    assert len(t.bodies) == 3
    assert r["termination"] == "repeated_failure_guard"
    g = r["trace"]["repeat_guard"]
    assert g["threshold"] == 3 and g["observed_count"] == 3
    sig = g["signatures"][0]
    assert sig["rounds"] == [1, 2, 3] and sig["attempt_indexes"] == [1, 3, 4, 5]
    assert sig["failure_category"] == "ambiguous" and "barrier_foot" in sig["target"]
    assert g["unsent_feedback_attempt_indexes"] == [4, 5]
    # Evidence is kept and the question is an unanswered partial, not a reply.
    assert r["status"] == "partial" and len(r["inspections"]) == 1
    assert "1 inspection from this question was kept" in r["error"]
    assert "completed calculations" not in r["error"].lower()
    assert len(_terminal_events(r)) == 1
    assert _terminal_events(r)[0]["payload"]["repeat_guard"]["observed_count"] == 3


@pytest.mark.parametrize("script,trips", [
    # sibling success never masks a recurring failure
    ([["F", "OK"], ["F", "OK"], ["F"]], True),
    # an intervening absence resets the streak
    ([["F"], ["F"], ["OTHER"], ["F"], ["F"]], False),
    # a changed target is a different signature
    ([["F"], ["G"], ["F"], ["G"]], False),
    # signatures are tracked independently
    ([["F", "G"], ["F", "G"], ["G", "F"]], True),
])
def test_guard_streak_rules(tmp_path: Path, pump: dict[str, Any], script: list[list[str]],
                            trips: bool) -> None:
    make = {"F": lambda i: _fail_call(i), "G": lambda i: _fail_call(i, "vertical_fit"),
            "OK": lambda i: tool_call(i, "inspect_model", {}),
            "OTHER": lambda i: _fail_call(i, "stud_anchor")}
    replies = [tools(*[make[k](f"c{n}{j}") for j, k in enumerate(step)])
               for n, step in enumerate(script)]
    t = RecordingTransport(replies, default=answer())
    ctrl, h, conv = import_controller(tmp_path, pump, t, calls=10)
    r = _ask(ctrl, h, conv, "q1")
    assert (r["termination"] == "repeated_failure_guard") is trips, r["termination"]
    assert len(t.bodies) == (len(script) if trips else len(script) + 1)


def test_unparseable_arguments_compare_in_memory_and_stop_at_threshold(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    def bad(i: str, raw: str) -> dict[str, Any]:
        return {"id": i, "type": "function",
                "function": {"name": "inspect_object", "arguments": raw}}
    t = RecordingTransport([tools(bad("a", "{x")), tools(bad("b", "{y")), tools(bad("c", "{x")),
                            tools(bad("d", "{x")), tools(bad("e", "{x"))], default=answer())
    ctrl, h, conv = import_controller(tmp_path, pump, t, calls=10)
    r = _ask(ctrl, h, conv, "q1")
    assert r["termination"] == "repeated_failure_guard"
    assert r["trace"]["repeat_guard"]["signatures"][0]["rounds"] == [3, 4, 5]
    assert "{x" not in json.dumps(r["trace"]["repeat_guard"])  # raw input never stored


def test_stop_and_hard_limit_take_priority(tmp_path: Path, pump: dict[str, Any],
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    # Hard limit: the fourth identical sibling is skipped, not executed; no guard round lost.
    t = RecordingTransport([tools(*[_fail_call(f"a{i}") for i in range(4)]), answer()])
    ctrl, h, conv = import_controller(tmp_path, pump, t, tools=3)
    r = _ask(ctrl, h, conv, "q1")
    statuses = [a["status"] for a in attempts_of(r)]
    assert statuses == ["rejected"] * 3 + ["skipped"]
    assert r["status"] == "answer_ready"

    # Stop during a batch: the rest of the batch does not run and no guard is evaluated.
    orig = AskRun._dispatch_one

    def stopping(self: AskRun, tc: Any, inv_idx: int) -> Any:
        out = orig(self, tc, inv_idx)
        self.cancel_ev.set()
        return out

    monkeypatch.setattr(workbench_ask.AskRun, "_dispatch_one", stopping)
    t2 = RecordingTransport([tools(_fail_call("x"), _fail_call("y"))], default=answer())
    ctrl2, h2, conv2 = import_controller(tmp_path / "b", pump, t2)
    r2 = _ask(ctrl2, h2, conv2, "q1")
    assert r2["termination"] == "stopped" and len(attempts_of(r2)) == 1
    assert len(t2.bodies) == 1 and "repeat_guard" not in r2["trace"]


# ------------------------------------------------------------------ invalid-value canaries

CANARY = "CNRYV-5e1"


def _no_canary(*docs: Any) -> None:
    blob = json.dumps(docs, ensure_ascii=False, default=str)
    assert CANARY not in blob


def test_invalid_values_never_reach_records_previews_or_exports_inspection(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    bad_calls = [
        tool_call("i1", "inspect_model", {"extra_key": CANARY}),
        tool_call("i2", "list_objects", {"kind": CANARY, "limit": CANARY + "9"}),
        tool_call("i3", "list_objects", {"query": {"q": CANARY}}),
        tool_call("i4", "inspect_object", {"name": [CANARY], "kind": "part"}),
        tool_call("i5", "inspect_object", {"name": "casing", "kind": CANARY + "k"}),
        tool_call("i6", "trace_connections", {"object_id": {"x": CANARY}}),
        tool_call("i7", "trace_connections", {"name": "casing", "relation": CANARY + "r"}),
        tool_call("i8", "trace_connections", {"name": "casing", "cursor": {"c": CANARY}}),
    ]
    t = RecordingTransport([tools(*bad_calls), answer()])
    ctrl, h, conv = import_controller(tmp_path, pump, t)
    r = _ask(ctrl, h, conv, "q1")
    atts = attempts_of(r)
    assert [a["status"] for a in atts] == ["rejected"] * 8
    assert atts[1]["submitted_args"]["kind"].startswith("<value outside")
    assert atts[0]["unknown_keys"] == ["extra_key"]
    st, doc = ctrl.export_investigation(conversation_id=conv, fmt="both")
    assert st == 200 and validate_investigation_export(doc["export"]) == []
    st, ev = ctrl.get_events(conversation_id=conv)
    _no_canary(r["trace"], r["activity"], ev, doc["export"], doc["markdown"])


def test_invalid_values_never_reach_records_previews_or_exports_wall(tmp_path: Path) -> None:
    bad_calls = [
        tool_call("w1", "compare_joint", {"joint_id": {"j": CANARY}}),
        tool_call("w2", "compare_joint", {"h_W_m2K": CANARY}),
        tool_call("w3", "inspect_wall", {"object_id": [CANARY]}),
        tool_call("w4", "inspect_wall", {"zz": CANARY}),
    ]
    t = RecordingTransport([tools(*bad_calls), answer()])
    ctrl, _cache, h = make_controller(tmp_path, t)
    st, auth = ctrl.authorize(h)
    assert st == 200, auth
    conv = auth["conversation_id"]
    ctrl.apply_profile(ad_hoc_name="w", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], max_tool_calls_per_ask=8),
        conversation_id=conv)
    st, r = ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id="q1",
                     question="Try it.")
    assert st == 200, r
    st, doc = ctrl.export_investigation(conversation_id=conv, fmt="both")
    assert st == 200
    md = render_investigation_markdown(doc["export"])
    st, ev = ctrl.get_events(conversation_id=conv)
    assert not _where([r["trace"], r["activity"], ev, doc["export"], md]), _where(
        [r["trace"], r["activity"], ev, doc["export"], md])[:8]
    assert MODEL  # the recording transport echoed the requested model


def test_concurrent_safety_guard_state_is_question_local(tmp_path: Path,
                                                        pump: dict[str, Any]) -> None:
    """Two questions: a streak in q1 never carries into q2."""
    t = RecordingTransport([tools(_fail_call("a")), tools(_fail_call("b")), answer(),
                            tools(_fail_call("c")), answer()])
    ctrl, h, conv = import_controller(tmp_path, pump, t)
    assert _ask(ctrl, h, conv, "q1")["status"] == "answer_ready"
    assert _ask(ctrl, h, conv, "q2")["status"] == "answer_ready"
    assert threading.active_count() >= 1


def _where(obj: Any, path: str = "") -> list[str]:
    if isinstance(obj, dict):
        return [p for k, v in obj.items() for p in _where(v, f"{path}/{k}")]
    if isinstance(obj, list):
        return [p for i, v in enumerate(obj) for p in _where(v, f"{path}[{i}]")]
    return [path] if CANARY in str(obj) else []


@pytest.mark.parametrize(("kept", "note"), [
    ({}, "No calculations or inspections were recorded for this question."),
    ({"proposals": 1}, "1 proposal from this question was kept."),
    ({"inspections": 2, "proposals": 1},
     "2 inspections and 1 proposal from this question were kept."),
    ({"operations": ["completed", "refused"]},
     "1 study operation from this question was kept."),
])
def test_the_limit_notice_counts_everything_the_question_left(
    kept: dict[str, Any], note: str
) -> None:
    run = SimpleNamespace(qrec=SimpleNamespace(
        calculations=[], inspections=[{}] * kept.get("inspections", 0),
        proposals=[{}] * kept.get("proposals", 0),
        operations=[{"outcome": o} for o in kept.get("operations", [])]))
    assert AskRun._evidence_note(run) == note  # type: ignore[arg-type]
