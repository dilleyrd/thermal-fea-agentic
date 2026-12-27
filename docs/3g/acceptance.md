# 3G acceptance map

3G answers one engineering question from start to end: which component of a cooled power module exceeds
85 °C when the ceramic/base contact degrades, and which of two remedies leaves the larger margin. The owner
decides on acceptance. Decisions: AD-82 to AD-86. What existed before: [capability map](capabilities.md).

The scripted offline runs show integration, numbers and permissions. They do not show how a language model
reasons. One live evaluation was authorized for 3G and is described [below](#live-evaluation).

## Smallest implementation

The unmodified program could already build, solve and compare the module. It could not say how hot **each
component** gets, hold a limit against it, or keep four runs together under their engineering names. The native
functions for the first two existed (`measure`, `evaluate_criteria`) without a way to them from the Workbench.

- The page and the assistant now call them through one service.
- Limits and case names live in the private study plan. A case is a link to a verified run and copies no number.
- The common color range and the summary are views of stored results.

There is no second solver path, no rule for electronics and no optimizer.

## Proof map

Drivers are in [tests/browser/wb3g](../../tests/browser/wb3g), tests in [tests/spec02](../../tests/spec02).

| ID | Proof |
|---|---|
| A1 | [Capability map](capabilities.md). `baseline.mjs` ran on the unmodified code. `direct.mjs` builds the study from blank with the page's controls: parts, powers, contact, convection and their targets |
| A2 | `direct.mjs`: four cases by real workers, each with one change against its reference; both remedies start from the degraded case. `test_workbench_3g_cases.py`: a combined change is named; reference loops are refused |
| A3 | `test_workbench_3g_cases.py`: peak and place by part, equality with the limit, °C, K and °F, missing part, historical case, damaged result. `readback_electronics.py` recomputes all of it without ThermalFEA |
| A4 | `readback_electronics.py`: heat, face means weighted by length, contact jump from both sides. [Numbers](#numbers) and [deviation](#difference-to-the-independent-screen) below |
| A5 | `direct.mjs` at 1366 × 768 and 1920 × 1080: one range for all cases, bands and continuous colors, choice of a case, same table and summary after a restart |
| A6 | `assisted.mjs`: refused call with its original field, correction, an owner's edit, unshared result refused, written decision, trace. The live study shows the same with a real model |
| A7 | [Verification](#verification) |
| A8 | [Guide](../../guide/workbench.md); walkthrough, rebuild procedure, report and studies in the evidence archive |

## Numbers

Measured by ThermalFEA on stored results. Mesh: 0.5 mm, and 0.25 mm in the ceramic and both components; 14,454 linear
triangles, four rows through the ceramic. Limit 85 °C for each component.

| Case | Contact, W/(m²·K) | Coolant, W/(m²·K) | A, °C (margin, K) | B, °C (margin, K) | Mean cooled face, °C | Mean contact jump, K |
|---|---|---|---|---|---|---|
| Nominal | 4000 | 500 | 80.353 (+4.647) | 65.965 (+19.035) | 58.750 | 4.2188 |
| Degraded | 2000 | 500 | **90.876 (−5.876)** | 71.304 (+13.696) | 58.750 | 8.4375 |
| Improve contact | 3000 | 500 | 84.047 (+0.953) | 67.836 (+17.164) | 58.750 | 5.6250 |
| Increase cooling | 2000 | 650 | 82.938 (+2.062) | 63.660 (+21.340) | 50.962 | 8.4375 |

27 W enter, cross the contact and leave at the underside, with an imbalance below 1e-9 W. The recomputation from the
stored arrays gives the same peaks and margins exactly, and the face means to 1e-12 K.

**Mesh sensitivity.** All sizes halved (56,680 triangles, eight rows through the ceramic):

| Case | Margin of A, K | Finer | Shift of the peak, K |
|---|---|---|---|
| Degraded | −5.876 | −5.944 | +0.068 |
| Improve contact | +0.953 | +0.899 | +0.054 |
| Increase cooling | +2.062 | +1.994 | +0.068 |

No verdict and no order changes. For the smallest margin, Improve contact, four meshes from 0.5 to 0.0625 mm gave +1.089,
+0.953, +0.899 and +0.873 K. This shows sensitivity. It is not an error bound.

### Difference to the independent screen

A finite volume program that is not part of the product gave, on a 0.125 mm grid, 84.213 °C for A with the better
contact and 83.147 °C with more cooling. ThermalFEA is lower by 0.17 K and 0.21 K, and by 0.21 K and 0.14 K for A in the
degraded and nominal case.

The two methods approach the answer from opposite sides. The finite volume value of Improve contact falls under
refinement (84.288 to 84.213 °C), the finite element value rises (83.911 to 84.127 °C). Both point to about 84.15 °C, so
to a margin near +0.85 K. That value is an estimate from the two trends, not a measurement.

## Live evaluation

Done on December 26 and 27, 2026 (UTC December 27) with `openai/gpt-6-luna` through OpenRouter, route `openai`, without a
fallback. The owner authorized at most USD 10.00 for 3G. **Cost: USD 0.02831**, 48 calls, none unresolved. The code was
`5b0d519`. One study was made; one run does not show how reliably the model does this.

Claude Code acted as test engineer: it gave the model card, approved, saved and started each run, and set
the limits. Luna received no reference value. The two remedies were named only after its own diagnosis.

| Step | What Luna did |
|---|---|
| Opening question | Asked for the inputs that were missing |
| Model card without mesh size | Refused to invent a size and asked for it |
| Build | Complete and correct proposal at the first attempt |
| Degraded case | Correct proposal with one change |
| Diagnosis | Found A 5.88 K over and B 13.70 K below the limit, 27 W in both cases, and the contact as the only change. Recommended to restore the contact, with steps to verify it. It did not discuss more cooling |
| Better material, stronger flow | Two correct proposals. The second returned the contact to 2000 instead of adding to the first remedy |
| First comparison | Correct numbers, but **no recommendation**: it took the two remedies for one comparison with two mixed changes, although the shared plan named both cases |
| After one clarification | Recommended the stronger flow: +2.06 K against +0.95 K for A. Named the conditions and asked for a mesh check |
| Mesh check | Proposed exactly the halved sizes. Read +1.994 K and said that two meshes do not prove convergence |
| After a restart, nothing shared | Gave no number and asked for access |

**Help and interventions of the test engineer:** the mesh sizes; one renamed contact; the coolant value a
second time, because a new permission starts a new conversation; the clarification above. Two calls were refused and
corrected by Luna itself: a plan field that needs shared results, and the unknown quantity `extremes` in
`compare_results`.

## Verification

On a clean clone of `4db495c`. Its application code is the code of the live evaluation, `5b0d519`.

| Check | Result |
|---|---|
| Python suite in one process | 4,364 passed, 3 skipped: two tests of the Windows build, one of an original application that is not on this computer |
| Node | 31 files, all passed |
| 3G drivers, both sizes | 4 runs, 122 checks |
| Walkthrough on the exported study, both sizes | 2 runs, 38 checks |
| 3F drivers with correction and saved comparisons | 8 runs, 216 checks |
| 3D and 3E drivers | 14 runs, 360 checks |
| 3C drivers, with the offline Runner archive | 46 runs, 2,128 checks |
| Read-only inspection | Nothing written, also while another process holds the lock |
| Ruff, whitespace | Clean |

No check failed in this round and none was repeated. Earlier, one check of the direct path failed at 1366 × 768: the
case table was 8 pixels too wide. The columns were narrowed.

## Known limits

- The model is steady conduction in a plane section with uniform coefficients. Spreading along the depth, radiation,
  variable properties and the spread of the contact value are not included. The margins of 1 K and 2 K are smaller than
  such effects can be.
- The assistant can read at most two runs at a time. It cannot see all four cases in one conversation.
- Limits cover the temperature of a part in a steady run. A transient run is refused, with the reason.
- The question, assumptions and next step in the summary are the words last kept in the plan. They show who wrote them and
  at which revision, and can be out of date.

Backlog, not started:

- A mesh rule that the assistant adds gets a selection named "mesh target 2". Review and summary show that name, not
  the part.
- The description of `compare_results` could list the quantities it accepts.
