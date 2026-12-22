"""3A.1: trust the reviewed plate (C1-C4 at service level, disposable studies, offline).

Fresh exact review (C1), one writer across processes and tabs (C2), recoverable saving and
idempotent retries (C3) and revision-correct run identity on small record fixtures (C4).
The two real native jobs are in ``test_workbench_3a_numerical.py``. Races are forced with
seams and file barriers, never with timing alone.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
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

from thermalfea.study import run_identity
from thermalfea.study import workbench_verify as wv
from thermalfea.study.record import StudyRecord, WriterLock


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def counts(data: dict[str, Any]) -> dict[str, int]:
    return {"approvals": len(data["approvals"]), "journal": len(data["journal"]),
            "revisions": len(data["revisions"]), "runs": len(data["runs"])}


# ---------------------------------------------------------------------------- C1
def test_c1_older_draft_never_replaces_newer_review_and_apply_needs_the_exact_review(
        tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    wide = plate(width={"value": 120, "unit": "mm"})
    # the newer edit (seq 2, 120 mm) is reviewed first; the older 100 mm request arrives late
    v120 = ok(call(svc, "preview", {**auth, "definition": wide, "draft_seq": 2}))
    pv120 = v120["preview"]
    status, body = call(svc, "preview", {**auth, "definition": PLATE, "draft_seq": 1})
    assert status == 409 and body["error_code"] == "stale_draft"
    state = ok(call(svc, "state", auth))
    assert state["preview"]["proposal_id"] == pv120["proposal_id"]
    assert state["preview"]["definition"]["width"] == {"value": 120, "unit": "mm"}
    # restore 100 mm explicitly: a fresh review; the 120 mm review is superseded
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE, "draft_seq": 3}))["preview"]
    before = counts(disk(svc, view))
    assert before == {"approvals": 0, "journal": 0, "revisions": 0, "runs": 0}
    # obsolete review ID
    status, body = call(svc, "apply", {**auth, "proposal_id": pv120["proposal_id"],
                                       "expected_revision": 0,
                                       "candidate_hash": pv120["candidate_hash"],
                                       "operation_id": "op-c1-obsolete"})
    assert status == 409 and body["error_code"] == "proposal_superseded"
    # mismatched candidate hash, then a mismatched displayed definition
    status, body = do_apply(svc, auth, pv, "op-c1-cand", digest="0" * 20)
    assert status == 409 and body["error_code"] == "candidate_mismatch"
    status, body = call(svc, "apply", {**auth, "proposal_id": pv["proposal_id"],
                                       "expected_revision": 0,
                                       "candidate_hash": pv["candidate_hash"],
                                       "definition": wide, "operation_id": "op-c1-def"})
    assert status == 409 and body["error_code"] == "candidate_mismatch"
    assert counts(disk(svc, view)) == before  # no approval, journal, revision or job
    # the latest valid review, with the displayed definition, saves exactly once
    done = ok(call(svc, "apply", {**auth, "proposal_id": pv["proposal_id"],
                                  "expected_revision": 0, "candidate_hash": pv["candidate_hash"],
                                  "definition": PLATE, "operation_id": "op-c1-good"}))
    assert done["revision"] == 1
    assert counts(disk(svc, view)) == {"approvals": 1, "journal": 1, "revisions": 1, "runs": 0}
    # the sequence is per lease and keeps rising after a save: an old request stays stale
    status, body = call(svc, "preview", {**auth, "definition": PLATE, "draft_seq": 3})
    assert status == 409 and body["error_code"] == "stale_draft"


def test_c1_discard_and_editing_leave_baseline_journal_approvals_and_jobs_unchanged(
        tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    for i, w in enumerate((100, 120, 100), start=1):
        ok(call(svc, "preview", {**auth, "definition": plate(width={"value": w, "unit": "mm"}),
                                 "draft_seq": i}))
    incomplete = plate()
    incomplete.pop("depth")
    out = ok(call(svc, "preview", {**auth, "definition": incomplete, "draft_seq": 4}))
    assert out["ok"] is False and out["preview"] is None  # invalid draft: no actionable review
    ok(call(svc, "discard", {**auth, "proposal_id": None}))
    data = disk(svc, view)
    assert counts(data) == {"approvals": 0, "journal": 0, "revisions": 0, "runs": 0}
    assert data["baseline"]["model_hash"] == disk(svc, view)["baseline"]["model_hash"]


# ---------------------------------------------------------------------------- C2
RACE_SCRIPT = (
    "import os, sys, time\n"
    "from pathlib import Path\n"
    "from thermalfea.study.record import WriterLock\n"
    "go = Path(sys.argv[2])\n"
    "print('ready', flush=True)\n"
    "while not go.exists():\n"
    "    time.sleep(0.001)\n"
    "lock = WriterLock.try_acquire(sys.argv[1], 'racer-' + sys.argv[3])\n"
    "print('held' if lock else 'busy', flush=True)\n"
    "sys.stdin.readline()\n")


def test_c2_writer_claim_is_exclusive_between_independent_processes(tmp_path: Path) -> None:
    rec = StudyRecord.create(tmp_path / "race", "race")
    for trial in range(8):
        go = tmp_path / f"go-{trial}"
        procs = [subprocess.Popen([sys.executable, "-c", RACE_SCRIPT, str(rec.root), str(go),
                                   str(i)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True) for i in range(2)]
        try:
            for p in procs:
                assert p.stdout is not None and p.stdout.readline().strip() == "ready"
            go.write_text("go")  # barrier: both contenders claim at once
            results = sorted(p.stdout.readline().strip() for p in procs if p.stdout)
            assert results == ["busy", "held"], (trial, results)
            assert WriterLock.holder_info(rec.root)["holder"].startswith("racer-")
        finally:
            for p in procs:
                assert p.stdin is not None
                p.stdin.write("\n")
                p.stdin.flush()
                p.wait(timeout=30)
        assert WriterLock.holder_info(rec.root) is None  # released on exit


def _saved_study_with_pending_job(tmp_path: Path) -> tuple[Any, dict[str, Any], Path]:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    ok(do_apply(svc, auth, pv, "op-c2-r1"))
    ok(call(svc, "close", auth))
    path = next(svc.root.glob("*.tfstudy"))
    rec = StudyRecord.open(path)
    with rec.update() as d:  # a job that reconnection would settle as interrupted
        d["runs"]["run-pending1"] = {"run_id": "run-pending1", "label": "pending", "variant": None,
                                     "revision": 1, "state": "running", "pid": 2_000_000_000,
                                     "submitted": 0.0, "wall_time_s": 60.0, "results": None}
    return svc, view, path


def test_c2_losing_editor_and_cli_never_reconnect_or_write(tmp_path: Path) -> None:
    svc, view, path = _saved_study_with_pending_job(tmp_path)
    key = view["study"]["study_key"]
    before = (path / "study.json").read_bytes()
    holder, pid = hold_writer_in_subprocess(path)
    try:
        status, body = call(svc, "reopen", {"study_key": key})
        assert status == 409 and body["error_code"] == "study_locked" and body["writer_pid"] == pid
        with pytest.raises(wv.ModelError, match="writer lock"):
            wv.solve(path, 1, authorize=True)
        report = wv.read(path)  # pure inspection still works without the writer
        assert report["saved_revision"] == 1 and report["jobs_after"] == 1
        assert (path / "study.json").read_bytes() == before  # holder state untouched
        assert StudyRecord.open(path).data["runs"]["run-pending1"]["state"] == "running"
    finally:
        stop_holder(holder, pid)
    # the dead owner's claim is released by the OS; the next owner reconnects safely
    view2 = ok(call(svc, "reopen", {"study_key": key}))
    assert StudyRecord.open(path).data["runs"]["run-pending1"]["state"] == "interrupted"
    ok(call(svc, "close", {"study_handle": view2["study"]["handle"], "lease": view2["lease"]}))


def test_c2_stale_tab_cannot_mutate_after_takeover_between_lookup_and_mutation(
        tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth_a = opened(svc)
    key = view["study"]["study_key"]
    pv = ok(call(svc, "preview", {**auth_a, "definition": PLATE}))["preview"]
    taken: dict[str, Any] = {}

    def takeover_once(_ost: Any, body: dict[str, Any]) -> None:
        if body.get("lease") == auth_a["lease"] and "b" not in taken:
            taken["b"] = ok(call(svc, "reopen", {"study_key": key, "take_over": True}))

    svc.lookup_hook = takeover_once
    for route, extra in (("discard", {"proposal_id": pv["proposal_id"]}),
                         ("apply", {"proposal_id": pv["proposal_id"], "expected_revision": 0,
                                    "candidate_hash": pv["candidate_hash"],
                                    "operation_id": "op-c2-stale-a"}),
                         ("close", {}), ("preview", {"definition": PLATE}),
                         ("reconcile", {}), ("assistant", {})):
        status, body = call(svc, route, {**auth_a, **extra})
        assert status == 409 and body["error_code"] == "lease_superseded", (route, body)
    svc.lookup_hook = None
    b = taken["b"]
    auth_b = {"study_handle": b["study"]["handle"], "lease": b["lease"]}
    data = disk(svc, view)
    # 3A.2: A's unsaved review ended with the transfer (never discarded or saved by A)
    assert data["proposals"][pv["proposal_id"]]["status"] == "superseded"
    assert b["preview"] is None and counts(data)["approvals"] == 0
    pb = ok(call(svc, "preview", {**auth_b, "definition": PLATE}))["preview"]
    for route in ("discard", "apply"):  # A cannot touch B's own review either
        status, body = call(svc, route, {**auth_a, "proposal_id": pb["proposal_id"],
                                         "expected_revision": 0, "operation_id": "op-c2-late",
                                         "candidate_hash": pb["candidate_hash"]})
        assert status == 409 and body["error_code"] == "lease_superseded"
    done = ok(do_apply(svc, auth_b, pb, "op-c2-b-saves"))
    assert done["revision"] == 1
    assert svc.study_identity(auth_b["study_handle"]) is not None  # A did not close B


# ---------------------------------------------------------------------------- C3
def test_c3_lost_apply_response_retry_returns_the_recorded_outcome_once(tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    body = {**auth, "proposal_id": pv["proposal_id"], "expected_revision": 0,
            "candidate_hash": pv["candidate_hash"], "definition": PLATE,
            "operation_id": "op-c3-lost-1"}
    first = ok(call(svc, "apply", body))  # persisted; imagine the response was lost
    again = ok(call(svc, "apply", copy.deepcopy(body)))
    assert again["replayed"] is True and again["revision"] == first["revision"] == 1
    assert again["approval_id"] == first["approval_id"]
    assert counts(disk(svc, view)) == {"approvals": 1, "journal": 1, "revisions": 1, "runs": 0}
    # the same key with a different payload is refused, not silently overwritten
    status, out = call(svc, "apply", {**body, "candidate_hash": "1" * 20})
    assert status == 409 and out["error_code"] == "operation_key_reuse"


def test_c3_failed_save_retires_its_approval_and_a_fresh_review_saves_once(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from thermalfea.study import record as recmod

    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    orig = recmod._atomic_write_text

    def boom(path: Path, text: str) -> None:
        if path.name == "study.json" and '"applied"' in text:
            raise OSError("injected")
        orig(path, text)

    monkeypatch.setattr(recmod, "_atomic_write_text", boom)
    status, body = do_apply(svc, auth, pv, "op-c3-fail")
    monkeypatch.undo()
    assert status == 500 and body["error_code"] == "save_failed"
    data = disk(svc, view)
    appr = [a for a in data["approvals"] if a["proposal_id"] == pv["proposal_id"]]
    assert all(a["used"] and a.get("invalidated") == "save_failed" for a in appr)
    state = ok(call(svc, "state", auth))
    assert state["study"]["saved_revision"] == 0 and state["study"]["journal_count"] == 0
    status, body = do_apply(svc, auth, pv, "op-c3-reuse")  # the failed authority is retired
    assert status == 409
    pv2 = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    assert ok(do_apply(svc, auth, pv2, "op-c3-fresh"))["revision"] == 1
    assert counts(disk(svc, view))["journal"] == 1


# ---------------------------------------------------------------------------- C4
def _three_saved_revisions(tmp_path: Path) -> tuple[Any, dict[str, Any], Path]:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    rev = 0
    for k in (50, 25, 50):
        pv = ok(call(svc, "preview", {**auth, "definition": plate(k=k)}))["preview"]
        rev = ok(do_apply(svc, auth, pv, f"op-c4-r{rev + 1}", rev=rev))["revision"]
    ok(call(svc, "close", auth))
    return svc, view, next(svc.root.glob("*.tfstudy"))


def test_c4_run_identity_rule_on_small_fixtures(tmp_path: Path) -> None:
    svc, view, path = _three_saved_revisions(tmp_path)
    rec = StudyRecord.open(path)
    revs = run_identity.baseline_revisions(rec.data)
    phys = {n: run_identity.revision_physical(rec.data, n) for n in revs}
    assert phys[1] == phys[3] != phys[2]  # r3 restores r1's physics
    (path / "runs" / "run-r1ok").mkdir(parents=True)
    (path / "runs" / "run-r1ok" / "case.tfea.h5").write_bytes(b"stub")
    (path / "runs" / "run-r3ok").mkdir(parents=True)
    (path / "runs" / "run-r3ok" / "case.tfea.h5").write_bytes(b"stub")

    def run(rid: str, **kw: Any) -> dict[str, Any]:
        base = {"run_id": rid, "variant": None, "state": "complete", "results": "case.tfea.h5",
                "results_run_id": f"res-{rid}", "submitted": 0.0}
        return {**base, **kw}

    fixtures = {
        "run-r1ok": run("run-r1ok", revision=1, case_hash=revs[1]["model_hash"],
                        basis_physical=phys[1]),
        "run-legacy": run("run-legacy", case_hash=revs[1]["model_hash"],
                          basis_physical=phys[3]),  # no revision: matches physics only
        "run-variant": run("run-variant", revision=3, variant="v1",
                           case_hash=revs[3]["model_hash"], basis_physical=phys[3]),
        "run-failed": run("run-failed", revision=3, state="failed", results=None,
                          case_hash=revs[3]["model_hash"], basis_physical=phys[3]),
        "run-queued": run("run-queued", revision=3, state="queued", results=None,
                          case_hash=revs[3]["model_hash"], basis_physical=phys[3]),
        "run-noresults": run("run-noresults", revision=3, results="missing.h5",
                             case_hash=revs[3]["model_hash"], basis_physical=phys[3]),
        "run-badcase": run("run-badcase", revision=3, case_hash=revs[1]["model_hash"] + "x",
                           basis_physical=phys[3]),
        "run-badrev": run("run-badrev", revision=9, case_hash=revs[1]["model_hash"],
                          basis_physical=phys[1]),
    }
    got = {rid: run_identity.classify_run(rec.data, r, record=rec)
           for rid, r in fixtures.items()}
    assert {k: v["binding"] for k, v in got.items()} == {
        "run-r1ok": "historical", "run-legacy": "unbound", "run-variant": "variant",
        "run-failed": "current", "run-queued": "current", "run-noresults": "current",
        "run-badcase": "conflict", "run-badrev": "conflict"}
    assert [k for k, v in got.items() if v["solves_current"]] == []  # no false solved claim
    # 3A.1 correction (C4): stub bytes are a cheap METADATA fixture, never a validated success
    assert got["run-r1ok"]["solution_available"] is False
    assert got["run-r1ok"]["evidence"] == "invalid" and got["run-r1ok"]["recorded_complete"]
    assert got["run-noresults"]["evidence"] == "unavailable"
    assert got["run-queued"]["evidence"] == "not_applicable"
    assert "insufficient identity" in got["run-legacy"]["reasons"][0]
    # metadata-only (no record): "recorded complete, verification pending", never solved
    meta = run_identity.classify_run(rec.data, fixtures["run-r1ok"])
    assert meta["evidence"] == "pending" and meta["solution_available"] is False
    assert "verification pending" in " ".join(meta["reasons"])
    # identity values must be present: a revision without case hash or basis is unbound
    thin = run_identity.classify_run(rec.data, run("run-thin", revision=3), record=rec)
    assert thin["binding"] == "unbound" and not thin["solves_current"]
    # the editor and the CLI agree; reading never repairs, relinks or starts a job
    with rec.update() as d:
        d["runs"].update(copy.deepcopy(fixtures))
    before = (path / "study.json").read_bytes()
    report = wv.read(path)
    assert report["saved_revision"] == 3 and report["saved_revision_solved"] is False
    assert {r["run_id"]: r["binding"] for r in report["runs"]} == {
        k: v["binding"] for k, v in got.items()}
    assert (path / "study.json").read_bytes() == before
    v = ok(call(svc, "reopen", {"study_key": view["study"]["study_key"]}))
    assert v["study"]["model_state"] != "solved"
    assert {r["run_id"]: r["binding"] for r in v["runs"]} == {
        k: b["binding"] for k, b in got.items()}
    # a metadata-only "complete" current run with stub results is shown, never solved
    # (validated success and corrupted evidence use real jobs: test_workbench_3a_numerical)
    with svc._open[v["study"]["handle"]].study.record.update() as d:
        d["runs"]["run-r3ok"] = run("run-r3ok", revision=3, case_hash=revs[3]["model_hash"],
                                    basis_physical=phys[3])
    st = ok(call(svc, "state", {"study_handle": v["study"]["handle"]}))
    assert st["study"]["model_state"] == "evidence_invalid"
    r3ok = next(r for r in st["runs"] if r["run_id"] == "run-r3ok")
    assert (r3ok["binding"], r3ok["lifecycle"], r3ok["evidence"]) == (
        "current", "complete", "invalid")
    ok(call(svc, "close", {"study_handle": v["study"]["handle"], "lease": v["lease"]}))


def test_c4_stale_or_repeat_cli_submission_never_starts_a_job(tmp_path: Path) -> None:
    svc, view, path = _three_saved_revisions(tmp_path)
    with pytest.raises(wv.ModelError, match="no longer the saved baseline"):
        wv.solve(path, 2, authorize=True)  # r2 is historical and unsolved
    with pytest.raises(wv.ModelError, match="no saved revision r7"):
        wv.solve(path, 7, authorize=True)
    rec = StudyRecord.open(path)
    rev3 = run_identity.baseline_revisions(rec.data)[3]
    with rec.update() as d:  # an already submitted job for r3
        d["runs"]["run-q3"] = {"run_id": "run-q3", "variant": None, "revision": 3,
                               "state": "queued", "case_hash": rev3["model_hash"],
                               "basis_physical": d["baseline"]["physical"], "submitted": 0.0,
                               "wall_time_s": 60.0, "results": None}
    out = wv.solve(path, 3, authorize=True)
    assert out["status"] == "in_progress" and out["run_id"] == "run-q3"
    assert list(StudyRecord.open(path).data["runs"]) == ["run-q3"]
    plan = wv.solve(path, 3, authorize=False)  # no authorization: zero jobs
    assert plan["status"] == "not_authorized"
    assert len(StudyRecord.open(path).data["runs"]) == 1


def test_c4_read_only_projection_uses_the_same_rule(tmp_path: Path) -> None:
    from thermalfea.model.serialize import from_json, to_json
    from thermalfea.study.workbench import _study_state

    svc, _view, path = _three_saved_revisions(tmp_path)
    rec = StudyRecord.open(path)
    revs = run_identity.baseline_revisions(rec.data)
    with rec.update() as d:
        d["runs"]["run-r1"] = {"run_id": "run-r1", "variant": None, "revision": 1,
                               "state": "complete", "case_hash": revs[1]["model_hash"],
                               "basis_physical": run_identity.revision_physical(d, 1),
                               "results": "case.tfea.h5", "results_run_id": "res-1",
                               "submitted": 0.0}
    model = from_json(rec.get_model(rec.data["baseline"]["model_hash"]))
    data = StudyRecord.open(path).data
    out = _study_state(model, data, to_json(model), 3, [], {})
    (r1,) = out["runs"]
    # physics equal r3's, but the run solved r1: historical in the read-only view too
    assert run_identity.revision_physical(data, 1) == data["baseline"]["physical"]
    assert r1["current"] is False and r1["binding"] == "historical"
    assert out["current_runs"] == []


def test_writer_lock_wrapper_keeps_other_clients_semantics(tmp_path: Path) -> None:
    rec = StudyRecord.create(tmp_path / "w", "w")
    assert rec.acquire_writer("desktop-1") and rec.acquire_writer("desktop-1")
    other = StudyRecord.open(rec.root)
    assert other.acquire_writer("mcp-2") is False  # another handle, same process
    assert other.writer()["holder"] == "desktop-1"
    other.release_writer("mcp-2")  # not the owner: no effect
    assert rec.writer() is not None
    rec.release_writer("desktop-1")
    assert other.writer() is None and other.acquire_writer("mcp-2")
    other.release_writer("mcp-2")
    t0 = time.perf_counter()
    assert json.loads(json.dumps(WriterLock.holder_info(rec.root))) is None
    assert time.perf_counter() - t0 < 5
