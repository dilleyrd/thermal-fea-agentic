"""3A.2: one study across the Workbench (service, assistant and stored-comparison rules).

Ownership and transfer (A1), the narrow automatic preview and its refusals (A2/A7), the
external solve text (A4), stored comparison on real local jobs (A5/A6) and the exclusion of
unusable or incompatible measurements (A8). Everything is offline and disposable: the
scripted fixture or a recording fake stands in for the assistant.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a_assistant import REQUEST, Client, serve, stop
from test_workbench_3a_study import (
    PLATE,
    call,
    disk,
    do_apply,
    hold_writer_in_subprocess,
    make_service,
    ok,
    opened,
    plate,
    stop_holder,
)
from wb2c2a import RecordingTransport, answer, tool_call, tools

from thermalfea.study import plate_definition as pdef
from thermalfea.study import workbench_compare as wc
from thermalfea.study import workbench_study as ws
from thermalfea.study import workbench_verify as wv
from thermalfea.study.record import StudyRecord
from thermalfea.study.workbench_export import validate_investigation_export
from thermalfea.study.workbench_fixture import (
    FIXTURE_PLATE_PROPOSAL,
    make_offline_fixture_transport,
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))
    monkeypatch.delenv(ws.ROOT_ENV, raising=False)


def new_http(c: Client, title: str = "Plate exercise") -> dict[str, str]:
    v = c.ok("/api/study/create", {"title": title})
    return {"study_handle": v["study"]["handle"], "lease": v["lease"]}


def ask_plate(c: Client, auth: dict[str, str]) -> tuple[str, list[dict[str, Any]]]:
    src = c.ok("/api/study/assistant", auth)
    conv = c.ok("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
    res = c.ok("/api/live/ask", {"conversation_id": conv["conversation_id"],
                                 "snapshot_handle": src["snapshot_handle"],
                                 "request_id": "q1", "question": REQUEST})
    return conv["conversation_id"], res["proposals"]


def decisions(c: Client, conv: str, n: int = 0) -> list[dict[str, Any]]:
    exp = c.ok("/api/live/export", {"conversation_id": conv, "format": "json"})["export"]
    assert validate_investigation_export(exp) == []
    return exp["proposals"][n]["decisions"]


# ------------------------------------------------------------------ A1 ownership
def test_a1_access_is_derived_for_the_requesting_tab_without_disclosing_leases(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        mine = new_http(c, "Mine")
        other = new_http(c, "Other")
        out = c.ok("/api/study/list", mine)
        by = {s["title"]: s for s in out["studies"]}
        assert by["Mine"]["access"] == "current_tab" and by["Other"]["access"] == "other_tab"
        anon = c.ok("/api/study/list", {"study_handle": mine["study_handle"], "lease": "x"})
        assert {s["access"] for s in anon["studies"]} == {"other_tab"}
        text = json.dumps(out)
        assert other["lease"] not in text and mine["lease"] not in text
        assert str(tmp_path) not in text and by["Mine"]["time_basis"] == "created"
        # the named example is listed separately, never as a study
        assert out["read_only_sources"] == [
            {"kind": "example", "label": "Wall example", "href": "/?sample=wall"}]
        # returning to one's own study keeps lease, review and scope
        c.ok("/api/study/preview", {**mine, "definition": PLATE})
        back = c.ok("/api/study/reopen", {**mine, "study_key": by["Mine"]["study_key"]})
        assert back["returned"] is True and back["lease"] == mine["lease"]
        assert back["preview"] is not None
    finally:
        stop(server)


def test_a1_transfer_needs_the_current_warning_and_leaves_unsaved_work_behind(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        a = new_http(c)
        c.ok("/api/study/preview", {**a, "definition": PLATE})
        key = c.ok("/api/study/state", a)["study"]["study_key"]
        st, w1 = c.post("/api/study/reopen", {"study_key": key})
        assert st == 409 and w1["unsaved_review"] is True and a["lease"] not in json.dumps(w1)
        st, out = c.post("/api/study/reopen", {"study_key": key, "take_over": True})
        assert st == 409 and out["error_code"] == "study_open_elsewhere"  # no blind transfer
        b = c.ok("/api/study/reopen", {"study_key": key, "take_over": True,
                                       "transfer_token": w1["transfer_token"]})
        assert b["preview"] is None and b["draft"]["definition"] is None
        # a third tab confirming the FIRST warning cannot displace the new owner
        st, out = c.post("/api/study/reopen", {"study_key": key, "take_over": True,
                                               "transfer_token": w1["transfer_token"]})
        assert st == 409 and "changed hands" in out["error"]
        assert c.ok("/api/study/state", {"study_handle": b["study"]["handle"],
                                         "lease": b["lease"]})["lease_valid"] is True
        st, out = c.post("/api/study/preview", {**a, "definition": PLATE})
        assert st == 409 and out["error_code"] == "lease_superseded"
    finally:
        stop(server)


def test_a1_another_process_is_reported_and_never_displaced(tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    ok(call(svc, "close", auth))
    path = next(svc.root.glob("*.tfstudy"))
    proc, pid = hold_writer_in_subprocess(path)
    try:
        (s,) = ok(call(svc, "list", {}))["studies"]
        assert s["access"] == "other_process"
        st, out = call(svc, "reopen", {"study_key": view["study"]["study_key"],
                                       "take_over": True})
        assert st == 409 and out["error_code"] == "study_locked"
        assert "transfer_token" not in out
    finally:
        stop_holder(proc, pid)


# ------------------------------------------------------------------ A2 / A7 automatic preview
def adopt_body(auth: dict[str, str], conv: str, prop: dict[str, Any], seq: int,
               **kw: Any) -> dict[str, Any]:
    return {**auth, "conversation_id": conv, "proposal_id": prop["proposal_id"],
            "draft_seq": seq, **kw}


def test_a2_automatic_preview_changes_nothing_saved_and_names_the_application(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        a = new_http(c)
        conv, (prop,) = ask_plate(c, a)
        v = c.ok("/api/study/adopt", adopt_body(a, conv, prop, 1, auto=True))
        pv = v["preview"]
        assert pv["origin"]["adoption"] == "automatic" and pv["base_revision"] == 0
        right = next(e for e in pv["edges"] if e["edge"] == "right")
        assert right["length_m"] == pytest.approx(0.04) and right["temperature_K"] == 300
        assert right["physical_area_m2"] == pytest.approx(0.0004)
        assert v["study"]["saved_revision"] == 0 and v["study"]["journal_count"] == 0
        assert v["runs"] == [] and pv["definition_changes"] == []
        first = v["timeline"][0]
        assert first["actor"] == "application (automatic)"
        assert first["assistant_proposal"] == prop["proposal_id"]
        ds = decisions(c, conv)
        assert [(d["decision"], d["actor"]) for d in ds] == [
            ("auto_previewed", "application"), ("previewed", "application")]
        # rerender or duplicate delivery: a second automatic adoption is refused
        st, out = c.post("/api/study/adopt", adopt_body(a, conv, prop, 2, auto=True))
        assert st == 409 and out["error_code"] == "auto_preview_refused"
        assert c.ok("/api/study/state", a)["preview"]["proposal_id"] == pv["proposal_id"]
        # a later preview of the same proposal by the owner is the owner's action
        v = c.ok("/api/study/preview", {**a, "definition": pv["definition"], "draft_seq": 5,
                                        "assistant_proposal_id": prop["proposal_id"]})
        assert [t["actor"] for t in v["timeline"]] == ["application (automatic)", "owner"]
    finally:
        stop(server)


def test_a7_reserved_sequence_never_outranks_a_newer_owner_action(tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        a = new_http(c)
        conv, (prop,) = ask_plate(c, a)  # the browser reserved sequence 1 at send
        mine = copy.deepcopy(PLATE)
        mine["width"] = {"value": 130, "unit": "mm"}
        pv = c.ok("/api/study/preview", {**a, "definition": mine, "draft_seq": 2})["preview"]
        st, out = c.post("/api/study/adopt", adopt_body(a, conv, prop, 1, auto=True))
        assert st == 409 and out["error_code"] == "stale_draft"
        # even a wrongly fresh sequence cannot replace an open review automatically
        st, out = c.post("/api/study/adopt", adopt_body(a, conv, prop, 3, auto=True))
        assert st == 409 and out["error_code"] == "auto_preview_refused"
        # an explicit replacement must name the review the owner saw
        st, out = c.post("/api/study/adopt", adopt_body(a, conv, prop, 3,
                                                        expected_review="prop-old"))
        assert st == 409 and out["error_code"] == "review_changed"
        assert c.ok("/api/study/state", a)["preview"]["proposal_id"] == pv["proposal_id"]
        c.ok("/api/study/keep-draft", {**a, "conversation_id": conv,
                                       "proposal_id": prop["proposal_id"]})
        kinds = [d["decision"] for d in decisions(c, conv)]
        assert kinds == ["auto_preview_refused", "auto_preview_refused", "kept_owner_draft"]
        done = c.ok("/api/study/adopt", adopt_body(a, conv, prop, 4,
                                                   expected_review=pv["proposal_id"]))
        assert done["preview"]["origin"]["adoption"] == "owner"
    finally:
        stop(server)


def test_a7_owner_draft_that_outran_an_adoption_is_not_labelled_a_correction(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, make_offline_fixture_transport(), fixture=True)
    try:
        a = new_http(c)
        conv, (prop,) = ask_plate(c, a)
        c.ok("/api/study/adopt", adopt_body(a, conv, prop, 1, auto=True))
        # the owner typed before that reply arrived, so the browser never showed it
        v = c.ok("/api/study/preview", {**a, "definition": plate(k=80), "draft_seq": 2,
                                        "assistant_proposal_id": None})
        assert v["draft"]["assistant"] is None
        assert {o["source"] for o in v["preview"]["origins"].values()} == {"owner"}
        assert decisions(c, conv)[-1]["decision"] == "kept_owner_draft"
    finally:
        stop(server)


def test_a7_competing_proposals_and_clarifications_are_never_selected(tmp_path: Path) -> None:
    other = copy.deepcopy(FIXTURE_PLATE_PROPOSAL)
    other["width"] = {"value": 120, "unit": "mm"}
    clar = "Which one?\n[[thermalfea-intent: clarification]]"
    for script, n in (
            ([tools(tool_call("c1", "propose_plate", FIXTURE_PLATE_PROPOSAL),
                    tool_call("c2", "propose_plate", other)), answer("Two options.")], 2),
            ([tools(tool_call("c1", "propose_plate", FIXTURE_PLATE_PROPOSAL)),
              ({"content": clar}, "stop")], 1)):
        t = RecordingTransport(script)
        server, c = serve(tmp_path / f"case{n}", t)
        try:
            a = new_http(c)
            src = c.ok("/api/study/assistant", a)
            _st, out = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
            d = out["disclosure"]
            conv = c.ok("/api/live/authorize", {
                "snapshot_handle": src["snapshot_handle"], "engineering_consent": {
                    "acknowledged": True, **{k: d[k] for k in d["consent_fields"]}}})
            res = c.ok("/api/live/ask", {"conversation_id": conv["conversation_id"],
                                         "snapshot_handle": src["snapshot_handle"],
                                         "request_id": "q1", "question": REQUEST})
            assert len(res["proposals"]) == n
            st, out = c.post("/api/study/adopt", adopt_body(
                a, conv["conversation_id"], res["proposals"][0], 1, auto=True))
            assert st == 409 and out["error_code"] == "auto_preview_refused", out
            assert c.ok("/api/study/state", a)["preview"] is None
        finally:
            stop(server)


# ------------------------------------------------------------------ review and handoff
def test_definition_changes_compare_in_si_and_show_entered_units() -> None:
    norm, _ = pdef.validate_definition(plate(k=25))
    (one,) = ws.definition_changes(PLATE, norm)
    assert one["label"] == "Conductivity" and one["old"]["value"] == 50
    assert one["new"] == {"value": 25, "unit": "W/(m K)"}
    metres = plate(width={"value": 0.1, "unit": "m"})
    assert ws.definition_changes(PLATE, pdef.validate_definition(metres)[0]) == []
    edges = copy.deepcopy(PLATE)
    edges["edges"][1] = {"edge": "right", "kind": "adiabatic"}
    (e,) = ws.definition_changes(PLATE, pdef.validate_definition(edges)[0])
    assert e["field"] == "edges.right" and e["new"]["kind"] == "adiabatic"
    assert ws.definition_changes(None, norm) == []


def test_a4_external_solve_text_has_no_title_or_path(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = make_service(tmp_path / "studies")
    view = ok(call(svc, "create", {"title": "Plate (a) - b.c"}))
    auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
    assert view["external_solve"]["eligible"] is False
    assert view["external_solve"]["command"] is None
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    v = ok(do_apply(svc, auth, pv, "op-a4-r1"))
    x = v["external_solve"]
    key = view["study"]["study_key"]
    assert x["command"].endswith(f"solve --key '{key}' --revision 1 --authorize")
    assert x["needs_root"] is True and "Plate" not in x["command"]
    assert str(tmp_path) not in json.dumps(v)
    closed = ok(call(svc, "close", auth))
    assert closed["external_solve"]["command"] == x["command"] and v["runs"] == []
    # the verifier resolves the same folder from the variable; nothing runs unauthorized
    monkeypatch.setenv(ws.ROOT_ENV, str(svc.root))
    assert ws.default_studies_root() == svc.root
    assert wv.main(["solve", "--key", key, "--revision", "1"]) == 0
    assert disk(svc, view)["runs"] == {}
    default = ws.WritableStudyService(ws.default_studies_root(env=False), build_lock=None,
                                      snapshot_builder=lambda *a: {})
    dv, _ = opened(default)
    assert dv["external_solve"]["needs_root"] is False


# ------------------------------------------------------------------ A5 / A6 / A8 comparison
def _solved_pair(tmp_path: Path) -> tuple[Any, str, Path]:
    svc = make_service(tmp_path / "studies")
    view = ok(call(svc, "create", {"title": "Compare plate"}))
    key = view["study"]["study_key"]
    for rev, k in ((1, 50), (2, 25)):
        auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
        pv = ok(call(svc, "preview", {**auth, "definition": plate(k=k)}))["preview"]
        ok(do_apply(svc, auth, pv, f"op-pair-r{rev}", rev=rev - 1))
        ok(call(svc, "close", auth))
        path = wv.find_study(svc.root, key, None)
        assert wv.solve(path, rev, authorize=True)["status"] == "complete"
        view = ok(call(svc, "reopen", {"study_key": key}))
    return svc, view, path


def test_a5_a6_a8_stored_comparison_on_real_jobs(tmp_path: Path) -> None:
    svc, view, path = _solved_pair(tmp_path)
    auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
    before = (path / "study.json").read_bytes()
    out = ok(call(svc, "results", auth))
    run = {e["revision"]: e["run_id"] for e in out["runs"]}
    assert (out["baseline"]["revision"], out["comparison"]["revision"]) == (1, 2)
    rows = {r["id"]: r for r in out["rows"]}
    assert rows["k_W_mK"]["delta"] == -25 and out["input_differences"] == ["Conductivity"]
    assert abs(rows["T_center"]["delta"]) < 1e-3
    assert rows["T_center"]["baseline"] == pytest.approx(350, abs=1e-3)
    assert rows["T_center"]["baseline_point_m"] == pytest.approx([0.05, 0.02])
    left, right = rows["Q:Left condition"], rows["Q:Right condition"]
    assert (left["baseline"], left["comparison"]) == pytest.approx((20, 10), abs=1e-3)
    assert left["delta"] == pytest.approx(-10, abs=1e-3)
    assert right["delta"] == pytest.approx(10, abs=1e-3) and right["edge"] == "right"
    assert left["method"] == "stored_reaction" and left["aggregation"] == "whole_load"
    assert not any("top" in r["id"].lower() or "bottom" in r["id"].lower()
                   for r in out["rows"])  # insulation is a condition, not a measured zero
    assert out["baseline"]["insulated"] == ["Bottom", "Top"]
    # every value is the native readback's value, at full precision
    native = {r["revision"]: r for r in wv.read(path)["runs"]}
    assert left["baseline"] == native[1]["reactions"][0]["W"]
    assert out["comparison"]["identity"]["file_run_id"] == native[2]["identity"]["file_run_id"]
    # reversing the selection reverses every sign
    rev = ok(call(svc, "results", {**auth, "baseline": run[2], "comparison": run[1]}))
    for r in rev["rows"]:
        if rows[r["id"]]["delta"] is not None:
            assert r["delta"] == -rows[r["id"]]["delta"], r["id"]
    # reading wrote nothing, and arbitrary paths or foreign identifiers are not accepted
    assert (path / "study.json").read_bytes() == before
    st, bad = call(svc, "results", {**auth, "baseline": "../../x"})
    assert st == 400 and bad["error_code"] == "invalid_run"
    none = ok(call(svc, "results", {**auth, "baseline": "run-nope", "comparison": run[1]}))
    assert none["baseline"]["eligible"] is False and "no run" in none["baseline"]["reasons"][0]
    assert all(r["delta"] is None for r in none["rows"])
    # A8: a real third job on a wider, deeper plate measures different physical quantities
    big = plate(k=25, width={"value": 120, "unit": "mm"}, depth={"value": 20, "unit": "mm"})
    pv = ok(call(svc, "preview", {**auth, "definition": big}))["preview"]
    assert {c["field"] for c in pv["definition_changes"]} == {"width", "depth"}
    ok(do_apply(svc, auth, pv, "op-pair-r3", rev=2))
    ok(call(svc, "close", auth))
    assert wv.solve(path, 3, authorize=True)["status"] == "complete"
    third = wc.results(path)
    assert (third["baseline"]["revision"], third["comparison"]["revision"]) == (2, 3)
    rows = {r["id"]: r for r in third["rows"]}
    assert rows["T_center"]["delta"] is None and "different physical point" in rows[
        "T_center"]["withheld"]
    assert rows["T_center"]["comparison_point_m"] == pytest.approx([0.06, 0.02])
    assert rows["Q:Left condition"]["delta"] is None and "area differs" in rows[
        "Q:Left condition"]["withheld"]
    # k A dT / L = 25 x 0.04 x 0.02 x 100 / 0.12 W, still read from the stored reaction
    assert rows["Q:Left condition"]["comparison"] == pytest.approx(50 / 3, abs=1e-3)
    assert "cannot be attributed" in third["attribution"]
    _damaged_and_partial(path, tmp_path, run)


def _damaged_and_partial(path: Path, tmp_path: Path, run: dict[int, str]) -> None:
    import h5py

    # A8: a damaged field excludes only that run; its binding and completion stay visible
    p = tmp_path / "copy.tfstudy"
    shutil.copytree(path, p, ignore=shutil.ignore_patterns("writer.lock"))
    f = p / "runs" / run[2] / "case.tfea.h5"
    good = f.read_bytes()
    with h5py.File(f, "r") as h:
        info = h["steps/fields/T"].id.get_chunk_info_by_coord((0, 0))
    raw = bytearray(good)
    raw[int(info.byte_offset) + int(info.size) // 2] ^= 0xFF
    f.write_bytes(bytes(raw))
    out = wc.results(p, run[1], run[2])
    bad = out["comparison"]
    assert (bad["binding"], bad["recorded_complete"], bad["eligible"]) == (
        "historical", True, False)
    assert "could not be decoded" in " ".join(bad["reasons"]) and "probe" not in bad
    assert not any(x.startswith("solved Rev") for x in bad["reasons"])
    assert out["baseline"]["eligible"] is True
    assert all(r["comparison"] is None and r["delta"] is None for r in out["rows"])
    auto = wc.results(p)  # the default selection skips it; an explicit one never does
    assert run[2] not in (auto["baseline"]["run_id"], auto["comparison"]["run_id"])
    f.write_bytes(good)
    assert wc.results(p, run[1], run[2])["comparison"]["eligible"] is True
    # a condition that exists in only one case (edited projection of a real readback)
    rec = StudyRecord.open(path)
    a, b = wc.measure(rec, run[1]), wc.measure(rec, run[2])
    single = copy.deepcopy(b)
    single["reactions"] = single["reactions"][:1]
    for part in ("heat_W", "targets"):
        del single["heat"][part]["Right condition"]
    rows = {r["id"]: r for r in wc.compare(a, single)["rows"]}
    assert rows["Q:Right condition"]["comparison"] is None
    assert "only one of the two" in rows["Q:Right condition"]["withheld"]
    assert len(StudyRecord.open(path).data["runs"]) == 3


# ------------------------------------------------------------------ R1 one verdict everywhere
def _damage(f: Path) -> bytes:
    import h5py

    good = f.read_bytes()
    with h5py.File(f, "r") as h:
        info = h["steps/fields/T"].id.get_chunk_info_by_coord((0, 0))
    raw = bytearray(good)
    raw[int(info.byte_offset) + int(info.size) // 2] ^= 0xFF
    f.write_bytes(bytes(raw))
    return good


def test_r1_open_session_reading_carries_one_verdict_for_every_surface(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, view, path = _solved_pair(tmp_path)
    auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
    ok(call(svc, "preview", {**auth, "definition": plate(k=30), "draft_seq": 7}))
    ost = svc._open[auth["study_handle"]]
    draft = (ost.draft_seq, ost.preview["proposal_id"], ost.lease)
    before = (path / "study.json").read_bytes()

    def read(**kw: Any) -> tuple[dict[str, Any], dict[str, Any], dict[int, dict[str, Any]]]:
        out = ok(call(svc, "results", {**auth, **kw}))
        f = out["facts"]
        runs = {r["revision"]: r for r in f["runs"]}
        assert {r["run_id"]: r["solution_available"] for r in f["runs"]} == {
            e["run_id"]: e["eligible"] for e in out["runs"]}
        return out, f, runs

    out, f0, runs = read()
    ids = {n: r["run_id"] for n, r in runs.items()}
    picks = {"baseline": ids[1], "comparison": ids[2]}
    assert f0["model_state"] == "solved" and f0["saved_revision"] == 2
    files = {n: path / "runs" / i / "case.tfea.h5" for n, i in ids.items()}

    good = _damage(files[2])  # the CURRENT run, while the study stays open
    out, f, runs = read(**picks)
    assert f["model_state"] == "evidence_invalid" and f["reading"] > f0["reading"]
    assert (runs[2]["binding"], runs[2]["lifecycle"], runs[2]["evidence"]) == (
        "current", "complete", "invalid")
    assert runs[1]["solution_available"] and out["baseline"]["eligible"]
    assert out["comparison"]["run_id"] == ids[2] and not out["comparison"]["eligible"]
    assert all(r["comparison"] is None and r["delta"] is None for r in out["rows"])
    assert f["external_solve"]["command"] is None
    assert "failed verification" in f["external_solve"]["reason"]
    assert [r["runs"] for r in f["revisions"]] == [[ids[1]], []]
    # the study view agrees with the reading, and is stamped as newer
    v = ok(call(svc, "state", auth))
    assert v["study"]["model_state"] == "evidence_invalid" and v["reading"] > f["reading"]

    files[2].write_bytes(good)
    assert read(**picks)[1]["model_state"] == "solved"
    good = _damage(files[1])  # inverse: only the historical run is unusable
    out, f, runs = read(**picks)
    assert f["model_state"] == "solved" and not runs[1]["solution_available"]
    assert not out["baseline"]["eligible"] and out["comparison"]["eligible"]
    files[1].write_bytes(good)

    # a full readback that fails after the shared check passed withdraws the run everywhere
    real = wv.read_one
    monkeypatch.setattr(wv, "read_one", lambda rec, src: {
        **real(rec, src), **({"verified": False, "error": "injected readback failure"}
                             if src["run_id"] == ids[2] else {})})
    out, f, runs = read(**picks)
    assert f["model_state"] == "evidence_invalid"
    assert runs[2]["evidence_problems"] == ["injected readback failure"]
    monkeypatch.setattr(wv, "read_one", real)

    # a file that keeps changing during the reading is refused, never given two verdicts
    monkeypatch.setattr(wc, "results", lambda p, **kw: {
        "saved_revision": 2, "baseline": None, "comparison": None,
        "runs": [{"run_id": i, "eligible": False} for i in ids.values()]})
    st, bad = call(svc, "results", auth)
    assert st == 409 and bad["error_code"] == "results_changing" and "facts" not in bad
    monkeypatch.undo()

    # reading saved nothing and left the owner's draft, review, sequence and lease alone
    assert (path / "study.json").read_bytes() == before
    assert (ost.draft_seq, ost.preview["proposal_id"], ost.lease) == draft

    # another valid run of the same revision still solves it
    shutil.copytree(path / "runs" / ids[2], path / "runs" / "run-same-rev")
    with ost.study.record.update() as d:
        d["runs"]["run-same-rev"] = {**d["runs"][ids[2]], "run_id": "run-same-rev"}
    _damage(files[2])
    out = ok(call(svc, "results", {**auth, **picks}))
    assert out["comparison"]["eligible"] is False  # the chosen run is not substituted
    assert out["facts"]["model_state"] == "solved"
    assert out["facts"]["external_solve"]["command"] is None
    ok(call(svc, "close", auth))
