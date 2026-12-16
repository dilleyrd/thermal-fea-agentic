/**
 * DOM rendering for Header, 5-stage Stepper, Model Explorer, Object Inspector,
 * Task-focused Readout, Study Review pane, Footer, and Modals.
 * All backend strings are HTML-escaped via `esc()`.
 */

import {
  extractObjectiveText,
  formatInspectorField,
  formatMeasure,
  formatNumber,
  formatTemp,
  normalizeUnits,
  shortBuildId,
} from "./state.js";
import { esc } from "./viewport.js";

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

/**
 * Return true while `dom.tree` is being rebuilt so async browser toggle events
 * cannot trigger feedback loops or overwrite user collapse state.
 */
export function isTreeRendering() {
  return _renderingTree;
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
  const { samples, selectedSample, snapshot, tempUnit } = state;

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
    dom.revisionBadge.textContent = `r${rev}`;
  } else {
    dom.revisionBadge.hidden = true;
    dom.revisionBadge.textContent = "";
  }

  dom.unitSelect.value = tempUnit;
}

export function renderStepper(dom, state) {
  const stages = state.snapshot?.study?.workflow?.stages || [];
  const tone = state.snapshot?.study?.workflow?.tone || "teal";
  if (!stages.length) {
    dom.steps.innerHTML = "";
    return;
  }

  dom.steps.innerHTML = stages
    .map((stage, idx) => {
      const isComplete = stage.state === "complete";
      const isCurrent = stage.state === "current";
      const cls = isComplete
        ? "complete"
        : isCurrent
          ? `current tone-${esc(tone)}`
          : "";
      return `<button type="button" class="${cls}" data-stage-index="${idx}">
        <span class="dot">${isComplete ? "✓" : idx + 1}</span>
        <div class="grow">
          <span class="step-title">${esc(stage.label)}</span>
          <small>${esc(stage.note || stage.state)}</small>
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
      <label><input type="checkbox" data-layer-toggle="showContactMarkers" ${state.showContactMarkers ? "checked" : ""}> Contact side markers</label>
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
  const { index, selectedId, tempUnit } = state;
  const obj = selectedId && index ? index.objectsById.get(selectedId) : null;

  if (!obj) {
    dom.props.innerHTML =
      '<p class="sub">Select a part, interface, boundary condition, or region in the tree or viewport.</p>';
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
      <button type="button" class="p" data-action="locate" ${hasGeo ? "" : 'disabled title="This object has no spatial geometry tags"'}>Locate</button>
    </div>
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
        ? "axisymmetric"
        : "varied depth";

  // Check if contiguous horizontal slabs share y-height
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

export function renderReadout(dom, state) {
  const { snapshot, index, selectedId, tempUnit } = state;
  if (!snapshot) {
    dom.readout.innerHTML = "";
    return;
  }

  const meta = snapshot.meta || {};
  const counts = meta.counts || {};
  const runsCount = (snapshot.study?.runs || []).length;
  const geom = summarizeGeometryForReadout(snapshot);

  const openProposal = (snapshot.study?.proposals || []).find(
    (p) => p.status === "proposed",
  );
  const propTarget = openProposal?.targets?.[0] || null;
  const isContactProposal =
    openProposal &&
    propTarget &&
    propTarget.current_W_m2K != null &&
    propTarget.proposed_W_m2K != null;

  const uncovCount = Number(counts.uncovered_exteriors ?? 0);
  const uncovGroups = Number(counts.uncovered_edge_groups ?? 0);
  const bcsCount = Number(counts.bcs ?? 0);
  const coverageText =
    uncovCount > 0
      ? uncovGroups > 0
        ? `⚠ ${uncovGroups} uncovered edge (${uncovCount} segment${uncovCount === 1 ? "" : "s"})`
        : `⚠ ${uncovCount} uncovered exterior${uncovCount === 1 ? "" : "s"}`
      : `${bcsCount} explicit BC${bcsCount === 1 ? "" : "s"} · 0 uncovered`;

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

  if (isContactProposal) {
    const curH = formatNumber(propTarget.current_W_m2K, 6);
    const propH = formatNumber(propTarget.proposed_W_m2K, 6);
    const curR =
      propTarget.current_R_K_W != null
        ? formatMeasure(propTarget.current_R_K_W, "K/W")
        : "Unavailable";
    const propR =
      propTarget.proposed_R_K_W != null
        ? formatMeasure(propTarget.proposed_R_K_W, "K/W")
        : "Unavailable";
    const rText =
      propTarget.current_R_K_W != null && propTarget.proposed_R_K_W != null
        ? `${curR.replace(" K/W", "")} → ${propR}`
        : `${curR} → ${propR}`;
    const tagRight = runsCount
      ? `Calculated contact property · ${runsCount} FEM run(s)`
      : "Calculated contact property · No FEM solve yet";

    dom.readout.innerHTML = `
      <div class="row">
        <b>${esc(meta.model_name || "Model summary")}</b>
        <small class="right">${esc(tagRight)}</small>
      </div>
      <div class="m">
        <div class="m-cell">
          <small>Conductance</small>
          <b>${esc(curH)} → ${esc(propH)} W/(m²·K)</b>
        </div>
        <div class="m-cell">
          <small>Joint resistance</small>
          <b>${esc(rText)}</b>
        </div>
        <div class="m-cell">
          <small>Wall geometry</small>
          <b title="${esc(geom.wallGeometryText)}">${esc(geom.wallGeometryText)}</b>
        </div>
      </div>
      <div class="sel-measure-bar">
        ${
          uncovCount > 0
            ? `<span class="pill pill-implicit">${esc(coverageText)}</span>`
            : `<span class="sub">${esc(coverageText)}</span>`
        }
        <span class="sep-dot">·</span>
        ${selectionChip}
        <button type="button" class="link right" data-action="open-hood">Model counts</button>
      </div>
    `;
    return;
  }

  const basisLabel = `${meta.analysis || "planar"} · ${meta.solution_kind || "steady"}`;
  const tagRight = runsCount
    ? `Real boundary geometry · ${runsCount} FEM run(s)`
    : "Real boundary geometry · No FEM solve yet";

  dom.readout.innerHTML = `
    <div class="row">
      <b>${esc(meta.model_name || "Model summary")}</b>
      <small class="right">${esc(tagRight)}</small>
    </div>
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
      <button type="button" class="link right" data-action="open-hood">Model counts</button>
    </div>
  `;
}

function buildProposalCardHtml(openProposal, wf, index) {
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

    const locateLabel = targetName.toLowerCase() === "joint"
      ? "Locate joint"
      : `Locate ${targetName}`;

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
              <td class="num">${esc(curCond)}</td>
              <td class="num">${esc(propCond)}</td>
            </tr>
            <tr>
              <td>Joint resistance</td>
              <td class="num">${curRHtml}</td>
              <td class="num">${propRHtml}</td>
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

  // Generic open proposal fallback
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

export function renderStudyPane(dom, state) {
  const { snapshot } = state;
  if (!snapshot) {
    dom.action.innerHTML = "";
    dom.studyScroll.innerHTML = "";
    return;
  }

  const study = snapshot.study || {};
  const wf = study.workflow || {
    tone: "teal",
    owner: "Inspect",
    headline: "Model inspection",
    summary: "",
  };

  const proposals = study.proposals || [];
  const openProposals = study.open_proposals || proposals.filter((p) => p.status === "proposed");
  const openProposal = openProposals[0] || null;
  const staleProposals = study.stale_proposals || proposals.filter((p) => p.status === "stale");

  if (openProposal) {
    dom.action.innerHTML = buildProposalCardHtml(openProposal, wf, state.index);
  } else {
    dom.action.innerHTML = `
      <div class="tag ${esc(wf.tone || "teal")}">${esc(wf.owner || "Inspect")}</div>
      <h2>${esc(wf.headline || "Inspecting model")}</h2>
      ${wf.summary ? `<p class="summary-text">${esc(normalizeUnits(wf.summary))}</p>` : ""}
      ${wf.next_action ? `<div class="next-step">${esc(wf.next_action)}</div>` : ""}
    `;
  }

  const sections = [];

  // 1. Real study objective (UX-09)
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

  // 2. Immediate blockers, stale assignments & uncovered exterior warnings (UX-10)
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
  if (uncoveredObjs.length > 0) {
    const edgeGroups = Number(snapshot.meta?.counts?.uncovered_edge_groups || 0);
    const heading =
      edgeGroups > 0
        ? `${edgeGroups} uncovered physical edge (${uncoveredObjs.length} segment${uncoveredObjs.length === 1 ? "" : "s"})`
        : `${uncoveredObjs.length} uncovered exterior${uncoveredObjs.length === 1 ? "" : "s"}`;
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

  // 3. Current runs & verdicts (only shown prominently when present on current revision)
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

  // 4. Collapsed disclosure for routine audit status, budget, and history (UX-10)
  const hasAnyErrorOrStale =
    auditIssues.some((i) => i.severity === "error") ||
    staleProposals.length > 0 ||
    staleObjects.length > 0;
  let auditSummaryText;
  if (!hasAnyErrorOrStale && auditIssues.length === 0 && uncoveredObjs.length === 0) {
    auditSummaryText = "Validation checks passed (0 errors, 0 stale assignments, 0 uncovered exteriors).";
  } else if (!hasAnyErrorOrStale && auditIssues.length === 0 && uncoveredObjs.length > 0) {
    auditSummaryText = `0 validation errors · ${uncoveredObjs.length} uncovered exterior segment(s) noted above.`;
  } else {
    auditSummaryText = `${auditIssues.length} audit issue(s) · ${staleObjects.length + staleProposals.length} stale item(s) noted above.`;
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
             <span class="pill ${p.status === "stale" ? "pill-warn" : "pill-unavail"}">${esc(p.status)} · r${esc(p.base_revision ?? "?")}</span>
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
             <span class="pill pill-unavail">${esc(r.state)} · r${esc(r.revision ?? "?")}</span>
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
          <div class="kv"><span>Session</span><b>${esc(study.present ? `${study.status} · r${study.revision}` : "Standalone model")}</b></div>
          ${countsHtml}
          ${budgetHtml}
          ${historyHtml}
          ${histRunsHtml}
        </div>
      </details>
    </div>
  `);

  dom.studyScroll.innerHTML = sections.join("");
}

export function renderFooter(dom, state) {
  const { snapshot } = state;
  if (!snapshot) {
    dom.status.textContent = state.error
      ? "● Snapshot error"
      : "● Loading snapshot…";
    dom.basisSummary.textContent = "";
    return;
  }
  const meta = snapshot.meta || {};
  const buildShort = shortBuildId(snapshot.geometry?.build_id);
  dom.status.textContent = `● Live snapshot · build ${buildShort}`;

  const depthText =
    meta.depth_m != null
      ? `${formatNumber(meta.depth_m * 1000, 4)} mm depth`
      : "Axisymmetric";
  const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : "");
  dom.basisSummary.textContent = `${cap(meta.analysis || "planar")} · ${depthText} · ${cap(meta.solution_kind || "steady")} · ${meta.internal_units || "SI"}`;
}

export function openModal(dom, title, bodyHtml) {
  dom.modalTitle.textContent = title;
  dom.modalBody.innerHTML = bodyHtml;
  if (!dom.modal.open) dom.modal.showModal();
  dom.modal.scrollTop = 0;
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
  const changesList = Array.isArray(proposal.changes) && proposal.changes.length
    ? `<ul>${proposal.changes.map((c) => `<li>${esc(normalizeUnits(c))}</li>`).join("")}</ul>`
    : "<p class=\"sub\">No change summary listed.</p>";
  const assumptionsList = Array.isArray(proposal.assumptions) && proposal.assumptions.length
    ? `<ul>${proposal.assumptions.map((a) => `<li>${esc(a.subject || "")}: ${esc(a.value ?? a.source ?? "")}</li>`).join("")}</ul>`
    : "<p class=\"sub\">None recorded.</p>";

  return {
    title: `Proposal · ${normalizeUnits(proposal.title || proposal.id || "")}`,
    html: `
      <p><b>Status:</b> ${esc(proposal.status)} (built on revision r${esc(proposal.base_revision ?? "?")}; current revision r${esc(snapshot?.study?.revision ?? "?")})</p>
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

export function buildStageModalContent(snapshot, stageIndex) {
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
    inspect: `Geometry build <span class="mono">${esc(shortBuildId(snapshot.geometry?.build_id))}</span> contains <b>${Number(counts.parts ?? 0)}</b> part(s), <b>${Number(counts.contacts ?? 0)}</b> contact(s), <b>${Number(counts.bcs ?? 0)}</b> explicit BC(s), and <b>${Number(counts.uncovered_exteriors ?? 0)}</b> uncovered exterior(s).`,
    review: openProps.length
      ? `<b>${openProps.length}</b> open proposal(s) awaiting analyst decision: <i>${esc(normalizeUnits(openProps[0].title))}</i>.`
      : "No open proposals pending review in this snapshot.",
    solve: runs.length
      ? `${runs.length} solver run(s) recorded in the study.`
      : "No finite-element solve has been executed yet. Run solves from the desktop application.",
    evaluate:
      (snapshot.study?.verdicts || []).length > 0
        ? `${snapshot.study.verdicts.length} verification verdict(s) recorded.`
        : "No solved results or verification verdicts recorded yet.",
  };

  return {
    title: `${stage.label} · ${stage.note || stage.state}`,
    html: `
      <p><b>Stage status:</b> ${esc(stage.state)} (${esc(stage.note || "—")})</p>
      <p><b>Current owner:</b> ${esc(wf.owner || "Read-only")}</p>
      <p>${detailById[stage.id] || ""}</p>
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
        <tr><td>Parts / Contacts</td><td>${Number(counts.parts ?? 0)} parts · ${Number(counts.contacts ?? 0)} contacts</td></tr>
        <tr><td>Explicit BCs</td><td>${Number(counts.bcs ?? 0)} total (${Number(counts.active_bcs ?? counts.bcs ?? 0)} active, ${Number(counts.suppressed_bcs ?? 0)} suppressed)</td></tr>
        <tr><td>Uncovered exteriors</td><td>${Number(counts.uncovered_exteriors ?? 0)} segments (${Number(counts.uncovered_edge_groups ?? 0)} physical edge groups)</td></tr>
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

export function buildHelpContent() {
  return {
    title: "ThermalFEA Workbench · Guide",
    html: `
      <p>This read-only browser workbench visualizes ThermalFEA models, boundary conditions, and study proposals using live OpenCASCADE/Gmsh geometry.</p>
      <h3>Using the workbench</h3>
      <ul>
        <li><b>Synchronized selection:</b> Click parts, contacts, boundary conditions, or uncovered exteriors in the Model Explorer or directly on the geometry canvas.</li>
        <li><b>Schematic stretch vs True scale:</b> Slender models apply a labeled display stretch for legibility while keeping all physical areas and dimensions unchanged.</li>
        <li><b>Boundary clarity:</b> Explicit adiabatic conditions use dashed hatched edges; uncovered exteriors without an assigned condition are highlighted in amber as <i>implicit q = 0</i>.</li>
        <li><b>Temperature units:</b> Switch header units between <b>K</b> and <b>°C</b> for absolute temperatures; temperature differences and coefficients remain in K.</li>
        <li><b>Live refresh:</b> Click <b>↻ Refresh</b> after making changes in the desktop application to reload the latest snapshot without mutating the study.</li>
      </ul>
      <h3>Shortcuts</h3>
      <p><span class="mono">F</span> fits the viewport · <span class="mono">Esc</span> clears selection or closes dialogs · Mouse wheel zooms · Drag empty canvas or choose <b>Pan</b> to move.</p>
    `,
  };
}
