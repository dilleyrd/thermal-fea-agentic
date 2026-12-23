/**
 * Model Explorer tree of the browser Workbench (3C, UX-01).
 *
 * Input is ``model.tree`` and ``model.issues`` of native_view. Group headers and add buttons call
 * ``ctx.select`` with the pseudo addresses ``group:<key>`` and ``add:<key>``, which the Properties
 * panel (wb_props.js) understands. Importing this module touches no DOM.
 */

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const tid = (s) => String(s).replace(/[^A-Za-z0-9_.:-]+/g, "-");

const ICONS = { geometry: "box", selections: "target", parts: "layers", materials: "therm", loads: "heat", contacts: "ins", flow: "down", streams: "down", nodes: "target", branches: "right", mesh: "mesh", meshrules: "mesh", analysis: "evaluate", solution: "hist", results: "hist" };
const STATES = { ok: ["", ""], warning: ["⚠", "Warning"], error: ["✖", "Error"], unresolved: ["?", "Incomplete"], suppressed: ["⏸", "Suppressed"] };
const ADDABLE = { geometry: "geometry feature", selections: "selection", parts: "part", materials: "material", loads: "load", contacts: "contact", streams: "stream", nodes: "node", branches: "branch", meshrules: "mesh rule" };

export function issueList(model) {
  const i = model?.issues;
  return Array.isArray(i) ? i : i?.issues || [];
}

/** Number of errors and warnings per object address. */
export function issueCounts(model) {
  const out = {};
  for (const i of issueList(model)) if (i.address) out[i.address] = (out[i.address] || 0) + 1;
  return out;
}

const isOpen = (node, level, expanded) => (expanded?.has(node.key) ? expanded.get(node.key) : level < 3);
const idOf = (node) => node.address || `group:${node.key}`;

/** The rows that are visible with the current expansion, in order. */
export function visibleRows(model, expanded) {
  const rows = [];
  const walk = (node, level, parent) => {
    const open = node.children?.length ? isOpen(node, level, expanded) : null;
    rows.push({ id: idOf(node), key: node.key, level, parent, open, node });
    if (open) node.children.forEach((c) => walk(c, level + 1, idOf(node)));
  };
  (model?.tree?.groups || []).forEach((g) => walk(g, 1, null));
  return rows;
}

/** Where an arrow, Home or End key goes: {focus} or {expand|collapse: key}, else null. */
export function keyMove(rows, current, key) {
  const i = rows.findIndex((r) => r.id === current);
  if (i < 0) return rows.length ? { focus: rows[0].id } : null;
  const row = rows[i];
  if (key === "ArrowDown") return { focus: rows[Math.min(i + 1, rows.length - 1)].id };
  if (key === "ArrowUp") return { focus: rows[Math.max(i - 1, 0)].id };
  if (key === "Home") return { focus: rows[0].id };
  if (key === "End") return { focus: rows[rows.length - 1].id };
  if (key === "ArrowRight") {
    if (row.open === false) return { expand: row.key };
    return row.open && rows[i + 1] ? { focus: rows[i + 1].id } : null;
  }
  if (key === "ArrowLeft") {
    if (row.open) return { collapse: row.key };
    return row.parent ? { focus: row.parent } : null;
  }
  return null;
}

/** The operation of a node menu action. ``extra`` is the new name for rename and copy. */
export function actionOp(address, action, { name, state } = {}) {
  const kind = address.split(":")[0], key = address.slice(kind.length + 1);
  if (action === "rename") return { op: "rename_object", object: address, name };
  if (action === "copy") return name ? { op: "copy_object", object: address, name } : { op: "copy_object", object: address };
  if (action === "remove") return { op: "remove_object", object: address };
  if (action === "suppress" && kind === "load") return { op: "edit_load", load: key, active: state === "suppressed" };
  return null;
}

/** The menu entries of a node (edit is selecting it). */
export function menuActions(node) {
  return (node.actions || []).filter((a) => a.action !== "edit" && a.action !== "add").map((a) => ({
    ...a, label: a.action === "suppress" ? (node.state === "suppressed" ? "Activate" : "Suppress") : a.action[0].toUpperCase() + a.action.slice(1),
  }));
}

export function treeHtml(model, { expanded = new Map(), selected = null, focused = null, menu = null, rename = null, readOnly = null, steps = null, related = null, summaries = true } = {}) {
  const counts = issueCounts(model);
  const total = (n) => (n.address ? counts[n.address] || 0 : 0) + (n.children || []).reduce((s, c) => s + total(c), 0);
  const rows = visibleRows(model, expanded);
  const tabId = rows.some((r) => r.id === focused) ? focused : rows.some((r) => r.id === selected) ? selected : rows[0]?.id;
  const item = (node, level) => {
    const id = idOf(node), kids = node.children || [], open = kids.length ? isOpen(node, level, expanded) : null;
    const [glyph, word] = STATES[node.state] || [node.state, node.state];
    const badge = total(node);
    const icon = !node.address ? ICONS[node.key] : null;
    const actions = node.address ? menuActions(node) : [];
    const add = !node.address && ADDABLE[node.key] && (node.actions || []).find((a) => a.action === "add");
    const label = rename?.address && rename.address === node.address
      ? `<input class="wbp-rename" data-testid="wbp-rename-input" aria-label="New name of ${esc(node.label)}" value="${esc(rename.text ?? node.label)}">`
      : `<span class="wbp-tlabel">${icon ? `<svg class="wbp-ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#tfea-${icon}"/></svg>` : ""}<span class="wbp-name" title="${esc(node.label)}">${esc(node.label)}</span></span>`;
    const why = add && (readOnly || (add.enabled ? "" : add.reason));
    const step = !node.address ? steps?.[node.key] : null;
    let html = `<li role="treeitem" class="wbp-ti${id === selected ? " wbp-sel" : ""}${node.address && related?.has(node.address) ? " wbp-related" : ""}" data-id="${esc(id)}" data-testid="wbp-node-${esc(tid(node.address || node.key))}" aria-level="${level}" aria-selected="${id === selected}"${open === null ? "" : ` aria-expanded="${open}"`} tabindex="${id === tabId ? 0 : -1}">
<div class="wbp-row" data-id="${esc(id)}">${kids.length ? `<button type="button" class="wbp-twist" tabindex="-1" data-twist="${esc(node.key)}" data-testid="wbp-twist-${esc(tid(node.key))}" aria-label="${open ? "Collapse" : "Expand"} ${esc(node.label)}">${open ? "▾" : "▸"}</button>` : '<span class="wbp-twist"></span>'}
${step ? `<span class="wbp-dot wbp-dot-${step.state}" data-testid="wbp-dot-${esc(tid(node.key))}" data-state="${step.state}" title="${esc(step.text)}"><span class="wbp-sr">${esc(step.text)}</span></span>` : ""}
<span class="wbp-tbody${node.address ? "" : " wbp-group"}">${label}<small class="wbp-summary" title="${esc(node.summary)}">${esc(node.summary)}</small></span>
${word ? `<span class="wbp-state wbp-state-${esc(node.state)}" title="${esc(word)}"><span aria-hidden="true">${glyph}</span><span class="wbp-sr">${esc(word)}</span></span>` : ""}
${badge ? `<span class="wbp-badge" aria-label="${badge} issue${badge === 1 ? "" : "s"}">${badge}</span>` : ""}
${add ? `<button type="button" class="wbp-mini" data-add="${esc(node.key)}" data-testid="wbp-tree-add-${esc(node.key)}" aria-label="Add ${esc(ADDABLE[node.key])}" title="${esc(why || `Add ${ADDABLE[node.key]}`)}"${why ? " disabled" : ""}>+</button>` : ""}
${actions.length ? `<button type="button" class="wbp-mini" data-menu="${esc(id)}" data-testid="wbp-menu-${esc(tid(id))}" aria-haspopup="true" aria-expanded="${menu === id}" aria-label="Actions for ${esc(node.label)}">⋯</button>` : ""}
</div>`;
    if (menu === id) {
      html += `<div class="wbp-menu" role="group" aria-label="Actions for ${esc(node.label)}">${actions.map((a) => {
        const reason = (a.action === "show" ? "" : readOnly) || (a.enabled ? "" : a.reason);
        return `<button type="button" data-act="${a.action}" data-on="${esc(id)}" data-testid="wbp-act-${a.action}"${reason ? " disabled" : ""}>${a.label}</button>${reason ? `<small class="wbp-reason">${esc(reason)}</small>` : ""}`;
      }).join("")}</div>`;
    }
    if (open) html += `<ul role="group">${kids.map((c) => item(c, level + 1)).join("")}</ul>`;
    return `${html}</li>`;
  };
  return `<ul role="tree" class="wbp-tree${summaries ? "" : " wbp-nosummary"}" aria-label="Model tree">${(model?.tree?.groups || []).map((g) => item(g, 1)).join("")}</ul>`;
}

/** The named plots as one more group of the tree; "Show" also answers a click on the row. */
export function withResults(model, plots) {
  if (!plots?.length || !model?.tree) return model;
  const actions = ["show", "rename", "duplicate", "delete"].map((action) => ({ action, enabled: true }));
  const children = plots.map((p) => ({ key: `plot:${p.name}`, address: `plot:${p.name}`, label: p.name, summary: p.kind, actions, children: [] }));
  const group = { key: "results", label: "Results", summary: `${plots.length} named plot${plots.length === 1 ? "" : "s"}`, actions: [], children };
  return { ...model, tree: { ...model.tree, groups: [...model.tree.groups, group] } };
}

export function createTree(host, ctx) {
  const expanded = new Map();
  let base = null, model = null, selected = null, focused = null, menu = null, rename = null, error = "";
  const view = { steps: null, related: new Set(), summaries: true, results: [] };
  const plotName = (address) => (address?.startsWith("plot:") ? address.slice(5) : null);

  const rows = () => visibleRows(model, expanded);
  const rowOf = (id) => rows().find((r) => r.id === id);
  const itemEl = (id) => [...host.querySelectorAll('[role="treeitem"]')].find((e) => e.dataset.id === id);

  function draw(wantFocus) {
    if (!model) return;
    const doc = host.ownerDocument, had = wantFocus || host.contains(doc.activeElement);
    host.innerHTML = treeHtml(model, { expanded, selected, focused, menu, rename, readOnly: ctx.readOnly?.(), ...view })
      + (error ? `<p class="wbp-error" role="alert" data-testid="wbp-tree-error">${esc(error)}</p>` : "");
    if (rename) host.querySelector(".wbp-rename")?.focus();
    else if (had) itemEl(focused || selected)?.focus();
  }

  async function run(op, label) {
    const res = await ctx.edit([op], label);
    error = res.ok ? "" : res.error;
    if (!res.ok) ctx.notify?.(res.error);
    return res;
  }

  async function act(id, action) {
    const node = rowOf(id)?.node;
    if (!node || (ctx.readOnly?.() && action !== "show")) return;
    menu = null;
    if (action === "rename") { rename = { address: node.address }; draw(); return; }
    if (plotName(node.address) !== null) { draw(true); await ctx.resultAction?.(plotName(node.address), action); return; }
    const res = await run(actionOp(node.address, action, { state: node.state }), `${action} ${node.label}`);
    if (res.ok && action === "copy") ctx.select(res.data?.results?.[0]?.address || node.address);
    draw(true);
  }

  async function commitRename() {
    if (!rename || rename.busy) return;
    const { address, text } = rename, node = rows().find((r) => r.node.address === address)?.node;
    if (text === undefined || text === node?.label) { rename = null; draw(true); return; }
    rename.busy = true;
    if (plotName(address) !== null) {
      rename = null;
      draw(true);
      await ctx.resultAction?.(plotName(address), "rename", text);
      return;
    }
    const res = await run(actionOp(address, "rename", { name: text }), `Rename ${node?.label}`);
    if (!res.ok) { if (rename) rename.busy = false; draw(); return; } // the typed name stays
    rename = null;
    const next = res.data?.results?.[0]?.address || address;
    focused = next;
    ctx.select(next);
    draw(true);
  }

  host.addEventListener("click", (e) => {
    const t = e.target.closest("button, .wbp-row, input");
    if (!t || t.tagName === "INPUT") return;
    if (t.dataset.twist !== undefined) {
      const row = rows().find((r) => r.key === t.dataset.twist);
      expanded.set(t.dataset.twist, !row.open);
      focused = row.id;
      draw(true);
    } else if (t.dataset.add) ctx.select(`add:${t.dataset.add}`);
    else if (t.dataset.menu) { menu = menu === t.dataset.menu ? null : t.dataset.menu; focused = t.dataset.menu; draw(true); }
    else if (t.dataset.act) act(t.dataset.on, t.dataset.act);
    else if (t.dataset.id && plotName(t.dataset.id) !== null) { focused = t.dataset.id; menu = null; draw(true); ctx.resultAction?.(plotName(t.dataset.id), "show"); }
    else if (t.dataset.id) { focused = selected = t.dataset.id; menu = null; ctx.select(t.dataset.id); draw(true); }
  });
  host.addEventListener("input", (e) => { if (rename && e.target.classList.contains("wbp-rename")) rename.text = e.target.value; });
  host.addEventListener("focusout", (e) => { if (rename && !rename.busy && !error && e.target.classList?.contains("wbp-rename") && e.target.isConnected) commitRename(); });
  host.addEventListener("keydown", (e) => {
    if (e.target.classList.contains("wbp-rename")) {
      if (e.key === "Enter") { e.preventDefault(); commitRename(); }
      if (e.key === "Escape") { e.preventDefault(); focused = rename.address; rename = null; error = ""; draw(true); }
      return;
    }
    if (e.target.tagName === "BUTTON" && e.key !== "Escape") return;
    const li = e.target.closest('[role="treeitem"]');
    if (!li) return;
    const id = li.dataset.id, node = rowOf(id)?.node;
    const can = (a) => node && menuActions(node).find((x) => x.action === a && x.enabled);
    const move = keyMove(rows(), id, e.key);
    if (move) {
      e.preventDefault();
      if (move.expand) { expanded.set(move.expand, true); focused = id; }
      else if (move.collapse) { expanded.set(move.collapse, false); focused = id; }
      else focused = move.focus;
      draw(true);
    } else if ((e.key === "Enter" || e.key === " ") && plotName(id) !== null) { e.preventDefault(); act(id, "show"); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selected = focused = id; ctx.select(id); draw(true); }
    else if (e.key === "F2" && can("rename")) { e.preventDefault(); act(id, "rename"); }
    else if (e.key === "Delete" && (can("remove") || can("delete"))) { e.preventDefault(); act(id, can("delete") ? "delete" : "remove"); }
    else if (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey)) { e.preventDefault(); menu = id; focused = id; draw(true); host.querySelector(".wbp-menu button:not([disabled])")?.focus(); }
    else if (e.key === "Escape" && menu) { e.preventDefault(); focused = menu; menu = null; draw(true); }
  });

  /** Open the ancestors of an address so that its row is shown. */
  function reveal(address) {
    const walk = (node, path) => {
      if (idOf(node) === address) { path.forEach((k) => expanded.set(k, true)); return true; }
      return (node.children || []).some((c) => walk(c, [...path, node.key]));
    };
    (model?.tree?.groups || []).some((g) => walk(g, []));
  }

  return {
    /** Close an open action menu of a node. */
    closeMenu() { if (menu) { menu = null; draw(); } },
    /** Status dots per group, related (bold) rows and the summary column. */
    decorate(next) {
      const state = () => JSON.stringify([view.steps, [...view.related], view.summaries, view.results]);
      const before = state();
      Object.assign(view, next);
      model = withResults(base, view.results);
      if (before !== state() && !rename) draw();
    },
    /** Bold rows without redrawing (used while the pointer moves over the drawing). */
    mark(addresses) {
      view.related = new Set(addresses);
      for (const li of host.querySelectorAll('[role="treeitem"]')) li.classList.toggle("wbp-related", view.related.has(li.dataset.id));
    },
    render(next, selectedAddress = selected) {
      const changed = selectedAddress !== selected;
      base = next;
      model = withResults(base, view.results);
      selected = selectedAddress;
      if (changed && selected) { reveal(selected); focused = selected; }
      draw();
    },
    focus(address) {
      reveal(address);
      focused = address;
      draw(true);
      itemEl(address)?.focus();
    },
  };
}
