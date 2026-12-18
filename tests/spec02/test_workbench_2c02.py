"""Offline regression tests for ThermalFEA Workbench Increment 2C.0.2 (WB-23, WB-25, WB-26).

All tests run fully offline with injected fake transports and isolated temporary profile
stores. No OpenRouter call, credential check or spending occurs. Browser-only behavior
(WB-24 navigation, rendered math) is covered by tests/spec02/test_workbench_2c02.mjs and
the documented real-browser pass.
"""

from __future__ import annotations

import copy
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from thermalfea.study.openrouter_adapter import OpenRouterConfig
from thermalfea.study.samples import SAMPLES
from thermalfea.study.workbench import create_workbench_server, export_sample_snapshot
from thermalfea.study.workbench_events import PRIOR_TOOL_PAYLOAD_EXCLUSION_REASON
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
)
from thermalfea.study.workbench_intent import (
    INTENT_MARKER_RULE,
    classify_completed_reply,
    parse_intent_signal,
)
from thermalfea.study.workbench_live import (
    WALL_SYSTEM_PROMPT,
    LiveWorkbenchController,
    SnapshotCache,
)
from thermalfea.study.workbench_profiles import (
    STORE_SCHEMA,
    ProfileStore,
    UnsupportedSettingError,
    build_profile_snapshot,
)

FAKE_KEY = "sk-or-v1-disposable-2c02-offline-secret-0001"
MODEL = "vendor-a/wall-eval-a"
SENTINEL_CALL_A = "call_SENTINEL_RAWTOOL_A_7731"
SENTINEL_CALL_B = "call_SENTINEL_RAWTOOL_B_7732"

# Reduced owner-run Q7 replies ("Improve the thermal performance of this assembly."), used
# only as synthetic incoming text. Earlier classifications are historical and not asserted.
Q7_REPLIES: dict[str, str] = {
    "astra": (
        "What is your primary thermal performance objective for the assembly?\n\n"
        "| Design objective | Desired outcome |\n|---|---|\n"
        "| **Improve thermal insulation** | Reduce heat transfer and heat loss. |\n"
        "| **Improve thermal contact** | Reduce the temperature drop across the joint. |\n\n"
        "These objectives can require different, sometimes opposing, design changes.\n\n"
        "Do you have a preferred objective, specific performance target, or design constraint "
        "(such as keeping the overall wall thickness unchanged)?\n\n"
        "I can then recommend design parameters and provide a hypothetical steady-state "
        "performance comparison without modifying the existing model."
    ),
    "opus": (
        "Before I suggest anything: \"better\" can mean opposite things for this wall, so which "
        "goal do you have?\n\n"
        "1. **Less heat flow (better insulation):** lower Q from today's 333 W.\n"
        "2. **More heat flow (better thermal contact or conduction):** raise Q from 333 W.\n\n"
        "If you have a target, such as a heat flow, a joint temperature drop, or a limit on one "
        "part, tell me. I can then work out the joint conductance or slab changes needed.\n\n"
        "My tools can only view the model, so you'd need to make any changes yourself."
    ),
    "fable": (
        "**Which direction counts as \"improved\" for this wall?** The two readings pull in "
        "opposite directions, so I don't want to guess:\n\n"
        "1. **Less heat loss (better insulation):** lower the heat flow below ≈ 333.3 W.\n"
        "2. **Better thermal contact (better heat transfer):** raise the heat flow and shrink "
        "the ≈ 33.3 K jump at the joint.\n\n"
        "If you have a target (a heat flow, a joint temperature drop, or an interface "
        "temperature limit), I can work back to the required values."
    ),
    "minimax": (
        "\"Improve thermal performance\" can mean two opposite things for this assembly — so I "
        "need one clarification before estimating.\n\n**Which is your goal?**\n\n"
        "- **A. Reduce heat transfer** — this needs *lower* joint conductance.\n"
        "- **B. Improve thermal contact** — this needs *higher* joint conductance.\n\n"
        "| Quantity | Value |\n|---|---|\n| Heat rate Q (400 K → 300 K) | 333.3 W |\n"
        "| Joint temperature drop | 33.3 K |\n\n"
        "Tell me which direction you want, and whether you want the joint conductance changed "
        "or the slab geometry/material changed."
    ),
}


@pytest.fixture(autouse=True)
def _isolate_env_profile_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Guarantee no test ever reads or writes the owner's real profile store."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


def _resp(message: dict[str, Any], finish: str = "stop") -> tuple[int, dict[str, str], bytes]:
    body = {
        "model": MODEL,
        "choices": [{"finish_reason": finish, "message": {"role": "assistant", **message}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0001},
    }
    return 200, {"content-type": "application/json"}, json.dumps(body).encode("utf-8")


def _tool_call(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


class ScriptedTransport:
    """Spy transport: records every outbound request body and replays scripted replies."""

    def __init__(self, script: list[tuple[dict[str, Any], str]]) -> None:
        self.script = list(script)
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, method, url, headers, body, timeout_s):  # noqa: ANN001
        self.bodies.append(json.loads((body or b"{}").decode("utf-8")))
        message, finish = self.script.pop(0)
        return _resp(message, finish)


def _controller(
    tmp_path: Path, transport: Any, snap_out: list[dict[str, Any]] | None = None
) -> tuple[LiveWorkbenchController, str, str]:
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    if snap_out is not None:
        snap_out.append(snap)
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL),
        cache,
        transport=transport,
        profile_store_path=tmp_path / "profiles-2c02.json",
    )
    st, auth = ctrl.authorize(handle)
    assert st == 200
    return ctrl, auth["conversation_id"], handle


def _ask(ctrl, cid, handle, rid, question, **kw):  # noqa: ANN001, ANN202
    return ctrl.ask(conversation_id=cid, snapshot_handle=handle, request_id=rid, question=question,
                    **kw)


def _apply_history(ctrl, cid, mode: str, recent: int = 6) -> None:  # noqa: ANN001
    st, res = ctrl.apply_profile(
        ad_hoc_settings={"model": MODEL, "history_mode": mode, "recent_exchanges": recent},
        conversation_id=cid,
    )
    assert st == 200, res


# ---------------------------------------------------------------------------
# WB-23: history policy equals actual provider input
# ---------------------------------------------------------------------------


def test_wb23_outbound_messages_match_recorded_policy(tmp_path: Path) -> None:
    """Full mode keeps the summary, never replays raw tool payloads; continuation intact."""
    transport = ScriptedTransport([
        ({"content": None, "tool_calls": [
            _tool_call(SENTINEL_CALL_A, "inspect_wall", {}),
            _tool_call(SENTINEL_CALL_B, "compare_joint", {}),
        ]}, "tool_calls"),
        ({"content": "Baseline is 333.33 W."}, "stop"),
        ({"content": "Follow-up answer."}, "stop"),
    ])
    snaps: list[dict[str, Any]] = []
    ctrl, cid, handle = _controller(tmp_path, transport, snaps)
    snap = snaps[0]
    hot = next(o["id"] for o in snap["objects"] if o["name"] == "HotSlab")
    cold = next(o["id"] for o in snap["objects"] if o["name"] == "ColdSlab")

    st1, r1 = _ask(ctrl, cid, handle, "q1", "Explain the baseline wall.")
    assert st1 == 200 and r1["calculations"], r1

    # Same-turn continuation: the second Q1 call carries the active-turn tool messages.
    q1_call2 = transport.bodies[1]["messages"]
    assert [m["tool_call_id"] for m in q1_call2 if m["role"] == "tool"] == [
        SENTINEL_CALL_A,
        SENTINEL_CALL_B,
    ]

    st2, r2 = _ask(ctrl, cid, handle, "q2", "And the joint?", attached_object_ids=[cold, hot])
    assert st2 == 200, r2
    q2_msgs = transport.bodies[2]["messages"]
    wire = json.dumps(q2_msgs, ensure_ascii=False)
    # Raw tool payloads from Q1 are absent: no tool role, no tool_calls, no sentinel ids,
    # and no key that only exists inside the raw inspect_wall result.
    assert all(m["role"] in ("system", "user", "assistant") for m in q2_msgs)
    assert not any("tool_calls" in m for m in q2_msgs)
    assert SENTINEL_CALL_A not in wire and SENTINEL_CALL_B not in wire
    assert "uncovered_exteriors" not in wire
    # Full mode keeps the prior assistant reply and its ThermalFEA calculation summary.
    hist_asst = q2_msgs[2]
    assert hist_asst["role"] == "assistant"
    assert "Baseline is 333.33 W." in hist_asst["content"]
    assert "[ThermalFEA live-calc-" in hist_asst["content"]
    # Ordered explicit references preserved in the current user message.
    cur_user = q2_msgs[-1]["content"]
    assert cur_user.index(cold) < cur_user.index(hot)

    # Recorded policy agrees with the wire, independently of UI text.
    _, exp = ctrl.export_investigation(fmt="both")
    doc = exp["export"]
    assert validate_investigation_export(doc) == []
    q2 = doc["questions"][1]
    proj = q2["history_projection"]
    assert proj["history_mode"] == "full"
    assert proj["included_question_ids"] == ["q1"]
    assert proj["retain_prior_tool_payloads"] is False
    assert proj["prior_tool_payloads"]["requested"] is False
    assert proj["prior_tool_payloads"]["effective"] is False
    assert proj["prior_tool_payloads"]["exclusion_reason"] == PRIOR_TOOL_PAYLOAD_EXCLUSION_REASON
    hist_desc = [
        d for d in q2["context"][0]["message_descriptors"]
        if d["category"] == "conversation_history"
    ]
    assert len(hist_desc) == 2 * len(proj["included_question_ids"])
    assert "effective excluded" in exp["markdown"]

    # Preview uses the same server projection as the request.
    _, prev = ctrl.preview_context(conversation_id=cid, snapshot_handle=handle, question="x")
    assert prev["history_projection"]["included_question_ids"] == ["q1", "q2"]
    assert prev["history_projection"]["prior_tool_payloads"]["effective"] is False


def test_wb23_recent_and_current_only_exclusions_on_the_wire(tmp_path: Path) -> None:
    transport = ScriptedTransport([({"content": f"Answer {i}."}, "stop") for i in range(5)])
    ctrl, cid, handle = _controller(tmp_path, transport)
    for i in range(3):
        assert _ask(ctrl, cid, handle, f"r{i}", f"Question {i}?")[0] == 200
    _apply_history(ctrl, cid, "recent", recent=1)
    assert _ask(ctrl, cid, handle, "r3", "Recent only?")[0] == 200
    msgs = transport.bodies[3]["messages"]
    assert [m["content"] for m in msgs if m["role"] == "assistant"] == ["Answer 2."]
    _apply_history(ctrl, cid, "current_only")
    assert _ask(ctrl, cid, handle, "r4", "Current only?")[0] == 200
    msgs = transport.bodies[4]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user"]
    _, exp = ctrl.export_investigation(fmt="json")
    doc = exp["export"]
    assert validate_investigation_export(doc) == []
    p3, p4 = doc["questions"][3]["history_projection"], doc["questions"][4]["history_projection"]
    assert p3["included_question_ids"] == ["r2"]
    assert {e["reason"] for e in p3["excluded_questions"]} == {"excluded_by_recent_1_policy"}
    assert p4["included_count"] == 0
    assert p4["prior_tool_payloads"]["history_content"] == "none"
    assert "No earlier exchanges are sent" in p4["policy_note"]


def _write_legacy_store(path: Path, *, retain: bool) -> dict[str, Any]:
    prof = build_profile_snapshot(
        profile_id="prof-legacy",
        name="Legacy retain",
        revision=3,
        settings={"model": MODEL, "retain_prior_tool_payloads": retain},
        created_at_utc="2026-11-01T00:00:00Z",
        updated_at_utc="2026-11-02T00:00:00Z",
    )
    other = build_profile_snapshot(
        profile_id="prof-other", name="Other", revision=1, settings={"model": MODEL}
    )
    doc = {
        "schema": STORE_SCHEMA,
        "updated_at_utc": "2026-11-02T00:00:00Z",
        "last_selected_draft_id": "prof-legacy",
        "profiles": [prof, other],
    }
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return prof


def test_wb23_persisted_true_revision_readable_blocked_and_correctable(tmp_path: Path) -> None:
    store_path = tmp_path / "profiles-2c02.json"
    legacy = _write_legacy_store(store_path, retain=True)
    raw_before = store_path.read_bytes()
    transport = ScriptedTransport([({"content": "ok"}, "stop")])
    cache = SnapshotCache()
    handle = cache.put(export_sample_snapshot("wall"))
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL), cache, transport=transport,
        profile_store_path=store_path,
    )
    _, auth = ctrl.authorize(handle)
    cid = auth["conversation_id"]

    # Readable and inspectable, other profiles unaffected, nothing rewritten.
    st, listed = ctrl.list_profiles()
    assert st == 200 and listed["ok"] is True and len(listed["profiles"]) == 2
    leg = next(p for p in listed["profiles"] if p["profile_id"] == "prof-legacy")
    assert leg["settings"]["retain_prior_tool_payloads"] is True
    assert leg["settings_fingerprint"] == legacy["settings_fingerprint"]
    assert leg["support"]["activatable"] is False
    assert leg["support"]["unsupported_settings"][0]["field"] == "retain_prior_tool_payloads"
    assert store_path.read_bytes() == raw_before

    # Activation blocked with a field-specific error; active profile untouched.
    active_before = copy.deepcopy(ctrl.status_payload("t")["active_profile"])
    st, res = ctrl.apply_profile(
        profile_id="prof-legacy",
        expected_profile_revision=3,
        expected_settings_fingerprint=legacy["settings_fingerprint"],
        conversation_id=cid,
    )
    assert st == 400 and res["error_code"] == "unsupported_setting"
    assert res["field"] == "retain_prior_tool_payloads"
    assert ctrl.status_payload("t")["active_profile"] == active_before
    assert store_path.read_bytes() == raw_before

    # New true requests rejected at save (create, update and rename carry-forward).
    for body in (
        {"action": "save", "name": "New true", "settings": {"model": MODEL,
                                                             "retain_prior_tool_payloads": True}},
        {"action": "save", "profile_id": "prof-legacy", "expected_revision": 3,
         "settings": {"model": MODEL, "retain_prior_tool_payloads": True}},
        {"action": "rename", "profile_id": "prof-legacy", "expected_revision": 3, "name": "R"},
        {"action": "duplicate", "profile_id": "prof-legacy"},
    ):
        st, res = ctrl.save_profile(body)
        assert st == 400 and res["error_code"] == "unsupported_setting", body
        assert res["field"] == "retain_prior_tool_payloads"
    assert store_path.read_bytes() == raw_before

    # Deliberate clone with retention off keeps the original byte-identical.
    st, clone = ctrl.save_profile({
        "action": "duplicate",
        "profile_id": "prof-legacy",
        "settings": {**legacy["settings"], "retain_prior_tool_payloads": False},
    })
    assert st == 200 and clone["profile"]["settings"]["retain_prior_tool_payloads"] is False
    legacy_after = ProfileStore(store_path).get_profile("prof-legacy")
    assert legacy_after == legacy

    # Deliberate edit with retention off creates v4, which then reviews and applies.
    st, saved = ctrl.save_profile({
        "action": "save",
        "profile_id": "prof-legacy",
        "expected_revision": 3,
        "settings": {**legacy["settings"], "retain_prior_tool_payloads": False},
    })
    assert st == 200 and saved["profile"]["revision"] == 4
    st, applied = ctrl.apply_profile(
        profile_id="prof-legacy",
        expected_profile_revision=4,
        expected_settings_fingerprint=saved["profile"]["settings_fingerprint"],
        conversation_id=cid,
    )
    assert st == 200, applied
    assert applied["active_profile"]["settings"]["retain_prior_tool_payloads"] is False


def test_wb23_store_level_guard() -> None:
    store = ProfileStore(Path("unused-never-written.json"))
    with pytest.raises(UnsupportedSettingError) as exc:
        store.create_profile(name="x", settings={"model": MODEL,
                                                  "retain_prior_tool_payloads": True})
    assert exc.value.field == "retain_prior_tool_payloads"
    assert not Path("unused-never-written.json").exists()


# ---------------------------------------------------------------------------
# WB-25: intent, provenance, execution outcome and evidence are separate facts
# ---------------------------------------------------------------------------


def test_wb25_instruction_is_versioned_and_generic() -> None:
    assert WALL_SYSTEM_PROMPT.endswith(INTENT_MARKER_RULE)
    for name in ("astra", "opus", "fable", "minimax", "Improve the thermal"):
        assert name not in INTENT_MARKER_RULE


@pytest.mark.parametrize("name", ["astra", "opus", "fable"])
def test_wb25_unmarked_direct_goal_questions_await_input(tmp_path: Path, name: str) -> None:
    transport = ScriptedTransport([({"content": Q7_REPLIES[name]}, "stop")])
    ctrl, cid, handle = _controller(tmp_path, transport)
    st, res = _ask(ctrl, cid, handle, "q7", "Improve the thermal performance of this assembly.")
    assert st == 200
    assert res["status"] == "clarification_needed" and res["clarification"] is True
    assert res["intent"] == "clarification"
    assert res["intent_basis"] == "inferred"
    assert res["next_action"] == "user_input"
    assert res["intent_signal"]["status"] == "absent"
    assert res["intent_inference"]["approximate"] is True
    assert res["evidence_generated"] is False
    assert res["text"] == Q7_REPLIES[name]  # body preserved exactly


def test_wb25_minimax_calculation_then_clarification(tmp_path: Path) -> None:
    transport = ScriptedTransport([
        ({"content": None, "tool_calls": [
            _tool_call("call_mm_1", "inspect_wall", {}),
            _tool_call("call_mm_2", "compare_joint", {}),
        ]}, "tool_calls"),
        ({"content": Q7_REPLIES["minimax"]}, "stop"),
        ({"content": "Thanks, reducing heat transfer it is."}, "stop"),
    ])
    ctrl, cid, handle = _controller(tmp_path, transport)
    st, res = _ask(ctrl, cid, handle, "q7", "Improve the thermal performance of this assembly.")
    assert st == 200
    assert res["status"] == "clarification_needed"
    assert res["intent"] == "clarification" and res["intent_basis"] == "inferred"
    assert res["evidence_generated"] is True
    assert len(res["calculations"]) == 1
    calc = res["calculations"][0]
    assert calc["primary"]["Q_W"] == pytest.approx(1000.0 / 3.0)
    terminal = [e for e in res["trace"]["events"] if e["type"].startswith("question_")
                and e["type"] != "question_accepted"]
    assert [e["type"] for e in terminal] == ["question_completed"]
    assert terminal[0]["payload"]["intent"] == "clarification"
    assert terminal[0]["payload"]["evidence_generated"] is True

    # A completed clarification is normal history for the follow-up, evidence intact.
    assert _ask(ctrl, cid, handle, "q8", "Reduce heat transfer.")[0] == 200
    follow = transport.bodies[2]["messages"]
    assert any("Which is your goal?" in str(m.get("content")) for m in follow)
    assert any("[ThermalFEA live-calc-" in str(m.get("content")) for m in follow)

    _, exp = ctrl.export_investigation(fmt="both")
    doc = exp["export"]
    assert validate_investigation_export(doc) == []
    q7 = doc["questions"][0]
    assert q7["intent"] == "clarification" and q7["evidence_generated"] is True
    assert q7["evidence_ids"] == [calc["id"]]
    assert doc["evidence"][0]["source_question_id"] == "q7"
    assert doc["evidence"][0]["target"]
    assert "intent `clarification` (basis `inferred`" in exp["markdown"]
    assert "new ThermalFEA evidence: 1" in exp["markdown"]

    # Corrupting the agreement is caught by the validator.
    bad = copy.deepcopy(doc)
    bad["questions"][0]["status"] = "answer_ready"
    assert any("contradicts recorded intent" in e for e in validate_investigation_export(bad))
    bad2 = copy.deepcopy(doc)
    bad2["questions"][0]["intent_basis"] = "explicit_signal"
    assert any("explicit_signal" in e for e in validate_investigation_export(bad2))


def test_wb25_explicit_signal_is_control_metadata(tmp_path: Path) -> None:
    transport = ScriptedTransport([
        ({"content": "Q = 333.33 W through the wall.\n\n[[thermalfea-intent: answer]]\n"}, "stop"),
        ({"content": "Which target heat rate should I use?\n[[thermalfea-intent: clarification]]"},
         "stop"),
    ])
    ctrl, cid, handle = _controller(tmp_path, transport)
    _, a = _ask(ctrl, cid, handle, "s1", "Heat rate?")
    assert a["status"] == "answer_ready" and a["intent_basis"] == "explicit_signal"
    assert a["text"] == "Q = 333.33 W through the wall."
    assert a["intent_signal"]["raw"] == ["[[thermalfea-intent: answer]]"]
    _, c = _ask(ctrl, cid, handle, "s2", "Size it.")
    assert c["status"] == "clarification_needed" and c["intent_basis"] == "explicit_signal"
    assert "thermalfea-intent" not in c["text"]
    # History carries the visible body only (no control marker).
    assert "thermalfea-intent" not in json.dumps(transport.bodies[1]["messages"][1:])
    _, exp = ctrl.export_investigation(fmt="json")
    assert validate_investigation_export(exp["export"]) == []
    assert "thermalfea-intent" not in exp["export"]["questions"][0]["response_text"]


@pytest.mark.parametrize(
    ("text", "intent", "signal"),
    [
        ("The heat rate is 300 W. Would you like a plot?", "answer", "absent"),
        ("The joint drops 40 K at 300 W.", "answer", "absent"),
        ("Before I can size the assembly, what maximum thickness should I use?",
         "clarification", "absent"),
        ("The report quotes “Which goal?” as an example.", "answer", "absent"),
        ("The cost is $0.05 and the limit is $5.", "answer", "absent"),
        ("Result.\n[[thermalfea-intent: maybe]]", "answer", "malformed"),
        ("Result.\n[[thermalfea-intent: answer]]\n[[thermalfea-intent: clarification]]",
         "answer", "conflicting"),
        ("```\n[[thermalfea-intent: clarification]]", "answer", "absent"),
        ("Use `[[thermalfea-intent: clarification]]` as shown.", "answer", "absent"),
        ("What does this mean for your design? More heat flows.", "unknown", "absent"),
    ],
)
def test_wb25_controls_and_malformed_signals(text: str, intent: str, signal: str) -> None:
    _, rec = classify_completed_reply(text)
    assert rec["intent"] == intent
    assert rec["intent_signal"]["status"] == signal
    if intent != "clarification":
        assert rec["next_action"] != "user_input"


def test_wb25_signal_is_stripped_only_when_trailing() -> None:
    body, sig = parse_intent_signal("Q = 1 W.\n[[thermalfea-intent: answer]]")
    assert body == "Q = 1 W." and sig["status"] == "valid"
    body2, sig2 = parse_intent_signal("Note [[thermalfea-intent: answer]] here.\nMore text.")
    assert body2.startswith("Note [[thermalfea-intent") and sig2["status"] == "absent"


@pytest.mark.parametrize(
    ("finish", "expected_status"),
    [("length", "partial"), ("content_filter", "refusal")],
)
def test_wb25_termination_precedence(tmp_path: Path, finish: str, expected_status: str) -> None:
    text = "Which goal do you have?\n[[thermalfea-intent: clarification]]"
    transport = ScriptedTransport([({"content": text}, finish)])
    ctrl, cid, handle = _controller(tmp_path, transport)
    _, res = _ask(ctrl, cid, handle, "t1", "Improve it.")
    assert res["status"] == expected_status
    assert res["intent"] == "unknown" and res["intent_basis"] == "unknown"
    assert res["intent_signal"]["status"] == "not_evaluated"
    assert res["clarification"] is False
    _, exp = ctrl.export_investigation(fmt="json")
    doc = exp["export"]
    assert validate_investigation_export(doc) == []
    assert doc["questions"][0]["exclusion_reasons"]  # incomplete text stays out of history


def test_wb25_stop_and_error_after_calculation_keep_evidence(tmp_path: Path) -> None:
    transport = ScriptedTransport([
        ({"content": None, "tool_calls": [_tool_call("c1", "compare_joint", {})]}, "tool_calls"),
        ({"content": "Which goal do you have?"}, "error"),
    ])
    ctrl, cid, handle = _controller(tmp_path, transport)
    _, res = _ask(ctrl, cid, handle, "e1", "Improve it.")
    assert res["status"] == "partial" and res["termination"] == "error"
    assert res["intent"] == "unknown" and res["evidence_generated"] is True
    assert len(res["calculations"]) == 1
    _, exp = ctrl.export_investigation(fmt="json")
    assert validate_investigation_export(exp["export"]) == []


def test_wb25_legacy_golden_remains_readable() -> None:
    golden = json.loads(
        (Path(__file__).parent / "golden" / "investigation_recovery.json").read_text("utf-8")
    )
    assert "intent" not in golden["questions"][0]
    assert validate_investigation_export(golden) == []
    md = render_investigation_markdown(golden)
    assert "intent not recorded (legacy record)" in md
    assert "effective not recorded" in md


# ---------------------------------------------------------------------------
# WB-26: local renderer assets served offline with correct types
# ---------------------------------------------------------------------------


def _get(base: str, path: str) -> tuple[int, dict[str, str], bytes]:
    try:
        with urllib.request.urlopen(f"{base}{path}", timeout=10.0) as resp:
            return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), {}, exc.read()


def test_wb26_vendored_math_assets_served_locally(tmp_path: Path) -> None:
    loader = lambda s: export_sample_snapshot(s if s in SAMPLES else "wall")  # noqa: E731
    server = create_workbench_server(
        loader,
        host="127.0.0.1",
        port=0,
        available_samples=[{"key": "wall", "label": "Wall", "description": ""}],
        default_sample="wall",
        profile_store_path=tmp_path / "p.json",
    )
    base = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        st, hdr, body = _get(base, "/vendor/katex/katex.mjs")
        assert st == 200 and hdr["content-type"].startswith("application/javascript")
        assert b"renderToString" in body
        st, hdr, _ = _get(base, "/vendor/katex/fonts/KaTeX_Main-Regular.woff2")
        assert st == 200 and hdr["content-type"] == "font/woff2"
        st, hdr, css = _get(base, "/vendor/katex/katex.min.css")
        assert st == 200 and hdr["content-type"].startswith("text/css")
        assert b"http://" not in css and b"https://" not in css
        st, _, lic = _get(base, "/vendor/katex/LICENSE")
        assert st == 200 and b"MIT" in lic
        st, _, html = _get(base, "/")
        assert b"vendor/katex/katex.min.css" in html
        import re

        assert not re.search(rb"(src|href)\s*=\s*[\"']https?:", html)
        st, _, _ = _get(base, "/vendor/katex/../../../../pyproject.toml")
        assert st == 404
    finally:
        server.shutdown()
        server.server_close()
