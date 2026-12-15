"""Desktop: E17 (attached context and external equivalent), E20 (point at the seat), replay
and review record from the Study menu."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt

from thermalfea.agent.mcp_server import BridgeBackend, bridge_info
from thermalfea.core.functions import Constant
from thermalfea.gui.app import build_application
from thermalfea.study import analyst

SEAT_R = (0.565, 0.685)
SLAB = {"name": "Slab k10", "k": {"value": 10, "unit": "W/(m K)"}}


@pytest.fixture
def ctx(qapp, tmp_path: Path):
    c = build_application(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat),
                          threaded=False, install_hook=False)
    c.window.show()
    c.study.open_url = lambda url: True
    yield c
    c.shutdown()
    c.document.mark_saved()
    c.window.close()


def _slabs(study):
    study.call("create_model_from_dimensions", {
        "operation_id": "c", "name": "Slabs", "analysis": "planar", "length_unit": "mm",
        "depth": {"value": 100, "unit": "mm"},
        "parts": [{"name": "HotSlab", "x": 0, "y": 0, "width": 10, "height": 100,
                   "material": SLAB},
                  {"name": "ColdSlab", "x": 10, "y": 0, "width": 10, "height": 100,
                   "material": SLAB}]})
    study.call("propose_contact", {"operation_id": "j", "name": "Joint",
                                   "between": ["HotSlab", "ColdSlab"],
                                   "conductance": {"value": 1000, "unit": "W/(m^2 K)"},
                                   "source": "supplied"})


def test_e17_attach_selected_wall_only_and_same_scope_through_bridge(ctx, tmp_path, qtbot):
    sc = ctx.study
    study = sc.new_study(tmp_path / "e17.tfstudy", "E17", blank=True)
    _slabs(study)
    ctx.geometry.rebuild()
    joint = study.call("inspect_target", {"selection": "Joint interface"})["target"]
    ctx.view.selection_changed.emit(1, joint["highlight"]["tags"])
    att = sc.selection_context()
    text = json.dumps(att)
    assert att["selected_object"]["owners"] == ["ColdSlab", "HotSlab"]
    assert att["selected_object"]["used_by"][0]["name"] == "Joint"
    assert "Slab k10" not in text and ".tfstudy" not in text  # no other data, no paths
    assert att["revision"] == ctx.document.revision
    # after a manual edit the reference is captured again with the new revision
    ctx.document.edit("h 900", lambda m: setattr(m.contacts[0], "conductance", Constant(900.)))
    ctx.view.selection_changed.emit(1, joint["highlight"]["tags"])
    assert sc.selection_context()["revision"] == ctx.document.revision
    # the external client sees the same selection through the attached bridge
    sc.enable_bridge(True)
    info = bridge_info(study.record.root)
    assert info and info["port"] > 0
    import threading

    box = {}

    def client():
        be = BridgeBackend(info)
        box["sel"] = be.call("get_analyst_selection", {})
        box["bad"] = BridgeBackend.__new__(BridgeBackend)

    t = threading.Thread(target=client)
    t.start()
    qtbot.waitUntil(lambda: "sel" in box, timeout=20000)
    t.join(5)
    sel = box["sel"]["selection"]
    assert sel["owners"] == att["selected_object"]["owners"]
    assert sel["captured_revision"] == ctx.document.revision
    sc.enable_bridge(False)
    assert bridge_info(study.record.root) is None


def test_e20_point_at_seat_decline_manual_change_stale_and_continue(ctx, tmp_path, qtbot):
    sc = ctx.study
    study = sc.new_study(tmp_path / "e20.tfstudy", "E20", blank=True)
    assert study.call("instantiate_template", {"operation_id": "t",
                                               "template": "pump_closure_unlabeled"}
                      )["status"] == "applied"
    analyst.confirm_model(study.session, channel="desktop")
    ctx.geometry.rebuild()
    ask = study.call("propose_contact_change", {"operation_id": "a", "factor": 0.1,
                                                "between": ["casing", "flange_inner"]})
    cands = ask["candidates"]
    seat = next(c for c in cands if abs(c["extent"]["x_m"][0] - SEAT_R[0]) < 1e-6)
    other = next(c for c in cands if c is not seat)
    assert all(c["physical_area"]["value"] > 0 and c["highlight"]["tags"] for c in cands)
    # meanwhile the agent proposes the other interface (wrong) by name
    wrong = study.call("propose_contact_change", {"operation_id": "w", "factor": 0.1,
                                                  "contact": other["contact"]})
    sc.refresh()
    dock = sc.dock_widget
    dock.tabs.setCurrentIndex(1)
    # the analyst points at the seat in the viewport and answers with it
    ctx.view.selection_changed.emit(1, seat["highlight"]["tags"][:1])
    use_sel = next(b for b in dock.findChildren(type(dock.send_button))
                   if b.text() == "Use my viewport selection")
    qtbot.mouseClick(use_sel, Qt.MouseButton.LeftButton)
    dec = study.record.data["decisions"][ask["decision_id"]]
    assert dec["status"] == "answered" and dec["answer"]["candidate"] == seat["contact"]
    # decline the wrong proposal by click
    dock.tabs.setCurrentIndex(2)
    dock.decline_reason_provider = lambda: "wrong interface"
    for row in range(dock.proposal_list.count()):
        if wrong["proposal"]["id"] == dock.proposal_list.item(row).data(Qt.ItemDataRole.UserRole):
            dock.proposal_list.setCurrentRow(row)
    qtbot.mouseClick(dock.decline_button, Qt.MouseButton.LeftButton)
    assert study.record.data["proposals"][wrong["proposal"]["id"]]["status"] == "rejected"
    # the agent proposes on the seat; the analyst changes a value by hand first
    right = study.call("propose_contact_change", {"operation_id": "r", "factor": 0.1,
                                                  "decision_id": ask["decision_id"]})
    films = next(b for b in ctx.document.model.bcs if b.name == "H")
    ctx.document.edit("H film 1.1x", lambda m: setattr(
        next(b for b in m.bcs if b.name == "H"), "h", Constant(float(films.h(0.0)) * 1.1)))
    stale = study.call("apply_proposal", {"operation_id": "s", "proposal_id":
                                          right["proposal"]["id"],
                                          "expected_revision": right["proposal"]["base_revision"]})
    assert stale["status"] in ("refused", "conflict")
    assert study.record.data["proposals"][right["proposal"]["id"]]["status"] == "stale"
    # continue on the corrected revision: re-propose, approve by click, only the seat changes
    again = study.call("propose_contact_change", {"operation_id": "r2", "factor": 0.1,
                                                  "decision_id": ask["decision_id"]})
    before = {c.name: float(c.conductance(0.0)) for c in ctx.document.model.contacts}
    sc.refresh()
    for row in range(dock.proposal_list.count()):
        if again["proposal"]["id"] == dock.proposal_list.item(row).data(Qt.ItemDataRole.UserRole):
            dock.proposal_list.setCurrentRow(row)
    qtbot.mouseClick(dock.approve_button, Qt.MouseButton.LeftButton)
    after = {c.name: float(c.conductance(0.0)) for c in ctx.document.model.contacts}
    assert [n for n in after if after[n] != before[n]] == [seat["contact"]]
    assert next(b for b in ctx.document.model.bcs if b.name == "H").h(0.0) == pytest.approx(
        float(films.h(0.0)) * 1.1)  # the unrelated manual edit is preserved


def test_inspect_replay_and_review_record_from_the_desktop(ctx, tmp_path):
    sc = ctx.study
    study = sc.new_study(tmp_path / "r.tfstudy", "Replayable", blank=True)
    _slabs(study)
    study.call("run_case", {"operation_id": "x", "label": "run", "wait_s": 120})
    seen = sc.inspect_saved()
    assert seen["solves"] == 0
    assert "no solve was run" in sc.dock_widget.transcript.toPlainText()
    out = sc.replay_into(tmp_path / "copy.tfstudy", confirm=lambda text: "not transferred" in text)
    assert out["status"] in ("complete", "complete_with_differences")
    page = sc.review_record()
    assert page.is_file() and "U05" in page.read_text("utf-8")


def test_a10_locate_labels_both_sides_of_a_contact(ctx, tmp_path):
    sc = ctx.study
    study = sc.new_study(tmp_path / "sides.tfstudy", "sides", blank=True)
    study.call("instantiate_template", {"operation_id": "t", "template": "pump_closure"})
    ctx.geometry.rebuild()
    seat = next(c for c in study.call("list_contacts", {"between": ["casing", "flange_inner"]})
                ["contacts"] if abs(c["extent"]["x_m"][0] - SEAT_R[0]) < 1e-6)
    markers = seat["highlight"]["side_markers"]
    assert {m["part"] for m in markers} == {"casing", "flange_inner"}
    ys = {m["part"]: m["y"] for m in markers}
    assert ys["casing"] * ys["flange_inner"] < 0  # one on each side of the y = 0 seat plane
    sc.locate(seat["highlight"])
    texts = sorted(m.text for m in sc.side_overlay)
    assert texts[0].startswith("casing side") and texts[1].startswith("flange_inner side")
    sc.show_sides([])
    assert sc.side_overlay == []
