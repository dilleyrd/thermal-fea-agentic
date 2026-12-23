# 3C implementation status (resume here)

Assignment: complete 2D ThermalFEA workflow in the browser Workbench. One deliverable, one acceptance decision.
Requirements: [specification](3c/specification.md), [prompt](3c/prompt.md), seed coverage [coverage-seed.csv](3c/coverage-seed.csv).
Working checklist: [coverage.csv](3c/coverage.csv) (every row needs PASS with evidence). **3C is INCOMPLETE until all rows pass.**

## Rules that bind any agent continuing this work

- No push, merge, publishing, live provider call, paid call, or change to the original repository (`../thermal-fea`, read-only, `42e50de`).
- `.venv\Scripts\*.exe` only; isolate `APPDATA`, `XDG_CONFIG_HOME` and the studies root in every test or launch.
- No numerics in the browser. No Qt behind HTTP. Reuse native services. Never guess physics or a changed target.
- Evidence ZIP goes to `Documents/ThermalFEA-Evidence/ThermalFEA-3C-Evidence.zip`, outside Git.
- Delegate bounded work to cheaper subagents; the primary agent reviews each diff and logs it in `docs/subagent-log.md`.

## Baseline

| Item | Value |
|---|---|
| Specification reference | `a1d83c2` (= pushed `workbench-web`) |
| Actual starting HEAD | `0127abb` (reference + local, unpushed correction B1: `c37c429`, `0127abb`) |
| Original | `42e50de`, clean checkout at `../thermal-fea` |
| Python suite at start | 3,699 passed |

## State

| Work item | State | Commit | Notes |
|---|---|---|---|
| Ledger, seed CSV, spec in repo | done | - | |
| Source and option inventory | in progress | - | |

## Next concrete action

Build the modules of the architecture document in parallel (results, files, tools/view, canvas), with the draft/operations core and authority done by the primary agent.

## Decisions

- D1 One native draft (undo/redo, persisted `draft.json`) feeds the existing review, approval and journal. The plate definition remains a template and legacy route. See [architecture](3c/architecture.md).
- D2 Direct controls and the assistant use one registry of typed operations (`study/native_ops.py`).
- D3 Unresolved required inputs are stored beside the revision, never as invented values; they block Solve and are suppressed on export.
- D4 Named plots, units display choice and layout are presentation state, kept out of the physical model until export.

## Test evidence

(command, commit, result)
