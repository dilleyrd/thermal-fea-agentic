# ThermalFEA — Claude Code

Follow the shared instructions below. Read [PROJECT_DIRECTION.md](PROJECT_DIRECTION.md), [docs/DECISIONS-2C.md](docs/DECISIONS-2C.md) and [docs/CONTINUE.md](docs/CONTINUE.md) before planning work. Keep changes to project policy in the shared files.

@AGENTS.md

## Claude-specific notes

- Use subagents selectively for isolated, well-scoped tasks when economical (smaller models for bounded modules, tests, or read-only codebase surveys). Keep architecture, physics/numerical core, authorization/safety gates, and final review on the primary agent (Opus 5.5).
- Inspect every delegated diff directly, verify it independently, and append one compact UTF-8 row to [docs/subagent-log.md](docs/subagent-log.md) when work was delegated.
- On Windows, run `.venv\Scripts\python.exe`, `.venv\Scripts\pytest.exe`, `.venv\Scripts\ruff.exe`, and `node` directly; isolate `APPDATA` / `XDG_CONFIG_HOME` (or pass `profile_store_path`) in Workbench tests and fixture launches so the owner's real profile store is never touched.
