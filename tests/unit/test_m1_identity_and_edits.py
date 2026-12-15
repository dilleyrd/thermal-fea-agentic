"""M1 verification: durable IDs, flat parts, schema 1->2 migration, atomic save and invalidation."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path

import pytest

from thermalfea import api
from thermalfea.core.errors import GeometryError, ModelError
from thermalfea.core.functions import Constant
from thermalfea.core.units import UnitSettings
from thermalfea.model import bcs
from thermalfea.model import geometry_ops as ops
from thermalfea.model.compare import model_changes
from thermalfea.model.invalidation import (
    classify_change,
    classify_impact,
    commit_preview,
    preview_edit,
    stage_signatures,
)
from thermalfea.model.model import SCHEMA_VERSION, Model, part_name
from thermalfea.model.serialize import from_json, to_json
from thermalfea.model.validate import validate, validate_model
from thermalfea.post.results import Results

ROOT = Path(__file__).resolve().parents[2]
COOLER_SCHEMA1 = ROOT / "examples" / "oil_cooler" / "models" / "oil-cooler.tfea"
CLOSURE_SCHEMA1 = ROOT / "examples" / "pump_closure" / "out" / "closure_steady.tfea"
CLOSURE_H5_SCHEMA1 = ROOT / "examples" / "pump_closure" / "out" / "closure_steady.tfea.h5"
V35_SCHEMA1 = ROOT / "src" / "thermalfea" / "gui" / "examples" / "v35_thermal_contact.tfea"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _two_slab_model() -> tuple[Model, api.BuiltGeometry]:
    model = api.new_model(name="two-slabs")
    geo = api.Geometry(model)
    geo.rectangle(0.0, 0.0, 0.05, 0.1, id="left_rect")
    geo.rectangle(0.05, 0.0, 0.05, 0.1, id="right_rect")
    built = api.build(model)
    api.select_surfaces(model, built, "left", where=lambda s: s.center[0] < 0.05)
    api.select_surfaces(model, built, "right", where=lambda s: s.center[0] > 0.05)
    api.select_curves(model, built, "west", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "east", where=lambda c: abs(c.center[0] - 0.1) < 1e-9)
    api.select_curves(model, built, "mid", where=lambda c: abs(c.center[0] - 0.05) < 1e-9)
    api.assign_region(model, "left", material="Copper (pure)", thickness=0.01)
    api.assign_region(model, "right", material="Aluminum, Pure", thickness=0.01)
    model.bcs += [
        bcs.FixedTemperature("hot", "west", T=400.0),
        bcs.FixedTemperature("cold", "east", T=300.0),
    ]
    return model, built


# ------------------------------------------------------------------ T01 migration & atomic save


@pytest.mark.parametrize("path", [COOLER_SCHEMA1, CLOSURE_SCHEMA1, V35_SCHEMA1])
def test_schema1_files_migrate_deterministically_and_roundtrip_twice(
    path: Path, tmp_path: Path
) -> None:
    """T01: open schema-1 files without modifying them, save copy, reload twice."""
    before_hash = _sha256(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 1

    m1 = api.load(path)
    m2 = api.load(path)
    assert _sha256(path) == before_hash  # original file is never mutated on load
    assert m1.schema_version == SCHEMA_VERSION == 2
    assert [p.uid for p in m1.parts] == [p.uid for p in m2.parts]
    assert [r.uid for r in m1.regions] == [r.uid for r in m2.regions]
    assert [c.uid for c in m1.contacts] == [c.uid for c in m2.contacts]
    assert all(c.legacy for c in m1.contacts)

    saved_copy = tmp_path / path.name
    api.save(m1, saved_copy)
    reloaded1 = api.load(saved_copy)
    reloaded2 = api.load(saved_copy)
    assert to_json(reloaded1) == to_json(reloaded2)
    assert [p.uid for p in reloaded1.parts] == [p.uid for p in m1.parts]
    assert [p.name for p in reloaded1.parts] == [p.name for p in m1.parts]
    assert [r.uid for r in reloaded1.regions] == [r.uid for r in m1.regions]
    assert [r.part_id for r in reloaded1.regions] == [r.part_id for r in m1.regions]
    assert model_changes(raw, reloaded1) == []


def test_schema1_duplicate_part_labels_preserve_exact_names_and_distinct_ids() -> None:
    """F24/§6: duplicate display names in legacy schema-1 files stay distinct by uid."""
    model = api.new_model(name="dup-labels")
    raw = to_json(model)
    raw["schema_version"] = 1
    raw.pop("parts", None)
    raw["regions"] = [
        {
            "selection": "s1", "material": "m", "thickness": 1.0,
            "material_angle": 0.0, "name": "Flange",
        },
        {
            "selection": "s2", "material": "m", "thickness": 1.0,
            "material_angle": 0.0, "name": "Flange",
        },
    ]
    raw["selections"] = {
        "s1": {"name": "s1", "dim": 2, "tags": [], "fingerprints": []},
        "s2": {"name": "s2", "dim": 2, "tags": [], "fingerprints": []},
    }
    loaded = from_json(raw)
    assert [part_name(r) for r in loaded.regions] == ["Flange", "Flange"]
    assert [p.name for p in loaded.parts] == ["Flange", "Flange"]
    assert len({p.uid for p in loaded.parts}) == 2
    assert len({r.uid for r in loaded.regions}) == 2


def test_legacy_hdf5_results_open_cleanly() -> None:
    """T01: historical schema-1 HDF5 remains readable."""
    if not CLOSURE_H5_SCHEMA1.is_file():
        pytest.skip("closure baseline HDF5 not present")
    res = Results(CLOSURE_H5_SCHEMA1)
    assert res.n_steps == 1
    t = res.temperature(0)
    assert float(t.min()) == pytest.approx(309.095357, rel=1e-6)
    assert float(t.max()) == pytest.approx(452.397163, rel=1e-6)


def test_future_schema_version_fails_cleanly() -> None:
    data = to_json(Model())
    data["schema_version"] = SCHEMA_VERSION + 1
    with pytest.raises(ModelError, match="newer version"):
        from_json(data)


def test_atomic_save_preserves_existing_file_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F24: failed atomic replacement leaves prior file intact and removes temp file."""
    target = tmp_path / "case.tfea"
    original = api.new_model(name="original")
    api.save(original, target)
    before_bytes = target.read_bytes()

    def boom(src: object, dst: object) -> None:
        raise OSError("simulated disk error")

    monkeypatch.setattr(os, "replace", boom)
    updated = api.new_model(name="updated")
    with pytest.raises(OSError, match="simulated disk error"):
        api.save(updated, target)

    assert target.read_bytes() == before_bytes
    assert list(tmp_path.iterdir()) == [target]  # temp file cleaned up


# ------------------------------------------------------------------ T02 flat parts & identity


def test_multi_region_part_draft_rename_reorder_duplicate_and_delete() -> None:
    """T02: group two regions under one part, add empty draft & neighbor, edit & delete."""
    model, built = _two_slab_model()

    housing = api.create_part(model, "Housing", ["left", "right"])
    draft = api.create_part(model, "DraftPart")
    assert len(model.parts) == 2
    assert {r.part_id for r in model.regions} == {housing.uid}

    # Multi-region part has no errors; empty draft raises a draft-part warning only.
    issues = validate(model, built)
    assert not [i for i in issues if i.severity == "error"]
    assert any(i.code == "draft-part" and i.name == "DraftPart" for i in issues)

    # Rename preserves identity & does not invalidate physics.
    before_rename = to_json(model)
    api.rename_part(model, housing.uid, "Main Housing")
    after_rename = to_json(model)
    assert housing.name == "Main Housing"
    assert classify_change(before_rename, after_rename) == "none"
    assert classify_impact(before_rename, after_rename).earliest_work == "none"
    assert model_changes(before_rename, after_rename) == []

    # Reorder parts preserves all IDs and references.
    api.reorder_parts(model, [draft.uid, housing.uid])
    assert [p.uid for p in model.parts] == [draft.uid, housing.uid]
    assert {r.part_id for r in model.regions} == {housing.uid}

    # Deleting a referenced part is refused until reassigned.
    users = api.part_users(model, housing.uid)
    assert len(users) >= 2
    with pytest.raises(ModelError, match="Reassign or cancel"):
        api.delete_part(model, housing.uid)

    # Duplicate part creates fresh IDs and flags overlap until retargeted.
    dup = api.duplicate_part(model, housing.uid, "Housing Copy")
    assert dup.uid != housing.uid
    assert any(i.code == "part-overlap" for i in validate(model, built))
    # Delete the duplicated part by reassigning back to draft after clearing duplicate regions
    model.regions = [r for r in model.regions if r.part_id != dup.uid]
    api.delete_part(model, dup.uid)

    # Reassigning housing into draft transfers regions and selections cleanly.
    api.delete_part(model, housing.uid, reassign=draft.uid)
    assert len(model.parts) == 1
    assert model.parts[0].uid == draft.uid
    assert set(model.parts[0].selections) == {"left", "right"}
    assert {r.part_id for r in model.regions} == {draft.uid}


def test_duplicate_model_allocates_fresh_ids_and_remaps_internal_links() -> None:
    """F02: duplicating a model allocates new IDs and remaps all internal references."""
    model, _ = _two_slab_model()
    part = api.create_part(model, "Body", ["left", "right"])
    model.attributes.append({"name": "role", "owner": part.uid, "value": "structural"})
    model.parameters["t_wall"] = {"unit": "m", "default": 0.01}
    model.bindings.append(
        {"target": f"regions/{model.regions[0].uid}/thickness", "parameter": "t_wall"}
    )
    model.requests.append({"name": "peak_T", "quantity": "max_temperature", "side": part.uid})
    api.ensure_ids(model)
    model.criteria.append({
        "name": "max_check", "request": model.requests[0]["uid"],
        "operator": "<=", "limit": 500.0,
    })
    api.ensure_ids(model)

    cloned = api.duplicate(model)
    assert cloned.parts[0].uid != part.uid
    assert cloned.regions[0].uid != model.regions[0].uid
    assert cloned.regions[0].part_id == cloned.parts[0].uid
    assert cloned.attributes[0]["owner"] == cloned.parts[0].uid
    assert cloned.bindings[0]["target"] == f"regions/{cloned.regions[0].uid}/thickness"
    assert cloned.requests[0]["side"] == cloned.parts[0].uid
    assert cloned.criteria[0]["request"] == cloned.requests[0]["uid"]


def test_region_outside_part_is_flagged() -> None:
    model, built = _two_slab_model()
    p_left = api.create_part(model, "LeftOnly", ["left"])
    model.regions[1].part_id = p_left.uid  # right region assigned to LeftOnly part
    issues = validate(model, built)
    assert any(i.code == "region-outside-part" for i in issues)


# ------------------------------------------------------------------ T08 invalidation & edits


def test_invalidation_covers_every_change_table_row() -> None:
    """§4 Required Change Behavior + stage signatures."""
    model, _ = _two_slab_model()
    part_l = api.create_part(model, "HotSlab", ["left"])
    part_r = api.create_part(model, "ColdSlab", ["right"])
    model.contacts.append(
        bcs.Contact("joint", "mid", Constant(1000.0), sides=[part_l.uid, part_r.uid])
    )
    api.ensure_ids(model)
    base = to_json(model)
    base_sig = stage_signatures(base)

    # 1. Rename part -> none, presentation only
    m = from_json(copy.deepcopy(base))
    api.rename_part(m, part_l.uid, "Renamed Hot")
    imp = classify_impact(base, m)
    assert imp.stage == "none" and imp.earliest_work == "none" and imp.refresh_presentation
    assert stage_signatures(m)["compile"] == base_sig["compile"]

    # 2. Display K -> degC -> none, presentation only
    m = from_json(copy.deepcopy(base))
    m.display_units = UnitSettings(temperature="degC")
    imp = classify_impact(base, m)
    assert imp.stage == "none" and imp.earliest_work == "none" and imp.refresh_presentation
    assert stage_signatures(m)["compile"] == base_sig["compile"]

    # 3. Output request / limit change -> none, evaluate stored evidence
    m = from_json(copy.deepcopy(base))
    m.requests.append({"name": "max_t", "quantity": "max_temperature"})
    imp = classify_impact(base, m)
    assert imp.stage == "none" and imp.earliest_work == "evaluate" and imp.reevaluate_outputs
    assert stage_signatures(m)["compile"] == base_sig["compile"]
    assert stage_signatures(m)["outputs"] != base_sig["outputs"]

    # 4. Conductance only -> compile only (base mesh and split reusable)
    m = from_json(copy.deepcopy(base))
    m.contacts[0].conductance = Constant(2500.0)
    imp = classify_impact(base, m)
    assert imp.stage == "results" and imp.earliest_work == "compile"
    assert not imp.remesh and not imp.resplit_contacts and imp.recompile
    assert stage_signatures(m)["contact_split"] == base_sig["contact_split"]
    assert stage_signatures(m)["compile"] != base_sig["compile"]

    # 5. Remove contact -> resplit base mesh + compile
    m = from_json(copy.deepcopy(base))
    m.contacts.clear()
    imp = classify_impact(base, m)
    assert imp.stage == "results" and imp.earliest_work == "split_and_compile"
    assert not imp.remesh and imp.resplit_contacts and imp.recompile
    assert stage_signatures(m)["mesh"] == base_sig["mesh"]
    assert stage_signatures(m)["contact_split"] != base_sig["contact_split"]

    # 6. Attribute change (no mesh-used recipe) -> compile; with mesh-used recipe -> mesh
    m = from_json(copy.deepcopy(base))
    m.attributes.append({"name": "service", "owner": part_l.uid, "value": "oil"})
    imp = classify_impact(base, m)
    assert imp.stage == "results" and imp.earliest_work == "compile"
    m_mesh = from_json(copy.deepcopy(base))
    m_mesh.selections["west"].recipe = {"attribute": {"service": "oil"}}
    m_mesh.mesh_settings.curve_sizes["west"] = 0.01
    base_mesh_recipe = to_json(m_mesh)
    m_mesh2 = from_json(copy.deepcopy(base_mesh_recipe))
    m_mesh2.attributes.append({"name": "service", "owner": part_l.uid, "value": "oil"})
    imp_mesh = classify_impact(base_mesh_recipe, m_mesh2)
    assert imp_mesh.stage == "mesh" and imp_mesh.earliest_work == "mesh" and imp_mesh.remesh

    # 7. Geometry dimension change -> geometry
    m = from_json(copy.deepcopy(base))
    assert isinstance(m.geometry[0], ops.Rectangle)
    m.geometry[0].width = 0.06
    imp = classify_impact(base, m)
    assert imp.stage == "geometry" and imp.earliest_work == "geometry" and imp.rebuild_geometry
    assert stage_signatures(m)["geometry"] != base_sig["geometry"]


def test_grouped_edit_preview_cancel_commit_and_stale_revision() -> None:
    """F20/T08: preview without mutation, cancel, commit, and reject stale revisions."""
    model, _ = _two_slab_model()
    original_json = to_json(model)

    preview = preview_edit(
        model,
        lambda m: setattr(m.bcs[0], "T", Constant(450.0)),
        base_revision=3,
        description="Raise hot temperature",
    )
    assert preview.changed
    assert preview.impact.earliest_work == "compile"
    assert to_json(model) == original_json  # preview did not mutate live model

    # Stale revision is rejected without mutating model.
    with pytest.raises(ModelError, match="stale edit preview"):
        commit_preview(model, preview, current_revision=4)
    assert to_json(model) == original_json

    # Matching revision commits cleanly and increments revision.
    new_rev = commit_preview(model, preview, current_revision=3)
    assert new_rev == 4
    assert isinstance(model.bcs[0], bcs.FixedTemperature)
    assert model.bcs[0].T == Constant(450.0)


def test_failed_geometry_build_restores_previous_gmsh_session_for_meshing() -> None:
    """F20/T08: a failed rebuild restores the prior valid Gmsh model so meshing still works."""
    good, built = _two_slab_model()
    bad = api.new_model(name="two-slabs")  # same name as good!
    bad.geometry.append(ops.Rectangle("bad_rect", 0.0, 0.0, -1.0, 0.1))

    with pytest.raises(GeometryError, match="positive"):
        api.build(bad)

    # Prior valid build must still be live and meshable immediately!
    mesh = api.mesh(good, built)
    assert mesh.n_nodes > 0
    assert not [i for i in validate_model(good, mesh) if i.severity == "error"]
