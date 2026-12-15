"""M7/S01-08 desktop workflow tests: Engineering dock, associative tools & T09 SI parity."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QObject, Qt, Signal

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.gui.document import Document
from thermalfea.gui.engineering_tools import EngineeringController, attach_engineering
from thermalfea.model import bcs
from thermalfea.model.model import InitialCondition
from thermalfea.model.settings import SolutionSettings
from thermalfea.post.results import Results


class _HighlightSpyView(QObject):
    """Minimal SceneView spy capturing ``highlight(dim, tags)`` calls."""

    selection_changed = Signal(int, list)
    point_picked = Signal(float, float, float)

    def __init__(self) -> None:
        super().__init__()
        self.highlights: list[tuple[int, list[int]]] = []

    def widget(self) -> Any:  # pragma: no cover - unused in unit tests
        return None

    def set_geometry(self, built: Any) -> None: ...
    def set_mesh(self, mesh: Any, color_by: Any = None) -> None: ...
    def set_field(self, spec: Any) -> None: ...
    def set_symbols(self, symbols: list[Any]) -> None: ...
    def set_overlay(self, layer: str, items: list[Any]) -> None: ...
    def set_entity_colors(
        self, dim: int, colors: dict[int, str], legend: list[tuple[str, str]]
    ) -> None: ...
    def set_axis_visible(self, visible: bool) -> None: ...
    def set_selection_mode(self, mode: str) -> None: ...

    def highlight(self, dim: int, tags: list[int]) -> None:
        self.highlights.append((int(dim), [int(t) for t in tags]))

    def fit(self) -> None: ...
    def save_image(self, path: str, dpi: int = 200) -> None: ...


def _two_slab_doc() -> tuple[Document, _HighlightSpyView]:
    """Build a two-slab planar document with left/right surface selections."""
    model = api.new_model(name="two-slabs")
    geo = api.Geometry(model)
    geo.rectangle(0.0, 0.0, 0.1, 0.05, id="left_rect")
    geo.rectangle(0.1, 0.0, 0.1, 0.05, id="right_rect")
    model.mesh_settings.global_size = 0.025
    built = api.build(model)
    api.select_surfaces(model, built, "left_dom", where=lambda s: s.center[0] < 0.1)
    api.select_surfaces(model, built, "right_dom", where=lambda s: s.center[0] > 0.1)
    doc = Document(model)
    doc.set_built(built)
    return doc, _HighlightSpyView()


def test_dock_menus_and_live_status_badges(qtbot, window, tmp_path: Path) -> None:
    """Dock attaches hidden by default, exposes View/Tools actions, and updates live badges."""
    doc, view = _two_slab_doc()
    ctrl = attach_engineering(window, doc, view)

    assert ctrl.dock.objectName() == "EngineeringDock"
    assert ctrl.dock.windowTitle() == "Engineering"
    assert window.dockWidgetArea(ctrl.dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert ctrl.dock.isHidden()
    assert ctrl.panel.tabs.count() == 5

    assert "view.dock.engineering" in window.actions
    assert "tools.engineering" in window.actions
    assert window.actions["view.dock.engineering"] in window.menus["view"].actions()
    assert window.actions["tools.engineering"] in window.menus["tools"].actions()

    # Toggle visibility via View action and Tools action.
    window.actions["view.dock.engineering"].trigger()
    assert not ctrl.dock.isHidden()
    window.actions["view.dock.engineering"].trigger()
    assert ctrl.dock.isHidden()
    window.actions["tools.engineering"].trigger()
    assert not ctrl.dock.isHidden()

    # Initial status: geometry built, mesh & results stale.
    assert "Stale (Mesh/Results)" in ctrl.panel.status_label.text()

    # Add an empty draft part -> Draft badge appears.
    ctrl.create_part("DraftPart")
    assert "Draft" in ctrl.panel.status_label.text()

    # Add a failing selection recipe -> Unresolved badge appears.
    ctrl.define_recipe(
        "missing_edge",
        1,
        {"status": "exterior", "x": [9.0, 10.0]},
        expectations={"nonempty": True},
    )
    assert "Unresolved" in ctrl.panel.status_label.text()

    # Remove draft part & unresolved recipe, assign regions/BCs, mesh, and set results -> Current.
    doc.undo_stack.undo()  # undo define_recipe
    doc.undo_stack.undo()  # undo create_part
    doc.edit(
        "Setup solvable model",
        lambda m: (
            api.assign_region(m, "all", material="Copper (pure)", thickness=0.01),
            m.bcs.append(bcs.FixedTemperature("anchor", "all", T=Constant(300.0))),
        ),
    )
    # Fix BC selection to curves on exterior before solving/meshing
    doc.edit(
        "Fix BC curve",
        lambda m: (
            api.select_curves(m, doc.built, "west", where=lambda c: abs(c.center[0]) < 1e-9),
            setattr(m.bcs[0], "selection", "west"),
        ),
    )
    mesh = api.mesh(doc.model, doc.built)
    doc.set_mesh(mesh)
    res_path = tmp_path / "curr.tfea.h5"
    api.solve(doc.model, mesh, built=doc.built, path=res_path)
    doc.set_results(res_path)

    status = ctrl.panel.status_label.text()
    assert status == "Current"


def test_parts_and_attributes_crud_undo_and_delete_refusal(qtbot, window) -> None:
    """Tab 1: create multi-region & draft parts, rename, duplicate, delete impact & attributes."""
    doc, view = _two_slab_doc()
    ctrl = attach_engineering(window, doc, view)

    # Create a two-selection part and an empty draft part.
    assembly = ctrl.create_part("SlabAssembly", ["left_dom", "right_dom"])
    draft = ctrl.create_part("SpareDraft")
    assert len(doc.model.parts) == 2
    assert assembly.selections == ["left_dom", "right_dom"]
    assert draft.selections == []

    # Assign region to assembly so volume is known and part has an active user.
    doc.edit(
        "Assign region",
        lambda m: api.assign_region(m, "left_dom", material="Copper (pure)", thickness=0.02),
    )
    doc.edit(
        "Assign right region",
        lambda m: api.assign_region(m, "right_dom", material="Copper (pure)", thickness=0.02),
    )
    part_texts = [
        ctrl.panel.parts_list.item(i).text()
        for i in range(ctrl.panel.parts_list.count())
    ]
    assert any("SlabAssembly" in t and "multi-domain" in t and "vol=" in t for t in part_texts)
    assert any("SpareDraft" in t and "draft" in t for t in part_texts)

    # Typed attribute on assembly part.
    attr = ctrl.set_attribute(
        "clearance",
        2.5,
        owner=assembly.uid,
        kind="number",
        unit="mm",
        quantity="length",
        source="measured",
    )
    assert attr["name"] == "clearance"
    assert ctrl.panel.attributes_list.count() == 1
    assert "clearance = 2.5 mm" in ctrl.panel.attributes_list.item(0).text()

    # Rename & duplicate.
    ctrl.rename_part(assembly.uid, "MainAssembly")
    assert any(p.uid == assembly.uid and p.name == "MainAssembly" for p in doc.model.parts)
    cloned = ctrl.duplicate_part(assembly.uid, "MainAssemblyCopy")
    assert cloned.uid != assembly.uid
    assert cloned.selections == ["left_dom", "right_dom"]

    # Delete impact refusal when part is used by regions/attributes.
    undo_before = doc.undo_stack.count()
    with pytest.raises(ModelError, match="Reassign or cancel"):
        ctrl.delete_part(assembly.uid)
    assert doc.undo_stack.count() == undo_before
    assert any(p.uid == assembly.uid for p in doc.model.parts)

    # Delete with explicit reassignment succeeds as one undoable step, and undo restores it.
    ctrl.delete_part(assembly.uid, reassign=draft.uid)
    assert not any(p.uid == assembly.uid for p in doc.model.parts)
    assert not any(r.part_id == assembly.uid for r in doc.model.regions)
    assert sum(1 for r in doc.model.regions if r.part_id == draft.uid) == 2
    doc.undo_stack.undo()
    assert any(p.uid == assembly.uid for p in doc.model.parts)
    assert sum(1 for r in doc.model.regions if r.part_id == assembly.uid) == 2
    doc.undo_stack.redo()
    assert not any(p.uid == assembly.uid for p in doc.model.parts)


def test_selection_recipe_define_and_preview_highlights_exact_tags(qtbot, window) -> None:
    """Tab 2: recipe definition & preview populate preview_text and call SceneView.highlight."""
    doc, view = _two_slab_doc()
    ctrl = attach_engineering(window, doc, view)
    doc.edit(
        "Assign body",
        lambda m: api.assign_region(m, "all", material="Copper (pure)", thickness=0.01),
    )

    sel = ctrl.define_recipe(
        "top_wall",
        1,
        {"status": "exterior", "y": [0.05, 0.05]},
        expectations={
            "nonempty": True,
            "count": 2,
            "connected": True,
            "span": {"axis": "x", "range": [0.0, 0.2]},
            "area": 0.002,
            "rel_tol": 1e-8,
        },
    )
    assert sel.name == "top_wall"

    # Add a BC so "uses" in preview_text shows it.
    doc.edit(
        "Add heat flux",
        lambda m: m.bcs.append(bcs.HeatFlux("top_flux", "top_wall", q=Constant(1000.0))),
    )
    view.highlights.clear()

    rec = ctrl.preview_selection("top_wall")
    assert rec["state"] == "resolved"
    assert rec["member_count"] == 2
    assert len(rec["tags"]) == 2
    assert view.highlights[-1] == (1, rec["tags"])

    preview_txt = ctrl.panel.preview_text.toPlainText()
    assert "top_wall" in preview_txt
    assert str(rec["tags"]) in preview_txt
    assert "Reasons:" in preview_txt
    assert "Physical area:" in preview_txt
    assert "Checks:" in preview_txt
    assert "PASS" in preview_txt
    assert "top_flux" in preview_txt


def test_interfaces_audit_highlight_strict_mode_and_review(qtbot, window) -> None:
    """Tab 3: audit populates interfaces/uncovered; clicking highlights curve; review clears."""
    doc, view = _two_slab_doc()
    ctrl = attach_engineering(window, doc, view)

    doc.edit(
        "Create parts and regions",
        lambda m: (
            api.create_part(m, "HotSlab", ["left_dom"]),
            api.create_part(m, "ColdSlab", ["right_dom"]),
            api.assign_region(m, "left_dom", material="Copper (pure)", thickness=0.01),
            api.assign_region(m, "right_dom", material="Copper (pure)", thickness=0.02),
        ),
    )

    assert ctrl.panel.interfaces_list.count() == 1
    iface_text = ctrl.panel.interfaces_list.item(0).text()
    assert "cross_part" in iface_text
    assert "continuity" in iface_text
    assert "unequal thickness" in iface_text
    assert "unreviewed" in iface_text
    assert ctrl.panel.uncovered_list.count() > 0

    # Selecting interface and uncovered items highlights exact curve tag (dim=1) in SceneView.
    view.highlights.clear()
    ctrl.panel.interfaces_list.setCurrentRow(0)
    iface_data = ctrl.panel.interfaces_list.item(0).data(Qt.ItemDataRole.UserRole)
    assert view.highlights[-1] == (1, [iface_data["curve"]])

    ctrl.panel.uncovered_list.setCurrentRow(0)
    uncov_data = ctrl.panel.uncovered_list.item(0).data(Qt.ItemDataRole.UserRole)
    assert view.highlights[-1] == (1, [uncov_data["curve"]])

    # Toggle strict mode via checkbox -> edits model through Document.edit.
    ctrl.panel.strict_checkbox.setChecked(True)
    assert doc.model.strict is True
    assert "Strict mode: enabled" in ctrl.panel.audit_summary.toPlainText()

    # Record a scoped review for the cross-part continuity -> audit updates to reviewed!
    ctrl.record_review(
        "unreviewed-continuity",
        iface_data["subject"],
        "Welded assembly modeled as continuous",
    )
    assert "reviewed" in ctrl.panel.interfaces_list.item(0).text()
    assert "unreviewed" not in ctrl.panel.interfaces_list.item(0).text()


def test_parameters_configs_compare_materialize_and_template_roundtrip(
    qtbot, window, tmp_path: Path
) -> None:
    """Tab 4: parameter SI display, config compare/materialize, and template save/instantiate."""
    doc, view = _two_slab_doc()
    ctrl = attach_engineering(window, doc, view)

    doc.edit(
        "Setup params and region",
        lambda m: (
            api.assign_region(m, "left_dom", material="Copper (pure)", thickness=0.01),
            api.assign_region(m, "right_dom", material="Copper (pure)", thickness=0.01),
            m.parameters.update({
                "T_hot": {"unit": "degC", "default": 100.0, "min": 0.0, "max": 300.0},
                "k_len": {"unit": "mm", "default": 10.0, "min": 1.0, "max": 50.0},
                "double_len": {"unit": "m", "expression": "2 * k_len"},
            }),
        ),
    )

    param_texts = [
        ctrl.panel.params_list.item(i).text()
        for i in range(ctrl.panel.params_list.count())
    ]
    assert any("T_hot = 373.15 SI" in t for t in param_texts)
    assert any("double_len = 0.02 SI" in t for t in param_texts)

    ctrl.define_configuration(
        "alu_hot",
        parameters={"T_hot": 150.0},
        materials={"left_dom": "Aluminum, Pure"},
        description="Hot aluminum test case",
    )
    assert ctrl.panel.configs_list.count() == 1

    diff = ctrl.compare_configurations(None, "alu_hot")
    assert "T_hot" in diff["differences"]["parameters_si"]
    assert "left_dom" in diff["differences"]["materials"]
    cmp_text = ctrl.panel.compare_text.toPlainText()
    assert "alu_hot" in cmp_text
    assert "T_hot" in cmp_text
    assert "Aluminum, Pure" in cmp_text

    # Standalone materialization leaves document untouched.
    standalone, manifest = ctrl.materialize_configuration("alu_hot")
    assert manifest["configuration"] == "alu_hot"
    assert standalone.regions[0].material == "Aluminum, Pure"
    assert doc.model.regions[0].material == "Copper (pure)"

    # Grouped-edit apply mutates document in one undoable step.
    undo_before = doc.undo_stack.count()
    ctrl.materialize_configuration("alu_hot", apply=True)
    assert doc.undo_stack.count() == undo_before + 1
    assert doc.model.regions[0].material == "Aluminum, Pure"
    doc.undo_stack.undo()
    assert doc.model.regions[0].material == "Copper (pure)"

    # Template save & instantiate round-trip.
    tmpl_path = tmp_path / "slab_template.json"
    ctrl.save_template(
        tmpl_path,
        name="SlabTemplate",
        version="1.0.0",
        required_inputs=["T_hot"],
    )
    inst = ctrl.instantiate_template(tmpl_path, inputs={"T_hot": 125.0}, name="Instantiated")
    assert inst.name == "Instantiated"
    assert inst.parameters["T_hot"]["default"] == pytest.approx(125.0)
    assert inst.template["name"] == "SlabTemplate"


def _solve_transient_bar(
    tmp_path: Path,
    *,
    filename: str,
    hot_temp_k: float,
    mesh_size: float = 0.025,
) -> tuple[Document, Path]:
    """Solve a 2-step transient bar and return (Document, results_path)."""
    model = api.new_model(name="transient-t09")
    api.Geometry(model).rectangle(0.0, 0.0, 0.1, 0.05, id="bar")
    model.mesh_settings.global_size = mesh_size
    built = api.build(model)
    api.select_curves(model, built, "west", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "east", where=lambda c: abs(c.center[0] - 0.1) < 1e-9)
    api.create_part(model, "Bar", ["all"])
    api.assign_region(model, "all", material="Copper (pure)", thickness=0.02)
    model.initial_condition = InitialCondition("uniform", value=Constant(300.0))
    model.bcs += [
        bcs.FixedTemperature("hot", "west", T=Constant(hot_temp_k)),
        bcs.Convection("cool", "east", h=Constant(250.0), T_inf=Constant(300.0)),
    ]
    model.solution = SolutionSettings(
        kind="transient",
        theta=1.0,
        initial_dt=5.0,
        end_time=20.0,
        auto_timestep=False,
        output="times",
        output_times=[10.0, 20.0],
    )
    mesh = api.mesh(model, built)
    res_path = tmp_path / filename
    api.solve(model, mesh, built=built, path=res_path)

    doc = Document(model)
    doc.set_built(built)
    doc.set_mesh(mesh)
    doc.set_results(res_path)
    return doc, res_path


def test_t09_gui_vs_python_si_parity_history_and_criteria_without_solve(
    qtbot, window, tmp_path: Path, monkeypatch
) -> None:
    """T09: GUI measurements match api.measure in SI & convert to degC; history & zero-solve."""
    doc, active_path = _solve_transient_bar(tmp_path, filename="active.tfea.h5", hot_temp_k=400.0)
    # Create an earlier archived run with a different boundary temperature and add to history.
    _, archived_path = _solve_transient_bar(
        tmp_path, filename="archived.tfea.h5", hot_temp_k=360.0, mesh_size=0.05
    )
    doc.result_history.append(archived_path)

    doc.edit(
        "Add requests and criteria",
        lambda m: (
            m.requests.extend([
                {
                    "uid": "req-max-20",
                    "name": "peak_20s",
                    "quantity": "max_temperature",
                    "time": 20.0,
                },
                {
                    "uid": "req-mean-east-20",
                    "name": "east_mean_20s",
                    "quantity": "mean_temperature",
                    "selection": "east",
                    "time": 20.0,
                },
            ]),
            m.criteria.extend([
                {
                    "uid": "crit-pass",
                    "name": "peak_below_410K",
                    "request": "peak_20s",
                    "operator": "<=",
                    "limit": 410.0,
                    "unit": "K",
                    "required": True,
                },
                {
                    "uid": "crit-fail",
                    "name": "east_above_390K",
                    "request": "east_mean_20s",
                    "operator": ">=",
                    "limit": 390.0,
                    "unit": "K",
                    "required": False,
                },
            ]),
        ),
    )

    view = _HighlightSpyView()
    ctrl = EngineeringController(window, doc, view)

    # Ensure no solve is ever triggered by measurements, run switching, or criteria reevaluation!
    def forbid_solve(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("solve must not be called during post-processing")

    monkeypatch.setattr(api, "solve", forbid_solve)

    # Compare GUI vs Python API in SI across two stored times (10 s and 20 s).
    active_results = Results(active_path)
    requests = [
        {"quantity": "min_temperature", "time": 10.0},
        {"quantity": "max_temperature", "time": 10.0},
        {"quantity": "mean_temperature", "selection": "east", "time": 10.0},
        {"quantity": "min_temperature", "time": 20.0},
        {"quantity": "max_temperature", "time": 20.0},
        {"quantity": "mean_temperature", "selection": "east", "time": 20.0},
    ]
    for req in requests:
        py_res = api.measure(active_results, req)
        gui_res = ctrl.evaluate_measurement(req)
        assert gui_res["value_si"] == pytest.approx(py_res["value_si"], rel=0.0, abs=0.0)
        assert gui_res["location"] == py_res["location"]
        assert gui_res.get("area_si") == py_res.get("area_si")
        assert gui_res["unit"] == "K"
        assert gui_res["value"] == pytest.approx(py_res["value_si"], rel=0.0, abs=0.0)

    # Switch display temperature unit to degC and re-verify SI invariance + degC display value.
    doc.edit("Use Celsius", lambda m: setattr(m.display_units, "temperature", "degC"))
    for req in requests:
        py_res = api.measure(active_results, req)
        gui_res = ctrl.evaluate_measurement(req)
        assert gui_res["value_si"] == pytest.approx(py_res["value_si"], rel=0.0, abs=0.0)
        assert gui_res["location"] == py_res["location"]
        assert gui_res.get("area_si") == py_res.get("area_si")
        assert gui_res["unit"] == "degC"
        assert gui_res["value"] == pytest.approx(py_res["value_si"] - 273.15, rel=1e-12)

    # Run combo contains Active + Historical runs with run_id and status.
    assert ctrl.panel.runs_combo.count() == 2
    active_text = ctrl.panel.runs_combo.itemText(0)
    hist_text = ctrl.panel.runs_combo.itemText(1)
    assert "Active:" in active_text and Results(active_path).run_id in active_text
    assert "complete" in active_text
    assert "Historical:" in hist_text and Results(archived_path).run_id in hist_text
    assert "complete" in hist_text

    # Select historical run -> Historical badge appears & measurement matches archived Python API!
    ctrl.select_run(archived_path)
    assert "Historical" in ctrl.panel.status_label.text()
    arch_results = Results(archived_path)
    gui_arch = ctrl.evaluate_measurement({"quantity": "max_temperature", "time": 20.0})
    py_arch = api.measure(arch_results, {"quantity": "max_temperature", "time": 20.0})
    assert gui_arch["value_si"] == pytest.approx(py_arch["value_si"], rel=0.0, abs=0.0)
    assert gui_arch["value_si"] == pytest.approx(360.0, rel=1e-6)
    assert gui_arch["unit"] == "degC"
    assert gui_arch["value"] == pytest.approx(360.0 - 273.15, rel=1e-6)

    # Evaluate criteria on active run and verify verdicts & signed margins with zero solves.
    ctrl.select_run(active_path)
    assert "Historical" not in ctrl.panel.status_label.text()
    verdict = ctrl.evaluate_criteria()
    assert verdict["status"] == "passed"
    assert verdict["required"][0]["status"] == "passed"
    assert verdict["required"][0]["margin_si"] > 0.0
    assert verdict["optional"][0]["status"] == "failed"
    assert verdict["optional"][0]["margin_si"] < 0.0

    crit_texts = [
        ctrl.panel.criteria_list.item(i).text()
        for i in range(ctrl.panel.criteria_list.count())
    ]
    assert any("Overall status: passed" in t for t in crit_texts)
    assert any("peak_below_410K: passed" in t and "margin_si=" in t for t in crit_texts)
    assert any("east_above_390K: failed" in t and "margin_si=-" in t for t in crit_texts)

    # Switch to unavailable criteria target -> unavailable status cleanly reported.
    doc.edit(
        "Require missing request",
        lambda m: m.criteria.append({
            "uid": "crit-missing",
            "name": "missing_req_crit",
            "request": "nonexistent_request",
            "operator": "<",
            "limit": 350.0,
            "required": True,
        }),
    )
    verdict_unavail = ctrl.evaluate_criteria()
    assert verdict_unavail["status"] == "unavailable"
