/**
 * Agent Inspector component for ThermalFEA Workbench 2C.0 (AD-02, AD-07, AD-12, AD-16).
 *
 * Strictly observational and typed-data-driven:
 * - Renders exclusively from server-owned execution records, event streams, profile
 *   snapshots, tool catalogs, and advisory usage totals (never parses assistant prose).
 * - Never exposes credentials, hidden system prompts, private reasoning, or transient handles.
 * - Supports docked beside the workspace, expanded overlay, keyboard navigation, and live
 *   event resynchronization without cancelling backend execution when closed.
 */

import {
  createExecutionView,
  eventOrdinal,
  minimalRevealScrollTop,
  neighborSeq,
  reconcileExecutionView,
} from "./exec_nav.js";
import { HISTORY_TOOL_PAYLOAD_NOTE, executionPathInfo, formatNumber } from "./state.js";
import { esc } from "./viewport.js";
import { revName } from "./rev.js";

export const INSPECTOR_TABS = [
  { id: "Overview", label: "Overview" },
  { id: "Execution", label: "Execution" },
  { id: "Context", label: "Context" },
  { id: "Tools", label: "Tools" },
  { id: "Usage", label: "Usage" },
  { id: "Profiles", label: "Profiles & settings" },
  { id: "Export", label: "Export" },
];

function fmtUsd(val, { approximate = false } = {}) {
  if (typeof val !== "number" || !Number.isFinite(val)) return "Unknown";
  const prefix = approximate ? "≈ " : "";
  if (val === 0) return `${prefix}$0.0000`;
  return `${prefix}$${val.toFixed(4)}`;
}

function fmtDur(ms) {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${ms.toFixed(1)} ms`;
}

function fmtBytes(n) {
  const num = Number(n);
  if (!Number.isFinite(num) || num < 0) return "0 B";
  if (num < 1024) return `${Math.round(num)} B`;
  return `${(num / 1024).toFixed(1)} KiB`;
}

function fmtTokCov(val, known, total) {
  if (typeof val !== "number" || !Number.isFinite(val)) return "Unavailable";
  const base = formatNumber(val, 6);
  if (total > 0 && known < total) return `${base} (${known}/${total} calls)`;
  return base;
}

function fmtJsonBlock(obj) {
  return `<pre class="insp-json">${esc(JSON.stringify(obj, null, 2))}</pre>`;
}

function pill(text, cls = "pill-unavail") {
  return `<span class="pill ${cls}">${esc(text)}</span>`;
}

function statusPillClass(status) {
  if (status === "answer_ready" || status === "ok" || status === "stop" || status === "completed") {
    return "pill-resolved";
  }
  if (status === "running" || status === "tool_calls" || status === "waiting") {
    return "pill-live";
  }
  if (status === "partial" || status === "stopped" || status === "length" || status === "skipped") {
    return "pill-implicit";
  }
  return "pill-warn";
}

export function selectActiveTrace(traces, selectedRequestId) {
  if (!Array.isArray(traces) || traces.length === 0) return null;
  if (selectedRequestId) {
    const found = traces.find((t) => t.request_id === selectedRequestId);
    if (found) return found;
  }
  return traces[traces.length - 1];
}

function renderIntentSummary(trace) {
  if (!trace || trace.intent == null) {
    return trace?.status === "running"
      ? '<span class="sub">Pending (question still running)</span>'
      : '<span class="sub">Not recorded (record predates 2C.0.2)</span>';
  }
  const basis =
    trace.intent_basis === "explicit_signal"
      ? "explicit model signal"
      : trace.intent_basis === "inferred"
        ? `inferred from wording${trace.intent_inference?.rule ? ` (${trace.intent_inference.rule})` : ""}, approximate`
        : "basis unknown";
  const cls =
    trace.intent === "clarification"
      ? "pill-live"
      : trace.intent === "answer"
        ? "pill-resolved"
        : "pill-unavail";
  const label =
    trace.intent === "clarification" ? "Awaiting engineer input" : trace.intent;
  const sig = trace.intent_signal?.status ? ` · ${describeIntentSignal(trace.intent_signal)}` : "";
  const disagree =
    trace.intent_consistency === "inference_disagrees"
      ? " · wording suggests a request for input"
      : "";
  return `${pill(label, cls)} <span class="sub">${esc(basis)}${esc(sig)}${esc(disagree)}</span>`;
}

/**
 * 2C.2A.2: canonical, recognized inline, missing, literal and invalid signals stay
 * distinguishable. Older records (no parser policy) are labelled as such, never re-parsed.
 */
export function describeIntentSignal(sig) {
  if (!sig || !sig.status) return "signal not recorded";
  const legacy = sig.parser_policy ? "" : " (parser policy not recorded)";
  if (sig.status === "valid") {
    if (sig.placement === "inline_suffix") return `signal valid · inline suffix, noncanonical (${sig.value})`;
    if (sig.placement === "standalone_line") return `signal valid · ${sig.format === "duplicate_lines" ? "repeated marker lines" : "canonical line"} (${sig.value})`;
    return `signal valid${legacy}`;
  }
  if (sig.status === "absent") {
    const b = sig.decision_basis || "";
    if (b && b !== "no_marker") return `signal missing · marker text left literal (${b.replaceAll("_", " ")})`;
    return `signal missing${legacy}`;
  }
  return `signal ${sig.status}${legacy}`;
}

function renderOverviewTab(state, trace) {
  const ls = state.liveSession || {};
  const liveStatus = state.liveStatus || {};
  const cfg = liveStatus.config || {};
  const activeProf = liveStatus.active_profile || null;
  const activeSt = activeProf?.settings || {};
  const snap = state.snapshot || {};
  const rev = snap.study?.revision != null ? revName(snap.study.revision) : "baseline";
  const pinnedRefs = Array.isArray(state.attachedObjects) ? state.attachedObjects : [];
  // 2C.1: imported sources show their own catalog, sharing scope and what was actually sent.
  const imported = Boolean(snap.inspection) && ["tfea", "tfstudy"].includes(snap.meta?.source?.kind);
  const sharing = liveStatus.sharing && liveStatus.sharing.conversation_id === ls.conversationId ? liveStatus.sharing : null;
  const toolNames = imported
    ? "inspect_model, list_objects, inspect_object, trace_connections"
    : (liveStatus.tool_catalog?.allowed_tools || ["inspect_wall", "compare_joint"]).join(", ");
  const sentCats = sharing ? Object.entries(sharing.sent_categories || {}) : [];
  const sharingRows = imported
    ? `<div class="insp-kv"><span>Sharing scope</span><b>${
        sharing
          ? `${esc(sharing.scope_id)} v${Number(sharing.scope_version)} · ${esc(sharing.destination)} · <span class="mono">${esc(sharing.model)}</span>${sharing.revoked ? " · revoked" : ""}`
          : "Local only (no approval; zero outbound traffic)"
      }</b></div>
      ${sharing ? `<div class="insp-kv"><span>Snapshot · projection</span><b class="mono">${esc(sharing.snapshot_id)} · ${esc(String(sharing.projection_digest || "").slice(0, 12))}…</b></div>` : ""}
      <div class="insp-kv"><span>Actually sent</span><b>${sentCats.length ? esc(sentCats.map(([k, v]) => `${k} ×${v}`).join(", ")) : "Nothing yet"}</b></div>`
    : "";

  const activeCard = activeProf
    ? `
      <div class="insp-kv"><span>Profile</span><b>${esc(activeProf.name)} · v${Number(activeProf.revision || 1)}${activeProf.detached ? " (detached snapshot)" : ""}${activeProf.ad_hoc ? " (ad hoc)" : ""}</b></div>
      <div class="insp-kv"><span>Gateway &amp; model</span><b class="mono">${esc(activeSt.gateway || "openrouter")} · ${esc(activeSt.model || "None")}</b></div>
      <div class="insp-kv"><span>Reasoning effort</span><b>${esc(activeSt.reasoning_effort || "Provider default (omitted)")}</b></div>
      <div class="insp-kv"><span>Max output tokens</span><b>${esc(formatNumber(activeSt.max_output_tokens || 0, 6))}</b></div>
      <div class="insp-kv"><span>History policy</span><b>${esc(activeSt.history_mode || "full")}${activeSt.history_mode === "recent" ? ` (last ${activeSt.recent_exchanges})` : ""}</b></div>
      <div class="insp-kv"><span>Execution guards</span><b>${activeSt.max_provider_calls_per_ask} calls · ${activeSt.max_tool_calls_per_ask} tools · stop after the same failed request in ${activeSt.repeated_failure_guard} consecutive calls</b></div>
      <div class="insp-kv"><span>Spending policy</span><b>Owner-managed advisory (no local spend cutoff)${activeSt.advisory_cost_warning_usd ? ` · warn at $${Number(activeSt.advisory_cost_warning_usd).toFixed(2)}` : ""}</b></div>
    `
    : `<p class="sub">No active model profile selected. Open <b>Profiles &amp; settings</b> to create or select a concrete OpenRouter vendor/model ID and explicitly apply it.</p>`;

  const recProf = trace?.profile_snapshot || null;
  const recCard = trace
    ? `
      <div class="insp-kv"><span>Recorded question</span><b>${esc(trace.question || "")}</b></div>
      <div class="insp-kv"><span>Execution outcome</span><b>${pill(trace.status || "unknown", statusPillClass(trace.status))}${trace.termination ? ` <span class="sub">${esc(trace.termination)}</span>` : ""}</b></div>
      <div class="insp-kv"><span>Conversational intent</span><b>${renderIntentSummary(trace)}</b></div>
      <div class="insp-kv"><span>New ThermalFEA evidence</span><b>${renderEvidenceCounts(trace)}</b></div>
      <div class="insp-kv"><span>Recorded model</span><b class="mono">${esc(recProf?.settings?.model || (trace.models_reported || []).join(", ") || "Unavailable")}</b></div>
      <div class="insp-kv"><span>Recorded profile</span><b>${recProf ? `${esc(recProf.name)} v${recProf.revision}` : "Unavailable"}</b></div>
      <div class="insp-kv"><span>Source revision</span><b>${esc(trace.model_name || "Wall")} (${trace.source_revision != null ? revName(trace.source_revision) : trace.source_kind === "import" ? "no study revision" : "baseline"})</b></div>
      <div class="insp-kv"><span>Explicit references sent</span><b>${
        (trace.attached_objects || []).length
          ? esc(trace.attached_objects.map((r) => r.name || r.id).join(", "))
          : "None"
      }</b></div>
      ${
        trace.error
          ? `<div class="insp-banner warn"><b>Warning / status note:</b> ${esc(trace.error)}</div>`
          : ""
      }
      ${
        trace.limit_notice
          ? `<div class="insp-banner">${esc(trace.limit_notice)}</div>`
          : ""
      }
      ${renderRepeatGuard(trace.repeat_guard)}
    `
    : '<p class="sub">No live question recorded in this conversation yet.</p>';

  // Evidence links for selected question (strictly from server attempt calculation_ids)
  const calcIds = [];
  if (trace?.invocations) {
    for (const inv of trace.invocations) {
      for (const att of inv.tool_attempts || []) {
        if (att.calculation_id && !calcIds.includes(att.calculation_id)) {
          calcIds.push(att.calculation_id);
        }
      }
    }
  }
  const evHtml = calcIds.length
    ? calcIds
        .map((cid) => {
          const ev = ls.calculationsById?.get?.(cid);
          const label = ev?.executedCase || ev?.label || cid;
          const qVal = ev?.primary?.Q_W != null ? `${ev.primary.Q_W.toFixed(2)} W` : "";
          const dtVal =
            ev?.primary?.dT_joint_K != null
              ? `Joint drop ${ev.primary.dT_joint_K.toFixed(2)} K`
              : "";
          return `<div class="insp-ev-row">
            <div><b>${esc(label)}</b>${qVal ? `<div class="sub">${esc(qVal)} · ${esc(dtVal)}</div>` : ""}</div>
            <button type="button" class="link" data-action="open-method" data-calc-id="${esc(cid)}">Show calculation ↗</button>
          </div>`;
        })
        .join("")
    : '<p class="sub">No ThermalFEA analytical calculations linked to this question.</p>';
  const inspIds = [];
  for (const inv of trace?.invocations || []) {
    for (const att of inv.tool_attempts || []) {
      if (att.inspection_id) inspIds.push(`${att.inspection_id} · ${att.tool}${att.resolution?.resolved_by ? ` · ${att.resolution.resolved_by}` : ""}`);
    }
  }
  const inspHtml = inspIds.length
    ? `<div class="insp-caps" style="margin-top:8px">Inspection evidence (model facts, not calculations)</div>${inspIds.map((x) => `<div class="sub mono">${esc(x)}</div>`).join("")}`
    : "";

  return `
    <div class="insp-grid">
      <div class="insp-card">
        <div class="insp-caps">Active configuration for next send</div>
        ${activeCard}
        <div class="insp-line"></div>
        <div class="insp-kv"><span>Execution path</span><b data-testid="exec-path">${esc(executionPathInfo(liveStatus).label)}${executionPathInfo(liveStatus).simulated ? " · replies are synthetic, not model evidence" : ""}</b></div>
        <div class="insp-kv"><span>Mode &amp; sharing</span><b>${ls.authorized ? "Authorized (read-only)" : "Not authorized (zero outbound traffic)"}</b></div>
        <div class="insp-kv"><span>Active source</span><b>${imported ? `${esc(snap.meta?.source?.label || "Imported source")} (local name, never sent)` : esc(snap.meta?.model_name || "Wall")} · ${esc(rev)} (unchanged)</b></div>
        ${sharingRows}
        <div class="insp-kv"><span>Allowed tools</span><b class="mono">${esc(toolNames)} (read-only)</b></div>
        <div class="insp-kv"><span>Staged references</span><b>${pinnedRefs.length ? esc(pinnedRefs.map((r) => r.name).join(", ")) : "None"}</b></div>
        <div class="row wrap" style="margin-top:10px;gap:6px">
          <button type="button" data-insp-tab="Profiles">Manage profiles &amp; settings</button>
          <button type="button" data-insp-tab="Context">Preview planned context</button>
        </div>
      </div>
      <div>
        <div class="insp-card">
          <div class="insp-caps">Selected question snapshot</div>
          ${recCard}
        </div>
        <div class="insp-card">
          <div class="insp-caps">Linked ThermalFEA tool evidence</div>
          ${evHtml}
          ${inspHtml}
        </div>
      </div>
    </div>
  `;
}

function renderExecutionTab(state, trace) {
  const ls = state.liveSession || {};
  const transitions = Array.isArray(state.liveStatus?.transitions)
    ? state.liveStatus.transitions
    : [];

  const transHtml = transitions.length
    ? `<div class="insp-banner"><b>Transitions in this conversation:</b> ${transitions
        .map(
          (t) =>
            `Before Q${t.effective_question_order}: ${esc(t.old_model || "none")} → ${esc(t.new_model)} (${esc(t.continuation_mode)})`,
        )
        .join(" · ")}</div>`
    : "";

  if (!trace) {
    return `${transHtml}<div class="insp-card"><p class="sub">No questions executed in this conversation yet. Authorize and send a question from the Study assistant to watch live events here.</p></div>`;
  }

  const events = Array.isArray(trace.events) ? trace.events : [];
  const key = execKey(state, trace);
  const view = reconcileExecutionView(getExecView(key, trace), events);
  _execViews.set(key, view);
  const activeEv = events.find((e) => e.seq === view.selectedSeq) || events[events.length - 1] || null;

  const evRows = events.length
    ? events.map((ev) => renderEventRow(ev, activeEv && ev.seq === activeEv.seq)).join("")
    : '<p class="sub">Waiting for server events…</p>';

  const runningBanner =
    ls.busy && trace.status === "running"
      ? `<div class="insp-banner row wrap">
          <span><b>Live execution in progress…</b> Watching server-owned events.</span>
          <button type="button" class="stop-btn right" data-insp-action="stop">■ Stop</button>
        </div>`
      : "";

  return `
    ${transHtml}
    ${runningBanner}
    <div class="insp-grid">
      <div class="insp-card insp-exec-list-card">
        <div class="row wrap" style="margin-bottom:8px;gap:6px">
          <div class="insp-caps" style="margin:0">Server event sequence (${events.length})</div>
          ${pill(trace.status || "running", statusPillClass(trace.status))}
          ${renderFollowButton(view)}
        </div>
        <div class="insp-ev-list" role="listbox" aria-label="Server event sequence" data-exec-key="${esc(key)}">${evRows}</div>
        <p class="sub exec-hint">Click an event, or focus the list and use ↑ / ↓ (Home / End) to step through it.</p>
      </div>
      <div class="insp-card insp-exec-detail" data-exec-detail>
        ${renderDetailNav(events, activeEv)}
        <div class="exec-detail-body">${renderEventDetailBody(trace, activeEv)}</div>
      </div>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// WB-24: Execution list view state, narrow patching and navigation
// ---------------------------------------------------------------------------

const _execViews = new Map();
const EXEC_VIEW_MAX = 64;
let _ignoreListScrollUntil = 0;
const _wiredContainers = new WeakSet();
const _bodyScrollByTab = new Map();
let _lastRenderedTab = null;

function execKey(state, trace) {
  return `${state.liveSession?.conversationId || "none"}|${trace?.request_id || "none"}`;
}

function getExecView(key, trace) {
  let view = _execViews.get(key);
  if (!view) {
    view = createExecutionView(trace);
    _execViews.set(key, view);
    while (_execViews.size > EXEC_VIEW_MAX) {
      _execViews.delete(_execViews.keys().next().value);
    }
  }
  return view;
}

/** Discard all per-question browser view state (conversation clear, revoke, source change). */
export function resetExecutionViewState() {
  _execViews.clear();
  _bodyScrollByTab.clear();
  _lastRenderedTab = null;
}

/** Read-only copy of a view (used by browser checks and tests). */
export function peekExecutionView(key) {
  const v = _execViews.get(key);
  return v ? { ...v } : null;
}

function eventBadgeClass(type) {
  return type.includes("rejected") || type.includes("failed")
    ? "pill-warn"
    : type.includes("completed") || type === "evidence_recorded"
      ? "pill-resolved"
      : type.includes("stop") || type.includes("partial") || type.includes("adjustment")
        ? "pill-implicit"
        : "pill-unavail";
}

function renderEventRow(ev, isSel) {
  const subtitle =
    ev.payload?.summary ||
    ev.payload?.error ||
    ev.payload?.requested_model ||
    ev.payload?.tool ||
    ev.payload?.executed_case ||
    ev.payload?.status ||
    "";
  return `<button type="button" role="option" class="insp-ev-btn ${isSel ? "on" : ""}" data-insp-event-seq="${ev.seq}" aria-selected="${isSel ? "true" : "false"}" tabindex="${isSel ? "0" : "-1"}" aria-label="Event ${ev.seq}: ${esc(ev.type)}">
    <span class="mono">#${String(ev.seq).padStart(2, "0")}</span>
    <span class="insp-ev-main"><b>${esc(ev.type)}</b>${subtitle ? `<small>${esc(String(subtitle).slice(0, 96))}</small>` : ""}</span>
    ${pill(fmtDur(ev.elapsed_ms), eventBadgeClass(ev.type))}
  </button>`;
}

function renderFollowButton(view) {
  const newer = Number(view.newerCount || 0);
  const label = view.follow
    ? "Following latest"
    : newer > 0
      ? `Follow latest · ${newer} newer`
      : "Follow latest";
  return `<button type="button" class="exec-follow right ${view.follow ? "on" : ""} ${newer > 0 && !view.follow ? "has-new" : ""}" data-exec-follow aria-pressed="${view.follow ? "true" : "false"}" title="When on, new events are selected and shown as they arrive. Scrolling back or choosing an event pauses it.">${esc(label)}</button>`;
}

function renderDetailNav(events, activeEv) {
  const ord = eventOrdinal(events, activeEv?.seq);
  return `<div class="row wrap exec-nav" style="gap:6px;margin-bottom:6px">
    <div class="insp-caps" style="margin:0">Selected event details</div>
    <div class="grow"></div>
    <button type="button" class="exec-nav-btn" data-exec-nav="prev" aria-label="Previous event" ${ord.atStart ? "disabled" : ""}>‹ Previous</button>
    <span class="exec-ordinal mono" aria-live="polite">${ord.total ? `${ord.position} of ${ord.total}` : "0 of 0"}</span>
    <button type="button" class="exec-nav-btn" data-exec-nav="next" aria-label="Next event" ${ord.atEnd ? "disabled" : ""}>Next ›</button>
  </div>`;
}

function renderIntentFacts(src) {
  if (!src || src.intent == null) return "";
  const basis =
    src.intent_basis === "explicit_signal"
      ? "explicit model signal"
      : src.intent_basis === "inferred"
        ? "inferred from wording (approximate)"
        : "unknown";
  return `<div class="insp-banner exec-intent"><b>Intent:</b> ${esc(src.intent)} · <b>basis:</b> ${esc(basis)} · <b>next action:</b> ${esc(src.next_action || "unknown")}${src.intent_signal_status ? ` · <b>signal:</b> ${esc(src.intent_signal_status)}` : ""}</div>`;
}

function renderEventDetailBody(trace, activeEv) {
  if (!activeEv) return '<p class="sub">Select an event to inspect its sanitized server payload.</p>';
  const events = Array.isArray(trace.events) ? trace.events : [];
  const attemptByIdx = new Map();
  for (const inv of trace.invocations || []) {
    for (const att of inv.tool_attempts || []) attemptByIdx.set(att.attempt_index, att);
  }
  const att = activeEv.attempt_index != null ? attemptByIdx.get(activeEv.attempt_index) : null;
  let recBlock = "";
  if (att?.recovery) {
    const targetEv =
      att.recovery.by_attempt_index != null
        ? events.find(
            (e) => e.attempt_index === att.recovery.by_attempt_index && e.type === "tool_completed",
          )
        : null;
    recBlock = `<div class="act-recovery ${esc(att.recovery.status || "unresolved")}" style="margin:8px 0">
      ${esc(att.recovery.summary || "")}
      ${
        targetEv
          ? `<div style="margin-top:6px"><button type="button" class="link" data-insp-event-seq="${targetEv.seq}" data-exec-jump>View follow-up event #${targetEv.seq} →</button></div>`
          : ""
      }
    </div>`;
  }
  const calcBtn = activeEv.calculation_id
    ? `<div style="margin-top:8px"><button type="button" class="link" data-action="open-method" data-calc-id="${esc(activeEv.calculation_id)}">Show calculation ${esc(activeEv.calculation_id)} ↗</button></div>`
    : "";
  const intentHtml = activeEv.type.startsWith("question_") ? renderIntentFacts(activeEv.payload) : "";
  return `
    <div class="row wrap" style="gap:6px;margin-bottom:6px">
      <b>#${activeEv.seq} · ${esc(activeEv.type)}</b>
      ${pill(activeEv.ts_utc || "", "pill-unavail")}
      <span class="sub right">${esc(fmtDur(activeEv.elapsed_ms))}</span>
    </div>
    ${activeEv.invocation_index ? `<div class="sub">Invocation #${activeEv.invocation_index}${activeEv.attempt_index ? ` · Tool attempt #${activeEv.attempt_index}` : ""}</div>` : ""}
    ${intentHtml}
    ${recBlock}
    ${calcBtn}
    ${fmtJsonBlock(activeEv.payload || {})}
  `;
}

function setListScrollTop(list, top) {
  _ignoreListScrollUntil = (typeof performance !== "undefined" ? performance.now() : Date.now()) + 200;
  list.scrollTop = top;
}

function revealRowMinimal(list, row) {
  if (!list || !row) return;
  const target = minimalRevealScrollTop({
    rowTop: row.offsetTop,
    rowBottom: row.offsetTop + row.offsetHeight,
    viewTop: list.scrollTop,
    viewHeight: list.clientHeight,
  });
  if (target != null) setListScrollTop(list, target);
}

function maxSeqInList(list) {
  const rows = list ? list.querySelectorAll("[data-insp-event-seq]") : [];
  return rows.length ? Number(rows[rows.length - 1].getAttribute("data-insp-event-seq")) : 0;
}

function describeFocus(container) {
  const el = typeof document !== "undefined" ? document.activeElement : null;
  if (!el || typeof container.contains !== "function" || !container.contains(el)) return null;
  const attrs = [
    "data-insp-event-seq",
    "data-exec-nav",
    "data-exec-follow",
    "data-insp-tab",
    "data-insp-action",
    "data-prof-action",
    "data-insp-select-q",
  ];
  for (const a of attrs) {
    if (el.hasAttribute(a)) {
      const v = el.getAttribute(a);
      const list = el.closest(".insp-ev-list");
      return {
        attr: a,
        value: v,
        inList: Boolean(list),
        execKey: list ? list.getAttribute("data-exec-key") : null,
      };
    }
  }
  return null;
}

function restoreFocus(container, desc) {
  if (!desc || typeof container.querySelector !== "function") return;
  let sel = `[${desc.attr}${desc.value ? `="${desc.value}"` : ""}]`;
  if (desc.attr === "data-insp-event-seq") sel = `${desc.inList ? ".insp-ev-list " : ""}${sel}`;
  if (desc.inList) {
    // A row's seq is only meaningful within its own question: when the list now shows
    // another question (or conversation), keep focus in the list on its selected row
    // instead of an unrelated row that happens to share the sequence number.
    const list = container.querySelector(".insp-ev-list[data-exec-key]");
    if (!list) return;
    if (list.getAttribute("data-exec-key") !== desc.execKey) {
      list.querySelector(".insp-ev-btn.on")?.focus({ preventScroll: true });
      return;
    }
  }
  const el = container.querySelector(sel);
  if (el && !el.disabled && typeof el.focus === "function") el.focus({ preventScroll: true });
}

function captureExecutionDom(container, trackBody = true) {
  if (container.hidden || typeof container.querySelector !== "function") return;
  const body = container.querySelector(".insp-body");
  if (trackBody && body && _lastRenderedTab) _bodyScrollByTab.set(_lastRenderedTab, body.scrollTop);
  const list = container.querySelector(".insp-ev-list[data-exec-key]");
  if (!list || list.offsetParent === null) return;
  const view = _execViews.get(list.getAttribute("data-exec-key"));
  if (!view) return;
  updateAnchor(list, view);
}

function updateAnchor(list, view) {
  view.scrollTop = list.scrollTop;
  const rows = list.querySelectorAll("[data-insp-event-seq]");
  for (const row of rows) {
    if (row.offsetTop + row.offsetHeight > list.scrollTop + 0.5) {
      view.anchorSeq = Number(row.getAttribute("data-insp-event-seq"));
      view.anchorOffset = row.offsetTop - list.scrollTop;
      return;
    }
  }
}

function restoreExecutionDom(container, tab, trackBody = true) {
  if (trackBody) _lastRenderedTab = tab;
  if (typeof container.querySelector !== "function") return; // non-DOM render targets
  const body = container.querySelector(".insp-body");
  if (trackBody && body && _bodyScrollByTab.has(tab)) {
    body.scrollTop = _bodyScrollByTab.get(tab);
  }
  const list = container.querySelector(".insp-ev-list[data-exec-key]");
  if (!list) return;
  const view = _execViews.get(list.getAttribute("data-exec-key"));
  if (!view) return;
  const anchorRow =
    view.anchorSeq != null
      ? list.querySelector(`[data-insp-event-seq="${view.anchorSeq}"]`)
      : null;
  if (anchorRow) setListScrollTop(list, Math.max(0, anchorRow.offsetTop - view.anchorOffset));
  else setListScrollTop(list, view.scrollTop || 0);
  if (view.pendingReveal) {
    revealRowMinimal(list, list.querySelector(`[data-insp-event-seq="${view.selectedSeq}"]`));
    view.pendingReveal = false;
  }
  updateAnchor(list, view);
}

/**
 * Update selection, details, navigation and follow state in place without rebuilding the
 * list, keeping the list's on-screen position fixed (WB-24).
 */
function patchExecutionSelection(container, state, key, { reveal = true, focusRow = false } = {}) {
  const list = container.querySelector(".insp-ev-list[data-exec-key]");
  if (!list || list.getAttribute("data-exec-key") !== key) return false;
  const traces = Array.isArray(state.liveSession?.traces) ? state.liveSession.traces : [];
  const trace = selectActiveTrace(traces, state.inspector?.selectedRequestId);
  if (!trace || execKey(state, trace) !== key) return false; // stale callback guard
  const events = Array.isArray(trace.events) ? trace.events : [];
  const view = reconcileExecutionView(getExecView(key, trace), events);
  _execViews.set(key, view);
  const activeEv = events.find((e) => e.seq === view.selectedSeq) || null;

  const body = container.querySelector(".insp-body");
  const listTopBefore = list.getBoundingClientRect().top;

  for (const row of list.querySelectorAll("[data-insp-event-seq]")) {
    const on = Number(row.getAttribute("data-insp-event-seq")) === view.selectedSeq;
    row.classList.toggle("on", on);
    row.setAttribute("aria-selected", on ? "true" : "false");
    row.setAttribute("tabindex", on ? "0" : "-1");
  }
  const detail = container.querySelector("[data-exec-detail]");
  if (detail) {
    const prevH = detail.offsetHeight;
    const ord = eventOrdinal(events, activeEv?.seq);
    const prevBtn = detail.querySelector('[data-exec-nav="prev"]');
    const nextBtn = detail.querySelector('[data-exec-nav="next"]');
    const ordEl = detail.querySelector(".exec-ordinal");
    if (prevBtn) prevBtn.disabled = ord.atStart;
    if (nextBtn) nextBtn.disabled = ord.atEnd;
    if (ordEl) ordEl.textContent = ord.total ? `${ord.position} of ${ord.total}` : "0 of 0";
    const bodyEl = detail.querySelector(".exec-detail-body");
    if (bodyEl) bodyEl.innerHTML = renderEventDetailBody(trace, activeEv);
    // A shorter detail pane must never pull the list upward (body scroll clamping).
    if (detail.offsetHeight < prevH) detail.style.minHeight = `${prevH}px`;
  }
  const followBtn = container.querySelector("[data-exec-follow]");
  if (followBtn) followBtn.outerHTML = renderFollowButton(view);

  const listTopAfter = list.getBoundingClientRect().top;
  if (body && Math.abs(listTopAfter - listTopBefore) >= 0.5) {
    body.scrollTop += listTopAfter - listTopBefore;
  }
  const row = list.querySelector(`[data-insp-event-seq="${view.selectedSeq}"]`);
  if (reveal) revealRowMinimal(list, row);
  if (focusRow && row) row.focus({ preventScroll: true });
  updateAnchor(list, view);
  return true;
}

function currentExecContext(container, getState) {
  const list = container.querySelector(".insp-ev-list[data-exec-key]");
  if (!list) return null;
  const key = list.getAttribute("data-exec-key");
  const state = getState();
  const traces = Array.isArray(state.liveSession?.traces) ? state.liveSession.traces : [];
  const trace = selectActiveTrace(traces, state.inspector?.selectedRequestId);
  if (!trace || execKey(state, trace) !== key) return null;
  return { list, key, state, trace, events: Array.isArray(trace.events) ? trace.events : [] };
}

function pauseFollow(view, events) {
  if (!view.follow) return;
  view.follow = false;
  view.seenMaxSeq = events.length ? events[events.length - 1].seq : 0;
}

/**
 * Wire Execution-tab interactions once on the Inspector container: event selection,
 * Previous/Next, scoped arrow keys, recovery jumps, Follow latest, and pause-on-scroll.
 * Returns true when it handled a click (so other delegated handlers can skip it).
 */
export function wireExecutionNavigation(container, getState) {
  if (!container || _wiredContainers.has(container)) return;
  _wiredContainers.add(container);

  const select = (ctx, seq, opts) => {
    const view = getExecView(ctx.key, ctx.trace);
    if (seq == null) return;
    view.selectedSeq = seq;
    const maxSeq = ctx.events.length ? ctx.events[ctx.events.length - 1].seq : 0;
    if (seq !== maxSeq) pauseFollow(view, ctx.events);
    patchExecutionSelection(container, ctx.state, ctx.key, opts);
  };

  container.addEventListener("click", (e) => {
    const ctx = currentExecContext(container, getState);
    if (!ctx) return;
    const followBtn = e.target.closest("[data-exec-follow]");
    if (followBtn) {
      const view = getExecView(ctx.key, ctx.trace);
      if (view.follow) {
        pauseFollow(view, ctx.events);
        patchExecutionSelection(container, ctx.state, ctx.key, { reveal: false });
      } else {
        view.follow = true;
        view.selectedSeq = ctx.events.length ? ctx.events[ctx.events.length - 1].seq : null;
        patchExecutionSelection(container, ctx.state, ctx.key, { reveal: true });
      }
      container.querySelector("[data-exec-follow]")?.focus({ preventScroll: true });
      return;
    }
    const navBtn = e.target.closest("[data-exec-nav]");
    if (navBtn) {
      const view = getExecView(ctx.key, ctx.trace);
      const dir = navBtn.getAttribute("data-exec-nav") === "prev" ? -1 : 1;
      const which = navBtn.getAttribute("data-exec-nav");
      select(ctx, neighborSeq(ctx.events, view.selectedSeq, dir), { reveal: true });
      const again = container.querySelector(`[data-exec-nav="${which}"]`);
      if (again && !again.disabled) again.focus({ preventScroll: true });
      else container.querySelector(".insp-ev-list .insp-ev-btn.on")?.focus({ preventScroll: true });
      return;
    }
    const seqEl = e.target.closest("[data-insp-event-seq]");
    if (seqEl) {
      const seq = Number(seqEl.getAttribute("data-insp-event-seq"));
      const fromList = Boolean(seqEl.closest(".insp-ev-list"));
      select(ctx, seq, { reveal: true, focusRow: !fromList });
      if (fromList) seqEl.focus({ preventScroll: true });
    }
  });

  container.addEventListener("keydown", (e) => {
    if (!e.target.closest || !e.target.closest(".insp-ev-list")) return;
    const keys = { ArrowUp: -1, ArrowDown: 1, Home: -Infinity, End: Infinity };
    if (!(e.key in keys) || e.altKey || e.ctrlKey || e.metaKey) return;
    const ctx = currentExecContext(container, getState);
    if (!ctx || !ctx.events.length) return;
    e.preventDefault();
    const view = getExecView(ctx.key, ctx.trace);
    let seq;
    if (e.key === "Home") seq = ctx.events[0].seq;
    else if (e.key === "End") seq = ctx.events[ctx.events.length - 1].seq;
    else seq = neighborSeq(ctx.events, view.selectedSeq, keys[e.key]);
    select(ctx, seq, { reveal: true, focusRow: true });
  });

  container.addEventListener(
    "scroll",
    (e) => {
      const list = e.target;
      if (!(list instanceof Element) || !list.matches(".insp-ev-list[data-exec-key]")) return;
      const now = typeof performance !== "undefined" ? performance.now() : Date.now();
      const view = _execViews.get(list.getAttribute("data-exec-key"));
      if (!view) return;
      const prevTop = view.scrollTop || 0;
      updateAnchor(list, view);
      if (now < _ignoreListScrollUntil) return; // programmatic restore/reveal
      const atBottom = list.scrollHeight - (list.scrollTop + list.clientHeight) < 2;
      if (view.follow && list.scrollTop < prevTop - 1 && !atBottom) {
        view.follow = false;
        view.seenMaxSeq = maxSeqInList(list);
        view.newerCount = 0;
        const btn = container.querySelector("[data-exec-follow]");
        if (btn) btn.outerHTML = renderFollowButton(view);
      }
    },
    true,
  );
}

function renderContextCategoryTable(ctx) {
  if (!ctx || !Array.isArray(ctx.categories)) return '<p class="sub">No context breakdown available.</p>';
  const repTok = ctx.reported_prompt_tokens;
  const tokLabel =
    typeof repTok === "number"
      ? `${formatNumber(repTok, 6)} reported input tokens`
      : `Sizes only · ~${formatNumber(ctx.estimated_input_tokens_from_bytes || 0, 6)} est. tokens from bytes`;
  const rows = ctx.categories
    .map((cat) => {
      const est =
        typeof cat.estimated_tokens === "number" ? formatNumber(cat.estimated_tokens, 6) : "—";
      let content = "";
      if (cat.preview_omitted) {
        content = `<span class="sub">Omitted — ${esc(cat.description || "internal")}</span>`;
      } else if (cat.preview) {
        content = `<details class="act-prev-details"><summary>Preview (${esc(fmtBytes(cat.bytes))})</summary><pre class="act-preview">${esc(cat.preview)}</pre></details>`;
      } else {
        content = `<span class="sub">${esc(cat.description || "None")}</span>`;
      }
      return `<tr>
        <td><b>${esc(cat.label)}</b></td>
        <td class="num">${esc(est)}</td>
        <td class="num">${esc(fmtBytes(cat.bytes))}</td>
        <td class="num">${Number(cat.share_pct || 0).toFixed(1)}%</td>
        <td>${content}</td>
      </tr>`;
    })
    .join("");
  return `
    <p class="sub">${esc(tokLabel)} · ${esc(fmtBytes(ctx.total_bytes))} · ${esc(ctx.method_note || "")}</p>
    <div class="md-table-wrap">
      <table class="act-ctx-table">
        <thead><tr><th>Category</th><th class="num">Est. tokens</th><th class="num">Bytes</th><th class="num">Share</th><th>Content</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  `;
}

function describeToolPayloadPolicy(proj) {
  if (!proj) return "";
  const ptp = proj.prior_tool_payloads;
  if (ptp && typeof ptp === "object") {
    return `Prior raw tool payloads: requested ${ptp.requested ? "on (unavailable)" : "off"} · effective excluded`;
  }
  return `Prior raw tool payloads: requested ${proj.retain_prior_tool_payloads ? "on" : "off"} · effective not recorded (record predates 2C.0.2)`;
}

// ------------------------------------------------------------------ 2C.2A request view
/** Open <details> keys in the request view, kept across re-renders and appends. */
export const REQUEST_VIEW_OPEN = new Set();

const INCLUSION_LABELS = { new: "New", repeated: "Included again" };
const AVAIL_LABELS = { included: "", redacted: "Redacted", withheld: "Withheld (version and fingerprint only)", unavailable: "Unavailable" };
const STATE_LABELS_REQ = {
  attempted: "sent, awaiting response",
  returned: "response returned",
  failed: "failed",
  cancelled: "cancelled",
  receipt_unknown: "receipt unknown (timeout or transport error)",
  returned_after_stop: "returned after Stop (discarded)",
  blocked_before_dispatch: "blocked before dispatch (nothing sent)",
};

/** Pure: what changed between two consecutive calls (by content entry). */
export function diffCalls(prev, cur) {
  const p = new Set((prev?.messages || []).map((m) => m.entry_id));
  const c = new Set((cur?.messages || []).map((m) => m.entry_id));
  return {
    added: [...c].filter((id) => !p.has(id)).length,
    kept: [...c].filter((id) => p.has(id)).length,
    removed: [...p].filter((id) => !c.has(id)).length,
  };
}

/** Pure: which call to show (explicit choice, else the latest). */
export function pickCall(records, chosen) {
  const reqs = records?.requests || [];
  if (!reqs.length) return null;
  return reqs.find((r) => r.invocation_index === chosen) || reqs[reqs.length - 1];
}

/**
 * 2C.2A.2: find where an inspection ID was recorded, searching ONLY the given traces (the
 * selected conversation). Never rebinds: an unknown ID returns null.
 */
export function findInspectionOrigin(traces, inspectionId) {
  for (const t of traces || []) {
    const ev = (t.events || []).find((e) => e.type === "evidence_recorded" && e.payload?.inspection_id === inspectionId);
    if (ev) {
      return {
        requestId: t.request_id,
        order: t.order ?? null,
        invocationIndex: ev.invocation_index ?? null,
        attemptIndex: ev.attempt_index ?? null,
        seq: ev.seq,
        tool: ev.payload?.tool || null,
        snapshotId: ev.payload?.source_snapshot_id || null,
        revision: ev.payload?.source_revision ?? null,
      };
    }
  }
  return null;
}

const VIS_REASONS = {
  policy_none: "Previous tool information is off",
  policy_calculation_summaries: "policy sends calculation summaries only",
  not_selected: "not selected for later questions",
  source_question_not_in_history: "its question is outside the history window",
  incompatible_projection: "recorded on a different snapshot projection",
  unknown: "reason not recorded",
};

/** 2C.2A.2: evidence visibility of one call (local records only; never sends anything). */
export function evidenceVisibilityHtml(cur, currentSnapshotId = null, origins = {}) {
  const vis = cur?.evidence_visibility;
  if (!vis) {
    return cur?.source?.kind === "import"
      ? '<div class="insp-caps">Evidence in this call</div><p class="sub">Not recorded for this call (record predates 2C.2A.2): unknown.</p>'
      : "";
  }
  const chip = (id) => {
    const o = origins[id];
    const older = o && o.snapshotId && currentSnapshotId && o.snapshotId !== currentSnapshotId ? ` <small>(snapshot ${esc(o.snapshotId)}${o.revision != null ? ` ${revName(o.revision)}` : ""})</small>` : "";
    return `<button type="button" class="link ev-chip" data-insp-action="follow-inspection" data-inspection-id="${esc(id)}">${esc(id)}</button>${older}`;
  };
  const list = (ids) => (ids && ids.length ? ids.map(chip).join(" ") : '<span class="sub">none</span>');
  const excluded = (vis.excluded_prior || [])
    .map((g) => `<li>${esc(VIS_REASONS[g.reason] || g.reason)}: ${list(g.ids)}</li>`)
    .join("");
  return `<div class="insp-caps">Evidence in this call</div>
    <div class="insp-kv" data-testid="ev-current"><span>This question's earlier calls</span><b>${list(vis.current_turn)}</b></div>
    <div class="insp-kv" data-testid="ev-supplied"><span>Earlier results sent with this call</span><b>${list(vis.supplied_prior)}</b></div>
    ${excluded ? `<div class="sub" data-testid="ev-excluded">Recorded locally, not sent with this call:<ul class="req-excl">${excluded}</ul></div>` : '<div class="sub" data-testid="ev-excluded">No earlier results were left out.</div>'}
    <p class="sub">${esc(vis.note || "")}</p>`;
}

export function renderRequestView(records, chosen, requestId, ctx = {}) {
  const reqs = records?.requests || [];
  if (!reqs.length) {
    return '<div class="insp-card" data-testid="request-view"><div class="insp-caps">Requests sent for this question</div><p class="sub">No request recorded yet (records begin with 2C.2A).</p></div>';
  }
  const cur = pickCall(records, chosen);
  const idx = reqs.indexOf(cur);
  const prev = idx > 0 ? reqs[idx - 1] : null;
  const content = records.content || {};
  const resp = (records.responses || []).find((r) => r.invocation_index === cur.invocation_index);
  const sel = reqs
    .map(
      (r) =>
        `<button type="button" class="call-chip${r === cur ? " sel" : ""}" data-insp-action="select-call" data-call="${Number(r.invocation_index)}" aria-pressed="${r === cur}">Call #${Number(r.invocation_index)}<small>${esc(STATE_LABELS_REQ[r.state] || r.state)}</small></button>`,
    )
    .join("");
  const d = prev ? diffCalls(prev, cur) : null;
  const key = (suffix) => `${requestId}|${cur.invocation_index}|${suffix}`;
  const open = (suffix) => (REQUEST_VIEW_OPEN.has(key(suffix)) ? " open" : "");
  const msgs = (cur.messages || [])
    .map((m) => {
      const e = content[m.entry_id] || {};
      const flags = [INCLUSION_LABELS[m.inclusion] || m.inclusion, AVAIL_LABELS[m.availability] || ""].filter(Boolean);
      const ev = (m.evidence_ids || []).map((id) => `<button type="button" class="link ev-chip" data-insp-action="goto-evidence" data-evidence-id="${esc(id)}">${esc(id)}</button>`).join(" ");
      const link = m.tool_call_id ? ` · result for <span class="mono">${esc(m.tool_call_id)}</span>` : (m.tool_call_ids || []).length ? ` · requests ${m.tool_call_ids.map((c) => `<span class="mono">${esc(c)}</span>`).join(", ")}` : "";
      const calls = (e.tool_calls || []).map((c) => `<li><span class="mono">${esc(c.tool)}</span>(${esc(JSON.stringify(c.arguments ?? null))})${c.unsupported_keys ? ` · unsupported keys ${esc(c.unsupported_keys.join(", "))}` : ""}</li>`).join("");
      const body = e.text == null ? `<p class="sub">${esc(e.note || "Text not stored.")} ${e.instruction_id ? `Instruction <span class="mono">${esc(e.instruction_id)}</span>.` : ""}</p>` : `<pre class="req-text" tabindex="0">${esc(e.text)}</pre>`;
      return `<li><details data-req-key="${esc(key(`m${m.ordinal}`))}"${open(`m${m.ordinal}`)}><summary><b>#${Number(m.ordinal)} ${esc(m.role)}</b> · ${esc(m.origin)}${m.source_question_id ? ` (${esc(m.source_question_id)})` : ""} · ${flags.map((f) => `<span class="req-flag">${esc(f)}</span>`).join(" ")} · ${esc(fmtBytes(m.bytes || 0))}${link}${m.opaque_fields_omitted_bytes ? ` · opaque fields omitted (${esc(fmtBytes(m.opaque_fields_omitted_bytes))})` : ""} ${ev}</summary>${calls ? `<ul class="req-calls">${calls}</ul>` : ""}${body}</details></li>`;
    })
    .join("");
  const tools = (cur.tools || [])
    .map((t) => `<li><details data-req-key="${esc(key(`t${t.ordinal}`))}"${open(`t${t.ordinal}`)}><summary><span class="mono">${esc(t.name)}</span> · ${esc(INCLUSION_LABELS[t.inclusion] || t.inclusion)} · ${esc(fmtBytes(t.bytes || 0))}</summary><pre class="req-text">${esc(content[t.entry_id]?.text || "")}</pre></details></li>`)
    .join("");
  const excl = (cur.history?.excluded || []).map((x) => `<li><span class="mono">${esc(x.question_id)}</span> · ${esc(x.reason)}</li>`).join("");
  const bc = cur.byte_counts || {};
  const u = cur.usage;
  const orig = resp?.original || null;
  const origHtml = resp
    ? `<details data-req-key="${esc(key("orig"))}"${open("orig")}><summary>Original response for call #${Number(cur.invocation_index)} · ${esc(orig?.availability || "unavailable")}${orig?.bytes != null ? ` · ${esc(fmtBytes(orig.bytes))}` : ""}</summary>${
        typeof orig?.text === "string"
          ? `<pre class="req-text orig" tabindex="0">${esc(orig.text)}</pre><button type="button" class="link" data-insp-action="copy-original" data-call="${Number(cur.invocation_index)}">Copy original</button>`
          : '<p class="sub">No visible text was returned for this call.</p>'
      }${(resp.transformations || []).length ? `<p class="sub">Application transformations: ${esc(resp.transformations.join("; "))}</p>` : ""}</details>`
    : "";
  return `<div class="insp-card" data-testid="request-view">
    <div class="insp-caps">Requests sent for this question</div>
    <div class="call-sel" role="group" aria-label="Model calls">${sel}</div>
    <p class="sub">${d ? `Since call #${Number(prev.invocation_index)}: ${d.added} new, ${d.kept} included again, ${d.removed} no longer included.` : "First call of this question."} Full request below.</p>
    <div class="insp-kv"><span>State</span><b>${esc(STATE_LABELS_REQ[cur.state] || cur.state)}</b></div>
    <div class="insp-kv"><span>Model · transport</span><b class="mono">${esc(cur.model || "")} · ${esc(cur.transport || "")}</b></div>
    <div class="insp-kv"><span>Request size</span><b>${bc.body_bytes != null ? `${esc(fmtBytes(bc.body_bytes))} serialized (messages ${esc(fmtBytes(bc.messages_bytes || 0))}, tools ${esc(fmtBytes(bc.tools_bytes || 0))})` : "Not sent"}</b></div>
    <div class="insp-kv"><span>Reported usage</span><b>${u && u.prompt_tokens != null ? `${formatNumber(u.prompt_tokens, 6)} input · ${u.completion_tokens != null ? formatNumber(u.completion_tokens, 6) : "unavailable"} output (provider-reported)` : "Unavailable (not reported)"}</b></div>
    <div class="insp-kv"><span>Instructions · catalog</span><b class="mono">${esc(cur.instruction?.version || "")} ${esc(String(cur.instruction?.sha256 || "").slice(0, 12))} · ${esc(cur.catalog?.catalog_id || "")}</b></div>
    <div class="insp-kv"><span>Profile · scope</span><b class="mono">${esc(cur.profile?.profile_id || "")} v${Number(cur.profile?.revision || 0)} · ${esc(cur.authorization_scope?.scope_id || "")}</b></div>
    <div class="insp-caps" style="margin-top:8px">Messages (array order)</div>
    <ol class="req-msgs">${msgs || "<li class='sub'>No messages (blocked before dispatch).</li>"}</ol>
    <div class="insp-caps">Tool definitions (separate request field)</div>
    <ul class="req-tools">${tools || "<li class='sub'>None</li>"}</ul>
    <details data-req-key="${esc(key("settings"))}"${open("settings")}><summary>Other settings</summary>${fmtJsonBlock(cur.settings || {})}</details>
    ${excl ? `<div class="insp-caps">Excluded history</div><ul class="req-excl">${excl}</ul>` : ""}
    ${evidenceVisibilityHtml(cur, cur?.source?.snapshot_id || null, ctx.origins || {})}
    ${origHtml}
    <p class="sub">${esc((cur.unknowns || [])[0] || "")} Application request, simulation and external response are labeled separately above.</p>
  </div>`;
}

/** WB-43: the next-send preview's freshness label (never shows stale values as current). */
export function previewStatusBanner(status, hasPreview) {
  if (!hasPreview && status === "error") {
    return '<div class="insp-banner warn" role="status" data-preview-status="error">Preview unavailable. Refresh preview to try again; nothing was sent.</div>';
  }
  if (!hasPreview) return "";
  if (status === "updating") {
    return '<div class="insp-banner" role="status" data-preview-status="updating">Updating… The values below are from the previous preview and may be out of date.</div>';
  }
  if (status === "stale") {
    return '<div class="insp-banner warn" role="status" data-preview-status="stale">Out of date: something changed since this preview (question, draft, references, policy, sharing or source). It refreshes when Context is open; use Refresh preview.</div>';
  }
  if (status === "error") {
    return '<div class="insp-banner warn" role="status" data-preview-status="error">Preview unavailable: the last refresh failed. The values below are from an earlier preview and may be out of date. Refresh preview to try again.</div>';
  }
  return "";
}

function originsFor(traces, records) {
  const out = {};
  for (const r of records?.requests || []) {
    const v = r.evidence_visibility || {};
    const ids = [...(v.current_turn || []), ...(v.supplied_prior || []), ...(v.excluded_prior || []).flatMap((g) => g.ids || [])];
    for (const id of ids) {
      if (!(id in out)) out[id] = findInspectionOrigin(traces, id);
    }
  }
  return out;
}

function renderContextTab(state, trace) {
  const preview = state.inspector?.contextPreview || null;
  const plannedProj = preview?.history_projection || null;
  const plannedCap = preview?.capacity || null;
  const previewBanner = previewStatusBanner(state.inspector?.contextPreviewStatus || "current", Boolean(preview));

  const plannedHtml = preview
    ? `
      <div class="insp-kv"><span>Policy for next send</span><b>${esc(plannedProj?.history_mode || "full")}${plannedProj?.requested_recent_exchanges ? ` (last ${plannedProj.requested_recent_exchanges})` : ""} · ${esc(describeToolPayloadPolicy(plannedProj))}</b></div>
      <p class="sub" style="margin:4px 0 2px">${esc(plannedProj?.policy_note || HISTORY_TOOL_PAYLOAD_NOTE)}</p>
      <div class="insp-kv"><span>Planned history</span><b>${plannedProj?.included_count || 0} included · ${plannedProj?.excluded_count || 0} excluded</b></div>
      <div class="insp-kv"><span>Staged explicit references</span><b>${
        (preview.attached_objects || []).length
          ? esc(preview.attached_objects.map((r) => `${r.name} (${r.id})`).join(", "))
          : "None (viewport selection alone is never sent)"
      }</b></div>
      <div class="insp-kv"><span>Context capacity</span><b>${
        plannedCap?.capacity_known
          ? `${formatNumber(plannedCap.context_capacity_tokens, 6)} tokens (est. ${formatNumber(plannedCap.estimated_input_tokens, 6)} + ${formatNumber(plannedCap.output_and_tool_reserve_tokens, 6)} reserve)`
          : "Unknown (set on profile to enable pre-send check)"
      }</b></div>
      ${plannedCap?.exceeds_capacity ? `<div class="insp-banner warn">${esc(plannedCap.note)}</div>` : ""}
      ${renderPlannedContextBlock(preview)}
      ${
        plannedProj?.excluded_questions?.length
          ? `<div class="sub" style="margin-top:6px"><b>Excluded from next send:</b> ${plannedProj.excluded_questions.map((ex) => `Q${ex.order} (${esc(ex.reason)})`).join(", ")}</div>`
          : ""
      }
    `
    : `<p class="sub">Click Refresh preview to compute planned history and staged references for the next send.</p>`;

  let recordedHtml = '<p class="sub">No recorded provider calls for this question yet.</p>';
  if (trace) {
    const proj = trace.history_projection || null;
    const projBox = proj
      ? `<div class="insp-banner">
          <b>Recorded history projection (${esc(proj.history_mode)}):</b>
          ${proj.included_count} included (${esc((proj.included_question_ids || []).join(", ") || "none")}) ·
          ${proj.excluded_count} excluded${
            (proj.excluded_questions || []).length
              ? `: ${proj.excluded_questions.map((e) => `Q${e.order} [${esc(e.reason)}]`).join(", ")}`
              : ""
          }.
          <div class="sub" style="margin-top:4px">${esc(describeToolPayloadPolicy(proj))}${proj.policy_note ? ` · ${esc(proj.policy_note)}` : ""}</div>
        </div>`
      : "";
    const invBlocks = (trace.invocations || [])
      .map(
        (inv) => `
          <details class="act-ctx-details" ${inv.invocation_index === (trace.invocations || []).length ? "open" : ""}>
            <summary>Model call #${inv.invocation_index} · ${inv.input_context?.reported_prompt_tokens != null ? `${formatNumber(inv.input_context.reported_prompt_tokens, 6)} reported input tokens` : "sizes only"} · ${esc(fmtBytes(inv.input_context?.total_bytes || 0))}</summary>
            <div class="act-ctx-body">${renderContextCategoryTable(inv.input_context)}</div>
          </details>
        `,
      )
      .join("");
    recordedHtml = `${projBox}${invBlocks || '<p class="sub">No provider invocations recorded.</p>'}`;
  }

  return `
    <div class="insp-card">
      <div class="row wrap" style="margin-bottom:8px">
        <div class="insp-caps" style="margin:0">Planned context before next send</div>
        <button type="button" class="link right" data-insp-action="refresh-context">↻ Refresh preview</button>
      </div>
      ${previewBanner}
      <div data-preview-body class="${["stale", "updating", "error"].includes(state.inspector?.contextPreviewStatus) && preview ? "preview-stale" : ""}">${plannedHtml}</div>
    </div>
    ${state.inspector?.evidenceReturn ? `<div class="insp-banner" data-testid="ev-origin">Showing where <span class="mono">${esc(state.inspector.evidenceReturn.inspectionId)}</span> was recorded. <button type="button" class="link" data-insp-action="evidence-back">← Back to call #${Number(state.inspector.evidenceReturn.call || 1)} of the question you were reading</button></div>` : ""}
    ${state.inspector?.evidenceNotice ? `<div class="insp-banner warn" role="status">${esc(state.inspector.evidenceNotice)}</div>` : ""}
    ${trace ? renderRequestView(state.inspector?.requestRecords?.[trace.request_id], state.inspector?.contextCall?.[trace.request_id], trace.request_id, { origins: originsFor(state.liveSession?.traces || [], state.inspector?.requestRecords?.[trace.request_id]) }) : ""}
    <div class="insp-card">
      <div class="insp-caps">Actual transmitted context for selected question</div>
      ${recordedHtml}
    </div>
  `;
}

function renderToolsTab(state, trace) {
  const catalog = state.liveStatus?.tool_catalog || null;
  const catalogHtml = catalog
    ? `
      <div class="sub" style="margin-bottom:8px">
        Catalog <span class="mono">${esc(catalog.catalog_id)}</span> ·
        Schema <span class="mono">${esc(catalog.schema_version)}</span> ·
        Authority: <b>${esc(catalog.authority_class)}</b> ·
        SHA-256: <span class="mono">${esc((catalog.sha256 || "").slice(0, 16))}…</span>
      </div>
      ${(catalog.tools || [])
        .map(
          (t) => `<details class="act-ctx-details">
            <summary><span class="mono">${esc(t.name)}</span> · ${esc(t.authority_class)} · ${esc(t.units)}</summary>
            <div class="act-ctx-body">
              <p class="sub">${esc(t.description)}</p>
              ${fmtJsonBlock(t.definition)}
            </div>
          </details>`,
        )
        .join("")}
    `
    : '<p class="sub">Tool catalog unavailable.</p>';

  const attempts = [];
  for (const inv of trace?.invocations || []) {
    for (const att of inv.tool_attempts || []) {
      attempts.push(att);
    }
  }
  const attemptsHtml = attempts.length
    ? attempts
        .map((att) => {
          const subArgs = att.submitted_args || {};
          const argPairs = Object.keys(subArgs).length
            ? Object.keys(subArgs)
                .map((k) => `<span class="mono">${esc(k)}=${esc(JSON.stringify(subArgs[k]))}</span>`)
                .join(" · ")
            : '<span class="sub">None</span>';
          const calcBtn = att.calculation_id
            ? `<button type="button" class="link" data-action="open-method" data-calc-id="${esc(att.calculation_id)}">Show calculation ↗</button>`
            : "";
          const statusText = String(att.status || "ok").trim();
          const summaryText = String(att.summary || "").trim();
          const showSummary =
            summaryText && summaryText.toLowerCase() !== statusText.toLowerCase();
          return `
            <div class="act-attempt ${esc(att.status || "ok")}">
              <div class="row wrap act-attempt-head">
                <span class="mono"><b>#${att.attempt_index}</b> (call #${att.invocation_index}) ${esc(att.tool)}</span>
                ${pill(statusText, statusPillClass(att.status))}
                ${showSummary ? `<span class="sub">${esc(summaryText)}</span>` : ""}
                <span class="sub right">${esc(fmtDur(att.elapsed_ms))}</span>
                ${calcBtn}
              </div>
              ${
                att.recovery
                  ? `<div class="act-recovery ${esc(att.recovery.status || "unresolved")}">${esc(att.recovery.summary || "")}</div>`
                  : ""
              }
              <div class="act-attempt-body">
                <div class="act-detail-line"><b>Sanitized arguments:</b> ${argPairs}</div>
                ${
                  att.omitted_args?.length
                    ? `<div class="act-detail-line"><span class="sub">Omitted defaults:</span> <span class="mono">${esc(att.omitted_args.join(", "))}</span></div>`
                    : ""
                }
                ${
                  att.unknown_keys?.length
                    ? `<div class="act-detail-line"><span class="sub">Rejected unknown key names (values omitted):</span> <span class="mono">${esc(att.unknown_keys.join(", "))}</span></div>`
                    : ""
                }
                ${
                  att.result_lines?.length
                    ? `<ul class="act-res-list">${att.result_lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>`
                    : ""
                }
              </div>
            </div>
          `;
        })
        .join("")
    : '<p class="sub">No tool attempts recorded for the selected question.</p>';

  return `
    <div class="insp-card">
      <div class="insp-caps">Per-attempt sanitized tool log</div>
      <div class="act-attempts-list">${attemptsHtml}</div>
    </div>
    <div class="insp-card">
      <div class="insp-caps">Allowed read-only tool definitions</div>
      ${catalogHtml}
    </div>
  `;
}

function renderUsageTab(state, trace) {
  const usageTotals = state.liveStatus?.usage || {};
  const realU = usageTotals.real || {};
  const simU = usageTotals.simulated || {};
  const traces = state.liveSession?.traces || [];

  let convCalls = 0;
  let convIn = 0;
  let convInKnown = 0;
  let convOut = 0;
  let convOutKnown = 0;
  let convUsd = 0;
  let convUsdKnown = 0;
  for (const t of traces) {
    const c = Number(t.counts?.provider_calls || 0);
    convCalls += c;
    if (typeof t.summary?.prompt_tokens === "number") {
      convIn += t.summary.prompt_tokens;
      convInKnown += Number(t.summary.prompt_tokens_calls || 0);
    }
    if (typeof t.summary?.completion_tokens === "number") {
      convOut += t.summary.completion_tokens;
      convOutKnown += Number(t.summary.completion_tokens_calls || 0);
    }
    if (typeof t.summary?.cost_usd === "number") {
      convUsd += t.summary.cost_usd;
      convUsdKnown += Number(t.summary.cost_known_calls || 0);
    }
  }

  const invRows = (trace?.invocations || [])
    .map((inv) => {
      const reqM = inv.requested_model || "";
      const repM =
        "provider_reported_model" in inv
          ? inv.provider_reported_model
          : inv.actual_model !== undefined
            ? inv.actual_model
            : inv.model;
      const idStatus =
        inv.model_identity_status ||
        (inv.model_mismatch
          ? "mismatch"
          : repM == null || repM === ""
            ? "unreported"
            : reqM && repM !== reqM
              ? "accepted_canonical_variant"
              : "exact_match");
      let mHtml;
      if (!repM || idStatus === "unreported") {
        mHtml = `<span class="mono">${esc(reqM ? `Requested: ${reqM}` : "—")}</span> ${pill("unreported", "pill-unavail")}`;
      } else if (idStatus === "mismatch") {
        mHtml = `<span class="mono">${esc(reqM ? `${reqM} → ${repM}` : repM)}</span> ${pill("mismatch", "pill-warn")}`;
      } else if (idStatus === "accepted_canonical_variant") {
        mHtml = `<span class="mono">${esc(reqM ? `${reqM} → ${repM}` : repM)}</span> ${pill("canonical variant", "pill-resolved")}`;
      } else {
        mHtml = `<span class="mono">${esc(repM)}</span>`;
      }
      const util =
        typeof inv.output_utilization_pct === "number"
          ? `${inv.output_utilization_pct.toFixed(1)}%`
          : "—";
      return `<tr>
        <td>#${inv.invocation_index}</td>
        <td>${mHtml}${inv.upstream_provider ? `<br><small class="sub">Provider: ${esc(inv.upstream_provider)}</small>` : ""}</td>
        <td>${pill(inv.finish_reason || "unknown", statusPillClass(inv.finish_reason))}</td>
        <td class="num">${inv.prompt_tokens != null ? esc(formatNumber(inv.prompt_tokens, 6)) : "Unavailable"}</td>
        <td class="num">${inv.completion_tokens != null ? `${esc(formatNumber(inv.completion_tokens, 6))} / ${esc(formatNumber(inv.max_output_tokens || 0, 6))} (${esc(util)})` : "Unavailable"}</td>
        <td class="num">${inv.reasoning_tokens != null ? esc(formatNumber(inv.reasoning_tokens, 6)) : "Unavailable"}</td>
        <td class="num">${inv.non_reasoning_completion_tokens != null ? esc(formatNumber(inv.non_reasoning_completion_tokens, 6)) : "Unavailable"}</td>
        <td class="num">${esc(fmtDur(inv.elapsed_ms))}</td>
        <td class="num">${esc(fmtUsd(inv.cost_usd))}</td>
      </tr>`;
    })
    .join("");

  const renderLedgerRow = (label, led) => `
    <tr>
      <td><b>${esc(label)}</b></td>
      <td class="num">${Number(led.provider_calls || 0)}</td>
      <td class="num">${esc(fmtTokCov(led.prompt_tokens, Number(led.prompt_tokens_calls || 0), Number(led.provider_calls || 0)))}</td>
      <td class="num">${esc(fmtTokCov(led.completion_tokens, Number(led.completion_tokens_calls || 0), Number(led.provider_calls || 0)))}</td>
      <td class="num">${esc(fmtTokCov(led.reasoning_tokens, Number(led.reasoning_tokens_calls || 0), Number(led.provider_calls || 0)))}</td>
      <td class="num">${esc(fmtUsd(led.reported_usd))}${Number(led.missing_cost_calls || 0) > 0 ? ` <small class="sub">(${led.missing_cost_calls} unknown)</small>` : ""}</td>
      <td class="num">${Number(led.interrupted_questions || 0)} / ${Number(led.unobserved_in_flight_calls || 0)}</td>
    </tr>
  `;

  const qSum = trace?.summary || null;
  const qCallCount = Number(trace?.counts?.provider_calls || (trace?.invocations || []).length);
  const qFootHtml =
    qSum && qCallCount > 0
      ? `<tfoot><tr>
          <td colspan="3"><b>Question total (${qCallCount} ${qCallCount === 1 ? "call" : "calls"})</b></td>
          <td class="num"><b>${esc(fmtTokCov(qSum.prompt_tokens, Number(qSum.prompt_tokens_calls || 0), qCallCount))}</b></td>
          <td class="num"><b>${esc(fmtTokCov(qSum.completion_tokens, Number(qSum.completion_tokens_calls || 0), qCallCount))}</b></td>
          <td class="num"><b>${esc(fmtTokCov(qSum.reasoning_tokens, Number(qSum.reasoning_tokens_calls || 0), qCallCount))}</b></td>
          <td class="num"><b>${esc(fmtTokCov(qSum.non_reasoning_completion_tokens, Number(qSum.non_reasoning_calls || 0), qCallCount))}</b></td>
          <td class="num"><b>${esc(fmtDur(qSum.provider_time_ms))}</b></td>
          <td class="num"><b>${esc(fmtUsd(qSum.cost_usd, { approximate: Boolean(qSum.cost_approximate) }))}</b></td>
        </tr></tfoot>`
      : "";

  return `
    <div class="insp-card">
      <div class="insp-caps">Advisory usage policy (AD-01)</div>
      <p class="sub">OpenRouter is your billing reference. Reported USD figures here are informational and never block asks. Missing metadata stays <b>Unavailable</b>/<b>Unknown</b>; confirmed zeros remain <b>0</b>.</p>
      <div class="act-totals-grid" style="margin-top:8px">
        <div class="act-stat"><span>Conversation questions</span><b>${traces.length}</b></div>
        <div class="act-stat"><span>Conversation model calls</span><b>${convCalls}</b></div>
        <div class="act-stat"><span>Conversation input tokens</span><b>${esc(fmtTokCov(convInKnown ? convIn : null, convInKnown, convCalls))}</b></div>
        <div class="act-stat"><span>Conversation completion</span><b>${esc(fmtTokCov(convOutKnown ? convOut : null, convOutKnown, convCalls))}</b></div>
        <div class="act-stat"><span>Conversation reported USD</span><b>${convUsdKnown ? esc(fmtUsd(convUsd, { approximate: convUsdKnown > 1 })) : "Unknown"}</b></div>
      </div>
    </div>
    <div class="insp-card">
      <div class="insp-caps">Selected question per-invocation usage</div>
      <div class="md-table-wrap">
        <table class="act-ctx-table">
          <thead><tr><th>Call</th><th>Model &amp; provider</th><th>Finish</th><th class="num">Input</th><th class="num">Completion / Max</th><th class="num">Reasoning</th><th class="num">Non-reasoning</th><th class="num">Time</th><th class="num">Reported USD</th></tr></thead>
          <tbody>${invRows || '<tr><td colspan="9" class="sub">No invocations recorded for this question.</td></tr>'}</tbody>
          ${qFootHtml}
        </table>
      </div>
    </div>
    <div class="insp-card">
      <div class="insp-caps">Process-wide server totals (Real vs. Simulated isolated)</div>
      <div class="md-table-wrap">
        <table class="act-ctx-table">
          <thead><tr><th>Ledger</th><th class="num">Calls</th><th class="num">Input</th><th class="num">Completion</th><th class="num">Reasoning</th><th class="num">Reported USD</th><th class="num">Interrupted / Unobserved</th></tr></thead>
          <tbody>
            ${renderLedgerRow("Real OpenRouter", realU)}
            ${renderLedgerRow("Offline Fixture (Simulated)", simU)}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function renderProfilesTab(state) {
  const liveStatus = state.liveStatus || {};
  const pState = liveStatus.profiles_state || { ok: true, profiles: [] };
  const profiles = Array.isArray(pState.profiles) ? pState.profiles : [];
  const activeProf = liveStatus.active_profile || null;
  const seed = liveStatus.env_seed_defaults || {};
  const insp = state.inspector || {};
  const busy = Boolean(state.liveSession?.busy);

  const draft = insp.profileDraft || {
    profile_id: "",
    revision: null,
    name: "",
    model: seed.model || "",
    reasoning_effort: seed.reasoning_effort || "",
    max_output_tokens: seed.max_output_tokens || 8192,
    history_mode: seed.history_mode || "full",
    recent_exchanges: seed.recent_exchanges || 6,
    max_provider_calls_per_ask: seed.max_provider_calls_per_ask || 20,
    max_tool_calls_per_ask: seed.max_tool_calls_per_ask || 50,
    repeated_failure_guard: seed.repeated_failure_guard || 3,
    context_capacity_tokens: seed.context_capacity_tokens || "",
    advisory_cost_warning_usd: seed.advisory_cost_warning_usd || "",
    object_directory: seed.object_directory || "off",
    prior_tool_information: seed.prior_tool_information || "calculation_summaries",
  };

  const corruptBanner = pState.corrupt
    ? `<div class="insp-banner warn"><b>Profile store error:</b> ${esc(pState.error || "Saved profile file is corrupt.")}</div>`
    : "";
  const msgBanner = insp.profileMessage
    ? `<div class="insp-banner ${insp.profileError ? "warn" : ""}">${esc(insp.profileMessage)}</div>`
    : "";

  const listHtml = profiles.length
    ? profiles
        .map((p) => {
          const isSel = draft.profile_id === p.profile_id;
          const isAct = activeProf && activeProf.profile_id === p.profile_id && !activeProf.ad_hoc;
          const blocked = p.support && p.support.activatable === false;
          return `<button type="button" class="insp-ev-btn ${isSel ? "on" : ""}" data-prof-select="${esc(p.profile_id)}">
            <span class="mono">◇</span>
            <span class="insp-ev-main"><b>${esc(p.name)}</b><small class="mono">${esc(p.settings?.model || "")}</small>${blocked ? '<small class="warn-text">Needs correction before activation</small>' : ""}</span>
            ${pill(`v${p.revision}${isAct ? " · active" : ""}`, blocked ? "pill-warn" : isAct ? "pill-resolved" : "pill-unavail")}
          </button>`;
        })
        .join("")
    : '<p class="sub">No saved profiles yet. Enter a concrete vendor/model ID on the right and click <b>Save profile</b>.</p>';

  const efforts = ["", "none", "minimal", "low", "medium", "high", "xhigh"];
  const histOpts = [
    ["full", "Full available (default)"],
    ["recent", "Recent exchanges"],
    ["current_only", "Current question only"],
  ];

  return `
    ${corruptBanner}
    ${msgBanner}
    <div class="insp-grid">
      <div class="insp-card">
        <div class="row wrap" style="margin-bottom:8px">
          <div class="insp-caps" style="margin:0">Saved Agent Profiles</div>
          <button type="button" class="link right" data-prof-action="new" ${busy ? "disabled" : ""}>+ New profile</button>
        </div>
        <p class="sub" style="margin-bottom:8px">Selecting or saving a profile never changes the active model until you click <b>Review &amp; apply…</b>.</p>
        <div class="insp-ev-list">${listHtml}</div>
        <div class="insp-line"></div>
        <div class="insp-caps">Currently active snapshot</div>
        ${
          activeProf
            ? `<div class="sub"><b>${esc(activeProf.name)}</b> · v${activeProf.revision}${activeProf.detached ? " · <b>Detached (deleted from store)</b>" : ""}</div>
               <div class="mono" style="margin-top:3px">${esc(activeProf.settings?.model || "")}</div>`
            : '<p class="sub">None active yet.</p>'
        }
        <p class="sub" style="margin-top:8px">Profiles store no API keys, consent, chat history, or engineering authority.</p>
      </div>
      <div class="insp-card">
        <div class="insp-caps">${draft.profile_id ? `Edit saved profile (v${draft.revision || 1})` : "New profile draft"}</div>
        <form id="insp-profile-form" class="insp-form">
          <label>Profile name
            <input type="text" name="name" value="${esc(draft.name || "")}" placeholder="e.g. Opus · Deep Comparison" required ${busy ? "disabled" : ""}>
          </label>
          <label>OpenRouter concrete model ID (vendor/model)
            <input type="text" name="model" value="${esc(draft.model || "")}" placeholder="e.g. anthropic/claude-opus-5.5" required ${busy ? "disabled" : ""}>
          </label>
          <div class="insp-pair">
            <label>Reasoning effort
              <select name="reasoning_effort" ${busy ? "disabled" : ""}>
                ${efforts
                  .map(
                    (e) =>
                      `<option value="${esc(e)}" ${(draft.reasoning_effort || "") === e ? "selected" : ""}>${e ? esc(e) : "Provider default (omit)"}</option>`,
                  )
                  .join("")}
              </select>
            </label>
            <label>Max output tokens (256–32768)
              <input type="number" name="max_output_tokens" min="256" max="32768" value="${esc(String(draft.max_output_tokens ?? 8192))}" required ${busy ? "disabled" : ""}>
            </label>
          </div>
          <div class="insp-pair">
            <label>Conversation history
              <select name="history_mode" ${busy ? "disabled" : ""}>
                ${histOpts
                  .map(
                    ([val, lbl]) =>
                      `<option value="${val}" ${(draft.history_mode || "full") === val ? "selected" : ""}>${esc(lbl)}</option>`,
                  )
                  .join("")}
              </select>
            </label>
            <label>Recent exchanges (for Recent mode)
              <input type="number" name="recent_exchanges" min="1" max="50" value="${esc(String(draft.recent_exchanges ?? 6))}" ${busy ? "disabled" : ""}>
            </label>
          </div>
          <div class="insp-pair" data-testid="context-controls">
            <label>Object directory
              <select name="object_directory" ${busy ? "disabled" : ""}>
                ${[["off", "Off (default)"], ["referenced", "Previously referenced or discovered"], ["all", "All inspectable objects"]]
                  .map(([v, l]) => `<option value="${v}" ${(draft.object_directory || "off") === v ? "selected" : ""}>${esc(l)}</option>`)
                  .join("")}
              </select>
            </label>
            <label>Previous tool information
              <select name="prior_tool_information" ${busy ? "disabled" : ""}>
                ${[["calculation_summaries", "Calculation summaries (default)"], ["none", "None"], ["selected", "Selected results"], ["all_compatible", "All compatible results"]]
                  .map(([v, l]) => `<option value="${v}" ${(draft.prior_tool_information || "calculation_summaries") === v ? "selected" : ""}>${esc(l)}</option>`)
                  .join("")}
              </select>
            </label>
          </div>
          <p class="sub" style="margin:2px 0 6px">Directory and earlier inspection results apply to imported models and studies; they are sent as one labelled block with each question and need sharing approval. The sample walls support Off with None or Calculation summaries. Imported sources have no calculation summaries.</p>
          <div class="insp-pair">
            <label>Model calls / question (1–50)
              <input type="number" name="max_provider_calls_per_ask" min="1" max="50" value="${esc(String(draft.max_provider_calls_per_ask ?? 20))}" required ${busy ? "disabled" : ""}>
            </label>
            <label>Tool attempts / question (1–200)
              <input type="number" name="max_tool_calls_per_ask" min="1" max="200" value="${esc(String(draft.max_tool_calls_per_ask ?? 50))}" required ${busy ? "disabled" : ""}>
            </label>
          </div>
          <div class="insp-pair">
            <label>Stop after the same failed request in N consecutive model calls (1–20)
              <input type="number" name="repeated_failure_guard" min="1" max="20" value="${esc(String(draft.repeated_failure_guard ?? 3))}" required ${busy ? "disabled" : ""}>
            </label>
            <label>Known context capacity (optional tokens)
              <input type="number" name="context_capacity_tokens" min="1024" max="2000000" value="${esc(String(draft.context_capacity_tokens ?? ""))}" placeholder="Unknown" ${busy ? "disabled" : ""}>
            </label>
          </div>
          <label>Advisory cost warning USD (optional, display-only)
            <input type="number" step="0.01" min="0.01" name="advisory_cost_warning_usd" value="${esc(String(draft.advisory_cost_warning_usd ?? ""))}" placeholder="None (informational only)" ${busy ? "disabled" : ""}>
          </label>
          <label style="display:flex;align-items:center;gap:8px;margin-top:6px">
            <input type="checkbox" name="retain_prior_tool_payloads" style="width:auto;margin:0" ${draft.retain_prior_tool_payloads ? "checked" : ""} disabled aria-describedby="retain-note">
            <span>Retain earlier raw tool payloads in history · <b>unavailable</b></span>
          </label>
          <p class="sub" id="retain-note" style="margin:2px 0 4px">${esc(HISTORY_TOOL_PAYLOAD_NOTE)} Tool requests and results are sent only within the question that produced them.${(draft.history_mode || "full") === "current_only" ? " With Current question only, no earlier exchanges are sent at all." : ""}</p>
          ${
            draft.retain_prior_tool_payloads
              ? `<div class="insp-banner warn" role="status"><b>Requested on / unavailable.</b> This ${draft.profile_id ? `saved revision (v${draft.revision || 1})` : "draft"} asks to retain earlier raw tool payloads, which ThermalFEA never sends. It stays readable and unchanged on disk, but cannot be activated until corrected.
                  <div class="row wrap" style="gap:6px;margin-top:6px">
                    <button type="button" data-prof-action="retain-off" ${busy ? "disabled" : ""}>Turn off in this draft</button>
                    ${draft.profile_id ? `<button type="button" data-prof-action="clone-retain-off" ${busy ? "disabled" : ""}>Clone with it off</button>` : ""}
                  </div>
                </div>`
              : ""
          }
          <div class="row wrap" style="gap:6px;margin-top:10px">
            <button type="button" data-prof-action="save" ${busy ? "disabled" : ""}>Save profile</button>
            <button type="button" class="p" data-prof-action="review-apply" ${busy ? "disabled" : ""}>Review &amp; apply…</button>
            ${
              draft.profile_id
                ? `<button type="button" data-prof-action="duplicate" ${busy ? "disabled" : ""}>Duplicate</button>
                   <button type="button" class="stop-btn" data-prof-action="delete" ${busy ? "disabled" : ""}>Delete</button>`
                : ""
            }
          </div>
        </form>
      </div>
    </div>
  `;
}

function renderExportTab(state) {
  const ls = state.liveSession || {};
  const traces = ls.traces || [];
  const expPreview = state.inspector?.exportPreview || null;
  const hasConv = Boolean(ls.authorized && ls.conversationId);
  const incompleteCount = traces.filter((t) => t.incomplete).length;

  return `
    <div class="insp-card">
      <div class="insp-caps">Canonical investigation export · thermalfea-investigation/1</div>
      <p>Exports the server-owned records for this conversation as a validated UTF-8 JSON file and a matching human-readable Markdown report. Exporting is strictly observational and never runs tools or provider calls.</p>
      <div class="insp-kv"><span>Active conversation</span><b class="mono">${esc(ls.conversationId || "Not authorized")}</b></div>
      <div class="insp-kv"><span>Included questions</span><b>${traces.length}${incompleteCount ? ` (${incompleteCount} incomplete/interrupted)` : ""}</b></div>
      <div class="insp-kv"><span>Redacted automatically</span><b>Credentials, private reasoning, hidden prompt body, unsupported arg values, transient handles, local paths</b></div>
      <div class="insp-banner warn" style="margin:10px 0">
        <b>Sharing notice:</b> Sanitization removes secrets and internal handles, but legitimate engineering parameters and your typed text remain in the file and may be sensitive. Review before sharing.
      </div>
      <div class="row wrap" style="gap:8px;margin-top:10px">
        <button type="button" class="p" data-insp-action="export-json" ${hasConv ? "" : "disabled"}>Download JSON</button>
        <button type="button" data-insp-action="export-md" ${hasConv ? "" : "disabled"}>Download Markdown</button>
        <button type="button" data-insp-action="preview-export" ${hasConv ? "" : "disabled"}>Preview JSON snapshot</button>
      </div>
      ${
        expPreview
          ? `<details style="margin-top:12px" open><summary>Export snapshot preview (${esc(expPreview.export?.export_id || "")})</summary>${fmtJsonBlock(expPreview)}</details>`
          : ""
      }
    </div>
  `;
}

/**
 * Render the entire Agent Inspector panel into ``container`` strictly from typed state.
 */
/**
 * Read-only Execution view of one trace in any container (2C.0.4 Investigations).
 *
 * Reuses the Agent Inspector's event list, details, stable selection (keyed by
 * conversation|request), Previous/Next, arrow keys and Follow latest. It never reads or
 * changes the manual conversation, Inspector tab or selection.
 */
export function renderTraceExecution(container, { trace, conversationId }) {
  const state = {
    liveSession: { traces: trace ? [trace] : [], conversationId, busy: false },
    liveStatus: {},
    inspector: { tab: "Execution", selectedRequestId: trace ? trace.request_id : null },
  };
  container._execState = state;
  wireExecutionNavigation(container, () => container._execState);
  const focusDesc = describeFocus(container);
  captureExecutionDom(container, false);
  container.innerHTML = `<div class="insp-body">${renderExecutionTab(state, trace)}</div>`;
  restoreExecutionDom(container, "Execution", false);
  restoreFocus(container, focusDesc);
}

/** 2C.2A: calculations and inspections are separate kinds of evidence. */
export function renderEvidenceCounts(trace) {
  if (!trace) return "Not recorded";
  let calcs = 0;
  let insps = 0;
  for (const inv of trace.invocations || []) {
    for (const att of inv.tool_attempts || []) {
      if (att.calculation_id) calcs += 1;
      if (att.inspection_id) insps += 1;
    }
  }
  if (!calcs && !insps) return trace.evidence_generated === undefined ? "Not recorded" : "None in this question";
  const parts = [];
  if (calcs) parts.push(`${calcs} calculation${calcs === 1 ? "" : "s"}`);
  if (insps) parts.push(`${insps} inspection${insps === 1 ? "" : "s"}`);
  return esc(parts.join(" · "));
}

/** 2C.2A: the specific repeated-failure stop, with rounds and what was not sent. */
export function renderRepeatGuard(g) {
  if (!g || !Array.isArray(g.signatures)) return "";
  const rows = g.signatures
    .map(
      (s) => `<li><b>${esc(s.tool)}</b>${s.target ? ` · ${esc(s.target)}` : ""} · ${esc(s.failure_category)} in model calls ${s.rounds.map((n) => `#${Number(n)}`).join(", ")} (attempts ${s.attempt_indexes.map((n) => `#${Number(n)}`).join(", ")})</li>`,
    )
    .join("");
  const unsent = (g.unsent_feedback_attempt_indexes || []).map((n) => `#${Number(n)}`).join(", ");
  return `<div class="insp-banner warn" data-testid="repeat-guard"><b>Repeated-failure guard</b> stopped after ${Number(g.observed_count)} consecutive model calls (threshold ${Number(g.threshold)}).<ul>${rows}</ul>${unsent ? `Results of attempts ${unsent} were recorded but not sent to the model.` : ""} No automatic retry was made.</div>`;
}

export function renderAgentInspector(container, state) {
  if (!container) return;
  const insp = state.inspector || { mode: "closed", tab: "Execution" };
  if (insp.mode === "closed") {
    container.hidden = true;
    return;
  }
  container.hidden = false;
  const ls = state.liveSession || {};
  const liveStatus = state.liveStatus || {};
  const cfg = liveStatus.config || {};
  const traces = Array.isArray(ls.traces) ? ls.traces : [];
  const activeTrace = selectActiveTrace(traces, insp.selectedRequestId);
  const tab = insp.tab || "Execution";
  const busy = Boolean(ls.busy);

  const qSelect = traces.length
    ? `<label class="insp-q-pick">
        <span class="sr-only">Select question</span>
        <select data-insp-select-q aria-label="Recorded question">
          ${traces
            .map(
              (t, i) =>
                `<option value="${esc(t.request_id)}" ${activeTrace && t.request_id === activeTrace.request_id ? "selected" : ""}>Q${i + 1} · ${esc(t.status || "running")} · ${esc(String(t.question || "").slice(0, 42))}</option>`,
            )
            .join("")}
        </select>
      </label>`
    : "";

  let bodyHtml = "";
  if (tab === "Overview") bodyHtml = renderOverviewTab(state, activeTrace);
  else if (tab === "Execution")
    bodyHtml =
      (insp.returnToContext
        ? '<div class="row" style="margin-bottom:6px"><button type="button" class="link" data-insp-action="back-to-context">← Back to the request view</button></div>'
        : "") + renderExecutionTab(state, activeTrace);
  else if (tab === "Context") bodyHtml = renderContextTab(state, activeTrace);
  else if (tab === "Tools") bodyHtml = renderToolsTab(state, activeTrace);
  else if (tab === "Usage") bodyHtml = renderUsageTab(state, activeTrace);
  else if (tab === "Profiles") bodyHtml = renderProfilesTab(state);
  else if (tab === "Export") bodyHtml = renderExportTab(state);

  const tabBar = INSPECTOR_TABS.map(
    (t) =>
      `<button type="button" role="tab" aria-selected="${t.id === tab ? "true" : "false"}" class="${t.id === tab ? "on" : ""}" data-insp-tab="${t.id}">${esc(t.label)}</button>`,
  ).join("");

  const activeProf = liveStatus.active_profile;
  const modelPill = activeProf?.settings?.model
    ? `<span class="mono insp-model-pill" title="${esc(activeProf.settings.model)}">${esc(activeProf.settings.model)}</span>`
    : '<span class="sub">No active model</span>';

  const focusDesc = describeFocus(container);
  captureExecutionDom(container);
  container.innerHTML = `
    <div class="insp-bar row wrap">
      <strong style="font-size:16px">Agent Inspector</strong>
      ${pill("Read-only", "pill-resolved")}
      ${pill(executionPathInfo(state.liveStatus).short, executionPathInfo(state.liveStatus).live ? "pill-live" : "pill-fixture")}
      ${modelPill}
      <div class="grow"></div>
      ${qSelect}
      <button type="button" data-insp-action="clear-conv" ${busy || !ls.authorized ? "disabled" : ""}>Clear conversation</button>
      <button type="button" data-insp-action="toggle-mode">${insp.mode === "wide" ? "Dock" : "Expand"}</button>
      <button type="button" class="plain" data-insp-action="close" aria-label="Close Agent Inspector">✕</button>
    </div>
    <nav class="insp-nav" role="tablist" aria-label="Agent Inspector tabs">${tabBar}</nav>
    <div class="insp-body scroll">${bodyHtml}</div>
  `;
  restoreExecutionDom(container, tab);
  restoreFocus(container, focusDesc);
}

/** 2C.2A: planned directory and retained results for the next send (from the assembler). */
export function renderPlannedContextBlock(preview) {
  const pol = preview?.context_policy;
  const blk = preview?.context_block;
  if (!pol || !blk) return "";
  const d = blk.directory;
  const ev = blk.evidence || {};
  const rows = [
    `<div class="insp-kv"><span>Object directory</span><b>${esc(pol.object_directory)}${d ? ` · ${Number(d.count)} object(s), ${esc(fmtBytes(d.bytes || 0))}` : ""}</b></div>`,
    `<div class="insp-kv"><span>Previous tool information</span><b>${esc(pol.prior_tool_information)}${
      ev.mode === "calculation_summaries" ? ` · ${Number(ev.applicable_summaries || 0)} applicable summar${Number(ev.applicable_summaries || 0) === 1 ? "y" : "ies"}` : ""
    }${Array.isArray(ev.included) ? ` · ${ev.included.length} result(s) included` : ""}</b></div>`,
  ];
  if (blk.block_bytes) rows.push(`<div class="insp-kv"><span>Context block</span><b>${esc(fmtBytes(blk.block_bytes))} of ${esc(fmtBytes(blk.limit_bytes || 0))} limit</b></div>`);
  const excl = (ev.excluded || []).map((x) => `<li><span class="mono">${esc(x.id)}</span> · ${esc(x.reason)}</li>`).join("");
  const block = (blk.blocking || []).map((x) => `<li><span class="mono">${esc(x.id)}</span> · ${esc(x.reason)}</li>`).join("");
  const issues = (blk.support_issues || []).map((i) => `<li>${esc(i.reason)}</li>`).join("");
  return `<div data-testid="planned-context">${rows.join("")}${excl ? `<div class="sub">Visibly excluded:</div><ul class="req-excl">${excl}</ul>` : ""}${block ? `<div class="insp-banner warn">The next send is blocked until these selections are reconciled:<ul class="req-excl">${block}</ul></div>` : ""}${issues ? `<div class="insp-banner warn">Unsupported for this source (nothing is substituted):<ul>${issues}</ul></div>` : ""}</div>`;
}
