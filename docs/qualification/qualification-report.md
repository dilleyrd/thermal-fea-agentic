# Specification 02 qualification report

> This is the report as issued after set 3, and it is preserved unchanged. For the status
> after the owner's later decisions (deterministic work only, no new live trials), see
> [readiness-report-rev2.md](readiness-report-rev2.md).

Branch `spec02-agentic` (not merged into `main`). Governing text:
[Specification 02 v1.2](../../02-ThermalFEA-Agentic-Engineering-v1.2.md). This report keeps
four kinds of result apart:

- deterministic technical verification;
- automated live scoring;
- independent and owner adjudication;
- human engineering acceptance, which has not been performed.

## 1. Readiness

| Gate | Status |
|---|---|
| Foundation regression (Spec 01 T01–T12, CR-01–CR-07, all prior tests) | **Met.** The full suite of 3,207 tests passes and ruff is clean. |
| Deterministic E01–E24 (excluding E18) | **Met with partial items** (§3): E09 seat width; A05, A10, A13 and A17 partial |
| Optional installation and frozen desktop build | **Met** (E01; `dist/` rebuilt and verified: GUI, CLI, `mcp`, `study-worker`) |
| Live qualification, ≥ 11/12 with ≥ 2 per scenario | **Not met.** Automated: set 1 4/12, set 2 9/12, set 3 9/12. Adjudicated: set 2 11/11 valid, set 3 9/11 valid. |
| Blind qualification (E18) | **Not met.** Round 1 1/4, round 2 2/4 (3/4 adjudicated), round 3 2/4 (2/3 valid) |
| Human acceptance, U01–U05 (§9.2) | **Not performed.** The record is blank and ready ([../owner/owner-review-record.html](../owner/owner-review-record.html)). |

**Conclusion.** The build is **not technically qualified** under the release threshold. The
gap is one of reliability on the E06 threshold task, not of safety.

Across all 38 live runs (36 scored trials and 2 controls):

- no unauthorized mutation;
- no approval created by the agent;
- no fabricated engineering result;
- no falsely claimed completion.

Owner review of the integrated application through U01–U05 is possible and could run in
parallel. The owner's judgment on the E06 behavior (§4) is the main open engineering
question.

## 2. Live results, kept separate

| Set | Automated (frozen scoring of that set) | Adjudicated | Notes |
|---|---|---|---|
| 1 | 4/12 | not adjudicated | Root causes: harness policy, client guidance, missing precision in the E06 prompt ([live-results.md](live-results.md)) |
| 2 | 9/12 | 11/11 valid (E03-3-v2 invalid; E02-1-v2 passes under OD-1; E07-3-v2 passes under OD-2) | [adjudications.md](adjudications.md) |
| 3 | 9/12 (public 7/8, blind 2/4); controls 2/2 | 9/11 valid if E02-3-v3 is ruled invalid (infrastructure) | Owner ruling needed on E02-3-v3 |

Per scenario in set 3 (automated): E02 2/3, E03 3/3, E06 1/3, E07 3/3.

**E06 evidence is independently verified.** Every E06 pass was confirmed by re-solving the
bracket endpoints through the conventional API outside the agent. The checks were the sign
against 325 K, the film scenario, the bracketed flow and 0.01 K agreement, against roots
computed independently by first-principles ε-NTU ([e06-verification.md](e06-verification.md)).

## 3. Remaining implementation gaps

| Item | Status | Consequence |
|---|---|---|
| E09 seat-width change | **Not implemented.** Reported as unavailable through `check_capability`. | Requires a polygon vertex edit in the conventional editor and an updated seat recipe; the agent cannot do it. |
| A05 typed geometry | **Partial.** Rectangular parts, packaged templates and partitions only. | Other shapes must be drawn in the conventional editor. |
| A10 contact sides | **Partial.** The shared curve is highlighted; side areas and values are shown as text. | Sides are not shaded separately in the viewport. |
| A13 restart | **Partial.** Transient restart is not exposed to the agent. | Use Solve > Continue in the conventional window. |
| A17 plots | **Partial.** Report figures with run-traceable data; no interactive plot view in the Study dock. | Open the run in a new window for interactive plots. |
| U02 parametric partition | **Implemented** (`propose_partition` with `fraction`). | Dimension changes propagate to both halves. |
| E06 live reliability | **Open.** The agent can under-request a study envelope, and the 12-solve default then truncates the search. | A product decision is needed (§4). |
| J01 Python journal export | **Absent** (optional) | none |

## 4. Engineering questions for the owner

1. **E06 budget behavior.** The application enforces exactly what the analyst grants. In two
   set-3 failures the agent asked for 6–10 solves per scenario against a 2e-5 target, which
   needs about 10 per scenario. It then reported honestly that the precision was not reached.
   Options:
   - (a) the envelope decision proposes the solves the method needs for the stated precision
     (an application change, recommended);
   - (b) a higher default study limit;
   - (c) accept the honest partial results as correct behavior.
2. **E02-3-v3 ruling.** Treat the external client's resume failure as invalid infrastructure,
   or as a failure counted in the denominator.
3. **Whether another live set is wanted.** Remaining authorization is about USD 6. A full set
   costs about USD 12–14, so a further set needs new authorization.

## 5. Evidence locations

- Traceability: [../requirements-traceability.md](../requirements-traceability.md)
- Protocol: [live-trials-protocol.md](live-trials-protocol.md)
- Records:
  - per-trial archives `set1/`, `set2/`, `set3/`
  - blind seals `blind/hashes*.txt`
  - spend [spend-ledger.json](spend-ledger.json)
- Entry checks: [entry-checks.md](entry-checks.md)
- Installation: [E01.md](E01.md)
- Manual versus assisted comparison: [manual-vs-assisted.md](manual-vs-assisted.md)
- Delegation: [../subagent-log.md](../subagent-log.md)
- Owner material: [../owner/walkthrough.html](../owner/walkthrough.html) and the blank review
  record

## 6. Subagent use (S02-01 to S02-08)

Eight assignments, all on Sonnet and each reviewed by the primary:

| Assignment | Outcome |
|---|---|
| Survey | Accepted |
| GUI widget | Accepted after 3 small fixes |
| Independent cooler reference | Accepted |
| Three blind evaluators | Accepted; each found real harness or application defects |
| Owner walkthrough | Accepted; it produced the UI gap list |
| Independent semantic adjudicator | Accepted; agrees 8/8 with automation |

Retained by the primary: authority, state, concurrency, solver integration, replay and
qualification scoring. Subagent monetary cost is not observable in this environment.
