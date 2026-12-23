"""3C failed writes: every write step of each saving action is made to fail in turn.

After each failure the study must reopen with a coherent journal and model, no partial file
may be adopted, and a retry must succeed.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from thermalfea.materials import library
from thermalfea.study import open_study
from thermalfea.study.record import SUFFIX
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


# ------------------------------------------------------------------------ fault injection
class _HalfWriter:
    def __init__(self, handle: Any) -> None:
        self.handle = handle

    def __enter__(self) -> _HalfWriter:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.handle.close()

    def write(self, data: Any) -> int:
        self.handle.write(data[: len(data) // 2])
        raise OSError(28, "injected: no space left")


class Fault:
    """Fail the k-th write step (atomic write, replace, direct write or copy)."""

    def __init__(self, k: int) -> None:
        self.k, self.seen, self.fired = k, 0, None
        self.patch = pytest.MonkeyPatch()

    def _hit(self, what: str) -> bool:
        self.seen += 1
        if self.seen == self.k:
            self.fired = what
            return True
        return False

    def __enter__(self) -> Fault:
        fdopen, replace, copy2 = os.fdopen, os.replace, shutil.copy2
        write_text, write_bytes = Path.write_text, Path.write_bytes

        def f_fdopen(fd: int, mode: str = "r", *a: Any, **k: Any) -> Any:
            handle = fdopen(fd, mode, *a, **k)
            if "w" in mode and self._hit("temporary file write"):
                return _HalfWriter(handle)
            return handle

        def f_replace(src: Any, dst: Any, *a: Any, **k: Any) -> None:
            if self._hit(f"replace {Path(dst).name}"):
                raise OSError(28, "injected: replace failed")
            replace(src, dst, *a, **k)

        def f_text(path: Path, data: str, *a: Any, **k: Any) -> int:
            if self._hit(f"write_text {path.name}"):
                write_text(path, data[: len(data) // 2], *a, **k)
                raise OSError(28, "injected: no space left")
            return write_text(path, data, *a, **k)

        def f_bytes(path: Path, data: bytes) -> int:
            if self._hit(f"write_bytes {path.name}"):
                write_bytes(path, data[: len(data) // 2])
                raise OSError(28, "injected: no space left")
            return write_bytes(path, data)

        def f_copy(src: Any, dst: Any, *a: Any, **k: Any) -> Any:
            if self._hit(f"copy {Path(dst).name}"):
                data = Path(src).read_bytes()
                write_bytes(Path(dst), data[: len(data) // 2])
                raise OSError(28, "injected: no space left")
            return copy2(src, dst, *a, **k)

        self.patch.setattr(os, "fdopen", f_fdopen)
        self.patch.setattr(os, "replace", f_replace)
        self.patch.setattr(shutil, "copy2", f_copy)
        self.patch.setattr(Path, "write_text", f_text)
        self.patch.setattr(Path, "write_bytes", f_bytes)
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.patch.undo()


def attempt(tab: Tab, name: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """One request that may fail; an escaped OSError is what the server reports as 500."""
    tab.seq += 1
    try:
        return tab.svc.routes()[f"/api/study/{name}"](
            {**tab.auth, "draft_seq": tab.seq, **body})
    except OSError as exc:
        return 500, {"error": str(exc)}


def every_step(tmp_path: Path, scenario: Callable[[Path, int], str | None]) -> list[str]:
    """Run ``scenario(folder, k)`` for k = 1, 2, ... until no write step is left to fail."""
    steps: list[str] = []
    for k in range(1, 40):
        folder = tmp_path / f"k{k}"
        fired = scenario(folder, k)
        if fired is None:
            assert steps, "the action has no write step that was intercepted"
            return steps
        steps.append(fired)
    raise AssertionError("too many write steps")


def no_partial_files(root: Path) -> None:
    left = [p.name for p in root.rglob("*")
            if p.name.endswith(".tmp") or p.name.startswith(".import-")]
    assert not left, left


def coherent(root: Path) -> int:
    """The saved study on disk: revisions, journal and stored models agree."""
    [manifest] = root.glob("*/study.json")
    data = json.loads(manifest.read_text("utf-8"))
    revs = {r["revision"]: r for r in data["revisions"] if r.get("variant") is None}
    n = max(revs, default=0)
    assert sorted(revs) == list(range(1, n + 1))
    applied = [j for j in data["journal"] if j.get("kind") == "operation"]
    assert [j["after_revision"] for j in applied] == list(range(1, n + 1))
    if n:
        assert data["baseline"]["model_hash"] == revs[n]["model_hash"]
    for r in revs.values():
        text = (manifest.parent / "models" / f"{r['model_hash']}.tfea").read_text("utf-8")
        assert hashlib.sha256(text.encode("utf-8")).hexdigest()[:20] == r["model_hash"]
    return n


def start(folder: Path) -> tuple[Tab, str]:
    """A study with r1 saved."""
    tab = Tab(folder)
    key = tab.call("create", {"title": "Writes"})["study"]["study_key"]
    tab.edit(*two_parts(contact=False))
    tab.save()
    return tab, key


def reopen(folder: Path, key: str) -> Tab:
    tab = Tab(folder)
    view = tab.call("reopen", {"study_key": key})
    if view["native"]["recovery"]:
        assert view["native"]["recovery"]["readable"]
        tab.call("model/recover", {"choice": "continue"})
    return tab


def saved_hot(root: Path) -> float:
    [manifest] = root.glob("*/study.json")
    data = json.loads(manifest.read_text("utf-8"))
    sha = data["baseline"]["model_hash"]
    model = json.loads((manifest.parent / "models" / f"{sha}.tfea").read_text("utf-8"))
    bc = next(b for b in model["bcs"] if b["name"] == "Hot side")
    return bc["T"]["value"]


CHANGE = {"op": "edit_load", "load": "Hot side", "fields": {"T": {"value": 420, "unit": "K"}}}


# ---------------------------------------------------------------------------------- apply
def test_apply(tmp_path: Path) -> None:
    def scenario(folder: Path, k: int) -> str | None:
        tab, key = start(folder)
        tab.edit(CHANGE)
        pv = tab.call("model/review")["preview"]
        with Fault(k) as fault:
            status, out = attempt(tab, "apply", {
                "proposal_id": pv["proposal_id"], "candidate_hash": pv["candidate_hash"],
                "expected_revision": 1, "operation_id": f"apply-fault-{k:03d}"})
        tab.svc.shutdown()
        if fault.fired is None:
            assert status == 200
            return None
        no_partial_files(folder)
        rev = coherent(folder)
        assert rev == (2 if status == 200 else 1), (fault.fired, status, out)
        assert saved_hot(folder) == (420 if rev == 2 else 400)
        again = reopen(folder, key)
        if rev == 1:  # the unsaved work is still there and can be saved
            again.seq += 1000  # a new client operation ID, not a replay of an earlier save
            assert again.save() == 2, fault.fired
        again.svc.shutdown()
        assert coherent(folder) == 2 and saved_hot(folder) == 420, fault.fired
        return fault.fired

    every_step(tmp_path, scenario)


# ---------------------------------------------------------------------------- draft store
def test_draft_store(tmp_path: Path) -> None:
    def scenario(folder: Path, k: int) -> str | None:
        tab, key = start(folder)
        tab.edit(CHANGE)
        [draft] = folder.glob("*/draft.json")
        before = draft.read_bytes()
        later = {**CHANGE, "fields": {"T": {"value": 430, "unit": "K"}}}
        with Fault(k) as fault:
            status, out = attempt(tab, "model/edit", {"operations": [later], "label": "later"})
        if fault.fired is None:
            tab.svc.shutdown()
            return None
        no_partial_files(folder)
        assert status == 200, out  # the change stays in the session and the owner is told
        assert out["model"]["draft_problem"]
        assert draft.read_bytes() == before and coherent(folder) == 1
        out = tab.edit({**CHANGE, "fields": {"T": {"value": 440, "unit": "K"}}})  # retry
        assert out["model"]["draft_problem"] is None
        tab.svc.shutdown()
        again = reopen(folder, key)
        again.seq += 1000
        assert again.save() == 2
        again.svc.shutdown()
        assert saved_hot(folder) == 440
        return fault.fired

    every_step(tmp_path, scenario)


def test_the_study_view_reports_an_unstored_draft(tmp_path: Path) -> None:
    """docs/3c/architecture.md: the study view's ``native`` carries ``problem``."""
    tab, _key = start(tmp_path)
    with Fault(1):
        attempt(tab, "model/edit", {"operations": [CHANGE], "label": "change"})
    native = tab.call("state")["native"]
    tab.svc.shutdown()
    assert native.get("problem"), sorted(native)


# ---------------------------------------------------------------------------------- views
def test_views_save(tmp_path: Path) -> None:
    def view(name: str) -> dict[str, Any]:
        return {"action": "save", "view": {"name": name, "kind": "contour", "settings": {}}}

    def scenario(folder: Path, k: int) -> str | None:
        tab, key = start(folder)
        tab.call("result/views", view("first"))
        with Fault(k) as fault:
            status, out = attempt(tab, "result/views", view("second"))
        tab.svc.shutdown()
        if fault.fired is None:
            assert status == 200
            return None
        no_partial_files(folder)
        assert status >= 400, out
        again = reopen(folder, key)
        assert coherent(folder) == 1
        names = [p["name"] for p in again.call("result/views", {"action": "list"})["views"]]
        assert names == ["first"], fault.fired
        again.call("result/views", view("second"))
        names = [p["name"] for p in again.call("result/views", {"action": "list"})["views"]]
        assert names == ["first", "second"]
        again.svc.shutdown()
        return fault.fired

    every_step(tmp_path, scenario)


# --------------------------------------------------------------------------- asset upload
def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def dxf_bytes() -> bytes:
    ezdxf = pytest.importorskip("ezdxf")
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 20), (0, 20)], close=True)
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def test_asset_upload(tmp_path: Path) -> None:
    data = dxf_bytes()
    body = {"name": "r.dxf", "data_base64": b64(data)}

    def scenario(folder: Path, k: int) -> str | None:
        tab, key = start(folder)
        with Fault(k) as fault:
            status, out = attempt(tab, "files/upload", body)
        if fault.fired is None:
            assert status == 200
            tab.svc.shutdown()
            return None
        no_partial_files(folder)
        assert status >= 400, out
        assets = [p for p in folder.glob("*/assets/*")]
        assert not assets, (fault.fired, [p.name for p in assets])
        asset = tab.call("files/upload", body)["asset"]["id"]
        [stored] = [p for p in folder.glob("*/assets/*") if p.name != "names.json"]
        assert stored.name == asset and stored.read_bytes() == data
        tab.svc.shutdown()
        reopen(folder, key).svc.shutdown()
        assert coherent(folder) == 1
        return fault.fired

    every_step(tmp_path, scenario)


def test_copy_of_an_upload_into_the_study(tmp_path: Path) -> None:
    """A file uploaded before the study was chosen is copied into it when first used."""
    data = dxf_bytes()

    def scenario(folder: Path, k: int) -> str | None:
        tab = Tab(folder)
        asset = tab.call("files/upload", {"name": "r.dxf", "data_base64": b64(data)})["asset"]["id"]
        key = tab.call("create", {"title": "Import"})["study"]["study_key"]
        add = {"operations": [{"op": "import_geometry", "asset": asset, "scale": 0.001}],
               "label": "import"}
        with Fault(k) as fault:
            attempt(tab, "model/edit", add)
        tab.svc.shutdown()
        if fault.fired is None:
            return None
        no_partial_files(folder)
        assert coherent(folder) == 0
        def copies() -> list[Path]:
            found = folder.glob(f"*/assets/{asset}")
            return [p for p in found if p.parent.name == "assets"]

        partial = [p for p in copies() if p.read_bytes() != data]
        again = reopen(folder, key)
        status, out = 200, {}
        if not again.call("model")["model"]["drawing"]["surfaces"]:
            status, out = attempt(again, "model/edit", add)  # the retry
        built = again.call("model")["model"]["build"]
        note = (f"after {fault.fired}: partial={bool(partial)} retry={status} "
                f"build={built['ok']} {built['error']}")
        assert all(p.read_bytes() == data for p in copies()), note
        assert status == 200 and again.call("model")["model"]["build"]["ok"], note
        again.svc.shutdown()
        return fault.fired

    every_step(tmp_path, scenario)


def test_copy_of_a_stored_run_as_an_initial_field(tmp_path: Path) -> None:
    tab, key = start(tmp_path / "seed")
    rid = tab.run()
    tab.svc.shutdown()
    [source] = (tmp_path / "seed").glob("*/runs/*/case.tfea.h5")
    good = source.read_bytes()
    ops = [{"op": "set_initial", "kind": "from_results", "asset": f"run:{rid}"}]

    def scenario(folder: Path, k: int) -> str | None:
        shutil.copytree(tmp_path / "seed", folder)
        here = reopen(folder, key)
        with Fault(k) as fault:
            attempt(here, "model/edit", {"operations": ops, "label": "initial"})
        here.svc.shutdown()
        if fault.fired is None:
            return None
        no_partial_files(folder)
        assert coherent(folder) == 1
        partial = [p for p in folder.glob("*/assets/*.h5") if p.read_bytes() != good]
        again = reopen(folder, key)
        status, out = attempt(again, "model/edit", {"operations": ops, "label": "initial"})
        assert status == 200, out  # the retry
        bad = [p.name for p in folder.glob("*/assets/*.h5") if p.read_bytes() != good]
        assert not bad, f"after {fault.fired}: partial={bool(partial)}, the retry adopted {bad}"
        again.svc.shutdown()
        return fault.fired

    every_step(tmp_path, scenario)


# ------------------------------------------------------------------------ portable import
def test_portable_import(tmp_path: Path) -> None:
    """Import a copy beside the study it was exported from."""
    def studies(tab: Tab) -> list[dict[str, Any]]:
        return tab.call("list")["studies"]

    def scenario(folder: Path, k: int) -> str | None:
        here, _key = start(folder)
        zipped = here.call("export/portable")["file"]["data_base64"]
        asset = here.call("files/upload", {"name": "c.zip", "data_base64": zipped})["asset"]["id"]
        request = {"source": "asset", "id": asset, "title": "Copy"}
        before = {s["study_key"] for s in studies(here)}
        with Fault(k) as fault:
            status, out = attempt(here, "files/new-from", request)
        here.svc.shutdown()
        if fault.fired is None:
            assert status == 200, out
            return None
        no_partial_files(folder)
        again = Tab(folder)
        rows = studies(again)
        keys = [s["study_key"] for s in rows]
        assert len(keys) == len(set(keys)), f"two studies share a key after {fault.fired}"
        if status >= 400:
            assert set(keys) == before, f"a half-imported study stayed after {fault.fired}"
        retry = again.call("files/upload", {"name": "c.zip", "data_base64": zipped})["asset"]
        out = again.call("files/new-from", {**request, "id": retry["id"]})
        assert out["study"]["saved_revision"] == 1
        keys = [s["study_key"] for s in studies(again)]
        assert len(keys) == len(set(keys))
        again.svc.shutdown()
        return fault.fired

    every_step(tmp_path, scenario)


# --------------------------------------------------------------------------- library save
def test_library_save(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def scenario(folder: Path, k: int) -> str | None:
        monkeypatch.setenv("APPDATA", str(folder / "appdata"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(folder / "appdata"))
        assert folder in library.user_library_path().parents
        tab, _key = start(folder / "studies")
        tab.edit({"op": "add_material", "name": "Mine", "fields": {
            "k": {"value": 7, "unit": "W/(m K)"}}})
        tab.call("tools/library-save", {"material": "material:Solid"})
        with Fault(k) as fault:
            status, out = attempt(tab, "tools/library-save", {"material": "material:Mine"})
        if fault.fired is None:
            assert status == 200
            tab.svc.shutdown()
            return None
        assert status >= 400, out
        no_partial_files(folder)
        solids, _fluids = library.load_user_library()  # the earlier entry must survive
        assert set(solids) == {"Solid"}, fault.fired
        tab.call("tools/library-save", {"material": "material:Mine"})
        assert set(library.load_user_library()[0]) == {"Solid", "Mine"}
        tab.svc.shutdown()
        return fault.fired

    every_step(tmp_path, scenario)


# ------------------------------------------------------------------------ variant records
def variant_state(path: Path) -> tuple[dict[str, Any], int]:
    data = json.loads((path / "study.json").read_text("utf-8"))
    applied = [j for j in data["journal"]
               if j.get("kind") == "operation" and j.get("variant") == "v"]
    var = data["variants"].get("v")
    if var is None:
        assert not applied and not [j for j in data["journal"] if j.get("kind") == "variant"]
    else:
        assert var["revision"] == len(applied), "the variant moved without its journal entry"
        stored = json.loads((path / "models" / f"{var['model_hash']}.tfea").read_text("utf-8"))
        assert stored["name"] == ("changed" if applied else "Untitled")
    return data, len(applied)


def rename(model: Any) -> None:
    model.name = "changed"


def test_variant_create(tmp_path: Path) -> None:
    def scenario(folder: Path, k: int) -> str | None:
        path = folder / f"v{SUFFIX}"
        study = open_study(path, create=True, actor="analyst")
        fired_ok = True
        with Fault(k) as fault:
            try:
                study.session.create_variant("v")
            except OSError:
                fired_ok = False
        if fault.fired is None:
            study.close()
            return None
        assert not fired_ok
        assert "v" not in study.record.data["variants"]  # memory does not run ahead
        study.close()
        no_partial_files(folder)
        assert "v" not in variant_state(path)[0]["variants"]
        again = open_study(path, actor="analyst")
        again.session.create_variant("v")
        again.close()
        assert "v" in variant_state(path)[0]["variants"]
        return fault.fired

    every_step(tmp_path, scenario)


def test_variant_apply(tmp_path: Path) -> None:
    def propose(study: Any) -> str:
        return study.session.propose(tool="rename", args={}, title="Rename", mutate=rename,
                                     cls="draft", reason="test", variant="v")["id"]

    def scenario(folder: Path, k: int) -> str | None:
        path = folder / f"v{SUFFIX}"
        study = open_study(path, create=True, actor="analyst")
        study.session.create_variant("v")
        pid = propose(study)
        with Fault(k) as fault:
            try:
                study.session.apply(pid)
            except OSError:
                pass
        study.close()
        if fault.fired is None:
            return None
        no_partial_files(folder)
        print("failed step:", fault.fired)
        applied = variant_state(path)[1]
        if not applied:
            again = open_study(path, actor="analyst")
            again.session.apply(propose(again))
            again.close()
        assert variant_state(path)[1] == 1, fault.fired
        return fault.fired

    every_step(tmp_path, scenario)
