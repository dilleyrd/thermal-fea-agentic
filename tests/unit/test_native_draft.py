"""3C working draft: undo/redo, corrections, storage, recovery, damage and the step limit."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from thermalfea.core.errors import ModelError
from thermalfea.model.model import Model
from thermalfea.model.serialize import to_json
from thermalfea.study.native_draft import DRAFT_FILE, MAX_STEPS, NativeDraft
from thermalfea.study.workbench import build_workbench_snapshot
from thermalfea.study.workbench_study import StudyRouteError, WritableStudyService


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


BLANK = to_json(Model(name="Blank"))


def rename(draft: NativeDraft, name: str, actor: str = "owner") -> None:
    draft.apply([{"op": "set_analysis", "name": name}], label=name, actor=actor,
                build=lambda _m: None)


def three_steps() -> NativeDraft:
    d = NativeDraft(BLANK, 0)
    for name in ("one", "two", "three"):
        rename(d, name)
    return d


def test_undo_redo_through_several_steps() -> None:
    d = three_steps()
    seen = [d.model().name]
    for _ in range(3):
        d.undo()
        seen.append(d.model().name)
    assert seen == ["three", "two", "one", "Blank"]
    assert not d.dirty and d.labels() == ([], ["one", "two", "three"])
    for name in ("one", "two", "three"):
        assert d.redo().label == name
        assert d.model().name == name
    assert d.labels() == (["three", "two", "one"], [])


def test_a_new_edit_drops_the_redo() -> None:
    d = three_steps()
    d.undo()
    d.undo()
    rename(d, "other")
    assert d.labels() == (["other", "one"], [])
    with pytest.raises(ModelError, match="nothing to redo"):
        d.redo()
    d.undo()
    d.undo()
    with pytest.raises(ModelError, match="nothing to undo"):
        d.undo()


def test_an_edit_that_changes_nothing_makes_no_step() -> None:
    d = NativeDraft(BLANK, 0)
    rename(d, "Blank")
    assert d.labels() == ([], []) and not d.dirty and d.version == 0


def test_corrections_are_the_owner_steps_after_the_newest_assistant_step() -> None:
    d = NativeDraft(BLANK, 0)
    rename(d, "before")
    assert d.corrections() == []  # no assistant step
    rename(d, "proposal", actor="assistant")
    assert d.corrections() == []
    rename(d, "fix one")
    rename(d, "fix two")
    assert d.corrections() == ["fix one", "fix two"]
    rename(d, "second proposal", actor="assistant")
    assert d.corrections() == []
    d.undo()  # the second proposal is taken back: the fixes count again
    assert d.corrections() == ["fix one", "fix two"]


def test_save_stored_recover_round_trip(tmp_path: Path) -> None:
    d = three_steps()
    d.undo()
    d.save(tmp_path)
    facts = NativeDraft.stored(tmp_path)
    assert facts["readable"] and facts["base_revision"] == 0 and facts["steps"] == ["one", "two"]
    other = NativeDraft(BLANK, 0)
    other.recover(tmp_path)
    assert other.model_json == d.model_json and other.labels() == d.labels()
    other.redo()
    assert other.model().name == "three"


def test_a_draft_of_an_older_revision_keeps_content_as_one_step(tmp_path: Path) -> None:
    three_steps().save(tmp_path)
    newer = NativeDraft(to_json(Model(name="Saved later")), 2)
    newer.recover(tmp_path)
    assert newer.model().name == "three"
    assert newer.labels() == (["Continue the draft of Rev0"], [])
    newer.undo()
    assert newer.model().name == "Saved later" and not newer.dirty


def test_nothing_unfinished_removes_the_file(tmp_path: Path) -> None:
    (tmp_path / DRAFT_FILE).write_text("old", "utf-8")
    NativeDraft(BLANK, 0).save(tmp_path)
    assert not (tmp_path / DRAFT_FILE).exists() and NativeDraft.stored(tmp_path) is None


def _tamper(data: dict[str, Any]) -> str:
    data["states"][data["current"]]["model"]["name"] = "tampered"
    return json.dumps(data)


def _without_a_state(data: dict[str, Any]) -> str:
    del data["states"][data["undo"][0]["before"]]
    return json.dumps(data)


DAMAGE = {
    "truncated": lambda d: json.dumps(d)[:200],
    "empty": lambda _d: "",
    "not text": lambda _d: b"\xff\xfe\x00",
    "unknown format": lambda d: json.dumps({**d, "schema": "other/9"}),
    "changed state": _tamper,
    "missing state": _without_a_state,
    "missing keys": lambda d: json.dumps({"schema": d["schema"]}),
    "a list": lambda _d: "[]",
    "null": lambda _d: "null",
    "states not an object": lambda d: json.dumps({**d, "states": []}),
}


def damage(folder: Path, kind: str) -> None:
    path = folder / DRAFT_FILE
    content = DAMAGE[kind](json.loads(path.read_text("utf-8")))
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))


@pytest.mark.parametrize("kind", sorted(DAMAGE))
def test_a_damaged_draft_is_reported_as_unreadable(kind: str, tmp_path: Path) -> None:
    three_steps().save(tmp_path)
    damage(tmp_path, kind)
    facts = NativeDraft.stored(tmp_path)  # must never raise: the study opens through this
    assert facts is not None and facts["readable"] is False


@pytest.mark.parametrize("kind", sorted(DAMAGE))
def test_a_damaged_draft_leaves_the_saved_revision_usable(kind: str, tmp_path: Path) -> None:
    def service() -> WritableStudyService:
        return WritableStudyService(
            tmp_path / "studies", build_lock=threading.Lock(), require_freshness=True,
            snapshot_builder=lambda m, b, src: build_workbench_snapshot(m, b, source=src))

    def call(svc: Any, name: str, body: dict[str, Any], auth: dict[str, Any]) -> tuple:
        return svc.routes()[f"/api/study/{name}"]({**auth, **body})

    first = service()
    _, out = call(first, "create", {"title": "Damage"}, {})
    auth = {"study_handle": out["study"]["handle"], "lease": out["lease"]}
    key = out["study"]["study_key"]
    status, _ = call(first, "model/edit", {
        "draft_seq": out["study"]["draft_seq"] + 1,
        "operations": [{"op": "set_analysis", "name": "Unsaved"}], "label": "t"}, auth)
    assert status == 200
    folder = next((tmp_path / "studies").glob("*/draft.json")).parent
    first.shutdown()
    damage(folder, kind)

    second = service()
    try:
        status, out = call(second, "reopen", {"study_key": key}, {})
        assert status == 200, out
        auth = {"study_handle": out["study"]["handle"], "lease": out["lease"]}
        seq = out["study"]["draft_seq"]
        try:
            status, reply = call(second, "model/recover",
                                 {"choice": "continue", "draft_seq": seq + 1}, auth)
        except StudyRouteError as exc:
            status, reply = exc.status, {"error": str(exc)}
        assert status == 422, reply
        assert "saved revision is unchanged" in reply["error"]
        status, reply = call(second, "model/recover",
                             {"choice": "discard", "draft_seq": seq + 2}, auth)
        assert status == 200, reply
        assert reply["model"]["name"] != "Unsaved"
        assert not (folder / DRAFT_FILE).exists()
    finally:
        second.shutdown()


def test_the_step_limit(tmp_path: Path) -> None:
    d = NativeDraft(BLANK, 0)
    for i in range(MAX_STEPS + 5):
        rename(d, f"step {i}")
    assert len(d.undo_steps) == MAX_STEPS == 60
    # base, current and one state per kept step: nothing older is retained
    assert len(d.states) <= MAX_STEPS + 2
    d.save(tmp_path)
    again = NativeDraft(BLANK, 0)
    again.recover(tmp_path)
    for _ in range(MAX_STEPS):
        again.undo()
    with pytest.raises(ModelError, match="nothing to undo"):
        again.undo()
    # 65 steps, 60 kept: the oldest reachable state is after step number 4
    assert again.model().name == "step 4" and again.dirty
