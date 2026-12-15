# ThermalFEA — Gemini Antigravity

Follow [AGENTS.md](AGENTS.md), [PROJECT_DIRECTION.md](PROJECT_DIRECTION.md) and [docs/CONTINUE.md](docs/CONTINUE.md) before planning work. Keep changes to project policy in those shared files.

## Antigravity-specific notes

- Use `invoke_subagent` selectively for isolated, well-scoped tasks when economical (`Model="flash"` for bounded modules, tests or read-only `TypeName="research"` surveys; `Model="flash_lite"` only for small additive edits in 1–3 files with exact signatures). Keep architecture, physics/numerical core, authorization/safety gates and final review on the primary agent.
- Review every subagent diff directly, verify it independently, and append one UTF-8 row to [docs/subagent-log.md](docs/subagent-log.md) when work was delegated.
