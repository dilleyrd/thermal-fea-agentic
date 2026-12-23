"""Bounded queue of isolated solve workers (A13, A16, A27, §6 stopping rules).

Each run solves an immutable copy of one case revision in its own process with its own
output folder, so the desktop gmsh session is never shared and a crash cannot corrupt the
study. Every attempt (including failures, cancellations and timeouts) is counted against the
study budget *before* dispatch and kept in the record. A run is identified by its run id,
which is also how a client reconnects after losing its connection; a reconnect never starts
a second job for the same operation.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.errors import ModelError
from . import authority
from .authority import AuthorityError
from .record import (
    StudyRecord,
    _atomic_write_text,
    _pid_alive,
    _process_created,
    new_id,
    now,
    physical_digest,
)

FINAL_STATES = ("complete", "failed", "cancelled", "timeout", "interrupted")
#: Default time a worker gets to stop by itself after a cancellation request [s].
CANCEL_GRACE_S = 10.0
#: A process whose creation differs from the recorded start by more than this [s] reuses the pid.
_PID_MATCH_S = 5.0


def worker_command(job_path: Path) -> list[str]:
    """The command line of a worker process (source checkout or frozen program)."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        cli = exe.with_name("thermalfea-cli.exe") if exe.name.lower() != "thermalfea-cli.exe" \
            else exe
        return [str(cli), "study-worker", str(job_path)]
    return [sys.executable, "-m", "thermalfea.study.worker", str(job_path)]


class JobQueue:
    """Dispatch, monitor, cancel and reconnect solve workers for one study.

    Parameters
    ----------
    record : StudyRecord
    max_parallel : int
        Workers allowed to run at once (the rest wait in order).
    clock : callable
        Monotonic clock [s]; tests pass a controlled clock (E16).
    """

    def __init__(
        self,
        record: StudyRecord,
        *,
        max_parallel: int = 2,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.record = record
        self.max_parallel = max(1, int(max_parallel))
        self.clock = clock
        self._procs: dict[str, subprocess.Popen[bytes]] = {}
        self._started: dict[str, float] = {}
        self._lock = threading.RLock()
        self.on_update: list[Callable[[str, dict[str, Any]], None]] = []

    # -------------------------------------------------------------- submit
    def submit(
        self,
        model_json: dict[str, Any],
        *,
        label: str,
        variant: str | None = None,
        basis_physical: str | None = None,
        operation_id: str | None = None,
        wall_time_s: float | None = None,
        purpose: str = "",
        sample: dict[str, Any] | None = None,
        fault: str | None = None,
        restart_from: str | None = None,
        revision: int | None = None,
    ) -> dict[str, Any]:
        """Queue one solve; consumes one solve attempt (refused when exhausted or stopped).

        ``revision`` (3A.1) names the saved baseline revision this case is; it is part of
        the first durable run record, written before the worker is dispatched.
        """
        with self._lock:
            if operation_id:
                for run in self.record.data["runs"].values():
                    if run.get("operation_id") == operation_id:
                        return run  # reconnect by operation id: no duplicate job
            state = authority.budget_state(self.record)
            if state["stopped"]:
                raise AuthorityError("study_stopped",
                                     f"new dispatch is stopped: {state['stopped']['reason']}",
                                     budget=state)
            limit = wall_time_s if wall_time_s is not None else state["remaining"]["wall_time_s"]
            if not float(limit) > 0.0:
                raise AuthorityError("budget_exhausted", "the study has no solve time left "
                                     f"({state['used']['wall_time_s']:g} of "
                                     f"{state['limits']['wall_time_s']:g} s used)", budget=state)
            authority.consume(self.record, "solve_attempts")
            run_id = new_id("run")
            run_dir = self.record.run_dir(run_id)
            run_dir.mkdir(parents=True)
            text = json.dumps(model_json, indent=1, sort_keys=True)
            _atomic_write_text(run_dir / "case.tfea", text)
            case_hash = self.record.put_model(model_json)
            job = {"run_id": run_id, "label": label, "wall_time_s": float(limit)}
            if fault:
                job["fault"] = fault
            if restart_from:
                # continue a stored transient run in a NEW run folder (the source is unchanged)
                import shutil

                src = self.record.run_dir(restart_from) / "case.tfea.h5"
                if not src.is_file():
                    raise ModelError(f"run {restart_from} has no stored results to continue")
                shutil.copy2(src, run_dir / "case.tfea.h5")
                job["restart"] = True
            _atomic_write_text(run_dir / "job.json", json.dumps(job, indent=1))
            run = {
                "run_id": run_id,
                "label": label,
                "variant": variant,
                "case_hash": case_hash,
                "case_physical": physical_digest(model_json),
                "basis_physical": basis_physical or physical_digest(model_json),
                "operation_id": operation_id,
                "purpose": purpose,
                "sample": sample or {},
                "continued_from": restart_from,
                **({"revision": int(revision)} if revision is not None else {}),
                "state": "queued",
                "submitted": now(),
                "wall_time_s": float(limit),
                "results": None,
            }
            with self.record.update() as data:
                data["runs"][run_id] = run
                data["history"].append({"time": now(), "kind": "run_submitted",
                                        "run_id": run_id, "label": label})
            self._dispatch()
            return dict(self.record.data["runs"][run_id])

    def _dispatch(self) -> None:
        running = [r for r, p in self._procs.items() if p.poll() is None]
        slots = self.max_parallel - len(running)
        if slots <= 0:
            return
        queued = sorted(
            (r for r in self.record.data["runs"].values() if r["state"] == "queued"),
            key=lambda r: r["submitted"],
        )
        for run in queued[:slots]:
            run_dir = self.record.run_dir(run["run_id"])
            log = open(run_dir / "worker.stdout", "wb")  # noqa: SIM115 (owned by the process)
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            env = dict(os.environ, OMP_NUM_THREADS=os.environ.get("OMP_NUM_THREADS", "1"))
            try:
                proc = subprocess.Popen(
                    worker_command(run_dir / "job.json"), stdout=log, stderr=subprocess.STDOUT,
                    cwd=str(run_dir), creationflags=flags, env=env,
                )
            except OSError as exc:  # never leave a job queued that can no longer start
                self._set(run["run_id"], state="failed", ended=now(),
                          error=f"the worker could not be started ({type(exc).__name__})",
                          error_type=type(exc).__name__)
                continue
            finally:
                log.close()
            self._procs[run["run_id"]] = proc
            self._started[run["run_id"]] = self.clock()
            self._set(run["run_id"], state="running", pid=proc.pid, started=now())

    def elapsed_s(self, run: dict[str, Any]) -> float:
        """Time since the worker started [s].

        A job started by this process uses the monotonic clock. After a reconnect the durable
        start time counts, so reopening a study never gives a job a fresh time limit (3B).
        """
        run_id = run["run_id"]
        if run_id in self._started:
            return self.clock() - self._started[run_id]
        return max(0.0, now() - float(run["started"])) if run.get("started") else 0.0

    @staticmethod
    def _orphan_alive(run: dict[str, Any]) -> bool:
        """Whether a worker started by an earlier process still runs (not a reused pid)."""
        pid = int(run.get("pid") or -1)
        if not _pid_alive(pid):
            return False
        created = _process_created(pid)
        return created is None or run.get("started") is None or abs(
            created - float(run["started"])) <= _PID_MATCH_S

    def _charge_wall_time(self, run_id: str) -> None:
        """Count a finished run's elapsed time against the study's wall-time allowance."""
        run = self.record.data["runs"][run_id]
        elapsed = run.get("elapsed_s")
        if elapsed is None:
            elapsed = self.elapsed_s(run)
        with self.record.update() as data:
            used = data.setdefault("budget", {}).setdefault("used", {})
            used["wall_time_s"] = used.get("wall_time_s", 0.0) + float(elapsed)

    def estimate_s(self, variant: str | None = None) -> float | None:
        """Mean elapsed time of completed runs (None: no history, the estimate is unknown)."""
        times = [float(r["elapsed_s"]) for r in self.record.data["runs"].values()
                 if r.get("state") == "complete" and r.get("elapsed_s") is not None
                 and (variant is None or r.get("variant") == variant)]
        if not times:
            times = [float(r["elapsed_s"]) for r in self.record.data["runs"].values()
                     if r.get("state") == "complete" and r.get("elapsed_s") is not None]
        return sum(times) / len(times) if times else None

    def admit(self, variant: str | None = None) -> dict[str, Any]:
        """May another solve be dispatched within the remaining allowance (A27)?"""
        state = authority.budget_state(self.record)
        est = self.estimate_s(variant)
        remaining_t = state["remaining"]["wall_time_s"]
        out = {"estimate_s": est, "estimate_basis": "mean of completed runs" if est is not None
               else "unknown (no run history)", "remaining_wall_time_s": remaining_t,
               "remaining_solves": state["remaining"]["solve_attempts"]}
        if state["stopped"]:
            return {**out, "admit": False, "reason": f"stopped: {state['stopped']['reason']}"}
        if state["remaining"]["solve_attempts"] < 1:
            return {**out, "admit": False, "reason": "no solve attempts remain"}
        if remaining_t <= 0:
            return {**out, "admit": False, "reason": "no wall time remains"}
        if est is not None and est > remaining_t:
            return {**out, "admit": False, "reason": (
                f"the next solve is estimated at {est:.3g} s but only {remaining_t:.3g} s "
                "remain; choose a smaller step or report what is known")}
        return {**out, "admit": True, "reason": ""}

    def _set(self, run_id: str, **fields: Any) -> None:
        with self.record.update() as data:
            data["runs"][run_id].update(fields)
        for cb in list(self.on_update):
            try:
                cb(run_id, dict(self.record.data["runs"][run_id]))
            except Exception:
                pass

    # -------------------------------------------------------------- monitor
    def status(self, run_id: str) -> dict[str, Any]:
        """Refresh and return one run's state from its worker status file."""
        with self._lock:
            run = self.record.data["runs"].get(run_id)
            if run is None:
                raise ModelError(f"unknown run {run_id!r}")
            if run["state"] in FINAL_STATES:
                return dict(run)
            path = self.record.run_dir(run_id) / "status.json"
            st: dict[str, Any] = {}
            if path.is_file():
                for _attempt in range(5):  # tolerate a concurrent atomic replace (Windows)
                    try:
                        st = json.loads(path.read_text("utf-8"))
                        break
                    except (OSError, ValueError):
                        st = {}
                        time.sleep(0.01)
            proc = self._procs.get(run_id)
            alive = proc.poll() is None if proc is not None else self._orphan_alive(run)
            elapsed = self.elapsed_s(run)
            if alive and run["state"] == "running" and elapsed > run["wall_time_s"]:
                self._terminate(run_id)
                self._charge_wall_time(run_id)
                self._set(run_id, state="timeout", ended=now(), elapsed_s=elapsed,
                          reason=f"wall time {run['wall_time_s']:g} s exceeded",
                          progress=st.get("progress"), stage=st.get("stage"))
                self._dispatch()
                return dict(self.record.data["runs"][run_id])
            if st.get("state") in ("complete", "failed", "cancelled") and not alive:
                fields = {k: st.get(k) for k in (
                    "stage", "progress", "mesh", "results_run_id", "run_status",
                    "energy_balance", "elapsed_s", "error", "error_type", "n_steps")}
                fields["state"] = st["state"]
                fields["results"] = st.get("results")
                fields["ended"] = now()
                self._set(run_id, **fields)
                self._charge_wall_time(run_id)
                self._procs.pop(run_id, None)
                self._dispatch()
            elif not alive and run["state"] == "running":
                self._set(run_id, state="interrupted", ended=now(),
                          reason="worker ended without a final status",
                          results="case.tfea.h5" if (
                              self.record.run_dir(run_id) / "case.tfea.h5").exists() else None)
                self._dispatch()
            elif st and (st.get("progress"), st.get("stage")) != (
                    run.get("progress"), run.get("stage")):
                self._set(run_id, progress=st.get("progress"), stage=st.get("stage"))
            return dict(self.record.data["runs"][run_id])

    def wait(self, run_id: str, timeout: float | None = None, poll: float = 0.1) -> dict[str, Any]:
        """Block until the run reaches a final state (or ``timeout`` real seconds pass)."""
        t_end = None if timeout is None else time.monotonic() + timeout
        while True:
            run = self.status(run_id)
            if run["state"] in FINAL_STATES:
                return run
            if t_end is not None and time.monotonic() > t_end:
                return run
            time.sleep(poll)

    def active(self) -> list[str]:
        return [r["run_id"] for r in self.record.data["runs"].values()
                if r["state"] in ("queued", "running")]

    # -------------------------------------------------------------- control
    def request_cancel(self, run_id: str) -> dict[str, Any]:
        """Ask a worker to stop without waiting; a queued run is cancelled immediately.

        The request time is recorded once, so a supervisor (also after a reconnect) knows
        when the grace period ends. A run that already finished is returned unchanged.
        """
        with self._lock:
            run = self.record.data["runs"].get(run_id)
            if run is None:
                raise ModelError(f"unknown run {run_id!r}")
            if run["state"] == "queued":
                self._set(run_id, state="cancelled", ended=now(), reason="cancelled before start")
                return dict(self.record.data["runs"][run_id])
            if run["state"] != "running":
                return dict(run)
            (self.record.run_dir(run_id) / "cancel").write_text("cancel", "utf-8")
            if run.get("cancel_requested") is None:
                self._set(run_id, cancel_requested=now())
            return dict(self.record.data["runs"][run_id])

    def force_cancel(self, run_id: str) -> dict[str, Any]:
        """Terminate a worker that ignored its cancellation request."""
        with self._lock:
            run = self.status(run_id)  # a result that arrived first is authoritative
            if run["state"] in FINAL_STATES:
                return run
            elapsed = self.elapsed_s(run)
            self._terminate(run_id)
            self._charge_wall_time(run_id)
            self._set(run_id, state="cancelled", ended=now(), elapsed_s=elapsed,
                      reason="terminated after the cancellation grace period")
            self._dispatch()
            return dict(self.record.data["runs"][run_id])

    def supervise(self, *, grace_s: float = CANCEL_GRACE_S) -> list[str]:
        """One bounded monitoring step for every active run; returns the runs still active.

        Applies completion, the time limit and overdue cancellations without any client
        polling. The caller repeats it and serializes it with other writes to the record.
        """
        for run_id in self.active():
            run = self.status(run_id)
            asked = run.get("cancel_requested")
            if run["state"] == "running" and asked is not None and now() - asked > grace_s:
                self.force_cancel(run_id)
        return self.active()

    def cancel(self, run_id: str, *, grace_s: float = CANCEL_GRACE_S) -> dict[str, Any]:
        """Request cancellation and wait for it (see :meth:`request_cancel`)."""
        run = self.request_cancel(run_id)
        if run["state"] in FINAL_STATES:
            return run
        deadline = time.monotonic() + grace_s
        while time.monotonic() < deadline:
            run = self.status(run_id)
            if run["state"] in FINAL_STATES:
                return run
            time.sleep(0.1)
        return self.force_cancel(run_id)

    def cancel_all(self, reason: str) -> list[str]:
        """Stop new dispatch and cancel every queued or running job."""
        authority.stop(self.record, reason)
        ids = self.active()
        for run_id in ids:
            self.cancel(run_id, grace_s=5.0)
        return ids

    def _terminate(self, run_id: str) -> None:
        proc = self._procs.pop(run_id, None)
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        elif proc is None:
            # a worker reattached after a restart: only a process whose creation time proves
            # it is this run's worker is ever stopped
            run = self.record.data["runs"][run_id]
            pid = int(run.get("pid") or -1)
            if self._orphan_alive(run) and _process_created(pid) is not None:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass

    def reconnect(self) -> list[dict[str, Any]]:
        """After a restart: reattach to live workers and settle orphaned runs."""
        out = []
        for run_id in list(self.active()):
            out.append(self.status(run_id))
        return out

    def settle_unstarted(self, reason: str) -> list[str]:
        """Settle queued runs whose dispatcher is gone (they are never started later)."""
        out = []
        with self._lock:
            for run_id in self.active():
                if (self.record.data["runs"][run_id]["state"] == "queued"
                        and run_id not in self._procs):
                    self._set(run_id, state="interrupted", ended=now(), reason=reason)
                    out.append(run_id)
        return out

    def interrupt_all(self, reason: str) -> list[str]:
        """Stop every active run for a shutdown and record why (a finished one is kept)."""
        out = []
        with self._lock:
            for run_id in self.active():
                run = self.status(run_id)
                if run["state"] in FINAL_STATES:
                    continue
                self._terminate(run_id)
                if run.get("started"):  # a queued job used no solve time
                    self._charge_wall_time(run_id)
                self._set(run_id, state="interrupted", ended=now(), reason=reason)
                out.append(run_id)
        return out

    def shutdown(self) -> None:
        for run_id in list(self._procs):
            self._terminate(run_id)


def results_path(record: StudyRecord, run: dict[str, Any]) -> Path | None:
    """Absolute path of a run's results file, or ``None`` if it has none."""
    if not run.get("results"):
        return None
    path = record.run_dir(run["run_id"]) / run["results"]
    return path if path.is_file() else None
