/**
 * Scripted guided assistant and analytical 1D steady-conduction calculator
 * for ThermalFEA Workbench Increment 2A.
 *
 * Pure ES module (no DOM dependencies):
 *  - Gates guided conversation strictly on built-in sample metadata
 *    (`meta.source.kind === "sample"` and `sample_key` in `wall` / `wall_asymmetric`).
 *  - Derives every analytical number from resolved SI numeric snapshot fields
 *    (never hardcoded sample values, never parsed from formatted labels).
 *  - Isolates `generateAssistantReply()` as the clean Increment 2B seam where
 *    a Python-side OpenRouter call can later replace scripted responses.
 */

import {
  formatInspectorField,
  formatNumber,
  formatTemp,
  normalizeUnits,
} from "./state.js";
import { revName } from "./rev.js";

const ELIGIBLE_SAMPLE_KEYS = new Set(["wall", "wall_asymmetric"]);
const CONDUCTANCE_UNIT = "W/(m²·K)";
const MIN_CONDUCTANCE = 1e-3;
const MAX_CONDUCTANCE = 1e6;

// Strict numeric format: optional sign, either plain digits or standard 3-digit comma grouping,
// optional decimal part, optional scientific exponent. Rejects ambiguous forms such as "1,5".
const STRICT_NUMBER_RE = /^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:e[+-]?\d+)?$/i;

// Explicitly supported conductance unit spellings in W/(m²·K) only (case-sensitive W so kW/mW fail).
const SUPPORTED_CONDUCTANCE_UNIT_RE =
  /^W\s*\/\s*(?:\(\s*m(?:\^?2|²)\s*[·*.\s]?\s*K\s*\)|m(?:\^?2|²)\s*[·*.\s]?\s*K)$/;

export const SCRIPTED_EXAMPLES = [
  "Would doubling the joint conductance reduce heat loss?",
  "Improve the joint",
  "Set h to 1500",
  "Explain this selection",
  "Explain the current heat rate",
];

/**
 * Gate guided demo strictly on backend source metadata (never title or URL).
 */
export function isDemoEligible(snapshot) {
  const src = snapshot?.meta?.source;
  if (!src || src.kind !== "sample") return false;
  return ELIGIBLE_SAMPLE_KEYS.has(String(src.sample_key || ""));
}

function isPosFinite(v) {
  return typeof v === "number" && Number.isFinite(v) && v > 0;
}

function isFiniteNum(v) {
  return typeof v === "number" && Number.isFinite(v);
}

/**
 * Extract 1D steady conduction inputs strictly from resolved SI numeric fields
 * in the backend snapshot. Returns null if any required input is missing, stale,
 * non-constant, or unsupported.
 */
export function extractAnalyticalModel(snapshot) {
  if (!snapshot || !Array.isArray(snapshot.objects)) return null;
  const meta = snapshot.meta || {};
  if (meta.analysis !== "planar" || meta.solution_kind !== "steady") return null;

  const parts = snapshot.objects.filter(
    (o) => o.group === "Parts" && o.status === "resolved",
  );
  if (parts.length !== 2) return null;

  for (const p of parts) {
    const pm = p.meta;
    if (
      !pm ||
      !isPosFinite(pm.width_m) ||
      !isPosFinite(pm.height_m) ||
      !isPosFinite(pm.depth_m) ||
      !isPosFinite(pm.k_W_mK) ||
      !Array.isArray(pm.bbox_m) ||
      pm.bbox_m.length !== 4
    ) {
      return null;
    }
  }

  const sortedParts = [...parts].sort((a, b) => a.meta.bbox_m[0] - b.meta.bbox_m[0]);
  const [leftPart, rightPart] = sortedParts;
  const lb = leftPart.meta.bbox_m;
  const rb = rightPart.meta.bbox_m;
  if (
    Math.abs(lb[1] - rb[1]) > 1e-5 ||
    Math.abs(lb[3] - rb[3]) > 1e-5 ||
    Math.abs(lb[2] - rb[0]) > 1e-4 ||
    Math.abs(leftPart.meta.depth_m - rightPart.meta.depth_m) > 1e-6
  ) {
    return null;
  }

  const contacts = snapshot.objects.filter(
    (o) => o.group === "Interfaces" && o.status === "resolved",
  );
  if (contacts.length !== 1) return null;
  const contact = contacts[0];
  const cm = contact.meta;
  if (!cm || !isPosFinite(cm.conductance_W_m2K) || !isPosFinite(cm.area_m2)) {
    return null;
  }

  const expectedArea = leftPart.meta.height_m * leftPart.meta.depth_m;
  if (!isPosFinite(expectedArea) || Math.abs(cm.area_m2 - expectedArea) / expectedArea > 0.01) {
    return null;
  }

  const activeBcs = snapshot.objects.filter(
    (o) =>
      o.group === "Loads & conditions" &&
      o.status === "resolved" &&
      o.meta?.active !== false,
  );
  const fixedBcs = activeBcs.filter((o) => o.meta?.bc_kind === "FixedTemperature");
  if (fixedBcs.length !== 2) return null;

  // Disallow non-adiabatic active BCs on top/bottom edges for pure 1D series conduction.
  for (const bc of activeBcs) {
    const kind = bc.meta?.bc_kind;
    if (kind !== "FixedTemperature" && kind !== "Adiabatic") {
      return null;
    }
  }

  const matchSide = (bc, side, partName) =>
    bc.meta?.side === side ||
    (Array.isArray(bc.meta?.owners) && bc.meta.owners.includes(partName));

  let leftBc = fixedBcs.find((bc) => matchSide(bc, "Left", leftPart.name)) || null;
  let rightBc = fixedBcs.find((bc) => matchSide(bc, "Right", rightPart.name)) || null;
  if (!leftBc || !rightBc || leftBc.id === rightBc.id) return null;

  const T_left_K = leftBc.meta?.temperature_K;
  const T_right_K = rightBc.meta?.temperature_K;
  if (!isFiniteNum(T_left_K) || !isFiniteNum(T_right_K) || Math.abs(T_left_K - T_right_K) < 1e-9) {
    return null;
  }

  const leftIsHot = T_left_K > T_right_K;
  const uncoveredObjs = snapshot.objects.filter(
    (o) => o.group === "Uncovered exteriors",
  );
  const uncoveredEdgeGroups = Number(meta.counts?.uncovered_edge_groups ?? 0);

  return {
    leftPart: {
      id: leftPart.id,
      name: leftPart.name,
      width_m: leftPart.meta.width_m,
      height_m: leftPart.meta.height_m,
      depth_m: leftPart.meta.depth_m,
      material: leftPart.meta.material,
      k_W_mK: leftPart.meta.k_W_mK,
    },
    rightPart: {
      id: rightPart.id,
      name: rightPart.name,
      width_m: rightPart.meta.width_m,
      height_m: rightPart.meta.height_m,
      depth_m: rightPart.meta.depth_m,
      material: rightPart.meta.material,
      k_W_mK: rightPart.meta.k_W_mK,
    },
    contact: {
      id: contact.id,
      name: contact.name,
      conductance_W_m2K: cm.conductance_W_m2K,
      area_m2: cm.area_m2,
      between: Array.isArray(cm.between) ? cm.between : [leftPart.name, rightPart.name],
    },
    leftBc: { id: leftBc.id, name: leftBc.name, temperature_K: T_left_K },
    rightBc: { id: rightBc.id, name: rightBc.name, temperature_K: T_right_K },
    area_m2: cm.area_m2,
    height_m: leftPart.meta.height_m,
    depth_m: leftPart.meta.depth_m,
    totalWidth_m: leftPart.meta.width_m + rightPart.meta.width_m,
    T_left_K,
    T_right_K,
    T_hot_K: leftIsHot ? T_left_K : T_right_K,
    T_cold_K: leftIsHot ? T_right_K : T_left_K,
    leftIsHot,
    baseline_h_W_m2K: cm.conductance_W_m2K,
    uncoveredObjs: uncoveredObjs.map((o) => ({
      id: o.id,
      name: o.name,
      side: o.meta?.side || "Exterior",
      owner: o.meta?.owner || "",
    })),
    uncoveredEdgeGroups,
  };
}

/**
 * Full-precision analytical 1D steady conduction calculation.
 *   A = height * depth (from resolved contact area_m2)
 *   R_joint = 1 / (h * A)
 *   R_total = L_left / (k_left * A) + R_joint + L_right / (k_right * A)
 *   Q = (T_hot - T_cold) / R_total
 *   dT_joint = Q * R_joint
 */
export function compute1DConduction(model, h_W_m2K) {
  if (!model || !isPosFinite(h_W_m2K)) return null;
  const A = model.area_m2;
  const R_left = model.leftPart.width_m / (model.leftPart.k_W_mK * A);
  const R_right = model.rightPart.width_m / (model.rightPart.k_W_mK * A);
  const R_joint = 1.0 / (h_W_m2K * A);
  const R_total = R_left + R_joint + R_right;
  if (!isPosFinite(R_total)) return null;

  const Q_signed = (model.T_left_K - model.T_right_K) / R_total;
  const Q_W = Math.abs(Q_signed);
  const dT_joint_K = Q_W * R_joint;

  const T_left_joint = model.T_left_K - Q_signed * R_left;
  const T_right_joint = model.T_right_K + Q_signed * R_right;

  if (
    !isPosFinite(R_left) ||
    !isPosFinite(R_right) ||
    !isPosFinite(R_joint) ||
    !isFiniteNum(Q_W) ||
    !isFiniteNum(dT_joint_K) ||
    !isFiniteNum(T_left_joint) ||
    !isFiniteNum(T_right_joint)
  ) {
    return null;
  }

  return {
    h_W_m2K,
    area_m2: A,
    R_left_K_W: R_left,
    R_right_K_W: R_right,
    R_joint_K_W: R_joint,
    R_total_K_W: R_total,
    Q_W,
    dT_joint_K,
    T_left_joint_K: T_left_joint,
    T_right_joint_K: T_right_joint,
    profile_x_m: [
      0,
      model.leftPart.width_m,
      model.leftPart.width_m,
      model.totalWidth_m,
    ],
    profile_T_K: [
      model.T_left_K,
      T_left_joint,
      T_right_joint,
      model.T_right_K,
    ],
  };
}

/**
 * Validate a proposed conductance value against strict numeric format, positive
 * finite bounds, analytical evaluability, and baseline difference (WB-06, WB-08).
 */
export function validateConductanceInput(rawInput, baselineH, analyticalModel = null) {
  const raw = String(rawInput ?? "").trim();
  if (!raw) {
    return {
      ok: false,
      error: `Enter a positive finite conductance in ${CONDUCTANCE_UNIT}.`,
    };
  }
  if (!STRICT_NUMBER_RE.test(raw)) {
    const commaHint = raw.includes(",")
      ? " Use a decimal point (e.g. 1.5) or standard thousands commas (e.g. 1,500)."
      : "";
    return {
      ok: false,
      error: `"${raw}" is not a valid conductance number.${commaHint} Enter a value in ${CONDUCTANCE_UNIT}.`,
    };
  }
  const cleaned = raw.replaceAll(",", "");
  const value = Number(cleaned);
  if (!Number.isFinite(value)) {
    return {
      ok: false,
      error: `"${raw}" is not a finite number. Enter a positive conductance in ${CONDUCTANCE_UNIT}.`,
    };
  }
  if (value <= 0) {
    return {
      ok: false,
      error: `Conductance must be strictly positive (> 0 ${CONDUCTANCE_UNIT}); got ${raw}.`,
    };
  }
  if (value < MIN_CONDUCTANCE || value > MAX_CONDUCTANCE) {
    return {
      ok: false,
      error: `Enter a conductance between ${MIN_CONDUCTANCE} and ${formatNumber(MAX_CONDUCTANCE, 7)} ${CONDUCTANCE_UNIT}; got ${raw}.`,
    };
  }
  if (analyticalModel && !compute1DConduction(analyticalModel, value)) {
    return {
      ok: false,
      error: `Conductance ${raw} ${CONDUCTANCE_UNIT} cannot be evaluated cleanly in the 1D analytical model. Enter a value between ${MIN_CONDUCTANCE} and ${formatNumber(MAX_CONDUCTANCE, 7)} ${CONDUCTANCE_UNIT}.`,
    };
  }
  if (isPosFinite(baselineH) && Math.abs(value - baselineH) <= Math.max(1e-9, baselineH * 1e-9)) {
    return {
      ok: false,
      error: `${formatNumber(value, 6)} ${CONDUCTANCE_UNIT} matches the current baseline conductance. Enter a different value to compare.`,
    };
  }
  return { ok: true, value };
}

function getSampleProposal(snapshot) {
  const open =
    snapshot?.study?.open_proposals ||
    (snapshot?.study?.proposals || []).filter((p) => p.status === "proposed");
  return open[0] || null;
}

function sampleProposalConductance(snapshot, analytical) {
  const prop = getSampleProposal(snapshot);
  const t = prop?.targets?.[0];
  if (t && isPosFinite(t.proposed_W_m2K)) {
    return {
      value: t.proposed_W_m2K,
      proposalId: prop.id || null,
      title: prop.title || "Joint conductance change",
      baseRevision: prop.base_revision ?? snapshot?.study?.revision ?? null,
      fromSample: true,
    };
  }
  return {
    value: analytical ? analytical.baseline_h_W_m2K * 2 : 2000,
    proposalId: null,
    title: "Joint conductance preview",
    baseRevision: snapshot?.study?.revision ?? null,
    fromSample: false,
  };
}

function makeActivity(actor, text) {
  return { actor, text };
}

function makeMessage(who, text, extra = {}) {
  return { who, text, ...extra };
}

function boundaryAssumptionNote(hasUnassignedEdge, topEdgeAssumed, uncoveredEdgeGroups, uncoveredCount) {
  if (!hasUnassignedEdge) {
    return "Both horizontal edges have explicitly assigned adiabatic conditions (q = 0 W/m²).";
  }
  const edgeText = `${uncoveredEdgeGroups || 1} unassigned physical edge (${uncoveredCount} segment${uncoveredCount === 1 ? "" : "s"})`;
  if (topEdgeAssumed) {
    return `Current 1D steady conduction formulation assumes zero heat flux along the ${edgeText} (analyst-confirmed demo assumption only; real boundary remains implicit q = 0, not assigned insulation).`;
  }
  return `Current 1D steady conduction formulation assumes zero heat flux along the ${edgeText} (implicit q = 0; not explicitly assigned insulation).`;
}

/**
 * Snapshot an immutable analytical calculation record for a quantitative message
 * or active comparison (WB-09). Temperatures are stored in SI kelvin so display
 * unit toggles (K / °C) re-render historical evidence accurately.
 */
function buildCalculationEvidence({
  id,
  analytical,
  sourceRevision = null,
  kind,
  primary,
  baseline = null,
  topEdgeAssumed = false,
}) {
  const revTag = sourceRevision != null ? revName(sourceRevision) : "baseline";
  const hasUnassignedEdge = analytical.uncoveredObjs.length > 0;
  const label =
    kind === "comparison" && baseline
      ? `Demo comparison (${revTag}: h = ${formatNumber(baseline.h_W_m2K, 6)} → ${formatNumber(primary.h_W_m2K, 6)} ${CONDUCTANCE_UNIT})`
      : `Source baseline (${revTag}: h = ${formatNumber(primary.h_W_m2K, 6)} ${CONDUCTANCE_UNIT})`;

  return Object.freeze({
    id,
    kind,
    label,
    sourceRevision,
    inputs: Object.freeze({
      leftPart: Object.freeze({
        name: analytical.leftPart.name,
        width_m: analytical.leftPart.width_m,
        k_W_mK: analytical.leftPart.k_W_mK,
      }),
      rightPart: Object.freeze({
        name: analytical.rightPart.name,
        width_m: analytical.rightPart.width_m,
        k_W_mK: analytical.rightPart.k_W_mK,
      }),
      contactName: analytical.contact.name,
      area_m2: analytical.area_m2,
      height_m: analytical.height_m,
      depth_m: analytical.depth_m,
      T_left_K: analytical.T_left_K,
      T_right_K: analytical.T_right_K,
      T_hot_K: analytical.T_hot_K,
      T_cold_K: analytical.T_cold_K,
      uncoveredCount: analytical.uncoveredObjs.length,
      uncoveredEdgeGroups: analytical.uncoveredEdgeGroups,
    }),
    assumptions: Object.freeze({
      hasUnassignedEdge,
      topEdgeAssumed: Boolean(topEdgeAssumed),
      boundaryBasis: boundaryAssumptionNote(
        hasUnassignedEdge,
        topEdgeAssumed,
        analytical.uncoveredEdgeGroups,
        analytical.uncoveredObjs.length,
      ),
    }),
    primary: Object.freeze({ ...primary }),
    baseline: baseline ? Object.freeze({ ...baseline }) : null,
  });
}

/**
 * Look up an immutable historical calculation record by its stable ID on a message (WB-09).
 */
export function resolveMessageCalculation(demoState, calcId) {
  if (!demoState || !calcId || !Array.isArray(demoState.messages)) return null;
  for (const m of demoState.messages) {
    if (m?.calculation?.id === calcId) return m.calculation;
  }
  return null;
}

/**
 * Create the initial scripted demo state for a built-in sample snapshot.
 * Never mutates the source snapshot.
 */
export function createInitialDemoState(snapshot, { seeded = true } = {}) {
  if (!isDemoEligible(snapshot)) return null;
  const analytical = extractAnalyticalModel(snapshot);
  const sampleKey = snapshot.meta?.source?.sample_key || "";
  const label = snapshot.meta?.source?.label || snapshot.meta?.model_name || sampleKey;
  const rev = snapshot.study?.revision;
  const revTag = rev != null ? ` (${revName(rev)})` : "";
  const hasUncovered = Boolean(analytical && analytical.uncoveredObjs.length > 0);
  const sampleProp = sampleProposalConductance(snapshot, analytical);

  const baseState = {
    sampleKey,
    buildId: snapshot.geometry?.build_id || null,
    sourceRevision: rev ?? null,
    analytical,
    phase: "ready",
    editing: false,
    editError: null,
    topEdgeAssumption: hasUncovered ? "pending" : "not_needed",
    currentQuestion: null,
    nextCalcSeq: 1,
    pendingProposal: null,
    demoApplied: null,
    comparison: null,
    messages: [],
    activity: [makeActivity("System", `Loaded built-in sample: ${label}${revTag}.`)],
  };

  if (!analytical) {
    baseState.messages.push(
      makeMessage(
        "assistant",
        "Analytical 1D steady conduction is unavailable for this snapshot because required resolved inputs are missing or non-constant.",
      ),
    );
    return baseState;
  }

  if (!seeded) {
    baseState.activity.push(
      makeActivity("You", "Started the guided conversation over (source model unchanged)."),
    );
    baseState.messages.push(
      makeMessage(
        "assistant",
        hasUncovered
          ? "Guided demo reset. Ask about any selected object, check the unassigned top edge, or propose a conductance change to compare analytically."
          : "Guided demo reset. Select any object to ask about it, try “Improve the joint”, or enter a conductance such as “Set h to 1500”.",
      ),
    );
    return baseState;
  }

  // Seeded initial guided walkthrough
  if (hasUncovered) {
    const segCount = analytical.uncoveredObjs.length;
    const edgeCount = analytical.uncoveredEdgeGroups || 1;
    baseState.phase = "coverage";
    baseState.currentQuestion = "Check steel–ceramic joint proposal and unassigned boundaries";
    baseState.pendingProposal = {
      targetId: analytical.contact.id,
      targetName: analytical.contact.name,
      current_h: analytical.baseline_h_W_m2K,
      proposed_h: sampleProp.value,
      origin: sampleProp.fromSample ? "sample" : "scripted",
      sampleProposalId: sampleProp.proposalId,
      baseRevision: sampleProp.baseRevision,
    };
    baseState.messages.push(
      makeMessage(
        "user",
        "Check the steel–ceramic joint proposal and flag any unassigned boundaries first.",
      ),
      makeMessage(
        "assistant",
        `Before comparing the joint conductance, I found ${edgeCount} unassigned physical top edge spanning ${segCount} segment${segCount === 1 ? "" : "s"} (${analytical.uncoveredObjs.map((o) => o.name).join(" and ")}). Without an explicit condition, a solver treats those segments as implicit zero flux.`,
      ),
    );
    baseState.activity.push(
      makeActivity(
        "System",
        `Flagged ${edgeCount} unassigned physical top edge across ${segCount} segment${segCount === 1 ? "" : "s"} before conductance comparison.`,
      ),
    );
    return baseState;
  }

  // Reference wall: start with the real sample proposal visible in the flow
  baseState.phase = "review";
  baseState.currentQuestion = "Would doubling the joint conductance reduce heat loss?";
  baseState.pendingProposal = {
    targetId: analytical.contact.id,
    targetName: analytical.contact.name,
    current_h: analytical.baseline_h_W_m2K,
    proposed_h: sampleProp.value,
    origin: sampleProp.fromSample ? "sample" : "scripted",
    sampleProposalId: sampleProp.proposalId,
    baseRevision: sampleProp.baseRevision,
  };
  baseState.messages.push(
    makeMessage(
      "user",
      "Would doubling the joint conductance reduce heat loss? Show me the change first.",
    ),
    makeMessage(
      "assistant",
      `With fixed face temperatures (${formatNumber(analytical.T_hot_K, 4)} K and ${formatNumber(analytical.T_cold_K, 4)} K), doubling conductance actually increases heat transfer rather than reducing heat loss, because joint resistance R = 1/(hA) drops by half. Here is the current sample proposal for review in this demo.`,
    ),
  );
  baseState.activity.push(
    makeActivity(
      "System",
      `Opened sample proposal preview: ${formatNumber(analytical.baseline_h_W_m2K)} → ${formatNumber(sampleProp.value)} ${CONDUCTANCE_UNIT} (read-only baseline unchanged).`,
    ),
  );
  return baseState;
}

function summarizeObjectForReply(obj, tempUnit) {
  if (!obj) return "Select an object in the drawing or explorer to inspect its properties.";
  const lines = [];
  for (const f of obj.inspector || []) {
    if (
      ["Selection", "Selections", "Resolution", "Resolution status", "Rule", "Used by"].includes(
        f.label,
      )
    ) {
      continue;
    }
    const fmt = formatInspectorField(f, tempUnit);
    lines.push(`${f.label}: ${fmt.text}`);
  }
  const summary = lines.length ? lines.join(" · ") : "No additional properties recorded.";
  return `${obj.name} (${obj.kind}) — ${summary}.`;
}

function findMentionedObject(textLower, snapshot) {
  const objs = snapshot?.objects || [];
  if (/\bcold\s*slab\b/.test(textLower)) {
    return objs.find((o) => o.group === "Parts" && /cold/i.test(o.name)) || null;
  }
  if (/\bhot\s*slab\b/.test(textLower)) {
    return objs.find((o) => o.group === "Parts" && /hot/i.test(o.name)) || null;
  }
  if (/\bhot\s*face\b/.test(textLower)) {
    return objs.find((o) => o.group === "Loads & conditions" && /hot/i.test(o.name)) || null;
  }
  if (/\bcold\s*face\b/.test(textLower)) {
    return objs.find((o) => o.group === "Loads & conditions" && /cold/i.test(o.name)) || null;
  }
  if (/\btop\s*edge\b|\buncovered\b|\bunassigned\b/.test(textLower)) {
    return (
      objs.find((o) => o.group === "Uncovered exteriors") ||
      objs.find((o) => o.group === "Loads & conditions" && /insulated\s*edge\s*2/i.test(o.name)) ||
      null
    );
  }
  if (/\bjoint\b|\bcontact\b|\binterface\b/.test(textLower)) {
    return objs.find((o) => o.group === "Interfaces") || null;
  }
  return null;
}

/**
 * Parse only explicitly supported conductance preview requests with omitted or
 * W/(m²·K) units (WB-06). Returns `{ token }` on an explicit conductance request
 * with valid/omitted unit, or `null` for unsupported targets/units so callers
 * fall back cleanly.
 */
function extractSetConductanceToken(rawText) {
  const trimmed = String(rawText ?? "").trim().replace(/[.?!]+$/, "").trim();
  const explicitMatch = trimmed.match(
    /^(?:set|change|try|modify|preview)\s+(?:the\s+)?(?:(?:joint|contact)\s+)?(?:conductance(?:\s+h)?|h)\s*(?:to|=|:)\s*(.+)$/i,
  );
  const eqMatch = trimmed.match(/^h\s*=\s*(.+)$/i);
  const rhs = (explicitMatch ? explicitMatch[1] : eqMatch ? eqMatch[1] : "").trim();
  if (!rhs) return null;

  const parts = rhs.match(/^([^\s]+)(?:\s+(.+))?$/);
  if (!parts) return null;
  const valueToken = parts[1];
  const unitPart = (parts[2] || "").trim();

  if (unitPart && !SUPPORTED_CONDUCTANCE_UNIT_RE.test(unitPart)) {
    return { unsupportedUnit: true };
  }
  // Reject glued non-W/(m²·K) unit suffixes (e.g. "1.5kW/(m²·K)", "320K", "15mm")
  if (!unitPart && /[a-z°µ]/i.test(valueToken) && !/^(?:nan|inf|infinity|[+-]?(?:\d+(?:\.\d+)?)e[+-]?\d+)$/i.test(valueToken)) {
    return { unsupportedUnit: true };
  }
  return { token: valueToken };
}

/**
 * Clean Increment 2B reply-generation seam.
 * Accepts the user's message, resolved attached/selected references, and study context,
 * returning a structured displayable reply or state directive without touching the DOM.
 */
export function generateAssistantReply({
  message,
  attachedObject = null,
  selectedObject = null,
  snapshot,
  demoState,
  tempUnit = "K",
}) {
  const trimmed = String(message || "").trim();
  const lower = trimmed.toLowerCase();
  const analytical = demoState?.analytical || extractAnalyticalModel(snapshot);
  const baselineH = analytical?.baseline_h_W_m2K ?? null;

  // 1. Never allow typed text to authorize or trigger model/demo mutations
  if (
    /\b(approve|accept|apply|confirm|decline|reject|run\s+comparison|execute\s+comparison|undo)\b/i.test(
      lower,
    )
  ) {
    return {
      kind: "guardrail",
      text: "Only explicit decision buttons can perform demo actions or run comparisons. A text message cannot approve, apply, decline, or run a comparison.",
    };
  }

  // 2. Explicit attachment explanation takes priority when user asks about the attachment/selection
  if (
    attachedObject &&
    /\b(explain|what\s+is|describe|tell\s+me\s+about|inspect|this|selection|part|attached|property|properties)\b/i.test(
      lower,
    ) &&
    !/^\s*(?:set|change|modify|update|make|adjust)\b/i.test(lower) &&
    !/\b(set\s+h|conductance\s+to|improve\s+the\s+joint|doubl|halv)\b/i.test(lower)
  ) {
    const extraNote =
      attachedObject.group === "Interfaces"
        ? " Changing contact conductance alters both the interface temperature jump ΔT = Q/(hA) and the total heat rate."
        : attachedObject.status === "implicit_zero_flux"
          ? " No boundary condition is assigned here; a solver defaults to implicit zero flux unless an explicit condition is added."
          : "";
    return {
      kind: "explain_object",
      text: `${summarizeObjectForReply(attachedObject, tempUnit)}${extraNote}`,
    };
  }

  // 3. Explicit numeric conductance request ("Set h to 1500", "Set h to 1500 W/(m²·K)", etc.)
  const parsedCond = extractSetConductanceToken(trimmed);
  if (parsedCond?.unsupportedUnit) {
    return {
      kind: "unsupported",
      offerExamples: true,
      text: "This is a guided demo with scripted replies (no live AI). Conductance previews accept values in W/(m²·K) only (for example, “Set h to 1500” or “Set h to 1500 W/(m²·K)”).",
    };
  }
  if (parsedCond?.token != null) {
    if (!analytical) {
      return {
        kind: "unavailable",
        text: "Cannot prepare a conductance preview because analytical 1D inputs are unavailable on this model.",
      };
    }
    const check = validateConductanceInput(parsedCond.token, baselineH, analytical);
    if (!check.ok) {
      return {
        kind: "validation_error",
        offerExamples: true,
        text: check.error,
      };
    }
    const dir = check.value > baselineH ? "increase" : "decrease";
    return {
      kind: "prepare_proposal",
      proposed_h: check.value,
      origin: "demo_alternative",
      text: `Prepared a demo preview for ${formatNumber(check.value, 6)} ${CONDUCTANCE_UNIT} (no change applied yet). Under fixed face temperatures, heat flow would ${dir}. Use the decision buttons below to apply in the demo, modify, or decline.`,
    };
  }

  // 4. "Would doubling conductance reduce heat loss?" or explicit double/halve phrasing
  if (/\b(doubl|halv)/i.test(lower) && /\b(conductance|joint|contact|h\b|heat)/i.test(lower)) {
    if (!analytical) {
      return {
        kind: "unavailable",
        text: "Analytical 1D wall inputs are unavailable for this snapshot.",
      };
    }
    const isHalve = /\bhalv/i.test(lower);
    const targetH = isHalve ? baselineH * 0.5 : baselineH * 2;
    const sampleProp = sampleProposalConductance(snapshot, analytical);
    const matchesSample =
      sampleProp.fromSample && Math.abs(sampleProp.value - targetH) <= 1e-6;
    const explanation = isHalve
      ? `Halving conductance to ${formatNumber(targetH, 6)} ${CONDUCTANCE_UNIT} doubles the joint thermal resistance and reduces heat transfer across the wall.`
      : `With fixed face temperatures (${formatTemp(analytical.T_hot_K, tempUnit)} and ${formatTemp(analytical.T_cold_K, tempUnit)}), doubling conductance does not reduce heat loss — it cuts joint resistance R = 1/(hA) in half and increases heat rate through the wall.`;
    return {
      kind: "prepare_proposal",
      proposed_h: targetH,
      origin: matchesSample ? "sample" : "demo_alternative",
      text: `${explanation} Review the preview below before deciding.`,
    };
  }

  // 5. "Improve the joint" -> clarification between less heat loss vs better contact
  if (/\b(improve|better|optimize|reduce\s+heat\s+loss|less\s+heat)\b/i.test(lower)) {
    if (!analytical) {
      return {
        kind: "unavailable",
        text: "Analytical 1D wall inputs are unavailable for this snapshot.",
      };
    }
    if (/\b(less\s+heat|reduce\s+heat)\b/i.test(lower) && !/\bimprove\b/i.test(lower)) {
      const targetH = baselineH * 0.5;
      return {
        kind: "prepare_proposal",
        proposed_h: targetH,
        origin: "demo_alternative",
        text: `To reduce heat loss across fixed face temperatures, conductance should decrease so joint resistance increases. Prepared a demo preview at ${formatNumber(targetH, 6)} ${CONDUCTANCE_UNIT}.`,
      };
    }
    return {
      kind: "clarify",
      text: "“Improve the joint” can mean opposite changes under fixed face temperatures. Clarify your goal below before previewing a conductance change.",
    };
  }

  // 6. Explain current heat rate
  if (/\b(heat\s*rate|heat\s*flow|heat\s*loss|total\s*resistance|how\s+much\s+heat)\b/i.test(lower)) {
    if (!analytical) {
      return {
        kind: "unavailable",
        text: "Analytical 1D steady conduction is unavailable for this snapshot.",
      };
    }
    const baseCalc = compute1DConduction(analytical, baselineH);
    const uncovNote =
      analytical.uncoveredObjs.length > 0
        ? " This 1D steady conduction formulation assumes zero flux along the unassigned top edge (implicit q = 0, not explicitly assigned insulation)."
        : "";
    return {
      kind: "explain_heat",
      showMethodLink: true,
      baselineCalc: baseCalc,
      text: `Baseline analytical estimate (1D steady conduction): heat rate is ${baseCalc.Q_W.toFixed(2)} W across a ${formatNumber(analytical.T_hot_K - analytical.T_cold_K, 4)} K temperature difference, with total resistance ${baseCalc.R_total_K_W.toFixed(3)} K/W and joint temperature drop ${baseCalc.dT_joint_K.toFixed(2)} K.${uncovNote}`,
    };
  }

  // 7. Explain attached/mentioned/selected object (never treat unsupported edit commands as explanations)
  const isUnsupportedEditCommand = /^\s*(?:set|change|modify|update|make|adjust)\b/i.test(trimmed);
  const targetObj = isUnsupportedEditCommand
    ? null
    : attachedObject ||
      findMentionedObject(lower, snapshot) ||
      (/\b(select|this|explain|inspect|part|object)\b/i.test(lower) ? selectedObject : null);

  if (targetObj) {
    return {
      kind: "explain_object",
      text: summarizeObjectForReply(targetObj, tempUnit),
    };
  }

  // 8. Fallback for unknown requests -> honest scripted scope + supported examples
  return {
    kind: "unsupported",
    offerExamples: true,
    text: "This is a guided demo with scripted replies (no live AI). It can explain attached or selected objects, calculate the 1D analytical heat rate, clarify “Improve the joint”, or preview a joint conductance such as “Set h to 1500”.",
  };
}

function buildComparisonClearedTransition(demoState) {
  if (!demoState?.comparison) return null;
  const revTag = demoState.sourceRevision != null ? revName(demoState.sourceRevision) : "baseline";
  const b = demoState.comparison.before;
  const a = demoState.comparison.after;
  return {
    notice: `Cleared active comparison (h = ${formatNumber(a.h_W_m2K, 6)} ${CONDUCTANCE_UNIT}, ${a.Q_W.toFixed(2)} W vs. source baseline ${revTag} at ${formatNumber(b.h_W_m2K, 6)} ${CONDUCTANCE_UNIT}) to begin a new investigation. Earlier “Show calculation” links still open their original results.`,
    activity: `Cleared active comparison (h = ${formatNumber(a.h_W_m2K, 6)} ${CONDUCTANCE_UNIT} vs. source baseline ${revTag} at ${formatNumber(b.h_W_m2K, 6)} ${CONDUCTANCE_UNIT}); historical calculation links preserved.`,
  };
}

/**
 * Apply the result of `generateAssistantReply()` to `demoState`, returning a new state.
 */
export function submitUserMessage(
  demoState,
  { message, attachedObject = null, selectedObject = null, snapshot, tempUnit = "K" },
) {
  if (!demoState) return demoState;
  const trimmed = String(message || "").trim();
  if (!trimmed) return demoState;

  const userDisplay = attachedObject
    ? `[${attachedObject.name}] ${trimmed}`
    : trimmed;

  const reply = generateAssistantReply({
    message: trimmed,
    attachedObject,
    selectedObject,
    snapshot,
    demoState,
    tempUnit,
  });

  let nextCalcSeq = Number(demoState.nextCalcSeq || 1);
  let msgCalculation = null;
  if (reply.kind === "explain_heat" && reply.baselineCalc && demoState.analytical) {
    msgCalculation = buildCalculationEvidence({
      id: `calc-${nextCalcSeq++}`,
      analytical: demoState.analytical,
      sourceRevision: demoState.sourceRevision,
      kind: "baseline",
      primary: reply.baselineCalc,
      baseline: null,
      topEdgeAssumed: false,
    });
  }

  const startsNewInvestigation =
    reply.kind === "clarify" || (reply.kind === "prepare_proposal" && Boolean(demoState.analytical));
  const clearedTransition = startsNewInvestigation
    ? buildComparisonClearedTransition(demoState)
    : null;

  const appendedMessages = [
    makeMessage("user", userDisplay, {
      attachedName: attachedObject ? attachedObject.name : null,
    }),
  ];
  if (clearedTransition) {
    appendedMessages.push(makeMessage("notice", clearedTransition.notice));
  }
  appendedMessages.push(
    makeMessage("assistant", reply.text, {
      showMethodLink: Boolean(reply.showMethodLink || msgCalculation),
      calculation: msgCalculation,
      offerExamples: Boolean(reply.offerExamples),
    }),
  );

  const next = {
    ...demoState,
    editing: false,
    editError: null,
    nextCalcSeq,
    messages: [...demoState.messages, ...appendedMessages],
    activity: [
      ...demoState.activity,
      ...(clearedTransition ? [makeActivity("System", clearedTransition.activity)] : []),
    ],
  };

  if (reply.kind === "clarify") {
    // WB-07 & WB-10: Starting a new investigation clears active comparison while keeping history.
    next.phase = "clarify";
    next.currentQuestion = trimmed;
    next.pendingProposal = null;
    next.demoApplied = null;
    next.comparison = null;
    next.activity.push(makeActivity("You", `Asked: “${trimmed}” — requested clarification.`));
    return next;
  }

  if (reply.kind === "prepare_proposal" && demoState.analytical) {
    const sampleProp = sampleProposalConductance(snapshot, demoState.analytical);
    const isSample =
      reply.origin === "sample" &&
      sampleProp.fromSample &&
      Math.abs(sampleProp.value - reply.proposed_h) <= 1e-6;
    const draft = {
      targetId: demoState.analytical.contact.id,
      targetName: demoState.analytical.contact.name,
      current_h: demoState.analytical.baseline_h_W_m2K,
      proposed_h: reply.proposed_h,
      origin: isSample ? "sample" : "demo_alternative",
      sampleProposalId: isSample ? sampleProp.proposalId : null,
      baseRevision: sampleProp.baseRevision,
    };
    // WB-07 & WB-10: Starting a new proposal preview clears active comparison while keeping history.
    next.currentQuestion = trimmed;
    next.pendingProposal = draft;
    next.demoApplied = null;
    next.comparison = null;

    // Asymmetric wall: require explicit top-edge assumption before conductance review
    if (
      demoState.analytical.uncoveredObjs.length > 0 &&
      demoState.topEdgeAssumption !== "assumed_insulated"
    ) {
      next.phase = "coverage";
      next.topEdgeAssumption = "pending";
      next.activity.push(
        makeActivity(
          "System",
          `Queued demo preview (${formatNumber(reply.proposed_h, 6)} ${CONDUCTANCE_UNIT}) behind unassigned top-edge confirmation.`,
        ),
      );
    } else {
      next.phase = "review";
      next.activity.push(
        makeActivity(
          "You",
          `Prepared demo preview: ${formatNumber(draft.current_h, 6)} → ${formatNumber(draft.proposed_h, 6)} ${CONDUCTANCE_UNIT} (not applied).`,
        ),
      );
    }
    return next;
  }

  if (reply.kind === "explain_heat" || reply.kind === "explain_object") {
    next.currentQuestion = userDisplay;
  }
  next.activity.push(
    makeActivity("You", `Asked: “${userDisplay}”`),
  );
  return next;
}

export function chooseClarificationGoal(demoState, snapshot, goal) {
  if (!demoState || !demoState.analytical) return demoState;
  const analytical = demoState.analytical;
  const baseH = analytical.baseline_h_W_m2K;
  const isBetterContact = goal === "better_contact";
  const targetH = isBetterContact ? baseH * 2 : baseH * 0.5;
  const sampleProp = sampleProposalConductance(snapshot, analytical);
  const matchesSample =
    sampleProp.fromSample && Math.abs(sampleProp.value - targetH) <= 1e-6;

  const userText = isBetterContact ? "Goal: Better thermal contact" : "Goal: Less heat loss";
  const replyText = isBetterContact
    ? `Better contact means higher conductance (${formatNumber(baseH, 6)} → ${formatNumber(targetH, 6)} ${CONDUCTANCE_UNIT}), cutting joint resistance in half. With fixed face temperatures, heat rate will increase.`
    : `Less heat loss means lower conductance (${formatNumber(baseH, 6)} → ${formatNumber(targetH, 6)} ${CONDUCTANCE_UNIT}), doubling joint resistance and reducing heat transfer across the wall.`;

  const draft = {
    targetId: analytical.contact.id,
    targetName: analytical.contact.name,
    current_h: baseH,
    proposed_h: targetH,
    origin: matchesSample ? "sample" : "demo_alternative",
    sampleProposalId: matchesSample ? sampleProp.proposalId : null,
    baseRevision: sampleProp.baseRevision,
  };

  const needsCoverage =
    analytical.uncoveredObjs.length > 0 &&
    demoState.topEdgeAssumption !== "assumed_insulated";

  const clearedTransition = buildComparisonClearedTransition(demoState);
  return {
    ...demoState,
    editing: false,
    editError: null,
    currentQuestion: isBetterContact
      ? "Improve the joint (better thermal contact)"
      : "Improve the joint (less heat loss)",
    pendingProposal: draft,
    demoApplied: null,
    comparison: null,
    phase: needsCoverage ? "coverage" : "review",
    topEdgeAssumption: needsCoverage ? "pending" : demoState.topEdgeAssumption,
    messages: [
      ...demoState.messages,
      makeMessage("user", userText),
      ...(clearedTransition ? [makeMessage("notice", clearedTransition.notice)] : []),
      makeMessage("assistant", replyText),
    ],
    activity: [
      ...demoState.activity,
      ...(clearedTransition ? [makeActivity("System", clearedTransition.activity)] : []),
      makeActivity(
        "You",
        `Clarified goal (${isBetterContact ? "better contact" : "less heat loss"}) → preview ${formatNumber(targetH, 6)} ${CONDUCTANCE_UNIT}.`,
      ),
    ],
  };
}

export function updateDraftConductance(demoState, rawValue) {
  if (!demoState || !demoState.pendingProposal || !demoState.analytical) return demoState;
  const baseH = demoState.analytical.baseline_h_W_m2K;
  const check = validateConductanceInput(rawValue, baseH, demoState.analytical);
  if (!check.ok) {
    return {
      ...demoState,
      editing: true,
      editError: check.error,
    };
  }
  const previewCalc = compute1DConduction(demoState.analytical, check.value);
  if (!previewCalc) {
    return {
      ...demoState,
      editing: true,
      editError: `Conductance ${rawValue} ${CONDUCTANCE_UNIT} cannot be evaluated cleanly in the 1D analytical model.`,
    };
  }
  const nextProp = {
    ...demoState.pendingProposal,
    proposed_h: check.value,
    origin: "demo_alternative",
  };
  const dir = check.value > baseH ? "rise" : "fall";
  return {
    ...demoState,
    editing: false,
    editError: null,
    pendingProposal: nextProp,
    messages: [
      ...demoState.messages,
      makeMessage(
        "assistant",
        `Demo preview updated to ${formatNumber(check.value, 6)} ${CONDUCTANCE_UNIT}. Joint resistance changes to ${previewCalc.R_joint_K_W.toFixed(3)} K/W; heat rate would ${dir}. Source study remains unchanged.`,
      ),
    ],
    activity: [
      ...demoState.activity,
      makeActivity(
        "You",
        `Modified demo proposal preview to ${formatNumber(check.value, 6)} ${CONDUCTANCE_UNIT}.`,
      ),
    ],
  };
}

export function applyDemoProposal(demoState) {
  if (!demoState || demoState.phase !== "review" || !demoState.pendingProposal) {
    return demoState;
  }
  const prop = demoState.pendingProposal;
  return {
    ...demoState,
    phase: "applied",
    editing: false,
    editError: null,
    pendingProposal: null,
    comparison: null,
    demoApplied: {
      targetId: prop.targetId,
      targetName: prop.targetName,
      baseline_h: prop.current_h,
      applied_h: prop.proposed_h,
      origin: prop.origin,
      topEdgeAssumed: demoState.topEdgeAssumption === "assumed_insulated",
    },
    messages: [
      ...demoState.messages,
      makeMessage(
        "notice",
        `Simulated demo choice applied: ${prop.targetName} = ${formatNumber(prop.proposed_h, 6)} ${CONDUCTANCE_UNIT} (comparison case only; source baseline unchanged).`,
      ),
    ],
    activity: [
      ...demoState.activity,
      makeActivity(
        "You",
        `Applied ${formatNumber(prop.proposed_h, 6)} ${CONDUCTANCE_UNIT} in simulated comparison case (source study unchanged).`,
      ),
    ],
  };
}

export function declineDemoProposal(demoState) {
  if (!demoState) return demoState;
  const hText = demoState.pendingProposal
    ? `${formatNumber(demoState.pendingProposal.proposed_h, 6)} ${CONDUCTANCE_UNIT}`
    : "proposal";
  return {
    ...demoState,
    phase: "declined",
    editing: false,
    editError: null,
    pendingProposal: null,
    demoApplied: null,
    comparison: null,
    messages: [
      ...demoState.messages,
      makeMessage(
        "notice",
        `Declined in demo (${hText}). Original study and baseline remain unchanged.`,
      ),
    ],
    activity: [
      ...demoState.activity,
      makeActivity("You", `Declined demo preview (${hText}); source model unchanged.`),
    ],
  };
}

export function runDemoComparison(demoState) {
  if (!demoState || demoState.phase !== "applied" || !demoState.demoApplied || !demoState.analytical) {
    return demoState;
  }
  const before = compute1DConduction(demoState.analytical, demoState.demoApplied.baseline_h);
  const after = compute1DConduction(demoState.analytical, demoState.demoApplied.applied_h);
  if (!before || !after) return demoState;

  const pctQ = ((after.Q_W - before.Q_W) / before.Q_W) * 100;
  const dirWord = after.Q_W >= before.Q_W ? "increased" : "decreased";
  const revTag = demoState.sourceRevision != null ? revName(demoState.sourceRevision) : "baseline";
  const topNote = demoState.demoApplied.topEdgeAssumed
    ? " This 1D steady conduction formulation assumes zero flux along the unassigned top edge (analyst-confirmed demo assumption; real coverage remains implicit q = 0, not assigned insulation)."
    : "";

  const nextCalcSeq = Number(demoState.nextCalcSeq || 1);
  const evidence = buildCalculationEvidence({
    id: `calc-${nextCalcSeq}`,
    analytical: demoState.analytical,
    sourceRevision: demoState.sourceRevision,
    kind: "comparison",
    primary: after,
    baseline: before,
    topEdgeAssumed: demoState.demoApplied.topEdgeAssumed,
  });

  return {
    ...demoState,
    phase: "compared",
    nextCalcSeq: nextCalcSeq + 1,
    comparison: {
      before,
      after,
      pctHeatRate: pctQ,
      topEdgeAssumed: demoState.demoApplied.topEdgeAssumed,
      sourceRevision: demoState.sourceRevision,
      evidence,
    },
    messages: [
      ...demoState.messages,
      makeMessage(
        "assistant",
        `Analytical 1D steady conduction comparison complete (vs. source baseline ${revTag} at ${formatNumber(before.h_W_m2K, 6)} ${CONDUCTANCE_UNIT}): heat rate ${dirWord} from ${before.Q_W.toFixed(2)} W to ${after.Q_W.toFixed(2)} W (${pctQ >= 0 ? "+" : ""}${pctQ.toFixed(1)}%), and joint temperature drop moved from ${before.dT_joint_K.toFixed(2)} K to ${after.dT_joint_K.toFixed(2)} K.${topNote}`,
        { showMethodLink: true, calculation: evidence },
      ),
    ],
    activity: [
      ...demoState.activity,
      makeActivity(
        "You",
        `Ran analytical 1D comparison (${formatNumber(before.h_W_m2K, 6)} → ${formatNumber(after.h_W_m2K, 6)} ${CONDUCTANCE_UNIT}: ${before.Q_W.toFixed(2)} W → ${after.Q_W.toFixed(2)} W; no FEM solver dispatched).`,
      ),
    ],
  };
}

export function undoDemoChange(demoState) {
  if (!demoState || !demoState.demoApplied) return demoState;
  const baseH = demoState.demoApplied.baseline_h;
  return {
    ...demoState,
    phase: "ready",
    editing: false,
    editError: null,
    demoApplied: null,
    comparison: null,
    messages: [
      ...demoState.messages,
      makeMessage(
        "notice",
        `Undid demo comparison case. Comparison cleared; baseline remains at ${formatNumber(baseH, 6)} ${CONDUCTANCE_UNIT}.`,
      ),
    ],
    activity: [
      ...demoState.activity,
      makeActivity("You", "Undid simulated demo comparison change."),
    ],
  };
}

export function resolveTopEdgeCoverage(demoState, snapshot, assumeInsulated) {
  if (!demoState || !demoState.analytical) return demoState;
  if (assumeInsulated) {
    const sampleProp = sampleProposalConductance(snapshot, demoState.analytical);
    const prop = demoState.pendingProposal || {
      targetId: demoState.analytical.contact.id,
      targetName: demoState.analytical.contact.name,
      current_h: demoState.analytical.baseline_h_W_m2K,
      proposed_h: sampleProp.value,
      origin: sampleProp.fromSample ? "sample" : "demo_alternative",
      sampleProposalId: sampleProp.proposalId,
      baseRevision: sampleProp.baseRevision,
    };
    return {
      ...demoState,
      topEdgeAssumption: "assumed_insulated",
      phase: "review",
      pendingProposal: prop,
      messages: [
        ...demoState.messages,
        makeMessage(
          "notice",
          "Demo assumption recorded: treating unassigned top edge as insulated for this 1D comparison only. Real model coverage remains 1 uncovered edge (2 segments).",
        ),
        makeMessage(
          "assistant",
          `Proceeding with that explicit demo assumption. Here is the conductance preview for ${prop.targetName} (${formatNumber(prop.current_h, 6)} → ${formatNumber(prop.proposed_h, 6)} ${CONDUCTANCE_UNIT}).`,
        ),
      ],
      activity: [
        ...demoState.activity,
        makeActivity(
          "You",
          "Assumed top-edge insulation for this demo comparison only (real boundary coverage unchanged).",
        ),
      ],
    };
  }

  return {
    ...demoState,
    topEdgeAssumption: "unresolved",
    phase: "coverage_stopped",
    pendingProposal: null,
    demoApplied: null,
    comparison: null,
    messages: [
      ...demoState.messages,
      makeMessage(
        "notice",
        "Left top edge unresolved. Guided conductance comparison stopped; source coverage warning remains active.",
      ),
    ],
    activity: [
      ...demoState.activity,
      makeActivity(
        "You",
        "Left unassigned top edge unresolved and stopped this guided comparison.",
      ),
    ],
  };
}

export function formatAnalyticalUnitsNote() {
  return normalizeUnits(
    "Analytical · 1D steady conduction (uniform properties, fixed face temperatures, zero flux on horizontal edges). No FEM solver dispatched.",
  );
}
