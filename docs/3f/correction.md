# 3F correction: the three findings of the independent review

Reviewed: the pushed tip `7d78412` (3F code `eee69d1`). The correction was pushed at `8bf6e89` on December 26,
2026, on the owner's request. The owner accepted the corrected 3F, with this page's two parts, at `ae9180c` on
December 26, 2026. No live provider was used, and no money was spent.

The review ran isolated functions with synthetic input. Each finding was therefore first reproduced on
`7d78412` with the real server, real solver jobs and a transport that records what would be sent.

## Before and after

| Finding | On `7d78412` | Now |
|---|---|---|
| **C1** One run has the heat rate, the other does not | Keep answered 500, but the entry was stored. The state, both exports and the next start of the study failed too. The study opened again only without `plan.json` | "not available → −43.6286 W; no difference (reason)", in both orders. An entry stored by 3F can be read, exported and removed |
| **C2** Shared results become invalid before the next question | The question was sent with the number as a verified reading | The question is refused before a call. The permission ends and the page says why. The entry stays, with a warning |
| **C2** The kept reading names other results than the run has now | The number was sent under a new, valid permission | The number is withheld; the reason is given |
| **C2** Only the question changed | The entry was described as "written before the model changed" | "written before the question or quantity changed" |
| **C3** Other boundary segments with equal extent, length and area | A difference of −5.0477 W (−22.466 %) between two different places | Both readings, no difference, and the reason, on every surface |
| **C3** A name that another load has taken | "Hot side" kept the row of "Inlet" | The page sends the row that was chosen. A name alone is refused if it is ambiguous |

## What did not happen on `7d78412`

- C1 made no revision, approval or job.
- With damaged results, the preview and a new permission were already refused. Only a permission that was given
  before was still used.
- When the engineer went back to Evaluate after the damage, the page ended the permission. It gave a wrong
  reason: "the runs or their order changed in Compare".
- Without permission for the plan, or with the runs in the other order, the question was sent without the number.

## How it works now

- **C1.** `investigation.py` formats a missing side as text. `workbench_plan.py` builds the view of the changed
  plan before it stores the plan.
- **C2.** `workbench_study.py` checks the runs of a permission before each question and each refresh. It compares
  the evidence record of each run with the one it had when it was shared. `workbench_plan.py` makes the same
  check for the preview and for the text that is sent. A reading in Evaluate brings the warnings of the plan and the
  end of a permission with it, so the whole page agrees. No code reads the wording of a warning.
- **C3.** `comparison.py` describes each segment: the ends of a straight edge, or the area moments of a curve,
  with its owner and depth. Touching pieces on one line are joined. Then each segment needs one counterpart.
  The role of the edges of a rectangular plate is as before.

## Saved comparisons

A second review of `8bf6e89` found a rest of C3: a comparison that 3F had already stored kept its unsupported
difference. It was reproduced with a study folder that `7d78412` had made, with its `plan.json`. Only the real server,
real solver results and a recording transport were used.

| Step | On `8bf6e89` | Now |
|---|---|---|
| Evaluate | Heater: no difference; Sink: a difference | The same |
| Plan, after the folder is opened | Heater still with −5.0477 W (−22.466 %) | Both readings of each pair, no change, and how to check it |
| Preview and request, plan and runs shared | The unsupported change was sent | No unchecked comparison is sent |
| History and exports | "verified from run" | "unknown", with the original words as "Originally recorded" |
| Keep the row again | The old entry came back | Heater: no change, with the reason. Sink: its change again. The history links the new entry to the old one |

A comparison of two runs stores the version of the matching rules (`RULES` in `comparison.py`). An entry with another
version, or with none, was not checked. Opening a study changes no entry. Keeping the row again checks it with the
comparison service; keeping it once more changes nothing. If a name now means two loads, the name alone is
refused and the row is chosen in Compare. Nothing is allowed, approved, saved or solved by this.

Entries that `8bf6e89` stored have no version either. They must be kept again once, although their rules were the
same.

## Archived studies

The six studies in the 3F evidence were read again without a solve, in both orders. The old and the new code
give the same values in Evaluate, `compare_runs`, `compare_results`, the plan and the export.

| Heat rate at the hot side, W | Rev1 | Rev2 | Rev3 | Rev4 |
|---|---|---|---|---|
| Live attempt 2 | 13.33333333 | 13.03617490 | 12.95597725 | 12.94844454 |
| Control study | 13.33333333 | 13.03617490 | 12.94678018 | 12.94637549 |

The last steps differ. In the live study Rev4 halved the global size (2.5 to 1.25 mm) and the size at the
hole (1.25 to 0.625 mm) together. In the control study only the smallest size at the rim changed (0.25 to
0.125 mm). The two final values differ by 0.016 %. That supports this one output. It is not an error bound.
The criterion of 0.5 % in the live study was set by the test operator.

## Limits

- A comparison stored before the version was recorded waits until the engineer keeps it again. There is no
  automatic check, and the assistant does not get it before that.
- An unchecked entry of a renamed load shows only the name that 3F stored. Compare shows both names.
- ThermalFEA cannot recognize a number that the engineer typed into the plan as text. The same applies to a text of
  the assistant that the engineer took over: it can repeat an old difference.
- When a permission ends because results changed, proposals of that conversation cannot be used any more.
- No difference is given for a curve that is split differently in the two runs, or for a load on part of a
  surface that is not a rectangle, unless the whole region matches. Both readings stay.
- Data that was already sent cannot be recalled.
- The offline script and the recorded requests do not show how a live model behaves.
