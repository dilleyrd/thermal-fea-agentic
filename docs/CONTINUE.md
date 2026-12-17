# ThermalFEA — current handoff

Start with [project direction](../PROJECT_DIRECTION.md), [2C architectural decisions](DECISIONS-2C.md) and [working instructions](../AGENTS.md). Work only on the owner's current request. If no increment is assigned, there is no standing implementation queue.

## Starting point for the portfolio phase

The reviewed branch was `spec02-agentic` at `ccd55d9`. Check the current checkout before relying on this snapshot. The [readiness report](qualification/readiness-report-rev2.md) records the Windows build at `cfbff64` and 3,265 passing automated tests. The last live set scored 9/12 against 11/12. Later deterministic fixes did not establish a new live score. Owner and engineering acceptance remain unclaimed.

The former gate is retired for portfolio work. Preserve all trial records and adjudications. Do not schedule another qualification set, spend remaining historical funds, or fill in acceptance forms.

## A short route through the code

For a first learning session, follow a request to change the thermal contact conductance between two slabs.

1. [Desktop study controller](../src/thermalfea/gui/study_tools.py) connects the study and assistant.
2. [Orchestrator](../src/thermalfea/agent/orchestrator.py) sends context and available tools to the [provider](../src/thermalfea/agent/providers.py). At this baseline the embedded remote path uses Anthropic.
3. [Tool registry](../src/thermalfea/study/tools.py) handles the proposed contact change. [Analyst actions](../src/thermalfea/study/analyst.py) and [authority checks](../src/thermalfea/study/authority.py) keep permission separate from the model.
4. [Solve jobs](../src/thermalfea/study/jobs.py) run the analysis. Trace the result back through the orchestrator to the desktop. Ask which observations came from the solver and which came from the assistant.

Optional later work includes a guided wall exercise, OpenRouter integration and a small model comparison, each requested separately. One known edge case is a search starting with fewer remaining solves than estimated. Revisit if it affects a demonstration. Preserve the solve limits.

**Workbench Increment 1 backlog note (`workbench-web`):** Before adding live multi-request mutations or solver runs to a browser server (Increment 2+), investigate process-wide `GmshSession` ownership and concurrency (how geometry builds serialize across HTTP threads, background jobs, and any concurrent desktop process). Increment 1 remains read-only and single-user on `127.0.0.1`.

**Workbench Increment 2A minor visual backlog (`workbench-web`):** At `1366×768`, `Insulated edge 1` slightly elides in Model Explorer next to `explicit q = 0` (fits cleanly at `1920×1080` or wider splitter), `Return to review ↓` remains visible in the composer status bar even when the active decision card is already scrolled into view, and the scripted demo's explicit-increase wording (`"from 1,000 to 2,000"`) can be tightened separately if needed.

**Workbench Increment 2B / 2B.2 status (`workbench-web`):** Read-only `Live · OpenRouter` conversation mode for the two built-in sample walls (`wall`, `wall_asymmetric`) is implemented with safe Markdown rendering, configurable per-question model/tool limits, grouped per-question Activity with sanitized expandable arguments/results and rejection-to-recovery linking, explicit calculation-basis attribution (`Joint temperature drop`, literal executed case vs. assistant `basis_note`), per-question cost/time/token summaries, and UTF-8 largest-remainder Input context breakdowns (see [Workbench 2B / 2C.0 Owner Guide](workbench-2b-guide.md)).

**Workbench Increment 2C.0 / 2C.0.1 status (`workbench-web`):** Implemented the 7-tab observational **Agent Inspector** (`Overview`, `Execution`, `Context`, `Tools`, `Usage`, `Profiles & settings`, `Export`), persistent versioned **Agent Profiles** (`workbench_profiles.py`, never auto-selected/activated), explicit model switching (**Continue** default vs. **Clear & switch**) and independent **Clear conversation**, deterministic history projection (`full` default, `recent`, `current_only`) with pre-send capacity checks, ordered **multi-object references**, server-owned monotonic event stream (`workbench-event/1`) with `POST /api/live/events` polling and WB-18 interrupted accounting, **AD-01** owner-managed advisory billing (no mandatory local USD cutoff or `/api/v1/key` prerequisite), and canonical **`thermalfea-investigation/1`** JSON & Markdown exports (`workbench_export.py`). Increment **2C.0.1** closed WB-19 (unsaved-edit guard + saved revision/fingerprint activation binding), WB-20 (unified conversation reset clearing drafts/chips/previews + epoch/conversation-ID async staleness guards), WB-21 (accurate `requested_model` vs. `provider_reported_model` and `exact_match`/`accepted_canonical_variant`/`mismatch`/`unreported` status without fabricating confirmation), and WB-22 (18-check cross-record export consistency validator preserving legitimate incomplete exports). Verified offline with synthetic transports, golden exports, Workbench/layer regression tests, and live Chrome browser review (`1366×768` and `1920×1080`). Real live OpenRouter inference under 2C.0/2C.0.1 remains owner-operated and untested here. Next planned increment (only when explicitly requested): 2C.1+ (general authorized sources, additional engineering tools, proposals/solver integration).

The [previous handoff](CONTINUE-spec02.md) is a historical snapshot. Its task lists and spending figures are inactive.
