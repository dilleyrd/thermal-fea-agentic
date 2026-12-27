# 3C implementation status (closed)

**Accepted.** The owner accepted the corrected 3C at `99f45fa` on December 23, 2026. All 3C commits are pushed to `workbench-web`. The next increment, 3D, is described at the end of this page.

Assignment: complete 2D ThermalFEA workflow in the browser Workbench. One deliverable, one acceptance decision.
Requirements: [specification](3c/specification.md), [prompt](3c/prompt.md), seed coverage [coverage-seed.csv](3c/coverage-seed.csv).
Working checklist: [coverage.csv](3c/coverage.csv) (every row needs PASS with evidence).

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
| Actual starting HEAD | `0127abb` (reference + correction B1: `c37c429`, `0127abb`; local then, pushed with 3C) |
| Original | `42e50de`, clean checkout at `../thermal-fea` |
| Python suite at start | 3,699 passed |

## State (updated 2026-12-23)

| Work item | State | Commit | Notes |
|---|---|---|---|
| Ledger, seed CSV, spec, source drift audit | done | `3ea2f42` | drift actions listed below |
| Part mesh sizes in the native mesher | done | `2bd665b` | `MeshSettings.part_sizes` |
| Typed operations, readings, exports, files, tools, view services | done | `f91d528` | `study/native_*.py` |
| Native draft, HTTP routes, general jobs, evidence for all cases, continuation | done | `aa26787` | `workbench_native.py`, `native_draft.py`, `native_mesh.py` |
| Browser modules (canvas, tree, Properties, Evaluate, dialogs, panes) | written, unit tested | `aa26787` | `web/workbench/wb_*.js` |
| Assistant: general proposals, scoped reading, once, scripted fixture | done | `c6fd6a8` | `workbench_model_tools.py`, `workbench_fixture_model.py` |
| Variants, plate template, checks and reference, import outline | done | `ad0a37c` | routes `variants`, `result/checks` |
| Page integration and browser journey (13.3333 W) | done | `c291c22` | 27 of 27 checks at 1366x768 and 1920x1080 |
| Server faults found in the browser (library route, names, millimeters, error replies) | done | `c46595d` | tests in `test_workbench_3c_native.py` |
| Tests for operations, draft, mesh, corruption, failed writes | done | `b6834bf` | 219 tests; nine defects found and fixed |
| Drift actions | done | `21e904e` | see the resolution table in `docs/3c/source-drift.md` |
| Owner walkthrough in the browser with the offline assistant | done | `d869f1c` | `walkthrough.mjs`: 51 of 51 at both sizes, with a real server restart. Heat 13.33333, 13.03617, 12.94678, 12.94638 W for r1 to r4 |
| Server gaps found by the drivers | done | `c46399e`, `bd6f964`, `7591e0c`, `d869f1c` | slab reference ignored the contact; construction lines; live solver steps; stored steps of a cancelled run (`partial: true`); `result/changes` |
| Browser drivers for every ledger row, both sizes | done | `8f016a8`, `7b9f516` | 21 drivers; list in `tests/browser/wb3c/README.md`. They found and led to fixes of server and page faults, the last one a table that a second press of Apply replaced with the old constant |
| Owner's file names, named plots in exchange, assistant file list, summary and server-read charts | done | `b3feaa1`, `faa635a` | AD-48 to AD-51 |
| Guide, decision register, contracts | done | `2dc1664` | `guide/workbench.md`, `guide/examples/oil-cooler.md` |
| Workspace that could scroll out of place, limit notice | done | `eb3c6ca` | found in screenshots and the walkthrough; every screenshot now checks the first. This is the tested commit |
| Coverage verdicts | done | see `git log` | written by `tests/browser/wb3c/coverage.py` from the driver logs. The table is also the capability trace |
| Full suite in one process, evidence ZIP, owner report | see the evidence archive | - | `Documents/ThermalFEA-Evidence/ThermalFEA-3C-Evidence.zip`, outside Git |

## Correction after the independent review (2026-12-23)

3C was pushed as `8d29297`. The review kept it and asked for one correction: `1b3a529`, `1371184` (tested code) and `99f45fa` (verdicts and this page), pushed and accepted.

| Item | Result |
|---|---|
| R1 stored steps of a run must agree | `solver/step_data.py`, check `steps_aligned` (AD-52). Before, a run with a shortened `steps/energy` stayed verified |
| R2 local limits in the browser | card "Limits of local solving" in Solve, route `run/limits` (AD-53) |
| R3 ledger claims | column "Clause review"; load groups for C26 (AD-54); twelve rows with an unchecked clause now have a check; differences from the original are stated |
| Heat of r1 to r4 | read as sensitivity: r4 - r3 is -0.003 %. The r2 rim has 7 nodes, so its change includes an outline error. No mesh independence is claimed |
| Tests | `tests/spec02/test_workbench_3c_correction.py`, `.mjs`; drivers `ledger_correction.mjs`, `ledger_clauses.mjs` |
| Found on the way | A question typed while a new assistant session starts was erased; it is kept now |
| Verified on `1371184` | 4,137 Python tests in one process; 25 Node files; 46 browser runs, 2,102 checks, 0 failed |
| Evidence | `Documents/ThermalFEA-Evidence/ThermalFEA-3C-Correction-Evidence.zip` |

## Next concrete action

None is open in 3C. To verify again:
run the drivers at both sizes (three at a time; more can exhaust Windows socket buffers), then
`coverage.py`, the full test suite in one process, the Node tests and Ruff.

Caution: `serve()` in `tests/browser/wb3c/lib.mjs` refuses a port that already answers. A driver that
was interrupted can leave its server running; stop that process tree by its PID before a rerun. Results
from a run that reached an older server do not count.

## Remaining IDs

Read the "Verdict" and "Clause review" columns of `docs/3c/coverage.csv`.

## Decisions

- D1 One native draft (undo/redo, persisted `draft.json`) feeds the existing review, approval and journal. The plate definition remains a template and legacy route. See [architecture](3c/architecture.md).
- D2 Direct controls and the assistant use one registry of typed operations (`study/native_ops.py`).
- D3 Unresolved required inputs are stored beside the revision, never as invented values; they block Solve and are suppressed on export.
- D4 Named plots, units display choice and layout are presentation state, kept out of the physical model until export.

- D5 A variant is a named alternative. It is brought into the draft, reviewed and saved as a revision before it is solved, so there is one approval path.
- D6 Without the owner's model permission the assistant gets no study data: a proposal that does not fit is refused without naming the objects.
- D7 "Allow once" ends with the first question that uses it. The server checks it on every tool call.

## Test evidence

| What | Result |
|---|---|
| `tests/spec02/test_workbench_3*.py`, `tests/unit/test_native_*.py`, `test_layers.py` | pass (file by file, 2026-12-23) |
| Owner walkthrough, service level (`test_workbench_3c_native.py`, `test_workbench_3c_assistant.py`) | 13.3333 W, 366.667/333.333 K; control 20 W, 350 K; variant with 2,000 W/(m²·K) 16 W |
| Fixed-step continuation against an uninterrupted run | equal within 1e-8 K; parent bytes unchanged |
| Browser drivers, both sizes, on `eb3c6ca` | 42 runs, 1,976 checks, 0 failed; logs in the evidence archive |
| Heat rates recomputed from the saved arrays (`readback.py`) | equal to the stored values within 1e-12 W for walkthrough r1 to r4 and both plate runs |
| Full suite in one process, on `eb3c6ca` | 4,116 passed; log in the evidence archive |

## 3D: visual design and engineering clarity (corrected version passed the owner's UI review at `97b329d`, pushed)

3D is the name of the increment; the application stays two-dimensional. Starting commit: `99f45fa`.
Requirements, tests and affected 3C clauses: [3d/acceptance.md](3d/acceptance.md). Decisions: AD-55 to
AD-62. Evidence: `Documents/ThermalFEA-Evidence/ThermalFEA-3D-Evidence.zip`, outside Git.

| Part | Where |
|---|---|
| Plain words, short values and selection rules from the stored model | `src/thermalfea/study/native_words.py`, `native_view.py` |
| One symbol table for tree, drawing, legend and review | `web/workbench/wb_symbols.js`, sprite in `study.html` |
| Explorer rows, Selection pane, Properties | `wb_tree.js`, `wb_props.js`, `wb_page.js` |
| Drawing: conditions, dimensions, labels, chooser, legend | `wb_canvas.js` |
| Evaluate: Banded and Continuous, run named on the drawing, runs that stop verifying | `wb_eval.js` |
| Limits, groups, evidence messages, proposal scope | `study_model.js`, `study_views.js`, `study.js` |
| Faults that 3C already had | order of runs (`workbench_compare.py`), first import of the element types (`core/registry.py`) |
| Unchanged | equations, assembly, authority, journal, typed operations |
| Verified on `bfed44e` | 4,168 Python tests in one process; 26 Node files; 46 3C browser runs, 2,102 checks; 10 runs of the 3D driver, 206 checks; 0 failed. Two of the 46 runs were repeated after a port conflict and a dropped local connection |

### 3D correction (pushed at `97b329d`)

A review of `cd2bdb0` asked for three selection repairs and stronger picture checks. What was
reproduced, changed and proved: [3d/acceptance.md](3d/acceptance.md), "Correction after the review".
Evidence: `Documents/ThermalFEA-Evidence/ThermalFEA-3D-Correction-Evidence.zip`, outside Git.

Verified on `da6c35a`: 4,193 Python tests in one process; 27 Node files; 46 3C browser runs, 2,118
checks; 10 runs of the 3D driver, 206 checks; 2 runs of `rules.mjs`, 94 checks; 0 failed. Three runs
were repeated: too many browsers ran at once, and the repeats on a quiet computer passed.

Seen at `cd2bdb0` and outside that correction. All three are repaired in 3E:

- After the first save of an imported model, the change list of the next review says "redefined" for
  every rule selection, because the saved copy had no stored members yet. The list in words under it
  names only the selections that changed.
- The mesh dependency check follows a selection named with `ref`, not one named with `adjacent` or
  as plain text in a combination.
- In a planar model, a radius rule on whole extents measures the corners of the bounding box, so it
  does not find a circle around the origin.

## 3E: live assistance for a drilled thermal joint (pushed at `47232b2`, acceptance open)

Starting commit: `97b329d`. Requirements, tests, control study and finding log:
[3e/acceptance.md](3e/acceptance.md). Decisions: AD-63 to AD-70. Evidence:
`Documents/ThermalFEA-Evidence/ThermalFEA-3E-Evidence.zip`, outside Git.

| Part | State | Where |
|---|---|---|
| Enforced budget, pinned route | done | `workbench_spend.py`, `openrouter_adapter.py` |
| Live start, connection on the study page, return to offline | done | `workbench.ps1`, `workbench_live.py`, `wb_connection.js`, `wb_chat.js` |
| Three carried repairs | done | `model/compare.py`, `model/invalidation.py`, `model/recipes.py` |
| Control study r1 to r4 with real jobs | done, scripted assistant | `wb3c/walkthrough.mjs` |
| Live baseline on `44a654a` | done; first failure kept: tool limit before the first proposal | `3e/acceptance.md` |
| Live repeat | done; repeat 3 on `2c138c8` is complete from the opening request to both comparisons | same |
| Six repairs from the live findings (F11 to F16) | done | same |
| Spending | USD 0.03683 of 10.00, 107 calls, nothing reserved | ledger in the evidence ZIP |

Verified on `620227b`: 4,258 Python tests in one process; 28 Node files; 46 3C browser runs, 2,128
checks; 10 runs of the 3D driver, 206 checks; 2 runs of `rules.mjs`, 96 checks; 2 runs of
`connection.mjs`, 56 checks; 0 failed.
The two runs of `rules.mjs` on the old code were repeated, because their environment was missing.

## 3F: engineering context, revision clarity, bounded assistant (pushed at `7d78412`, accepted with its corrections at `ae9180c`)

Starting commit: `47232b2`. Proof and numbers: [3f/acceptance.md](3f/acceptance.md). Decisions: AD-71 to
AD-77. Evidence: `Documents/ThermalFEA-Evidence/ThermalFEA-3F-Evidence.zip`, outside Git.

| Part | State | Where |
|---|---|---|
| Revision wording | done | `study/revision_label.py`, `web/workbench/rev.js` |
| One comparison | done | `study/comparison.py`, used by `native_results.py` and `workbench_compare.py` |
| Original replies and arguments | done | `study/assistant_log.py`, written from `workbench_ask.py` |
| Plan and context preview | done | `study/investigation.py`, `study/workbench_plan.py`, `web/workbench/wb_plan.js` |
| Engineering Decision History | done | `study/decision_history.py`, `web/workbench/wb_history.js` |
| Offline scenario, control study | done | `tests/browser/wb3f` |
| Live evaluation | done, USD 0.02099; attempt 1 failed, attempt 2 complete | [3f/acceptance.md](3f/acceptance.md#live-evaluation) |

Verified on `eee69d1`: 4,319 Python tests in one process, 3 skipped; 30 Node files; 46 3C browser runs, 2,128
checks; 10 runs of the 3D driver, 206 checks; 2 runs of `rules.mjs`, 96 checks; 2 runs of
`connection.mjs`, 58 checks; 4 runs of the 3F drivers, 146 checks; 0 failed. No run was repeated.
Skipped: two tests of the Windows build and one of an original application that is not on this computer.

## 3F correction: independent review C1 to C3 (pushed at `8bf6e89`, accepted at `ae9180c`)

Starting commit: `7d78412`. Proof: [3f/correction.md](3f/correction.md). Decisions: AD-78 to AD-80.
Evidence: `Documents/ThermalFEA-Evidence/ThermalFEA-3F-Correction-Evidence.zip`, outside Git.

| Finding | State | Where |
|---|---|---|
| C1: a reading that only one run has broke the plan | repaired | `study/investigation.py`, `study/workbench_plan.py` |
| C2: a kept reading was sent after its results stopped being valid | repaired | `study/workbench_study.py`, `study/workbench_plan.py`, `web/workbench/wb_chat.js` |
| C3: different boundary segments were compared as the same place | repaired | `study/comparison.py`, `web/workbench/wb_eval.js` |

Verified on `8c6deaf`: 4,341 Python tests in one process, 3 skipped; 30 Node files; 2 runs of
`correction.mjs`, 42 checks (11 of 19 fail on `7d78412`); 4 runs of the 3F drivers, 146 checks; 14 runs for 3D and 3E,
360 checks; 46 3C browser runs, 2,128 checks. One 3C run was repeated after one failed check:
`ledger_geometry_2` reads the status dots without waiting. The repetitions passed.

## 3F: saved comparisons, the rest of C3 (pushed and accepted at `ae9180c`)

The owner accepted the corrected 3F at `ae9180c` on December 26, 2026.
Starting commit: `8bf6e89`. Proof: [3f/correction.md](3f/correction.md#saved-comparisons). Decision: AD-81.
Evidence: `Documents/ThermalFEA-Evidence/ThermalFEA-3F-Saved-Comparison-Evidence.zip`, outside Git.

A kept comparison of two runs now names the matching rules that made it. Without the current rules it gives no
change and is not sent, until the engineer keeps it again. Where: `study/comparison.py` (`RULES`),
`study/investigation.py`, `study/workbench_plan.py`, `study/decision_history.py`.

Verified on `03c5ddb`: 4,347 Python tests in one process, 3 skipped; 30 Node files; 2 runs of `saved.mjs`,
28 checks (6 of 14 fail at each size on the reviewed code); 8 runs of the 3F and 3E drivers, 246 checks; 16 3C browser
runs, 848 checks. No run was repeated. Not run: the 3D drivers and the other 3C drivers, since no
page file changed.

## 3G: power electronics cooling investigation (local, acceptance open)

Starting commit: `ae9180c`. Proof and numbers: [3g/acceptance.md](3g/acceptance.md); state before:
[3g/capabilities.md](3g/capabilities.md). Decisions: AD-82 to AD-86. Evidence:
`Documents/ThermalFEA-Evidence/ThermalFEA-3G-Evidence.zip`, outside Git.

| Part | State | Where |
|---|---|---|
| Peak, place and margin of each part | done | `study/native_results.py` on `post/measurements.py` |
| Limits, design cases, summary, case file | done | `study/design_cases.py`, `study/workbench_cases.py`, `web/workbench/wb_eval.js` |
| Assistant reads part peaks and permitted cases | done | `study/workbench_model_tools.py`, `study/investigation.py` |
| Verdicts in the history | done | `study/decision_history.py` |
| Repairs on the way: false "Missing target", values of added objects in Review | done | `study/native_words.py`, `study/workbench_native.py`, `web/workbench/wb_review.js` |
| Live evaluation | done, USD 0.02831 of 10.00, one study | [3g/acceptance.md](3g/acceptance.md#live-evaluation) |

Verified on `4db495c`: 4,364 Python tests in one process, 3 skipped; 31 Node files; 74 browser runs, 2,864 checks; 0
failed. Details: [3g/acceptance.md](3g/acceptance.md#verification).
