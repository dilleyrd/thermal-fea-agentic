/**
 * Reference tools of the browser Workbench (3C): material and fluid libraries, the standalone
 * heat-transfer coefficient calculator and display units.
 *
 * Every opener renders into a host element (inside the page's <dialog>) and talks to the server
 * only through ``ctx``. No engineering numerics here: values, conversions and correlations come
 * from the server; numbers are read in the browser only to draw curves. All text is escaped.
 */
import { decimalComma, plainLabel } from "./wb_props.js";

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** A short display form of a number (drawing and tables only). */
export function num(v) {
  if (v === null || v === undefined || v === "") return "–";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  return String(Number(n.toPrecision(5)));
}

/** Text of an entry as a number where it is one, else the text itself (the server refuses it). */
export function entry(text) {
  const t = decimalComma(text);
  return t !== "" && Number.isFinite(Number(t)) ? Number(t) : String(text ?? "").trim();
}

const filled = (v) => String(v ?? "").trim() !== "";
const testId = (name) => `data-testid="wbt-${esc(name)}"`;

/* ------------------------------------------------------------------ small HTML pieces */

export function button(act, label, { id = act, arg = "", primary = false, disabled = false } = {}) {
  return `<button type="button" class="wbt-btn${primary ? " wbt-primary" : ""}" data-act="${esc(act)}" data-arg="${esc(arg)}" ${testId(id)}${disabled ? " disabled" : ""}>${esc(label)}</button>`;
}

export function input(key, value, label, { id = key, type = "text", placeholder = "" } = {}) {
  return `<label class="wbt-field"><span>${esc(label)}</span><input type="${type}" data-f="${esc(key)}" value="${esc(value)}" placeholder="${esc(placeholder)}" ${testId(id)}></label>`;
}

export function select(key, value, options, label, { id = key } = {}) {
  const rows = options.map((o) => {
    const [v, t, off] = Array.isArray(o) ? o : [o, o];
    return `<option value="${esc(v)}"${String(v) === String(value ?? "") ? " selected" : ""}${off ? " disabled" : ""}>${esc(t)}</option>`;
  }).join("");
  return `<label class="wbt-field"><span>${esc(label)}</span><select data-f="${esc(key)}" ${testId(id)}>${rows}</select></label>`;
}

export const messages = (list, cls = "wbt-warn") => (list?.length ? `<ul class="${cls}">${list.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>` : "");

/**
 * Mount a dialog body into ``host``. ``view(state)`` returns the whole markup; entries with
 * ``data-f`` are kept in ``state.f``; buttons with ``data-act`` call ``actions[act](arg)``.
 * Re-rendering keeps the focused control and caret. Escape closes.
 */
export function mount(host, ctx, { title, testid, state, view, actions = {}, onField, drop }) {
  host.wbtAbort?.abort();
  const abort = new AbortController();
  host.wbtAbort = abort;
  const opts = { signal: abort.signal };
  state.f ??= {};
  const ui = {
    state,
    alive: () => !abort.signal.aborted,
    render() {
      if (abort.signal.aborted) return;
      const active = host.ownerDocument?.activeElement;
      const held = active && host.contains?.(active) ? active.getAttribute("data-testid") : null;
      const caret = held ? active.selectionStart : null;
      host.innerHTML = `<div class="wbt" role="group" aria-label="${esc(title)}" data-testid="${esc(testid)}">
        <div class="wbt-head"><h2 tabindex="-1">${esc(title)}</h2>${button("close", "Close", { id: "close" })}</div>
        <div class="wbt-error" role="alert" data-testid="wbt-error">${esc(state.error || "")}</div>
        <div class="wbt-body">${view(state)}</div>
        <div class="wbt-busy" role="status">${state.busy ? "Working…" : ""}</div></div>`;
      const next = held ? host.querySelector?.(`[data-testid="${held}"]`) : null;
      if (next) {
        next.focus();
        if (caret !== null && caret !== undefined) { try { next.setSelectionRange(caret, caret); } catch { /* not a text box */ } }
      }
    },
    /** POST through the page; returns the data, or null after showing the server's message. */
    async call(path, body = {}) {
      state.busy = true;
      state.error = "";
      let reply;
      try { reply = await ctx.api(path, body); } catch (err) { reply = { ok: false, data: { error: "The server did not answer." } }; }
      if (!ui.alive()) return null;
      state.busy = false;
      if (!reply?.ok) {
        state.error = reply?.data?.error || `The request ${path} was refused.`;
        ui.render();
        return null;
      }
      return reply.data;
    },
    async edit(operations, label, said) {
      state.busy = true;
      state.error = "";
      const reply = await ctx.edit(operations, label);
      state.busy = false;
      if (!reply?.ok) {
        state.error = reply?.error || reply?.data?.error || "The change was refused.";
        ui.render();
        return false;
      }
      ctx.notify(said || `${label}: added to the working draft. Review and save to keep it.`);
      return true;
    },
    fail(text) { state.error = text; ui.render(); },
  };
  const field = (e, kind) => {
    const el = e.target, key = el?.getAttribute?.("data-f");
    if (!key) return;
    if (el.type === "file") { if (kind === "change" && el.files?.[0]) onField?.(key, el.files[0]); return; }
    const value = el.type === "checkbox" ? el.checked : el.value;
    const choice = el.type === "checkbox" || el.type === "radio" || el.tagName === "SELECT";
    // text boxes act on input; choices act on change (re-rendering on a text "change" would
    // swallow the click that caused the blur)
    if (choice !== (kind === "change")) return;
    state.f[key] = value;
    onField?.(key, value);
  };
  host.addEventListener("input", (e) => field(e, "input"), opts);
  host.addEventListener("change", (e) => field(e, "change"), opts);
  host.addEventListener("click", (e) => {
    const el = e.target?.closest?.("[data-act]");
    if (!el || el.disabled || (state.busy && el.getAttribute("data-act") !== "close")) return;
    const act = el.getAttribute("data-act");
    if (act === "close") { abort.abort(); ctx.close(); return; }
    actions[act]?.(el.getAttribute("data-arg"));
  }, opts);
  host.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault?.(); abort.abort(); ctx.close(); }
  }, opts);
  if (drop) {
    host.addEventListener("dragover", (e) => e.preventDefault(), opts);
    host.addEventListener("drop", (e) => { e.preventDefault(); const file = e.dataTransfer?.files?.[0]; if (file) drop(file); }, opts);
  }
  ui.render();
  host.querySelector?.("h2")?.focus();
  return ui;
}

/* ------------------------------------------------------------------ model view helpers */

const treeNodes = (model, key) => model?.tree?.groups?.find((g) => g.key === key)?.children || [];

export const modelMaterials = (model) => treeNodes(model, "materials").map((n) => n.label);

/** Names of the boundary (dim 1) selections of the model. */
export function boundarySelections(model) {
  return treeNodes(model, "selections").filter((n) => model?.drawing?.entities?.[n.address]?.dim === 1).map((n) => n.label);
}

export function freeName(name, used) {
  let out = name;
  for (let i = 2; used.includes(out); i += 1) out = `${name} ${i}`;
  return out;
}

/* ------------------------------------------------------------------ curves */

/** An SVG plot of points, or a sentence saying why there is none. Drawing transforms only. */
export function functionPreviewSvg({ mode, x = [], y = [], value, expression, xLabel = "", yLabel = "" } = {}) {
  const note = (t) => `<p class="wbt-note" data-testid="wbt-preview">${esc(t)}</p>`;
  if (mode === "constant") return note(`Constant: ${filled(value) ? value : "not entered"} ${yLabel}`);
  if (mode === "expression") return note(`Expression: ${expression || "not entered"}. The server evaluates and checks it when you add it.`);
  const pts = [];
  for (let i = 0; i < Math.min(x.length, y.length); i += 1) {
    const a = Number(x[i]), b = Number(y[i]);
    if (filled(x[i]) && filled(y[i]) && Number.isFinite(a) && Number.isFinite(b)) pts.push([a, b]);
  }
  if (pts.length < 2) return note("Enter at least two table rows to see the curve.");
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const px = (v) => 46 + (x1 === x0 ? 0.5 : (v - x0) / (x1 - x0)) * 244;
  const py = (v) => 108 - (y1 === y0 ? 0.5 : (v - y0) / (y1 - y0)) * 94;
  const line = pts.map(([a, b]) => `${px(a).toFixed(1)},${py(b).toFixed(1)}`).join(" ");
  return `<svg class="wbt-plot" viewBox="0 0 300 140" role="img" aria-label="${esc(`${yLabel} against ${xLabel}`)}" data-testid="wbt-preview">
    <path d="M46 10V108H292" class="wbt-axis"/><polyline points="${line}" class="wbt-curve"/>
    <text x="44" y="17" text-anchor="end">${esc(num(y1))}</text><text x="44" y="108" text-anchor="end">${esc(num(y0))}</text>
    <text x="46" y="120">${esc(num(x0))}</text><text x="292" y="120" text-anchor="end">${esc(num(x1))}</text>
    <text x="169" y="134" text-anchor="middle">${esc(xLabel)}</text><text x="50" y="9">${esc(yLabel)}</text></svg>`;
}

/** Render a function preview into ``host``. */
export function functionPreview(host, options) {
  host.innerHTML = functionPreviewSvg(options);
}

/* ------------------------------------------------------------------ materials */

export const PROPERTY_FIELDS = [
  ["k", "Conductivity k (along axis)", "conductivity"],
  ["rho", "Density ρ", "density"],
  ["cp", "Specific heat cp", "specific_heat"],
  ["k2", "Conductivity across axis k2 (orthotropic)", "conductivity"],
];
const SI = { conductivity: "W/(m K)", density: "kg/m^3", specific_heat: "J/(kg K)" };

/** Table rows "x y" per line (comma, semicolon, tab or space separated, as pasted). */
export function parseRows(text) {
  return String(text ?? "").split(/\n/).map((l) => l.trim()).filter(Boolean)
    .map((l) => l.split(/[\t; ]+|,(?=\s)|,(?=[^,]*$)/).map((c) => c.trim()).filter(Boolean));
}

/** One ``add_material`` field from the custom form, ``undefined`` when left empty. */
export function functionField(f, key, quantity, defaults = {}) {
  const mode = f[`${key}.mode`] || "constant";
  const unit = f[`${key}.unit`] || defaults[quantity] || SI[quantity];
  if (mode === "expression") {
    const text = String(f[`${key}.expr`] ?? "").trim();
    return text ? { expression: text, unit } : undefined;
  }
  if (mode === "table") {
    const rows = parseRows(f[`${key}.rows`]);
    if (!rows.length) return undefined;
    if (rows.some((r) => r.length !== 2)) throw new Error(`${key}: every table row needs a temperature and a value`);
    return { table: { variable: "T", x: rows.map((r) => entry(r[0])), y: rows.map((r) => entry(r[1])), x_unit: f[`${key}.xunit`] || defaults.temperature || "K", unit } };
  }
  return filled(f[`${key}.value`]) ? { value: entry(f[`${key}.value`]), unit } : undefined;
}

/** ``add_material`` operation of a user-library solid (the op copies built-in names only). */
export function userCopy(material, name) {
  const fields = {};
  for (const [key, , quantity] of PROPERTY_FIELDS) {
    const p = material.properties[key];
    if (!p) continue;
    if (p.mode === "constant") fields[key] = { value: p.si, unit: SI[quantity] };
    else if (p.mode === "table") fields[key] = { table: { variable: "T", x: p.curve.T_K, y: p.curve.si, x_unit: "K", unit: SI[quantity] } };
    else fields[key] = { expression: p.expression, unit: SI[quantity] };
  }
  return { op: "add_material", name, fields };
}

/** Operations that copy a library solid into the model and optionally assign it to a part. */
export function copyOperations(material, existing, assignTo) {
  const name = freeName(material.name, existing);
  const add = material.library === "builtin" ? { op: "add_material", library: material.name, name } : userCopy(material, name);
  return assignTo ? [add, { op: "edit_part", part: assignTo, fields: { material: name } }] : [add];
}

export function customOperations(f, existing, assignTo, defaults) {
  const name = String(f["new.name"] ?? "").trim();
  if (!name) throw new Error("Name the new material.");
  if (existing.includes(name)) throw new Error(`The model already has a material named ${name}.`);
  const fields = {};
  for (const [key, , quantity] of PROPERTY_FIELDS) {
    if (key === "k2" && !f.ortho) continue;
    const value = functionField(f, key, quantity, defaults);
    if (value !== undefined) fields[key] = value;
  }
  const add = { op: "add_material", name, fields };
  return assignTo ? [add, { op: "edit_part", part: assignTo, fields: { material: name } }] : [add];
}

export function filterEntries(list, search) {
  const q = String(search ?? "").trim().toLowerCase();
  return (list || []).filter((m) => !q || `${m.name} ${m.reference || ""} ${m.note || ""} ${m.library}`.toLowerCase().includes(q));
}

function propertyValue(p) {
  if (p.mode === "constant") return `${num(p.value)} ${p.unit_label}`;
  const v = p.curve?.value || [];
  const range = v.length ? `${num(Math.min(...v))} to ${num(Math.max(...v))} ${p.unit_label}` : "no sampled values";
  return p.mode === "expression" ? `${p.expression} (SI); ${range}` : `table: ${range}`;
}

export function entryDetail(m, plot) {
  const keys = Object.keys(m.properties);
  const curved = keys.filter((k) => m.properties[k].curve);
  const chosen = curved.includes(plot) ? plot : curved[0];
  const p = chosen ? m.properties[chosen] : null;
  const range = m.range_K ? `${num(m.range_K[0])} K to ${num(m.range_K[1])} K` : "no table range (constants or expressions)";
  return `<h3>${esc(m.name)}</h3>
    <p class="wbt-note">${esc(m.library === "user" ? "User library" : "Built-in library")}${m.orthotropic ? " · orthotropic" : ""}${m.ideal_gas ? " · ideal gas" : ""}</p>
    <table class="wbt-table"><tbody>${keys.map((k) => `<tr><th scope="row">${esc(m.properties[k].label)}</th><td>${esc(propertyValue(m.properties[k]))}</td></tr>`).join("")}</tbody></table>
    <p>Source: ${esc(m.reference || "none recorded")}</p>${m.note ? `<p>Note: ${esc(m.note)}</p>` : ""}
    <p data-testid="wbt-range">Valid temperature range: ${esc(range)}</p>
    ${m.phase_change ? '<p class="wbt-warn">This entry has phase-change data; the Workbench refuses to solve it.</p>' : ""}
    ${p ? `${select("plot", chosen, curved.map((k) => [k, m.properties[k].label]), "Property curve")}
      ${functionPreviewSvg({ mode: "curve", x: p.curve.T, y: p.curve.value, xLabel: `Temperature (${p.curve.T_unit})`, yLabel: p.unit_label })}` : ""}`;
}

function customForm(state) {
  const { f } = state;
  const rows = PROPERTY_FIELDS.filter(([key]) => key !== "k2" || f.ortho).map(([key, label, quantity]) => {
    const mode = f[`${key}.mode`] || "constant";
    const info = state.units?.quantities?.find((q) => q.quantity === quantity);
    const units = info ? info.units.map((u) => [u.id, u.label]) : [[SI[quantity], SI[quantity]]];
    const unit = f[`${key}.unit`] || info?.unit || SI[quantity];
    const tUnits = state.units?.quantities?.find((q) => q.quantity === "temperature")?.units.map((u) => [u.id, u.label]) || [["K", "K"]];
    const body = mode === "expression" ? input(`${key}.expr`, f[`${key}.expr`] || "", "Expression of T [K]")
      : mode === "table" ? `<label class="wbt-field"><span>Rows: temperature and value</span><textarea rows="4" data-f="${key}.rows" ${testId(`${key}.rows`)}>${esc(f[`${key}.rows`] || "")}</textarea></label>
        ${select(`${key}.xunit`, f[`${key}.xunit`] || state.defaults.temperature || "K", tUnits, "Temperature unit")}<div id="wbt-prev-${key}">${tablePreview(f, key)}</div>`
        : input(`${key}.value`, f[`${key}.value`] || "", "Value");
    return `<fieldset class="wbt-set"><legend>${esc(label)}</legend>
      ${select(`${key}.mode`, mode, [["constant", "Constant"], ["table", "Temperature table"], ["expression", "Expression"]], "Entry")}
      ${select(`${key}.unit`, unit, units, "Unit")}${body}</fieldset>`;
  }).join("");
  return `<form class="wbt-form">${input("new.name", f["new.name"] || "", "Name")}
    <label class="wbt-check"><input type="checkbox" data-f="ortho" ${testId("ortho")}${f.ortho ? " checked" : ""}> Orthotropic (a second conductivity across the axis)</label>
    ${rows}<p class="wbt-note">A steady analysis uses only the conductivity. A value left empty stays unresolved and blocks solving.</p>
    ${button("create", state.assignTo ? "Create and assign to the part" : "Create in the model", { primary: true })}</form>`;
}

function tablePreview(f, key) {
  const rows = parseRows(f[`${key}.rows`]);
  return functionPreviewSvg({ mode: "table", x: rows.map((r) => entry(r[0])), y: rows.map((r) => entry(r[1])), xLabel: "Temperature", yLabel: key });
}

export function materialsView(state) {
  const { f } = state;
  const tab = state.tab;
  const tabs = `<div class="wbt-tabs">${[["solids", "Built-in solids"], ["user", "My library"], ["fluids", "Fluids"], ["model", "In this model"], ["custom", "New custom material"]]
    .map(([id, label]) => `<button type="button" class="wbt-btn${tab === id ? " wbt-on" : ""}" data-act="tab" data-arg="${id}" aria-pressed="${tab === id}" ${testId(`tab-${id}`)}>${label}</button>`).join("")}</div>`;
  const warn = messages(state.warnings);
  if (tab === "custom") return tabs + warn + customForm(state);
  if (tab === "model") {
    const names = state.names();
    return `${tabs}${names.length ? `<ul class="wbt-list">${names.map((n, i) => `<li><span>${esc(n)}</span>
      ${button("restore", "Restore library values", { id: `restore-${i}`, arg: n })}
      ${button("save-user", "Save to user library", { id: `save-${i}`, arg: n })}</li>`).join("")}</ul>` : "<p>The model has no materials yet.</p>"}
      <p class="wbt-note">${esc(state.saved || "")}</p>`;
  }
  const mine = tab === "user";
  const list = filterEntries(tab === "fluids" ? state.fluids : state.solids.filter((m) => (m.library === "user") === mine), f.search);
  const chosen = list.find((m) => `${m.library}:${m.name}` === state.pick) || list[0];
  return `${tabs}${warn}${input("search", f.search || "", "Search", { type: "search" })}
    <div class="wbt-split"><ul class="wbt-list wbt-scroll" aria-label="Library entries">${list.map((m, i) => `<li><button type="button" class="wbt-row${m === chosen ? " wbt-on" : ""}" data-act="pick" data-arg="${esc(`${m.library}:${m.name}`)}" ${testId(`entry-${i}`)}>${esc(m.name)}<small>${esc(m.library)}</small></button></li>`).join("") || "<li>No match.</li>"}</ul>
    <div class="wbt-detail">${chosen ? entryDetail(chosen, f.plot) : ""}
      ${chosen && mine ? button("remove-user", "Remove from my library", { arg: chosen.name }) : ""}
      ${chosen && tab !== "fluids" ? button("copy", state.assignTo ? "Copy into model and assign to the part" : "Copy into model", { primary: true, arg: `${chosen.library}:${chosen.name}` }) : ""}
      ${chosen && tab === "fluids" ? '<p class="wbt-note">Streams and film loads use a fluid by its name; nothing is copied into the model.</p>' : ""}</div></div>`;
}

export async function openMaterials(host, ctx, { assignTo } = {}) {
  const state = { tab: "solids", solids: [], fluids: [], warnings: [], assignTo, defaults: {}, names: () => modelMaterials(ctx.model()) };
  const ui = mount(host, ctx, {
    title: assignTo ? "Materials for this part" : "Materials and fluids", testid: "wbt-materials", state, view: materialsView,
    onField(key) {
      const rows = /^(\w+)\.rows$/.exec(key);
      if (rows) { const el = host.querySelector?.(`#wbt-prev-${rows[1]}`); if (el) el.innerHTML = tablePreview(state.f, rows[1]); return; }
      if (key === "search" || key === "ortho" || key === "plot" || /\.(mode|unit|xunit)$/.test(key)) ui.render();
    },
    actions: {
      tab(id) { state.tab = id; state.error = ""; ui.render(); },
      pick(id) { state.pick = id; ui.render(); },
      async copy(id) {
        const m = state.solids.find((x) => `${x.library}:${x.name}` === id);
        const ops = copyOperations(m, state.names(), assignTo);
        if (await ui.edit(ops, assignTo ? `Assign ${ops[0].name}` : `Copy material ${ops[0].name}`)) ctx.close();
      },
      async create() {
        let ops;
        try { ops = customOperations(state.f, state.names(), assignTo, state.defaults); } catch (err) { ui.fail(err.message); return; }
        if (await ui.edit(ops, `Create material ${ops[0].name}`)) ctx.close();
      },
      async restore(name) {
        if (await ui.edit([{ op: "edit_material", material: name, restore: true }], `Restore library values of ${name}`)) ui.render();
      },
      async "remove-user"(name) {
        if (!(await ui.call("tools/library-remove", { name }))) return;
        ctx.notify(`${name} is removed from your library. Models that copied it keep their values.`);
        await load();
      },
      async "save-user"(name) {
        if (!(await ui.call("tools/library-save", { material: `material:${name}` }))) return;
        state.saved = `${name} is saved in your user library.`;
        ctx.notify(state.saved);
        await load();
      },
    },
  });
  async function load() {
    const units = await ui.call("tools/units");
    if (units) { state.units = units; state.defaults = units.current || {}; }
    const solids = await ui.call("tools/materials");
    const fluids = await ui.call("tools/fluids");
    state.solids = solids?.materials || [];
    state.fluids = fluids?.fluids || [];
    state.warnings = [...(solids?.warnings || []), ...(fluids?.warnings || [])];
    ui.render();
  }
  await load();
  return ui;
}

/* ------------------------------------------------------------------ heat-transfer coefficient */

const CHOICES = {
  face_direction: [["", "Automatic (not stated)"], ["up", "Facing up"], ["down", "Facing down"]],
  cross_section: ["circular", "parallel_plates", "parallel_plates_one_side", "square", "rectangle_1_43", "rectangle_2", "rectangle_3", "rectangle_4", "rectangle_8", "triangle", "annulus_inner", "annulus_outer"],
  wall: ["constant_T", "constant_flux"],
  option: ["auto", "dittus_boelter", "sieder_tate"],
};

const unitsFor = (units, quantity) => units?.quantities?.find((q) => q.quantity === quantity);

/** ``params`` a correlation load needs that the calculator has no input for. */
export function extraParams(c) {
  const have = c.inputs.map((i) => i.name);
  return [...c.params.required, ...c.params.optional].filter((p) => !have.includes(p));
}

/** The calculator specification from the form; only the inputs of this correlation. */
export function htcSpec(c, f, units) {
  const unitOf = (key, quantity) => f[`${key}.unit`] || unitsFor(units, quantity)?.unit;
  const spec = { correlation: c.id, inputs: {} };
  if (c.needs_fluid) spec.fluid = f.fluid || "";
  for (const key of ["T_surface", "T_inf"]) {
    if (filled(f[key])) spec[key] = { value: entry(f[key]), unit: unitOf(key, "temperature") };
  }
  for (const i of c.inputs) {
    const raw = f[`in.${i.name}`];
    if (!filled(raw)) continue;
    // a ratio left in the form from an annulus does not apply to another cross-section
    if (i.name === "diameter_ratio" && !String(f["in.cross_section"] || "").startsWith("annulus")) continue;
    if (CHOICES[i.name]) spec.inputs[i.name] = raw;
    else if (i.quantity) spec.inputs[i.name] = { value: entry(raw), unit: unitOf(`in.${i.name}`, i.quantity) };
    else spec.inputs[i.name] = entry(raw);
  }
  return spec;
}

/** The ``add_load`` operation that will be sent, built from the server's answer. */
export function loadOperation(result, load, { type, target, name }) {
  let fields;
  if (load?.type === type) fields = { ...load.fields };
  else if (type === "convection") fields = { h: { value: result.h_W_per_m2K, unit: "W/(m^2 K)" }, T_inf: { value: result.T_inf_K, unit: "K" } };
  else throw new Error("This calculation cannot become a correlation load.");
  delete fields.selection;
  const op = { op: "add_load", kind: type, target: { selection: target }, fields };
  if (filled(name)) op.name = String(name).trim();
  return op;
}

const describe = (v) => (v && typeof v === "object" ? ("value" in v ? `${v.value} ${v.unit}` : JSON.stringify(v)) : String(v));

function htcInput(state, i) {
  const { f } = state;
  const key = `in.${i.name}`;
  const label = `${i.label}${i.required ? "" : " (optional)"}`;
  if (CHOICES[i.name]) return select(key, f[key] ?? "", i.name === "face_direction" ? CHOICES[i.name] : [["", "Default"], ...CHOICES[i.name].map((v) => [v, plainLabel(v)])], label);
  if (!i.quantity) return input(key, f[key] || "", `${label}${i.unit && i.unit !== "-" ? ` [${i.unit}]` : ""}`);
  const info = unitsFor(state.units, i.quantity);
  return `<div class="wbt-pair">${input(key, f[key] || "", label)}${select(`${key}.unit`, f[`${key}.unit`] || info?.unit, (info?.units || []).map((u) => [u.id, u.label]), "Unit", { id: `${key}.unit` })}</div>`;
}

function htcTemperature(state, key, label) {
  const info = unitsFor(state.units, "temperature");
  return `<div class="wbt-pair">${input(key, state.f[key] || "", label)}${select(`${key}.unit`, state.f[`${key}.unit`] || info?.unit, (info?.units || []).map((u) => [u.id, u.label]), "Unit", { id: `${key}.unit` })}</div>`;
}

const FIELD_WORDS = { T_inf: "Fluid temperature", char_length: "Characteristic length", h: "h", face_direction: "Face direction", mass_flow: "Mass flow", wetted_perimeter: "Wetted perimeter", cross_section: "Cross-section", diameter_ratio: "Diameter ratio", nu_option: "Nusselt option", wall_T_mode: "Wall temperature", params: "Other inputs" };

/** One line of the load preview in plain words; the operation itself is sent unchanged. */
export function previewLine(key, value, c) {
  const label = FIELD_WORDS[key] || `${key[0].toUpperCase()}${key.slice(1).replaceAll("_", " ")}`;
  if (key === "correlation") return `${label}: ${value === c?.id ? c.title : value}`;
  if (key === "fluid") return `${label}: ${value}`;
  if (value && typeof value === "object" && !("value" in value))
    return `${label}: ${Object.entries(value).map(([k, v]) => `${k.replaceAll("_", " ")} ${describe(v)}`).join(", ")}`;
  return `${label}: ${typeof value === "string" ? plainLabel(value) : describe(value)}`;
}

function htcResult(state, c) {
  const r = state.result;
  const rows = [["h", `${num(r.h.value)} ${r.h.unit_label}`], ["Nu", num(r.Nu)], ["Re", num(r.Re)], ["Ra", num(r.Ra)], ["Pr", num(r.Pr)],
    ["Regime", r.regime || "–"], ["Film temperature", `${num(r.T_film.value)} ${r.T_film.unit_label}`], ["Length used", r.length_m === null ? "–" : `${num(r.length_m)} m`]];
  const bounds = state.boundaries();
  const type = !c.boundary_condition ? "convection" : state.f.loadType || "correlation_convection";
  const target = bounds.includes(state.f.target) ? state.f.target : "";
  let preview = "<p class=\"wbt-note\">Choose a boundary to see what will be added.</p>";
  let ready = false;
  if (target) {
    try {
      const op = loadOperation(r, state.load, { type, target, name: state.f.loadName });
      const note = type === "convection" ? `h stays fixed at the value for surface temperature ${num(r.T_surface_K)} K.` : "h follows the wall temperature during the solve.";
      preview = `<div class="wbt-preview" data-testid="wbt-load-preview"><p>Will add a <b>${esc(type === "convection" ? "convection (fixed h)" : "correlation convection")}</b> load on boundary <b>${esc(target)}</b>:</p>
        <ul>${Object.entries(op.fields).filter(([, v]) => !(v && typeof v === "object" && !Object.keys(v).length)).map(([k, v]) => `<li>${esc(previewLine(k, v, c))}</li>`).join("")}</ul><p>${esc(note)}</p>${messages(state.load?.type === type ? state.load.warnings : [])}</div>`;
      ready = true;
    } catch (err) { preview = `<p class="wbt-warn">${esc(err.message)}</p>`; }
  }
  return `<section class="wbt-result" data-testid="wbt-htc-result"><h3>Result</h3>
    <table class="wbt-table"><tbody>${rows.map(([k, v]) => `<tr><th scope="row">${esc(k)}</th><td>${esc(v)}</td></tr>`).join("")}</tbody></table>
    ${messages(r.warnings)}
    <h3>Use as load</h3>
    ${bounds.length ? select("target", target, [["", "Choose a boundary selection"], ...bounds], "Boundary selection")
    : '<p class="wbt-warn">The model has no named boundary selection. Name one first, then calculate again.</p>'}
    ${select("loadType", type, [["convection", "Convection with fixed h"], ["correlation_convection", "Correlation load", !c.boundary_condition]], "Load type")}
    ${input("loadName", state.f.loadName || "", "Load name (optional)")}
    ${preview}${button("add-load", "Add this load", { primary: true, disabled: !ready })}</section>`;
}

export function htcView(state) {
  const list = state.correlations;
  if (!list.length) return "<p>Loading correlations…</p>";
  const c = list.find((x) => x.id === state.f.correlation) || list[0];
  const extras = c.boundary_condition ? extraParams(c) : [];
  return `${select("correlation", c.id, list.map((x) => [x.id, x.title]), "Correlation")}
    <div class="wbt-info"><h3>${esc(c.title)}</h3><p><code>${esc(c.formula)}</code></p><p>Validity: ${esc(c.validity)}</p>
      <p>Characteristic length: ${esc(c.length)}</p><p>${esc(c.geometry_sketch)}</p><p class="wbt-note">${esc(c.reference)}</p></div>
    <form class="wbt-form">${c.needs_fluid ? select("fluid", state.f.fluid, [["", "Choose a fluid"], ...state.fluids], "Fluid") : ""}
    ${htcTemperature(state, "T_surface", "Surface temperature")}${htcTemperature(state, "T_inf", "Fluid temperature T∞")}
    ${c.inputs.map((i) => htcInput(state, i)).join("")}
    ${extras.length ? `<fieldset class="wbt-set"><legend>Needed only for a correlation load</legend>${extras.map((p) => input(`param.${p}`, state.f[`param.${p}`] || "", p.startsWith("dir_") ? `${p} (flow direction)` : `${p} [m]`)).join("")}</fieldset>` : ""}
    ${button("calculate", "Calculate h", { primary: true })}</form>
    ${state.result ? htcResult(state, c) : ""}`;
}

export async function openHtc(host, ctx) {
  const state = { correlations: [], fluids: [], result: null, load: null, seq: 0, boundaries: () => boundarySelections(ctx.model()) };
  const current = () => state.correlations.find((x) => x.id === state.f.correlation) || state.correlations[0];
  const ui = mount(host, ctx, {
    title: "Heat-transfer coefficient", testid: "wbt-htc", state, view: htcView,
    onField(key) {
      if (key === "target" || key === "loadType" || key === "loadName") { ui.render(); return; }
      state.seq += 1; // an input changed: the shown result no longer belongs to it
      const had = state.result;
      state.result = null;
      if (had || key === "correlation") ui.render();
    },
    actions: {
      async calculate() {
        const c = current();
        const spec = htcSpec(c, state.f, state.units);
        const seq = (state.seq += 1);
        const extras = c.boundary_condition ? extraParams(c).filter((p) => filled(state.f[`param.${p}`])) : [];
        if (extras.length) spec.params = Object.fromEntries(extras.map((p) => [p, entry(state.f[`param.${p}`])]));
        const data = await ui.call("tools/htc", { spec });
        if (!data || seq !== state.seq) { ui.render(); return; }
        state.result = data.result;
        state.load = data.load;
        ui.render();
      },
      async "add-load"() {
        const c = current();
        const type = !c.boundary_condition ? "convection" : state.f.loadType || "correlation_convection";
        if (!state.result || !state.boundaries().includes(state.f.target)) return;
        const op = loadOperation(state.result, state.load, { type, target: state.f.target, name: state.f.loadName });
        if (await ui.edit([op], `Add ${type === "convection" ? "convection" : "correlation convection"} on ${state.f.target}`)) ctx.close();
      },
    },
  });
  const corr = await ui.call("tools/correlations");
  const fluids = await ui.call("tools/fluids");
  const units = await ui.call("tools/units");
  state.correlations = corr?.correlations || [];
  state.fluids = (fluids?.fluids || []).map((x) => x.name);
  state.units = units;
  ui.render();
  return ui;
}

/* ------------------------------------------------------------------ units */

/** Sample numbers shown converted, per quantity, in the SI unit. */
const SAMPLES = { temperature: 300, temperature_difference: 10, length: 0.01, area: 0.0004, angle: 1, time: 3600 };

export const sampleOf = (quantity) => SAMPLES[quantity] ?? 1000;

/** Overrides of a preset applied to the current choice (temperature is kept). */
export function applyPreset(current, preset) {
  return { ...current, ...preset, temperature: current.temperature };
}

export function unitsOperation(current, chosen) {
  const units = {};
  for (const [q, u] of Object.entries(chosen)) if (current[q] !== u) units[q] = u;
  return Object.keys(units).length ? { op: "set_units", units } : null;
}

export function unitsView(state) {
  const info = state.units;
  if (!info) return "<p>Loading units…</p>";
  const rows = info.quantities.map((q) => {
    const key = q.follows || q.quantity;
    const unit = state.chosen[key];
    const label = q.units.find((u) => u.id === unit)?.label || unit;
    const shown = state.samples[`${q.quantity}|${unit}`];
    const sample = `${num(sampleOf(q.quantity))} ${q.si_label} = ${shown ? `${num(shown.value)} ${shown.unit_label}` : `… ${label}`}`;
    return `<tr><th scope="row">${esc(q.label)}</th>
      <td>${q.follows ? `<span>follows ${esc(q.follows)}</span>` : select(`unit.${q.quantity}`, unit, q.units.map((u) => [u.id, u.label]), `${q.label} unit`)}</td>
      <td data-testid="wbt-sample-${esc(q.quantity)}">${esc(sample)}</td></tr>`;
  }).join("");
  const changed = unitsOperation(info.current, state.chosen);
  return `<p class="wbt-note" data-testid="wbt-units-note">Units change only how values are shown and entered. Stored values stay in SI with temperature in kelvin, so the physics does not change and no new solution is needed.</p>
    ${select("preset", state.f.preset || "", [["", "Custom (keep current choices)"], ...Object.keys(info.presets)], "Preset (temperature is kept)")}
    <table class="wbt-table wbt-units"><tbody>${rows}</tbody></table>
    ${button("apply", "Apply units", { primary: true, disabled: !changed })}`;
}

export async function openUnits(host, ctx) {
  const state = { units: null, chosen: {}, samples: {} };
  const ui = mount(host, ctx, {
    title: "Display units", testid: "wbt-units", state, view: unitsView,
    async onField(key, value) {
      if (key === "preset") { if (value) state.chosen = applyPreset(state.chosen, state.units.presets[value]); }
      else if (key.startsWith("unit.")) { state.chosen[key.slice(5)] = value; state.f.preset = ""; }
      ui.render();
      await sample();
    },
    actions: {
      async apply() {
        const op = unitsOperation(state.units.current, state.chosen);
        if (op && (await ui.edit([op], "Change display units", "Display units changed. Stored values did not."))) ctx.close();
      },
    },
  });
  async function sample() {
    const wanted = state.units.quantities.filter((q) => !state.samples[`${q.quantity}|${state.chosen[q.follows || q.quantity]}`]);
    await Promise.all(wanted.map(async (q) => {
      const to = state.chosen[q.follows || q.quantity];
      let reply;
      try { reply = await ctx.api("tools/convert", { value: sampleOf(q.quantity), quantity: q.quantity, from: q.si_unit, to, difference: q.quantity === "temperature_difference" }); } catch { return; }
      if (reply?.ok) state.samples[`${q.quantity}|${to}`] = reply.data;
    }));
    ui.render();
  }
  const info = await ui.call("tools/units");
  if (!info) return ui;
  const model = ctx.model()?.units;
  if (model && typeof model === "object") info.current = { ...info.current, ...model };
  state.units = info;
  state.chosen = { ...info.current };
  ui.render();
  await sample();
  return ui;
}
