/**
 * Reactive state store, engineering formatting helpers, and snapshot indexing
 * for ThermalFEA Workbench.
 */

const MATERIAL_PALETTE = [
  "#7b9ec9",
  "#c98f6b",
  "#6eb39c",
  "#a995d1",
  "#d4b36a",
  "#70a8b8",
];

/**
 * Create a lightweight reactive state store.
 */
export function createStore(initialState) {
  let state = { ...initialState };
  const listeners = new Set();

  return {
    getState() {
      return state;
    },
    setState(patch) {
      const next = typeof patch === "function" ? patch(state) : patch;
      if (!next || next === state) return;
      state = { ...state, ...next };
      for (const fn of listeners) {
        fn(state);
      }
    },
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
  };
}

export function createEmptyInspectorState() {
  return {
    mode: "closed", // "closed" | "dock" | "wide"
    tab: "Execution",
    selectedRequestId: null,
    selectedEventSeq: null,
    liveEvents: [],
    liveEventSeq: 0,
    profileDraft: null,
    profileMessage: null,
    profileError: false,
    contextPreview: null,
    exportPreview: null,
    lastOpenerId: null,
    requestRecords: {},
    contextCall: {},
    contextPreviewStatus: null,
    evidenceReturn: null,
    evidenceNotice: null,
  };
}

export function createEmptyLiveSession() {
  return {
    authorized: false,
    conversationId: null,
    snapshotHandle: null,
    sampleKey: null,
    model: "",
    isFixture: false,
    status: "ready",
    busy: false,
    activeRequestId: null,
    activeQuestion: null,
    activeAttachedObjs: [],
    activeStartedAt: null,
    currentQuestion: "",
    messages: [],
    calculationsById: new Map(),
    activeCalcId: null,
    activity: [],
    traces: [],
    error: null,
  };
}

export function resolveLiveCalculation(liveSession, calcId) {
  if (!liveSession || !calcId || !(liveSession.calculationsById instanceof Map)) {
    return null;
  }
  return liveSession.calculationsById.get(calcId) || null;
}

export const store = createStore({
  snapshot: null,
  index: null,
  samples: [],
  defaultSample: null,
  selectedSample: null,
  loading: true,
  error: null,
  selectedId: null,
  viewMode: "Model",
  tempUnit: "K",
  searchQuery: "",
  closedGroups: new Set(["Named regions", "Setup"]),
  selectionFilter: "Smart select",
  colorBy: "Part",
  showLabels: true,
  showLoads: true,
  showContactMarkers: false,
  showGrid: true,
  stretchMode: "auto",
  zoom: 1,
  panX: 0,
  panY: 0,
  hideLeft: false,
  hideRight: false,
  layersOpen: false,
  assistantMode: "demo",
  demo: null,
  liveStatus: null,
  liveSession: createEmptyLiveSession(),
  inspector: createEmptyInspectorState(),
  attachedId: null,
  attachedName: null,
  attachedObjects: [],
  connections: {},
  objectDetails: {}, // 2C.2A.2: local inspect_object results per handle|object
  evidenceCollapsed: false,
  focusMode: false,
  focusSaved: null,
  feedVersion: 0,
  conversationEpoch: 0,
});

/**
 * Normalize ASCII unit/arrow shorthand into consistent engineering typography.
 */
export function normalizeUnits(text) {
  if (text == null) return "";
  return String(text)
    .replaceAll("m^2", "m²")
    .replaceAll("W/(m^2 K)", "W/(m²·K)")
    .replaceAll("W/m^2", "W/m²")
    .replaceAll("->", "→");
}

/**
 * Format a numeric value cleanly with thousands commas and no float artifacts.
 */
export function formatNumber(val, sigDigits = 6) {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  if (Math.abs(val) < 1e-12) return "0";
  const rounded = Number(val.toPrecision(sigDigits));
  if (Math.abs(rounded) >= 1000) {
    return rounded.toLocaleString("en-US", { maximumSignificantDigits: sigDigits });
  }
  return String(rounded);
}

/**
 * Format an engineering number with unit-aware decimal alignment (e.g. 0.010 m², 0.100 K/W).
 */
export function formatMeasure(val, unit = "") {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  const normUnit = normalizeUnits(unit);
  let numStr;
  if (normUnit === "m²") {
    if (Math.abs(val) < 1e-12) {
      numStr = "0";
    } else if (Math.abs(val) >= 0.001) {
      const f3 = Number(val.toFixed(3));
      if (Math.abs(val - f3) <= Math.abs(val) * 1e-4 + 1e-9) {
        numStr = val.toFixed(3);
      } else {
        numStr = formatNumber(val, 4);
      }
    } else {
      numStr = formatNumber(val, 4);
    }
  } else if (normUnit === "K/W") {
    if (Math.abs(val) < 1e-12) {
      numStr = "0";
    } else if (Math.abs(val) >= 0.01) {
      numStr = val.toFixed(3);
    } else {
      numStr = formatNumber(val, 3);
    }
  } else {
    numStr = formatNumber(val, 6);
  }
  return normUnit ? `${numStr} ${normUnit}` : numStr;
}

/**
 * Convert an internal SI kelvin temperature to display units ("K" or "°C").
 * Only absolute temperatures are converted; temperature differences (ΔT)
 * and coefficients (W/(m·K), W/(m²·K), K/W) stay in kelvin.
 */
export function formatTemp(siK, unit = "K") {
  if (typeof siK !== "number" || !Number.isFinite(siK)) return "—";
  const converted = unit === "°C" ? siK - 273.15 : siK;
  const rounded = Math.abs(converted) < 1e-9 ? 0 : Number(converted.toFixed(2));
  const numStr =
    Math.abs(rounded) >= 1000
      ? rounded.toLocaleString("en-US", { maximumFractionDigits: 2 })
      : String(rounded);
  return `${numStr} ${unit}`;
}

/**
 * Format an inspector field entry returned by the backend snapshot.
 */
export function formatInspectorField(field, tempUnit = "K") {
  if (!field || field.unavailable) {
    return {
      unavailable: true,
      text: field?.reason ? `Unavailable (${normalizeUnits(field.reason)})` : "Unavailable",
    };
  }
  if (field.kind === "temperature" && typeof field.si_K === "number") {
    return { unavailable: false, text: formatTemp(field.si_K, tempUnit) };
  }
  if (typeof field.value === "number") {
    return {
      unavailable: false,
      text: formatMeasure(field.value, field.unit || ""),
    };
  }
  const text = field.value == null ? "—" : normalizeUnits(String(field.value));
  const unit = field.unit ? normalizeUnits(field.unit) : "";
  return {
    unavailable: false,
    text: unit ? `${text} ${unit}` : text,
  };
}

/**
 * Extract the plain-language objective string from snapshot.study.objective.
 */
export function extractObjectiveText(study) {
  const obj = study?.objective;
  if (!obj) return "";
  if (typeof obj === "string") return obj.trim();
  if (typeof obj.question === "string") return obj.question.trim();
  return "";
}

/**
 * Build fast lookup tables over a workbench-snapshot/1 payload.
 */
export function indexSnapshot(snapshot) {
  const objectsById = new Map();
  const objectsByGroup = new Map();
  const surfacesByTag = new Map();
  const curvesByTag = new Map();
  const materialColors = new Map();

  for (const obj of snapshot?.objects || []) {
    objectsById.set(obj.id, obj);
    const group = obj.group || "Other";
    if (!objectsByGroup.has(group)) objectsByGroup.set(group, []);
    objectsByGroup.get(group).push(obj);
  }

  for (const surf of snapshot?.geometry?.surfaces || []) {
    surfacesByTag.set(Number(surf.tag), surf);
    if (surf.material && !materialColors.has(surf.material)) {
      materialColors.set(surf.material, null);
    }
  }
  const sortedMats = [...materialColors.keys()].sort();
  sortedMats.forEach((matName, idx) => {
    materialColors.set(matName, MATERIAL_PALETTE[idx % MATERIAL_PALETTE.length]);
  });

  for (const curve of snapshot?.geometry?.curves || []) {
    curvesByTag.set(Number(curve.tag), curve);
  }

  return {
    objectsById,
    objectsByGroup,
    surfacesByTag,
    curvesByTag,
    materialColors,
  };
}

/**
 * Pick an appropriate initial object ID from a freshly loaded snapshot.
 */
export function pickInitialObjectId(snapshot) {
  if (!snapshot) return null;
  const openProp = (snapshot.study?.proposals || []).find(
    (p) => p.status === "proposed",
  );
  const propTargetId = openProp?.targets?.[0]?.object_id;
  if (propTargetId && (snapshot.objects || []).some((o) => o.id === propTargetId)) {
    return propTargetId;
  }
  const firstUncovered = (snapshot.objects || []).find(
    (o) => o.group === "Uncovered exteriors",
  );
  if (firstUncovered) return firstUncovered.id;
  const firstContact = (snapshot.objects || []).find(
    (o) => o.group === "Interfaces",
  );
  if (firstContact) return firstContact.id;
  const firstPart = (snapshot.objects || []).find((o) => o.group === "Parts");
  return firstPart ? firstPart.id : snapshot.objects?.[0]?.id || null;
}

export function shortBuildId(buildId) {
  if (!buildId) return "—";
  return String(buildId).slice(0, 8);
}

// ---------------------------------------------------------------------------
// WB-19: Pure reviewed-vs-activated profile consistency helpers
// ---------------------------------------------------------------------------

/** WB-23: earlier raw tool requests/results are never replayed to the provider. */
export const UNSUPPORTED_RETENTION_REVIEW_ERROR =
  "Activation blocked: this configuration requests retaining earlier raw tool payloads, which ThermalFEA never sends (earlier exchanges include assistant replies and calculation summaries only). Turn the option off in the draft or clone the profile with it off, save, then review again.";

export const HISTORY_TOOL_PAYLOAD_NOTE =
  "Earlier exchanges can include assistant replies and calculation summaries. Original tool requests and results are excluded.";

export function canonicalizeProfileSettings(raw = {}) {
  const st = raw || {};
  const effortRaw =
    st.reasoning_effort == null ? "" : String(st.reasoning_effort).trim().toLowerCase();
  const effort =
    !effortRaw || effortRaw === "provider default" || effortRaw === "default" ? null : effortRaw;
  const capRaw = st.context_capacity_tokens;
  const cap =
    capRaw === "" || capRaw === null || capRaw === undefined ? null : Number(capRaw);
  const warnRaw = st.advisory_cost_warning_usd;
  const warn =
    warnRaw === "" || warnRaw === null || warnRaw === undefined
      ? null
      : Number(Number(warnRaw).toFixed(6));
  return {
    gateway: String(st.gateway || "openrouter").trim().toLowerCase(),
    model: String(st.model || "").trim(),
    reasoning_effort: effort,
    max_output_tokens: Number(st.max_output_tokens),
    history_mode: String(st.history_mode || "full").trim().toLowerCase(),
    recent_exchanges: Number(st.recent_exchanges),
    retain_prior_tool_payloads: Boolean(st.retain_prior_tool_payloads),
    max_provider_calls_per_ask: Number(st.max_provider_calls_per_ask),
    max_tool_calls_per_ask: Number(st.max_tool_calls_per_ask),
    repeated_failure_guard: Number(st.repeated_failure_guard),
    context_capacity_tokens: cap,
    advisory_cost_warning_usd: warn,
    // 2C.2A context controls (absent on older profiles means the defaults).
    object_directory: String(st.object_directory || "off").trim().toLowerCase(),
    prior_tool_information: String(st.prior_tool_information || "calculation_summaries").trim().toLowerCase(),
  };
}

/**
 * Return true if the profile editor draft differs from the saved profile record
 * in name or any operationally significant setting (WB-19).
 */
export function hasUnsavedProfileChanges(formVal, savedProfile) {
  if (!formVal || !savedProfile) return false;
  const formName = String(formVal.name || "").replace(/\s+/g, " ").trim();
  const savedName = String(savedProfile.name || "").replace(/\s+/g, " ").trim();
  if (formName !== savedName) return true;
  const a = canonicalizeProfileSettings(formVal.settings);
  const b = canonicalizeProfileSettings(savedProfile.settings);
  for (const key of Object.keys(b)) {
    const va = a[key];
    const vb = b[key];
    if (typeof va === "number" && Number.isNaN(va)) return true;
    if (va !== vb) return true;
  }
  return false;
}

/**
 * Validate and freeze the exact configuration shown in the Review & apply modal (WB-19).
 *
 * When editing an existing saved profile, unsaved edits MUST be saved first (or copied into
 * a New profile for ad hoc activation) so the reviewed configuration always equals the
 * activated configuration on the server.
 */
export function buildReviewApplyPlan(formVal, savedProfiles = []) {
  if (!formVal || !formVal.settings) {
    return { ok: false, reason: "invalid_form", error: "Profile form is unavailable." };
  }
  const canon = canonicalizeProfileSettings(formVal.settings);
  if (!canon.model) {
    return {
      ok: false,
      reason: "invalid_model",
      error: "Enter a concrete vendor/model identifier before reviewing.",
    };
  }
  const intFields = [
    ["max_output_tokens", 256, 32768],
    ["recent_exchanges", 1, 50],
    ["max_provider_calls_per_ask", 1, 50],
    ["max_tool_calls_per_ask", 1, 200],
    ["repeated_failure_guard", 1, 20],
  ];
  for (const [k, lo, hi] of intFields) {
    if (!Number.isInteger(canon[k]) || canon[k] < lo || canon[k] > hi) {
      return {
        ok: false,
        reason: "invalid_settings",
        error: `${k} must be an integer between ${lo} and ${hi}.`,
      };
    }
  }
  if (
    canon.context_capacity_tokens !== null &&
    (!Number.isInteger(canon.context_capacity_tokens) ||
      canon.context_capacity_tokens < 1024 ||
      canon.context_capacity_tokens > 2000000)
  ) {
    return {
      ok: false,
      reason: "invalid_settings",
      error: "context_capacity_tokens must be an integer between 1024 and 2000000 or blank.",
    };
  }
  if (
    canon.advisory_cost_warning_usd !== null &&
    (!Number.isFinite(canon.advisory_cost_warning_usd) || canon.advisory_cost_warning_usd <= 0)
  ) {
    return {
      ok: false,
      reason: "invalid_settings",
      error: "advisory_cost_warning_usd must be a positive number or blank.",
    };
  }

  const pid = String(formVal.profile_id || "").trim();
  if (pid) {
    const saved = (savedProfiles || []).find((p) => p && p.profile_id === pid);
    if (!saved) {
      return {
        ok: false,
        reason: "profile_not_found",
        error:
          "This saved profile no longer exists on disk. Click Save profile to create a new saved profile or refresh before applying.",
      };
    }
    if (formVal.revision != null && Number(saved.revision) !== Number(formVal.revision)) {
      return {
        ok: false,
        reason: "stale_profile_revision",
        error: `Saved profile changed from v${formVal.revision} to v${saved.revision}. Reload the profile and review again before applying.`,
      };
    }
    if (hasUnsavedProfileChanges(formVal, saved)) {
      return {
        ok: false,
        reason: "unsaved_edits",
        error:
          "You have unsaved edits to this saved profile. Click Save profile first so the saved revision matches what you review, or click + New profile to apply as ad hoc settings.",
      };
    }
    if (saved.settings?.retain_prior_tool_payloads === true) {
      return {
        ok: false,
        reason: "unsupported_setting",
        field: "retain_prior_tool_payloads",
        error: UNSUPPORTED_RETENTION_REVIEW_ERROR,
      };
    }
    const frozenSettings = Object.freeze({ ...canonicalizeProfileSettings(saved.settings) });
    return {
      ok: true,
      plan: Object.freeze({
        mode: "saved",
        profile_id: saved.profile_id,
        revision: Number(saved.revision),
        name: saved.name,
        settings_fingerprint: String(saved.settings_fingerprint || ""),
        settings: frozenSettings,
      }),
    };
  }

  const frozenSettings = Object.freeze({ ...canon });
  if (canon.retain_prior_tool_payloads) {
    return {
      ok: false,
      reason: "unsupported_setting",
      field: "retain_prior_tool_payloads",
      error: UNSUPPORTED_RETENTION_REVIEW_ERROR,
    };
  }
  return {
    ok: true,
    plan: Object.freeze({
      mode: "ad_hoc",
      profile_id: null,
      revision: null,
      name: String(formVal.name || "").trim() || "Explicit settings",
      settings_fingerprint: null,
      settings: frozenSettings,
    }),
  };
}

/**
 * Construct the exact POST /api/live/profiles/apply payload strictly from a frozen review plan.
 */
export function buildApplyRequestPayload(
  reviewPlan,
  { clearConversation = false, expectedActiveVersion = null, conversationId = null } = {},
) {
  if (!reviewPlan || (reviewPlan.mode !== "saved" && reviewPlan.mode !== "ad_hoc")) {
    throw new Error("A validated frozen review plan is required to apply a profile.");
  }
  const body = {
    clear_conversation: Boolean(clearConversation),
    expected_active_version: expectedActiveVersion,
    conversation_id: conversationId || null,
  };
  if (reviewPlan.mode === "saved") {
    body.profile_id = reviewPlan.profile_id;
    body.expected_profile_revision = reviewPlan.revision;
    body.expected_settings_fingerprint = reviewPlan.settings_fingerprint;
  } else {
    body.ad_hoc_settings = { ...reviewPlan.settings };
    body.ad_hoc_name = reviewPlan.name || "Explicit settings";
  }
  return body;
}

// ---------------------------------------------------------------------------
// WB-20: Unified conversation reset & async staleness guard helpers
// ---------------------------------------------------------------------------

/**
 * Build one complete, consistent state patch wherever a live conversation is discarded
 * (`clear`, `clear_and_switch`, `revoke`, `source_change`) (WB-20).
 */
export function buildConversationResetPatch(
  state,
  {
    kind = "clear",
    conversationId = null,
    activeProfile = null,
    nextMode = null,
    profileMessage = undefined,
    profileError = false,
  } = {},
) {
  const curLive = state?.liveSession || createEmptyLiveSession();
  const curInsp = state?.inspector || createEmptyInspectorState();
  const keepAuth = kind === "clear" || kind === "clear_and_switch";

  const nextLive = {
    ...createEmptyLiveSession(),
    authorized: keepAuth ? Boolean(curLive.authorized) : false,
    conversationId: keepAuth ? conversationId || null : null,
    snapshotHandle: keepAuth ? curLive.snapshotHandle || null : null,
    sampleKey: keepAuth ? curLive.sampleKey || null : null,
    model: keepAuth
      ? activeProfile?.settings?.model || curLive.model || ""
      : "",
    isFixture: keepAuth ? Boolean(curLive.isFixture) : false,
  };

  const nextInsp = {
    ...curInsp,
    selectedRequestId: null,
    selectedEventSeq: null,
    liveEvents: [],
    liveEventSeq: 0,
    contextPreview: null,
    contextPreviewStatus: null,
    exportPreview: null,
    requestRecords: {},
    contextCall: {},
    evidenceReturn: null, // 2C.2A.2
    evidenceNotice: null,
  };
  if (profileMessage !== undefined) {
    nextInsp.profileMessage = profileMessage;
    nextInsp.profileError = Boolean(profileError);
  }

  const patch = {
    liveSession: nextLive,
    inspector: nextInsp,
    attachedId: null,
    attachedName: null,
    attachedObjects: [],
    feedVersion: Number(state?.feedVersion || 0) + 1,
    conversationEpoch: Number(state?.conversationEpoch || 0) + 1,
  };
  if (nextMode) patch.assistantMode = nextMode;
  return patch;
}

/**
 * WB-44: the server's classified execution path, with a fallback for older servers.
 * `simulated` is true only for the offline fixture or a known test double; an unknown
 * injected transport is never shown as live OpenRouter.
 * @returns {{key: string, label: string, simulated: boolean, live: boolean, short: string}}
 */
export function executionPathInfo(liveStatus) {
  const cfg = liveStatus?.config || {};
  let p = cfg.execution_path || null;
  if (!p || !p.key) {
    const key = cfg.is_fixture
      ? "offline_fixture"
      : cfg.transport_kind === "injected_test_transport"
        ? "unknown"
        : cfg.transport_kind === "openrouter_https"
          ? "live_openrouter"
          : "unknown";
    p = { key };
  }
  const LABELS = {
    live_openrouter: ["Live via OpenRouter", "Live · OpenRouter"],
    offline_fixture: ["Offline fixture", "Offline fixture"],
    simulated_test_provider: ["Simulated test provider", "Simulated test provider"],
    unknown: ["Unknown transport (not verified as OpenRouter)", "Unknown transport"],
  };
  const [label, short] = LABELS[p.key] || LABELS.unknown;
  return {
    key: LABELS[p.key] ? p.key : "unknown",
    label: p.label || label,
    short,
    simulated: p.key === "offline_fixture" || p.key === "simulated_test_provider",
    live: p.key === "live_openrouter",
  };
}

/**
 * WB-43: a key over every input of the next-send preview except the draft text (which is
 * debounced separately): source, conversation, admission and terminal outcomes, staged
 * references, active profile, selected evidence and the sharing grant. A change marks the
 * preview stale; it never sends anything.
 */
export function previewInvalidationKey(state) {
  const ls = state?.liveSession || {};
  const st = state?.liveStatus || {};
  const prof = st.active_profile || {};
  const g = st.sharing || null;
  return JSON.stringify([
    state?.snapshot?.meta?.snapshot_handle || null,
    ls.conversationId || null,
    Number(state?.conversationEpoch || 0),
    ls.activeRequestId || null,
    (ls.messages || []).length,
    (ls.traces || []).map((t) => [t.request_id, t.status || null]),
    (state?.attachedObjects || []).map((r) => r.id),
    prof.profile_id || null,
    prof.revision ?? null,
    prof.settings_fingerprint || null,
    st.selected_evidence || [],
    g ? [g.grant_id || null, g.conversation_id || null, Boolean(g.revoked), g.context_policy || null] : null,
  ]);
}

/**
 * WB-43: a preview reply applies only if it is the latest request (generation) AND its
 * inputs (key, draft) are still the current ones; otherwise it is discarded.
 */
export function isPreviewReplyCurrent(ticket, current) {
  return Boolean(ticket && current) && ticket.gen === current.gen && ticket.key === current.key && ticket.draft === current.draft;
}

/**
 * Return true only if an asynchronous conversation response still belongs to the
 * current conversation epoch and conversation ID (WB-20).
 */
export function isAsyncConversationResultCurrent(
  state,
  { conversationEpoch, conversationId = undefined, requireAuthorized = false } = {},
) {
  if (!state) return false;
  if (Number(state.conversationEpoch || 0) !== Number(conversationEpoch)) {
    return false;
  }
  if (requireAuthorized && !state.liveSession?.authorized) {
    return false;
  }
  if (conversationId !== undefined) {
    const curCid = state.liveSession?.conversationId || null;
    if ((conversationId || null) !== curCid) {
      return false;
    }
  }
  return true;
}
