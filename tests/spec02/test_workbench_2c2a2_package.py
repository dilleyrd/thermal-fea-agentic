"""2C.2A.2 Check 1 (WB-46): execution end and package readiness are separate states.

A barrier holds ``RunnerService._finalize`` after the execution state is final and before
anything is published, reproducing the baseline race in which status reported
``terminal=true`` with a pending package. Offline only: recording transports, temporary
stores and output roots; no real model calls.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest
from test_workbench_runner import ANSWER, Env
from workbench_fakes import MODEL, MODEL_B, RecordingTransport, provider_body

from thermalfea.study import workbench_runner
from thermalfea.study.workbench_export import validate_investigation_export

VECTORS = json.loads(
    (Path(__file__).parent / "golden" / "regression_cases_2c2a2.json").read_text(encoding="utf-8")
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


class Barrier:
    """Holds packaging until released; records that packaging was entered."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, run: Any) -> None:
        self.entered.set()
        assert self.release.wait(10.0), "barrier never released"


_SEQ = iter(range(1, 10_000))


def _start(env: Env, n: int = 2, **plan_kw: Any) -> tuple[str, dict[str, Any]]:
    seq = next(_SEQ)
    suite = env.suite([{"id": f"P{i}", "text": f"Literal prompt {i}.", "references": []}
                       for i in range(1, n + 1)], suite_id=f"t-suite-{seq}")
    st, res = env.plan(suite, [env.profile(f"A{seq}", MODEL)], **plan_kw)
    assert st == 200, res
    plan = res["plan"]
    st, res = env.svc.start({"plan_id": plan["plan_id"],
                             "plan_fingerprint": plan["plan_fingerprint"]})
    assert st == 200, res
    return res["run"]["run_id"], plan


def _join(env: Env, run_id: str) -> None:
    run = env.svc._runs[run_id]  # noqa: SLF001 - test joins the worker thread
    run.thread.join(10.0)
    assert not run.thread.is_alive()


# ---------------------------------------------------------------------------
# Barrier: pending package is never terminal
# ---------------------------------------------------------------------------


def test_wb46_pending_package_is_not_terminal_until_published(tmp_path: Path) -> None:
    env = Env(tmp_path, RecordingTransport(default=ANSWER))
    gate = Barrier()
    env.svc.finalize_hook = gate
    run_id, _plan = _start(env)
    assert gate.entered.wait(10.0)

    # Execution is complete; packaging is held.
    st, first = env.svc.status({"run_id": run_id})
    assert st == 200
    assert first["run"]["state"] == "completed"
    assert first["execution_terminal"] is True
    assert first["package_status"] == "pending"
    assert first["terminal"] is False  # the baseline returned True here
    assert first["run"]["execution_ended"] is True
    assert first["run"]["results"]["totals"]  # results are already available

    # Repeat with the same token: unchanged, still not terminal.
    st, again = env.svc.status({"run_id": run_id, "since_token": first["state_token"]})
    assert again["unchanged"] is True and again["terminal"] is False
    assert again["package_status"] == "pending"

    # Refresh while pending (no run ID: reattach to the latest run) agrees.
    _, reattach = env.svc.status({})
    assert reattach["run"]["run_id"] == run_id and reattach["terminal"] is False

    # Direct download during pending is a controlled refusal, never a partial archive.
    st, data, name = env.svc.download({"run_id": run_id})
    assert st == 409 and data["error_code"] == "package_pending" and name == ""

    gate.release.set()
    _join(env, run_id)

    # The original page's next poll with its old token sees a change and finishes.
    st, final = env.svc.status({"run_id": run_id, "since_token": first["state_token"]})
    assert final["unchanged"] is False
    assert final["state_token"] != first["state_token"]
    assert final["terminal"] is True and final["package_status"] == "complete"
    assert final["run"]["package"]["files"]
    st, data, name = env.svc.download({"run_id": run_id})
    assert st == 200 and name == f"thermalfea-{run_id}.zip"


def test_wb46_stale_poll_of_previous_run_reports_that_run(tmp_path: Path) -> None:
    env = Env(tmp_path, RecordingTransport(default=ANSWER))
    old_id, _ = _start(env, n=1)
    env.wait(old_id)
    gate = Barrier()
    env.svc.finalize_hook = gate
    new_id, _ = _start(env, n=1)
    assert gate.entered.wait(10.0)
    _, old = env.svc.status({"run_id": old_id})
    _, new = env.svc.status({"run_id": new_id})
    assert old["run"]["run_id"] == old_id and old["terminal"] is True
    assert new["run"]["run_id"] == new_id and new["terminal"] is False
    gate.release.set()
    _join(env, new_id)


def test_wb46_stopped_run_ends_event_polling_while_package_polling_continues(
    tmp_path: Path,
) -> None:
    held = threading.Event()
    go = threading.Event()

    def slow(req: dict[str, Any]) -> Any:
        held.set()
        go.wait(10.0)
        return ANSWER

    env = Env(tmp_path, RecordingTransport(default=slow))
    gate = Barrier()
    env.svc.finalize_hook = gate
    run_id, _ = _start(env, n=3)
    assert held.wait(10.0)
    _, mid = env.svc.status({"run_id": run_id})
    rid = mid["run"]["current"]["request_id"]
    env.svc.stop({"run_id": run_id})
    go.set()
    assert gate.entered.wait(10.0)
    _, st = env.svc.status({"run_id": run_id})
    assert st["run"]["state"] == "stopped" and st["terminal"] is False
    code, ev = env.svc.run_events({"run_id": run_id, "request_id": rid})
    assert code == 200 and ev["terminal"] is True  # event polling for the question ends
    gate.release.set()
    _join(env, run_id)
    _, done = env.svc.status({"run_id": run_id})
    assert done["terminal"] is True and done["package_status"] == "complete"
    # Stop billing: only the one held call was ever dispatched.
    assert len(env.transport.bodies) == 1


def test_wb46_retention_never_deletes_a_finalizing_run(tmp_path: Path) -> None:
    env = Env(tmp_path, RecordingTransport(default=ANSWER))
    env.svc._retention = 1  # noqa: SLF001 - keep only the newest folder
    gate = Barrier()
    env.svc.finalize_hook = gate
    first, _ = _start(env, n=1)
    assert gate.entered.wait(10.0)
    first_dir = env.svc._runs[first].run_dir  # noqa: SLF001
    assert (first_dir / "manifest.json").is_file()
    env.svc.finalize_hook = None
    second, _ = _start(env, n=1)  # the gate is free; retention runs now
    assert first_dir.is_dir(), "a finalizing run folder was deleted by retention"
    gate.release.set()
    _join(env, first)
    env.wait(second)
    _, s1 = env.svc.status({"run_id": first})
    assert s1["package_status"] == "complete"


# ---------------------------------------------------------------------------
# 4 profiles x 12 shared slots with one incomplete reply
# ---------------------------------------------------------------------------


def test_wb46_four_profiles_twelve_shared_slots_complete_package(tmp_path: Path) -> None:
    vec = VECTORS["runner"]
    models = [MODEL, MODEL_B, "acme/model-c", "acme/model-d"]
    clar = {(MODEL, 3), (MODEL_B, 5), ("acme/model-c", 7), ("acme/model-d", 2),
            ("acme/model-d", 11)}
    incomplete = ("acme/model-c", 9)
    inc = vec["incomplete_case"]

    def reply(req: dict[str, Any]) -> Any:
        user = [m["content"] for m in req["messages"] if m["role"] == "user"][-1]
        q = int(re.search(r"Question (\d+)\.", user).group(1))
        key = (req["model"], q)
        if key == incomplete:
            body = provider_body({"content": inc["visible_final_text"]}, inc["finish_reason"],
                                 model=req["model"],
                                 usage={"prompt_tokens": 900,
                                        "completion_tokens": inc["completion_tokens"],
                                        "completion_tokens_details": {
                                            "reasoning_tokens": inc["reasoning_tokens"]},
                                        "cost": 0.0})
            return 200, {"content-type": "application/json"}, json.dumps(body).encode()
        if key in clar:
            return ({"content": "Which surface?\n[[thermalfea-intent: clarification]]"}, "stop")
        return ANSWER

    env = Env(tmp_path, RecordingTransport(default=reply))
    suite = env.suite([{"id": f"Q{i:02d}", "text": f"Question {i}.", "references": []}
                       for i in range(1, vec["questions_per_profile"] + 1)])
    profs = [env.profile(f"Agent {i}", m, max_output_tokens=16384)
             for i, m in enumerate(models, start=1)]
    st, res = env.plan(suite, profs, mode="continuous", repetitions=vec["repeat"])
    assert st == 200, res
    plan = res["plan"]
    done = env.run(plan)
    k = done["counts"]
    assert done["state"] == "completed", (done["reason"], done["message"])
    assert k["processed"] == vec["execution_processed"] == 48
    assert k["answers"] == vec["answers"]
    assert k["clarifications"] == vec["clarifications"]
    assert k["incomplete"] == vec["incomplete"]
    assert k["unattempted"] == vec["unattempted"]
    assert done["package"]["status"] == vec["expected_package_if_records_valid"]
    assert len(env.transport.bodies) == 48  # one call per slot, no duplicate billing

    zf = env.zip(done["run_id"])
    names = zf.namelist()
    man = json.loads(zf.read(f"{done['run_id']}/manifest.json"))
    pairs = [n for n in names if n.endswith("investigation.json")]
    assert len(pairs) == 4
    for art in man["artifacts"]:
        data = zf.read(f"{done['run_id']}/{art['path']}")
        assert hashlib.sha256(data).hexdigest() == art["sha256"], art["path"]
    assert len(man["slots"]) == 48
    assert all(s["outcome"] in ("completed", "returned_incomplete") for s in man["slots"])
    assert sum(1 for s in man["slots"] if s["outcome"] == "returned_incomplete") == 1
    recorded = 0
    for p in pairs:
        doc = json.loads(zf.read(p))
        assert validate_investigation_export(doc) == []
        recorded += len(doc["questions"])
    assert recorded == 48
    summary = zf.read(f"{done['run_id']}/execution-summary.md").decode("utf-8")
    assert "48" in summary


# ---------------------------------------------------------------------------
# Injected packaging failures
# ---------------------------------------------------------------------------


def test_wb46_validation_error_gives_labeled_partial_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = Env(tmp_path, RecordingTransport(default=ANSWER))
    monkeypatch.setattr(workbench_runner, "validate_investigation_export",
                        lambda doc: ["injected validation finding"])
    run_id, _ = _start(env)
    done = env.wait(run_id)
    _, st = env.svc.status({"run_id": run_id})
    assert st["terminal"] is True and done["package"]["status"] == "partial"
    assert any("injected" in e for e in done["package"]["validation_errors"])
    code, data, name = env.svc.download({"run_id": run_id})
    assert code == 200 and name.endswith("-partial.zip")
    man = json.loads(zipfile.ZipFile(io.BytesIO(data)).read(f"{run_id}/manifest.json"))
    assert man["package"]["status"] == "partial"  # never claims completeness
    assert len(env.transport.bodies) == 2


def test_wb46_unexpected_validation_exception_settles_without_raw_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = Env(tmp_path, RecordingTransport(default=ANSWER))

    def boom(self: Any, run: Any) -> list[str]:
        raise RuntimeError(r"C:\Users\someone\secret\path.json exploded")

    monkeypatch.setattr(workbench_runner.RunnerService, "_validate_package", boom)
    run_id, _ = _start(env)
    done = env.wait(run_id)
    pkg = done["package"]
    assert pkg["status"] == "partial"
    assert any("RuntimeError" in e for e in pkg["validation_errors"])
    blob = json.dumps(pkg)
    assert "secret" not in blob and "Users" not in blob
    code, data, _name = env.svc.download({"run_id": run_id})
    man = json.loads(zipfile.ZipFile(io.BytesIO(data)).read(f"{run_id}/manifest.json"))
    assert "secret" not in json.dumps(man)
    assert man["package"]["status"] == "partial"


def test_wb46_final_manifest_write_failure_keeps_committed_pairs(tmp_path: Path) -> None:
    def writer(path: Path, text: str) -> None:
        if path.name == "manifest.json" and '"in_progress"' not in text:
            raise OSError(f"disk full at {path}")
        workbench_runner._write_text(path, text)  # noqa: SLF001

    env = Env(tmp_path, RecordingTransport(default=ANSWER), writer=writer)
    run_id, _ = _start(env)
    done = env.wait(run_id)
    pkg = done["package"]
    assert pkg["status"] == "partial"
    assert any("manifest.json" in e and "OSError" in e for e in pkg["validation_errors"])
    assert str(tmp_path) not in json.dumps(pkg)
    code, data, _name = env.svc.download({"run_id": run_id})
    zf = zipfile.ZipFile(io.BytesIO(data))
    man = json.loads(zf.read(f"{run_id}/manifest.json"))
    assert man["package"]["status"] == "in_progress"  # the archived copy says so honestly
    doc = json.loads(zf.read(f"{run_id}/runs/p001/r001/investigation.json"))
    assert validate_investigation_export(doc) == [] and len(doc["questions"]) == 2


def test_wb46_unwritable_disk_settles_failed_with_recovery_route(tmp_path: Path) -> None:
    def writer(path: Path, text: str) -> None:
        raise OSError(f"read-only {path}")

    env = Env(tmp_path, RecordingTransport(default=ANSWER), writer=writer)
    run_id, _ = _start(env)
    done = env.wait(run_id)
    _, st = env.svc.status({"run_id": run_id})
    assert st["terminal"] is True
    assert done["package"]["status"] == "failed"
    assert done["package"]["recovery"]["committed_checkpoints"] == []
    assert str(tmp_path) not in json.dumps(done)
    code, data, _name = env.svc.download({"run_id": run_id})
    assert code == 409 and data["error_code"] == "package_failed"
    assert len(env.transport.bodies) == 0  # halted before any dispatch
