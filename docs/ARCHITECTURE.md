# ThermalFEA Architecture Reference

Distilled from the original ThermalFEA master plan, handover notes, and engineering records.
This document describes the permanent technical foundation that the agentic layer builds on.

## 1. Scope and Current Capabilities

- **Analysis types:** 2D steady-state and transient heat conduction (linear and nonlinear).
- **Geometry types:** 2D planar (with per-region thickness) and 2D axisymmetric (`x = r`, `y = z`, heat flows reported for the full 360° ring).
- **Elements:** 3-node triangle (`T3`), 4-node quad (`Q4`), 6-node triangle (`T6`), 8-node quad (`Q8`).
- **Materials:** Isotropic or orthotropic conductivity, density, and specific heat (constant or temperature tables). Built-in verified library of solids (`src/thermalfea/materials/data/solids.json`) and fluids (`fluids.json`) sourced from Incropera 7th ed. and NIST.
- **Geometry & Meshing:** OpenCASCADE via `gmsh==4.15.2` (pinned for cross-process mesh determinism); primitives, booleans, transforms, STEP/BREP/DXF import; free, structured (transfinite), and refined meshing with quality reporting.
- **Loads & BCs:** Fixed temperature, heat flux, heat flow (W), volumetric heat generation, convection (specified $h$ or correlation), ambient radiation, thermal contact resistance, initial conditions. Functions may be constant, tabular, or expressions of `(t, x, y, T)`.
- **Convection & Flow:** Verified forced and natural convection correlations (`src/thermalfea/convection/correlation_info.py`) plus coupled 1D streams and pipe networks.
- **Post-processing:** Contours, flux vectors, nodal histories, path profiles, probes, reactions, energy balance, contact heat flows, CSV/VTU/GIF export, and self-contained HTML reports.
- **On hold (excluded from current scope):** Enclosure radiation (M9) and phase change (M10.2).

## 2. Technology Stack

| Purpose | Choice | Notes |
|---|---|---|
| Language | Python 3.11+ | Type hints everywhere; project venv `.venv` |
| Numerics | NumPy, SciPy (`scipy.sparse`, SuperLU `splu`) | Unsymmetric matrices occur with flow coupling |
| Geometry + mesh | `gmsh==4.15.2` (OpenCASCADE kernel) | Pinned for deterministic mesh repeatability |
| Desktop GUI | PySide6 (Qt 6) + Matplotlib (`FigureCanvasQTAgg`) | Single Matplotlib renderer for screen and export |
| Model file | JSON (`.tfea`) | Sorted keys, 2-space indent, SI units, diffable |
| Results storage | HDF5 (`.tfea.h5`) via `h5py` | Self-describing: embeds solved model, mesh, steps, term results |
| Export / Import | `meshio` (VTU/PVD), CSV, Pillow (GIF), `ezdxf` (optional) | |
| Quality | `pytest`, `pytest-qt`, `ruff` | Checked via `.\scripts\check.ps1` |

**Internal units are always SI with temperature in kelvin (K).** Display units convert only at UI and reporting boundaries (`src/thermalfea/core/units.py`).

## 3. Package Layout and Layer Rules

```text
src/thermalfea/
  core/        elements, quadrature, mesh, functions, units, forms, registry, errors
  materials/   material, library, data/{solids,fluids}.json
  model/       model, geometry_ops, selections, bcs, settings, serialize, validate, compare
  geometry/    gmsh_session, builder, importers, dxf
  meshing/     mesher, quality, node_sets
  physics/     conduction, capacitance, surface_loads, body_loads, radiation_ambient, contact
  convection/  correlations, correlation_info, fluid_props, evaluator, calculator
  flow/        network, stream, coupling, provider
  solver/      dofs, terms, assembler, linear, nonlinear, steady, transient, timestep, results_writer, run
  post/        results, recovery, reactions, energy, path, plots, summary, export, report
  gui/         app, main_window, document, tree, scene, viewport_mpl, property_panels/, commands, worker
  api.py       public headless scripting facade
  cli.py       CLI (`thermalfea solve`, `thermalfea info`)
```

**Enforced layer rules (`tests/unit/test_layers.py`):**
1. `core`, `materials`, `physics`, `convection`, `flow`, `solver`, and `post` **never import** `gmsh`, `PySide6`, or `thermalfea.gui`.
2. Only `geometry/` and `meshing/` import `gmsh`. All `gmsh` calls go through `GmshSession`.
3. `gui/` holds no numerics. It calls `api.py` and mutates `Model` exclusively through `Document.edit()` undoable snapshot transactions.
4. The solver takes a `Model` and `Mesh` and returns a `Results` handle headlessly. Every feature gets headless tests before GUI wiring.

## 4. Key Architectural Mechanisms to Reuse

| Mechanism | Location | Notes for Agentic Development |
|---|---|---|
| JSON round-trip serialization | `model/serialize.py` | Driven by dataclass type hints and `core/registry.py`; `to_json` / `from_json` with `schema_version` migrations. |
| Atomic document editing & staleness | `gui/document.py` | `Document.edit()` mutates a working JSON copy, pushes `ModelEditCommand` to `QUndoStack`, and `classify_change()` marks geometry/mesh/results stale. |
| Semantic model diffing | `model/compare.py` | `model_changes()` produces readable diffs in display units — ideal for agent proposal review gates. |
| Structured pre-solve validation | `model/validate.py` | Returns `Issue(severity, code, message, kind, name)` records; errors block solve, warnings do not. |
| Fingerprint selections | `model/selections.py` | Entities match by geometric `Fingerprint(dim, center, measure, bbox)` across rebuilds; node sets re-resolve at solve time (`meshing/node_sets.py`). |
| Correlation metadata & preview | `convection/correlation_info.py`, `api.htc()` | Formulas, validity ranges, characteristic lengths, and single-point evaluator without Qt dependency. |
| Assembly & solver channels | `solver/assembler.py`, `solver/terms.py` | Four channels (`add_matrix`, `add_vector`, `add_tangent`, `add_residual`), `Constraint` protocol, `DofMap.add_extra`, `FlowProvider` (updated once per Newton iterate, never inside line-search trials). |
| Sign convention & energy balance | `post/energy.py`, `post/reactions.py`, `post/summary.py` | Reported heat flow is positive **into** the body. Every solve computes energy balance (`relative_imbalance` target `< 0.1%`). |
| Term results in HDF5 | `solver/results_writer.py`, `post/results.py` | Contact heat flows (`contact_heat:<name>`) and correlation mean $h$ (`h_mean:<name>`) are stored under `/terms` (schema 2). |
| GUI forms & overlays | `core/forms.py`, `gui/scene.py` | `FormSpec`/`FieldSpec` are Qt-free; `SceneView` supports `set_overlay`, `entity_hovered`, and `entity_clicked`. |
| Mesh attachment safety | `gui/file_tools.py`, `pyproject.toml` | `gmsh==4.15.2` is pinned; the GUI checks that the stored results mesh matches the active mesh before attaching `.tfea.h5`. |
| Serialized gmsh worker | `gui/worker.py` | `GmshSession` is global/single-threaded; background agent runs/sweeps must use isolated subprocesses rather than sharing the GUI's `GmshSession`. |

## 5. Binding Extension Rules (Former Plan §7)

These rules remain binding on all code changes so future 3D / multiphysics extensions stay clean:
1. **No hard-coded space dimension:** Use `mesh.dim` and `ElementType.dim` (planar thickness and axisymmetric $2\pi r$ live in `gfactor`).
2. **Registered elements:** No `if etype == ...` outside `core/registry.py`.
3. **Boundaries are facets** (dimension `dim - 1`).
4. **Named fields via `DofMap`:** Never assume 1 DOF per node or `dof == node`.
5. **Physics are `Term`s:** Steady and transient drivers remain physics-agnostic.
6. **Registered loads, correlations, forms, and result fields:** New types register via `core/registry.py`.
7. **Replaceable `FlowProvider`:** Solid solver talks to flow only through `FlowProvider`.
8. **Viewport behind `SceneView`:** GUI code talks to `SceneView`, never Matplotlib artists directly (except `viewport_mpl.py` and standalone chart widgets allowed in `tests/unit/test_layers.py`).
9. **Generic, versioned files:** Bump `schema_version` and add a migration in `model/migrations.py` whenever file semantics change.
10. **Linear solver behind `solver/linear.py`.**
11. **Vectorize over elements:** No Python loops over elements or nodes in assembly or recovery.

## 6. Reference Documents

- [docs/theory.md](theory.md) — Authoritative governing equations, correlations, and numerical methods (source for `guide/theory.md`).
- [docs/verification.md](verification.md) — Analytical verification benchmarks (`V-01`–`V-37`) and tolerances (source for `guide/verification.md`).
- [docs/data-model.md](data-model.md) — Public data model classes, file formats, and `SceneView` / API signatures (checked by `tests/unit/test_materials.py`).
- [docs/gui-conventions.md](gui-conventions.md) — Binding UX conventions (`C1`–`C14`) for all PySide6 panels, pickers, and result items.
- [docs/vv-report.md](vv-report.md) — Verification and validation test report (`scripts/vv_report.py`).
- [docs/AGENTIC_DESIGN.md](AGENTIC_DESIGN.md) — Architecture, milestones, benchmark, and open design decisions for the agentic evolution.
