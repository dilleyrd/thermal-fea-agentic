"""3G: the peak and margin of each part, limits, design cases and what leaves the program.

One coarse electronics study with four solved revisions is shared by the tests that only read or
that change nothing but the private plan. Expected temperatures are recomputed here from the
stored nodes and elements, never taken from the service under test.
"""

from __future__ import annotations

import base64
import json
import math
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask, serve, stop
from test_workbench_3b_assistant import session, state
from test_workbench_3c_assistant import seq
from test_workbench_3e_live_findings import _runs
from wb2c2a import RecordingTransport, answer, tools
from wb3g import PARTS, contact, cooling, electronics, q
from workbench_fakes import tool_call

from thermalfea.study import design_cases as dc
from thermalfea.study.investigation import PlanError

NAMES = ("Nominal", "Degraded", "Improve contact", "Increase cooling")
REFERENCES = (None, "Nominal", "Degraded", "Degraded")


class Study:
    """The shared study: its client, its lease, its runs and what was sent to the provider."""

    def __init__(self, c: Any, transport: RecordingTransport, auth: dict[str, str]) -> None:
        self.c, self.t, self.auth, self.runs = c, transport, auth, []

    def plan(self, action: str, **more: Any) -> dict[str, Any]:
        return self.c.ok("/api/study/plan", {**self.auth, "action": action, **more})["plan"]

    def refuse(self, action: str, **more: Any) -> str:
        status, out = self.c.post("/api/study/plan", {**self.auth, "action": action, **more})
        assert status in (409, 422), out
        return out["error"]

    def table(self) -> dict[str, Any]:
        return self.c.ok("/api/study/cases", self.auth)

    def results(self, run: str) -> Any:
        service = self.c.server.study_service
        return service._open_run(service._open[self.auth["study_handle"]], run)

    def part(self, name: str) -> str:
        return next(p["part_id"] for p in self.table()["parts"] if p["name"] == name)

    def limits(self, a: float | None = 85, b: float | None = 85, unit: str = "degC") -> None:
        rows = [(self.part("Component A"), a), (self.part("Component B"), b)]
        self.plan("limits", limits=[
            {"part_id": p, "limit": v, "unit": unit, "basis": "Owner requirement"}
            for p, v in rows if v is not None])

    def clear(self) -> None:
        for case in reversed(self.table()["cases"]):
            self.plan("case_remove", case_id=case["id"])
        self.plan("limits", limits=[])

    def name_all(self) -> dict[str, dict[str, Any]]:
        ids: dict[str, str] = {}
        for name, ref, run in zip(NAMES, REFERENCES, self.runs, strict=True):
            view = self.plan("case", name=name, run_id=run, reference=ids.get(ref or ""))
            ids[name] = view["cases"][-1]["id"]
        return {r["name"]: r for r in self.table()["cases"]}


@pytest.fixture(scope="module")
def solved(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Study]:
    tmp = tmp_path_factory.mktemp("wb3g")
    with pytest.MonkeyPatch.context() as m:
        m.setenv("APPDATA", str(tmp / "appdata"))
        m.setenv("XDG_CONFIG_HOME", str(tmp / "appdata"))
        t = RecordingTransport(default=answer("Noted."))
        server, c = serve(tmp, t)
        try:
            study = Study(c, t, new_study(c, "Electronics cooling")[1])
            study.runs = _runs(c, study.auth, electronics(), [contact(2000)], [contact(3000)],
                               [contact(2000), cooling(650)])
            yield study
        finally:
            stop(server)


@pytest.fixture()
def study(solved: Study) -> Iterator[Study]:
    solved.clear()
    solved.t.bodies.clear()
    solved.t.script = []
    solved.t.default = answer("Noted.")
    yield solved
    solved.clear()


def own_extreme(res: Any, name: str, pick: Any) -> tuple[float, set[int]]:
    """Extreme over the nodes of the elements whose center lies in the box of the part.

    Only coordinates, connectivity and temperatures are used, no region or part number.
    """
    box = next(np.array(p[2:6]) / 1000 for p in PARTS if p[0] == name)
    xy = np.asarray(res.mesh.nodes)
    nodes: set[int] = set()
    for block in res.mesh.blocks:
        x, y = xy[np.asarray(block.conn)].mean(axis=1).T
        inside = (x > box[0]) & (x < box[1]) & (y > box[2]) & (y < box[3])
        nodes |= set(np.asarray(block.conn)[inside].ravel().tolist())
    return float(pick(np.asarray(res.temperature(-1))[sorted(nodes)])), nodes


# ------------------------------------------------------------------------- reading the parts
def test_each_part_is_read_on_its_own_nodes_with_place_and_shared_nodes(study: Study) -> None:
    res = study.results(study.runs[1])
    got = {p["name"]: p for p in study.c.ok(
        "/api/study/result/part_temperatures",
        {**study.auth, "run_id": study.runs[1]})["result"]["parts"]}
    assert set(got) == {"Metal base", "Ceramic substrate", "Component A", "Component B"}
    own = {name: own_extreme(res, name, np.max) for name in got}
    xy = np.asarray(res.mesh.nodes)
    for name, (peak, nodes) in own.items():
        row = got[name]["max"]
        assert row["value_K"] == peak and row["node"] in nodes
        assert (row["x_m"], row["y_m"]) == tuple(xy[row["node"]])
        assert row["equal_nodes"] >= 1
        assert got[name]["min"]["value_K"] == own_extreme(res, name, np.min)[0]
    # the bonded footprint belongs to both parts, the opened contact to neither twice
    assert own["Component A"][1] & own["Ceramic substrate"][1]
    assert not own["Metal base"][1] & own["Ceramic substrate"][1]
    # the global highest temperature is that of A only, so it must not stand for B
    assert got["Component A"]["max"]["value_K"] == np.max(res.temperature(-1))
    assert got["Component B"]["max"]["value_K"] < got["Component A"]["max"]["value_K"] - 5


def test_equal_places_are_counted_and_the_first_node_stands_for_them(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))
    from test_workbench_3e_connection import R1

    server, c = serve(tmp_path, RecordingTransport(default=answer()))
    try:
        _v, auth = new_study(c)
        (run,) = _runs(c, auth, R1)  # two plates between two held temperatures
        read = [c.ok("/api/study/result/part_temperatures", {**auth, "run_id": run})["result"]
                for _ in range(2)]
        assert read[0]["parts"] == read[1]["parts"]
        hot = max((p["max"] for p in read[0]["parts"]), key=lambda m: m["value_K"])
        assert hot["value_K"] == pytest.approx(400) and hot["equal_nodes"] > 1
        res = c.server.study_service._open_run(
            c.server.study_service._open[auth["study_handle"]], run)
        T = np.asarray(res.temperature(-1))
        assert hot["node"] == int(np.flatnonzero(np.abs(T - T.max()) <= 1e-9)[0])
    finally:
        stop(server)


# ------------------------------------------------------------------------ limits and verdicts
def test_the_exact_limit_passes_and_the_next_smaller_number_fails(study: Study) -> None:
    peak = own_extreme(study.results(study.runs[0]), "Component A", np.max)[0]
    study.plan("case", name="Nominal", run_id=study.runs[0])
    for limit, status, sign in ((peak, "passed", 0), (math.nextafter(peak, 0), "failed", -1)):
        study.limits(limit, None, "K")
        (row,) = study.table()["cases"]
        (part,) = row["verdict"]["parts"]
        assert (part["status"], np.sign(part["margin_K"])) == (status, sign)
        assert part["peak_K"] == peak and part["margin_K"] == limit - peak


def test_four_cases_are_judged_part_by_part_in_celsius_and_kelvin(study: Study) -> None:
    study.limits()
    rows = study.name_all()
    for name, run in zip(NAMES, study.runs, strict=True):
        parts = {p["part"]: p for p in rows[name]["verdict"]["parts"]}
        for part in ("Component A", "Component B"):
            peak = own_extreme(study.results(run), part, np.max)[0]
            assert parts[part]["margin_K"] == pytest.approx(358.15 - peak, abs=1e-12)
            assert parts[part]["status"] == ("passed" if peak <= 358.15 else "failed")
        assert rows[name]["limiting"]["part"] == "Component A"
    # one hot component fails the case although the other has room
    assert rows["Degraded"]["verdict"]["status"] == "failed"
    assert [p["status"] for p in rows["Degraded"]["verdict"]["parts"]] == ["failed", "passed"]
    before = [p["margin_K"] for r in rows.values() for p in r["verdict"]["parts"]]
    study.limits(358.15, 358.15, "K")
    after = [p["margin_K"] for r in study.table()["cases"] for p in r["verdict"]["parts"]]
    assert after == pytest.approx(before, abs=1e-12)
    # each remedy differs from Degraded in one input; the restored contact is no difference
    assert [len(rows[n]["input_differences"]) for n in NAMES] == [0, 1, 1, 1]
    assert "Coolant" in rows["Increase cooling"]["input_differences"][0]
    assert study.table()["varying"] == ["Coolant", "Ceramic/base contact"]
    # energy: what goes in leaves by the coolant and crosses the contact
    for r in rows.values():
        assert r["checks"]["heat_in_W"] == pytest.approx(27, rel=1e-9)
        assert abs(r["checks"]["imbalance_W"]) < 1e-6
        assert abs(r["checks"]["contacts"][0]["heat_W"]) == pytest.approx(27, rel=1e-6)


def test_changed_limits_keep_the_old_verdicts_and_save_nothing(study: Study) -> None:
    study.limits()
    rows = study.name_all()
    before = state(study.c, study.auth)
    version = study.table()["limits"]["version"]
    study.limits(70, 85)
    table = study.table()
    after = state(study.c, study.auth)
    assert not after["plan"]["empty"]  # limits alone can be shared with the assistant
    for k in ("revisions", "runs", "preview", "native", "assistant_scope"):
        assert after[k] == before[k], k
    assert table["limits"]["version"] == version + 1
    assert [r["verdict"]["parts"][0]["status"] for r in table["cases"]] == ["failed"] * 4
    old = {o["case"]["name"]: o for o in table["earlier_verdicts"]
           if o["limits_version"] == version}
    assert set(old) == set(NAMES)
    for name in NAMES:
        kept, given = old[name]["parts"][0], rows[name]["verdict"]["parts"][0]
        assert (kept["limit"], kept["margin_K"], kept["status"]) == (
            85, given["margin_K"], given["status"])
    study.limits(70, 85)  # the same limits again are no new version
    assert study.table()["limits"]["version"] == version + 1


def test_a_bad_limit_or_case_is_refused_and_changes_nothing(study: Study) -> None:
    study.limits()
    rows = study.name_all()
    a = study.part("Component A")
    kept = study.table()
    good = {"part_id": a, "limit": 85, "unit": "degC", "basis": "x"}
    for bad in ({"limit": "85"}, {"limit": True}, {"unit": "bar"}, {"unit": None},
                {"basis": " "}, {"part_id": "nobody"}, {"limit": -400}):
        assert study.refuse("limits", limits=[{**good, **bad}])
    assert "two limits" in study.refuse("limits", limits=[good, good])
    ids = {n: r["id"] for n, r in rows.items()}
    run = study.runs[0]
    assert "already" in study.refuse("case", name="nominal", run_id=run)
    assert "itself" in study.refuse("case", case_id=ids["Nominal"], name="Nominal", run_id=run,
                                    reference=ids["Increase cooling"])
    assert study.refuse("case", name="No run", run_id="run-unknown")
    assert "compared with" in study.refuse("case_remove", case_id=ids["Degraded"])
    assert study.table() == kept


def test_a_part_without_a_value_leaves_the_case_undecided(study: Study) -> None:
    """Native precedence: a known failure stands, a pass needs every part."""
    limits = {"version": 1, "items": [
        {"part_id": study.part("Component A"), "part": "Component A", "address": "part:a",
         "limit": 85.0, "unit": "degC", "basis": "x"},
        {"part_id": "removed-part", "part": "Component C", "address": "part:c",
         "limit": 85.0, "unit": "degC", "basis": "x"}]}
    nominal, degraded = (dc.judge(study.results(r), limits) for r in study.runs[:2])
    assert nominal["parts"][0]["status"] == "passed" and nominal["status"] == "unavailable"
    assert nominal["parts"][1]["margin_K"] is None and nominal["parts"][1]["reason"]
    assert degraded["status"] == "failed"
    assert dc.limiting(nominal) == {"part": None, "margin_K": None,
                                    "reason": "no value for Component C"}
    assert dc.judge(study.results(study.runs[0]), {"version": 0, "items": []})["status"] == (
        "unevaluated")


def test_a_refined_mesh_that_moves_the_verdict_is_called_unresolved() -> None:
    def row(peak: float) -> dict[str, Any]:
        margin = 358.15 - peak
        return {"verdict": {"parts": [{
            "part_id": "a", "part": "A", "peak_K": peak, "margin_K": margin,
            "status": "passed" if margin >= 0 else "failed"}]}}
    for coarse, fine, words in ((358.1, 358.2, "unresolved"), (357.0, 357.9, "unresolved"),
                                (357.0, 357.05, "the margin is +1.100 K")):
        assert words in dc.refinement_words({**row(fine), "reference": row(coarse)})


def test_lost_results_give_no_value_and_no_old_number(study: Study) -> None:
    study.limits()
    study.name_all()
    service = study.c.server.study_service
    ost = service._open[study.auth["study_handle"]]
    stored = ost.path / "runs" / study.runs[1] / "case.tfea.h5"
    data = stored.read_bytes()
    study.table()  # the reading is cached now; the file must still be checked
    try:
        stored.write_bytes(data[:2000])
        rows = {r["name"]: r for r in study.table()["cases"]}
        assert rows["Degraded"]["reason"] and "peaks" not in rows["Degraded"]
        assert "verdict" not in rows["Degraded"]
        assert rows["Increase cooling"]["changes"] == []  # its reference is unusable
        assert rows["Increase cooling"]["verdict"]["status"] == "passed"
    finally:
        stored.write_bytes(data)
    assert "reason" not in study.table()["cases"][1]


# ------------------------------------------------------------------------------ the assistant
def sent(study: Study) -> str:
    return json.dumps(study.t.bodies, ensure_ascii=False, default=str)


def read_call(run: str) -> Any:
    return tools(tool_call("r", "read_results", {"run_id": run, "reading": "part_temperatures"}))


def test_the_assistant_reads_the_same_numbers_and_the_limits_only_with_the_plan(
        study: Study) -> None:
    study.limits()
    rows = study.name_all()
    run = study.runs[1]
    direct = study.c.ok("/api/study/result/part_temperatures",
                        {**study.auth, "run_id": run})["result"]
    study.t.script = [read_call(run), answer("Read.")]
    alone = ask(study.c, *session(study.c, study.auth, results=[run]), "q1", "Which is hottest?")
    got = alone["operations"][0]["result"]
    assert [p["max"]["value"] for p in got["result"]["parts"]] == [
        p["max"]["value"] for p in direct["parts"]]
    assert isinstance(got["limits"], str) and "not shared" in got["limits"]
    assert "Owner requirement" not in sent(study) and "Degraded" not in sent(study)

    study.t.bodies.clear()
    study.t.script = [read_call(run), answer("Read.")]
    both = ask(study.c, *session(study.c, study.auth, plan=True, results=[run]), "q2", "Again?")
    verdict = both["operations"][0]["result"]["limits"]
    assert [p["margin_K"] for p in verdict["parts"]] == [
        p["margin_K"] for p in rows["Degraded"]["verdict"]["parts"]]
    out = sent(study)
    assert "Owner requirement" in out and f"Degraded is run {run}" in out
    # the names of cases whose runs are not shared would disclose the remedies
    assert not [n for n in ("Improve contact", "Increase cooling", "Nominal") if n in out]


def test_an_unshared_run_is_refused_without_saying_what_it_holds(study: Study) -> None:
    study.limits()
    rows = study.name_all()
    hidden = study.runs[3]
    study.t.script = [read_call(hidden), answer("I cannot read it.")]
    res = ask(study.c, *session(study.c, study.auth, plan=True, results=[study.runs[1]]), "q1",
              "Read the other run.")
    op = res["operations"][0]
    assert op["outcome"] != "completed"
    peak = rows["Increase cooling"]["verdict"]["parts"][0]["peak_K"]
    told = json.dumps(op, default=str) + sent(study)
    assert "Increase cooling" not in told and f"{peak:.2f}" not in told
    assert f"{peak - 273.15:.2f}" not in told


def test_comparing_gives_the_change_of_each_peak_in_kelvin_without_a_percentage(
        study: Study) -> None:
    study.limits()
    study.name_all()
    pair = [study.runs[1], study.runs[3]]
    direct = study.c.ok("/api/study/result/compare", {**study.auth, "run_ids": pair})["result"]
    peaks = [own_extreme(study.results(r), "Component A", np.max)[0] for r in pair]
    row = next(p for p in direct["parts"] if p["name"] == "Component A")
    assert row["delta"] == pytest.approx(peaks[1] - peaks[0], abs=1e-12)
    assert row["delta_unit"] == "K" and "percent" not in json.dumps(direct["parts"])
    study.t.script = [tools(tool_call("c", "compare_results", {})), answer("Compared.")]
    res = ask(study.c, *session(study.c, study.auth, plan=True, results=pair), "q1", "Compare.")
    got = res["operations"][0]["result"]
    assert next(p for p in got["result"]["parts"] if p["name"] == "Component A")[
        "delta"] == pytest.approx(row["delta"], rel=1e-6)
    assert got["limits"]["baseline"]["status"] == "failed"
    assert got["limits"]["comparison"]["status"] == "passed"


# ---------------------------------------------------------------------------------- the files
def test_the_case_file_moves_names_to_a_portable_copy_and_values_are_read_again(
        study: Study) -> None:
    c, auth = study.c, study.auth
    study.plan("set", fields={"question": "Which part is too hot?"})
    study.limits()
    study.name_all()
    summary = c.ok("/api/study/cases/export", {**auth, "format": "markdown"})["text"]
    text = c.ok("/api/study/cases/export", {**auth, "format": "json"})["text"]
    for out in (summary, text):
        assert not [x for x in ("AppData", "\\\\Users", "/Users", auth["lease"],
                                auth["study_handle"]) if x in out]
    assert all(n in summary for n in (*NAMES, "Owner requirement", *study.runs))
    archive = c.ok("/api/study/export/portable", {**auth, "include_results": True})
    data = (archive.get("result") or archive)["file"]["data_base64"]
    assert b"Owner requirement" not in base64.b64decode(data)
    asset = c.ok("/api/study/files/upload", {**auth, "name": "copy.zip", "data_base64": data})
    view = c.ok("/api/study/files/new-from",
                {**auth, "source": "asset", "id": asset["asset"]["id"]})
    twin = view["study"]
    there = {"study_handle": twin["handle"], "lease": view["lease"]}
    table = c.ok("/api/study/cases", there)
    assert table["cases"] == [] and table["limits"]["items"] == []
    doc = json.loads(text)
    forged = json.loads(text)
    for r in forged["cases"]:
        r["verdict"]["status"] = "passed"
        for p in r["peaks"]:
            p["max"]["value"] = 1.0
    c.ok("/api/study/plan", {**there, "action": "cases_import", "document": forged})
    got, own = c.ok("/api/study/cases", there), study.table()
    for mine, theirs in zip(own["cases"], got["cases"], strict=True):
        for k in ("name", "run_id", "results_run_id", "peaks", "input_differences"):
            assert mine[k] == theirs[k], k
        assert [p["margin_K"] for p in mine["verdict"]["parts"]] == [
            p["margin_K"] for p in theirs["verdict"]["parts"]]
    again = c.post("/api/study/plan", {**there, "action": "cases_import", "document": doc})
    assert again[0] in (409, 422) and "already" in again[1]["error"]
    c.ok("/api/study/close", there)


def test_a_case_file_of_other_results_is_refused_whole(study: Study) -> None:
    study.limits()
    study.name_all()
    doc = json.loads(study.c.ok("/api/study/cases/export",
                                {**study.auth, "format": "json"})["text"])
    study.clear()
    doc["cases"][3]["results_run_id"] = "other"
    assert "not those of the case file" in study.refuse("cases_import", document=doc)
    assert study.table()["cases"] == [] and study.table()["limits"]["items"] == []
    for bad in (None, {}, {"schema": dc.SCHEMA}, {"schema": dc.SCHEMA, "cases": [1],
                                                  "limits": {"items": []}}):
        assert study.refuse("cases_import", document=bad)


def test_the_history_names_who_set_a_limit_and_who_judged(study: Study) -> None:
    study.limits()
    study.name_all()
    events = study.c.ok("/api/study/history", study.auth)["events"]
    mine = [e for e in events if "imit" in e["title"] or "case" in e["title"].lower()]
    assert any("Component A" in json.dumps(e, ensure_ascii=False) for e in mine), mine
    assert {"ThermalFEA"} <= {e["who"] for e in mine} and len({e["who"] for e in mine}) == 2


# ------------------------------------------------------------------------------- small repairs
def test_targets_picked_by_hand_are_not_called_missing_and_review_shows_values(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))
    server, c = serve(tmp_path, RecordingTransport(default=answer()))
    try:
        _v, auth = new_study(c)
        ops = [{"op": "add_geometry", "kind": "rectangle", "id": "plate", "fields": {
                    "x": q(0, "mm"), "y": q(0, "mm"), "width": q(10, "mm"),
                    "height": q(5, "mm")}},
               {"op": "add_material", "name": "m", "fields": {"k": q(10, "W/(m·K)")}},
               {"op": "add_part", "name": "Plate", "target": {"dim": 2, "entities": [1]},
                "material": "m", "thickness": q(10, "mm")},
               {"op": "add_load", "kind": "heat_power", "name": "Heater",
                "target": {"dim": 2, "entities": [1]}, "fields": {"P": q(18, "W")}}]
        c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "x",
                                       "operations": ops})
        tree = c.ok("/api/study/model", {**auth, "which": "draft"})["model"]["tree"]
        rows = [n for g in tree["groups"] for n in g["children"] if n.get("target")]
        assert rows and all(n["target"]["ok"] for n in rows), rows
        added = c.ok("/api/study/model/review", {**auth, "draft_seq": seq(c)})["preview"]["added"]
        assert "18 W" in added["Added load Heater"]
        assert "Added load Heater" in state(c, auth)["preview"]["changes"]
    finally:
        stop(server)


def test_the_plan_rules_hold_without_a_server() -> None:
    plan: dict[str, Any] = {"history": []}
    run = {"run_id": "r1", "results_run_id": "x1", "revision": 1}
    a = dc.set_case(plan, run, name="A", reference=None, revision=1)
    b = dc.set_case(plan, run, name="B", reference=a["id"], revision=1)
    c = dc.set_case(plan, run, name="C", reference=b["id"], revision=1)
    with pytest.raises(PlanError, match="itself"):
        dc.set_case(plan, run, name="A", reference=c["id"], revision=1, case_id=a["id"])
    for name in ("", " ", "x" * 61, "two\nlines", None):
        with pytest.raises(PlanError):
            dc.set_case(plan, run, name=name, reference=None, revision=1)
