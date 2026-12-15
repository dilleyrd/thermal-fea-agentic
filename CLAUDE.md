# Agentic ThermalFEA — Claude Code Guidelines

Read and follow **`AGENTS.md`** in the repository root as the canonical shared guide for this
repository (shared across Claude Code, OpenAI Codex, and Gemini Antigravity).

## Core Design Intent (Summary)

- **Personal learning and portfolio project:** Optimize for clarity, maintainability,
  demonstrability, and ease of understanding.
- **Keep it simple:** Prefer straightforward implementations, minimal dependencies and
  abstractions, and reuse of existing code. Avoid speculative extensibility, enterprise
  infrastructure, comprehensive qualification systems, or work outside the requested increment.
- **Protect what matters:** Preserve numerical correctness, human control of consequential
  changes, credential protection, and inference spending limits.
- **End every increment cleanly:** Summarize architecture, modified files, principal functions,
  execution flow, key code for the owner to read, and a short exercise demonstrating the new
  capability. Stop at increment completion and record further opportunities in the **Backlog**
  section of `docs/CONTINUE.md`.
- **Selective delegation:** Use Claude Code subagents selectively for isolated tasks when
  economical, review all subagent changes directly, and add a brief row to
  `docs/subagent-log.md` (`Task | Model | Outcome | Lesson Learned`).
