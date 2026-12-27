# 3F acceptance map

3F makes revisions unmistakable, keeps the question of a study over a save, shows how each decision
came about, and gives one answer to "what changed between these two runs". The owner accepted it, with
its [corrections](correction.md), at `ae9180c` on December 26, 2026. Decisions: AD-71 to AD-77.

Offline runs use a scripted assistant with the real application, server and solver workers. They show
integration, numbers and permissions. They do not show how a language model reasons.

**Live evaluation:** done on December 24, 2026 with `openai/gpt-6-luna`, as the owner authorized (at most USD
10.00). It cost USD 0.02099. The first attempt failed on a fault of ThermalFEA, the second reached a
justified end: [live evaluation](#live-evaluation).

## Proof map

Drivers named `wb3c`, `wb3d`, `wb3e` and `wb3f` are in [tests/browser](../../tests/browser). Tests are in
[tests/spec02](../../tests/spec02).

| ID | What was required | Proof |
|---|---|---|
| A1 | Rev0, Rev1, … in every generated text; numeric order; stored data untouched | `test_workbench_3f_labels.py` and `.mjs` share one case file, `tests/data/revision_labels.json`. `wb3f/investigation.mjs`: blank, draft, saved, solved, the radius named r0 beside Rev2, a practice change to 6 mm. `wb3c/ledger_correction.mjs`: invalid runs. `tests/gui/test_study_views.py`: desktop. `wb3f/control.mjs`: a study stored by 3E opens unchanged |
| A2 | Objective and progress stay; no revision, approval or run from them | `test_workbench_3f_plan.py` (save, close, restart, damaged file, other study, aging, copies and archives); `investigation.mjs` |
| A3 | Only what is shared now leaves; permissions end | `test_workbench_3f_plan.py` searches planted words in captured request bodies: before and after each permission, run order, profile change, transfer, close, revoke, late reply. `investigation.mjs` keeps one permitted and one unpermitted request |
| A4 | A refused call with its original fields, correction and approval; malformed and escaped text | `test_workbench_3f_plan.py`, `test_workbench_3f_history.py`; the refused mesh request of `investigation.mjs`, reopened and exported |
| A5 | One comparison for the page and both tools | `test_workbench_3f_comparison.py`: drilled joint and plate, order, names, area, invalid run, zero baseline. `control.mjs`, and `wb3c/readback.py`, which recomputes the heat rates without the solver |
| A6 | One investigation through all five stages | `investigation.mjs` |
| A7 | Nothing else changed; live findings repaired | `test_workbench_3f_live_findings.py`, `wb3e/connection.mjs`; Python suite in one process, Node tests, 3C ledger, 3D and 3E drivers at both sizes, Runner archive |
| A8 | Documents for the owner | [Guide](../../guide/workbench.md), this page, evidence archive |

## Numbers

**Control study** (repeat 3 of 3E, imported; no job started). Heat rate at the hot side:

| Revision | Heat rate, W | Nodes on the hole |
|---|---|---|
| Rev1 | 13.33333333 | |
| Rev2 | 13.03617490 | 7 |
| Rev3 | 12.94678018 | 126 |
| Rev4 | 12.94637549 | 252 |

Rev3 → Rev4 is -0.000404684 W, -0.003126 % of Rev3. One setting differs: the smallest size at the rim, 0.25 mm →
0.125 mm. The cold side has the opposite sign, and the heat balance closes to 1e-12 W.

**Independent study, scripted** (its own refinement, not the one of the control study): Rev1 13.3333 W, Rev2
13.0362 W, Rev3 12.9518 W. The hole step is -0.2972 W and the refinement step -0.0843 W (-0.65 %). The
second is not small against the first, so Rev2 was too coarse to state the effect of the hole. One
refinement does not show that Rev3 is fine enough.

## Live evaluation

Claude Code operated the page as test operator and approved, saved and ran. Luna received the verbatim
question of the specification, never the refinement of the control study, an expected value or a hint
which tool to use. Both attempts started from a new study with Rev1 (no hole) and Rev2 (hole) solved.

| | Attempt 1 | Attempt 2 |
|---|---|---|
| Commit | `65b158f` | `92a82ac` |
| End | **Failed** after Rev3 was saved: ThermalFEA told Luna that access it had was not granted, and Luna asked for it again and again | Complete: Rev4 meets the criterion |
| Questions, calls, cost | 4, 10, USD 0.00537 | 8, 30, USD 0.01561 |

Both answered with the numbers that ThermalFEA stored. Attempt 2:

| Step | Heat rate at the hot side, W | Change | Chosen by |
|---|---|---|---|
| Rev1 | 13.33333 | | setup |
| Rev2, hole | 13.03617 | -2.23 % | setup |
| Rev3, 2.5 mm and 1.25 mm at the hole | 12.95598 | -0.615 %, above the limit | Luna |
| Rev4, 1.25 mm and 0.625 mm at the hole | 12.94844 | -0.058 %, below the limit | Luna |

- **Strategy:** Luna asked for the plan, model, mesh and results that it needed. It first asked the operator for sizes.
  After "I leave the sizes to you" it chose both and halved them after Rev3.
- **Criterion:** the operator set 0.5 % in the plan, because Luna asked for a number.
- **Claims:** it limited the result to the total heat rate, and said that Rev1 and Rev2 have different meshes, so their
  difference is not the pure effect of the hole. It recommended a matched study without the hole. That was not done.
- **Without access** after a restart, it gave no earlier result and asked for access.

This is one model and one task, not a measure of reliability.

## Findings of the live evaluation

| ID | Finding | Repair |
|---|---|---|
| F19 | A request for access that exists was answered with "Nothing was granted" | `request_access` says what is allowed already and what is missing |
| F20 | A mesh proposal also listed a selection whose members had only not been looked up yet | The card and the age of a plan entry list only real changes |
| F21 | 241 and 250 nodes for one mesh, without a reason | The reading gives the nodes that a contact doubles |
| F22 | Unsent words were lost when a profile was chosen (seen after a restart) | They stay in the composer |

F19 to F21 were repaired for attempt 2, except the age of a plan entry. That and F22 came from attempt 2, so
their repairs were tested offline only.

## The two gaps of 3E

| Gap | Reproduced on `47232b2` | Now |
|---|---|---|
| F18: a refused proposal lost its fields | The record named the operation and the reason only | `assistant_log.py` stores the reply and the argument text as received, before anything reads them. The normalized form and the reason stand beside it |
| F17: `compare_runs` had no difference for a general model | It returned both readings and `not_same_boundary`; `compare_results` gave the difference | Both tools and Evaluate call `comparison.py`. A difference needs the same place, area, quantity and time. Otherwise the readings stay, with the reason |

Found on the way: an imported study could list Rev4 before Rev3, because the record is ordered by run
identifier. The list and the choice of the newest run now follow the revision.

## Direct controls and the assistant

The operations of the scenario and their tools are listed in the
[3E map](../3e/acceptance.md#direct-and-assistant-operations); both paths use the same services.
3F changes:

| Step | Direct control | Assistant tool | Needs |
|---|---|---|---|
| Write or change the plan | Study objective, Edit | `suggest_plan`; the engineer chooses the entries | nothing to suggest, plan access to read |
| Compare two runs | Evaluate, Compare | `compare_results`, `compare_runs` | both runs, in this order |
| Keep a reading | Keep in the study plan | none: only ThermalFEA reads values into the plan | |
| Read the decision history | Agent Inspector | none | |
| Undo, redo, restore a revision, limits, files | page | none; limits and files by design | |

**Only the engineer** can use a proposal, approve, save, run, cancel, change limits, allow access or connect
a remote model. The server checks this for each call, not the page.

**Permission.** One "Allow" covers related reads, meshes and preparations of that revision without
further prompts. It ends with a save, transfer, close, restart, another profile, or another order of the
runs. If a call or time limit stops a question, the reply names the limit.

## Independent review

After the push a review reported three defects (C1 to C3). They were reproduced on `7d78412` and
repaired locally: [correction.md](correction.md).

## Limits

- `plan.json` and `assistant-log.jsonl` stay in the study folder. Portable archives and copies do not hold them,
  so a copy has no original messages. There is no option to include them; export the history instead.
- A study from before 3F has no log. Its history shows what the study file holds and says what is missing.
- Provider adapters that return arguments as objects lose the original spacing; the entry says so.
- The label "engineer supplied" needs the value and its unit in the engineer's words or an entry on the
  page. Otherwise the label stays "assistant proposed" or "unknown".
- The name of the operator comes from the start of the program. ThermalFEA does not check it.
- Stopping ends access and later steps. It does not recall a message that was sent.
