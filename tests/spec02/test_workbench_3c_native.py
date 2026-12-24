"""3C general models through the study service: draft, review, mesh, jobs, results, files."""

from __future__ import annotations

import base64
import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from thermalfea.core.errors import ModelError
from thermalfea.materials.library import user_library_path
from thermalfea.study.methods.refcheck import slab_inputs
from thermalfea.study.workbench import build_workbench_snapshot
from thermalfea.study.workbench_study import WritableStudyService


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


class Tab:
    """One browser tab: adds the handle, the lease and the draft sequence to every request."""

    def __init__(self, root: Path) -> None:
        self.svc = WritableStudyService(
            root, build_lock=threading.Lock(), require_freshness=True,
            snapshot_builder=lambda m, b, src: build_workbench_snapshot(m, b, source=src))
        self.auth: dict[str, Any] = {}
        self.seq = 0

    def call(self, name: str, body: dict[str, Any] | None = None, status: int = 200
             ) -> dict[str, Any]:
        self.seq += 1
        got, out = self.svc.routes()[f"/api/study/{name}"](
            {**self.auth, "draft_seq": self.seq, **(body or {})})
        json.dumps(out, allow_nan=False)  # every reply is plain JSON
        assert got == status, (name, got, out.get("error"), out.get("error_code"))
        if "lease" in out:
            self.auth = {"study_handle": out["study"]["handle"], "lease": out["lease"]}
            self.seq = out["study"]["draft_seq"]
        return out

    def edit(self, *operations: dict[str, Any], status: int = 200) -> dict[str, Any]:
        return self.call("model/edit", {"operations": list(operations), "label": "test"}, status)

    def save(self) -> int:
        view = self.call("model/review")
        assert view["ok"], view["issues"]
        pv = view["preview"]
        assert not pv["blocking"]
        out = self.call("apply", {
            "proposal_id": pv["proposal_id"], "candidate_hash": pv["candidate_hash"],
            "expected_revision": pv["base_revision"], "operation_id": f"apply-{self.seq:06d}"})
        return out["revision"]

    def run(self, **prepare: Any) -> str:
        plan = self.call("run/prepare", prepare)["run_plan"]
        assert plan["ready"], plan["problems"]
        rid = self.call("run/submit", {"plan_id": plan["plan_id"],
                                       "plan_digest": plan["plan_digest"]})["run_id"]
        for _ in range(600):
            job = self.call("run/status")["jobs"]
            if job["active"] is None and job["job"]["final"]:
                assert job["job"]["phase"] == "verified", job["job"]
                return rid
            time.sleep(0.1)
        raise AssertionError("the job did not finish")


def mm(v: float) -> dict[str, Any]:
    return {"value": v, "unit": "mm"}


def kelvin(v: float) -> dict[str, Any]:
    return {"value": v, "unit": "K"}


def two_parts(contact: bool = True, size: float = 5) -> list[dict[str, Any]]:
    """The owner's two 50 x 40 x 10 mm parts, 400 K left, 300 K right."""
    ops: list[dict[str, Any]] = [
        {"op": "add_geometry", "kind": "rectangle", "id": "left", "fields": {
            "x": mm(0), "y": mm(0), "width": mm(50), "height": mm(40)}},
        {"op": "add_geometry", "kind": "rectangle", "id": "right", "fields": {
            "x": mm(50), "y": mm(0), "width": mm(50), "height": mm(40)}},
        {"op": "add_material", "name": "Solid", "fields": {
            "k": {"value": 50, "unit": "W/(m·K)"}}},
        {"op": "add_part", "name": "Left part", "target": {"geometry": ["left"]},
         "material": "Solid", "thickness": mm(10)},
        {"op": "add_part", "name": "Right part", "target": {"geometry": ["right"]},
         "material": "Solid", "thickness": mm(10)},
        {"op": "add_load", "kind": "fixed_temperature", "name": "Hot side",
         "target": {"part": "Left part", "status": "exterior", "x": [0, 0], "unit": "mm"},
         "fields": {"T": kelvin(400)}},
        {"op": "add_load", "kind": "fixed_temperature", "name": "Cold side",
         "target": {"part": "Right part", "status": "exterior", "x": [100, 100], "unit": "mm"},
         "fields": {"T": kelvin(300)}},
        {"op": "set_mesh", "fields": {"global_size": mm(size)}},
    ]
    if contact:
        ops.append({"op": "add_contact", "name": "Joint",
                    "target": {"between": ["Left part", "Right part"]},
                    "conductance": {"value": 1000, "unit": "W/(m²·K)"}})
    return ops


def heat(tab: Tab, rid: str) -> dict[str, float]:
    flows = tab.call("result/heat_flows", {"run_id": rid})["result"]["flows"]
    return {f["name"]: f["value_W"] for f in flows}


@pytest.fixture()
def tab(tmp_path: Path):
    t = Tab(tmp_path / "studies")
    t.call("create", {"title": "Two parts"})
    yield t
    t.svc.shutdown()


def test_two_parts_contact_then_drilled_and_refined(tab: Tab) -> None:
    out = tab.edit(*two_parts())
    assert out["model"]["errors"] == 0, out["model"]["issues"]
    assert tab.save() == 1
    mesh = tab.call("mesh")["inspection"]["current"]
    assert mesh["general"]["families"] == {"T3": mesh["general"]["cells"]}
    r1 = tab.run()
    q = heat(tab, r1)
    # A = 0.0004 m2; 2.5 K/W in each solid and in the contact: Q = 100 / 7.5
    assert q["Hot side"] == pytest.approx(100 / 7.5, rel=1e-9)
    assert q["Cold side"] == pytest.approx(-100 / 7.5, rel=1e-9)
    joint = tab.call("result/contacts", {"run_id": r1})["result"]["contacts"][0]
    sides = {s["part_name"]: s["mean"]["value"] for s in joint["sides"]}
    assert sides["Left part"] == pytest.approx(400 - 100 / 3, abs=1e-6)
    assert sides["Right part"] == pytest.approx(300 + 100 / 3, abs=1e-6)

    # a drilled hole in the left part: named references must survive or be reported
    out = tab.edit({"op": "cut_hole", "object": "left", "x": mm(43), "y": mm(20),
                    "radius": mm(5)})
    model = out["model"]
    assert model["build"]["ok"]
    lost = [i for i in model["issues"] if i["severity"] == "error"]
    assert not lost, lost
    out = tab.edit(
        {"op": "set_mesh_rule", "rule": "part_sizes", "target": "Left part", "size": mm(2)},
        {"op": "set_refinement", "target": {"name": "Rim", "part": "Left part",
                                            "status": "exterior", "x": [38, 48], "y": [15, 25],
                                            "unit": "mm"},
         "size_min": mm(0.25), "size_max": mm(2), "dist_min": mm(0.5), "dist_max": mm(8)})
    plan = out["model"]["mesh_plan"]
    assert {s["part"]: s["target_m"] for s in plan["surfaces"]} == {
        "Left part": pytest.approx(0.002), "Right part": pytest.approx(0.005)}
    assert tab.save() == 2
    general = tab.call("mesh")["inspection"]["current"]["general"]
    rim = next(b for b in general["controlled_boundaries"] if b["rule"] == "refinement")
    assert rim["sides"]["max_m"] < 0.0003
    r2 = tab.run()
    q2 = heat(tab, r2)
    assert 0 < q2["Hot side"] < q["Hot side"]
    assert q2["Hot side"] + q2["Cold side"] == pytest.approx(0, abs=1e-6)

    cmp_ = tab.call("result/compare", {"run_ids": [r1, r2], "loads": ["Hot side"]})
    assert cmp_["eligible"] and cmp_["baseline"]["run_id"] == r1

    # restart: same history, no new job
    jobs = len(tab.call("state")["runs"])
    key = tab.call("state")["study"]["study_key"]
    tab.call("close")
    view = tab.call("reopen", {"study_key": key})
    assert len(view["runs"]) == jobs == 2
    assert view["study"]["model_state"] == "solved"
    assert heat(tab, r2) == q2


def test_perfect_joint_control(tab: Tab) -> None:
    tab.edit(*two_parts(contact=False))
    tab.save()
    rid = tab.run()
    assert heat(tab, rid)["Hot side"] == pytest.approx(20.0, rel=1e-9)
    at = tab.call("result/probe", {"run_id": rid, "x_m": 0.05, "y_m": 0.02})["result"]
    values = [s["values"]["temperature"]["value"] for s in at["sides"]]
    assert values == pytest.approx([350.0] * len(values), abs=1e-7)


def test_draft_is_stored_and_the_owner_chooses(tab: Tab, tmp_path: Path) -> None:
    tab.edit(*two_parts())
    tab.edit({"op": "edit_load", "load": "Hot side", "fields": {"T": ""}})
    model = tab.call("model")["model"]
    assert [u["field"] for u in model["unresolved"]] == ["T"]
    key = tab.call("state")["study"]["study_key"]
    tab.svc.shutdown()  # a crash or restart: nothing was saved
    other = Tab(tmp_path / "studies")
    view = other.call("reopen", {"study_key": key})
    assert view["study"]["saved_revision"] == 0
    assert view["native"]["recovery"]["steps"] == ["test", "test"]
    other.edit(*two_parts(), status=409)  # the choice comes first
    model = other.call("model/recover", {"choice": "continue"})["model"]
    assert [u["field"] for u in model["unresolved"]] == ["T"]
    assert model["undo"] == ["test", "test"]
    # an incomplete revision may be saved, but not solved
    assert other.save() == 1
    plan = other.call("run/prepare")["run_plan"]
    assert not plan["ready"] and plan["problems"][0]["code"] == "unresolved-input"
    other.edit({"op": "edit_load", "load": "Hot side", "fields": {"T": kelvin(410)}})
    other.call("model/undo")
    assert not other.call("model")["model"]["dirty"]
    other.svc.shutdown()


def test_undo_redo_restore_units_and_refused_batch(tab: Tab) -> None:
    tab.edit(*two_parts())
    before = tab.call("model")["model"]
    bad = tab.edit({"op": "edit_load", "load": "Hot side", "fields": {"T": kelvin(500)}},
                   {"op": "edit_load", "load": "nothing", "fields": {}}, status=422)
    assert bad["operation_index"] == 1
    assert tab.call("model")["model"] == before
    tab.save()
    r1 = tab.call("state")["study"]
    tab.edit({"op": "set_units", "units": {"length": "mm", "temperature": "degC"}})
    state = tab.call("state")
    assert not state["native"]["dirty"] and state["study"]["baseline_hash"] == r1["baseline_hash"]
    assert tab.call("model")["model"]["units"]["length"] == "mm"
    tab.edit({"op": "edit_load", "load": "Hot side", "fields": {"T": kelvin(500)}})
    assert tab.save() == 2
    out = tab.call("model/restore", {"revision": 1})
    assert out["model"]["undo"] == ["Restore Rev1"]
    assert tab.save() == 3
    revs = tab.call("state")["revisions"]
    assert revs[0]["model_hash"] == revs[2]["model_hash"]


def test_broken_geometry_names_the_feature_and_blocks_saving(tab: Tab) -> None:
    tab.edit(*two_parts())
    out = tab.edit({"op": "edit_geometry", "feature": "left", "fields": {"corner_radius": mm(30)}})
    build = out["model"]["build"]
    assert not build["ok"] and build["feature"] == "geometry:left"
    assert out["model"]["drawing"]["stale"] and out["model"]["drawing"]["surfaces"]
    pv = tab.call("model/review")["preview"]
    assert pv["blocking"]
    tab.call("apply", {"proposal_id": pv["proposal_id"], "candidate_hash": pv["candidate_hash"],
                       "expected_revision": 0, "operation_id": "apply-broken"}, 409)
    assert tab.call("state")["study"]["saved_revision"] == 0


def test_a_change_after_the_review_cannot_be_saved(tab: Tab) -> None:
    tab.edit(*two_parts())
    pv = tab.call("model/review")["preview"]
    tab.edit({"op": "edit_load", "load": "Hot side", "fields": {"T": kelvin(420)}})
    tab.call("apply", {"proposal_id": pv["proposal_id"], "candidate_hash": pv["candidate_hash"],
                       "expected_revision": 0, "operation_id": "apply-stale0"}, 409)
    assert tab.call("state")["study"]["saved_revision"] == 0


def test_transient_continuation_matches_an_uninterrupted_run(tab: Tab) -> None:
    solution = {"kind": "transient", "end_time": {"value": 20, "unit": "s"}, "auto_timestep": False,
                "initial_dt": {"value": 1, "unit": "s"}}
    tab.edit(*two_parts(contact=False),
             {"op": "edit_material", "material": "Solid", "fields": {
                 "rho": {"value": 8000, "unit": "kg/m³"},
                 "cp": {"value": 500, "unit": "J/(kg·K)"}}},
             {"op": "set_analysis", "fields": solution},
             {"op": "set_initial", "kind": "uniform", "value": kelvin(300)})
    tab.save()
    first = tab.run()
    source = next((tab.svc.root).glob(f"*/runs/{first}/case.tfea.h5"))
    data = source.read_bytes()
    tab.edit({"op": "set_analysis", "fields": {"end_time": {"value": 40, "unit": "s"}}})
    tab.save()
    plan = tab.call("run/prepare", {"continue_from": first})["run_plan"]
    assert plan["continuation"]["from_time_s"] == pytest.approx(20)
    second = tab.run(continue_from=first)
    assert source.read_bytes() == data  # the parent is untouched
    tab.edit({"op": "rename_object", "object": "material:Solid", "name": "Same solid"})
    tab.save()
    whole = tab.run()
    ask = {"spec": {"type": "point", "x_m": 0.05, "y_m": 0.02, "quantity": "temperature"}}
    a = tab.call("result/history", {"run_id": second, **ask})["result"]
    b = tab.call("result/history", {"run_id": whole, **ask})["result"]
    assert a["series"][0]["values"] == pytest.approx(b["series"][0]["values"], abs=1e-8)
    # a different mesh cannot be continued
    tab.edit({"op": "set_mesh", "fields": {"global_size": mm(4)}},
             {"op": "set_analysis", "fields": {"end_time": {"value": 60, "unit": "s"}}})
    tab.save()
    plan = tab.call("run/prepare", {"continue_from": first})["run_plan"]
    assert not plan["ready"] and "mesh" in plan["continuation"]["problem"]


def test_examples_exports_and_portable_copy(tab: Tab) -> None:
    ids = [e["id"] for e in tab.call("files/examples")["examples"]]
    assert "V-35" in ids
    view = tab.call("files/new-from", {"source": "example", "id": "V-35"})
    assert view["study"]["saved_revision"] == 0 and view["native"]["dirty"]
    tab.save()
    rid = tab.run()
    for kind, extra, head in (("nodal_csv", {}, b""), ("vtu", {}, b"<?xml"),
                              ("contour_image", {"quantity": "T"}, b"\x89PNG"),
                              ("report_html", {}, b"<!DOCTYPE")):
        out = tab.call(f"export/{kind}", {"run_id": rid, **extra})
        raw = base64.b64decode(out["file"]["data_base64"])
        assert raw.lower().startswith(head.lower()) and len(raw) == out["file"]["bytes"]
        assert out["trace"]["run_id"] == rid and out["trace"]["revision"] == 1
    zipped = tab.call("export/portable", {"include_results": True})["file"]
    up = tab.call("files/upload", {"name": "copy.zip", "data_base64": zipped["data_base64"]})
    copy = tab.call("files/new-from", {"source": "asset", "id": up["asset"]["id"],
                                       "title": "Copy"})
    assert copy["study"]["title"] == "Copy" and copy["study"]["model_state"] == "solved"
    assert heat(tab, rid)


def test_variants_template_and_checks(tab: Tab) -> None:
    tab.edit(*two_parts())
    tab.call("variants", {"action": "create", "name": "Better joint", "from": "saved"}, 409)
    tab.save()
    rid = tab.run()
    found = tab.call("result/checks", {"run_id": rid})["result"]
    assert found["findings"]
    slabs = next(r for r in found["references"] if r["method"] == "series_slabs")
    assert slabs
    tab.edit({"op": "edit_contact", "contact": "Joint",
              "conductance": {"value": 2000, "unit": "W/(m²·K)"}})
    out = tab.call("variants", {"action": "create", "name": "Better joint", "from": "draft"})
    assert [v["name"] for v in out["variants"]] == ["Better joint"]
    assert out["variants"][0]["changes"]
    tab.call("model/undo")
    assert not tab.call("model")["model"]["dirty"]
    out = tab.call("variants", {"action": "open", "name": "Better joint"})
    assert out["model"]["undo"][0] == "Use variant Better joint"
    assert tab.save() == 2
    r2 = tab.run()
    # 2.5 + 2.5 + 1.25 K/W
    assert heat(tab, r2)["Hot side"] == pytest.approx(16.0, rel=1e-9)
    view = tab.call("files/new-from", {"source": "plate", "title": "Plate"})
    assert view["native"]["dirty"]
    assert tab.save() == 1
    assert sorted(heat(tab, tab.run()).values()) == pytest.approx([-20.0, 20.0], rel=1e-9)


def dxf(width: float, height: float) -> bytes:
    import io

    ezdxf = pytest.importorskip("ezdxf")
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4  # mm
    doc.modelspace().add_lwpolyline(
        [(0, 0), (width, 0), (width, height), (0, height)], close=True)
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode("utf-8")


def test_imported_geometry_survives_the_portable_round_trip(tab: Tab, tmp_path: Path) -> None:
    up = tab.call("files/upload", {"name": "plate.dxf", "data_base64": base64.b64encode(
        dxf(80, 20)).decode()})["asset"]
    seen = tab.call("files/geometry-preview", {"asset": up["id"], "scale": 0.001})
    assert seen["ok"] and seen["bbox_m"] == pytest.approx([0, 0, 0.08, 0.02], abs=1e-6)
    assert seen["curves"]
    tab.edit({"op": "import_geometry", "asset": up["id"], "id": "cad", "scale": 0.001},
             {"op": "add_material", "name": "Solid", "fields": {
                 "k": {"value": 50, "unit": "W/(m·K)"}}},
             {"op": "add_part", "name": "Plate", "target": {"geometry": ["cad"]},
              "material": "Solid", "thickness": mm(10)},
             *({"op": "add_load", "kind": "fixed_temperature", "name": n, "target": {
                 "part": "Plate", "status": "exterior", "x": [x, x], "unit": "mm"},
                 "fields": {"T": kelvin(t)}} for n, x, t in (("Hot", 0, 400), ("Cold", 80, 300))),
             {"op": "set_mesh", "fields": {"global_size": mm(4)}})
    tab.save()
    rid = tab.run()
    # Q = k A dT / L = 50 * (0.02 * 0.01) * 100 / 0.08
    assert heat(tab, rid)["Hot"] == pytest.approx(12.5, rel=1e-9)
    zipped = tab.call("export/portable", {"include_results": True})["file"]["data_base64"]
    tab.svc.shutdown()
    other = Tab(tmp_path / "elsewhere")
    asset = other.call("files/upload", {"name": "c.zip", "data_base64": zipped})["asset"]["id"]
    view = other.call("files/new-from", {"source": "asset", "id": asset})
    assert view["missing_assets"] == [] and view["study"]["model_state"] == "solved"
    assert heat(other, view["runs"][0]["run_id"])["Hot"] == pytest.approx(12.5, rel=1e-9)
    assert other.call("model")["model"]["build"]["ok"]
    other.svc.shutdown()


def test_a_model_whose_drawing_did_not_come_along_names_the_file(tab: Tab) -> None:
    from thermalfea.model.geometry_ops import ImportFile
    from thermalfea.model.serialize import to_json
    from thermalfea.study import native_files as nf

    model = nf.load_example("V-01")
    model.geometry = [ImportFile("imp", "C:/work/bracket.step", "step", 0.001)]
    up = tab.call("files/upload", {"name": "m.tfea", "data_base64": base64.b64encode(
        json.dumps(to_json(model)).encode()).decode()})["asset"]
    tab.call("files/new-from", {"source": "asset", "id": up["id"]})
    view = tab.call("model")["model"]
    lost = [i for i in view["issues"] if i.get("missing_file")]
    assert [i["missing_file"] for i in lost] == ["bracket.step"]
    assert lost[0]["address"] and "bracket.step" in lost[0]["message"]
    assert "unresolved:" not in json.dumps([view["issues"], view["build"]["error"]])
    assert "C:/work" not in json.dumps(view)


def test_the_owners_file_name_is_shown_exported_and_asked_for_again(tab: Tab) -> None:
    up = tab.call("files/upload", {"name": "plate.dxf", "data_base64": base64.b64encode(
        dxf(80, 20)).decode()})["asset"]
    view = tab.edit({"op": "import_geometry", "asset": up["id"], "id": "cad", "scale": 0.001})
    assert "import plate.dxf" in json.dumps(view["model"]["tree"])
    shown = json.dumps(tab.call("model/object", {"address": "geometry:cad"}))
    assert "plate.dxf" in shown and up["id"] not in shown
    file = tab.call("export/model", {"which": "draft"})
    assert any("'plate.dxf'" in n for n in file["notes"])
    lone = tab.call("files/upload", {"name": "m.tfea", "data_base64": file["file"]["data_base64"]})
    tab.call("files/new-from", {"source": "asset", "id": lone["asset"]["id"]})
    model = tab.call("model")["model"]
    assert {i.get("missing_file") for i in model["issues"]} >= {"plate.dxf"}
    assert "unresolved:" not in json.dumps([model["tree"], model["issues"], model["build"]])
    again = tab.call("files/upload", {"name": "plate.dxf", "data_base64": base64.b64encode(
        dxf(80, 20)).decode()})["asset"]
    assert tab.call("model/relink", {"address": "geometry:cad", "asset": again["id"]}
                    )["model"]["build"]["ok"]
    tab.save()
    zipped = tab.call("export/portable", {})["file"]["data_base64"]
    other = tab.call("files/upload", {"name": "c.zip", "data_base64": zipped})["asset"]["id"]
    tab.call("files/new-from", {"source": "asset", "id": other})
    assert "import plate.dxf" in json.dumps(tab.call("model")["model"]["tree"])


def test_named_plots_travel_with_models_copies_and_portable_studies(tab: Tab) -> None:
    from thermalfea.model.result_items import ContourItem, PathItem
    from thermalfea.model.serialize import from_json, to_json
    from thermalfea.study import native_files as nf

    model = nf.load_example("V-01")
    items = [ContourItem("Hot side", field="qx", levels=7),
             PathItem("Middle", points=[(0.0, 0.1), (1.0, 0.1)], samples=21)]
    model.result_items = items
    up = tab.call("files/upload", {"name": "m.tfea", "data_base64": base64.b64encode(
        json.dumps(to_json(model)).encode()).decode()})["asset"]
    key = tab.call("files/new-from", {"source": "asset", "id": up["id"]})["study"]["study_key"]
    names = [p["name"] for p in tab.call("result/views")["views"]]
    assert names == ["Hot side", "Middle"]
    tab.call("result/views", {"action": "save", "view": {
        "name": "Probes", "kind": "probes", "settings": {"run_ids": ["x"]}}})
    out = tab.call("export/model", {"which": "draft"})
    back = from_json(json.loads(base64.b64decode(out["file"]["data_base64"])))
    assert back.result_items == items
    assert any("'Probes'" in n and "not saved" in n for n in out["notes"])
    tab.save()
    zipped = tab.call("export/portable", {})["file"]["data_base64"]
    other = tab.call("files/upload", {"name": "c.zip", "data_base64": zipped})["asset"]["id"]
    for body in ({"source": "asset", "id": other}, {"source": "study", "id": key}):
        tab.call("files/new-from", body)
        got = {p["name"]: p["settings"]["run_ids"] for p in tab.call("result/views")["views"]}
        assert sorted(got) == ["Hot side", "Middle", "Probes"]
    assert got["Probes"] == []  # an independent copy has none of the original's runs


def test_a_missing_file_of_stored_temperatures_can_be_chosen_again(tab: Tab) -> None:
    tab.edit(*two_parts(contact=False))
    tab.save()
    rid = tab.run()
    stored = next(tab.svc.root.glob(f"*/runs/{rid}/case.tfea.h5")).read_bytes()
    results = {"name": "start.h5", "data_base64": base64.b64encode(stored).decode()}
    first = tab.call("files/upload", results)["asset"]["id"]
    tab.edit({"op": "set_initial", "kind": "from_results", "asset": first})
    file = tab.call("export/model", {"which": "draft"})["file"]["data_base64"]
    lone = tab.call("files/upload", {"name": "m.tfea", "data_base64": file})["asset"]["id"]
    tab.call("files/new-from", {"source": "asset", "id": lone})
    lost = [i for i in tab.call("model")["model"]["issues"] if i.get("missing_file")]
    assert [(i["address"], i["missing_file"]) for i in lost] == [("initial:settings", "start.h5")]
    again = tab.call("files/upload", results)["asset"]["id"]
    view = tab.call("model/relink", {"address": "initial:settings", "asset": again})["model"]
    assert not [i for i in view["issues"] if i.get("missing_file")]
    tab.save()


def test_a_thousands_comma_is_refused_not_read_as_a_decimal_point(tab: Tab) -> None:
    view = tab.edit({"op": "add_material", "name": "Solid", "fields": {
        "k": {"value": "1,000", "unit": "W/(m K)"}}})["model"]
    text = [i["message"] for i in view["issues"] if i["code"] == "unresolved-input"]
    assert len(text) == 1 and "'1,000' is ambiguous; type 1000 or 1.000" in text[0]


def test_an_unusable_entry_says_what_is_wrong_with_it(tab: Tab) -> None:
    tab.edit({"op": "add_material", "name": "Solid", "fields": {"k": 50}})
    view = tab.edit({"op": "edit_material", "material": "Solid", "fields": {"k": "5e"}})["model"]
    text = [i["message"] for i in view["issues"] if i["code"] == "unresolved-input"]
    assert len(text) == 1 and "Conductivity" in text[0] and "'5e'" in text[0]
    assert "cannot be used" in text[0]


def test_library_units_and_names_in_a_new_study(tab: Tab, monkeypatch: pytest.MonkeyPatch) -> None:
    """Lists follow the display units; a missing input is named after its object."""
    model = tab.call("model")["model"]
    assert (model["units"]["length"], model["units"]["temperature"]) == ("mm", "K")
    for name in ("materials", "fluids", "correlations", "units"):
        assert tab.call(f"tools/{name}")
    solids = tab.call("tools/materials")["materials"]
    assert len(solids) > 10 and all(m["name"] for m in solids)
    tab.edit(*({k: v for k, v in op.items() if k != "thickness"} for op in two_parts()))
    model = tab.call("model")["model"]
    open_ = [i["message"] for i in model["issues"] if i["code"] == "unresolved-input"]
    assert len(open_) == 2 and all("thickness is not entered" in m for m in open_)
    assert sorted(m.partition(":")[0] for m in open_) == ["Left part", "Right part"]
    assert all(row["label"].endswith("Thickness") for row in model["unresolved"])
    assert "t not entered" in json.dumps(model["tree"])
    tab.save()
    plan = tab.call("run/prepare")["run_plan"]
    assert not plan["ready"]
    assert [p["thickness_m"] for p in plan["settings"]["parts"]] == [None, None]

    # a built-in entry keeps its source, so an edit is recognized and can be restored
    tab.edit({"op": "add_material", "library": "Copper (pure)", "name": "Bar"})
    tab.edit({"op": "edit_material", "material": "Bar", "fields": {
        "k": {"value": 7, "unit": "W/(m*K)"}}})
    tab.edit({"op": "edit_material", "material": "Bar", "restore": True})
    obj = tab.call("model/object", {"address": "material:Bar"})
    k = next(f for f in obj["fields"] if f["name"] == "k")
    assert "7" != str(k["value"]) and obj["source"], obj["source"]
    # an unreadable library of the owner does not hide the built-in entries
    path = user_library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    tab.edit({"op": "add_material", "library": "Copper (pure)", "name": "Bar 2"})
    path.unlink()

    tab.call("tools/library-save", {"material": "material:Solid"})
    assert any(m["name"] == "Solid" for m in tab.call("tools/materials")["materials"])
    tab.call("tools/library-remove", {"name": "Copper"}, 404)
    assert tab.call("tools/library-remove", {"name": "Solid"}) == {"removed": "Solid"}
    assert not any(m["name"] == "Solid" for m in tab.call("tools/materials")["materials"])
    tab.call("model/object", {"address": "material:Solid"})  # the model keeps its copy

    monkeypatch.setattr(tab.svc, "_user_library", lambda: 1 / 0)
    assert tab.call("tools/materials", status=500)["error_code"] == "internal_error"


def test_a_copied_example_keeps_its_own_units(tab: Tab) -> None:
    from thermalfea.study import native_files as nf

    key = tab.call("files/examples")["examples"][0]["id"]
    tab.call("files/new-from", {"source": "example", "id": key, "title": "Copied"})
    assert tab.call("model")["model"]["units"] == vars(nf.load_example(key).display_units)


def test_messages_functions_summary_and_vector_exports(tab: Tab) -> None:
    def preview(value: Any, status: int = 200, **more: Any) -> dict[str, Any]:
        return tab.call("tools/function", {"function": value, **more}, status)

    line = preview({"expression": "20 + 0.1*T", "unit": "W/(m*K)"}, quantity="conductivity",
                   variables=["T"])
    assert line["variable"] == "T" and line["x_label"] == "Temperature (K)"
    assert line["y"][0] == pytest.approx(20 + 0.1 * line["x"][0])
    assert preview(25, quantity=None)["value"] == 25
    bad = preview({"expression": "__import__('os')", "unit": "W/(m*K)"}, 422,
                  quantity="conductivity", variables=["T"])
    assert bad["error"]
    assert preview({"expression": "2*z", "unit": "K"}, 422, quantity="temperature")["error"]

    tab.edit(*two_parts())
    tab.save()
    rid = tab.run()
    out = tab.call("result/summary", {"run_id": rid})["result"]
    assert "400" in out["text"] and ":\\" not in out["text"]
    few = tab.call("result/vectors", {"run_id": rid, "density": 5})["result"]
    many = tab.call("result/vectors", {"run_id": rid, "density": 15})["result"]
    assert 0 < len(few["points"]) <= 30 and len(few["points"]) < len(many["points"])
    tab.call("result/vectors", {"run_id": rid, "density": 0}, 400)
    image = tab.call("export/vector_image", {"run_id": rid, "density": 10, "dpi": 72})["file"]
    assert base64.b64decode(image["data_base64"]).startswith(b"\x89PNG")
    named = tab.call("export/vtu", {"run_id": rid, "name": "../my run"})["file"]["name"]
    assert named == "my_run.vtu"

    # native messages: of this study's requests and of its runs, without folders
    import logging

    from thermalfea.study.workbench_messages import clean, message_log

    with message_log().of(tab.call("state")["study"]["study_key"]):
        logging.getLogger("thermalfea.convection.evaluator").warning("Film: Ra out of range")
        logging.getLogger("thermalfea.study.jobs").warning("server detail")
    with message_log().of("another-study"):
        logging.getLogger("thermalfea.convection.evaluator").warning("not yours")
    got = tab.call("messages")
    texts = [r["text"] for r in got["records"]]
    assert "Film: Ra out of range" in texts
    assert "not yours" not in texts and "server detail" not in texts
    assert tab.call("messages", {"after": got["last"]})["records"] == []
    assert all(m["revision"] == 1 for m in got["runs"])
    assert clean(r"cannot read C:\Users\me\x\part.step now") == "cannot read part.step now"


def test_construction_points_and_lines_are_drawn_before_they_bound_a_part(tab: Tab) -> None:
    assert tab.call("model")["model"]["drawing"]["construction"] == []
    out = tab.edit(
        {"op": "add_geometry", "kind": "point", "id": "mark", "fields": {
            "x": mm(10), "y": mm(20)}},
        {"op": "add_geometry", "kind": "point", "id": "a", "fields": {"x": mm(0), "y": mm(0)}},
        {"op": "add_geometry", "kind": "point", "id": "b", "fields": {"x": mm(30), "y": mm(40)}},
        {"op": "add_geometry", "kind": "line", "id": "edge", "fields": {"p1": "a", "p2": "b"}})
    drawing = out["model"]["drawing"]
    shapes = {c["object"]: c for c in drawing["construction"]}
    assert set(shapes) == {"geometry:mark", "geometry:a", "geometry:b", "geometry:edge"}
    assert shapes["geometry:mark"]["points"] == [[pytest.approx(0.01), pytest.approx(0.02)]]
    edge = shapes["geometry:edge"]
    assert edge["length_m"] == pytest.approx(0.05)
    assert edge["points"][-1] == [pytest.approx(0.03), pytest.approx(0.04)]
    x0, y0, x1, y1 = drawing["bbox_m"]
    assert (x0, y0) == (0, 0) and x1 >= 0.03 - 1e-9 and y1 >= 0.04 - 1e-9
    # a loose line over a part does not divide it: it stays construction, the part has 4 edges
    out = tab.edit({"op": "add_geometry", "kind": "rectangle", "id": "plate", "fields": {
        "x": mm(0), "y": mm(0), "width": mm(30), "height": mm(40)}})
    after = out["model"]["drawing"]
    assert {c["object"] for c in after["construction"]} == set(shapes)
    assert len(after["curves"]) == 4 and len(after["surfaces"]) == 1


def test_the_study_list_is_ordered_by_the_last_opening(tab: Tab) -> None:
    first = tab.call("state")["study"]["study_key"]
    tab.call("close")
    tab.auth = {}
    second = tab.call("create", {"title": "Second"})["study"]["study_key"]
    keys = [s["study_key"] for s in tab.call("list")["studies"]]
    assert keys == [second, first]
    tab.call("close")
    tab.auth = {}
    tab.call("reopen", {"study_key": first})
    listed = tab.call("list")["studies"]
    assert [s["study_key"] for s in listed] == [first, second]
    assert listed[0]["last_opened"] > listed[1]["last_opened"]


def test_the_slab_reference_uses_the_contact_that_joins_the_parts(tab: Tab) -> None:
    """A contact without declared sides was once ignored: a correct 13.33 W read as failed."""
    tab.edit(*two_parts())
    tab.save()
    out = tab.call("result/checks", {"run_id": tab.run()})["result"]
    (slab,) = [r for r in out["references"] if r["method"] == "series_slabs"]
    assert slab["status"] == "passed", slab
    assert slab["reference"]["heat_flow_W"] == pytest.approx(100 / 7.5)
    assert slab["inputs_traced_to"]["conductance"] == "contact"
    model = tab.svc._get(tab.auth, lease=True).native.model()
    model.contacts.append(copy.deepcopy(model.contacts[0]))
    with pytest.raises(ModelError, match="at most one contact"):
        slab_inputs(model)
    del model.contacts[1:]
    model.contacts[0].sides = [model.parts[0].uid, "elsewhere"]
    with pytest.raises(ModelError, match="does not join"):
        slab_inputs(model)


def test_stored_steps_of_a_cancelled_run_are_readable_but_never_a_solution(tab: Tab) -> None:
    ops = [{**op, "fields": {**op["fields"], "rho": {"value": 8000, "unit": "kg/m³"},
                             "cp": {"value": 500, "unit": "J/(kg·K)"}}}
           if op["op"] == "add_material" else op for op in two_parts(size=2)]
    tab.edit(*ops, {"op": "set_analysis", "fields": {
        "kind": "transient", "initial_dt": {"value": 0.5, "unit": "s"},
        "auto_timestep": False,
        "end_time": {"value": 1e5, "unit": "s"}}})
    tab.save()
    plan = tab.call("run/prepare")["run_plan"]
    assert plan["ready"], plan["problems"]
    rid = tab.call("run/submit", {"plan_id": plan["plan_id"],
                                  "plan_digest": plan["plan_digest"]})["run_id"]
    for _ in range(300):
        live = tab.call("run/status")["jobs"]["job"]["solver"]
        if live and live["step"] > 20:
            break
        time.sleep(0.1)
    assert live["dt_s"] == pytest.approx(0.5) and live["time_s"] > 0 and live["iterations"] >= 1
    assert len(live["trace"]) > 5 and all(len(row) == 5 for row in live["trace"])
    assert tab.call("result/info", {"run_id": rid, "partial": True})["eligible"] is False
    tab.call("run/cancel", {"run_id": rid})
    for _ in range(300):
        job = tab.call("run/status")["jobs"]["job"]
        if job["final"]:
            break
        time.sleep(0.1)
    assert job["phase"] == "cancelled", job
    plain = tab.call("result/info", {"run_id": rid})
    assert plain["eligible"] is False
    out = tab.call("result/info", {"run_id": rid, "partial": True})
    assert out["eligible"] and out["partial"] and "not a finished" in out["source"]["note"]
    assert out["source"]["steps"] > 20
    field = tab.call("result/field", {"run_id": rid, "partial": True, "quantity": "T"})
    assert field["eligible"]
    assert tab.call("state")["study"]["model_state"] != "solved"
    path = next(tab.svc._get(tab.auth, lease=True).path.glob(f"runs/{rid}/*.h5"))
    path.write_bytes(path.read_bytes()[:4000])
    assert tab.call("result/info", {"run_id": rid, "partial": True})["eligible"] is False


def test_changes_since_a_run_list_the_physics_only(tab: Tab) -> None:
    tab.edit(*two_parts())
    tab.save()
    rid = tab.run()
    assert tab.call("result/changes", {"run_id": rid})["current"] is True
    tab.edit({"op": "set_units", "units": {"length": "in"}})
    assert tab.call("result/changes", {"run_id": rid})["changes"] == []
    tab.edit({"op": "edit_material", "material": "Solid", "fields": {
        "k": {"value": 60, "unit": "W/(m·K)"}}})
    out = tab.call("result/changes", {"run_id": rid})
    assert not out["current"] and len(out["changes"]) == 1 and "60" in out["changes"][0]


def test_thickness_is_asked_for_only_in_a_planar_model(tab: Tab) -> None:
    def missing() -> list[str]:
        rows = tab.call("model")["model"]["unresolved"]
        return [r["label"] for r in rows if r["field"] == "thickness"]

    tab.edit(*({k: v for k, v in op.items()
                if k != "thickness" or op.get("name") == "Left part"} for op in two_parts()))
    assert missing() == ["Right part: Thickness"]
    tab.edit({"op": "set_analysis", "type": "axisymmetric"})
    assert missing() == []
    tab.edit({"op": "set_analysis", "type": "planar"})
    assert missing() == ["Right part: Thickness"]  # the entered 10 mm of the left part is kept
