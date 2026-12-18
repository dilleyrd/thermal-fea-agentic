"""2C.1 Checks 2 and 3: local engineering accuracy, discovery and identity.

Expected facts come from the disposable example's construction constants
(``examples/workbench_2c1/make_inspection_examples.py`` ``EXPECTED``) or from a separate
core query, never from the inspection tools under test. Sources are built in temporary
folders; the tracked pump-closure model is copied before use. No key, no network, no
solver, no writes to the sources.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import shutil
import socket
import sys
from pathlib import Path
from typing import Any

import pytest

from thermalfea import api
from thermalfea.study.workbench import export_model_file_snapshot, export_study_snapshot
from thermalfea.study.workbench_inspection import (
    FACTS_SCHEMA,
    InspectionIndex,
    make_import_source,
    run_local_tool,
)
from thermalfea.study.workbench_live import SnapshotCache

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "workbench_2c1" / "make_inspection_examples.py"
PUMP = REPO / "examples" / "pump_closure" / "out" / "closure_steady.tfea"


def _load_example() -> Any:
    spec = importlib.util.spec_from_file_location("wb2c1_examples", EXAMPLE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wb2c1_examples"] = mod
    spec.loader.exec_module(mod)
    return mod


EX = _load_example()


def _tree_digest(root: Path) -> dict[str, str]:
    files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    return {str(p.relative_to(root.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files}


@pytest.fixture(scope="module")
def sources(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    out = tmp_path_factory.mktemp("wb2c1")
    paths = EX.write_examples(out / "examples")
    pump = out / "pump" / "closure_steady.tfea"
    pump.parent.mkdir()
    shutil.copy2(PUMP, pump)
    before = {k: _tree_digest(p) for k, p in {**paths, "pump": pump}.items()}
    return {"paths": {**paths, "pump": pump}, "before": before}


@pytest.fixture(scope="module")
def ctxs(sources: dict[str, Any]) -> dict[str, Any]:
    cache = SnapshotCache()
    out = {}
    for key, loader in (("model", export_model_file_snapshot),
                        ("study", export_study_snapshot), ("pump", export_model_file_snapshot)):
        snap = loader(sources["paths"][key])
        out[key] = cache.get(cache.put(snap)).inspection
    return out


def run(ctx: Any, tool: str, args: Any) -> dict[str, Any]:
    st, out = run_local_tool(ctx, tool, args)
    assert st == 200
    return out


def ok(ctx: Any, tool: str, args: Any) -> dict[str, Any]:
    out = run(ctx, tool, args)
    assert out["ok"] is True, out
    return out["result"]


def ids_by_name(ctx: Any, kind: str) -> dict[str, str]:
    res = ok(ctx, "list_objects", {"kind": kind, "limit": 100})
    assert res["complete"]
    return {o["label"]: o["id"] for o in res["objects"]}


# ------------------------------------------------------------------------- Check 2


@pytest.mark.parametrize("key", ["model", "study"])
def test_check2_materials_conductivity_and_assignment(ctxs: dict[str, Any], key: str) -> None:
    ctx = ctxs[key]
    parts = ids_by_name(ctx, "part")
    assert set(parts) == set(EX.EXPECTED["parts"])
    for name, exp in EX.EXPECTED["parts"].items():
        obj = ok(ctx, "inspect_object", {"object_id": parts[name]})["object"]
        assert obj["properties"]["material_ids"] == [f"material:{exp['material']}"]
        assert obj["properties"]["section_area_m2"] == pytest.approx(exp["section_area_m2"])
        assert "not a heat-flow" in obj["properties"]["section_area_meaning"]
    alu = ok(ctx, "inspect_object", {"object_id": "material:Aluminium 6061"})["object"]
    assert alu["properties"]["k"] == {"representation": "constant", "value": 167.0,
                                      "unit": "W/(m·K)"}
    users = ok(ctx, "trace_connections", {"object_id": "material:Aluminium 6061",
                                          "relation": "assigned_to"})["connections"]
    assert sorted(c["to_label"] for c in users) == EX.EXPECTED["materials"]["Aluminium 6061"][
        "users"]


def test_check2_temperature_dependent_k_is_not_substituted(ctxs: dict[str, Any]) -> None:
    si = ok(ctxs["model"], "inspect_object", {"object_id": "material:Silicon die"})["object"]
    k = si["properties"]["k"]
    assert k["representation"] == "table" and k["variable"] == "temperature"
    assert k["value"] is None and k["points"] == 2
    assert "constant k" in si["missing"]
    # The study version was built with a constant k through the study tools.
    si_s = ok(ctxs["study"], "inspect_object", {"object_id": "material:Silicon die"})["object"]
    assert si_s["properties"]["k"]["value"] == 148.0


@pytest.mark.parametrize("key", ["model", "study"])
def test_check2_interfaces_ownership_and_contact(ctxs: dict[str, Any], key: str) -> None:
    ctx = ctxs[key]
    parts = ids_by_name(ctx, "part")
    shared = ok(ctx, "list_objects", {"kind": "shared_boundary"})["objects"]
    found = {}
    for s in shared:
        obj = ok(ctx, "inspect_object", {"object_id": s["id"]})["object"]
        ends = ok(ctx, "trace_connections", {"object_id": s["id"], "relation": "between"})
        names = tuple(sorted(c["to_label"] for c in ends["connections"]))
        cover = ok(ctx, "trace_connections", {"object_id": s["id"],
                                              "relation": "covered_by_contact"})["connections"]
        found[names] = (obj["properties"]["treatment"], [c["to_label"] for c in cover])
    expected = {tuple(sorted(k)): v for k, v in EX.EXPECTED["shared"].items()}
    assert set(found) == set(expected)  # no die-fin adjacency
    for pair, contact in expected.items():
        treatment, covers = found[pair]
        if contact is None:
            assert treatment == "perfect_continuity" and covers == []
        else:
            assert treatment == "explicit_contact" and covers == [contact]
    contact = ok(ctx, "inspect_object", {"name": "Die attach", "kind": "contact"})["object"]
    exp = EX.EXPECTED["contacts"]["Die attach"]
    assert contact["properties"]["conductance"]["value"] == exp["h"]
    assert contact["properties"]["area_m2"] == pytest.approx(exp["area_m2"])
    assert contact["properties"]["resistance_K_W"] == pytest.approx(
        1.0 / (exp["h"] * exp["area_m2"]))
    sides = ok(ctx, "trace_connections", {"object_id": contact["id"], "relation": "side"})
    assert sorted(c["to_id"] for c in sides["connections"]) == sorted(
        parts[n] for n in exp["between"])
    # Branching: the base is adjacent to both other bodies, die and fin are not adjacent.
    adj = ok(ctx, "trace_connections", {"object_id": parts["Spreader base"],
                                        "relation": "adjacent_part"})["connections"]
    assert sorted(c["to_label"] for c in adj) == ["Fin block", "Power die"]
    adj_die = ok(ctx, "trace_connections", {"object_id": parts["Power die"],
                                            "relation": "adjacent_part"})["connections"]
    assert [c["to_label"] for c in adj_die] == ["Spreader base"]


def test_check2_conditions_suppressed_vs_active_and_values(ctxs: dict[str, Any]) -> None:
    ctx = ctxs["model"]
    conds = ids_by_name(ctx, "condition")
    parts = {v: k for k, v in ids_by_name(ctx, "part").items()}
    assert set(conds) == set(EX.EXPECTED["conditions"])
    for name, exp in EX.EXPECTED["conditions"].items():
        res = ok(ctx, "inspect_object", {"object_id": conds[name]})
        props = res["object"]["properties"]
        assert props["condition_kind"] == exp["kind"]
        assert props["state"] == ("active" if exp["active"] else "suppressed")
        assert props["applied"] is exp["active"]
        owners = [parts[a["to_id"]] for a in res["attached"] if a["relation"] == "applied_to"]
        assert owners == exp["owners"]
        if "value_K" in exp:
            assert props["values"]["T"]["value"] == exp["value_K"]
        if "value_W_m2" in exp:
            assert props["values"]["q"]["value"] == exp["value_W_m2"]
        if "h" in exp:
            assert props["values"]["h"]["value"] == exp["h"]
            assert props["values"]["T_inf"]["value"] == exp["T_inf"]
    supp = ok(ctx, "inspect_object", {"name": "Fin side convection"})["object"]
    assert "Suppressed: not applied to the model." in supp["limitations"]


def test_check2_exterior_coverage_matches_construction(ctxs: dict[str, Any]) -> None:
    ctx = ctxs["model"]
    names = {v: k for k, v in ids_by_name(ctx, "part").items()}
    page = ok(ctx, "list_objects", {"kind": "exterior_segment", "limit": 100})
    uncovered = []
    with_suppressed = 0
    for o in page["objects"]:
        if o["status"] != "uncovered":
            continue
        obj = ok(ctx, "inspect_object", {"object_id": o["id"]})
        owner = [a["to_id"] for a in obj["attached"] if a["relation"] == "owned_by"]
        uncovered.append((names[owner[0]], round(obj["object"]["properties"]["length_m"], 9)))
        assert any("not an explicitly assigned insulation" in x
                   for x in obj["object"]["limitations"])
        with_suppressed += obj["object"]["properties"]["suppressed_condition_count"]
    assert sorted(uncovered) == sorted((o, round(n, 9)) for o, n in EX.EXPECTED["uncovered"])
    assert with_suppressed == 1  # the fin's right side: only a suppressed condition
    overview = ok(ctx, "inspect_model", {})
    cov = overview["exterior_coverage"]
    assert cov["uncovered"] == 8 and cov["uncovered_with_suppressed_condition"] == 1
    assert cov["explicit_insulation"] == 1 and cov["with_active_condition"] == 3
    assert "not an explicitly assigned insulation" in cov["solver_default"]
    # Independent core query: the coverage audit agrees on the uncovered curves.
    m = api.load(str(ctx.snapshot["meta"]["source"]["path"]))
    b = api.build(m)
    core = sorted((u["part_name"], round(float(b.curves[int(u["curve"])].measure), 9))
                  for u in api.coverage_audit(m, b)["uncovered_exteriors"])
    assert core == sorted(uncovered)


def test_check2_study_revision_and_provenance(ctxs: dict[str, Any]) -> None:
    ov = ok(ctxs["study"], "inspect_model", {})
    assert ov["source"]["source_kind"] == "imported study"
    assert isinstance(ov["source"]["revision"], int) and ov["source"]["revision"] > 1
    power = ok(ctxs["study"], "inspect_object", {"name": "Die power"})["object"]
    assert power["properties"]["values"]["q"]["value"] == EX.Q_DIE  # the applied change
    ov_m = ok(ctxs["model"], "inspect_model", {})
    assert ov_m["source"]["revision"] is None and "No study revision" in ov_m["source"][
        "revision_note"]


def test_check2_outside_two_slab_assumptions_axisymmetric_legacy_contacts(
    ctxs: dict[str, Any],
) -> None:
    ctx = ctxs["pump"]
    ov = ok(ctx, "inspect_model", {})
    assert ov["analysis"]["axisymmetric"] is True and ov["analysis"]["depth"]["value_m"] is None
    contacts = ok(ctx, "list_objects", {"kind": "contact"})["objects"]
    assert len(contacts) == 6
    seat = ok(ctx, "inspect_object", {"name": "main_seat", "kind": "contact"})["object"]
    # Legacy contact without declared sides: owners come from built topology, labeled so.
    assert seat["properties"]["sides_from"] == "built topology"
    sides = ok(ctx, "trace_connections", {"object_id": seat["id"], "relation": "side"})
    assert sorted(c["to_label"] for c in sides["connections"]) == ["casing", "flange_inner"]
    assert all("built topology" in c["provenance"] for c in sides["connections"])


def test_check2_sources_unchanged_no_writes_no_network_no_solver(
    sources: dict[str, Any], ctxs: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from thermalfea.study import workbench as wb
    from thermalfea.study.openrouter_adapter import OpenRouterConfig

    def _blocked(*a: Any, **k: Any) -> Any:
        raise AssertionError("solver/mesher must not run")

    monkeypatch.setattr(api, "solve", _blocked)
    monkeypatch.setattr(api, "mesh", _blocked)
    real_connect = socket.socket.connect

    def _loopback_only(self: socket.socket, addr: Any) -> Any:
        host = addr[0] if isinstance(addr, tuple) else addr
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"outbound connection attempted: {host}")
        return real_connect(self, addr)

    monkeypatch.setattr(socket.socket, "connect", _loopback_only)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    srv = wb.create_workbench_server(
        lambda _s: export_model_file_snapshot(sources["paths"]["model"]),
        live_config=OpenRouterConfig(api_key=None, model=None),
        profile_store_path=tmp_path / "p.json", runner_output_root=tmp_path / "runs",
        suite_store_path=tmp_path / "s.json", catalog_fetcher=None)
    import http.client
    import threading

    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        port = srv.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("GET", "/api/snapshot")
        snap = json.loads(conn.getresponse().read())
        conn.request("GET", "/api/live/status")
        status = json.loads(conn.getresponse().read())
        assert status["credentials_ready"] is False if "credentials_ready" in status else True
        body = json.dumps({"snapshot_handle": snap["meta"]["snapshot_handle"],
                           "tool": "trace_connections",
                           "arguments": {"name": "Power die"}}).encode()
        conn.request("POST", "/api/live/inspect", body,
                     {"Content-Type": "application/json", "Host": f"127.0.0.1:{port}",
                      "X-ThermalFEA-Token": status["csrf_token"]})
        res = json.loads(conn.getresponse().read())
        assert res["ok"] and res["local_only"] is True
        assert {c["to_label"] for c in res["result"]["connections"]} >= {"Die attach",
                                                                         "Spreader base"}
    finally:
        srv.shutdown()
        srv.server_close()
    for key, p in sources["paths"].items():
        assert _tree_digest(p) == sources["before"][key], f"{key} source changed"


# ------------------------------------------------------------------------- Check 3


def test_check3_two_pages_without_duplicates_and_cursor_binding(ctxs: dict[str, Any]) -> None:
    ctx = ctxs["model"]
    all_ids = ctx.index.object_ids()
    seen: list[str] = []
    res = ok(ctx, "list_objects", {"limit": 7})
    pages = 1
    while True:
        seen += [o["id"] for o in res["objects"]]
        if res["complete"]:
            break
        assert res["next_cursor"] and "partial" in res["limitations"][0]
        res = ok(ctx, "list_objects", {"limit": 7, "cursor": res["next_cursor"]})
        pages += 1
    assert pages >= 2 and seen == all_ids and len(set(seen)) == len(seen)
    first = ok(ctx, "list_objects", {"limit": 7})
    cur = first["next_cursor"]
    # Same cursor, different query or snapshot: refused, not reinterpreted.
    for bad_args, target in (({"limit": 8, "cursor": cur}, ctx),
                             ({"kind": "part", "limit": 7, "cursor": cur}, ctx),
                             ({"limit": 7, "cursor": cur}, ctxs["study"]),
                             ({"limit": 7, "cursor": cur[:-2] + "AA"}, ctx),
                             ({"limit": 7, "cursor": "not-a-cursor"}, ctx)):
        out = run(target, "list_objects", bad_args)
        assert out["ok"] is False and out["result"]["outcome"] == "invalid_arguments"
    forged = base64.urlsafe_b64encode(json.dumps({"o": 0, "k": "x"}).encode()).decode()
    assert run(ctx, "list_objects", {"limit": 7, "cursor": forged})["ok"] is False


def test_check3_exact_id_unique_name_ambiguous_and_zero_matches(ctxs: dict[str, Any]) -> None:
    ctx = ctxs["pump"]
    amb = run(ctx, "inspect_object", {"name": "casing"})
    assert amb["ok"] is False and amb["result"]["outcome"] == "ambiguous"
    kinds = sorted(c["kind"] for c in amb["result"]["candidates"])
    assert kinds == ["named_region", "part"]  # never a guessed target
    part = ok(ctx, "inspect_object", {"name": "casing", "kind": "part"})
    assert part["resolution"]["resolved_by"] == "unique_exact_name"
    pid = part["object"]["id"]
    by_id = ok(ctx, "inspect_object", {"object_id": pid})
    assert by_id["resolution"]["resolved_by"] == "exact_id"
    # No fuzzy match: a case variant is not found, and a bad ID never falls back to names.
    assert run(ctx, "inspect_object", {"name": "Casing"})["result"]["outcome"] == "not_found"
    assert run(ctx, "inspect_object", {"object_id": "casing"})["result"]["outcome"] == "not_found"
    zero = ok(ctx, "list_objects", {"kind": "exterior_segment", "query": "no-such-thing"})
    assert zero["total_matching"] == 0 and zero["complete"] and "Zero objects" in zero["note"]


def test_check3_synthetic_duplicate_part_names_yield_candidates() -> None:
    facts = {
        "schema": FACTS_SCHEMA,
        "analysis": {"analysis": "planar", "axisymmetric": False, "solution_kind": "steady",
                     "transient": None, "depth": {"value_m": 0.01, "basis": "x"},
                     "section_plane": "x–y (planar)", "units": "SI (m, K, W)"},
        "parts": [{"id": f"{i:032x}", "name": "Twin", "status": "resolved", "selection_ids": [],
                   "surface_tags": [i], "regions": [], "section_area_m2": 1e-4}
                  for i in (1, 2)],
        "materials": [], "shared_boundaries": [], "contacts": [], "conditions": [],
        "exterior_segments": [], "named_regions": [], "coverage_totals": {},
        "audit_gaps": [], "unsupported": [],
    }
    snap = {"meta": {"source": {"kind": "tfea"}}, "geometry": {}, "study": {},
            "inspection": facts}
    ctx = make_import_source(snap, InspectionIndex(snap, "snap-synthetic"))
    out = run(ctx, "trace_connections", {"name": "Twin"})
    assert out["result"]["outcome"] == "ambiguous"
    assert [c["id"] for c in out["result"]["candidates"]] == [f"{1:032x}", f"{2:032x}"]
    assert "missing" in json.dumps(ok(ctx, "inspect_object", {"object_id": f"{1:032x}"}))


@pytest.mark.parametrize("tool,args", [
    ("inspect_model", {"x": 1}),
    ("inspect_model", []),
    ("list_objects", {"limit": True}),
    ("list_objects", {"limit": 0}),
    ("list_objects", {"limit": 101}),
    ("list_objects", {"limit": "5"}),
    ("list_objects", {"kind": "parts"}),
    ("list_objects", {"query": ""}),
    ("list_objects", {"path": "C:/x.tfea"}),
    ("inspect_object", {}),
    ("inspect_object", {"object_id": "a", "name": "b"}),
    ("inspect_object", {"object_id": "a", "kind": "part"}),
    ("inspect_object", {"name": "   "}),
    ("inspect_object", {"name": 5}),
    ("inspect_object", {"name": "x", "snapshot_id": "snap-1"}),
    ("trace_connections", {"name": "Power die", "relation": "heat_flows_to"}),
    ("trace_connections", {"name": "Power die", "limit": 1.5}),
    ("trace_connections", {"name": "Power die", "revision": 3}),
])
def test_check3_bad_arguments_are_rejected(ctxs: dict[str, Any], tool: str, args: Any) -> None:
    out = run(ctxs["model"], tool, args)
    assert out["ok"] is False and out["result"]["outcome"] == "invalid_arguments", out


def test_check3_stale_ids_after_reload_are_never_rebound(
    sources: dict[str, Any], tmp_path: Path
) -> None:
    src = tmp_path / "reload.tfea"
    shutil.copy2(sources["paths"]["model"], src)
    cache = SnapshotCache()
    first = cache.get(cache.put(export_model_file_snapshot(src))).inspection
    old_die = ids_by_name(first, "part")["Power die"]
    old_seg = next(o["id"] for o in ok(first, "list_objects", {"kind": "exterior_segment"})[
        "objects"] if o["status"] == "uncovered")
    # Give the die a new persistent UID (same name) and save, as a re-created part would.
    m = api.load(src)
    die = next(p for p in m.parts if p.name == "Power die")
    old_uid, die.uid = die.uid, "0123456789abcdef0123456789abcdef"
    for r in m.regions:
        if r.part_id == old_uid:
            r.part_id = die.uid
    for c in m.contacts:
        c.sides = [die.uid if s == old_uid else s for s in c.sides]
    api.save(m, src)
    second = cache.get(cache.put(export_model_file_snapshot(src))).inspection
    assert second.index.snapshot_id != first.index.snapshot_id
    new_die = ids_by_name(second, "part")["Power die"]
    assert new_die != old_die
    stale = run(second, "inspect_object", {"object_id": old_die})
    assert stale["ok"] is False and stale["result"]["outcome"] == "stale_reference"
    assert "not rebound" in stale["result"]["error"]
    # A build-local ID that still exists is only valid within its own build scope.
    assert second.index.get(old_seg) is None or "build-local" in second.index.get(
        old_seg).id_scope
    # The first load's index is frozen: disk changes after loading do not alter it.
    assert first.index.get(old_die) is not None
