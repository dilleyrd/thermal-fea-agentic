"""Make the solved studies that correction.mjs imports, with real local solver jobs.

Usage: python correction_studies.py FOLDER   (writes vent.zip, segments.zip, names.zip, joint.zip)
"""

import base64
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[2] / "spec02"), str(HERE.parents[2])]
OUT = Path(sys.argv[1]).resolve()


def make(name: str) -> str:
    from test_workbench_3a1_assistant_scope import new_study
    from test_workbench_3a_assistant import serve, stop
    from test_workbench_3e_connection import R1, R2
    from test_workbench_3e_live_findings import _runs
    from test_workbench_3f_correction import BODY, VENT, _pick
    from wb2c2a import RecordingTransport

    steps = {"vent": (R1, VENT), "segments": (BODY, [_pick(7, 3)]), "joint": (R1, R2),
             "names": (R1, [{"op": "edit_load", "load": "Hot side", "name": "Inlet"},
                            {"op": "edit_load", "load": "Cold side", "name": "Hot side"}])}[name]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        server, c = serve(Path(tmp), RecordingTransport())
        try:
            _v, auth = new_study(c, f"Correction {name}")
            _runs(c, auth, *steps)
            res = c.ok("/api/study/export/portable", {**auth, "include_results": True})
            data = base64.b64decode((res.get("result") or res)["file"]["data_base64"])
        finally:
            stop(server)
    (OUT / f"{name}.zip").write_bytes(data)
    return f"{name}.zip {len(data)}"


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
    with ThreadPoolExecutor(2) as pool:
        sys.stdout.write("\n".join(pool.map(make, ("vent", "segments", "names", "joint"))) + "\n")
