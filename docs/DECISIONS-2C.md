# ThermalFEA · Project Direction and Architectural Decisions (2C Series)

Consolidated owner decisions for Workbench Web / 2C series (baseline `workbench-web` at `f6aabef`).

## Purpose and Priorities

ThermalFEA is a personal learning environment and portfolio application for agentic engineering. A visitor should be able to solve an engineering question in ordinary language, while a developer can open the Agent Inspector and establish exactly which information, software actions, and calculations support the answer. No production qualification is implied.

Priorities, in order:
1. Engineering accuracy and traceability
2. Developer learning and observability
3. Experimentation and extensibility
4. Portfolio presentation
5. Engineering usability
6. Commercial optimization

When screen space is scarce, move detail into an accessible secondary view while preserving the underlying observation and keeping qualifications that affect interpretation beside the number.

## Decision Register (AD-01 – AD-26)

| ID | Decision | Observable consequence |
|---|---|---|
| AD-01 | Spending belongs to the owner. | OpenRouter is the owner's billing reference. Local dollars are informational. Missing costs, absent local caps, and key budget attributes never block ordinary Workbench use. Keep manual Stop and configurable finite execution bounds. |
| AD-02 | Make Agent Inspector a first-class component. | A persistent entry opens a docked or expanded view. Engineers can work with it closed; developers can keep it open during a question. |
| AD-03 | Establish instrumentation before generalizing tools. | Any new tool emits the same execution contract as the two existing analytical tools. |
| AD-04 | Only the user selects the model. | Select an exact OpenRouter model ID and non-secret settings in Inspector. No automatic model choice, fallback, performance-based switching, or substitution by profile loading. |
| AD-05 | Full available conversation history is the default. | The user can choose recent exchanges or current question only. Account for exclusions before send and in the execution record. No silent six-exchange cutoff. |
| AD-06 | Inspect compatible imported models and studies read-only. | Local inspection remains independent of inference. Future external transmission requires explicit informed authorization scoped to the source, model destination, and allowed data. |
| AD-07 | Python owns structured execution records. | Live views, completed Activity, export, and diagnostics consume the same recorded events. Conversation text and browser state cannot establish that a tool ran. |
| AD-08 | Export investigations for reconstruction. | A versioned JSON record (`thermalfea-investigation/1`) and readable Markdown report capture experimental conditions, missing fields, redactions, and evidence. Provider output reproducibility is inherently uncertain. |
| AD-09 | Allow multiple references per message. | Reference chips identify each object. Current graphical selection cannot replace a pinned reference. |
| AD-10 | Preserve explicit references irrespective of relevance. | Resolve exact IDs against source revision. Explain any inability to transmit before sending. Never silently drop, substitute, or summarize away a reference. Inclusion establishes transmission only. |
| AD-11 | Switch models explicitly and support independent history clearing. | Continue by default after user confirmation. Offer clear during a switch and at any time through a separate command. No silent fallback if continuation is incompatible. |
| AD-12 | Show live execution. | Observe model calls, tool validation, execution, corrections, and outcomes while a question is running. No private reasoning display. |
| AD-13 | Preserve experimental conditions. | Capture immutable per-call settings, profiles, inputs, tools, source identity, and outcomes. Keep reported facts separate from estimates and model interpretation. |
| AD-14 | Separate engineering authority from inference configuration. | Changing a profile, context, model, or limit grants zero additional authority over data sharing, model changes, approvals, solver jobs, or engineering acceptance. |
| AD-15 | Freeze sample-specific demonstration development. | Keep Guided demo and existing scripts as regressions. Extend reusable transport tests for infrastructure. No new scripted conversational intelligence or feature parity requirement. |
| AD-16 | Implement saved Agent Profiles. | Users create, revise, clone, select, and explicitly apply named configurations in Inspector. Exports embed every profile revision used. Profiles contain no secrets, permissions, or chat content. |
| AD-17 | Preserve experimental fidelity of model output and requests. | Keep the decoded visible text each model call returned, before trimming, intent-marker removal, math or Markdown processing, separately from the displayed text and the text that enters history, and name every transformation. Record each call's request from the exact serialized body (ordered messages, tools, settings, byte counts, exclusions), never from a display approximation. Mandatory redaction wins and is marked; removed values, credentials, private reasoning and signature blobs are never stored. Switching views never rewrites an answer or sends a request. (2C.2A) |
| AD-18 | Execution and packaging are separate states. | A run's status is terminal only when execution has ended **and** its package is complete, partial or failed. Results appear while records are prepared; the original tab enables Download on its own; a pending archive is never served; failures settle with an explicit state and no raw paths. (2C.2A.2, WB-46) |
| AD-19 | Measure what is sent, once. | The optional context block is one UTF-8 content category in preview, admission, every call record and exports, and the configured capacity check runs before every dispatch on the input that call would carry. No truncation, retry or policy change; a call that cannot fit is not sent. The next-send preview is regenerated on any input change and stale values are labelled. (2C.2A.2, WB-42/43) |
| AD-20 | The server names the execution path. | Live via OpenRouter, Offline fixture, Simulated test provider (an explicitly marked double) or Unknown transport, classified once and carried by status, plan, start recheck, each invocation, records and exports. A selected model is never credited for simulated or unverified output. Configure chooses the engineering source first. (2C.2A.2, WB-44/45) |
| AD-21 | Separate protocol formatting from omitted intent. | Parser `thermalfea-intent-parser/2` also recognizes one exact terminal inline suffix, removes it from display and eligible history only, keeps the original reply, and records placement, format, basis and transformations. Instructions are unchanged; older records are never re-parsed. (2C.2A.2) Follow-up `thermalfea-intent-parser/3`: an inline suffix on a code line (indented block, or a fence still open by character and length) stays literal; ambiguity preserves the text; standalone handling unchanged. |
| AD-22 | An omission is not an absence; a record is not a payload. | Inspection results state their scope (`workbench-inspect-results/3`) and diagnostics carry their basis (facts `/3`). Each imported-source request records which inspection payloads it carries and which exist only locally, with reasons; the Inspector follows IDs within the selected conversation only. (2C.2A.2) |
| AD-23 | One narrow writable exception: new local studies created by the editor. | Only studies the editor created (origin `workbench-writable/1`) in the server-configured folder are listed, edited and reopened, through server-issued keys, handles and leases (never paths). The server holds the study writer lock while it is open; another tab must take over and a stale tab is refused. Imports stay read-only. Owner Apply and save is the analyst channel `workbench`. (3A) |
| AD-24 | The assistant proposes; the owner decides. | The engineering source has one tool, `propose_plate`, validated by the same function as direct entry. Proposal records (`aprop-…`) carry owner decisions (adopted, previewed with corrections, applied with review, approval, journal and revision, discarded) into the Inspector and export. The study record holds IDs only, never transcripts. No apply, approval, save, solve or permission is reachable by the model. (3A) |
| AD-25 | The durable manifest is authoritative. | A failed manifest write leaves memory and disk on the prior revision (`record.update` restores, `HeadlessStore.rollback`). The editor reloads, invalidates the failed review and approval and refuses writes until reconciled if cleanup fails. Apply runs in the operation ledger, bound to lease, revision, base digest, proposal and exact candidate hash, so a retry never commits twice. (3A) |
| AD-26 | Solving is a separate, explicit authorization. | Apply, reopen and reload never solve. In 3A a job comes only from `workbench_verify solve --authorize` on the current saved revision (writer lock, confirmation, `cli` authorization, basis recheck, JobQueue → worker); `read` reopens stored results without solving. Browser Run authorization is 3B. (3A) |

**Review-label crosswalk (2C.2A.2).** WB-42 to WB-46 were unused before this increment and keep their meaning: WB-42 context measurement (AD-19), WB-43 preview freshness (AD-19), WB-44 execution path (AD-20), WB-45 source first (AD-20), WB-46 package lifecycle (AD-18). Pre-change experiment baseline: `0234ad0`.

## Delivery Sequence

- **2C.0 (current):** Agent Inspector, live server-owned event records, saved versioned profiles, explicit switching, independent clear, full/recent/current history projection, advisory spending, multi-object references, and JSON/Markdown investigation exports on the two built-in sample walls.
- **2C.1+ (future, requires separate assignment):** General-purpose read-only discovery on compatible `.tfea`/`.tfstudy` sources with explicit sharing approval, additional reference types, expanded engineering comparisons, parameterized hypothetical cases, and controlled model changes/solver execution (Increment 3).

> **Note for coding agents:** Product spending autonomy (AD-01) applies to owner-operated use of the Workbench. It does **not** authorize coding agents to run paid or remote inference trials, validate real keys, or push/merge changes without separate explicit owner instruction (see [AGENTS.md](../AGENTS.md)).
