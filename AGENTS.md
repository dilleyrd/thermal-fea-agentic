# Working on ThermalFEA

Read [PROJECT_DIRECTION.md](PROJECT_DIRECTION.md), [the 2C decision register](docs/DECISIONS-2C.md) and [the short handoff](docs/CONTINUE.md) before planning work. Use the owner's latest request to determine the current increment. Older specifications, logs and plans supply technical context. They do not assign work.

## Keep the change teachable

- For a substantial change, briefly describe the problem, the smallest useful implementation, what can be reused and the cost of any new dependency. Proceed within the request.
- Prefer the existing desktop controller, Workbench server/event stream, tool registry and solver. Introduce abstractions only when they solve a current problem. Preserve offline operation, numerical checks, analyst authority, data consent, secrets and finite execution guards. On the Workbench, owner billing oversight replaces mandatory local spend gates (AD-01); keep desktop/CLI safeguards intact.
- Complete one requested increment. Leave unrelated opportunities in a short backlog note when useful. Do not start them automatically.
- Use economical subagents only for isolated work when permitted and worthwhile. The primary agent inspects every delegated change, independently verifies it and remains responsible. Append one UTF-8 row per assignment to [the existing log](docs/subagent-log.md) under a compact table with columns **Task | Model | Outcome and primary check | Lesson**. Preserve earlier entries. Skip logging when no work was delegated.

## Verify proportionately

- Run focused offline tests for changed behavior and meaningful failures. Retain the existing suite. Run it at functional milestones or when changes affect shared numerical or authorization behavior. For documentation, check links and the diff.
- Investigate invalid verified results, unauthorized changes, exposed credentials or uncontrolled spending immediately. Stop affected work if needed. Fix in-scope blockers to the primary demonstration. Record minor quirks separately. Do not turn rare edge cases into new projects.
- No paid inference experiments without explicit owner authorization for that purpose and amount. Historical unspent allowances confer no permission. Do not push or merge without an explicit request.
- Use GUI and plain-language textbook exercises for human evaluation. Automate low-level checks yourself.

## Finish the increment

Summarize the change, verification and known limits. For code changes, trace one request through the principal files and functions in reading order. Include a short exercise with an expected observation. Distinguish what was tested from what was inferred. Stop after the requested work.

## Environment and engineering invariants

- **Virtual environment (Windows):** Use `.venv\Scripts\python.exe`, `.venv\Scripts\pytest.exe` and `.venv\Scripts\ruff.exe` only.
- **Offscreen test command:**
  ```powershell
  .\.venv\Scripts\ruff.exe check .
  $env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="Agg"; $env:OMP_NUM_THREADS="1"
  .\.venv\Scripts\python.exe -m pytest -p no:faulthandler -p no:cacheprovider -q
  ```
- **Units & physics:** Internal units are SI with temperature in kelvin (K); convert display units only at GUI/CLI/MCP/reporting boundaries (`thermalfea.core.units`). Never guess physics or weaken verification tests.
- **Layer boundaries (`tests/unit/test_layers.py`):** `core`, `materials`, `physics`, `convection`, `flow`, `solver` and `post` never import `gmsh`, `PySide6` or `thermalfea.gui`; only `geometry/` and `meshing/` import `gmsh` (via `GmshSession`); `gui/` contains no numerics, talks to the viewport via `SceneView`, mutates models via `Document.edit()`, and keeps Matplotlib on `Agg` (never `pyplot`).
- **Code style:** Python 3.11+ type hints, NumPy-style docstrings stating SI units, no `print()` in `src/` (use `logging`), line length ≤ 100, `ruff` clean (`E`, `F`, `W`, `I`, `UP`, `B`), American spelling `"color"` in `src/`, `guide/` and `examples/`.
- **Features on hold:** Do not start enclosure radiation (M9) or phase change (M10.2) unless explicitly requested.
