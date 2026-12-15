# Continue — Specification 02 (agentic application)

**Branch** `spec02-agentic` (local only; not pushed). **Foundation** `f4fc756` (Spec 01 v1.1,
frozen; its notes are archived in [archive/](archive/)). **Plan** [../PLAN.md](../PLAN.md).
**Spec** [../02-ThermalFEA-Agentic-Engineering-v1.2.md](../02-ThermalFEA-Agentic-Engineering-v1.2.md).
**Delegation log** [subagent-log.md](subagent-log.md). **Entry checks**
[qualification/entry-checks.md](qualification/entry-checks.md).

## Owner decisions (2026-12-15)

- **D1.** Anthropic API through the `anthropic` SDK, model `claude-opus-5-5`, with a **USD 40
  cap** for development smoke tests and live trials combined. Claude Code is the external MCP
  client.
- **D2.** Blind variants are prepared and scored by an isolated evaluator subagent. The
  primary agent never reads them, and the report labels them agent-prepared.

## Spend ledger (estimated from reported usage × published prices)

| Date | Purpose | Calls | Est. USD |
|---|---|---|---|
| 12-15 | Dev smoke, headless U01, Opus 5.5 | 15 | 0.80 |

## Commits

| Commit | Content |
|---|---|
| `38bd994` | Pre-existing Spec 01 freeze notes plus the spec text |
| `74d6149` | S0: plan, entry checks (5 passed), log |
| `5203e51` | S1: `thermalfea.study` core |
| `f8fd694` | S2+S3: desktop Study workspace, providers, orchestrator, MCP server, overlap fix |

## Architecture map (new code)

- `src/thermalfea/study/`: base install, no Qt, LLM or network.
  - `record.py`: the `.tfstudy` folder and manifest.
  - `session.py`: revision-checked proposals, operation ledger, variants and manual-edit
    journal.
  - `authority.py`: policy classes, approvals, envelopes and budgets.
  - `jobs.py` + `worker.py`: subprocess solves.
  - `tools.py`: **the single tool registry**.
  - `build.py`, `inspect.py`, `checks.py`, `references.py`, `methods/` (M1–M4 plus
    `refcheck`), `templates/`, `report.py`, `analyst.py` (analyst-only actions) and `cli.py`
    (`thermalfea-study`).
  - `threshold.py`: M3 search. **Uncommitted, in progress.**
- `src/thermalfea/agent/`
  - `providers.py`: offline (scripted) and Anthropic providers.
  - `orchestrator.py`
  - `mcp_server.py` (`thermalfea-mcp`)
- `src/thermalfea/gui/`
  - `study_tools.py`: controller, DocumentStore and loopback bridge.
  - `study_views.py`: the dock widget, delegated as S02-02.

## Test status

- Full suite at `f8fd694`, before the overlap fix: **3,171 passed**.
- `tests/spec02`: 27 passed.
- `tests/gui/test_s2_desktop_u01.py`: 3 passed.
- `tests/gui/test_study_views.py`: 17 passed.

## Next actions

1. **S4 cooler**
   - Wire `threshold.py` into a `threshold_search` tool, with an envelope required.
   - Add E05: run `check_reference counterflow_entu` on the template at 50 divisions.
   - Add E06 and E15, plus the E16 controlled clock.
   - Validate the template's nominal outlet of ≈ 322.06 K before searching.
2. **S4 closure**
   - E03/E20: ambiguous joint in `pump_closure_unlabeled`, pick in the viewport, headless
     with explicit ids.
   - E09: 0.1× seat, °F without solving, seat width.
   - E21: collar exclusion.
3. **E07**: the transport-limit refusal (M3/M4 text exists; needs a test).
4. **S5**: replay (A34), method governance (A21), E08/E10/E11/E13/E14/E22–E24, and the owner
   review record (A35).
5. **S6**: live trials, blind evaluation, the §10 package, the owner HTML walkthrough,
   packaging, and the frozen-exe worker command (`jobs.worker_command` expects
   `thermalfea-cli.exe study-worker`, which `cli.py` lacks).

## Gotchas

- Use `threading.get_ident()`, not `QThread` wrapper identity, to detect the GUI thread
  (PySide returns a new wrapper each time).
- `QUndoStack` emits `model_changed` before moving its index. `DocumentStore` recognises an
  undo by its effect on the model.
- GUI tests must `document.mark_saved()` before `window.close()`, or an offscreen modal dialog
  hangs the test.
- Inline (threaded=False) agent events arrive through queued signals, so use
  `qtbot.waitUntil`.
