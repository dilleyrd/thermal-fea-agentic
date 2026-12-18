"""2C.1 registry and decomposition properties not visible in the parity golden."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest
from workbench_fakes import RecordingTransport, make_controller

from thermalfea.study.workbench_analytical import (
    TOOL_SCHEMAS,
    build_tool_catalog_snapshot,
    wall_tool_catalog,
)
from thermalfea.study.workbench_tools import ToolResult, ToolSpec, build_catalog

GOLDEN = Path(__file__).parent / "golden" / "ask_parity_2c1.json.gz"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def test_wall_catalog_identity_is_the_historical_catalog() -> None:
    golden = json.loads(gzip.decompress(GOLDEN.read_bytes()))["catalog"]["catalog"]
    cat = wall_tool_catalog()
    assert cat.public_snapshot() == build_tool_catalog_snapshot()
    assert cat.catalog_id == golden["catalog_id"] and cat.snapshot["sha256"] == golden["sha256"]
    # Wire schemas, dispatch names and the allowlist come from the same frozen selection.
    assert cat.wire_schemas == TOOL_SCHEMAS
    assert sorted(cat.names) == cat.snapshot["allowed_tools"] == ["compare_joint", "inspect_wall"]
    assert [s.name for s in cat.specs] == [t["function"]["name"] for t in TOOL_SCHEMAS]


def test_catalog_fails_closed_and_rejects_duplicates() -> None:
    cat = wall_tool_catalog()
    for name in ("solve_model", "run_case", "apply_proposal", "", None, 3, "Inspect_Wall"):
        assert cat.get(name) is None

    def ex(_c: Any, _a: Any, _f: Any) -> ToolResult:
        return ToolResult(ok=True, payload={}, summary="")

    spec = ToolSpec(name="t", version="1",
                    definition={"type": "function", "function": {"name": "t",
                                                                 "description": "d",
                                                                 "parameters": {}}},
                    execute=ex, target_desc=lambda a: "")
    with pytest.raises(ValueError):
        build_catalog([spec, spec], schema_version="x/1", restrictions=[])
    one = build_catalog([spec], schema_version="x/1", restrictions=[])
    assert one.catalog_id.startswith("cat-") and one.names == frozenset({"t"})


def test_no_controller_lock_is_held_during_provider_io(tmp_path: Path) -> None:
    seen: list[bool] = []
    holder: dict[str, Any] = {}

    def probe(req: dict[str, Any]) -> tuple[dict[str, Any], str]:
        lock = holder["ctrl"]._lock
        got = lock.acquire(blocking=False)
        if got:
            lock.release()
        seen.append(got)
        return {"content": "ok\n[[thermalfea-intent: answer]]"}, "stop"

    ctrl, _cache, handle = make_controller(tmp_path, RecordingTransport(default=probe))
    holder["ctrl"] = ctrl
    _st, auth = ctrl.authorize(handle)
    st, res = ctrl.ask(conversation_id=auth["conversation_id"], snapshot_handle=handle,
                       request_id="q1", question="Lock probe")
    assert st == 200 and res["status"] == "answer_ready"
    assert seen == [True]
