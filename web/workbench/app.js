/**
 * Application bootstrap and event wiring for ThermalFEA Workbench.
 */

import {
  buildHelpContent,
  buildProposalDetailsModal,
  buildStageModalContent,
  buildUnderTheHoodContent,
  isTreeRendering,
  openModal,
  renderExplorer,
  renderFooter,
  renderHeader,
  renderInspector,
  renderReadout,
  renderStepper,
  renderStudyPane,
  renderViewTabsAndLayers,
} from "./panels.js";
import {
  indexSnapshot,
  pickInitialObjectId,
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

function collectDom() {
  const byId = (id) => document.getElementById(id);
  return {
    sampleSelect: byId("sample-select"),
    sourceLabel: byId("source-label"),
    revisionBadge: byId("revision-badge"),
    unitSelect: byId("unit-select"),
    refreshBtn: byId("refresh-btn"),
    helpBtn: byId("help-btn"),
    steps: byId("steps"),
    leftPane: byId("left"),
    collapseLeft: byId("collapse-left"),
    toggleLeft: byId("toggle-left"),
    toggleRight: byId("toggle-right"),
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
    action: byId("action"),
    studyScroll: byId("study-scroll"),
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

async function loadSnapshot(dom, sampleKey = null, { preserveSelection = false } = {}) {
  store.setState({ loading: true, error: null });
  dom.refreshBtn.disabled = true;
  try {
    const prev = store.getState();
    const inSampleMode = Array.isArray(prev.samples) && prev.samples.length > 0;
    const effectiveSample = inSampleMode ? sampleKey : null;
    const query = effectiveSample ? `?sample=${encodeURIComponent(effectiveSample)}` : "";

    const res = await fetch(`/api/snapshot${query}`, { cache: "no-store" });
    const payload = await res.json().catch(() => null);
    if (!res.ok) {
      const msg = payload?.error || `HTTP ${res.status} from /api/snapshot`;
      throw new Error(msg);
    }
    if (!payload || payload.meta?.schema_version !== "workbench-snapshot/1") {
      throw new Error("Unexpected snapshot schema returned by /api/snapshot.");
    }

    const index = indexSnapshot(payload);
    const prevIdValid =
      preserveSelection && prev.selectedId && index.objectsById.has(prev.selectedId);
    const selectedId = prevIdValid
      ? prev.selectedId
      : pickInitialObjectId(payload);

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
      loading: false,
      error: null,
      ...(preserveSelection ? {} : { zoom: 1, panX: 0, panY: 0 }),
    });
  } catch (err) {
    store.setState({
      loading: false,
      error: err?.message || String(err),
    });
  } finally {
    dom.refreshBtn.disabled = false;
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
      const minW = isLeft ? 210 : 285;
      const maxW = Math.max(minW, window.innerWidth - 360 - otherWidth);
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
      const cur = isLeft ? dom.leftPane.offsetWidth : document.getElementById("right").offsetWidth;
      const delta = e.key === "ArrowRight" ? (isLeft ? 16 : -16) : (isLeft ? -16 : 16);
      const minW = isLeft ? 210 : 285;
      const clamped = Math.max(minW, Math.min(540, cur + delta));
      document.body.style.setProperty(prop, `${clamped}px`);
    });
  };
  attachHorizontal(dom.dragLeft, true);
  attachHorizontal(dom.dragRight, false);

  // UX-04: Draggable vertical split between Explorer (#tree) and Inspector (#inspector)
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
      const maxH = Math.max(120, leftRect.height - 160);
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
      const maxH = Math.max(120, leftRect.height - 160);
      const clamped = Math.max(110, Math.min(maxH, cur + delta));
      dom.inspector.open = true;
      document.body.style.setProperty("--insp-h", `${clamped}px`);
    });
  }
}

function wireEvents(dom) {
  // WB-04: Sample selector updates URL query so Refresh preserves selection
  dom.sampleSelect.addEventListener("change", () => {
    const key = dom.sampleSelect.value;
    if (key) {
      window.history.replaceState(null, "", `?sample=${encodeURIComponent(key)}`);
    }
    loadSnapshot(dom, key, { preserveSelection: false });
  });

  dom.unitSelect.addEventListener("change", () => {
    store.setState({ tempUnit: dom.unitSelect.value });
  });

  dom.refreshBtn.addEventListener("click", () => {
    loadSnapshot(dom, store.getState().selectedSample, {
      preserveSelection: true,
    });
  });

  dom.helpBtn.addEventListener("click", () => {
    const info = buildHelpContent();
    openModal(dom, info.title, info.html);
  });

  dom.underHoodBtn.addEventListener("click", () => {
    const info = buildUnderTheHoodContent(store.getState().snapshot);
    openModal(dom, info.title, info.html);
  });

  dom.modalClose.addEventListener("click", () => dom.modal.close());
  dom.modal.addEventListener("click", (e) => {
    if (e.target === dom.modal) dom.modal.close();
  });

  // 5-stage horizontal stepper
  dom.steps.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-stage-index]");
    if (!btn) return;
    const idx = Number(btn.getAttribute("data-stage-index"));
    const content = buildStageModalContent(store.getState().snapshot, idx);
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

  // CRITICAL LOOP FIX: Never call store.setState() inside a `toggle` listener on dom.tree.
  // Update closedGroups silently in-place only for user-initiated toggles when not rendering.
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

  // Collapse toggles
  const toggleL = () =>
    store.setState((s) => ({ hideLeft: !s.hideLeft }));
  const toggleR = () =>
    store.setState((s) => ({ hideRight: !s.hideRight }));
  dom.collapseLeft.addEventListener("click", toggleL);
  dom.toggleLeft.addEventListener("click", toggleL);
  dom.toggleRight.addEventListener("click", toggleR);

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

  // Right Study Review actions (Locate + Proposal Details)
  const handleStudyClick = (e) => {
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

    const btn = e.target.closest("[data-locate-id]");
    if (!btn) return;
    let id = btn.getAttribute("data-locate-id");
    if (!id) {
      const dim = btn.getAttribute("data-highlight-dim");
      const tags = (btn.getAttribute("data-highlight-tags") || "")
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
  dom.action.addEventListener("click", handleStudyClick);
  dom.studyScroll.addEventListener("click", handleStudyClick);

  // Readout Model counts link
  dom.readout.addEventListener("click", (e) => {
    const btn = e.target.closest('[data-action="open-hood"]');
    if (!btn) return;
    const info = buildUnderTheHoodContent(store.getState().snapshot);
    openModal(dom, info.title, info.html);
  });

  // Resizable splitters (horizontal & left vertical)
  wireSplitters(dom);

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

  const { samples, defaultSample } = await fetchSamples();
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
