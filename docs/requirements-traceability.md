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
| A05 | `create_model_from_dimensions` (rectangles, polygons, circles), `instantiate_template`, `create_variant`, `propose_*` (load, contact, parameter, stream, analysis, partition, exclusion, vertex edit); unknown operations explained | `test_s1_headless_u01.py`, `test_s6_u02_partition.py`, `test_s7_shapes.py`, `test_s7_seat_width.py` | Verified. Polygon and circle parts are created from typed dimensions (self-intersection and zero-radius refused). `propose_vertex_edit` moves polygon vertices and keeps associations: role-defined targets re-resolve, and geometry-bound targets follow their operation (domains) or their moved end points (boundaries). Every target whose area changes is listed for approval. Remaining limit: polygon parts cannot be partitioned (E21) |
| A06 | `session.py` ledger (operation id, payload digest), revision checks, preview before commit, undo; `reconcile_interrupted` on server start | E04 `test_e04_*`, E08 reconnect, `test_s7_recovery.py` | Verified. A killed server restarted on the same study replays committed operation ids without a second effect. An operation interrupted after it changed the study is closed as committed; one interrupted before any effect is cleared for a safe retry. Both are listed in `get_study_status` |
| A07 | `set_objective` (facts: supplied/assumed/missing/decision), `update_plan`, `ask_analyst` | E19, live E02 | Verified (det.) |
| A08 | templates, `get_study_status.templates`, `check_capability`, `check_applicability` | E05, E07 | Verified |
| A09 | targets with owners, area, extent, reasons, overlaps; decisions for competing candidates | E02, E03, overlap test | Verified |
| A10 | viewport selection to `get_analyst_selection`, Locate with per-side markers; stale proposals after manual edits | E17, E20, `test_a10_locate_labels_both_sides_of_a_contact` | Verified. Locate on a contact draws the shared curve and one labelled marker inside each side's part (part name and side area). Sides are marked, not area-shaded |
| A11 | `authority.py` classes; approvals bound to digest and revision; no agent approve tool | E03, E04, E12, `test_no_agent_tool_can_approve*` | Verified |
| A12 | `methods/governance.py` domain check (established/exploratory) | E11 | Verified |
| A13 | `jobs.py` subprocess queue, cancel, timeout, reconnect, distinct outputs; `continue_run` restart | E08, E16, `test_s7_continue.py` | Verified. `continue_run` extends a complete transient run to a later end time from its stored state (restart checks of the solver apply). With a fixed step it equals one uninterrupted run (relative difference 1e-9). An earlier end time is refused, and the original run is unchanged |
| A14 | `threshold_search`, variants, envelope; requirement validated before any solve | E06 (both scenarios, failures, two attempts), `test_s7_budget.py` | Verified. Malformed requirements (unknown quantity or source, wrong fields, non-inequality operator, non-finite limit, wrong unit family) are refused before dispatch: no run and no budget used (the E06-2-v3 observation) |
| A15 | `checks.py` findings by category | E13, E14, `test_s1_checks.py` | Verified |
| A16 | failed runs kept, repeated-failure pause, diagnostics in run records | E08 | Verified |
| A17 | `measure` (any unit, no solve), `compare_runs`, per-side temperatures, report figures, `plot_quantity` | E09 (°F, zero solves), `test_s7_plots.py` | Verified. `plot_quantity` plots a stored history in any unit with a requirement line, with no solve. Its output is a byte-deterministic PNG and CSV tagged with the run id and stored in the report. There is no embedded interactive plot panel in the Study dock: figures open as files |
| A18 | `report.py`: Markdown, CSV, manifest, figures with run-id data; narrative gate | E10, E14 | Verified |
| A19 | `.tfstudy` record, variants, lineage, historical evidence | E02 reopen, E10 | Verified |
| A20 | M1–M4 packages (`methods/packages`), `get_method` records version and sha | E05, E11 | Verified |
| A21 | feedback separate; promotion needs reviewer and regression evidence | E11 | Verified |
| A22 | tool schemas reject unknown arguments (no paths); names validated as data; no shell or Python | E12 | Verified |
| A23 | remote use needs per-study authorization; data scope shown; credentials never stored | E12, desktop remote test | Verified |
| A24 | journal, history (all attempts), provider usage without transcripts, replay | E22, E23 | Verified |
| A25 | verdicts only from `evaluate_requirements`/`check_reference`; dispositions separate | E14 | Verified |
| A26 | requirement rows, margins, uncertainty, versioned requirements, independence | E15, E11 | Verified |
| A27 | budgets, `admit` estimate vs remaining, wall-time charging; `budget.py` estimator, `estimate_budget`, recommended envelope with contingency | E16, `test_s7_budget.py`, `test_s7_harness_authorization.py` | Verified. The estimator counts the solves for searches (samples plus bisections per crossing), single runs and refinements. The recommended authorization adds 25 % contingency and 2 retries, and lists every resource limit it would exceed. Only an explicit analyst grant raises a limit, and only to the amount authorized; a text answer grants nothing |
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
| E06 | `test_s4_cooler.py` E06 tests | pass; brackets contain the independent roots; the envelope decision states the 10-solve estimate and recommended grant |
| E07 | `test_e07_*` | pass (deterministic part: application-owned limit, no solve). The semantic part is live only |
| E08 | `test_e08_*` | pass |
| E09 | `test_e09_*`, `test_s7_seat_width.py`, `test_e09_seat_width_change_is_reported_as_supported` | pass. The seat narrows by moving two casing vertices (r = 685 to 665 mm). The preview shows the seat area change (exact to 1e-6), the unchanged seal land, and the ambient film that now covers the exposed flange top (as an analyst decision). After approval the seat law (3000 W/(m²·K)) is kept, the solve completes, the seat heat decreases and the baseline run becomes historical |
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

## Review after set 3 (owner decisions, deterministic work only)

No paid live trials were run, and the recorded qualification results and adjudications are
unchanged. Rows moved from **Partial** to Verified, each by direct deterministic tests:
A05, A10, A13, A17 and E09. New regression coverage:

- budget estimation and authorization: `test_s7_budget.py`;
- harness authorization paths and client-failure diagnostics:
  `test_s7_harness_authorization.py`;
- session recovery: `test_s7_recovery.py`.

These rows demonstrate deterministic behavior only. A29 and E18 (live qualification) are
unchanged: the 11/12 threshold is not met.
