# Workbench 2C.2A guide: reliable inspection and context control

This increment makes three things checkable without reading code:

- Why the assistant stopped.
- What ThermalFEA actually sent on each model call.
- What text the model actually returned.

It also adds three context controls for running the same question under different
policies. Everything here runs offline. No account, key or network access is needed.

Baseline: `d84273a` (2C.1, pushed). Prompt fingerprint of the inspection instructions:
`0e4daedfac5a…` (unchanged). Inspection catalog ID: `cat-c70d7d38f47b` (unchanged).

---

## 1. Five-minute owner exercise (pump, offline double)

The double is a scripted stand-in for a model. It lives in `tests/` and is never shipped.
It replays the pump Q6 pattern:

1. Overview and two lists.
2. Three ambiguous names in one call.
3. The three full contact IDs from the returned candidates.
4. An answer containing tricky text.

**Setup from a clean checkout (PowerShell):**

```powershell
python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -e .
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe tests\browser\serve_import_mock.py $env:TEMP\tfea-2c2a pump 1.0
```

The server prints `READY http://127.0.0.1:<port>/`. Open that address. The folder you
pass holds a copy of the pump model and an isolated profile store. Your real
`%APPDATA%\ThermalFEA` is never touched. The trailing `1.0` delays each simulated call
by one second, so you can watch calls arrive.

| Step | Do | Expect |
|---|---|---|
| 1 | Select part **casing**. Read **Connections**. | Contacts show "sides from built geometry (not declared)". **Construction-stage coincidences** lists barrier, connected in the final geometry (explicit contact). |
| 2 | **Assistant** → **Review sharing**. | A one-line **Context policy** summary with a "What this policy sends now and later" disclosure. Approve. |
| 3 | Look at the status bar and the pane header. | **Simulated transport (not OpenRouter)**. |
| 4 | Ask: *What distinct routes for heat transfer exist between the casing and flange?* Open **Agent Inspector → Context** while it runs. | Call chips appear one by one. Select **Call #1**: it stays selected and expanded as calls 2 to 4 arrive. |
| 5 | Select **Call #3** and expand its messages. | Three tool results with `"outcome": "ambiguous"`, each listing a contact and a named region with full IDs. All three were sent together in one request. **Since call #2: … new, … included again**. |
| 6 | Click an evidence chip (for example `inspection-1`), then **← Back to the request view**. | You return to the same call and expansion. |
| 7 | In the chat, switch **Formatted response / Original response**. | The original keeps leading spaces, the literal code fence, `$$…$$`, `<b>not HTML</b>` as text, and the intent marker line. Switching sends nothing. |
| 8 | **Export → JSON and Markdown.** | Section 9 of the Markdown lists every call in order. The original reply is in a fence that round-trips exactly with the JSON. |
| 9 | Turn on a retention option: **Profiles & settings → Previous tool information: Selected results**. Click **Include in later questions** on one inspection card. Apply the profile, then **Review sharing for this policy**. Ask a follow-up. | The new request contains one labelled block right before the question, holding only that result. Repeat in a fresh run with **None**: there is no block. |

---

## 2. What changed, by area

### Repeated-failure guard (spec 0.1)

**Before.** 2C.1 compared failures after sanitizing them for display, using a wall-only
argument list. Three different names (`barrier_foot`, `vertical_fit`, `stud_anchor`)
became one signature, and the question stopped inside one model call. The model never
received the rejections. This was reproduced first: see
`tests/spec02/test_workbench_2c2a_guard.py::test_q6_old_comparison_key_collapses_three_targets_new_key_does_not`.

**Now:**

- The guard compares tool, complete typed arguments and a stable failure category. The
  comparison is in memory and never stored.
- Each model call is one decision.
- A request counts once per call. It continues a streak only if the same request also
  failed in the immediately preceding call, whose result the model received.
- Absence resets the streak. Sibling successes do not mask a repeat.
- With a threshold of 3, the guard stops after the third such call and before a fourth
  request.
- The stop is recorded as `workbench-repeat-guard/1`: rounds, attempts, threshold and
  the results that were not sent. The Inspector Overview shows it.

**Recovery labels** are by target. A later valid call that picks a returned candidate or
suggestion, or revises the same target, is **corrected**. Anything else is neutral
chronology or **unresolved**.

### Lookup guidance (0.2)

- Ambiguity returns full IDs and kinds, with a concrete next action.
- An exact-name miss offers case-insensitive suggestions (`Casing` → `casing`).
- A shortened or prefixed ID (`part:bd04531b`) offers the full IDs that contain it.
- Nothing is ever selected automatically.

### Geometry stages (0.3)

Edges that coincide before fragmentation are now reconciled through the fragment map
against the final topology. Each candidate gets one of these dispositions: resolved (with
treatment), partially resolved, confirmed separation, or indeterminate (with a next
check).

For the pump, all four input pairs resolve:

| Pair | Final state |
|---|---|
| casing / barrier | shared, explicit contact `vertical_fit` |
| flange_inner / flange_band | shared, perfect continuity |
| flange_band / flange_outer | shared, perfect continuity |
| liner / shell | shared, perfect continuity |

The 2C.1 "4 coincident boundaries that are not connected" warning is gone. Confirmed
separations and unresolved candidates are counted separately; for the pump there are
none of either. Uncovered exterior segments are counted by owning part. For the heat
spreader that is base 4, die 2, fin 2.

### Request records and original replies (1, AD-17)

- Each call has a record built from the exact body the adapter serializes: messages in
  order, the tools field, settings, byte counts, exclusions and lifecycle.
- The text the model returned is kept before trimming or marker removal.
- The record states the displayed text, the history text and each transformation.
- System prompt text is never stored, only its version and fingerprint.
- Exports add sections 9 to 11 to the Markdown; sections 1 to 8 are unchanged.

---

## 3. The three context controls

These live in **Agent Inspector → Profiles & settings**.

| Control | Choices | Default |
|---|---|---|
| Previous conversation | full / recent N / current question only | full (unchanged) |
| Object directory | off / previously referenced or discovered / all inspectable objects | off |
| Previous tool information | calculation summaries / none / selected results / all compatible results | calculation summaries (wall notes; imports have none) |

The five experiments in the specification are combinations of these controls:

| Experiment | Directory | Previous tool information |
|---|---|---|
| Conversation only | Off | None |
| Conversation and calculation summaries | Off | Calculation summaries |
| Conversation and object references | Previously referenced or discovered | None |
| Conversation and selected tool results | Off | Selected results |
| Full compatible tool history | Off | All compatible results |

**How the block is sent:**

- The directory and the retained results are sent as one application-labelled block,
  immediately before the question.
- The block is frozen when the question is admitted.
- It is never part of the stored question text, so it cannot pile up in later history.
- Empty blocks are reported in the Context tab but not sent.

**What the sample walls accept:** only directory Off, and None or Calculation summaries.
Other settings are refused with a reason; nothing is substituted.

**Sharing:**

- The grant records the approved policy.
- A wider policy, a new model or a new destination needs a new review.
- Narrowing does not.
- A review goes stale if the policy, eligible history or selections change before you
  approve.
- A selected result outside the history window blocks the send until you remove it.

---

## 4. Changes that can affect the model's input

| Change | Before → after | Purpose | Affects comparisons with |
|---|---|---|---|
| Repeat guard decides per model call | identical-attempt count → feedback-separated rounds | the model now receives batches of distinct rejections | any run that stopped on `repeated_failure_guard` |
| Inspection tool results | `workbench-inspect-tools/1` → `/2` (suggestions; ambiguity `next_step` text; `geometry_stages`; `uncovered_by_owner`; audit gaps reconciled) | recoverable identity errors; no false disconnection claim | all imported-source runs |
| Facts schema | `workbench-inspection/1` → `/2` | adds `geometry_stages` | the projection digest of every import |
| Context block | none → only when the directory or retained results are enabled | experiments | only runs with those options |
| Wall calculation notes | always → off when Previous tool information is None | experiments | only runs with None |

**App-only changes** (no model input changes):

- Diagnostic argument rendering.
- Notice wording, which states what was recorded instead of "completed calculations were
  preserved".
- The transport label.
- Records, exports and UI views.

The built-in wall requests are byte-identical to the pre-change golden; the parity test
enforces this. The inspection system prompt is unchanged.

---

## 5. Reading path: request assembly → one exported call

1. `workbench_live.LiveWorkbenchController._admit_question`: validates the question, then
   `_plan_context`, which projects history (`workbench_events.project_history`) and calls
   `workbench_context.build_context_block`. It checks the grant with
   `_sharing_problem_locked` → `workbench_sharing.grant_problem` and builds `AskRun`.
2. `workbench_ask.AskRun.__init__`: system, history pairs, optional context block,
   question.
3. `AskRun.provider_turn`:
   - Re-checks the grant under the lock.
   - `openrouter_adapter.chat_completion` serializes the body.
   - `on_request` → `AskRun._record_request` → `workbench_requests.build_request_record`
     builds the record from that exact body.
4. `AskRun.record_turn`:
   - `settle_request(..., "returned")`.
   - `_record_response` keeps the original text from `ChatTurn.original_text`.
5. `AskRun.terminate` (display and history text named), or `dispatch_tools` followed by
   `_evaluate_repeat_guard`.
6. `LiveWorkbenchController.export_investigation`:
   - `questions[].requests/responses` and `request_content`.
   - `workbench_export.build_investigation_export` adds `build`, `solver_execution` and
     `evidence_summary`.
   - `render_investigation_markdown` writes section 9.
   - `validate_markdown_correspondence` checks the round trip.

---

## 6. Commands

```powershell
.\.venv\Scripts\ruff.exe check .
node --test tests/spec02/test_workbench_demo.mjs tests/spec02/test_workbench_2c02.mjs tests/spec02/test_workbench_2c03.mjs tests/spec02/test_workbench_2c1.mjs tests/spec02/test_workbench_2c2a.mjs
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="Agg"
.\.venv\Scripts\python.exe -m pytest tests/spec02/test_workbench_2c2a_guard.py tests/spec02/test_workbench_2c2a_sources.py tests/spec02/test_workbench_2c2a_requests.py tests/spec02/test_workbench_2c2a_context.py tests/spec02/test_workbench_2c1_parity.py -p no:faulthandler -p no:cacheprovider -q
node --test tests/browser/workbench_smoke.mjs
```

---

## 7. Known limits

- **Live behaviour is unverified.** Real OpenRouter behaviour with the corrected guard,
  suggestions and context blocks was not tested; only recording transports and the
  scripted double were used.
- **Reloads need a new approval.** Imports are rebuilt on each page load, so selections
  and the grant end with a reload.
- **Straight edges only.** Construction candidates on non-straight edges stay
  indeterminate (the pump has none).
- **Copy may fail.** Copy uses the browser clipboard. If the browser refuses, select the
  text instead.
- **Size limit, not truncation.** The context block refuses to send above 256 KiB.
  Choose a smaller option; nothing is truncated.
- **Exports contain engineering data.** Sanitized exports still include engineering
  names, values and the original replies. Review them before sharing.
