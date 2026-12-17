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
    profileDraft: null,
    profileMessage: null,
    profileError: false,
    contextPreview: null,
    exportPreview: null,
    lastOpenerId: null,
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
  evidenceCollapsed: false,
  focusMode: false,
  focusSaved: null,
  feedVersion: 0,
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
