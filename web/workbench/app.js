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
  createEmptyLiveSession,
  indexSnapshot,
  pickInitialObjectId,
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
    askInput: byId("ask-input"),
    attachChip: byId("attach-chip"),
    examplesBtn: byId("examples-btn"),
    sendBtn: byId("send-btn"),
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

function revokeLiveOnServer(conversationId = null) {
  const token = store.getState().liveStatus?.csrf_token || "";
  if (!token) return;
  postLiveApi("/api/live/revoke", conversationId ? { conversation_id: conversationId } : {}).catch(
    () => {},
  );
}

function invalidateLiveSession(dom, { nextMode = null, restoreDemo = false } = {}) {
  _liveEpoch += 1;
  if (_liveAbort) {
    _liveAbort.abort();
    _liveAbort = null;
  }
  const s = store.getState();
  if (s.liveSession?.authorized || s.liveSession?.busy) {
    revokeLiveOnServer(s.liveSession.conversationId);
  }
  resetPanelRenderCache();
  if (dom.askInput) dom.askInput.value = "";
  const patch = {
    liveSession: createEmptyLiveSession(),
    attachedId: null,
    attachedName: null,
    feedVersion: s.feedVersion + 1,
  };
  if (nextMode) patch.assistantMode = nextMode;
  if (restoreDemo && s.snapshot) {
    patch.demo = isDemoEligible(s.snapshot)
      ? createInitialDemoState(s.snapshot, { seeded: true })
      : null;
  }
  store.setState(patch);
}

async function handleLiveAuthorize(dom) {
  const s = store.getState();
  const handle = s.snapshot?.meta?.snapshot_handle || "";
  if (!handle || s.liveSession?.busy) return;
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
    store.setState((cur) => ({
      liveSession: fresh,
      attachedId: null,
      attachedName: null,
      feedVersion: cur.feedVersion + 1,
    }));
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

async function handleLiveSend(dom) {
  const s = store.getState();
  const ls = s.liveSession;
  if (s.assistantMode !== "live" || !ls?.authorized || ls.busy) return;
  if (s.liveStatus?.spending?.unknown_charge) return;

  const question = String(dom.askInput?.value || "").trim();
  if (!question) return;

  // Capture attached object strictly at Send time; later clicks cannot retarget.
  const attachedObj =
    s.attachedId && s.index ? s.index.objectsById.get(s.attachedId) || null : null;
  const requestId = `req-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  const epoch = _liveEpoch;

  if (_liveAbort) _liveAbort.abort();
  const abortCtrl = new AbortController();
  _liveAbort = abortCtrl;

  const nextMessages = [
    ...ls.messages,
    {
      who: "user",
      text: question,
      attachedName: attachedObj?.name || null,
    },
  ];
  if (dom.askInput) dom.askInput.value = "";

  store.setState({
    liveSession: {
      ...ls,
      busy: true,
      activeRequestId: requestId,
      activeQuestion: question,
      activeAttachedObj: attachedObj
        ? { id: attachedObj.id, name: attachedObj.name, kind: attachedObj.kind }
        : null,
      activeStartedAt: Date.now(),
      status: "waiting",
      currentQuestion: question,
      messages: nextMessages,
      error: null,
    },
    attachedId: null,
    attachedName: null,
    feedVersion: s.feedVersion + 1,
  });

  try {
    const { ok, data } = await postLiveApi(
      "/api/live/ask",
      {
        conversation_id: ls.conversationId,
        snapshot_handle: ls.snapshotHandle,
        request_id: requestId,
        question,
        attached_object_id: attachedObj?.id || null,
      },
      { signal: abortCtrl.signal },
    );

    const cur = store.getState();
    if (
      epoch !== _liveEpoch ||
      cur.assistantMode !== "live" ||
      cur.liveSession?.activeRequestId !== requestId
    ) {
      return;
    }
    _liveAbort = null;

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
        hasNewCalculation,
        trace: data.trace || null,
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
  _liveEpoch += 1;
  if (_liveAbort) {
    _liveAbort.abort();
    _liveAbort = null;
  }
  const elapsedMs =
    typeof s.liveSession.activeStartedAt === "number"
      ? Math.max(0, Date.now() - s.liveSession.activeStartedAt)
      : null;
  store.setState((cur) => {
    const existingTraces = Array.isArray(cur.liveSession.traces) ? cur.liveSession.traces : [];
    const stoppedTrace =
      reqId && !existingTraces.some((t) => t.request_id === reqId)
        ? {
            request_id: reqId,
            question:
              cur.liveSession.activeQuestion ||
              cur.liveSession.currentQuestion ||
              "(stopped question)",
            attached_object: cur.liveSession.activeAttachedObj || null,
            sample_key: cur.snapshot?.meta?.source?.sample_key || "",
            model_name: cur.snapshot?.meta?.model_name || "Wall",
            source_revision: cur.snapshot?.study?.revision ?? null,
            models_reported: cur.liveSession.model ? [cur.liveSession.model] : [],
            status: "stopped",
            termination: "stopped_client_abort",
            error:
              "Stopped while waiting for provider response; final server diagnostics were unavailable. Upstream execution or billing may still have occurred.",
            limit_notice: null,
            incomplete: true,
            limits: {
              max_provider_calls: cur.liveStatus?.config?.max_provider_calls_per_ask ?? 3,
              max_tool_calls: cur.liveStatus?.config?.max_tool_calls_per_ask ?? 4,
            },
            counts: {
              provider_calls: 0,
              tool_attempts: 0,
              tool_succeeded: 0,
              tool_rejected: 0,
              tool_skipped: 0,
            },
            summary: {
              provider_time_ms: null,
              tool_time_ms: null,
              question_elapsed_ms: elapsedMs,
              prompt_tokens: null,
              prompt_tokens_calls: 0,
              completion_tokens: null,
              completion_tokens_calls: 0,
              reasoning_tokens: null,
              reasoning_tokens_calls: 0,
              non_reasoning_completion_tokens: null,
              non_reasoning_calls: 0,
              cost_usd: null,
              cost_known_calls: 0,
              cost_complete: false,
              cost_approximate: false,
            },
            cumulative_input_context: null,
            invocations: [],
          }
        : null;
    return {
      liveSession: {
        ...cur.liveSession,
        busy: false,
        activeRequestId: null,
        activeQuestion: null,
        activeAttachedObj: null,
        activeStartedAt: null,
        status: "stopped",
        traces: stoppedTrace ? [...existingTraces, stoppedTrace] : existingTraces,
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
    };
  });
  try {
    await postLiveApi("/api/live/stop", reqId ? { request_id: reqId } : {});
  } catch {
    // Server status will resync on next status fetch
  }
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
  if (!s.snapshot || !isDemoEligible(s.snapshot)) return;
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
  if (state.assistantMode === "live" && isDemoEligible(state.snapshot)) {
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

  if (dom.activityBtn) {
    dom.activityBtn.addEventListener("click", () => {
      const s = store.getState();
      const info = buildActivityModalContent(s.demo, s.snapshot, {
        assistantMode: s.assistantMode,
        liveSession: s.liveSession,
        liveStatus: s.liveStatus,
      });
      openModal(dom, info.title, info.html);
    });
  }

  dom.modalClose.addEventListener("click", () => dom.modal.close());
  dom.modal.addEventListener("click", (e) => {
    if (e.target === dom.modal) dom.modal.close();
  });
  dom.modalBody.addEventListener("click", (e) => {
    const methodBtn = e.target.closest('[data-action="open-method"]');
    if (methodBtn) {
      const s = store.getState();
      const calcId = methodBtn.getAttribute("data-calc-id");
      const inLive = s.assistantMode === "live" && isDemoEligible(s.snapshot);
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
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.getAttribute("data-action");
    const state = store.getState();
    if (action === "locate" && state.selectedId) {
      locateObject(dom, state.selectedId);
    } else if (
      action === "ask-about" &&
      state.selectedId &&
      (state.demo || (state.assistantMode === "live" && isDemoEligible(state.snapshot)))
    ) {
      const obj = state.index?.objectsById.get(state.selectedId);
      if (!obj) return;
      store.setState({
        attachedId: obj.id,
        attachedName: obj.name,
        hideRight: false,
        focusMode: false,
        focusSaved: null,
      });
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

    const qActBtn = e.target.closest('[data-action="open-question-activity"]');
    if (qActBtn) {
      const s = store.getState();
      const reqId = qActBtn.getAttribute("data-request-id") || null;
      const info = buildActivityModalContent(s.demo, s.snapshot, {
        assistantMode: s.assistantMode,
        liveSession: s.liveSession,
        liveStatus: s.liveStatus,
        focusRequestId: reqId,
      });
      openModal(dom, info.title, info.html);
      if (reqId && dom.modalBody) {
        const targetEl = [...dom.modalBody.querySelectorAll(".act-q-group")].find(
          (el) => el.getAttribute("data-request-id") === reqId,
        );
        if (targetEl) targetEl.scrollIntoView({ block: "nearest" });
      }
      return;
    }

    const methodBtn = e.target.closest('[data-action="open-method"]');
    if (methodBtn) {
      const s = store.getState();
      const calcId = methodBtn.getAttribute("data-calc-id");
      const inLive = s.assistantMode === "live" && isDemoEligible(s.snapshot);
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
  if (dom.attachChip) {
    dom.attachChip.addEventListener("click", () => {
      const s = store.getState();
      if (s.attachedId) {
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
  store.subscribe((state) => renderAll(dom, state));
  wireEvents(dom);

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
