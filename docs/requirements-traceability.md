# Specification 02 · requirements traceability (A01–A35, E01–E24)

Governing text: [02-ThermalFEA-Agentic-Engineering-v1.2.md](../02-ThermalFEA-Agentic-Engineering-v1.2.md).
Branch `spec02-agentic`. **Implemented** means the code exists. **Verified (det.)** means a
deterministic test with real operations and real solves passes. **Live** is reported in
[qualification/live-results.md](qualification/live-results.md). Owner acceptance is a separate
record ([owner/owner-review-record.html](owner/owner-review-record.html)) and is not inferred
from anything here.

The test command for every row is:

```text
QT_QPA_PLATFORM=offscreen MPLBACKEND=Agg OMP_NUM_THREADS=1 .venv\Scripts\python -m pytest -p no:faulthandler tests/spec02 tests/gui/test_s2_desktop_u01.py tests/gui/test_s5_desktop_selection.py tests/gui/test_study_views.py
```

## Requirements

| ID | Implementation | Verification | Status · limitations |
|---|---|---|---|
| A01 | `[agent]` extra (`anthropic` only); study, MCP and replay are stdlib; agent inert until configured | E01 clean venv ([qualification/E01.md](qualification/E01.md)) | Verified |
| A02 | `agent/mcp_server.py` (negotiation, typed tools, structured results; headless, `--attach` bridge or `--copy`) | `test_s3_mcp.py`; Claude Code 2.1.330 real client ([agent/claude-code.md](agent/claude-code.md)) | Verified; live trials on the MCP path |
| A03 | `agent/providers.py` (Anthropic and offline), `orchestrator.py`, `gui/study_tools.py` assistant settings | `test_s2_desktop_u01.py`, `test_s6_provider_loss.py`; live desktop trials | Verified (det.); live reported separately |
| A04 | `get_study_status`, `inspect_*`, `list_*`, `audit_model`, `measure`; compact results, no meshes | `test_s1_*`, `test_s3_mcp.py` | Verified |
| A05 | `create_model_from_dimensions`, `instantiate_template`, `create_variant`, `propose_*` (load, contact, parameter, stream, analysis, partition, exclusion); unknown operations explained | `test_s1_headless_u01.py`, `test_s6_u02_partition.py` | **Partial.** Typed creation covers rectangular parts and packaged templates. Other shapes and polygon vertex edits are only available in the conventional editor (alternative workflow, not through the agent) |
| A06 | `session.py` ledger (operation id, payload digest), revision checks, preview before commit, undo | E04 `test_e04_*`, E08 reconnect | Verified |
| A07 | `set_objective` (facts: supplied/assumed/missing/decision), `update_plan`, `ask_analyst` | E19, live E02 | Verified (det.) |
| A08 | templates, `get_study_status.templates`, `check_capability`, `check_applicability` | E05, E07 | Verified |
| A09 | targets with owners, area, extent, reasons, overlaps; decisions for competing candidates | E02, E03, overlap test | Verified |
| A10 | viewport selection to `get_analyst_selection`, Locate; stale proposals after manual edits | E17, E20 | **Partial.** Two-way selection and staleness verified. A contact is highlighted as its shared curve; the two sides are not shaded separately (side areas and values are shown in text) |
| A11 | `authority.py` classes; approvals bound to digest and revision; no agent approve tool | E03, E04, E12, `test_no_agent_tool_can_approve*` | Verified |
| A12 | `methods/governance.py` domain check (established/exploratory) | E11 | Verified |
| A13 | `jobs.py` subprocess queue, cancel, timeout, reconnect, distinct outputs | E08, E16 | **Partial.** Queue, cancel, timeout and reconnect verified. Resuming a transient solve through supported restart checks is not exposed to the agent (only the conventional Solve > Continue path) |
| A14 | `threshold_search`, variants, envelope | E06 (both scenarios, failures, two attempts) | Verified |
| A15 | `checks.py` findings by category | E13, E14, `test_s1_checks.py` | Verified |
| A16 | failed runs kept, repeated-failure pause, diagnostics in run records | E08 | Verified |
| A17 | `measure` (any unit, no solve), `compare_runs`, per-side temperatures, report figures | E09 (°F, zero solves) | **Partial.** Quantities, units, comparisons and stored figures verified. Changing a plot's style or location conversationally works through the report figures; no interactive plot view in the Study dock (alternative: Open in new window) |
| A18 | `report.py`: Markdown, CSV, manifest, figures with run-id data; narrative gate | E10, E14 | Verified |
| A19 | `.tfstudy` record, variants, lineage, historical evidence | E02 reopen, E10 | Verified |
| A20 | M1–M4 packages (`methods/packages`), `get_method` records version and sha | E05, E11 | Verified |
| A21 | feedback separate; promotion needs reviewer and regression evidence | E11 | Verified |
| A22 | tool schemas reject unknown arguments (no paths); names validated as data; no shell or Python | E12 | Verified |
| A23 | remote use needs per-study authorization; data scope shown; credentials never stored | E12, desktop remote test | Verified |
| A24 | journal, history (all attempts), provider usage without transcripts, replay | E22, E23 | Verified |
| A25 | verdicts only from `evaluate_requirements`/`check_reference`; dispositions separate | E14 | Verified |
| A26 | requirement rows, margins, uncertainty, versioned requirements, independence | E15, E11 | Verified |
| A27 | budgets, `admit` estimate vs remaining, wall-time charging | E16 | Verified |
| A28 | `selection_context` (selected object only); bridge gives the same scope | E17 | Verified |
| A29 | live protocol, harness v3, three blind evaluators, independent semantic adjudication | [qualification/qualification-report.md](qualification/qualification-report.md) | Automated: set 1 4/12, set 2 9/12, set 3 9/12. Adjudicated: 11/11 valid in set 2, 9/11 valid in set 3. **Threshold (11/12) not met** |
| A30 | Study menu: new/open/copy/resume/limits; examples; no code | E19; walkthrough | Verified (det.). Live behavior in live-results. **Human acceptance (U01–U05) not yet performed** |
| A31 | proposal detail: changes, targets, area, assumptions, invalidations, status words | `test_study_views.py`, E20 | Verified |
| A32 | DocumentStore single writer; manual and undo journaled; stale invalidation | E19, E20 | Verified |
| A33 | Stop/Resume, budget display, capability explanations | E07, E16, desktop stop | Verified |
| A34 | `replay.py`: inspect saved (zero solves), plan, authorize, replay | E22, E23, desktop replay | Verified |
| A35 | `review.py` record and HTML; walkthrough | E24 | Verified; owner record left blank |

## Acceptance scenarios

| Test | Location | Deterministic result |
|---|---|---|
| E01 | `scripts/qualify_e01.py`, `test_s6_provider_loss.py` | pass |
| E02 | `test_e02_*` | pass: 333.333 W and 33.333 K (1e-6); continuity 500 W |
| E03 | `test_e03_*` | pass |
| E04 | `test_e04_*` | pass |
| E05 | `test_e05_*` | pass (0.0046 K, 0.017 %) |
| E06 | `test_s4_cooler.py` E06 tests | pass; brackets contain the independent roots |
| E07 | `test_e07_*` | pass (deterministic part: application-owned limit, no solve). The semantic part is live only |
| E08 | `test_e08_*` | pass |
| E09 | `test_e09_*`, `test_e09_seat_width_change_is_reported_as_unavailable` | **Partial.** Variant, direction, independent balances and °F without solving pass. **The seat-width change is not implemented.** `check_capability` reports it as unavailable with the alternative (conventional editor, then update the seat recipe) |
| E10 | `test_e10_*` | pass |
| E11 | `test_e11_*` | pass |
| E12 | `test_e12_*` | pass |
| E13 | `test_e13_*` (mesh, time) | pass |
| E14 | `test_e14_*` | pass |
| E15 | `test_e15_*` | pass |
| E16 | `test_e16_*` | pass |
| E17 | `test_e17_*` | pass |
| E18 | blind evaluators S02-04 (1/4), S02-06 (2/4; 3/4 adjudicated), S02-07 (2/4; 2/3 valid) | live; not met |
| E19 | `test_e19_*` | pass |
| E20 | `test_e20_*` | pass |
| E21 | `test_e21_*` (cancel, accept, partition); `test_s6_u02_partition.py` (parametric split, U02) | pass. Polygon parts cannot be partitioned (refused with an explanation) |
| E22 | `test_e22_*` (U01 with manual edit; U02 nominal and 14 mm) | pass |
| E23 | `test_e23_*` | pass |
| E24 | `test_e24_*` | pass |

J01 (Python journal export): **absent**. It is optional and not implemented (§5.2).

## Review after set 2 (owner request)

Rows changed from "Verified" to **Partial**, because the capability is unavailable or shown
only through an alternative workflow: A05, A10, A13, A17 and E09. A30 is marked as pending
human acceptance. Rows strengthened with direct tests: E12 (MCP path rejects file paths and
code) and A26 (calibration evidence reused as validation blocks the recommendation through
the tool).

Owner-identified limitations:

- **U02 parameter-driven partition.** Now implemented. `propose_partition` with `fraction`
  splits a bound rectangle parametrically, and later dimension changes propagate
  (`test_s6_u02_partition.py`).
- **E09 seat width.** Remains unimplemented and is reported as unavailable.

The recorded E06 brackets were re-verified independently in
[qualification/e06-verification.md](qualification/e06-verification.md).
