# Agentic ThermalFEA — Gemini Antigravity Guidelines

Read and follow **`AGENTS.md`** in the repository root as the canonical shared guide for this
repository (shared across Gemini Antigravity, Claude Code, and OpenAI Codex).

## Core Design Intent (Summary)

- **Personal learning and portfolio project:** Optimize for clarity, maintainability,
  demonstrability, and ease of understanding.
- **Keep it simple:** Prefer straightforward implementations, minimal dependencies and
  abstractions, and reuse of existing code. Avoid speculative extensibility, enterprise
  infrastructure, comprehensive qualification systems, or work outside the requested increment.
- **Protect what matters:** Preserve numerical correctness, human control of consequential
  changes, credential protection, and inference spending limits.
- **End every increment cleanly:** Provide a concise explanation of the architecture, modified
  files, principal functions, and execution flow; identify the code the owner should read; and
  include a short exercise demonstrating the new capability. Stop at increment completion and
  record additional opportunities in the **Backlog** section of `docs/CONTINUE.md`.

## Selective Subagent Delegation (Antigravity)

- Use `invoke_subagent` selectively for isolated, well-scoped tasks when economical (e.g.,
  `Model="flash"` for bounded modules, tests, or read-only `TypeName="research"` surveys;
  `Model="flash_lite"` only for small additive edits in 1–3 files with exact signatures).
- Keep architecture, physics/numerical core, authorization/safety gates, and final review on
  the primary agent.
- Review every subagent diff directly, run lint/tests yourself, and append a single concise row
  to `docs/subagent-log.md` (`Task | Model | Outcome | Lesson Learned`).

## Key Technical Reminders

- **Virtual environment:** Use `.venv\Scripts\python.exe`, `.venv\Scripts\pytest.exe`, and
  `.venv\Scripts\ruff.exe` only.
- **Windows offscreen tests:** Run pytest with `QT_QPA_PLATFORM=offscreen`, `MPLBACKEND=Agg`,
  `OMP_NUM_THREADS=1`, and `-p no:faulthandler -p no:cacheprovider`.
- **Preserved invariants:** SI internal units (kelvin), American `"color"`, no `print()` in
  `src/`, `ruff` clean (line length ≤ 100), `tests/unit/test_layers.py` clean, never weaken
  verification tests, never push or merge to `main` without owner authorization.
