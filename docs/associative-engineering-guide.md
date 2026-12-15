# Associative Engineering Guide (Specification 01)

This guide documents the desktop and Python associative-engineering workflows added in
Specification 01, the saved file formats (schema-2 `.tfea`, versioned templates, and run
manifests), and the five independent review workflows for release acceptance (§9).

## 1. Environment, Run, and Test Commands

All commands run from the repository root using the local `.venv` Python environment:

```powershell
# Editable install (from local wheels or PyPI; omit --no-index/--find-links if online)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,dxf,examples,docs]"

# Launch the desktop GUI
.\.venv\Scripts\python.exe -m thermalfea.gui

# CLI entry points (work on both legacy schema-1 and materialized schema-2 .tfea models)
.\.venv\Scripts\python.exe -m thermalfea.cli info examples\oil_cooler\models\oil-cooler.tfea
.\.venv\Scripts\python.exe -m thermalfea.cli solve path\to\case.tfea -o path\to\case.tfea.h5

# Run the associative oil-cooler batch study (F19 / §8)
.\.venv\Scripts\python.exe examples\oil_cooler\associative_study.py --out out\cooler_study

# Lint, guide check, and full test suite (offscreen Qt)
$env:QT_QPA_PLATFORM = "offscreen"
$env:MPLBACKEND = "Agg"
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\python.exe scripts\build_guide.py --check
.\.venv\Scripts\python.exe -m pytest -q
```

To rebuild and smoke-test the standalone Windows executable:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_exe.ps1
.\.venv\Scripts\python.exe -m pytest tests\packaging -q
```

## 2. Saved Definition Formats

### Schema-2 `.tfea` Models (`SCHEMA_VERSION = 2`)
- **Backward compatibility (F24):** Legacy schema-1 `.tfea` files open without modifying the file
  on disk and migrate cleanly in memory (`model/migrations.py`), assigning deterministic durable
  `uid` identifiers (`model/identity.py`) and preserving legacy contact behavior (`legacy=True`).
  Files with a future `schema_version > 2` are rejected explicitly.
- **Atomic writes:** `api.save` writes to a sibling temporary file and atomically replaces the
  target via `os.replace`, leaving any prior file intact if serialization fails.
- **Associative fields stored on `Model`:**
  - `parts`: Flat parts (`name`, `selections`, `uid`, `linked`) — supporting draft (empty) parts
    and multi-domain parts.
  - `attributes`: Typed metadata (`text`, `bool`, `enum`, `number` with SI unit/quantity, source,
    scope, and review status) on parts or selections.
  - `selections[*].recipe` and `selections[*].expectations`: Declarative predicate/set-algebra
    rules (`owner`, `adjacent_owner`, `status`, `x`/`y`/`radius`, `normal`, `op`, `attribute`,
    `union`/`intersection`/`difference`, `include`/`exclude`) and expectations (`nonempty`,
    `count`, `owners`, `connected`, `span`, `area`, `volume`).
  - `parameters` & `bindings`: Dimensioned parameters, derived expressions (with dimensional
    verification and absolute vs. differential temperature enforcement), and slash-delimited
    field bindings.
  - `configurations`: Named overrides (parameters, materials, active items, settings, requests,
    criteria) with `compare_configurations` and `materialize_configuration`.
  - `requests`, `criteria`, `reviews`, `strict`: Engineering output requests, executable pass/fail
    criteria with provenance, scoped review records, and strict-mode enforcement toggle.

### Versioned Templates (`api.save_template` / `api.instantiate_template`)
- Saved as standalone JSON (`format_version = 1`) pinning `name`, `version`, `required_inputs`,
  `description`, and the serialized schema-2 model definition.
- Instantiating a template returns an independent editable copy with fresh UIDs (`duplicate`),
  validated input overrides, and pinned `model.template` lineage metadata.

### Run Records & Archiving (`*.tfea.h5`)
- Every solve records `run_id`, `case_id`, `status` (`complete` or `partial`), `associations`
  (selection/contact/stream mappings and orientation signs), `readback` (independent F25 compiled
  support observations), and `run_manifest` inside `/meta`.
- Desktop solves write to a unique staging path and check `document.generation` before archiving
  the previous result file (`archive_results`) and atomically publishing the new file, so a late
  or canceled background worker never overwrites a newer result.
- Legacy schema-1 `.tfea.h5` files remain readable with `run_id == None` and `status == "unknown"`.

## 3. Desktop Engineering Dock (`View > Engineering` / `Tools > Engineering...`)

The **Engineering** dock (`src/thermalfea/gui/engineering_tools.py`) is attached on the right side
(hidden by default) and exposes five focused tabs plus a live top status bar (`Current` /
`Stale (Geometry/Mesh/Results)`, `Draft`, `Unresolved`, `Historical`) and a **Strict mode**
toggle:

1. **Parts & Attributes:** Inspect flat parts (draft, multi-domain, computed volume) and typed
   attributes; use **New part...**, **Rename...**, **Duplicate...**, **Delete...** (with visible
   dependency list and reassignment selector), and **Add attribute...** with single-step
   undo/redo via `Document.edit`.
2. **Selection Rules:** Inspect declarative recipes and explicit selections, click **New / Edit
   recipe...** to author or edit JSON recipes and expectations, and click **Preview selection** to
   highlight exact resolved entities in the viewport (`SceneView.highlight`) and inspect
   membership reasons, owners, physical measures, expectation checks, and uses.
3. **Interfaces & Audit:** Inspect shared interfaces (cross-part continuity vs. finite contacts,
   side areas, unequal-thickness warnings, review state) and uncovered exterior boundaries; click
   any row to highlight its curve in the viewport, toggle **Strict mode**, or click **Record
   review...** to record a scoped review (showing `build_id`, `revision`, and engineering
   `fingerprint` in both the dialog and the audit summary).
4. **Parameters & Configs:** View SI-evaluated parameters and configurations; use **New config...**,
   **Compare**, **Materialize...** (standalone `.tfea` export preserving baseline or grouped
   apply-to-document), **Save template...**, and **Instantiate template...**.
5. **Runs & Criteria:** Switch between the active run and archived historical runs (`Historical`
   badge), inspect SI and display-unit measurements with exact Python API parity (including
   segment-accurate model hashes across restarts), and click **Evaluate criteria** with zero
   re-solves.

## 4. Independent Owner Review Walkthroughs (§9)

An engineer can independently verify all five Specification 01 release workflows:

1. **Legacy compatibility & round-trip (T01):**
   - Open `examples/oil_cooler/models/oil-cooler.tfea` and
     `examples/pump_closure/out/closure_steady.tfea` (and its legacy `.tfea.h5`) in the desktop
     app or via `api.load`. Save copies, reload twice, and verify unchanged names, assignments,
     and legacy results while `schema_version` upgrades cleanly to `2`.
2. **Parts, recipes, preview, and audit on a live model (T02–T04, T07):**
   - Open **Tools > Engineering...**, create a multi-domain part and a draft part, define a
     declarative curve selection recipe with `span` and `area` expectations, preview and verify
     viewport highlights, inspect **Interfaces & Audit**, toggle **Strict mode**, and record a
     scoped review or add an explicit `Adiabatic` condition to clear an uncovered exterior error.
3. **Parametric oil-cooler template & isolated batch study (T05, T10):**
   - Run `.\.venv\Scripts\python.exe examples\oil_cooler\associative_study.py --out out\cooler_study`.
   - Inspect `out/cooler_study/study_results.csv` and `study_results.json`: confirm `nominal`,
     `od_14mm`, `high_flow`, and `split_wall` (`water_wall_members == 2`) all pass NTU tolerances
     (`<= 0.01 K` outlets, `<= 0.05%` duty, `<= 1e-8` balance) while `impossible_od` fails in
     isolation (`failure.json`) without aborting valid cases.
   - Run `thermalfea info` and `thermalfea solve` on `out/cooler_study/nominal/case.tfea`.
4. **Pump closure contact direction, reduced seat, and strict coverage (T06, T07):**
   - Run `pytest tests/verification/test_spec01_acceptance.py -k pump_closure` (or load the closure
     study in Python): confirm recipe-selected `main_seat` and `seal_land` match independent
     legacy contact heats (`<= 1e-6` rel), reduced seat (`0.1x`) drops seat heat with energy
     imbalance `<= 1e-8`, and removing `stud and nut sides` triggers `uncovered-exterior` in
     strict mode until restored.
5. **Run history, zero-solve criteria, and SI/GUI parity (T08, T09, T11, T12):**
   - In **Runs & Criteria**, switch display units between `K` and `degC`, switch between active
     and archived runs, and edit a criterion limit: confirm zero re-solves occur, SI values match
     `api.measure` identically, and margins/verdicts update immediately.
