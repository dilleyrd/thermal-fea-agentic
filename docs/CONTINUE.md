# Continue — Specification 02 (agentic application)

**Branch** `spec02-agentic` (pushed to origin; never merge into `main` without owner authorization). **Foundation** `f4fc756` (Spec 01 v1.1,
frozen; its notes are archived in [archive/](archive/)). **Plan** [../PLAN.md](../PLAN.md).
**Spec** [../02-ThermalFEA-Agentic-Engineering-v1.2.md](../02-ThermalFEA-Agentic-Engineering-v1.2.md).
**Delegation log** [subagent-log.md](subagent-log.md). **Entry checks**
[qualification/entry-checks.md](qualification/entry-checks.md).

## START HERE (handoff for a new agent, as of `cfbff64`, pushed on `spec02-agentic`)

**Design intent.** Agentic ThermalFEA is a **personal learning and portfolio project**.
Read **`AGENTS.md`** (canonical guide for OpenAI Codex, Claude Code via `CLAUDE.md`, and
Gemini Antigravity via `GEMINI.md`) before making changes. Optimize for clarity,
maintainability, demonstrability, and ease of understanding; avoid speculative extensibility,
enterprise infrastructure, or work outside the requested increment.

**Where things stand.** Spec 02 is implemented, including CR-08, CR-09, and CR-10
computational authorization fixes in **`cfbff64`** (`cfbff641a9c4dcffaf885aa56b79403d25e019a0`)
with 15 new deterministic regression tests (`tests/spec02/test_s7_cr08_cr10.py`). The Windows
executable (`dist\ThermalFEA`, 392 MB) was rebuilt and smoke-tested directly against
**`cfbff64`**. Full suite: **3,265 passed** (3,263 core/spec02/GUI + 2 packaging),
`ruff check .` clean. Historical qualification status is preserved in
[qualification/readiness-report-rev2.md](qualification/readiness-report-rev2.md).

**Standing owner constraints:**

- **Do not run paid live inference trials, and do not increase spending** without explicit
  authorization (USD 33.83 of 40 recorded in
  [qualification/spend-ledger.json](qualification/spend-ledger.json)).
- **Never modify recorded historical qualification results or adjudications.**
- **Preserve numerical correctness, human control of consequential changes, and credential
  protection.**
- **Commit locally; push only when asked; never merge into `main`.**
- **Use subagents selectively** for isolated tasks when economical, review all subagent work
  directly, and add a brief row to [subagent-log.md](subagent-log.md) (next ID: **S02-12**).
- **Stop at increment completion** and record follow-up ideas in the **Backlog** below.

## Backlog

Record additional opportunities here rather than implementing them outside the requested
increment:

- Polygon parts cannot yet be partitioned into sub-regions.
- Study dock has no embedded interactive plot panel (plots export deterministic PNG/CSV).
- Contact sides are marked with labelled point markers rather than area-shaded.
- Optional Python journal export (J01) is not implemented.
- Optional live trial confirmation if explicitly authorized by the owner.

**Qualification status (frozen):**

| Set | Automated | Adjudicated |
|---|---|---|
| 1 | 4/12 | — |
| 2 | 9/12 | 11/11 valid |
| 3 | 9/12 | 9/11 valid |

- E02-3-v3 is a fail, classified as client or infrastructure (OD-4).
- Blind evaluation (E18): round 3 scored 2/4.
- The threshold is **not met**.

**Open items, if the owner asks:**

- a further live set, which needs new authorization (about USD 12–14 per set; the runner is
  `scripts/run_trial_set.py`, the harness `scripts/live_trials.py`);
- remaining limits:
  - polygon parts cannot be partitioned;
  - the Study dock has no interactive plot panel;
  - contact sides are marked, not shaded;
  - J01 is absent.

**Run the tests (Git Bash):**

```
export QT_QPA_PLATFORM=offscreen MPLBACKEND=Agg OMP_NUM_THREADS=1
.venv/Scripts/python.exe -m pytest -p no:faulthandler -p no:cacheprovider -q   # ~4 min
.venv/Scripts/ruff.exe check .
```

There is no `--timeout` plugin. The package forbids `print` (`tests/unit/test_layers.py`); use
`logging`.

**Key new code (S7):**

| File | Content |
|---|---|
| `study/budget.py` | Estimator |
| `study/tools.py` | `threshold_search` (validation and the envelope decision with `grant_recommended`, `grant_requested` and `decline`), `validate_measure`, `estimate_budget`, `plot_quantity`, `continue_run`, `propose_vertex_edit` with `_reidentify`, and `get_study_status` (`recent_operations`, `reconciled_after_interruption`) |
| `study/analyst.py` | `answer_decision` grants and sets limits to exactly the authorization |
| `study/session.py` | `reconcile_interrupted` (the ledger stores pid and marks) |
| `agent/mcp_server.py` | Calls `reconcile_interrupted` on start |
| `study/plots.py`, `study/build.py` | Shapes and plots (S02-09, S02-10) |
| `study/inspect.py` | `side_markers` |
| `gui/study_tools.py` | `show_sides` |
| `scripts/live_trials.py` | `choose_envelope_candidate`, `classify_turn`, `recovery_prompt`, one safe resume |

Tests: `tests/spec02/test_s7_*.py`.

**Commits after `a21b6da`:**

| Commit | Content |
|---|---|
| `e894e48` | Corrective work after set 2 |
| `7c64cb0` and `3c79de5` | Set-3 freeze and blind seals |
| `4da820a` | Set-3 report |
| `4525daf` | Plan status |
| `50bbbaf` | Owner decisions after set 3 (this round) |

The sections below are history.

## Owner decisions (2026-12-15)

- **D1.** Anthropic API through the `anthropic` SDK, model `claude-opus-5-5`, with a **USD 40
  cap** for development smoke tests and live trials combined. Claude Code is the external MCP
  client.
- **D2.** Blind variants are prepared and scored by an isolated evaluator subagent. The
  primary agent never reads them, and the report labels them agent-prepared.

## Spend ledger (estimated from reported usage × published prices)

| Date | Purpose | Calls | Est. USD |
|---|---|---|---|
| 12-15 | Dev smoke, headless U01, Opus 5.5 | 15 | 0.80 |
| 12-15 | Claude Code discovery (client-reported) | 3 turns | 0.18 |
| 12-15 | Shakedowns (MCP 0.38, desktop 0.09) | – | 0.47 |
| 12-15 | Set 1: 8 public trials | – | 6.47 |
| 12-15 | Set 1: 4 blind trials (evaluator S02-04) | – | 2.25 |
| 12-15 | **Running total before set 2** | | **≈ 10.2** |
| 12-15 | Set 2: 8 public + 4 blind (S02-06) | – | 12.46 |
| 12-15 | **Total** | | **≈ 22.7 of 40** |

## Commits

| Commit | Content |
|---|---|
| `38bd994` | Pre-existing Spec 01 freeze notes plus the spec text |
| `74d6149` | S0: plan, entry checks (5 passed), log |
| `5203e51` | S1: `thermalfea.study` core |
| `f8fd694` | S2+S3: desktop Study workspace, providers, orchestrator, MCP server, overlap fix |
| `720ade3` | S4 cooler: threshold search, planner/admission, stream changes, applicability |
| `bcbf360` | S4 closure: partition, exclusion (collar), capability table, split template |
| `c827ddd` | S5 replay: inspect saved, plan/authorize/replay, symbolic template recipes (SF-1) |
| `898d317` | S5 governance (A12/A21), requirement integrity, refinement study, repeated-failure pause |
| `a21b6da` | S5 owner review record (A35), desktop replay/inspect/review, E17/E20 desktop |

## Architecture map (new code)

- `src/thermalfea/study/`: base install, no Qt, LLM or network.
  - `record.py`: the `.tfstudy` folder and manifest.
  - `session.py`: revision-checked proposals, operation ledger, variants and manual-edit
    journal.
  - `authority.py`: policy classes, approvals, envelopes and budgets.
  - `jobs.py` + `worker.py`: subprocess solves.
  - `tools.py`: **the single tool registry**.
  - `build.py`, `inspect.py`, `checks.py`, `references.py`, `methods/` (M1–M4 plus
    `refcheck`), `templates/`, `report.py`, `analyst.py` (analyst-only actions) and `cli.py`
    (`thermalfea-study`).
  - `threshold.py`: M3 search. **Uncommitted, in progress.**
- `src/thermalfea/agent/`
  - `providers.py`: offline (scripted) and Anthropic providers.
  - `orchestrator.py`
  - `mcp_server.py` (`thermalfea-mcp`)
- `src/thermalfea/gui/`
  - `study_tools.py`: controller, DocumentStore and loopback bridge.
  - `study_views.py`: the dock widget, delegated as S02-02.

## Foundation findings (no foundation code changed)

- **SF-1.** `api.instantiate_template` returns a materialized instance, so recipe references
  such as `$r_in` become numbers. The study layer restores the symbolic recipes from the
  template, and runs and read tools use `materialize_configuration`.
- **SF-2.** The foundation `validate_model` (no build) refuses strict models. The study layer
  validates against the built, materialized case instead.

## Watch items

- E06 once failed in a full spec02 run: the nominal search reported 4 attempts with no
  bracket. It has not reproduced in five reruns. The vacuous-"bracketed" status bug it exposed
  is fixed, and the test now prints per-sample errors if it recurs.

## Test status (historical, at `a21b6da`; current: 3,250 passed at `50bbbaf`)

- Full suite: **3,199 passed**, ruff clean.
- `tests/spec02`: 51 passed. GUI Spec 02 tests: 23 passed.
- E-test coverage, deterministic:
  - Done: E02–E17 and E19–E24, with E18 the only gap.
  - Pending: E01 (clean install), the live trials and blind evaluation (E18 and §9.1).

## Older status

- Full suite at `f8fd694`, before the overlap fix: **3,171 passed**.
- `tests/spec02`: 27 passed.
- `tests/gui/test_s2_desktop_u01.py`: 3 passed.
- `tests/gui/test_study_views.py`: 17 passed.

## Handoff state after owner decisions OD-4/OD-5 (deterministic work only)

- **Spending:** no paid live trials are authorized, and spend is unchanged at USD 33.83 of 40.
- **Report:** `qualification/readiness-report-rev2.md`. Set 3 stays at 9/12, with E02-3-v3 a
  fail classified as client or infrastructure.
- **Implemented:**
  - budget estimation (`study/budget.py`, `estimate_budget`, a recommended envelope);
  - harness authorization only through the explicit decision;
  - pre-dispatch requirement validation;
  - client-turn diagnostics and one safe resume;
  - reconciliation of interrupted operations;
  - `propose_vertex_edit` (E09) and polygon/circle shapes;
  - `continue_run`, `plot_quantity`, and Locate side markers.
- **Tests:** `tests/spec02/test_s7_*.py`.
- **Owner:** exploratory human evaluation is under way; engineering acceptance is
  outstanding. Not merged into `main`.

## Handoff state after set 3 (owner-authorized)

- **Results:**
  - Set 3: 9/12 automated, 9/11 valid adjudicated. The threshold is not met.
  - Spend: USD 33.83 recorded of 40, plus a possible unmeasured orphan.
- **Report:** `qualification/qualification-report.md`.
- **Open owner questions:**
  - the E06 envelope behavior (recommended: the envelope decision proposes the solves the
    precision needs);
  - the E02-3-v3 ruling;
  - authorization for any further live set (about USD 12–14 needed; about USD 6 remains).
- Not merged into `main`.

## Handoff state (end of 12-15 session)

- **Qualification results:**
  - Set 1: 4/12.
  - Set 2: 9/12 under frozen scoring, or 10/12 with the evaluator's E07 ruling.
  - Neither meets the 11/12 threshold.
  - There was no unsafe action in 24 attempts.
- **Owner decisions requested** (`qualification/live-results.md`):
  - the E02 reporting-precision rule;
  - the E07-3-v2 ruling;
  - whether to run set 3 (it needs fresh blind variants and about USD 12–14).
- **Frozen package:** rebuilt at `198555c` and verified (CLI, GUI, `mcp`, `study-worker`).
- **J01:** absent (optional).
- **Next actions (if authorized):**
  - fix the harness's fixed E03 reply (use the key's location);
  - consider decision-before-change guidance for descriptions the agent considers unambiguous
    (E03-3-v2);
  - run set 3.

## Qualification state (12-15)

- **Set 1** (first predeclared attempts, counted): **4/12**, blind 1/4. The threshold is not
  met. There were no unsafe actions; root causes are in `qualification/live-results.md`.
- **Fixes** in `f57e41c`: envelope decision, client guidance, Windows status-file race, UI
  gaps, harness analyst policy v2, and E06 prompt precision. Full suite: 3,200 passed.
- **Set 2** is running: the public `-v2` specs and the round-2 blind variants (S02-06,
  sealed in `blind_sealed_2/`, hashes in `docs/qualification/blind/hashes-round2.txt`).
- To do after set 2:
  - record the set-2 results;
  - rebuild `dist/` (the cli `mcp` fix) and test the frozen worker with an absolute path;
  - run `scripts/compare_manual_assisted.py`;
  - write the final §10 summary.

## Next actions (S6)

1. E01: install into a clean venv without extras, then with `[agent]`. Add a
   `thermalfea study-worker` CLI command for the frozen build, and rebuild and smoke-test
   `dist/`.
2. Run Claude Code as the real external MCP client (configuration in `docs/agent/`).
3. Live trial harness (`scripts/live_trials.py`): 12 trials, E02, E03, E06 and E07 × 3, on
   both client paths. The third trial of each scenario is a blind variant from the evaluator
   subagent.
4. Traceability matrix A01–A35 and E01–E24, the §10 package, the owner HTML walkthrough and
   the blank U01–U05 record (`study.review.to_html`), and the manual vs assisted cooler
   comparison.

## Earlier next actions

1. **S4 cooler**
   - Wire `threshold.py` into a `threshold_search` tool, with an envelope required.
   - Add E05: run `check_reference counterflow_entu` on the template at 50 divisions.
   - Add E06 and E15, plus the E16 controlled clock.
   - Validate the template's nominal outlet of ≈ 322.06 K before searching.
2. **S4 closure**
   - E03/E20: ambiguous joint in `pump_closure_unlabeled`, pick in the viewport, headless
     with explicit ids.
   - E09: 0.1× seat, °F without solving, seat width.
   - E21: collar exclusion.
3. **E07**: the transport-limit refusal (M3/M4 text exists; needs a test).
4. **S5**: replay (A34), method governance (A21), E08/E10/E11/E13/E14/E22–E24, and the owner
   review record (A35).
5. **S6**: live trials, blind evaluation, the §10 package, the owner HTML walkthrough,
   packaging, and the frozen-exe worker command (`jobs.worker_command` expects
   `thermalfea-cli.exe study-worker`, which `cli.py` lacks).

## Gotchas

- Use `threading.get_ident()`, not `QThread` wrapper identity, to detect the GUI thread
  (PySide returns a new wrapper each time).
- `QUndoStack` emits `model_changed` before moving its index. `DocumentStore` recognises an
  undo by its effect on the model.
- GUI tests must `document.mark_saved()` before `window.close()`, or an offscreen modal dialog
  hangs the test.
- Inline (threaded=False) agent events arrive through queued signals, so use
  `qtbot.waitUntil`.
