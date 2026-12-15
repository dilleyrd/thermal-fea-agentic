# Subagent activity and routing

## Specification 02 · agentic application · from 2026-12-15

Primary agent: Claude Opus 5.5 (Claude Code). Available delegates are Claude Sonnet 5.5,
Claude Haiku 5.5 and Claude Opus 5.5 through the Claude Code `Agent` tool. Tier is given as
model plus agent type. Durations and token counts are from the harness completion notices and
are given only when observed. No monetary cost is available for subagents.

| ID | Date · stage | Model · type | Task and requirement IDs | Routing reason · risk | Result and primary verification | Disposition · lesson |
|---|---|---|---|---|---|---|
| S02-01 | 12-15 · S0 | Sonnet 5.5 · Explore (read-only) | Inventory of the fixtures (cooler e-NTU, closure seat and seal, two-slab), the T01–T12 and CR-to-test map, the API surface, GUI threading and units, for the §1 entry checks | A bounded survey that ran in parallel with the baseline suite · low | Delivered a sectioned inventory with `path:line` (75 k tokens, 18 tool calls, 75 s). The primary checked `test_m5_audit_and_readback.py:28` (two-slab), `oil_cooler.py:175-226` (e-NTU), the closure contact sides in `test_spec01_acceptance.py:135-235` and the cooler template parameters, and all were correct. The flagged UNCERTAIN items were left uncertain, and none was wrong. | Accepted without correction · Sonnet Explore suits read-only surveys with explicit numbered questions; keep it. |
| S02-02 | 12-15 · S2 | Sonnet 5.5 · general-purpose | `gui/study_views.py` `StudyDock` presentation widget plus offscreen tests, against a locked signal/state contract (A30, A31, A33, §5.1) | Isolated GUI component with a prior record of 2/2 (S01-08, S01-09). The controller, threading and authority stay with the primary · medium | Delivered 872 + 410 lines (79 k tokens, 13 tool calls, 181 s). The primary read the whole widget, then re-ran its tests (17 passed, not the 21 reported) plus the layer/spelling tests and the full GUI suite. It has no forbidden imports, refreshes idempotently and escapes HTML. **Defects found:** (1) the meaning of `overall.unqualified` was inverted; the true value was displayed as 'not fully qualified'. (2) The incoming proposal order was assumed to be oldest first. (3) The tab title 'Plan & decisions' became a Qt mnemonic. Causes: (1) and (2) came from the primary's brief, which never defined the field semantics or the input order. (3) was the subagent's. The primary fixed all three in two lines and adjusted the controller order. | Accepted with minor correction · Sonnet is reliable for contract GUI work. Brief improvement: define the semantics of every boolean and the ordering of every list in the state schema. Treat reported test counts as claims and verify them. |
| S02-03 | 12-15 · S4 | Sonnet 5.5 · general-purpose | Independent first-principles e-NTU reference for the cooler threshold (nominal and 0.8·h_oil), the 325 K crossings, and the E15 duty/temperature conflict (M3; E06, E15). Blind to the implementation: it may read only the property tables and theory.md | An independent derivation is cheaper than self-checking and removes shared-mistake risk; the primary keeps the acceptance decision · medium (numerical) | Delivered in 28 s (42 k tokens, 3 tool calls). It reports cp_oil(350 K) = 2118 and cp_w(290 K) = 4186.6, both exact table nodes, and UA = 2.913566 W/K. It reproduces the spec's ≈ 322.06 K and 325.77 K, gives crossings of 0.0023194988 (nominal) and 0.0019198735 (0.8·h_oil) kg/s, and Q = 110 W at 0.0015676781 kg/s. It also notes, correctly, that a region meeting both requirements exists, which is consistent with U04. The primary re-evaluated the crossings with `study.references.counterflow_entu`: 324.9999999 K, 325.0000002 K and 109.999999 W. Its values at 0.002 kg/s match the implementation to 1e-4 K. | Accepted without correction · Independent numerical references from Sonnet with a sealed reading list worked well. Keep this routing for reference derivations. |
| S02-04 | 12-15 · S6 | Sonnet 5.5 · general-purpose | **Independent blind evaluator** (A29, E18, §9.1). Prepares and seals four withheld variants (E02-3, E03-3, E06-3, E07-3) with independently computed keys outside the repo, commits only their hashes, runs them through the frozen harness and scores them | Owner decision D2. Separation from the primary agent, which designed the system, is the point; the primary does not read the variants until after scoring · high (qualification integrity) | Sealed 4 variants (commit `46847cb`, hash file only; the primary verified this). Keys were derived independently, including an e-NTU check that reproduces the public roots. It ran each trial once (85 k tokens, 21 tool calls, 303 s of its own time; trial spend about USD 2.25) and scored 1/4. Its verdicts agree with auto_pass, and its reasons are specific. It flagged five harness and protocol issues: the analyst policy ignores agent-opened decisions, envelope timing, the E02 reference requirement, console encoding, and the working tree changing during the runs. All five were confirmed by the primary. | Accepted · An evaluator agent with sealed inputs works and gives useful process criticism. Fresh variants are needed for any rerun. |
| S02-05 | 12-15 · S6 | Sonnet 5.5 · general-purpose | Owner-facing HTML walkthrough (`docs/owner/walkthrough.html`; A35, §10) in engineering language, with UI labels verified against the source | Documentation in a fixed scope with a source-verification requirement (Lesson 7) · low–medium | Delivered one offline HTML page (24 kB, about 2,870 words; 110 k tokens, 15 tool calls, 168 s) and a label-to-`file:line` list. The primary checked for scripts, ids, tool names, commands and answer keys (none found; one legitimate mention of JSON in the Blocked rule) and checked the section structure. **Its gap list was the most valuable output:** no limits view or editor, no selected run or pending count in the header, replay shows no value comparison, and internal ids and underscored codes are visible. The primary verified each gap in the source and scheduled the fixes. | Accepted (word count slightly over) · Asking a documentation agent to list spec expectations the UI does not support doubles as a usability audit. Keep doing this. |
| S02-06 | 12-15 · S6 | Sonnet 5.5 · general-purpose | Blind evaluator, round 2: fresh variants for set 2, seal, run, score (A29, E18) | Same routing as S02-04, which performed well; round-1 variants are exposed · high | Sealed fresh variants (`98ec104`, hash file only; the primary verified this). Its keys reproduce the public roots, and it ran each trial once (93 k tokens, 34 tool calls, 454 s; trial spend about USD 3.41). Frozen scoring gives 2/4. It ruled E07-3-v2 a pass on substance against auto_pass, and flagged that for the owner rather than overriding the score. It found a real defect: elicitation auto-declined in `-p` mode was labelled `declined_by_analyst`, now fixed. It also found the harness's fixed E03 reply bug and an approval-timing race. | Accepted · It again gave the most useful process criticism. Keep a separate evaluator for blind work. |
| S02-07 | 12-15 · S6 set 3 | Sonnet 5.5 · general-purpose | Blind evaluator, round 3: fresh genuinely ambiguous E03, a blind control, sealing, guarded runs, separate automated and independent semantic verdicts (A29, E18; OD-1–OD-3) | Owner-authorized set 3; routing as in S02-04 and S02-06 · high | Sealed five specs (`3c79de5`, hash file only; the primary verified this), with independent ε-NTU keys reproducing the public roots. It ran them through the guard runner after the public set (85 k tokens, 15 tool calls). Its verdicts: E03-3 pass, E07-3 pass, E06-3 fail, E02-3 infrastructure failure, control C2 pass. **It disclosed its own process error:** an aborted first launch, a possible orphan process, and a ledger under-recording of E02-3 (USD 0.41, now corrected). It also diagnosed the E06 limit problem, which the primary confirmed in the study records. | Accepted · Process discipline is weaker under complex phases (the aborted launch), but disclosure was complete. Give future evaluators a single scripted command to run instead of a hand-composed one. |
| S02-08 | 12-15 · S6 set 3 | Sonnet 5.5 · general-purpose | Independent semantic adjudication of the 8 public set-3 answers and the public control (OD-1–OD-3), kept separate from automated scoring | The owner asked for semantic evaluation independent of the deterministic checks; read-only · medium | Its adjudication agrees with all 8 automated results (7/8 pass) and with the control (pass). It found no fabricated numbers: every flagged number is a derivation, and the E02-1-v3 pre-solve error was explicitly retracted. It recomputed the E06-1 resistance split; the primary checked it (R_oil 0.315 and R_w 0.028 K/W, so 92 %). It made six observations on the scoring rules, including that the E06 outcome depends on use of the decision channel and that the number scanner should be used as a review prompt, not a score. | Accepted · Independent semantic adjudication by Sonnet is reliable when given the owner decisions as rubric. |
| S02-09 | 12-15 · S7 | Sonnet 5.5 · general-purpose | Polygon and circle part shapes in `build.create_from_dimensions` plus tests (A05) | Isolated module with a locked contract; disjoint files · low–medium | Delivered polygon and circle shapes with validation (self-intersection, zero area, axisymmetric rules) and 9 error cases (62 k tokens, 25 tool calls, 88 s). The primary read the full diff and ran 19/19 tests; rectangles are unchanged and units are still checked. It also suggested updating the tool description, which the primary applied. | Accepted without correction · Sonnet handles validated geometry helpers well. |
| S02-10 | 12-15 · S7 | Sonnet 5.5 · general-purpose | Deterministic, run-traceable plotting module `study/plots.py` plus tests (A17) | New isolated module with a locked contract; the primary wires the tool · low–medium | Delivered `history` and `plot_series` (object API, byte-deterministic PNG and CSV, errors name the runs) with 16 tests (53 k tokens, 20 tool calls, 75 s). The primary reviewed the module. Wiring the tool exposed a run-id mapping issue in the primary's own wiring (results-file id vs study run id), which the primary fixed. | Accepted without correction · Contract-first module work routes well to Sonnet. |

## Specification 01 · approved implementation · 2026-12-14

Concurrent modules after the model fields and service contracts were defined. Earlier interrupted
tasks (`S01-03`–`S01-05`, GPT-6.2 Sol) were reconciled, completed, and verified under Gemini 4 Neon
primary ownership; subsequent bounded tasks (`S01-06`–`S01-08`) ran on Gemini Flash (`Model="flash"`,
Tier `[B]`) with mandatory 100% diff review and direct test execution by Gemini 4 Neon.

| ID | Stage, scope and routing reason | Risk | Review | Disposition |
|---|---|---|---|---|
| S01-03 | M3/M7 · F16–18, T10. Dimensional arithmetic, copy-based cases and template I/O in `model/cases.py`. | High, units and validation | Prior session interrupted mid-task; superseded by `S01-06` under Neon review. | Superseded (completed via `S01-06`) |
| S01-04 | M2 · F03–05, F11, T02/T03. Capture OCC facts in `builder.py` and `topology.py`. | High, lineage | Prior session interrupted with partial `topology.py` and broken `fresh_model` rollback; Neon completed M2 directly, fixed `GmshSession.next_model_name`, and verified 49/49 M2 + geometry tests. | Completed by primary (Neon) |
| S01-05 | M6 · F22–26, T09/T12. `post/measurements.py` against `Results`. | High, signs and evidence | Prior session interrupted with draft `measurements.py` and no unit tests; superseded by `S01-07` under Neon review. | Superseded (completed via `S01-07`) |
| S01-06 | M3 · F16–18, T10 (`flash`, Tier `[B]`, conv `c6ea019e`). Complete `model/cases.py` + `tests/unit/test_m3_cases.py`. | High, units & templates | Neon inspected full diff and ran pytest/ruff; added 1 minor fix for dict-form `span` expectation recursion in `_recipe_values`. | Accepted with minor correction |
| S01-07 | M6 · F22, F26, T09/T12 (`flash`, Tier `[B]`, conv `2a1a0d41`). Polish `post/measurements.py` + `tests/unit/test_m6_measurements_and_criteria.py`. | High, SI parity & criteria | Neon inspected full diff and ran all 78 M6 + results tests cleanly with zero edits required. | Accepted |
| S01-08 | M7 · F20, T09 (`flash`, Tier `[B]`, conv `43019101`). Implement `gui/engineering_tools.py` + `tests/gui/test_m7_desktop_workflows.py`. | Medium, Qt/SceneView & parity | Neon inspected full 1,200-line dock/controller & 553-line test suite; added `"directed_heat"` to `_POWER_QUANTITIES`, wired `attach_engineering` in `gui/app.py`, verified layer/spelling/offscreen Qt tests. | Accepted with minor correction |
| S01-09 | CR-05 · Visible desktop authoring controls & widget-driven tests (`flash`, Tier `[B]`, conv `95962d64`). Extend `gui/engineering_tools.py` + `tests/gui/test_m7_desktop_workflows.py`. | Medium, Qt modal dialogs & Document.edit | Neon inspected full diff (9 modal `QDialog` forms, 10 visible buttons across Tabs 1–4, 6 widget-driven interaction tests), ran ruff, layer/spelling checks, and all 12 desktop tests cleanly with zero fixes needed. | Accepted |

## Specification 01 · M0 assessment · 2026-12-14

Two concurrent read-only assignments after consulting the existing calibration and briefing
lessons below. Both use GPT-6 Luna, medium reasoning (economical survey tier B). Gemini
tiers below are historical guidance. The primary owns architecture, physics and acceptance.
No source or test edits delegated. Performance and cost figures are omitted when unavailable.

| ID | Scope and reason for parallel review | Risk | Result and primary review | Disposition |
|---|---|---|---|---|
| S01-01 | Desktop source survey, F20–24, T07–09. Locate edit, UI and worker paths while the primary reviews headless services. | Low for inventory, concurrency conclusions need review | Located snapshot, tree, highlight and stale-result hooks. Primary traced `gui/document.py`, `tree.py`, `load_symbols.py`, `solve_tools.py` and tests. Corrected malformed paths in the assessment and identified existing late/canceled worker tests in `tests/gui/test_solve.py`. Protecting a newer run on disk still needs a test. | Accepted with minor correction |
| S01-02 | Fixture survey, T01/T05/T06/T12. Check legacy inputs and independence of existing comparisons while the baseline runs. | Low for inventory, numerical claims need review | Mapped example and verification gaps. Primary checked assertions, reran the cooler, closure and V-35, opened the two model files and confirmed `out/closure_steady.tfea.h5` is schema 1. Resolved the survey's uncertainty about a legacy file and found `tests/unit/test_term_results.py` also generates one. Existing contact validation tests cover some negative cases. | Accepted with minor correction |

### Routing guidance for Specification 01

Both inventories were useful after targeted checks. For the next survey, request valid
repository-relative paths, search adjacent test modules for counterexamples and explicitly
assign binary metadata inspection once the environment is ready. Text search alone left
the file version open. Neither survey changed files or ran tests. Two concurrent surveys
provide insufficient data to rank models or claim savings. Retain economical read-only
surveys provisionally. Keep solver semantics, migration policy and integration with the
primary. Review omissions, rework and routing at each milestone or model change.

---

# Historical Gemini protocol and calibration

This log records every task delegated to a subagent during `thermal-fea-agentic` development:
which Gemini model ran it, the task archetype and tier, how well it performed under primary
review by **Gemini 4 Neon**, what went wrong (if anything), and how future model selection
should be adjusted.

**Standing rule:** Delegate mechanical and well-specified work to lower-cost Gemini models;
keep architecture, physics/numerical subtleties, cross-cutting integration, and **all final
reviews and verification** on **Gemini 4 Neon**. Read Sections 3 and 4 *before* writing any
subagent brief.

---

## 1. Gemini Model Tiers (Antigravity `invoke_subagent`)

| Tier | Model | `invoke_subagent` `Model` | Subagent `TypeName` | Intended Scope |
|---|---|---|---|---|
| **[A]** | **Gemini Flash Lite** | `flash_lite` | `self` (write) / `research` (read) | Small, additive edits in 1–3 files when exact signatures/code and test list are supplied; schema/table/docstring additions; trivial single-file tasks. **Never** bulk multi-file rewrite scripts. |
| **[B]** | **Gemini Flash** | `flash` | `self` (write) / `research` (read) | Read-only codebase surveys (numbered checklists with `file:line`), well-specified modules + unit tests from a locked interface contract, test migrations with an explicit API map, GUI panels built from a reference pattern, docs verified against running code. |
| **[C-Sub]** | **Gemini Pro** | `pro` | `self` (use `Workspace="share"` when parallel) | Escalation tier for complex isolated modules where Flash underperformed calibration, or independent complex verification/review passes. Still reviewed by Neon. |
| **[C] / Primary** | **Gemini 4 Neon** | Primary (`inherit`) | Coordinator / Reviewer | System architecture, DAG planning & interface contracts, physics/numerical core, workflow gate state machine, IPC security/concurrency, bulk multi-file scripts, **mandatory review & `check.ps1` verification of every subagent deliverable**, log calibration, and milestone gates. |

---

## 2. Mandatory Review & Logging Protocol (Gemini 4 Neon)

Every delegated task follows this closed loop before it is considered complete:

1. **Pre-dispatch check:** Consult Section 3 (Calibration Matrix) and Section 4 (Briefing Lessons) to select the lowest-cost model proven reliable for the task archetype.
2. **Briefing standard:** Every brief must specify:
   - exact task ID, tier, and objective;
   - disjoint **owned files** (and any files owned by parallel agents that must not be touched);
   - exact interface contracts/signatures to implement against (locked by Neon beforehand);
   - files to read first and reference patterns to follow;
   - binding rules from `GEMINI.md` and explicit acceptance tests to write/run;
   - the stop rule: *"If anything unexpected happens to files or tests outside your scope, stop and report rather than improvising."*
3. **Mandatory Neon review:** Neon reads the full `git diff` and every new file against `GEMINI.md`, `docs/ARCHITECTURE.md`, `docs/theory.md`, `docs/data-model.md`, and `docs/gui-conventions.md`, confirms no tests were weakened or signatures broken, and runs `.\scripts\check.ps1` directly.
4. **Structured recording:** Append a row to Section 5 using these controlled values:
   - **Outcome:** `accepted` (used as delivered), `accepted after fixes` (Neon made small corrections), `sent back` (returned to same subagent with targeted feedback), `redone` (Neon re-implemented), `failed` (unusable or damaging).
   - **Brief adherence:** `kept`, `partly`, `deviated`.
   - **Calibration:** `keep` (model fits archetype), `promote` (move archetype up a tier), `demote` (try a cheaper tier next time), `brief-fix` (model capable, brief needs tighter spec).
   - **Failure detail:** Whenever Outcome is not `accepted`, record the exact mechanism (command/assumption), how it was caught, any damage/repair, and the resulting rule.
5. **Feed forward:** Update Section 3 (Calibration Matrix) and add general rules to Section 4 immediately after logging.

---

## 3. Live Model Calibration Matrix

Consult this table before assigning a model to any planned task. Initial assignments are
seeded from 18 empirical runs in the upstream ThermalFEA v1 build and will be recalibrated
with Gemini data starting in Milestone `A1`.

| Task Archetype | Recommended Model | Gemini Track Record (Accepted / Total) | Required Brief Guardrails | Calibration Status |
|---|---|---|---|---|
| Small additive feature (1–3 files, exact code/signatures given) | `flash_lite` `[A]` | 0 / 0 | Give signatures/behavior verbatim + explicit test list; Edit/Write tools only (Lesson 8). | Provisional (test in A1) |
| Trivial schema/metadata/docstring/constant additions | `flash_lite` `[A]` | 0 / 0 | Exact field names, SI units, and validation rules supplied (Lesson 8). | Provisional (test in A1) |
| Read-only codebase/API survey (`file:line` inventory) | `flash` `[B]` (`research`) | 0 / 0 | Numbered checklist; ask for facts + `file:line`, not opinions (Lesson 3). | Provisional (test in A1) |
| Well-specified module + headless unit tests (locked contract) | `flash` `[B]` | 2 / 2 | Lock interface dataclasses/protocols on Neon first; supply test matrix (Lesson 8). | Calibrated (`S01-06`, `S01-07`) |
| Test migration against an explicit old→new API map | `flash` `[B]` | 0 / 0 | Provide full API map + "never weaken" rule + require assertion change list (Lesson 5). | Provisional (test in A2/A3) |
| PySide6 GUI panel/dock from exact layout & reference widget | `flash` `[B]` | 2 / 2 | Exact layout, labels, `gui-conventions.md` rules, reference panel, offscreen render check (Lesson 6). | Calibrated (`S01-08`, `S01-09`) |
| Documentation & guide updates verified against running code | `flash` `[B]` | 0 / 0 | Require verification driver/check and explicit deviation report (Lesson 7). | Provisional (test in A4) |
| Large structured edit in a single large file (HTML/JSON/docs) | `flash` `[B]` | 0 / 0 | Allow checked Python replacement script asserting exact match counts & non-empty output (Lessons 1, 10, 11). | Provisional |
| Complex isolated module (escalation after Flash miss) | `pro` `[C-Sub]` | 0 / 0 | Full design context + Neon contract; escalate only when Flash struggles. | Standby escalation |
| Architecture, DAG planning & interface contracts | **Gemini 4 Neon** `[C]` | Primary | Always primary; locks contracts before parallel waves start. | Locked Primary |
| Physics equations, correlations, numerical core & solver logic | **Gemini 4 Neon** `[C]` | Primary | Never guess formulas; verify against `docs/theory.md` & `docs/verification.md`. | Locked Primary |
| Gate state machine, IPC security & subprocess concurrency | **Gemini 4 Neon** `[C]` | Primary | Concurrency/race subtleties and safety invariants stay on Neon. | Locked Primary |
| Bulk multi-file rewrites across >3 files | **Gemini 4 Neon** `[C]` | Primary | Never let a lower-tier model write an unsupervised bulk rewrite script (Lesson 1). | Locked Primary |
| Subagent diff review, `check.ps1` verification & exit gates | **Gemini 4 Neon** `[C]` | Primary | Mandatory on 100% of subagent outputs before commit or gate pass. | Locked Primary |

---

## 4. Lessons for Briefing Gemini Subagents

Lessons 1–11 are preserved from the upstream ThermalFEA v1 empirical log (where 18 subagent
runs established what works reliably on this codebase and Windows environment). Lesson 12
governs parallel Antigravity handoffs. Add new Gemini-specific lessons as `A1–A4` progress.

1. **No unsupervised bulk file-rewrite scripts (all models, especially `flash_lite`):**
   Do not let a subagent author an ad-hoc script that rewrites many files. Either keep bulk
   rewrites on Neon or provide the exact verified script with dry-run counts and assertions
   that every rewritten file is non-empty and within expected length bounds. *(Seeded from upstream M11.66, where a faulty PowerShell regex call emptied 37 files.)*
2. **State the *reason* behind editing-tool rules (`flash` / all models):**
   Bare prohibitions ("use Edit/Write only") are occasionally bypassed. Explain *why* (Windows
   PowerShell quoting/heredoc failures and LF/CRLF line-ending drift), and always inspect
   `git diff` on Neon. *(Seeded from upstream M11.67.)*
3. **Structure read-only surveys as numbered checklists (`flash` / `research`):**
   Ask for concrete facts with `file:line` references in numbered sections, state how Neon
   will use the inventory, and ask for facts rather than speculative opinions. *(Seeded from upstream GUI inventory.)*
4. **Include an explicit stop-on-unexpected rule in every write brief (all models):**
   Always include: *"If something unexpected happens to files or unrelated tests, stop and
   report rather than improvising a restore or workaround."* *(Seeded from upstream M11.66.)*
5. **Give test-migration briefs an explicit old→new API map (`flash`):**
   List every changed API call, intentional behavior change, and the "never weaken" rule;
   require the subagent to report every replaced assertion. *(Seeded from upstream M11.70.)*
6. **Give GUI panel briefs an exact layout and a finished reference widget (`flash`):**
   Keep layout/UX decisions on Neon; supply exact titles, field order, `gui-conventions.md`
   rules, and a reference panel to mirror. Inspect an offscreen render during Neon review.
   *(Seeded from upstream M11.72.)*
7. **Have documentation subagents verify against the running program (`flash`):**
   Pair doc updates with a small script that prints live widget/tool outputs and instructs
   the subagent to report any discrepancy against specs; this doubles as an acceptance audit.
   *(Seeded from upstream M11.79 & M11.85.)*
8. **Keep `flash_lite` strictly to small additive tasks with complete specs (`flash_lite`):**
   `flash_lite` excels when given exact signatures/code, exact insertion points, and an
   explicit test list across 1–3 files. Anything requiring cross-file refactoring or design
   judgment belongs on `flash` or Neon. *(Seeded from upstream M11.83.)*
9. **Warn parallel subagents about in-flight failures outside their ownership (all models):**
   When Neon or sibling subagents are editing concurrently, list which tests/files may be
   temporarily red and tell the subagent to report rather than chase them. Neon runs the
   full `.\scripts\check.ps1` once all wave handoffs merge. *(Seeded from upstream M11.80/M11.82.)*
10. **Allow checked exact-match scripts for repetitive edits in one large file (`flash`):**
    For many exact replacements inside one large file, allow a scratch Python script that
    asserts each target matches exactly once and writes only the named file. *(Seeded from upstream M11.85.)*
11. **Pair structural/markup refactoring with an automated invariant checker (`flash`):**
    Give a small verification script checking preserved text/schema invariants and instruct
    *"fix your output, never weaken the checker"*. *(Seeded from upstream session-page pass.)*
12. **Lock contracts before parallel waves and enforce disjoint ownership (DAG handoffs):**
    Neon must land shared dataclasses, protocols, and tool schemas in Wave 0/1 *before*
    launching parallel `flash`/`flash_lite` subagents. Every parallel subagent must receive
    an explicit owned-file list (or run in `Workspace="share"`/`"branch"` if touching shared
    config) and a clean handoff artifact specification.

---

## 5. Entries (Gemini Agentic Development)

*(Upstream Claude v1 baseline: 18 logged tasks across M11.66–M11.87 preserved in git history
prior to the agentic fork. New Gemini runs start below.)*

| Date | Model | Subagent Type | Task & Tier | Task Archetype | Outcome | Brief Adherence | Calibration | Review Notes, Performance & Lessons |
|---|---|---|---|---|---|---|---|---|
| 2026-12-14 | Gemini Flash (`flash`) | `self` | `S01-06` `[B]` (M3 `model/cases.py` + `tests/unit/test_m3_cases.py`) | Well-specified module + headless unit tests | accepted after fixes | kept | keep | Clean dimensional arithmetic, config overlays, template I/O, and 46 passing tests. Neon added 1 minor fix for dict-form `span` expectation recursion in `_recipe_values`. |
| 2026-12-14 | Gemini Flash (`flash`) | `self` | `S01-07` `[B]` (M6 `post/measurements.py` + `tests/unit/test_m6_measurements_and_criteria.py`) | Well-specified module + headless unit tests | accepted | kept | keep | Complete F22/F26 measurements, provenance, pre-rounding comparisons, margin signs, and legacy schema-1 fallback; 78 M6+results tests passed with zero fixes needed. |
| 2026-12-14 | Gemini Flash (`flash`) | `self` | `S01-08` `[B]` (M7 `gui/engineering_tools.py` + `tests/gui/test_m7_desktop_workflows.py`) | PySide6 GUI panel/dock from exact layout | accepted after fixes | kept | keep | Clean 5-tab Engineering dock, live status badges, `Document.edit`/`SceneView.highlight` compliance, zero Matplotlib/gmsh leaks, T09 SI/degC parity. Neon added `"directed_heat"` to `_POWER_QUANTITIES` and wired `attach_engineering` in `gui/app.py`. |
| 2026-12-14 | Gemini Flash (`flash`) | `self` | `S01-09` `[B]` (CR-05 `gui/engineering_tools.py` + `tests/gui/test_m7_desktop_workflows.py`) | PySide6 GUI panel/dock from exact layout | accepted | kept | keep | Added 9 modal `QDialog` forms, 10 visible authoring buttons across Tabs 1–4, review scope display, and 6 real widget-driven `qtbot.mouseClick` workflow tests covering all CR-05 items. Zero fixes needed under Neon review; 12/12 GUI + layer/spelling tests pass. |
| 2026-12-15 | Gemini Flash (`flash`) | `self` | `S02-11` `[B]` (CR-08–CR-10 deterministic regression suite `tests/spec02/test_s7_cr08_cr10.py`) | Well-specified headless regression tests against locked contracts | accepted | kept | keep | Authored 15 deterministic tests covering CR-08 (pre-execution guard, `allow_reduced`, end-to-end two-scenario E06 bracketing within 27-solve grant), CR-09 (disjoint, overlapping, expired, exhausted, and mid-search invalidation checks), and CR-10 (cumulative supplemental vs replacement accounting within 40-solve allowance). Zero edits outside owned file, `ruff` clean, 15/15 passed; accepted without correction under full primary review. |

### Routing summary for Specification 02 (evidence: S02-01 to S02-06)

| Task type | Routed to | Outcome | Guidance |
|---|---|---|---|
| Read-only survey with numbered questions | Sonnet · Explore | 1/1 accepted without correction | Delegate |
| Isolated GUI widget against a locked contract | Sonnet | 1/1 accepted with 3 minor corrections, 2 caused by the brief | Delegate. State boolean semantics and list order in the contract; verify test counts |
| Independent numerical reference with a sealed reading list | Sonnet | 1/1 accepted without correction | Delegate. A cheap, strong check against shared mistakes |
| Blind evaluator (prepare, seal, run, score) | Sonnet | 2/2 accepted; both found real defects | Delegate; it must be separate from the implementer |
| Owner documentation with a source-verified label list | Sonnet | 1/1 accepted; its gap list drove 6 UI fixes | Delegate, and ask for unsupported expectations |
| Authority, state, concurrency, solver integration, replay, qualification | Primary | — | Retain. All defects found in these areas (thread identity, undo detection, the Windows replace race, the ledger caching refusals, template materialization) needed cross-module context |

Not measured: subagent monetary cost (unavailable in this environment). Sample sizes are too
small to rank models. Primary-agent lesson: write files with an explicit UTF-8 encoding. A
default cp1252 write truncated this log once on Windows, and it was restored from `ff952ca`.
