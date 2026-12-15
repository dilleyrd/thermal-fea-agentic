# Cooler threshold task: manual vs assisted (§10)

Data: [manual-vs-assisted.json](manual-vs-assisted.json), from `scripts/compare_manual_assisted.py`.

| Workflow | Who did it | Solves | Elapsed | Interventions | Result |
|---|---|---|---|---|---|
| Manual (scripted) | The coding team's bisection through `thermalfea.api` | 10 + 10 | about 0.4 s each scenario (in-process) | none recorded | Brackets [0.0023125, 0.0023242] and [0.0019141, 0.0019258] kg/s |
| Assisted, E06-1-v2 | Desktop agent with the simulated analyst | 26 | 145 s | 5 analyst actions (envelope grant, replies) | Brackets of 1.56e-5 kg/s around the same roots, plus a reference check, applicability, mesh check and report |
| Assisted, E06-2-v2 | Claude Code (MCP) with the simulated analyst | 23 | 122 s | 4 | Same |

The assisted path spends most of its time on model latency and worker process start-up. It
does extra verification work the script does not do. Both find the crossings that the
independent reference places at 0.0023195 and 0.0019199 kg/s. Corrections and introduced
errors: none in either assisted run. The manual script encodes the method; it does not
measure analyst time. **No productivity conclusion is drawn** (§10).
