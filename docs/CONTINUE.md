# ThermalFEA — current handoff

Start with [PROJECT_DIRECTION.md](../PROJECT_DIRECTION.md), [2C architectural decisions](DECISIONS-2C.md) and [AGENTS.md](../AGENTS.md). Work only on the owner's latest request. If no increment is assigned, there is no standing implementation queue.


**3C is accepted.** The owner accepted the corrected 3C, the full 2D Workbench, at `99f45fa` on December 23, 2026. It is pushed: `origin/workbench-web` was at `99f45fa` when 3D started. Its decisions are AD-42 to AD-54, its contracts are in [3c/architecture.md](3c/architecture.md), and [3c/coverage.csv](3c/coverage.csv) is the capability trace.

**3D passed the owner's review.** The corrected 3D, the visual design of the Workbench (AD-55 to AD-62), passed the owner's UI review at `97b329d` on December 24, 2026, and is pushed there. The application stays two-dimensional; 3D is the name of the increment. [3d/acceptance.md](3d/acceptance.md) maps its requirements.

**3E is pushed; the owner has not recorded an acceptance.** 3E is live assistance for a drilled thermal joint (AD-63 to AD-70). On the owner's request it was pushed at `47232b2` on December 24, 2026. Its live evaluation with `openai/gpt-6-luna` cost USD 0.03683. State, proof and finding log: [3e/acceptance.md](3e/acceptance.md).

**3F is accepted.** The owner accepted the corrected 3F at `ae9180c` on December 26, 2026, and it is pushed there. 3F is engineering context and revision clarity (AD-71 to AD-77): pushed first at `7d78412`, tested code `eee69d1`, live evaluation USD 0.02099 with `openai/gpt-6-luna`. State and proof: [3f/acceptance.md](3f/acceptance.md). The acceptance covers two later parts:

- The correction of the three findings of an independent review (AD-78 to AD-80), tested code `8c6deaf`, pushed at `8bf6e89` on December 26, 2026: [3f/correction.md](3f/correction.md).
- Saved comparisons (AD-81), tested code `03c5ddb`, pushed at `ae9180c` on December 26, 2026: [3f/correction.md](3f/correction.md#saved-comparisons).

**Awaiting the owner's decision: 3G, the power electronics cooling investigation** (AD-82 to AD-86). Limits for each component, named design cases against a reference, one color scale, and an engineering summary. Its commits after `ae9180c` are local: list them with `git log --oneline ae9180c..HEAD`, and compare with `git ls-remote origin workbench-web` before you say what is pushed. The owner authorized a live evaluation for 3G only (at most USD 10.00): it cost USD 0.02831. State and proof: [3g/acceptance.md](3g/acceptance.md); what existed before: [3g/capabilities.md](3g/capabilities.md).

Acceptance and push are separate facts. The owner accepts an increment; a push only copies commits. Record each with its commit.

---

## 1. Current baseline (`workbench-web`)

- **Active branch:** `workbench-web`
- **Pushed baseline:** `99f45fa9464593486401ad1ea2a95a9ce17d6597` (**3C with its correction**, accepted December 23, 2026: 3C is `8d29297`, the correction `1b3a529`, `1371184` (tested code) and `99f45fa` (verdicts)). Before it **3B correction B1** (`c37c429`, `0127abb`), pushed with 3C. Before it `a1d83c2` (**3B**: `96d0e69` native operations, `6a619a7` scoped assistant, `05985bf` browser, `428ac67` permission and reasons, `a1d83c2` guide). Before it `07bbeeb` (**3A.2 R1**: `41fe695` one evidence verdict, `07bbeeb` guide and handoff). Before it `3b99311` (**3A.2**): `92ddef0` service and comparison, `3b6b25f` five-stage shell and launcher, `7dbb54e` guide and decisions, `3b99311` refused study switch. Before it `b669220` (3A.1 accepted): `ca41e32` and `b669220` second review. Before it `1f40caa` (3A.1 corrective pass): `83078bf` verified evidence, ordered writes, profile-bound consent; `5829d71` editor keeps the latest draft; `1f40caa` guide, decisions and handoff. Before it `3bcf131` (**3A.1**): `707e931` writer lock and revision-bound runs, `a6c44de` serialized ownership, exact review and scoped assistant, `6f0453a` editor freshness, consent and edges, `3bcf131` guide, decisions and handoff. Before it `4417199` (**3A**): `70ad67e` writable study service, save recovery and native proof; `f1b3b74` proposal-only assistant source and study routes; `e9b7761` browser study editor; `aea4ab7` guide, decisions and handoff; `4417199` whitespace. Before it `553a819` (**2C.2A.2** and its code-literal intent follow-up): `a50442b`, `14c37aa`, `8b03e3f`, `cb2040a`, `dca308a`, `23d74d7`, `1b0928e`, `553a819`. Before it `0234ad0` (**2C.2A.1**): `d4b7155` server, `e774f7a` Investigations UI, `d83ebf2` docs, `0234ad0` test-file encoding repair. Before it `69d7f7f` (**2C.2A**): `7fa2690` guard and catalog traces, `10255ab` lookup guidance and geometry stages, `c2b2c69` request records and original replies, `5e83cc1` context controls, `69d7f7f` browser checks and docs. Before it `d84273a` (2C.1): `637f58d` 2C.0.4 closeout (WB-35 to WB-41), `879e8b9` + `b67a994` parity characterization, `a888970` ask() decomposition and registry, `e03b457` inspection index and tools, `c7b7c0b` sharing, `25713fc` label fix, `d84273a` docs. Before it `a6683ab` (2C.0.4), `9989dec` (2C.0.3), `e3b7287` (2C.0.2), `389dc80` (2C.0.1), `c381263` (2C.0).
- **Test counts.** Full suite at 2C.2A.2: 3,613 passed; at 3A: 3,646 passed; at 3A.1: 3,662 passed; at the corrective pass: 3,670 passed; at the second review: 3,670 passed; at 3A.2: 3,680 passed; at R1: 3,681 passed; at 3B: 3,696 passed; at B1: 3,699 passed; at the 3C correction: 4,137 passed; at 3D: 4,168 passed; at the 3D correction: 4,193 passed; at 3E: 4,258 passed; at 3F: 4,319 passed; at the 3F correction: 4,341 passed; at the saved comparisons: 4,347 passed; at 3G: 4,364 passed. `test_a3_second_process_writer_cannot_open` failed once at 3B without a kept traceback and has not recurred: if it does, keep the complete output before changing anything. Check the remote with `git ls-remote origin workbench-web`.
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
  - **2C.0.2 (pushed, `e3b7287`):** Four bounded corrections.
    - **WB-23 history truth:** `project_history()` is the single effective policy (`workbench-history/2`) for preview, wire and record; `prior_tool_payloads.effective` is always `false` (raw tool messages from earlier questions were never replayed; the old flag only changed labels). `retain_prior_tool_payloads=true` is rejected (`unsupported_setting`, field-specific) on create/update/rename/duplicate/apply; stored `true` revisions stay readable, annotated with a computed `support` block, and are corrected only by deliberate edit or clone. Legacy records keep "effective not recorded".
    - **WB-24 navigation:** `inspector.js` keeps per-question browser view state (`conversation|request` key: selection, anchor row/offset, Follow latest, newer count) in a module map reset by `applyConversationReset()`/authorize; selection/Prev/Next/arrow keys/recovery jumps/follow are narrow DOM patches (`wireExecutionNavigation`, `patchExecutionSelection`); full re-renders capture and restore list anchor, body scroll and focus (`preventScroll`). Pure helpers in `exec_nav.js`.
    - **WB-25 intent:** `workbench_intent.py` parses a trailing `[[thermalfea-intent: answer|clarification]]` line requested by system-prompt rule 8 (instruction version `workbench-wall-system/2c02`, new SHA), strips it into `intent_signal`, else applies a conservative inference (`intent_inference.rule`, `approximate: true`). Records add `intent`, `intent_basis`, `next_action`, `intent_signal`, `intent_inference`, `intent_consistency`, `evidence_generated` to the response, trace, terminal event and export; legacy `status`/`clarification` remain derived. Non-normal terminations are always `unknown`/`not_evaluated`. Validator checks the new fields only when present.
    - **WB-26 math:** `math.js` (restricted KaTeX wrapper, lazily loaded from `vendor/katex/`, MIT, 0.19.1, ~0.9 MB incl. 20 WOFF2 fonts) + `markdown.js` (code first, then display/inline math, presentation cache keyed by renderer generation). Server serves `.mjs` and fonts with explicit MIME types. Original text disclosure in chat bubbles.
    - **Closeout verification (Claude Opus 5.5, after the Gemini hand-over):** Real headless-Chrome pass driven over the DevTools protocol (Node 24 built-in WebSocket, no new dependency; driver scripts kept outside the repo). Measured at 1366×768: clicking #10 → #11 kept row #11 at 473.5 px and list `scrollTop` at 360 (Δ 0). Prev/Next, ↑/↓/Home/End, the recovery jump, tab return, Expand/Dock, 1920×1080, the gap trace, Follow pause/resume and controlled appends all behaved as specified (40 of 41 scripted checks; the remaining one is a recorded limit below). All 39 Astra equations and the Q6 22 mm derivation typeset in the conversation pane. The two text diagrams stay aligned, and a 2,968 px formula scrolls inside its own block. No remote requests were made. An end-to-end fixture run with a response held pending, then a sample switch, left no stale state, and its export validated. Two fixes were made at closeout. (1) Focus restore after a question switch could land on the *same seq* in the other question's list; focus is now keyed by `conversation|request`. (2) In single-column Inspector layouts the event list is capped at `min(460px, 38vh)`, so the selected-event details header (Prev/Next, ordinal) stays on screen with the list at 1366×768.
  - **2C.0.3 (pushed, `9989dec`):** Automated Investigation Runner plus five corrections.
    - **WB-27:** A final reply with no visible text after the intent marker is separated (marker-only, whitespace, none) finalizes as `error` (or `partial` when calculations exist) with termination/`error_code` `empty_reply`, intent `not_evaluated`, one terminal event, usage and evidence kept, no retry and no history exchange. The validator rejects new completed records with blank `response_text`.
    - **WB-28:** [live_poll.js](../web/workbench/live_poll.js) `createPollManager()` scopes cursor, state token and timer to an owner (conversation, request, scope, generation; batch and slot for the runner). Every async continuation re-checks ownership before any state write or timer change, so a delayed Q1 reply cannot cancel Q2's timer or overwrite its cursor.
    - **WB-29:** Static serving uses resolved `Path.is_relative_to` containment. Runner artifacts live under a separate output root, and only server-issued run IDs are resolved.
    - **WB-30:** `/api/live/events` returns `state_token`; a matching `since_token` gets a small `unchanged` reply. Late accounting with the same `last_seq` changes the token. Trace and usage are applied in one store update, and unchanged replies cause no render. Measured on a 12-event trace: an idle poll went from 30,925 to 235 bytes and from 2 to 0 whole-app renders. The running elapsed time enters the token in whole seconds, so an idle running question is re-sent at most once a second.
    - **WB-31:** [tests/browser/workbench_smoke.mjs](../tests/browser/workbench_smoke.mjs) is a committed headless-Chrome smoke test with no new dependency (Node built-in `fetch`/`WebSocket`, DevTools protocol). It launches [tests/browser/serve_fixture.py](../tests/browser/serve_fixture.py) (offline fixture, temporary data, free port, this checkout's `src/`) and covers #10 → #11 stability within 1 px, Follow latest pause/append/resume, one typeset equation and runner progress across successive questions. It reports SKIPPED when Chrome is absent (`CHROME_PATH=none` forces this).
    - **Runner:** [workbench_suites.py](../src/thermalfea/study/workbench_suites.py) (suite schema `thermalfea-prompt-suite/1`, atomic `SuiteStore` beside the profile store, immutable built-ins `historical` and `screening` in `src/thermalfea/study/suites/`). [workbench_runner.py](../src/thermalfea/study/workbench_runner.py) `RunnerService`: reviewed, fingerprinted plan → start (rechecks suite and profile fingerprints, single use) → a sequential worker `LiveWorkbenchController` sharing the server's `SharedExecution` (usage ledgers, unknown-charge advisory, `DispatchGate` reservation that pauses manual sends) → atomic staged checkpoints → `manifest.json`, `prompts.json`, `execution-summary.md` and the ZIP. [runner.js](../web/workbench/runner.js) is the Investigations dialog. Owner guide: [workbench-runner-guide.md](workbench-runner-guide.md).
  - **2C.0.3 closeout (`7aba420`):**
    - **WB-32:** checkpoints are immutable generations (`.gen/NNNN`) published by one atomic `.committed` pointer. A failed publication keeps the prior pair, and the ZIP reads committed generations only.
    - **WB-33:** the runner publishes a per-slot cancel event that `ask(cancel_event=...)` checks at registration and, under one lock, before admitting each provider call. A Stop before admission prevents the call.
    - **WB-34:** trimming only detects blank input; the authored text reaches transport, history, `prompts.json` and both exports unchanged.
  - **2C.0.4 (pushed, `a6683ab`):** Investigation Runner design (approved prototype) and editable AI agents.
    - **UI:** [runner.js](../web/workbench/runner.js) implements Configure → Review → Run → Results in an expanded dialog, plus a secondary pop-up for preview, editor, model manager, Inspector and record views.
      - Styles are scoped under `.inv` in `styles.css`.
      - The Run stage patches regions in place, and its actions sit above content that changes height, so a click never lands on a replaced or moved button.
      - The run Inspector reuses the real Execution view through `inspector.js` `renderTraceExecution()`, and stays on the question it was opened for.
    - **Server:**
      - [workbench_agents.py](../src/thermalfea/study/workbench_agents.py) provides `parse_model_input()` (ID or https openrouter.ai model page; never fetched), `AgentListStore` (list membership beside the profile store; uninitialized vs intentionally empty) and `fetch_openrouter_catalog()` (one fixed credential-free GET, bounded).
      - `RunnerService` gains `agents_*`, `catalog` (no fetcher in fixture mode, so offline) and a read-only `record` lookup by server-issued run and slot. Status adds prompts, source and run totals.
      - `create_workbench_server()` builds each built-in sample once per process, so part IDs (which references bind to) stay stable across page reloads.
  - **2C.0.4 closeout (`637f58d`, local):**
    - WB-35: record replies are bound to run, slot and view generation.
    - WB-36: Stop, record, events and download need an explicit run ID; status alone keeps latest-run recovery.
    - WB-37: answers, clarifications and incomplete are disjoint and sum to processed.
    - WB-38: invocations carry `execution_mode`, `executor` and `usage_basis`; records separate the selected profile from the simulated executor.
    - WB-39: the Git SHA is taken only from this checkout, otherwise unknown.
    - WB-40: primary hover contrast.
    - WB-41: generic dialog styles no longer reach the embedded Inspector (`:where()`), and rows have `flex: none`.
  - **2C.1 (local): general read-only inspection of imported models and studies.** Owner guide: [workbench-2c1-guide.md](workbench-2c1-guide.md).
    - **Refactor first, with proved parity.**
      - `ask()` is now admission in `workbench_live` plus `AskRun` in `workbench_ask.py`: provider turn, record, terminate, dispatch and finalize steps, with one lifecycle, cancel signal, gate and ledger, and no lock during provider I/O.
      - `workbench_tools.py` holds `ToolSpec` and a frozen `ToolCatalog`, which supplies the wire schemas, hash, dispatch and allowlist.
      - `workbench_source.py` holds the frozen `SourceContext` per load.
      - The wall tools are registry entries with the historical catalog ID.
      - The gzip golden `tests/spec02/golden/ask_parity_2c1.json.gz` was captured from the pre-refactor code and is reproduced exactly (wire, events, usage, history, exports; 333.33 W / 400 W).
    - **Facts and tools.**
      - `build_inspection_facts()` runs during snapshot creation from the typed model, built topology, geometry facts and coverage audit.
      - `InspectionIndex` is immutable per load: snapshot ID, ID scopes, projection digest, exact-ID-first resolution, ambiguity candidates, cursors bound to query, snapshot and projection.
      - The four tools are `inspect_model`, `list_objects`, `inspect_object` and `trace_connections`.
      - Local use goes through `POST /api/live/inspect` and the Object Inspector **Connections** section (`connections.js`).
    - **Sharing.**
      - `workbench_sharing.py` provides the preview, `SharingGrant` and `grant_problem()`.
      - Routes: `/api/live/share/preview|approve|decline`.
      - Imports are refused by `authorize` with `sharing_review_required`.
      - The grant is re-checked before every outbound call, including tool continuations.
      - Revoke keeps the record readable and accounts a mid-call stop.
      - A model switch requires renewal; Clear keeps the grant.
      - `data_shared` events and per-grant sent categories record what was actually transmitted.
    - **Exports** add `inspections[]`, per-question `inspection_ids` and `shared_categories`, a `sharing` section and a projection-only `source` (no file name, path or model name). The validator checks inspection references.
    - **UI.**
      - A Local review / Assistant toggle for imports, with a persistent Local only / Sharing indicator.
      - The review dialog and import start card, with examples using a real part name.
      - Inspection cards with Locate, Revoke sharing and a renewal prompt.
      - Unresolved-reference chips with explicit rebind.
      - Inspector overview of scope and what was actually sent.
    - **Examples.** `examples/workbench_2c1/make_inspection_examples.py` writes a disposable three-body heat-spreader `.tfea` and `.tfstudy` (outside the repo). `tests/browser/serve_import_mock.py` serves an import with a scripted provider double that calls the real tools (test-only).
  - **2C.2A (pushed, `69d7f7f`): experimental fidelity, reliable inspection and context control.** Owner guide: [workbench-2c2a-guide.md](workbench-2c2a-guide.md). Decision AD-17.
    - **Guard and traces.** Catalog-derived argument rules for attempts, previews and exports (invalid values never shown). The repeat guard decides per model call over in-memory typed comparison keys and feedback-separated rounds (`workbench-repeat-guard/1`); recovery attribution by target. Notices state calculations and inspections kept.
    - **Lookup and geometry.** Suggestions for case misses and shortened IDs (never bound). Pre-fragment coincidences are reconciled to final topology (`geometry_stages`, facts `workbench-inspection/2`, tools `workbench-inspect-tools/2`); uncovered segments by owner; contact sides labelled declared vs geometry-derived; transport labelled (`openrouter_https`, `offline_fixture`, `injected_test_transport`); the Runner warns on import pages.
    - **Requests and replies.** `workbench_requests.py` records each call from the adapter's exact serialized body (`on_request` hook) with a conversation `ContentStore`; `ChatTurn.original_text` keeps the reply before trimming; `/api/live/requests`; exports add `requests`, `responses`, `request_content`, `build`, `solver_execution`, `evidence_summary` and Markdown sections 9-11 (`validate_markdown_correspondence`).
    - **Context controls.** `workbench_context.py`: Object directory and Previous tool information on the profile (stored only when not default); one labelled block per question; grants record the approved policy (`sharing_policy_changed`, `review_stale`, `selection_unavailable`); `/api/live/evidence/select`.
  - **2C.2A.1 (pushed, `0234ad0`): Investigations on the loaded model or study.** Guide: [workbench-runner-guide.md](workbench-runner-guide.md#the-loaded-model-or-study-2c2a1). Only the delivery of questions changed; instructions, tools, context defaults, limits and guards are untouched.
    - **Suites.** `thermalfea-prompt-suite/1` also accepts exactly `{"kind": "loaded"}` (no path, snapshot or permission); such sets reject references. Sample suite shape and fingerprints are unchanged (`golden/builtin_suite_fingerprints_69d7f7f.json`).
    - **Plan and start.** `make_plan` resolves the browser's `snapshot_handle` through the server cache (`snapshot_entry`, `latest_import_entry`) and binds snapshot ID, projection and physical digests, revision, the inspection instruction ID and catalog, and each profile's context policy and disclosure. The file name is returned only as `sharing_review.source.local_label`, never stored in the plan. `start` requires `approve_sharing: true` and refuses a reviewed load that expired or a newer load with a different physical digest or revision.
    - **Worker.** `SnapshotCache.adopt()` gives the worker the reviewed entry under a new handle (same snapshot ID, index and inspection IDs). Each fresh conversation goes through the manual `share_preview`/`share_approve` checks (`close_conversation()` detaches the previous one). A `source_guard` runs inside `_sharing_problem_locked`, so a changed load stops the next provider call. Revocation and Stop keep their existing per-call effects.
    - **Parity.** For the same snapshot, profile, questions and scripted replies (rejection, recovery, wrong answer, history follow-up), runner provider bodies equal manual bodies exactly (`test_check2_runner_bodies_equal_manual_bodies`).
  - **2C.2A.2 (local): engineering information integrity and investigation reliability.** Guide and model-visible change table: [workbench-2c2a2-guide.md](workbench-2c2a2-guide.md). Decisions AD-18 to AD-22; WB-42 to WB-46 crosswalk in the register. Pre-change experiment baseline `0234ad0`.
    - **WB-46:** `Run.finished()` (execution ended and package complete/partial/failed) drives `terminal`, download (409 `package_pending`/`package_failed`, `-partial.zip`), retention and the run cap; `_finalize` always settles (no raw paths); `finalize_hook` test seam; runner.js keeps status polling through pending, `maxFailures`/`onError` → Refresh status.
    - **WB-42/43:** `estimate_input_context(context_block_text=…)` adds one `context_block` category (absent block: identical output); capacity checked before every follow-up call (`context_budget_exceeded`, `context_capacity_exhausted`); `previewInvalidationKey()`/`isPreviewReplyCurrent()` and labelled stale/updating/error previews.
    - **WB-44/45:** `classify_execution_path()` / `mark_test_double()` in `workbench_fixture.py` (`live_openrouter`, `offline_fixture`, `simulated_test_provider`, `unknown`); `config.execution_path`, invocation `execution_path`, plan binding and start recheck; `executionPathInfo()`, `runPath()`, `attributedModel()`; Configure source first (`defaultSource`, `compatibleSuites`, `pickSuite`).
    - **Intent:** parser `/2` recognizes one exact inline suffix; `intent_signal` adds `parser_policy`, `placement`, `format`, `decision_basis`, `raw_suffix`, `transformations`; runner counts canonical vs inline.
    - **Inspection:** results `workbench-inspect-results/3` (scope block; tool definitions unchanged at `/2`), facts `workbench-inspection/3`, sharing scope version 2; Object Inspector *Engineering details* (`diagnosticsRows`).
    - **Evidence:** request `evidence_visibility` (imports), inspection `source_invocation_index`, Markdown section 9 lines, validator links; Inspector `findInspectionOrigin()` with Back.
  - **3A (local): create, review and save a local study.** Guide, launch, walkthrough, verification commands and measured results: [workbench-3a-guide.md](workbench-3a-guide.md). Decisions AD-23 to AD-26.
    - **Native:** `record.update()` restores memory on a failed save; `StudySession.apply()` rolls the `HeadlessStore` back (`needs_reload` otherwise); analyst channel `workbench`.
    - **Definition:** `plate_definition.py` (`thermalfea-plate-definition/1`): one validator for direct and assistant entry, `build_plate_model`, `carry_identity` (k-only revisions keep identities), `definition_from_model`.
    - **Service:** `workbench_study.WritableStudyService` (`/api/study/list|create|reopen|close|state|check|preview|discard|apply|reconcile|adopt|assistant`; `--studies-root`): writer lock + lease, consequential native review, `edge_report` against the built geometry, ledger-bound Apply, failed-save recovery.
    - **Assistant:** `workbench_engineering.py` (`propose_plate`, source kind `engineering`, proposal records and owner decisions in exports); fixture `FIXTURE_PLATE_PROPOSAL`.
    - **Solve:** `workbench_verify.py` `solve --authorize` / `read` (no browser job control in 3A).
    - **Browser:** `web/workbench/study.html`, `study.js`, `study_model.js`, `study.css`; header link **New study ↗**.
  - **3B: mesh, run and evaluate in the browser.** [Owner guide](workbench-studies-guide.md), AD-38 to AD-41.
    - **Service:** mixin `NativeOperations` in [workbench_operations.py](../src/thermalfea/study/workbench_operations.py) (`/api/study/mesh`, `mesh/view`, `run/prepare|submit|status|cancel`, `field`, `probe`, `boundary`; `assistant_operation`). [workbench_mesh.py](../src/thermalfea/study/workbench_mesh.py) projects native meshes; [workbench_solve.py](../src/thermalfea/study/workbench_solve.py) holds plan and submission shared with the CLI; [workbench_results.py](../src/thermalfea/study/workbench_results.py) reads verified runs.
    - **Jobs:** `jobs.py` supervision, cancel and interruption survive a closed tab; an interrupted job is recorded on reopen.
    - **Assistant:** `grants` on `/api/study/assistant` → scoped catalog and prompt in `workbench_engineering.py`; `AskRun._execute` rechecks scope; export section `native_operations`; fixture branch `_scoped_step`.
    - **Browser:** [study_field.js](../web/workbench/study_field.js) (drawing, picking, scale), mesh/run/result cards and permission panel in `study_views.js`, state in `study.js`.
    - **Not started:** heat-flux contours, refinement studies, other geometry or physics, live-model trials.
  - **3B B1 (local):** Swap, None and any other change of the ordered Compare pair end a result permission (`study.js` `setPair` → `endPermission`); the grant carries `role` baseline/comparison and the panel shows it; a late revoke of an old session no longer stops the current one.
  - **3A.2 (pushed, `3b99311`): one study across the Workbench.** [Owner guide](workbench-studies-guide.md), AD-34 to AD-37.
    - **Shell:** `study.html`, `study.js` (controller), [study_views.js](../web/workbench/study_views.js) (pure HTML builders), `study_model.js` (rules), `study.css`; launcher [scripts/workbench.ps1](../scripts/workbench.ps1) (`--studies` opens `study.html`).
    - **Service:** `list` access per tab, `transfer_token`, own-lease return, `adopt` with `auto` / `expected_review`, `keep-draft`, `definition_changes`, `_external_solve`, `_timeline`, `results`.
    - **R1 (pushed, `07bbeeb`):** `/api/study/results` returns `facts` from `_solution_facts` (shared with `_view`, stamped `reading`); `withSolutionFacts` / `keepNewerReading` merge only those into the open study; a failed read sets `unconfirmed`.
    - **Comparison:** [workbench_compare.py](../src/thermalfea/study/workbench_compare.py) over `workbench_verify.read_one`.
  - **3A.1 (pushed, `3bcf131`): trust the reviewed plate.** Guide section [3A.1](workbench-3a-guide.md#3a1-trust-the-reviewed-plate); decisions AD-27 to AD-30. Each gap was reproduced on `4417199` before the fix.
    - **Second review (pushed, `b669220`):** `run_identity._read_required` (mesh, final temperature, named reactions decoded once per result/case identity before *verified*); `saveStatusButton` in the define notice and review panel. Guide section *Second review*.
    - **Corrective pass (pushed, `1f40caa`):** [guide](workbench-3a-guide.md#3a1-corrective-pass-independent-review-c4-c1c3-c5), AD-31 to AD-33; each finding reproduced on `3bcf131` first. Evidence: `run_identity.check_evidence` (header-only, cached; verified evidence is the only route to *solved*; `evidence_invalid` from `solve`). Ordering: one per-lease `draft_seq` across preview, adoption, Discard and Apply (`_fresh`/`_advance`, `stale_discard`, `draft_seq_required`/`definition_required` on HTTP via `require_freshness=True`); browser tickets for every view-changing reply, interlock (`S.op`), `createApplyTracker` with **Check save status**, chat replies bound to their conversation. Consent: `CONSENT_FIELDS` (profile ID, revision, activation), `proposal_authority` for adoption, engineering revoke keeps the record.
    - **Writer:** `record.WriterLock` (OS byte-range lock on `writer.lock`; `acquire_writer`/`release_writer`/`writer()` wrap it). The editor (`_open_path`) and `workbench_verify.solve` claim it before `open_study`; `WritableStudyService._held` rechecks handle and lease inside the study lock for every mutating route (`lookup_hook` test seam).
    - **Runs:** `JobQueue.submit(revision=…)`; `run_identity.classify_run` (current, historical, unbound, variant, conflict; lifecycle separate) used by `_runs`/`_view`, invalidation preview, `workbench_verify.read`/`solve` (`already_solved`, `in_progress`, stale refusal) and `workbench._study_state` for editor studies.
    - **Review:** preview `draft_seq` (`stale_draft`), Apply `definition` check (`candidate_mismatch`); browser `createDraftTracker`, `applyBlockers`, edits during a save kept as a draft.
    - **Assistant:** server-held scope from `/api/study/assistant` (`scope_problem` installed with `set_engineering_guard`), checked at authorize, admission and every provider call; remote consent disclosure (`428 engineering_consent_required`, `engineering_consent` body); adoption provenance (`proposal_stale`, decision `refused_stale`); export `authority.engineering_scope`; browser consent dialog, expired-context box with export and **Start a fresh conversation**.
    - **Display:** `edgeTemperatureStyles` from `temperature_K`, two-line truncated edge labels, outdated review dimmed and labelled, lease-lost footer.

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
- [workbench_suites.py](../src/thermalfea/study/workbench_suites.py) & [workbench_runner.py](../src/thermalfea/study/workbench_runner.py): 2C.0.3 prompt suites and the Automated Investigation Runner (plans, sequential runs, packaging, intent-signal counts). Routes `/api/live/runner/*` reuse the localhost token/origin checks; only `suites/save` allows a 512 KiB body.
- [workbench_ask.py](../src/thermalfea/study/workbench_ask.py), [workbench_tools.py](../src/thermalfea/study/workbench_tools.py), [workbench_source.py](../src/thermalfea/study/workbench_source.py): 2C.1 decomposed ask steps (`AskRun`), the explicit read-only registry (`ToolSpec`, frozen `ToolCatalog`) and the frozen per-source context.
- [workbench_inspection.py](../src/thermalfea/study/workbench_inspection.py) & [workbench_sharing.py](../src/thermalfea/study/workbench_sharing.py): 2C.1 typed inspection facts, `InspectionIndex`, the four tools, import source context; sharing preview, `SharingGrant`, `grant_problem()`. 2C.2A adds `reconcile_construction_candidates()` and the grant's `context_policy`.
- [workbench_requests.py](../src/thermalfea/study/workbench_requests.py) & [workbench_context.py](../src/thermalfea/study/workbench_context.py): 2C.2A per-call request/response records and the context-policy assembler.
- [workbench_fixture.py](../src/thermalfea/study/workbench_fixture.py): Offline stand-in `--live-fixture` config and synthetic transport (keep replay logic strictly here; never teach live system prompts sample answers).
- [openrouter_adapter.py](../src/thermalfea/study/openrouter_adapter.py): `validate_concrete_model_id()`, `parse_reported_model_id()`, `classify_model_identity()`, `load_openrouter_config()`, `chat_completion()` (injectable `HttpTransport`, preserves `reasoning_details` only inside active tool loops).

### Frontend (`web/workbench/` — zero-dependency native HTML/CSS/ES modules/SVG)
- [index.html](../web/workbench/index.html) & [styles.css](../web/workbench/styles.css): 3-pane layout, responsive breakpoints (`1242×698` single-row 52 px header; `≤ 1120 px` full-screen `100vw` Inspector sheet), multi-reference chip bar.
- [state.js](../web/workbench/state.js): Reactive store, formatting helpers, plus pure unit-tested WB-19 (`canonicalizeProfileSettings`, `hasUnsavedProfileChanges`, `buildReviewApplyPlan`, `buildApplyRequestPayload`) and WB-20 (`buildConversationResetPatch`, `isAsyncConversationResultCurrent`) helpers.
- [inspector.js](../web/workbench/inspector.js): 7-tab `renderAgentInspector()` strictly driven by typed server records (never parses assistant prose — C18).
- [live_poll.js](../web/workbench/live_poll.js) & [runner.js](../web/workbench/runner.js): request-scoped poll manager (WB-28/30) and the Investigations dialog (four stages, model manager and result inspection; renders itself only).
- [connections.js](../web/workbench/connections.js) & [sharing.js](../web/workbench/sharing.js): 2C.1 Object Inspector Connections; sharing review, source/sharing indicator, import start card and inspection cards (pure HTML builders).
- [response_view.js](../web/workbench/response_view.js): 2C.2A Formatted / Original response / Execution record views; the Context tab request view is `renderRequestView()` in `inspector.js`.
- [panels.js](../web/workbench/panels.js), [viewport.js](../web/workbench/viewport.js), [markdown.js](../web/workbench/markdown.js), [assistant_demo.js](../web/workbench/assistant_demo.js), [app.js](../web/workbench/app.js): Explorer/Object Inspector, SVG diagram, safe allowlisted Markdown renderer, frozen Guided demo, and event/polling/modal orchestration.

### Tests & golden exports (`tests/spec02/`, `tests/browser/`)
- 3A.2: `test_workbench_3a2.py` and `test_workbench_3a2.mjs` (see the studies guide). `test_workbench_3a_study.py` and `test_workbench_3a1_integrity.py` now assert that unsaved work does not transfer with editing.
- 3A: `test_workbench_3a_study.py` (validation, A1-A4 incl. injected save failures, k revision, foreign studies), `test_workbench_3a_numerical.py` (A5: two real jobs and readback), `test_workbench_3a_assistant.py` (assistant over HTTP: correction, owner edit, decisions in export, denials), `test_workbench_3a.mjs`. Browser pass: scratch CDP driver against the 3A launch; see the guide.
- 3A.1: `test_workbench_3a1_integrity.py` (C1-C4: draft sequence, exact Apply, two-process writer race with a file barrier, losing editor/CLI leave the record byte-identical, takeover between lookup and mutation, lost Apply response, failed-save authority, run identity fixtures, stale/repeat CLI, read-only projection), `test_workbench_3a1_assistant_scope.py` (C5 over HTTP with a recording fake: consent disclosure and zero attempts, save/takeover/profile expiry, late reply, fixture without consent), `test_workbench_3a1.mjs`; `test_workbench_3a_numerical.py` now also asserts the durable revision at dispatch and the unsolved r3.
- 3A.1 corrective pass: `test_workbench_3a_numerical.py` (`_corrupt_current_evidence`: unreadable, empty, other run's and unconverged results on disposable copies of real jobs; summary, per-run fields, text, repeat authorization, unchanged files and jobs, editor and projection), `test_workbench_3a1_integrity.py` (stub bytes are a metadata fixture, pending without a record, missing identity is unbound), `test_workbench_3a1_corrections.py` (delayed-before-arrival previews across Discard and adoption, stale Discard IDs, HTTP freshness, lost Apply before/after commit, same-model profile switch, A → X → A, stale adoption, revocation, fixture), `test_workbench_3a1_corrections.mjs` (barrier tests: late adoption, A/B Discard, chat binding, uncertain save, history labels). Browser race pass: scratch CDP driver (see the guide).
- 2C.2A.2: `test_workbench_2c2a2_package.py` (WB-46 barrier, 4×12 run, injected failures), `_context.py` (WB-42/43), `_identity.py` (WB-44), `_intent.py` (Regression-Cases and the 12-reply replay), `_inspection.py` (pump vectors vs independent Pappus areas, planar spreader), `_evidence.py`, and `test_workbench_2c2a2.mjs`. Inputs: `golden/regression_cases_2c2a2.json` and `golden/pump-smoke-2.json` (owner files, byte-identical, test data only). Browser pass: scratch CDP driver with `MOCK_PACKAGE_DELAY=3 serve_import_mock.py pump 1.0` (`server.runner` seam); see the guide.
- 2C.2A.1: [test_workbench_2c2a1.py](../tests/spec02/test_workbench_2c2a1.py) (Checks 1-3; the owner suites `golden/pump-behavior-12.json` and `golden/pump-original-7.json` are inputs only) and [test_workbench_2c2a1.mjs](../tests/spec02/test_workbench_2c2a1.mjs). Check 4 (real browser) used scratch CDP drivers with `serve_import_mock.py pump`; see the closeout.
- 2C.2A: [test_workbench_2c2a_guard.py](../tests/spec02/test_workbench_2c2a_guard.py) (Check 1, pump Q6/Q7 vectors in `golden/regression_cases_2c2a.json`, helpers `wb2c2a.py`), [test_workbench_2c2a_sources.py](../tests/spec02/test_workbench_2c2a_sources.py) (Check 2), [test_workbench_2c2a_requests.py](../tests/spec02/test_workbench_2c2a_requests.py) (Check 3), [test_workbench_2c2a_context.py](../tests/spec02/test_workbench_2c2a_context.py) (Checks 4-5), [test_workbench_2c2a.mjs](../tests/spec02/test_workbench_2c2a.mjs). The parity test keeps the pre-refactor golden and lists each intended deviation (`INTENDED_2C2A`); outbound wall requests must stay identical.
- 2C.1: [test_workbench_2c1_parity.py](../tests/spec02/test_workbench_2c1_parity.py) with [parity_scenarios.py](../tests/spec02/parity_scenarios.py) and the gzip golden (Check 1); [test_workbench_2c1_registry.py](../tests/spec02/test_workbench_2c1_registry.py); [test_workbench_2c1_inspection.py](../tests/spec02/test_workbench_2c1_inspection.py) (Checks 2-3, expected facts from the example's construction constants and an independent coverage query); [test_workbench_2c1_sharing.py](../tests/spec02/test_workbench_2c1_sharing.py) (Checks 4-5, canaries); [test_workbench_2c1.mjs](../tests/spec02/test_workbench_2c1.mjs); [test_workbench_2c04_closeout.py](../tests/spec02/test_workbench_2c04_closeout.py). Regenerate the parity golden only from pre-change code (`THERMALFEA_REGEN_PARITY=1`).
- [test_workbench_2c03.py](../tests/spec02/test_workbench_2c03.py), [test_workbench_runner.py](../tests/spec02/test_workbench_runner.py) & [test_workbench_2c03.mjs](../tests/spec02/test_workbench_2c03.mjs): 2C.0.3 offline checks (WB-27 empty replies, WB-29 sibling-directory rejection, WB-30 state tokens; runner Checks 1-5 with a recording fake transport, including ZIP round trip, write failure, fake-clock snapshot expiry and HTTP routes; WB-28 delayed-reply ownership and runner panel helpers). Shared fakes: [workbench_fakes.py](../tests/spec02/workbench_fakes.py). WB-32/33/34 are in `test_workbench_runner.py`.
- [test_workbench_agents.py](../tests/spec02/test_workbench_agents.py): 2C.0.4 model ID parsing, agent list add/edit/copy/remove/restore/reload, catalog success, timeout and offline, catalog request disclosure, record lookup against the reopened ZIP, and stable snapshot IDs.
- The browser smoke test launcher [serve_fixture.py](../tests/browser/serve_fixture.py) takes `[delay] [none|mock|timeout] [fixture|live]`. Live mode injects a live-style configuration over the offline transport for label checks; nothing is sent.
- [tests/browser/workbench_smoke.mjs](../tests/browser/workbench_smoke.mjs): WB-31 committed browser smoke test (Chrome required; otherwise SKIPPED).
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

# JS syntax + Node tests
Get-ChildItem web/workbench/*.js | ForEach-Object { node --check $_.FullName }; $t = Get-ChildItem .\tests\spec02\test_workbench*.mjs -File | ForEach-Object { $_.FullName }; node --test $t

# Focused Workbench + layer tests (isolate APPDATA/XDG_CONFIG_HOME first)
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="Agg"; $env:OMP_NUM_THREADS="1"
.\.venv\Scripts\python.exe -m pytest tests/spec02/test_workbench_2c2a_guard.py tests/spec02/test_workbench_2c2a_sources.py tests/spec02/test_workbench_2c2a_requests.py tests/spec02/test_workbench_2c2a_context.py tests/spec02/test_workbench_2c1_parity.py tests/spec02/test_workbench_2c1_registry.py tests/spec02/test_workbench_2c1_inspection.py tests/spec02/test_workbench_2c1_sharing.py tests/spec02/test_workbench_2c04_closeout.py tests/spec02/test_workbench_agents.py tests/spec02/test_workbench_runner.py tests/spec02/test_workbench_2c03.py tests/spec02/test_workbench_2c02.py tests/spec02/test_workbench_2c01.py tests/spec02/test_workbench_2c0.py tests/spec02/test_workbench_live.py tests/spec02/test_workbench_export.py tests/unit/test_layers.py -p no:faulthandler -p no:cacheprovider -q

# Browser smoke test (WB-31; ~10 s; SKIPPED without Chrome)
node --test tests/browser/workbench_smoke.mjs

# Full repository offscreen suite (~10 min; count at 2C.1 recorded in section 1)
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="Agg"; $env:OMP_NUM_THREADS="1"
.\.venv\Scripts\python.exe -m pytest -p no:faulthandler -p no:cacheprovider -q

# Launch offline fixture locally for browser testing (isolate APPDATA to protect owner profiles)
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture

# Local studies, offline, stable folder (add -StudiesRoot for a disposable one)
.\scripts\workbench.ps1

# 3A editor (study.html) with a disposable study folder, then the explicit offline check
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture --studies-root "$env:TEMP\tfea-3a\studies"
.\.venv\Scripts\python.exe -m thermalfea.study.workbench_verify solve --root "$env:TEMP\tfea-3a\studies" --key study-xxxxxxxx --revision 1 --authorize
.\.venv\Scripts\python.exe -m thermalfea.study.workbench_verify read --root "$env:TEMP\tfea-3a\studies" --key study-xxxxxxxx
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
- **Owner-operated live status:** Real live OpenRouter inference under 2C.0 through 2C.0.3 (including the Investigation Runner) has not been run by coding agents; treat synthetic pass results as offline verification only. Whether real providers emit the WB-25 intent marker is unverified; unmarked replies fall back to the approximate inference.
- **Browser checks:** Use the committed smoke test (`tests/browser/workbench_smoke.mjs`), which injects synthetic data over the DevTools protocol and serves nothing test-only. A clean checkout has no `zz_harness_2c02.*` files and needs none. The owner may still have untracked local walkthrough copies (`web/workbench/zz_harness_2c02.*`, git-ignored locally via `.git/info/exclude`); leave them until the owner's walkthrough is finished, and never commit them.
- **Runner data isolation:** The runner writes under `%APPDATA%\ThermalFEA\investigation-runs` (or `--runner-output-root`), and suites under `%APPDATA%\ThermalFEA\workbench-suites.json`. Isolate `APPDATA`/`XDG_CONFIG_HOME` (or pass `runner_output_root`/`suite_store_path`) in tests and browser launches. The output root must lie outside `web/workbench`.
- **Snapshot object IDs are not stable across builds.** Suite references bind to the IDs of the snapshot built in the current server process. After a rebuild, references fail visibly at review and must be rebound in the suite editor.

---

## 4. Backlog & parked items (do NOT start without an explicit request)

- **2C.2A known limits:** real OpenRouter behaviour with the corrected guard, suggestions and context blocks is unverified (recording transports and the scripted double only); selections and grants end with a page reload; construction candidates on non-straight edges stay indeterminate; the context block refuses to send above 256 KiB (no truncation); the browser clipboard may refuse Copy (select the text instead).
- **3B (done, see section 1).** Original scope: browser Run authorization bound to a saved revision, job monitoring, mesh and contour display, interactive probing, and revision- and run-scoped read operations for the assistant, reusing `workbench_verify.read_run` (stored mesh, `value_at`, `boundary_heat`, energy balance) rather than new solves. Known 3A limits: [workbench-3a-guide.md](workbench-3a-guide.md#known-limits).
- **3A.1 and 3A.2 follow-ups (not started):** a closed browser tab leaves its study open until editing is transferred or the server restarts; a failed verification run cannot be retried under the same operation ID (`verify-r{n}-{basis}` returns the failed run); after a takeover the stale tab's origin notes under edited fields keep the last server view until reload; desktop and MCP writers still open the study before claiming the writer (unchanged by request). From the corrective pass: a revision whose recorded run failed evidence verification cannot be re-solved from the CLI (deliberately refused; save a new revision); a Discard of an outdated review is refused when a newer one exists (press Discard again).
- **Planning only (not started):** 2C.2B Python code and variable inspection (isolated agent-authored calculations; see the owner's planning notes).
- **2C.2A.2 known limits:** listed in [workbench-2c2a2-guide.md](workbench-2c2a2-guide.md#known-limits) (live behavior unverified, in-memory run state, byte/4 estimate, exact-token inline rule, constant-only input range).
- **After 2C.1 (only when requested):** hypothetical calculations on imported models, editing and proposals, approvals and FEM solver integration (Increment 3). The registry and source context are the extension points; keep the Investigation Runner on its sample contract until a separate request.
- **2C.1 known limits:**
  - Imports are rebuilt on every page load, so each reload is a new snapshot and needs a new sharing approval.
  - The server keeps the last conversation (including a revoked one) until the next approval or clear. `/api/live/status` therefore reports that grant even after a page reload; the UI only shows it as shared for its own conversation.
  - Exterior-segment IDs are geometry tags, valid for one build only.
  - Shared boundaries and covered exterior segments have no Explorer entry. Connections shows them as text and links their parts or conditions.
  - Streams, flow networks and radiation enclosures are counted, not inspected.
  - The env-seeded defaults (3 model calls, 4 tool attempts) are too tight for broad inspection questions; raise them in a profile.
  - Real OpenRouter behavior with the four tools is unverified; only the offline double and recording transports were used.
  - (Resolved in 2C.2A) Nested Runner navigation was rechecked on a 46-event trace (#10 → #11 within 1 px at 1366×768 and 1000×700).
- **Still specific to the wall path:**
  - `inspect_wall`/`compare_joint`, `WALL_SYSTEM_PROMPT` and `extract_wall_model()` (wall samples only).
  - The Guided demo, the stepper's calculation phase and the readout comparison chart.
  - `uncovered_edge_groups` and side labels (Top/Bottom/Left/Right) in the snapshot headline ("2 uncovered edges (8 segments)").
  - (Resolved in 2C.2A) Contacts without declared sides now show their geometry-derived sides in the object panel and Connections.
  - The Investigation Runner (sample-only by contract).
- **Deferred from 2C.0.3 review:** broader frontend rendering changes (a global render still runs on other store changes), intent-heuristic tuning, mid-line display math, minor responsive polish, and evaluation of the policy that excludes intent markers from earlier conversational text (owner-run experiments).
- **Known limits (2C.0.3/2C.0.4, non-blocking):**
  - Runs and plans live in server memory. After a server restart the run folders remain on disk, but the panel cannot reattach to them.
  - Retention keeps the newest 20 run folders.
  - References are picked from the wall loaded in the page.
  - Part IDs change after a server restart, so references must be rebound. Contact IDs such as Joint's are name-derived and stable.
  - In fixture mode every agent is answered by the offline fixture, and model IDs are labeled "simulated by the offline fixture".
  - The catalog lookup is unverified against the real OpenRouter endpoint (tested only with injected fetchers and a mocked `urlopen`).
  - The live header still overflows by about 8 px at 1000 px.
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
