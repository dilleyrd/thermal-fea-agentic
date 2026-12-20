/**
 * Application bootstrap and event wiring for ThermalFEA Workbench (Increment 2A).
 */

import {
  applyDemoProposal,
  chooseClarificationGoal,
  createInitialDemoState,
  declineDemoProposal,
  isDemoEligible,
  resolveMessageCalculation,
  resolveTopEdgeCoverage,
  runDemoComparison,
  submitUserMessage,
  undoDemoChange,
  updateDraftConductance,
} from "./assistant_demo.js";
import {
  REQUEST_VIEW_OPEN,
  findInspectionOrigin,
  renderAgentInspector,
  resetExecutionViewState,
  selectActiveTrace,
  wireExecutionNavigation,
} from "./inspector.js";
import { connectionsKey } from "./connections.js";
import { applyResponseViewDom, setResponseView } from "./response_view.js";
import { buildShareReviewHtml, isImportSource, isLiveSource } from "./sharing.js";
import { createPollManager, liveTraceUsagePatch } from "./live_poll.js";
import { loadLocalMathRenderer } from "./math.js";
import { initRunner } from "./runner.js";
import {
  buildActivityModalContent,
  buildExamplesModalContent,
  buildHelpContent,
  buildMethodModalContent,
  buildProposalDetailsModal,
  buildStageModalContent,
  buildUnderTheHoodContent,
  isTreeRendering,
  openModal,
  renderComparisonChart,
  renderExplorer,
  renderFooter,
  renderHeader,
  renderInspector,
  renderReadout,
  renderStepper,
  renderStudyPane,
  renderViewTabsAndLayers,
  resetPanelRenderCache,
} from "./panels.js";
import {
  buildApplyRequestPayload,
  buildConversationResetPatch,
  buildReviewApplyPlan,
  createEmptyInspectorState,
  createEmptyLiveSession,
  indexSnapshot,
  isAsyncConversationResultCurrent,
  isPreviewReplyCurrent,
  pickInitialObjectId,
  previewInvalidationKey,
  resolveLiveCalculation,
  store,
} from "./state.js";
import {
  computeProjection,
  esc,
  renderViewport,
  wireViewportInteraction,
} from "./viewport.js";

const SVG_CX = 340;
const SVG_CY = 250;

let _loadSeq = 0;
let _activeAbort = null;
let _liveAbort = null;
let _liveEpoch = 0;

function collectDom() {
  const byId = (id) => document.getElementById(id);
  return {
    sampleSelect: byId("sample-select"),
    sourceLabel: byId("source-label"),
    revisionBadge: byId("revision-badge"),
    demoBadge: byId("demo-badge"),
    readonlyBadge: byId("readonly-badge"),
    inspectorBtn: byId("inspector-btn"),
    unitSelect: byId("unit-select"),
    startOverBtn: byId("start-over-btn"),
    refreshBtn: byId("refresh-btn"),
    helpBtn: byId("help-btn"),
    steps: byId("steps"),
    leftPane: byId("left"),
    collapseLeft: byId("collapse-left"),
    toggleLeft: byId("toggle-left"),
    toggleRight: byId("toggle-right"),
    focusBtn: byId("focus-btn"),
    findInput: byId("find-input"),
    tree: byId("tree"),
    dragLeftV: byId("drag-left-v"),
    inspector: byId("inspector"),
    props: byId("props"),
    views: byId("views"),
    layersBtn: byId("layers-btn"),
    layersPopover: byId("layers-popover"),
    drawing: byId("drawing"),
    graphic: byId("graphic"),
    modeBanner: byId("mode-banner"),
    filterSelect: byId("filter-select"),
    zoomOut: byId("zoom-out"),
    zoomIn: byId("zoom-in"),
    fitBtn: byId("fit-btn"),
    scaleBtn: byId("scale-btn"),
    clearSel: byId("clear-sel"),
    legend: byId("legend"),
    readout: byId("readout"),
    rightTitle: byId("right-title"),
    rightDemoPill: byId("right-demo-pill"),
    clearConvBtn: byId("clear-conv-btn"),
    activityBtn: byId("activity-btn"),
    modeSwitch: byId("mode-switch"),
    rightScroll: byId("right-scroll"),
    action: byId("action"),
    chatFeed: byId("chat-feed"),
    studyScroll: byId("study-scroll"),
    assistantDock: byId("assistant-dock"),
    dockStatus: byId("dock-status"),
    dockStatusText: byId("dock-status-text"),
    stopBtn: byId("stop-btn"),
    returnReviewBtn: byId("return-review-btn"),
    refChips: byId("ref-chips"),
    askInput: byId("ask-input"),
    attachChip: byId("attach-chip"),
    examplesBtn: byId("examples-btn"),
    sendBtn: byId("send-btn"),
    agentInspector: byId("agent-inspector"),
    status: byId("status"),
    basisSummary: byId("basis-summary"),
    underHoodBtn: byId("under-hood-btn"),
    modal: byId("modal"),
    modalTitle: byId("modal-title"),
    modalBody: byId("modal-body"),
    modalClose: byId("modal-close"),
    dragLeft: byId("drag-left"),
    dragRight: byId("drag-right"),
  };
}

function renderAll(dom, state) {
  document.body.classList.toggle("hideL", state.hideLeft);
  document.body.classList.toggle("hideR", state.hideRight);
  const inspMode = state.inspector?.mode || "closed";
  const narrow = typeof window !== "undefined" && window.innerWidth <= 1120;
  const effWide = inspMode === "wide" || (inspMode === "dock" && narrow);
  document.body.classList.toggle("insp-dock", inspMode === "dock" && !narrow);
  document.body.classList.toggle("insp-wide", effWide);
  if (dom.inspectorBtn) {
    dom.inspectorBtn.classList.toggle("on", inspMode !== "closed");
    dom.inspectorBtn.setAttribute("aria-expanded", String(inspMode !== "closed"));
  }

  if (state.error && !state.snapshot) {
    renderHeader(dom, state);
    renderFooter(dom, state);
    dom.steps.innerHTML = "";
    dom.modeBanner.hidden = true;
    dom.graphic.innerHTML = "";
    dom.legend.innerHTML = "";
    dom.readout.innerHTML = "";
    dom.tree.innerHTML = "";
    dom.props.innerHTML = "";
    if (dom.chatFeed) {
      dom.chatFeed.innerHTML = "";
      dom.chatFeed.hidden = true;
    }
    if (dom.assistantDock) dom.assistantDock.hidden = true;
    dom.action.innerHTML = `<div class="error-panel">
      <h3>Could not load backend snapshot</h3>
      <p class="sub" style="margin:6px 0 10px">${esc(state.error)}</p>
      <button type="button" class="p" id="retry-load-btn">Retry</button>
    </div>`;
    dom.studyScroll.innerHTML = "";
    const retryBtn = document.getElementById("retry-load-btn");
    if (retryBtn) {
      retryBtn.addEventListener("click", () => loadSnapshot(dom, state.selectedSample));
    }
    return;
  }

  renderHeader(dom, state);
  renderStepper(dom, state);
  renderViewTabsAndLayers(dom, state);
  renderExplorer(dom, state);
  renderViewport(dom, state);
  renderReadout(dom, state);
  renderStudyPane(dom, state);
  renderAgentInspector(dom.agentInspector, state);
  renderFooter(dom, state);

  dom.graphic.style.cursor =
    state.selectionFilter === "Pan" ? "grab" : "default";
}

async function fetchSamples() {
  try {
    const res = await fetch("/api/samples", { cache: "no-store" });
    if (!res.ok) return { samples: [], defaultSample: null };
    const data = await res.json();
    return {
      samples: Array.isArray(data?.samples) ? data.samples : [],
      defaultSample: typeof data?.default_sample === "string" ? data.default_sample : null,
    };
  } catch {
    return { samples: [], defaultSample: null };
  }
}

async function fetchLiveStatus() {
  try {
    const res = await fetch("/api/live/status", { cache: "no-store" });
    if (!res.ok) return null;
    const data = await res.json();
    if (data && typeof data === "object") {
      store.setState({ liveStatus: data });
      return data;
    }
    return null;
  } catch {
    return null;
  }
}

async function postLiveApi(path, bodyObj, { signal } = {}) {
  const token = store.getState().liveStatus?.csrf_token || "";
  const res = await fetch(path, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      "X-ThermalFEA-Token": token,
    },
    body: JSON.stringify(bodyObj || {}),
    signal,
  });
  const data = await res.json().catch(() => ({}));
  if (data?.spending) {
    const cur = store.getState().liveStatus;
    if (cur) {
      store.setState({ liveStatus: { ...cur, spending: data.spending } });
    }
  }
  return { ok: res.ok, status: res.status, data };
}

// 2C.1: local read-only relationships for the selected object (same Python tool the
// assistant uses; computed locally, never sent to a provider, needs no credentials).
const connectionsInFlight = new Set();
function ensureConnections(state) {
  const handle = state.snapshot?.meta?.snapshot_handle;
  const id = state.selectedId;
  if (!handle || !id || !state.snapshot?.inspection || !state.liveStatus?.csrf_token) return;
  const key = connectionsKey(handle, id);
  if (state.connections?.[key] || connectionsInFlight.has(key)) return;
  connectionsInFlight.add(key);
  const put = (entry) => {
    connectionsInFlight.delete(key);
    const cur = store.getState();
    if (cur.snapshot?.meta?.snapshot_handle !== handle) return; // a newer load replaced it
    store.setState({ connections: { ...(cur.connections || {}), [key]: entry } });
  };
  store.setState({ connections: { ...(state.connections || {}), [key]: { status: "loading" } } });
  postLiveApi("/api/live/inspect", {
    snapshot_handle: handle,
    tool: "trace_connections",
    arguments: { object_id: id, limit: 100 },
  })
    .then(({ ok, data }) =>
      put(ok ? { status: "ok", result: data.result } : { status: "error", error: data?.error }),
    )
    .catch(() => put({ status: "error", error: "Connections are unavailable." }));
  // 2C.2A.2: engineering details from the same local tool (inspect_object); nothing is sent.
  const dkey = `details|${key}`;
  connectionsInFlight.add(dkey);
  postLiveApi("/api/live/inspect", {
    snapshot_handle: handle,
    tool: "inspect_object",
    arguments: { object_id: id },
  })
    .then(({ ok, data }) => {
      connectionsInFlight.delete(dkey);
      const cur = store.getState();
      if (cur.snapshot?.meta?.snapshot_handle !== handle) return;
      store.setState({ objectDetails: { ...(cur.objectDetails || {}), [key]: ok ? { status: "ok", result: data.result } : { status: "error" } } });
    })
    .catch(() => connectionsInFlight.delete(dkey));
}

function revokeLiveOnServer(conversationId = null) {
  const token = store.getState().liveStatus?.csrf_token || "";
  if (!token) return;
  postLiveApi("/api/live/revoke", conversationId ? { conversation_id: conversationId } : {}).catch(
    () => {},
  );
}

function applyConversationReset(
  dom,
  {
    kind = "clear",
    conversationId = null,
    activeProfile = null,
    nextMode = null,
    restoreDemo = false,
    profileMessage = undefined,
    profileError = false,
  } = {},
) {
  _liveEpoch += 1;
  stopLiveEventPoll();
  resetExecutionViewState();
  if (_liveAbort) {
    _liveAbort.abort();
    _liveAbort = null;
  }
  resetPanelRenderCache();
  if (dom?.askInput) dom.askInput.value = "";
  store.setState((cur) => {
    const patch = buildConversationResetPatch(cur, {
      kind,
      conversationId,
      activeProfile,
      nextMode,
      profileMessage,
      profileError,
    });
    if (restoreDemo && cur.snapshot) {
      patch.demo = isDemoEligible(cur.snapshot)
        ? createInitialDemoState(cur.snapshot, { seeded: true })
        : null;
    }
    return patch;
  });
}

function invalidateLiveSession(dom, { nextMode = null, restoreDemo = false } = {}) {
  const s = store.getState();
  if (s.liveSession?.authorized || s.liveSession?.busy) {
    revokeLiveOnServer(s.liveSession.conversationId);
  }
  applyConversationReset(dom, {
    kind: "revoke",
    nextMode,
    restoreDemo,
  });
}

// 2C.1: imported sources start with a sharing review instead of sample authorization.
let _shareReview = null;
async function handleShareReview(dom, { renew = false } = {}) {
  const s = store.getState();
  const handle = s.snapshot?.meta?.snapshot_handle || "";
  if (!handle || s.liveSession?.busy) return;
  await fetchLiveStatus();
  const body = { snapshot_handle: handle };
  if (renew && s.liveSession?.conversationId) body.conversation_id = s.liveSession.conversationId;
  const { ok, data } = await postLiveApi("/api/live/share/preview", body);
  if (!ok) {
    store.setState((cur) => ({
      liveSession: { ...cur.liveSession, error: data?.error || "Sharing review is unavailable." },
      feedVersion: cur.feedVersion + 1,
    }));
    return;
  }
  _shareReview = { handle, data, renew };
  openModal(dom, renew ? "Review sharing for the new model" : "Review sharing", buildShareReviewHtml(data));
}

async function handleShareDecision(dom, act) {
  const review = _shareReview;
  _shareReview = null;
  if (!review) return;
  if (act === "decline") {
    await postLiveApi("/api/live/share/decline", { review_id: review.data.review_id });
    dom.modal.close();
    store.setState((cur) => ({
      liveSession: { ...cur.liveSession, error: null, notice: "Sharing declined. Nothing was sent; local inspection continues." },
      feedVersion: cur.feedVersion + 1,
    }));
    return;
  }
  const { ok, data } = await postLiveApi("/api/live/share/approve", {
    review_id: review.data.review_id,
    model: review.data.destination?.model,
    projection_digest: review.data.scope?.projection_digest,
  });
  dom.modal.close();
  if (!ok || !data?.approved) {
    store.setState((cur) => ({
      liveSession: { ...cur.liveSession, error: data?.error || "Sharing was not approved." },
      feedVersion: cur.feedVersion + 1,
    }));
    return;
  }
  if (data.renewed) {
    store.setState((cur) => ({
      liveSession: { ...cur.liveSession, model: data.sharing?.model || cur.liveSession.model, error: null, errorCode: null },
      feedVersion: cur.feedVersion + 1,
    }));
    await fetchLiveStatus();
    return;
  }
  startFreshLiveSession(dom, data);
  await fetchLiveStatus();
}

function startFreshLiveSession(dom, data) {
  const fresh = createEmptyLiveSession();
  fresh.authorized = true;
  fresh.conversationId = data.conversation_id;
  fresh.snapshotHandle = data.snapshot_handle;
  fresh.sampleKey = data.sample_key || "";
  fresh.model = data.model || "";
  fresh.isFixture = Boolean(data.is_fixture);
  fresh.status = "ready";
  resetExecutionViewState();
  store.setState((cur) => ({
    liveSession: fresh,
    inspector: {
      ...cur.inspector,
      selectedRequestId: null,
      selectedEventSeq: null,
      liveEvents: [],
      liveEventSeq: 0,
      contextPreview: null,
      exportPreview: null,
    },
    attachedId: null,
    attachedName: null,
    attachedObjects: [],
    feedVersion: cur.feedVersion + 1,
    conversationEpoch: Number(cur.conversationEpoch || 0) + 1,
  }));
  if (dom.askInput) dom.askInput.focus();
}

async function handleImportRevoke() {
  const s = store.getState();
  const { data } = await postLiveApi("/api/live/revoke", { conversation_id: s.liveSession?.conversationId });
  await fetchLiveStatus();
  // Records stay readable (the server keeps the conversation); nothing more is sent.
  store.setState((cur) => ({
    liveSession: {
      ...cur.liveSession,
      authorized: false,
      sharingRevoked: true,
      notice: data?.note || "Sharing revoked. Nothing more is sent.",
    },
    feedVersion: cur.feedVersion + 1,
  }));
}

async function handleLiveAuthorize(dom) {
  const s = store.getState();
  const handle = s.snapshot?.meta?.snapshot_handle || "";
  if (!handle || s.liveSession?.busy) return;
  if (isImportSource(s.snapshot)) {
    await handleShareReview(dom);
    return;
  }
  const epoch = ++_liveEpoch;

  store.setState({
    liveSession: {
      ...s.liveSession,
      busy: true,
      error: null,
    },
    feedVersion: s.feedVersion + 1,
  });

  try {
    const { ok, data } = await postLiveApi("/api/live/authorize", {
      snapshot_handle: handle,
    });
    if (epoch !== _liveEpoch) return;
    if (!ok || !data?.authorized) {
      store.setState((cur) => ({
        liveSession: {
          ...cur.liveSession,
          authorized: false,
          busy: false,
          error: data?.error || "Could not authorize live OpenRouter session.",
        },
        feedVersion: cur.feedVersion + 1,
      }));
      return;
    }
    const fresh = createEmptyLiveSession();
    fresh.authorized = true;
    fresh.conversationId = data.conversation_id;
    fresh.snapshotHandle = data.snapshot_handle;
    fresh.sampleKey = data.sample_key;
    fresh.model = data.model || "";
    fresh.isFixture = Boolean(data.is_fixture);
    fresh.status = "ready";
    resetExecutionViewState();
    store.setState((cur) => ({
      liveSession: fresh,
      inspector: {
        ...cur.inspector,
        selectedRequestId: null,
        selectedEventSeq: null,
        liveEvents: [],
        liveEventSeq: 0,
        contextPreview: null,
        exportPreview: null,
      },
      attachedId: null,
      attachedName: null,
      attachedObjects: [],
      feedVersion: cur.feedVersion + 1,
      conversationEpoch: Number(cur.conversationEpoch || 0) + 1,
    }));
    await fetchLiveStatus();
    if (dom.askInput) dom.askInput.focus();
  } catch (err) {
    if (epoch !== _liveEpoch) return;
    store.setState((cur) => ({
      liveSession: {
        ...cur.liveSession,
        busy: false,
        error: err?.message || "Network error while authorizing live session.",
      },
      feedVersion: cur.feedVersion + 1,
    }));
  }
}

// WB-28/WB-30: request-scoped polling with coalesced, change-only store updates.
const _livePoll = createPollManager({
  request: (owner) =>
    postLiveApi("/api/live/events", {
      conversation_id: owner.conversationId,
      request_id: owner.requestId,
      after_seq: owner.cursor,
      ...(owner.token ? { since_token: owner.token } : {}),
    }),
  isCurrent: (owner) =>
    owner.liveEpoch === _liveEpoch &&
    isAsyncConversationResultCurrent(store.getState(), {
      conversationEpoch: owner.convEpoch,
      conversationId: owner.conversationId,
      requireAuthorized: true,
    }),
  shouldContinue: () => Boolean(store.getState().liveSession?.busy),
  onUpdate: (_owner, data) => {
    const patch = liveTraceUsagePatch(store.getState(), data);
    if (patch) store.setState(patch);
  },
});

function stopLiveEventPoll() {
  _livePoll.stop();
}

function mergeServerTrace(trace) {
  const patch = liveTraceUsagePatch(store.getState(), { trace });
  if (patch) store.setState(patch);
}

function startLiveEventPoll(conversationId, requestId, epoch) {
  _livePoll.start({
    scope: "manual",
    conversationId,
    requestId,
    liveEpoch: epoch,
    convEpoch: Number(store.getState().conversationEpoch || 0),
  });
}

async function resyncConversationEvents() {
  const s = store.getState();
  const cid = s.liveSession?.conversationId;
  if (!cid) return;
  const epoch = _liveEpoch;
  const convEpoch = Number(s.conversationEpoch || 0);
  try {
    const { ok, data } = await postLiveApi("/api/live/events", {
      conversation_id: cid,
      after_seq: 0,
    });
    if (
      epoch !== _liveEpoch ||
      !isAsyncConversationResultCurrent(store.getState(), {
        conversationEpoch: convEpoch,
        conversationId: cid,
        requireAuthorized: true,
      })
    ) {
      return;
    }
    if (ok && data && Array.isArray(data.traces)) {
      store.setState((cur) => ({
        liveSession: {
          ...cur.liveSession,
          traces: data.traces,
        },
        liveStatus: cur.liveStatus
          ? {
              ...cur.liveStatus,
              transitions: Array.isArray(data.transitions)
                ? data.transitions
                : cur.liveStatus.transitions,
              usage: data.usage || cur.liveStatus.usage,
            }
          : cur.liveStatus,
      }));
    }
  } catch {
    // Ignore transient sync error
  }
}

// 2C.2A: request records are fetched on demand for the question shown in Context and
// refreshed when that question gains a call or finishes (never carried by the event poll).
const _requestFetchKeys = new Map();
function ensureRequestRecords(state) {
  const insp = state.inspector;
  if (!insp || insp.mode === "closed" || insp.tab !== "Context") return;
  const cid = state.liveSession?.conversationId;
  if (!cid) return;
  const trace = selectActiveTrace(state.liveSession?.traces || [], insp.selectedRequestId);
  const rid = trace?.request_id;
  if (!rid) return;
  const evs = (insp.liveEvents || []).filter(
    (e) => e.request_id === rid && /^(provider_|question_|sharing_blocked)/.test(e.type || ""),
  ).length;
  const key = `${cid}|${evs}|${trace.status || ""}|${(trace.invocations || []).length}`;
  if (_requestFetchKeys.get(rid) === key) return;
  _requestFetchKeys.set(rid, key);
  postLiveApi("/api/live/requests", { conversation_id: cid, request_id: rid })
    .then(({ ok, data }) => {
      if (!ok || !data) return;
      if (store.getState().liveSession?.conversationId !== cid) return;
      store.setState((cur) => ({
        inspector: {
          ...cur.inspector,
          requestRecords: { ...(cur.inspector.requestRecords || {}), [rid]: data },
        },
      }));
    })
    .catch(() => _requestFetchKeys.delete(rid));
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

// WB-43: next-send preview freshness. Each request has a generation; a reply applies only
// if it is the newest request and its inputs (key, draft) are unchanged. The preview never
// calls a provider, grants consent or touches recorded traces.
let _previewGen = 0;
let _previewKey = null;
let _previewTimer = null;
const PREVIEW_DEBOUNCE_MS = 300;

const previewDraft = (dom) => String(dom?.askInput?.value || "").trim();

function setPreviewStatus(status) {
  if (store.getState().inspector?.contextPreviewStatus === status) return;
  store.setState((cur) => ({ inspector: { ...cur.inspector, contextPreviewStatus: status } }));
}

/** Mark the preview stale and, when Context is visible, recompute it after a short pause. */
function invalidateContextPreview(dom) {
  const s = store.getState();
  if (s.inspector?.contextPreview && s.inspector?.contextPreviewStatus !== "updating") setPreviewStatus("stale");
  if (_previewTimer) clearTimeout(_previewTimer);
  _previewTimer = null;
  if (s.inspector?.mode !== "closed" && s.inspector?.tab === "Context") {
    _previewTimer = setTimeout(() => {
      _previewTimer = null;
      refreshContextPreview(dom);
    }, PREVIEW_DEBOUNCE_MS);
  }
}

async function refreshContextPreview(dom) {
  const s = store.getState();
  const handle = s.snapshot?.meta?.snapshot_handle;
  if (!handle) return;
  const epoch = _liveEpoch;
  const convEpoch = Number(s.conversationEpoch || 0);
  const cid = s.liveSession?.conversationId || null;
  _previewGen += 1;
  const ticket = { gen: _previewGen, key: previewInvalidationKey(s), draft: previewDraft(dom) };
  setPreviewStatus("updating");
  let res = null;
  try {
    res = await postLiveApi("/api/live/context_preview", {
      conversation_id: cid,
      snapshot_handle: handle,
      question: ticket.draft,
      attached_object_ids: (s.attachedObjects || []).map((r) => r.id),
    });
  } catch {
    res = null;
  }
  const after = store.getState();
  if (
    epoch !== _liveEpoch ||
    !isAsyncConversationResultCurrent(after, {
      conversationEpoch: convEpoch,
      conversationId: cid,
    }) ||
    after.snapshot?.meta?.snapshot_handle !== handle ||
    !isPreviewReplyCurrent(ticket, { gen: _previewGen, key: previewInvalidationKey(after), draft: previewDraft(dom) })
  ) {
    return; // a later request or changed inputs own the preview (WB-43)
  }
  if (res?.ok && res.data) {
    store.setState((cur) => ({
      inspector: { ...cur.inspector, contextPreview: res.data, contextPreviewStatus: "current" },
    }));
  } else {
    setPreviewStatus("error"); // labelled unavailable; Refresh preview retries
  }
}

function makeDraftFromProfile(prof, seed = {}) {
  const st = prof?.settings || seed || {};
  return {
    profile_id: prof && !prof.ad_hoc ? prof.profile_id : "",
    revision: prof && !prof.ad_hoc ? prof.revision : null,
    name: prof && !prof.ad_hoc ? prof.name : "",
    model: st.model || "",
    reasoning_effort: st.reasoning_effort || "",
    max_output_tokens: st.max_output_tokens ?? 8192,
    history_mode: st.history_mode || "full",
    recent_exchanges: st.recent_exchanges ?? 6,
    retain_prior_tool_payloads: Boolean(st.retain_prior_tool_payloads),
    max_provider_calls_per_ask: st.max_provider_calls_per_ask ?? 20,
    max_tool_calls_per_ask: st.max_tool_calls_per_ask ?? 50,
    repeated_failure_guard: st.repeated_failure_guard ?? 3,
    context_capacity_tokens: st.context_capacity_tokens ?? "",
    advisory_cost_warning_usd: st.advisory_cost_warning_usd ?? "",
    object_directory: st.object_directory || "off",
    prior_tool_information: st.prior_tool_information || "calculation_summaries",
  };
}

function openInspector(dom, { tab = null, requestId = null, mode = null, openerId = null } = {}) {
  const s = store.getState();
  const prev = s.inspector || createEmptyInspectorState();
  const nextMode = mode || (prev.mode === "closed" ? "dock" : prev.mode);
  const nextTab = tab || prev.tab || "Execution";
  let nextDraft = prev.profileDraft;
  if (!nextDraft && s.liveStatus) {
    const saved = s.liveStatus.profiles_state?.profiles || [];
    const lastDraftId = s.liveStatus.profiles_state?.last_selected_draft_id;
    const picked =
      saved.find((p) => p.profile_id === lastDraftId) ||
      saved.find((p) => p.profile_id === s.liveStatus.active_profile?.profile_id) ||
      saved[0] ||
      null;
    nextDraft = makeDraftFromProfile(picked, s.liveStatus.env_seed_defaults);
  }
  store.setState({
    inspector: {
      ...prev,
      mode: nextMode,
      tab: nextTab,
      selectedRequestId: requestId || prev.selectedRequestId,
      selectedEventSeq: requestId ? null : prev.selectedEventSeq,
      profileDraft: nextDraft,
      lastOpenerId: openerId || prev.lastOpenerId,
    },
  });
  resyncConversationEvents();
  if (nextTab === "Context") refreshContextPreview(dom);
}

function closeInspector(dom) {
  const s = store.getState();
  const openerId = s.inspector?.lastOpenerId;
  store.setState({
    inspector: { ...s.inspector, mode: "closed" },
  });
  if (openerId) {
    const el = document.getElementById(openerId);
    if (el && typeof el.focus === "function") el.focus();
  }
}

function readProfileForm(container) {
  const form = container?.querySelector("#insp-profile-form");
  if (!form) return null;
  const val = (n) => form.querySelector(`[name="${n}"]`)?.value ?? "";
  const parseOptInt = (raw) => {
    const t = String(raw ?? "").trim();
    if (!t) return null;
    const n = Number(t);
    return Number.isInteger(n) ? n : Number.NaN;
  };
  const parseOptNum = (raw) => {
    const t = String(raw ?? "").trim();
    if (!t) return null;
    return Number(t);
  };
  const curDraft = store.getState().inspector?.profileDraft || {};
  return {
    profile_id: curDraft.profile_id || "",
    revision: curDraft.revision ?? null,
    name: String(val("name")).trim(),
    settings: {
      gateway: "openrouter",
      model: String(val("model")).trim(),
      reasoning_effort: String(val("reasoning_effort")).trim() || null,
      max_output_tokens: Number(val("max_output_tokens")),
      history_mode: String(val("history_mode")).trim() || "full",
      recent_exchanges: Number(val("recent_exchanges")),
      retain_prior_tool_payloads: Boolean(
        form.querySelector('[name="retain_prior_tool_payloads"]')?.checked,
      ),
      max_provider_calls_per_ask: Number(val("max_provider_calls_per_ask")),
      max_tool_calls_per_ask: Number(val("max_tool_calls_per_ask")),
      repeated_failure_guard: Number(val("repeated_failure_guard")),
      context_capacity_tokens: parseOptInt(val("context_capacity_tokens")),
      advisory_cost_warning_usd: parseOptNum(val("advisory_cost_warning_usd")),
      object_directory: String(val("object_directory") || "off"),
      prior_tool_information: String(val("prior_tool_information") || "calculation_summaries"),
    },
  };
}

function openClearConversationModal(dom) {
  const s = store.getState();
  if (s.liveSession?.busy) return;
  const qCount = (s.liveSession?.traces || []).length;
  openModal(
    dom,
    "Clear conversation?",
    `
      <p>Clearing starts a fresh conversation thread with a new conversation ID.</p>
      <ul class="clean-list">
        <li><b>Removed:</b> Current transcript (${qCount} question${qCount === 1 ? "" : "s"}), pinned references, per-thread Activity, and thread calculations from future payloads and exports.</li>
        <li><b>Kept:</b> Engineering source wall, saved Agent Profiles, active model selection, existing downloaded files, and content-free process usage totals.</li>
      </ul>
      <p class="sub" style="margin-top:8px">Data already transmitted to OpenRouter cannot be recalled.</p>
      <div class="buttons" style="margin-top:12px">
        <button type="button" data-modal-action="export-before-clear">Export JSON first</button>
        <button type="button" data-modal-action="cancel-modal">Cancel</button>
        <button type="button" class="stop-btn" data-modal-action="confirm-clear">Clear conversation</button>
      </div>
    `,
  );
}

function openReviewApplyModal(dom, reviewPlan) {
  const s = store.getState();
  const active = s.liveStatus?.active_profile;
  const oldModel = active?.settings?.model || "None";
  const st = reviewPlan.settings;
  const newModel = st.model || "None";
  const qCount = (s.liveSession?.traces || []).length;
  const isSaved = reviewPlan.mode === "saved";
  const fpShort = reviewPlan.settings_fingerprint
    ? `${reviewPlan.settings_fingerprint.slice(0, 12)}…`
    : "ad hoc";
  const capText =
    st.context_capacity_tokens != null
      ? `${st.context_capacity_tokens.toLocaleString("en-US")} tokens`
      : "Unknown (no local pre-send cap)";
  const warnText =
    st.advisory_cost_warning_usd != null
      ? `$${Number(st.advisory_cost_warning_usd).toFixed(4)} (advisory only)`
      : "None";
  openModal(
    dom,
    `Review & apply ${isSaved ? `${reviewPlan.name} (v${reviewPlan.revision})` : `${reviewPlan.name} (ad hoc)`}?`,
    `
      <p><b>Target:</b> ${isSaved ? `Saved profile <span class="mono">${esc(reviewPlan.profile_id)}:v${reviewPlan.revision}</span> · fingerprint <span class="mono">${esc(fpShort)}</span>` : "Ad hoc configuration (not saved to disk)"}</p>
      <p><b>Gateway &amp; model:</b> <span class="mono">${esc(st.gateway)}</span> · <span class="mono">${esc(oldModel)}</span> → <b class="mono">${esc(newModel)}</b></p>
      <ul class="clean-list" style="margin-top:6px">
        <li><b>Reasoning effort:</b> ${esc(st.reasoning_effort || "Provider default (omit)")} · <b>Max output tokens:</b> ${st.max_output_tokens}</li>
        <li><b>History mode:</b> ${esc(st.history_mode)}${st.history_mode === "recent" ? ` (last ${st.recent_exchanges} exchanges)` : ""} · <b>Prior tool payloads:</b> ${st.retain_prior_tool_payloads ? "Retain" : "Omit (text + SI evidence summary)"}</li>
        <li><b>Object directory:</b> ${esc(st.object_directory || "off")} · <b>Previous tool information:</b> ${esc(st.prior_tool_information || "calculation_summaries")}</li>
        <li><b>Execution guards:</b> ${st.max_provider_calls_per_ask} model calls · ${st.max_tool_calls_per_ask} tool attempts · stop when the same request fails in ${st.repeated_failure_guard} consecutive model calls</li>
        <li><b>Context capacity:</b> ${esc(capText)} · <b>Advisory cost warning:</b> ${esc(warnText)}</li>
      </ul>
      <p class="sub" style="margin-top:8px">Applying activates this exact reviewed configuration for future requests only. Historical questions retain their original model, settings, and evidence. No provider call is made on apply.</p>
      ${
        s.liveSession?.authorized
          ? `<label style="display:flex;align-items:center;gap:8px;margin-top:10px;font-weight:600">
               <input id="apply-clear-chk" type="checkbox" style="width:auto">
               Clear conversation when applying (drops ${qCount} question${qCount === 1 ? "" : "s"}, draft, previews &amp; pinned references)
             </label>`
          : ""
      }
      <div class="buttons" style="margin-top:12px">
        <button type="button" data-modal-action="cancel-modal">Cancel</button>
        <button type="button" class="p" id="confirm-apply-btn" data-modal-action="confirm-apply">Apply &amp; continue</button>
      </div>
    `,
  );
  dom.modalBody._pendingApply = reviewPlan;
  const chk = dom.modalBody.querySelector("#apply-clear-chk");
  const btn = dom.modalBody.querySelector("#confirm-apply-btn");
  if (chk && btn) {
    chk.addEventListener("change", () => {
      btn.textContent = chk.checked ? "Apply & clear conversation" : "Apply & continue";
      btn.classList.toggle("stop-btn", chk.checked);
      btn.classList.toggle("p", !chk.checked);
    });
  }
}

async function triggerExportDownload(fmt) {
  const s = store.getState();
  const cid = s.liveSession?.conversationId;
  if (!cid) return;
  const { ok, data } = await postLiveApi("/api/live/export", {
    conversation_id: cid,
    format: fmt,
    display_temp_unit: s.tempUnit || "K",
  });
  if (!ok || !data) return;
  if (fmt === "preview") {
    store.setState((cur) => ({
      inspector: { ...cur.inspector, exportPreview: data.export || null },
    }));
    return;
  }
  const content =
    fmt === "markdown" ? String(data.markdown || "") : JSON.stringify(data.export, null, 2);
  const ext = fmt === "markdown" ? "md" : "json";
  const mime = fmt === "markdown" ? "text/markdown;charset=utf-8" : "application/json;charset=utf-8";
  const expId = data.export?.export?.export_id || data.export_id || "investigation";
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `thermalfea-${expId}.${ext}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function handleLiveSend(dom) {
  const s = store.getState();
  const ls = s.liveSession;
  if (s.assistantMode !== "live" || !ls?.authorized || ls.busy) return;

  const question = String(dom.askInput?.value || "").trim();
  if (!question) return;

  // Capture ordered explicit references strictly at Send time; later selection clicks cannot retarget.
  const pinnedRefs = (Array.isArray(s.attachedObjects) ? s.attachedObjects : [])
    .map((r) => (s.index?.objectsById.get(r.id) ? r : r))
    .filter((r) => r && r.id);
  const refIds = pinnedRefs.map((r) => r.id);
  const refNames = pinnedRefs.map((r) => r.name || r.id);
  const requestId = `req-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  const epoch = _liveEpoch;
  const convEpoch = Number(s.conversationEpoch || 0);
  const convIdSent = ls.conversationId;

  if (_liveAbort) _liveAbort.abort();
  const abortCtrl = new AbortController();
  _liveAbort = abortCtrl;

  const prevMessages = ls.messages;
  const nextMessages = [
    ...prevMessages,
    {
      who: "user",
      text: question,
      attachedName: refNames[0] || null,
      attachedNames: refNames,
    },
  ];
  if (dom.askInput) dom.askInput.value = "";

  store.setState({
    liveSession: {
      ...ls,
      busy: true,
      activeRequestId: requestId,
      activeQuestion: question,
      activeAttachedObjs: pinnedRefs,
      activeStartedAt: Date.now(),
      status: "waiting",
      currentQuestion: question,
      messages: nextMessages,
      error: null,
    },
    inspector: {
      ...s.inspector,
      selectedRequestId: requestId,
      selectedEventSeq: null,
    },
    attachedId: null,
    attachedName: null,
    attachedObjects: [],
    feedVersion: s.feedVersion + 1,
  });

  startLiveEventPoll(ls.conversationId, requestId, epoch);

  try {
    const { ok, data } = await postLiveApi(
      "/api/live/ask",
      {
        conversation_id: ls.conversationId,
        snapshot_handle: ls.snapshotHandle,
        request_id: requestId,
        question,
        attached_object_ids: refIds,
      },
      { signal: abortCtrl.signal },
    );

    stopLiveEventPoll();
    const cur = store.getState();
    if (
      epoch !== _liveEpoch ||
      !isAsyncConversationResultCurrent(cur, {
        conversationEpoch: convEpoch,
        conversationId: convIdSent,
        requireAuthorized: true,
      }) ||
      cur.assistantMode !== "live" ||
      cur.liveSession?.activeRequestId !== requestId
    ) {
      return;
    }
    _liveAbort = null;

    if (!ok && !data?.trace) {
      // Pre-send validation failure (e.g. context_budget_exceeded, invalid_attachment):
      // restore typed draft AND pinned references cleanly without losing transcript (C08/C09)
      if (dom.askInput && !dom.askInput.value.trim()) {
        dom.askInput.value = question;
      }
      store.setState({
        liveSession: {
          ...cur.liveSession,
          busy: false,
          activeRequestId: null,
          activeQuestion: null,
          activeAttachedObjs: [],
          activeStartedAt: null,
          status: "error",
          messages: prevMessages,
          error: data?.error || "Request was rejected before sending.",
        },
        attachedObjects: pinnedRefs,
        feedVersion: cur.feedVersion + 1,
      });
      await fetchLiveStatus();
      return;
    }

    const returnedCalcs = Array.isArray(data?.calculations) ? data.calculations : [];
    const nextMap = new Map(cur.liveSession.calculationsById);
    for (const c of returnedCalcs) {
      if (c && c.id) nextMap.set(c.id, c);
    }
    const nextActivity = [
      ...cur.liveSession.activity,
      ...(Array.isArray(data?.activity) ? data.activity : []),
    ];
    const existingTraces = Array.isArray(cur.liveSession.traces) ? cur.liveSession.traces : [];
    const nextTraces =
      data?.trace && data.trace.request_id
        ? [
            ...existingTraces.filter((t) => t.request_id !== data.trace.request_id),
            data.trace,
          ]
        : existingTraces;
    const nextActiveCalcId =
      data?.active_calculation_id && nextMap.has(data.active_calculation_id)
        ? data.active_calculation_id
        : cur.liveSession.activeCalcId;

    await fetchLiveStatus();

    if (data?.status === "stopped") {
      const msgs = [
        ...cur.liveSession.messages,
        {
          who: "assistant",
          status: "stopped",
          text: data.text || "Stopped before completing the request.",
          calculations: returnedCalcs,
          trace: data.trace || null,
        },
      ];
      store.setState({
        liveSession: {
          ...cur.liveSession,
          busy: false,
          activeRequestId: null,
          status: "stopped",
          messages: msgs,
          calculationsById: nextMap,
          activeCalcId: nextActiveCalcId,
          activity: nextActivity,
          traces: nextTraces,
          error: null,
        },
        feedVersion: cur.feedVersion + 1,
      });
      return;
    }

    if (data?.status === "refusal") {
      if (dom.askInput && !dom.askInput.value.trim()) {
        dom.askInput.value = question;
      }
      const msgs = returnedCalcs.length
        ? [
            ...cur.liveSession.messages,
            {
              who: "assistant",
              status: "refusal",
              termination: data.termination || "refusal",
              text: data.text || "The provider declined or filtered this response.",
              calculations: returnedCalcs,
              hasNewCalculation: true,
              trace: data.trace || null,
            },
          ]
        : cur.liveSession.messages;
      store.setState({
        liveSession: {
          ...cur.liveSession,
          busy: false,
          activeRequestId: null,
          status: "refusal",
          messages: msgs,
          calculationsById: nextMap,
          activeCalcId: nextActiveCalcId,
          activity: nextActivity,
          traces: nextTraces,
          error: data?.error || "The provider declined or filtered this response.",
        },
        evidenceCollapsed: returnedCalcs.length > 0 ? false : cur.evidenceCollapsed,
        feedVersion: cur.feedVersion + 1,
      });
      return;
    }

    if (!ok || data?.status === "error" || !data?.ok) {
      if (dom.askInput && !dom.askInput.value.trim()) {
        dom.askInput.value = question;
      }
      store.setState({
        liveSession: {
          ...cur.liveSession,
          busy: false,
          activeRequestId: null,
          status: "error",
          calculationsById: nextMap,
          activeCalcId: nextActiveCalcId,
          activity: nextActivity,
          traces: nextTraces,
          error: data?.error || "OpenRouter request could not be completed.",
          errorCode: data?.error_code || null,
        },
        feedVersion: cur.feedVersion + 1,
      });
      return;
    }

    const replyText = String(data.text || "");
    const hasNewCalculation = returnedCalcs.length > 0;
    const msgs = [
      ...cur.liveSession.messages,
      {
        who: "assistant",
        status: data.status || "answer_ready",
        termination: data.termination || null,
        truncated: Boolean(data.truncated),
        truncationNotice: data.truncation_notice || null,
        limitNotice: data.limit_notice || null,
        text: replyText,
        calculations: returnedCalcs,
        inspections: Array.isArray(data.inspections) ? data.inspections : [],
        hasNewCalculation,
        intent: data.intent || null,
        intentBasis: data.intent_basis || null,
        nextAction: data.next_action || null,
        trace: data.trace || null,
        original: data.original_response || null,
      },
    ];
    store.setState({
      liveSession: {
        ...cur.liveSession,
        busy: false,
        activeRequestId: null,
        status: data.status || "answer_ready",
        messages: msgs,
        calculationsById: nextMap,
        activeCalcId: nextActiveCalcId,
        activity: nextActivity,
        traces: nextTraces,
        error: data.status === "partial" && data.error ? data.error : null,
      },
      evidenceCollapsed: hasNewCalculation ? false : cur.evidenceCollapsed,
      feedVersion: cur.feedVersion + 1,
    });
  } catch (err) {
    if (err?.name === "AbortError") return;
    const cur = store.getState();
    if (epoch !== _liveEpoch || cur.liveSession?.activeRequestId !== requestId) return;
    _liveAbort = null;
    if (dom.askInput && !dom.askInput.value.trim()) {
      dom.askInput.value = question;
    }
    store.setState({
      liveSession: {
        ...cur.liveSession,
        busy: false,
        activeRequestId: null,
        status: "error",
        error: err?.message || "Could not reach the local ThermalFEA server.",
      },
      feedVersion: cur.feedVersion + 1,
    });
  }
}

async function handleLiveStop(dom) {
  const s = store.getState();
  const reqId = s.liveSession?.activeRequestId;
  if (!s.liveSession?.busy) return;
  stopLiveEventPoll();
  try {
    await postLiveApi("/api/live/stop", reqId ? { request_id: reqId } : {});
  } catch {
    // Continue stopping client wait even if stop request fails
  }
  _liveEpoch += 1;
  if (_liveAbort) {
    _liveAbort.abort();
    _liveAbort = null;
  }
  store.setState((cur) => ({
    liveSession: {
      ...cur.liveSession,
      busy: false,
      activeRequestId: null,
      activeQuestion: null,
      activeAttachedObjs: [],
      activeStartedAt: null,
      status: "stopped",
      messages: [
        ...cur.liveSession.messages,
        {
          who: "notice",
          text: "Stopped waiting for provider response.",
          requestId: reqId || null,
        },
      ],
    },
    feedVersion: cur.feedVersion + 1,
  }));
  await resyncConversationEvents();
  await fetchLiveStatus();
}

async function handleLiveReconcile() {
  try {
    const { ok } = await postLiveApi("/api/live/reconcile", {});
    if (ok) {
      store.setState((cur) => ({
        liveSession: {
          ...cur.liveSession,
          error: null,
        },
        feedVersion: cur.feedVersion + 1,
      }));
    }
  } catch {
    // Ignore transient error
  }
  await fetchLiveStatus();
}

async function switchAssistantMode(dom, targetMode) {
  const s = store.getState();
  if (!s.snapshot || !isLiveSource(s.snapshot)) return;
  if (s.assistantMode === targetMode) return;
  if (targetMode === "live") {
    invalidateLiveSession(dom, { nextMode: "live", restoreDemo: false });
    await fetchLiveStatus();
  } else {
    invalidateLiveSession(dom, { nextMode: "demo", restoreDemo: true });
  }
}

function snapshotSignature(snap) {
  if (!snap) return "";
  const src = snap.meta?.source || {};
  return [
    src.kind || "",
    src.sample_key || "",
    src.path || "",
    snap.geometry?.build_id || "",
    snap.study?.revision ?? "",
  ].join("|");
}

async function loadSnapshot(
  dom,
  sampleKey = null,
  { preserveSelection = false, resetDemo = false } = {},
) {
  const reqId = ++_loadSeq;
  if (_activeAbort) {
    _activeAbort.abort();
  }
  const controller = new AbortController();
  _activeAbort = controller;

  store.setState({ loading: true, error: null });
  dom.refreshBtn.disabled = true;

  try {
    const prev = store.getState();
    const inSampleMode = Array.isArray(prev.samples) && prev.samples.length > 0;
    const effectiveSample = inSampleMode ? sampleKey : null;
    const query = effectiveSample ? `?sample=${encodeURIComponent(effectiveSample)}` : "";

    const res = await fetch(`/api/snapshot${query}`, {
      cache: "no-store",
      signal: controller.signal,
    });
    const payload = await res.json().catch(() => null);
    // Ignore stale/delayed responses if a newer sample switch or refresh started
    if (reqId !== _loadSeq) return;

    if (!res.ok) {
      const msg = payload?.error || `HTTP ${res.status} from /api/snapshot`;
      throw new Error(msg);
    }
    if (!payload || payload.meta?.schema_version !== "workbench-snapshot/1") {
      throw new Error("Unexpected snapshot schema returned by /api/snapshot.");
    }

    const index = indexSnapshot(payload);
    const sameSnapshot =
      !resetDemo &&
      prev.snapshot !== null &&
      snapshotSignature(prev.snapshot) === snapshotSignature(payload);

    let nextDemo = prev.demo;
    let nextLiveSession = prev.liveSession;
    let nextAssistantMode = prev.assistantMode;
    let nextAttachedId = prev.attachedId;
    let nextAttachedName = prev.attachedName;
    let nextFeedVersion = prev.feedVersion;

    if (!sameSnapshot) {
      // Source changed or refreshed to a new build/revision: clear stale context, draft, demo & live session
      if (prev.liveSession?.authorized || prev.liveSession?.busy) {
        _liveEpoch += 1;
        if (_liveAbort) {
          _liveAbort.abort();
          _liveAbort = null;
        }
        revokeLiveOnServer(prev.liveSession.conversationId);
      }
      resetPanelRenderCache();
      const eligible = isDemoEligible(payload);
      nextDemo = eligible ? createInitialDemoState(payload, { seeded: true }) : null;
      nextLiveSession = createEmptyLiveSession();
      if (!eligible) nextAssistantMode = "demo";
      nextAttachedId = null;
      nextAttachedName = null;
      nextFeedVersion += 1;
      if (dom.askInput) dom.askInput.value = "";
    } else if (nextAttachedId && !index.objectsById.has(nextAttachedId)) {
      // Strictly validate attached object against active snapshot (never substitute by name)
      nextAttachedId = null;
      nextAttachedName = null;
    }

    const prevIdValid =
      preserveSelection && prev.selectedId && index.objectsById.has(prev.selectedId);
    let selectedId;
    if (prevIdValid) {
      selectedId = prev.selectedId;
    } else if (
      nextDemo &&
      nextDemo.phase === "coverage" &&
      nextDemo.analytical?.uncoveredObjs?.[0]?.id
    ) {
      selectedId = nextDemo.analytical.uncoveredObjs[0].id;
    } else {
      selectedId = pickInitialObjectId(payload);
    }

    const activeSample = inSampleMode
      ? effectiveSample || payload.meta?.source?.sample_key || prev.selectedSample
      : null;

    const unit =
      prev.snapshot === null &&
      (payload.meta?.display_temperature_unit === "°C" ||
        payload.meta?.display_temperature_unit === "K")
        ? payload.meta.display_temperature_unit
        : prev.tempUnit;

    store.setState({
      snapshot: payload,
      index,
      selectedSample: activeSample,
      selectedId,
      tempUnit: unit,
      assistantMode: nextAssistantMode,
      demo: nextDemo,
      liveSession: nextLiveSession,
      attachedId: nextAttachedId,
      attachedName: nextAttachedName,
      feedVersion: nextFeedVersion,
      loading: false,
      error: null,
      ...(preserveSelection ? {} : { zoom: 1, panX: 0, panY: 0 }),
    });
  } catch (err) {
    if (err?.name === "AbortError" || reqId !== _loadSeq) return;
    store.setState({
      loading: false,
      error: err?.message || String(err),
    });
  } finally {
    if (reqId === _loadSeq) {
      dom.refreshBtn.disabled = false;
    }
  }
}

function locateObject(dom, objectId) {
  const state = store.getState();
  const { snapshot, index } = state;
  if (!snapshot || !index || !objectId) return;
  const obj = index.objectsById.get(objectId);
  if (!obj) return;

  dom.inspector.open = true;

  const ref = obj.geometry_ref;
  if (ref && Array.isArray(ref.tags) && ref.tags.length > 0) {
    const proj = computeProjection(snapshot, state.stretchMode);
    const pts = [];
    if (ref.dim === 2) {
      for (const t of ref.tags) {
        const surf = index.surfacesByTag.get(Number(t));
        if (surf?.center_m) pts.push(proj.project(surf.center_m[0], surf.center_m[1]));
      }
    } else if (ref.dim === 1) {
      for (const t of ref.tags) {
        const curve = index.curvesByTag.get(Number(t));
        if (Array.isArray(curve?.points)) {
          for (const [x, y] of curve.points) {
            pts.push(proj.project(x, y));
          }
        }
      }
    }
    if (pts.length) {
      const avgX = pts.reduce((a, p) => a + p[0], 0) / pts.length;
      const avgY = pts.reduce((a, p) => a + p[1], 0) / pts.length;
      const targetZoom = Math.max(1, state.zoom);
      store.setState({
        selectedId: objectId,
        hideLeft: false,
        panX: (SVG_CX - avgX) * targetZoom,
        panY: (SVG_CY - avgY) * targetZoom,
        zoom: targetZoom,
      });
      return;
    }
  }

  store.setState({
    selectedId: objectId,
    hideLeft: false,
    zoom: 1,
    panX: 0,
    panY: 0,
  });
}

function toggleFocusMode() {
  const s = store.getState();
  if (s.focusMode) {
    const saved = s.focusSaved || {
      hideLeft: false,
      hideRight: false,
      evidenceCollapsed: false,
    };
    store.setState({
      focusMode: false,
      focusSaved: null,
      hideLeft: saved.hideLeft,
      hideRight: saved.hideRight,
      evidenceCollapsed: saved.evidenceCollapsed,
    });
  } else {
    store.setState({
      focusMode: true,
      focusSaved: {
        hideLeft: s.hideLeft,
        hideRight: s.hideRight,
        evidenceCollapsed: s.evidenceCollapsed,
      },
      hideLeft: true,
      hideRight: true,
      evidenceCollapsed: true,
    });
  }
}

function handleSendMessage(dom, explicitText = null) {
  const state = store.getState();
  if (!state.snapshot) return;
  if (state.assistantMode === "live" && isLiveSource(state.snapshot)) {
    handleLiveSend(dom);
    return;
  }
  if (!state.demo) return;
  const raw = explicitText != null ? explicitText : dom.askInput?.value || "";
  const message = String(raw).trim();
  if (!message) return;

  // Resolve attachedId strictly against active snapshot index (never substitute by name)
  const attachedObj =
    state.attachedId && state.index
      ? state.index.objectsById.get(state.attachedId) || null
      : null;
  const selectedObj =
    state.selectedId && state.index
      ? state.index.objectsById.get(state.selectedId) || null
      : null;

  const nextDemo = submitUserMessage(state.demo, {
    message,
    attachedObject: attachedObj,
    selectedObject: selectedObj,
    snapshot: state.snapshot,
    tempUnit: state.tempUnit,
  });

  if (explicitText == null && dom.askInput) {
    dom.askInput.value = "";
  }
  store.setState({
    demo: nextDemo,
    attachedId: null,
    attachedName: null,
    feedVersion: state.feedVersion + 1,
  });
}

function wireSplitters(dom) {
  const attachHorizontal = (el, isLeft) => {
    el.addEventListener("pointerdown", (e) => {
      el.setPointerCapture(e.pointerId);
      el.classList.add("active");
    });
    el.addEventListener("pointermove", (e) => {
      if (!el.hasPointerCapture(e.pointerId)) return;
      const otherWidth = isLeft
        ? document.getElementById("right").offsetWidth
        : dom.leftPane.offsetWidth;
      const minW = isLeft ? 210 : 300;
      const maxW = Math.max(minW, window.innerWidth - 320 - otherWidth);
      const raw = isLeft ? e.clientX : window.innerWidth - e.clientX;
      const clamped = Math.max(minW, Math.min(maxW, raw));
      document.body.style.setProperty(isLeft ? "--l" : "--r", `${clamped}px`);
    });
    const endDrag = (e) => {
      if (el.hasPointerCapture(e.pointerId)) {
        el.releasePointerCapture(e.pointerId);
      }
      el.classList.remove("active");
    };
    el.addEventListener("pointerup", endDrag);
    el.addEventListener("pointercancel", endDrag);

    el.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      const prop = isLeft ? "--l" : "--r";
      const cur = isLeft
        ? dom.leftPane.offsetWidth
        : document.getElementById("right").offsetWidth;
      const delta = e.key === "ArrowRight" ? (isLeft ? 16 : -16) : (isLeft ? -16 : 16);
      const minW = isLeft ? 210 : 300;
      const clamped = Math.max(minW, Math.min(540, cur + delta));
      document.body.style.setProperty(prop, `${clamped}px`);
    });
  };
  attachHorizontal(dom.dragLeft, true);
  attachHorizontal(dom.dragRight, false);

  // Draggable vertical split between Explorer (#tree) and Inspector (#inspector)
  const vEl = dom.dragLeftV;
  if (vEl) {
    vEl.addEventListener("pointerdown", (e) => {
      vEl.setPointerCapture(e.pointerId);
      vEl.classList.add("active");
    });
    vEl.addEventListener("pointermove", (e) => {
      if (!vEl.hasPointerCapture(e.pointerId)) return;
      const leftRect = dom.leftPane.getBoundingClientRect();
      const rawInspH = leftRect.bottom - e.clientY;
      const maxH = Math.max(120, leftRect.height - 150);
      const clamped = Math.max(110, Math.min(maxH, rawInspH));
      dom.inspector.open = true;
      document.body.style.setProperty("--insp-h", `${clamped}px`);
    });
    const endVDrag = (e) => {
      if (vEl.hasPointerCapture(e.pointerId)) {
        vEl.releasePointerCapture(e.pointerId);
      }
      vEl.classList.remove("active");
    };
    vEl.addEventListener("pointerup", endVDrag);
    vEl.addEventListener("pointercancel", endVDrag);

    vEl.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
      e.preventDefault();
      const leftRect = dom.leftPane.getBoundingClientRect();
      const cur = dom.inspector.offsetHeight || 240;
      const delta = e.key === "ArrowUp" ? 18 : -18;
      const maxH = Math.max(120, leftRect.height - 150);
      const clamped = Math.max(110, Math.min(maxH, cur + delta));
      dom.inspector.open = true;
      document.body.style.setProperty("--insp-h", `${clamped}px`);
    });
  }
}

function wireEvents(dom) {
  // Sample selector updates URL query, cancels in-flight fetch, and resets demo cleanly
  dom.sampleSelect.addEventListener("change", () => {
    const key = dom.sampleSelect.value;
    if (key) {
      window.history.replaceState(null, "", `?sample=${encodeURIComponent(key)}`);
    }
    loadSnapshot(dom, key, { preserveSelection: false, resetDemo: true });
  });

  dom.unitSelect.addEventListener("change", () => {
    store.setState({ tempUnit: dom.unitSelect.value });
  });

  if (dom.startOverBtn) {
    dom.startOverBtn.addEventListener("click", () => {
      const s = store.getState();
      if (!s.snapshot || !isDemoEligible(s.snapshot)) return;
      if (s.assistantMode === "live") {
        invalidateLiveSession(dom, { nextMode: "live", restoreDemo: false });
        return;
      }
      resetPanelRenderCache();
      const freshDemo = createInitialDemoState(s.snapshot, { seeded: false });
      if (dom.askInput) dom.askInput.value = "";
      store.setState({
        demo: freshDemo,
        attachedId: null,
        attachedName: null,
        feedVersion: s.feedVersion + 1,
      });
    });
  }

  if (dom.modeSwitch) {
    dom.modeSwitch.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-assistant-mode]");
      if (!btn) return;
      const mode = btn.getAttribute("data-assistant-mode");
      if (mode === "demo" || mode === "live") {
        switchAssistantMode(dom, mode);
      }
    });
  }

  if (dom.stopBtn) {
    dom.stopBtn.addEventListener("click", () => handleLiveStop(dom));
  }

  dom.refreshBtn.addEventListener("click", () => {
    loadSnapshot(dom, store.getState().selectedSample, {
      preserveSelection: true,
    });
  });

  dom.helpBtn.addEventListener("click", () => {
    const s = store.getState();
    const info = buildHelpContent(Boolean(s.demo), s.assistantMode);
    openModal(dom, info.title, info.html);
  });

  dom.underHoodBtn.addEventListener("click", () => {
    const info = buildUnderTheHoodContent(store.getState().snapshot);
    openModal(dom, info.title, info.html);
  });

  if (dom.inspectorBtn) {
    dom.inspectorBtn.addEventListener("click", () => {
      const s = store.getState();
      if (s.inspector?.mode && s.inspector.mode !== "closed") {
        closeInspector(dom);
      } else {
        openInspector(dom, { openerId: "inspector-btn" });
      }
    });
  }

  if (dom.clearConvBtn) {
    dom.clearConvBtn.addEventListener("click", () => openClearConversationModal(dom));
  }

  if (dom.activityBtn) {
    dom.activityBtn.addEventListener("click", () => {
      const s = store.getState();
      if (s.assistantMode === "live" && isLiveSource(s.snapshot)) {
        openInspector(dom, { tab: "Execution", openerId: "activity-btn" });
        return;
      }
      const info = buildActivityModalContent(s.demo, s.snapshot, {
        assistantMode: s.assistantMode,
        liveSession: s.liveSession,
        liveStatus: s.liveStatus,
      });
      openModal(dom, info.title, info.html);
    });
  }

  dom.modalClose.addEventListener("click", () => dom.modal.close());
  dom.modal.addEventListener("close", () => {
    // Closing the review without a choice declines it (nothing is sent).
    if (_shareReview) {
      const r = _shareReview;
      _shareReview = null;
      postLiveApi("/api/live/share/decline", { review_id: r.data.review_id }).catch(() => {});
    }
  });
  dom.modal.addEventListener("click", (e) => {
    if (e.target === dom.modal) dom.modal.close();
  });
  dom.modalBody.addEventListener("click", async (e) => {
    const shareBtn = e.target.closest("[data-share-act]");
    if (shareBtn) {
      shareBtn.disabled = true;
      await handleShareDecision(dom, shareBtn.getAttribute("data-share-act"));
      return;
    }
    const mAct = e.target.closest("[data-modal-action]")?.getAttribute("data-modal-action");
    if (mAct === "cancel-modal") {
      dom.modal.close();
      return;
    }
    if (mAct === "export-before-clear") {
      await triggerExportDownload("json");
      return;
    }
    if (mAct === "confirm-clear") {
      dom.modal.close();
      const s = store.getState();
      const cidBefore = s.liveSession?.conversationId || null;
      const epochBefore = _liveEpoch;
      const { ok, data } = await postLiveApi("/api/live/clear", {
        conversation_id: cidBefore,
      });
      if (epochBefore !== _liveEpoch) return;
      if (ok && data) {
        applyConversationReset(dom, {
          kind: "clear",
          conversationId: data.conversation_id || null,
          activeProfile: data.active_profile || null,
        });
        await fetchLiveStatus();
      }
      return;
    }
    if (mAct === "confirm-apply") {
      const pendingPlan = dom.modalBody._pendingApply;
      dom.modalBody._pendingApply = null;
      const clearConv = Boolean(dom.modalBody.querySelector("#apply-clear-chk")?.checked);
      dom.modal.close();
      if (!pendingPlan) return;
      const s = store.getState();
      const epochBefore = _liveEpoch;
      const body = buildApplyRequestPayload(pendingPlan, {
        clearConversation: clearConv,
        expectedActiveVersion: s.liveStatus?.active_profile_version,
        conversationId: s.liveSession?.conversationId || null,
      });
      const { ok, data } = await postLiveApi("/api/live/profiles/apply", body);
      if (epochBefore !== _liveEpoch) return;
      if (!ok || !data) {
        await fetchLiveStatus();
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            profileMessage: data?.error || "Could not apply profile.",
            profileError: true,
          },
        }));
        return;
      }
      await fetchLiveStatus();
      if (data.cleared) {
        applyConversationReset(dom, {
          kind: "clear_and_switch",
          conversationId: data.conversation_id || null,
          activeProfile: data.active_profile || null,
          profileMessage: `Applied ${data.active_profile?.name || "profile"} and cleared conversation.`,
          profileError: false,
        });
      } else {
        store.setState((cur) => ({
          liveSession: {
            ...cur.liveSession,
            model: data.active_profile?.settings?.model || cur.liveSession?.model || "",
            messages: data.transition
              ? [
                  ...cur.liveSession.messages,
                  {
                    who: "notice",
                    text: `Switched model: ${data.transition.old_model || "none"} → ${data.transition.new_model} (conversation continued).`,
                  },
                ]
              : cur.liveSession.messages,
          },
          inspector: {
            ...cur.inspector,
            profileMessage: `Applied ${data.active_profile?.name || "profile"} v${data.active_profile?.revision || 1}.`,
            profileError: false,
          },
          feedVersion: cur.feedVersion + 1,
        }));
      }
      return;
    }
    if (mAct === "confirm-delete-profile") {
      const del = dom.modalBody._pendingDelete;
      dom.modal.close();
      if (!del?.profile_id) return;
      const { ok, data } = await postLiveApi("/api/live/profiles/save", {
        action: "delete",
        profile_id: del.profile_id,
        expected_revision: del.revision,
      });
      await fetchLiveStatus();
      const st = store.getState();
      const firstProf = st.liveStatus?.profiles_state?.profiles?.[0] || null;
      store.setState((cur) => ({
        inspector: {
          ...cur.inspector,
          profileDraft: makeDraftFromProfile(firstProf, st.liveStatus?.env_seed_defaults),
          profileMessage: ok
            ? `Deleted saved profile "${del.name}". Active/historical snapshots remain intact.`
            : data?.error || "Could not delete profile.",
          profileError: !ok,
        },
      }));
      return;
    }
    const methodBtn = e.target.closest('[data-action="open-method"]');
    if (methodBtn) {
      const s = store.getState();
      const calcId = methodBtn.getAttribute("data-calc-id");
      const inLive = s.assistantMode === "live" && isLiveSource(s.snapshot);
      const evidence = calcId
        ? inLive
          ? resolveLiveCalculation(s.liveSession, calcId)
          : resolveMessageCalculation(s.demo, calcId)
        : null;
      const info = buildMethodModalContent(
        s.snapshot,
        inLive ? null : s.demo,
        s.tempUnit,
        evidence,
        { missingCalcId: calcId && !evidence ? calcId : null },
      );
      openModal(dom, info.title, info.html);
      return;
    }
    const fillBtn = e.target.closest("[data-fill-prompt]");
    if (!fillBtn) return;
    const text = fillBtn.getAttribute("data-fill-prompt") || "";
    dom.modal.close();
    if (dom.askInput) {
      dom.askInput.value = text;
      dom.askInput.focus();
    }
  });

  // Agent Inspector delegated interactions
  if (dom.agentInspector) {
    wireExecutionNavigation(dom.agentInspector, () => store.getState());
    dom.agentInspector.addEventListener("change", (e) => {
      const qSel = e.target.closest("[data-insp-select-q]");
      if (qSel) {
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            selectedRequestId: qSel.value || null,
            selectedEventSeq: null,
          },
        }));
      }
    });
    // 2C.2A: remember which request-view sections are expanded across re-renders.
    dom.agentInspector.addEventListener(
      "toggle",
      (e) => {
        const key = e.target?.getAttribute?.("data-req-key");
        if (!key) return;
        if (e.target.open) REQUEST_VIEW_OPEN.add(key);
        else REQUEST_VIEW_OPEN.delete(key);
      },
      true,
    );
    dom.agentInspector.addEventListener("click", async (e) => {
      const tabBtn = e.target.closest("[data-insp-tab]");
      if (tabBtn) {
        const tab = tabBtn.getAttribute("data-insp-tab");
        store.setState((cur) => ({
          inspector: { ...cur.inspector, tab, profileMessage: null, profileError: false },
        }));
        if (tab === "Context") refreshContextPreview(dom);
        return;
      }
      // Execution event selection, Previous/Next, Follow latest and recovery jumps are
      // handled in place by wireExecutionNavigation (WB-24) without a full re-render.
      if (e.target.closest("[data-insp-event-seq], [data-exec-nav], [data-exec-follow]")) {
        return;
      }
      const methodBtn = e.target.closest('[data-action="open-method"]');
      if (methodBtn) {
        const s = store.getState();
        const calcId = methodBtn.getAttribute("data-calc-id");
        const evidence = resolveLiveCalculation(s.liveSession, calcId);
        const info = buildMethodModalContent(s.snapshot, null, s.tempUnit, evidence, {
          missingCalcId: calcId && !evidence ? calcId : null,
        });
        openModal(dom, info.title, info.html);
        return;
      }
      const inspAct = e.target.closest("[data-insp-action]")?.getAttribute("data-insp-action");
      if (inspAct === "close") {
        closeInspector(dom);
        return;
      }
      if (inspAct === "toggle-mode") {
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            mode: cur.inspector.mode === "wide" ? "dock" : "wide",
          },
        }));
        return;
      }
      if (inspAct === "clear-conv") {
        openClearConversationModal(dom);
        return;
      }
      if (inspAct === "stop") {
        handleLiveStop(dom);
        return;
      }
      if (inspAct === "refresh-context") {
        await refreshContextPreview(dom);
        return;
      }
      if (inspAct === "back-to-context") {
        store.setState((cur) => ({
          inspector: { ...cur.inspector, tab: "Context", returnToContext: false },
        }));
        return;
      }
      if (inspAct === "select-call") {
        const n = Number(e.target.closest("[data-call]")?.getAttribute("data-call"));
        store.setState((cur) => {
          const t = selectActiveTrace(cur.liveSession?.traces || [], cur.inspector.selectedRequestId);
          if (!t) return {};
          return {
            inspector: {
              ...cur.inspector,
              contextCall: { ...(cur.inspector.contextCall || {}), [t.request_id]: n },
            },
          };
        });
        return;
      }
      if (inspAct === "copy-original") {
        const s = store.getState();
        const t = selectActiveTrace(s.liveSession?.traces || [], s.inspector.selectedRequestId);
        const recs = t ? s.inspector.requestRecords?.[t.request_id] : null;
        const n = Number(e.target.closest("[data-call]")?.getAttribute("data-call"));
        const resp = (recs?.responses || []).find((r) => r.invocation_index === n);
        if (typeof resp?.original?.text === "string") {
          const done = await copyText(resp.original.text);
          e.target.textContent = done ? "Copied" : "Copy failed (select the text instead)";
        }
        return;
      }
      if (inspAct === "follow-inspection") {
        // 2C.2A.2: follow an inspection ID to the question and call that recorded it, within
        // the selected conversation only. Local; never sends, selects or shares anything.
        const iid = e.target.closest("[data-inspection-id]")?.getAttribute("data-inspection-id");
        const s = store.getState();
        const origin = findInspectionOrigin(s.liveSession?.traces || [], iid);
        const from = selectActiveTrace(s.liveSession?.traces || [], s.inspector.selectedRequestId);
        if (!origin) {
          store.setState((cur) => ({
            inspector: { ...cur.inspector, evidenceNotice: `${iid} is not recorded in this conversation. Nothing was rebound or fetched.` },
          }));
          return;
        }
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            evidenceNotice: null,
            evidenceReturn: cur.inspector.evidenceReturn || {
              requestId: from?.request_id || null,
              call: from ? cur.inspector.contextCall?.[from.request_id] ?? null : null,
              inspectionId: iid,
            },
            selectedRequestId: origin.requestId,
            contextCall: { ...(cur.inspector.contextCall || {}), [origin.requestId]: origin.invocationIndex },
            selectedEventSeq: origin.seq,
          },
        }));
        return;
      }
      if (inspAct === "evidence-back") {
        store.setState((cur) => {
          const back = cur.inspector.evidenceReturn;
          if (!back) return {};
          return {
            inspector: {
              ...cur.inspector,
              evidenceReturn: null,
              evidenceNotice: null,
              selectedRequestId: back.requestId,
              contextCall: back.requestId && back.call != null
                ? { ...(cur.inspector.contextCall || {}), [back.requestId]: back.call }
                : cur.inspector.contextCall,
            },
          };
        });
        return;
      }
      if (inspAct === "goto-evidence") {
        const evId = e.target.closest("[data-evidence-id]")?.getAttribute("data-evidence-id");
        const s = store.getState();
        const t = selectActiveTrace(s.liveSession?.traces || [], s.inspector.selectedRequestId);
        const ev = (t?.events || []).find(
          (x) => x.type === "evidence_recorded" &&
            (x.payload?.inspection_id === evId || x.calculation_id === evId),
        );
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            tab: "Execution",
            selectedEventSeq: ev ? ev.seq : cur.inspector.selectedEventSeq,
            returnToContext: true,
          },
        }));
        return;
      }
      if (inspAct === "export-json") {
        await triggerExportDownload("json");
        return;
      }
      if (inspAct === "export-md") {
        await triggerExportDownload("markdown");
        return;
      }
      if (inspAct === "preview-export") {
        const s = store.getState();
        const cid = s.liveSession?.conversationId;
        if (!cid) return;
        const epoch = _liveEpoch;
        const convEpoch = Number(s.conversationEpoch || 0);
        const { ok, data } = await postLiveApi("/api/live/export", {
          conversation_id: cid,
          format: "json",
          display_temp_unit: s.tempUnit || "K",
        });
        if (
          epoch !== _liveEpoch ||
          !isAsyncConversationResultCurrent(store.getState(), {
            conversationEpoch: convEpoch,
            conversationId: cid,
            requireAuthorized: true,
          })
        ) {
          return;
        }
        if (ok && data?.export) {
          store.setState((cur) => ({
            inspector: { ...cur.inspector, exportPreview: data.export },
          }));
        }
        return;
      }
      const profSel = e.target.closest("[data-prof-select]")?.getAttribute("data-prof-select");
      if (profSel) {
        const s = store.getState();
        const saved = s.liveStatus?.profiles_state?.profiles || [];
        const picked = saved.find((p) => p.profile_id === profSel);
        if (picked) {
          store.setState((cur) => ({
            inspector: {
              ...cur.inspector,
              profileDraft: makeDraftFromProfile(picked),
              profileMessage: `Loaded "${picked.name}" v${picked.revision} for preview/editing. Active model unchanged.`,
              profileError: false,
            },
          }));
          postLiveApi("/api/live/profiles/save", { action: "select_draft", profile_id: profSel }).catch(
            () => {},
          );
        }
        return;
      }
      const profAct = e.target.closest("[data-prof-action]")?.getAttribute("data-prof-action");
      if (!profAct) return;
      if (profAct === "new") {
        const seed = store.getState().liveStatus?.env_seed_defaults || {};
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            profileDraft: makeDraftFromProfile(null, seed),
            profileMessage: "Editing new profile draft. Active model unchanged.",
            profileError: false,
          },
        }));
        return;
      }
      const formVal = readProfileForm(dom.agentInspector);
      if (!formVal) return;
      if (profAct === "retain-off") {
        // WB-23: deliberate, visible correction in the draft only; nothing on disk changes
        // until the engineer saves (new revision) and then reviews & applies it.
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            profileDraft: {
              ...(cur.inspector.profileDraft || {}),
              ...formVal.settings,
              name: formVal.name,
              retain_prior_tool_payloads: false,
            },
            profileMessage: formVal.profile_id
              ? `Turned off in the draft only. Click Save profile to create v${Number(formVal.revision || 1) + 1}; v${formVal.revision || 1} stays unchanged on disk. Then Review & apply.`
              : "Turned off in the draft. Review & apply when ready.",
            profileError: false,
          },
        }));
        return;
      }
      if (profAct === "clone-retain-off" && formVal.profile_id) {
        const { ok, data } = await postLiveApi("/api/live/profiles/save", {
          action: "duplicate",
          profile_id: formVal.profile_id,
          settings: { ...formVal.settings, retain_prior_tool_payloads: false },
        });
        await fetchLiveStatus();
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            profileDraft:
              ok && data?.profile ? makeDraftFromProfile(data.profile) : cur.inspector.profileDraft,
            profileMessage: ok
              ? `Cloned as "${data.profile.name}" v1 with earlier raw tool payloads off. The original revision is unchanged. Review & apply when ready.`
              : data?.error || "Could not clone profile.",
            profileError: !ok,
          },
        }));
        return;
      }
      if (profAct === "save") {
        const payload = {
          action: "save",
          profile_id: formVal.profile_id || undefined,
          expected_revision: formVal.profile_id ? formVal.revision : undefined,
          name: formVal.name,
          settings: formVal.settings,
        };
        const { ok, data } = await postLiveApi("/api/live/profiles/save", payload);
        if (!ok || !data?.profile) {
          store.setState((cur) => ({
            inspector: {
              ...cur.inspector,
              profileDraft: { ...formVal.settings, ...formVal },
              profileMessage: data?.error || "Could not save profile.",
              profileError: true,
            },
          }));
          return;
        }
        await fetchLiveStatus();
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            profileDraft: makeDraftFromProfile(data.profile),
            profileMessage: `Saved "${data.profile.name}" v${data.profile.revision}. Active model unchanged.`,
            profileError: false,
          },
        }));
        return;
      }
      if (profAct === "duplicate" && formVal.profile_id) {
        const { ok, data } = await postLiveApi("/api/live/profiles/save", {
          action: "duplicate",
          profile_id: formVal.profile_id,
        });
        await fetchLiveStatus();
        store.setState((cur) => ({
          inspector: {
            ...cur.inspector,
            profileDraft: ok && data?.profile ? makeDraftFromProfile(data.profile) : cur.inspector.profileDraft,
            profileMessage: ok
              ? `Duplicated as "${data.profile.name}" v1. Active model unchanged.`
              : data?.error || "Could not duplicate profile.",
            profileError: !ok,
          },
        }));
        return;
      }
      if (profAct === "delete" && formVal.profile_id) {
        openModal(
          dom,
          `Delete saved profile "${formVal.name}"?`,
          `
            <p>Deleting removes this saved profile from disk. Active and historical question snapshots remain intact (labeled as a detached snapshot if currently active).</p>
            <div class="buttons" style="margin-top:12px">
              <button type="button" data-modal-action="cancel-modal">Cancel</button>
              <button type="button" class="stop-btn" data-modal-action="confirm-delete-profile">Delete saved profile</button>
            </div>
          `,
        );
        dom.modalBody._pendingDelete = {
          profile_id: formVal.profile_id,
          revision: formVal.revision,
          name: formVal.name,
        };
        return;
      }
      if (profAct === "review-apply") {
        const savedProfiles = store.getState().liveStatus?.profiles_state?.profiles || [];
        const planRes = buildReviewApplyPlan(formVal, savedProfiles);
        if (!planRes.ok) {
          // Preserve unsaved form edits (never silently save or discard) and explain cleanly (WB-19)
          store.setState((cur) => ({
            inspector: {
              ...cur.inspector,
              profileDraft: { ...formVal.settings, ...formVal },
              profileMessage: planRes.error,
              profileError: true,
            },
          }));
          return;
        }
        openReviewApplyModal(dom, planRes.plan);
      }
    });
  }

  // 5-stage horizontal stepper
  dom.steps.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-stage-index]");
    if (!btn) return;
    const idx = Number(btn.getAttribute("data-stage-index"));
    const s = store.getState();
    const content = buildStageModalContent(
      s.snapshot,
      idx,
      s.demo,
      s.assistantMode,
      s.liveSession,
    );
    if (content) openModal(dom, content.title, content.html);
  });

  // Left Explorer + Inspector
  dom.findInput.addEventListener("input", () => {
    store.setState({ searchQuery: dom.findInput.value });
  });

  dom.tree.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-object-id]");
    if (!btn) return;
    const id = btn.getAttribute("data-object-id");
    dom.inspector.open = true;
    store.setState({ selectedId: id });
  });

  // Never call store.setState() inside a `toggle` listener on dom.tree.
  dom.tree.addEventListener(
    "toggle",
    (e) => {
      if (isTreeRendering()) return;
      const det = e.target;
      if (!(det instanceof HTMLDetailsElement)) return;
      const state = store.getState();
      if (state.searchQuery.trim()) return;
      const grp = det.getAttribute("data-group");
      if (!grp) return;
      if (det.open) state.closedGroups.delete(grp);
      else state.closedGroups.add(grp);
    },
    true,
  );

  dom.props.addEventListener("click", async (e) => {
    const loc = e.target.closest("[data-locate-id]");
    if (loc) {
      locateObject(dom, loc.getAttribute("data-locate-id"));
      return;
    }
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.getAttribute("data-action");
    const state = store.getState();
    if (action === "locate" && state.selectedId) {
      locateObject(dom, state.selectedId);
    } else if (
      action === "ask-about" &&
      state.selectedId &&
      (state.demo || (state.assistantMode === "live" && isLiveSource(state.snapshot)))
    ) {
      const obj = state.index?.objectsById.get(state.selectedId);
      if (!obj) return;
      if (state.assistantMode === "live") {
        const curRefs = Array.isArray(state.attachedObjects) ? state.attachedObjects : [];
        const nextRefs = curRefs.some((r) => r.id === obj.id)
          ? curRefs
          : [...curRefs, { id: obj.id, name: obj.name, kind: obj.kind }];
        store.setState({
          attachedObjects: nextRefs,
          attachedId: nextRefs[0]?.id || null,
          attachedName: nextRefs[0]?.name || null,
          hideRight: false,
          focusMode: false,
          focusSaved: null,
        });
      } else {
        store.setState({
          attachedId: obj.id,
          attachedName: obj.name,
          hideRight: false,
          focusMode: false,
          focusSaved: null,
        });
      }
      if (dom.askInput) {
        if (!dom.askInput.value.trim() && state.assistantMode !== "live") {
          dom.askInput.value = "Explain this selection";
        }
        dom.askInput.focus();
      }
    } else if (action === "copy-id" && state.selectedId) {
      try {
        await navigator.clipboard.writeText(state.selectedId);
        btn.textContent = "Copied!";
        setTimeout(() => renderInspector(dom, store.getState()), 1200);
      } catch {
        window.prompt("Object ID:", state.selectedId);
      }
    }
  });

  // Collapse & Focus toggles
  const toggleL = () =>
    store.setState((s) => ({
      hideLeft: !s.hideLeft,
      focusMode: false,
      focusSaved: null,
    }));
  const toggleR = () =>
    store.setState((s) => ({
      hideRight: !s.hideRight,
      focusMode: false,
      focusSaved: null,
    }));
  dom.collapseLeft.addEventListener("click", toggleL);
  dom.toggleLeft.addEventListener("click", toggleL);
  dom.toggleRight.addEventListener("click", toggleR);
  if (dom.focusBtn) {
    dom.focusBtn.addEventListener("click", toggleFocusMode);
  }

  // View mode tabs (independent of selection)
  dom.views.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-view-mode]");
    if (!btn) return;
    const mode = btn.getAttribute("data-view-mode");
    store.setState({ viewMode: mode });
  });

  // Layers popover
  dom.layersBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    store.setState((s) => ({ layersOpen: !s.layersOpen }));
  });

  dom.layersPopover.addEventListener("click", (e) => {
    e.stopPropagation();
    const colorBtn = e.target.closest("[data-color-by]");
    if (colorBtn) {
      store.setState({ colorBy: colorBtn.getAttribute("data-color-by") });
    }
  });

  dom.layersPopover.addEventListener("change", (e) => {
    const chk = e.target.closest("[data-layer-toggle]");
    if (!chk) return;
    const key = chk.getAttribute("data-layer-toggle");
    store.setState({ [key]: Boolean(chk.checked) });
  });

  document.addEventListener("click", () => {
    if (store.getState().layersOpen) {
      store.setState({ layersOpen: false });
    }
  });

  // Viewport toolbar
  dom.filterSelect.addEventListener("change", () => {
    store.setState({ selectionFilter: dom.filterSelect.value });
  });

  dom.zoomOut.addEventListener("click", () => {
    store.setState((s) => ({ zoom: Math.max(0.35, s.zoom * 0.85) }));
  });

  dom.zoomIn.addEventListener("click", () => {
    store.setState((s) => ({ zoom: Math.min(8, s.zoom * 1.18) }));
  });

  dom.fitBtn.addEventListener("click", () => {
    store.setState({ zoom: 1, panX: 0, panY: 0 });
  });

  dom.scaleBtn.addEventListener("click", () => {
    store.setState((s) => ({
      stretchMode: s.stretchMode === "auto" ? "true" : "auto",
      zoom: 1,
      panX: 0,
      panY: 0,
    }));
  });

  dom.clearSel.addEventListener("click", () => {
    store.setState({ selectedId: null });
  });

  // SVG viewport pointer & hit-test interaction
  wireViewportInteraction(dom, store, (objId) => {
    if (objId) dom.inspector.open = true;
    store.setState({ selectedId: objId });
  });

  // Lower Evidence panel actions (Collapse, Method, Model counts)
  dom.readout.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.getAttribute("data-action");
    const s = store.getState();
    if (action === "open-hood") {
      const info = buildUnderTheHoodContent(s.snapshot);
      openModal(dom, info.title, info.html);
    } else if (action === "open-question-activity") {
      const reqId = btn.getAttribute("data-request-id") || null;
      openInspector(dom, { tab: "Execution", requestId: reqId, openerId: "inspector-btn" });
    } else if (action === "open-method") {
      const activeLiveEv =
        s.assistantMode === "live"
          ? resolveLiveCalculation(s.liveSession, s.liveSession?.activeCalcId)
          : null;
      const info = buildMethodModalContent(
        s.snapshot,
        s.assistantMode === "live" ? null : s.demo,
        s.tempUnit,
        activeLiveEv,
      );
      openModal(dom, info.title, info.html);
    } else if (action === "toggle-evidence") {
      store.setState((cur) => ({
        evidenceCollapsed: !cur.evidenceCollapsed,
        focusMode: false,
        focusSaved: null,
      }));
    }
  });

  // Right Study Assistant / Review actions (Locate, Proposal Details, Method, Demo buttons)
  const handleRightClick = (e) => {
    const liveActionBtn = e.target.closest("[data-live-action]");
    if (liveActionBtn) {
      const act = liveActionBtn.getAttribute("data-live-action");
      if (act === "authorize") {
        handleLiveAuthorize(dom);
      } else if (act === "toggle-evidence") {
        // 2C.2A: explicit engineer choice; affects future sends only, sends nothing now.
        const cid = store.getState().liveSession?.conversationId;
        const iid = liveActionBtn.getAttribute("data-inspection-id");
        const include = liveActionBtn.getAttribute("data-include") === "true";
        if (cid && iid) {
          postLiveApi("/api/live/evidence/select", { conversation_id: cid, inspection_id: iid, include }).then(({ ok, data }) => {
            if (!ok || !data) return;
            if (store.getState().liveSession?.conversationId !== cid) return;
            store.setState((cur) => ({
              liveStatus: cur.liveStatus ? { ...cur.liveStatus, selected_evidence: data.selected } : cur.liveStatus,
            }));
          });
        }
      } else if (act === "renew") {
        handleShareReview(dom, { renew: true });
      } else if (act === "revoke" && isImportSource(store.getState().snapshot)) {
        handleImportRevoke();
      } else if (act === "revoke") {
        invalidateLiveSession(dom, { nextMode: "live", restoreDemo: false });
      } else if (act === "reconcile") {
        handleLiveReconcile();
      }
      return;
    }

    const liveFillBtn = e.target.closest("[data-live-fill]");
    if (liveFillBtn) {
      const text = liveFillBtn.getAttribute("data-live-fill") || "";
      if (dom.askInput && text) {
        dom.askInput.value = text;
        dom.askInput.focus();
      }
      return;
    }

    const openProfBtn = e.target.closest('[data-action="open-inspector-profiles"]');
    if (openProfBtn) {
      openInspector(dom, { tab: "Profiles", openerId: "inspector-btn" });
      return;
    }

    const viewBtn = e.target.closest("[data-resp-view]");
    if (viewBtn) {
      const bubble = viewBtn.closest(".chat-bubble");
      const view = viewBtn.getAttribute("data-resp-view");
      setResponseView(viewBtn.getAttribute("data-request-id"), view);
      if (bubble) applyResponseViewDom(bubble, view);
      return;
    }
    const copyBtn = e.target.closest('[data-action="copy-original-reply"]');
    if (copyBtn) {
      const rid = copyBtn.getAttribute("data-request-id");
      const m = (store.getState().liveSession?.messages || []).find(
        (x) => x.trace?.request_id === rid,
      );
      if (typeof m?.original?.original?.text === "string") {
        copyText(m.original.original.text).then((done) => {
          copyBtn.textContent = done ? "Copied" : "Copy failed (select the text instead)";
        });
      }
      return;
    }
    const qActBtn = e.target.closest('[data-action="open-question-activity"]');
    if (qActBtn) {
      const s = store.getState();
      const reqId = qActBtn.getAttribute("data-request-id") || null;
      if (s.assistantMode === "live" && isLiveSource(s.snapshot)) {
        openInspector(dom, { tab: "Execution", requestId: reqId, openerId: "inspector-btn" });
        return;
      }
      const info = buildActivityModalContent(s.demo, s.snapshot, {
        assistantMode: s.assistantMode,
        liveSession: s.liveSession,
        liveStatus: s.liveStatus,
        focusRequestId: reqId,
      });
      openModal(dom, info.title, info.html);
      return;
    }

    const methodBtn = e.target.closest('[data-action="open-method"]');
    if (methodBtn) {
      const s = store.getState();
      const calcId = methodBtn.getAttribute("data-calc-id");
      const inLive = s.assistantMode === "live" && isLiveSource(s.snapshot);
      let evidence = null;
      if (calcId) {
        evidence = inLive
          ? resolveLiveCalculation(s.liveSession, calcId)
          : resolveMessageCalculation(s.demo, calcId);
      } else if (inLive) {
        evidence = resolveLiveCalculation(s.liveSession, s.liveSession?.activeCalcId);
      }
      const info = buildMethodModalContent(
        s.snapshot,
        inLive ? null : s.demo,
        s.tempUnit,
        evidence,
        { missingCalcId: calcId && !evidence ? calcId : null },
      );
      openModal(dom, info.title, info.html);
      return;
    }

    const detailBtn = e.target.closest('[data-action="proposal-details"]');
    if (detailBtn) {
      const snap = store.getState().snapshot;
      const openProps =
        snap?.study?.open_proposals ||
        (snap?.study?.proposals || []).filter((p) => p.status === "proposed");
      const info = buildProposalDetailsModal(snap, openProps[0] || null);
      openModal(dom, info.title, info.html);
      return;
    }

    const promptBtn = e.target.closest("[data-demo-prompt]");
    if (promptBtn) {
      const prompt = promptBtn.getAttribute("data-demo-prompt") || "";
      if (prompt) handleSendMessage(dom, prompt);
      return;
    }

    const demoBtn = e.target.closest("[data-demo-action]");
    if (demoBtn) {
      const act = demoBtn.getAttribute("data-demo-action");
      const s = store.getState();
      if (!s.demo) return;
      if (act === "clarify-better-contact") {
        store.setState({
          demo: chooseClarificationGoal(s.demo, s.snapshot, "better_contact"),
          feedVersion: s.feedVersion + 1,
        });
      } else if (act === "clarify-less-heat") {
        store.setState({
          demo: chooseClarificationGoal(s.demo, s.snapshot, "less_heat_loss"),
          feedVersion: s.feedVersion + 1,
        });
      } else if (act === "start-modify") {
        store.setState({
          demo: { ...s.demo, editing: true, editError: null },
        });
      } else if (act === "cancel-modify") {
        store.setState({
          demo: { ...s.demo, editing: false, editError: null },
        });
      } else if (act === "apply-demo") {
        store.setState({
          demo: applyDemoProposal(s.demo),
          feedVersion: s.feedVersion + 1,
        });
      } else if (act === "decline-demo") {
        store.setState({
          demo: declineDemoProposal(s.demo),
          feedVersion: s.feedVersion + 1,
        });
      } else if (act === "run-comparison") {
        store.setState({
          demo: runDemoComparison(s.demo),
          evidenceCollapsed: false,
          feedVersion: s.feedVersion + 1,
        });
      } else if (act === "undo-demo") {
        store.setState({
          demo: undoDemoChange(s.demo),
          feedVersion: s.feedVersion + 1,
        });
      } else if (act === "assume-insulated") {
        store.setState({
          demo: resolveTopEdgeCoverage(s.demo, s.snapshot, true),
          feedVersion: s.feedVersion + 1,
        });
      } else if (act === "leave-unresolved") {
        store.setState({
          demo: resolveTopEdgeCoverage(s.demo, s.snapshot, false),
          feedVersion: s.feedVersion + 1,
        });
      }
      return;
    }

    const locateBtn = e.target.closest("[data-locate-id]");
    if (!locateBtn) return;
    let id = locateBtn.getAttribute("data-locate-id");
    if (!id) {
      const dim = locateBtn.getAttribute("data-highlight-dim");
      const tags = (locateBtn.getAttribute("data-highlight-tags") || "")
        .split(",")
        .filter(Boolean);
      const emap = store.getState().snapshot?.entity_map;
      if (emap && tags.length) {
        const bucket = dim === "2" ? emap.surfaces : emap.curves;
        id = bucket?.[tags[0]]?.[0] || "";
      }
    }
    if (id) locateObject(dom, id);
  };

  dom.action.addEventListener("click", handleRightClick);
  if (dom.chatFeed) {
    dom.chatFeed.addEventListener("click", handleRightClick);
    dom.chatFeed.addEventListener("submit", (e) => {
      const form = e.target.closest("#demo-modify-form");
      if (!form) return;
      e.preventDefault();
      const s = store.getState();
      const input = form.querySelector("#demo-h-input");
      if (!s.demo || !input) return;
      const nextDemo = updateDraftConductance(s.demo, input.value);
      store.setState({
        demo: nextDemo,
        feedVersion: nextDemo.editError ? s.feedVersion : s.feedVersion + 1,
      });
    });
  }
  dom.studyScroll.addEventListener("click", handleRightClick);

  // Persistent Composer Dock wiring
  if (dom.askInput) {
    dom.askInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        handleSendMessage(dom);
      }
    });
  }
  if (dom.sendBtn) {
    dom.sendBtn.addEventListener("click", () => handleSendMessage(dom));
  }
  if (dom.refChips) {
    dom.refChips.addEventListener("click", (e) => {
      const rebind = e.target.closest("[data-rebind-ref]");
      if (rebind) {
        const s = store.getState();
        const obj = s.selectedId ? s.index?.objectsById.get(s.selectedId) : null;
        const oldId = rebind.getAttribute("data-rebind-ref");
        if (!obj) return;
        const refs = (s.attachedObjects || [])
          .filter((r) => r.id !== obj.id || r.id === oldId)
          .map((r) => (r.id === oldId ? { id: obj.id, name: obj.name, kind: obj.kind } : r));
        store.setState({ attachedObjects: refs, attachedId: refs[0]?.id || null, attachedName: refs[0]?.name || null });
        return;
      }
      const remBtn = e.target.closest("[data-remove-ref]");
      if (!remBtn) return;
      const rid = remBtn.getAttribute("data-remove-ref");
      const s = store.getState();
      const nextRefs = (s.attachedObjects || []).filter((r) => r.id !== rid);
      store.setState({
        attachedObjects: nextRefs,
        attachedId: nextRefs[0]?.id || null,
        attachedName: nextRefs[0]?.name || null,
      });
    });
  }
  if (dom.attachChip) {
    dom.attachChip.addEventListener("click", () => {
      const s = store.getState();
      if (s.assistantMode === "live" && isLiveSource(s.snapshot)) {
        if (s.selectedId && s.index?.objectsById.has(s.selectedId)) {
          const obj = s.index.objectsById.get(s.selectedId);
          const curRefs = Array.isArray(s.attachedObjects) ? s.attachedObjects : [];
          if (!curRefs.some((r) => r.id === obj.id)) {
            const nextRefs = [...curRefs, { id: obj.id, name: obj.name, kind: obj.kind }];
            store.setState({
              attachedObjects: nextRefs,
              attachedId: nextRefs[0]?.id || null,
              attachedName: nextRefs[0]?.name || null,
            });
          }
        }
      } else if (s.attachedId) {
        store.setState({ attachedId: null, attachedName: null });
      } else if (s.selectedId && s.index?.objectsById.has(s.selectedId)) {
        const obj = s.index.objectsById.get(s.selectedId);
        store.setState({ attachedId: obj.id, attachedName: obj.name });
      }
      if (dom.askInput) dom.askInput.focus();
    });
  }
  if (dom.examplesBtn) {
    dom.examplesBtn.addEventListener("click", () => {
      const s = store.getState();
      const info = buildExamplesModalContent(s.assistantMode, s.snapshot);
      openModal(dom, info.title, info.html);
    });
  }
  if (dom.returnReviewBtn) {
    dom.returnReviewBtn.addEventListener("click", () => {
      const card = dom.chatFeed?.querySelector("#active-decision-card");
      if (card) card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  // Resizable splitters (horizontal & left vertical)
  wireSplitters(dom);

  // Adaptive SVG redraw when drawing container resizes (splitters, Focus mode, evidence collapse)
  if (typeof ResizeObserver !== "undefined") {
    let resizeRaf = 0;
    const ro = new ResizeObserver(() => {
      if (resizeRaf) cancelAnimationFrame(resizeRaf);
      resizeRaf = requestAnimationFrame(() => {
        const s = store.getState();
        if (s.snapshot) {
          renderViewport(dom, s);
          if (!s.evidenceCollapsed) {
            const chartEl = dom.readout.querySelector("#ev-chart");
            if (s.assistantMode === "live") {
              const ev = resolveLiveCalculation(s.liveSession, s.liveSession?.activeCalcId);
              if (ev?.kind === "comparison" && ev.baseline) {
                renderComparisonChart(
                  chartEl,
                  {
                    totalWidth_m: ev.inputs.leftPart.width_m + ev.inputs.rightPart.width_m,
                    T_left_K: ev.inputs.T_left_K,
                    T_right_K: ev.inputs.T_right_K,
                    leftPart: ev.inputs.leftPart,
                  },
                  { before: ev.baseline, after: ev.primary },
                  s.tempUnit,
                );
              }
            } else if (s.demo?.comparison && s.demo?.analytical) {
              renderComparisonChart(chartEl, s.demo.analytical, s.demo.comparison, s.tempUnit);
            }
          }
        }
      });
    });
    ro.observe(dom.drawing);
  }

  // Keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
      if (e.key === "Escape") document.activeElement.blur();
      return;
    }
    if (e.key === "Escape") {
      if (dom.modal.open) {
        dom.modal.close();
      } else if (store.getState().inspector?.mode && store.getState().inspector.mode !== "closed") {
        closeInspector(dom);
      } else if (store.getState().layersOpen) {
        store.setState({ layersOpen: false });
      } else if (store.getState().focusMode) {
        toggleFocusMode();
      } else {
        store.setState({ selectedId: null });
      }
    } else if (e.key === "f" || e.key === "F") {
      store.setState({ zoom: 1, panX: 0, panY: 0 });
    }
  });
}

async function init() {
  const dom = collectDom();
  store.subscribe((state) => {
    renderAll(dom, state);
    ensureConnections(state);
    ensureRequestRecords(state);
    // WB-43: any change to the inputs of the next send invalidates the preview.
    const key = previewInvalidationKey(state);
    if (key !== _previewKey) {
      const first = _previewKey === null;
      _previewKey = key;
      if (!first) queueMicrotask(() => invalidateContextPreview(dom));
    }
  });
  dom.askInput?.addEventListener("input", () => invalidateContextPreview(dom));

  // 2C.0.3 Investigations panel: renders itself only; never triggers global renders.
  const runnerDialog = document.getElementById("runner-dialog");
  const runnerBtn = document.getElementById("runner-btn");
  if (runnerDialog && runnerBtn) {
    initRunner({
      button: runnerBtn,
      dialog: runnerDialog,
      body: document.getElementById("runner-body"),
      pop: document.getElementById("inv-pop"),
      getState: () => store.getState(),
      api: postLiveApi,
    });
  }
  wireEvents(dom);

  // WB-26: load the vendored local math renderer; replies render as escaped source until it
  // is ready (or permanently, with a discreet marker, if it cannot load).
  loadLocalMathRenderer().finally(() => {
    resetPanelRenderCache();
    store.setState((s) => ({ feedVersion: Number(s.feedVersion || 0) + 1 }));
  });

  const [{ samples, defaultSample }] = await Promise.all([
    fetchSamples(),
    fetchLiveStatus(),
  ]);
  const sampleKeys = samples.map((s) => s.key || s.sample_key).filter(Boolean);

  let initialSample = null;
  if (sampleKeys.length > 0) {
    const urlParams = new URLSearchParams(window.location.search);
    const requestedSample = urlParams.get("sample");
    if (requestedSample && sampleKeys.includes(requestedSample)) {
      initialSample = requestedSample;
    } else if (defaultSample && sampleKeys.includes(defaultSample)) {
      initialSample = defaultSample;
    } else {
      initialSample = sampleKeys[0];
    }
  }

  store.setState({
    samples,
    defaultSample,
    selectedSample: initialSample,
  });
  await loadSnapshot(dom, initialSample);
}

document.addEventListener("DOMContentLoaded", init);
