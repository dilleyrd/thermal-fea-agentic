"""3E: return to offline, the drilled-joint operations and replay of ended permissions (offline)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask, authorize, serve, stop
from test_workbench_3b_assistant import session, solve
from test_workbench_3c_assistant import _isolate_env, adopt, lab, save, seq  # noqa: F401
from wb2c2a import RecordingTransport, answer

from thermalfea.study import workbench


def mm(v: float) -> dict[str, Any]:
    return {"value": v, "unit": "mm"}


def _rect(name: str, x: float) -> dict[str, Any]:
    return {"op": "add_geometry", "kind": "rectangle", "id": name, "fields": {
        "x": mm(x), "y": mm(0), "width": mm(50), "height": mm(40)}}


def _side(name: str, part: str, x: float, t: float) -> dict[str, Any]:
    return {"op": "add_load", "kind": "fixed_temperature", "name": name, "target": {
        "part": part, "status": "exterior", "x": [x, x], "unit": "mm"},
        "fields": {"T": {"value": t, "unit": "K"}}}


R1 = [_rect("left", 0), _rect("right", 50),
      {"op": "add_material", "name": "Solid", "fields": {"k": {"value": 50, "unit": "W/(m·K)"}}},
      *({"op": "add_part", "name": f"{n} part", "target": {"geometry": [n.lower()]},
         "material": "Solid", "thickness": mm(10)} for n in ("Left", "Right")),
      _side("Hot side", "Left part", 0, 400), _side("Cold side", "Right part", 100, 300),
      {"op": "add_contact", "name": "Joint", "target": {"between": ["Left part", "Right part"]},
       "conductance": {"value": 1000, "unit": "W/(m²·K)"}},
      {"op": "set_mesh", "fields": {"global_size": mm(5)}}]
R2 = [{"op": "cut_hole", "object": "left", "x": mm(43), "y": mm(20), "radius": mm(5)}]
R3 = [{"op": "set_mesh_rule", "rule": "part_sizes", "target": "Left part", "size": mm(2)},
      {"op": "set_refinement", "target": {"name": "Rim", "part": "Left part", "status": "exterior",
                                          "x": [38, 48], "y": [15, 25], "unit": "mm"},
       "size_min": mm(0.25), "size_max": mm(2), "dist_min": mm(0.5), "dist_max": mm(8)}]
R4 = [{"op": "set_refinement", "index": 0, "size_min": mm(0.125)}]


def test_each_revision_of_the_drilled_joint_is_the_same_directly_and_proposed(lab):  # noqa: F811
    c = lab
    _v, a = new_study(c, "Direct")
    _v, b = new_study(c, "Assisted")
    for n, ops in enumerate((R1, R2, R3, R4), 1):
        c.ok("/api/study/model/edit", {**a, "draft_seq": seq(c), "label": "x", "operations": ops})
        direct = c.ok("/api/study/model/review", {**a, "draft_seq": seq(c)})["preview"]
        handle, conv = session(c, b, model=True)
        res = ask(c, handle, conv, f"q{n}", "scripted operations: " + json.dumps(ops))
        status, view = adopt(c, b, conv, res["proposals"][0]["proposal_id"])
        assert status == 200, view
        assert view["preview"]["candidate_physical"] == direct["candidate_physical"]
        assert view["preview"]["changes"] == direct["changes"] and direct["changes"]
        assert save(c, a) == save(c, b) == n


def test_a_changed_comparison_order_and_a_save_end_the_earlier_permission(lab):  # noqa: F811
    c = lab
    _v, auth = new_study(c)
    runs = []
    for n, ops in enumerate((R1, R2), 1):
        c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "x",
                                       "operations": ops})
        assert save(c, auth) == n
        runs.append(solve(c, auth))
    question = "Compare the two runs at (80, 20) mm."
    old = session(c, auth, results=runs)
    first = ask(c, *old, "q1", question)["operations"][0]["result"]
    new = session(c, auth, results=runs[::-1])
    replay = {"conversation_id": old[1], "snapshot_handle": old[0], "request_id": "q2",
              "question": question}
    status, out = c.post("/api/live/ask", replay)
    assert status in (403, 409) and "operations" not in out, out
    second = ask(c, *new, "q3", question)["operations"][0]["result"]
    assert [first[k]["run_id"] for k in ("baseline", "comparison")] == runs
    assert [second[k]["run_id"] for k in ("baseline", "comparison")] == runs[::-1]
    d1, d2 = ({x["name"]: x["delta"] for x in r["result"]["loads"]} for r in (first, second))
    assert d1["Hot side"] < 0 and d2["Hot side"] == pytest.approx(-d1["Hot side"], abs=1e-12)
    c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "x", "operations": R3})
    save(c, auth)
    status, out = c.post("/api/live/ask", {**replay, "conversation_id": new[1],
                                           "snapshot_handle": new[0], "request_id": "q4"})
    assert status in (403, 409) and "operations" not in out, out


def status_of(c: Any) -> dict[str, Any]:
    with urlopen(f"http://127.0.0.1:{c.port}/api/live/status", timeout=30) as reply:
        return json.load(reply)


def test_after_the_return_to_offline_nothing_can_be_sent_with_the_old_consent(tmp_path):
    t = RecordingTransport([answer("One."), answer("Two.")])
    server, c = serve(tmp_path, t)
    try:
        _view, auth = new_study(c)
        src = c.ok("/api/study/assistant", auth)
        conv = authorize(c, src["snapshot_handle"])["conversation_id"]
        ask(c, src["snapshot_handle"], conv, "q1", "Hello")
        before = status_of(c)
        profile = c.ok("/api/live/profiles/save", {
            "name": "Again", "settings": before["active_profile"]["settings"]})["profile"]
        before = status_of(c)
        out = c.ok("/api/live/offline", {})
        assert out["active_profile"] is None
        after = status_of(c)
        assert after["active_profile"] is None
        assert after["profiles_state"]["profiles"] == before["profiles_state"]["profiles"]
        assert after["spending"] == before["spending"]  # what was spent stays visible
        body = {"conversation_id": conv, "snapshot_handle": src["snapshot_handle"],
                "request_id": "q2", "question": "Again"}
        assert c.post("/api/live/ask", body)[0] in (403, 409)
        c.ok("/api/live/profiles/apply", {
            "profile_id": profile["profile_id"], "expected_profile_revision": profile["revision"],
            "expected_settings_fingerprint": profile["settings_fingerprint"],
            "expected_active_version": after["active_profile_version"]})
        # the same profile again is a new activation: the owner is asked again
        assert c.post("/api/live/ask", {**body, "request_id": "q3"})[0] in (403, 409)
        assert c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})[0] == 428
        assert len(t.bodies) == 1
    finally:
        stop(server)


@pytest.mark.parametrize("flags, wait", [
    (["--live"], workbench.LIVE_TIMEOUT_S), (["--live-fixture"], workbench.DEFAULT_TIMEOUT_S)])
def test_only_a_live_start_waits_longer_for_a_reply(monkeypatch, tmp_path, flags, wait):
    seen: dict[str, Any] = {}

    def fake(_loader: Any, **options: Any) -> Any:
        seen.update(options)
        raise RuntimeError("not started")

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-offline-test-key-never-sent")
    monkeypatch.setattr(workbench, "create_workbench_server", fake)
    with pytest.raises(RuntimeError):
        workbench.main(["--serve", "--no-open", "--studies-root", str(tmp_path), *flags])
    assert seen["live_timeout_s"] == wait


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher")
def test_the_launcher_refuses_live_without_a_key(tmp_path):
    import os
    import subprocess
    env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
    shell = str(Path(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0",
                     "powershell.exe"))
    script = Path(__file__).resolve().parents[2] / "scripts" / "workbench.ps1"
    out = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          str(script), "-Live", "-NoOpen", "-Port", "8791", "-StudiesRoot",
                          str(tmp_path)], env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode != 0 and "OPENROUTER_API_KEY" in out.stderr
