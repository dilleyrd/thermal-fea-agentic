"""S1 headless: E02 (two slabs from text), E04 (revision, idempotency, undo, reopen), authority."""

from __future__ import annotations

from pathlib import Path

import pytest
from spec02_helpers import two_slab_text

from thermalfea.core.functions import Constant
from thermalfea.study import analyst, open_study
from thermalfea.study.tools import REGISTRY


def test_e02_two_slabs_from_text_contact_and_continuity_save_reopen(study, tmp_path: Path):
    steps = two_slab_text(study)
    assert all(s["status"] == "applied" for s in steps.values()), steps
    # targets reveal physical support before any solve
    face = steps["hot"]["proposal"]["targets"][0]
    assert face["owners"] == ["HotSlab"]
    assert face["physical_area"]["value"] == pytest.approx(0.01, rel=1e-12)
    joint = steps["joint"]["proposal"]["targets"][0]
    assert joint["kind"] == "shared interface"
    assert joint["joint_resistance_K_W"] == pytest.approx(0.1, rel=1e-12)
    assert study.record.data["runs"] == {}  # no solve precedes review
    audit = study.call("audit_model")
    assert audit["uncovered_exteriors"] == [] and not [
        i for i in audit["issues"] if i["severity"] == "error"]

    run = study.call("run_case", {"operation_id": "solve-1", "label": "finite joint",
                                  "wait_s": 120})["run"]
    assert run["state"] == "complete"
    ref = study.call("check_reference", {"run_id": run["run_id"], "method": "series_slabs"})
    assert ref["status"] == "passed"
    assert ref["solved"]["heat_flow_W"] == pytest.approx(1000.0 / 3.0, rel=1e-6)
    assert ref["solved"]["jump_K"] == pytest.approx(100.0 / 3.0, rel=1e-6)
    findings = study.call("verify_run", {"run_id": run["run_id"]})["findings"]
    assert {f["category"]: f["status"] for f in findings} == {
        "model_validity": "passed", "solver_convergence": "passed", "conservation": "passed"}

    # isolated perfect-continuity alternative: baseline preserved
    assert study.call("create_variant", {"operation_id": "var-1", "name": "continuity"}
                      )["status"] == "created"
    cont = study.call("propose_contact", {
        "operation_id": "var-joint", "name": "Joint", "between": ["HotSlab", "ColdSlab"],
        "continuity": True, "source": "supplied", "variant": "continuity"})
    assert cont["status"] == "applied"
    vrun = study.call("run_case", {"operation_id": "solve-2", "label": "continuity",
                                   "variant": "continuity", "wait_s": 120})["run"]
    vref = study.call("check_reference", {"run_id": vrun["run_id"], "method": "series_slabs"})
    assert vref["status"] == "passed"
    assert vref["solved"]["heat_flow_W"] == pytest.approx(500.0, rel=1e-6)
    base_model, _ = study.session.snapshot()
    assert [c.name for c in base_model.contacts] == ["Joint"]

    # save, close, reopen: everything is reconstructed from the study folder
    root = study.record.root
    study.close()
    again = open_study(root)
    try:
        assert set(again.record.data["runs"]) == {run["run_id"], vrun["run_id"]}
        m = again.call("measure", {"run_id": run["run_id"], "quantity": "contact_heat",
                                   "source": "Joint", "side": "HotSlab", "unit": "W"})
        assert m["solves"] == 0
        assert m["measurement"]["value"] == pytest.approx(1000.0 / 3.0, rel=1e-6)
        assert again.session.revision() == study.session.revision()
    finally:
        again.close()


def test_e04_stale_proposal_conflict_single_effect_key_reuse_undo_reopen(study):
    two_slab_text(study)
    analyst.confirm_model(study.session, channel="analyst_api")
    store = study.session.store
    prop = study.call("propose_contact_change", {"operation_id": "chg-1", "contact": "Joint",
                                                 "factor": 0.1})
    assert prop["status"] == "proposed"
    assert prop["proposal"]["needs"]["allowed"] is False  # confirmed model: analyst decides
    pid = prop["proposal"]["id"]
    # the agent cannot commit it
    refused = study.call("apply_proposal", {"operation_id": "ap-1", "proposal_id": pid,
                                            "expected_revision": prop["revision"]})
    assert refused["status"] == "refused" and refused["code"] == "decision_required"
    assert refused["committed"] is False
    # a manual geometry edit makes the old proposal stale
    store.manual_edit(lambda m: setattr(m.geometry[1], "width", 0.012), "widen cold slab")
    with pytest.raises(Exception, match="(stale|proposal_not_open|is stale)"):
        analyst.approve(study.session, pid, channel="analyst_api")
    assert study.record.data["proposals"][pid]["status"] == "stale"
    # refresh, approve, commit once
    fresh = study.call("propose_contact_change", {"operation_id": "chg-2", "contact": "Joint",
                                                  "factor": 0.1})
    fid = fresh["proposal"]["id"]
    from thermalfea.study import authority

    authority.grant_approval(study.record, fid, channel="analyst_api")
    args = {"operation_id": "ap-2", "proposal_id": fid, "expected_revision": fresh["revision"]}
    first = study.call("apply_proposal", args)
    second = study.call("apply_proposal", args)
    assert first["status"] == "applied" and second.get("replayed_from_ledger") is True
    assert second["revision"] == first["revision"]
    model, _ = study.session.snapshot()
    assert model.contacts[0].conductance(0.0) == pytest.approx(100.0)
    applied = [j for j in study.record.data["journal"] if j.get("proposal_id") == fid]
    assert len(applied) == 1  # single effect
    reuse = study.call("apply_proposal", {**args, "expected_revision": first["revision"]})
    assert reuse["status"] == "refused" and reuse["code"] == "operation_key_reuse"
    # undo, then reopen: the undo is journaled and the reopened baseline matches
    store.undo()
    model, _ = study.session.snapshot()
    assert model.contacts[0].conductance(0.0) == pytest.approx(1000.0)
    root = study.record.root
    study.close()
    again = open_study(root)
    try:
        m2, _ = again.session.snapshot()
        assert m2.contacts[0].conductance(0.0) == pytest.approx(1000.0)
        kinds = [j["kind"] for j in again.record.data["journal"]]
        assert "manual" in kinds and "undo" in kinds
    finally:
        again.close()


def test_no_agent_tool_can_approve_accept_or_grant():
    names = set(REGISTRY)
    for forbidden in ("approve", "grant", "accept", "disposition", "set_limits", "resume"):
        assert not any(forbidden in n for n in names), forbidden
    assert all(t.access in ("read", "propose", "apply", "run", "report")
               for t in REGISTRY.values())


def test_units_are_checked_at_entry_and_unknown_operations_explained(study):
    bad = study.call("create_model_from_dimensions", {
        "operation_id": "bad-1", "analysis": "planar", "length_unit": "mm",
        "depth": {"value": 100, "unit": "mm"},
        "parts": [{"name": "A", "x": 0, "y": 0, "width": 10, "height": 10,
                   "material": {"name": "M", "k": {"value": 10, "unit": "W/(m^2 K)"}}}]})
    assert bad["status"] == "error" and "conductivity unit" in bad["message"]
    nope = study.call("run_python", {"code": "print(1)"})
    assert nope["code"] == "unknown_tool" and "run_case" in nope["supported"]
    missing = study.call("propose_contact", {"name": "J", "between": ["A", "B"],
                                             "source": "supplied"})
    assert missing["code"] == "invalid_arguments"  # operation_id is mandatory


def test_assumed_value_needs_the_analyst_even_on_a_draft(study):
    two_slab_text(study, joint=False)
    out = study.call("propose_contact", {
        "operation_id": "j-assumed", "name": "Joint", "between": ["HotSlab", "ColdSlab"],
        "conductance": {"value": 1000, "unit": "W/(m^2 K)"}, "source": "assumed"})
    assert out["status"] == "proposed" and out["committed"] is False
    assert out["proposal"]["authority"]["class"] == "consequential"
    model, _ = study.session.snapshot()
    assert model.contacts == []
    assert isinstance(Constant(1.0), Constant)


def test_overlapping_load_is_reported_and_correctable(study):
    """Live-trial finding: a part-wide 'exterior' selector also caught a fixed-T face."""
    two_slab_text(study, joint=False)
    over = study.call("propose_boundary_condition", {
        "operation_id": "ov-1", "name": "Insulated hot edges", "kind": "adiabatic",
        "target": {"part": "HotSlab", "status": "exterior"}, "source": "supplied"})
    assert over["status"] == "proposed" and over["committed"] is False
    issues = over["proposal"]["issues"]
    assert any(i["code"] == "overlapping-assignment" and "Hot face" in i["message"]
               for i in issues)
    # correct an existing load instead of rebuilding the model
    chg = study.call("propose_load_change", {
        "operation_id": "ov-2", "load": "Hot face", "value": {"value": 410, "unit": "K"},
        "source": "supplied"})
    assert chg["status"] == "applied"
    model, _ = study.session.snapshot()
    assert next(b for b in model.bcs if b.name == "Hot face").T(0.0) == pytest.approx(410.0)
    rem = study.call("propose_load_change", {"operation_id": "ov-3", "load": "Insulated edge 1",
                                             "remove": True, "source": "supplied"})
    assert rem["status"] == "proposed"  # removing a boundary law needs the analyst
    assert study.call("audit_model")["overlapping_loads"] == []
