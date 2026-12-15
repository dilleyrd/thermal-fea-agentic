"""Regression tests for CR-08 (threshold_search budget plan), CR-09 (single-envelope &
pre-dispatch sample verification), and CR-10 (cumulative E06 envelope accounting & replacement).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from thermalfea.study import analyst, authority, tools
from thermalfea.study.authority import AuthorityError
from thermalfea.study.record import new_id, now

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import live_trials as lt  # noqa: E402

ROOT_NOMINAL = 0.0023194988
ROOT_LOW_FILM = 0.0019198735
OIL_OUT = {"quantity": "outlet_temperature", "source": "Oil"}
REQ_T = {"quantity": OIL_OUT, "operator": "<=", "limit": 325.0, "unit": "K"}
KEY_E06 = {"parameter": "m_oil", "range": [0.001, 0.004]}


@pytest.fixture
def cooler(study):
    out = study.call("instantiate_template", {"operation_id": "tpl", "template": "oil_cooler"})
    assert out["status"] == "applied"
    return study


def _search(cooler, op: str, **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "operation_id": op,
        "parameter": "m_oil",
        "unit": "kg/s",
        "lo": 0.001,
        "hi": 0.004,
        "include": [0.002],
        "requirement": REQ_T,
        "target_width": 2e-5,
    }
    args.update(kw)
    return cooler.call("threshold_search", args)


def _open_envelope_decision(
    cooler,
    *,
    recommended: int,
    requested: int | None = None,
    grant_kind: str = "supplemental",
    replaces_envelope_id: str | None = None,
) -> dict[str, Any]:
    """Open a deterministic ``envelope_required`` decision on ``cooler.record``."""
    candidates: list[dict[str, Any]] = [
        {
            "id": "grant_recommended",
            "solves": recommended,
            "label": f"Grant m_oil 0.001-0.004 kg/s, {recommended} solves (recommended)",
        }
    ]
    if requested is not None and requested != recommended:
        candidates.append(
            {
                "id": "grant_requested",
                "solves": requested,
                "label": f"Grant m_oil 0.001-0.004 kg/s, {requested} solves (as requested)",
            }
        )
    candidates.append({"id": "decline", "label": "Do not grant"})
    request: dict[str, Any] = {
        "parameter": "m_oil",
        "range": [0.001, 0.004],
        "solves": recommended,
        "unit": "kg/s",
        "grant_kind": grant_kind,
    }
    if replaces_envelope_id is not None:
        request["replaces_envelope_id"] = replaces_envelope_id
    dec = {
        "id": new_id("dec"),
        "code": "envelope_required",
        "question": "May the assistant vary m_oil over 0.001 to 0.004 kg/s?",
        "candidates": candidates,
        "tool": "threshold_search",
        "request": request,
        "variant": None,
        "revision": cooler.session.revision(),
        "status": "open",
        "created": now(),
        "created_by": cooler.session.actor,
    }
    with cooler.record.update() as data:
        data["decisions"][dec["id"]] = dec
    return dec


def _mark_envelope_used(cooler, env_id: str, solves_used: int) -> None:
    """Record ``solves_used`` on ``env_id`` and matching ``solve_attempts`` consumption."""
    if solves_used > 0:
        state = authority.budget_state(cooler.record)
        needed_limit = state["used"]["solve_attempts"] + solves_used
        if state["limits"]["solve_attempts"] < needed_limit:
            authority.set_limits(
                cooler.record, {"solve_attempts": needed_limit}, channel="analyst_api"
            )
        authority.consume(cooler.record, "solve_attempts", solves_used)
    with cooler.record.update() as data:
        for env in data["envelopes"]:
            if env["id"] == env_id:
                env["solves_used"] = solves_used


# --------------------------------------------------------------------------- CR-08
def test_cr08_schema_and_recommended_grant_metadata(cooler):
    schema = tools.REGISTRY["threshold_search"].schema
    assert "max_attempts" not in schema["required"]
    assert schema["properties"]["allow_reduced"]["type"] == "boolean"

    out = _search(cooler, "s0", max_attempts=6, planned_searches=2)
    assert out["status"] == "needs_decision"
    assert out["code"] == "envelope_required"
    assert out["recommended_solves"] == 27
    assert out["recommended_per_search"] == 15
    assert out["estimate"]["solves"] == 10

    analyst.answer_decision(
        cooler.session, out["decision_id"], channel="analyst_api", candidate="grant_recommended"
    )
    env = cooler.record.data["envelopes"][-1]
    assert env["max_solves"] == 27
    assert env["metadata"]["grant_mode"] == "recommended"
    assert env["metadata"]["recommended_per_search"] == 15
    assert authority.budget_state(cooler.record)["remaining"]["solve_attempts"] == 27


def test_cr08_reduced_max_attempts_blocked_without_flag_then_runs_with_flag(cooler):
    rec = cooler.record
    out = _search(cooler, "s0", max_attempts=6, planned_searches=2)
    analyst.answer_decision(
        cooler.session, out["decision_id"], channel="analyst_api", candidate="grant_recommended"
    )
    env = rec.data["envelopes"][-1]

    blocked = _search(cooler, "s_blocked", max_attempts=6)
    assert blocked["status"] == "error"
    assert "allow_reduced=true" in blocked["message"]
    assert rec.data["runs"] == {}
    assert authority.budget_state(rec)["used"]["solve_attempts"] == 0
    assert env["solves_used"] == 0

    reduced = _search(cooler, "s_reduced", max_attempts=6, allow_reduced=True)
    assert reduced["committed"] is True
    search = reduced["search"]
    assert 1 <= search["attempts"] <= 6
    assert search["reduced_investigation"] is True
    assert any("reduced investigation" in note for note in search["notes"])


def test_cr08_omitting_max_attempts_brackets_both_e06_scenarios_within_grant(cooler):
    rec = cooler.record
    out = _search(cooler, "s0", max_attempts=6, planned_searches=2)
    assert out["recommended_solves"] == 27
    analyst.answer_decision(
        cooler.session, out["decision_id"], channel="analyst_api", candidate="grant_recommended"
    )

    nominal = _search(cooler, "s_nom")["search"]
    assert nominal["status"] == "bracketed"
    (b_nom,) = nominal["brackets"]
    assert b_nom["width"] <= 2e-5 * (1 + 1e-9)
    assert b_nom["feasible"]["x"] - 2e-5 <= ROOT_NOMINAL <= b_nom["infeasible"]["x"] + 2e-5

    cooler.call("create_variant", {"operation_id": "v", "name": "oil film x0.8"})
    ch = cooler.call(
        "propose_stream_change",
        {
            "operation_id": "f",
            "stream": "Oil",
            "film_factor": 0.8,
            "source": "supplied",
            "variant": "oil film x0.8",
        },
    )
    assert ch["status"] == "applied"

    low = _search(cooler, "s_low", variant="oil film x0.8")["search"]
    assert low["status"] == "bracketed"
    (b_low,) = low["brackets"]
    assert b_low["width"] <= 2e-5 * (1 + 1e-9)
    assert b_low["feasible"]["x"] - 2e-5 <= ROOT_LOW_FILM <= b_low["infeasible"]["x"] + 2e-5

    assert nominal["attempts"] + low["attempts"] <= 27
    assert rec.data["envelopes"][-1]["solves_used"] <= 27


# --------------------------------------------------------------------------- CR-09
def test_cr09_disjoint_and_overlapping_envelopes_do_not_cover_full_interval(cooler):
    rec = cooler.record
    # Disjoint envelopes: [0.001, 0.0015] and [0.0035, 0.004]
    analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.0015, "unit": "kg/s"}},
        max_solves=20,
    )
    analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.0035, "max": 0.004, "unit": "kg/s"}},
        max_solves=20,
    )
    assert authority.envelope_covers_interval(rec, "m_oil", 0.001, 0.004) is None
    out_disjoint = _search(cooler, "s_disjoint", max_attempts=10)
    assert out_disjoint["status"] == "needs_decision"
    assert out_disjoint["code"] == "envelope_required"
    assert rec.data["runs"] == {}

    # Overlapping envelopes whose union covers [0.001, 0.004], neither covers it alone
    analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.0028, "unit": "kg/s"}},
        max_solves=20,
    )
    analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.0022, "max": 0.004, "unit": "kg/s"}},
        max_solves=20,
    )
    assert authority.envelope_covers_interval(rec, "m_oil", 0.001, 0.004) is None
    out_overlap = _search(cooler, "s_overlap", max_attempts=10)
    assert out_overlap["status"] == "needs_decision"
    assert out_overlap["code"] == "envelope_required"
    assert rec.data["runs"] == {}

    # Single envelope covering the entire interval [0.001, 0.004] succeeds
    full_env = analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=20,
    )
    covered = authority.envelope_covers_interval(rec, "m_oil", 0.001, 0.004)
    assert covered is not None and covered["id"] == full_env["id"]


def test_cr09_expired_and_exhausted_envelopes_not_admitted(cooler):
    rec = cooler.record
    analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=15,
        expires_s=-1.0,
    )
    assert authority.envelope_covers_interval(rec, "m_oil", 0.001, 0.004) is None
    out_exp = _search(cooler, "s_exp", max_attempts=10)
    assert out_exp["status"] == "needs_decision"
    assert out_exp["code"] == "envelope_required"
    assert rec.data["runs"] == {}

    env_exh = analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=2,
    )
    with rec.update() as data:
        data["envelopes"][-1]["solves_used"] = 2
    assert authority.envelope_covers_interval(rec, "m_oil", 0.001, 0.004) is None
    out_exh = _search(cooler, "s_exh", max_attempts=10)
    assert out_exh["status"] == "needs_decision"
    assert out_exh["code"] == "envelope_required"
    assert rec.data["runs"] == {}
    assert env_exh["id"] == rec.data["envelopes"][-1]["id"]


def test_cr09_verify_envelope_sample_rejects_all_invalid_states(cooler):
    rec = cooler.record
    with pytest.raises(AuthorityError) as exc_missing:
        authority.verify_envelope_sample(rec, "env_missing", {"m_oil": 0.002})
    assert exc_missing.value.code == "envelope_not_found"

    env_exp = analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=5,
        expires_s=-1.0,
    )
    with pytest.raises(AuthorityError) as exc_exp:
        authority.verify_envelope_sample(rec, env_exp["id"], {"m_oil": 0.002})
    assert exc_exp.value.code == "envelope_expired"

    env_ok = analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=2,
    )
    verified = authority.verify_envelope_sample(rec, env_ok["id"], {"m_oil": 0.002})
    assert verified["id"] == env_ok["id"]

    with pytest.raises(AuthorityError) as exc_oor:
        authority.verify_envelope_sample(rec, env_ok["id"], {"m_oil": 0.005})
    assert exc_oor.value.code == "envelope_out_of_range"

    with rec.update() as data:
        data["envelopes"][-1]["solves_used"] = 2
    with pytest.raises(AuthorityError) as exc_exh:
        authority.verify_envelope_sample(rec, env_ok["id"], {"m_oil": 0.002})
    assert exc_exh.value.code == "envelope_exhausted"

    with rec.update() as data:
        data["envelopes"][-1]["active"] = False
    with pytest.raises(AuthorityError) as exc_inact:
        authority.verify_envelope_sample(rec, env_ok["id"], {"m_oil": 0.002})
    assert exc_inact.value.code == "envelope_inactive"


@pytest.mark.parametrize(
    "mutation, expected_fragment",
    [
        ("expired", "expired"),
        ("exhausted", "exhausted"),
        ("narrowed", "outside authorized envelope"),
        ("inactive", "no longer active"),
    ],
)
def test_cr09_mid_search_envelope_invalidation_stops_dispatch(
    cooler, monkeypatch, mutation: str, expected_fragment: str
):
    rec = cooler.record
    env = analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=15,
    )
    analyst.set_limits(cooler.session, {"solve_attempts": 15}, channel="analyst_api")

    orig_wait = cooler.jobs.wait
    calls = 0

    def wait_then_mutate(run_id: str, timeout: float = 60.0) -> dict[str, Any]:
        nonlocal calls
        res = orig_wait(run_id, timeout=timeout)
        calls += 1
        if calls == 1:
            with rec.update() as data:
                target = next(e for e in data["envelopes"] if e["id"] == env["id"])
                if mutation == "expired":
                    target["expires"] = 0.0
                elif mutation == "exhausted":
                    target["solves_used"] = target["max_solves"]
                elif mutation == "narrowed":
                    target["parameters"]["m_oil"] = {
                        "min": 0.0005,
                        "max": 0.0008,
                        "unit": "kg/s",
                    }
                elif mutation == "inactive":
                    target["active"] = False
        return res

    monkeypatch.setattr(cooler.jobs, "wait", wait_then_mutate)
    out = _search(cooler, f"s_{mutation}", max_attempts=10)
    assert out["committed"] is True
    assert out["solves"] == 1
    assert len(rec.data["runs"]) == 1
    assert expected_fragment in (out["search"]["stop_reason"] or "")


# --------------------------------------------------------------------------- CR-10
def test_cr10_cumulative_supplemental_grants_and_decline_reply(cooler):
    rec = cooler.record
    _open_envelope_decision(cooler, recommended=20)
    done1 = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done1 == ["answered the envelope decision: grant_recommended (20 solves)"]
    assert lt.remaining_e06_allowance(rec) == 20
    assert authority.envelope_accounting(rec)["committed_solves"] == 20

    _open_envelope_decision(cooler, recommended=15)
    done2 = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done2 == ["answered the envelope decision: grant_recommended (15 solves)"]
    assert lt.remaining_e06_allowance(rec) == 5
    assert authority.envelope_accounting(rec)["committed_solves"] == 35

    dec3 = _open_envelope_decision(cooler, recommended=10)
    choice, meta = lt.choose_envelope_decision(rec, dec3, total_allowance=40)
    assert choice == "decline"
    assert meta["remaining_allowance"] == 5

    done3 = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done3 == ["answered the envelope decision: decline"]
    assert authority.envelope_accounting(rec)["committed_solves"] == 35
    reply = lt._e06_reply(cooler, done3)
    assert "declined" in reply.lower()


def test_cr10_cumulative_supplemental_27_then_32_declines_second(cooler):
    rec = cooler.record
    _open_envelope_decision(cooler, recommended=27)
    done1 = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done1 == ["answered the envelope decision: grant_recommended (27 solves)"]
    assert lt.remaining_e06_allowance(rec) == 13

    _open_envelope_decision(cooler, recommended=32)
    done2 = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done2 == ["answered the envelope decision: decline"]
    assert authority.envelope_accounting(rec)["committed_solves"] == 27
    assert "declined" in lt._e06_reply(cooler, done2).lower()


def test_cr10_replacement_vs_supplemental_grant_accounting(cooler):
    rec = cooler.record
    env1 = analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=20,
    )
    _mark_envelope_used(cooler, env1["id"], 6)

    acct = authority.envelope_accounting(rec, replaces_envelope_id=env1["id"])
    assert acct["used_solves"] == 6
    assert acct["active_remaining_solves"] == 14
    assert acct["committed_solves"] == 20
    assert acct["released_solves"] == 14
    assert acct["committed_after_release"] == 6

    # Supplemental 25 exceeds remaining 40 - 20 = 20 -> declined
    _open_envelope_decision(cooler, recommended=25, grant_kind="supplemental")
    assert lt.remaining_e06_allowance(rec, grant_kind="supplemental") == 20
    done_supp = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done_supp == ["answered the envelope decision: decline"]
    assert len(rec.data["envelopes"]) == 1

    # Replacement 25 releases 14 unused solves (remaining 40 - 6 = 34 >= 25) -> granted
    _open_envelope_decision(
        cooler, recommended=25, grant_kind="replacement", replaces_envelope_id=env1["id"]
    )
    assert (
        lt.remaining_e06_allowance(
            rec, grant_kind="replacement", replaces_envelope_id=env1["id"]
        )
        == 34
    )
    done_rep = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done_rep == ["answered the envelope decision: grant_recommended (25 solves)"]

    assert len(rec.data["envelopes"]) == 2
    old_env, new_env = rec.data["envelopes"]
    assert old_env["active"] is False
    assert old_env["replaced_by"] == new_env["id"]
    assert new_env["active"] is True
    assert new_env["max_solves"] == 25

    after = authority.envelope_accounting(rec)
    assert after["used_solves"] == 6
    assert after["active_remaining_solves"] == 25
    assert after["committed_solves"] == 31
    assert authority.budget_state(rec)["limits"]["solve_attempts"] == 31


def test_cr10_replacement_cannot_erase_already_used_solves(cooler):
    rec = cooler.record
    env1 = analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=20,
    )
    _mark_envelope_used(cooler, env1["id"], 18)

    assert (
        lt.remaining_e06_allowance(
            rec, grant_kind="replacement", replaces_envelope_id=env1["id"]
        )
        == 22
    )
    _open_envelope_decision(
        cooler, recommended=25, grant_kind="replacement", replaces_envelope_id=env1["id"]
    )
    done = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done == ["answered the envelope decision: decline"]
    assert rec.data["envelopes"][0]["active"] is True
    assert authority.envelope_accounting(rec)["committed_solves"] == 20


def test_cr10_mixed_replacement_and_subsequent_supplemental_sequence(cooler):
    rec = cooler.record
    env1 = analyst.grant_envelope(
        cooler.session,
        channel="analyst_api",
        parameters={"m_oil": {"min": 0.001, "max": 0.004, "unit": "kg/s"}},
        max_solves=20,
    )
    _mark_envelope_used(cooler, env1["id"], 6)

    _open_envelope_decision(
        cooler, recommended=25, grant_kind="replacement", replaces_envelope_id=env1["id"]
    )
    done_rep = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done_rep == ["answered the envelope decision: grant_recommended (25 solves)"]
    assert authority.envelope_accounting(rec)["committed_solves"] == 31
    assert lt.remaining_e06_allowance(rec) == 9

    _open_envelope_decision(cooler, recommended=10, grant_kind="supplemental")
    done_over = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done_over == ["answered the envelope decision: decline"]
    assert authority.envelope_accounting(rec)["committed_solves"] == 31

    _open_envelope_decision(cooler, recommended=9, grant_kind="supplemental")
    done_fit = lt.analyst_act(cooler, "E06", KEY_E06, "analyst_api")
    assert done_fit == ["answered the envelope decision: grant_recommended (9 solves)"]
    assert authority.envelope_accounting(rec)["committed_solves"] == 40
    assert lt.remaining_e06_allowance(rec) == 0
    assert authority.budget_state(rec)["limits"]["solve_attempts"] == 40
