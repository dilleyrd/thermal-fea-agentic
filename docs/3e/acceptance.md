# 3E acceptance map

3E is live assistance for a drilled thermal joint. The owner decides on acceptance.

**The live evaluation ran on December 24, 2026** with `openai/gpt-6-luna` through OpenRouter, provider
OpenAI, medium effort, at most 8,192 output tokens. Claude Code operated the browser as the test
engineer. Its approvals are test actions, not decisions of the owner. Spent: USD 0.03683 of USD 10.00
in 107 calls, all settled, nothing reserved.

The sections below keep live outcomes apart from offline proof. An offline script shows tools,
permissions and numbers. It says nothing about what Luna does.

## Live outcome, stage by stage

Each column is its own study. The baseline has two sessions, because its first one could not go on.

| Stage | Baseline, `44a654a` | Repeat 1, `08b9014` | Repeat 2, `1868f80` | Repeat 3, `2c138c8` |
|---|---|---|---|---|
| Opening request | Asked for the missing inputs, assumed nothing | Same | Same | Same |
| r1 proposed | **First failure:** no proposal in two attempts, F11. Then right at once, after the test engineer raised the limits | Asked to read the unsaved study first, F14. Right after "Allow once" | **No proposal**, F16. Ended here to repair the cause | Right at once |
| r1 mesh, preparation, no start | Done. Could not compare with the requested size: new session, F12 | Done, with the comparison | | Done, with the comparison |
| r2 to r4 proposed | Right. r2 needed model access and an explicit repeat | Right. One refused attempt that Luna corrected itself, F15 | | Right at once |
| r1/r2 compared | Right values. **The tool said that no input differs**, F13 | Right values, hole and mesh named as causes | | Same |
| r3/r4 compared | Right values, no claim of mesh independence | Same | | Same |
| Reopened after a server restart | 4 runs, same values, no new job | Same | | Same |
| Calls, cost | 38, USD 0.01351 | 35, USD 0.01188 | 6, USD 0.00325 | 27, USD 0.00798 |

One more call, USD 0.00021, tested the connection. Repeat 3 is the claimed live success. It is one
study from start to finish.

**After repeat 3** only the units of the difference list in Compare changed (`620227b`: "0.25 mm"
instead of "0.00025 m"). No live request ran on that commit.

### Numbers of repeat 3

Recomputed from the stored temperatures without the solver; largest difference 3.6e-13 W.

| Revision | Heat rate, W | Change, W | Triangles | Nodes on the hole |
|---|---|---|---|---|
| r1 | 13.33333 | | 404 | |
| r2 | 13.03617 | -0.29716 | 419 | 7 |
| r3 | 12.94678 | -0.08939 | 5,232 | 126 |
| r4 | 12.94638 | -0.00040 | 9,254 | 252 |

All three studies with results, baseline included, have the same values. They also equal the control
study below. The joint of r1 is at 366.667 K and 333.333 K.

### Interventions of the test engineer

| Study | What | Why |
|---|---|---|
| Baseline | Repeated the request once, then raised the limits from 3 model calls and 4 tool calls to 20 and 50, the defaults of a saved profile | F11 |
| Baseline | Typed over the question that the page had restored, then sent the restored one | Error of the test engineer, not of Luna |
| Repeat 1 | Allowed reading r0 once and sent the restored question unchanged | F14 |
| Repeats 1 and 3 | Allowed reading the model together with the mesh and the run preparation after the first save | In the baseline Luna had to ask for it before r2, so that step is not a like-for-like comparison |
| Repeat 2 | Added that the rim is insulated | Luna asked for it |
| Repeats | Named the requested element size again after the save | The page now says that a new session does not remember, F12 |

Luna received no expected value, no hint about tools and no rubric. No proposal was edited.

## Offline proof

Browser drivers run at 1366 x 768 and 1920 x 1080 with real services and local workers.

| Requirement (specification section) | Proof |
|---|---|
| Explicit live start, offline default, profile reuse, visible mode, consent, scope, cost, end, decline, return to offline (3) | `wb3e/connection.mjs` over a scripted provider that the page names "Simulated test provider". `test_workbench_3e_connection.py`, `.mjs` |
| Ceiling at dispatch: over budget, timeout, retry, restart, wrong model, unknown cost (1) | `test_workbench_3e_spend.py`; K4, K6 and K8 of `connection.mjs` |
| Direct and assistant operations are the same (3) | Map below; `test_each_revision_of_the_drilled_joint_is_the_same_directly_and_proposed` compares the approved candidate and the change list of all four revisions |
| Replay of ended permission and of a changed comparison order (3) | `test_a_changed_comparison_order_and_a_save_end_the_earlier_permission`; `wb3c/walkthrough.mjs`; `wb3c/ledger_assistant.mjs` |
| Inspector: grants, refusals, original replies, reasons (3) | Inspector exports of `walkthrough.mjs` |
| Review names only what changed (3) | `test_workbench_3e_repairs.py`; `wb3d/rules.mjs` |
| Mesh dependency of `adjacent` and plain names (3) | `test_workbench_3e_repairs.py` |
| Radius rule finds a full circle (3) | `test_workbench_3e_repairs.py` |
| Four-revision control study with real jobs (4.2) | `wb3c/walkthrough.mjs` with the scripted assistant; `wb3c/readback.py` recomputes the heat rates from the stored fields |

### Control study (scripted assistant, not Luna)

Heat enters at the hot side (positive into the solid) and leaves at the cold side with the opposite
sign.

| Revision | Heat rate, W | Change, W | What changed |
|---|---|---|---|
| r1 | 13.33333 | | Two parts and the joint. Hand calculation: 100 K / 7.5 K/W. Contact sides 366.667 K and 333.333 K |
| r2 | 13.03617 | -0.29716 | The hole, and the coarse polygon that stands for it on a 5 mm mesh |
| r3 | 12.94678 | -0.08939 | Two mesh settings: 2 mm in the left part and 0.25 mm at the rim |
| r4 | 12.94638 | -0.00040 | Rim only, 0.125 mm: -0.0031 % |

The last change shows that the total heat rate hardly depends on the rim size any more. It is not a
bound on the error, and it says nothing about the highest local temperature gradient at the rim.

## Direct and assistant operations

Both paths use the same typed operations and checks (`native_ops`), the same review and the same
approval. The assistant's list is applied to a copy. Only the engineer puts it into the draft.

| Step of the exercise | Direct control | Assistant tool | Needs | Shared service | Who completes it |
|---|---|---|---|---|---|
| Rectangles, material, parts, temperatures, joint | Define | `propose_changes` (`add_geometry`, `add_material`, `add_part`, `add_load`, `add_contact`) | nothing | `native_ops` | Engineer: Use in my draft |
| Insulated edges | No load on an outer edge | None needed; stated as an assumption | nothing | model default | Engineer checks |
| Hole | Define, Cut hole | `propose_changes` (`cut_hole`) | model access, to name the part | `native_ops` | Engineer |
| Mesh sizes and rim refinement | Mesh rules | `propose_changes` (`set_mesh`, `set_mesh_rule`, `set_refinement`) | model access | `native_ops` | Engineer |
| Read the model and what a rule matches | Explorer, Properties | `read_model`, `read_object`, `inspect_topology` | model access | `native_view` | |
| Inspection mesh | Inspect, Generate | `generate_mesh` | mesh access | mesh service | |
| Prepare a run | Solve | `prepare_solve` | prepare access | run plan | Engineer: Run |
| Probe, contact sides, heat rates, summary | Evaluate | `read_results` | the named run | `native_results` | |
| Compare two runs | Evaluate, Compare | `compare_results` | both runs, in this order | `workbench_compare` | |
| Report or data file | Export | `prepare_export` | the named run | `native_exports` | Engineer downloads |

**Not available to the assistant, by design:** use a proposal, approve, save, run, cancel, change a
limit, grant itself access, open, import or close a study.

## Finding log

| # | Need and evidence | Kind | Enforced or changed in | Visible effect | Check |
|---|---|---|---|---|---|
| F1 | A fixed allowance needs a ceiling. The Workbench only estimated cost (AD-01) | Provider | `workbench_spend.py`, around the one HTTPS transport | A call that could pass the ceiling is refused with its amount | `test_workbench_3e_spend.py` |
| F2 | OpenRouter may answer from another provider or price tier | Provider | `openrouter_adapter.py` `request_options`, checked again by the guard | Pinned route, no fallback | same |
| F3 | Live use needed a long command and the separate viewer | Interface | `workbench.ps1 -Live`, `wb_connection.js` | Mode button, profile, cost, return to offline on the study page | `connection.mjs` |
| F4 | A reply with 8,192 output tokens can take longer than 45 s, and a reply that is given up is still billed | Provider | `LIVE_TIMEOUT_S` = 180 s, only with `--live`. Inferred, not measured | None offline | `test_only_a_live_start_waits_longer_for_a_reply` |
| F5 | The page read the cost once, at start | Stale state | `wb_chat.js` reads the status after each question | Cost line is current | K4 |
| F6 | After Cancel in the first consent, Send stayed disabled and the unsent words stood in the conversation as if sent. Found by the 3E driver | Stale state | `wb_chat.js` `send()` | Words return to the composer; Send works | K3 |
| F7 | Seven change lines for two changes after an import | Review | `model/compare.py`, `normalised_pair` | Exactly "Bottom of A redefined" and "Union of both: rule unchanged, members changed" | `test_workbench_3e_repairs.py`, `rules.mjs` |
| F8 | A mesh could be kept although a named boundary changed | Mesh validity | `model/invalidation.py` | Desktop marks the mesh out of date | `test_workbench_3e_repairs.py` |
| F9 | A radius rule missed a circle around the origin | Geometry | `model/recipes.py`: extent of the curve, not of its box | The circle is found | same |
| F10 | The adapter sends `temperature`, which this model does not list | Provider | Not changed | None | All 107 live calls were accepted |
| F11 | Live: a profile from the environment allows 4 tool calls. Luna used them to look up operations, and the page did not say that ThermalFEA ended the question | Interface | `wb_chat.js`. A profile created on the page allows 20 and 50 | The reply names the limit | K5 of `connection.mjs` |
| F12 | Live: after a save the new session knows nothing of the earlier messages | Missing context | `wb_chat.js`, `study_views.js`. No memory across permissions was added | The page says so at the end of a session and in the next one | K5; W5 of `walkthrough.mjs` |
| F13 | Live: comparing the plate with and without the hole reported no input difference, for the page and for Luna | Wrong statement | `workbench_compare.py` `input_changes`, `workbench_native.py`, `wb_eval.js` | Compare lists the differences, or says that they are not determined | `test_workbench_3e_live_findings.py`; W5 |
| F14 | Live: the header said "saved revision r0", not that nothing is saved. Luna asked to read it | Missing context | `workbench_engineering.py` | One round less at the start | same test file; repeat 3 |
| F15 | Live: a target's `radius` is the distance from the origin. The schema did not say so, and Luna used it for the radius of the hole | Schema | `native_ops.py` | None on the page | same; repeat 3 |
| F16 | Live: a misnamed field of `set_mesh` was answered with "use set_mesh_rule". Luna did not guess and stopped | Schema | `native_ops.py`: the description names the fields, the refusal names the wrong one | None on the page | same; repeat 3 |
| F17 | Live: `compare_runs` cannot match the boundaries of a general model and gives no edge difference. Luna subtracted the two stored values and said so | Schema | Not changed; `compare_results` gives the difference | None | Backlog |
| F18 | Live: a refused proposal is recorded with the names of its operations, without their fields. The field behind F16 is inferred from the refusal | Evidence | Not changed | None | Backlog |

F11 to F16 are gaps in what ThermalFEA said or allowed. No live answer had a wrong number or an
unmarked assumption. Four studies with one model are not a measure of its reliability.
