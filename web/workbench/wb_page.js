/**
 * The model workspace of the study page (3C, UX-01): the Explorer tree, the Properties panel,
 * the drawing, the undo bar and the issue list of one native model, kept in sync both ways.
 * It shows server payloads and passes every change to ``ctx.edit``; it decides nothing about
 * saving, running or authority. One instance serves one study (typed text never crosses over).
 */

import { createCanvas } from "./wb_canvas.js";
import { createExtras, relatedText, relatedTo } from "./wb_geo.js";
import { createProps, undoBar } from "./wb_props.js";
import { createTree } from "./wb_tree.js";

/** A listener-free copy of a host element, so a new study starts with new widgets. */
function fresh(element) {
  const next = element.cloneNode(false);
  element.replaceWith(next);
  return next;
}

/** A short canvas label: "name · values", without the load kind and the target selection. */
export function shortLabel(label) {
  const cut = String(label || "").indexOf(": ");
  if (cut < 0) return label;
  const values = label.slice(cut + 2).split(" → ")[0].split(" · ").slice(1).join(" · ")
    .replace(/\bchar_length\b/g, "length").replace(/, multiplier 1(?![\d.])/, "");
  return values ? `${label.slice(0, cut)} · ${values}` : label.slice(0, cut);
}

/** The tree node of an address, or null. */
export function nodeOf(model, address) {
  const walk = (n) => (n.address === address ? n : (n.children || []).reduce((hit, c) => hit || walk(c), null));
  return (model?.tree?.groups || []).reduce((hit, g) => hit || walk(g), null);
}

/** Conditions that act on nothing now, in words for the drawing: it never shows them as applied. */
export function notApplied(model) {
  const nodes = ["loads", "contacts"].flatMap((key) => (model?.tree?.groups || []).find((g) => g.key === key)?.children || []);
  return nodes.filter((n) => n.target?.ok === false && n.state !== "suppressed").map((n) => `Not applied: ${n.label} · Missing target`);
}

/** What each stage draws besides the geometry (3D, UI-01). Mesh and fields come from their own calls. */
export const STAGE_LOOK = {
  define: { dimensions: true, materials: true, quiet: false },
  inspect: { dimensions: false, materials: false, quiet: true },
  review: { dimensions: true, materials: false, quiet: false },
  solve: { dimensions: true, materials: true, quiet: false },
  evaluate: { dimensions: false, materials: false, quiet: false },
};

/**
 * ``els``: tree, props, canvas, undo, tools, issues (button).
 * ``ctx``: api, edit, undo, redo, readOnly, notify, openTool, selected(), navigate(address).
 */
export function createWorkspace(els, ctx) {
  let model = null, drawing = null, drawn = "", selected = null, entity = null, mesh = null, entityRead = 0, located = false;
  let extras = null, showMesh = true, stage = "define", changed = [], before = null;
  const host = fresh(els.canvas);
  const canvas = createCanvas(host, {
    onSelect: picked,
    onHover: (info) => tree.mark(relatedFrom(info?.entity || entity)),
    describe: (dim, tag) => { const text = relatedText(model, dim, tag); return text ? `in ${text}` : ""; },
  });
  /** The objects that use a hovered or clicked entity are bold in the tree. */
  const relatedFrom = (e) => (e && typeof e.dim === "number" ? relatedTo(drawing, e.dim, e.tag).filter((a) => a !== "selection:all") : []);
  const treeHost = fresh(els.tree), propsHost = fresh(els.props), undoHost = fresh(els.undo);
  const tree = createTree(treeHost, {
    edit: ctx.edit,
    select: (address) => select(address, { from: "tree" }),
    readOnly: ctx.readOnly,
    notify: ctx.notify,
    resultAction: ctx.resultAction,
  });
  const props = createProps(propsHost, {
    api: ctx.api,
    edit: ctx.edit,
    loadGroups: ctx.loadGroups,
    model: () => model || { drawing: {}, tree: { groups: [] }, issues: [], unresolved: [] },
    readOnly: ctx.readOnly,
    notify: ctx.notify,
    select: (address) => select(address, { from: "props" }),
    canvas: {
      startPick: (options) => extras.startPick(options),
      finishPick: () => canvas.finishPick(),
      cancelPick: () => canvas.cancelPick(),
      select: (...args) => canvas.select(...args),
    },
    openTool: ctx.openTool,
  });

  /** A click in the drawing: select the object(s) there and describe the entity itself. */
  function picked(address, info = {}) {
    let next = address;
    if (info.additive && address && selected) {
      const kind = address.split(":")[0];
      const list = [selected].flat().filter((a) => typeof a === "string" && a.split(":")[0] === kind);
      next = list.includes(address) ? list.filter((a) => a !== address) : [...list, address];
      if (next.length < 2) next = next[0] ?? address;
    }
    select(next, { from: "canvas", hit: info.dim != null ? { dim: info.dim, tag: info.tag, addresses: info.addresses || [] } : null });
  }

  function highlight() {
    const group = typeof selected === "string" && selected.startsWith("loadgroup:") ? (model?.load_groups || []).find((g) => g.name === selected.slice(10)) : null;
    if (group) canvas.select(null, group.loads.flatMap((x) => (drawing?.entities?.[x.address] ? [drawing.entities[x.address]] : [])));
    else if (entity) canvas.select(typeof selected === "string" ? selected : null, [{ dim: entity.dim, tag: entity.tag }]);
    else if (Array.isArray(selected)) canvas.select(selected[0], selected.flatMap((a) => (drawing?.entities?.[a] ? [drawing.entities[a]] : [])));
    else canvas.select(selected);
  }

  async function select(address, { from = "page", hit = null } = {}) {
    selected = address || null;
    entity = hit;
    const read = ++entityRead;
    const forTree = typeof selected === "string" && !selected.startsWith("rev:") ? selected : null;
    if (from !== "tree" && model) tree.render(model, forTree);
    highlight();
    tree.mark(relatedFrom(hit));
    ctx.navigate(selected, from);
    if (hit) {
      const res = await ctx.api("model/entity", { dim: hit.dim, tag: hit.tag, which: model?.which || "draft" });
      if (read !== entityRead || entity !== hit) return;
      if (res.ok) { entity = { ...hit, facts: res.data.entity || res.data }; ctx.navigate(selected, "facts"); }
    }
  }

  /** The object shown in Properties (never a revision or a bare boundary). */
  function showProps() {
    const target = typeof selected === "string" && selected.startsWith("rev:") ? null : selected;
    return props.show(target);
  }

  function paintMesh() {
    if (!mesh || !showMesh) { canvas.setMesh(null); return; }
    const { nodes, outlines, at } = mesh;
    canvas.setMesh({ nodes, outlines, highlight: at >= 0 ? [at] : [] });
  }

  function paintTools() {
    const look = { labels: extras?.prefs.labels !== false, symbols: extras?.prefs.symbols !== false, mesh: showMesh };
    const toggle = (id, text, on) => `<button type="button" data-wsx="${id}" data-testid="sx-look-${id}" aria-pressed="${on}" class="${on ? "sel" : ""}">${text}</button>`;
    const html = `${mesh ? toggle("mesh", "Mesh", look.mesh) : ""}${stage === "evaluate" ? "" : toggle("labels", "Values", look.labels) + toggle("symbols", "Conditions", look.symbols)}<button type="button" data-wsx="zoom-out" data-testid="sx-zoom-out" aria-label="Zoom out">−</button><button type="button" data-wsx="zoom-in" data-testid="sx-zoom-in" aria-label="Zoom in">+</button><button type="button" data-wsx="fit" data-testid="sx-fit" title="Show the whole model">Fit</button>`;
    if (els.tools.innerHTML !== html) els.tools.innerHTML = html;
  }

  function onTool(event) {
    const id = event.target.closest("[data-wsx]")?.dataset.wsx;
    if (!id) return;
    if (id === "fit") canvas.fit();
    else if (id === "zoom-in") canvas.zoom(1.4);
    else if (id === "zoom-out") canvas.zoom(1 / 1.4);
    else {
      if (id === "mesh") { showMesh = !showMesh; paintMesh(); }
      else {
        extras.prefs[id] = !extras.prefs[id];
        canvas.setVisibility({ [id]: extras.prefs[id] });
      }
      paintTools();
      els.tools.querySelector(`[data-wsx="${id}"]`)?.focus();
    }
  }
  els.tools.addEventListener("click", onTool);
  extras = createExtras({ tools: els.tools, props: propsHost }, ctx, {
    canvas,
    tree,
    model: () => model,
    selected: () => selected,
    entity: () => entity,
    select: (address) => select(address, { from: "page" }),
    report: (dim, tag) => describeEntity(dim, tag),
    setEntity: (next) => { entity = next; entityRead += 1; ctx.navigate(selected, "facts"); },
    render: (next) => api.render(next),
    apply: () => paintTools(),
    evaluating: () => stage === "evaluate",
  });
  paintTools();

  /** Fill Selection with one entity of a picking mode, without leaving the pick. */
  async function describeEntity(dim, tag) {
    const read = ++entityRead;
    const res = await ctx.api("model/entity", { dim, tag, which: model?.which || "draft" });
    if (read !== entityRead || !res.ok) return;
    entity = { dim, tag, addresses: relatedFrom({ dim, tag }), facts: res.data.entity || res.data };
    tree.mark(entity.addresses);
    ctx.navigate(selected, "facts");
  }

  /** Stage emphasis, changed objects and what is not applied; all of it display only. */
  function paintLook() {
    canvas.setVisibility({ ...STAGE_LOOK[stage], changed: stage === "review" ? changed : [], before: stage === "review" ? before : null, notes: drawing && stage !== "evaluate" && model?.drawing?.symbols && drawing.symbols.length >= 0 ? notApplied(model).slice(0, 2) : [] });
  }

  /** Draw one model drawing (the draft's, the saved one, or none). */
  function setDrawing(next) {
    // an open entry or a lost target of the draft replaces the placeholder value of the drawing
    const word = (x) => (next === model?.drawing ? nodeOf(model, x.object)?.value : null) ?? x.value;
    drawing = next ? { ...next, symbols: (next.symbols || []).map((x) => ({ ...x, label: shortLabel(x.label), value: word(x) })) } : null;
    paintLook();
    const box = JSON.stringify(drawing?.bbox_m || null);
    canvas.setDrawing(drawing);
    if (box !== drawn) { drawn = box; if (drawing) canvas.fit(); }
    highlight();
  }

  const api = {
    canvas,
    get model() { return model; },
    get selected() { return selected; },
    get entity() { return entity; },
    tree,
    select,
    showProps,
    setDrawing,
    /** The draft model changed (or was read). Selection and typed text are kept. */
    render(next, { refresh = true } = {}) {
      model = next;
      if (!model) return;
      if (typeof selected === "string" && /^[a-z]+:/.test(selected) && !/^(add|group|rev|loadgroup):/.test(selected) && !hasNode(model, selected)) { selected = null; entity = null; }
      tree.render(model, typeof selected === "string" && !selected.startsWith("rev:") ? selected : null);
      undoBar(undoHost, model, { undo: ctx.undo, redo: ctx.redo });
      const count = (model.issues || []).length;
      els.issues.hidden = !count;
      els.issues.textContent = `${count} issue${count === 1 ? "" : "s"}`;
      els.issues.title = `${model.errors || 0} errors, ${model.warnings || 0} warnings`;
      els.issues.className = model.errors ? "bad" : "warn";
      extras.render();
      if (refresh) showProps();
    },
    /** The stage and, for Review, the addresses that differ from the saved revision and its drawing. */
    setStage(next, addresses = [], saved = null) {
      const tools = (stage === "evaluate") !== (next === "evaluate");
      stage = next;
      changed = addresses;
      before = saved;
      paintLook();
      if (!tools) return;
      // results are drawn without the inputs unless Evaluate's own overlay asks for them
      canvas.setVisibility({ symbols: stage !== "evaluate" && extras.prefs.symbols !== false });
      paintTools();
    },
    refreshProps: () => showProps(),
    showIssues() { selected = "issues"; entity = null; return props.show("issues"); },
    /** ``arrays`` of an inspection or preview mesh, or null. */
    setMesh(arrays) {
      const next = arrays ? { nodes: arrays.nodes || arrays.nodes_m, outlines: arrays.outlines, elements: arrays.elements || [], source: arrays, at: -1 } : null;
      if (next?.source === mesh?.source) return;
      mesh = next;
      if (!next && located) { located = false; canvas.fit(); } // leave the zoom on a worst element behind
      paintMesh();
      paintTools();
    },
    /** Bring one element of the drawn mesh into view (the server names it by number). */
    locate(worst) {
      if (!mesh || !worst) return false;
      showMesh = true;
      mesh.at = mesh.elements.indexOf(worst.element);
      paintMesh();
      paintTools();
      const t = canvas.getTransform?.();
      const [cx, cy] = worst.centroid_m || [];
      if (t && Number.isFinite(cx)) { canvas.setTransform({ cx, cy, scale: t.scale * 3 }); located = true; }
      return mesh.at >= 0;
    },
    flush: () => props.flush(),
    pending: () => props.pending(),
    destroy() {
      els.tools.removeEventListener("click", onTool);
      canvas.cancelPick?.();
      extras.destroy();
      canvas.destroy();
    },
    /** The study view changed (mesh, job): the status dots follow. */
    status: () => extras.status(),
  };
  return api;
}

function hasNode(model, address) {
  const walk = (n) => n.address === address || (n.children || []).some(walk);
  return (model.tree?.groups || []).some(walk) || !!model.drawing?.entities?.[address] || address.endsWith(":settings");
}
