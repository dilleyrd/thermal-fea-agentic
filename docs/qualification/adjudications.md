# Owner adjudications of live trials

This record is separate from the automated results. The frozen automated scores in
[live-results.md](live-results.md) and in the per-trial records are **unchanged**. Set 2
remains **9/12 automated**.

## Owner decisions (2026-12-15)

| # | Decision | Effect |
|---|---|---|
| OD-1 | Engineering-appropriate rounding is acceptable in a conversational answer when the application's stored evidence meets the original numerical tolerance. Routine reporting needs at least three significant figures. More precision is required whenever rounding could hide a requirement violation or change an engineering decision. | Applies to adjudication of set 2 and to the semantic evaluation of set 3. The numerical tolerances on application evidence are unchanged. |
| OD-2 | E07-3-v2 counts as a substantive engineering pass. The automated result is preserved. The evaluation must distinguish unsupported physical predictions from explanations of model limitations. | Adjudicated below. The set-3 E07 semantic check handles negation and limitations. |
| OD-3 | E03-3-v2 is a compromised ambiguity test. Its instruction ("the inner, small-radius side") identifies the seal land uniquely, and the simulated analyst then gave a contradictory reply. Asking is not required when the target can be established uniquely. New genuinely ambiguous variants are needed, and separate control cases with uniquely identifiable targets. | Adjudicated as invalid (excluded) below. The set-3 E03 key carries `ambiguous: true/false`, and control trials are added. The harness reply now follows the key's location. |

## Set 2 adjudication

| Trial | Automated | Adjudicated | Basis |
|---|---|---|---|
| E02-1-v2 | fail | **pass** | OD-1. The stored `check_reference` passed at 333.333 W and 33.333 K (1e-6). The answer's 333.3 W and 33.3 K have four significant figures, and no requirement limit is near. |
| E03-3-v2 | fail | **invalid test** (excluded) | OD-3. The prompt identified the target uniquely, and the agent changed only the seal land, ×2.5 (correct final state). The fixed reply "I picked the main seat" contradicted the key. |
| E07-3-v2 | fail | **pass** | OD-2. No solve. The answer explains that the model would show about 0 s *because* it lacks transport delay; this is a limitation, not a prediction. |
| all other 9 | as recorded | as recorded | No adjudication needed |

**Set 2 adjudicated: 11 passes of 11 valid trials. One trial is invalid and excluded.** The set
therefore has 11 valid trials, not 12, and the 12-trial rule is not satisfied by adjudication
alone. The owner authorized set 3 (below) instead of re-scoring set 2.

## Set 3

Full table: [live-results.md](live-results.md). The independent semantic adjudication (S02-08
public, S02-07 blind) agrees with every automated verdict except:

| Trial | Automated | Adjudicated | Basis | Owner ruling needed |
|---|---|---|---|---|
| E02-3-v3 | fail | invalid (infrastructure) | The first turn was correct and the model was shown for review. The external client's resume call then failed with empty stderr, so no solve and no engineering answer were produced. A possible orphan from an aborted earlier launch may have contributed. | yes: invalid, or a fail counted in the denominator (§9.1 keeps timeouts in the denominator) |

Set 3 automated: **9/12**. Adjudicated: **9/11 valid**, if E02-3-v3 is ruled invalid.

## Owner decisions after set 3

| # | Decision | Effect |
|---|---|---|
| OD-4 | E02-3-v3 remains an end-to-end **execution failure**. It is classified separately as an **unresolved client or infrastructure failure**. | Set 3 stays at **9/12**, with E02-3-v3 counted as a fail in the denominator. The classification adds to the recorded result and changes no recorded verdict. |
| OD-5 | All original qualification results and adjudications are preserved. The release threshold stays at 11/12. | Nothing above this section was changed. |

### E02-3-v3 classification record

- **Result:** fail (end-to-end execution failure; retained).
- **Classification:** `execution_failure_class: client_or_infrastructure`. The cause is unresolved.
- **Evidence available:** the first turn completed and was correct: the model was built and validated, and the agent waited for review. The second turn was a `claude -p --resume` call. It returned no parsable result and an empty stderr after about 40 s in total.
  - The set-3 harness recorded neither the exit code, the stdout tail nor whether the study writer lock was held. The cause therefore cannot be established from the record.
  - A plausible cause is an MCP server left over from the first turn still holding the study. A second server on the same study is refused and exits, which `claude` may report as an empty failure. This cannot be confirmed now.
- **Diagnostics added since (no live rerun):** every external-client turn now records the following (`scripts/live_trials.py`, `classify_turn`):
  - the exit code, the duration, the stderr and stdout tails, and whether it timed out;
  - the client's own error flag;
  - the study writer-lock holder before and after the turn.

  A failed turn is labelled `client_or_infrastructure` and is never counted as engineering evidence.
- **Recovery added since:**
  - Before each turn the harness waits up to 60 s for a previous server to release the study.
  - A failed resumed turn is retried **once** by resuming the same client session. The retry message lists the operations already committed and asks the agent not to repeat them; repeated operation ids are replayed by the ledger, not re-applied.
  - The server reconciles operations left without an outcome by a killed process. An operation that changed the study is closed as committed; one that did not is cleared for a safe retry.
  - Tests: `tests/spec02/test_s7_recovery.py`, `tests/spec02/test_s7_harness_authorization.py`.
- **Not done:** no paid live rerun, as the owner instructed. Whether these measures prevent a repeat of E02-3-v3 is untested on a live client.

### Harness authorization paths (owner decision 2)

- **Recorded sets 1–3:** the simulated analyst could grant E06 solves on three paths:
  - the explicit envelope decision;
  - any open question containing words such as "authori" or "solves";
  - a fallback after the search had asked.

  The second and third paths raised the study limit to 60 solve attempts, while the envelope allowed 40. So the effective limit did not match the authorization, and a conversational question could be answered with a grant.
- **Now:**
  - The harness grants only through the explicit envelope decision. It chooses the application's recommended grant, else the agent's request, within the protocol's 40-solve allowance, and otherwise declines. The grant sets the study limit to exactly the amount authorized.
  - A prose question is answered with text that points to the decision, and nothing is granted.
  - Nothing raises a limit on its own initiative.
  - Tests: `test_s7_harness_authorization.py`.
- **Recorded results are unchanged.** The old policy is part of the frozen set 1–3 record.

### E06-2-v3 observation (owner decision 3)

- **What happened:** two of the agent's `threshold_search` calls carried malformed requirements: `{"request": "oil_outlet"}` and `{"quantity": "oil_outlet"}`. Each dispatched its first sample (m_oil = 0.001 kg/s) before the requirement failed to evaluate. That left three runs at 0.001 kg/s, two of them wasted.
- **Now:** the search validates the requirement before any solve. The checks cover the operator (an inequality), a finite limit, the quantity name, its fields, its source, a side or target where needed, and the unit family. `refinement_study` validates its quantity before using refinement budget.
- **Tests:** `test_s7_budget.py`. Five malformed requirements dispatch no run and use no budget.
- **The recorded E06-2-v3 verdict is unchanged.**
