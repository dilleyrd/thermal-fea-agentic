# ThermalFEA — current handoff

Start with [project direction](../PROJECT_DIRECTION.md) and [working instructions](../AGENTS.md). Work only on the owner's current request. If no increment is assigned, there is no standing implementation queue.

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

The [previous handoff](CONTINUE-spec02.md) is a historical snapshot. Its task lists and spending figures are inactive.
