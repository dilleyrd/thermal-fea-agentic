/**
 * DOM rendering for Header, 5-stage Stepper, Model Explorer, Object Inspector,
 * Physical Summary, Study & Proposal pane, Footer, and Modals.
 * All backend strings are strictly HTML-escaped via `esc()`.
 */

import {
  formatInspectorField,
  formatNumber,
  formatTemp,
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

function statusPill(status) {
  switch (status) {
    case "implicit_zero_flux":
      return '<span class="pill pill-implicit" title="No explicit BC assigned; solver assumes implicit zero-flux">implicit q=0</span>';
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
  dom.revisionBadge.textContent =
    snapshot?.study?.present && rev != null ? `r${rev}` : "Standalone";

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
    return '<span class="pill pill-implicit">implicit q=0</span>';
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
    ? `<small class="item-sub">${esc(obj.subtitle)}</small>`
    : "";
}

export function renderExplorer(dom, state) {
  const { snapshot, index } = state;
  if (!snapshot || !index) {
    dom.tree.innerHTML = "";
    dom.props.innerHTML = "<p class=\"sub\">No model loaded.</p>";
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
          ? '<span class="pill pill-implicit right">implicit q=0</span>'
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

  dom.tree.innerHTML =
    html || '<p style="padding:12px" class="sub">No matching objects.</p>';

  renderInspector(dom, state);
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

  const idKindLabel =
    obj.id_kind === "persistent_uid" ? "Persistent UID" : "Derived ID";

  const geoRows = obj.geometry_ref
    ? `<div class="insp-id-row">
        <span class="sub">Gmsh ref (${esc(shortBuildId(obj.geometry_ref.build_id))})</span>
        <span class="mono">${Number(obj.geometry_ref.dim)}D · tags [${(obj.geometry_ref.tags || []).map((t) => Number(t)).join(", ")}]</span>
      </div>`
    : "";

  const fieldsHtml = (obj.inspector || [])
    .map((field) => {
      const formatted = formatInspectorField(field, tempUnit);
      return `<div class="kv">
        <span>${esc(field.label)}</span>
        ${
          formatted.unavailable
            ? `<b class="unavail" title="${esc(field.reason || "Unavailable")}">${esc(formatted.text)}</b>`
            : `<b>${esc(formatted.text)}</b>`
        }
      </div>`;
    })
    .join("");

  dom.props.innerHTML = `
    <div class="insp-head">
      <div>
        <small>${esc(obj.kind)}</small>
        <h3>${esc(obj.name)}</h3>
      </div>
      ${statusPill(obj.status)}
    </div>
    <div class="insp-id-box">
      <div class="insp-id-row">
        <span class="sub">${esc(idKindLabel)}</span>
        <span class="mono" title="${esc(obj.id)}">${esc(obj.id.length > 22 ? `${obj.id.slice(0, 12)}…${obj.id.slice(-6)}` : obj.id)}</span>
      </div>
      ${geoRows}
    </div>
    <div class="insp-fields">${fieldsHtml}</div>
    <div class="buttons">
      <button type="button" data-action="locate" ${hasGeo ? "" : 'disabled title="This object has no spatial geometry tags"'}>Locate in view</button>
      <button type="button" data-action="copy-id">Copy ID</button>
    </div>
  `;
}

export function renderReadout(dom, state) {
  const { snapshot, index, selectedId, tempUnit } = state;
  if (!snapshot) {
    dom.readout.innerHTML = "";
    return;
  }

  const meta = snapshot.meta || {};
  const counts = meta.counts || {};
  const bbox = snapshot.geometry?.bbox_m || [0, 0, 0, 0];
  const dxMm = formatNumber((bbox[2] - bbox[0]) * 1000, 4);
  const dyMm = formatNumber((bbox[3] - bbox[1]) * 1000, 4);
  const depthText =
    meta.depth_m != null
      ? `${formatNumber(meta.depth_m * 1000, 4)} mm depth`
      : meta.analysis === "axisymmetric"
        ? "axisymmetric"
        : "varied depth";
  const runsCount = (snapshot.study?.runs || []).length;
  const statusTag = runsCount
    ? `Real Gmsh geometry · ${runsCount} FEM run(s)`
    : "Real Gmsh geometry · No FEM solve yet";

  const selectedObj =
    selectedId && index ? index.objectsById.get(selectedId) : null;
  let selectionBar = "";
  if (selectedObj) {
    const measureField = (selectedObj.inspector || []).find((f) =>
      /area|dimensions|conductance|temperature|thickness/i.test(f.label),
    );
    const measureText = measureField
      ? formatInspectorField(measureField, tempUnit).text
      : selectedObj.subtitle || selectedObj.status;
    selectionBar = `<div class="sel-measure-bar">
      <span class="sub">Selected:</span>
      <b>${esc(selectedObj.name)}</b>
      <span class="sub">(${esc(selectedObj.kind)})</span>
      ${measureField ? `<span class="sub">· ${esc(measureField.label)}:</span> <b>${esc(measureText)}</b>` : ""}
      ${statusPill(selectedObj.status)}
    </div>`;
  }

  dom.readout.innerHTML = `
    <div class="row">
      <b>${esc(meta.model_name || "Physical model summary")}</b>
      <span class="sub">· ${esc(meta.source?.label || "")}</span>
      <small class="right">${esc(statusTag)}</small>
    </div>
    <div class="summary-grid">
      <div class="summary-cell"><small>Parts</small><b>${Number(counts.parts ?? 0)}</b></div>
      <div class="summary-cell"><small>Contacts</small><b>${Number(counts.contacts ?? 0)}</b></div>
      <div class="summary-cell"><small>Explicit BCs</small><b>${Number(counts.bcs ?? 0)}</b></div>
      <div class="summary-cell ${Number(counts.uncovered_exteriors) > 0 ? "warn" : ""}">
        <small>Uncovered exteriors</small>
        <b>${Number(counts.uncovered_exteriors ?? 0)}</b>
      </div>
      <div class="summary-cell"><small>Domain extent</small><b>${esc(dxMm)} × ${esc(dyMm)} mm</b></div>
      <div class="summary-cell"><small>Analysis / Depth</small><b title="${esc(`${meta.analysis || ""} · ${depthText} · ${meta.solution_kind || ""}`)}">${esc(meta.analysis || "planar")} · ${esc(depthText)}</b></div>
    </div>
    ${selectionBar}
  `;
}

export function renderStudyPane(dom, state) {
  const { snapshot, index } = state;
  if (!snapshot) {
    dom.action.innerHTML = "";
    dom.studyScroll.innerHTML = "";
    dom.studyFooter.innerHTML = "";
    return;
  }

  const study = snapshot.study || {};
  const wf = study.workflow || {
    tone: "teal",
    owner: "Read-only",
    headline: "Model inspection",
    summary: "",
  };

  const proposals = study.proposals || [];
  const openProposal = proposals.find((p) => p.status === "proposed") || null;

  let proposalHtml = "";
  if (openProposal) {
    const t = (openProposal.targets && openProposal.targets[0]) || {};
    const areaVal = t.physical_area?.value;
    const areaUnit = t.physical_area?.unit || "m²";
    const targetId = t.object_id || "";
    const targetName = t.contact || t.load || t.part || t.selection || "Target";
    const highlightTags = Array.isArray(t.highlight?.tags)
      ? t.highlight.tags.join(",")
      : "";
    const highlightDim = t.highlight?.dim ?? "";

    const valueRow =
      t.current_W_m2K != null && t.proposed_W_m2K != null
        ? `<div class="kv"><span>Conductance</span><b>${esc(formatNumber(t.current_W_m2K))} → ${esc(formatNumber(t.proposed_W_m2K))} W/(m²·K)</b></div>`
        : Array.isArray(openProposal.changes) && openProposal.changes.length
          ? `<div style="margin-top:6px">${openProposal.changes.map((c) => `<div>• ${esc(c)}</div>`).join("")}</div>`
          : "";

    proposalHtml = `
      <div class="proposal-card">
        <div class="row" style="margin-bottom:4px">
          <span class="pill pill-implicit">Pending proposal</span>
          <small class="right mono">${esc(openProposal.id || "")} · base r${esc(openProposal.base_revision ?? "?")}</small>
        </div>
        <div class="proposal-card-title">${esc(openProposal.title)}</div>
        <div class="kv">
          <span>Target</span>
          <b>
            <button type="button" class="link" data-locate-id="${esc(targetId)}" data-highlight-dim="${esc(highlightDim)}" data-highlight-tags="${esc(highlightTags)}">${esc(targetName)} ↗</button>
          </b>
        </div>
        ${
          areaVal != null
            ? `<div class="kv"><span>Physical area</span><b>${esc(formatNumber(areaVal, 6))} ${esc(areaUnit)}</b></div>`
            : ""
        }
        ${valueRow}
        ${
          openProposal.authority?.reason
            ? `<div class="sub" style="margin-top:6px">${esc(openProposal.authority.reason)}</div>`
            : ""
        }
        <div class="buttons">
          <button type="button" class="p" disabled title="Write actions are deferred to Increment 2; approve in the Python desktop/CLI backend.">Approve (desktop/CLI)</button>
          <button type="button" disabled title="Write actions are deferred to Increment 2; decline in the Python desktop/CLI backend.">Decline (desktop/CLI)</button>
        </div>
      </div>
    `;
  }

  dom.action.innerHTML = `
    <div class="tag ${esc(wf.tone || "teal")}">${esc(wf.owner || "Engineer")}</div>
    <h2>${esc(wf.headline || "Inspecting model")}</h2>
    <p class="summary-text">${esc(wf.summary || "")}</p>
    ${proposalHtml}
  `;

  // Scrollable middle sections
  const sections = [];

  // 1. Study objective, status & revision
  const planHtml =
    Array.isArray(study.plan) && study.plan.length
      ? `<div style="margin-top:6px">${study.plan.map((s, i) => `<div>${i + 1}. ${esc(typeof s === "string" ? s : s.title || JSON.stringify(s))}</div>`).join("")}</div>`
      : "";
  sections.push(`
    <div class="study-section">
      <h4>Study context</h4>
      <div class="kv"><span>Title</span><b>${esc(study.title || snapshot.meta?.model_name || "—")}</b></div>
      <div class="kv"><span>Session status</span><b>${esc(study.present ? `${study.status} · r${study.revision}` : "Standalone (no study session)")}</b></div>
      <div class="kv"><span>Objective</span><b>${study.objective ? esc(study.objective) : '<span class="unavail">No objective recorded</span>'}</b></div>
      ${planHtml}
    </div>
  `);

  // 2. Audit issues & uncovered exterior warnings
  const auditIssues = study.audit_issues || [];
  const uncoveredObjs = (snapshot.objects || []).filter(
    (o) => o.group === "Uncovered exteriors",
  );
  const warningsHtml = [
    ...auditIssues.map(
      (iss) => `<div class="issue-item ${iss.severity === "error" ? "error" : ""}">
        <b>${esc(iss.severity?.toUpperCase() || "NOTE")} · ${esc(iss.name || iss.code || "")}</b>
        <span>${esc(iss.message || "")}</span>
      </div>`,
    ),
    ...uncoveredObjs.map(
      (uo) => `<div class="issue-item">
        <b>Uncovered exterior · implicit q=0</b>
        <span>${esc(uo.name)} has no assigned BC (not explicit adiabatic).</span>
        <button type="button" class="link" data-locate-id="${esc(uo.id)}">Inspect boundary ↗</button>
      </div>`,
    ),
  ].join("");

  sections.push(`
    <div class="study-section">
      <h4>Audit &amp; coverage warnings</h4>
      ${warningsHtml || '<p class="sub">No validation issues or uncovered exteriors detected.</p>'}
    </div>
  `);

  // 3. Budget summary (if study present)
  if (study.budget && study.budget.limits) {
    const bUsed = study.budget.used || {};
    const bLim = study.budget.limits || {};
    sections.push(`
      <div class="study-section">
        <h4>Study budget</h4>
        <div class="kv"><span>Solve attempts</span><b>${Number(bUsed.solve_attempts ?? 0)} / ${Number(bLim.solve_attempts ?? 0)}</b></div>
        <div class="kv"><span>Refinements</span><b>${Number(bUsed.refinements ?? 0)} / ${Number(bLim.refinements ?? 0)}</b></div>
        <div class="kv"><span>Tool calls</span><b>${formatNumber(bUsed.tool_calls ?? 0)} / ${formatNumber(bLim.tool_calls ?? 0)}</b></div>
        <div class="kv"><span>Wall time</span><b>${formatNumber(bUsed.wall_time_s ?? 0)} / ${formatNumber(bLim.wall_time_s ?? 0)} s</b></div>
      </div>
    `);
  }

  // 4. Proposal history (applied / stale / declined)
  const historyProps = proposals.filter((p) => p.status !== "proposed");
  if (historyProps.length) {
    sections.push(`
      <div class="study-section">
        <h4>Proposal history (${historyProps.length})</h4>
        ${historyProps
          .slice()
          .reverse()
          .slice(0, 8)
          .map(
            (p) => `<div class="prop-hist-item">
              <span title="${esc(p.title)}">${esc(p.title)}</span>
              <span class="pill ${p.status === "stale" ? "pill-warn" : "pill-unavail"}">${esc(p.status)} · r${esc(p.base_revision ?? "?")}</span>
            </div>`,
          )
          .join("")}
      </div>
    `);
  }

  // 5. Runs & Verdicts
  const runs = study.runs || [];
  const verdicts = study.verdicts || [];
  const runsHtml = runs.length
    ? runs
        .map(
          (r) => `<div class="prop-hist-item">
            <span>${esc(r.label || r.run_id)}</span>
            <span class="pill ${r.current ? "pill-resolved" : "pill-unavail"}">${esc(r.state)}${r.current ? " · current" : ""}</span>
          </div>`,
        )
        .join("")
    : '<p class="sub">No FEM runs recorded.</p>';
  const verdictsHtml = verdicts.length
    ? verdicts
        .map(
          (v) => `<div class="prop-hist-item">
            <span>${esc(v.label || v.verdict_id)}</span>
            <b>${esc(v.overall || "")}</b>
          </div>`,
        )
        .join("")
    : "";

  sections.push(`
    <div class="study-section">
      <h4>FEM runs &amp; verdicts</h4>
      ${runsHtml}
      ${verdictsHtml}
    </div>
  `);

  dom.studyScroll.innerHTML = sections.join("");
  dom.studyFooter.textContent =
    "Read-only Increment 1 · Model edits, proposal approvals, inference, and solver runs stay in the Python desktop/CLI backend.";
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
  dom.status.textContent = `● Read-only snapshot · build ${buildShort}`;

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

export function buildStageModalContent(snapshot, stageIndex) {
  const stages = snapshot?.study?.workflow?.stages || [];
  const stage = stages[stageIndex];
  if (!stage) return null;

  const wf = snapshot.study?.workflow || {};
  const counts = snapshot.meta?.counts || {};
  const openProps = (snapshot.study?.proposals || []).filter(
    (p) => p.status === "proposed",
  );
  const runs = snapshot.study?.runs || [];

  const detailById = {
    define: `Model <b>${esc(snapshot.meta?.model_name || "—")}</b> (${esc(snapshot.meta?.analysis || "planar")}, ${esc(snapshot.meta?.solution_kind || "steady")}). ${snapshot.study?.objective ? `Objective: ${esc(snapshot.study.objective)}` : "No explicit study objective text recorded."}`,
    inspect: `Backend geometry build <span class="mono">${esc(shortBuildId(snapshot.geometry?.build_id))}</span> contains <b>${Number(counts.parts ?? 0)}</b> part(s), <b>${Number(counts.contacts ?? 0)}</b> contact(s), <b>${Number(counts.bcs ?? 0)}</b> explicit BC(s), and <b>${Number(counts.uncovered_exteriors ?? 0)}</b> uncovered exterior(s).`,
    review: openProps.length
      ? `<b>${openProps.length}</b> open proposal(s) awaiting analyst decision in the desktop/CLI backend: <i>${esc(openProps[0].title)}</i>.`
      : "No open proposals pending review in this snapshot.",
    solve: runs.length
      ? `${runs.length} solver run(s) recorded in the study.`
      : "No FEM solve has been executed. Solver dispatch is managed by the Python desktop/CLI backend (deferred in Increment 1).",
    evaluate:
      (snapshot.study?.verdicts || []).length > 0
        ? `${snapshot.study.verdicts.length} verification verdict(s) recorded.`
        : "No solved results or verification verdicts recorded yet.",
  };

  return {
    title: `${stage.label} · ${stage.note || stage.state}`,
    html: `
      <p><b>Stage status:</b> ${esc(stage.state)} (${esc(stage.note || "—")})</p>
      <p><b>Current workflow owner:</b> ${esc(wf.owner || "Read-only")}</p>
      <p>${detailById[stage.id] || ""}</p>
      <p class="sub">Viewing a workflow stage is informational only and does not mutate backend state.</p>
    `,
  };
}

export function buildUnderTheHoodContent(snapshot) {
  if (!snapshot) return { title: "Under the hood", html: "<p>No snapshot loaded.</p>" };
  const meta = snapshot.meta || {};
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
      <h3>Snapshot metadata</h3>
      <table>
        <tr><th>Field</th><th>Value</th></tr>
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
    title: "ThermalFEA Workbench · Increment 1 Guide",
    html: `
      <p>This read-only browser workbench visualizes real ThermalFEA models and OpenCASCADE/Gmsh boundary geometry exported via <span class="mono">workbench-snapshot/1</span>.</p>
      <h3>Capabilities in Increment 1</h3>
      <ul>
        <li><b>Real geometry &amp; entity mapping:</b> Click parts, contacts, explicit BCs, or uncovered exteriors on the canvas or in the Model Explorer.</li>
        <li><b>Display stretch vs True scale:</b> Slender geometries automatically apply a labeled display stretch for legibility while keeping all physical areas and dimensions unchanged.</li>
        <li><b>Uncovered exterior warnings:</b> Surfaces without an explicit BC are flagged distinctly as <i>implicit q=0</i> (never confused with explicit adiabatic BCs).</li>
        <li><b>Temperature unit toggle:</b> Switch header units between <b>K</b> and <b>°C</b> for absolute temperatures; temperature differences and coefficients remain in K.</li>
        <li><b>Live backend refresh:</b> Click <b>↻ Refresh</b> to re-fetch <span class="mono">/api/snapshot</span> after editing the model in Python/CLI.</li>
      </ul>
      <h3>Shortcuts</h3>
      <p><span class="mono">F</span> fits the viewport · <span class="mono">Esc</span> clears selection or closes dialogs · Mouse wheel zooms · Drag empty canvas or choose <b>Pan</b> to move.</p>
    `,
  };
}
