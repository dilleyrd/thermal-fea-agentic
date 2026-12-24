# 3E acceptance map

3E is live assistance for a drilled thermal joint. The owner decides on acceptance.

**The live evaluation has not run.** `OPENROUTER_API_KEY` was not available to the process, the user
or the computer. No request was sent to a provider, nothing was spent and nothing is reserved. The
sections below keep offline proof apart from live outcomes. An offline script shows tools,
permissions and numbers. It says nothing about what GPT-6 Luna does.

## Live outcome, stage by stage

| Stage | Baseline | After the changes |
|---|---|---|
| Opening request, missing inputs asked for | Blocked: no key | Blocked: no key |
| r1 to r4 proposed by Luna, reviewed, saved, solved | Blocked | Blocked |
| Mesh and run access, continuity after a save | Blocked | Blocked |
| Comparison r1/r2 and r3/r4, explanation of limits | Blocked | Blocked |
| Reopened study, trace of one live request | Blocked | Blocked |

The first failure is the missing key, before the first request. How to run it later:
[wb3e/README.md](../../tests/browser/wb3e/README.md).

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
| F10 | The adapter sends `temperature`, which this model does not list. OpenRouter documents that unknown parameters are ignored | Provider | Not changed | None | Watch in the first live run |

No finding is about the model's reasoning, because no model was asked.
