# Continue — Specification 01 (FROZEN)

**Status: FROZEN FOR OWNER ACCEPTANCE TESTING (14 December 2026).**  
**Frozen Specification 01 Commit:** `f4fc756` (on `origin/main`, built on baseline `4481d198245f3a71bfb699f45eb390b0cc214752`).

All milestones **M0–M8** of [PLAN.md](../PLAN.md), all 26 capabilities (**F01–F26**), all 12
acceptance scenarios (**T01–T12**), and all 7 code review findings (**CR-01–CR-07** including the
CR-03 readback hardening follow-up) are complete, verified, and frozen. **Do not modify
Specification 01 behavior or begin Specification 02 without explicit owner authorization.**

## Interactive Owner Acceptance Guide

Open [docs/spec01-owner-acceptance-guide.html](spec01-owner-acceptance-guide.html) in any browser
(works 100% offline) for the complete interactive walkthrough covering all 26 capabilities
(`F01`–`F26`), 6 step-by-step illustrative sample problems, copy-paste Python/CLI/GUI procedures,
and a persistent acceptance sign-off checklist.

---

## Frozen Commit Trail (`origin/main`)

| Commit | Summary |
|---|---|
| `4481d19` | Baseline before Specification 01 (`3,046 passed`, schema 1). |
| `b464734` | Spec 01 implementation M1–M8 (`F01`–`F26`, `T01`–`T12`, `3,109 passed`). |
| `ed387be` | Code review closeout (`CR-01`–`CR-07`, 16 new regression & widget tests, `3,125 passed`). |
| `f4fc756` | CR-03 follow-up hardening (`evaluate_readback` strict tolerance, null-check & range validation, +25 malformed expectation cases, `3,125 passed`). |

---

## New-Agent Pickup Reference (Architecture & Contracts)

A new agent resuming development after owner sign-off should read this map before touching code:

### 1. New & Extended Modules (Spec 01)
- **Model & Identity (`src/thermalfea/model/`):**
  - `model.py` (`SCHEMA_VERSION = 2`, `Part`, `RegionAssignment.part_id`, `Model` associative fields: `parts`, `attributes`, `parameters`, `bindings`, `configurations`, `template`, `requests`, `criteria`, `expectations`, `reviews`, `strict`).
  - `bcs.py` (`uid` on `BoundaryCondition`, `Contact`, `Stream`; `sides` & `legacy` on `Contact`).
  - `migrations.py` (pure non-destructive `1 -> 2` migration marking legacy contacts `legacy=True`).
  - `identity.py` (`stable_id`, `ensure_ids`, `create_part`, `rename_part`, `set_part_selections`, `assign_region_to_part`, `reorder_parts`, `part_users`, `delete_part`, `duplicate_part`, `duplicate`).
  - `invalidation.py` (Qt-free `classify_change`, `classify_impact`, `stage_signatures`, cycle-safe `_transitive_mesh_dependencies`, `preview_edit`, `commit_preview`).
  - `cases.py` (dimensioned parameter arithmetic with `pi`/`π`, integer powers, temperature-difference enforcement, typed bindings, `define_configuration`, `clone_configuration`, `compare_configurations`, `materialize_configuration`, `save_template`, `load_template`, `instantiate_template`).
  - `recipes.py` (`set_attribute`, topological dependency planner with cycle paths, declarative selection predicate & set-algebra resolver with transient `$param` evaluation, expectations, FE mesh mapping, ordered `Stream` checks).
  - `audit.py` (`review_fingerprint`, `record_review`, `is_reviewed`, `interface_inventory`, `coverage_audit`, `mesh_coverage_audit`, `readback_assignments`, `evaluate_readback`, `check_readback`).
  - `validate.py` (extended `Issue`, Owner Decisions 1–3, strict policy enforcement, mesh-backed fallback when `built is None`, `revision` threading).
  - `compare.py` (`normalised()` ignoring internal UIDs/legacy/presentation fields).
- **Geometry (`src/thermalfea/geometry/`):**
  - `topology.py` (read-only 3D-ready `Topology`, `EntityFacts`, `Side`, planar/axisymmetric measures, pre-fragment `coincident_disconnected` & `unexpected_merges`, `inspect_geometry`).
  - `builder.py` (`BuiltGeometry.build_id`, `topology`, `pre_fragment`, `fragment_map`, `boolean_maps`, `reidentifications`, ambiguity refusal).
  - `gmsh_session.py` (`next_model_name`, atomic staged rollback on failed geometry builds).
- **Physics, Solver & Post (`src/thermalfea/`):**
  - `physics/contact.py` (per-oriented-facet-group `directed_heat:<name>`, legacy `contact_heat:<name>` preserved, `association()`).
  - `solver/compile.py` (unified recipe resolution).
  - `solver/results_writer.py` & `solver/run.py` (`run_id`, `case_id`, `status`, `associations`, `readback`, `run_manifest` with per-segment restart `history`, zero-step restart guard, `archive_results`).
  - `post/results.py` & `post/measurements.py` (`measure`, `evaluate_criteria`, `record_verdict`, `_segment_context` per-segment historical provenance, legacy schema-1 HDF5 fallback).
- **Desktop GUI (`src/thermalfea/gui/`):**
  - `document.py` (`revision`, `result_history`, `preview_edit`, `commit_preview`, `_comparable`).
  - `solve_tools.py` (unique staging paths + generation check preventing late worker overwrite).
  - `tree.py` (UID reset on tree duplicate / stream copy).
  - `engineering_tools.py` (5-tab **Engineering** dock, 9 modal `QDialog` authoring forms, 10 visible authoring buttons, live status badges, `Document.edit` + `SceneView.highlight` compliance).
  - `app.py` (`attach_engineering`, `AppContext.engineering`).
- **Public Facade & Examples:**
  - `src/thermalfea/api.py` (atomic `save`, re-exports all Spec 01 public services, pre-solve F25 `evaluate_readback` gate).
  - `examples/oil_cooler/associative_study.py` (F19 isolated batch study script).

### 2. Frozen Engineering Invariants & Policies (Do Not Break)
1. **Owner Decision 1 (Unequal planar thickness):** Show both side areas; warn on continuity (`unequal-thickness-continuity`); block new or strict finite contacts (`unequal-thickness-contact`); allow migrated `legacy=True` contacts in ordinary mode with `legacy-unequal-thickness-contact` warning reproducing baseline `400 W` / `500 W`.
2. **Owner Decision 2 (Coincident geometry):** Preserve conformal fragmentation default; expose pre-fragment entities, `coincident_disconnected`, and `unexpected_merges`; never infer a thermal link from proximity; warn in ordinary mode / block in strict mode.
3. **Owner Decision 3 (Conflicting fixed temperatures):** Preserve `double-fixed-temperature` on same curve and ordinary precedence on intersecting curves; report conflicting DOF/vertex, time, contributors, values, and winner; warn in ordinary mode / block in strict mode.
4. **Frozen schema-1 fixtures:** Never modify `examples/oil_cooler/models/oil-cooler.tfea`, `examples/pump_closure/out/closure_steady.tfea`, `examples/pump_closure/out/closure_steady.tfea.h5`, or `src/thermalfea/gui/examples/v35_thermal_contact.tfea`.
5. **Layer & style rules:** `tests/unit/test_layers.py` (no `gmsh`/`PySide6`/`print()` in core/solver; no Matplotlib outside viewport/charts allow-list), `tests/unit/test_spelling_color.py` (American `"color"`), `ruff` clean (`E`, `F`, `W`, `I`, `UP`, `B`, line length ≤ 100), internal SI units (kelvin).

### 3. Verified Commands & Environment Snapshot
- **Environment:** Windows 11 build 26300, Python 3.13.2 (`.venv`), Gmsh 4.15.2, NumPy 2.5.4, SciPy 1.18.1, PySide6 6.12.0, Matplotlib 3.11.2, h5py 3.16.0, pytest 9.2.0, pytest-qt 4.5.0, Ruff 0.17.5, PyInstaller 6.22.3.
- **Full verification (native shell):** `.\scripts\check.ps1` and `.\.venv\Scripts\python.exe scripts\build_guide.py --check`.
- **Full verification (restricted Windows agent sandbox):**
  ```powershell
  $env:QT_QPA_PLATFORM = "offscreen"
  $env:MPLBACKEND = "Agg"
  $env:OMP_NUM_THREADS = "1"
  .\.venv\Scripts\ruff.exe check .
  .\.venv\Scripts\python.exe -m pytest -p no:faulthandler -q --basetemp="<writable>\pytest-tmp" -o cache_dir="<writable>\pytest-cache"
  ```
- **Frozen test counts at `f4fc756`:** **3,125 passed, 0 failed, 0 errors, 0 skipped** (100,000-node gate `11.58 s` vs `60 s` budget; `ruff` clean; `build_guide.py --check` clean).
- **Windows frozen executable (`dist/ThermalFEA`):** Last built at `ed387be` (`374 MB`, `80 s`, CLI & offscreen GUI smoke tests passed); rebuild with `.\scripts\build_exe.ps1` before cutting a binary distribution if `f4fc756` (`audit.py`) must be bundled into the `.exe`.

---

## Running Handoff Log · Newest First

### 2026-12-14 · Specification 01 Frozen at `f4fc756` + Owner Acceptance HTML Guide
- Froze Specification 01 implementation state across `docs/CONTINUE.md`, `PLAN.md`, and `docs/requirements-traceability.md`.
- Added self-contained interactive HTML acceptance guide: [docs/spec01-owner-acceptance-guide.html](spec01-owner-acceptance-guide.html) covering all 26 capabilities (`F01`–`F26`) and 6 realistic step-by-step sample problems with persistent owner sign-off checkboxes.
- **Next action:** Owner executes acceptance testing using `docs/spec01-owner-acceptance-guide.html` and authorizes next phase (e.g., Specification 02).

### 2026-12-14 · `f4fc756` (CR-03 follow-up) & `ed387be` (CR-01–CR-07 closeout)
- Closed all 7 code review findings (`CR-01`–`CR-07`) plus the CR-03 readback tolerance/null/range hardening follow-up.
- Full suite verified: **3,125 passed, 0 failed, 0 errors, 0 skipped**; `ruff` clean.

### 2026-12-14 · `b464734` (Spec 01 M1–M8 complete)
- Implemented M1–M8 (`F01`–`F26`, `T01`–`T12`), desktop Engineering dock, oil-cooler batch study, regenerated schema-2 tutorial guide models, and rebuilt Windows frozen executables (`3,109 passed`).
