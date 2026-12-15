# Agentic ThermalFEA — Shared Coding Agent Guidelines

> **Canonical agent instructions** for **OpenAI Codex** (`AGENTS.md`), **Claude Code**
> (`CLAUDE.md`), and **Gemini Antigravity** (`GEMINI.md`).

## Design Intent & Development Guidelines

1. **Personal learning and portfolio project:** Optimize for clarity, maintainability,
   demonstrability, and ease of understanding.
2. **Simplicity and reuse:** Prefer straightforward implementations with minimal dependencies
   and abstractions. Reuse existing functionality wherever practical.
3. **Scope discipline:** Avoid speculative extensibility, enterprise infrastructure,
   comprehensive qualification systems, and functionality outside the requested increment.
4. **Non-negotiable safeguards:** Preserve numerical correctness, human control of
   consequential changes, credential protection, and inference spending limits.
5. **Delivery and learning handoff:** When implementing an increment, provide a concise
   explanation of:
   - the architecture, files modified, principal functions, and execution flow;
   - the specific code the owner should read to understand the implementation;
   - a short exercise demonstrating the new capability.
6. **Selective delegation:** Use subagents selectively for isolated tasks when economical.
   The primary agent remains responsible for reviewing all subagent work and verifying tests.
   Record delegated tasks briefly in `docs/subagent-log.md`.
7. **Stop at increment completion:** Stop when the requested increment is complete. Record
   additional ideas or follow-up opportunities in the **Backlog** section of
   `docs/CONTINUE.md` rather than implementing them unprompted.

## Non-Negotiable Engineering & Safety Rules

- **Numerical correctness:** Never derive or guess physics, invent material properties or
  correlation constants, or weaken/delete verification tests (`docs/theory.md`,
  `docs/verification.md`). Internal units are always SI with temperature in kelvin (K);
  convert display units only at GUI/CLI/MCP/reporting boundaries (`thermalfea.core.units`).
- **Human control:** Never bypass approval, envelope, or decision gates. Consequential model
  edits, envelope grants, and budget changes remain explicit analyst actions
  (`thermalfea.study.analyst`).
- **Credentials & spend:** Never print, log, or commit API keys or secrets. Never initiate
  paid live inference or exceed stated spending limits without explicit owner authorization.
- **Layer boundaries (`tests/unit/test_layers.py`):**
  - `core`, `materials`, `physics`, `convection`, `flow`, `solver`, and `post` never import
    `gmsh`, `PySide6`, or `thermalfea.gui`.
  - Only `geometry/` and `meshing/` import `gmsh` (via `GmshSession`).
  - `gui/` contains no numerics, talks to the viewport via `SceneView`, mutates models via
    `Document.edit()`, and follows `docs/gui-conventions.md`.
- **Style & conventions:** Python 3.11+ type hints, NumPy-style docstrings stating SI units,
  no `print()` in `src/` (use `logging`), line length ≤ 100, `ruff` clean (`E`, `F`, `W`, `I`,
  `UP`, `B`), American spelling `"color"` in `src/`, `guide/`, and `examples/`.
- **Features on hold:** Do not start enclosure radiation (M9) or phase change (M10.2) unless
  explicitly requested.

## Environment, Verification & Git Hygiene

- Use the project virtual environment only: `.venv\Scripts\python.exe`,
  `.venv\Scripts\pytest.exe`, and `.venv\Scripts\ruff.exe`.
- Run lint and tests before finishing code changes:
  ```powershell
  .\.venv\Scripts\ruff.exe check .
  $env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="Agg"; $env:OMP_NUM_THREADS="1"
  .\.venv\Scripts\python.exe -m pytest -p no:faulthandler -p no:cacheprovider -q
  ```
- Keep GUI tests offscreen (`QT_QPA_PLATFORM=offscreen`, Matplotlib `Agg` backend, never
  `pyplot`).
- Commit locally when appropriate; push only when asked; never force-push; never merge
  `spec02-agentic` into `main` without owner authorization.

## Key Reference Documents

Read only what is relevant to the current increment:
- `docs/CONTINUE.md` — Current branch status, handoff notes, and **Backlog**.
- `docs/subagent-log.md` — Brief delegation log (Task, Model, Outcome, Lesson Learned).
- `docs/ARCHITECTURE.md` — System scope, stack, and layer boundaries.
- `docs/data-model.md`, `docs/theory.md`, `docs/verification.md`, `docs/gui-conventions.md`.
