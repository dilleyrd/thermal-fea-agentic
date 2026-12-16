/**
 * Pure reactive state store, unit formatting helpers, and snapshot indexing
 * for the read-only ThermalFEA Workbench (Increment 1).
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

export const store = createStore({
  snapshot: null,
  index: null,
  samples: [],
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
  showGrid: true,
  stretchMode: "auto",
  zoom: 1,
  panX: 0,
  panY: 0,
  hideLeft: false,
  hideRight: false,
  layersOpen: false,
});

/**
 * Format a numeric value cleanly without noisy floating-point artifacts.
 */
export function formatNumber(val, sigDigits = 6) {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  if (val === 0) return "0";
  const rounded = Number(val.toPrecision(sigDigits));
  return String(rounded);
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
  return `${rounded} ${unit}`;
}

/**
 * Format an inspector field entry returned by the backend snapshot.
 */
export function formatInspectorField(field, tempUnit = "K") {
  if (!field || field.unavailable) {
    return {
      unavailable: true,
      text: field?.reason ? `Unavailable (${field.reason})` : "Unavailable",
    };
  }
  if (field.kind === "temperature" && typeof field.si_K === "number") {
    return { unavailable: false, text: formatTemp(field.si_K, tempUnit) };
  }
  if (typeof field.value === "number") {
    const num = formatNumber(field.value);
    return {
      unavailable: false,
      text: field.unit ? `${num} ${field.unit}` : num,
    };
  }
  const text = field.value == null ? "—" : String(field.value);
  return {
    unavailable: false,
    text: field.unit ? `${text} ${field.unit}` : text,
  };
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
