"""A13: continue a transient run through the supported restart path, in a new run."""

from __future__ import annotations

import pytest
from spec02_helpers import two_slab_text

from thermalfea import api


def _transient(study, end_s: float, op: str) -> None:
    study.call("propose_analysis_settings", {
        "operation_id": op, "kind": "transient", "end_time": {"value": end_s, "unit": "s"},
        "initial_temperature": {"value": 300, "unit": "K"}, "source": "supplied"})

    def fixed_step(m):  # analyst edit: a fixed 1 s step, so both paths take identical steps
        m.solution.auto_timestep = False
        m.solution.initial_dt = 1.0
        m.solution.dt_max = 1.0

    study.session.store.manual_edit(fixed_step, "fixed 1 s time step")


def test_continuation_equals_one_run_and_keeps_the_original(study):
    two_slab_text(study)
    _transient(study, 10.0, "a")
    first = study.call("run_case", {"operation_id": "r1", "label": "to 10 s",
                                    "wait_s": 120})["run"]
    original = api.Results(study.record.run_dir(first["run_id"]) / "case.tfea.h5")
    n_before = original.n_steps
    cont = study.call("continue_run", {"operation_id": "c", "run_id": first["run_id"],
                                       "end_time": {"value": 20, "unit": "s"}, "wait_s": 120})
    assert cont["run"]["state"] == "complete" and cont["continued_from"] == first["run_id"]
    assert api.Results(study.record.run_dir(first["run_id"]) / "case.tfea.h5").n_steps == \
        n_before  # the original evidence is unchanged
    _transient(study, 20.0, "b")
    whole = study.call("run_case", {"operation_id": "r2", "label": "to 20 s",
                                    "wait_s": 120})["run"]
    q = {"quantity": "contact_heat", "source": "Joint", "side": "HotSlab", "time": 20.0}
    a = study.call("measure", {"run_id": cont["run"]["run_id"], **q})["measurement"]
    b = study.call("measure", {"run_id": whole["run_id"], **q})["measurement"]
    assert a["value_si"] == pytest.approx(b["value_si"], rel=1e-9)
    rec = study.record.data["runs"][cont["run"]["run_id"]]
    assert rec["continued_from"] == first["run_id"]


def test_continuation_refuses_an_earlier_end_time(study):
    two_slab_text(study)
    _transient(study, 10.0, "a")
    run = study.call("run_case", {"operation_id": "r", "label": "x", "wait_s": 120})["run"]
    out = study.call("continue_run", {"operation_id": "c", "run_id": run["run_id"],
                                      "end_time": {"value": 5, "unit": "s"}})
    assert out["status"] == "error" and "after the stored end" in out["message"]
