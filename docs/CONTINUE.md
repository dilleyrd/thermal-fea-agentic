# Continue Specification 01

**14 December 2026 · M1–M8 COMPLETE — READY FOR §9 OWNER REVIEW.**

All milestones M1–M8 of [PLAN.md](../PLAN.md) for Specification 01
([01-ThermalFEA-Associative-Engineering-v1.1.md](../01-ThermalFEA-Associative-Engineering-v1.1.md),
preserved untracked) are implemented, independently verified, and packaged. **Execution is
stopped at the §9 owner review gate** — do not begin Specification 02 without explicit owner
approval.

## Verified Release Snapshot

- **Reviewed commit:** `b464734894f86131581a0640c870c06ea2fcff9d` (CR-01–CR-07 fixes ready in
  working tree for owner review & commit; Specification 02 still on hold).
- **Lint & guide sync:** `ruff check .` passed (0 issues); `scripts/build_guide.py --check` passed
  (`generated pages are up to date`).
- **Full test suite:** **3,125 passed, 0 failed, 0 errors, 0 skipped in `162.39 s`** (+16 new
  CR-01–CR-07 regression & widget tests over `b464734`; +79 over baseline `4481d19`).
  - 100,000-node, 100-step linear transient performance gate: **`11.58 s`** (budget `60 s`).
  - Selection resolution + mesh mapping scaling: `0.0006 s` (13 curves) to `0.0053 s` (97 curves / 1,408 elements).
- **Windows frozen executable (`dist/ThermalFEA`):** Rebuilt from the post-review tree in `80 s`
  (`374 MB`); both `thermalfea-cli.exe` (`info` + `solve`) and `ThermalFEA.exe` (offscreen GUI
  smoke test) passed in `scripts/build_exe.ps1` and `tests/packaging/test_frozen.py`.
- **Documentation & traceability:**
  - [requirements-traceability.md](requirements-traceability.md) — F01–F26, T01–T12, and CR-01–CR-07 closeout verified.
  - [subagent-log.md](subagent-log.md) — Complete subagent review log (`S01-01`–`S01-09`) and Gemini calibration matrix.
  - [associative-engineering-guide.md](associative-engineering-guide.md) — Desktop & Python workflows, visible Engineering dock controls, saved formats, and §9 owner review walkthroughs.

## Running handoff log · newest first

### 2026-12-14 · Code review CR-01–CR-07 closed (Ready for §9 Owner Review)

- Reproduced and fixed all 7 findings from the code review of `b464734`:
  - **CR-01:** Added `mesh_coverage_audit` fallback in `model/audit.py` + `model/validate.py` so `api.solve(model, mesh)` (without `built=`) enforces unequal-thickness contacts, legacy warnings, strict unclassified exteriors, and actionable `strict-requires-build` guidance consistently with `built=`.
  - **CR-02:** Added cycle-safe `_transitive_mesh_dependencies` in `model/invalidation.py` following nested selection `ref`/set-op chains, `$param` refs, `owner`/`adjacent_owner` parts, and `attribute` predicates across both old and new states.
  - **CR-03:** Upgraded `check_readback` + added `evaluate_readback` in `model/audit.py` with explicit schema/key validation (`readback-invalid-expectation`), quantity-specific tolerances (`1e-12 m^2` area default), exclusive-by-default owner checks (`owner_mode`), and `readback-unavailable` vs mismatch distinction.
  - **CR-04:** Enforced strict scope matching in `is_reviewed` (missing caller context never satisfies a declared `build_id`/`revision`/`fingerprint`), added `review_fingerprint(model)` so engineering edits automatically expire obsolete approvals while preserving self-validity and save/reopen, and threaded `revision` through `validate`/`coverage_audit`/`interface_inventory`.
  - **CR-05 (`S01-09`, `flash` Tier `[B]`, Neon-reviewed):** Added 9 modal `QDialog` forms and 10 visible authoring buttons across Tabs 1–4 of `gui/engineering_tools.py`, visible review scope/reason display, and 6 real widget-driven `qtbot.mouseClick` tests in `tests/gui/test_m7_desktop_workflows.py`.
  - **CR-06:** Stored per-segment `associations`/`readback` in `ResultsWriter._prior_segment`, guarded `set_status` against zero-step restarts (`_model_pending`), and resolved historical step `model_hash`, `model`, and `associations` per segment in `post/measurements.py` (never substituting a later model).
  - **CR-07:** Switched `ContactTerm` physical bounds in `readback_assignments` from `b.geom.xgp` to compiled facet node coordinates `mesh.nodes[b.conn.ravel()]`, retaining `quadrature_bounds` separately.
- Rebuilt `dist/ThermalFEA`, re-ran oil-cooler batch study, and verified **3,125/3,125** pytest passes + `ruff` + `build_guide.py --check`.
- **Next action:** Await owner acceptance of CR-01–CR-07 closeout and instructions on committing/pushing or starting Specification 02.

### 2026-12-14 · M7 & M8 complete (Ready for §9 Owner Review)

- Completed M7:
  - Verified `examples/oil_cooler/associative_study.py` (F19) and added transient `$param` resolution in `model/recipes.py::resolve_case` so parameterized recipes remain symbolic on saved models.
  - Reviewed and integrated `S01-08` (`src/thermalfea/gui/engineering_tools.py` + `tests/gui/test_m7_desktop_workflows.py`), added `"directed_heat"` unit mapping, and wired `attach_engineering` in `src/thermalfea/gui/app.py`.
  - Added and passed `tests/verification/test_spec01_acceptance.py` covering T01 (CLI on materialized case), T05 (§8 cooler study + remesh parity), T06/T07 (§8 pump closure seat study + strict coverage), and T08 (§4 call-count matrix).
- Completed M8:
  - Fixed full-suite regressions caught during final verification: re-exported `_comparable` in `gui/document.py`, cleared `uid` on duplicated/copied items in `gui/tree.py`, guarded `ConvectionTerm` subclasses (`CorrelationConvectionTerm`, `ThroughPlaneStreamTerm`) in `model/audit.py::readback_assignments`, and regenerated `guide/tutorials/models/*.tfea` for schema 2.
  - Rebuilt `dist/ThermalFEA` via `scripts/build_exe.ps1` (passed CLI & GUI smoke tests).
  - Passed full 3,109-test suite, `ruff check .`, `build_guide.py --check`, and scaling benchmark.
  - Authored `docs/associative-engineering-guide.md` and updated all continuity documents.
- **Next action:** Await owner review and acceptance under Specification 01 §9 (and explicit decision on committing/pushing or starting Specification 02).

### 2026-12-14 · M1–M6 complete

- M1: Schema 1→2 migration, deterministic durable UIDs, flat parts, atomic save, Qt-free `model/invalidation.py`, grouped edit previews (`Document.preview_edit`/`commit_preview`), and atomic staged Gmsh model rollback (`GmshSession.next_model_name`).
- M2: `geometry/topology.py` read-only topology snapshots, physical planar/axisymmetric measures, coincidence/unexpected-merge diagnostics, 3D readiness, and `BuildContext.reidentify` ambiguity refusal.
- M3 (`S01-06`): `model/cases.py` dimensioned parameters, expressions, bindings, isolated configurations, and versioned templates.
- M4: `model/recipes.py` typed attributes, declarative selection recipes & expectations, dependency cycle detection, FE mesh mapping, and ordered stream path verification.
- M5: Directed contact (`directed_heat:<name>`), `model/audit.py` interface inventory, coverage audit, Owner Decisions 1–3, strict mode, scoped reviews, and F25 independent compiled readback.
- M6 (`S01-07` + primary): `post/measurements.py` measurements & criteria with provenance, HDF5 `run_manifest` + restart history + `archive_results`, and worker-safe staging/generation checks in `gui/solve_tools.py`.
