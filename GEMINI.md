# ThermalFEA Agentic — Workspace Rules

This repository (`thermal-fea-agentic`, forked from `upstream` `thermal-fea`) extends ThermalFEA with an MCP server, live PySide6 GUI bridge, and guided collaborative engineering workflows.

## Key Reference Documents

Read only the documents relevant to your current task:
- `docs/ARCHITECTURE.md` — System scope, stack, layer boundaries, reusable mechanisms, and extension rules.
- `docs/AGENTIC_DESIGN.md` — Agentic architecture, 6-phase approval workflow, `examples/pump_closure/` pilot benchmark, tier-assigned milestones with handoff DAGs, and open design decisions.
- `docs/subagent-log.md` — Gemini subagent tier mapping, live model calibration matrix, briefing lessons, and review log. **Always consult before delegating a task.**
- `docs/data-model.md` — Public model classes, file formats, and API / `SceneView` signatures.
- `docs/theory.md` — Authoritative equations, correlations, and numerical methods.
- `docs/verification.md` — Verification benchmarks (`V-01`–`V-37`) and exact tolerances.
- `docs/gui-conventions.md` — Binding UX conventions (`C1`–`C14`) for all PySide6 panels, pickers, and result displays.

## Subagent Dispatch, Review & DAG Planning Policy

1. **Primary vs. Subagent Model Allocation:**
   - **Gemini 4 Neon (Primary):** Owns architecture, DAG planning, interface contracts, physics/numerical core, workflow gate state machine, IPC security/concurrency, bulk multi-file scripts, milestone exit gates, and **mandatory review of 100% of subagent work**.
   - **Gemini Flash Lite (`Model="flash_lite"`, Tier `[A]`):** Small additive changes in 1–3 files with exact signatures/code and test list provided; schema/metadata/docstring additions. Never bulk multi-file rewrites.
   - **Gemini Flash (`Model="flash"`, Tier `[B]`):** Read-only codebase surveys (`TypeName="research"`), well-specified modules + unit tests against a Neon-locked contract, test migrations with an API map, GUI panels from an exact layout/reference widget, and doc updates verified against running code.
   - **Gemini Pro (`Model="pro"`, Tier `[C-Sub]`):** Optional escalation tier when Flash misses calibration on a complex isolated module; still subject to full Neon review.
2. **Calibration-Driven Dispatch:** Before launching any subagent, check the **Live Model Calibration Matrix** and **Briefing Lessons** in `docs/subagent-log.md`. Give every subagent a self-contained brief naming exact owned files (disjoint across parallel workers), locked signatures, acceptance tests, and *"if anything unexpected happens to files or unrelated tests, stop and report."*
3. **Mandatory Neon Review & Logging:** Neon must inspect every subagent's full diff, verify compliance with engineering/layer rules, run `.\scripts\check.ps1` directly, and log the review, performance evaluation, lessons learned, and calibration recommendation in `docs/subagent-log.md` before accepting or advancing a milestone.
4. **Dependency-Aware Planning with Handoff Graphs:** Every milestone or feature plan must assign a model tier (`[A]`/`[B]`/`[C]`) to each task, define explicit interface/file handoff boundaries, and include a Mermaid dependency & handoff DAG (`flowchart LR` / `flowchart TD`) so parallel waves never collide on files or unmet prerequisites.

## Engineering Integrity Rules

1. **Never derive or guess physics.** Every governing equation and correlation formula lives in `docs/theory.md`. If a formula is missing or appears wrong, stop and raise it with the user rather than inventing one.
2. **Never invent material properties, correlation constants, validity bounds, or benchmark targets.** Use only verified library data (`src/thermalfea/materials/data/*.json`), `docs/theory.md`, `docs/data-model.md`, and `docs/verification.md`. Record missing data as an explicit open question or provisional user assumption.
3. **Never weaken or delete a test to make it pass.** Tolerances in `tests/verification/` are specification; a failing verification test means the code is wrong.
4. **Preserve public signatures** documented in `docs/data-model.md` unless a schema/API change is explicitly approved and migrated via `model/migrations.py` (`schema_version` bump).
5. **Internal units are always SI with temperature in kelvin (K).** Convert display units strictly at GUI, CLI, MCP presentation, and reporting boundaries (`thermalfea.core.units`).
6. **Features on hold:** Do not start enclosure radiation (M9) or phase change (M10.2) unless explicitly requested.

## Architecture & Code Rules

1. **Enforced layer boundaries (`tests/unit/test_layers.py`):**
   - `core`, `materials`, `physics`, `convection`, `flow`, `solver`, and `post` must never import `gmsh`, `PySide6`, or `thermalfea.gui`.
   - Only `geometry/` and `meshing/` import `gmsh`, always through `GmshSession`.
   - `gui/` contains no numerics, talks to the viewport only via `SceneView`, mutates models exclusively through `Document.edit()`, and follows `docs/gui-conventions.md`.
   - New agentic modules (`thermalfea.agent`) must sit cleanly above `api.py`, `model/`, `convection/`, and `post/` without introducing Qt or `gmsh` leaks into solver layers. Run background `gmsh`/solver tasks in isolated subprocesses.
2. **Dimension- and physics-agnostic core (`docs/ARCHITECTURE.md` §5):** No hard-coded space dimension (`2`), no `if etype == ...` outside `core/registry.py`, boundaries are facets, unknowns go through `DofMap`, physics are `Term`s, and assembly/recovery must remain vectorized over elements.
3. **Headless-first testing:** Every new capability gets headless unit/integration tests before GUI wiring.
4. **Style & spelling:**
   - Python 3.11+ type hints everywhere; NumPy-style docstrings stating SI units for physical arguments.
   - No `print()` in `src/` (use `logging`).
   - Line length 100; `ruff` clean (`E`, `F`, `W`, `I`, `UP`, `B`).
   - American spelling `"color"` everywhere in `src/`, `guide/`, and `examples/` (enforced by `tests/unit/test_spelling_color.py`).

## Environment, Verification & Git Hygiene

- **Virtual environment:** Always use `.venv\Scripts\python.exe`, `.venv\Scripts\pytest.exe`, and `.venv\Scripts\ruff.exe`. Do not install packages into system Python.
- **Verification command:** Run `.\scripts\check.ps1` (lint + full test suite) before finishing code changes. Every test must pass and test count must not decrease.
- **Offscreen GUI safety:** Never launch visible GUI windows during automated tests or commands. Use `QT_QPA_PLATFORM=offscreen` and Matplotlib's `Agg` backend (never `pyplot`). Bound all thread waits and join all threads in tests.
- **User guide sync:** If `docs/theory.md`, `docs/verification.md`, correlations, or materials change, regenerate guide pages with `.venv\Scripts\python.exe scripts\build_guide.py` and verify with `--check`.
- **Git & privacy:** Push only to `origin` when requested; never force-push; never commit `.claude/` local settings or personal user details.
