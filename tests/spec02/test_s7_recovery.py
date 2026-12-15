"""Owner decision 4: safe recovery of interrupted sessions. Restarting the MCP server and
repeating committed operation ids never duplicates an effect; an operation interrupted
mid-execution is reconciled from the study's own record when the next writer starts."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from thermalfea.study import open_study

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s3_mcp import SLAB, Client  # noqa: E402

MODEL = {"operation_id": "m1", "name": "Slabs", "analysis": "planar", "length_unit": "mm",
         "depth": {"value": 100, "unit": "mm"},
         "parts": [{"name": "HotSlab", "x": 0, "y": 0, "width": 10, "height": 100,
                    "material": SLAB},
                   {"name": "ColdSlab", "x": 10, "y": 0, "width": 10, "height": 100,
                    "material": SLAB}]}
BC = {"operation_id": "b1", "name": "left", "kind": "fixed_temperature",
      "value": {"value": 300, "unit": "K"},
      "target": {"part": "HotSlab", "x": [0, 0], "unit": "mm"}, "source": "supplied"}


def _dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def _counts(path: Path) -> dict[str, int]:
    st = open_study(path, client="test")
    try:
        d = st.record.data
        return {"journal": len(d["journal"]), "proposals": len(d["proposals"]),
                "revision": st.session.revision()}
    finally:
        st.close()


def test_killed_server_restart_replays_committed_operations_once(tmp_path: Path) -> None:
    path = tmp_path / "r.tfstudy"
    first = Client("--new", str(path))
    assert first.tool("create_model_from_dimensions", MODEL)["status"] == "applied"
    bc = first.tool("propose_boundary_condition", BC)
    assert bc["status"] in ("applied", "proposed")
    first.proc.kill()  # interrupted client/server: no orderly shutdown, lock left behind
    first.proc.wait(timeout=30)
    once = _counts(path)
    second = Client("--study", str(path))  # the stale lock of a dead holder is reclaimed
    try:
        again = second.tool("create_model_from_dimensions", MODEL)
        assert again["replayed_from_ledger"] is True and again["status"] == "applied"
        bc2 = second.tool("propose_boundary_condition", BC)
        assert bc2["replayed_from_ledger"] is True and bc2["status"] == bc["status"]
        stat = second.tool("get_study_status", {})
        assert {o["operation_id"] for o in stat["recent_operations"]} >= {"m1", "b1"}
    finally:
        second.close()
    assert _counts(path) == once  # no duplicated effect


def _interrupt(path: Path, op_id: str, *, commit_first: bool) -> None:
    """Start an operation and die inside it (a BaseException leaves no outcome)."""
    st = open_study(path, client="test")

    def run():
        if commit_first:
            st.call("create_model_from_dimensions", {**MODEL, "operation_id": "inner"})
        raise KeyboardInterrupt  # the process is killed mid-operation

    try:
        with pytest.raises(KeyboardInterrupt):
            st.session.ledger(op_id, "create_model_from_dimensions",
                              {**MODEL, "operation_id": op_id}, run)
        with st.record.update() as data:  # as if written by a process that no longer exists
            data["operations"][op_id]["pid"] = _dead_pid()
    finally:
        st.close()


def test_operation_interrupted_after_commit_is_not_repeated(tmp_path: Path) -> None:
    path = tmp_path / "i.tfstudy"
    open_study(path, create=True, title="t").close()
    _interrupt(path, "m9", commit_first=True)
    once = _counts(path)
    c = Client("--study", str(path))
    try:
        out = c.tool("create_model_from_dimensions", {**MODEL, "operation_id": "m9"})
        assert out["status"] == "interrupted_after_commit" and out["replayed_from_ledger"]
        rec = c.tool("get_study_status", {})["reconciled_after_interruption"]
        assert rec[-1]["operation_id"] == "m9" and rec[-1]["action"] == "closed_as_committed"
    finally:
        c.close()
    assert _counts(path) == once


def test_operation_interrupted_before_any_effect_can_be_retried(tmp_path: Path) -> None:
    path = tmp_path / "n.tfstudy"
    open_study(path, create=True, title="t").close()
    _interrupt(path, "m8", commit_first=False)
    c = Client("--study", str(path))
    try:
        out = c.tool("create_model_from_dimensions", {**MODEL, "operation_id": "m8"})
        assert out["status"] == "applied" and not out.get("replayed_from_ledger")
        rec = c.tool("get_study_status", {})["reconciled_after_interruption"]
        assert rec[-1]["action"] == "cleared_no_effect"
    finally:
        c.close()
    assert _counts(path)["revision"] == 1
