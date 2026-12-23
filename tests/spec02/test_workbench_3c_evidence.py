"""3C evidence: damaged, swapped, cancelled and uploaded results; report and upload safety."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import pickle
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pytest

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


# ------------------------------------------------------------------------------ helpers
@pytest.fixture()
def tab(tmp_path: Path):
    t = Tab(tmp_path / "studies")
    t.call("create", {"title": "Evidence"})
    yield t
    t.svc.shutdown()


TRANSIENT = [
    {"op": "edit_material", "material": "Solid", "fields": {
        "rho": {"value": 8000, "unit": "kg/m^3"}, "cp": {"value": 500, "unit": "J/(kg K)"}}},
    {"op": "set_analysis", "fields": {
        "kind": "transient", "end_time": {"value": 5, "unit": "s"}, "auto_timestep": False,
        "initial_dt": {"value": 1, "unit": "s"}}},
    {"op": "set_initial", "kind": "uniform", "value": kelvin(300)},
]


def results_file(tab: Tab, rid: str) -> Path:
    return next(tab.svc.root.glob(f"*/runs/{rid}/case.tfea.h5"))


EXPORTS = ("nodal_csv", "vtu", "contour_image", "report_html")


def assert_usable(tab: Tab, rid: str) -> None:
    for fn in ("info", "field", "heat_flows"):
        out = tab.call(f"result/{fn}", {"run_id": rid})
        assert out["eligible"], (fn, out.get("reasons"))
    for kind in EXPORTS:
        assert "file" in tab.call(f"export/{kind}", {"run_id": rid}), kind


def assert_refused(tab: Tab, rid: str) -> list[str]:
    reasons: list[str] = []
    for name in [f"result/{f}" for f in ("info", "field", "heat_flows")] + [
            f"export/{k}" for k in EXPORTS]:
        out = tab.call(name, {"run_id": rid})
        assert out["eligible"] is False, name
        assert out["reasons"] and all(out["reasons"]), name
        assert "file" not in out and "result" not in out, name
        reasons = out["reasons"]
    state = tab.call("state")
    assert not next(r for r in state["runs"] if r["run_id"] == rid)["solution_available"]
    return reasons


def nan_in_step_one(f: h5py.File) -> None:
    values = f["steps/fields/T"][1]
    values[0] = np.nan
    f["steps/fields/T"][1] = values


def drop(group: str, name: str):
    def change(f: h5py.File) -> None:
        keys = [k for k, ds in f[group].items() if str(ds.attrs["name"]) == name]
        assert len(keys) == 1, [str(d.attrs["name"]) for d in f[group].values()]
        del f[group][keys[0]]
    return change


def nan_in_term(group: str, name: str):
    def change(f: h5py.File) -> None:
        ds = next(d for d in f[group].values() if str(d.attrs["name"]) == name)
        ds[2] = np.nan
    return change


@pytest.mark.parametrize("change,fragment", [
    (nan_in_step_one, "step 1"),
    (drop("reactions", "Hot side"), "Hot side"),
    (drop("terms", "contact_heat:Joint"), "Joint"),
    (nan_in_term("reactions", "Cold side"), "Cold side"),
    (nan_in_term("terms", "contact_heat:Joint"), "Joint"),
], ids=["temperature", "no heat flow", "no contact term", "NaN heat flow", "NaN contact"])
def test_damaged_evidence_is_refused_and_restored(tab: Tab, change: Any, fragment: str
                                                  ) -> None:
    tab.edit(*two_parts(), *TRANSIENT)
    tab.save()
    rid = tab.run()
    assert_usable(tab, rid)
    path = results_file(tab, rid)
    good = path.read_bytes()
    with h5py.File(path, "r+") as f:
        assert f["steps/fields/T"].shape[0] == 6  # t = 0..5 s, so step 1 is not the last
        change(f)
    reasons = assert_refused(tab, rid)
    assert fragment in " ".join(reasons), reasons
    path.write_bytes(good)
    assert_usable(tab, rid)


def test_swapped_results_are_refused_and_the_other_run_stays_usable(tab: Tab) -> None:
    tab.edit(*two_parts())
    runs = []
    for hot in (400, 410, 420):
        tab.edit({"op": "edit_load", "load": "Hot side", "fields": {"T": kelvin(hot)}},
                 {"op": "set_analysis", "name": f"at {hot}"})
        tab.save()
        runs.append(tab.run())
    a, b, c = runs
    pa, pb = results_file(tab, a), results_file(tab, b)
    da, db = pa.read_bytes(), pb.read_bytes()
    pa.write_bytes(db)
    pb.write_bytes(da)
    assert_refused(tab, a)
    assert_refused(tab, b)
    assert_usable(tab, c)
    cmp_ = tab.call("result/compare", {"run_ids": [c, a]})
    assert cmp_["eligible"] is False and "result" not in cmp_
    pa.write_bytes(da)
    pb.write_bytes(db)
    assert_usable(tab, a)
    assert_usable(tab, b)


def test_a_cancelled_run_is_never_complete(tab: Tab) -> None:
    tab.edit(*two_parts(size=1), *TRANSIENT,
             {"op": "set_analysis", "fields": {"end_time": {"value": 20000, "unit": "s"}}})
    tab.save()
    plan = tab.call("run/prepare")["run_plan"]
    assert plan["ready"], plan["problems"]
    rid = tab.call("run/submit", {"plan_id": plan["plan_id"],
                                  "plan_digest": plan["plan_digest"]})["run_id"]
    assert tab.call("run/cancel", {"run_id": rid})["requested"]
    for _ in range(300):
        jobs = tab.call("run/status")["jobs"]
        if jobs["active"] is None and jobs["job"]["final"]:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("the cancelled job did not settle")
    assert jobs["job"]["phase"] not in ("verified", "complete"), jobs["job"]
    state = tab.call("state")
    run = next(r for r in state["runs"] if r["run_id"] == rid)
    assert not run["solution_available"]
    assert state["study"]["model_state"] != "solved"
    for name in ("result/info", "result/field", "export/report_html", "export/nodal_csv"):
        out = tab.call(name, {"run_id": rid})
        assert out["eligible"] is False and "file" not in out, name


def upload(tab: Tab, name: str, data: bytes, status: int = 200) -> dict[str, Any]:
    return tab.call("files/upload", {"name": name,
                                     "data_base64": base64.b64encode(data).decode()}, status)


def test_uploaded_results_are_readable_and_labeled_unverified(tab: Tab) -> None:
    tab.edit(*two_parts(contact=False))
    tab.save()
    rid = tab.run()
    asset = upload(tab, "copy.tfea.h5", results_file(tab, rid).read_bytes())["asset"]["id"]
    before = tab.call("state")["runs"]
    out = tab.call("result/heat_flows", {"asset": asset})
    flows = {f["name"]: f["value_W"] for f in out["result"]["flows"]}
    # two 2.5 K/W blocks in series: 100 K / 5 K/W = 20 W
    assert flows["Hot side"] == pytest.approx(20.0, rel=1e-9)
    assert out["source"]["kind"] == "imported file"
    assert "not verified" in out["source"]["note"]
    assert "run_id" not in out["source"] and "facts" not in out
    assert tab.call("state")["runs"] == before


HOSTILE = "<script>alert(1)</script>"


def test_the_report_escapes_a_hostile_load_name(tab: Tab) -> None:
    tab.edit(*two_parts(contact=False))
    refused = tab.edit({"op": "rename_object", "object": "load:Hot side", "name": HOSTILE},
                       status=422)
    assert "name" in refused["error"]
    # a model file from elsewhere can still carry such a name
    tab.save()
    model = base64.b64decode(tab.call("export/model")["file"]["data_base64"]).decode("utf-8")
    hostile = model.replace('"Hot side"', json.dumps(HOSTILE))
    assert hostile != model
    asset = upload(tab, "hostile.tfea", hostile.encode("utf-8"))["asset"]["id"]
    tab.call("files/new-from", {"source": "asset", "id": asset, "title": "Hostile"})
    tab.save()
    rid = tab.run()
    out = tab.call("export/report_html", {"run_id": rid})
    html = base64.b64decode(out["file"]["data_base64"]).decode("utf-8")
    assert "&lt;script&gt;alert(1)" in html  # the name is shown, as text
    assert HOSTILE not in html


# ------------------------------------------------------------------------------ uploads
def archive(base: bytes, extra: dict[str, bytes]) -> bytes:
    """``base`` (a good portable study) plus entries, with a manifest that lists them."""
    with zipfile.ZipFile(io.BytesIO(base)) as z:
        entries = {n: z.read(n) for n in z.namelist() if n != "manifest.json"}
        manifest = json.loads(z.read("manifest.json"))
    entries.update(extra)
    manifest["entries"] = {n: hashlib.sha256(d).hexdigest() for n, d in entries.items()}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            info = zipfile.ZipInfo("x")
            info.filename = info.orig_filename = name  # keep hostile names as written
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
        z.writestr("manifest.json", json.dumps(manifest))
    return out.getvalue()


@pytest.fixture()
def portable(tab: Tab) -> bytes:
    tab.edit(*two_parts(contact=False))
    tab.save()
    return base64.b64decode(tab.call("export/portable")["file"]["data_base64"])


def files_under(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_a_rebuilt_archive_is_accepted(tab: Tab, portable: bytes) -> None:
    assert upload(tab, "ok.zip", archive(portable, {}))["asset"]["format"] == "study"


@pytest.mark.parametrize("name,data", [
    ("../escape.json", b"{}"),
    ("assets/../../escape.txt", b"x"),
    ("/etc/escape.json", b"{}"),
    ("C:/escape.json", b"{}"),
    ("assets/big.txt", b"0" * (8 * 1024 * 1024)),  # expands about 1000 times
    ("runs/r1/evil.py", b"print(1)"),
    ("models/evil.pkl", pickle.dumps({"a": 1})),
    ("assets/evil.py", b"import os"),
    ("assets/evil.pkl", pickle.dumps({"a": 1})),
], ids=["parent", "inner parent", "absolute", "drive", "expansion", "py in runs",
        "pickle in models", "py in assets", "pickle in assets"])
def test_hostile_archives_are_refused(tab: Tab, portable: bytes, name: str, data: bytes,
                                      tmp_path: Path) -> None:
    bad = archive(portable, {name: data})
    before = files_under(tmp_path)
    out = upload(tab, "bad.zip", bad, status=400)
    assert out["error"]
    assert files_under(tmp_path) == before  # nothing stored, not even a partial file


@pytest.mark.parametrize("name", ["evil.py", "evil.pkl", "evil.pickle", "evil.exe"])
def test_code_files_cannot_be_uploaded(tab: Tab, name: str, tmp_path: Path) -> None:
    before = files_under(tmp_path)
    assert "upload a" in upload(tab, name, pickle.dumps([1]), status=400)["error"]
    assert files_under(tmp_path) == before
