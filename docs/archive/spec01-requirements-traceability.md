# Specification 01 · requirements and verification (FROZEN at `f4fc756`)

[Specification v1.1](../01-ThermalFEA-Associative-Engineering-v1.1.md) governs acceptance.
[PLAN.md](../PLAN.md) defines milestones M0–M8. Every capability (F01–F26), acceptance
scenario (T01–T12), and code review finding (CR-01–CR-07 plus CR-03 follow-up hardening at
commit `f4fc756`) has been implemented, verified (`3,125 passed, 0 failed, 0 skipped`, `ruff`
clean, guide pages in sync), and frozen for owner acceptance testing via
[docs/spec01-owner-acceptance-guide.html](spec01-owner-acceptance-guide.html).

| ID | Capability | Implementation | Component and stage | Acceptance | Verification | Residual notes / limitations |
|---|---|---|---|---|---|---|
| F01 | Flat parts | Implemented | `model/model.py`, `model/identity.py`, `gui/engineering_tools.py` · M1/M7 | T01 T02 | Verified (`test_m1_identity_and_edits`, `test_m1_grouped_edits`, `test_m7_desktop_workflows`) | Supports empty draft and multi-domain parts while keeping `ModelTree` region compatibility. |
| F02 | Durable references | Implemented | `model/identity.py`, `model/model.py`, `model/bcs.py`, `model/serialize.py` · M1 | T01 T02 | Verified (`test_m1_identity_and_edits`, `test_serialize`, `test_compare`) | Deterministic `stable_id`, two-pass `duplicate` UID remapping, delete refusal without `reassign`. |
| F03 | Build topology | Implemented | `geometry/topology.py`, `geometry/builder.py` · M2 | T02 T06 | Verified (`test_m2_topology`, `test_builder_booleans`, `test_builder_primitives`) | Pre-fragment entities, `coincident_disconnected`, `unexpected_merges`, exact straight bounds, 3D `domain_dim`/`edges` readiness. |
| F04 | Physical measures | Implemented | `geometry/topology.py`, `model/recipes.py`, `model/audit.py` · M2/M4/M5 | T02 T03 T11 | Verified (`test_m2_topology`, `test_m4_recipes`, `test_m5_audit_and_readback`, `test_spec01_acceptance`) | Planar thickness & axisymmetric `2*pi*r_centroid` geometry measures + FE integrated weights; Owner Decision 1 unequal-thickness rules enforced. |
| F05 | Correspondence | Implemented | `geometry/builder.py`, `model/recipes.py` · M2/M4 | T02 T04 | Verified (`test_m2_topology`, `test_m4_recipes`) | Candidate evidence recorded; refuses silent lowest-tag collapse on ambiguity; never overwrites authored target on failure. |
| F06 | Typed classifications | Implemented | `model/recipes.py`, `gui/engineering_tools.py` · M4/M7 | T04 T05 | Verified (`test_m4_recipes`, `test_m7_desktop_workflows`) | Typed `text`/`bool`/`enum`/`number` attributes with SI unit/quantity, source, review status, and merge conflict detection. |
| F07 | Predicate algebra | Implemented | `model/recipes.py`, `api.py` · M4 | T03 T04 T05 | Verified (`test_m4_recipes`, `test_spec01_acceptance`, `test_m7_desktop_workflows`) | `union`/`intersection`/`difference`, `owner`, `adjacent_owner`, `op`, `status`, `x`/`y`/`radius`, `normal`, `attribute`, `include`/`exclude`, `$param` evaluation. |
| F08 | Preview and repair | Implemented | `model/recipes.py`, `api.py`, `gui/engineering_tools.py` · M4/M7 | T04 T05 T07 | Verified (`test_m4_recipes`, `test_m7_desktop_workflows`) | Returns members, reasons, deltas, owners, physical/FE measures, uses, repair options, and `SceneView.highlight`. |
| F09 | Expectations | Implemented | `model/recipes.py`, `model/validate.py` · M4 | T04 T05 | Verified (`test_m4_recipes`, `test_spec01_acceptance`) | Verifies `nonempty`, `count`, `owners`, `connected`, `span` (gap/overlap/extra-end-face), `area`, and `volume`. |
| F10 | Unified mapping | Implemented | `model/recipes.py`, `api.py`, `solver/compile.py` · M4/M6 | T03 T04 T05 T09 T11 | Verified (`test_m4_recipes`, `test_spec01_acceptance`, `test_m6_measurements_and_criteria`) | Single resolver feeds preview, validation, meshing, compilation, and ordered `Stream` path/inlet/coverage checks. |
| F11 | Interface inventory | Implemented | `model/audit.py`, `geometry/topology.py`, `gui/engineering_tools.py` · M2/M5/M7 | T02 T06 | Verified (`test_m2_topology`, `test_m5_audit_and_readback`, `test_m7_desktop_workflows`) | Classifies partitions vs. cross-part continuity vs. finite contacts with side areas, unequal-thickness flags, and review state. |
| F12 | Directed contact | Implemented | `physics/contact.py`, `model/bcs.py`, `model/audit.py` · M5 | T06 | Verified (`test_m5_audit_and_readback`, `test_spec01_acceptance`, `test_term_results`, `test_v35_thermal_contact`) | Per-oriented-facet-group accumulation (`directed_heat:<name>`), preserves legacy `contact_heat:<name>`, blocks duplicate/exterior/wrong-pair/new unequal-thickness contacts. |
| F13 | Effective loads | Implemented | `model/recipes.py`, `model/audit.py`, `model/validate.py` · M4/M5 | T03 T06 T07 T11 | Verified (`test_m4_recipes`, `test_m5_audit_and_readback`) | Rejects zero-area total loads; confirms integrated W vs. W/m² and W/m³ on compiled support; counts union area once. |
| F14 | Coverage audit | Implemented | `model/audit.py`, `model/validate.py`, `gui/engineering_tools.py` · M5/M7 | T06 T07 T11 | Verified (`test_m5_audit_and_readback`, `test_spec01_acceptance`, `test_m7_desktop_workflows`) | Global & per-part exterior areas, explicit insulation vs. implicit zero-flux, additive overlaps, conflicting fixed temperatures (Decision 3), connected thermal components. |
| F15 | Issues and policy | Implemented | `model/validate.py`, `model/audit.py`, `gui/engineering_tools.py` · M3–M5/M7 | T04 T06 T07 T10 T11 | Verified (`test_m5_audit_and_readback`, `test_spec01_acceptance`, `test_m7_desktop_workflows`, `test_validate`) | Extended `Issue` with `stage`, `subject_ids`, `observed`, `expected`, `unit`, `guidance`, `pending`; strict enforcement (`uncovered-exterior`, `unreviewed-continuity`) and build-scoped `record_review`. |
| F16 | Dimensioned parameters | Implemented | `model/cases.py`, `model/recipes.py` · M3 | T05 T10 | Verified (`test_m3_cases`, `test_spec01_acceptance`, `test_m7_desktop_workflows`) | Dimensional arithmetic (`pi`/`π`, integer powers, temperature-difference enforcement rejecting bare `°C`/`°F`), range/cycle checks, copy-based `apply_parameters`. |
| F17 | Configurations | Implemented | `model/cases.py`, `gui/engineering_tools.py` · M3/M7 | T05 T10 | Verified (`test_m3_cases`, `test_spec01_acceptance`, `test_m7_desktop_workflows`) | Isolated overlays (`define_configuration`, `clone_configuration`, `compare_configurations`, `materialize_configuration`) retaining base UIDs and external dependency SHA-256 manifest. |
| F18 | Versioned templates | Implemented | `model/cases.py`, `api.py`, `gui/engineering_tools.py` · M3/M7 | T05 T10 | Verified (`test_m3_cases`, `test_spec01_acceptance`, `test_m7_desktop_workflows`) | Atomic `save_template`, future-format rejection, fresh-ID `instantiate_template` with pinned `model.template` metadata. |
| F19 | Batch study | Implemented | `examples/oil_cooler/associative_study.py` · M7 | T05 T10 | Verified (`test_spec01_acceptance::test_t05_and_t01_oil_cooler_associative_study_and_cli`) | Runs nominal, 14 mm OD, high flow, split wall, and isolated `impossible_od` failure; writes `effective_inputs.json`, materialized `.tfea`/`.h5`, CSV/JSON summaries. |
| F20 | Equivalent edits | Implemented | `model/invalidation.py`, `gui/document.py`, `geometry/gmsh_session.py`, `gui/engineering_tools.py` · M1/M2/M7 | T01 T07 T08 T09 | Verified (`test_m1_grouped_edits`, `test_m2_topology`, `test_m7_desktop_workflows`, `test_spec01_acceptance`) | `preview_edit`/`commit_preview` with revision guard, `Document.edit` single-step undo, atomic staged Gmsh model rollback (`next_model_name`), 5-tab Engineering dock. |
| F21 | Reuse and history | Implemented | `model/invalidation.py`, `gui/document.py`, `gui/solve_tools.py`, `solver/results_writer.py` · M1/M6 | T05 T06 T08 T09 | Verified (`test_m1_identity_and_edits`, `test_m6_worker_safety`, `test_m6_runs_and_history`, `test_spec01_acceptance`) | Qt-free `classify_impact` + `stage_signatures`, unique staging paths + generation check preventing late worker overwrite, `archive_results`, `result_history`. |
| F22 | Measurements | Implemented | `post/measurements.py`, `gui/engineering_tools.py` · M6/M7 | T05 T06 T09 T12 | Verified (`test_m6_measurements_and_criteria`, `test_m7_desktop_workflows`, `test_spec01_acceptance`) | Run-bound extrema with location, physical-area-weighted means, directed contact/stream/energy measurements, subset refusal, exact GUI-vs-Python SI parity. |
| F23 | Run record | Implemented | `solver/results_writer.py`, `solver/run.py`, `post/results.py` · M6 | T01 T05 T08 T09 T12 | Verified (`test_m6_runs_and_history`, `test_results`, `test_restart_api`) | Stores `run_id`, `case_id`, `status` (`complete`/`partial`), `associations`, `readback`, and `run_manifest` (with restart segment `history`); legacy schema-1 HDF5 reads with `"unknown"`. |
| F24 | Compatibility | Implemented | `model/migrations.py`, `api.py`, `model/compare.py`, `cli.py`, `gui/document.py`, `gui/tree.py` · M1/M6/M8 | T01 T09 T10 T12 | Verified (`test_m1_identity_and_edits`, `test_spec01_acceptance`, `test_serialize`, `test_compare`, `test_restart_api`, `test_tutorials`) | Non-destructive schema 1→2 migration, `legacy=True` contact preservation, future-version rejection, atomic save (`os.replace`), CLI `info`/`solve`, full backward compatibility. |
| F25 | Assignment readback | Implemented | `model/audit.py`, `api.py` · M5 | T11 T12 | Verified (`test_m5_audit_and_readback`, full solver regression suite) | Independently reads compiled `Mesh`, `FacetBatch`, `ElementBatch`, `ContactTerm`, `StreamTerm`, and constraints before solve; blocks strict/error mismatches including wrong-side heater & corrupted facets. |
| F26 | Executable criteria | Implemented | `post/measurements.py`, `gui/engineering_tools.py` · M6/M7 | T12 | Verified (`test_m6_measurements_and_criteria`, `test_m7_desktop_workflows`, `test_spec01_acceptance`) | Pre-rounding SI comparisons, signed margins, provenance (`reference_type`, `shared_dependencies`), `record_verdict` history retention, zero-solve reevaluation. |

## Acceptance scenario verification summary (T01–T12)

| ID | Status | Primary tests & observed outcomes |
|---|---|---|
| T01 | Verified | `test_m1_identity_and_edits`, `test_spec01_acceptance::test_t05_and_t01_oil_cooler_associative_study_and_cli`, `test_serialize`, `test_restart_api`. Frozen schema-1 cooler/closure models and legacy HDF5 open read-only, round-trip cleanly twice, reject future schema versions, and pass CLI `thermalfea info` & `thermalfea solve` (exit 0). |
| T02 | Verified | `test_m1_identity_and_edits`, `test_m1_grouped_edits`, `test_m2_topology`, `test_m7_desktop_workflows`. Multi-domain and empty draft parts, rename/reorder/duplicate, delete refusal & reassignment, coincident disconnected vs. unexpected merge diagnostics, same-part partition classification. |
| T03 | Verified | `test_m4_recipes`. `0.2 × 0.1 × 0.01 m` plate yields `0.0002 m³` and `0.002 m²` on split long edge; 50 W total load gives `25,000 W/m²` then `12,500 W/m²` at doubled thickness; fixed flux yields `100 W`; integrated within `1e-8` relative; zero-area axis total load rejected. |
| T04 | Verified | `test_m4_recipes`, `test_spec01_acceptance`. Split & reordered oil cooler walls prove radial extent, gap-free unique axial span, owners, and stream direction; contradictory merge, missing, tie, empty, cycle, and extra-end-face negative cases fail distinctly; repair & save/reload succeed. |
| T05 | Verified | `test_spec01_acceptance::test_t05_and_t01_oil_cooler_associative_study_and_cli`, `examples/oil_cooler/associative_study.py`. Nominal, 14 mm OD, high flow, split wall (`water_wall_members == 2`), and isolated `impossible_od` failure all verified against independent NTU (`<= 0.01 K` outlets, `<= 0.05%` duty, `<= 1e-8` balance, `<= 1e-6` geometry area) plus finer-mesh wall-mean parity. |
| T06 | Verified | `test_m5_audit_and_readback`, `test_spec01_acceptance::test_t06_and_t07_pump_closure_seat_study_and_coverage`. §8 slabs in both construction orders & refined, continuity, negative contacts, Owner Decision 1 (`400 W` / `500 W` legacy reproducibility vs. new/strict block), and pump closure associative `main_seat`/`seal_land` matching independent legacy `ContactHeats` within `1e-6` relative (`imbalance <= 1e-8`). |
| T07 | Verified | `test_m5_audit_and_readback`, `test_spec01_acceptance::test_t06_and_t07_pump_closure_seat_study_and_coverage`, `test_m7_desktop_workflows`. Removing `stud and nut sides` on closure triggers implicit zero-flux area & strict `uncovered-exterior` block; restoring `Adiabatic` passes; additive overlaps, Decision 3 conflicting temperatures, unanchored components, and GUI curve highlight verified. |
| T08 | Verified | `test_m1_grouped_edits`, `test_m2_topology`, `test_m6_worker_safety`, `test_spec01_acceptance::test_t08_invalidation_call_counts_for_every_change_row`. Exact rebuild/remesh/resplit/compile/solve/post counts verified across every §4 row; preview cancel/commit/undo/redo, stale revision rejection, failed-build Gmsh recovery + remesh, and late worker discard without overwriting newer active file on disk. |
| T09 | Verified | `test_m6_runs_and_history`, `test_m6_measurements_and_criteria`, `test_m7_desktop_workflows::test_t09_gui_vs_python_si_parity_history_and_criteria_without_solve`. Two transient steps, extrema location, weighted wall mean, `K`↔`degC` invariance, missing-step/subset refusal, partial/canceled runs, archived history after remesh, and exact GUI-vs-Python SI parity with zero solves. |
| T10 | Verified | `test_m3_cases`, `test_spec01_acceptance`. Reversed bounds, ambiguous `°C`/`°F` temperature difference, invalid dimensions, cyclic parameters, negative bore, and missing required template inputs rejected cleanly without mutating sibling models; valid overrides round-trip cleanly. |
| T11 | Verified | `test_m5_audit_and_readback`. Symmetric fixed-bottom/insulated-top rectangle catches both misbound heater and corrupted compiled facet mapping via F25 readback (diagnosing wrong side/x-location even under equal peak/energy closure) and blocks strict runs before solving. |
| T12 | Verified | `test_m6_measurements_and_criteria`, `test_m7_desktop_workflows`. Simultaneous outlet/duty pass & fail, signed margins, pre-rounding equality, unavailable evidence, empty required set (`unevaluated`), zero-solve limit updates, wrong run/side/time refusal, reversed slab temperatures, and unit conversions. |

## Release verification evidence · 14 December 2026 (Specification 01 Complete)

Tested working tree on top of baseline commit `4481d198245f3a71bfb699f45eb390b0cc214752`,
Windows 11 build 26300, Python 3.13.2, Gmsh 4.15.2, NumPy 2.5.4, SciPy 1.18.1, PySide6 6.12.0,
Matplotlib 3.11.2, h5py 3.16.0, pytest 9.2.0, pytest-qt 4.5.0, Ruff 0.17.5, PyInstaller 6.22.3.

### Final full verification run (post CR-01–CR-07 closeout)
- **Lint (`ruff check .`):** All checks passed (0 issues).
- **User guide sync (`scripts/build_guide.py --check`):** `generated pages are up to date` (tutorial guide models `guide/tutorials/models/{t4-plate,fin-quench,cold-plate}.tfea` regenerated to schema 2 and verified byte-identical in `tests/verification/test_tutorials.py`).
- **Windows frozen executable (`scripts/build_exe.ps1`):** Rebuilt cleanly from the post-review Spec 01 tree in `80 s` (`dist/ThermalFEA`, `374 MB`); CLI smoke (`info ok; solve ok, T = 300.000..400.000 K`) and offscreen GUI smoke (`ok, 22 nodes, T = 300.000..400.000 K`) passed.
- **Full pytest suite (`OMP_NUM_THREADS=1 python -m pytest -p no:faulthandler -q --durations=10`):** **3,125 passed, 0 failed, 0 errors, 0 skipped in `162.39 s`** (baseline `4481d19`: 3,046 passed; reviewed `b464734`: 3,109 passed; **+16 new CR-01–CR-07 tests**, zero tests removed or weakened).
  - 100,000-node, 100-step linear transient performance gate: **`11.58 s`** (baseline `13.33 s`; budget `60 s`).
  - Frozen executable smoke test (`tests/packaging/test_frozen.py::test_built_program_smoke`): **PASSED** (`6.25 s`).
  - Note on `OMP_NUM_THREADS=1` / `-p no:faulthandler`: Needed only inside the restricted Windows test sandbox to avoid an OpenMP/OpenCASCADE thread-handle `0xc0000008` trap when `PySide6` and `gmsh` load in the same process; outside the sandbox, `.\scripts\check.ps1` runs directly.

### Code review closeout (CR-01–CR-07 against `b464734`)

| ID | Status | Regression test(s) |
|---|---|---|
| CR-01 | Confirmed and fixed | `tests/unit/test_cr_code_review.py::test_cr01_solve_validation_consistent_with_and_without_built` |
| CR-02 | Confirmed and fixed | `tests/unit/test_cr_code_review.py::test_cr02_transitive_mesh_invalidation_and_cycle_safety`, `test_cr02_real_model_refinement_and_impact` |
| CR-03 | Confirmed and fixed | `tests/unit/test_cr_code_review.py::test_cr03_readback_validation_small_area_and_exclusive_owners` |
| CR-04 | Confirmed and fixed | `tests/unit/test_cr_code_review.py::test_cr04_review_scope_enforced_and_expires_after_engineering_edit` |
| CR-05 | Confirmed and fixed | `tests/gui/test_m7_desktop_workflows.py::test_widget_*` (6 widget-driven `qtbot.mouseClick` tests) |
| CR-06 | Confirmed and fixed | `tests/unit/test_cr_code_review.py::test_cr06_restart_segment_provenance_across_multiple_restarts_and_zero_step` |
| CR-07 | Confirmed and fixed | `tests/unit/test_cr_code_review.py::test_cr07_contact_physical_endpoint_bounds_not_gauss_points` |

### Selection resolution & mapping scaling profile (same machine)

| Grid (`nx`) | Surfaces | Curves | Elements | `api.build` | `api.mesh` | `resolve_case` + mesh map | `preview_selection` |
|---|---|---|---|---|---|---|---|
| 4 | 4 | 13 | 32 | 0.013 s | 0.010 s | 0.0006 s | 0.0004 s |
| 8 | 8 | 25 | 96 | 0.016 s | 0.009 s | 0.0010 s | 0.0009 s |
| 16 | 16 | 49 | 416 | 0.029 s | 0.025 s | 0.0012 s | 0.0011 s |
| 32 | 32 | 97 | 1,408 | 0.100 s | 0.091 s | 0.0053 s | 0.0050 s |

### Associative oil-cooler study numerical check (`examples/oil_cooler/associative_study.py`, `n_axial=50`)

| Case | Status | Oil outlet (FE vs NTU) | Water outlet (FE vs NTU) | Duty (FE vs NTU) | Balance rel diff | Wall members |
|---|---|---|---|---|---|---|
| `nominal` | complete | 322.0666 vs 322.0620 K (+0.0046 K) | 299.4210 vs 299.4226 K (−0.0016 K) | 118.3259 vs 118.3455 W (−0.0166%) | 1.05e−10 | 1 |
| `od_14mm` | complete | 319.8388 vs 319.8328 K (+0.0060 K) | 300.1724 vs 300.1744 K (−0.0020 K) | 127.7627 vs 127.7881 W (−0.0199%) | 2.78e−11 | 1 |
| `high_flow` | complete | 333.9943 vs 333.9918 K (+0.0025 K) | 300.7964 vs 300.7981 K (−0.0017 K) | 135.6005 vs 135.6215 W (−0.0155%) | 5.57e−11 | 1 |
| `split_wall` | complete | 322.0666 vs 322.0620 K (+0.0046 K) | 299.4210 vs 299.4226 K (−0.0016 K) | 118.3259 vs 118.3455 W (−0.0166%) | 1.14e−10 | 2 |
| `impossible_od` | failed (isolated) | — | — | `parameter 'A_ann': value -6.59734e-05 SI is outside its declared range` | — | — |
