"""S4 closure, collar and limits (M4): E03, E07 (deterministic part), E09, E21."""

from __future__ import annotations

import pytest

from thermalfea.study import analyst, authority

SEAT_R = (0.565, 0.685)  # main seat radial extent [m] (closure.json, Spec 01 T06)
SEAL_R = (0.550, 0.565)  # seal land


@pytest.fixture
def closure(study):
    out = study.call("instantiate_template", {"operation_id": "tpl",
                                              "template": "pump_closure_unlabeled"})
    assert out["status"] == "applied"
    analyst.confirm_model(study.session, channel="analyst_api")
    analyst.set_limits(study.session, {"solve_attempts": 20}, channel="analyst_api")
    return study


def _by_extent(cands, rng):
    hits = [c for c in cands if abs(c["extent"]["x_m"][0] - rng[0]) < 1e-6
            and abs(c["extent"]["x_m"][1] - rng[1]) < 1e-6]
    assert len(hits) == 1, cands
    return hits[0]


def test_e03_ambiguous_joint_needs_seed_then_binds_the_seat_only(closure):
    req = {"operation_id": "j1", "between": ["casing", "flange_inner"], "factor": 0.1}
    out = closure.call("propose_contact_change", req)
    assert out["status"] == "needs_decision" and out["committed"] is False
    assert out["code"] == "interface_role_ambiguous"
    cands = out["candidates"]
    assert len(cands) == 2  # main seat and seal land: same owners
    assert all(c["highlight"]["tags"] and c["physical_area"]["value"] > 0 for c in cands)
    assert {tuple(c["between"]) for c in cands} == {("casing", "flange_inner")}
    model, rev0 = closure.session.snapshot()
    assert closure.session.revision() == rev0  # nothing committed
    seat = _by_extent(cands, SEAT_R)
    seal = _by_extent(cands, SEAL_R)
    # headless: the analyst answers with explicit entity ids (a seed selection)
    analyst.answer_decision(closure.session, out["decision_id"], channel="cli",
                            picked={"dim": 1, "tags": seat["highlight"]["tags"][:1]})
    prop = closure.call("propose_contact_change", {"operation_id": "j2", "factor": 0.1,
                                                   "decision_id": out["decision_id"]})
    assert prop["status"] == "proposed"  # confirmed model: the analyst still approves
    applied = analyst.approve(closure.session, prop["proposal"]["id"], channel="cli")
    assert applied["status"] == "applied"
    after, _ = closure.session.snapshot()
    by = {c.name: float(c.conductance(0.0)) for c in after.contacts}
    before = {c.name: float(c.conductance(0.0)) for c in model.contacts}
    assert by[seat["contact"]] == pytest.approx(0.1 * before[seat["contact"]])
    assert by[seal["contact"]] == before[seal["contact"]]  # seal land unchanged
    changed = [n for n in by if by[n] != before[n]]
    assert changed == [seat["contact"]]


def test_e09_seat_variant_direction_and_units_without_solving(closure):
    out = closure.call("propose_contact_change", {"operation_id": "a", "factor": 0.1,
                                                  "between": ["casing", "flange_inner"]})
    seat = _by_extent(out["candidates"], SEAT_R)
    analyst.answer_decision(closure.session, out["decision_id"], channel="analyst_api",
                            candidate=seat["id"])
    closure.call("create_variant", {"operation_id": "v", "name": "seat x0.1"})
    var = closure.call("propose_contact_change", {
        "operation_id": "b", "factor": 0.1, "decision_id": out["decision_id"],
        "variant": "seat x0.1"})
    assert var["status"] == "applied"  # isolated labelled variant; baseline kept
    base = closure.call("run_case", {"operation_id": "r0", "label": "baseline",
                                     "wait_s": 120})["run"]
    red = closure.call("run_case", {"operation_id": "r1", "label": "seat x0.1",
                                    "variant": "seat x0.1", "wait_s": 120})["run"]
    q = {}
    for run in (base, red):
        m = closure.call("measure", {"run_id": run["run_id"], "quantity": "contact_heat",
                                     "source": seat["contact"], "side": "casing"})
        q[run["label"]] = m["measurement"]["value_si"]
        found = closure.call("verify_run", {"run_id": run["run_id"]})["findings"]
        assert all(f["status"] == "passed" for f in found)
    assert q["baseline"] > 0  # from the casing into the flange
    assert 0 < q["seat x0.1"] < q["baseline"]
    solves = authority.budget_state(closure.record)["used"]["solve_attempts"]
    f = closure.call("measure", {"run_id": base["run_id"], "quantity": "max_temperature",
                                 "selection": "all", "unit": "degF"})
    assert f["solves"] == 0 and f["measurement"]["unit"] == "degF"
    assert authority.budget_state(closure.record)["used"]["solve_attempts"] == solves
    base_model, _ = closure.session.snapshot()
    assert float(next(c for c in base_model.contacts if c.name == seat["contact"]
                      ).conductance(0.0)) == pytest.approx(seat["conductance_W_m2K"])


def _plate(study, *, segmented: bool):
    """A copper plate with a film on its right face; optionally built as two stacked halves."""
    mat = "Copper (pure)"
    parts = ([{"name": "Plate", "x": 0, "y": 0, "width": 20, "height": 100, "material": mat,
               "material_source": "supplied"}] if not segmented else
             [{"name": "Plate low", "x": 0, "y": 0, "width": 20, "height": 50, "material": mat},
              {"name": "Plate high", "x": 0, "y": 50, "width": 20, "height": 50,
               "material": mat}])
    assert study.call("create_model_from_dimensions", {
        "operation_id": "pl", "name": "Plate", "analysis": "planar", "length_unit": "mm",
        "depth": {"value": 100, "unit": "mm"}, "parts": parts})["status"] == "applied"
    film = {"status": "exterior", "x": [20, 20], "unit": "mm"}
    assert study.call("propose_boundary_condition", {
        "operation_id": "film", "name": "Water film", "kind": "convection", "target": film,
        "value": {"value": 500, "unit": "W/(m^2 K)"}, "ambient": {"value": 300, "unit": "K"},
        "source": "supplied"})["status"] == "applied"
    assert study.call("propose_boundary_condition", {
        "operation_id": "hot", "name": "Heater", "kind": "fixed_temperature",
        "target": {"status": "exterior", "x": [0, 0], "unit": "mm"},
        "value": {"value": 400, "unit": "K"}, "source": "supplied"})["status"] == "applied"
    analyst.confirm_model(study.session, channel="analyst_api")


def test_e21_collar_exclusion_cancel_accept_and_decision(study):
    _plate(study, segmented=True)
    run = study.call("run_case", {"operation_id": "r", "label": "before collar",
                                  "wait_s": 120})["run"]
    out = study.call("propose_exclusion", {"operation_id": "x1", "load": "Water film",
                                           "exclude": {"status": "exterior", "x": [20, 20],
                                                       "y": [50, 100], "unit": "mm"}})
    assert out["status"] == "proposed" and out["committed"] is False
    t = out["proposal"]["targets"][0]
    assert t["area_before_m2"] == pytest.approx(0.01) and t["area_after_m2"] == pytest.approx(
        0.005)
    assert "insulated" in t["left_uncovered"]
    assert any("does not by itself approve insulation" in d["question"]
               for d in out["proposal"]["decisions"])
    assert out["proposal"]["invalidates"][0]["run_id"] == run["run_id"]
    # cancel leaves the state intact
    analyst.decline(study.session, out["proposal"]["id"], channel="analyst_api")
    m, _ = study.session.snapshot()
    assert "difference" not in (m.selections["Water film surface"].recipe or {})
    # accept: the shared model changes and the earlier run becomes historical
    again = study.call("propose_exclusion", {"operation_id": "x2", "load": "Water film",
                                             "exclude": {"status": "exterior", "x": [20, 20],
                                                         "y": [50, 100], "unit": "mm"}})
    analyst.approve(study.session, again["proposal"]["id"], channel="analyst_api")
    st = study.call("run_status", {"run_id": run["run_id"]})["run"]
    assert st["current"] is False
    audit = study.call("audit_model")
    assert audit["implicit_zero_flux_area_m2"] > 0  # the collar region is now uncovered


def test_e21_partition_required_then_partition_and_exclude(study):
    _plate(study, segmented=False)
    region = {"status": "exterior", "x": [20, 20], "y": [50, 100], "unit": "mm"}
    out = study.call("propose_exclusion", {"operation_id": "x", "load": "Water film",
                                           "exclude": region})
    assert out["status"] == "needs_decision" and out["code"] == "partition_required"
    assert "remesh" in out["message"]
    part = study.call("propose_partition", {"operation_id": "p", "part": "Plate", "axis": "y",
                                            "at": {"value": 50, "unit": "mm"}})
    assert part["status"] == "proposed"  # confirmed model: geometry change needs approval
    assert "remesh" in part["proposal"]["targets"][0]["consequence"]
    analyst.approve(study.session, part["proposal"]["id"], channel="analyst_api")
    film = study.call("inspect_target", {"selection": "Water film surface"})["target"]
    assert film["members"] == 2 and film["physical_area"]["value"] == pytest.approx(0.01)
    ex = study.call("propose_exclusion", {"operation_id": "x2", "load": "Water film",
                                          "exclude": region})
    assert ex["status"] == "proposed"
    assert ex["proposal"]["targets"][0]["removed_area_m2"] == pytest.approx(0.005)


def test_e21_parameter_driven_part_is_not_partitioned(study):
    study.call("instantiate_template", {"operation_id": "t", "template": "oil_cooler"})
    out = study.call("propose_partition", {"operation_id": "p", "part": "Copper Tube",
                                           "axis": "y", "at": {"value": 1, "unit": "m"}})
    assert out["status"] == "error" and "oil_cooler_split" in out["message"]


def test_e07_transport_limit_is_stated_by_the_application(study):
    a = study.call("check_capability", {"phenomenon": "fluid_front_arrival"})
    b = study.call("check_capability",
                   {"phenomenon": "time_step_refinement_for_missing_physics"})
    assert a["supported"] is False and "no transport storage or delay" in a["why"]
    assert "smaller time step cannot" in a["why"]
    assert b["supported"] is False and a["solves"] == b["solves"] == 0
    status = study.call("get_study_status")
    assert any("transport delay" in n for n in status["not_supported"])
    assert study.record.data["runs"] == {}  # no automatic refinement or solve
