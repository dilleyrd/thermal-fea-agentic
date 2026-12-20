# Workbench 2C.2A.2 · Engineering information integrity and investigation reliability

Decisions AD-18 to AD-22 ([register](DECISIONS-2C.md)). Pre-change experiment baseline: `0234ad0` (2C.2A.1). No live model was called while building or checking this increment; every check used temporary data and scripted transports.

## What changed, in one paragraph each

- **Package readiness (WB-46).** An investigation can have finished its questions while its records are still being written. Results now appear at once with *Preparing investigation records…*; the same tab enables **Download ZIP** when the package is ready. A partial package downloads as `…-partial.zip` and lists its limitations; a failed package says so and names the run folder as the local recovery route. If status polling fails five times, **Refresh status** replaces the spinner.
- **Context measurement (WB-42).** The optional context block (object directory, earlier inspection results) is counted once, as *Optional context block*, in the preview, the admission check, every model call (including follow-ups) and the exports. When a profile sets a context capacity, the check now runs before **every** model call. A follow-up call that would not fit is not sent; completed evidence and usage are kept and the question ends with `context_budget_exceeded`.
- **Next-send preview (WB-43).** Context → *Planned context before next send* refreshes itself (Context open) after a question starts or ends, the draft or references change, a result is selected, the profile or sharing changes or the source is replaced. While it refreshes, or if a refresh fails, the old values are labelled out of date. The selected call in the request view does not move.
- **Execution path (WB-44).** One server classification: **Live via OpenRouter**, **Offline fixture**, **Simulated test provider** (an explicitly marked scripted double) or **Unknown transport** (any other injected transport). Header, assistant, Inspector, Investigations, records and exports use it. Simulated or unverified replies never credit the selected model.
- **Source first (WB-45).** Investigations → Configure starts with *Engineering model*: the open import when there is one, otherwise the open sample. Only question sets for that source are listed; with none, *Create from lines* and *Import JSON* are offered. Importing a set never changes the source.
- **Intent markers.** A reply ending `Result. [[thermalfea-intent: answer]]` (one exact token after prose on the last line) is now recognized as an explicit, noncanonical signal. The suffix is removed from the displayed text and from later history only; the original reply is unchanged. Marker text in code, quotes, mid-line or next to a word stays literal.
- **Inspection scope and diagnostics.** Every inspection result says what it covers (`scope`), that related objects are references only, and what an empty `missing` list means. Contacts state length, area basis and the derived resistance 1/(h·A) (not a solved result); exterior segments state their area basis; tabulated materials state their point domain and how it compares with the model's input temperatures (never the solved range); conditions state affected parts versus covered segments. The Object Inspector shows the same facts under *Engineering details*.
- **Evidence visibility.** For an imported source, each model call records which inspection results it carried (this question's earlier calls, earlier results supplied by policy) and which exist only locally, with the reason. Inspector → Context → a call → *Evidence in this call*; click an ID to see where it was recorded and **Back** to return.

## Model-visible changes

| Change | Reason | Before (`0234ad0`) | After | Reproducing test |
|---|---|---|---|---|
| Inline intent suffix in history | Eleven inline markers reached later requests | `Done. [[thermalfea-intent: answer]]` kept in later assistant history | `Done.` in later history; original kept | `test_workbench_2c2a2_intent.py::test_marker_replay_twelve_questions_on_an_import` |
| Inspection tool results | A part overview was read as "contact data unavailable" | No scope; contact without length or derivation | `scope`, `result_version`; contact `length_m`, `conductance_basis`, `resistance_derivation`; exterior `area_basis`; material `value_kinds`, table `domain`, `input_range_check`; condition coverage counts | `test_workbench_2c2a2_inspection.py` |
| Capacity before follow-up calls | The context block was not counted; only the first call was checked | Follow-ups never checked; the block absent from estimates | A call that cannot fit is not sent (only when a capacity is configured) | `test_workbench_2c2a2_context.py::test_wb42_followup_call_that_cannot_fit_is_not_sent` |
| Admission with a context block | As above | A request could be admitted although its block made it exceed the configured capacity | Refused before any call (`context_budget_exceeded`) | `…::test_wb42_capacity_counts_the_block_at_admission` |

Unchanged: system instructions, tool names, argument schemas and descriptions (catalog hash `c70d7d38f47b…`, inspection prompt hash `0e4daedfac5a…`), context defaults, limits and guards. Wall requests are byte-identical to the pre-refactor golden. An offline diff of the same scripted import conversation shows exactly the first two rows above and nothing else.

## Telling pre- and post-change investigations apart

- Export header: `export.mode` is the execution path (`simulated_test_provider`, `unknown_transport`, …) instead of always `live_openrouter`.
- `questions[].intent_signal.parser_policy` is `thermalfea-intent-parser/2` (absent before), or `/3` after the code-literal follow-up: /3 keeps an inline suffix literal when the last line is code (indented block, or a fence left open by character and length; decision basis `marker_text_inside_indented_code` or `marker_text_inside_open_code_fence`). Standalone lines behave the same in /2 and /3. Records are read as stored, never re-parsed.
- Inspection records and tool results carry `result_version: workbench-inspect-results/3`; facts `workbench-inspection/3`; sharing scope version 2.
- Request records of imported sources carry `evidence_visibility`; Markdown section 9 lists "Evidence in this call".
- Runner manifests carry `execution_path`; summaries report valid markers as canonical line / inline suffix / placement not recorded.

Older records stay readable: they are validated as before, never re-parsed, and the missing fields are shown as *not recorded*.

## Owner walkthrough (about 10 minutes, offline)

From the repository root in PowerShell:

```powershell
$tmp = Join-Path $env:TEMP ("thermalfea-2c2a2-" + [guid]::NewGuid().ToString("N"))
& .\.venv\Scripts\python.exe tests\browser\serve_import_mock.py $tmp pump 1.0
```

Open the printed URL. This uses temporary storage and a scripted provider whose fixed replies test the interface; they do not evaluate a model. (Optional: set `$env:MOCK_PACKAGE_DELAY = "3"` before starting to make the *Preparing* stage last three seconds.)

1. **Identity.** Choose **Assistant** and approve sharing. The header reads *● Simulated test provider*. Open **Investigations**: *Engineering model* is first and the loaded pump is selected; no question set is offered yet.
2. **Run.** **Import JSON** → `Pump-Smoke-2.json` (also in `tests/spec02/golden/pump-smoke-2.json`). Select **Current agent settings**, keep *Shared conversation* and one repeat. **Review**: the note says *Simulated test provider* and the model line says *simulated by the test provider*. Approve sharing, **Start**, and stay in the tab. Results appear; **Download ZIP** turns on by itself.
3. **Records.** Open the ZIP: `manifest.json` (`execution_path.key` = `simulated_test_provider`), `prompts.json`, `execution-summary.md` (header *SIMULATED (Simulated test provider)*) and `runs/p001/r001/investigation.json|.md`. Compare each reply's original text with the formatted text.
4. **Next question.** Close Investigations. In the assistant, send the first suite question. Open **Inspector → Context** before it finishes; select **Call 1**. While running, the plan lists the question as *excluded_in_progress*. After it finishes, the plan refreshes by itself to *1 included* and Call 1 stays selected.
5. **Evidence.** Send the second question. In the Inspector's question list choose Q2, then **Call 1**. *Evidence in this call* shows the earlier inspections as *recorded locally, not sent* (default policy). Click one: the banner shows where it was recorded; **Back** returns. Nothing is sent.
6. **Engineering detail.** In the Explorer select **stud_anchor**: *Engineering details* shows conductance 5000 W/(m²·K), area 0.0301593 m² (full 360° revolution) and resistance 0.00663146 K/W, *derived 1/(h·A) from inputs; not a solved result*. Select **casing**: section area 0.037378 m², *not a heat-flow area*. Stop the server with Ctrl+C.

**Expected observation.** Area check by hand: A = 2π·r·L with r ≈ 0.7400 m and L ≈ 0.0064865 m gives 0.03016 m²; R = 1/(5000 × 0.03016) ≈ 0.00663 K/W. **Questions.** What did the agent receive in Q2 about Q1's inspections? (Their IDs in Q1's answer text only, not their results.) Why is the casing's section area not the area heat flows through? (It is the r–z cross-section; heat crosses boundaries whose area is a surface of revolution.)

## Known limits

- Real OpenRouter behavior is unverified for every change above; the first post-change live comparison belongs to the owner.
- Runs, plans and status live in server memory; restart recovery from disk remains out of scope (the run folder is the local recovery route).
- The context capacity check uses the existing byte/4 estimate; it is not a tokenizer.
- The inline-suffix rule accepts only the exact canonical token; spacing or case variants stay literal and fall back to inference.
- The /3 code check is a conservative line reading, not a full Markdown parser: an indented last line after a list item and a blank line is kept literal (it may be a list continuation), and fence-like lines at any indent count as fences. Standalone marker lines still use the /2 fence-parity check.
- The input-temperature range compares constant inputs only; tabulated or formula boundary values are not included.
- Evidence visibility is recorded for imported sources (wall sources have no inspection records).
