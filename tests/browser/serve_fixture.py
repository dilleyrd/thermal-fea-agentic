"""Launch an offline-fixture Workbench for the browser smoke test (test-only, never served).

Usage: python tests/browser/serve_fixture.py <temp_dir> [provider_delay_s] [catalog] [mode]

``catalog`` is ``none`` (default: offline unavailable), ``mock`` (a small fixed catalog) or
``timeout`` (simulated lookup timeout). No catalog request ever leaves the computer.
``mode`` ``live`` injects a live-style configuration (fake key, never sent anywhere) over the
same offline transport, so live-mode labels and disclosures can be checked offline.

All profile, suite and runner data lives under <temp_dir>. The provider is the offline
fixture transport (no network, no key); ``provider_delay_s`` holds each simulated provider
call open so progress can be observed. Prints ``READY <url>`` once listening.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _catalog(mode: str):  # noqa: ANN202
    """Offline stand-ins for the OpenRouter catalog lookup (test-only)."""
    if mode == "mock":
        models = [
            {"id": "anthropic/claude-opus-5.5", "name": "Anthropic: Claude Opus 5.5"},
            {"id": "minimax/minimax-m4", "name": "MiniMax: MiniMax M4"},
            {"id": "openai/gpt-6.3-astra", "name": "OpenAI: GPT-6.3 Astra"},
            {"id": "anthropic/claude-fable-5.2", "name": "Anthropic: Claude Fable 5.2"},
        ]
        return lambda: list(models)
    if mode == "timeout":
        def _timeout() -> list[dict[str, str]]:
            raise TimeoutError("simulated catalog timeout")
        return _timeout
    return None


def main() -> int:
    tmp = Path(sys.argv[1]).resolve()
    delay = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
    catalog_mode = sys.argv[3] if len(sys.argv) > 3 else "none"
    live_mode = len(sys.argv) > 4 and sys.argv[4] == "live"
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ["APPDATA"] = str(tmp)
    os.environ["XDG_CONFIG_HOME"] = str(tmp)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("MPLBACKEND", "Agg")

    # Always serve this checkout's code and web assets (also from a clean worktree).
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from thermalfea.study.openrouter_adapter import OpenRouterConfig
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
        live_config=(
            OpenRouterConfig(api_key="sk-or-v1-offline-test-key-never-sent",
                             model="offline-fixture/thermal-wall-sim")
            if live_mode
            else make_offline_fixture_config()
        ),
        live_transport=make_offline_fixture_transport(delay_s=delay),
        profile_store_path=tmp / "profiles.json",
        runner_output_root=tmp / "runs",
        suite_store_path=tmp / "suites.json",
        catalog_fetcher=_catalog(catalog_mode),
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
