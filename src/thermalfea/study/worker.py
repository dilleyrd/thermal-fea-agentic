"""Isolated solve worker: ``python -m thermalfea.study.worker JOB.json``.

Runs one immutable case revision (``case.tfea``) in its own process: build, mesh, solve,
write ``results.tfea.h5``. Progress and the final outcome go to ``status.json`` (atomic
rewrites), so a client can reconnect by run id after losing its connection (A13). A
``cancel`` file beside the job requests cooperative cancellation; stored steps remain valid
and are reported as partial. The worker never touches the study manifest.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
import traceback
from math import isfinite
from pathlib import Path
from typing import Any

from .record import _atomic_write_text


def _write(path: Path, status: dict[str, Any]) -> None:
    status["updated"] = time.time()
    _atomic_write_text(path, json.dumps(status, indent=1, default=str))


#: Rows of the convergence record kept in ``status.json`` while a job runs.
TRACE_ROWS = 400


def run_job(job_path: str | Path) -> int:
    """Execute the job described by ``job_path``; return the process exit code."""
    job_path = Path(job_path)
    job = json.loads(job_path.read_text("utf-8"))
    run_dir = job_path.parent
    status_path = run_dir / "status.json"
    cancel_path = run_dir / "cancel"
    status: dict[str, Any] = {
        "run_id": job["run_id"], "state": "running", "stage": "load", "pid": os.getpid(),
        "started": time.time(), "progress": 0.0,
    }
    _write(status_path, status)
    logging.basicConfig(
        filename=str(run_dir / "worker.log"), level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    t0 = time.perf_counter()
    try:
        from .. import api
        from ..core.errors import ModelError

        if job.get("fault") == "solver_failure":  # deliberate failure fixture (E08)
            raise ModelError("injected solver failure (test fixture): linear solver diverged")
        if job.get("fault") == "hang":  # deliberate stall fixture (E16 timeout)
            while not cancel_path.exists():
                time.sleep(0.2)
        from ..core.assets import add_asset_folder

        add_asset_folder(run_dir.parent.parent / "assets")  # files the saved study refers to
        model = api.load(run_dir / "case.tfea")
        status["stage"] = "build"
        _write(status_path, status)
        built = api.build(model)
        status["stage"] = "mesh"
        _write(status_path, status)
        mesh = api.mesh(model, built)
        status["mesh"] = {
            "nodes": int(mesh.nodes.shape[0]),
            "elements": int(sum(len(getattr(b, "conn", ())) for b in mesh.blocks)),
        }
        status["stage"] = "solve"
        _write(status_path, status)
        last = [0.0]
        trace: list[list[float | None]] = []  # [step, time s, dt s, iterations, residual W]
        every = [1]

        def progress(info: Any) -> bool:
            end = float(getattr(info, "end_time", 0.0) or 0.0)
            frac = 1.0 if end <= 0.0 else min(1.0, float(info.time) / end)
            residual = float(info.residual)
            if int(info.step) % every[0] == 0:
                trace.append([int(info.step), float(info.time), float(info.dt),
                              int(info.iterations), residual if isfinite(residual) else None])
            if len(trace) > TRACE_ROWS:  # a long run keeps every second row, over its whole time
                every[0] *= 2
                trace[:] = [r for r in trace if int(r[0] or 0) % every[0] == 0]
            now = time.perf_counter()
            if now - last[0] > 0.25 or frac >= 1.0:
                status.update(progress=frac, step=getattr(info, "step", None),
                              time=getattr(info, "time", None), dt=float(info.dt),
                              iterations=int(info.iterations), converged=bool(info.converged),
                              residual=residual if isfinite(residual) else None, trace=trace)
                _write(status_path, status)
                last[0] = now
            return not cancel_path.exists()

        results = api.solve(model, mesh, progress, built=built,
                            path=run_dir / "case.tfea.h5", restart=bool(job.get("restart")))
        eb = results.energy_balance()
        status.update(
            stage="done",
            state="cancelled" if cancel_path.exists() else "complete",
            results="case.tfea.h5",
            results_run_id=results.run_id,
            n_steps=int(results.n_steps) if hasattr(results, "n_steps") else None,
            run_status=results.meta.get("status"),
            energy_balance={k: [float(x) for x in v] for k, v in eb.items()},
            elapsed_s=time.perf_counter() - t0,
            progress=1.0 if not cancel_path.exists() else status.get("progress", 0.0),
        )
        _write(status_path, status)
        return 0
    except Exception as exc:  # every failure is reported as a status, never lost
        status.update(state="failed", error=f"{type(exc).__name__}: {exc}",
                      error_type=type(exc).__name__,
                      traceback=traceback.format_exc(limit=6),
                      elapsed_s=time.perf_counter() - t0)
        _write(status_path, status)
        return 2


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        sys.stderr.write("usage: python -m thermalfea.study.worker JOB.json\n")
        return 64
    return run_job(args[0])


if __name__ == "__main__":
    sys.exit(main())
