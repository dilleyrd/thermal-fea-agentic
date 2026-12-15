"""E09: change the closure's main-seat width by editing the casing step; associations kept."""

from __future__ import annotations

import math

import pytest

from thermalfea.study import analyst


def test_e09_seat_width_change_preview_approval_and_solve(study):
    study.call("instantiate_template", {"operation_id": "t", "template": "pump_closure"})
    analyst.confirm_model(study.session, channel="analyst_api")
    analyst.set_limits(study.session, {"solve_attempts": 10}, channel="analyst_api")
    base = study.call("run_case", {"operation_id": "b", "label": "baseline", "wait_s": 120})
    q_seat = {"quantity": "contact_heat", "source": "main_seat", "side": "casing"}
    q0 = study.call("measure", {"run_id": base["run"]["run_id"], **q_seat})["measurement"]
    seal0 = study.call("inspect_target", {"selection": "seal_land"})["target"]
    out = study.call("propose_vertex_edit", {
        "operation_id": "w", "op": "casing", "unit": "mm",
        "moves": [{"from": [685, 82], "to": [665, 82]}, {"from": [685, 0], "to": [665, 0]}]})
    assert out["status"] == "proposed"  # a confirmed model: geometry needs the analyst
    t = out["proposal"]["targets"][0]
    seat = next(c for c in t["changed_targets"] if c["selection"] == "main_seat")
    assert seat["physical_area_m2"][0] == pytest.approx(math.pi * (0.685**2 - 0.565**2), 1e-6)
    assert seat["physical_area_m2"][1] == pytest.approx(math.pi * (0.665**2 - 0.565**2), 1e-6)
    assert "seal_land" not in {c["selection"] for c in t["changed_targets"]}
    # the ambient film A follows the moved step: the flange top it now also spans
    # (r = 0.665..0.685 m at y = 0) is listed and put to the analyst, never silently absorbed
    assert "A" in t["reidentified"] and "main_seat" not in t["reidentified"]
    film = next(c for c in t["changed_targets"] if c["selection"] == "A")
    assert film["physical_area_m2"][1] > film["physical_area_m2"][0]
    assert t["uncovered_exterior_area_m2"][1] == pytest.approx(t["uncovered_exterior_area_m2"][0])
    qs = [d["question"] for d in out["proposal"]["decisions"]]
    assert any("Target A" in q and "same law" in q for q in qs)
    analyst.approve(study.session, out["proposal"]["id"], channel="analyst_api")
    model, _ = study.session.snapshot()
    h = {c.name: float(c.conductance(0.0)) for c in model.contacts}
    assert h["main_seat"] == pytest.approx(3000.0)  # the law and value are carried over
    seal1 = study.call("inspect_target", {"selection": "seal_land"})["target"]
    assert seal1["physical_area"]["value"] == pytest.approx(seal0["physical_area"]["value"])
    narrow = study.call("run_case", {"operation_id": "n", "label": "narrow seat",
                                     "wait_s": 120})
    assert narrow["run"]["state"] == "complete"
    q1 = study.call("measure", {"run_id": narrow["run"]["run_id"], **q_seat})["measurement"]
    assert 0 < q1["value_si"] < q0["value_si"]  # less seat area, less seat heat
    assert study.call("run_status", {"run_id": base["run"]["run_id"]})["run"]["current"] is False


def test_vertex_edit_refuses_a_self_intersecting_outline(study):
    study.call("instantiate_template", {"operation_id": "t", "template": "pump_closure"})
    out = study.call("propose_vertex_edit", {
        "operation_id": "x", "op": "casing", "unit": "mm",
        "moves": [{"from": [685, 0], "to": [900, 200]}]})
    assert out["status"] == "error" and "intersect" in out["message"]
