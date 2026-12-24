/**
 * DOM rendering for Header, 5-stage Stepper, Model Explorer, Object Inspector,
 * Collapsible Evidence Panel (with 1D analytical temperature profile),
 * Unified Study Assistant / Read-only Study Review pane, Persistent Composer Dock,
 * Footer, and Modals.
 * All backend strings and user messages are HTML-escaped via `esc()`.
 */

import {
  SCRIPTED_EXAMPLES,
  compute1DConduction,
  extractAnalyticalModel,
  formatAnalyticalUnitsNote,
  isDemoEligible,
} from "./assistant_demo.js";
import { containsMathMarkup, renderSafeMarkdown } from "./markdown.js";
import {
  extractObjectiveText,
  formatInspectorField,
  formatMeasure,
  formatNumber,
  formatTemp,
  normalizeUnits,
  executionPathInfo,
  resolveLiveCalculation,
  shortBuildId,
} from "./state.js";
import { connectionsHtml, connectionsKey, constructionStagesHtml, diagnosticsHtml } from "./connections.js";
import { responseViewHtml } from "./response_view.js";
import {
  buildImportStartCardHtml,
  buildInspectionCardsHtml,
  importExamples,
  isImportSource,
  isLiveSource,
  sharingPillHtml,
  sharingState,
} from "./sharing.js";
import { esc } from "./viewport.js";
import { revName } from "./rev.js";

const LIVE_EXAMPLES_REF = [
  "Explain the baseline wall in a table.",
  "Estimate the impact on heat transfer if the HotSlab was twice as thick.",
  "Can you independently verify your estimate of 250 W using the engineering calculation tools available to you? Explain your verification method and identify any limitations in its applicability.",
  "What connects these parts?",
  "Would increasing the joint conductance from 1,000 to 2,000 W/(m²·K) reduce heat loss through this wall?",
  "What about 1,500 instead?",
  "Compare h = 500 W/(m²·K).",
  "Improve the joint.",
  "Apply it and run the solver.",
];

const LIVE_EXAMPLES_ASYM = [
  "How much heat crosses this wall, and what assumption matters?",
  "What connects these parts?",
  "Would increasing the joint conductance from 600 to 1,200 W/(m²·K) reduce heat loss through this wall?",
  "Improve the joint.",
  "Apply it and run the solver.",
];

function liveExamplesForSnapshot(snapshot) {
  return snapshot?.meta?.source?.sample_key === "wall_asymmetric"
    ? LIVE_EXAMPLES_ASYM
    : LIVE_EXAMPLES_REF;
}

function formatUsd(val, { approximate = false } = {}) {
  if (typeof val !== "number" || !Number.isFinite(val)) return "Unknown";
  const prefix = approximate ? "≈ " : "";
  if (val === 0) return `${prefix}$0.00`;
  if (Math.abs(val) < 0.01) return `${prefix}$${val.toFixed(4)}`;
  return `${prefix}$${val.toFixed(4)}`;
}

function formatDurationMs(ms) {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${ms.toFixed(1)} ms`;
}

function formatCompactQuestionSummary(trace) {
  if (!trace || !trace.counts || !trace.limits) return "";
  const c = trace.counts;
  const lim = trace.limits;
  const sum = trace.summary || {};
  if (trace.termination === "stopped_client_abort" && c.provider_calls === 0) {
    const parts = ["Stopped before final server diagnostics"];
    if (typeof sum.question_elapsed_ms === "number") {
      parts.push(`${formatDurationMs(sum.question_elapsed_ms)} elapsed`);
    }
    parts.push("cost unknown");
    return parts.join(" · ");
  }
  const parts = [
    `${c.provider_calls}/${lim.max_provider_calls} model call${c.provider_calls === 1 ? "" : "s"}`,
    `${c.tool_attempts}/${lim.max_tool_calls} tool attempt${c.tool_attempts === 1 ? "" : "s"}`,
  ];
  if (c.tool_rejected > 0) parts.push(`${c.tool_rejected} rejected`);
  if (c.tool_skipped > 0) parts.push(`${c.tool_skipped} skipped`);
  if (typeof sum.provider_time_ms === "number") {
    parts.push(`${formatDurationMs(sum.provider_time_ms)} provider time`);
  }
  if (sum.cost_complete && typeof sum.cost_usd === "number") {
    parts.push(formatUsd(sum.cost_usd, { approximate: Boolean(sum.cost_approximate) }));
  } else if (sum.cost_known_calls > 0 && typeof sum.cost_usd === "number") {
    parts.push(
      `${formatUsd(sum.cost_usd, { approximate: true })} (${sum.cost_known_calls}/${c.provider_calls} calls; partial)`,
    );
  } else if (c.provider_calls > 0) {
    parts.push("cost unknown");
  }
  return parts.join(" · ");
}

const GROUP_ORDER = [
  "Parts",
  "Interfaces",
  "Loads & conditions",
  "Uncovered exteriors",
  "Named regions",
  "Materials",
  "Setup",
  "Results",
];

const TECHNICAL_FIELD_LABELS = new Set([
  "Selection",
  "Selections",
  "Resolution",
  "Resolution status",
  "Rule",
  "Used by",
]);

let _renderingTree = false;
let _lastInspectorId = null;
let _lastFeedRenderKey = "";
let _lastScrolledFeedVersion = -1;

/**
 * Return true while `dom.tree` is being rebuilt so async browser toggle events
 * cannot trigger feedback loops or overwrite user collapse state.
 */
export function isTreeRendering() {
  return _renderingTree;
}

/**
 * Reset cached UI tracking keys (e.g., on sample switch or full reload).
 */
export function resetPanelRenderCache() {
  _lastInspectorId = null;
  _lastFeedRenderKey = "";
  _lastScrolledFeedVersion = -1;
}

function plural(n, singular, pluralWord = `${singular}s`) {
  return `${n} ${n === 1 ? singular : pluralWord}`;
}

function statusPill(status) {
  switch (status) {
    case "implicit_zero_flux":
      return '<span class="pill pill-implicit" title="No explicit BC assigned; solver assumes implicit zero-flux">implicit q = 0</span>';
    case "suppressed":
      return '<span class="pill pill-unavail" title="Suppressed; not applied to the model">suppressed</span>';
    case "stale":
      return '<span class="pill pill-warn">stale</span>';
    case "empty":
      return '<span class="pill pill-warn">empty</span>';
    case "not_evaluated":
      return '<span class="pill pill-unavail">not evaluated</span>';
    case "unavailable":
      return '<span class="pill pill-unavail">unavailable</span>';
    case "resolved":
      return '<span class="pill pill-resolved">resolved</span>';
    default:
      return status
        ? `<span class="pill pill-unavail">${esc(status)}</span>`
        : "";
  }
}

export function renderHeader(dom, state) {
  const { samples, selectedSample, snapshot, tempUnit, demo, assistantMode, liveStatus, liveSession } = state;

  if (Array.isArray(samples) && samples.length > 0) {
    dom.sampleSelect.hidden = false;
    dom.sourceLabel.hidden = true;
    dom.sampleSelect.innerHTML = samples
      .map((s) => {
        const key = s.key || s.sample_key || "";
        const label = s.label || key;
        const sel = key === selectedSample ? "selected" : "";
        return `<option value="${esc(key)}" ${sel}>${esc(label)}</option>`;
      })
      .join("");
  } else {
    dom.sampleSelect.hidden = true;
    dom.sourceLabel.hidden = false;
    const label =
      snapshot?.meta?.source?.label ||
      snapshot?.meta?.model_name ||
      "Model snapshot";
    dom.sourceLabel.textContent = label;
    dom.sourceLabel.title = snapshot?.meta?.source?.path || label;
  }

  const rev = snapshot?.study?.revision;
  if (snapshot?.study?.present && rev != null) {
    dom.revisionBadge.hidden = false;
    dom.revisionBadge.textContent = revName(rev);
  } else {
    dom.revisionBadge.hidden = true;
    dom.revisionBadge.textContent = "";
  }

  const sampleEligible = isDemoEligible(snapshot);
  const imported = isImportSource(snapshot);
  const inLive = (sampleEligible || imported) && assistantMode === "live";
  const inDemo = sampleEligible && !inLive && Boolean(demo);
  if (dom.demoBadge && imported) {
    // 2C.1: compact source/sharing indicator, visible even with the Inspector closed.
    const st = sharingState(liveStatus, liveSession);
    dom.demoBadge.hidden = false;
    const live = executionPathInfo(liveStatus).live;
    dom.demoBadge.classList.toggle("live-badge", st.state === "shared" && live);
    dom.demoBadge.classList.toggle("fixture-badge", st.state === "shared" && !live);
    dom.demoBadge.classList.toggle("local-badge", st.state !== "shared");
    dom.demoBadge.textContent = st.label;
    dom.demoBadge.title = `${st.detail} Imported source; local inspection never sends anything.`;
  } else if (dom.demoBadge) {
    dom.demoBadge.classList.remove("local-badge");
    dom.demoBadge.hidden = !sampleEligible;
    const xp = executionPathInfo(liveStatus);
    dom.demoBadge.classList.toggle("live-badge", inLive && xp.live);
    dom.demoBadge.classList.toggle("fixture-badge", inLive && !xp.live);
    if (inLive) {
      dom.demoBadge.textContent = xp.live ? "Live · OpenRouter (read-only)" : `${xp.short} · read-only`;
      dom.demoBadge.title = xp.live
        ? "Read-only Live OpenRouter conversation — source model cannot be modified"
        : `${xp.label}. Replies are not live model evidence.`;
    } else if (inDemo) {
      dom.demoBadge.textContent = "Guided demo · no live AI";
      dom.demoBadge.title = "Scripted local walkthrough — no live AI model";
    }
  }
  if (dom.startOverBtn) {
    dom.startOverBtn.hidden = !sampleEligible;
    dom.startOverBtn.title = inLive
      ? "Clear this live conversation and withdraw consent without altering the loaded model"
      : "Reset the guided conversation without altering the loaded model";
  }
  if (dom.readonlyBadge) {
    dom.readonlyBadge.title = inLive
      ? "Live OpenRouter mode is strictly read-only; source files and studies are never modified"
      : inDemo
        ? "Source study files are never modified; demo choices stay in a temporary comparison case"
        : "Browser workbench inspects models and studies without modifying files";
  }

  if (dom.modeSwitch) {
    dom.modeSwitch.hidden = !(sampleEligible || imported);
    const demoBtn = dom.modeSwitch.querySelector('[data-assistant-mode="demo"]');
    const liveBtn = dom.modeSwitch.querySelector('[data-assistant-mode="live"]');
    if (demoBtn) {
      demoBtn.classList.toggle("sel", !inLive);
      demoBtn.setAttribute("aria-selected", String(!inLive));
      demoBtn.textContent = imported ? "Local review" : "Guided demo";
    }
    if (liveBtn) {
      liveBtn.classList.toggle("sel", inLive);
      liveBtn.setAttribute("aria-selected", String(inLive));
      const xpk = executionPathInfo(liveStatus).key;
      liveBtn.textContent = imported
        ? "Assistant"
        : xpk === "live_openrouter"
          ? "Live · OpenRouter"
          : xpk === "offline_fixture"
            ? "Live · Fixture"
            : `Live · ${executionPathInfo(liveStatus).short}`;
    }
  }

  dom.unitSelect.value = tempUnit;
}

export function renderStepper(dom, state) {
  const rawStages = state.snapshot?.study?.workflow?.stages || [];
  const baseTone = state.snapshot?.study?.workflow?.tone || "teal";
  if (!rawStages.length) {
    dom.steps.innerHTML = "";
    return;
  }

  const sampleEligible = isDemoEligible(state.snapshot);
  const inLive = sampleEligible && state.assistantMode === "live";
  const demo = inLive ? null : state.demo;
  const demoPhase = demo?.phase || null;
  const liveHasCalc = Boolean(inLive && state.liveSession?.activeCalcId);

  dom.steps.innerHTML = rawStages
    .map((stage, idx) => {
      const id = stage.id;
      let isComplete = stage.state === "complete";
      let isCurrent = stage.state === "current";
      let isAttention = Boolean(stage.attention);
      let tone = baseTone;
      let note = stage.note || stage.state;
      let demoTag = false;

      if (inLive) {
        if (id === "solve" && liveHasCalc) {
          isCurrent = false;
          isComplete = false;
          note = "Live: Analytical (no FEM)";
          demoTag = true;
        } else if (id === "evaluate" && liveHasCalc) {
          isCurrent = true;
          isComplete = false;
          tone = "teal";
          note = "Live: 1D estimate";
          demoTag = true;
        }
      }

      // Never mark FEM Solve or Evaluate complete from an analytical demo comparison.
      if (demo && demoPhase) {
        if (demoPhase === "coverage" || demoPhase === "coverage_stopped") {
          if (id === "inspect") {
            isCurrent = true;
            isComplete = false;
            isAttention = true;
            tone = "amber";
            note = demoPhase === "coverage_stopped" ? "Demo: Stopped" : "Demo: 1 open edge";
            demoTag = true;
          } else if (id === "review") {
            isCurrent = false;
          }
        } else if (id === "review") {
          if (demoPhase === "clarify") {
            isCurrent = true;
            isComplete = false;
            tone = "amber";
            note = "Demo: Clarify";
            demoTag = true;
          } else if (demoPhase === "review") {
            isCurrent = true;
            isComplete = false;
            tone = "amber";
            note =
              demo.pendingProposal?.origin === "demo_alternative"
                ? "Demo: Modified"
                : "Demo: Review";
            demoTag = true;
          } else if (demoPhase === "applied" || demoPhase === "compared") {
            isCurrent = false;
            note = "Demo: Applied";
            demoTag = true;
          } else if (demoPhase === "declined") {
            isCurrent = false;
            note = "Demo: Declined";
            demoTag = true;
          }
        } else if (id === "solve") {
          if (demoPhase === "applied") {
            isCurrent = true;
            isComplete = false;
            tone = "teal";
            note = "Demo: Compare ready";
            demoTag = true;
          } else if (demoPhase === "compared") {
            isCurrent = false;
            isComplete = false;
            note = "Demo: Analytical (no FEM)";
            demoTag = true;
          }
        } else if (id === "evaluate" && demoPhase === "compared") {
          isCurrent = true;
          isComplete = false;
          tone = "teal";
          note = "Demo: Analytical compare";
          demoTag = true;
        }
      }

      // Separate validation from coverage: Inspect with attention never shows a green checkmark.
      const clsParts = [];
      let dotText = String(idx + 1);
      if (isCurrent) {
        clsParts.push("current", `tone-${isAttention ? "amber" : tone}`);
        dotText = isAttention ? "!" : String(idx + 1);
      } else if (isAttention) {
        clsParts.push("attention");
        dotText = "!";
      } else if (isComplete) {
        clsParts.push("complete");
        dotText = "✓";
      }
      if (demoTag) clsParts.push("demo-step");

      return `<button type="button" class="${clsParts.join(" ")}" data-stage-index="${idx}">
        <span class="dot" aria-hidden="true">${dotText}</span>
        <div class="grow">
          <span class="step-title">${esc(stage.label)}</span>
          <small>${esc(note)}</small>
        </div>
      </button>`;
    })
    .join("");
}

export function renderViewTabsAndLayers(dom, state) {
  const modes = ["Model", "Mesh", "Temperature"];
  dom.views.innerHTML = modes
    .map(
      (m) =>
        `<button type="button" role="tab" aria-selected="${state.viewMode === m}" class="${state.viewMode === m ? "sel" : ""}" data-view-mode="${m}">${m}</button>`,
    )
    .join("");

  dom.filterSelect.value = state.selectionFilter;

  if (dom.focusBtn) {
    dom.focusBtn.classList.toggle("sel", Boolean(state.focusMode));
    dom.focusBtn.setAttribute("aria-pressed", String(Boolean(state.focusMode)));
  }

  dom.layersPopover.hidden = !state.layersOpen;
  dom.layersBtn.setAttribute("aria-expanded", String(state.layersOpen));

  if (state.layersOpen) {
    dom.layersPopover.innerHTML = `
      <h4>Color parts by</h4>
      <div class="seg">
        ${["Part", "Material", "None"]
          .map(
            (c) =>
              `<button type="button" class="${state.colorBy === c ? "sel" : ""}" data-color-by="${c}">${c}</button>`,
          )
          .join("")}
      </div>
      <h4>Overlays</h4>
      <label><input type="checkbox" data-layer-toggle="showLabels" ${state.showLabels ? "checked" : ""}> Part labels &amp; dimensions</label>
      <label><input type="checkbox" data-layer-toggle="showLoads" ${state.showLoads ? "checked" : ""}> Boundary indicators &amp; values</label>
      <label><input type="checkbox" data-layer-toggle="showContactMarkers" ${state.showContactMarkers ? "checked" : ""}> Always show contact sides</label>
      <label><input type="checkbox" data-layer-toggle="showGrid" ${state.showGrid ? "checked" : ""}> Dotted background grid</label>
    `;
  }
}

function itemMatchesQuery(obj, query) {
  if (!query) return true;
  const hay = [
    obj.name,
    obj.kind,
    obj.subtitle,
    obj.group,
    obj.id,
    obj.status,
    ...(obj.inspector || []).map((f) => `${f.label} ${f.value ?? ""} ${f.reason ?? ""}`),
  ]
    .join(" ")
    .toLowerCase();
  return hay.includes(query);
}

function itemBadgeHtml(obj, tempUnit) {
  if (obj.status === "implicit_zero_flux") {
    return '<span class="pill pill-implicit" title="Uncovered exterior · implicit q = 0">q = 0</span>';
  }
  if (obj.status === "suppressed") {
    return '<span class="pill pill-unavail">suppressed</span>';
  }
  if (obj.status === "stale" || obj.status === "empty") {
    return `<span class="pill pill-warn">${esc(obj.status)}</span>`;
  }
  if (obj.status === "unavailable") {
    return '<span class="pill pill-unavail">unavailable</span>';
  }
  if (
    obj.meta?.bc_kind === "FixedTemperature" &&
    typeof obj.meta?.temperature_K === "number"
  ) {
    return `<small class="item-sub">${esc(formatTemp(obj.meta.temperature_K, tempUnit))}</small>`;
  }
  return obj.subtitle
    ? `<small class="item-sub">${esc(normalizeUnits(obj.subtitle))}</small>`
    : "";
}

export function renderExplorer(dom, state) {
  const { snapshot, index } = state;
  if (!snapshot || !index) {
    dom.tree.innerHTML = "";
    dom.props.innerHTML = '<p class="sub">No model loaded.</p>';
    return;
  }

  const query = state.searchQuery.trim().toLowerCase();
  const knownGroups = new Set(GROUP_ORDER);
  const allGroups = [
    ...GROUP_ORDER,
    ...[...index.objectsByGroup.keys()].filter((g) => !knownGroups.has(g)),
  ];

  const html = allGroups
    .map((group) => {
      const items = (index.objectsByGroup.get(group) || []).filter((obj) =>
        itemMatchesQuery(obj, query),
      );
      if (!items.length) return "";

      const hasSelected = items.some((o) => o.id === state.selectedId);
      const isOpen =
        Boolean(query) || hasSelected || !state.closedGroups.has(group);
      const hasUncovered = items.some((o) => o.status === "implicit_zero_flux");
      const hasWarn = items.some(
        (o) => o.status === "stale" || o.status === "empty",
      );

      const groupWarn = hasWarn
        ? '<span class="pill pill-warn right">attention</span>'
        : hasUncovered
          ? '<span class="pill pill-implicit right" title="Uncovered exterior · implicit q = 0">q = 0</span>'
          : "";

      return `<details data-group="${esc(group)}" ${isOpen ? "open" : ""}>
        <summary>
          <span>${esc(group)}</span>
          <span class="group-count">· ${items.length}</span>
          ${groupWarn}
        </summary>
        ${items
          .map(
            (obj) => `<button type="button" data-object-id="${esc(obj.id)}" class="${obj.id === state.selectedId ? "sel" : ""}">
              <i class="sw" style="--s:${esc(obj.swatch_color || "#617f8c")}"></i>
              <span class="item-name" title="${esc(obj.name)}">${esc(obj.name)}</span>
              ${itemBadgeHtml(obj, state.tempUnit)}
            </button>`,
          )
          .join("")}
      </details>`;
    })
    .filter(Boolean)
    .join("");

  // Guard async `<details open>` toggle events so rebuilding the tree NEVER triggers re-render.
  _renderingTree = true;
  dom.tree.innerHTML =
    html || '<p style="padding:12px" class="sub">No matching objects.</p>';
  setTimeout(() => {
    _renderingTree = false;
  }, 0);

  renderInspector(dom, state);
}

function renderFieldRow(field, tempUnit) {
  const formatted = formatInspectorField(field, tempUnit);
  return `<div class="kv">
    <span>${esc(field.label)}</span>
    ${
      formatted.unavailable
        ? `<b class="unavail" title="${esc(field.reason || "Unavailable")}">${esc(formatted.text)}</b>`
        : `<b>${esc(formatted.text)}</b>`
    }
  </div>`;
}

export function renderInspector(dom, state) {
  const { index, selectedId, tempUnit, demo } = state;
  const obj = selectedId && index ? index.objectsById.get(selectedId) : null;
  const selectionChanged = selectedId !== _lastInspectorId;
  _lastInspectorId = selectedId;

  if (!obj) {
    dom.props.innerHTML =
      '<p class="sub">Select a part, interface, boundary condition, or region in the tree or viewport.</p>';
    if (selectionChanged) dom.inspector.scrollTop = 0;
    return;
  }

  const hasGeo =
    Boolean(obj.geometry_ref) &&
    Array.isArray(obj.geometry_ref.tags) &&
    obj.geometry_ref.tags.length > 0;

  const primaryFields = [];
  const techFields = [];
  for (const field of obj.inspector || []) {
    if (TECHNICAL_FIELD_LABELS.has(field.label)) {
      techFields.push(field);
    } else {
      primaryFields.push(field);
    }
  }

  const idKindLabel =
    obj.id_kind === "persistent_uid" ? "Persistent UID" : "Derived ID";

  const geoRows = obj.geometry_ref
    ? `<div class="kv">
        <span>Gmsh ref (${esc(shortBuildId(obj.geometry_ref.build_id))})</span>
        <b class="mono">${Number(obj.geometry_ref.dim)}D · tags [${(obj.geometry_ref.tags || []).map((t) => Number(t)).join(", ")}]</b>
      </div>`
    : "";

  const techFieldsHtml = techFields.map((f) => renderFieldRow(f, tempUnit)).join("");
  const primaryFieldsHtml = primaryFields.map((f) => renderFieldRow(f, tempUnit)).join("");
  const canAsk = Boolean(demo) || (state.assistantMode === "live" && isLiveSource(state.snapshot));
  const askButton = canAsk
    ? '<button type="button" class="p" data-action="ask-about">Ask about this</button>'
    : "";
  const locateCls = canAsk ? "" : "p";

  // Preserve inspector scroll on unrelated redraws; reset to top only when selectedId changes.
  const prevScroll = dom.inspector.scrollTop;
  dom.props.innerHTML = `
    <div class="insp-head">
      <div>
        <small>${esc(obj.kind)}</small>
        <h3>${esc(obj.name)}</h3>
      </div>
      ${statusPill(obj.status)}
    </div>
    <div class="insp-fields">${primaryFieldsHtml}</div>
    <div class="buttons">
      ${askButton}
      <button type="button" class="${locateCls}" data-action="locate" ${hasGeo ? "" : 'disabled title="This object has no spatial geometry tags"'}>Locate</button>
    </div>
    ${diagnosticsHtml(state.objectDetails?.[connectionsKey(state.snapshot?.meta?.snapshot_handle, obj.id)])}
    ${connectionsHtml(
      state.connections?.[connectionsKey(state.snapshot?.meta?.snapshot_handle, obj.id)],
      (id) => Boolean(index.objectsById.get(id)),
      constructionStagesHtml(
        state.snapshot?.inspection?.geometry_stages,
        obj.id,
        (id) => index.objectsById.get(id)?.name || id,
      ),
    )}
    <details class="tech-details">
      <summary>Technical details</summary>
      <div class="tech-body">
        ${techFieldsHtml}
        <div class="kv">
          <span>${esc(idKindLabel)}</span>
          <b class="mono" title="${esc(obj.id)}">${esc(obj.id.length > 22 ? `${obj.id.slice(0, 12)}…${obj.id.slice(-6)}` : obj.id)}</b>
        </div>
        ${geoRows}
        <div class="buttons" style="margin-top:8px">
          <button type="button" data-action="copy-id">Copy ID</button>
        </div>
      </div>
    </details>
  `;
  dom.inspector.scrollTop = selectionChanged ? 0 : prevScroll;
}

function summarizeGeometryForReadout(snapshot) {
  const surfaces = snapshot.geometry?.surfaces || [];
  const bbox = snapshot.geometry?.bbox_m || [0, 0, 0, 0];
  const dxMm = formatNumber((bbox[2] - bbox[0]) * 1000, 4);
  const dyMm = formatNumber((bbox[3] - bbox[1]) * 1000, 4);

  const meta = snapshot.meta || {};
  const depthText =
    meta.depth_m != null
      ? `${formatNumber(meta.depth_m * 1000, 4)} mm depth`
      : meta.analysis === "axisymmetric"
        ? "r–z section, full 360°"
        : "varied depth";

  const valid = surfaces.filter((s) => Array.isArray(s.bbox_m) && s.bbox_m.length === 4);
  let slabWidthsText = "";
  if (valid.length >= 2 && valid.length === surfaces.length) {
    const sorted = [...valid].sort((a, b) => a.bbox_m[0] - b.bbox_m[0]);
    const y0 = sorted[0].bbox_m[1];
    const y1 = sorted[0].bbox_m[3];
    const isRow = sorted.every((s, idx) => {
      const b = s.bbox_m;
      const sameY = Math.abs(b[1] - y0) <= 1e-5 && Math.abs(b[3] - y1) <= 1e-5;
      const touches = idx === 0 || Math.abs(sorted[idx - 1].bbox_m[2] - b[0]) <= 1e-4;
      return sameY && touches;
    });
    if (isRow) {
      const widths = sorted.map((s) => formatNumber((s.bbox_m[2] - s.bbox_m[0]) * 1000, 4));
      slabWidthsText = `${widths.join(" + ")} mm`;
    }
  }

  const dimsShort = slabWidthsText
    ? `${slabWidthsText} × ${dyMm} mm`
    : `${dxMm} × ${dyMm} mm`;

  const depthShort =
    meta.depth_m != null
      ? `${formatNumber(meta.depth_m * 1000, 4)} mm`
      : null;

  const wallGeometryText = slabWidthsText
    ? depthShort
      ? `${slabWidthsText} · ${dyMm} × ${depthShort}`
      : `${slabWidthsText} × ${dyMm} mm`
    : `${dxMm} × ${dyMm} mm · ${depthText}`;

  return { dxMm, dyMm, depthText, dimsShort, wallGeometryText };
}

/**
 * Render an inline SVG 1D physical-distance temperature profile for analytical comparison.
 */
export function renderComparisonChart(svgEl, analytical, comparison, tempUnit) {
  if (!svgEl || !analytical || !comparison) return;
  const w = Math.max(260, svgEl.clientWidth || 460);
  const h = Math.max(82, svgEl.clientHeight || 104);
  svgEl.setAttribute("viewBox", `0 0 ${w} ${h}`);

  const padL = tempUnit === "°C" ? 72 : 56;
  const padR = 14;
  const padT = 14;
  const padB = 22;
  const plotW = Math.max(80, w - padL - padR);
  const plotH = Math.max(36, h - padT - padB);

  const totalW = analytical.totalWidth_m;
  const tMin = Math.min(analytical.T_left_K, analytical.T_right_K);
  const tMax = Math.max(analytical.T_left_K, analytical.T_right_K);
  const tSpan = Math.max(tMax - tMin, 1e-6);

  const xOf = (xM) => padL + (xM / totalW) * plotW;
  const yOf = (tK) => padT + ((tMax - tK) / tSpan) * plotH;
  const xJoint = xOf(analytical.leftPart.width_m);

  const parts = [];
  // Horizontal reference lines for T_hot and T_cold
  for (const tVal of [tMax, tMin]) {
    const yy = yOf(tVal);
    parts.push(
      `<line x1="${padL}" y1="${yy.toFixed(1)}" x2="${(padL + plotW).toFixed(1)}" y2="${yy.toFixed(1)}" stroke="#dce6ec" stroke-width="1" />`,
    );
    parts.push(
      `<text x="${padL - 6}" y="${(yy + 3.5).toFixed(1)}" text-anchor="end" font-size="11" fill="#4b6375">${esc(formatTemp(tVal, tempUnit))}</text>`,
    );
  }

  // Vertical joint line + x-axis labels (physical mm)
  parts.push(
    `<line x1="${xJoint.toFixed(1)}" y1="${padT - 4}" x2="${xJoint.toFixed(1)}" y2="${(padT + plotH + 3).toFixed(1)}" stroke="#99b0be" stroke-width="1" stroke-dasharray="3 3" />`,
  );
  const axisY = h - 5;
  parts.push(
    `<text x="${padL}" y="${axisY}" text-anchor="start" font-size="11" fill="#4b6375">0 mm</text>`,
  );
  parts.push(
    `<text x="${xJoint.toFixed(1)}" y="${axisY}" text-anchor="middle" font-size="11" fill="#4b6375">Joint · ${esc(formatNumber(analytical.leftPart.width_m * 1000, 4))} mm</text>`,
  );
  parts.push(
    `<text x="${(padL + plotW).toFixed(1)}" y="${axisY}" text-anchor="end" font-size="11" fill="#4b6375">${esc(formatNumber(totalW * 1000, 4))} mm</text>`,
  );

  const drawCurve = (res, isBefore) => {
    const xs = res.profile_x_m.map(xOf);
    const ys = res.profile_T_K.map(yOf);
    const colors = isBefore
      ? ["#7b90a0", "#7b90a0", "#7b90a0"]
      : ["#cf6340", "#c27808", "#227aad"];
    const sw = isBefore ? 2 : 3;
    const dash = isBefore ? ' stroke-dasharray="5 4"' : "";
    for (let i = 0; i < 3; i++) {
      parts.push(
        `<line x1="${xs[i].toFixed(1)}" y1="${ys[i].toFixed(1)}" x2="${xs[i + 1].toFixed(1)}" y2="${ys[i + 1].toFixed(1)}" stroke="${colors[i]}" stroke-width="${sw}"${dash} stroke-linecap="round" />`,
      );
    }
    if (!isBefore) {
      parts.push(
        `<circle cx="${xs[1].toFixed(1)}" cy="${ys[1].toFixed(1)}" r="3.6" fill="#c27808" stroke="#ffffff" stroke-width="1.5" />`,
      );
      parts.push(
        `<circle cx="${xs[2].toFixed(1)}" cy="${ys[2].toFixed(1)}" r="3.6" fill="#c27808" stroke="#ffffff" stroke-width="1.5" />`,
      );
    }
  };

  drawCurve(comparison.before, true);
  drawCurve(comparison.after, false);

  parts.push(
    `<text x="${(padL + plotW).toFixed(1)}" y="${padT + 1}" text-anchor="end" font-size="10.5" fill="#50687a">Dashed: baseline · Solid: comparison</text>`,
  );

  svgEl.innerHTML = parts.join("");
}

export function renderReadout(dom, state) {
  const {
    snapshot,
    index,
    selectedId,
    tempUnit,
    demo,
    assistantMode,
    liveSession,
    evidenceCollapsed,
  } = state;
  if (!snapshot) {
    dom.readout.innerHTML = "";
    return;
  }

  const meta = snapshot.meta || {};
  const counts = meta.counts || {};
  const runsCount = (snapshot.study?.runs || []).length;
  const geom = summarizeGeometryForReadout(snapshot);
  const sampleEligible = isDemoEligible(snapshot);
  const inLive = sampleEligible && assistantMode === "live";
  const activeLiveEv = inLive
    ? resolveLiveCalculation(liveSession, liveSession?.activeCalcId)
    : null;
  const analytical = inLive
    ? extractAnalyticalModel(snapshot)
    : demo
      ? demo.analytical || extractAnalyticalModel(snapshot)
      : null;
  const comparison = !inLive ? demo?.comparison || null : null;

  const uncovCount = Number(counts.uncovered_exteriors ?? 0);
  const uncovGroups = Number(counts.uncovered_edge_groups ?? 0);
  const bcsCount = Number(counts.bcs ?? 0);
  const coverageText =
    uncovCount > 0
      ? uncovGroups > 0
        ? `⚠ ${plural(uncovGroups, "uncovered edge")} (${plural(uncovCount, "segment")})`
        : `⚠ ${plural(uncovCount, "uncovered exterior")}`
      : `${plural(bcsCount, "explicit BC")} · 0 uncovered`;

  const selectedObj =
    selectedId && index ? index.objectsById.get(selectedId) : null;
  let selectionChip = '<span class="sub">No selection</span>';
  if (selectedObj) {
    const measureField = (selectedObj.inspector || []).find((f) =>
      /area|dimensions|conductance|temperature|thickness/i.test(f.label),
    );
    const measureText = measureField
      ? formatInspectorField(measureField, tempUnit).text
      : "";
    selectionChip = `
      <span class="sub">Selected:</span>
      <b>${esc(selectedObj.name)}</b>
      <span class="sub">(${esc(selectedObj.kind)})</span>
      ${measureText && !measureField?.unavailable ? `<span class="sub">· ${esc(measureText)}</span>` : ""}
    `;
  }

  const methodBtn =
    activeLiveEv || analytical
      ? '<button type="button" class="link" data-action="open-method">Method ↗</button>'
      : "";
  const chevron = evidenceCollapsed ? "⌃" : "⌄";
  const headerTitle =
    inLive && activeLiveEv
      ? activeLiveEv.executedCase ||
        (activeLiveEv.kind === "comparison"
          ? "Baseline & Hypothetical · 1D steady estimate · No FEM solve"
          : "Baseline · 1D steady estimate · No FEM solve")
      : comparison
        ? "Before & after · Analytical 1D steady conduction (demo)"
        : !inLive && demo && demo.phase === "applied"
          ? "Simulated demo case ready · Comparison not yet run"
          : analytical
            ? `${meta.model_name || "Wall"} · Baseline geometry & analytical check`
            : meta.model_name || "Model summary";

  let bodyHtml = "";
  let liveChartPair = null;
  if (!evidenceCollapsed) {
    if (inLive && activeLiveEv && activeLiveEv.kind === "comparison" && activeLiveEv.baseline) {
      const b = activeLiveEv.baseline;
      const a = activeLiveEv.primary;
      const pct = Number(activeLiveEv.pctHeatRate || 0);
      const sign = pct >= 0 ? "+" : "";
      const revTag =
        activeLiveEv.sourceRevision != null ? revName(activeLiveEv.sourceRevision) : "baseline";
      const assumeNote = activeLiveEv.assumptions?.hasUnassignedEdge
        ? '<span class="pill pill-implicit">Assumes zero flux on unassigned top edge (implicit q = 0; not assigned insulation)</span>'
        : "";
      const basisSub = activeLiveEv.assistantBasisNote
        ? `<div class="calc-note" style="margin-top:4px"><b>Assistant-stated applicability:</b> ${esc(activeLiveEv.assistantBasisNote)}</div>`
        : "";
      liveChartPair = {
        model: {
          totalWidth_m:
            activeLiveEv.inputs.leftPart.width_m + activeLiveEv.inputs.rightPart.width_m,
          T_left_K: activeLiveEv.inputs.T_left_K,
          T_right_K: activeLiveEv.inputs.T_right_K,
          leftPart: activeLiveEv.inputs.leftPart,
        },
        comp: { before: b, after: a },
      };
      bodyHtml = `
        <div class="ev-body">
          <div class="m">
            <div class="m-cell">
              <small>Heat rate (Joint trial)</small>
              <b><span class="val-unit">${esc(a.Q_W.toFixed(2))} W</span></b>
              <small class="delta-sub">Baseline (${esc(revTag)}): ${esc(b.Q_W.toFixed(2))} W (${esc(`${sign}${pct.toFixed(1)}%`)})</small>
            </div>
            <div class="m-cell">
              <small>Joint temperature drop</small>
              <b><span class="val-unit">${esc(a.dT_joint_K.toFixed(2))} K</span></b>
              <small class="delta-sub">Baseline (${esc(revTag)}): ${esc(b.dT_joint_K.toFixed(2))} K</small>
            </div>
            <div class="m-cell">
              <small>Joint R / Total R</small>
              <b><span class="val-unit">${esc(a.R_joint_K_W.toFixed(3))}</span> <span class="val-unit sub-val">/ ${esc(a.R_total_K_W.toFixed(3))} K/W</span></b>
              <small class="delta-sub">Baseline: ${esc(b.R_joint_K_W.toFixed(3))} / ${esc(b.R_total_K_W.toFixed(3))} K/W</small>
            </div>
          </div>
          <svg id="ev-chart" class="ev-chart" aria-label="Analytical temperature profile versus physical distance"></svg>
          ${basisSub}
          <div class="sel-measure-bar">
            <span class="pill pill-demo">1D steady estimate · No FEM solve</span>
            ${assumeNote}
            <span class="sub right">h: ${esc(formatNumber(b.h_W_m2K, 6))} → ${esc(formatNumber(a.h_W_m2K, 6))} W/(m²·K)</span>
          </div>
        </div>
      `;
    } else if (inLive && activeLiveEv) {
      const a = activeLiveEv.primary;
      const revTag =
        activeLiveEv.sourceRevision != null ? revName(activeLiveEv.sourceRevision) : "baseline";
      const assumeNote = activeLiveEv.assumptions?.hasUnassignedEdge
        ? '<span class="pill pill-implicit">Assumes zero flux on unassigned top edge (implicit q = 0; not assigned insulation)</span>'
        : "";
      bodyHtml = `
        <div class="ev-body">
          <div class="m">
            <div class="m-cell">
              <small>Heat rate (Baseline ${esc(revTag)})</small>
              <b><span class="val-unit">${esc(a.Q_W.toFixed(2))} W</span></b>
            </div>
            <div class="m-cell">
              <small>Joint temperature drop</small>
              <b><span class="val-unit">${esc(a.dT_joint_K.toFixed(2))} K</span></b>
            </div>
            <div class="m-cell">
              <small>Joint R / Total R</small>
              <b><span class="val-unit">${esc(a.R_joint_K_W.toFixed(3))}</span> <span class="val-unit sub-val">/ ${esc(a.R_total_K_W.toFixed(3))} K/W</span></b>
            </div>
          </div>
          <div class="sel-measure-bar">
            <span class="pill pill-demo">1D steady estimate · No FEM solve</span>
            ${assumeNote}
            <span class="sub right">Baseline h = ${esc(formatNumber(a.h_W_m2K, 6))} W/(m²·K)</span>
          </div>
        </div>
      `;
    } else if (comparison && analytical) {
      const b = comparison.before;
      const a = comparison.after;
      const pct = comparison.pctHeatRate;
      const sign = pct >= 0 ? "+" : "";
      const assumeNote = comparison.topEdgeAssumed
        ? '<span class="pill pill-implicit">1D steady formulation assumes zero flux on unassigned top edge (implicit q = 0; not assigned insulation)</span>'
        : "";
      const revTag = comparison.sourceRevision != null ? revName(comparison.sourceRevision) : "baseline";
      bodyHtml = `
        <div class="ev-body">
          <div class="m">
            <div class="m-cell">
              <small>Heat rate</small>
              <b><span class="val-unit">${esc(a.Q_W.toFixed(2))} W</span></b>
              <small class="delta-sub">Baseline (${esc(revTag)}): ${esc(b.Q_W.toFixed(2))} W (${esc(`${sign}${pct.toFixed(1)}%`)})</small>
            </div>
            <div class="m-cell">
              <small>Joint drop ΔT</small>
              <b><span class="val-unit">${esc(a.dT_joint_K.toFixed(2))} K</span></b>
              <small class="delta-sub">Baseline (${esc(revTag)}): ${esc(b.dT_joint_K.toFixed(2))} K</small>
            </div>
            <div class="m-cell">
              <small>Total resistance</small>
              <b><span class="val-unit">${esc(a.R_total_K_W.toFixed(3))} K/W</span></b>
              <small class="delta-sub">Baseline (${esc(revTag)}): ${esc(b.R_total_K_W.toFixed(3))} K/W</small>
            </div>
          </div>
          <svg id="ev-chart" class="ev-chart" aria-label="Analytical temperature profile versus physical distance"></svg>
          <div class="sel-measure-bar">
            <span class="pill pill-demo">Analytical · 1D steady conduction · no FEM solve</span>
            ${assumeNote}
            <span class="sub right">${esc(formatNumber(b.h_W_m2K, 6))} → ${esc(formatNumber(a.h_W_m2K, 6))} W/(m²·K)</span>
          </div>
        </div>
      `;
    } else if (analytical) {
      const baseCalc = compute1DConduction(analytical, analytical.baseline_h_W_m2K);
      const uncovAssumptionLine =
        uncovCount > 0
          ? '<small class="delta-sub warn-note">Assumes zero flux on unassigned top edge (1D steady formulation; implicit q = 0, not assigned insulation)</small>'
          : "";
      bodyHtml = `
        <div class="ev-body">
          <div class="m">
            <div class="m-cell">
              <small>Wall geometry</small>
              <b>${esc(geom.wallGeometryText)}</b>
            </div>
            <div class="m-cell ${uncovCount > 0 ? "warn" : ""}">
              <small>Boundary coverage</small>
              <b>${esc(coverageText)}</b>
            </div>
            <div class="m-cell">
              <small>Baseline analytical · 1D</small>
              <b><span class="val-unit">${esc(baseCalc.Q_W.toFixed(2))} W</span> <span class="val-unit sub-val">· ΔT ${esc(baseCalc.dT_joint_K.toFixed(2))} K</span></b>
              ${uncovAssumptionLine}
            </div>
          </div>
          <div class="sel-measure-bar">
            ${selectionChip}
            <span class="sub right">${runsCount ? `${plural(runsCount, "FEM run")} recorded` : "No FEM solve yet"}</span>
          </div>
        </div>
      `;
    } else {
      const basisLabel = `${meta.analysis || "planar"} · ${meta.solution_kind || "steady"}`;
      bodyHtml = `
        <div class="ev-body">
          <div class="m">
            <div class="m-cell">
              <small>Dimensions</small>
              <b>${esc(geom.dimsShort)}</b>
            </div>
            <div class="m-cell">
              <small>Depth / Basis</small>
              <b>${esc(geom.depthText)} · ${esc(basisLabel)}</b>
            </div>
            <div class="m-cell ${uncovCount > 0 ? "warn" : ""}">
              <small>Boundary coverage</small>
              <b>${esc(coverageText)}</b>
            </div>
          </div>
          <div class="sel-measure-bar">
            ${selectionChip}
            <span class="sub right">${runsCount ? `${plural(runsCount, "FEM run")} recorded` : "No FEM solve yet"}</span>
          </div>
        </div>
      `;
    }
  }

  const sourceQBtn =
    inLive && activeLiveEv?.sourceQuestionId
      ? `<button type="button" class="link" data-action="open-question-activity" data-request-id="${esc(activeLiveEv.sourceQuestionId)}">Source Q${Number(activeLiveEv.sourceQuestionOrder || 1)} ↗</button>`
      : "";
  dom.readout.innerHTML = `
    <div class="row ev-head">
      <b class="ev-title">${esc(headerTitle)}</b>
      <div class="ev-actions right row">
        ${sourceQBtn}
        ${methodBtn}
        <button type="button" class="link" data-action="open-hood">Model counts</button>
        <button type="button" class="plain ev-toggle" data-action="toggle-evidence" aria-expanded="${!evidenceCollapsed}" title="${evidenceCollapsed ? "Expand evidence panel" : "Collapse evidence panel"}">${chevron}</button>
      </div>
    </div>
    ${bodyHtml}
  `;

  if (!evidenceCollapsed && liveChartPair) {
    const chartEl = dom.readout.querySelector("#ev-chart");
    renderComparisonChart(chartEl, liveChartPair.model, liveChartPair.comp, tempUnit);
  } else if (!evidenceCollapsed && comparison && analytical) {
    const chartEl = dom.readout.querySelector("#ev-chart");
    renderComparisonChart(chartEl, analytical, comparison, tempUnit);
  }
}

function buildReadOnlyProposalCardHtml(openProposal, wf, index) {
  const t = (openProposal.targets && openProposal.targets[0]) || {};
  const targetId = t.object_id || "";
  const targetName = t.contact || t.load || t.part || t.selection || "target";
  const highlightTags = Array.isArray(t.highlight?.tags)
    ? t.highlight.tags.join(",")
    : "";
  const highlightDim = t.highlight?.dim ?? "";

  if (t.current_W_m2K != null && t.proposed_W_m2K != null) {
    const ratio = t.proposed_W_m2K / t.current_W_m2K;
    const verb =
      Math.abs(ratio - 2) < 1e-6
        ? "doubles conductance"
        : Math.abs(ratio - 0.5) < 1e-6
          ? "halves conductance"
          : t.proposed_W_m2K > t.current_W_m2K
            ? "increases conductance"
            : "reduces conductance";

    const contactObj = targetId && index ? index.objectsById.get(targetId) : null;
    const connectedVal = contactObj?.inspector?.find((f) => f.label === "Connected parts")?.value;
    const connectedList =
      typeof connectedVal === "string" && connectedVal.includes("↔")
        ? connectedVal.split("↔").map((s) => s.trim()).filter(Boolean)
        : [];
    const owners = connectedList.length >= 2 ? connectedList : (t.between || t.owners || []);
    const betweenText =
      owners.length >= 2
        ? ` between ${owners[0]} and ${owners[1]}`
        : owners.length === 1
          ? ` on ${owners[0]}`
          : "";
    const areaVal = t.physical_area?.value;
    const areaUnit = t.physical_area?.unit || "m²";
    const areaText =
      areaVal != null ? `${formatMeasure(areaVal, areaUnit)} ` : "";

    const curCond = formatMeasure(t.current_W_m2K, "W/(m²·K)");
    const propCond = formatMeasure(t.proposed_W_m2K, "W/(m²·K)");

    const unavailReason =
      t.resistance_unavailable_reason ||
      "Positive resolved area and finite constant conductance required";
    const curRHtml =
      t.current_R_K_W != null
        ? esc(formatMeasure(t.current_R_K_W, "K/W"))
        : `<span class="unavail" title="${esc(unavailReason)}">Unavailable</span>`;
    const propRHtml =
      t.proposed_R_K_W != null
        ? esc(formatMeasure(t.proposed_R_K_W, "K/W"))
        : `<span class="unavail" title="${esc(unavailReason)}">Unavailable</span>`;

    const basisNote =
      t.resistance_basis ||
      "Calculated contact property R = 1/(hA). Total wall resistance, heat rate, and ΔT require a separate thermal analysis (analytical or finite-element).";

    const locateLabel =
      targetName.toLowerCase() === "joint" ? "Locate joint" : `Locate ${targetName}`;

    return `
      <div class="tag ${esc(wf.tone || "amber")}">${esc(wf.owner || "Your review")}</div>
      <h2>Review the ${esc(targetName.toLowerCase())} conductance</h2>
      <p class="summary-text">
        The proposed change ${esc(verb)} across the ${esc(areaText)}contact${esc(betweenText)}.
        The model still uses the current value.
      </p>
      <div class="proposal-card">
        <table class="compare-table" aria-label="Current vs proposed joint values">
          <thead>
            <tr>
              <th>Quantity</th>
              <th class="num">Current</th>
              <th class="num">Proposed</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Contact conductance</td>
              <td class="num"><span class="val-unit">${esc(curCond)}</span></td>
              <td class="num"><span class="val-unit">${esc(propCond)}</span></td>
            </tr>
            <tr>
              <td>Joint resistance</td>
              <td class="num"><span class="val-unit">${curRHtml}</span></td>
              <td class="num"><span class="val-unit">${propRHtml}</span></td>
            </tr>
          </tbody>
        </table>
        <p class="calc-note">${esc(normalizeUnits(basisNote))}${
          (t.current_R_K_W == null || t.proposed_R_K_W == null) &&
          t.resistance_unavailable_reason
            ? ` (${esc(t.resistance_unavailable_reason)})`
            : ""
        }</p>
        <div class="buttons">
          <button type="button" class="p" data-locate-id="${esc(targetId)}" data-highlight-dim="${esc(highlightDim)}" data-highlight-tags="${esc(highlightTags)}">${esc(locateLabel)}</button>
          <button type="button" data-action="proposal-details">Details</button>
        </div>
      </div>
      <div class="next-step">Review the highlighted interface here. Use the desktop application to approve or decline the change.</div>
    `;
  }

  const changesHtml =
    Array.isArray(openProposal.changes) && openProposal.changes.length
      ? `<ul class="clean-list">${openProposal.changes.map((c) => `<li>${esc(normalizeUnits(c))}</li>`).join("")}</ul>`
      : "";
  return `
    <div class="tag ${esc(wf.tone || "amber")}">${esc(wf.owner || "Your review")}</div>
    <h2>${esc(normalizeUnits(openProposal.title || wf.headline || "Review proposed change"))}</h2>
    ${openProposal.authority?.reason ? `<p class="summary-text">${esc(openProposal.authority.reason)}</p>` : ""}
    <div class="proposal-card">
      ${changesHtml}
      <div class="buttons">
        ${
          targetId || highlightTags
            ? `<button type="button" class="p" data-locate-id="${esc(targetId)}" data-highlight-dim="${esc(highlightDim)}" data-highlight-tags="${esc(highlightTags)}">Locate ${esc(targetName)}</button>`
            : ""
        }
        <button type="button" data-action="proposal-details">Details</button>
      </div>
    </div>
    <div class="next-step">Review the highlighted target here. Use the desktop application to approve or decline the change.</div>
  `;
}

function buildDemoDecisionCardHtml(demo, snapshot) {
  if (!demo || !demo.analytical) return "";
  const a = demo.analytical;
  const revLabel = demo.sourceRevision != null ? revName(demo.sourceRevision) : "baseline";
  const phase = demo.phase;

  if (phase === "ready" || phase === "declined") {
    return `
      <div id="active-decision-card" class="starter-choices">
        <div class="starter-label">Try a guided question</div>
        <button type="button" class="choice-btn" data-demo-prompt="Would doubling the joint conductance reduce heat loss?">Would doubling the joint conductance reduce heat loss?</button>
        <button type="button" class="choice-btn" data-demo-prompt="Improve the joint">Improve the joint…</button>
        <button type="button" class="choice-btn" data-demo-prompt="Explain the current heat rate">Explain the current heat rate</button>
      </div>
    `;
  }

  if (phase === "coverage") {
    const firstUncov = a.uncoveredObjs[0];
    const segCount = a.uncoveredObjs.length;
    const edgeCount = a.uncoveredEdgeGroups || 1;
    return `
      <div id="active-decision-card" class="decision-card">
        <div class="kicker">Demo assumption · unassigned boundary</div>
        <h3>Is the top edge insulated?</h3>
        <p class="card-copy">
          ${esc(plural(edgeCount, "unassigned physical top edge"))} (${esc(plural(segCount, "segment"))}) has no explicit boundary condition.
          A solver defaults to implicit zero flux. Confirm whether to treat it as insulated for this analytical comparison only.
        </p>
        ${
          firstUncov
            ? `<button type="button" class="link" data-locate-id="${esc(firstUncov.id)}">Locate top edge ↗</button>`
            : ""
        }
        <p class="calc-note">Neither choice alters real model coverage in the source study (${esc(revLabel)}).</p>
        <div class="buttons">
          <button type="button" class="p" data-demo-action="assume-insulated">Assume insulation for this comparison</button>
          <button type="button" data-demo-action="leave-unresolved">Leave unresolved</button>
        </div>
      </div>
    `;
  }

  if (phase === "coverage_stopped") {
    const firstUncov = a.uncoveredObjs[0];
    return `
      <div id="active-decision-card" class="decision-card">
        <div class="kicker">Guided comparison stopped</div>
        <h3>Top edge left unresolved</h3>
        <p class="card-copy">
          The unassigned top-edge warning remains active and this guided conductance comparison will not proceed until the boundary assumption is addressed.
        </p>
        <div class="buttons">
          ${
            firstUncov
              ? `<button type="button" data-locate-id="${esc(firstUncov.id)}">Locate top edge ↗</button>`
              : ""
          }
          <button type="button" class="p" data-demo-action="assume-insulated">Assume insulation for this comparison</button>
        </div>
      </div>
    `;
  }

  if (phase === "clarify") {
    return `
      <div id="active-decision-card" class="decision-card">
        <div class="kicker">Clarification needed</div>
        <h3>What should improve?</h3>
        <p class="card-copy">
          With fixed hot and cold face temperatures, reducing heat loss and improving thermal contact move joint conductance in opposite directions.
        </p>
        <div class="buttons">
          <button type="button" class="p" data-demo-action="clarify-better-contact">Better contact (higher h)</button>
          <button type="button" data-demo-action="clarify-less-heat">Less heat loss (lower h)</button>
        </div>
      </div>
    `;
  }

  if (phase === "review" && demo.pendingProposal) {
    const prop = demo.pendingProposal;
    const curCalc = compute1DConduction(a, prop.current_h);
    const propCalc = compute1DConduction(a, prop.proposed_h);
    if (!curCalc || !propCalc) {
      return `
        <div id="active-decision-card" class="decision-card">
          <div class="kicker">Preview unavailable</div>
          <h3>Analytical preview could not be computed</h3>
          <p class="card-copy">
            The requested conductance value is outside the evaluable 1D steady-conduction range.
            Modify the value or decline to return to the baseline.
          </p>
          <div class="buttons">
            <button type="button" class="p" data-demo-action="start-modify">Modify</button>
            <button type="button" data-demo-action="decline-demo">Decline</button>
          </div>
        </div>
      `;
    }
    const pctR = ((propCalc.R_joint_K_W - curCalc.R_joint_K_W) / curCalc.R_joint_K_W) * 100;
    const rDir = propCalc.R_joint_K_W < curCalc.R_joint_K_W ? "falls" : "rises";
    const qDir = prop.proposed_h > prop.current_h ? "increases" : "decreases";
    const kicker =
      prop.origin === "demo_alternative"
        ? `Demo alternative · modified preview (${revLabel})`
        : `Demo review · based on sample proposal (${revLabel})`;
    const betweenText = (a.contact.between || []).join(" ↔ ");
    const hasSampleDetails =
      prop.origin === "sample" && Boolean(snapshot?.study?.open_proposals?.length);

    const formOrActions = demo.editing
      ? `
        <form id="demo-modify-form" class="modify-form">
          <label for="demo-h-input">New demo conductance in W/(m²·K)</label>
          <div class="row wrap" style="margin-top:5px">
            <input id="demo-h-input" type="text" inputmode="decimal" value="${esc(String(prop.proposed_h))}" aria-label="New conductance in W/(m²·K)" />
            <button type="submit" class="p">Preview</button>
            <button type="button" data-demo-action="cancel-modify">Cancel</button>
          </div>
          ${demo.editError ? `<div class="form-error" role="alert">${esc(demo.editError)}</div>` : ""}
        </form>
      `
      : `
        <div class="buttons">
          <button type="button" class="p" data-demo-action="apply-demo">Apply in demo</button>
          <button type="button" data-demo-action="start-modify">Modify</button>
          <button type="button" data-demo-action="decline-demo">Decline</button>
          ${hasSampleDetails ? '<button type="button" data-action="proposal-details">Details</button>' : ""}
        </div>
      `;

    return `
      <div id="active-decision-card" class="decision-card">
        <div class="kicker">${esc(kicker)}</div>
        <h3>Review ${esc(prop.targetName.toLowerCase())} conductance</h3>
        <div class="row wrap target-row">
          <button type="button" class="link" data-locate-id="${esc(prop.targetId)}">Locate ${esc(prop.targetName.toLowerCase())} ↗</button>
          <small>${esc(betweenText)} · ${esc(formatMeasure(a.area_m2, "m²"))}</small>
        </div>
        <table class="compare-table" aria-label="Current vs proposed joint conductance">
          <thead>
            <tr>
              <th>Quantity</th>
              <th class="num">Current</th>
              <th class="num">Proposed</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Conductance<br><small>W/(m²·K)</small></td>
              <td class="num"><span class="val-unit">${esc(formatNumber(prop.current_h, 6))}</span></td>
              <td class="num"><span class="val-unit">${esc(formatNumber(prop.proposed_h, 6))}</span></td>
            </tr>
            <tr>
              <td>Joint resistance<br><small>K/W</small></td>
              <td class="num"><span class="val-unit">${esc(curCalc.R_joint_K_W.toFixed(3))}</span></td>
              <td class="num"><span class="val-unit">${esc(propCalc.R_joint_K_W.toFixed(3))}</span></td>
            </tr>
          </tbody>
        </table>
        <p class="card-copy">
          Joint resistance ${esc(rDir)} by ${esc(Math.abs(pctR).toFixed(1))}%. Under fixed face temperatures, heat rate ${esc(qDir)}.
        </p>
        <p class="calc-note">Simulated demo action only — original baseline (${esc(revLabel)}) remains unchanged.</p>
        ${formOrActions}
      </div>
    `;
  }

  if (phase === "applied" && demo.demoApplied) {
    const app = demo.demoApplied;
    return `
      <div id="active-decision-card" class="decision-card good">
        <div class="kicker">Simulated demo case · source ${esc(revLabel)} unchanged</div>
        <h3>Ready for analytical comparison</h3>
        <p class="card-copy">
          Comparison case uses <b>${esc(formatNumber(app.applied_h, 6))} W/(m²·K)</b> on ${esc(app.targetName)}.
          The source model in Model Explorer still holds the baseline ${esc(formatNumber(app.baseline_h, 6))} W/(m²·K).
        </p>
        <div class="buttons">
          <button type="button" class="p" data-demo-action="run-comparison">Run analytical comparison</button>
          <button type="button" data-demo-action="undo-demo">Undo demo change</button>
        </div>
      </div>
    `;
  }

  if (phase === "compared" && demo.comparison) {
    const b = demo.comparison.before;
    const c = demo.comparison.after;
    const pct = demo.comparison.pctHeatRate;
    const dir = c.Q_W >= b.Q_W ? "increased" : "decreased";
    const topNote = demo.comparison.topEdgeAssumed
      ? '<p class="calc-note">Current 1D steady conduction formulation assumes zero flux along the unassigned top edge (analyst-confirmed demo assumption; real source model retains 1 uncovered edge across 2 segments with implicit q = 0, not assigned insulation).</p>'
      : "";
    return `
      <div id="active-decision-card" class="decision-card good">
        <div class="kicker">Analytical · 1D steady conduction (demo vs. baseline ${esc(revLabel)})</div>
        <h3>Heat rate ${esc(dir)} ${esc(Math.abs(pct).toFixed(1))}%</h3>
        <table class="compare-table" aria-label="Analytical comparison before and after">
          <thead>
            <tr>
              <th>Quantity</th>
              <th class="num">Baseline (${esc(formatNumber(b.h_W_m2K, 6))})</th>
              <th class="num">Comparison (${esc(formatNumber(c.h_W_m2K, 6))})</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Heat rate (W)</td>
              <td class="num"><span class="val-unit">${esc(b.Q_W.toFixed(2))}</span></td>
              <td class="num"><span class="val-unit">${esc(c.Q_W.toFixed(2))}</span></td>
            </tr>
            <tr>
              <td>Joint drop (K)</td>
              <td class="num"><span class="val-unit">${esc(b.dT_joint_K.toFixed(2))}</span></td>
              <td class="num"><span class="val-unit">${esc(c.dT_joint_K.toFixed(2))}</span></td>
            </tr>
            <tr>
              <td>Total R (K/W)</td>
              <td class="num"><span class="val-unit">${esc(b.R_total_K_W.toFixed(3))}</span></td>
              <td class="num"><span class="val-unit">${esc(c.R_total_K_W.toFixed(3))}</span></td>
            </tr>
          </tbody>
        </table>
        <p class="card-copy">
          With fixed face temperatures, ${c.Q_W >= b.Q_W ? "lower joint resistance allows more heat through the wall while reducing the temperature jump across the interface." : "higher joint resistance reduces heat flow through the wall while widening the interface temperature jump."}
        </p>
        ${topNote}
        <p class="calc-note">Analytical 1D estimate only — no finite-element solve, verification, or analyst acceptance was recorded.</p>
        <div class="buttons">
          <button type="button" class="p" data-action="open-method">Method &amp; equations ↗</button>
          <button type="button" data-demo-action="undo-demo">Undo demo change</button>
        </div>
      </div>
    `;
  }

  return "";
}

function buildStudyDisclosureSections(snapshot, state, { includeObjective, includeUncovered }) {
  const study = snapshot.study || {};
  const proposals = study.proposals || [];
  const staleProposals = study.stale_proposals || proposals.filter((p) => p.status === "stale");
  const sections = [];

  if (includeObjective) {
    const objectiveText = extractObjectiveText(study);
    const planHtml =
      Array.isArray(study.plan) && study.plan.length
        ? `<div class="plan-list">${study.plan.map((s, i) => `<div>${i + 1}. ${esc(typeof s === "string" ? s : s.title || "")}</div>`).join("")}</div>`
        : "";
    if (study.present || objectiveText || planHtml) {
      sections.push(`
        <div class="study-section">
          <h4>Objective</h4>
          ${
            objectiveText
              ? `<p class="obj-text">${esc(objectiveText)}</p>`
              : '<p class="sub">No objective recorded.</p>'
          }
          ${planHtml}
        </div>
      `);
    }
  }

  const auditIssues = study.audit_issues || [];
  const uncoveredObjs = (snapshot.objects || []).filter(
    (o) => o.group === "Uncovered exteriors",
  );
  const staleObjects = (snapshot.objects || []).filter(
    (o) =>
      (o.status === "stale" || o.status === "empty") &&
      o.meta?.active !== false,
  );
  const currentRuns = study.current_runs || (study.runs || []).filter((r) => r.current);
  const blockedRuns = currentRuns.filter((r) =>
    ["timeout", "interrupted", "cancelled", "failed", "error"].includes(r.state),
  );

  const blockerCards = [];
  for (const iss of auditIssues) {
    blockerCards.push(`
      <div class="issue-item ${iss.severity === "error" ? "error" : ""}">
        <b>${esc(iss.severity?.toUpperCase() || "NOTE")} · ${esc(iss.name || iss.code || "")}</b>
        <span>${esc(normalizeUnits(iss.message || ""))}</span>
      </div>
    `);
  }
  for (const sp of staleProposals) {
    blockerCards.push(`
      <div class="issue-item error">
        <b>Out-of-date proposal · ${esc(sp.title || sp.id || "")}</b>
        <span>${esc(sp.stale_reason || "Model changed after proposal was created.")}</span>
      </div>
    `);
  }
  for (const so of staleObjects) {
    blockerCards.push(`
      <div class="issue-item error">
        <b>Stale ${esc(so.kind?.toLowerCase() || "object")} · ${esc(so.name)}</b>
        <span>Selection could not be resolved on the current geometry.</span>
        <button type="button" class="link" data-locate-id="${esc(so.id)}">Inspect ${esc(so.name)} ↗</button>
      </div>
    `);
  }
  for (const br of blockedRuns) {
    blockerCards.push(`
      <div class="issue-item error">
        <b>Solve ${esc(br.state)} · ${esc(br.label || br.run_id)}</b>
        <span>${esc(br.error || "Latest run did not complete. Do not rely on older results for this revision.")}</span>
      </div>
    `);
  }
  if (includeUncovered && uncoveredObjs.length > 0) {
    const edgeGroups = Number(snapshot.meta?.counts?.uncovered_edge_groups || 0);
    const heading =
      edgeGroups > 0
        ? `${plural(edgeGroups, "uncovered physical edge")} (${plural(uncoveredObjs.length, "segment")})`
        : plural(uncoveredObjs.length, "uncovered exterior");
    const segButtons = uncoveredObjs
      .map((uo) => {
        const areaField = (uo.inspector || []).find((f) => f.label === "Physical area");
        const areaText =
          areaField && !areaField.unavailable
            ? ` · ${formatInspectorField(areaField, state.tempUnit).text}`
            : "";
        return `<button type="button" class="link" data-locate-id="${esc(uo.id)}">${esc(uo.name)}${esc(areaText)} ↗</button>`;
      })
      .join("");
    blockerCards.push(`
      <div class="issue-item">
        <b>⚠ ${esc(heading)}</b>
        <span>No boundary condition is assigned (implicit q = 0; not explicit adiabatic).</span>
        <div class="uncov-links">${segButtons}</div>
      </div>
    `);
  }

  if (blockerCards.length > 0) {
    sections.push(`
      <div class="study-section">
        <h4>Attention needed</h4>
        ${blockerCards.join("")}
      </div>
    `);
  }

  // Keep additional real pending proposals reachable (beyond primary proposal shown in flow)
  const openProps = study.open_proposals || proposals.filter((p) => p.status === "proposed");
  if (openProps.length > 1) {
    sections.push(`
      <div class="study-section">
        <h4>Other pending proposals (${openProps.length - 1})</h4>
        ${openProps
          .slice(1)
          .map(
            (p) => `<div class="prop-hist-item">
              <span>${esc(normalizeUnits(p.title || p.id))}</span>
              <span class="pill pill-implicit">proposed · ${revName(p.base_revision)}</span>
            </div>`,
          )
          .join("")}
      </div>
    `);
  }

  const verdicts = study.verdicts || [];
  if (currentRuns.length > 0 || verdicts.length > 0) {
    const runRows = currentRuns
      .map(
        (r) => `<div class="prop-hist-item">
          <span>${esc(r.label || r.run_id)}${r.variant ? ` (variant: ${esc(r.variant)})` : ""}</span>
          <span class="pill ${r.state === "complete" ? "pill-resolved" : "pill-unavail"}">${esc(r.state)}</span>
        </div>`,
      )
      .join("");
    const verdictRows = verdicts
      .map(
        (v) => `<div class="prop-hist-item">
          <span>${esc(v.label || v.verdict_id)}</span>
          <b>${esc(typeof v.overall === "string" ? v.overall : v.overall?.status || "")}</b>
        </div>`,
      )
      .join("");
    sections.push(`
      <div class="study-section">
        <h4>Current solve &amp; verification</h4>
        ${runRows}
        ${verdictRows}
      </div>
    `);
  }

  const hasAnyErrorOrStale =
    auditIssues.some((i) => i.severity === "error") ||
    staleProposals.length > 0 ||
    staleObjects.length > 0;
  let auditSummaryText;
  if (!hasAnyErrorOrStale && auditIssues.length === 0 && uncoveredObjs.length === 0) {
    auditSummaryText = "0 validation errors · 0 stale assignments · 0 uncovered exteriors.";
  } else if (!hasAnyErrorOrStale && auditIssues.length === 0 && uncoveredObjs.length > 0) {
    auditSummaryText = `0 validation errors · ${plural(uncoveredObjs.length, "uncovered exterior segment")} (implicit q = 0).`;
  } else {
    auditSummaryText = `${plural(auditIssues.length, "audit issue")} · ${plural(staleObjects.length + staleProposals.length, "stale item")}.`;
  }

  const counts = snapshot.meta?.counts || {};
  const countsHtml = `
    <div class="kv"><span>Parts / Contacts</span><b>${Number(counts.parts ?? 0)} / ${Number(counts.contacts ?? 0)}</b></div>
    <div class="kv"><span>Active BCs / Suppressed</span><b>${Number(counts.active_bcs ?? counts.bcs ?? 0)} / ${Number(counts.suppressed_bcs ?? 0)}</b></div>
    <div class="kv"><span>Uncovered exteriors</span><b>${Number(counts.uncovered_exteriors ?? 0)}</b></div>
  `;

  let budgetHtml = "";
  if (study.budget && study.budget.limits) {
    const bUsed = study.budget.used || {};
    const bLim = study.budget.limits || {};
    budgetHtml = `
      <div class="sub-head">Budget</div>
      <div class="kv"><span>Solve attempts</span><b>${Number(bUsed.solve_attempts ?? 0)} / ${Number(bLim.solve_attempts ?? 0)}</b></div>
      <div class="kv"><span>Refinements</span><b>${Number(bUsed.refinements ?? 0)} / ${Number(bLim.refinements ?? 0)}</b></div>
      <div class="kv"><span>Tool calls</span><b>${formatNumber(bUsed.tool_calls ?? 0)} / ${formatNumber(bLim.tool_calls ?? 0)}</b></div>
      <div class="kv"><span>Wall time</span><b>${formatNumber(bUsed.wall_time_s ?? 0)} / ${formatNumber(bLim.wall_time_s ?? 0)} s</b></div>
    `;
  }

  const historyProps = proposals.filter((p) => p.status !== "proposed");
  const historyHtml = historyProps.length
    ? `<div class="sub-head">Proposal history (${historyProps.length})</div>
       ${historyProps
         .slice()
         .reverse()
         .slice(0, 8)
         .map(
           (p) => `<div class="prop-hist-item">
             <span title="${esc(normalizeUnits(p.title))}">${esc(normalizeUnits(p.title))}</span>
             <span class="pill ${p.status === "stale" ? "pill-warn" : "pill-unavail"}">${esc(p.status)} · ${revName(p.base_revision)}</span>
           </div>`,
         )
         .join("")}`
    : "";

  const histRuns = study.historical_runs || [];
  const histRunsHtml = histRuns.length
    ? `<div class="sub-head">Historical runs (${histRuns.length})</div>
       ${histRuns
         .map(
           (r) => `<div class="prop-hist-item">
             <span>${esc(r.label || r.run_id)}</span>
             <span class="pill pill-unavail">${esc(r.state)} · ${revName(r.revision)}</span>
           </div>`,
         )
         .join("")}`
    : "";

  sections.push(`
    <div class="study-section">
      <details class="study-disclosure">
        <summary>Study details &amp; budget</summary>
        <div class="disclosure-body">
          <p class="sub" style="margin-bottom:8px">${esc(auditSummaryText)}</p>
          <div class="kv"><span>Study</span><b>${esc(study.title || snapshot.meta?.model_name || "—")}</b></div>
          <div class="kv"><span>Session</span><b>${esc(study.present ? `${study.status} · ${revName(study.revision)}` : "Standalone model")}</b></div>
          ${countsHtml}
          ${budgetHtml}
          ${historyHtml}
          ${histRunsHtml}
        </div>
      </details>
    </div>
  `);

  return sections;
}

function buildLiveSettingsHtml(liveStatus, liveSession) {
  const cfg = liveStatus?.config || {};
  const spending = liveStatus?.spending || {};
  const isFixture = Boolean(cfg.is_fixture || liveSession?.isFixture);
  const modelText = cfg.model || liveSession?.model || "Not configured";
  const keyText = isFixture
    ? "Offline fixture (no real key)"
    : cfg.key_present
      ? "Configured (Python env)"
      : "Not set";
  const capText =
    typeof cfg.max_usd === "number" && Number.isFinite(cfg.max_usd)
      ? `${formatUsd(cfg.max_usd)} (advisory warning only)`
      : "Owner-managed on OpenRouter (advisory)";
  const maxOutText =
    typeof cfg.max_output_tokens === "number" && Number.isFinite(cfg.max_output_tokens)
      ? formatNumber(cfg.max_output_tokens, 6)
      : "4,096";
  const effortText = cfg.reasoning_effort ? String(cfg.reasoning_effort) : "Provider default";
  const maxProvCalls =
    typeof cfg.max_provider_calls_per_ask === "number" ? cfg.max_provider_calls_per_ask : 20;
  const maxToolCalls =
    typeof cfg.max_tool_calls_per_ask === "number" ? cfg.max_tool_calls_per_ask : 50;
  const spendText = spending.unknown_charge
    ? `${formatUsd(typeof spending.spent_usd === "number" ? spending.spent_usd : 0)} (partial · missing cost)`
    : formatUsd(typeof spending.spent_usd === "number" ? spending.spent_usd : 0);
  const keyRemRow =
    typeof spending.key_remaining_usd === "number" && typeof spending.key_limit_usd === "number"
      ? `<div class="kv"><span>Key remaining</span><b>${esc(formatUsd(spending.key_remaining_usd))} / ${esc(formatUsd(spending.key_limit_usd))}</b></div>`
      : "";
  const callsCount = Number(spending.provider_calls || 0);
  const ptKnown =
    typeof spending.prompt_tokens_calls === "number" ? spending.prompt_tokens_calls : callsCount;
  const ctKnown =
    typeof spending.completion_tokens_calls === "number"
      ? spending.completion_tokens_calls
      : callsCount;
  const tokensTotal =
    (typeof spending.prompt_tokens === "number" ? spending.prompt_tokens : 0) +
    (typeof spending.completion_tokens === "number" ? spending.completion_tokens : 0);
  const serverTokText =
    callsCount > 0 && ptKnown === 0 && ctKnown === 0
      ? "Unavailable"
      : callsCount > 0 && (ptKnown < callsCount || ctKnown < callsCount)
        ? `${formatNumber(tokensTotal, 6)} (partial)`
        : formatNumber(tokensTotal, 6);

  const actions = [];
  if (liveSession?.authorized) {
    actions.push('<button type="button" data-live-action="revoke">Revoke consent</button>');
  }
  if (spending.unknown_charge) {
    actions.push(
      '<button type="button" class="p" data-live-action="reconcile">Acknowledge &amp; reconcile</button>',
    );
  }

  return `
    <details class="live-settings-disclosure">
      <summary>Live settings &amp; spending · ${esc(modelText)} · ${esc(spendText)}</summary>
      <div class="live-settings-body">
        <div class="kv"><span>Model ID</span><b class="mono">${esc(modelText)}</b></div>
        <div class="kv"><span>API key</span><b>${esc(keyText)}</b></div>
        <div class="kv"><span>Max output tokens</span><b>${esc(maxOutText)}</b></div>
        <div class="kv"><span>Reasoning effort</span><b>${esc(effortText)}</b></div>
        <div class="kv"><span>Per-question limits</span><b>${esc(`${maxProvCalls} model calls · ${maxToolCalls} tool attempts`)}</b></div>
        <div class="kv"><span>Spending limit</span><b>${esc(capText)}</b></div>
        <div class="kv"><span>Cumulative server spend</span><b>${esc(spendText)}</b></div>
        ${keyRemRow}
        <div class="kv"><span>Server calls / tokens</span><b>${callsCount} / ${esc(serverTokText)}</b></div>
        <p class="calc-note">
          <b>What leaves this machine:</b> Messages, recent conversation, explicitly attached
          object properties, and read-only tool outputs may reach OpenRouter and its downstream
          inference provider. Source files and full snapshots are never sent.
        </p>
        <p class="calc-note">
          <b>BYOK scope:</b> OpenRouter key metadata checks key cap and observed BYOK usage, but
          cannot confirm that no BYOK provider credentials exist on your workspace. Use a dedicated
          OpenRouter account or workspace without configured BYOK credentials.
        </p>
        ${
          spending.unknown_charge && spending.unknown_charge_reason
            ? `<div class="form-error">${esc(spending.unknown_charge_reason)}</div>`
            : ""
        }
        ${actions.length ? `<div class="buttons" style="margin-top:8px">${actions.join("")}</div>` : ""}
      </div>
    </details>
  `;
}

function buildLiveCalcCardHtml(calc) {
  if (!calc || !calc.primary) return "";
  const p = calc.primary;
  const b = calc.baseline;
  const hasUnassigned = Boolean(calc.assumptions?.hasUnassignedEdge);
  const assumeHtml = hasUnassigned
    ? '<div class="calc-note" style="color:#8f4700">Assumes zero flux on unassigned top edge (1D steady formulation; implicit q = 0, not assigned insulation).</div>'
    : "";
  const basisNoteHtml = calc.assistantBasisNote
    ? `<div class="basis-attr-note"><b>Assistant-stated applicability:</b> ${esc(calc.assistantBasisNote)}</div>`
    : "";

  if (calc.kind === "comparison" && b) {
    const pct = Number(calc.pctHeatRate || 0);
    const dir = pct >= 0 ? "increases" : "decreases";
    const headline =
      calc.executedCase ||
      `ThermalFEA · Joint trial only · h = ${formatNumber(p.h_W_m2K, 6)} W/(m²·K)`;
    return `
      <div class="live-calc-box">
        <div class="calc-headline">${esc(headline)} · Heat rate ${esc(dir)} <span class="val-unit">${esc(Math.abs(pct).toFixed(1))}%</span></div>
        <div class="calc-metrics">
          <span><b>Baseline:</b> h = ${esc(formatNumber(b.h_W_m2K, 6))} → Q = <span class="val-unit">${esc(b.Q_W.toFixed(2))} W</span>, Joint temperature drop = <span class="val-unit">${esc(b.dT_joint_K.toFixed(2))} K</span></span>
          <span><b>Joint trial:</b> h = ${esc(formatNumber(p.h_W_m2K, 6))} → Q = <span class="val-unit">${esc(p.Q_W.toFixed(2))} W</span>, Joint temperature drop = <span class="val-unit">${esc(p.dT_joint_K.toFixed(2))} K</span></span>
        </div>
        ${basisNoteHtml}
        ${assumeHtml}
        <div class="row wrap" style="margin-top:5px">
          <span class="sub">1D steady estimate · No FEM solve</span>
          <button type="button" class="link right" data-action="open-method" data-calc-id="${esc(calc.id)}">Show calculation ↗</button>
        </div>
      </div>
    `;
  }

  const baseHeadline =
    calc.executedCase ||
    `ThermalFEA · Baseline only · h = ${formatNumber(p.h_W_m2K, 6)} W/(m²·K)`;
  return `
    <div class="live-calc-box">
      <div class="calc-headline">${esc(baseHeadline)}</div>
      <div class="calc-metrics">
        <span>Q = <span class="val-unit">${esc(p.Q_W.toFixed(2))} W</span></span>
        <span>Joint temperature drop = <span class="val-unit">${esc(p.dT_joint_K.toFixed(2))} K</span></span>
        <span>R_joint = <span class="val-unit">${esc(p.R_joint_K_W.toFixed(3))} K/W</span></span>
        <span>R_total = <span class="val-unit">${esc(p.R_total_K_W.toFixed(3))} K/W</span></span>
      </div>
      ${basisNoteHtml}
      ${assumeHtml}
      <div class="row wrap" style="margin-top:5px">
        <span class="sub">1D steady estimate · No FEM solve</span>
        <button type="button" class="link right" data-action="open-method" data-calc-id="${esc(calc.id)}">Show calculation ↗</button>
      </div>
    </div>
  `;
}

/**
 * Compact conversation-level statement of what the reply asks of the engineer, how
 * ThermalFEA knows, and whether new evidence exists (WB-25). Built only from typed server
 * fields; never parses the assistant prose in the browser.
 */
export function buildLiveIntentNoteHtml(m, calcCount = 0) {
  const intent = m?.intent;
  if (!intent) return "";
  const basis = m.intentBasis;
  const basisText =
    basis === "explicit_signal"
      ? "model signal"
      : basis === "inferred"
        ? "inferred from wording (approximate)"
        : "not established";
  let lead;
  if (intent === "clarification") {
    lead = '<span class="pill pill-live">Awaiting your input</span>';
  } else if (intent === "answer") {
    lead = '<span class="pill pill-resolved">Answer</span>';
  } else {
    lead = '<span class="pill pill-unavail">Intent unknown</span>';
  }
  const evText =
    calcCount > 0
      ? `${calcCount} ThermalFEA calculation${calcCount === 1 ? "" : "s"} completed in this turn`
      : "no new ThermalFEA calculation";
  return `<div class="chat-intent-note" data-intent="${esc(intent)}">${lead} <span class="sub">Basis: ${esc(basisText)} · ${esc(evText)}</span></div>`;
}

/** WB-44: one pill naming the server-classified execution path. */
function execPathPill(liveStatus) {
  const xp = executionPathInfo(liveStatus);
  const suffix = xp.simulated ? " · simulated" : xp.live ? " (read-only)" : " · not verified";
  return `<span class="pill ${xp.live ? "pill-live" : "pill-fixture"}" data-testid="exec-path-pill" title="${esc(xp.label)}">${esc(xp.short)}${suffix}</span>`;
}

/** WB-44: who answered a recorded message, from its own invocation record when present. */
const AUTHOR_LABELS = {
  live_openrouter: "✧ Live assistant",
  offline_fixture: "✧ Offline fixture assistant",
  simulated_test_provider: "✧ Simulated test provider (not a model)",
  unknown: "✧ Assistant · unknown transport",
};

function renderLiveStudyPane(dom, state) {
  const { snapshot, liveStatus, liveSession } = state;
  const study = snapshot.study || {};
  const cfg = liveStatus?.config || {};
  const spending = liveStatus?.spending || {};
  const isFixture = Boolean(cfg.is_fixture || liveSession?.isFixture);
  const imported = isImportSource(snapshot);
  const share = imported ? sharingState(liveStatus, liveSession) : null;
  const revLabel = study.revision != null ? revName(study.revision) : imported ? "no revision" : "baseline";
  const objectiveText = imported ? "" : extractObjectiveText(study);
  const currentQuestion = liveSession?.currentQuestion
    ? String(liveSession.currentQuestion).trim()
    : "";

  if (dom.rightTitle) dom.rightTitle.textContent = "✧ Study assistant";
  if (dom.rightDemoPill) {
    dom.rightDemoPill.hidden = false;
    const xp = executionPathInfo(liveStatus);
    dom.rightDemoPill.textContent = xp.live ? "Live · Read-only" : xp.short;
    dom.rightDemoPill.className = xp.live ? "pill pill-live" : "pill pill-fixture";
  }
  if (dom.clearConvBtn) {
    dom.clearConvBtn.hidden = !liveSession?.authorized;
    dom.clearConvBtn.disabled = Boolean(liveSession?.busy);
  }
  if (dom.activityBtn) dom.activityBtn.hidden = false;
  if (dom.chatFeed) dom.chatFeed.hidden = false;
  if (dom.assistantDock) dom.assistantDock.hidden = false;

  const settingsWasOpen = Boolean(
    dom.action.querySelector(".live-settings-disclosure")?.open,
  );
  dom.action.innerHTML = `
    <div class="assistant-context-bar">
      <div class="row wrap">
        ${
          imported
            ? `${sharingPillHtml(share)}${execPathPill(liveStatus)}`
            : execPathPill(liveStatus)
        }
        <span class="sub right">${imported && study.revision == null ? "Source file unchanged" : `Source ${esc(revLabel)} unchanged`}</span>
        ${imported && share?.state === "shared" ? '<button type="button" class="link" data-live-action="revoke">Revoke sharing</button>' : ""}
      </div>
      ${objectiveText ? `<div class="context-objective"><b>Sample objective:</b> ${esc(objectiveText)}</div>` : ""}
      ${currentQuestion ? `<div class="context-question"><b>Current question:</b> ${esc(currentQuestion)}</div>` : ""}
      ${buildLiveSettingsHtml(liveStatus, liveSession)}
    </div>
  `;
  if (settingsWasOpen) {
    const det = dom.action.querySelector(".live-settings-disclosure");
    if (det) det.open = true;
  }

  const feedKey = [
    "live",
    state.feedVersion,
    state.tempUnit,
    liveSession?.authorized ? 1 : 0,
    liveSession?.busy ? 1 : 0,
    liveSession?.status || "",
    liveSession?.error || "",
    cfg.configured ? 1 : 0,
    spending.unknown_charge ? 1 : 0,
    snapshot.geometry?.build_id || "",
  ].join("|");

  const feedKeyFull = `${feedKey}|${share ? share.state : ""}|${liveSession?.notice || ""}|${liveSession?.errorCode || ""}`;
  if (feedKeyFull !== _lastFeedRenderKey) {
    _lastFeedRenderKey = feedKeyFull;
    if (imported && !liveSession?.authorized && !(liveSession?.messages || []).length) {
      dom.chatFeed.innerHTML = `${buildImportStartCardHtml({
        label: snapshot.meta?.source?.label,
        revision: study.revision,
        model: liveStatus?.active_profile?.settings?.model || cfg.model,
        state: share,
        error: liveSession?.error || liveSession?.notice || "",
      })}`;
    } else if (!liveSession?.authorized && !imported) {
      const sampleLabel =
        snapshot.meta?.source?.label || snapshot.meta?.model_name || "sample wall";
      const missingList =
        Array.isArray(cfg.missing_reasons) && cfg.missing_reasons.length
          ? `<div class="form-error"><b>Configuration required:</b> ${esc(cfg.missing_reasons.join("; "))}.</div>`
          : "";
      const unknownBlock = spending.unknown_charge
        ? `<div class="calc-note" style="color:#8f4700">
            <b>Advisory notice:</b> ${esc(spending.unknown_charge_reason || "An earlier request omitted usage.cost.")}
            <button type="button" class="link" data-live-action="reconcile">Dismiss notice</button>
          </div>`
        : "";
      const errBlock = liveSession?.error
        ? `<div class="form-error" role="alert">${esc(liveSession.error)}</div>`
        : "";
      const canAuthorize = Boolean(cfg.configured) && !liveSession?.busy;
      dom.chatFeed.innerHTML = `
        <div class="decision-card ${isFixture ? "" : "good"}">
          <div class="kicker">${
            isFixture
              ? "Offline test fixture · simulated OpenRouter"
              : executionPathInfo(liveStatus).live
                ? "Explicit consent required · Live OpenRouter"
                : `Explicit consent required · ${esc(executionPathInfo(liveStatus).label)}`
          }</div>
          <h3>Authorize read-only conversation</h3>
          <p class="card-copy">
            Model: <span class="mono">${esc(cfg.model || "Not selected — choose in Agent Inspector")}</span><br>
            Active wall: <b>${esc(sampleLabel)}</b> (${esc(revLabel)}, read-only)<br>
            Max output tokens: <b>${esc(typeof cfg.max_output_tokens === "number" ? formatNumber(cfg.max_output_tokens, 6) : "4,096")}</b> · Reasoning effort: <b>${esc(cfg.reasoning_effort || "Provider default")}</b><br>
            History: <b>${esc(cfg.history_mode || "full")}</b> · Guards: <b>${esc(`${cfg.max_provider_calls_per_ask ?? 3} model calls · ${cfg.max_tool_calls_per_ask ?? 4} tool attempts`)}</b><br>
            Spending: <b>Owner-managed on OpenRouter (advisory local display)</b>
          </p>
          <p class="card-copy">
            ${
              isFixture
                ? "This isolated offline fixture exercises the real browser, HTTP handler, OpenRouter wire adapter, and Python analytical tools without contacting OpenRouter or spending funds."
                : "Authorizing starts a fresh read-only conversation. Your messages, projected history, explicitly pinned references, and read-only tool outputs may reach OpenRouter and its downstream inference provider."
            }
          </p>
          <p class="calc-note">
            No automatic greeting or key probe is sent. Source model files, proposals, and finite-element solves cannot be modified or dispatched from live chat.
          </p>
          ${missingList}
          ${unknownBlock}
          ${errBlock}
          <div class="buttons">
            <button type="button" class="p" data-live-action="authorize" ${canAuthorize ? "" : "disabled"}>${
              isFixture ? "Authorize offline fixture" : "Authorize live session"
            }</button>
            <button type="button" data-action="open-inspector-profiles">Profiles &amp; settings…</button>
          </div>
        </div>
      `;
    } else {
      const msgHtml = (liveSession.messages || [])
        .map((m) => {
          if (m.who === "notice") {
            const actLink = m.requestId
              ? ` <button type="button" class="link" data-action="open-question-activity" data-request-id="${esc(m.requestId)}">Inspect Activity ↗</button>`
              : "";
            return `<div class="chat-notice">${esc(m.text)}${actLink}</div>`;
          }
          if (m.who === "user") {
            const refNames =
              Array.isArray(m.attachedNames) && m.attachedNames.length
                ? m.attachedNames
                : m.attachedName
                  ? [m.attachedName]
                  : [];
            const attachTag = refNames.length
              ? `<div class="row wrap" style="gap:4px;margin-bottom:4px">${refNames
                  .map((nm) => `<span class="live-attach-tag">Ref: ${esc(nm)}</span>`)
                  .join("")}</div>`
              : "";
            return `<div class="chat-bubble user">
              <div class="chat-author">You</div>
              ${attachTag}
              <div class="chat-text">${esc(m.text)}</div>
            </div>`;
          }
          let badge = "";
          if (m.status === "partial") {
            if (m.termination === "length" || m.truncated) {
              badge =
                '<div style="margin-bottom:4px"><span class="pill pill-implicit">Partial · truncated at token limit</span></div>';
            } else if (m.termination === "error") {
              badge =
                '<div style="margin-bottom:4px"><span class="pill pill-warn">Partial · provider error</span></div>';
            } else {
              badge =
                '<div style="margin-bottom:4px"><span class="pill pill-implicit">Partial result</span></div>';
            }
          } else if (m.status === "refusal") {
            badge =
              '<div style="margin-bottom:4px"><span class="pill pill-warn">Provider refusal</span></div>';
          } else if (m.status === "stopped") {
            badge =
              '<div style="margin-bottom:4px"><span class="pill pill-unavail">Stopped</span></div>';
          }
          const calcs = Array.isArray(m.calculations) ? m.calculations : [];
          const insps = Array.isArray(m.inspections) ? m.inspections : [];
          const calcHtml = calcs.map(buildLiveCalcCardHtml).join("") +
            buildInspectionCardsHtml(
              insps,
              (id) => state.index?.objectsById.get(id)?.name || "",
              (liveStatus?.selected_evidence || []).map((x) => x.inspection_id),
            );
          const basisDisclaimer = calcs.length
            ? '<div class="calc-basis-note">Linked ThermalFEA calculations establish only the literal cases shown above; separate derived estimates or advice remain assistant interpretation.</div>'
            : "";
          const truncHtml = m.truncationNotice
            ? `<div class="truncation-note" role="status">${esc(m.truncationNotice)}</div>`
            : "";
          const limitHtml =
            m.limitNotice && !m.truncationNotice
              ? `<div class="truncation-note" role="status">${esc(m.limitNotice)}</div>`
              : "";
          const noCalcHtml =
            calcs.length === 0 && insps.length === 0 && m.status !== "stopped" && m.status !== "refusal"
              ? imported
                ? '<div class="no-calc-note">No inspection record or calculation supports this reply · Model text only (unverified)</div>'
                : '<div class="no-calc-note">No new ThermalFEA calculation ran for this reply · Model text only (unverified)</div>'
              : "";
          const traceSummary = m.trace ? formatCompactQuestionSummary(m.trace) : "";
          const traceBarHtml =
            m.trace && traceSummary
              ? `<div class="q-summary-bar row wrap">
                  <span class="sub">${esc(traceSummary)}</span>
                  <button type="button" class="link right" data-action="open-question-activity" data-request-id="${esc(m.trace.request_id)}">Inspect Activity ↗</button>
                </div>`
              : "";
          const msgPath = (m.trace?.invocations || []).find((i) => i.execution_path)?.execution_path;
          const authorLabel = AUTHOR_LABELS[msgPath || executionPathInfo(liveStatus).key] || AUTHOR_LABELS.unknown;
          const bodyMarkup = renderSafeMarkdown(m.text);
          const intentHtml = buildLiveIntentNoteHtml(m, calcs.length);
          const rv = responseViewHtml(m);
          // Older records without an original keep the 2C.0.2 math-source disclosure.
          const srcHtml = !rv.switchHtml && containsMathMarkup(m.text)
            ? `<details class="chat-src-details"><summary>Original text (as received)</summary><pre>${esc(m.text)}</pre></details>`
            : "";
          return `<div class="chat-bubble assistant">
            <div class="chat-author">${esc(authorLabel)}</div>
            ${badge}
            ${rv.switchHtml}
            <div class="chat-md" ${rv.view === "original" ? "hidden" : ""}>${bodyMarkup}</div>
            ${rv.originalHtml}
            ${srcHtml}
            ${intentHtml}
            ${calcHtml}
            ${basisDisclaimer}
            ${truncHtml}
            ${limitHtml}
            ${noCalcHtml}
            ${traceBarHtml}
          </div>`;
        })
        .join("");

      const samplePrompts = imported ? importExamples(snapshot) : liveExamplesForSnapshot(snapshot);
      const emptyStarters =
        (liveSession.messages || []).length === 0
          ? `<div class="starter-choices">
              <div class="starter-label">${imported ? "Suggested questions" : "Suggested wall questions"} (fills composer)</div>
              ${samplePrompts
                .slice(0, 3)
                .map(
                  (ex) =>
                    `<button type="button" class="choice-btn" data-live-fill="${esc(ex)}">${esc(ex)}</button>`,
                )
                .join("")}
            </div>`
          : "";

      const renewNeeded = imported && /^sharing_(model_changed|not_approved|source_changed|snapshot_expired|policy_changed)/.test(liveSession.errorCode || "");
      const revokedNote =
        imported && !liveSession.authorized
          ? `<div class="chat-notice">${esc(liveSession.notice || "Sharing revoked. Nothing more is sent.")} <button type="button" class="link" data-live-action="authorize">Review sharing to start a new conversation…</button></div>`
          : "";
      const errBanner = liveSession.error
        ? `<div class="form-error" role="alert">
            <div>${esc(liveSession.error)}</div>
            ${renewNeeded ? '<div class="buttons" style="margin-top:6px"><button type="button" class="p" data-live-action="renew">Review sharing for this model…</button></div>' : ""}
            ${
              spending.unknown_charge
                ? '<div class="buttons" style="margin-top:6px"><button type="button" class="p" data-live-action="reconcile">Acknowledge &amp; reconcile</button></div>'
                : ""
            }
          </div>`
        : "";

      const selectedHtml = imported ? selectedEvidenceHtml(liveStatus) : "";
      dom.chatFeed.innerHTML = `${msgHtml}${liveSession.authorized ? emptyStarters : ""}${selectedHtml}${revokedNote}${errBanner}`;
    }

    if (state.feedVersion !== _lastScrolledFeedVersion) {
      const wasNearBottom =
        !dom.rightScroll ||
        dom.rightScroll.scrollHeight -
          (dom.rightScroll.scrollTop + (dom.rightScroll.clientHeight || 0)) <
          160;
      _lastScrolledFeedVersion = state.feedVersion;
      if (dom.rightScroll && wasNearBottom) {
        const bubbles = dom.chatFeed.querySelectorAll(".chat-bubble, .chat-notice, .form-error");
        const lastEl = bubbles[bubbles.length - 1];
        if (lastEl) {
          lastEl.scrollIntoView({ block: "nearest" });
        } else {
          dom.rightScroll.scrollTop = 0;
        }
      }
    }
  }

  const sections = buildStudyDisclosureSections(snapshot, state, {
    includeObjective: false,
    includeUncovered: true,
  });
  dom.studyScroll.innerHTML = sections.join("");

  renderComposerDock(dom, state);
}

export function renderStudyPane(dom, state) {
  const { snapshot, demo, assistantMode } = state;
  if (!snapshot) {
    dom.action.innerHTML = "";
    if (dom.chatFeed) {
      dom.chatFeed.innerHTML = "";
      dom.chatFeed.hidden = true;
    }
    if (dom.assistantDock) dom.assistantDock.hidden = true;
    dom.studyScroll.innerHTML = "";
    return;
  }

  if (isLiveSource(snapshot) && assistantMode === "live") {
    renderLiveStudyPane(dom, state);
    return;
  }

  const study = snapshot.study || {};
  const wf = study.workflow || {
    tone: "teal",
    owner: "Inspect",
    headline: "Model inspection",
    summary: "",
  };

  // Non-demo path: loaded .tfea / .tfstudy files (strictly read-only, no fake transcript or dead composer)
  if (!demo) {
    if (dom.rightTitle) dom.rightTitle.textContent = "Study review";
    if (dom.rightDemoPill) dom.rightDemoPill.hidden = true;
    if (dom.activityBtn) dom.activityBtn.hidden = true;
    if (dom.chatFeed) {
      dom.chatFeed.hidden = true;
      dom.chatFeed.innerHTML = "";
    }
    if (dom.assistantDock) dom.assistantDock.hidden = true;

    const proposals = study.proposals || [];
    const openProposals = study.open_proposals || proposals.filter((p) => p.status === "proposed");
    const openProposal = openProposals[0] || null;

    if (openProposal) {
      dom.action.innerHTML = buildReadOnlyProposalCardHtml(openProposal, wf, state.index);
    } else {
      dom.action.innerHTML = `
        <div class="tag ${esc(wf.tone || "teal")}">${esc(wf.owner || "Inspect")}</div>
        <h2>${esc(wf.headline || "Inspecting model")}</h2>
        ${wf.summary ? `<p class="summary-text">${esc(normalizeUnits(wf.summary))}</p>` : ""}
        ${wf.next_action ? `<div class="next-step">${esc(wf.next_action)}</div>` : ""}
      `;
    }

    const fileNote = `
      <div class="study-section">
        <div class="info-banner">
          <b>Read-only file inspection · local only</b>
          <span>Select an object to see its Connections. Nothing is sent. To ask the assistant about this model, switch to <b>Assistant</b> in the header and review what may be shared first. The guided demo and the wall calculation tools remain limited to the two built-in wall samples.</span>
        </div>
      </div>
    `;
    const sections = buildStudyDisclosureSections(snapshot, state, {
      includeObjective: true,
      includeUncovered: true,
    });
    dom.studyScroll.innerHTML = `${fileNote}${sections.join("")}`;
    return;
  }

  // Built-in sample: Unified Study Assistant conversational workspace (Guided demo)
  if (dom.rightTitle) dom.rightTitle.textContent = "✧ Study assistant";
  if (dom.rightDemoPill) {
    dom.rightDemoPill.hidden = false;
    dom.rightDemoPill.textContent = "No live AI";
    dom.rightDemoPill.className = "pill pill-demo";
  }
  if (dom.clearConvBtn) dom.clearConvBtn.hidden = true;
  if (dom.activityBtn) dom.activityBtn.hidden = false;
  if (dom.chatFeed) dom.chatFeed.hidden = false;
  if (dom.assistantDock) dom.assistantDock.hidden = false;

  const objectiveText = extractObjectiveText(study);
  const currentQuestion = demo.currentQuestion ? String(demo.currentQuestion).trim() : "";
  const revLabel = study.revision != null ? revName(study.revision) : "baseline";
  dom.action.innerHTML = `
    <div class="assistant-context-bar">
      <div class="row wrap">
        <span class="pill pill-demo">Guided demo · no live AI</span>
        <span class="sub right">Source ${esc(revLabel)} unchanged</span>
      </div>
      ${objectiveText ? `<div class="context-objective"><b>Sample objective:</b> ${esc(objectiveText)}</div>` : ""}
      ${currentQuestion ? `<div class="context-question"><b>Current question:</b> ${esc(currentQuestion)}</div>` : ""}
    </div>
  `;

  // Rebuild chronological chat feed ONLY when conversation/card state or unit changes,
  // preserving scroll position and inline inputs during unrelated selection/resizing.
  const feedKey = `${state.feedVersion}|${state.tempUnit}|${demo.editing ? 1 : 0}|${demo.editError || ""}|${snapshot.geometry?.build_id || ""}`;
  if (feedKey !== _lastFeedRenderKey) {
    _lastFeedRenderKey = feedKey;
    const msgHtml = demo.messages
      .map((m) => {
        if (m.who === "notice") {
          return `<div class="chat-notice">${esc(m.text)}</div>`;
        }
        if (m.who === "user") {
          return `<div class="chat-bubble user">
            <div class="chat-author">You</div>
            <div class="chat-text">${esc(m.text)}</div>
          </div>`;
        }
        const extras = [];
        if (m.calculation) {
          extras.push(
            `<button type="button" class="link" data-action="open-method" data-calc-id="${esc(m.calculation.id)}">Show calculation ↗</button>`,
          );
        } else if (m.showMethodLink) {
          extras.push('<button type="button" class="link" data-action="open-method">Show calculation ↗</button>');
        }
        if (m.offerExamples) {
          extras.push(
            `<div class="inline-examples">${SCRIPTED_EXAMPLES.slice(0, 3)
              .map(
                (ex) =>
                  `<button type="button" class="chip-prompt" data-demo-prompt="${esc(ex)}">${esc(ex)}</button>`,
              )
              .join("")}</div>`,
          );
        }
        return `<div class="chat-bubble assistant">
          <div class="chat-author">✧ Guided assistant</div>
          <div class="chat-text">${esc(m.text)}</div>
          ${extras.join("")}
        </div>`;
      })
      .join("");

    const cardHtml = buildDemoDecisionCardHtml(demo, snapshot);
    dom.chatFeed.innerHTML = `${msgHtml}${cardHtml}`;

    if (demo.editing) {
      const hInput = dom.chatFeed.querySelector("#demo-h-input");
      if (hInput) hInput.focus();
    }

    if (state.feedVersion !== _lastScrolledFeedVersion) {
      _lastScrolledFeedVersion = state.feedVersion;
      if (dom.rightScroll) {
        const card = dom.chatFeed.querySelector("#active-decision-card");
        if (card) {
          card.scrollIntoView({ block: "nearest" });
        } else {
          dom.rightScroll.scrollTop = dom.rightScroll.scrollHeight;
        }
      }
    }
  }

  // Keep real unresolved warnings and Study details & budget reachable below the feed
  // (avoid duplicating the active top-edge coverage card when it is already front-and-center).
  const sections = buildStudyDisclosureSections(snapshot, state, {
    includeObjective: false,
    includeUncovered: demo.phase !== "coverage",
  });
  dom.studyScroll.innerHTML = sections.join("");

  renderComposerDock(dom, state);
}

/**
 * Surgically update the persistent composer dock status and selection attachment chip
 * WITHOUT replacing `#ask-input` or disturbing typed drafts, height, or focus.
 */
export function renderComposerDock(dom, state) {
  const inLive = isLiveSource(state.snapshot) && state.assistantMode === "live";
  if (!dom.assistantDock || (!state.demo && !inLive)) return;

  if (inLive) {
    const ls = state.liveSession || {};
    const cfg = state.liveStatus?.config || {};
    const spending = state.liveStatus?.spending || {};
    let text;
    let wait = false;
    if (!ls.authorized) {
      text = isImportSource(state.snapshot)
        ? "Local only · review sharing above before sending a question"
        : "Authorize live session above before sending a question";
      wait = true;
    } else if (ls.busy) {
      text = `Waiting for ${executionPathInfo(state.liveStatus).live ? "OpenRouter" : executionPathInfo(state.liveStatus).short.toLowerCase()}…`;
      wait = true;
    } else if (ls.status === "clarification_needed") {
      text = "Your clarification needed · reply below";
      wait = true;
    } else if (ls.status === "answer_ready") {
      text = "Answer ready · inspect evidence or ask a follow-up";
    } else if (ls.status === "partial") {
      text = "Partial result · response was truncated or interrupted";
      wait = true;
    } else if (ls.status === "refusal") {
      text = "Provider declined · rephrase or ask another question";
      wait = true;
    } else if (ls.status === "stopped") {
      text = "Stopped · ask another question or inspect prior evidence";
      wait = true;
    } else if (ls.status === "error") {
      text = "Couldn’t complete · your draft is preserved";
      wait = true;
    } else {
      text = "Ready · ask about this wall or attach an object";
    }

    if (dom.dockStatus) dom.dockStatus.classList.toggle("wait", wait);
    if (dom.dockStatusText) dom.dockStatusText.textContent = text;
    if (dom.returnReviewBtn) dom.returnReviewBtn.hidden = true;
    if (dom.stopBtn) {
      dom.stopBtn.hidden = !ls.busy;
      dom.stopBtn.disabled = false;
    }
    if (dom.askInput) {
      dom.askInput.placeholder = ls.authorized
        ? isImportSource(state.snapshot)
          ? "Ask about this model (e.g. “Which boundaries have no explicit condition?”)…"
          : "Ask about the wall (e.g. “What connects these parts?”)…"
        : "Authorize live session above to ask a question…";
      dom.askInput.disabled = !ls.authorized;
    }
    if (dom.sendBtn) {
      dom.sendBtn.disabled = !ls.authorized || Boolean(ls.busy);
    }
    if (dom.examplesBtn) {
      dom.examplesBtn.disabled = !ls.authorized || Boolean(ls.busy);
      dom.examplesBtn.title = "Fill composer with an example wall question";
    }
  } else {
    const demo = state.demo;
    const statusMap = {
      ready: { text: "Your turn · ask about the model or preview a conductance", wait: false },
      coverage: { text: "Your turn · confirm the unassigned top-edge assumption", wait: true },
      coverage_stopped: { text: "Stopped · top edge left unresolved", wait: true },
      clarify: { text: "Your turn · clarify your goal", wait: true },
      review: { text: "Your turn · review demo proposal (source unchanged)", wait: true },
      applied: { text: "Your turn · run analytical comparison or undo", wait: false },
      compared: { text: "Analytical comparison ready · inspect results or undo", wait: false },
      declined: { text: "Declined in demo · ask another question", wait: false },
    };
    const info = statusMap[demo.phase] || statusMap.ready;

    if (dom.dockStatus) {
      dom.dockStatus.classList.toggle("wait", Boolean(info.wait));
    }
    if (dom.dockStatusText) {
      dom.dockStatusText.textContent = info.text;
    }
    if (dom.stopBtn) dom.stopBtn.hidden = true;
    if (dom.askInput) {
      dom.askInput.disabled = false;
      dom.askInput.placeholder = "Ask about the wall or type “Set h to 1500”…";
    }
    if (dom.sendBtn) dom.sendBtn.disabled = false;
    if (dom.examplesBtn) {
      dom.examplesBtn.disabled = false;
      dom.examplesBtn.title = "Show supported scripted requests";
    }
    if (dom.returnReviewBtn) {
      const hasDecision = !["ready", "declined"].includes(demo.phase);
      dom.returnReviewBtn.hidden = !hasDecision;
      dom.returnReviewBtn.textContent =
        demo.phase === "review"
          ? "Return to review ↓"
          : demo.phase === "coverage"
            ? "Show warning ↓"
            : demo.phase === "clarify"
              ? "Show question ↓"
              : "Show decision ↓";
    }
  }

  // Multi-reference chips in live mode (AD-09, AD-10, C09); single chip in Guided demo
  if (inLive) {
    const pinned = Array.isArray(state.attachedObjects) ? state.attachedObjects : [];
    const selectedObj =
      state.selectedId && state.index
        ? state.index.objectsById.get(state.selectedId) || null
        : null;
    if (dom.refChips) {
      if (pinned.length) {
        dom.refChips.hidden = false;
        dom.refChips.innerHTML = pinned
          .map((r) => {
            // 2C.1: a reference whose ID is not in the loaded snapshot is never rebound
            // silently; it stays visible as unresolved with an explicit rebind action.
            if (state.index && !state.index.objectsById.has(r.id)) {
              const canRebind = selectedObj && selectedObj.kind === r.kind;
              return `<span class="ref-chip stale" title="This ID does not exist in the loaded snapshot. It is not rebound automatically; sending is blocked until you rebind or remove it."><span>Unresolved reference: ${esc(r.name)}</span>${
                canRebind
                  ? `<button type="button" class="link" data-rebind-ref="${esc(r.id)}">Rebind to selected ${esc(selectedObj.name)}</button>`
                  : ""
              }<button type="button" class="ref-chip-x" data-remove-ref="${esc(r.id)}" aria-label="Remove reference ${esc(r.name)}">×</button></span>`;
            }
            return `<span class="ref-chip"><span>${esc(r.name)}</span><button type="button" class="ref-chip-x" data-remove-ref="${esc(r.id)}" aria-label="Remove reference ${esc(r.name)}">×</button></span>`;
          })
          .join("");
      } else {
        dom.refChips.hidden = true;
        dom.refChips.innerHTML = "";
      }
    }
    if (dom.attachChip) {
      if (selectedObj) {
        const already = pinned.some((r) => r.id === selectedObj.id);
        dom.attachChip.disabled = already;
        dom.attachChip.classList.toggle("attached", already);
        dom.attachChip.textContent = already
          ? `✓ Referenced: ${selectedObj.name}`
          : `+ Add reference: ${selectedObj.name}`;
        dom.attachChip.title = already
          ? `${selectedObj.name} is already pinned for the next question`
          : `Pin ${selectedObj.name} as an explicit reference (independent of later selection clicks)`;
      } else {
        dom.attachChip.disabled = true;
        dom.attachChip.classList.remove("attached");
        dom.attachChip.textContent = "+ Select an object to reference";
        dom.attachChip.title = "Select an object in the drawing or explorer to add it as a reference";
      }
    }
  } else {
    if (dom.refChips) {
      dom.refChips.hidden = true;
      dom.refChips.innerHTML = "";
    }
    if (dom.attachChip) {
      const attachedObj =
        state.attachedId && state.index
          ? state.index.objectsById.get(state.attachedId) || null
          : null;
      const selectedObj =
        state.selectedId && state.index
          ? state.index.objectsById.get(state.selectedId) || null
          : null;

      if (attachedObj) {
        dom.attachChip.disabled = false;
        dom.attachChip.classList.add("attached");
        dom.attachChip.textContent = `Attached: ${attachedObj.name} ×`;
        dom.attachChip.title = `Attached object: ${attachedObj.name} (click to remove)`;
      } else if (selectedObj) {
        dom.attachChip.disabled = false;
        dom.attachChip.classList.remove("attached");
        dom.attachChip.textContent = `+ Attach ${selectedObj.name}`;
        dom.attachChip.title = `Attach ${selectedObj.name} to your next question`;
      } else {
        dom.attachChip.disabled = true;
        dom.attachChip.classList.remove("attached");
        dom.attachChip.textContent = "+ Select an object to attach";
        dom.attachChip.title = "Select an object in the drawing or explorer to attach it";
      }
    }
  }
}

export function renderFooter(dom, state) {
  const { snapshot, demo, assistantMode, liveStatus, liveSession } = state;
  if (!snapshot) {
    dom.status.textContent = state.error
      ? "● Snapshot error"
      : "● Loading snapshot…";
    dom.basisSummary.textContent = "";
    return;
  }
  const meta = snapshot.meta || {};
  const buildShort = shortBuildId(snapshot.geometry?.build_id);
  const inLive = isLiveSource(snapshot) && assistantMode === "live";
  dom.status.textContent = inLive
    ? `● ${executionPathInfo(liveStatus).short} · build ${buildShort}`
    : demo
      ? `● Guided demo · build ${buildShort}`
      : `● Live snapshot · build ${buildShort}`;

  // 2C.2A: the analysis kind is already named first; do not repeat "Axisymmetric".
  const depthText =
    meta.depth_m != null
      ? `${formatNumber(meta.depth_m * 1000, 4)} mm depth`
      : meta.analysis === "axisymmetric"
        ? "r–z section, full 360°"
        : "Depth varies by region";
  const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : "");
  const modeSuffix = inLive
    ? " · Read-only · No FEM solve"
    : demo
      ? " · No live AI · No FEM solve"
      : "";
  dom.basisSummary.textContent = `${cap(meta.analysis || "planar")} · ${depthText} · ${cap(meta.solution_kind || "steady")} · ${meta.internal_units || "SI"}${modeSuffix}`;
}

export function openModal(dom, title, bodyHtml) {
  dom.modalTitle.textContent = title;
  dom.modalBody.innerHTML = bodyHtml;
  if (!dom.modal.open) dom.modal.showModal();
  dom.modal.scrollTop = 0;
}

export function buildMethodModalContent(
  snapshot,
  demo,
  tempUnit,
  explicitEvidence = null,
  { missingCalcId = null } = {},
) {
  if (missingCalcId && !explicitEvidence) {
    return {
      title: "Calculation unavailable",
      html: `<p>Recorded calculation <span class="mono">${esc(missingCalcId)}</span> is no longer available in this session. No other calculation was substituted.</p>`,
    };
  }
  let evidence = explicitEvidence;

  // When no message-specific evidence is supplied (e.g. Evidence panel Method ↗),
  // describe the currently displayed evidence: active comparison or current baseline.
  if (!evidence) {
    if (demo?.comparison?.evidence) {
      evidence = demo.comparison.evidence;
    } else {
      const a = demo?.analytical || extractAnalyticalModel(snapshot);
      if (!a) {
        return {
          title: "Analytical method",
          html: "<p>Analytical 1D steady conduction is unavailable for this model because required resolved geometry, constant conductivity, or opposite fixed-temperature faces are not present.</p>",
        };
      }
      const baseCalc = compute1DConduction(a, a.baseline_h_W_m2K);
      const rev = demo?.sourceRevision ?? snapshot?.study?.revision ?? null;
      const revTag = rev != null ? revName(rev) : "baseline";
      const hasUnassignedEdge = a.uncoveredObjs.length > 0;
      evidence = {
        id: null,
        kind: "baseline",
        label: `Source baseline (${revTag}: h = ${formatNumber(baseCalc.h_W_m2K, 6)} W/(m²·K))`,
        sourceRevision: rev,
        inputs: {
          leftPart: a.leftPart,
          rightPart: a.rightPart,
          contactName: a.contact.name,
          area_m2: a.area_m2,
          height_m: a.height_m,
          depth_m: a.depth_m,
          T_left_K: a.T_left_K,
          T_right_K: a.T_right_K,
          T_hot_K: a.T_hot_K,
          T_cold_K: a.T_cold_K,
          uncoveredCount: a.uncoveredObjs.length,
          uncoveredEdgeGroups: a.uncoveredEdgeGroups,
        },
        assumptions: {
          hasUnassignedEdge,
          topEdgeAssumed: false,
          boundaryBasis: hasUnassignedEdge
            ? `Current 1D steady conduction formulation assumes zero heat flux along the ${plural(a.uncoveredEdgeGroups || 1, "unassigned physical edge")} (${plural(a.uncoveredObjs.length, "segment")}; implicit q = 0, not explicitly assigned insulation).`
            : "Both horizontal edges have explicitly assigned adiabatic conditions (q = 0 W/m²).",
        },
        primary: baseCalc,
        baseline: null,
      };
    }
  }

  const inp = evidence.inputs;
  const shown = evidence.primary;
  const baseRef = evidence.baseline;
  const revTag = evidence.sourceRevision != null ? revName(evidence.sourceRevision) : "baseline";
  const targetLabel = evidence.targetName || inp.contactName || "Joint";
  const provenanceNote = explicitEvidence
    ? `<p class="sub"><b>Recorded evidence:</b> Opened from its original conversation message (source ${esc(revTag)}; independent of any later proposal, comparison, or selection).</p>`
    : "";
  const executedCaseNote = evidence.executedCase
    ? `<p><b>Executed case:</b> ${esc(evidence.executedCase)}</p>`
    : "";
  const basisNoteModal = evidence.assistantBasisNote
    ? `<p class="basis-attr-note"><b>Assistant-stated applicability:</b> ${esc(evidence.assistantBasisNote)} <i>(Attributed to assistant; ThermalFEA evaluated only the literal case above.)</i></p>`
    : "";
  const baselineRefNote = baseRef
    ? `<p><b>Compared against source baseline (${esc(revTag)}):</b> h = ${esc(formatNumber(baseRef.h_W_m2K, 6))} W/(m²·K), Q = ${esc(baseRef.Q_W.toFixed(2))} W, Joint temperature drop = ${esc(baseRef.dT_joint_K.toFixed(2))} K, R_total = ${esc(baseRef.R_total_K_W.toFixed(6))} K/W.</p>`
    : "";

  return {
    title: "1D steady estimate · No FEM solve",
    html: `
      <p>${esc(formatAnalyticalUnitsNote())}</p>
      ${provenanceNote}
      ${executedCaseNote}
      ${basisNoteModal}
      <p><b>Target:</b> ${esc(targetLabel)} · <b>Reference revision:</b> ${esc(revTag)}</p>
      <p><b>Boundary assumption:</b> ${esc(evidence.assumptions.boundaryBasis)}</p>
      <p><b>Displayed calculation:</b> ${esc(evidence.label)}</p>
      ${baselineRefNote}
      <pre class="formula-box">A = height × depth
R_joint = 1 / (h × A)
R_total = L_hot / (k_hot × A) + R_joint + L_cold / (k_cold × A)
Q = (T_hot − T_cold) / R_total
ΔT_joint = Q × R_joint</pre>
      <table>
        <tr><th>Quantity</th><th>Value</th></tr>
        <tr><td>Boundary temperatures</td><td>${esc(formatTemp(inp.T_left_K, tempUnit))} → ${esc(formatTemp(inp.T_right_K, tempUnit))} (ΔT = ${esc(formatNumber(Math.abs(inp.T_left_K - inp.T_right_K), 4))} K)</td></tr>
        <tr><td>Flow area A</td><td>${esc(formatMeasure(inp.area_m2, "m²"))} (${esc(formatNumber(inp.height_m * 1000, 4))} × ${esc(formatNumber(inp.depth_m * 1000, 4))} mm)</td></tr>
        <tr><td>${esc(inp.leftPart.name)} resistance L/(kA)</td><td>${esc(shown.R_left_K_W.toFixed(6))} K/W (L = ${esc(formatNumber(inp.leftPart.width_m * 1000, 4))} mm, k = ${esc(formatNumber(inp.leftPart.k_W_mK, 4))} W/(m·K))</td></tr>
        <tr><td>${esc(inp.contactName)} resistance 1/(hA)</td><td>${esc(shown.R_joint_K_W.toFixed(6))} K/W (h = ${esc(formatNumber(shown.h_W_m2K, 6))} W/(m²·K))</td></tr>
        <tr><td>${esc(inp.rightPart.name)} resistance L/(kA)</td><td>${esc(shown.R_right_K_W.toFixed(6))} K/W (L = ${esc(formatNumber(inp.rightPart.width_m * 1000, 4))} mm, k = ${esc(formatNumber(inp.rightPart.k_W_mK, 4))} W/(m·K))</td></tr>
        <tr><td>Total wall resistance R_total</td><td><b>${esc(shown.R_total_K_W.toFixed(6))} K/W</b></td></tr>
        <tr><td>Heat rate Q</td><td><b>${esc(shown.Q_W.toFixed(2))} W</b></td></tr>
        <tr><td>Interface temperatures</td><td>${esc(formatTemp(shown.T_left_joint_K, tempUnit))} → ${esc(formatTemp(shown.T_right_joint_K, tempUnit))}</td></tr>
        <tr><td>Joint temperature drop ΔT</td><td><b>${esc(shown.dT_joint_K.toFixed(2))} K</b></td></tr>
      </table>
      <p class="sub" style="margin-top:10px">All inputs are stored in SI units from the active backend snapshot. Display temperature units convert absolute temperatures only; ΔT, resistance, and conductance remain in kelvin.</p>
    `,
  };
}

function formatBytes(n) {
  const num = Number(n);
  if (!Number.isFinite(num) || num < 0) return "0 B";
  if (num < 1024) return `${Math.round(num)} B`;
  return `${(num / 1024).toFixed(1)} KiB`;
}

function formatTokWithCoverage(val, knownCalls, totalCalls) {
  if (typeof val !== "number" || !Number.isFinite(val)) return "Unavailable";
  const base = formatNumber(val, 6);
  if (totalCalls > 0 && knownCalls < totalCalls) {
    return `${base} reported (${knownCalls} of ${totalCalls} calls)`;
  }
  return base;
}

function buildInputContextHtml(ctx, { headingLabel, showPreviews = true } = {}) {
  if (!ctx || !Array.isArray(ctx.categories) || !ctx.categories.length) return "";
  const repTok = ctx.reported_prompt_tokens;
  const tokHead =
    typeof repTok === "number" && Number.isFinite(repTok)
      ? `${formatNumber(repTok, 6)} reported input tokens`
      : "sizes only (input tokens unavailable)";
  const rows = ctx.categories
    .map((cat) => {
      const estStr =
        typeof cat.estimated_tokens === "number" && Number.isFinite(cat.estimated_tokens)
          ? formatNumber(cat.estimated_tokens, 6)
          : "—";
      const pctStr =
        typeof cat.share_pct === "number" && Number.isFinite(cat.share_pct)
          ? `${cat.share_pct.toFixed(1)}%`
          : "0.0%";
      let contentCell = "";
      if (showPreviews) {
        if (cat.preview_omitted) {
          contentCell = `<td><span class="sub">Omitted — ${esc(cat.description || "internal")}</span></td>`;
        } else if (cat.preview) {
          contentCell = `<td><details class="act-prev-details"><summary>Preview (${esc(formatBytes(cat.bytes))})</summary><pre class="act-preview">${esc(cat.preview)}</pre></details></td>`;
        } else {
          contentCell = `<td><span class="sub">${esc(cat.description || "None")}</span></td>`;
        }
      }
      return `<tr>
        <td><b>${esc(cat.label)}</b></td>
        <td class="num">${esc(estStr)}</td>
        <td class="num">${esc(formatBytes(cat.bytes))}</td>
        <td class="num">${esc(pctStr)}</td>
        ${contentCell}
      </tr>`;
    })
    .join("");
  const noteText = ctx.method_note || ctx.note || "";
  return `
    <details class="act-ctx-details">
      <summary>${esc(headingLabel || "Input context")} · ${esc(tokHead)} · ${esc(formatBytes(ctx.total_bytes))}</summary>
      <div class="act-ctx-body">
        ${noteText ? `<p class="sub">${esc(noteText)}</p>` : ""}
        <table class="act-ctx-table">
          <thead><tr><th>Category</th><th class="num">Est. tokens</th><th class="num">Bytes</th><th class="num">Share</th>${showPreviews ? "<th>Content</th>" : ""}</tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </details>
  `;
}

function buildToolAttemptHtml(att) {
  const status = String(att.status || (att.ok ? "ok" : "rejected"));
  const statusCls =
    status === "ok"
      ? "pill-resolved"
      : status === "skipped"
        ? "pill-implicit"
        : "pill-warn";
  const statusLabel =
    status === "ok" ? "ok" : status === "skipped" ? "skipped (limit)" : "rejected";
  const calcBtn = att.calculation_id
    ? `<button type="button" class="link" data-action="open-method" data-calc-id="${esc(att.calculation_id)}">Show calculation ↗</button>`
    : "";
  const recoveryHtml = att.recovery
    ? `<div class="act-recovery ${esc(att.recovery.status || "unresolved")}">${esc(att.recovery.summary || "")}</div>`
    : "";

  const subArgs = att.submitted_args || {};
  const subKeys = Object.keys(subArgs);
  const argsList = subKeys.length
    ? subKeys
        .map((k) => `<span class="mono">${esc(k)}=${esc(JSON.stringify(subArgs[k]))}</span>`)
        .join(" · ")
    : '<span class="sub">None</span>';
  const omitted = Array.isArray(att.omitted_args) && att.omitted_args.length
    ? `<div class="act-detail-line"><span class="sub">Omitted defaults:</span> <span class="mono">${esc(att.omitted_args.join(", "))}</span></div>`
    : "";
  const unknown = Array.isArray(att.unknown_keys) && att.unknown_keys.length
    ? `<div class="act-detail-line"><span class="sub">Unsupported keys:</span> <span class="mono">${esc(att.unknown_keys.join(", "))}</span></div>`
    : "";
  const argsNote = att.args_note
    ? `<div class="act-detail-line"><span class="sub">Argument note:</span> ${esc(att.args_note)}</div>`
    : "";
  const resLines = Array.isArray(att.result_lines) && att.result_lines.length
    ? `<ul class="act-res-list">${att.result_lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>`
    : "";
  const jsonPreview = att.result_preview
    ? `<details class="act-prev-details"><summary>Sanitized JSON result${att.result_truncated ? " (truncated)" : ""}</summary><pre class="act-preview">${esc(att.result_preview)}</pre></details>`
    : "";

  return `
    <div class="act-attempt ${esc(status)}">
      <div class="row wrap act-attempt-head">
        <span class="mono"><b>#${Number(att.attempt_index || 0)}</b> ${esc(att.tool || "tool")}</span>
        <span class="pill ${statusCls}">${esc(statusLabel)}</span>
        <span class="sub">${esc(att.summary || "")}</span>
        <span class="sub right">${esc(String(att.elapsed_ms ?? 0))} ms</span>
        ${calcBtn}
      </div>
      ${recoveryHtml}
      <details class="act-attempt-details">
        <summary>Arguments &amp; result</summary>
        <div class="act-attempt-body">
          <div class="act-detail-line"><b>Submitted arguments:</b> ${argsList}</div>
          ${omitted}
          ${unknown}
          ${argsNote}
          ${resLines}
          ${jsonPreview}
        </div>
      </details>
    </div>
  `;
}

function buildQuestionTraceGroupHtml(trace, idx, isOpen) {
  const sum = trace.summary || {};
  const counts = trace.counts || {};
  const limits = trace.limits || {};
  const nCalls = Number(counts.provider_calls || 0);
  const maxCalls = Number(limits.max_provider_calls || 3);
  const toolAtt = Number(counts.tool_attempts || 0);
  const maxTools = Number(limits.max_tool_calls || 4);
  const rejected = Number(counts.tool_rejected || 0);
  const skipped = Number(counts.tool_skipped || 0);
  const revTag = trace.source_revision != null ? revName(trace.source_revision) : "baseline";
  const status = String(trace.status || "unknown");
  const statusCls =
    status === "answer_ready"
      ? "pill-resolved"
      : status === "partial" || status === "stopped"
        ? "pill-implicit"
        : "pill-warn";
  const qShort =
    String(trace.question || "").length > 110
      ? `${String(trace.question).slice(0, 109)}…`
      : String(trace.question || "(question)");
  const attachedBadge = trace.attached_object
    ? `<span class="pill pill-demo">Attached: ${esc(trace.attached_object.name || trace.attached_object.id)}</span>`
    : "";
  const modelsText =
    Array.isArray(trace.models_reported) && trace.models_reported.length
      ? trace.models_reported.join(", ")
      : "No model call completed";
  const compactLine = formatCompactQuestionSummary(trace);

  let costDisplay = "Unknown";
  if (typeof sum.cost_usd === "number" && Number.isFinite(sum.cost_usd)) {
    const prefix = sum.cost_approximate ? "≈ " : "";
    costDisplay = `${prefix}${formatUsd(sum.cost_usd)}`;
    if (!sum.cost_complete && nCalls > 0) {
      costDisplay += ` (${sum.cost_known_calls || 0} of ${nCalls} calls reported)`;
    }
  }

  const notices = [];
  if (trace.incomplete) {
    notices.push(
      `<div class="act-banner warn"><b>Incomplete execution:</b> ${esc(trace.error || trace.termination || "This question ended before a full final answer.")}</div>`,
    );
  }
  if (trace.limit_notice) {
    notices.push(`<div class="act-banner">${esc(trace.limit_notice)}</div>`);
  }

  const fmtTok = (v) =>
    typeof v === "number" && Number.isFinite(v) ? formatNumber(v, 6) : "Unavailable";

  const invHtml = (trace.invocations || [])
    .map((inv) => {
      const fin = inv.finish_reason || "unknown";
      const finCls =
        fin === "length"
          ? "pill-implicit"
          : fin === "error" || fin === "content_filter" || fin === "refusal"
            ? "pill-warn"
            : "pill-unavail";
      const invCost =
        typeof inv.cost_usd === "number" && Number.isFinite(inv.cost_usd)
          ? formatUsd(inv.cost_usd)
          : "Unknown";
      const maxOut =
        typeof inv.max_output_tokens === "number" && Number.isFinite(inv.max_output_tokens)
          ? formatNumber(inv.max_output_tokens, 6)
          : "Unavailable";
      const utilStr =
        typeof inv.output_utilization_pct === "number" &&
        Number.isFinite(inv.output_utilization_pct)
          ? `${inv.output_utilization_pct.toFixed(1)}%`
          : "Unavailable";
      const hasReason =
        typeof inv.reasoning_tokens === "number" && Number.isFinite(inv.reasoning_tokens);
      const hasNonReason =
        typeof inv.non_reasoning_completion_tokens === "number" &&
        Number.isFinite(inv.non_reasoning_completion_tokens);
      const reasonStr = hasReason ? fmtTok(inv.reasoning_tokens) : "Unavailable";
      const nonReasonStr = hasNonReason ? fmtTok(inv.non_reasoning_completion_tokens) : "Unavailable";
      const errRow = inv.error
        ? `<div class="act-banner warn">${esc(inv.error)}</div>`
        : "";
      const ctxHtml = buildInputContextHtml(inv.input_context, {
        headingLabel: "Input context",
        showPreviews: true,
      });
      const attemptsHtml =
        Array.isArray(inv.tool_attempts) && inv.tool_attempts.length
          ? `<div class="act-attempts-list">${inv.tool_attempts.map(buildToolAttemptHtml).join("")}</div>`
          : "";
      return `
        <div class="act-inv">
          <div class="row wrap act-inv-head">
            <b>Model call #${Number(inv.invocation_index || 0)}</b>
            <span class="mono">${esc(inv.model || "unknown")}</span>
            <span class="pill ${finCls}">${esc(fin)}</span>
            <span class="sub right">${esc(formatDurationMs(inv.elapsed_ms))} · ${esc(invCost)}</span>
          </div>
          <div class="act-inv-meta">
            <span>Input: <b>${esc(fmtTok(inv.prompt_tokens))}</b></span>
            <span>Output: <b>${esc(fmtTok(inv.completion_tokens))}</b> / ${esc(maxOut)} (${esc(utilStr)})</span>
            <span>Reasoning: <b>${esc(reasonStr)}</b></span>
            <span title="Non-reasoning completion tokens may include tool arguments as well as reply text">Non-reasoning: <b>${esc(nonReasonStr)}</b></span>
          </div>
          ${errRow}
          ${ctxHtml}
          ${attemptsHtml}
        </div>
      `;
    })
    .join("");

  const cumCtxHtml = buildInputContextHtml(trace.cumulative_input_context, {
    headingLabel: `Cumulative input context (${nCalls} call${nCalls === 1 ? "" : "s"})`,
    showPreviews: false,
  });

  return `
    <details class="act-q-group" data-request-id="${esc(trace.request_id || "")}" ${isOpen ? "open" : ""}>
      <summary class="act-q-summary">
        <div class="row wrap" style="gap:6px">
          <b>Q${idx + 1}:</b>
          <span class="act-q-text">${esc(qShort)}</span>
          ${attachedBadge}
          <span class="pill ${statusCls} right">${esc(status)}</span>
        </div>
        <div class="act-q-sub">
          <span>${esc(compactLine)}</span>
          <span class="sub">${esc(trace.model_name || "Wall")} (${esc(revTag)}) · <span class="mono">${esc(modelsText)}</span></span>
        </div>
      </summary>
      <div class="act-q-body">
        ${notices.join("")}
        <div class="act-totals-grid">
          <div class="act-stat"><span>Model calls</span><b>${nCalls} / ${maxCalls}</b></div>
          <div class="act-stat"><span>Tool attempts</span><b>${toolAtt} / ${maxTools}${rejected ? ` (${rejected} rejected)` : ""}${skipped ? ` · ${skipped} skipped` : ""}</b></div>
          <div class="act-stat"><span>Input tokens</span><b>${esc(formatTokWithCoverage(sum.prompt_tokens, sum.prompt_tokens_calls || 0, nCalls))}</b></div>
          <div class="act-stat"><span>Completion tokens</span><b>${esc(formatTokWithCoverage(sum.completion_tokens, sum.completion_tokens_calls || 0, nCalls))}</b></div>
          <div class="act-stat"><span>Reasoning tokens</span><b>${esc(formatTokWithCoverage(sum.reasoning_tokens, sum.reasoning_tokens_calls || 0, nCalls))}</b></div>
          <div class="act-stat" title="Non-reasoning completion tokens may include tool call arguments as well as reply text"><span>Non-reasoning</span><b>${esc(formatTokWithCoverage(sum.non_reasoning_completion_tokens, sum.non_reasoning_calls || 0, nCalls))}</b></div>
          <div class="act-stat"><span>Reported cost</span><b>${esc(costDisplay)}</b></div>
          <div class="act-stat"><span>Provider time</span><b>${esc(formatDurationMs(sum.provider_time_ms))}</b></div>
          <div class="act-stat"><span>Tool time</span><b>${esc(formatDurationMs(sum.tool_time_ms))}</b></div>
          <div class="act-stat"><span>Question elapsed</span><b>${esc(formatDurationMs(sum.question_elapsed_ms))}</b></div>
        </div>
        ${cumCtxHtml}
        <div class="act-inv-list">${
          invHtml ||
          (trace.termination === "stopped_client_abort"
            ? '<p class="sub">Stopped locally while waiting for the server; per-call diagnostics were unavailable and upstream activity may still have occurred.</p>'
            : '<p class="sub">No provider calls were dispatched for this question.</p>')
        }</div>
      </div>
    </details>
  `;
}

function formatServerTokenSummary(spending) {
  const nCalls = Number(spending.provider_calls || 0);
  const ptCalls =
    typeof spending.prompt_tokens_calls === "number" ? spending.prompt_tokens_calls : nCalls;
  const ctCalls =
    typeof spending.completion_tokens_calls === "number" ? spending.completion_tokens_calls : nCalls;
  const rtCalls =
    typeof spending.reasoning_tokens_calls === "number" ? spending.reasoning_tokens_calls : nCalls;
  const inStr =
    nCalls === 0
      ? "0 input"
      : `${formatTokWithCoverage(spending.prompt_tokens, ptCalls, nCalls)} input`;
  const outStr =
    nCalls === 0
      ? "0 completion"
      : `${formatTokWithCoverage(spending.completion_tokens, ctCalls, nCalls)} completion`;
  const reasonStr =
    typeof spending.reasoning_tokens === "number" && Number.isFinite(spending.reasoning_tokens)
      ? ` (${formatTokWithCoverage(spending.reasoning_tokens, rtCalls, nCalls)} reasoning)`
      : "";
  return `${inStr} / ${outStr}${reasonStr} tokens`;
}

export function buildActivityModalContent(
  demo,
  snapshot,
  { assistantMode = "demo", liveSession = null, liveStatus = null, focusRequestId = null } = {},
) {
  if (assistantMode === "live" && isLiveSource(snapshot)) {
    const revLabel = snapshot?.study?.revision != null ? revName(snapshot.study.revision) : "baseline";
    const spending = liveStatus?.spending || {};
    const cfg = liveStatus?.config || {};
    const traces = Array.isArray(liveSession?.traces) ? liveSession.traces : [];
    const spendText = spending.unknown_charge
      ? "Unknown — reconcile required"
      : formatUsd(typeof spending.spent_usd === "number" ? spending.spent_usd : 0);
    const serverTokSummary = formatServerTokenSummary(spending);

    if (traces.length > 0) {
      let convCalls = 0;
      let convCostSum = 0;
      let convCostKnown = 0;
      for (const tr of traces) {
        const c = Number(tr.counts?.provider_calls || 0);
        convCalls += c;
        if (typeof tr.summary?.cost_usd === "number" && Number.isFinite(tr.summary.cost_usd)) {
          convCostSum += tr.summary.cost_usd;
          convCostKnown += Number(tr.summary.cost_known_calls || 0);
        }
      }
      const convCostText =
        convCostKnown === 0
          ? "Unknown"
          : convCostKnown < convCalls
            ? `≈ ${formatUsd(convCostSum)} (${convCostKnown}/${convCalls} calls)`
            : `${convCostKnown > 1 ? "≈ " : ""}${formatUsd(convCostSum)}`;

      const hasFocusMatch =
        Boolean(focusRequestId) && traces.some((t) => t.request_id === focusRequestId);
      const groupsHtml = traces
        .map((tr, i) => {
          const isOpen = hasFocusMatch
            ? tr.request_id === focusRequestId
            : i === traces.length - 1;
          return buildQuestionTraceGroupHtml(tr, i, isOpen);
        })
        .join("");

      return {
        title: `${executionPathInfo(liveStatus).short} activity`,
        html: `
          <p>Retrospective per-question execution log (source <b>${esc(revLabel)}</b> unchanged). Private reasoning content, hidden system prompts, and credentials are never recorded or displayed. Inspecting details never re-executes calls.</p>
          <div class="act-scope-bar">
            <div><b>Current conversation:</b> ${traces.length} question(s) · ${convCalls} model call(s) · Reported spend: <b>${esc(convCostText)}</b></div>
            <div class="sub"><b>Cumulative server total</b> (across resets &amp; sample switches): ${Number(spending.provider_calls || 0)} model call(s) · ${esc(serverTokSummary)} · Reported spend: <b>${esc(spendText)}</b></div>
          </div>
          <div class="act-groups">${groupsHtml}</div>
        `,
      };
    }

    // Legacy flat fallback when no structured traces are populated yet
    const items = liveSession?.activity || [];
    const fmtTok = (v) =>
      typeof v === "number" && Number.isFinite(v) ? formatNumber(v, 6) : "Unavailable";
    const rows = items.length
      ? items
          .map((item, idx) => {
            if (item.kind === "tool") {
              return `<tr>
                <td>${idx + 1}</td>
                <td><span class="mono">${esc(item.tool || "tool")}</span></td>
                <td>${esc(item.description || "")}${item.target ? `<br><small>Target: ${esc(item.target)}</small>` : ""}</td>
                <td><span class="pill ${item.ok ? "pill-resolved" : "pill-warn"}">${esc(item.outcome || "ok")}</span></td>
                <td>${esc(String(item.elapsed_ms ?? 0))} ms</td>
              </tr>`;
            }
            const costStr =
              typeof item.cost_usd === "number" && Number.isFinite(item.cost_usd)
                ? formatUsd(item.cost_usd)
                : "Unknown";
            const finishReason = item.finish_reason || item.outcome || "unknown";
            const finishCls =
              finishReason === "length"
                ? "pill-implicit"
                : finishReason === "error" || finishReason === "content_filter" || finishReason === "refusal"
                  ? "pill-warn"
                  : "pill-unavail";
            const maxOut =
              typeof item.max_output_tokens === "number" && Number.isFinite(item.max_output_tokens)
                ? formatNumber(item.max_output_tokens, 6)
                : "Unavailable";
            const utilStr =
              typeof item.output_utilization_pct === "number" &&
              Number.isFinite(item.output_utilization_pct)
                ? `${item.output_utilization_pct.toFixed(1)}%`
                : "Unavailable";
            const hasReason =
              typeof item.reasoning_tokens === "number" && Number.isFinite(item.reasoning_tokens);
            const hasNonReason =
              typeof item.non_reasoning_completion_tokens === "number" &&
              Number.isFinite(item.non_reasoning_completion_tokens);
            const reasonLine = hasReason
              ? `Reasoning: ${fmtTok(item.reasoning_tokens)} · Non-reasoning: ${hasNonReason ? fmtTok(item.non_reasoning_completion_tokens) : "Unavailable"}`
              : "Reasoning: Unavailable · Non-reasoning: Unavailable";
            return `<tr>
              <td>${idx + 1}</td>
              <td><span class="pill ${executionPathInfo(liveStatus).live ? "pill-live" : "pill-fixture"}">Provider</span></td>
              <td>${esc(item.description || "Model call")}<br><small class="mono">${esc(item.model || cfg.model || "")}</small></td>
              <td><span class="pill ${finishCls}">${esc(finishReason)}</span></td>
              <td>
                ${esc(String(item.elapsed_ms ?? 0))} ms · ${esc(costStr)}<br>
                <small>Input: ${esc(fmtTok(item.prompt_tokens))} · Output: ${esc(fmtTok(item.completion_tokens))} / ${esc(maxOut)} (${esc(utilStr)})</small><br>
                <small>${esc(reasonLine)}</small>
              </td>
            </tr>`;
          })
          .join("")
      : '<tr><td colspan="5" class="sub">No provider or tool calls recorded in this live conversation yet.</td></tr>';
    return {
      title: `${executionPathInfo(liveStatus).short} activity`,
      html: `
        <p>Retrospective tool and provider operations recorded for this conversation (source <b>${esc(revLabel)}</b> unchanged). Private reasoning content, hidden prompts, and credentials are never recorded or displayed.</p>
        <p class="sub">Server totals: <b>${Number(spending.provider_calls || 0)}</b> provider call(s) · ${esc(serverTokSummary)} · Reported spend: <b>${esc(spendText)}</b>.</p>
        <table>
          <tr><th>#</th><th>Operation</th><th>Description &amp; target</th><th>Finish / outcome</th><th>Timing, tokens &amp; cost</th></tr>
          ${rows}
        </table>
      `,
    };
  }
  if (!demo) {
    return { title: "Study activity", html: "<p>No guided session activity recorded.</p>" };
  }
  const revLabel = snapshot?.study?.revision != null ? revName(snapshot.study.revision) : "baseline";
  const rows = (demo.activity || [])
    .map(
      (item, idx) =>
        `<tr><td>${idx + 1}</td><td><span class="pill ${item.actor === "You" ? "pill-resolved" : "pill-unavail"}">${esc(item.actor)}</span></td><td>${esc(item.text)}</td></tr>`,
    )
    .join("");
  return {
    title: "Guided session activity",
    html: `
      <p>Observable actions recorded in this local guided session. Choices marked <b>You</b> were triggered by explicit user input or button clicks; source study <b>${esc(revLabel)}</b> was never mutated.</p>
      <table>
        <tr><th>#</th><th>Actor</th><th>Action</th></tr>
        ${rows}
      </table>
    `,
  };
}

export function buildExamplesModalContent(assistantMode = "demo", snapshot = null) {
  if (assistantMode === "live") {
    const prompts = liveExamplesForSnapshot(snapshot);
    return {
      title: "Example wall questions (read-only)",
      html: `
        <p>Choose an example to fill the composer, edit it if you wish, and press <b>Send ↑</b>. Live mode is read-only and uses ThermalFEA's two inspection/comparison tools.</p>
        <div class="examples-list">
          ${prompts
            .map(
              (ex) =>
                `<button type="button" class="choice-btn" data-fill-prompt="${esc(ex)}">${esc(ex)}</button>`,
            )
            .join("")}
        </div>
        <p class="sub" style="margin-top:10px">Tip: Select any object in the drawing or Model Explorer and click <b>+ Attach</b> or <b>Ask about this</b> to bind it to your question.</p>
      `,
    };
  }
  return {
    title: "Supported scripted requests",
    html: `
      <p>Choose an example to fill the composer, edit it if you wish, and press <b>Send ↑</b>. Only explicit decision buttons can apply demo choices or run comparisons.</p>
      <div class="examples-list">
        ${SCRIPTED_EXAMPLES.map(
          (ex) =>
            `<button type="button" class="choice-btn" data-fill-prompt="${esc(ex)}">${esc(ex)}</button>`,
        ).join("")}
      </div>
      <p class="sub" style="margin-top:10px">Tip: Select any object in the drawing or Model Explorer and click <b>+ Attach</b> or <b>Ask about this</b> to bind it to your question.</p>
    `,
  };
}

export function buildProposalDetailsModal(snapshot, proposal) {
  if (!proposal) {
    return { title: "Proposal details", html: "<p>No open proposal selected.</p>" };
  }
  const t = (proposal.targets && proposal.targets[0]) || {};
  const owners = (t.between || t.owners || []).join(", ") || "—";
  const areaVal = t.physical_area?.value;
  const areaText =
    areaVal != null ? formatMeasure(areaVal, t.physical_area?.unit || "m²") : "Unavailable";
  const changesList =
    Array.isArray(proposal.changes) && proposal.changes.length
      ? `<ul>${proposal.changes.map((c) => `<li>${esc(normalizeUnits(c))}</li>`).join("")}</ul>`
      : '<p class="sub">No change summary listed.</p>';
  const assumptionsList =
    Array.isArray(proposal.assumptions) && proposal.assumptions.length
      ? `<ul>${proposal.assumptions.map((a) => `<li>${esc(a.subject || "")}: ${esc(a.value ?? a.source ?? "")}</li>`).join("")}</ul>`
      : '<p class="sub">None recorded.</p>';

  return {
    title: `Proposal · ${normalizeUnits(proposal.title || proposal.id || "")}`,
    html: `
      <p><b>Status:</b> ${esc(proposal.status)} (built on ${revName(proposal.base_revision)}; current ${revName(snapshot?.study?.revision)})</p>
      <table>
        <tr><th>Field</th><th>Value</th></tr>
        <tr><td>Proposal ID</td><td class="mono">${esc(proposal.id || "—")}</td></tr>
        <tr><td>Tool</td><td class="mono">${esc(proposal.tool || "—")}</td></tr>
        <tr><td>Target selection</td><td>${esc(t.selection || "—")}</td></tr>
        <tr><td>Connected / Owner parts</td><td>${esc(owners)}</td></tr>
        <tr><td>Physical area</td><td>${esc(areaText)}</td></tr>
        <tr><td>Authority</td><td>${esc(proposal.authority?.class || "—")} — ${esc(proposal.authority?.reason || "—")}</td></tr>
      </table>
      <h3>Proposed changes</h3>
      ${changesList}
      <h3>Assumptions</h3>
      ${assumptionsList}
    `,
  };
}

export function buildStageModalContent(
  snapshot,
  stageIndex,
  demo = null,
  assistantMode = "demo",
  liveSession = null,
) {
  const stages = snapshot?.study?.workflow?.stages || [];
  const stage = stages[stageIndex];
  if (!stage) return null;

  const wf = snapshot.study?.workflow || {};
  const counts = snapshot.meta?.counts || {};
  const openProps =
    snapshot.study?.open_proposals ||
    (snapshot.study?.proposals || []).filter((p) => p.status === "proposed");
  const runs = snapshot.study?.runs || [];
  const objectiveText = extractObjectiveText(snapshot.study);

  const detailById = {
    define: `Model <b>${esc(snapshot.meta?.model_name || "—")}</b> (${esc(snapshot.meta?.analysis || "planar")}, ${esc(snapshot.meta?.solution_kind || "steady")}). ${objectiveText ? `Objective: ${esc(objectiveText)}` : "No objective recorded."}`,
    inspect: `Geometry build <span class="mono">${esc(shortBuildId(snapshot.geometry?.build_id))}</span> contains <b>${Number(counts.parts ?? 0)}</b> part(s), <b>${Number(counts.contacts ?? 0)}</b> contact(s), <b>${Number(counts.bcs ?? 0)}</b> explicit BC(s), and <b>${Number(counts.uncovered_exteriors ?? 0)}</b> uncovered exterior segment(s).`,
    review: openProps.length
      ? `<b>${openProps.length}</b> open proposal(s) awaiting analyst decision: <i>${esc(normalizeUnits(openProps[0].title))}</i>.`
      : "No open proposals pending review in this snapshot.",
    solve: runs.length
      ? `${runs.length} solver run(s) recorded in the study.`
      : "No finite-element solve has been executed yet. Run solves from the desktop application.",
    evaluate:
      (snapshot.study?.verdicts || []).length > 0
        ? `${snapshot.study.verdicts.length} verification verdict(s) recorded.`
        : "No solved FEM results or verification verdicts recorded yet.",
  };

  const demoNote =
    assistantMode === "live" && isLiveSource(snapshot)
      ? `<p><b>Live mode status:</b> ${liveSession?.authorized ? "Read-only conversation authorized" : "Not yet authorized"} (hypothetical 1D estimates only; never modifies the source model or marks FEM Solve/Evaluate complete).</p>`
      : demo
        ? `<p><b>Guided demo status:</b> Phase is <span class="mono">${esc(demo.phase)}</span> (simulated comparison only; does not mark FEM Solve, verification, or analyst acceptance complete).</p>`
        : "";

  return {
    title: `${stage.label} · ${stage.note || stage.state}`,
    html: `
      <p><b>Recorded study status:</b> ${esc(stage.state)} (${esc(stage.note || "—")})${stage.attention ? " · attention flagged" : ""}</p>
      <p><b>Current study owner:</b> ${esc(wf.owner || "Read-only")}</p>
      <p>${detailById[stage.id] || ""}</p>
      ${demoNote}
      <p class="sub">Viewing a workflow stage is informational only and does not modify the study.</p>
    `,
  };
}

export function buildUnderTheHoodContent(snapshot) {
  if (!snapshot) return { title: "Under the hood", html: "<p>No snapshot loaded.</p>" };
  const meta = snapshot.meta || {};
  const counts = meta.counts || {};
  const geo = snapshot.geometry || {};
  const emap = snapshot.entity_map || {};
  const objById = new Map((snapshot.objects || []).map((o) => [o.id, o]));

  const rows = [];
  for (const [tag, ids] of Object.entries(emap.surfaces || {})) {
    for (const id of ids) {
      const o = objById.get(id);
      rows.push([
        `Surface ${tag} (2D)`,
        o?.id_kind || "—",
        id,
        o ? `${o.kind}: ${o.name}` : "Unmapped",
      ]);
    }
  }
  for (const [tag, ids] of Object.entries(emap.curves || {})) {
    for (const id of ids) {
      const o = objById.get(id);
      rows.push([
        `Curve ${tag} (1D)`,
        o?.id_kind || "—",
        id,
        o ? `${o.kind}: ${o.name}` : "Unmapped",
      ]);
    }
  }

  const exportedAt = meta.exported_at
    ? new Date(meta.exported_at * 1000).toISOString()
    : "—";

  return {
    title: "Under the hood · workbench-snapshot/1",
    html: `
      <p>Live inspection of the versioned JSON payload returned by <span class="mono">GET /api/snapshot</span>.</p>
      <h3>Model counts &amp; metadata</h3>
      <table>
        <tr><th>Field</th><th>Value</th></tr>
        <tr><td>Parts / Contacts</td><td>${esc(plural(Number(counts.parts ?? 0), "part"))} · ${esc(plural(Number(counts.contacts ?? 0), "contact"))}</td></tr>
        <tr><td>Explicit BCs</td><td>${Number(counts.bcs ?? 0)} total (${Number(counts.active_bcs ?? counts.bcs ?? 0)} active, ${Number(counts.suppressed_bcs ?? 0)} suppressed)</td></tr>
        <tr><td>Uncovered exteriors</td><td>${esc(plural(Number(counts.uncovered_exteriors ?? 0), "segment"))} (${esc(plural(Number(counts.uncovered_edge_groups ?? 0), "physical edge group"))})</td></tr>
        <tr><td>Schema version</td><td class="mono">${esc(meta.schema_version)}</td></tr>
        <tr><td>Read-only</td><td>${String(Boolean(meta.read_only))}</td></tr>
        <tr><td>Exported at</td><td class="mono">${esc(exportedAt)}</td></tr>
        <tr><td>Source</td><td>${esc(meta.source?.kind || "—")} · ${esc(meta.source?.label || "—")}</td></tr>
        <tr><td>Geometry build_id</td><td class="mono">${esc(geo.build_id || "—")} (serial ${esc(geo.serial ?? "—")})</td></tr>
        <tr><td>Internal units</td><td>${esc(meta.internal_units || "SI (m, K, W)")}</td></tr>
      </table>

      <h3>Entity-to-object mapping (Gmsh tags ↔ persistent UIDs)</h3>
      <table>
        <tr><th>Gmsh entity</th><th>ID kind</th><th>Object ID</th><th>Object</th></tr>
        ${rows
          .map(
            ([ent, kind, id, label]) =>
              `<tr><td class="mono">${esc(ent)}</td><td>${esc(kind)}</td><td class="mono">${esc(id)}</td><td>${esc(label)}</td></tr>`,
          )
          .join("")}
      </table>

      <h3>Raw JSON inspector</h3>
      <details>
        <summary>Expand full workbench-snapshot/1 JSON</summary>
        <pre class="json-dump">${esc(JSON.stringify(snapshot, null, 2))}</pre>
      </details>
    `,
  };
}

export function buildHelpContent(inDemo = false, assistantMode = "demo") {
  const modeTips =
    assistantMode === "live"
      ? `
      <h3>Live · OpenRouter mode (read-only)</h3>
      <ul>
        <li><b>Explicit consent:</b> No provider request (including key checks) occurs until you explicitly authorize the named model and active sample wall.</li>
        <li><b>Two read-only tools:</b> The model can only call ThermalFEA's <span class="mono">inspect_wall</span> and <span class="mono">compare_joint</span> tools over the cached snapshot. Source files, proposals, and FEM solves remain untouched.</li>
        <li><b>Inspectable evidence:</b> Every numerical comparison carries an immutable calculation ID and opens its exact SI inputs via <b>Show calculation ↗</b>, independent of later follow-ups.</li>
        <li><b>Spending &amp; Stop:</b> Open <b>Live settings &amp; spending</b> to inspect reported usage or revoke consent. Use <b>■ Stop</b> while waiting to cancel further calls.</li>
      </ul>
    `
      : inDemo
        ? `
      <h3>Guided demo walkthrough</h3>
      <ul>
        <li><b>No live AI:</b> Replies in Study Assistant are local scripted responses on the two built-in wall samples.</li>
        <li><b>Attach context:</b> Click any part or edge in the drawing, then click <b>Ask about this</b> or <b>+ Attach</b>. Later clicks change selection without changing your attachment or proposal target.</li>
        <li><b>Explicit demo actions:</b> Typed text such as “approve” cannot trigger changes. Use <b>Modify</b>, <b>Apply in demo</b>, <b>Run analytical comparison</b>, and <b>Undo demo change</b>.</li>
        <li><b>Analytical comparison:</b> Uses 1D steady conduction on actual backend SI inputs. Original study data and FEM availability remain untouched.</li>
      </ul>
    `
        : "";
  return {
    title: "ThermalFEA Workbench · Guide",
    html: `
      <p>This browser workbench inspects ThermalFEA models, boundary conditions, and study proposals using live OpenCASCADE/Gmsh geometry without modifying source files.</p>
      ${modeTips}
      <h3>Viewport &amp; inspection controls</h3>
      <ul>
        <li><b>Synchronized selection:</b> Click parts, contacts, boundary conditions, or uncovered exteriors in the Model Explorer or directly on the geometry canvas.</li>
        <li><b>Schematic stretch vs True scale:</b> Slender models apply a labeled display stretch for legibility while keeping all physical areas and dimensions unchanged.</li>
        <li><b>Boundary clarity:</b> Explicit adiabatic conditions use dashed hatched edges; uncovered exteriors without an assigned condition are highlighted in amber as <i>implicit q = 0</i>.</li>
        <li><b>Temperature units:</b> Switch header units between <b>K</b> and <b>°C</b> for absolute temperatures; temperature differences and coefficients remain in K.</li>
        <li><b>Focus mode:</b> Click <b>⛶ Focus</b> to expand the engineering drawing (press <span class="mono">Esc</span> or click again to restore).</li>
      </ul>
      <h3>Shortcuts</h3>
      <p><span class="mono">Enter</span> sends · <span class="mono">Shift+Enter</span> adds a newline · <span class="mono">F</span> fits the viewport · <span class="mono">Esc</span> exits Focus, clears selection, or closes dialogs.</p>
    `,
  };
}

/** 2C.2A: removable list of inspection results chosen for later questions. */
export function selectedEvidenceHtml(liveStatus) {
  const sel = liveStatus?.selected_evidence || [];
  if (!sel.length) return "";
  const mode = liveStatus?.context_policy?.prior_tool_information || "calculation_summaries";
  const active = mode === "selected";
  const chips = sel
    .map(
      (x) =>
        `<span class="ref-chip" data-testid="selected-evidence"><span class="mono">${esc(x.inspection_id)}</span> · ${esc(x.tool || "")} · Q${Number(x.source_question_order || 0)}${x.complete === false ? " · partial" : ""}<button type="button" class="link" data-live-action="toggle-evidence" data-inspection-id="${esc(x.inspection_id)}" data-include="false" aria-label="Remove ${esc(x.inspection_id)} from later questions">×</button></span>`,
    )
    .join(" ");
  return `<div class="chat-notice"><b>Selected for later questions:</b> ${chips}<div class="sub">${active ? "Sent with the next question as labelled earlier evidence (approved policy: Selected results)." : "Not sent: the active profile's Previous tool information is not Selected results."}</div></div>`;
}
