/**
 * Application bootstrap and event wiring for ThermalFEA Workbench (Increment 1).
 */

import {
  buildHelpContent,
  buildStageModalContent,
  buildUnderTheHoodContent,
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
    collapseLeft: byId("collapse-left"),
    toggleLeft: byId("toggle-left"),
    toggleRight: byId("toggle-right"),
    findInput: byId("find-input"),
    tree: byId("tree"),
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
    studyFooter: byId("study-footer"),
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
    dom.studyFooter.innerHTML =
      "Check that the ThermalFEA Workbench server is running.";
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
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data?.samples) ? data.samples : [];
  } catch {
    return [];
  }
}

async function loadSnapshot(dom, sampleKey = null, { preserveSelection = false } = {}) {
  store.setState({ loading: true, error: null });
  dom.refreshBtn.disabled = true;
  try {
    const query = sampleKey ? `?sample=${encodeURIComponent(sampleKey)}` : "";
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
    const prev = store.getState();
    const prevIdValid =
      preserveSelection && prev.selectedId && index.objectsById.has(prev.selectedId);
    const selectedId = prevIdValid
      ? prev.selectedId
      : pickInitialObjectId(payload);

    const activeSample =
      sampleKey ||
      payload.meta?.source?.sample_key ||
      prev.selectedSample;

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

  // Ensure explorer & inspector are visible, never changing viewMode!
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
        panX: (300 - avgX) * targetZoom,
        panY: (248 - avgY) * targetZoom,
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
  const attach = (el, isLeft) => {
    el.addEventListener("pointerdown", (e) => {
      el.setPointerCapture(e.pointerId);
      el.classList.add("active");
    });
    el.addEventListener("pointermove", (e) => {
      if (!el.hasPointerCapture(e.pointerId)) return;
      const otherWidth = isLeft
        ? document.getElementById("right").offsetWidth
        : document.getElementById("left").offsetWidth;
      const minW = isLeft ? 210 : 275;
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
  };
  attach(dom.dragLeft, true);
  attach(dom.dragRight, false);
}

function wireEvents(dom) {
  // Header controls
  dom.sampleSelect.addEventListener("change", () => {
    const key = dom.sampleSelect.value;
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
    // CRITICAL: selecting an object (even Mesh or Results) never changes viewMode!
    store.setState({ selectedId: id });
  });

  dom.tree.addEventListener(
    "toggle",
    (e) => {
      const det = e.target;
      if (!(det instanceof HTMLDetailsElement)) return;
      const state = store.getState();
      if (state.searchQuery.trim()) return;
      const grp = det.getAttribute("data-group");
      if (!grp) return;
      const next = new Set(state.closedGroups);
      if (det.open) next.delete(grp);
      else next.add(grp);
      store.setState({ closedGroups: next });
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
        // Fallback selection prompt if clipboard unavailable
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

  // View mode tabs (independent of selection!)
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

  // Right Study & Proposal locate links
  const handleLocateClick = (e) => {
    const btn = e.target.closest("[data-locate-id]");
    if (!btn) return;
    let id = btn.getAttribute("data-locate-id");
    if (!id) {
      // Fallback: resolve from highlight tags via entity_map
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
  dom.action.addEventListener("click", handleLocateClick);
  dom.studyScroll.addEventListener("click", handleLocateClick);

  // Resizable splitters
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

  const samples = await fetchSamples();
  const urlParams = new URLSearchParams(window.location.search);
  const requestedSample = urlParams.get("sample");
  const sampleKeys = samples.map((s) => s.key || s.sample_key).filter(Boolean);
  const initialSample =
    requestedSample && sampleKeys.includes(requestedSample)
      ? requestedSample
      : sampleKeys[0] || null;

  store.setState({ samples, selectedSample: initialSample });
  await loadSnapshot(dom, initialSample);
}

document.addEventListener("DOMContentLoaded", init);
