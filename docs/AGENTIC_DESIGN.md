# Agentic ThermalFEA — Design & Roadmap

Working design document for restructuring ThermalFEA around a tight human–agent collaborative workflow.

## 1. Core Decisions Made

1. **Integration Architecture — MCP Server + Live GUI Bridge:**
   ThermalFEA exposes a headless MCP server (`thermalfea.agent`) that pairs with external AI agents (Gemini / Antigravity, Claude, IDE clients) while syncing live with the PySide6 desktop window over a local IPC bridge (`Document.edit()` + viewport highlights + bidirectional selection). No embedded LLM chat/provider framework inside Qt.
2. **Target User — Broader Mechanical Engineers:**
   Actively guide generalist mechanical engineers through thermal idealizations (planar vs. axisymmetric, 3D-to-2D approximations, adiabatic cut planes), convection correlation selection (matching geometry/flow regime, checking $Re/Ra/Pr$ validity, flagging when a 1D `Stream` is needed), and contact-resistance uncertainty bracketing.
3. **Pilot Benchmark — `examples/pump_closure/`:**
   The canned-motor pump main-closure assembly (axisymmetric, 9 bodies, homogenized orthotropic stud band, 5 convection films, 6 contacts, 6-hour transient heat-up + steady hot case + mesh check + seat-conductance sensitivity sweep) serves as the primary end-to-end validation benchmark.
4. **Human-in-the-Loop Approval Boundaries — Strict at Every Phase (Adjustable Later):**
   Initially enforce explicit human approval gates at every phase of framing, geometry, loading, meshing, solution verification, and post-processing. Implement gates via a configurable policy in the workflow state machine so individual phases can be relaxed later as confidence grows.

## 2. Six-Phase Collaborative Workflow

| Phase | ID | Agent Responsibilities | Engineer Gate Review |
|---|---|---|---|
| 1 | `framing` | Extract goals & limits, recommend idealization & 3D→2D approximations, initialize Assumptions Register. | Approve Analysis Charter & idealization math. |
| 2 | `geometry` | Build/import 2D cross-section, create named parts & semantic selections, identify bonded vs. contact interfaces, render labeled overview. | Inspect geometry & boundaries in live viewport; approve. |
| 3 | `loading` | Assign library/homogenized materials, run Guided Correlation Advisor, configure contacts & schedules. | Review readable diff (`model_changes()`), correlation validity table, and assumptions; approve. |
| 4 | `meshing` | Generate mesh with local refinements, audit `QualityReport`, define solver & convergence verification plan. | Inspect mesh overlay, quality metrics & verification criteria; approve. |
| 5 | `solving` | Execute solves in isolated worker subprocesses; run energy balance, mesh-refinement check, post-solve correlation/property-range audits, and approved sensitivity sweeps. | Review Verification Scorecard & numerical adequacy; approve. |
| 6 | `postprocessing` | Surface contours, heat-path budgets, transient reversals/extrema, contact $\Delta T$ jumps, sensitivity plots; draft provenance-backed HTML report. | Interpret physics, confirm takeaways, sign off on report. |

## 3. Pilot Benchmark Acceptance Tracks (`examples/pump_closure/`)

- **Track A — Guided Parity Reproduction:** From a plain-English engineering brief (no access to `closure_model.py`), reproduce the axisymmetric stud/nut rings, Band G orthotropic properties, steady & 6 h transient temperature fields, bore-to-rim gradient reversal (`+13.6 K → -39.9 K`), vertical-fit flux reversal (`~1.02 h`), `1×` vs. `0.5×` mesh check (`< 1 K`, `< 2%` duty), energy balance (`< 0.1%`), and `0.1×–10×` main-seat conductance study.
- **Track B — Broad-ME Correlation Guidance:** Replace hardcoded film coefficients (`A` ambient air, `Cw` Ø16 mm cooling passage) with physical operating conditions; verify the agent guides correlation selection via `CORRELATION_INFO` + `api.htc()`, checks validity bounds at solved temperatures, and evaluates whether `Cw` requires a coupled 1D `Stream`.

## 4. Subagent-Aware Milestones & Handoff Dependency Graphs

All development follows the Gemini tiering and mandatory review protocol in `GEMINI.md` and
`docs/subagent-log.md`:
- **`[C-Neon]` (Gemini 4 Neon, Primary):** Architecture, interface contracts, gate state machine, physics/numerics, IPC security/concurrency, all diff reviews, `.\scripts\check.ps1` verification, `docs/subagent-log.md` calibration, and milestone exit gates.
- **`[B-Flash]` (Gemini Flash, `Model="flash"`):** Well-specified modules + headless tests against Neon-locked contracts, read-only surveys, GUI panels from reference widgets, and verified documentation.
- **`[A-Lite]` (Gemini Flash Lite, `Model="flash_lite"`):** Small additive schemas, constants, formatters, and targeted unit tests in 1–3 files with exact signatures supplied.
- **`[C-Pro]` (Gemini Pro, `Model="pro"`):** Standby escalation tier if Flash misses calibration on a complex isolated module.

### 4.1 Program-Level Dependency & Handoff DAG (`A1` → `A4`)

```mermaid
flowchart LR
  subgraph M_A1["Milestone A1: Case Engine & Core MCP"]
    A1_0["A1.0 [C-Neon] Lock Contracts, Case Schema & Gate Machine"]
    A1_1["A1.1 [A-Lite] Assumptions Ledger & Policy Config"]
    A1_2["A1.2 [B-Flash] Spatial Topology & Semantic Selectors"]
    A1_3["A1.3 [B-Flash] Annotated PNG Geometry/Mesh Renderer"]
    A1_4["A1.4 [B-Flash] Core MCP Tools over api/validate/compare"]
    A1_G["A1.G [C-Neon] Diff Review, Calibration Log & Steady Benchmark Gate"]
    A1_0 --> A1_1
    A1_0 --> A1_2
    A1_0 --> A1_3
    A1_1 --> A1_4
    A1_2 --> A1_4
    A1_3 --> A1_4
    A1_4 --> A1_G
  end

  subgraph M_A2["Milestone A2: Advisors, Verification & Studies"]
    A2_0["A2.0 [C-Neon] Subprocess Worker Pool & Advisor Contracts"]
    A2_1["A2.1 [C-Neon] Idealization Calculators (Bolt Ring & Biot)"]
    A2_2["A2.2 [B-Flash] Guided Correlation Advisor & Stream Check"]
    A2_3["A2.3 [B-Flash] Mesh-Check, Parametric Study & Diagnostics"]
    A2_4["A2.4 [B-Flash] Provenance-Backed HTML Report Extension"]
    A2_G["A2.G [C-Neon] Diff Review, Calibration Log & Pump Tracks A+B Gate"]
    A2_0 --> A2_1
    A2_0 --> A2_2
    A2_0 --> A2_3
    A2_1 --> A2_4
    A2_2 --> A2_4
    A2_3 --> A2_4
    A2_4 --> A2_G
  end

  subgraph M_A3["Milestone A3: Live PySide6 GUI Bridge & Review UX"]
    A3_0["A3.0 [C-Neon] Loopback IPC Protocol, Auth Token & Bridge Core"]
    A3_1["A3.1 [B-Flash] Viewport Highlighting & Bidirectional Picking"]
    A3_2["A3.2 [B-Flash] Agent Review, Diff & Verification Scorecard Dock"]
    A3_3["A3.3 [A-Lite] GUI Axisymmetric Model Creation Option"]
    A3_G["A3.G [C-Neon] Offscreen Visual Review, Calibration Log & Live GUI Gate"]
    A3_0 --> A3_1
    A3_0 --> A3_2
    A3_0 --> A3_3
    A3_1 --> A3_G
    A3_2 --> A3_G
    A3_3 --> A3_G
  end

  subgraph M_A4["Milestone A4: Hardening, Policies & Guide"]
    A4_1["A4.1 [C-Neon] Tunable Gate Policies & Disconnect/Cancel Resilience"]
    A4_2["A4.2 [B-Flash] End-to-End Headless + Offscreen GUI Integration Suite"]
    A4_3["A4.3 [B-Flash] User Guide MCP Setup & Verified Walkthrough"]
    A4_G["A4.G [C-Neon] Final Review, Calibration Audit & Release Gate"]
    A4_1 --> A4_2
    A4_1 --> A4_3
    A4_2 --> A4_G
    A4_3 --> A4_G
  end

  A1_G --> A2_0
  A1_G --> A3_0
  A2_G --> A4_1
  A3_G --> A4_1
```

> [!NOTE]
> Notice that once **`A1.G`** passes and locks the Case/Gate/MCP contracts, **`A2` (Advisors & Verification Engine)** and **`A3.0` (IPC Bridge Core)** can proceed in parallel without file collisions—every downstream integration converges cleanly before **`A4.1`**.

### 4.2 Handoff Contract & File-Ownership Rules per Wave

To prevent merge conflicts and broken assumptions between parallel subagents:

| Wave Pattern | Producer | Handoff Artifact (Locked Before Next Wave) | Disjoint Consumer Ownership | Neon Gate Check |
|---|---|---|---|---|
| **Contract Wave (`*.0`)** | `[C-Neon]` | Committed dataclasses, typed tool/IPC protocols, stub modules, and unit-test fixtures | Parallel `[A-Lite]` / `[B-Flash]` subagents receive read-only contracts + disjoint module paths | Contract tests green before wave launch |
| **Parallel Build Wave (`*.1–*.3`)** | `[A-Lite]`, `[B-Flash]` | New module + headless/offscreen unit tests within assigned file list only | Siblings explicitly warned of other agents' owned files (Lesson 9 & 12) | Neon inspects every diff line-by-line |
| **Integration & Gate Wave (`*.G`)** | `[C-Neon]` | Full `.\scripts\check.ps1` pass, benchmark verification (`pump_closure`), and updated `docs/subagent-log.md` | Unlocks next milestone and updates the Live Model Calibration Matrix | Milestone exit gate + user review |

### 4.3 Milestone Exit Gates & Subagent Calibration Checkpoints

| Milestone | Primary Deliverables | Exit Gate | Calibration Checkpoint |
|---|---|---|---|
| **A1** | Case/Assumptions manifest (`case.json`), 6-phase gate state machine (`strict`), core MCP server (`api`/`validate`/`compare`/`materials`/`summary`/`plots`), spatial topology queries, annotated PNG renders. | Headless `pump_closure` steady run through all 6 gates. | First empirical calibration of `flash_lite` (`A1.1`) and `flash` (`A1.2–A1.4`). |
| **A2** | Idealization calculators (axisymmetric bolt ring/orthotropic homogenization, Biot check), Guided Correlation Advisor + post-solve validity & `Stream` check, subprocess worker pool, mesh-refinement check, transient diagnostics, parametric runner, provenance HTML report. | `pump_closure` Tracks A & B pass tolerances headlessly. | Validate whether `flash` handles advisor/reporting cleanly or needs `pro` escalation on complex diagnostics. |
| **A3** | Loopback IPC bridge (`QTcpServer`/`QLocalServer` + token) wired into `MainWindow` & `Document.edit()`, viewport highlighting, bidirectional picking (`get_gui_selection()`), **Agent Review & Verification Dock**, GUI axisymmetric creation support. | Interactive `pump_closure` walkthrough in live GUI (`pytest-qt` offscreen + visual review). | Calibrate `flash` on PySide6 panels following `docs/gui-conventions.md` (`C1–C14`). |
| **A4** | Configurable gate policies (`strict` / `balanced` / per-phase), disconnect/cancel resilience, end-to-end integration tests, user guide documentation for MCP client setup. | Full `.\scripts\check.ps1` green + `scripts/build_guide.py --check` clean. | Final Gemini calibration summary & updated briefing rules for post-V1 work. |

## 5. Open Design Decisions (To Resolve Before Milestone A1)

| ID | Decision Area | Candidate Options |
|---|---|---|
| **AD-1** | **MCP Tool Granularity** | (a) Coarse intent-level engineering tools (`propose_convection_bc`, `add_homogenized_bolt_ring`); (b) Thin CRUD/JSON-patch tools over `Model`; (c) Hybrid (intent-level advisors + typed domain mutations). |
| **AD-2** | **Manual GUI Edits Mid-Workflow** | (a) Seamless bidirectional merge (GUI edits update `Document` + emit diff to agent, invalidating only downstream gates); (b) Turn-based lock while an agent proposal is pending; (c) Agent-only edits unless user explicitly clicks "Take Control". |
| **AD-3** | **Approval Interaction Channel** | (a) Dual-channel (approve in GUI Review Dock *or* in agent chat, synced via IPC); (b) GUI-only button for hard sign-off; (c) Chat-only confirmation with GUI read-only preview. |
| **AD-4** | **Staged Proposals vs. Live Preview** | (a) Stage proposal in a preview overlay (highlight + diff before committing to `Document.edit()`); (b) Apply directly to `Document.edit()` as a labeled undoable transaction, with Revert button on Reject. |
| **AD-5** | **Case & Study Storage Layout** | (a) Project folder (`<case>/case.json`, `baseline.tfea`, `studies/<run>.tfea[.h5]`, `report.html`); (b) Flat sidecar files beside `<model>.tfea`. |
| **AD-6** | **Parametric & Selection Durability** | (a) Semantic rule-based selections (`outer_boundary`, `interface(A, B)`) + parameter table stored in `case.json`; (b) Extend `.tfea` schema (`schema_version = 2`) with native parameters & rule selections. |
| **AD-7** | **GUI Launch & Connection Lifecycle** | (a) User opens ThermalFEA GUI (auto-starts local bridge & writes discovery port/token file) and MCP auto-attaches; (b) MCP server can also spawn the GUI window on demand via `open_in_gui()`. |
