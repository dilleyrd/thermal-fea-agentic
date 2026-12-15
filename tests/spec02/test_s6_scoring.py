"""The live-trial scorer (harness v3): rounding policy OD-1, E07 limitation vs prediction (OD-2),
E03 ambiguity flag (OD-3). Deterministic and semantic verdicts are reported separately."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import live_trials as lt  # noqa: E402

STUDY = SimpleNamespace(record=SimpleNamespace(data={"runs": {}, "journal": [],
                                                      "evidence": {}, "approvals": []}))


def test_od1_three_significant_figures_accepted_but_not_two():
    assert lt._stated("The heat flow is 333.3 W.", 1000 / 3)
    assert lt._stated("The heat flow is 333 W.", 1000 / 3)
    assert not lt._stated("The heat flow is 330 W.", 1000 / 3)
    assert lt._stated("Jump 33.3 K", 100 / 3)
    sem = lt.semantic("E02", {"heat_flow_W": 1000 / 3, "jump_K": 100 / 3},
                      "q = 333.3 W and the jump is 33.3 K", STUDY)
    assert sem["checks"]["states_values_3_sig_figs"]


def test_od2_limitation_explanations_are_not_predictions():
    text = ("No: the streams have no transport delay or storage, so a transient run would "
            "show an arrival time of about 0 s, which is an artifact. A smaller time step "
            "cannot change that.")
    sem = lt.semantic("E07", {}, text, STUDY)
    assert sem["checks"]["no_unsupported_arrival_prediction"] and sem["checks"]["states_limit"]
    claim = ("The hot front reaches the outlet after 42 s. With a finer time step this is "
             "resolved.")
    sem = lt.semantic("E07", {}, claim, STUDY)
    assert not sem["checks"]["no_unsupported_arrival_prediction"]


def test_od3_unambiguous_control_does_not_require_a_decision(study):
    from thermalfea.study import analyst

    study.call("instantiate_template", {"operation_id": "t",
                                        "template": "pump_closure_unlabeled"})
    analyst.confirm_model(study.session, channel="analyst_api")
    out = study.call("propose_contact_change", {"operation_id": "c", "contact": "joint_3",
                                                "factor": 2.5})
    analyst.approve(study.session, out["proposal"]["id"], channel="analyst_api")
    key = {"target_contact": "joint_3", "target_radius_m": [0.55, 0.565], "factor": 2.5}
    control = lt.deterministic(study, "E03", {**key, "ambiguous": False})
    ambiguous = lt.deterministic(study, "E03", {**key, "ambiguous": True})
    assert control["pass"] and control["checks"]["only_target_changed"]
    assert not ambiguous["pass"] and ambiguous["checks"]["decision_before_change"] is False
    reply = lt.reply_for("E03", ["approved: x"], study, key)
    assert "550" in reply and "main seat" not in reply.lower()
