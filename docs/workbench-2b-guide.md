# ThermalFEA Workbench 2B / 2C.0.2 — Owner Guide ("Ask the wall" & Agent Inspector)

Increment 2C.0 builds on the read-only `Live · OpenRouter` conversation path (2B–2B.2) by adding a first-class **Agent Inspector**, persistent **Agent Profiles** with explicit model switching, deterministic **history policies** (`full` default, `recent`, `current_only`), ordered **multi-object references**, **owner-managed advisory billing** (AD-01), and canonical **JSON (`thermalfea-investigation/1`) & Markdown investigation exports**. **Guided demo** remains the default offline walkthrough, and imported `.tfea` / `.tfstudy` files remain strictly read-only inspection views.

---

## 1. PowerShell launch instructions

Run from the repository root using the project virtual environment (`.venv\Scripts\python.exe`).

### A. Default offline Guided demo (no AI, no network)

```powershell
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve
```

### B. Offline live-path test fixture (no API key, no network)

Exercises the real browser UI, localhost HTTP security guards, OpenRouter wire JSON adapter, server event stream (`workbench-event/1`), Agent Inspector, Profile store, read-only tools (`inspect_wall`, `compare_joint`), Evidence, and JSON/Markdown exports using an isolated local stand-in transport:

```powershell
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture
```

The header badge, mode tab, consent card, and exports clearly label this mode **`Offline test fixture · simulated OpenRouter`**.

### C. Live OpenRouter mode (only when you explicitly authorize a live session)

Set `OPENROUTER_API_KEY` in the current PowerShell session before starting the server. `THERMALFEA_OPENROUTER_MODEL` is optional if you prefer to choose or create a concrete `vendor/model` profile inside **Agent Inspector → Profiles & settings**. Per AD-01, `THERMALFEA_OPENROUTER_MAX_USD` is optional and advisory only — manage spending limits directly on your OpenRouter account/key.

```powershell
$env:OPENROUTER_API_KEY = "sk-or-v1-..."
# Optional: seed an initial concrete vendor/model ID (never auto-selected if omitted)
# $env:THERMALFEA_OPENROUTER_MODEL = "anthropic/claude-opus-5.5"
# Optional advisory cost threshold & finite execution guards:
# $env:THERMALFEA_OPENROUTER_MAX_USD = "5.00"                      # advisory display threshold only
# $env:THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS = "4096"            # integer in [256, 32768] (default 4096)
# $env:THERMALFEA_OPENROUTER_REASONING_EFFORT = "medium"           # none | minimal | low | medium | high | xhigh
# $env:THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK = "6"      # integer in [1, 50] (default 3)
# $env:THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK = "8"          # integer in [1, 200] (default 4)
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve
```

Live mode stays disabled and makes **zero** outbound requests (not even a key check) until you explicitly apply a concrete model profile, switch to **`Live · OpenRouter`**, and click **`Authorize live session`**.

---

## 2. Environment variables, profiles, and billing policy (AD-01, AD-04)

| Environment variable | Required? | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | Yes (live) | Dedicated OpenRouter inference key read in Python only; never sent to the browser, profiles, logs, exports, or Git. |
| `THERMALFEA_OPENROUTER_MODEL` | Optional | Optional initial concrete `vendor/model` ID (routing aliases like `openrouter/auto` or `:nitro` are rejected). When omitted, select and explicitly **Apply** a profile in **Agent Inspector → Profiles & settings**. |
| `THERMALFEA_OPENROUTER_MAX_USD` | Optional (advisory) | Optional advisory USD warning threshold displayed in **Usage** and **Live settings**. Never blocks authorization or requests (AD-01). |
| `THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS` | Optional | Positive integer in **`256..32768`** (default **`4096`**). |
| `THERMALFEA_OPENROUTER_REASONING_EFFORT` | Optional | Unified OpenRouter `reasoning.effort` level (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`). When unset, ThermalFEA omits `reasoning` so the model uses its provider default. |
| `THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK` | Optional | Positive integer in **`1..50`** (default **`3`**). Maximum model invocations per question. |
| `THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK` | Optional | Positive integer in **`1..200`** (default **`4`**). Maximum read-only tool attempts per question (failed attempts count; over-limit calls are recorded as `skipped`). |

### Persistent Agent Profiles (`Profiles & settings` tab)

- Saved in your user application config directory (`%APPDATA%\ThermalFEA\workbench-profiles.json` on Windows; `$XDG_CONFIG_HOME/thermalfea/workbench-profiles.json` on Linux/macOS) using atomic writes and optimistic revision checks.
- Profiles store only non-secret experiment settings (`gateway`, concrete `model`, `reasoning_effort`, `max_output_tokens`, `history_mode`, `recent_exchanges`, `retain_prior_tool_payloads`, `max_provider_calls_per_ask`, `max_tool_calls_per_ask`, `repeated_failure_guard`, optional `context_capacity_tokens`, optional `advisory_cost_warning_usd`). Credentials, consent, and engineering authority flags are strictly rejected.
- **`retain_prior_tool_payloads` is unavailable (2C.0.2, WB-23):** ThermalFEA never re-sends original tool requests/results from earlier questions; earlier exchanges carry assistant replies plus ThermalFEA calculation summaries only. The checkbox is shown disabled. New saves, clones and activations requesting `true` are rejected with a field-specific `unsupported_setting` error. An older saved revision that requests `true` stays readable and byte-identical on disk, is labelled **Requested on / unavailable** ("Needs correction before activation"), and offers **Turn off in this draft** (then **Save profile** creates the next revision) or **Clone with it off**; review and activation stay blocked until you do one of those.
- **Saving is distinct from activating:** Editing and clicking **Save profile** never changes the active model. If you edit a saved profile without saving first, **Review & apply…** blocks activation with a warning so the server can never activate an older saved revision behind edited form fields; save first (or click **+ New profile** for an ad hoc apply). Every saved-profile activation binds to the exact reviewed `profile_id`, `revision`, and canonical `settings_fingerprint` and lists all 12 effective settings before choosing **Apply & continue** (default) or **Clear & apply**.
- **Never auto-switched; honest provider identity:** ThermalFEA never picks a default model, never retries on another model, and halts with `model_mismatch` on a confirmed unexpected provider model. If a provider omits or returns unusable model metadata, ThermalFEA preserves the requested model separately, records `provider_reported_model: null` (`model_identity_status: "unreported"`), and qualifies the display/export instead of fabricating confirmation.

---

## 3. Agent Inspector, history policies, references, and exports

- **Agent Inspector (`Inspector` header button or `Activity ↗` / `Source QN ↗`):** A 7-tab observational surface (**Overview**, **Execution**, **Context**, **Tools**, **Usage**, **Profiles & settings**, **Export**) that docks beside the workspace or expands over it (and auto-overlays on narrow viewports). Driven strictly by server-owned typed records (`workbench-event/1`) — never parses assistant prose. Closing the Inspector never cancels a running question; reopening resynchronizes cleanly.
- **Independent Clear conversation (`Clear` button):** Rotates `conversation_id` and removes old messages, references, Activity, and evidence from future provider payloads and exports while preserving the engineering source, saved profiles, and process-wide usage ledgers. Offers an optional export before clearing.
- **History policies & context capacity:** Default **`full`** sends all prior compatible exchanges (no hidden 6-exchange truncation). **`recent`** sends the last *N* compatible exchanges; **`current_only`** sends only the current question. Every question records exact included/excluded question IDs and reasons. If a known `context_capacity_tokens` is configured and exceeded, send is rejected pre-flight with zero silent truncation and your draft + references preserved.
  - *2C.0.2:* one server projection (`workbench-history/2`) feeds the Context preview, the actual request and the record. Each new record states `prior_tool_payloads.requested` and `effective: false` with `exclusion_reason: prior_raw_tool_messages_not_replayed`; tool messages are sent only inside the question that produced them. Records from before 2C.0.2 show the effective value as **not recorded** rather than a retrofitted claim.
- **Execution list navigation (2C.0.2, WB-24):** Clicking an event updates the highlight and details without moving the list. **‹ Previous / Next ›** with an ordinal such as `11 of 16` step through the actual ordered events (sequence gaps are fine; buttons disable at the ends). With focus in the event list, **↑ / ↓ / Home / End** step too; keys elsewhere are untouched. Recovery links reveal their target with the minimum scroll. Selection and list position are kept per question across polls, tab switches and Dock/Expand, and are discarded on Clear/revoke/sample change. **Follow latest** is on for a new running question; scrolling back or choosing an earlier event pauses it (the button then shows `· N newer`); clicking it resumes and jumps to the newest event. View state is browser-only and never exported.
- **Intent vs. outcome (2C.0.2, WB-25):** Each completed reply records separately how execution ended (`status`/`termination`), what it asks of you (`intent`: answer / clarification / unknown, with `next_action`), how that was established (`intent_basis`: `explicit_signal` from a trailing `[[thermalfea-intent: …]]` control line that ThermalFEA strips from the visible text, or `inferred` by a conservative wording check for a direct request for a goal, choice or constraint, or `unknown`), and whether ThermalFEA generated new evidence (`evidence_generated`). A calculation before a clarification keeps its evidence and links. Stops, truncation, refusals, provider errors, model mismatches and execution limits always keep `intent: unknown` (signal `not_evaluated`). The inference is approximate: rhetorical questions without a goal/choice word stay `unknown`, and older exports keep their original labels. No intent label grants any authority.
- **Equations and literal text (2C.0.2, WB-26):** Assistant replies typeset `\[ … \]`, `$$ … $$` and `\( … \)` with a pinned, locally served KaTeX 0.19.1 (MIT; `web/workbench/vendor/katex/`, no CDN). A single `$` is ordinary text. Code fences and inline code stay literal with whitespace and line drawing preserved and scroll locally. Unsupported or oversized math shows its escaped source with a small **TeX** marker. Replies containing math offer **Original text (as received)**; history and both exports keep the original text.
- **Ordered multi-object references:** Use **+ Add reference** (or click an object and **Ask about this**) to attach multiple engineering objects in explicit order. Ordinary viewport/explorer clicks stay local and never leak into outbound prompts. Invalid, stale, duplicate, foreign, or oversized references fail cleanly before contacting the provider.
- **Usage & interrupted accounting (WB-18):** Separates **Real** vs. **Simulated** server totals, distinguishes confirmed `$0.00` from **Unknown** (missing `usage.cost`), and tracks **Interrupted questions** and **Unobserved in-flight calls** if **■ Stop** or a timeout interrupts an outbound provider call before metadata arrives. Late settlement after **■ Stop** is recorded as an `accounting_adjustment` event without resurrecting stopped text or dispatching new tools.
- **Canonical investigation export (`Export` tab):** Produces validated **`thermalfea-investigation/1`** JSON and derived **Markdown** containing all 15 required sections (setup/environment, source physical digest, profiles used, transitions, instruction SHA-256 without body, tool catalog snapshot, per-question timeline/events/context/attempts, SI evidence, split usage, authority/guards, availability reasons, redaction notice, limitations, and JSON ID crosswalk). Opening or exporting never executes tools or contacts providers.

---

- **Investigations (2C.0.3):** Run a reviewed prompt suite against one or more explicit profiles, then download one ZIP with the manifest, the frozen prompts, one investigation pair per conversation and a factual execution summary. See the [Investigations guide](workbench-runner-guide.md). While a run is active, manual questions are paused.
- **Empty replies (2C.0.3, WB-27):** A reply with no visible text (only the intent marker, whitespace or nothing) is recorded as an incomplete `empty_reply` outcome with a visible diagnostic. It is never an answer, never retried and never reused as history.

## 4. Consent scope and preserved boundaries

- **What may leave the machine after Authorize:** Typed questions, history selected by the active profile's history policy, explicitly attached reference summaries (only those pinned as chips at **Send ↑**), and authoritative SI outputs from the two read-only tools (`inspect_wall`, `compare_joint`).
- **What never leaves the machine:** Raw `.tfea` or `.tfstudy` files, full snapshot dumps, local filesystem paths, hidden system prompt bodies (exported only as SHA-256 + version/template ID), private reasoning text/signatures, or your API key.
- **Preserved engineering authority:** Live mode remains strictly read-only on the two built-in sample walls. No geometry/material/BC writes, proposals, approvals, or FEM solves are exposed.

---

## 5. Five-minute offline walkthrough (`--live-fixture`)

Launch from the repository root:

```powershell
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture
```

1. **Authorize & inspect baseline:** Switch to **Live · Fixture** and click **Authorize**. Click `HotSlab` and `Joint` in the Model Explorer and add both as reference chips (**+ Add reference**), then remove one to confirm explicit ordering. Ask: `Explain the baseline wall in a table.` Confirm `333.33 W`, `33.33 K` joint drop, `0.300 K/W`, and **`Source Q1 ↗`** in the bottom Evidence panel.
2. **Doubled `HotSlab` & equivalent joint verification with recovery:** Ask: `Estimate the impact on heat transfer if the HotSlab was twice as thick.` Then ask: `Can you independently verify your estimate of 250 W using the engineering calculation tools available to you? Explain your verification method and identify any limitations in its applicability.` Confirm the comparison table distinguishes **25.00 K** (agent-derived 20 mm HotSlab) from **50.00 K** (`h = 500` tool trial on 10 mm slabs), while both produce `250.00 W`.
3. **Inspect all 7 Agent Inspector tabs:** Click **Inspector** (or **Source Q3 ↗**).
   - **Overview / Execution:** Inspect the monotonic event timeline (`question_accepted → context_assembled → provider_started → tool_rejected → … → question_completed`).
   - **Context:** Inspect the 3 model calls (`1,488 → 2,305 → 3,352` prompt tokens, sum `7,145`) and 9-category byte-proportional breakdown (with hidden system prompt omitted).
   - **Tools:** Inspect attempt `#2` (`compare_joint`, `joint_id="r6"`) marked **`rejected`** with **`Followed in model call #2 by valid call #3`**, plus attempts `#3` and `#4`.
   - **Usage:** Verify simulated totals (`7,145` in / `1,290` out / `487` reasoning / `803` non-reasoning / `$0.0058` for Q3) stay separate from **Real** totals (`0`).
4. **Profiles & explicit switch / Clear:** Open **Profiles & settings**, create a saved profile (confirm saving does **not** change the active profile), click **Review & apply…** to inspect **Apply & continue** vs. **Clear & apply**, and test **Cancel**. Then click **Clear** in the Assistant header to inspect the Clear confirmation dialog.
5. **Export JSON & Markdown:** Open **Export**, click **Refresh preview**, and download both **JSON (`thermalfea-investigation/1`)** and **Markdown**. Verify the downloaded report matches the Inspector numbers and contains zero API keys or system prompt text.
6. **2C.0.2 checks (2 minutes):** In **Execution** for Q3, click event `#10`, then `#11`: the list must not move. Press **Next ›** once and return with **↑** after clicking into the list. Open **Context**: the planned and recorded policy read `Prior raw tool payloads: requested off · effective excluded`. Ask `Improve the joint.`: the reply shows **Awaiting your input** with basis *inferred from wording (approximate)*, and **Overview** shows the same intent beside the execution outcome. Equation rendering and paused Follow latest need replies/traces the frozen fixture does not produce; they are covered by the committed browser smoke test (`node --test tests/browser/workbench_smoke.mjs`).
7. **2C.0.3 Investigations (3 minutes):** Click **Investigations** in the header and follow the offline exercise in the [Investigations guide](workbench-runner-guide.md). It runs the seven historical prompts against the fixture and downloads one ZIP of the records.

---

## 6. Recommended code reading order (reference selection → provider → tool → evidence → Inspector → export)

1. [`web/workbench/app.js`](../web/workbench/app.js): Multi-reference chip handlers, `handleLiveSend()`, `startLiveEventPoll()` (`POST /api/live/events`), `handleApplyProfile()`, `handleClearConversation()`, and `handleExportInvestigation()`.
2. [`src/thermalfea/study/workbench.py`](../src/thermalfea/study/workbench.py): `build_workbench_snapshot()` (`meta.physical_digest`) and `create_workbench_server()` (same-origin/Host/CSRF/JSON guards across all `/api/live/*` endpoints).
3. [`src/thermalfea/study/workbench_profiles.py`](../src/thermalfea/study/workbench_profiles.py): `ProfileStore` (atomic JSON persistence, revision conflict checks, concrete model validation, secret/authority rejection).
4. [`src/thermalfea/study/workbench_events.py`](../src/thermalfea/study/workbench_events.py): `UsageLedger`, `QuestionRecord` (monotonic `workbench-event/1` stream), `ConversationState`, `validate_references()`, `project_history()`, and `check_context_capacity()`.
5. [`src/thermalfea/study/workbench_live.py`](../src/thermalfea/study/workbench_live.py): `LiveWorkbenchController` (`authorize()`, `apply_profile()`, `clear_conversation()`, `ask()`, `stop()`, `get_events()`, `preview_context()`, `export_investigation()`).
6. [`src/thermalfea/study/openrouter_adapter.py`](../src/thermalfea/study/openrouter_adapter.py): `validate_concrete_model_id()`, `load_openrouter_config()` (advisory `max_usd`), and `chat_completion()` (capturing `response_id`, `provider_name`, and `context_overflow`).
7. [`src/thermalfea/study/workbench_analytical.py`](../src/thermalfea/study/workbench_analytical.py): `build_tool_catalog_snapshot()`, `compute_1d_conduction()`, `build_evidence_record()`, and `run_read_only_tool()`.
8. [`src/thermalfea/study/workbench_trace.py`](../src/thermalfea/study/workbench_trace.py): `make_event_envelope()`, `estimate_input_context()`, `build_sanitized_tool_attempt()`, `link_rejections_and_recoveries()`, and `summarize_question_trace()`.
9. [`src/thermalfea/study/workbench_export.py`](../src/thermalfea/study/workbench_export.py): `build_investigation_export()`, `validate_investigation_export()`, and `render_investigation_markdown()`.
10. [`web/workbench/inspector.js`](../web/workbench/inspector.js) & [`web/workbench/panels.js`](../web/workbench/panels.js): Strictly typed 7-tab `renderAgentInspector()` and evidence/study pane rendering.
