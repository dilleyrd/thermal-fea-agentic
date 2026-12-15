"""S2 / E19: U01 through the integrated desktop (real window, document, tools, solves).

The reasoning provider is the deterministic offline adapter (mock language model); every
engineering operation, the solve and the verdicts are real. The analyst interacts through the
Study dock's widgets (clicks) and the conventional document edit and undo.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QSettings, Qt

from thermalfea.agent.providers import ScriptedProvider
from thermalfea.core.functions import Constant
from thermalfea.gui.app import build_application

SLAB = {"name": "Slab k10", "k": {"value": 10, "unit": "W/(m K)"}}


def _u01_script() -> list[dict[str, Any]]:
    """What a competent agent does for U01 (as tool calls), then a short answer."""
    def bc(op, name, part, x, t):
        return {"name": "propose_boundary_condition", "input": {
            "operation_id": op, "name": name, "kind": "fixed_temperature",
            "target": {"part": part, "x": [x, x], "unit": "mm"},
            "value": {"value": t, "unit": "K"}, "source": "supplied"}}

    return [
        {"text": "Recording the objective.", "tool_calls": [
            {"name": "get_study_status", "input": {}},
            {"name": "set_objective", "input": {
                "question": "Heat flow and jump across a 1000 W/(m2 K) joint",
                "facts": [{"text": "two 10 mm slabs, 100 x 100 mm face", "kind": "supplied"},
                          {"text": "k = 10 W/(m K)", "kind": "supplied"},
                          {"text": "solve only after review", "kind": "decision"}]}}]},
        {"text": "Building the slabs.", "tool_calls": [
            {"name": "create_model_from_dimensions", "input": {
                "operation_id": "d-create", "name": "Two slabs", "analysis": "planar",
                "length_unit": "mm", "depth": {"value": 100, "unit": "mm"},
                "parts": [{"name": "HotSlab", "x": 0, "y": 0, "width": 10, "height": 100,
                           "material": SLAB},
                          {"name": "ColdSlab", "x": 10, "y": 0, "width": 10, "height": 100,
                           "material": SLAB}]}}]},
        {"text": "Applying the supplied conditions and the joint.", "tool_calls": [
            bc("d-hot", "Hot face", "HotSlab", 0, 400),
            bc("d-cold", "Cold face", "ColdSlab", 20, 300),
            {"name": "propose_boundary_condition", "input": {
                "operation_id": "d-ins1", "name": "Insulated bottom", "kind": "adiabatic",
                "target": {"status": "exterior", "y": [0, 0], "unit": "mm"},
                "source": "supplied"}},
            {"name": "propose_boundary_condition", "input": {
                "operation_id": "d-ins2", "name": "Insulated top", "kind": "adiabatic",
                "target": {"status": "exterior", "y": [100, 100], "unit": "mm"},
                "source": "supplied"}},
            {"name": "propose_contact", "input": {
                "operation_id": "d-joint", "name": "Joint", "between": ["HotSlab", "ColdSlab"],
                "conductance": {"value": 1000, "unit": "W/(m^2 K)"}, "source": "supplied"}}]},
        {"text": "Here is the model: two 10 mm slabs, 0.1 m deep, joint area 0.01 m^2, "
                 "400/300 K faces, other edges insulated. I will solve when you say so."},
        {"text": "Solving and checking.", "tool_calls": [
            {"name": "run_case", "input": {"operation_id": "d-run", "label": "finite joint",
                                           "wait_s": 120}}]},
        {"text": "Checking independently.", "tool_calls": [
            {"name": "check_reference", "input": {"run_id": "$last_run",
                                                  "method": "series_slabs"}}]},
        {"text": "Heat flow 333.333 W and jump 33.333 K agree with the series formula."},
    ]


class _Script(ScriptedProvider):
    """Replaces ``$last_run`` with the run id the application returned."""

    def __init__(self, context: dict[str, Any]) -> None:
        super().__init__(_u01_script())
        self.context = context

    def turn(self, system, messages, tools):  # type: ignore[override]
        out = super().turn(system, messages, tools)
        for call in out.tool_calls:
            for k, v in list(call.input.items()):
                if v == "$last_run":
                    call.input[k] = self.context["run_id"]
        return out


@pytest.fixture
def app_context(qapp, tmp_path: Path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    ctx = build_application(settings, threaded=False, install_hook=False)
    ctx.window.show()
    yield ctx
    ctx.shutdown()
    ctx.document.mark_saved()  # no "unsaved changes" dialog on close
    ctx.window.close()


def test_e19_u01_blank_study_proposal_manual_edit_solve_check_reopen(
    app_context, qtbot, tmp_path: Path
) -> None:
    ctx = app_context
    study_ctl = ctx.study
    holder: dict[str, Any] = {}
    study_ctl.provider_factory = lambda name, model: _Script(holder)
    study = study_ctl.new_study(tmp_path / "u01.tfstudy", "U01 two slabs", blank=True)
    assert ctx.document.model.parts == []
    study_ctl.configure_assistant("anthropic", "scripted-1", authorize_remote=False)
    dock = study_ctl.dock_widget
    assert study_ctl.dock.isVisible()

    # the scripted adapter claims to be offline, so no remote authorization is needed
    dock.input_edit.setPlainText("Two 10 mm thick slabs ... show me your model before solving")
    qtbot.mouseClick(dock.send_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "I will solve when you say so" in dock.transcript.toPlainText(),
                    timeout=30000)
    # the model is in the desktop document (single authoritative model), nothing solved yet
    model = ctx.document.model
    assert sorted(p.name for p in model.parts) == ["ColdSlab", "HotSlab"]
    assert [c.name for c in model.contacts] == ["Joint"]
    assert study.record.data["runs"] == {}
    assert "APPLIED" in dock.proposal_list.item(0).text()
    # the facts and plan are visible without reading the transcript
    assert dock.facts_table.rowCount() == 3

    # analyst correction in the conventional editor: change the cold face to 310 K, then undo
    def to_310(m):
        next(b for b in m.bcs if b.name == "Cold face").T = Constant(310.0)

    ctx.document.edit("Cold face 310 K", to_310)
    assert study.record.data["journal"][-1]["kind"] == "manual"
    ctx.document.undo_stack.undo()
    assert study.record.data["journal"][-1]["kind"] == "undo"
    assert next(b for b in ctx.document.model.bcs if b.name == "Cold face").T(0.0) == 300.0

    # the analyst authorizes the solve in conversation
    dock.input_edit.setPlainText("Looks right. Solve it and check the jump.")
    original_turn = study_ctl.orchestrator.provider.turn

    def turn_with_run(system, messages, tools):
        runs = list(study.record.data["runs"])
        if runs:
            holder["run_id"] = runs[-1]
        return original_turn(system, messages, tools)

    study_ctl.orchestrator.provider.turn = turn_with_run
    qtbot.mouseClick(dock.send_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "agree with the series formula" in dock.transcript.toPlainText(),
                    timeout=120000)
    run_id = holder["run_id"]
    ref = study.record.data["evidence"][run_id]["references"][-1]
    assert ref["status"] == "passed"
    assert ref["solved"]["heat_flow_W"] == pytest.approx(1000 / 3, rel=1e-6)
    assert ref["solved"]["jump_K"] == pytest.approx(100 / 3, rel=1e-6)
    assert dock.runs_table.rowCount() == 1 and "current" in dock.runs_table.item(0, 4).text()

    # the analyst opens the run in its own window: the baseline is not switched
    opened: list[Path] = []
    study_ctl.open_run_command = opened.append
    dock.runs_table.selectRow(0)
    qtbot.mouseClick(dock.open_run_button, Qt.MouseButton.LeftButton)
    assert opened and opened[0].name == "case.tfea"
    assert (opened[0].parent / "case.tfea.h5").is_file()

    # close the study and reopen it from disk: evidence and model are restored
    root = study.record.root
    study_ctl.close_study()
    reopened = study_ctl.open_study(root)
    assert sorted(p.name for p in ctx.document.model.parts) == ["ColdSlab", "HotSlab"]
    assert run_id in reopened.record.data["runs"]
    assert dock.runs_table.rowCount() == 1
    assert "transcript" not in reopened.record.data  # the record never depends on the chat


def test_desktop_analyst_approves_consequential_proposal_by_click(
    app_context, qtbot, tmp_path: Path
) -> None:
    """A confirmed model: the agent's change waits; one click applies it; Undo reverses it."""
    ctx = app_context
    sc = ctx.study
    study = sc.new_study(tmp_path / "a.tfstudy", "approve", blank=True)
    for step in _u01_script()[1:3]:
        for call in step["tool_calls"]:
            assert study.call(call["name"], call["input"])["status"] == "applied"
    qtbot.mouseClick(sc.dock_widget.confirm_button, Qt.MouseButton.LeftButton)
    assert study.record.data["status"] == "confirmed"
    out = study.call("propose_contact_change", {"operation_id": "c1", "contact": "Joint",
                                                "factor": 0.1})
    assert out["status"] == "proposed"
    sc.refresh()
    dock = sc.dock_widget
    dock.tabs.setCurrentIndex(2)
    dock.proposal_list.setCurrentRow(0)
    assert "PROPOSED" in dock.proposal_list.currentItem().text()
    assert "needs" in dock.proposal_detail.toPlainText().lower()
    qtbot.mouseClick(dock.approve_button, Qt.MouseButton.LeftButton)
    assert ctx.document.model.contacts[0].conductance(0.0) == pytest.approx(100.0)
    assert "APPLIED" in dock.proposal_list.item(0).text()
    ctx.document.undo_stack.undo()
    assert ctx.document.model.contacts[0].conductance(0.0) == pytest.approx(1000.0)
    assert study.record.data["journal"][-1]["kind"] == "undo"


def test_remote_provider_refused_until_authorized(app_context, qtbot, tmp_path: Path) -> None:
    ctx = app_context
    sc = ctx.study

    class Remote(ScriptedProvider):
        remote = True

    sc.provider_factory = lambda name, model: Remote([{"text": "hi"}])
    study = sc.new_study(tmp_path / "r.tfstudy", "remote", blank=True)
    sc.configure_assistant("anthropic", "x", authorize_remote=False)
    sc.send("hello")
    qtbot.waitUntil(lambda: "has not been authorized" in sc.dock_widget.transcript.toPlainText())
    assert study.record.data["provider"]["calls"] == []
    sc.configure_assistant("anthropic", "x", authorize_remote=True)
    sc.send("hello")
    qtbot.waitUntil(lambda: len(study.record.data["provider"]["calls"]) == 1)
