"""2C.2A Check 2 (geometry reconciliation, source integrity) and lookup guidance (0.2).

Expected facts come from construction inputs (the pump closure's matching whole-edge
pairs listed in the 2C.2A findings, the heat-spreader example constants) or from an
independent core query (``api.coverage_audit``), never from the tools under test.
Reconciliation edge cases use small deterministic stand-ins for a build.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from wb2c2a import (
    RecordingTransport,
    answer,
    attempts_of,
    import_controller,
    pump_snapshot,
    tool_call,
    tools,
)

from thermalfea import api
from thermalfea.study.workbench import export_model_file_snapshot, export_study_snapshot
from thermalfea.study.workbench_inspection import (
    reconcile_construction_candidates,
    run_local_tool,
)
from thermalfea.study.workbench_live import SnapshotCache

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "wb2c2a_examples", REPO / "examples" / "workbench_2c1" / "make_inspection_examples.py")
assert _spec and _spec.loader
EX = importlib.util.module_from_spec(_spec)
sys.modules["wb2c2a_examples"] = EX
_spec.loader.exec_module(EX)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def _digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def srcs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("srcs")
    paths = EX.write_examples(root / "ex")
    pump_dir = root / "p"
    pump = pump_snapshot(pump_dir)
    pump_file = pump_dir / "pump" / "closure_steady.tfea"
    before = {"pump": _digest(pump_file), "model": _digest(paths["model"])}
    cache = SnapshotCache()
    ctx = {"pump": cache.get(cache.put(pump)).inspection,
           "model": cache.get(cache.put(export_model_file_snapshot(paths["model"]))).inspection,
           "study": cache.get(cache.put(export_study_snapshot(paths["study"]))).inspection}
    return {"ctx": ctx, "pump": pump, "pump_file": pump_file, "paths": paths,
            "before": before}


def ok(ctx: Any, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    st, out = run_local_tool(ctx, tool, args)
    assert st == 200 and out["ok"], out
    return out["result"]


def names(ctx: Any, kind: str) -> dict[str, str]:
    return {o["id"]: o["label"] for o in ok(ctx, "list_objects",
                                              {"kind": kind, "limit": 100})["objects"]}


# ------------------------------------------------------------------ reconciliation (unit)


def _line(tag: int, cx: float, cy: float, length: float, parents: tuple[int, ...],
          tangent: tuple[float, float] = (0.0, 1.0)) -> Any:
    return SimpleNamespace(tag=tag, kind="Line", center=(cx, cy, 0.0), measure=length,
                           tangent=(*tangent, 0.0), parents=parents)


def _build(pre_curves: list[Any], final_curves: list[Any],
           frag: dict[int, list[int]]) -> Any:
    fmap = [SimpleNamespace(source=(2, s), targets=tuple((2, t) for t in ts))
            for s, ts in frag.items()]
    return SimpleNamespace(pre_fragment=SimpleNamespace(boundaries=pre_curves),
                           topology=SimpleNamespace(boundaries=final_curves),
                           fragment_map=fmap, diagonal=1.0)


CAND = {"dim": 1, "tags": [101, 102], "domains": [[1], [2]], "measure": 0.1}
OWN = {11: "A", 12: "A", 21: "B"}


def test_reconcile_resolved_split_edge_reports_final_treatment() -> None:
    # Surface 1 split into 11 and 12; the shared edge is two final pieces.
    b = _build([_line(101, 0.5, 0.05, 0.1, (1,))],
               [_line(7, 0.5, 0.025, 0.05, (11, 21)), _line(8, 0.5, 0.075, 0.05, (12, 21))],
               {1: [11, 12], 2: [21]})
    pairs = {("A", "B"): {"segments": [
        {"curve_tag": 7, "treatment": "explicit_contact", "contact_ids": ["c1"]},
        {"curve_tag": 8, "treatment": "explicit_contact", "contact_ids": ["c1"]}]}}
    rec = reconcile_construction_candidates(b, [CAND], OWN, pairs)
    c = rec["candidates"][0]
    assert c["disposition"] == "resolved" and c["final_shared_curve_tags"] == [7, 8]
    assert c["treatments"] == ["explicit_contact"] and c["contact_ids"] == ["c1"]
    assert c["shared_boundary_id"] == "shared:A:B" and rec["counts"]["resolved"] == 1


def test_reconcile_confirmed_separation_partial_and_indeterminate() -> None:
    sep = _build([_line(101, 0.5, 0.05, 0.1, (1,))],
                 [_line(7, 0.5, 0.05, 0.1, (11,)), _line(8, 0.5, 0.05, 0.1, (21,))],
                 {1: [11], 2: [21]})
    c = reconcile_construction_candidates(sep, [CAND], OWN, {})["candidates"][0]
    assert c["disposition"] == "confirmed_separation" and c["next_check"]

    part = _build([_line(101, 0.5, 0.05, 0.1, (1,))],
                  [_line(7, 0.5, 0.025, 0.05, (11, 21)), _line(8, 0.5, 0.075, 0.05, (11,))],
                  {1: [11], 2: [21]})
    c = reconcile_construction_candidates(part, [CAND], OWN, {})["candidates"][0]
    assert c["disposition"] == "partially_resolved" and c["uncertainty"]

    unmapped = _build([_line(101, 0.5, 0.05, 0.1, (1,))], [], {2: [21]})
    c = reconcile_construction_candidates(unmapped, [CAND], OWN, {})["candidates"][0]
    assert c["disposition"] == "indeterminate" and "mapping" in c["uncertainty"]

    curved = _build([SimpleNamespace(tag=101, kind="Circle", center=(0, 0, 0), measure=0.1,
                                     tangent=None, parents=(1,))], [], {1: [11], 2: [21]})
    c = reconcile_construction_candidates(curved, [CAND], OWN, {})["candidates"][0]
    assert c["disposition"] == "indeterminate" and "not straight" in c["uncertainty"]
    # An off-line final curve of the same parts is never counted as connection.
    off = _build([_line(101, 0.5, 0.05, 0.1, (1,))], [_line(7, 0.6, 0.05, 0.1, (11, 21))],
                 {1: [11], 2: [21]})
    c = reconcile_construction_candidates(off, [CAND], OWN, {})["candidates"][0]
    assert c["disposition"] == "indeterminate" and c["shared_length_m"] == 0.0


# ------------------------------------------------------------------ pump (built)

# The four matching whole-edge pairs of the pump's input geometry (2C.2A findings).
PUMP_PAIRS = {
    frozenset({"casing", "barrier"}): ("explicit_contact", ["vertical_fit"]),
    frozenset({"flange_inner", "flange_band"}): ("perfect_continuity", []),
    frozenset({"flange_band", "flange_outer"}): ("perfect_continuity", []),
    frozenset({"liner", "shell"}): ("perfect_continuity", []),
}


def test_pump_construction_candidates_resolve_without_a_disconnection_warning(
    srcs: dict[str, Any]
) -> None:
    ctx = srcs["ctx"]["pump"]
    parts, contacts = names(ctx, "part"), names(ctx, "contact")
    ov = ok(ctx, "inspect_model", {})
    gs = ov["geometry_stages"]
    assert gs["candidate_count"] == 4 and gs["counts"]["resolved"] == 4
    got = {}
    for c in gs["candidates"]:
        got[frozenset(parts[p] for p in c["part_ids"])] = (
            c["treatments"][0], [contacts[i] for i in c["contact_ids"]])
        assert c["shared_length_m"] == pytest.approx(c["candidate_length_m"])
        assert c["shared_boundary_id"] in names(ctx, "shared_boundary")
    assert got == PUMP_PAIRS
    cats = {g["category"] for g in ov["audit_gaps"]}
    assert not cats & {"disconnected_candidates", "confirmed_separations",
                       "unresolved_construction_candidates"}
    # Coverage: 35 exterior segments, 8 explicitly insulated, none uncovered.
    cov = ov["exterior_coverage"]
    assert (cov["exterior_segments"], cov["explicit_insulation"], cov["uncovered"]) == (35, 8, 0)
    assert cov["uncovered_by_owner"] == []


def test_pump_distinct_contacts_on_one_pair_with_geometry_derived_sides(
    srcs: dict[str, Any]
) -> None:
    ctx = srcs["ctx"]["pump"]
    contacts = {v: k for k, v in names(ctx, "contact").items()}
    a = ok(ctx, "inspect_object", {"object_id": contacts["main_seat"]})
    b = ok(ctx, "inspect_object", {"object_id": contacts["seal_land"]})
    assert a["object"]["id"] != b["object"]["id"]
    for obj in (a, b):
        assert obj["object"]["properties"]["declared_sides"] == 0
        assert obj["object"]["properties"]["sides_from"] == "built topology"
        sides = [r for r in obj["attached"] if r["relation"] == "side"]
        assert len(sides) == 2 and all(r["provenance"].startswith("built topology")
                                       for r in sides)
    sides_a = sorted(r["to_id"] for r in a["attached"] if r["relation"] == "side")
    sides_b = sorted(r["to_id"] for r in b["attached"] if r["relation"] == "side")
    assert sides_a == sides_b  # same pair of parts, two distinct contacts
    # The object panel no longer says only "Sides not declared".
    snap_obj = next(o for o in srcs["pump"]["objects"] if o["id"] == contacts["main_seat"])
    row = next(f for f in snap_obj["inspector"] if f["label"] == "Connected parts")
    assert "from built geometry; sides not declared" in str(row["value"])


def test_original_files_unchanged(srcs: dict[str, Any]) -> None:
    assert _digest(srcs["pump_file"]) == srcs["before"]["pump"]
    assert _digest(srcs["paths"]["model"]) == srcs["before"]["model"]


# ------------------------------------------------------------------ heat spreader


def test_heat_spreader_uncovered_by_owner_and_explicit_vs_suppressed(
    srcs: dict[str, Any]
) -> None:
    ctx = srcs["ctx"]["model"]
    cov = ok(ctx, "inspect_model", {})["exterior_coverage"]
    by = {r["part"]: r["segments"] for r in cov["uncovered_by_owner"]}
    assert by == {"Spreader base": 4, "Power die": 2, "Fin block": 2}
    # Independent count from the core coverage audit, grouped by owner part.
    model = api.load(str(srcs["paths"]["model"]))
    audit = api.coverage_audit(model, api.build(model))
    indep: dict[str, int] = {}
    for u in audit["uncovered_exteriors"]:
        indep[u["part_name"]] = indep.get(u["part_name"], 0) + 1
    assert by == indep
    assert cov["uncovered_with_suppressed_condition"] == 1
    assert cov["explicit_insulation"] >= 1  # Base left insulation stays separate


def test_model_file_and_study_define_silicon_differently(srcs: dict[str, Any]) -> None:
    m = ok(srcs["ctx"]["model"], "inspect_object", {"object_id": "material:Silicon die"})
    s = ok(srcs["ctx"]["study"], "inspect_object", {"object_id": "material:Silicon die"})
    assert m["object"]["properties"]["k"]["representation"] == "table"
    assert m["object"]["properties"]["k"]["value"] is None
    assert s["object"]["properties"]["k"] == {"representation": "constant", "value": 148.0,
                                              "unit": "W/(m·K)"}


# ------------------------------------------------------------------ lookup guidance (0.2)


def test_case_and_abbreviated_id_suggestions_never_bind(srcs: dict[str, Any]) -> None:
    ctx = srcs["ctx"]["pump"]
    st, out = run_local_tool(ctx, "inspect_object", {"name": "Casing"})
    res = out["result"]
    assert out["ok"] is False and res["outcome"] == "not_found"
    assert res["suggestions"] and all(x["label"].casefold() == "casing"
                                       for x in res["suggestions"])
    assert "object_id" not in res
    pid = next(k for k, v in names(ctx, "part").items() if v == "casing")
    short = pid[:8]
    for bad in (short, f"part:{short}"):
        st, out = run_local_tool(ctx, "inspect_object", {"object_id": bad})
        res = out["result"]
        assert out["ok"] is False and res["outcome"] == "not_found"
        assert pid in [x["id"] for x in res["suggestions"]]
    # Ambiguity names full IDs, kinds and a concrete next action.
    st, out = run_local_tool(ctx, "inspect_object", {"name": "vertical_fit"})
    res = out["result"]
    assert res["outcome"] == "ambiguous" and "kind" in res["next_step"]
    assert {c["kind"] for c in res["candidates"]} == {"contact", "named_region"}


def test_shortened_id_then_full_id_is_attributed_by_suggestion(
    tmp_path: Path, srcs: dict[str, Any]
) -> None:
    ctx = srcs["ctx"]["pump"]
    pid = next(k for k, v in names(ctx, "part").items() if v == "casing")
    t = RecordingTransport([tools(tool_call("a", "inspect_object", {"object_id": pid[:8]})),
                            lambda req: tools(tool_call("b", "inspect_object", {
                                "object_id": json.loads(next(
                                    m["content"] for m in req["messages"]
                                    if m.get("role") == "tool"))["suggestions"][0]["id"]})),
                            answer()])
    ctrl, h, conv = import_controller(tmp_path, srcs["pump"], t)
    st, r = ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id="q1",
                     question="Which part?")
    assert st == 200 and r["status"] == "answer_ready"
    first = attempts_of(r)[0]
    assert first["outcome"] == "not_found" and pid in first["suggestion_ids"]
    assert first["recovery"]["status"] == "corrected"
    assert r["inspections"][0]["matched_ids"] == [pid]


def test_injected_transport_is_labeled_simulated(tmp_path: Path, srcs: dict[str, Any]) -> None:
    t = RecordingTransport([answer()])
    ctrl, h, conv = import_controller(tmp_path, srcs["pump"], t)
    st, r = ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id="q1", question="Hi?")
    assert r["trace"]["invocations"][0]["transport"] == "injected_test_transport"
    assert ctrl.status_payload("tok")["config"]["transport_kind"] == "injected_test_transport"
