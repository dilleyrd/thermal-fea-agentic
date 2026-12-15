# Specification 02 readiness report, revision 2

Branch `spec02-agentic`, not merged into `main`. This revision follows the owner's decisions
after the third qualification set. It covers deterministic development and verification
only.

- **No paid live inference was run.** Spending is unchanged at USD 33.83 of the USD 40
  authorization ([spend-ledger.json](spend-ledger.json)).
- **The original qualification results and adjudications are preserved.** The set-3 report
  is unchanged in [qualification-report.md](qualification-report.md).
- **Engineering acceptance is outstanding.**

## 1. Readiness

| Gate | Status |
|---|---|
| Foundation and Spec 02 regression | **Met.** The full suite of 3,265 tests passes (3,263 core/spec02/GUI + 2 packaging) and `ruff check .` is clean. |
| Deterministic E01–E24 (excluding E18) | **Met.** E09 now passes, including the seat-width change. A05, A10, A13 and A17 are Verified ([traceability](../requirements-traceability.md)). |
| Live qualification, ≥ 11/12 | **Not met; unchanged.** Automated: set 1 4/12, set 2 9/12, set 3 9/12. Set 3 stays at 9/12 with E02-3-v3 a fail (OD-4). The threshold stays at 11/12 (OD-5). |
| Blind qualification (E18) | **Not met; unchanged.** Round 3: 2/4 (2/3 valid) |
| Human acceptance, U01–U05 | **Not performed.** The record is blank; the owner is beginning exploratory evaluation. |

**Conclusion.** The build is still **not technically qualified** under the release threshold.
The deterministic work addresses the causes identified in set 3:

- **E06 under-requested envelopes:** the application now estimates and recommends the
  authorization.
- **E06-2-v3 wasted solves:** requirements are now validated before any solve.
- **The E02-3-v3 failure mode:** diagnostics and safe recovery are now in place.

None of this has been confirmed live. A further live set would need new authorization.

## 2. Owner decisions and what was done

### 1. Computational budget estimation

**Implementation.** `study/budget.py` and the `estimate_budget` tool estimate the resources
an investigation needs, deterministically:

- each threshold search: initial samples plus `crossings × ceil(log2(widest gap / target
  width))` bisections;
- single runs;
- refinement levels (at least 3);
- wall time where a per-solve time is known, otherwise "unknown" with the reason.

**Recommendation.** The recommended authorization is `ceil(estimate × 1.25) + 2` retries.
Every remaining limit it would exceed is named.

**The envelope decision.** When `threshold_search` has no envelope, it opens a decision. The
decision gives:

- the estimate per search and for the planned searches (`planned_searches`);
- three candidates: the recommended grant, the agent's request (if different), and decline;
- the existing limits it would raise.

For E06 the estimate is 10 solves per search. For two scenarios the recommended grant is 27.

**Tests:** `test_s7_budget.py`, `test_s4_cooler.py`, `test_s7_cr08_cr10.py`.

### 6. Independent review corrections (CR-08, CR-09, CR-10)

Following an independent review of commit `50bbbaf`, three computational authorization defects
were reproduced deterministically and fixed in commit **`cfbff64`**
(`cfbff641a9c4dcffaf885aa56b79403d25e019a0`):

- **CR-08 (Recommended authorization vs effective search attempts):** Accepting
  `grant_recommended` (27 solves for two E06 scenarios) now stores the recommended per-search
  allocation (`15` solves) on the granted envelope, and `threshold_search` allows omitting
  `max_attempts` to execute the authorized plan through full precision. Submitting an explicit
  `max_attempts` below the estimated requirement (`10` solves for `target_width = 2e-5`) is
  refused *before* any solve is dispatched (0 runs, 0 budget consumed) unless
  `allow_reduced=true` is explicitly specified. Verified end-to-end through both E06 scenarios
  (nominal and `0.8 ×` oil film) reaching `status == "bracketed"` within `2e-5 kg/s` inside
  the 27-solve grant.
- **CR-09 (Disjoint authorization envelopes & per-sample verification):** `threshold_search`
  now requires a single active, unexpired, non-exhausted envelope covering the entire proposed
  interval `[lo, hi]` (`authority.envelope_covers_interval`), rather than checking `lo` and
  `hi` independently. In addition, each sampled value is verified against the bound envelope
  before dispatch (`authority.verify_envelope_sample`), stopping immediately if an envelope
  expires, is exhausted, becomes inactive, or is narrowed mid-search.
- **CR-10 (Cumulative qualification authorization):** The simulated E06 analyst in
  `scripts/live_trials.py` now performs cumulative accounting across all envelopes via
  `authority.envelope_accounting` and `remaining_e06_allowance` so multiple decisions cannot
  exceed the 40-solve protocol allowance. Replacement grants (`grant_kind="replacement"`,
  `replaces_envelope_id`) deactivate the superseded envelope and credit back only its unused
  remainder while retaining all already-used solves, whereas supplemental grants consume
  allowance cumulatively on top of active and used solves.
- **Tests:** 15 new deterministic regression tests in `tests/spec02/test_s7_cr08_cr10.py` (no
  paid live inference).

### 7. Windows executable verification

- **Exact revision represented by `dist\ThermalFEA`:** commit **`cfbff64`**
  (`cfbff641a9c4dcffaf885aa56b79403d25e019a0`) on branch `spec02-agentic`.
- **Build:** `scripts/build_exe.ps1` (PyInstaller 6.22.3, Python 3.13.2, `dist\ThermalFEA`
  392 MB, build time 114 s).
- **Verification:** `scripts/smoke_exe.py --dist dist\ThermalFEA` passed (`cli: info ok;
  solve ok, T = 300.000..400.000 K`; `gui: ok, 22 nodes, T = 300.000..400.000 K`) and
  `tests/packaging/test_frozen.py` passed (2/2).

### 2. Authorization paths

- **In the application:** only an explicit analyst grant (a decision candidate or
  `grant_envelope`) creates an envelope. The study limit is raised only to fit that grant,
  to exactly `used + granted`. A text answer grants nothing, and no code path raises a
  limit by itself.
- **In the harness:** the simulated analyst previously had three grant paths. Two of them
  set the limit to 60 while granting 40. Now it answers only the explicit envelope decision:
  the recommended grant, else the request, within the protocol's 40-solve allowance, else
  decline. A prose question receives a text reply and no grant.
- **Tests:** `test_s7_harness_authorization.py`. Details are in
  [adjudications.md](adjudications.md).

### 3. Pre-dispatch validation (E06-2-v3)

- **Cause:** malformed requirements dispatched the first sample before the requirement
  failed. This produced three runs at 0.001 kg/s, two of them wasted.
- **Fix:** `threshold_search` now validates the requirement before any solve: operator,
  finite limit, quantity, fields, source, side or target, and unit family.
  `refinement_study` validates its quantity before using refinement budget.
- **Tests:** five malformed forms dispatch no run and use no budget.

### 4. E02-3-v3 and recovery

**Classification.** E02-3-v3 is retained as an execution failure and classified as an
unresolved client or infrastructure failure (OD-4). The set-3 record lacks the evidence to
establish the cause.

**Diagnostics.** Every client turn now records:

- the exit code, the duration, the stderr and stdout tails, and timeouts;
- the client's error flag;
- the study writer-lock holder before and after the turn.

**Recovery.**

- Before each turn, the harness waits for a previous server to release the study.
- A failed resumed turn is retried once by resuming the same client session. The retry
  message lists the committed operations.
- On start, the server reconciles operations that a killed process left without an outcome:
  - an operation that changed the study is closed as committed, so repeating its id replays
    it;
  - an operation that changed nothing is cleared for a safe retry.
- `get_study_status` lists recent operations and any reconciliations.

**Tests:** `test_s7_recovery.py` (real server processes killed and restarted) and
`test_s7_harness_authorization.py`.

### 5. Preservation

The recorded results, adjudications and scoring history are unchanged. The new owner
decisions are appended as OD-4 and OD-5.

## 3. Implementation work

| Item | Before | Now | Evidence |
|---|---|---|---|
| A10 contact sides | Shared curve only; sides in text | Locate draws one labelled marker inside each side's part (name and side area). Sides are marked, not area-shaded. | `test_a10_locate_labels_both_sides_of_a_contact` |
| E09 seat width / A05 vertex edit | Not implemented | `propose_vertex_edit` (details below) | `test_s7_seat_width.py` |
| A05 shapes | Rectangles only | Polygon and circle parts from typed dimensions; invalid outlines refused | `test_s7_shapes.py` |
| A13 restart | Conventional window only | `continue_run` extends a complete transient run from its stored state. With a fixed step it equals one uninterrupted run (relative 1e-9). The original run is unchanged. | `test_s7_continue.py` |
| A17 plots | Report figures only | `plot_quantity` replots a stored history in any unit with a requirement line, with no solve. The PNG and CSV are deterministic and tagged with the run id. | `test_s7_plots.py` |

**How `propose_vertex_edit` works:**

- It moves polygon vertices, and a self-intersecting outline is refused.
- Associations are kept:
  - role-defined targets re-resolve;
  - geometry-bound targets follow their operation (domains) or their moved end points
    (boundaries).
- The preview lists every target whose area changes. Where a load's area changes, the
  analyst is asked to confirm it. The preview also shows any newly uncovered boundary.

**E09 result:**

- The seat narrows from r = 685 to 665 mm, and its area matches the exact value to 1e-6.
- The seal land is unchanged.
- The ambient film's newly covered flange top is put to the analyst.
- The 3000 W/(m²·K) seat law is kept and the solve completes. The seat heat decreases, and
  the baseline run becomes historical.

**Remaining limits:**

- polygon parts cannot be partitioned;
- there is no embedded interactive plot panel in the Study dock;
- contact sides are marked, not shaded;
- J01 (optional Python journal export) is absent.

## 4. Open items for the owner

1. **Live confirmation.** Whether a further live set is wanted to test the estimator, the
   corrected harness and the recovery path. It would need new authorization; a full set
   cost about USD 12–14.
2. **Human acceptance.** U01–U05 ([../owner/owner-review-record.html](../owner/owner-review-record.html)).

## 5. Delegation

This revision used three subagents:

- **S02-09** (Sonnet): polygon and circle shapes;
- **S02-10** (Sonnet): deterministic plots;
- **S02-11** (Gemini Flash, Tier `[B]`): deterministic regression suite for CR-08, CR-09, and
  CR-10 (`tests/spec02/test_s7_cr08_cr10.py`, 15 passed).

The primary agent reviewed all three and accepted them without correction
([../subagent-log.md](../subagent-log.md)). The primary agent kept the authority, budget,
recovery, harness, CR-08–CR-10 core fixes, and associative-geometry work.
