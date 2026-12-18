"""Launch an offline-fixture Workbench for the browser smoke test (test-only, never served).

Usage: python tests/browser/serve_fixture.py <temp_dir> [provider_delay_s]

All profile, suite and runner data lives under <temp_dir>. The provider is the offline
fixture transport (no network, no key); ``provider_delay_s`` holds each simulated provider
call open so progress can be observed. Prints ``READY <url>`` once listening.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> int:
    tmp = Path(sys.argv[1]).resolve()
    delay = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ["APPDATA"] = str(tmp)
    os.environ["XDG_CONFIG_HOME"] = str(tmp)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("MPLBACKEND", "Agg")

    # Always serve this checkout's code and web assets (also from a clean worktree).
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from thermalfea.study.samples import SAMPLES
    from thermalfea.study.workbench import create_workbench_server, export_sample_snapshot
    from thermalfea.study.workbench_live import (
        make_offline_fixture_config,
        make_offline_fixture_transport,
    )

    server = create_workbench_server(
        lambda s: export_sample_snapshot(s if s in SAMPLES else "wall"),
        port=0,
        available_samples=[
            {"key": k, "label": v["label"], "description": v["description"]}
            for k, v in SAMPLES.items()
        ],
        default_sample="wall",
        live_config=make_offline_fixture_config(),
        live_transport=make_offline_fixture_transport(delay_s=delay),
        profile_store_path=tmp / "profiles.json",
        runner_output_root=tmp / "runs",
        suite_store_path=tmp / "suites.json",
    )
    host, port = server.server_address[:2]
    sys.stdout.write(f"READY http://{host}:{port}/?sample=wall\n")
    sys.stdout.flush()
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
