"""U02 step 3: an equivalent axial split of the parameter-driven cooler wall on a variant."""

from __future__ import annotations

import pytest

from thermalfea.study import analyst


def test_u02_parametric_split_keeps_targets_area_reference_and_parameters(study):
    study.call("instantiate_template", {"operation_id": "t", "template": "oil_cooler"})
    study.call("create_variant", {"operation_id": "v", "name": "split"})
    out = study.call("propose_partition", {"operation_id": "p", "part": "Copper Tube",
                                           "axis": "y", "fraction": 0.5, "variant": "split"})
    assert out["status"] == "applied" and out["proposal"]["targets"][0]["parametric"]
    wall = study.call("inspect_target", {"selection": "water_wall", "variant": "split"})
    assert wall["target"]["members"] == 2
    assert wall["target"]["physical_area"]["value"] == pytest.approx(0.07979645, rel=1e-7)
    assert all(c["passed"] for c in wall["target"]["checks"])
    ends = study.call("inspect_target", {"selection": "tube_ends", "variant": "split"})
    assert ends["target"]["members"] == 2  # no internal face counted as an end
    run = study.call("run_case", {"operation_id": "r", "label": "split", "variant": "split",
                                  "wait_s": 120})["run"]
    assert study.call("check_reference", {"run_id": run["run_id"],
                                          "method": "counterflow_entu"})["status"] == "passed"
    analyst.grant_envelope(study.session, channel="analyst_api",
                           parameters={"D_o": {"min": 14, "max": 14}}, max_solves=0)
    study.call("propose_parameter_change", {"operation_id": "d", "name": "D_o",
                                            "value": {"value": 14, "unit": "mm"},
                                            "variant": "split"})
    wall = study.call("inspect_target", {"selection": "water_wall", "variant": "split"})
    assert wall["target"]["physical_area"]["value"] == pytest.approx(0.08796459, rel=1e-7)
    base = study.call("inspect_target", {"selection": "water_wall"})["target"]
    assert base["members"] == 1  # the baseline is untouched


def test_e09_seat_width_change_is_reported_as_supported(study):
    cap = study.call("check_capability", {"phenomenon": "contact_width_change"})
    assert cap["supported"] is True and "propose_vertex_edit" in cap["can_compute"]
