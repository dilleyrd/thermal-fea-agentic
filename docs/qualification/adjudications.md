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
