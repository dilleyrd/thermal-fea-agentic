"""2C.2A.2 Check 4: intent fidelity (protocol formatting vs omitted intent).

Regression-Cases.json ``intent_cases`` run against the production classifier and through
the real controller: original reply kept exactly, displayed text, and the text that the
next request actually carries as history. The 12-reply replay reproduces the four-agent
observation (one canonical marker, eleven inline suffixes) on an imported conversation.
Offline recording transports only; the system instructions are unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_workbench_2c2a_context import EX
from wb2c2a import RecordingTransport, import_controller, share_approve
from workbench_fakes import make_controller

from thermalfea.study.workbench import export_model_file_snapshot
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
)
from thermalfea.study.workbench_intent import (
    INTENT_MARKER_RULE,
    INTENT_PARSER_POLICY,
    classify_completed_reply,
)
from thermalfea.study.workbench_runner import intent_counts

VECTORS = json.loads(
    (Path(__file__).parent / "golden" / "regression_cases_2c2a2.json").read_text(encoding="utf-8")
)
CASES = {c["id"]: c for c in VECTORS["intent_cases"]}
MARKER = "[[thermalfea-intent:"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


EXPECT = {
    "canonical_answer": ("valid", "answer", "standalone_line"),
    "inline_answer": ("valid", "answer", "inline_suffix"),
    "inline_clarification": ("valid", "clarification", "inline_suffix"),
    "no_explicit_signal": ("absent", None, None),
    "literal_no_new_explicit_signal": ("absent", None, None),
    "existing_conflicting": ("conflicting", None, "standalone_line"),
    "existing_malformed": ("malformed", None, "standalone_line"),
    "existing_standalone_duplicate_behavior": ("valid", "answer", "standalone_line"),
}


@pytest.mark.parametrize("cid", [c for c in CASES if CASES[c]["expect"] in EXPECT])
def test_intent_cases_production_classifier(cid: str) -> None:
    case = CASES[cid]
    body, rec = classify_completed_reply(case["original"])
    sig = rec["intent_signal"]
    status, value, placement = EXPECT[case["expect"]]
    assert sig["status"] == status
    assert sig["value"] == value
    assert sig["placement"] == placement
    assert sig["parser_policy"] == INTENT_PARSER_POLICY
    assert body == case["expected_display"]
    if case["expect"] == "literal_no_new_explicit_signal":
        assert body == case["original"]  # text left intact
        assert sig["decision_basis"] not in ("no_marker", None)
        assert sig["transformations"] == []
    if case["expect"] == "no_explicit_signal":
        assert sig["decision_basis"] == "no_marker"
    if placement == "inline_suffix":
        assert sig["format"] == "noncanonical_inline"
        assert case["original"].rstrip().endswith(sig["raw_suffix"].rstrip())  # what was removed
        assert rec["intent_basis"] == "explicit_signal"
    if case["expect"] == "canonical_answer":
        assert sig["format"] == "canonical"


def _ask(ctrl: Any, h: str, cid: str, rid: str, q: str) -> dict[str, Any]:
    st, res = ctrl.ask(conversation_id=cid, snapshot_handle=h, request_id=rid, question=q)
    return res


@pytest.mark.parametrize("cid", list(CASES))
def test_intent_cases_controller_history_and_export(tmp_path: Path, cid: str) -> None:
    """Original kept, displayed text, and the history the NEXT request actually carries."""
    case = CASES[cid]
    reply = ({"content": case["original"]}, "stop")
    probe = ({"content": "Probe.\n[[thermalfea-intent: answer]]"}, "stop")
    t = RecordingTransport([reply, probe])
    ctrl, _cache, h = make_controller(tmp_path, t)
    _, auth = ctrl.authorize(h)
    conv = auth["conversation_id"]
    r1 = _ask(ctrl, h, conv, "q1", "First?")
    r2 = _ask(ctrl, h, conv, "q2", "Second?")
    assert r2["status"] == "answer_ready"
    _, exp = ctrl.export_investigation(conversation_id=conv, fmt="json")
    doc = exp["export"]
    assert validate_investigation_export(doc) == []
    assert render_investigation_markdown(json.loads(json.dumps(doc)))  # round trip renders
    q1 = next(q for q in doc["questions"] if q["question_id"] == "q1")
    (resp,) = q1["responses"]
    assert resp["original"]["text"] == case["original"]  # never edited
    history = [m["content"] for m in t.bodies[1]["messages"] if m["role"] == "assistant"]
    if case["expect"] == "empty_reply_without_prior_calculation":
        assert r1["termination"] == "empty_reply" and history == []
        return
    assert r1["text"] == case["expected_display"]
    assert resp["display_text"] == case["expected_display"]
    assert history == [case["expected_display"]]  # what the model sees next turn
    if case["expect"] in ("inline_answer", "inline_clarification"):
        assert not any(MARKER in h for h in history)
        assert any("Inline intent suffix removed" in x for x in resp["transformations"])


def test_marker_replay_twelve_questions_on_an_import(tmp_path: Path) -> None:
    replay = VECTORS["context"]["marker_replay"]
    assert len(replay) == 12
    snap = export_model_file_snapshot(EX.write_examples(tmp_path / "ex")["model"])
    t = RecordingTransport([({"content": r}, "stop") for r in replay])
    ctrl, h, _ = import_controller(tmp_path, snap, t, approve=False)
    conv = share_approve(ctrl, h)["conversation_id"]
    for i in range(1, 13):
        res = _ask(ctrl, h, conv, f"q{i}", f"Store item {i}.")
        assert res["status"] == "answer_ready", res
    # The first (only) request of question 12 carries eleven earlier exchanges.
    q12 = t.bodies[11]
    prior = [m["content"] for m in q12["messages"] if m["role"] == "assistant"]
    assert len(prior) == 11
    markers = sum(c.count(MARKER) for c in prior)
    assert markers == VECTORS["context"]["expected_prior_control_markers_in_question_12"] == 0
    assert prior == ["Stored."] * 11
    # System instructions unchanged: identical in every request, marker rule included.
    systems = {b["messages"][0]["content"] for b in t.bodies}
    assert len(systems) == 1 and INTENT_MARKER_RULE.strip() in next(iter(systems))
    _, exp = ctrl.export_investigation(conversation_id=conv, fmt="json")
    qs = exp["export"]["questions"]
    assert [q["responses"][0]["original"]["text"] for q in qs] == replay  # originals kept
    sigs = [q["intent_signal"] for q in qs]
    assert sum(1 for s in sigs if s["placement"] == "standalone_line") == 1
    assert sum(1 for s in sigs if s["placement"] == "inline_suffix") == 11
    assert all(s["status"] == "valid" for s in sigs)
    counts = intent_counts(qs)
    assert counts["signal_absent"]["count"] == 0  # no inaccurate missing-marker count
    assert counts["signal_valid"]["count"] == 12
    assert counts["signal_valid_canonical"]["count"] == 1
    assert counts["signal_valid_inline"]["count"] == 11
    assert counts["basis_explicit_signal"]["count"] == 12


def test_older_records_are_not_reclassified() -> None:
    legacy = {"status": "answer_ready", "intent": "answer", "intent_basis": "inferred",
              "intent_signal": {"status": "absent", "value": None, "raw": []}}
    c = intent_counts([legacy])
    assert c["signal_absent"]["count"] == 1  # read as recorded, never re-parsed
    assert c["signal_placement_unrecorded"]["count"] == 0
    legacy_valid = {**legacy, "intent_basis": "explicit_signal",
                    "intent_signal": {"status": "valid", "value": "answer", "raw": ["x"]}}
    assert intent_counts([legacy_valid])["signal_placement_unrecorded"]["count"] == 1
