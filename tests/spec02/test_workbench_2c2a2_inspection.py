"""2C.2A.2 Check 5 (part 1): inspection scope and engineering diagnostics.

Pump values come from Regression-Cases.json and are checked against an independent
geometric calculation (Pappus: A = sum 2*pi*r_mid*ds over the stored boundary points), not
against the inspection code itself. Objects are resolved by name through the tools, never by
snapshot ID or edge number alone. The planar heat spreader comes from the example's own
construction constants. Offline, read-only.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from test_workbench_2c2a_context import EX
from wb2c2a import pump_snapshot

from thermalfea.study.workbench import export_model_file_snapshot
from thermalfea.study.workbench_inspection import (
    FACTS_SCHEMA,
    RESULT_SCHEMA_VERSION,
    TOOL_SCHEMA_VERSION,
    InspectionIndex,
    inspection_tool_catalog,
    make_import_source,
    run_local_tool,
)
from thermalfea.study.workbench_sharing import build_share_preview

VEC = json.loads(
    (Path(__file__).parent / "golden" / "regression_cases_2c2a2.json").read_text(encoding="utf-8")
)["pump"]
REL = 1e-9


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture(scope="module")
def pump(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], Any]:
    snap = pump_snapshot(tmp_path_factory.mktemp("pump"))
    idx = InspectionIndex(snap, "snap-pump")
    return snap, make_import_source(snap, idx)


@pytest.fixture(scope="module")
def spreader(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], Any]:
    paths = EX.write_examples(tmp_path_factory.mktemp("hs") / "ex")
    snap = export_model_file_snapshot(paths["model"])
    idx = InspectionIndex(snap, "snap-hs")
    return snap, make_import_source(snap, idx)


def call(src: Any, tool: str, **args: Any) -> dict[str, Any]:
    st, res = run_local_tool(src, tool, args)
    assert st == 200, res
    return res["result"]


def obj(src: Any, name: str, kind: str | None = None) -> dict[str, Any]:
    r = call(src, "inspect_object", name=name, **({"kind": kind} if kind else {}))
    assert r["outcome"] == "ok", r
    return r


def pappus_area(points: list[list[float]]) -> float:
    """Independent surface of revolution of an r-z polyline about the z axis."""
    a = 0.0
    for (r0, z0), (r1, z1) in zip(points, points[1:], strict=False):
        a += 2.0 * math.pi * 0.5 * (r0 + r1) * math.hypot(r1 - r0, z1 - z0)
    return a


def curve_points(snap: dict[str, Any], tag: int) -> list[list[float]]:
    return next(c["points"] for c in snap["geometry"]["curves"] if c["tag"] == tag)


# ---------------------------------------------------------------------------
# Versions and contracts
# ---------------------------------------------------------------------------


def test_versions_and_unchanged_tool_definitions(pump: Any) -> None:
    snap, src = pump
    assert FACTS_SCHEMA == "workbench-inspection/3"
    assert RESULT_SCHEMA_VERSION == "workbench-inspect-results/3"
    assert TOOL_SCHEMA_VERSION == "workbench-inspect-tools/2"  # definitions unchanged
    names = [s["function"]["name"] for s in inspection_tool_catalog().wire_schemas]
    assert names == ["inspect_model", "list_objects", "inspect_object", "trace_connections"]
    r = call(src, "inspect_model")
    assert r["result_version"] == RESULT_SCHEMA_VERSION and r["tool_version"] == \
        TOOL_SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Pump reference values (axisymmetric)
# ---------------------------------------------------------------------------


def test_pump_casing_material_and_section_area(pump: Any) -> None:
    _snap, src = pump
    casing = obj(src, "casing", "part")["object"]
    p = casing["properties"]
    assert p["section_area_m2"] == pytest.approx(VEC["casing_section_area_m2"], rel=1e-6)
    assert p["section_area_is_heat_flow_area"] is VEC["section_area_is_heat_flow_area"]
    mat_id = p["material_ids"][0]
    mat = call(src, "inspect_object", object_id=mat_id)["object"]
    assert mat["label"] == VEC["casing_material"]
    assert mat["properties"]["k"] == {"representation": "constant",
                                      "value": VEC["casing_k_W_mK"], "unit": "W/(m·K)"}
    assert mat["properties"]["user_count"] == VEC["material_part_count"]
    assert mat["properties"]["value_kinds"]["k"] == "constant"
    # Optional null thickness: axisymmetric, so none is recorded, and that is not zero.
    assert p["thickness_m"] == []
    assert "not a zero thickness" in p["thickness_basis"]


def test_pump_contact_area_and_resistance_independently(pump: Any) -> None:
    snap, src = pump
    c = obj(src, VEC["contact"], "contact")["object"]
    p = c["properties"]
    assert p["conductance"]["value"] == VEC["conductance_W_m2K"]
    assert p["conductance_basis"] == "prescribed model input"
    assert p["area_m2"] == pytest.approx(VEC["physical_area_m2"], rel=REL)
    assert p["area_basis"] == VEC["area_basis"]
    assert p["resistance_K_W"] == pytest.approx(VEC["resistance_K_W"], rel=REL)
    d = p["resistance_derivation"]
    assert d["formula"] == "R = 1/(h·A)" and d["solved_result"] is False
    # Independent: Pappus over the stored boundary points of the contact's curve(s).
    idx = src.index
    tags = next(x["curve_tags"] for x in idx._facts["contacts"] if x["id"] == c["id"])
    indep = sum(pappus_area(curve_points(snap, t)) for t in tags)
    assert indep == pytest.approx(VEC["physical_area_m2"], rel=1e-9)
    assert 1.0 / (VEC["conductance_W_m2K"] * indep) == pytest.approx(VEC["resistance_K_W"],
                                                                     rel=1e-9)
    length = sum(sum(math.dist(a, b) for a, b in zip(pts, pts[1:], strict=False))
                 for pts in (curve_points(snap, t) for t in tags))
    assert p["length_m"] == pytest.approx(length, rel=1e-9)


def test_pump_reference_exterior_segment_by_area_not_tag(pump: Any) -> None:
    snap, src = pump
    pages, cursor = [], None
    while True:
        args: dict[str, Any] = {"kind": "exterior_segment", "limit": 100}
        if cursor:
            args["cursor"] = cursor
        r = call(src, "list_objects", **args)
        pages.append(r)
        cursor = r["next_cursor"]
        if not cursor:
            break
    hits = []
    for page in pages:
        for o in page["objects"]:
            d = call(src, "inspect_object", object_id=o["id"])["object"]["properties"]
            if d["area_m2"] and abs(d["area_m2"] - VEC["reference_exterior_c54_area_m2"]) < 1e-9:
                hits.append(d)
    assert len(hits) == 1
    seg = hits[0]
    assert seg["area_basis"] == "geometry_axisymmetric_revolution" and seg["owner_part_id"]
    indep = pappus_area(curve_points(snap, seg["curve_tag"]))
    assert indep == pytest.approx(VEC["reference_exterior_c54_area_m2"], rel=1e-9)


def test_part_overview_links_contact_without_declaring_it_absent(pump: Any) -> None:
    _snap, src = pump
    r = obj(src, "casing", "part")
    scope = r["scope"]
    assert scope["view"] == "detailed_object"
    assert any("properties of related objects" in x for x in scope["not_included"])
    assert "inspect_object" in scope["references"]
    assert "does not mean every engineering quantity" in scope["missing_meaning"]
    links = [a for a in r["attached"] if a["to_kind"] == "contact"]
    assert links, "the part links its contacts"
    for a in links:  # references only: no conductance in the parent's view
        assert set(a) <= {"relation", "to_id", "to_kind", "to_label", "state", "provenance",
                          "details"}
    target = next(a for a in links if a["to_label"] == VEC["contact"])
    detail = call(src, "inspect_object", object_id=target["to_id"])
    assert detail["object"]["properties"]["conductance"]["value"] == VEC["conductance_W_m2K"]
    assert detail["object"]["missing"] == []


def test_scope_on_every_view_and_pagination(pump: Any) -> None:
    _snap, src = pump
    ov = call(src, "inspect_model")
    assert ov["scope"]["view"] == "model_overview"
    cov = ov["exterior_coverage"]
    assert cov["parts_with_uncovered_segments"] == len(cov["uncovered_by_owner"])
    assert sum(r["segments"] for r in cov["segments_by_owner"]) == cov["exterior_segments"]
    page = call(src, "list_objects", kind="part", limit=2)
    assert page["complete"] is False and page["next_cursor"]
    assert page["scope"]["complete_for"] == "this page of the query only"
    assert "limitations" in page
    last = call(src, "list_objects", kind="part", limit=100)
    assert last["scope"]["complete_for"] == "all objects matching this query"
    tr = call(src, "trace_connections", name="casing", kind="part", limit=1)
    assert tr["scope"]["view"] == "relationships"
    assert tr["scope"]["complete_for"].startswith("this page")
    # Unknown / unsupported: rejected arguments and declared unavailable data stay explicit.
    bad = call(src, "list_objects", kind="mesh_node")
    assert bad["outcome"] == "invalid_arguments"
    assert any("Finite-element results" in u for u in ov["unavailable"])


def test_pump_input_range_is_labelled_as_inputs(pump: Any) -> None:
    _snap, src = pump
    rng = call(src, "inspect_model")["analysis"]["input_temperature_range"]
    assert rng["min_K"] <= rng["max_K"]
    assert "not the solved temperature range" in rng["describes"]


# ---------------------------------------------------------------------------
# Planar heat spreader: area basis, material table, suppressed exterior
# ---------------------------------------------------------------------------


def test_planar_contact_and_exterior_area_basis(spreader: Any) -> None:
    _snap, src = spreader
    depth = EX.DEPTH_M
    c = obj(src, "Die attach", "contact")["object"]["properties"]
    width = (EX.DIE[2] - EX.DIE[0]) * EX.MM  # attach seam spans the die width
    assert c["area_basis"] == "geometry_planar_thickness"
    assert c["length_m"] == pytest.approx(width, rel=1e-9)
    assert c["area_m2"] == pytest.approx(width * depth, rel=1e-9)
    assert c["resistance_K_W"] == pytest.approx(1.0 / (EX.H_ATTACH * width * depth), rel=1e-9)
    part = obj(src, "Power die", "part")["object"]["properties"]
    assert part["thickness_m"] == [pytest.approx(depth)]
    assert part["thickness_basis"].startswith("out-of-plane depth")
    segs = call(src, "list_objects", kind="exterior_segment", limit=100)["objects"]
    one = call(src, "inspect_object", object_id=segs[0]["id"])["object"]["properties"]
    assert one["area_basis"] == "geometry_planar_thickness"
    assert one["area_m2"] == pytest.approx(one["length_m"] * depth, rel=1e-9)


def test_material_table_domain_and_input_range_check(spreader: Any) -> None:
    _snap, src = spreader
    m = obj(src, "Silicon die", "material")["object"]["properties"]
    k = m["k"]
    assert k["representation"] == "table" and m["value_kinds"]["k"] == "table"
    assert k["domain"]["min"] == EX.K_SI_TABLE[0][0] and k["domain"]["max"] == \
        EX.K_SI_TABLE[0][-1] and k["domain"]["unit"] == "K"
    assert k["beyond_domain"] == "end values held"
    rc = m["input_range_check"]
    # Active inputs: cold plate 313.15 K and fin-top ambient 298.15 K (the suppressed side
    # convection is not an input). 298.15 K lies below the table's first point (300 K).
    assert rc["input_temperature_range_K"] == [EX.T_AMB, EX.T_PLATE]
    assert rc["result"] == "inputs_extend_beyond_table_domain"
    assert "solved temperatures are not known" in rc["note"]
    alu = obj(src, "Aluminium 6061", "material")["object"]["properties"]
    assert "input_range_check" not in alu  # constant k: no table, no check


def test_suppressed_condition_covers_nothing(spreader: Any) -> None:
    _snap, src = spreader
    sup = obj(src, "Fin side convection", "condition")["object"]["properties"]
    assert sup["state"] == "suppressed" and sup["covered_exterior_segment_count"] == 0
    assert "covers no segment" in sup["coverage_note"]
    top = obj(src, "Fin top convection", "condition")["object"]["properties"]
    assert top["covered_exterior_segment_count"] >= 1 and top["affected_part_count"] == 1
    ov = call(src, "inspect_model")["exterior_coverage"]
    assert ov["uncovered_with_suppressed_condition"] >= 1


# ---------------------------------------------------------------------------
# Sharing, projection and canaries
# ---------------------------------------------------------------------------


def test_sharing_review_lists_new_fields_and_projection_covers_them(spreader: Any) -> None:
    snap, src = spreader
    prev = build_share_preview(src, local_label="spreader.tfea")
    fields = {c["kind"]: c["fields"] for c in prev["eligible"]["categories"]}
    assert any("derived resistance" in f for f in fields["contact"])
    assert any("table input domain" in f for f in fields["material"])
    assert prev["eligible"]["analysis"]["input_temperature_range"] is not None
    proj = json.dumps(src.index.projection)
    assert "resistance_derivation" in proj and "input_range_check" in proj
    blob = json.dumps([call(src, t) for t in ("inspect_model",)]
                      + [obj(src, n) for n in ("Die attach", "Silicon die", "Power die")])
    assert "spreader.tfea" not in blob and ":\\\\" not in blob and "/tmp" not in blob
