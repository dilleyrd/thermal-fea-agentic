# ThermalFEA — current handoff

Start with [PROJECT_DIRECTION.md](../PROJECT_DIRECTION.md), [2C architectural decisions](DECISIONS-2C.md) and [AGENTS.md](../AGENTS.md). Work only on the owner's latest request. If no increment is assigned, there is no standing implementation queue.

---

## 1. Current baseline (`workbench-web`)

- **Active branch:** `workbench-web`
- **Last code increment:** **2C.0.2** (local commit on `workbench-web` titled "Workbench 2C.0.2: …"; not pushed). Previous pushed code commit: `389dc80` (2C.0.1) on top of **2C.0** `c381263`; documentation handoff `214b2b6`.
- **Completed Workbench increments:**
  - **1 / 1.1 / WB-05:** Read-only browser Workbench (`workbench-snapshot/1`), 3-pane UI, SVG viewport, Explorer/Inspector, honest `checks.overall_recommendation()` verdicts.
  - **2A / WB-06..WB-10:** Conversational Guided demo (now frozen per AD-15), immutable per-message calculation evidence, asymmetric top-edge implicit zero-flux distinction.
  - **2B / 2B.1 / 2B.2 / WB-11..WB-17:** Optional read-only `Live · OpenRouter` conversation path on the two built-in sample walls (`wall`, `wall_asymmetric`), safe Markdown tables, configurable per-question limits, grouped Activity, calculation-basis attribution, UTF-8 largest-remainder input context breakdown, offline `--live-fixture` stand-in transport.
  - **2C.0 (`c381263`):** 7-tab observational **Agent Inspector** (`Overview`, `Execution`, `Context`, `Tools`, `Usage`, `Profiles & settings`, `Export`), persistent versioned **Agent Profiles** (`workbench_profiles.py`, never auto-selected/auto-activated), explicit model switching (**Apply & continue** default vs. **Clear & apply**), independent **Clear conversation**, deterministic history projection (`full` default, `recent`, `current_only`) with pre-send capacity checks, ordered **multi-object references**, one server-owned monotonic event stream (`workbench-event/1`) polled via `POST /api/live/events` with WB-18 interrupted accounting, **AD-01** owner-managed advisory billing (no mandatory local USD cap or `GET /api/v1/key` prerequisite on Workbench), and canonical **`thermalfea-investigation/1`** JSON & Markdown exports (`workbench_export.py`).
  - **2C.0.1 (`389dc80`):** Closed four independent review findings:
    - **WB-19:** Unsaved edits to a saved profile block `Review & apply…` until saved (or copied to ad hoc); review modal displays revision, short fingerprint, and all 12 settings; `POST /api/live/profiles/apply` atomically enforces `expected_profile_revision`, `expected_settings_fingerprint`, `expected_active_version`, and `conversation_id` without state loss on failure.
    - **WB-20:** Unified `buildConversationResetPatch()` / `applyConversationReset()` clears messages, unsent composer draft, reference chips, legacy attachment, calculations, Activity, live event buffers, Context preview, and Export preview consistently across Clear, Clear & apply, Revoke, and sample switch; `isAsyncConversationResultCurrent()` guards all async callbacks against stale conversation epochs.
    - **WB-21:** Preserves `requested_model` separately from `provider_reported_model` (`None` when omitted/blank/malformed) and classifies `model_identity_status` (`exact_match`, `accepted_canonical_variant`, `mismatch`, `unreported`) across adapter, controller, trace, Inspector Usage tab, and JSON/Markdown exports; confirmed mismatches halt immediately with zero retry.
    - **WB-22:** Extended `validate_investigation_export()` with 18 defensive cross-record consistency checks (reconciling questions, monotonic events, single status-compatible terminal events, cutoffs, `export.complete`, invocations, context indexes, attempts, exact evidence ownership, profile fingerprints, `usage` rollups/coverage distinguishing `None` vs. `0`, and `availability[]` disclosures) while keeping legitimately incomplete exports valid.
  - **2C.0.2 (local commit):** Four bounded corrections.
    - **WB-23 history truth:** `project_history()` is the single effective policy (`workbench-history/2`) for preview, wire and record; `prior_tool_payloads.effective` is always `false` (raw tool messages from earlier questions were never replayed; the old flag only changed labels). `retain_prior_tool_payloads=true` is rejected (`unsupported_setting`, field-specific) on create/update/rename/duplicate/apply; stored `true` revisions stay readable, annotated with a computed `support` block, and are corrected only by deliberate edit or clone. Legacy records keep "effective not recorded".
    - **WB-24 navigation:** `inspector.js` keeps per-question browser view state (`conversation|request` key: selection, anchor row/offset, Follow latest, newer count) in a module map reset by `applyConversationReset()`/authorize; selection/Prev/Next/arrow keys/recovery jumps/follow are narrow DOM patches (`wireExecutionNavigation`, `patchExecutionSelection`); full re-renders capture and restore list anchor, body scroll and focus (`preventScroll`). Pure helpers in `exec_nav.js`.
    - **WB-25 intent:** `workbench_intent.py` parses a trailing `[[thermalfea-intent: answer|clarification]]` line requested by system-prompt rule 8 (instruction version `workbench-wall-system/2c02`, new SHA), strips it into `intent_signal`, else applies a conservative inference (`intent_inference.rule`, `approximate: true`). Records add `intent`, `intent_basis`, `next_action`, `intent_signal`, `intent_inference`, `intent_consistency`, `evidence_generated` to the response, trace, terminal event and export; legacy `status`/`clarification` remain derived. Non-normal terminations are always `unknown`/`not_evaluated`. Validator checks the new fields only when present.
    - **WB-26 math:** `math.js` (restricted KaTeX wrapper, lazily loaded from `vendor/katex/`, MIT, 0.19.1, ~0.9 MB incl. 20 WOFF2 fonts) + `markdown.js` (code first, then display/inline math, presentation cache keyed by renderer generation). Server serves `.mjs` and fonts with explicit MIME types. Original text disclosure in chat bubbles.
    - **Closeout verification (Claude Opus 5.5, after the Gemini hand-over):** Real headless-Chrome pass driven over the DevTools protocol (Node 24 built-in WebSocket, no new dependency; driver scripts kept outside the repo). Measured at 1366×768: clicking #10 → #11 kept row #11 at 473.5 px and list `scrollTop` at 360 (Δ 0). Prev/Next, ↑/↓/Home/End, the recovery jump, tab return, Expand/Dock, 1920×1080, the gap trace, Follow pause/resume and controlled appends all behaved as specified (40 of 41 scripted checks; the remaining one is a recorded limit below). All 39 Astra equations and the Q6 22 mm derivation typeset in the conversation pane. The two text diagrams stay aligned, and a 2,968 px formula scrolls inside its own block. No remote requests were made. An end-to-end fixture run with a response held pending, then a sample switch, left no stale state, and its export validated. Two fixes were made at closeout. (1) Focus restore after a question switch could land on the *same seq* in the other question's list; focus is now keyed by `conversation|request`. (2) In single-column Inspector layouts the event list is capped at `min(460px, 38vh)`, so the selected-event details header (Prev/Next, ordinal) stays on screen with the list at 1366×768.

---

## 2. Workbench architecture map (principal files)

### Backend (`src/thermalfea/study/`)
- [workbench.py](../src/thermalfea/study/workbench.py): `build_workbench_snapshot()` (`meta.physical_digest` via `record.physical_digest()`), `create_workbench_server()` (loopback `Host`, same-origin `Origin`/`Sec-Fetch-Site`, `X-ThermalFEA-Token`, JSON/size guards on all `/api/live/*` routes, `profile_store_path` injection).
- [workbench_live.py](../src/thermalfea/study/workbench_live.py): `LiveWorkbenchController` (`authorize`, `revoke`, `apply_profile`, `clear_conversation`, `ask`, `stop`, `get_events`, `preview_context`, `export_investigation`), re-exports fixture helpers.
- [workbench_profiles.py](../src/thermalfea/study/workbench_profiles.py): Atomic `ProfileStore` (default `%APPDATA%\ThermalFEA\workbench-profiles.json` or `$XDG_CONFIG_HOME/thermalfea/workbench-profiles.json`), strict 12-setting schema validation rejecting secrets/URLs/authority flags, optimistic revision conflict checks, detached snapshot tracking.
- [workbench_events.py](../src/thermalfea/study/workbench_events.py): `UsageLedger` (isolated `real` vs. `simulated` + WB-18 interrupted/unobserved counters), `QuestionRecord` (monotonic `workbench-event/1` emitter enforcing single terminal event), `ConversationState`, `validate_references()`, `project_history()`, `check_context_capacity()`.
- [workbench_analytical.py](../src/thermalfea/study/workbench_analytical.py): Read-only analytical 1D series conduction (`extract_wall_model`, `compute_1d_conduction`, `build_evidence_record`), two allowed tools (`inspect_wall`, `compare_joint`), and `build_tool_catalog_snapshot()` (`workbench-tools/1`).
- [workbench_trace.py](../src/thermalfea/study/workbench_trace.py): `make_event_envelope()`, UTF-8 largest-remainder `estimate_input_context()`, `build_sanitized_tool_attempt()`, `link_rejections_and_recoveries()`, `summarize_question_trace()`.
- [workbench_export.py](../src/thermalfea/study/workbench_export.py): `build_investigation_export()`, `validate_investigation_export()`, `render_investigation_markdown()` (`thermalfea-investigation/1`, 15 top-level sections).
- [workbench_intent.py](../src/thermalfea/study/workbench_intent.py): WB-25 intent marker rule, strict trailing-signal parser and conservative fallback.
- [workbench_fixture.py](../src/thermalfea/study/workbench_fixture.py): Offline stand-in `--live-fixture` config and synthetic transport (keep replay logic strictly here; never teach live system prompts sample answers).
- [openrouter_adapter.py](../src/thermalfea/study/openrouter_adapter.py): `validate_concrete_model_id()`, `parse_reported_model_id()`, `classify_model_identity()`, `load_openrouter_config()`, `chat_completion()` (injectable `HttpTransport`, preserves `reasoning_details` only inside active tool loops).

### Frontend (`web/workbench/` — zero-dependency native HTML/CSS/ES modules/SVG)
- [index.html](../web/workbench/index.html) & [styles.css](../web/workbench/styles.css): 3-pane layout, responsive breakpoints (`1242×698` single-row 52 px header; `≤ 1120 px` full-screen `100vw` Inspector sheet), multi-reference chip bar.
- [state.js](../web/workbench/state.js): Reactive store, formatting helpers, plus pure unit-tested WB-19 (`canonicalizeProfileSettings`, `hasUnsavedProfileChanges`, `buildReviewApplyPlan`, `buildApplyRequestPayload`) and WB-20 (`buildConversationResetPatch`, `isAsyncConversationResultCurrent`) helpers.
- [inspector.js](../web/workbench/inspector.js): 7-tab `renderAgentInspector()` strictly driven by typed server records (never parses assistant prose — C18).
- [panels.js](../web/workbench/panels.js), [viewport.js](../web/workbench/viewport.js), [markdown.js](../web/workbench/markdown.js), [assistant_demo.js](../web/workbench/assistant_demo.js), [app.js](../web/workbench/app.js): Explorer/Object Inspector, SVG diagram, safe allowlisted Markdown renderer, frozen Guided demo, and event/polling/modal orchestration.

### Tests & golden exports (`tests/spec02/`)
- [test_workbench_2c02.py](../tests/spec02/test_workbench_2c02.py) & [test_workbench_2c02.mjs](../tests/spec02/test_workbench_2c02.mjs): 2C.0.2 offline regressions (wire spy for history, legacy `true` profile recovery, four Q7 clarification replays incl. calculation-then-clarification, controls, malformed signals, termination precedence, local KaTeX assets/MIME; navigation helpers, Execution render, math/literal rendering with the vendored renderer). Run both explicitly.
- [test_workbench_2c0.py](../tests/spec02/test_workbench_2c0.py): C01–C17 offline acceptance tests (16 tests).
- [test_workbench_2c01.py](../tests/spec02/test_workbench_2c01.py): WB-19–WB-22 offline regression tests (12 tests).
- [test_workbench_live.py](../tests/spec02/test_workbench_live.py): 2B–2B.2 live-path, guard, reasoning, observability, and recovery tests (35 tests).
- [test_workbench_export.py](../tests/spec02/test_workbench_export.py): Snapshot export & Increment 1/1.1/WB-05 tests (25 tests).
- [test_workbench_demo.mjs](../tests/spec02/test_workbench_demo.mjs): Dependency-free Node tests for Guided demo, Markdown, C18, WB-19, WB-20, WB-21 (19 tests).
- [tests/spec02/golden/investigation_recovery.json](../tests/spec02/golden/investigation_recovery.json) & [.md](../tests/spec02/golden/investigation_recovery.md): Validated synthetic recovery exports.

---

## 3. Critical invariants, verification commands & gotchas

### Commands (Windows PowerShell)
```powershell
# Lint
.\.venv\Scripts\ruff.exe check .

# JS syntax + Node tests (19 + 9 tests)
Get-ChildItem web/workbench/*.js | ForEach-Object { node --check $_.FullName }; node --test tests/spec02/test_workbench_demo.mjs; node --test tests/spec02/test_workbench_2c02.mjs

# Focused Workbench + layer tests (115 tests incl. 26 in test_workbench_2c02.py)
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="Agg"; $env:OMP_NUM_THREADS="1"
.\.venv\Scripts\python.exe -m pytest tests/spec02/test_workbench_2c02.py tests/spec02/test_workbench_2c01.py tests/spec02/test_workbench_2c0.py tests/spec02/test_workbench_live.py tests/spec02/test_workbench_export.py tests/unit/test_layers.py -p no:faulthandler -p no:cacheprovider -q

# Full repository offscreen suite (3,369 passed at 2C.0.2; ~6 min)
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="Agg"; $env:OMP_NUM_THREADS="1"
.\.venv\Scripts\python.exe -m pytest -p no:faulthandler -p no:cacheprovider -q

# Launch offline fixture locally for browser testing (isolate APPDATA to protect owner profiles)
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture
```

### Non-obvious gotchas to keep in mind
- **`gmsh.dll` on Windows:** Importing `gmsh` fails with `WinError 1114` inside restricted OS sandboxes; run pytest/server commands in standard host execution with the offscreen env vars above.
- **Profile store isolation:** Always redirect `APPDATA`/`XDG_CONFIG_HOME` or pass `profile_store_path` in tests and browser test launches so `%APPDATA%\ThermalFEA\workbench-profiles.json` is never modified.
- **Preserved physics & recovery golden numbers:**
  - Reference wall baseline: `333.33 W`, `33.33 K` joint drop, `R_total = 0.300 K/W`.
  - Doubled `HotSlab` (`20 mm`, agent-derived): `250.00 W`, **`25.00 K`** joint drop (`R_total = 0.400 K/W`).
  - Equivalent `h = 500` tool trial (`10 mm + 10 mm`): `250.00 W`, **`50.00 K`** joint drop (`R_total = 0.400 K/W`).
  - Recovery fixture Q3: `3` invocations, `4` tool attempts (`1` rejected `joint_id="r6"` corrected in call #2), `1,488 + 2,305 + 3,352 = 7,145` input, `1,290` completion (`487` reasoning / `803` non-reasoning), `$0.0058`.
  - Asymmetric wall (`450 K → 290 K`, `15 + 25 mm`): `53.33 W`, `22.22 K` joint drop, explicit bottom adiabatic vs. unassigned top edge (`implicit q = 0`).
- **Live inference boundary:** All automated tests and browser passes are strictly offline (synthetic transports + `--live-fixture`). Never contact OpenRouter, validate real keys, or spend funds without explicit owner authorization for that specific purpose and amount.
- **Owner-operated live status:** Real live OpenRouter inference under 2C.0/2C.0.1/2C.0.2 has not yet been run by coding agents; treat synthetic pass results as offline verification only. Whether real providers emit the WB-25 intent marker is unverified; unmarked replies fall back to the approximate inference.
- **Browser checks with injected data:** 2C.0.2 uses a local, **never-committed** harness (`web/workbench/zz_harness_2c02.html/.js` + `zz_harness_replay_2c02.json`, listed in `.git/info/exclude`). Open `http://127.0.0.1:<port>/zz_harness_2c02.html` on a `--live-fixture` server. Its on-page buttons (Setup, Start running, Append, Measure, Math report) inject synthetic traces and replies into the store and print measurements. For scripted measurement, drive headless Chrome over the DevTools protocol (`--remote-debugging-port`, temporary `--user-data-dir`) from a script outside the repo. Delete the harness files when no longer needed; recreate them rather than committing them.

---

## 4. Backlog & parked items (do NOT start without an explicit request)

- **Increment 2C.1+ (next planned Workbench phase when requested):** General authorized sources beyond the two built-in sample walls, additional engineering tools, proposals/approvals, and FEM solver integration.
- **`GmshSession` process-wide concurrency:** Before adding concurrent mutations or FEM solver runs to the browser server, design serialization of `GmshSession` across HTTP threads, background jobs, and any concurrent desktop process.
- **Minor UI/tooling polish (non-blocking):** `Insulated edge 1` / `2` slightly elide in Model Explorer at `248 px` (`1366×768`); docked Inspector overlays the right half of `#canvas` at `1920×1080` (use `Expand`/`Dock`/`Escape`); `export.git_sha` is reported as `unavailable` (disclosed in `availability[]`) when `git` is unreachable from subprocesses; Chrome DevTools emits benign form `id`/`autocomplete` info notices.
- **2C.0.2 known limits (non-blocking):** The live-fixture header overflows the page by about 8 px at 1000 px width (pre-existing header pills). A window resize keeps the list's top anchor row but can leave the selected row just below a shrunken list. Unmarked-reply inference is approximate: a polite "please confirm/provide…" inside a finished answer reads as a clarification, and conflicting markers fall back to inference (recorded as `conflicting`). `\[ … \]` in the middle of a line stays literal source; display math must start its own line. Box-drawing diagrams show small vertical gaps from line height.
- **Features on hold:** Enclosure radiation (M9) and phase change (M10.2).

---

## 5. Desktop & Spec 02 historical baseline (preserved)

The earlier desktop/Spec 02 branch was `spec02-agentic` at `ccd55d9` (Windows build at `cfbff64`, 3,265 passing tests; [readiness report](qualification/readiness-report-rev2.md)). The retired set-3 live score (9/12 vs. 11/12) is preserved as historical context and does not gate portfolio work.

To trace the desktop path:
1. [Desktop study controller](../src/thermalfea/gui/study_tools.py) connects the study and assistant.
2. [Orchestrator](../src/thermalfea/agent/orchestrator.py) sends context and available tools to [providers](../src/thermalfea/agent/providers.py).
3. [Tool registry](../src/thermalfea/study/tools.py), [analyst actions](../src/thermalfea/study/analyst.py) and [authority checks](../src/thermalfea/study/authority.py) keep approval separate from the model.
4. [Solve jobs](../src/thermalfea/study/jobs.py) run finite-element solves.

See [Workbench 2B / 2C.0 Owner Guide](workbench-2b-guide.md) for user-facing launch steps and walkthroughs. The [previous handoff](CONTINUE-spec02.md) is a historical snapshot.
