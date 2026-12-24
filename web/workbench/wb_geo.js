/**
 * Geometry-side additions of the model workspace (3C): the View menu, the picking modes, the
 * to-do steps, the Issues and Messages panes and the selection conveniences. It reads server
 * payloads and sends every change as a typed operation through ``ctx.edit``. The only arithmetic
 * is the conversion of drawing coordinates to the display length unit. Importing this module
 * touches no DOM; the exported helpers are pure.
 */

import { LENGTH_UNITS, formatLength, insideLoops } from "./wb_canvas.js";
import { icon } from "./wb_symbols.js";
import { esc, issueList } from "./wb_tree.js";
import { revName } from "./rev.js";

/* ------------------------------------------------------------------ pure helpers */

/** Validation codes that a to-do step shows instead of an error row. */
const STEP_CODES = { "no-region": "parts", "no-temperature-reference": "loads" };

const groupsOf = (model) => model?.tree?.groups || [];
export const childrenOf = (model, key) => groupsOf(model).find((g) => g.key === key)?.children || [];

/**
 * One status per tree section: {state: "done"|"todo"|"problem", text, todo}. ``todo`` is the
 * unfinished step itself, kept when the section also has a mistake. ``view`` is the study view.
 */
export function stepsFor(model, view = null) {
  if (!model) return {};
  const issues = issueList(model);
  const built = (model.drawing?.surfaces || []).length > 0 && model.build?.ok !== false;
  const has = (code) => issues.some((i) => i.code === code);
  const solved = view?.study?.model_state === "solved" && !model.dirty;
  const transient = /transient/.test(childrenOf(model, "analysis")[0]?.summary || "");
  const count = (key) => childrenOf(model, key).length;
  const rows = {
    geometry: [built, "Create a surface", "Geometry is built"],
    selections: [true, "", count("selections") ? "Selections are defined" : "No selection is required"],
    parts: [count("parts") > 0 && !has("no-region") && !has("missing-material"), "Give every surface a part with a material", "Every surface has a part and a material"],
    materials: [count("materials") > 0, "Add a material", "Materials are defined"],
    loads: [count("loads") > 0 && !has("no-temperature-reference"), "Add a condition that sets the temperature level", "The temperature level is set"],
    contacts: [true, "", count("contacts") ? "Contacts are defined" : "No contact is required"],
    flow: [true, "", "Flow is optional"],
    mesh: [!!view?.inspection?.current || solved, "Generate the mesh (Inspect)", "Meshed"],
    analysis: [true, "", transient ? "Transient settings and initial state are set" : "Analysis settings are set"],
    solution: [solved, "Solve the saved revision", "Solved: the results match the model"],
  };
  const out = {};
  const lost = (key) => childrenOf(model, key).filter((n) => n.target?.ok === false && n.state !== "suppressed");
  for (const [key, [done, todo, ok]] of Object.entries(rows)) {
    const mistakes = issues.filter((i) => i.severity === "error" && i.stage === key && !STEP_CODES[i.code]);
    const todoText = done ? null : todo;
    out[key] = mistakes.length
      ? { state: "problem", text: `${mistakes.length} problem${mistakes.length > 1 ? "s" : ""}: ${mistakes[0].message}`, todo: todoText }
      : lost(key).length ? { state: "problem", text: `Not applied, missing target: ${lost(key).map((n) => n.label).join(", ")}`, todo: todoText }
      : { state: done ? "done" : "todo", text: done ? `Done: ${ok}` : `To do: ${todo}`, todo: todoText };
  }
  return out;
}

/** The Validate list: to-do steps, then errors, then warnings, with the counts. */
export function checkRows(model, view = null) {
  const todo = Object.entries(stepsFor(model, view)).filter(([, s]) => s.todo).map(([key, s]) => ({ kind: "todo", text: s.todo, group: key }));
  const issues = issueList(model).filter((i) => !STEP_CODES[i.code]);
  const row = (i) => ({ kind: i.severity, text: i.message, remedy: i.remedy || "", address: i.address || null, group: i.stage || null, entity: i.entity || null });
  const errors = issues.filter((i) => i.severity === "error").map(row);
  const warnings = issues.filter((i) => i.severity !== "error").map(row);
  const n = (list, word) => `${list.length} ${word}${list.length === 1 ? "" : "s"}`;
  return { rows: [...todo, ...errors, ...warnings], text: `${todo.length} to do · ${n(errors, "error")} · ${n(warnings, "warning")}` };
}

/** Every object that uses one drawn entity. */
export function relatedTo(drawing, dim, tag) {
  return Object.entries(drawing?.entities || {}).filter(([, e]) => e.dim === dim && e.tags.includes(tag)).map(([a]) => a);
}

const RELATED_WORD = { part: "part", selection: "set", load: "load", contact: "contact", stream: "stream" };

/** "part A, set edge, load Hot" for one entity, from the model's own labels. */
export function relatedText(model, dim, tag) {
  const labels = new Map();
  const walk = (n) => { if (n.address) labels.set(n.address, n.label); (n.children || []).forEach(walk); };
  groupsOf(model).forEach(walk);
  return relatedTo(model?.drawing, dim, tag).filter((a) => RELATED_WORD[a.split(":")[0]] && a !== "selection:all")
    .map((a) => `${RELATED_WORD[a.split(":")[0]]} ${labels.get(a) || a.slice(a.indexOf(":") + 1)}`).join(", ");
}

/** The geometry feature (the latest owner) behind each picked entity, without repeats. */
export function featureIds(drawing, dim, tags) {
  const key = ["points", "curves", "surfaces"][dim];
  const out = [];
  for (const tag of tags || []) {
    const id = drawing?.[key]?.find((e) => e.tag === tag)?.ops?.at(-1);
    if (id && !out.includes(id)) out.push(id);
  }
  return out;
}

/** Surface groups and legend of "Color by": "part", "material" or "none". */
export function colorGroups(model, mode = "part") {
  const entities = model?.drawing?.entities || {};
  const names = {};
  const parts = childrenOf(model, "parts");
  for (const node of parts) for (const tag of entities[node.address]?.tags || []) names[tag] = node.label;
  const nodes = mode === "material" ? childrenOf(model, "materials") : parts;
  const groups = mode === "none" ? [] : nodes.map((n) => ({ label: n.label, tags: entities[n.address]?.tags || [] })).filter((g) => g.tags.length);
  return { title: mode === "material" ? "Material" : "Part", legend: mode !== "none", groups, names };
}

/** Warnings and refusals that a server reply carries: [{level, text}]. */
export function replyMessages(ok, data) {
  const text = (w) => (typeof w === "string" ? w : w?.message || "");
  if (!ok) return data?.error ? [{ level: "error", text: data.error }] : [];
  return [...(data?.result?.warnings || []), ...(data?.warnings || []), ...(data?.asset?.warnings || []), ...(data?.notes || [])]
    .filter((w) => text(w)).map((w) => ({ level: "warning", text: text(w) }));
}

/** A file name for the picture of a model: no characters a file system refuses. */
export function pictureName(name) {
  const stem = String(name || "").replace(/[^\p{L}\p{N} _.()-]+/gu, "-").replace(/^[ .-]+|[ .-]+$/g, "").slice(0, 60);
  return `${stem || "model"}.png`;
}

/** The Messages list: server records, stored run logs, then reply warnings not among them. */
export function messageRows(records, runs, replies) {
  const rows = [...records, ...(runs || []).map((r) => ({ ...r, source: `run of ${revName(r.revision)}` }))];
  const seen = new Set(rows.map((r) => r.text));
  return [...rows, ...replies.filter((r) => !seen.has(r.text))];
}

/* ------------------------------------------------------------------ DOM */

const VIEW_KEY = "thermalfea-study-view";
const VIEW_DEFAULT = { issues: false, messages: false, summary: true, colorBy: "part", partNames: false, labels: true, symbols: true, suppressed: false, dpi: 150 };
const readPrefs = (win) => {
  try { return { ...VIEW_DEFAULT, ...JSON.parse(win.localStorage.getItem(VIEW_KEY) || "{}") }; } catch { return { ...VIEW_DEFAULT }; }
};
const MODES = [["none", "Select: any"], ["0", "Select: point"], ["1", "Select: boundary"], ["2", "Select: part"], ["node", "Select: mesh node"], ["element", "Select: element"]];

/**
 * ``els``: the workspace elements; ``ctx``: the workspace context plus ``view()``; ``ws`` is
 * {canvas, tree, model(), selected(), entity(), select(address), report(dim, tag),
 * setEntity(entity), render(model), apply()}. Returns the calls wb_page makes.
 */
export function createExtras(els, ctx, ws) {
  const doc = els.props.ownerDocument, win = doc.defaultView;
  const prefs = readPrefs(win);
  const save = () => { try { win.localStorage.setItem(VIEW_KEY, JSON.stringify(prefs)); } catch { /* private mode */ } };
  const listeners = [], made = [];
  const on = (target, type, fn, capture = false) => { target.addEventListener(type, fn, capture); listeners.push([target, type, fn, capture]); };
  const el = (tag, className, html = "") => { const e = doc.createElement(tag); e.className = className; e.innerHTML = html; return e; };
  const model = () => ws.model();
  const drawing = () => model()?.drawing;

  let kept = null; // {dim, tags}: what was picked last in a selection mode
  let pending = null; // another set chosen for a field, waiting for Update
  let choice = null; // a re-pick of a field's set: change it, or save a new one
  let pickField = null, passing = false, gone = false;
  let features = []; // the geometry features selected last, for "Use selection" in a new form

  /* ---------------- toolbar */
  const bar = els.tools.parentElement;
  const mode = el("select", "wbg-mode", MODES.map(([v, t]) => `<option value="${v}">${t}</option>`).join(""));
  mode.setAttribute("data-testid", "wbg-mode");
  mode.setAttribute("aria-label", "Selection mode");
  const tools = el("span", "wbg-bar", '<button type="button" data-testid="wbg-validate">Validate</button>');
  const menu = el("details", "wbg-menu", `<summary data-testid="wbg-view">View ${icon("down", "wb-caret")}</summary><div class="wbg-menu-list" data-testid="wbg-view-list"></div>`);
  bar.insertBefore(mode, els.tools);
  bar.append(tools, menu);
  made.push(mode, tools, menu);

  const dock = el("div", "wbg-dock");
  dock.hidden = true;
  dock.setAttribute("data-testid", "wbg-dock");
  dock.innerHTML = `<section class="wbg-pane" data-testid="wbg-issues"><header>Issues and to-do <span data-testid="wbg-counts"></span></header><ul></ul></section>
<section class="wbg-pane" data-testid="wbg-messages"><header>Messages <span data-testid="wbg-message-count"></span></header><ul></ul></section>`;
  bar.parentElement.appendChild(dock);
  made.push(dock);

  const sidebarOpen = (name) => doc.querySelector(`[data-testid="wb-collapse-${name}"]`)?.getAttribute("aria-expanded") !== "false";

  function paintMenu() {
    const box = (key, text, on_) => `<label><input type="checkbox" data-view="${key}" data-testid="wbg-show-${key}"${on_ ? " checked" : ""}> ${text}</label>`;
    const pick = (id, label, options, value) => `<label class="wbg-row">${label}<select data-view="${id}" data-testid="wbg-${id}">${options.map(([v, t]) => `<option value="${v}"${String(v) === String(value) ? " selected" : ""}>${t}</option>`).join("")}</select></label>`;
    const t = ws.canvas.getTransform?.() || {};
    const [h, v] = drawing()?.axisymmetric ? ["r", "z"] : ["x", "y"];
    const axis = t.sx > 1 ? "x" : t.sy > 1 ? "y" : "none";
    menu.lastElementChild.innerHTML = `<h5>Panes</h5>${box("model", "Model", sidebarOpen("left"))}${box("properties", "Properties", sidebarOpen("right"))}${box("messages", "Messages", prefs.messages)}${box("issues", "Issues", prefs.issues)}${box("summary", "Summary column", prefs.summary)}
<h5>Drawing</h5>${pick("colorBy", "Color by", [["part", "Part"], ["material", "Material"], ["none", "None"]], prefs.colorBy)}${box("partNames", "Part names", prefs.partNames)}${box("labels", "Condition values", prefs.labels)}${box("symbols", "Condition symbols", prefs.symbols)}${box("suppressed", "Suppressed conditions", prefs.suppressed)}
${pick("stretch", "Stretch", [["none", "True scale"], ["x", h], ["y", v]], axis)}${pick("factor", "Factor", [2, 5, 10, 20, 50, 100].map((n) => [n, `×${n}`]), axis === "none" ? 10 : Math.max(t.sx, t.sy))}
<h5>Picture</h5>${pick("dpi", "Resolution", [[96, "96 dpi"], [150, "150 dpi"], [300, "300 dpi"]], prefs.dpi)}<button type="button" data-testid="wbg-save-picture">Save picture…</button>
<h5>Geometry and layout</h5><button type="button" data-testid="wbg-rebuild">Rebuild geometry</button><button type="button" data-testid="wbg-reset">Reset layout and view</button>`;
  }

  /** Apply the view preferences to the drawing, the tree and the panes. */
  function applyView() {
    ws.canvas.setVisibility({ labels: prefs.labels, ...(ws.evaluating?.() ? {} : { symbols: prefs.symbols }), suppressed: prefs.suppressed, partNames: prefs.partNames, colors: prefs.colorBy !== "none" });
    ws.canvas.setColoring(colorGroups(model(), prefs.colorBy));
    ws.tree.decorate({ summaries: prefs.summary, steps: stepsFor(model(), ctx.view?.()) });
    dock.hidden = !prefs.issues && !prefs.messages;
    dock.children[0].hidden = !prefs.issues;
    dock.children[1].hidden = !prefs.messages;
    paintIssues();
    paintMessages();
  }

  on(menu, "toggle", () => {
    if (!menu.open) return;
    paintMenu();
    // the list hangs from the button's right edge; a button near the left of a wrapped toolbar
    // would push it under the sidebar, so it is moved right until it is inside the drawing column
    const list = menu.lastElementChild;
    list.style.right = "0px";
    const short = bar.parentElement.getBoundingClientRect().left + 6 - list.getBoundingClientRect().left;
    if (short > 0) list.style.right = `${-short}px`;
  });
  on(doc, "pointerdown", (e) => { if (menu.open && !menu.contains(e.target)) menu.open = false; });
  on(menu, "keydown", (e) => { if (e.key === "Escape") { menu.open = false; menu.firstElementChild.focus(); e.stopPropagation(); } });
  on(menu, "change", (e) => {
    const key = e.target.dataset.view;
    if (key === "model" || key === "properties") {
      const name = key === "model" ? "left" : "right";
      if (sidebarOpen(name) !== e.target.checked) doc.querySelector(`[data-testid="wb-collapse-${name}"]`)?.click();
      return;
    }
    if (key === "stretch" || key === "factor") {
      const axis = menu.querySelector('[data-view="stretch"]').value, factor = Number(menu.querySelector('[data-view="factor"]').value);
      ws.canvas.setExaggeration(axis === "x" ? factor : 1, axis === "y" ? factor : 1);
      return;
    }
    prefs[key] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
    save();
    applyView();
    ws.apply();
    if (key === "messages") fetchMessages();
  });
  on(menu, "click", async (e) => {
    const id = e.target.closest("button")?.dataset.testid;
    if (id === "wbg-save-picture") {
      menu.open = false;
      try {
        const blob = await ws.canvas.picture(Number(prefs.dpi) || 150);
        const link = doc.createElement("a");
        link.href = win.URL.createObjectURL(blob);
        link.download = pictureName(model()?.name);
        link.click();
        win.setTimeout(() => win.URL.revokeObjectURL(link.href), 1000);
        reply("info", `Picture saved as ${link.download}.`);
      } catch { ctx.notify?.("The picture could not be made."); }
    } else if (id === "wbg-reset") {
      Object.assign(prefs, VIEW_DEFAULT);
      save();
      doc.querySelector('[data-testid="wb-layout-reset"]')?.click();
      ws.canvas.setExaggeration(1, 1);
      applyView();
      ws.apply();
      paintMenu();
    } else if (id === "wbg-rebuild") {
      const res = await ctx.api("model", { which: "draft" });
      menu.open = false;
      if (!res.ok) return;
      ws.render(res.data.model);
      const bad = res.data.model.build?.error;
      reply(bad ? "error" : "info", bad ? `Rebuild failed: ${bad}` : "Geometry rebuilt.");
    }
  });

  /* ---------------- Issues and Messages */
  function paintIssues() {
    if (!prefs.issues || !model()) return;
    const { rows, text } = checkRows(model(), ctx.view?.());
    dock.querySelector('[data-testid="wbg-counts"]').textContent = text;
    const word = { todo: "To do", error: `${icon("error", "wb-mark")} Error`, warning: `${icon("warning", "wb-mark")} Warning` };
    const html = rows.map((r, i) => `<li class="wbg-${r.kind}" data-row="${i}" data-testid="wbg-row-${i}"><b>${word[r.kind]}</b><span>${esc(r.text)}${r.remedy ? ` <small>${esc(r.remedy)}</small>` : ""}</span><button type="button" data-open="${i}" data-testid="wbg-open-${i}">Open</button></li>`).join("")
      || '<li class="wbg-info"><span>Nothing to do, no errors or warnings.</span></li>';
    const list = dock.children[0].querySelector("ul");
    if (list.dataset.html !== html) { list.dataset.html = html; list.innerHTML = html; }
  }
  function openRow(index) {
    const row = checkRows(model(), ctx.view?.()).rows[index];
    if (!row) return;
    if (row.address) ws.select(row.address);
    else if (row.group) {
      const creatable = ["geometry", "parts", "materials", "loads"].includes(row.group) && !childrenOf(model(), row.group).length;
      ws.select(creatable ? `add:${row.group}` : row.group === "mesh" ? "mesh:settings" : row.group === "analysis" || row.group === "solution" ? "analysis:settings" : `group:${row.group}`);
    }
    if (row.entity) ws.canvas.select(row.address, row.entity.tags.map((tag) => ({ dim: row.entity.dim, tag })));
  }
  on(dock, "click", (e) => { const b = e.target.closest("[data-open]"); if (b) openRow(Number(b.dataset.open)); });
  on(dock, "dblclick", (e) => { const li = e.target.closest("[data-row]"); if (li) openRow(Number(li.dataset.row)); });
  on(tools, "click", () => { prefs.issues = true; save(); applyView(); });

  let records = [], runs = [], replies = [], last = 0, reading = false, again = false;
  function paintMessages() {
    if (!prefs.messages) return;
    const word = { info: "Info", warning: "Warning", error: "Error" };
    const rows = messageRows(records, runs, replies);
    dock.querySelector('[data-testid="wbg-message-count"]').textContent = `${rows.length}`;
    const html = rows.map((m) => `<li class="wbg-${esc(m.level)}" data-level="${esc(m.level)}"><b>${word[m.level] || "Info"}</b><span>${esc(m.text)}${m.source ? ` <small>${esc(m.source)}</small>` : ""}</span></li>`).join("") || "<li><span>No messages.</span></li>";
    const list = dock.children[1].querySelector("ul");
    if (list.dataset.html !== html) { list.dataset.html = html; list.innerHTML = html; list.scrollTop = list.scrollHeight; }
  }
  /** Read the server's log records, only while the pane is shown. */
  async function fetchMessages() {
    if (!prefs.messages || gone) return;
    if (reading) { again = true; return; }
    reading = true;
    const res = await ctx.api("messages", { after: last });
    reading = false;
    if (gone) return;
    if (res.ok) {
      records = [...records, ...(res.data.records || []).filter((r) => r.seq > last)].slice(-300);
      last = res.data.last ?? last;
      runs = res.data.runs || [];
      paintMessages();
    }
    if (again) { again = false; fetchMessages(); }
  }
  function reply(level, text) {
    if (replies.at(-1)?.text === text) return;
    replies = [...replies, { level, text }].slice(-100);
    paintMessages();
  }
  let timer = 0;
  on(win, "sx-reply", (e) => {
    const { path, ok, data } = e.detail;
    if (path.endsWith("/messages")) return;
    for (const m of replyMessages(ok, data)) reply(m.level, m.text);
    win.clearTimeout(timer);
    timer = win.setTimeout(fetchMessages, 150);
  });

  /* ---------------- selection modes */
  const endMode = () => { mode.value = "none"; };

  async function createSet(name, tags, dim) {
    const res = await ctx.edit([{ op: "add_selection", name, target: { dim, entities: tags } }], `Create set ${name}`);
    if (!res.ok) { ctx.notify?.(res.error); return false; }
    return true;
  }

  function report(dim, tag, mesh) {
    if (typeof dim === "number") { ws.report(dim, tag); return; }
    const unit = model()?.units?.length;
    const center = (e) => [0, 1].map((k) => e.reduce((s, n) => s + mesh.nodes[n][k], 0) / e.length);
    const at = dim === "node" ? mesh.nodes[tag] : center(mesh.outlines[tag]);
    const title = dim === "node" ? `Node ${tag + 1}: x ${formatLength(at[0], unit)}, y ${formatLength(at[1], unit)}` : `Element ${tag + 1}: ${mesh.outlines[tag].length} nodes`;
    // a node lies on its elements: name the parts of the elements that use it
    const centers = dim === "element" ? [at] : mesh.outlines.filter((e) => e.includes(tag)).map(center);
    const names = colorGroups(model(), "part").names;
    const parts = [...new Set(centers.flatMap(([x, y]) => (drawing()?.surfaces || []).filter((s) => insideLoops(s.loops, x, y)).map((s) => names[s.tag]).filter(Boolean)))];
    ws.setEntity({ dim, tag, facts: { title, parts }, addresses: [] });
  }

  function startMode(dim, mesh = null) {
    let before = [];
    ws.canvas.startPick({
      dim, mesh, multi: true, initial: [],
      onChange: (tags) => {
        const latest = tags.find((t) => !before.includes(t)) ?? tags.at(-1);
        before = tags;
        kept = { dim, tags };
        if (latest !== undefined) report(dim, latest, mesh);
      },
      onFinish: (tags) => { kept = { dim, tags }; endMode(); ws.canvas.select(null, tags.map((tag) => ({ dim, tag }))); },
      onCancel: () => { kept = null; endMode(); },
      onName: typeof dim === "number" ? async (name, tags) => {
        if (await createSet(name, tags, dim)) { ws.canvas.finishPick(); reply("info", `Set ${name} created.`); }
      } : null,
    });
  }

  on(mode, "change", async () => {
    const value = mode.value;
    ws.canvas.cancelPick();
    mode.value = value;
    kept = null;
    if (value === "none") return;
    if (value === "node" || value === "element") {
      const res = await ctx.api("model/mesh", {});
      if (!res.ok) { endMode(); ctx.notify?.(res.data?.error || "The mesh could not be generated."); return; }
      if (mode.value === value) startMode(value, res.data.arrays);
    } else startMode(Number(value));
  });

  /** What "Use selection" refers to: the picked entities, else the clicked one or selected features. */
  function currentIds() {
    if (kept && typeof kept.dim === "number" && kept.tags.length) return featureIds(drawing(), kept.dim, kept.tags);
    if (ws.canvas.picking) return [];
    const entity = ws.entity();
    if (entity && typeof entity.dim === "number") return featureIds(drawing(), entity.dim, [entity.tag]);
    return features;
  }

  /* ---------------- picks started by the Properties panel */
  const host = els.props;
  const q = (id) => host.querySelector(`[data-testid="${id}"]`);
  const adding = () => !!q("wbp-create");

  async function until(fn, ms = 6000) {
    for (let i = 0; i < ms / 50; i += 1) { const v = fn(); if (v) return v; await new Promise((r) => win.setTimeout(r, 50)); }
    return null;
  }
  async function chooseSet(id, name) {
    const select = await until(() => { const s = q(`wbp-field-${id}`); return s && [...s.options].some((o) => o.value === name) ? s : null; });
    if (!select) return;
    passing = true;
    select.value = name;
    select.dispatchEvent(new win.Event("change", { bubbles: true }));
    passing = false;
  }

  function startPick(options) {
    const field = pickField;
    pickField = null;
    kept = null;
    endMode();
    if (options.mode === "coordinate" || !field) return ws.canvas.startPick(options);
    const { dim, onFinish } = options;
    return ws.canvas.startPick({
      ...options,
      onName: async (name, tags) => {
        if (!(await createSet(name, tags, dim))) return;
        ws.canvas.cancelPick();
        await chooseSet(field.id, name);
      },
      onFinish: (tags) => {
        const old = field.existing && field.value ? drawing()?.entities?.[`selection:${field.value}`]?.tags : null;
        if (!old) { onFinish?.(tags); return; }
        onFinish?.([]); // nothing is sent until the owner chooses
        if (tags.length && JSON.stringify([...old].sort()) !== JSON.stringify([...tags].sort())) {
          choice = { name: field.value, tags, address: ws.selected(), keep: () => onFinish?.(tags) };
          decorate();
        }
      },
    });
  }

  on(host, "click", (e) => {
    const id = e.target.closest("button")?.dataset.testid || "";
    if (!id.startsWith("wbp-pick-") || id === "wbp-pick-finish" || id === "wbp-pick-cancel") return;
    const name = id.slice("wbp-pick-".length);
    const select = q(`wbp-field-${name}`);
    pickField = { id: name, existing: !adding(), value: select?.dataset.p === "v" ? select.value : "" };
    pending = null;
    choice = null;
  }, true);

  // choosing another set on an existing object waits for Update
  on(host, "change", (e) => {
    const t = e.target;
    if (passing || adding() || t.dataset.p !== "v" || t.tagName !== "SELECT" || !t.parentElement.querySelector('[data-do="pick"]')) return;
    e.stopPropagation();
    const id = t.dataset.testid.slice("wbp-field-".length);
    const from = [...t.options].find((o) => o.defaultSelected)?.value ?? "";
    pending = t.value && t.value !== from ? { id, from, to: t.value, address: ws.selected() } : null;
    if (pending) ws.canvas.select(`selection:${t.value}`);
    decorate();
  }, true);

  function setFields(values) {
    for (const [name, value] of Object.entries(values)) {
      const input = q(`wbp-field-${name}`);
      if (!input) continue;
      input.value = value;
      input.dispatchEvent(new win.Event("input", { bubbles: true }));
    }
  }
  function placeMove() {
    pickField = null;
    ws.canvas.startPick({
      dim: 0, mode: "coordinate", multi: true,
      onChange: (points) => { if (points.length >= 2) ws.canvas.finishPick(); },
      onFinish: (points) => {
        if (points.length < 2) return;
        const [a, b] = points;
        const to = (name, m) => String(Number((m / (LENGTH_UNITS[q(`wbp-unit-${name}`)?.value] || 1)).toPrecision(9)));
        setFields({ dx: to("dx", b.x_m - a.x_m), dy: to("dy", b.y_m - a.y_m) });
      },
    });
  }

  function addFrom(id, ids) {
    for (const value of ids) {
      const select = q(`wbp-field-${id}`);
      if (!select || ![...select.options].some((o) => o.value === value)) continue;
      select.value = value;
      select.dispatchEvent(new win.Event("change", { bubbles: true }));
    }
  }
  function useSelection(id) {
    const ids = currentIds();
    if (!ids.length) { ctx.notify?.("Pick in the drawing first (Select: point, boundary or part), or select a feature."); return; }
    const select = q(`wbp-field-${id}`);
    if (select.dataset.p !== "additem") { select.value = ids[0]; select.dispatchEvent(new win.Event("change", { bubbles: true })); return; }
    const empty = q("wbp-field-tools") && !q("wbp-delitem-tools-0") && !q("wbp-delitem-objects-0");
    if (id === "objects" && ids.length > 1 && empty) { addFrom("objects", ids.slice(0, 1)); addFrom("tools", ids.slice(1)); return; }
    addFrom(id, ids);
  }

  const REFS = ["objects", "tools", "targets", "points", "curves", "p1", "p2", "p_start", "p_center", "p_end"];

  /** Put the extra controls into the panel the Properties module painted. */
  function decorate() {
    if (!model()) return;
    const chosen = [].concat(ws.selected() || []).map(String);
    if (chosen.length && !chosen[0].startsWith("add:")) features = chosen.filter((a) => a.startsWith("geometry:")).map((a) => a.slice(9));
    observer.disconnect();
    for (const old of host.querySelectorAll(".wbg-extra")) old.remove();
    const line = (after, html, className = "") => {
      const e = el("div", `wbg-extra ${className}`, html);
      after.after(e);
      return e;
    };
    if (adding() && q("wbp-field-kind")) {
      for (const name of REFS) {
        const select = q(`wbp-field-${name}`);
        if (select?.tagName === "SELECT") line(select.closest(".wbp-line") || select, `<button type="button" data-use="${name}" data-testid="wbg-use-${name}">Use selection</button>`);
      }
      if (q("wbp-field-dx")) line(q("wbp-field-dx").closest("[data-f]"), '<button type="button" data-place-move data-testid="wbg-place-move">Place in drawing (two points)</button>');
    }
    const selected = ws.selected();
    if (pending && pending.address === selected) {
      const select = q(`wbp-field-${pending.id}`);
      if (select) {
        select.value = pending.to;
        line(select.closest(".wbp-line"), `<span data-testid="wbg-pending">Not applied yet: ${esc(pending.from || "none")} → ${esc(pending.to)}</span><button type="button" data-update data-testid="wbg-update">Update</button><button type="button" data-revert data-testid="wbg-revert">Revert</button>`, "wbg-pending");
      }
    }
    if (choice && choice.address === selected) {
      const users = childrenOf(model(), "selections").find((n) => n.label === choice.name)?.summary.split(" · ").slice(1).join(" · ") || "no object";
      const first = host.querySelector("[data-f]");
      if (first) {
        first.before(el("div", "wbg-extra wbg-pending", `<span data-testid="wbg-choice">${choice.tags.length} picked. Set “${esc(choice.name)}” is used by ${esc(users)}.</span><button type="button" data-change data-testid="wbg-change-set">Change the set</button><button type="button" data-new data-testid="wbg-new-set">Save as new for this field</button><button type="button" data-drop data-testid="wbg-drop-pick">Discard pick</button>`));
      }
    }
    const count = q("wbp-member-count");
    const entity = count && typeof selected === "string" ? drawing()?.entities?.[selected] : null;
    if (entity) {
      const names = colorGroups(model(), "part").names;
      const curves = drawing().curves;
      const ends = (p) => curves.filter((c) => [c.points[0], c.points.at(-1)].some(([x, y]) => Math.hypot(x - p.x, y - p.y) < 1e-9)).flatMap((c) => c.surfaces);
      const surfaces = entity.dim === 2 ? entity.tags : entity.dim === 1 ? entity.tags.flatMap((t) => curves.find((c) => c.tag === t)?.surfaces || [])
        : entity.tags.flatMap((t) => ends(drawing().points.find((x) => x.tag === t)));
      const parts = [...new Set(surfaces.map((t) => names[t] || `surface ${t}`))];
      line(count, `<span data-testid="wbg-members-about">${["Points", "Boundaries", "Parts"][entity.dim]} · bounding parts: ${esc(parts.join(", ") || "none")}</span>`);
    }
    for (const b of host.querySelectorAll('[data-testid^="wbp-delitem-walls-"]')) {
      const name = b.parentElement.firstChild.textContent.trim();
      if (!drawing()?.entities?.[`selection:${name}`]) continue;
      const edit = el("button", "wbp-mini wbg-extra", icon("edit"));
      edit.type = "button";
      edit.title = `Edit ${name}`;
      edit.setAttribute("aria-label", `Edit ${name}`);
      edit.setAttribute("data-edit-set", name);
      edit.setAttribute("data-testid", b.dataset.testid.replace("delitem", "edititem"));
      b.before(edit);
    }
    if (selected === "analysis:settings") {
      const head = host.querySelector(".wbp-head") || host.querySelector("h3");
      if (head) line(head, '<button type="button" data-check data-testid="wbg-validate-analysis">Validate the model</button>');
    }
    observer.observe(host, { childList: true, subtree: true });
  }
  const observer = new win.MutationObserver(() => decorate());
  observer.observe(host, { childList: true, subtree: true });

  on(host, "click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const d = b.dataset;
    if (d.use) useSelection(d.use);
    else if (d.placeMove !== undefined) placeMove();
    else if (d.editSet) ws.select(`selection:${d.editSet}`);
    else if (d.check !== undefined) { prefs.issues = true; save(); applyView(); }
    else if (d.revert !== undefined) {
      const { id, from } = pending;
      pending = null;
      q(`wbp-field-${id}`).value = from;
      ws.canvas.select(ws.selected());
      decorate();
    } else if (d.update !== undefined) {
      const { id, to } = pending;
      pending = null;
      await chooseSet(id, to);
    } else if (d.change !== undefined) {
      const c = choice;
      choice = null;
      const res = await ctx.edit([{ op: "edit_selection", selection: c.name, mode: "replace", target: { entities: c.tags } }], `Change selection ${c.name}`);
      if (!res.ok) ctx.notify?.(res.error);
      decorate();
    } else if (d.new !== undefined) {
      const c = choice;
      choice = null;
      c.keep();
      decorate();
    } else if (d.drop !== undefined) { choice = null; decorate(); }
  });

  /* ---------------- Page Up / Down through the selections */
  on(doc, "keydown", (e) => {
    if (e.key !== "PageUp" && e.key !== "PageDown") return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName)) return;
    const sets = childrenOf(model(), "selections").map((n) => n.address);
    const now = ws.selected();
    const at = sets.indexOf(now);
    if (!sets.length || (at < 0 && now !== "group:selections")) return;
    e.preventDefault();
    const next = at < 0 ? 0 : (at + (e.key === "PageDown" ? 1 : sets.length - 1)) % sets.length;
    ws.select(sets[next]);
    ws.tree.focus(sets[next]);
  });

  /* ---------------- headings */
  const title = doc.title;
  const heading = doc.querySelector("#sx-left .top h3");
  const headingText = heading?.textContent;

  return {
    prefs,
    startPick,
    render() {
      const m = model();
      if (!m) return;
      ws.canvas.setUnits(m.units?.length);
      doc.title = `${m.dirty ? "• " : ""}${m.name}${m.dirty ? " (unsaved)" : ""} · ThermalFEA Workbench`;
      if (heading) heading.textContent = `Model Explorer · ${m.analysis === "axisymmetric" ? "Axisymmetric" : "Planar"}`;
      applyView();
      decorate();
      fetchMessages();
    },
    /** The study view changed (mesh, solve): only the dots and the list follow. */
    status() {
      if (!model()) return;
      ws.tree.decorate({ steps: stepsFor(model(), ctx.view?.()) });
      paintIssues();
    },
    destroy() {
      gone = true;
      win.clearTimeout(timer);
      observer.disconnect();
      for (const [target, type, fn, capture] of listeners) target.removeEventListener(type, fn, capture);
      for (const e of made) e.remove();
      doc.title = title;
      if (heading) heading.textContent = headingText;
    },
  };
}
