# ThermalFEA project direction

ThermalFEA is a personal learning project and a professional portfolio demonstration. The owner should be able to explain how an engineering request becomes a series of tool calls, what the solver establishes and where human judgment enters the process. This is an educational application with no claim of suitability for production or safety-critical work.

## What success looks like

In order of priority (see [2C decision register](docs/DECISIONS-2C.md)): engineering accuracy and traceability, developer learning and observability, experimentation and extensibility, portfolio presentation, engineering usability, then commercial optimization. The owner works part time. Prefer an increment they can inspect and try in one sitting. A feature that adds more explanation and maintenance than learning value can wait.

A good demonstration lets a visitor ask a design question in ordinary language, inspect a proposed change, see a numerical result and check it independently. The owner should be able to point to the code responsible for each step.

## Current scope

| Area | Direction |
|---|---|
| Browser Workbench & Agent Inspector | Primary interactive portfolio and learning workspace for agentic experiments on `workbench-web` (see [docs/DECISIONS-2C.md](docs/DECISIONS-2C.md)). Keep one server-owned execution event stream and explicit user model/profile control. |
| Desktop application & CLI | Preserved and maintained for full modeling, study management, and finite-element solving. |
| Engineering core | Reuse the solver, model, selection, validation and study tools. Keep engineering calculations and verdicts in the application. |
| Analyst control | Preserve approval of consequential changes, visible targets and units, cancellation, remote-data consent, credential protection and finite execution guards. Never give the model approval authority. On the Workbench, billing oversight belongs to the owner via OpenRouter (AD-01); local dollar displays are informational rather than mandatory spend cutoffs. |
| Existing advanced features | Maintain compatibility. Freeze expansion of external MCP clients, authorization policies, replay, method libraries, advanced geometry and restart unless specifically requested. |
| Project operations | Keep packaging for requested milestones. Preserve historical trials and simulated analyst code. Retire routine live qualification, adjudication and formal owner sign-off. |
| Future experiments | OpenRouter is the intended sole embedded remote provider. Keep offline use. Migration and comparisons require separate requests. Defer 3D, additional agent runtimes and evaluation infrastructure. |

Freezing a capability leaves it available. Do not delete working code, remove tests, weaken safeguards or hide tools simply to meet a size target. If a simpler interface is needed, start with the specific obstacle observed during a demonstration.

## Engineering exercises

Assume basic heat transfer, elementary algebra and introductory FEA. Define specialized terms. Supply material data, geometry, units, assumptions and any needed coefficients. Use familiar textbook problems or small design decisions for every human-facing test, comparison and walkthrough. Use these same examples for automated engineering cases where practical. Internal software tests can address implementation details.

| Suggested exercise | Question | Independent check | Agent behavior to watch |
|---|---|---|---|
| Composite wall | How much heat passes through two layers at fixed face temperatures? | For steady 1D conduction with insulated edges, add layer resistances L/(kA) and any specified contact resistance 1/(h_c A). Divide the temperature difference by total resistance. | Creates the model from dimensions and distinguishes watts from watts per square metre. |
| Electronics cooling | Does poorer contact push a heated component above its temperature limit? | For uniform heat flow through one path, the interface temperature jump is Q/(h_c A). Halving conductance doubles this jump at fixed power and area. Include other resistances when checking absolute temperature. | Identifies the correct interface, requests approval and compares temperatures with the original case. |
| Double-pipe cooler | What oil flow meets an outlet-temperature limit? What changes with a 20% lower oil-side film coefficient? | With negligible external losses, compare heat lost and gained using mass flow × specific heat × temperature change. Check that the two flow endpoints straddle the temperature limit in each scenario. | Plans a bounded search, respects the approved budget and reports uncertainty or incomplete work. |

These are teaching targets. Confirm each workflow in the current GUI before advertising it as available. A heat balance alone cannot establish the correct flow threshold.

For each walkthrough, include a labeled sketch, a design question, all inputs, an intuitive prediction and a worked check. Give exact GUI steps and a prompt, identify what to review before approval, and explain the result and a likely mistake. End with one question about what the agent did and one about the physics. Keep code, JSON and internal records out of the evaluator's path. Put optional developer notes separately.

## Evidence and comparisons

Specifications 01 and 02 remain engineering references. This direction supersedes their conflicting process and release requirements. Preserve the original 9/12 set-3 result against the original 11/12 threshold. It remains a failed historical qualification. It does not gate portfolio work. Never infer human acceptance from tests.

For a requested comparison, start with one familiar case and two models. Use fresh studies, identical starting inputs, prompt, tools, limits and approval policy. Keep the desktop controller fixed and record the actual model, any fallback, human interventions and failures. Compare engineering correctness, tool choice, time and cost. Mark unknown costs as unknown. Distinguish a client failure from a wrong engineering answer. A few runs support observations about those runs only. A small table and a sentence per run are enough.

See [agent instructions](AGENTS.md) for development practice, [2C architectural decisions](docs/DECISIONS-2C.md) for the Workbench decision register, and [current handoff](docs/CONTINUE.md) for the baseline.
