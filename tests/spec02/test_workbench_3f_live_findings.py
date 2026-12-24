"""3F: faults that the first live session of 3F showed (offline replays of its calls)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask, serve, stop
from test_workbench_3b_assistant import session, state
from test_workbench_3e_connection import R1, R2, mm
from test_workbench_3e_live_findings import _runs
from wb2c2a import RecordingTransport, answer, tools
from workbench_fakes import tool_call


@pytest.fixture()
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))
    t = RecordingTransport(default=answer("Noted."))
    server, c = serve(tmp_path, t)
    yield c, t
    stop(server)


def _call(remote: Any, where: tuple[str, str], rid: str, name: str,
          args: dict[str, Any]) -> dict[str, Any]:
    c, t = remote
    t.script = [tools(tool_call(rid, name, args)), answer("Done.")]
    return ask(c, *where, rid, "Go on.")["operations"][-1]


def test_asking_for_access_that_exists_says_so(remote: Any) -> None:
    """The live model asked twice for access it had and was told that nothing was granted."""
    c, t = remote
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, R2)
    where = session(c, auth, model=True, mesh=True, results=[r2])
    held = _call(remote, where, "q1", "request_access", {"need": ["mesh", "model"], "reason": "x"})
    assert held["result"]["outcome"] == "already_allowed"
    assert "nothing is pending" in held["result"]["note"]
    assert "Nothing was granted" not in json.dumps(t.bodies)
    assert "This is in force now" in json.dumps(t.bodies[-1])
    more = _call(remote, where, "q2", "request_access",
                 {"need": ["model", "prepare"], "reason": "x"})["result"]
    assert more["outcome"] == "requested" and more["need"] == ["model", "prepare"]
    assert more["already_allowed"] == ["model"] and "Not allowed yet: prepare." in more["note"]
    # another run is another permission
    for runs, outcome in (([r2], "already_allowed"), ([r1, r2], "requested")):
        got = _call(remote, where, f"q-{len(runs)}", "request_access",
                    {"need": ["results"], "runs": runs, "reason": "x"})["result"]
        assert got["outcome"] == outcome


def test_a_mesh_proposal_lists_only_its_own_changes(remote: Any) -> None:
    """The card also named a rule whose members had only not been found yet."""
    c, t = remote
    _v, auth = new_study(c)
    _runs(c, auth, R1, R2)
    t.script = [tools(tool_call("p1", "propose_changes", {"purpose": "Refine", "operations": [
        {"op": "set_refinement", "target": {"dim": 1, "entities": [5]}, "size_min": mm(1.25),
         "size_max": mm(5), "dist_min": mm(0), "dist_max": mm(10)}]})), answer("Done.")]
    reply = ask(c, *session(c, auth, model=True), "q1", "Refine the rim.")
    changes = reply["proposals"][0]["changes"]
    assert any("added refinement" in x for x in changes)
    assert not [x for x in changes if "members changed" in x], changes


def test_a_reading_explains_the_second_node_at_a_contact(remote: Any) -> None:
    c, _t = remote
    _v, auth = new_study(c)
    (r1,) = _runs(c, auth, R1)
    info = c.ok("/api/study/result/info", {**auth, "run_id": r1})["result"]
    assert info["n_nodes_doubled_at_contacts"] == 9  # 40 mm at 5 mm: nine places


def test_the_plan_names_only_what_was_changed_after_an_entry(remote: Any) -> None:
    """After a mesh change the plan also named a rule that finds its members again."""
    c, _t = remote
    _v, auth = new_study(c)
    _runs(c, auth, R1, R2)
    c.ok("/api/study/plan", {**auth, "action": "set", "fields": {"next_step": "Refine"}})
    _runs(c, auth, [{"op": "set_mesh", "fields": {"global_size": mm(2.5)}}])
    (entry,) = state(c, auth)["plan"]["fields"]
    assert "5 mm → 2.5 mm" in entry["note"] and "members changed" not in entry["note"]
