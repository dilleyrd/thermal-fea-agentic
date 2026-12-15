"""M6/T08 GUI test: late/discarded worker never overwrites a newer active results file on disk."""

from __future__ import annotations

import threading
from pathlib import Path

from thermalfea import api
from thermalfea.core.functions import Constant
from thermalfea.gui.document import Document
from thermalfea.gui.solve_tools import SolveController
from thermalfea.model.bcs import FixedTemperature
from thermalfea.post.results import Results


def test_late_worker_cannot_overwrite_newer_result_on_disk(
    qtbot, window, tmp_path: Path, monkeypatch
) -> None:
    """T08/F21: a discarded background solve cleans its staging file & preserves active file."""
    model = api.new_model(name="race")
    api.Geometry(model).rectangle(0.0, 0.0, 0.1, 0.05, id="r")
    model.mesh_settings.global_size = 0.025
    built = api.build(model)
    api.select_curves(model, built, "west", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "east", where=lambda c: abs(c.center[0] - 0.1) < 1e-9)
    api.assign_region(model, "all", material="Copper (pure)", thickness=0.01)
    model.bcs += [
        FixedTemperature("hot", "west", T=Constant(400.0)),
        FixedTemperature("cold", "east", T=Constant(300.0)),
    ]
    mesh = api.mesh(model, built)
    model_path = tmp_path / "race.tfea"
    api.save(model, model_path)
    target_h5 = api.results_path(model_path)

    # Write a valid "newer" active result at target_h5 first.
    newer = api.solve(model, mesh, built=built, path=target_h5)
    newer_run_id = newer.run_id
    newer_bytes = target_h5.read_bytes()

    doc = Document(model)
    doc.path = model_path
    doc.set_built(built)
    doc.set_mesh(mesh)
    doc.set_results(target_h5)

    controller = SolveController(window, doc)
    controller.show_progress = False

    started = threading.Event()
    release = threading.Event()
    real_solve = api.solve

    def slow_solve(*args, **kwargs):
        started.set()
        release.wait(timeout=10)
        return real_solve(*args, **kwargs)

    monkeypatch.setattr(api, "solve", slow_solve)
    assert controller.solve() is True
    assert started.wait(timeout=5)

    # While worker is in flight, replace the document (generation increments!).
    doc.set_model(api.new_model(name="newer-doc"), path=model_path)
    release.set()

    with qtbot.waitSignal(controller.solve_finished, timeout=10000):
        pass

    assert controller.outcome == "discarded"
    # Active target file on disk was NOT overwritten and no stray .tmp.h5 remains!
    assert target_h5.read_bytes() == newer_bytes
    assert Results(target_h5).run_id == newer_run_id
    assert not list(tmp_path.glob(".*.tmp.h5"))
