"""Make a solved study folder with kept comparisons, for saved.mjs, with real local solver jobs.

Usage: PYTHONPATH=<checkout of 7d78412>/src python saved_studies.py FOLDER

The checkout on PYTHONPATH keeps the readings, so the entries are those of that program. The
folder is copied with its plan.json, which a portable archive leaves out.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[2] / "spec02"), str(HERE.parents[2])]


def make(out: Path) -> None:
    from test_workbench_3a1_assistant_scope import new_study
    from test_workbench_3a_assistant import serve, stop
    from test_workbench_3e_live_findings import _runs
    from test_workbench_3f_correction import BODY, _pick
    from wb2c2a import RecordingTransport

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        server, c = serve(Path(tmp), RecordingTransport())
        try:
            _v, auth = new_study(c, "Saved comparisons")
            ids = _runs(c, auth, BODY, [_pick(7, 3)])
            for load in ("Sink", "Heater"):
                c.ok("/api/study/plan", {**auth, "action": "keep", "run_ids": ids, "load": load})
            where = server.study_service._open[auth["study_handle"]].path
            c.ok("/api/study/close", auth)
        finally:
            stop(server)
        shutil.copytree(where, out / where.name, ignore=shutil.ignore_patterns("writer.lock"))


if __name__ == "__main__":
    os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
    target = Path(sys.argv[1]).resolve()
    target.mkdir(parents=True)
    make(target)
