# Specification 02 implementation plan

**Status (current; handoff in [docs/CONTINUE.md](docs/CONTINUE.md) → START HERE):**

- S0–S5 are complete and verified deterministically.
- S6 delivered E01, the external client, the frozen build, two live sets, the blind
  evaluation and the owner package.
- S7 (after set 3, deterministic only): budget estimation, authorization paths, pre-dispatch
  validation, recovery, E09 vertex edit, shapes, continuation, plots and side markers. See
  [docs/qualification/readiness-report-rev2.md](docs/qualification/readiness-report-rev2.md).
- **Live qualification below the release threshold** (sets 2 and 3: 9/12 automated). See
  [docs/qualification/live-results.md](docs/qualification/live-results.md) and
  [docs/CONTINUE.md](docs/CONTINUE.md).

**Governing text:** [02-ThermalFEA-Agentic-Engineering-v1.2.md](02-ThermalFEA-Agentic-Engineering-v1.2.md).
**Authorized foundation:** `f4fc756412290e6264fe96926643d9312529388c` (Specification 01 v1.1 plus
CR-01–CR-07). **Branch:** `spec02-agentic`, starting with `38bd994`, which preserves the
pre-existing Spec 01 freeze notes and adds the spec. The branch is pushed to origin (not merged). The Spec 01 plan and
traceability are archived in [docs/archive/](docs/archive/).

Owner decisions on 2026-12-15:

- **D1, provider.** Use the Anthropic API through the official `anthropic` SDK, model
  `claude-opus-5-5`, with a **USD 40 cap** across development smoke tests and live trials.
  Claude Code is the external MCP client.
- **D2, blind evaluation.** An isolated evaluator subagent prepares, seals and scores the four
  blind variants. Only their hashes enter the repo, and the primary agent never reads them.
  Report this as agent-prepared, not owner-prepared.

## 1. Assessment

**Entry state.** The source and tests at `38bd994` are byte-identical to `f4fc756`.
`ruff` is clean and the suite gives **3,125 passed, 0 failed, 0 skipped** in 171 s on Python
3.13.2, Gmsh 4.15.2, NumPy 2.5.4 and PySide6 6.12.0. The entry contract of §1 is
re-demonstrated by `tests/spec02/test_entry_contract.py` through `thermalfea.api` only.

**Reusable foundation.** The spec needs no new solver feature. Every engineering operation
maps to an existing public service:

| Need | Foundation service |
|---|---|
| Durable targets, ownership, adjacency, physical area | `define_selection_recipe` (status, owner and adjacent-owner predicates), `resolve_case`, `preview_selection`, `inspect_geometry`, `interface_inventory`, `coverage_audit` |
| Variants, parameters, templates | `define_configuration`, `materialize_configuration`, `instantiate_template`, `compare_configurations` |
| Preview, revision and staleness | `preview_edit`/`commit_preview`, `classify_impact`, `Document.revision` |
| Compiled-assignment verification | `readback_assignments`, `evaluate_readback` (F25) |
| Numerical verdicts | `measure`, `evaluate_criteria`, `record_verdict` (F22, F26), `Results.energy_balance` |
| Run identity | HDF5 `run_id`, `case_id`, `run_manifest`, `associations` |

**Gaps the foundation does not cover.** All of these sit above the API, with no solver or
schema change.

- A study record.
- An operation ledger with idempotency.
- Authority and approvals bound to a proposal.
- An isolated job queue.
- Mesh and time-sequence verification logic (M2).
- Threshold search (M3).
- Method packages.
- Replay.
- Report and claim checking.
- The desktop study workspace.
- Provider and MCP transports.

**Specification review.** Findings that shape the design:

1. **A03 overrides an older repo decision.** `docs/AGENTIC_DESIGN.md` decided "no embedded
   LLM chat inside Qt". A03 requires a desktop conversational path, and the spec governs. The
   provider sits behind an adapter and is optional.
2. **The approval channel matters.** A model writing "approved" must never authorize itself
   (§6, E12). Approvals therefore come only from:
   - a desktop action;
   - an MCP *elicitation* answered by the human in the client UI, where the client supports it;
   - a local analyst command;
   - a study envelope the analyst granted beforehand.

   No tool lets the agent approve.
3. **Live solver access must stay serialized.** The GUI's gmsh session is single-threaded
   (`gui/worker.py`). Agent solves therefore run in **subprocess workers** on frozen case files.
   This gives isolation, cancellation, reconnect after a crash and distinct outputs (A13), and
   leaves the GUI responsive.
4. **Python journals are deferred.** §5.2 is met by replaying recorded typed operations.
   J01 (Python export) stays optional and is scheduled last.
5. **3D readiness.** Every new tool speaks in recipes, parts, physical measures and quantities,
   never in curve tags or space dimension. Tags appear only as highlight handles, so the same
   tool contracts carry over to 3D surfaces.
6. **Some fixtures need preparation (E03, E21).** The closure's seat and seal land share the
   same two owners (casing, flange_inner). That makes them a genuine ambiguity once the names
   are removed, which suits E03. The E21 collar needs a fixture with an existing wall segment
   and one where a partition is required. Both are built from the slab or cooler templates.

## 2. Architecture

```text
thermalfea.study   (base install; no Qt, no LLM, no network)
  record     .tfstudy folder: study.json manifest, content-addressed model snapshots,
             runs/<run_id>/, reports/; atomic writes; schema "study/1"
  session    StudySession over a ModelStore (HeadlessStore | gui.DocumentStore):
             revision checks, operation ledger (key -> stored outcome), proposals, undo
  tools      ONE registry of typed operations (JSON-schema input, structured output,
             access class). Used by the MCP server, the desktop agent, the GUI buttons and replay
  inspect    compact model, geometry, selection and contact summaries with physical measures
  build      create from dimensions (rectangular slabs, annular tubes), packaged templates
  authority  §6 policy, approvals bound to proposal digest + revision + scope, budgets
  jobs       bounded queue of subprocess workers (python -m thermalfea.study.worker)
  checks     A15 findings, M2 balance/sequence checks, A26 requirement table, decision rules
  references independent analytical references (series slab, counterflow e-NTU)
  threshold  M3 bracket search
  methods/   M1-M4 versioned packages (method.json + instructions.md + regression cases)
  replay     A34 inspect / replay in an isolated study
  report     Markdown + CSV + evidence manifest; refuses claims that contradict verdicts
  review     U01-U05 owner review record (A35), independent of automated results
thermalfea.agent   (optional; [agent] extra provides anthropic)
  providers  ReasoningProvider protocol, AnthropicProvider, ScriptedProvider (offline)
  orchestrator  single lead agent loop; budgets, permissions and cancellation enforced here
  context    A23/A28 outbound payload builder with category preview and redaction
  mcp_server stdio MCP server (stdlib JSON-RPC); headless or attached to a desktop
  bridge     loopback desktop endpoint (127.0.0.1 + per-session token file)
thermalfea.gui.study_tools  Study dock: conversation, plan, decisions, proposals, jobs,
             requirements, evidence, replay; Study menu (new/open/resume)
```

**Authoritative model.** In the desktop, `gui.Document` is the single writer. Agent operations
work on a snapshot at revision *r*. They commit through `Document.edit`, so manual undo keeps
working, and only if the revision is still *r*. A conflict commits nothing. A headless MCP
server opens its own `HeadlessStore`. It cannot write to a study held by a desktop (lock file)
except through the bridge.

**Threads in the desktop.** The provider call runs on a Python thread. Tool handlers run on the
existing gmsh `SerialWorker` thread. Document reads and commits are marshalled to the GUI
thread, and the GUI thread never blocks on a tool. Solves run as subprocesses.

**Dependencies.** Base install: unchanged. `[agent]` extra: `anthropic>=2.21,<3`. The MCP
transport is a ~300-line stdlib implementation of protocol revision `2025-06-18`, with
`2025-03-26` and `2024-11-05` accepted on negotiation. It is tested against the real Claude
Code client. Trade-off: no SDK dependency or PyInstaller burden, in exchange for owning
protocol conformance. Conformance is covered by tests plus the real-client trial.

## 3. Milestones

| ID | Deliverable and exit evidence | Requirements |
|---|---|---|
| S0 | Entry checks, plan, logs, traceability skeleton | §1 |
| S1 | Study core: record, session, ledger, tools, inspect, build-from-text, authority, subprocess jobs, references, checks, report. Headless U01 (E02, E04) | A04–A11, A13, A15, A18, A19, A24, A25 |
| S2 | **Early desktop U01**: Study dock, scripted provider and real Anthropic provider, two-way selection, proposals, approve/reject, solve, independent check, reopen. Offscreen widget test plus walkthrough | A03, A10, A30–A33, E19 |
| S3 | MCP server, bridge, Claude Code configuration, context scope and data boundary | A01, A02, A04, A22, A23, A28; E01, E12, E17 |
| S4 | Methods M3/M4: cooler e-NTU, threshold search, sensitivity, budgets, multi-requirement table; closure ambiguity and collar | A12, A14, A16, A17, A20, A26, A27; E03, E05–E09, E13, E15, E16, E20, E21 |
| S5 | Replay, method governance, failure paths, verdict-only reporting, owner review record | A21, A24, A25, A34, A35; E08, E10, E11, E14, E22–E24 |
| S6 | Live trials (12, scored first-attempt), blind evaluation, §10 package, owner HTML walkthrough, packaging check, optional J01 | A29; E18; §9–§10 |

## 4. Verification strategy

- **Regression.** The foundation suite stays green at every commit (`scripts/check.ps1`). The
  test count never decreases.
- **Deterministic E01–E24.** Tests live in `tests/spec02/`. They use real public operations and
  real solves. The scripted provider drives the orchestrator only where a test exercises the
  conversation loop. Mock solver values are never used as evidence.
- **Independent references.**
  - Two-slab series resistance in closed form.
  - Counterflow e-NTU in `thermalfea.study.references`, cross-checked against
    `examples/oil_cooler`.
  - Threshold brackets checked by replaying the effective model through `thermalfea.api`
    outside the agent.
  - An independent subagent derives the cooler threshold reference without access to the
    implementation.
- **Rejecting a wrong answer.** E14 shows a converged solve with the wrong binding is refused.
- **Live and blind evidence.** These use the protocol in §9.1. They are recorded in
  `docs/qualification/` and reported separately from deterministic results.

## 5. Risks

| Risk | Mitigation |
|---|---|
| gmsh thread contention between the GUI and agent tools | Tools run on the existing gmsh SerialWorker; solves run in subprocesses |
| Ambiguous approval provenance from external clients | No approve tool; elicitation, desktop, CLI or a prior envelope only |
| MCP client incompatibility | Version negotiation tests plus a real Claude Code trial |
| Provider cost overrun | Usage logged per call; hard stop at the D1 cap |
| Prompt injection through model annotations (E12) | Annotations are returned as quoted data; authority lives only in the application |
| Scope size | U01 end to end first, then generalize. J01 last |
