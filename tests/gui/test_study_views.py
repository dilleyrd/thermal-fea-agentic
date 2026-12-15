"""Tests for the Study workspace dock (S02-02): rendering, intent signals, idempotent refresh."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QWidget

from thermalfea.gui.study_views import StudyDock

HL = {"dim": 1, "tags": [4, 5]}


def _state() -> dict[str, Any]:
    return {
        "study": {"title": "Heat sink check", "status": "draft", "revision": 3, "path": "s.json"},
        "provider": {
            "name": "anthropic",
            "model": "claude-opus-5-5",
            "available": True,
            "remote_authorized": True,
            "message": "",
        },
        "budget": {
            "limits": {"solve_attempts": 12, "model_turns": 40},
            "used": {"solve_attempts": 1, "model_turns": 2},
            "remaining": {"solve_attempts": 11, "model_turns": 38},
            "stopped": None,
        },
        "objective": {
            "question": "Does the slab stay below 80 degC?",
            "facts": [{"text": "Power 10 W", "kind": "supplied"}],
        },
        "plan": [{"text": "Build model", "status": "done"}],
        "proposals": [
            {
                "id": "p1",
                "title": "Old contact",
                "status": "stale",
                "variant": None,
                "base_revision": 2,
                "changes": ["Set contact"],
                "targets": [],
                "assumptions": [],
                "invalidates": [],
                "needs": {"allowed": False, "class": "model", "needs": "your approval"},
                "stale_reason": "model changed",
            },
            {
                "id": "p2",
                "title": "Add film to Hot face",
                "status": "proposed",
                "variant": "A",
                "base_revision": 3,
                "changes": ["Add convection h = 10 W/m²K"],
                "targets": [
                    {
                        "highlight": HL,
                        "physical_area": {"value": 0.01, "unit": "m²"},
                        "owners": ["HotSlab"],
                        "current_W_m2K": 0,
                        "proposed_W_m2K": 10,
                    }
                ],
                "assumptions": [
                    {"subject": "h", "value": 10, "source": "handbook", "consequential": True}
                ],
                "invalidates": [{"run_id": "r1", "label": "Baseline"}],
                "needs": {"allowed": False, "class": "model", "needs": "your approval"},
            },
        ],
        "decisions": [
            {
                "id": "d1",
                "question": "Which contact is meant?",
                "status": "open",
                "code": "ambiguous",
                "candidates": [
                    {"id": "c1", "label": "Contact A", "highlight": HL, "conductance_W_m2K": 500},
                    {"id": "c2", "label": "Contact B"},
                ],
            }
        ],
        "runs": [
            {
                "run_id": "r1",
                "label": "Baseline",
                "variant": None,
                "state": "complete",
                "progress": 1.0,
                "current": False,
                "mesh": {"nodes": 10, "elements": 5},
                "error": None,
            },
            {
                "run_id": "r2",
                "label": "Refined",
                "variant": "A",
                "state": "failed",
                "progress": None,
                "current": True,
                "mesh": None,
                "error": "singular matrix",
            },
            {
                "run_id": "r3",
                "label": "Running",
                "variant": None,
                "state": "running",
                "progress": 0.5,
                "current": True,
                "mesh": None,
                "error": None,
            },
        ],
        "verdicts": [
            {
                "verdict_id": "v1",
                "run_id": "r1",
                "label": "Baseline",
                "rows": [
                    {
                        "requirement": "duty",
                        "operator": "<=",
                        "limit": 80,
                        "unit": "degC",
                        "observed": 85.0,
                        "margin": -5.0,
                        "status": "fail",
                        "note": "hot",
                    }
                ],
                "overall": {
                    "status": "fail",
                    "violated": ["duty"],
                    "blockers": [],
                    "unqualified": False,
                },
            }
        ],
        "reports": [{"id": "rep1", "title": "Report 1", "path": "C:/reports/1"}],
        "selection": {
            "dim": 1,
            "tags": [7],
            "owners": ["HotSlab"],
            "physical_area_m2": 0.01,
            "used_by": [{"name": "Hot face"}],
        },
        "examples": ["Check the peak temperature"],
    }


@pytest.fixture
def dock(qtbot):
    d = StudyDock()
    qtbot.addWidget(d)
    d.resize(900, 700)
    d.show()
    d.set_state(_state())
    return d


def _button(parent: QWidget, text: str) -> QPushButton:
    for b in parent.findChildren(QPushButton):
        if b.text() == text:
            return b
    raise AssertionError(f"no button {text!r}")


def _click(qtbot, btn: QPushButton) -> None:
    assert btn.isEnabled()
    qtbot.mouseClick(btn, Qt.MouseButton.LeftButton)


def _select_proposal(dock: StudyDock, pid: str) -> None:
    for i in range(dock.proposal_list.count()):
        if dock.proposal_list.item(i).data(Qt.ItemDataRole.UserRole) == pid:
            dock.proposal_list.setCurrentRow(i)
            return
    raise AssertionError(pid)


def test_set_state_renders_header_and_views(dock):
    assert "Heat sink check" in dock.title_label.text()
    assert dock.model_label.text() == "Draft model"
    assert "Revision r3" in dock.revision_label.text()
    assert "Solves left 11 of 12" in dock.budget_label.text()
    assert "turns left 38" in dock.budget_label.text()
    assert "claude-opus-5-5" in dock.provider_label.text()
    assert "[done] Build model" in dock.plan_list.item(0).text()
    assert dock.facts_table.rowCount() == 1
    assert dock.runs_table.rowCount() == 3
    assert "Recommendation: criterion exceeded — violated: duty" in dock.overall_label.text()
    assert "engineering acceptance is yours" in dock.judgment_note.text()
    assert dock.reports_list.count() == 1
    assert "Selected: 1 boundary of HotSlab · 0.01 m² · used by Hot face" in (
        dock.selection_label.text()
    )
    assert dock.tabs.tabText(2) == "Proposals"


def test_status_words_in_lists(dock):
    texts = [dock.proposal_list.item(i).text() for i in range(dock.proposal_list.count())]
    assert texts[0].startswith("PROPOSED")  # newest first
    assert any("STALE" in t for t in texts)
    assert "historical" in dock.runs_table.item(0, 4).text()
    assert dock.runs_table.item(1, 4).text() == "current"


def test_proposal_detail_text(dock):
    _select_proposal(dock, "p2")
    text = dock.proposal_detail.toPlainText()
    assert "0.01 m²" in text
    assert "(needs your decision)" in text
    assert "source: handbook" in text
    assert "r1 Baseline" in text
    assert "your approval" in text
    _select_proposal(dock, "p1")
    assert "model changed" in dock.proposal_detail.toPlainText()


def test_approve_disabled_unless_proposed(dock):
    _select_proposal(dock, "p1")
    assert not dock.approve_button.isEnabled()
    assert not dock.decline_button.isEnabled()
    _select_proposal(dock, "p2")
    assert dock.approve_button.isEnabled()


def test_proposal_buttons_emit(qtbot, dock):
    _select_proposal(dock, "p2")
    with qtbot.waitSignal(dock.approve_requested) as sig:
        _click(qtbot, dock.approve_button)
    assert sig.args == ["p2"]
    dock.decline_reason_provider = lambda: "too hot"
    with qtbot.waitSignal(dock.decline_requested) as sig:
        _click(qtbot, dock.decline_button)
    assert sig.args == ["p2", "too hot"]
    with qtbot.waitSignal(dock.locate_requested) as sig:
        _click(qtbot, dock.proposal_locate_button)
    assert sig.args == [HL]
    with qtbot.waitSignal(dock.confirm_model_requested):
        _click(qtbot, dock.confirm_button)


def test_confirm_hidden_when_confirmed(dock):
    state = _state()
    state["study"]["status"] = "confirmed"
    dock.set_state(state)
    assert dock.confirm_button.isHidden()
    assert dock.model_label.text() == "Confirmed model"


def test_decision_buttons_emit(qtbot, dock):
    chooses = [b for b in dock.findChildren(QPushButton) if b.text() == "Choose"]
    assert len(chooses) == 2
    with qtbot.waitSignal(dock.answer_requested) as sig:
        _click(qtbot, chooses[1])
    assert sig.args == ["d1", {"candidate": "c2"}]
    locates = [b for b in dock.findChildren(QPushButton) if b.text() == "Locate"]
    group_locates = [b for b in locates if b is not dock.proposal_locate_button]
    assert [b.isEnabled() for b in group_locates] == [True, False]
    with qtbot.waitSignal(dock.locate_requested) as sig:
        _click(qtbot, group_locates[0])
    assert sig.args == [HL]
    with qtbot.waitSignal(dock.answer_requested) as sig:
        _click(qtbot, _button(dock, "Use my viewport selection"))
    assert sig.args == ["d1", {"use_selection": True}]
    group = dock.decisions_layout.itemAt(0).widget()
    from PySide6.QtWidgets import QLineEdit

    group.findChild(QLineEdit).setText("the left one")
    with qtbot.waitSignal(dock.answer_requested) as sig:
        _click(qtbot, _button(group, "Reply"))
    assert sig.args == ["d1", {"text": "the left one"}]


def test_run_buttons_emit(qtbot, dock):
    dock.runs_table.selectRow(2)  # running
    assert dock.cancel_run_button.isEnabled()
    assert not dock.verify_run_button.isEnabled()
    with qtbot.waitSignal(dock.cancel_run_requested) as sig:
        _click(qtbot, dock.cancel_run_button)
    assert sig.args == ["r3"]
    dock.runs_table.selectRow(0)  # complete
    with qtbot.waitSignal(dock.verify_run_requested) as sig:
        _click(qtbot, dock.verify_run_button)
    assert sig.args == ["r1"]
    with qtbot.waitSignal(dock.open_run_requested) as sig:
        _click(qtbot, dock.open_run_button)
    assert sig.args == ["r1"]
    dock.runs_table.selectRow(1)
    assert "singular matrix" in dock.run_error_label.text()


def test_report_verdict_and_settings_buttons(qtbot, dock):
    with qtbot.waitSignal(dock.write_report_requested):
        _click(qtbot, dock.write_report_button)
    with qtbot.waitSignal(dock.open_report_requested) as sig:
        _click(qtbot, dock.open_report_button)
    assert sig.args == ["C:/reports/1"]
    with qtbot.waitSignal(dock.disposition_requested) as sig:
        _click(qtbot, dock.disposition_button)
    assert sig.args == ["v1"]
    with qtbot.waitSignal(dock.assistant_settings_requested):
        _click(qtbot, dock.settings_button)


def test_stop_and_resume(qtbot, dock):
    assert dock.stop_button.text() == "Stop"
    with qtbot.waitSignal(dock.stop_requested):
        _click(qtbot, dock.stop_button)
    state = _state()
    state["budget"]["stopped"] = {"reason": "solve budget used"}
    dock.set_state(state)
    assert dock.stop_button.text() == "Resume"
    assert "solve budget used" in dock.stop_reason_label.text()
    with qtbot.waitSignal(dock.resume_requested):
        _click(qtbot, dock.stop_button)


def test_send_with_and_without_attach(qtbot, dock):
    dock.input_edit.setPlainText("hello")
    with qtbot.waitSignal(dock.send_requested) as sig:
        _click(qtbot, dock.send_button)
    assert sig.args == ["hello", False]
    assert dock.input_edit.toPlainText() == ""
    dock.attach_checkbox.setChecked(True)
    dock.input_edit.setPlainText("with sel")
    with qtbot.waitSignal(dock.send_requested) as sig:
        _click(qtbot, dock.send_button)
    assert sig.args == ["with sel", True]


def test_ctrl_enter_sends_and_empty_does_not(qtbot, dock):
    received: list[tuple[str, bool]] = []
    dock.send_requested.connect(lambda t, a: received.append((t, a)))
    dock.input_edit.setPlainText("   ")
    _click(qtbot, dock.send_button)
    assert received == []
    dock.input_edit.setPlainText("go")
    qtbot.keyClick(dock.input_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert received == [("go", False)]


def test_example_fills_input_without_sending(dock):
    received: list[Any] = []
    dock.send_requested.connect(lambda *a: received.append(a))
    dock.examples_combo.setCurrentIndex(1)
    assert dock.input_edit.toPlainText() == "Check the peak temperature"
    assert received == []


def test_messages_escape_html_and_clear(dock):
    dock.append_message("analyst", "<b>x</b> & y")
    dock.append_message("assistant", "ok")
    dock.append_message("tool", "t")
    dock.append_message("system", "s")
    text = dock.transcript.toPlainText()
    assert "You: <b>x</b> & y" in text
    assert "Assistant: ok" in text and "Tool: t" in text and "Note: s" in text
    dock.clear_messages()
    assert dock.transcript.toPlainText() == ""


def test_busy_indicator(dock):
    dock.set_busy(True, "Thinking")
    assert dock.busy_label.text() == "Thinking"
    assert dock.stop_button.isEnabled()
    dock.set_busy(False)
    assert dock.busy_label.text() == ""


def test_refresh_preserves_selection_and_tab_and_is_silent(qtbot, dock):
    emitted: list[str] = []
    for name in (
        "send_requested stop_requested resume_requested approve_requested decline_requested "
        "locate_requested answer_requested cancel_run_requested open_run_requested "
        "verify_run_requested write_report_requested open_report_requested "
        "confirm_model_requested disposition_requested assistant_settings_requested"
    ).split():
        getattr(dock, name).connect(lambda *_a, n=name: emitted.append(n))
    _select_proposal(dock, "p1")
    dock.runs_table.selectRow(1)
    dock.tabs.setCurrentIndex(3)
    dock.set_state(copy.deepcopy(_state()))
    dock.set_state(copy.deepcopy(_state()))
    assert dock._selected_proposal_id() == "p1"
    assert dock._selected_run_id() == "r2"
    assert dock.tabs.currentIndex() == 3
    assert emitted == []
    state = _state()
    state["proposals"] = state["proposals"][:1]
    state["decisions"] = []
    dock.set_state(state)
    assert dock._selected_proposal_id() == "p1"
    assert dock.decisions_layout.count() == 0


def test_missing_keys_do_not_raise(dock):
    dock.set_state({})
    assert dock.proposal_list.count() == 0
    assert dock.runs_table.rowCount() == 0
    assert not dock.approve_button.isEnabled()
    assert not dock.disposition_button.isEnabled()
    assert dock.selection_label.text() == "Nothing selected in the viewport"
    assert "not configured" in dock.provider_label.text()
