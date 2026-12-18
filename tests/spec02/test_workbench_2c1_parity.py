"""2C.1 Check 1: the decomposed ask path and the wall registry are behaviorally identical.

The golden file ``golden/ask_parity_2c1.json.gz`` (gzip JSON) was captured from the
pre-refactor code
(a6683ab + 2C.0.4 closeout). It holds every outbound request (catalog, wire input,
history), response, event, usage ledger and export for the wall scenarios in
``parity_scenarios.py``. The refactored controller must reproduce it exactly after
normalizing timestamps, elapsed times and random IDs.
"""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path

import pytest
from parity_scenarios import SCENARIOS, run_all

GOLDEN = Path(__file__).parent / "golden" / "ask_parity_2c1.json.gz"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def _golden() -> dict:
    return json.loads(gzip.decompress(GOLDEN.read_bytes()).decode("utf-8"))


def _diff_path(a: object, b: object, path: str = "") -> str | None:
    if type(a) is not type(b):
        return f"{path}: type {type(a).__name__} != {type(b).__name__}"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}/{k}: missing on {'golden' if k not in a else 'current'} side"
            d = _diff_path(a[k], b[k], f"{path}/{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: length {len(a)} != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            d = _diff_path(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    return None if a == b else f"{path}: {str(a)[:160]!r} != {str(b)[:160]!r}"


def test_ask_parity_against_pre_refactor_golden(tmp_path: Path) -> None:
    current = run_all(tmp_path)
    if os.environ.get("THERMALFEA_REGEN_PARITY") == "1":
        raw = json.dumps(current, indent=1, sort_keys=True, ensure_ascii=False)
        GOLDEN.write_bytes(gzip.compress(raw.encode("utf-8"), mtime=0))
        pytest.skip("golden regenerated")
    golden = _golden()
    assert set(golden) == set(SCENARIOS)
    for name in SCENARIOS:
        diff = _diff_path(golden[name], current[name], name)
        assert diff is None, diff


def test_golden_numbers_are_the_engineering_baseline() -> None:
    """Independent of the refactor: the golden records the textbook wall results."""
    golden = _golden()
    ev = golden["reference_wall"]["export"]["evidence"]
    q = [round(e["si_outputs"]["Q_W"], 2) for e in ev]
    assert q[:2] == [333.33, 400.0]  # reference wall and the h = 2,000 trial
    asym = golden["asymmetric"]["wire"][1]["messages"]
    tool_msgs = [m["content"] for m in asym if m["role"] == "tool"]
    assert any("no condition was assigned there" in c for c in tool_msgs)
    assert all(not errs for s in golden.values() if isinstance(s, dict)
               for errs in [s.get("export_valid", [])])
