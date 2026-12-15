"""M1 GUI tests: grouped edit previews, revision checks and part label non-staleness."""

from __future__ import annotations

from pathlib import Path

import pytest

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.gui.document import Document
from thermalfea.model.bcs import FixedTemperature
from thermalfea.model.serialize import to_json


def _solved_doc(tmp_path: Path) -> Document:
    model = api.new_model(name="plate")
    api.Geometry(model).rectangle(0.0, 0.0, 0.2, 0.1, id="r")
    model.mesh_settings.global_size = 0.05
    built = api.build(model)
    api.select_surfaces(model, built, "body", where=lambda s: True)
    api.select_curves(model, built, "left", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "right", where=lambda c: abs(c.center[0] - 0.2) < 1e-9)
    api.assign_region(model, "body", material="Copper (pure)", thickness=0.01)
    model.bcs += [
        FixedTemperature("hot", "left", T=400.0),
        FixedTemperature("cold", "right", T=300.0),
    ]
    doc = Document(model)
    doc.set_built(built)
    mesh = api.mesh(doc.model, built)
    doc.set_mesh(mesh)
    doc.set_results(tmp_path / "r.tfea.h5")
    return doc


def test_document_grouped_preview_cancel_commit_and_undo(qtbot, tmp_path: Path) -> None:
    doc = _solved_doc(tmp_path)
    before = to_json(doc.model)
    rev0 = doc.revision

    # Preview and cancel: document, revision and undo stack untouched.
    preview = doc.preview_edit(
        "Update loads",
        lambda m: (
            setattr(m.bcs[0], "T", Constant(420.0)),
            setattr(m.bcs[1], "T", Constant(310.0)),
        ),
    )
    assert preview.changed
    assert preview.impact.earliest_work == "compile"
    assert doc.revision == rev0
    assert doc.undo_stack.count() == 0
    assert to_json(doc.model) == before

    # Commit as one undoable step.
    assert doc.commit_preview(preview) is True
    assert doc.revision == rev0 + 1
    assert doc.undo_stack.count() == 1
    assert doc.results_stale is True
    assert doc.mesh_stale is False
    assert doc.model.bcs[0].T == Constant(420.0)  # type: ignore[union-attr]

    # Single undo restores both changes together.
    doc.undo_stack.undo()
    assert to_json(doc.model) == before
    doc.undo_stack.redo()
    assert doc.model.bcs[1].T == Constant(310.0)  # type: ignore[union-attr]


def test_document_rejects_stale_preview_after_manual_edit(qtbot, tmp_path: Path) -> None:
    doc = _solved_doc(tmp_path)
    preview = doc.preview_edit("Change hot", lambda m: setattr(m.bcs[0], "T", Constant(450.0)))
    doc.edit("Manual edit", lambda m: setattr(m.bcs[1], "T", Constant(290.0)))

    with pytest.raises(ModelError, match="stale edit preview"):
        doc.commit_preview(preview)
    assert doc.model.bcs[0].T == Constant(400.0)  # type: ignore[union-attr]
    assert doc.model.bcs[1].T == Constant(290.0)  # type: ignore[union-attr]


def test_part_rename_and_request_edit_keep_results_current(qtbot, tmp_path: Path) -> None:
    doc = _solved_doc(tmp_path)
    assert (doc.geometry_stale, doc.mesh_stale, doc.results_stale) == (False, False, False)
    part_uid = doc.model.parts[0].uid

    doc.edit("Rename part", lambda m: api.rename_part(m, part_uid, "Copper Block"))
    assert doc.model.parts[0].name == "Copper Block"
    assert (doc.geometry_stale, doc.mesh_stale, doc.results_stale) == (False, False, False)

    doc.edit(
        "Add output request",
        lambda m: m.requests.append({"name": "peak", "quantity": "max_temperature"}),
    )
    assert (doc.geometry_stale, doc.mesh_stale, doc.results_stale) == (False, False, False)
