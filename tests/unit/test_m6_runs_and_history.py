"""M6 verification: run records, archiving, restart history, partial runs & historic remesh."""

from __future__ import annotations

from pathlib import Path

import pytest

from thermalfea import api
from thermalfea.core.functions import Constant
from thermalfea.model import bcs
from thermalfea.post.results import Results


def _transient_bar(end_time: float = 20.0, hot_t: float = 400.0):
    model = api.new_model(name="bar-m6")
    api.Geometry(model).rectangle(0.0, 0.0, 0.1, 0.02, id="bar")
    model.mesh_settings.global_size = 0.02
    model.solution.kind = "transient"
    model.solution.end_time = end_time
    model.solution.auto_timestep = False
    model.solution.initial_dt = 5.0
    model.solution.output = "all"
    built = api.build(model)
    part = api.create_part(model, "Bar", ["all"])
    api.assign_region(model, "all", material="Copper (pure)", thickness=0.01)
    api.select_curves(model, built, "west", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "east", where=lambda c: abs(c.center[0] - 0.1) < 1e-9)
    model.bcs += [
        bcs.FixedTemperature("hot", "west", T=Constant(hot_t)),
        bcs.FixedTemperature("cold", "east", T=Constant(300.0)),
    ]
    return model, built, part


def test_run_manifest_readback_archiving_and_historic_query_after_remesh(tmp_path: Path) -> None:
    """F21/F23/T09: run manifest records provenance; archive protects old run after remesh."""
    model, built, _ = _transient_bar(end_time=10.0)
    mesh1 = api.mesh(model, built)
    res_path = tmp_path / "bar.tfea.h5"
    r1 = api.solve(model, mesh1, built=built, path=res_path)

    assert r1.run_id is not None
    assert r1.status == "complete"
    manifest1 = r1.run_manifest
    assert manifest1["manifest_version"] == 1
    assert manifest1["run_id"] == r1.run_id
    assert manifest1["build_id"] == built.build_id
    assert manifest1["mesh_summary"]["n_nodes"] == mesh1.n_nodes
    assert "readback" in r1.meta
    assert "associations" in r1.meta

    # Remesh with finer mesh and re-solve with archive_previous=True.
    model.mesh_settings.global_size = 0.008
    mesh2 = api.mesh(model, built)
    assert mesh2.n_nodes > mesh1.n_nodes
    r2 = api.solve(model, mesh2, built=built, path=res_path, archive_previous=True)
    assert r2.run_id != r1.run_id
    assert r2.mesh.n_nodes == mesh2.n_nodes

    # Archived historic result preserves the original mesh & run_id and answers measurements on it!
    history_files = list((tmp_path / ".history").glob("*.tfea.h5"))
    assert len(history_files) == 1
    historic = Results(history_files[0])
    assert historic.run_id == r1.run_id
    assert historic.mesh.n_nodes == mesh1.n_nodes
    m_old = api.measure(
        historic,
        {"quantity": "mean_temperature", "selection": "west", "time": 10.0},
        run_id=r1.run_id,
    )
    assert m_old["value_si"] == pytest.approx(400.0, rel=1e-6)
    assert m_old["run_id"] == r1.run_id


def test_cancelled_transient_marks_partial_and_restart_retains_prior_segment(
    tmp_path: Path,
) -> None:
    """F23/T09: cancelled run stays partial; restart with changed load retains prior snapshot."""
    model, built, _ = _transient_bar(end_time=20.0, hot_t=400.0)
    mesh = api.mesh(model, built)
    res_path = tmp_path / "partial.tfea.h5"

    # Cancel after step 1 (t=5 s).
    r_partial = api.solve(
        model, mesh, progress=lambda info: info.step < 1, built=built, path=res_path
    )
    assert r_partial.status == "partial"
    assert r_partial.n_steps >= 2
    first_hash = r_partial.meta["model_hash"]
    n_before = r_partial.n_steps

    # Continue run with a changed load temperature (450 K) to t=20 s.
    model.bcs[0] = bcs.FixedTemperature("hot", "west", T=Constant(450.0))
    r_cont = api.solve(model, mesh, built=built, path=res_path, restart=True)
    assert r_cont.status == "complete"
    assert r_cont.n_steps > n_before
    assert r_cont.meta["model_hash"] != first_hash

    # Prior segment snapshot & step range must be retained in run_manifest["history"]!
    history = r_cont.run_manifest["history"]
    assert len(history) == 1
    assert history[0]["step_range"] == [0, n_before]
    assert history[0]["model_hash"] == first_hash
    assert history[0]["model"] != ""
