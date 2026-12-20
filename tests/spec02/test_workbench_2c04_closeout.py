"""Offline proofs for the separate 2C.0.4 closeout (WB-36 to WB-39).

WB-35, WB-40 and WB-41 are browser behaviors; their pure helpers are covered in
``test_workbench_2c03.mjs`` and the rendering is checked in a real browser pass.
Nothing here contacts OpenRouter, validates a key or spends money.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from test_workbench_runner import ANSWER, Env, _prompts2
from workbench_fakes import MODEL, RecordingTransport, make_controller

from thermalfea.study import workbench_export
from thermalfea.study.workbench_runner import Slot, _slot_counts


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def _finished_run(tmp_path: Path, *, fixture: bool = False) -> tuple[Env, dict[str, Any]]:
    t = RecordingTransport(default=ANSWER)
    env = Env(tmp_path, t, fixture=fixture)
    suite = env.suite(_prompts2())
    profiles = [{"kind": "active"}] if fixture else [env.profile("A", MODEL)]
    _st, res = env.plan(suite, profiles)
    return env, env.run(res["plan"])


@pytest.mark.parametrize("bad", [None, "", "   ", 42, ["run-1"], "run-zz", "run-00000000"])
def test_wb36_explicit_run_ids_for_stop_record_events_download(
    tmp_path: Path, bad: Any
) -> None:
    env, run = _finished_run(tmp_path)
    body: dict[str, Any] = {} if bad is None else {"run_id": bad}
    st, payload = env.svc.stop(body)
    assert st == 404 and payload["error_code"] == "run_not_found"
    st, payload = env.svc.record({**body, "slot": 1})
    assert st == 404 and payload["error_code"] == "run_not_found"
    st, payload = env.svc.run_events({**body, "request_id": run["slots"][0]["request_id"]})
    assert st == 404 and payload["error_code"] == "run_not_found"
    st, _data, name = env.svc.download(body)
    assert st == 404 and name == ""
    # The latest run was not touched, and status alone still recovers it.
    _st, latest = env.svc.status({})
    assert latest["run"]["run_id"] == run["run_id"]
    assert latest["run"]["stop_requested"] is False
    # The explicit, valid ID works for every route.
    assert env.svc.record({"run_id": run["run_id"], "slot": 1})[0] == 200
    assert env.svc.download({"run_id": run["run_id"]})[0] == 200


def test_wb37_disjoint_categories_without_double_counting() -> None:
    slots = []
    for i in range(28):
        s = Slot(index=i + 1, profile_index=1, repetition=1, prompt_index=1, prompt_id="P",
                 conversation_key="c")
        s.outcome = "completed"
        s.status = "clarification_needed" if i < 4 else "answer_ready"
        slots.append(s)
    c = _slot_counts(slots)
    assert (c["answers"], c["clarifications"], c["processed"]) == (24, 4, 28)
    assert c["completed"] == 28  # underlying outcome semantics unchanged
    assert c["answers"] + c["clarifications"] + c["incomplete"] == c["processed"]
    extra = Slot(index=29, profile_index=1, repetition=1, prompt_index=1, prompt_id="P",
                 conversation_key="c")
    extra.outcome = "interrupted"
    extra.status = "stopped"
    c2 = _slot_counts([*slots, extra, Slot(index=30, profile_index=1, repetition=1,
                                           prompt_index=1, prompt_id="P",
                                           conversation_key="c")])
    assert (c2["processed"], c2["incomplete"], c2["unattempted"], c2["planned"]) == (29, 1, 1, 30)


def test_wb38_simulated_invocations_identified_at_record_level(tmp_path: Path) -> None:
    env, run = _finished_run(tmp_path, fixture=True)
    st, rec = env.svc.record({"run_id": run["run_id"], "slot": 1})
    assert st == 200 and rec["run_id"] == run["run_id"] and rec["slot"]["index"] == 1
    invs = rec["record"]["question"]["invocations"]
    assert invs and all(i["execution_mode"] == "simulated" for i in invs)
    assert all(i["executor"] == "offline_fixture" and i["usage_basis"] == "synthetic"
               for i in invs)
    exe = rec["record"]["execution"]
    assert exe["simulated"] is True and exe["basis"] == "invocation_records"
    assert exe["selected_profile"]["model"]  # the profile is named separately

    # Legacy record without the invocation fields stays readable and falls back explicitly.
    from thermalfea.study.workbench_runner import _record_execution

    r = env.svc._runs[run["run_id"]]
    legacy_q = {"invocations": [{"invocation_index": 1}]}
    legacy = _record_execution(r, rec["slot"], legacy_q)
    assert legacy["simulated"] is True and legacy["basis"].startswith("run_plan")


def test_wb38_live_controller_marks_live_invocations(tmp_path: Path) -> None:
    # 2C.2A.2 (WB-44): an unmarked injected recording transport is no longer credited as
    # live OpenRouter; it is classified "unknown" (not simulated, not verified live).
    env, run = _finished_run(tmp_path)
    _st, rec = env.svc.record({"run_id": run["run_id"], "slot": 1})
    invs = rec["record"]["question"]["invocations"]
    assert all(i["execution_mode"] == "unknown" and i["executor"] == "unknown"
               and i["execution_path"] == "unknown" for i in invs)
    assert rec["record"]["execution"]["simulated"] is False
    assert rec["record"]["execution"]["execution_path"] == "unknown"


def test_wb39_revision_from_checkout_not_launch_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = workbench_export._git_metadata()
    monkeypatch.chdir(tmp_path)
    assert workbench_export._git_metadata() == base
    sha, _dirty = base
    if sha is not None:
        assert len(sha) == 40 and all(ch in "0123456789abcdef" for ch in sha)


def test_wb39_missing_git_or_foreign_folder_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_git(*_a: Any, **_k: Any) -> str:
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "check_output", no_git)
    assert workbench_export._git_metadata() == (None, None)
    monkeypatch.undo()
    # A folder with a stray .git entry that is not a checkout yields unknown, not a SHA.
    fake = tmp_path / "fake"
    (fake / ".git").mkdir(parents=True)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    assert workbench_export._git_metadata(fake) == (None, None)
    # The export records unknown explicitly and contains no path.
    monkeypatch.setattr(workbench_export, "_git_metadata", lambda: (None, None))
    ctrl, _cache, handle = make_controller(tmp_path / "e", RecordingTransport(default=ANSWER))
    st, auth = ctrl.authorize(handle)
    assert st == 200
    st, _r = ctrl.ask(conversation_id=auth["conversation_id"], snapshot_handle=handle,
                      request_id="q1", question="Heat rate?")
    assert st == 200
    doc = ctrl.export_investigation()[1]["export"]
    assert doc["export"]["git_sha"] is None
    assert any(a.get("path") == "export.git_sha" for a in doc["availability"])
    assert str(tmp_path) not in str(doc["export"])
