/**
 * Contextual Properties of the browser Workbench (3C, UX-01 and UX-04).
 *
 * ``model/object`` (native_view.properties) is rendered field by field; every commit is one typed
 * operation of native_ops. Typed text lives in ``drafts`` until the server has accepted it, so it
 * survives selection changes and re-renders. No engineering numerics here: unit changes go through
 * ``tools/convert``. Importing this module touches no DOM; the exported helpers are pure.
 *
 * Addresses accepted by ``show``: object addresses, ``group:<key>``, ``add:<key>`` (also
 * ``add:loads:<kind>``), ``issues``, or a list of addresses of one kind.
 */

import { actionOp, esc, issueList, menuActions, tid } from "./wb_tree.js";

/* ------------------------------------------------------------------ units and numbers */

export const UNITS = {
  length: ["m", "mm", "in"], temperature: ["K", "degC", "degF"], temperature_difference: ["K", "degC", "degF"],
  conductivity: ["W/(m K)", "W/(mm K)", "BTU/(h ft degF)"], htc: ["W/(m^2 K)", "W/(mm^2 K)", "BTU/(h ft^2 degF)"],
  heat_flux: ["W/m^2", "W/mm^2", "BTU/(h ft^2)"], heat_gen: ["W/m^3", "W/mm^3", "BTU/(h ft^3)"], power: ["W", "kW", "BTU/h"],
  density: ["kg/m^3", "kg/mm^3", "lbm/ft^3"], specific_heat: ["J/(kg K)", "kJ/(kg K)", "BTU/(lbm degF)"], time: ["s", "min", "h"],
  mass_flow: ["kg/s", "lbm/s", "lbm/h"], pressure: ["Pa", "kPa", "MPa", "bar", "psi"], velocity: ["m/s", "mm/s", "ft/s"],
  area: ["m^2", "mm^2", "in^2"], angle: ["rad", "deg"],
};
const unitText = (u) => String(u).replace("degC", "°C").replace("degF", "°F");
const choicesOf = (field) => (field.unit_choices?.length ? field.unit_choices : (UNITS[field.quantity] || []).map((id) => ({ id, label: unitText(id) })));
const siUnit = (quantity) => UNITS[quantity]?.[0] || "";
const NUMBER = /^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*$/s;

export const fmt = (v) => (typeof v === "number" && Number.isFinite(v) ? String(Number(v.toPrecision(12))) : v ?? "");

/**
 * The operation value of one typed number. Unreadable text is passed on unchanged so that the
 * server refuses it with its reason (and keeps it as an unresolved entry); empty text is null.
 */
export function quantityValue(text, unit, quantity) {
  const raw = String(text ?? "").trim();
  if (!raw) return null;
  const m = NUMBER.exec(raw);
  if (!quantity) return m && !m[2] ? Number(m[1]) : raw;
  if (m && !m[2]) return { value: Number(m[1]), unit };
  return m ? raw : { value: raw, unit };
}

/** A list element: a bare number when readable, otherwise the text. */
const listNumber = (text) => { const m = NUMBER.exec(String(text).trim()); return m && !m[2] ? Number(m[1]) : String(text).trim(); };

/** Rows of pasted text: tab, semicolon, comma or blank separated columns; headings are skipped. */
export function parsePaste(text) {
  return String(text || "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
    .map((line) => line.split(/[\t;]|,|\s+/).map((s) => s.trim()).filter((s) => s !== ""))
    .filter((cells) => cells.length >= 2 && cells.slice(0, 2).every((c) => Number.isFinite(Number(c))))
    .map((cells) => [cells[0], cells[1]]);
}

/** A small preview of table rows (screen transform only). */
export function tableSvg(rows, xLabel = "x", yLabel = "value") {
  const pts = (rows || []).map(([x, y]) => [String(x).trim() === "" ? NaN : Number(x), String(y).trim() === "" ? NaN : Number(y)])
    .filter((p) => p.every(Number.isFinite)).sort((a, b) => a[0] - b[0]);
  if (pts.length < 2) return '<p class="wbp-hint">Preview appears with two or more complete rows.</p>';
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const at = ([x, y]) => `${(8 + (284 * (x - x0)) / (x1 - x0 || 1)).toFixed(1)},${(y1 === y0 ? 40 : 72 - (64 * (y - y0)) / (y1 - y0)).toFixed(1)}`;
  return `<figure class="wbp-plot"><svg viewBox="0 0 300 80" role="img" aria-label="${esc(yLabel)} against ${esc(xLabel)}, ${pts.length} points"><polyline points="${pts.map(at).join(" ")}"/></svg><figcaption>${esc(xLabel)} ${fmt(x0)} … ${fmt(x1)} · ${esc(yLabel)} ${fmt(y0)} … ${fmt(y1)}</figcaption></figure>`;
}

/* ------------------------------------------------------------------ entries: what is typed */

const plainList = (v) => (Array.isArray(v) ? v : []);
const xyRows = (v) => plainList(v).map((p) => [fmt(p[0]), fmt(p[1])]);
const optionIndex = (field, value) => (field.choices || []).findIndex((c) => c.value === value);

/** The editable form of a field's current (server) value. */
export function entryFromField(field) {
  const v = field.value;
  const unit = field.unit || (field.quantity ? siUnit(field.quantity) : "");
  if (field.kind === "function") {
    const si = field.quantity ? choicesOf(field)[0]?.id || "" : "";
    const vars = (field.variables || ["t", "T"]).filter((n) => n === "t" || n === "T");
    const only = field.modes?.length === 1 ? field.modes[0] : null;
    const e = { mode: v?.mode || only || "constant", v: "", unit, expr: "", exprUnit: si,
      table: { variable: vars[0] || "T", rows: [["", ""], ["", ""]], x_unit: vars[0] === "t" ? "s" : "K", unit, extrapolate: "hold" } };
    if (only === "expression" && v?.mode === "constant") Object.assign(e, { mode: only, expr: fmt(v.value) });
    else if (v?.mode === "constant") Object.assign(e, { v: fmt(v.value), unit: v.unit || unit });
    else if (v?.mode === "expression") Object.assign(e, { expr: v.expression, exprUnit: si });
    else if (v?.mode === "table") {
      e.table = { variable: v.variable, rows: v.x.map((x, i) => [fmt(x), fmt(v.y[i])]), x_unit: v.x_unit, unit: v.unit || unit, extrapolate: v.extrapolate || "hold" };
    }
    return e;
  }
  if (field.kind === "bool") return { v: Boolean(v) };
  if (field.kind === "choice") return { i: optionIndex(field, v) };
  if (field.kind === "selection") return { v: v || "" };
  if (field.kind === "selection_list" || field.kind === "str_list") return { list: plainList(v).slice() };
  if (field.kind === "str_lists") return { v: plainList(v).map((l) => l.join(", ")).join("\n") };
  if (field.kind === "float_list") return { v: plainList(v).map(fmt).join(", "), unit };
  if (field.kind === "xy_list") return { rows: xyRows(v), unit };
  if (field.kind === "dict") {
    const rows = {}, units = {};
    if (field.entries) for (const p of field.entries) { rows[p.key] = fmt(p.value); units[p.key] = p.unit || ""; }
    else for (const [k, x] of Object.entries(v || {})) rows[k] = fmt(x);
    return { rows, units, unit };
  }
  return { v: fmt(v), unit };
}

/** The entry that restores a text the server kept as unresolved. */
export function entryFromText(field, text) {
  const e = entryFromField({ ...field, value: null });
  if (text === null || text === undefined) return e;
  const one = (t) => (t && typeof t === "object" ? { v: String(t.value ?? ""), unit: t.unit || e.unit } : { v: String(t) });
  if (field.kind === "function") {
    if (text?.expression !== undefined) return { ...e, mode: "expression", expr: text.expression, exprUnit: text.unit || e.exprUnit };
    if (text?.table) {
      const t = text.table;
      return { ...e, mode: "table", table: { ...e.table, ...t, rows: (t.x || []).map((x, i) => [String(x), String(t.y?.[i] ?? "")]) } };
    }
    return { ...e, ...one(text) };
  }
  if (field.kind === "float" || field.kind === "int") return { ...e, ...one(text) };
  if (field.kind === "selection_list" || field.kind === "str_list") return { list: [].concat(text).filter((x) => typeof x === "string" && x) };
  if (field.kind === "choice" || field.kind === "selection") return { ...e, typed: typeof text === "string" ? text : JSON.stringify(text) };
  if (field.kind === "float_list") return { ...e, v: [].concat(text.values ?? text).join(", "), unit: text.unit || e.unit };
  if (field.kind === "xy_list") return { rows: (text.points || []).map((p) => [String(p[0]), String(p[1])]), unit: text.unit || e.unit };
  return { ...e, v: typeof text === "string" ? text : JSON.stringify(text) };
}

/**
 * The operation value of an entry. ``undefined`` means the entry is not complete enough to send
 * (a half-filled table or point list); ``null`` clears.
 */
export function payloadFromEntry(field, e) {
  const q = field.quantity || null;
  if (field.kind === "function") {
    if (e.mode === "expression") {
      const expression = String(e.expr).trim();
      return expression ? { expression, ...(q ? { unit: e.exprUnit } : {}) } : null;
    }
    if (e.mode === "table") {
      const t = e.table, rows = t.rows.filter(([x, y]) => String(x).trim() || String(y).trim());
      if (!rows.length || rows.some(([x, y]) => !String(x).trim() || !String(y).trim())) return undefined;
      return { table: { variable: t.variable, x: rows.map((r) => listNumber(r[0])), y: rows.map((r) => listNumber(r[1])), x_unit: t.x_unit, ...(q ? { unit: t.unit } : {}), extrapolate: t.extrapolate } };
    }
    return quantityValue(e.v, e.unit, q);
  }
  if (field.kind === "float" || field.kind === "int") return quantityValue(e.v, e.unit, q);
  if (field.kind === "bool") return Boolean(e.v);
  if (field.kind === "choice") return e.i >= 0 ? field.choices[e.i].value : null;
  if (field.kind === "selection") return e.target || e.v || null;
  if (field.kind === "selection_list" || field.kind === "str_list") return e.list.slice();
  if (field.kind === "str_lists") return String(e.v).split(/\r?\n/).map((l) => l.split(",").map((s) => s.trim()).filter(Boolean)).filter((l) => l.length);
  if (field.kind === "float_list") {
    const values = String(e.v).split(/[\s,;]+/).filter(Boolean).map(listNumber);
    return q ? { values, unit: e.unit } : values;
  }
  if (field.kind === "xy_list") {
    const rows = e.rows.filter(([x, y]) => String(x).trim() || String(y).trim());
    if (rows.some(([x, y]) => !String(x).trim() || !String(y).trim())) return undefined;
    return rows.length ? { points: rows.map((r) => [listNumber(r[0]), listNumber(r[1])]), unit: e.unit } : null;
  }
  if (field.kind === "dict") {
    const out = {};
    for (const [k, text] of Object.entries(e.rows)) {
      const value = quantityValue(text, e.units?.[k] || e.unit, q);
      if (value !== null) out[k] = value;
    }
    return out;
  }
  return String(e.v);
}

/** Text of a field value for "saved", consumers and summaries. */
export function valueText(field, value = field.value) {
  if (value === null || value === undefined || value === "") return field.empty_text ? `empty (${field.empty_text})` : "empty";
  if (value?.mode === "expression") return `${value.expression} [${value.unit}]`;
  if (value?.mode === "table") return `table of ${value.variable}, ${value.x.length} points`;
  if (value?.mode === "constant") return `${fmt(value.value)} ${unitText(value.unit)}`.trim();
  if (field.kind === "choice") return field.choices?.find((c) => c.value === value)?.label ?? String(value);
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") return JSON.stringify(value);
  return `${fmt(value)} ${field.unit ? unitText(field.unit) : ""}`.trim();
}

/** Whether a field applies, given the values of the fields of the same object. */
export function isVisible(field, values) {
  return (field.visible_when || []).every((c) => {
    if (c.address) return field.visible !== false;
    if (!(c.field in values)) return field.visible !== false;
    if (c.field === "correlation" && !values[c.field]) return true;
    return c.in.includes(values[c.field]);
  });
}

/** Advanced fields that differ from their default. */
export function changedAdvanced(fields) {
  const norm = (v) => JSON.stringify(v?.mode === "constant" ? v.value : v ?? null);
  return fields.filter((f) => f.advanced && !f.read_only && f.has_default && norm(f.value) !== norm(f.default)).map((f) => f.label);
}

/** Common fields of several objects of one kind; differing values are marked mixed. */
export function mergeFields(list) {
  const out = [];
  for (const field of list[0].fields) {
    const others = list.slice(1).map((p) => p.fields.find((f) => f.name === field.name && f.kind === field.kind));
    if (field.name === "name" || field.name === "id" || others.some((f) => !f)) continue;
    const mixed = others.some((f) => JSON.stringify(f.value) !== JSON.stringify(field.value));
    out.push(mixed ? { ...field, value: null, mixed: true, unresolved: false } : field);
  }
  return out;
}

/* ------------------------------------------------------------------ operations */

const splitAddress = (address) => {
  const i = address.indexOf(":");
  return [address.slice(0, i), address.slice(i + 1)];
};
const RULE_DIM = { part_sizes: 2, curve_sizes: 1, point_sizes: 0, curve_divisions: 1, structured: 2 };
/** Fields that no operation can set by field (shown read-only). */
const NO_OPERATION = { selection: ["recipe", "expectations"], contact: ["sides"], model: ["strict"], initial: ["results_path"] };

/** Narrow a field to what its operation accepts. */
export function limitField(address, field, props = null) {
  const kind = address?.split(":")[0];
  if (NO_OPERATION[kind]?.includes(field.name) || address === "selection:all") return { ...field, read_only: true };
  if (address === "initial:settings" && field.name === "value") {
    const now = props?.fields.find((x) => x.name === "kind")?.value;
    return { ...field, modes: [now === "expression" ? "expression" : "constant"] };
  }
  return field;
}

/**
 * The operations that set field ``name`` of one object to ``payload``.
 * ``props`` is the object's model/object reply.
 */
export function editOps(address, name, payload, props = null) {
  const [kind, key] = splitAddress(address);
  const fields = { [name]: payload };
  const rename = [actionOp(address, "rename", { name: payload })];
  if (kind === "geometry") return name === "id" ? rename : [{ op: "edit_geometry", feature: key, fields }];
  if (kind === "selection") return rename;
  if (kind === "part") return [{ op: "edit_part", part: key, fields }];
  if (kind === "material") {
    if (name === "name") return rename;
    if (name === "orthotropic") {
      const k = props?.fields.find((f) => f.name === "k");
      return [{ op: "edit_material", material: key, fields: { k2: payload && k ? payloadFromEntry(k, entryFromField(k)) : null } }];
    }
    return [{ op: "edit_material", material: key, fields }];
  }
  if (kind === "load") {
    if (name === "name" || name === "active") return [{ op: "edit_load", load: key, [name]: payload }];
    if (name === "selection") return [{ op: "edit_load", load: key, target: payload }];
    return [{ op: "edit_load", load: key, fields }];
  }
  if (kind === "contact") return [{ op: "edit_contact", contact: key, [name === "selection" ? "target" : name]: payload }];
  if (kind === "stream") return [name === "name" ? { op: "edit_stream", stream: key, name: payload } : { op: "edit_stream", stream: key, fields }];
  if (kind === "node" || kind === "branch") {
    if (name === "id") return rename;
    return [{ op: kind === "node" ? "set_node" : "set_branch", id: key, [name]: payload }];
  }
  if (address === "mesh:settings") return [{ op: "set_mesh", fields }];
  if (address === "analysis:settings") return [name === "analysis" ? { op: "set_analysis", type: payload } : { op: "set_analysis", fields }];
  if (address === "model:settings") return [name === "units" ? { op: "set_units", units: payload } : { op: "set_analysis", name: payload }];
  if (address === "initial:settings") {
    const now = (n) => props?.fields.find((f) => f.name === n);
    const kindNow = name === "kind" ? payload : now("kind")?.value;
    const op = { op: "set_initial", kind: kindNow };
    if (name === "value") op.value = payload;
    else if (name === "per_region") op.per_region = payload;
    else if (name === "kind" && (kindNow === "uniform" || kindNow === "expression")) {
      const value = now("value");
      const current = value ? payloadFromEntry(value, entryFromField(value)) : null;
      if (current !== null && current !== undefined) op.value = current;
    }
    return [op];
  }
  if (kind === "meshrule") {
    const [table, sel] = splitAddress(key);
    if (table === "refinement") {
      const op = { op: "set_refinement", index: Number(sel) };
      if (name === "selection") op.target = typeof payload === "string" ? { selection: payload } : payload;
      else op[name] = payload;
      return [op];
    }
    const value = (n) => props?.fields.find((f) => f.name === n);
    const current = (n) => (value(n) ? payloadFromEntry(value(n), entryFromField(value(n))) : null);
    const rule = (target, size, count) => ({ op: "set_mesh_rule", rule: table, target,
      ...(table === "curve_divisions" ? { count } : table === "structured" ? {} : { size }) });
    if (name === "selection") return [actionOp(address, "remove"), rule(payload, current("size"), current("divisions"))];
    return [rule(sel, payload, payload)];
  }
  return [];
}

/** One batch for one or several objects. */
export function commitOps(addresses, name, payload, propsList = []) {
  return addresses.flatMap((a, i) => editOps(a, name, payload, propsList[i]));
}

/* ------------------------------------------------------------------ canvas helpers */

/** Geometry features behind picked surfaces (the latest owner of each). */
export function surfacesToFeatures(drawing, tags) {
  const out = [];
  for (const tag of tags || []) {
    const ops = drawing?.surfaces?.find((s) => s.tag === tag)?.ops || [];
    const id = ops[ops.length - 1];
    if (id && !out.includes(id)) out.push(id);
  }
  return out;
}

/** Canvas coordinate results, in either shape, as [[x, y]] in metres. */
export function pickedPoints(result) {
  return [].concat(result || []).map((p) => (Array.isArray(p) ? p : [p.x_m ?? p.x, p.y_m ?? p.y])).filter((p) => p.every(Number.isFinite));
}

/** Entry values (metres) of a geometry form from clicked points, or null if more are needed. */
export function placement(kind, points) {
  const [a, b] = points;
  const v = (n) => ({ v: fmt(n), unit: "m" });
  if (kind === "point") return a ? { x: v(a[0]), y: v(a[1]) } : null;
  if (kind === "polygon") return points.length >= 3 ? { vertices: { rows: xyRows(points), unit: "m" } } : null;
  if (!a || !b) return null;
  if (kind === "rectangle") return { x: v(Math.min(a[0], b[0])), y: v(Math.min(a[1], b[1])), width: v(Math.abs(b[0] - a[0])), height: v(Math.abs(b[1] - a[1])) };
  const radius = v(Math.hypot(b[0] - a[0], b[1] - a[1]));
  if (kind === "circle") return { xc: v(a[0]), yc: v(a[1]), radius };
  if (kind === "cut_hole") return { x: v(a[0]), y: v(a[1]), radius };
  return null;
}
const PLACE_CLICKS = { point: 1, rectangle: 2, circle: 2, cut_hole: 2, polygon: 0 };

/* ------------------------------------------------------------------ widgets */

const select = (attrs, options, current) => `<select ${attrs}>${options.map(([value, label]) => `<option value="${esc(value)}"${String(value) === String(current) ? " selected" : ""}>${esc(label)}</option>`).join("")}</select>`;
const button = (attrs, text) => `<button type="button" ${attrs}>${text}</button>`;
const unitSelect = (field, current, part, label, id) => (field.quantity
  ? select(`class="wbp-unit" data-p="${part}" data-testid="wbp-unit-${id}" aria-label="Unit of ${esc(label)}"`, choicesOf(field).map((c) => [c.id, c.label]), current)
  : field.unit ? `<span class="wbp-fixed">${esc(unitText(field.unit))}</span>` : "");

/** The control of one field. ``env`` is {dis: boolean}. */
export function widget(field, e, env = {}) {
  const id = tid(field.name), dis = env.dis ? " disabled" : "", label = field.label;
  const aria = `aria-label="${esc(label)}"`;
  const input = (part, value, extra = "") => `<input type="text" data-p="${part}" value="${esc(value)}" ${extra}${dis}>`;
  const placeholder = field.mixed ? "mixed" : field.empty_text || (field.optional ? "optional" : "required");
  const main = (part, value) => input(part, value, `data-testid="wbp-field-${id}" id="wbp-in-${id}" placeholder="${esc(placeholder)}" ${aria}`);
  const units = (current, part = "unit") => unitSelect(field, current, part, label, id).replace("<select ", `<select${dis} `);
  const typed = e.typed !== undefined ? `<small class="wbp-hint">Typed: ${esc(e.typed)}</small>` : "";

  if (field.kind === "function") {
    const modes = field.modes || ["constant", "expression", "table"];
    let html = `<div class="wbp-modes" role="radiogroup" aria-label="${esc(label)} input mode" data-testid="wbp-mode-${id}">${modes.map((m) => `<label><input type="radio" name="wbp-mode-${id}" data-p="mode" value="${m}" data-testid="wbp-mode-${id}-${m}"${m === e.mode ? " checked" : ""}${dis}>${m}</label>`).join("")}</div>`;
    const vars = field.variables || [];
    if (e.mode === "constant") html += `<div class="wbp-line">${main("v", e.v)}${units(e.unit)}</div>`;
    else if (e.mode === "expression") {
      html += `<div class="wbp-line">${main("expr", e.expr)}${units(e.exprUnit, "exprUnit")}</div><small class="wbp-hint">May use ${esc(vars.join(", "))} (t [s], x, y [m], T [K]; variables are SI). The unit is that of the result.</small>`;
    } else {
      const t = e.table, tvars = vars.filter((v) => v === "t" || v === "T");
      const xq = t.variable === "t" ? "time" : "temperature";
      html += `<div class="wbp-table"><div class="wbp-line"><label>of ${select(`data-p="tvar" data-testid="wbp-tvar-${id}"${dis}`, tvars.map((v) => [v, v === "t" ? "t (time)" : "T (temperature)"]), t.variable)}</label>
<label>${esc(t.variable)} in ${select(`data-p="xunit" data-testid="wbp-xunit-${id}"${dis}`, UNITS[xq].map((u) => [u, unitText(u)]), t.x_unit)}</label>${field.quantity ? `<label>value in ${units(t.unit, "tunit")}</label>` : ""}
<label>outside ${select(`data-p="extrapolate" data-testid="wbp-extrapolate-${id}"${dis}`, [["hold", "hold end values"], ["linear", "extend linearly"]], t.extrapolate)}</label></div>
${t.rows.map((r, i) => `<div class="wbp-line">${input("cell", r[0], `data-r="${i}" data-c="0" data-testid="wbp-cell-${id}-${i}-0" aria-label="${esc(label)} row ${i + 1} ${esc(t.variable)}"`)}${input("cell", r[1], `data-r="${i}" data-c="1" data-testid="wbp-cell-${id}-${i}-1" aria-label="${esc(label)} row ${i + 1} value"`)}${button(`class="wbp-mini" data-do="delrow" data-r="${i}" data-testid="wbp-delrow-${id}-${i}" aria-label="Remove row ${i + 1}"${dis}`, "×")}</div>`).join("")}
<div class="wbp-line">${button(`data-do="addrow" data-testid="wbp-addrow-${id}"${dis}`, "Add row")}${button(`data-do="commit" data-testid="wbp-apply-${id}"${dis}`, "Apply table")}</div>
<small class="wbp-hint">Paste two tab or comma separated columns into any cell. ${esc(t.variable)} is the variable.</small>${tableSvg(t.rows, t.variable, label)}</div>`;
    }
    return html;
  }
  if (field.kind === "bool") return `<label class="wbp-check"><input type="checkbox" data-p="v" data-testid="wbp-field-${id}" id="wbp-in-${id}"${e.v ? " checked" : ""}${dis}> ${field.mixed ? "mixed" : "yes"}</label>`;
  if (field.kind === "choice") {
    const options = (field.choices || []).map((c, i) => [i, c.label]);
    if (e.i < 0) options.unshift([-1, field.mixed ? "mixed" : "— choose —"]);
    return select(`data-p="i" data-testid="wbp-field-${id}" id="wbp-in-${id}" ${aria}${dis}`, options, e.i) + typed;
  }
  if (field.kind === "selection") {
    const names = (field.choices || []).map((c) => [c.value, c.label]);
    names.unshift(["", e.target ? `${e.target.entities.length} picked in the drawing` : field.mixed ? "mixed" : "— choose —"]);
    return `<div class="wbp-line">${select(`data-p="v" data-testid="wbp-field-${id}" id="wbp-in-${id}" ${aria}${dis}`, names, e.target ? "" : e.v)}${button(`data-do="pick" data-testid="wbp-pick-${id}"${dis}`, "Pick in drawing")}</div>${typed}`;
  }
  if (field.kind === "selection_list" || field.kind === "str_list") {
    const picks = field.kind === "selection_list" || field.pickSurfaces;
    const rest = (field.choices || []).filter((c) => !e.list.includes(c.value)).map((c) => [c.value, c.label]);
    return `<ul class="wbp-chips">${e.list.map((v, i) => `<li>${esc(typeof v === "string" ? v : `${v.entities.length} picked`)}${button(`class="wbp-mini" data-do="delitem" data-r="${i}" data-testid="wbp-delitem-${id}-${i}" aria-label="Remove ${esc(typeof v === "string" ? v : "picked set")}"${dis}`, "×")}</li>`).join("") || '<li class="wbp-hint">none</li>'}</ul>
<div class="wbp-line">${field.choices ? select(`data-p="additem" data-testid="wbp-field-${id}" id="wbp-in-${id}" aria-label="Add to ${esc(label)}"${dis}`, [["", "Add…"], ...rest], "") : input("newitem", "", `data-testid="wbp-field-${id}" id="wbp-in-${id}" aria-label="Add to ${esc(label)}" placeholder="name, then Enter"`)}${picks ? button(`data-do="pick" data-testid="wbp-pick-${id}"${dis}`, "Pick in drawing") : ""}</div>`;
  }
  if (field.kind === "str_lists") return `<textarea data-p="v" rows="3" data-testid="wbp-field-${id}" id="wbp-in-${id}" ${aria}${dis}>${esc(e.v)}</textarea><small class="wbp-hint">One hole per line: curve names separated by commas.</small>`;
  if (field.kind === "float_list") return `<div class="wbp-line">${main("v", e.v)}${units(e.unit)}</div><small class="wbp-hint">Comma separated.</small>`;
  if (field.kind === "xy_list") {
    return `<div class="wbp-table"><div class="wbp-line"><span>${e.rows.length} points</span>${units(e.unit)}</div>
${e.rows.map((r, i) => `<div class="wbp-line">${[0, 1].map((c) => input("cell", r[c], `data-r="${i}" data-c="${c}" data-testid="wbp-cell-${id}-${i}-${c}" aria-label="${esc(label)} point ${i + 1} ${c ? "y" : "x"}"`)).join("")}${button(`class="wbp-mini" data-do="delrow" data-r="${i}" data-testid="wbp-delrow-${id}-${i}" aria-label="Remove point ${i + 1}"${dis}`, "×")}</div>`).join("")}
<div class="wbp-line">${button(`data-do="addrow" data-testid="wbp-addrow-${id}"${dis}`, "Add point")}${button(`data-do="pickxy" data-testid="wbp-pick-${id}"${dis}`, "Pick in drawing")}${button(`data-do="clearrows" data-testid="wbp-clear-${id}"${dis}`, "Clear")}${button(`data-do="commit" data-testid="wbp-apply-${id}"${dis}`, "Apply")}</div></div>`;
  }
  if (field.kind === "dict") {
    const meta = field.entries
      ? field.entries.map((p) => ({ key: p.key, label: p.label + (p.required ? " (required)" : ""), quantity: p.quantity, unit: p.unit_label || p.unit }))
      : (field.choices?.map((c) => c.value) || Object.keys(e.rows)).map((key) => ({ key, label: key, quantity: field.quantity }));
    if (!meta.length) return '<p class="wbp-hint">No entries.</p>';
    return meta.map((m) => `<div class="wbp-line"><span class="wbp-key">${esc(m.label)}</span>${input("row", e.rows[m.key] ?? "", `data-k="${esc(m.key)}" data-testid="wbp-field-${id}-${esc(tid(m.key))}" aria-label="${esc(m.label)}"`)}${field.entries
      ? `<span class="wbp-fixed">${esc(unitText(m.unit || ""))}</span>`
      : select(`data-p="rowunit" data-k="${esc(m.key)}" data-testid="wbp-unit-${id}-${esc(tid(m.key))}" aria-label="Unit of ${esc(m.label)}"${dis}`, choicesOf(field).map((c) => [c.id, c.label]), e.units?.[m.key] || e.unit)}</div>`).join("");
  }
  if (field.kind === "str") return `<div class="wbp-line">${main("v", e.v)}</div>`;
  return `<div class="wbp-line">${main("v", e.v)}${units(e.unit)}</div>`;
}

/**
 * One field with label, saved and pending value, message and tooltip.
 * ``state`` is {entry, draft, message, remedy, dis, readOnly}.
 */
export function fieldHtml(field, state = {}) {
  const id = tid(field.name), draft = state.draft;
  const head = `<label class="wbp-label" for="wbp-in-${id}">${esc(field.label)}${field.mixed ? ' <em class="wbp-mixed">mixed</em>' : ""}</label>`;
  if (state.readOnly || field.read_only) {
    const value = field.kind === "object" && field.value ? Object.entries(field.value).map(([k, v]) => `${k}: ${fmt(v)}`).join(", ") : valueText(field);
    return `<div class="wbp-field wbp-ro" data-f="${esc(field.name)}">${head}<output data-testid="wbp-field-${id}" id="wbp-in-${id}">${esc(value)}</output>${field.tooltip ? `<small class="wbp-hint">${esc(field.tooltip)}</small>` : ""}</div>`;
  }
  const error = draft?.error || state.message;
  const pending = draft?.dirty || field.unresolved;
  return `<div class="wbp-field${error ? " wbp-invalid" : ""}${pending ? " wbp-pending" : ""}" data-f="${esc(field.name)}">${head}
${widget(field, state.entry || entryFromField(field), { dis: state.dis })}
${draft?.dirty ? `<small class="wbp-note" data-testid="wbp-pending-${id}">Pending, not applied. Saved: ${esc(field.mixed ? "mixed" : valueText(field))} ${button(`class="wbp-link" data-do="revert" data-testid="wbp-revert-${id}"`, "Revert")}</small>` : field.unresolved ? `<small class="wbp-note" data-testid="wbp-unresolved-${id}">Unresolved: the entry is kept and Solve is blocked until it is set.</small>` : ""}
${error ? `<small class="wbp-error" role="alert" data-testid="wbp-error-${id}">✖ ${esc(error)}${state.remedy ? ` ${esc(state.remedy)}` : ""}</small>` : ""}
${field.suggestions ? `<small class="wbp-hint">${field.suggestions.map((s) => button(`class="wbp-link" data-do="suggest" data-v="${esc(fmt(s.value))}" data-testid="wbp-suggest-${id}-${tid(fmt(Math.round(s.value * 100) / 100))}"${state.dis ? " disabled" : ""}`, esc(s.label))).join(" ")}</small>` : ""}
${field.tooltip ? `<small class="wbp-hint">${esc(field.tooltip)}</small>` : ""}</div>`;
}

/** Visible fields, the advanced ones inside a <details> that names what differs from default. */
export function fieldsHtml(fields, stateOf, open = false) {
  const values = {};
  for (const f of fields) {
    const s = stateOf(f), e = s.entry;
    values[f.name] = f.kind === "choice" && e ? f.choices?.[e.i]?.value ?? null : f.kind === "bool" && e ? Boolean(e.v) : f.value;
  }
  const shown = fields.filter((f) => isVisible(f, values));
  const advanced = shown.filter((f) => f.advanced);
  const changed = changedAdvanced(advanced);
  const render = (list) => list.map((f) => fieldHtml(f, stateOf(f))).join("");
  return render(shown.filter((f) => !f.advanced)) + (advanced.length
    ? `<details class="wbp-advanced" data-testid="wbp-advanced"${open ? " open" : ""}><summary>Advanced settings · ${changed.length ? `${changed.length} changed from default: ${esc(changed.join(", "))}` : "all at default"}</summary>${render(advanced)}</details>`
    : "");
}

/* ------------------------------------------------------------------ units card */

export function unitsHtml(field, dis = false) {
  const off = dis ? " disabled" : "";
  const presets = field.presets || [];
  return `<fieldset class="wbp-units"><legend>${esc(field.label)}</legend>
<div class="wbp-field"><label class="wbp-label" for="wbp-preset">Preset</label>${select(`id="wbp-preset" data-do="preset" data-testid="wbp-field-preset"${off}`, [["", "Custom"], ...presets.map((p) => [p, p])], field.preset || "")}</div>
${(field.quantities || []).filter((q) => q.quantity !== "temperature_difference").map((q) => `<div class="wbp-line"><span class="wbp-key">${esc(q.label)}</span>${select(`data-do="quantity" data-q="${q.quantity}" data-testid="wbp-unit-${q.quantity}" aria-label="Unit of ${esc(q.label)}"${off}`, q.units.map((u) => [u.id, u.label]), field.value?.[q.quantity])}</div>`).join("")}
<small class="wbp-hint">Display only: stored values and results do not change.</small></fieldset>`;
}

/* ------------------------------------------------------------------ mesh home, issues, lists */

const groupOf = (model, key, list = model?.tree?.groups || []) => {
  for (const node of list) {
    if (node.key === key && !node.address) return node;
    const found = groupOf(model, key, node.children || []);
    if (found) return found;
  }
  return null;
};

const SCOPE = {
  part_sizes: ["Part size", "replaces the global size inside these parts"], curve_sizes: ["Boundary size", "along these boundaries"],
  point_sizes: ["Point size", "at these points"], curve_divisions: ["Divisions", "fixed element count on these boundaries"],
  structured: ["Structured", "mapped mesh of these parts"], refinement: ["Refinement", "graded by distance from the target"],
};

function planFor(plan, address, table, target) {
  const rows = Array.isArray(plan) ? plan : plan?.rules || [];
  return rows.find((r) => r.address === address) || rows.find((r) => (r.rule || r.table) === table && (r.selection || r.target) === target);
}

export function meshRows(model) {
  return (groupOf(model, "meshrules")?.children || []).map((node) => {
    const rest = node.address.slice("meshrule:".length), [table, key] = splitAddress(rest);
    const target = table === "refinement" ? node.label.replace(/^Refine /, "") : key;
    const plan = planFor(model.mesh_plan, node.address, table, target);
    let effective = "Not reported by the mesh plan";
    if (plan) effective = [plan.effective === true ? "Effective" : plan.effective === false ? "Overridden" : plan.effective ?? plan.status, plan.overridden_by && `by ${plan.overridden_by}`, plan.reason || plan.note || plan.message].filter(Boolean).join(" · ");
    return { address: node.address, table, target, scope: SCOPE[table]?.[1] || table, kind: SCOPE[table]?.[0] || table, size: node.summary, effective, state: node.state };
  });
}

export function meshRulesHtml(model, dis = false) {
  const rows = meshRows(model), off = dis ? " disabled" : "";
  const plan = model.mesh_plan;
  const whole = plan?.rules?.find((r) => r.kind === "global");
  const notes = [whole && `Global size ${whole.text || ""}: ${whole.status}${whole.reason ? `, ${whole.reason}` : ""}`, ...(plan?.problems || []).map((p) => (typeof p === "string" ? p : p.message))].filter(Boolean);
  return `<section><h4>Mesh rules</h4>${notes.map((n) => `<p class="wbp-hint" data-testid="wbp-mesh-note">${esc(n)}</p>`).join("")}${rows.length ? `<ul class="wbp-rules" data-testid="wbp-mesh-rules">${rows.map((r, i) => `<li data-testid="wbp-rule-${i}"><b>${esc(r.kind)}</b> ${esc(r.size)}<br><span>${esc(r.target)}: ${esc(r.scope)}</span><br><small>${esc(r.effective)}</small>
<div class="wbp-line">${button(`data-goto="${esc(r.address)}" data-testid="wbp-rule-edit-${i}"`, "Edit")}${button(`data-op="remove" data-on="${esc(r.address)}" data-testid="wbp-rule-remove-${i}"${off}`, "Remove")}${button(`data-highlight="${esc(r.address)}" data-testid="wbp-rule-highlight-${i}"`, "Highlight")}</div></li>`).join("")}</ul>` : '<p class="wbp-hint">No local rules: the global element size applies everywhere.</p>'}
${button(`data-goto="add:meshrules" data-testid="wbp-add-meshrule"${off}`, "Add rule or refinement")}</section>`;
}

export function issuesHtml(model) {
  const list = issueList(model);
  if (!list.length) return '<p class="wbp-hint" data-testid="wbp-no-issues">No errors or warnings.</p>';
  const stages = [...new Set(list.map((i) => i.stage || "model"))];
  return `<div class="wbp-issues" data-testid="wbp-issues">${stages.map((stage) => `<h4>${esc(stage)}</h4><ul>${list.map((issue, i) => [issue, i]).filter(([x]) => (x.stage || "model") === stage).map(([x, i]) => `<li class="wbp-issue-${esc(x.severity)}"><b>${x.severity === "error" ? "✖ Error" : "⚠ Warning"}</b> ${esc(x.message)}${x.remedy ? `<br><small>Remedy: ${esc(x.remedy)}</small>` : ""}${x.address || x.entity ? `<br>${button(`data-issue="${i}" data-testid="wbp-issue-${i}"`, x.address ? `Open ${esc(x.address.split(":")[0])}` : "Show in drawing")}` : ""}</li>`).join("")}</ul>`).join("")}</div>`;
}

/** Standalone issues list; ``ctx`` is {select, canvas}. */
export function showIssues(host, model, ctx = {}) {
  host.innerHTML = issuesHtml(model);
  host.onclick = (e) => {
    const b = e.target.closest("[data-issue]");
    if (b) openIssue(issueList(model)[Number(b.dataset.issue)], ctx);
  };
}

function openIssue(issue, ctx) {
  if (issue.address) ctx.select?.(issue.address);
  if (issue.entity) ctx.canvas?.select(issue.address, issue.entity.tags.map((tag) => ({ dim: issue.entity.dim, tag })));
  else if (issue.address) ctx.canvas?.select(issue.address);
}

export function undoBarHtml(model) {
  return `<div class="wbp-undo">${["undo", "redo"].map((k) => {
    const last = model?.[k]?.[0]; // the server lists the next step first
    const word = k === "undo" ? "Undo" : "Redo";
    const text = typeof last === "string" ? last : last?.label;
    return button(`data-undo="${k}" data-testid="wbp-${k}" title="${esc(text ? `${word}: ${text}` : `Nothing to ${k}`)}"${text ? "" : " disabled"}`, `${word}${text ? `: <span>${esc(text)}</span>` : ""}`);
  }).join("")}</div>`;
}

export function undoBar(host, model, { undo, redo }) {
  host.innerHTML = undoBarHtml(model);
  host.onclick = (e) => {
    const b = e.target.closest("[data-undo]");
    if (b && !b.disabled) (b.dataset.undo === "undo" ? undo : redo)();
  };
}

/* ------------------------------------------------------------------ add forms */

const f = (name, label, kind, extra = {}) => ({ name, label, kind, value: null, optional: false, visible_when: [], ...extra });
const q = (name, label, quantity, extra = {}) => f(name, label, extra.kind || "float", { quantity, ...extra });
const fn = (name, label, quantity, variables = ["t", "x", "y", "T"], extra = {}) => f(name, label, "function", { quantity, variables, modes: variables.some((v) => v === "t" || v === "T") ? ["constant", "expression", "table"] : ["constant", "expression"], ...extra });
const choice = (name, label, values, extra = {}) => f(name, label, "choice", { choices: values.map((v) => (Array.isArray(v) ? { value: v[0], label: v[1] } : { value: v, label: v })), ...extra });

export const LOAD_FIELDS = {
  fixed_temperature: [fn("T", "Temperature", "temperature", ["t", "x", "y"])],
  heat_flux: [fn("q", "Heat flux into the body", "heat_flux")],
  heat_flow: [fn("P", "Total heat flow", "power", ["t"])],
  heat_generation: [fn("Q", "Heat generation", "heat_gen")],
  heat_power: [fn("P", "Total power", "power", ["t"])],
  convection: [fn("h", "Film coefficient", "htc"), fn("T_inf", "Fluid temperature", "temperature")],
  correlation_convection: [f("correlation", "Correlation", "str"), f("fluid", "Fluid", "str"), fn("T_inf", "Fluid temperature", "temperature"), fn("velocity", "Velocity", "velocity", ["t"], { optional: true }), q("char_length", "Characteristic length", "length", { optional: true, empty_text: "from the geometry" })],
  radiation_ambient: [fn("emissivity", "Emissivity (0 to 1)", null), fn("T_inf", "Surroundings temperature", "temperature")],
  symmetry: [], adiabatic: [],
};
const LOAD_DIMS = { fixed_temperature: [1, 0], heat_generation: [2], heat_power: [2] };
const GEOMETRY_KINDS = [["rectangle", "Rectangle"], ["circle", "Circle"], ["polygon", "Polygon"], ["point", "Point"], ["line", "Line"], ["arc", "Arc"], ["spline", "Spline"], ["surface_from_curves", "Surface from curves"], ["cut_hole", "Cut a circular hole"], ["boolean", "Union, cut or intersect"], ["transform", "Move, rotate, mirror, scale"], ["delete", "Delete shapes"], ["import", "Import STEP, BREP or DXF"]];
const TRANSFORM = { translate: [["dx", "length"], ["dy", "length"]], rotate: [["angle", "angle"], ["cx", "length"], ["cy", "length"]], mirror: [["x0", "length"], ["y0", "length"], ["x1", "length"], ["y1", "length"]], scale: [["factor", null], ["cx", "length"], ["cy", "length"]] };
const RULES = [["part_sizes", "Part element size"], ["curve_sizes", "Boundary element size"], ["point_sizes", "Point element size"], ["curve_divisions", "Boundary divisions"], ["structured", "Structured parts"], ["refinement", "Distance refinement"]];
const REFINE = [["size_min", "Smallest size"], ["size_max", "Largest size"], ["dist_min", "Inner distance"], ["dist_max", "Outer distance"]];

/** A planar model cannot be solved without its depth. */
const thicknessExtra = (model) => ({ optional: true, ...(model?.drawing?.axisymmetric ? {} : { empty_text: "needed to solve" }) });

/** ``values`` reads a form value (as payload) by field name. */
export function addFields(group, values, { model, library = [], fluids = [], correlations = [] } = {}) {
  const ids = (key) => (groupOf(model, key)?.children || []).map((c) => c.address.slice(c.address.indexOf(":") + 1));
  const named = (name, label, key, kind = "choice", extra = {}) => f(name, label, kind, { choices: ids(key).map((v) => ({ value: v, label: (groupOf(model, key)?.children || []).find((c) => c.address.endsWith(`:${v}`))?.label || v })), ...extra });
  const selections = (dims) => {
    const entities = model?.drawing?.entities || {};
    return (groupOf(model, "selections")?.children || []).map((c) => c.label).filter((n) => !dims || !entities[`selection:${n}`] || dims.includes(entities[`selection:${n}`].dim)).map((n) => ({ value: n, label: n }));
  };
  const target = (dims, label = "Applies to") => f("target", label, "selection", { choices: selections(dims), dims });
  const name = (required = false, label = "Name") => f("name", label, "str", { optional: !required, empty_text: required ? "required" : "automatic" });
  const fluid = choice("fluid", "Fluid", fluids, { optional: true });
  if (group === "geometry") {
    const kind = values("kind") || "rectangle";
    const head = [choice("kind", "Feature", GEOMETRY_KINDS)];
    const len = (n, label, extra) => q(n, label, "length", extra);
    const refs = (n, label, extra = {}) => named(n, label, "geometry", "str_list", extra);
    const ref = (n, label) => named(n, label, "geometry");
    const by = {
      point: [len("x", "x"), len("y", "y")],
      rectangle: [len("x", "Lower-left x"), len("y", "Lower-left y"), len("width", "Width"), len("height", "Height"), len("corner_radius", "Corner radius", { optional: true })],
      circle: [len("xc", "Center x"), len("yc", "Center y"), len("radius", "Radius")],
      polygon: [f("vertices", "Vertices", "xy_list", { quantity: "length" })],
      line: [ref("p1", "Start point"), ref("p2", "End point")],
      arc: [ref("p_start", "Start point"), ref("p_center", "Center point"), ref("p_end", "End point")],
      spline: [refs("points", "Points in order")],
      surface_from_curves: [refs("curves", "Outer loop curves"), f("holes", "Holes", "str_lists", { optional: true })],
      cut_hole: [named("object", "Feature to cut", "geometry", "choice", { pickFeature: true }), len("x", "Center x"), len("y", "Center y"), len("radius", "Radius")],
      boolean: [choice("op_kind", "Operation", ["union", "cut", "intersect"]), refs("objects", "Objects", { pickSurfaces: true }), refs("tools", "Tools", { pickSurfaces: true })],
      transform: [choice("op_kind", "Transform", Object.keys(TRANSFORM)), refs("targets", "Targets", { pickSurfaces: true }),
        ...TRANSFORM[values("op_kind") || "translate"].map(([n, quantity]) => q(n, n, quantity)), f("copy", "Keep the original (copy)", "bool")],
      delete: [refs("targets", "Targets", { pickSurfaces: true })],
      import: [f("scale", "Scale to meters (0.001 for mm files)", "float", { value: 1 })],
    };
    return [...head, ...by[kind], f("id", "Feature name", "str", { optional: true, empty_text: "automatic" })];
  }
  if (group === "selections") {
    const method = values("method") || "pick", dim = values("dim") ?? 1;
    const head = [name(true), choice("dim", "Holds", [[1, "Boundaries"], [2, "Parts (surfaces)"], [0, "Points"]], { value: 1 }),
      choice("method", "Chosen by", [["pick", "Picking"], ["box", "Box selection"], ["rule", "Rule: part and coordinates"]], { value: "pick" })];
    if (method !== "rule") return [...head, f("target", "Members", "selection", { choices: [], dims: [dim], box: method === "box" })];
    const parts = named("part", "Of part", "parts", "choice", { optional: true });
    parts.choices = (groupOf(model, "parts")?.children || []).map((c) => ({ value: c.label, label: c.label }));
    const range = [["x_min", "x from"], ["x_max", "x to"], ["y_min", "y from"], ["y_max", "y to"], ["radius_min", "Radius from"], ["radius_max", "Radius to"]].map(([n, l]) => q(n, l, "length", { optional: true }));
    return [...head, parts, { ...parts, name: "between_a", label: "Between part" }, { ...parts, name: "between_b", label: "and part" },
      ...(dim === 1 ? [choice("status", "Boundary kind", [["", "any"], ["exterior", "exterior"], ["shared", "shared between parts"]], { value: "", optional: true })] : []), ...range];
  }
  if (group === "parts") {
    const materials = [...new Set([...ids("materials"), ...library])];
    return [name(true), target([2], "Surfaces"), choice("material", "Material (model or library)", materials, { optional: true }), q("thickness", "Thickness", "length", thicknessExtra(model)), q("material_angle", "Material angle", "angle", { optional: true })];
  }
  if (group === "materials") {
    const source = values("source") || "library";
    const head = [choice("source", "Source", [["library", "Library"], ["custom", "Custom values"]], { value: "library" }), name(source === "custom")];
    if (source === "library") return [...head, choice("library", "Library entry", library)];
    return [...head, fn("k", "Conductivity", "conductivity", ["T"]), fn("rho", "Density", "density", ["T"]), fn("cp", "Specific heat", "specific_heat", ["T"]), fn("k2", "Conductivity across the axis", "conductivity", ["T"], { optional: true })];
  }
  if (group === "loads") {
    const kind = values("kind") || "convection";
    const dims = LOAD_DIMS[kind] || [1];
    const lists = { correlation: correlations, fluid: fluids.map((v) => [v, v]) };
    const own = LOAD_FIELDS[kind].map((x) => (lists[x.name] ? choice(x.name, x.label, lists[x.name], { optional: true }) : x));
    if (dims.length === 1) return [target(dims), name(), ...own];
    const dim = values("dim") ?? dims[0];
    return [choice("dim", "Target kind", [[1, "Boundaries"], [0, "Points"]], { value: 1 }), target([dim]), name(), ...own];
  }
  if (group === "contacts") return [target([1], "Shared boundaries"), name(), fn("conductance", "Conductance", "htc", ["t", "x", "y"], { optional: true })];
  if (group === "streams") {
    return [name(true), fluid, f("walls", "Wetted boundaries", "selection_list", { choices: selections([1]), dims: [1] }), q("flow_area", "Flow area", "area", { optional: true }),
      q("wetted_perimeter", "Wetted perimeter", "length", { optional: true }), fn("T_inlet", "Inlet temperature", "temperature", ["t"], { optional: true }), fn("mass_flow", "Mass flow", "mass_flow", ["t"], { optional: true })];
  }
  if (group === "nodes") return [f("id", "Name", "str"), q("pressure", "Fixed pressure", "pressure", { optional: true }), q("inflow", "External inflow", "mass_flow", { optional: true })];
  if (group === "branches") {
    const stream = named("stream", "Stream", "streams", "choice", { optional: true });
    stream.choices = (groupOf(model, "streams")?.children || []).map((c) => ({ value: c.label, label: c.label }));
    return [f("id", "Name", "str"), named("node_from", "From node", "nodes"), named("node_to", "To node", "nodes"), choice("kind", "Kind", ["duct", "loss"], { value: "duct" }),
      q("length", "Length", "length", { optional: true }), f("K_minor", "Minor-loss coefficient", "float", { optional: true }), stream];
  }
  if (group === "meshrules") {
    const rule = values("rule") || "part_sizes";
    const head = choice("rule", "Rule", RULES);
    if (rule === "refinement") return [head, choice("dim", "Target kind", [[1, "Boundaries"], [0, "Points"]], { value: 1 }), target([values("dim") ?? 1], "Refine near"), ...REFINE.map(([n, l]) => q(n, l, "length"))];
    const extra = rule === "curve_divisions" ? [f("count", "Divisions", "int")] : rule === "structured" ? [] : [q("size", "Element size", "length")];
    return [head, target([RULE_DIM[rule]], "Target"), ...extra];
  }
  return [];
}

const has = (v) => v !== null && v !== undefined && v !== "" && !(Array.isArray(v) && !v.length);
const pickKeys = (values, keys) => Object.fromEntries(keys.map((k) => [k, values[k]]).filter(([, v]) => has(v)));

/** The operation that creates one object from form values (payloads by field name). */
export function addOp(group, v) {
  const withName = has(v.name) ? { name: v.name } : {};
  const target = typeof v.target === "string" ? { selection: v.target } : v.target;
  if (group === "geometry") {
    const id = has(v.id) ? { id: v.id } : {};
    const kind = v.kind || "rectangle";
    if (kind === "cut_hole") return { op: "cut_hole", ...pickKeys(v, ["object", "x", "y", "radius"]), ...id };
    if (kind === "transform") {
      const t = v.op_kind || "translate";
      return { op: "transform_geometry", kind: t, targets: v.targets || [], params: pickKeys(v, TRANSFORM[t].map(([n]) => n)), copy: Boolean(v.copy), ...id };
    }
    const fields = { ...v };
    for (const k of ["kind", "id", "op_kind"]) delete fields[k];
    if (kind === "boolean") fields.kind = v.op_kind || "union";
    return { op: "add_geometry", kind, fields: Object.fromEntries(Object.entries(fields).filter(([, x]) => has(x))), ...id };
  }
  if (group === "selections") {
    const dim = v.dim ?? 1;
    let rule = target;
    if (v.method === "rule") {
      rule = { dim };
      if (has(v.part)) rule.part = v.part;
      if (has(v.between_a) && has(v.between_b)) rule.between = [v.between_a, v.between_b];
      if (has(v.status) && dim === 1) rule.status = v.status;
      for (const axis of ["x", "y", "radius"]) {
        const lo = v[`${axis}_min`] ?? null, hi = v[`${axis}_max`] ?? null;
        if (lo !== null || hi !== null) rule[axis] = [lo, hi];
      }
    }
    return { op: "add_selection", name: v.name || "", target: rule || {} };
  }
  if (group === "parts") return { op: "add_part", name: v.name || "", target: target || {}, ...pickKeys(v, ["material", "thickness", "material_angle"]) };
  if (group === "materials") {
    if ((v.source || "library") === "library") return { op: "add_material", ...withName, ...(has(v.library) ? { library: v.library } : {}) };
    return { op: "add_material", ...withName, fields: pickKeys(v, ["k", "rho", "cp", "k2"]) };
  }
  if (group === "loads") {
    const kind = v.kind || "convection";
    return { op: "add_load", kind, ...withName, target: target || {}, fields: pickKeys(v, LOAD_FIELDS[kind].map((x) => x.name)) };
  }
  if (group === "contacts") return { op: "add_contact", ...withName, target: target || {}, ...(has(v.conductance) ? { conductance: v.conductance } : {}) };
  if (group === "streams") return { op: "add_stream", name: v.name || "", fields: pickKeys(v, ["fluid", "walls", "flow_area", "wetted_perimeter", "T_inlet", "mass_flow"]) };
  if (group === "nodes") return { op: "set_node", id: v.id || "", ...pickKeys(v, ["pressure", "inflow"]) };
  if (group === "branches") return { op: "set_branch", id: v.id || "", ...pickKeys(v, ["node_from", "node_to", "kind", "length", "K_minor", "stream"]) };
  if (group === "meshrules") {
    const rule = v.rule || "part_sizes";
    if (rule === "refinement") return { op: "set_refinement", target: target || {}, ...pickKeys(v, REFINE.map(([n]) => n)) };
    return { op: "set_mesh_rule", rule, target: target || {}, ...pickKeys(v, rule === "curve_divisions" ? ["count"] : rule === "structured" ? [] : ["size"]) };
  }
  return null;
}

const NOUN = { geometry: "geometry feature", selections: "selection", parts: "part", materials: "material", loads: "load", contacts: "contact", streams: "stream", nodes: "network node", branches: "network branch", meshrules: "mesh rule" };

/* ------------------------------------------------------------------ panel */

export function createProps(host, ctx) {
  const drafts = new Map(); // key -> {entry, dirty, error, seq, sent, addresses, field, propsList}
  const views = new Map(); // key -> {unit..., sig, field}
  let current = null, shown = null, loadSeq = 0, chain = Promise.resolve(), pick = null;
  let library = null, fluids = null, correlations = null, note = "", advancedOpen = false;

  const readOnly = () => ctx.readOnly?.() || null;
  const model = () => ctx.model();
  const keyOf = (name) => `${shown.key}/${name}`;
  const sigOf = (field) => JSON.stringify([field.value, field.unit]);
  const api = async (path, body) => {
    const r = await ctx.api(path, body);
    if (!r.ok) ctx.notify?.(r.data?.error || `${path} failed`);
    return r;
  };
  const convert = async (value, quantity, from, to) => {
    if (from === to || !quantity) return value;
    const r = await api("tools/convert", { value, quantity, from, to, difference: false });
    return r.ok ? Number(r.data.value.toPrecision(12)) : null;
  };

  /* ---- state of fields */
  const fieldNow = (field) => {
    const view = views.get(keyOf(field.name));
    return view && view.sig === sigOf(field) ? view.field : field;
  };

  function stateOf(field) {
    const key = keyOf(field.name), draft = drafts.get(key);
    const use = fieldNow(field);
    const address = shown.addresses?.length === 1 ? shown.addresses[0] : null;
    const kept = address && (model().unresolved || []).find((u) => u.address === address && u.field === field.name);
    const entry = draft?.entry || (kept ? entryFromText(use, kept.text) : entryFromField(use));
    const issue = address && issueList(model()).find((i) => i.address === address && i.code !== "unresolved-input" && i.message.toLowerCase().includes(field.name.toLowerCase()) && field.name.length > 2);
    return { entry, draft, message: kept?.message || issue?.message || "", remedy: kept ? "" : issue?.remedy, dis: Boolean(readOnly()), readOnly: false };
  }

  function descriptor(field) {
    return limitField(shown.addresses?.[0], field, shown.propsList?.[0]);
  }

  /* ---- rendering */
  function paint() {
    if (!shown) return;
    const doc = host.ownerDocument, active = doc.activeElement;
    const keep = active && host.contains(active) ? { id: active.getAttribute("data-testid"), start: active.selectionStart, end: active.selectionEnd } : null;
    const top = host.scrollTop;
    const ro = readOnly();
    host.innerHTML = `${ro ? `<p class="wbp-banner" data-testid="wbp-readonly">Read only: ${esc(ro)}</p>` : ""}${pickHtml()}${note ? `<p class="wbp-error" role="alert" data-testid="wbp-panel-error">${esc(note)}</p>` : ""}${body(Boolean(ro))}`;
    host.scrollTop = top;
    if (keep?.id) {
      const el = host.querySelector(`[data-testid="${keep.id}"]`);
      el?.focus({ preventScroll: true });
      if (el && keep.start !== undefined && keep.start !== null) { try { el.setSelectionRange(keep.start, keep.end); } catch { /* not a text control */ } }
    }
  }

  const pickHtml = () => (pick ? `<div class="wbp-pickstrip" role="status" data-testid="wbp-pickstrip"><span>${esc(pick.text)} <b data-testid="wbp-pick-count">${pick.count} picked</b></span>${button('data-do="pickfinish" data-testid="wbp-pick-finish"', "Finish")}${button('data-do="pickcancel" data-testid="wbp-pick-cancel"', "Cancel")}</div>` : "");

  function body(dis) {
    if (shown.type === "message") return `<p class="wbp-hint" data-testid="wbp-message">${esc(shown.text)}</p>`;
    if (shown.type === "issues") return `<h3>Issues and outstanding work</h3>${issuesHtml(model())}`;
    if (shown.type === "group") return groupHtml(dis);
    if (shown.type === "add") return addHtml(dis);
    const props = shown.propsList[0], multi = shown.addresses.length > 1;
    const address = shown.addresses[0], kind = address.split(":")[0];
    if (shown.type === "mesh") {
      const fields = props.fields.filter((x) => !["dict", "table", "selection_list"].includes(x.kind)).map(descriptor);
      return `<h3>Mesh</h3><section><h4>Global settings</h4>${fieldsHtml(fields, stateOf, advancedOpen)}</section>${meshRulesHtml(model(), dis)}`;
    }
    const fields = (multi ? mergeFields(shown.propsList) : props.fields).filter((x) => x.kind !== "units").map(descriptor)
      .map((x) => (x.name === "thickness" ? { ...x, empty_text: thicknessExtra(model()).empty_text || x.empty_text } : x));
    const units = !multi && props.fields.find((x) => x.kind === "units");
    const issues = issueList(model()).filter((i) => shown.addresses.includes(i.address));
    const actions = multi || address.endsWith(":settings") ? [] : menuActions(props).filter((a) => a.action !== "rename");
    const source = props.source;
    return `<header class="wbp-head"><h3 data-testid="wbp-title">${multi ? `${shown.addresses.length} objects` : esc(props.label)}</h3><small>${esc(props.title)}${props.description ? ` · ${esc(props.description)}` : ""}</small></header>
${actions.length ? `<div class="wbp-line">${actions.map((a) => button(`data-op="${a.action}" data-on="${esc(address)}" data-testid="wbp-action-${a.action}" title="${esc(a.enabled ? "" : a.reason)}"${a.enabled && !dis ? "" : " disabled"}`, a.label)).join("")}</div>${actions.filter((a) => !a.enabled).map((a) => `<small class="wbp-hint">${esc(a.label)}: ${esc(a.reason)}</small>`).join("")}` : ""}
${issues.length ? `<ul class="wbp-objissues">${issues.map((i) => `<li class="wbp-issue-${esc(i.severity)}">${i.severity === "error" ? "✖" : "⚠"} ${esc(i.message)}${i.remedy ? ` <small>${esc(i.remedy)}</small>` : ""}</li>`).join("")}</ul>` : ""}
${fieldsHtml(fields, stateOf, advancedOpen)}
${units ? unitsHtml(units, dis) : ""}
${kind === "selection" && !multi ? selectionEditHtml(dis) : ""}
${address === "initial:settings" && fields.find((x) => x.name === "kind")?.value === "from_results" ? fileHtml("results", "Results file (.h5)", dis) : ""}
${source && !multi ? `<p class="wbp-source" data-testid="wbp-source">Source: ${esc(source.state)}${source.entry ? ` · ${esc(source.library)} “${esc(source.entry)}”` : ""}${source.differing?.length ? ` · differs: ${esc(source.differing.join(", "))}` : ""}${source.reference ? `<br><small>${esc(source.reference)}</small>` : ""}</p>` : ""}
${kind === "material" && !multi ? `<div class="wbp-line">${source?.state === "edited" ? button(`data-do="restore" data-testid="wbp-restore"${dis ? " disabled" : ""}`, "Restore library values") : ""}${button(`data-do="savelib" data-testid="wbp-library-save"${dis ? " disabled" : ""}`, "Save to my library")}${button('data-do="materials" data-testid="wbp-open-materials"', "Open material library")}</div>` : ""}
${!multi ? `<section class="wbp-consumers"><h4>Used by</h4>${props.consumers?.length ? props.consumers.map((c, i) => (c.address ? button(`data-goto="${esc(c.address)}" data-testid="wbp-consumer-${i}"`, esc(c.label)) : `<span>${esc(c.label)}</span>`)).join(" ") : '<span class="wbp-hint">nothing</span>'}</section>` : ""}`;
  }

  function selectionEditHtml(dis) {
    const name = shown.addresses[0].slice("selection:".length);
    const entity = model().drawing?.entities?.[shown.addresses[0]];
    if (name === "all") return '<p class="wbp-hint">“all” is rebuilt from every surface and cannot be edited.</p>';
    const off = dis ? " disabled" : "";
    return `<section><h4>Members</h4><p data-testid="wbp-member-count">${entity ? `${entity.tags.length} entities (dimension ${entity.dim})` : "no resolved entities"}</p>
<div class="wbp-line">${[["replace", "Re-pick"], ["add", "Add"], ["remove", "Remove"]].map(([mode, text]) => button(`data-do="members" data-mode="${mode}" data-testid="wbp-members-${mode}"${off}`, text)).join("")}${button(`data-highlight="${esc(shown.addresses[0])}" data-testid="wbp-members-highlight"`, "Highlight")}</div></section>`;
  }

  const fileHtml = (role, label, dis) => `<div class="wbp-field"><label class="wbp-label">${esc(label)}<input type="file" data-file="${role}" data-testid="wbp-file-${role}"${dis ? " disabled" : ""}></label></div>`;

  function groupHtml(dis) {
    const node = groupOf(model(), shown.group);
    if (!node) return '<p class="wbp-hint">Nothing here.</p>';
    const adds = (node.actions || []).some((a) => a.action === "add");
    return `<h3>${esc(node.label)}</h3>${adds ? button(`data-goto="add:${node.key}" data-testid="wbp-add-${node.key}"${dis ? " disabled" : ""}`, `Add ${NOUN[node.key] || ""}`) : ""}
<ul class="wbp-collection">${(node.children || []).map((c) => `<li>${button(`data-goto="${esc(c.address || `group:${c.key}`)}" data-testid="wbp-open-${tid(c.address || c.key)}"`, `<b>${esc(c.label)}</b> <small>${esc(c.summary)}</small>`)}</li>`).join("") || '<li class="wbp-hint">Empty.</li>'}</ul>`;
  }

  /* ---- add forms */
  const addKey = (name) => `add:${shown.group}/${name}`;
  const addValue = (name) => {
    const d = drafts.get(addKey(name));
    return d ? payloadFromEntry(d.field, d.entry) : null;
  };
  const addList = () => addFields(shown.group, addValue, {
    model: model(), library: (library || []).map((m) => m.name), fluids: (fluids || []).map((x) => x.name),
    correlations: (correlations || []).filter((c) => c.boundary_condition).map((c) => [c.id, c.title]),
  });
  const addEntry = (field) => {
    const d = drafts.get(addKey(field.name));
    if (d) return d.entry;
    const units = model().units?.current || model().units || model().tree?.units || {};
    const unit = field.quantity ? units[field.quantity === "temperature_difference" ? "temperature" : field.quantity] || siUnit(field.quantity) : "";
    const e = entryFromField({ ...field, unit });
    if (field.quantity && e.table) e.table.unit = unit;
    return e;
  };

  function addHtml(dis) {
    const group = shown.group, fields = addList();
    const loadKinds = group === "loads" ? groupOf(model(), "loads")?.add_kinds || [] : [];
    const kind = addValue("kind") || (group === "loads" ? "convection" : "rectangle");
    const off = dis ? " disabled" : "";
    return `<h3>Add ${esc(NOUN[group] || group)}</h3>
${loadKinds.length ? `<div class="wbp-kinds" role="group" aria-label="Load kind">${loadKinds.map((k) => button(`data-do="kind" data-v="${k.type}" data-testid="wbp-add-load-${k.type}" aria-pressed="${k.type === kind}"${off}`, esc(k.label))).join("")}</div>` : ""}
${group === "materials" ? button('data-do="materials" data-testid="wbp-open-materials"', "Open material library") : ""}
${fields.map((field) => fieldHtml(field, { entry: addEntry(field), dis })).join("")}
${group === "geometry" && kind in PLACE_CLICKS ? `<div class="wbp-line">${button(`data-do="place" data-testid="wbp-place"${off}`, "Place in drawing")}<label>Snap ${`<input type="text" data-snap="v" data-testid="wbp-snap" value="${esc(drafts.get("add:snap")?.entry.v ?? "")}" placeholder="off" aria-label="Snap spacing"${off}>`} ${select(`data-snap="unit" data-testid="wbp-snap-unit" aria-label="Unit of snap spacing"${off}`, UNITS.length.map((u) => [u, u]), drafts.get("add:snap")?.entry.unit || "mm")}</label></div>` : ""}
${group === "geometry" && kind === "import" ? fileHtml("geometry", "CAD file", dis) : ""}
${group === "loads" && kind === "correlation_convection" ? button(`data-do="htc" data-testid="wbp-open-htc"`, "Open heat-transfer calculator") : ""}
<div class="wbp-line">${group === "geometry" && kind === "import" ? "" : button(`class="wbp-primary" data-do="create" data-testid="wbp-create"${off}`, `Create ${NOUN[group]}`)}${button(`data-do="reset" data-testid="wbp-reset"${off}`, "Clear form")}</div>`;
  }

  function addPayloads() {
    const out = {};
    for (const field of addList()) {
      const value = payloadFromEntry(field, addEntry(field));
      if (value !== null && value !== undefined) out[field.name] = value;
      else if (value === undefined) return { error: `${field.label}: complete every row` };
    }
    if (shown.group === "loads") out.kind = addValue("kind") || "convection";
    return { values: out };
  }

  function clearAdd(group) {
    for (const key of [...drafts.keys()]) if (key.startsWith(`add:${group}/`)) drafts.delete(key);
  }

  async function create(extraOp) {
    if (readOnly()) return;
    const group = shown.group, built = extraOp ? { values: {} } : addPayloads();
    if (built.error) { note = built.error; paint(); return; }
    const op = extraOp || addOp(group, built.values);
    const res = await ctx.edit([op], `Add ${NOUN[group]}`);
    if (!res.ok) { note = res.error; paint(); return; }
    note = "";
    clearAdd(group);
    const address = res.data?.results?.at(-1)?.address;
    if (address) ctx.select(address);
    else await load();
  }

  /* ---- committing edits */
  async function payloadFor(d) {
    const payload = payloadFromEntry(d.field, d.entry);
    if (payload === undefined || d.field.name !== "params" || !d.field.entries) return payload;
    // parameters are stored as bare SI numbers
    const out = {};
    for (const p of d.field.entries) {
      const value = payload[p.key];
      if (value === undefined) continue;
      out[p.key] = typeof value === "number" && p.quantity ? await convert(value, p.quantity, p.unit, siUnit(p.quantity)) : value;
    }
    return out;
  }

  function commit(key) {
    chain = chain.then(async () => {
      const d = drafts.get(key);
      if (!d?.dirty || d.sent === d.seq || readOnly() || key.startsWith("add:")) return;
      const seq = d.seq;
      const payload = await payloadFor(d);
      if (payload === undefined) return; // incomplete: stays pending
      const ops = commitOps(d.addresses, d.field.name, payload, d.propsList);
      d.sent = seq;
      let res;
      try { res = await ctx.edit(ops, `Edit ${d.field.label}`); } catch (err) { res = { ok: false, error: String(err?.message || err) }; }
      const now = drafts.get(key);
      if (!res.ok) {
        if (now) { now.error = res.error; now.sent = null; }
      } else {
        if (now && now.seq === seq) { drafts.delete(key); views.delete(key); }
        const next = res.data?.results?.at(-1)?.address;
        if (next && d.addresses.length === 1 && next !== d.addresses[0]) {
          for (const [k, v] of [...drafts]) {
            if (!k.startsWith(`${d.addresses[0]}/`)) continue;
            drafts.delete(k);
            drafts.set(`${next}/${k.slice(d.addresses[0].length + 1)}`, { ...v, addresses: [next] });
          }
          if (current === d.addresses[0]) { ctx.select(next); current = next; }
        }
      }
      await load();
    }).catch((err) => { note = String(err?.message || err); paint(); });
    return chain;
  }

  /* ---- loading */
  async function load() {
    const seq = ++loadSeq, target = current;
    if (target === null || target === undefined) return set({ type: "message", text: "Select an object in the Model Explorer, or add one from a group." });
    if (!Array.isArray(target)) {
      if (target === "issues") return set({ type: "issues" });
      if (target.startsWith("add:")) {
        const [, group, kind] = target.split(":");
        if (kind) drafts.set(`add:${group}/kind`, { entry: { v: kind }, field: f("kind", "Kind", "str") });
        set({ type: "add", group, key: `add:${group}` });
        if ((group === "parts" || group === "materials") && !library) {
          const r = await api("tools/materials", {});
          library = r.ok ? r.data.materials : [];
          if (seq === loadSeq) paint();
        }
        if ((group === "loads" || group === "streams") && !fluids) {
          const [a, b] = await Promise.all([api("tools/fluids", {}), api("tools/correlations", {})]);
          fluids = a.ok ? a.data.fluids || [] : [];
          correlations = b.ok ? b.data.correlations || [] : [];
          if (seq === loadSeq) paint();
        }
        return undefined;
      }
      if (target.startsWith("group:") && target !== "group:mesh" && target !== "group:meshrules") return set({ type: "group", group: target.slice(6) });
    }
    let addresses = [].concat(target);
    if (addresses.length === 1 && ["group:mesh", "group:meshrules"].includes(addresses[0])) addresses = ["mesh:settings"];
    const replies = await Promise.all(addresses.map((address) => ctx.api("model/object", { address, which: "draft" })));
    if (seq !== loadSeq) return undefined;
    const bad = replies.find((r) => !r.ok);
    if (bad) return set({ type: "message", text: bad.data?.error || "The object is not available." });
    const next = { type: addresses[0] === "mesh:settings" && addresses.length === 1 ? "mesh" : "object", addresses, key: addresses.join("+"), propsList: replies.map((r) => r.data) };
    // keep the chosen display units when the value changed underneath them
    for (const field of next.propsList[0].fields) {
      const view = views.get(`${next.key}/${field.name}`);
      if (view && view.sig !== sigOf(field)) await reunit(next.key, field, view.units);
    }
    if (seq !== loadSeq) return undefined;
    return set(next);
  }

  function set(next) { shown = next; paint(); }

  /** Show a field in other units; the physics does not change. */
  async function reunit(key, field, units) {
    const out = { ...field };
    if (field.kind === "function" && field.value?.mode === "table") {
      const v = field.value, xq = v.variable === "t" ? "time" : "temperature";
      const x_unit = units.xunit || v.x_unit, unit = units.tunit || v.unit;
      out.value = { ...v, x_unit, unit, x: await Promise.all(v.x.map((n) => convert(n, xq, v.x_unit, x_unit))), y: await Promise.all(v.y.map((n) => convert(n, field.quantity, v.unit, unit))) };
      out.unit = unit;
    } else if (units.unit) {
      const from = field.unit, to = units.unit;
      const one = (n) => (typeof n === "number" ? convert(n, field.quantity, from, to) : n);
      out.unit = to;
      if (field.value?.mode === "constant") out.value = { ...field.value, value: await one(field.value.value), unit: to };
      else if (field.kind === "float_list") out.value = await Promise.all((field.value || []).map(one));
      else if (field.kind === "xy_list") out.value = field.value && (await Promise.all(field.value.map((p) => Promise.all(p.map(one)))));
      else if (!field.value?.mode) out.value = await one(field.value);
    }
    views.set(key, { units, sig: sigOf(field), field: out });
  }

  /* ---- events */
  const fieldOf = (element) => {
    const name = element.closest("[data-f]")?.dataset.f;
    if (name === undefined) return null;
    if (shown.type === "add") return addList().find((x) => x.name === name) || null;
    const list = shown.addresses.length > 1 ? mergeFields(shown.propsList) : shown.propsList[0].fields;
    const field = list.find((x) => x.name === name);
    return field ? descriptor(field) : null;
  };

  /** Get (or start) the draft of a field; returns {key, draft}. */
  function draftFor(field) {
    const key = shown.type === "add" ? addKey(field.name) : keyOf(field.name);
    let draft = drafts.get(key);
    if (!draft) {
      const entry = shown.type === "add" ? addEntry(field) : stateOf(field).entry;
      draft = { entry: structuredClone(entry), seq: 0, addresses: shown.addresses, propsList: shown.propsList };
      drafts.set(key, draft);
    }
    draft.field = shown.type === "add" ? field : fieldNow(field);
    return { key, draft };
  }

  function touch(draft) { draft.dirty = true; draft.seq += 1; draft.error = ""; }

  function changeUnit(field, part, value, row) {
    const { key, draft } = draftFor(field);
    const e = draft.entry, wasDirty = draft.dirty;
    if (part === "rowunit") return changeRowUnit(field, draft, row, value, wasDirty, key);
    const slot = part === "xunit" ? [e.table, "x_unit"] : part === "tunit" ? [e.table, "unit"] : [e, part];
    const from = slot[0][slot[1]];
    slot[0][slot[1]] = value;
    if (part === "exprUnit") return paint(); // the unit of the text typed next; nothing is converted
    const quantity = part === "xunit" ? (e.table.variable === "t" ? "time" : "temperature") : field.quantity;
    chain = chain.then(async () => {
      const one = async (text) => {
        const n = listNumber(text);
        if (typeof n !== "number" || String(text).trim() === "") return text;
        const out = await convert(n, quantity, from, value);
        return out === null ? text : fmt(out);
      };
      if (part === "xunit" || part === "tunit") {
        const c = part === "xunit" ? 0 : 1;
        for (const row of e.table.rows) row[c] = await one(row[c]);
      } else if (e.mode === undefined || e.mode === "constant") {
        if (field.kind === "xy_list") for (const row of e.rows) { row[0] = await one(row[0]); row[1] = await one(row[1]); }
        else if (field.kind === "float_list") e.v = (await Promise.all(String(e.v).split(/[\s,;]+/).filter(Boolean).map(one))).join(", ");
        else e.v = await one(e.v);
      }
      if (shown.type !== "add" && !wasDirty) {
        const source = shown.propsList[0].fields.find((x) => x.name === field.name);
        const units = { ...views.get(key)?.units, [part]: value };
        drafts.delete(key);
        if (source && !field.mixed) await reunit(key, source, units);
        else drafts.set(key, draft);
      }
      paint();
    });
    return chain;
  }

  /** One row of a named-values field: the number follows its unit, then the whole map is sent. */
  function changeRowUnit(field, draft, row, unit, wasDirty, key) {
    const e = draft.entry, from = e.units?.[row] || e.unit;
    e.units = { ...e.units, [row]: unit };
    chain = chain.then(async () => {
      const n = listNumber(e.rows[row] ?? "");
      if (typeof n === "number" && String(e.rows[row] ?? "").trim()) {
        const out = await convert(n, field.quantity, from, unit);
        if (out !== null) e.rows[row] = fmt(out);
      }
      if (!wasDirty) draft.dirty = false;
      paint();
    });
    return chain;
  }

  function startPick(field, { mode = "entities", dim, initial = [], text, apply }) {
    if (!ctx.canvas) return;
    pick = null;
    const state = { text, count: initial.length };
    ctx.canvas.startPick({
      dim, mode, multi: true, initial,
      onChange: (value) => { state.count = Array.isArray(value) ? value.length : 1; if (pick === state) paint(); },
      onFinish: (result) => { if (pick === state) pick = null; apply(result); paint(); },
      onCancel: () => { if (pick === state) pick = null; paint(); },
    });
    pick = state;
    paint();
  }

  /** Dimension to pick for a selection field. */
  function dimOf(field) {
    const dims = field.dims || (field.choices?.length ? model().drawing?.entities?.[`selection:${field.choices[0].value}`]?.dim : null);
    if (Array.isArray(dims)) return dims[0];
    const own = model().drawing?.entities?.[`selection:${field.value}`]?.dim;
    if (own !== undefined) return own;
    const kind = shown.addresses?.[0] || "";
    if (kind.startsWith("part:") || field.name === "structured_surfaces") return 2;
    if (kind.includes("point_sizes")) return 0;
    return dims ?? 1;
  }

  function pickTarget(field) {
    const dim = dimOf(field);
    const initial = model().drawing?.entities?.[`selection:${field.value}`]?.tags || [];
    startPick(field, {
      dim, initial, mode: field.box ? "box" : "entities", text: `${field.label}: pick in the drawing.`,
      apply: (tags) => {
        if (!tags?.length) return;
        const { key, draft } = draftFor(field);
        const target = { dim, entities: tags };
        if (field.kind === "selection_list") draft.entry.list.push(target);
        else Object.assign(draft.entry, { target, v: "" });
        touch(draft);
        commit(key);
      },
    });
  }

  function pickFeatures(field) {
    startPick(field, {
      dim: 2, text: `${field.label}: click surfaces.`,
      apply: (tags) => {
        const ids = surfacesToFeatures(model().drawing, tags);
        const { draft } = draftFor(field);
        draft.entry.list = [...new Set([...draft.entry.list, ...ids])];
      },
    });
  }

  async function place() {
    const kind = addValue("kind") || "rectangle";
    const snap = drafts.get("add:snap")?.entry;
    let step = 0;
    if (snap?.v) step = (await convert(Number(snap.v), "length", snap.unit || "mm", "m")) || 0;
    const clicks = PLACE_CLICKS[kind];
    const done = (result) => {
      const values = placement(kind, pickedPoints(result));
      if (!values) { note = "Not enough points were placed."; return; }
      note = "";
      for (const field of addList()) {
        if (!values[field.name]) continue;
        drafts.set(addKey(field.name), { entry: { ...addEntry(field), ...values[field.name] }, field });
      }
    };
    const state = { text: kind === "polygon" ? "Click the vertices, then Finish." : `Click ${clicks} point${clicks > 1 ? "s" : ""}.`, count: 0 };
    ctx.canvas.startPick({
      dim: 0, mode: "coordinate", multi: clicks !== 1, initial: [], snap: step,
      onChange: (value) => {
        const points = pickedPoints(value);
        state.count = points.length;
        if (clicks > 1 && points.length >= clicks) ctx.canvas.finishPick?.();
        else if (pick === state) paint();
      },
      onFinish: (result) => { if (pick === state) pick = null; done(result); paint(); },
      onCancel: () => { if (pick === state) pick = null; paint(); },
    });
    pick = state;
    paint();
  }

  async function upload(file, role) {
    const data = await new Promise((resolve, reject) => {
      const reader = new (host.ownerDocument.defaultView.FileReader)();
      reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
    const r = await api("files/upload", { name: file.name, data_base64: data });
    if (!r.ok) { note = r.data?.error || "The upload failed."; paint(); return; }
    const asset = r.data.asset;
    for (const w of asset.warnings || []) ctx.notify?.(typeof w === "string" ? w : w.message);
    if (role === "geometry") {
      const scale = addValue("scale");
      await create({ op: "import_geometry", asset: asset.id, scale: typeof scale === "number" ? scale : 1, ...(addValue("id") ? { id: addValue("id") } : {}) });
    } else {
      const res = await ctx.edit([{ op: "set_initial", kind: "from_results", asset: asset.id }], "Initial state from results");
      note = res.ok ? "" : res.error;
      await load();
    }
  }

  host.addEventListener("input", (e) => {
    const t = e.target, part = t.dataset.p;
    if (t.dataset.snap) {
      const old = drafts.get("add:snap")?.entry || { v: "", unit: "mm" };
      drafts.set("add:snap", { entry: { ...old, [t.dataset.snap]: t.value }, field: f("snap", "Snap", "str") });
      return;
    }
    if (!["v", "expr", "cell", "row"].includes(part) || t.type === "checkbox") return;
    const field = fieldOf(t);
    if (!field || field.kind === "selection") return;
    const { draft } = draftFor(field);
    if (part === "cell") (field.kind === "xy_list" ? draft.entry.rows : draft.entry.table.rows)[Number(t.dataset.r)][Number(t.dataset.c)] = t.value;
    else if (part === "row") draft.entry.rows[t.dataset.k] = t.value;
    else draft.entry[part] = t.value;
    touch(draft);
  });

  host.addEventListener("change", (e) => {
    const t = e.target, part = t.dataset.p;
    if (t.dataset.file) { if (t.files?.[0]) upload(t.files[0], t.dataset.file); return; }
    if (t.dataset.snap) return;
    if (t.dataset.do === "preset" || t.dataset.do === "quantity") { setUnits(t); return; }
    const field = part && fieldOf(t);
    if (!field) return;
    if (["unit", "exprUnit", "xunit", "tunit", "rowunit"].includes(part)) { changeUnit(field, part, t.value, t.dataset.k); return; }
    const { key, draft } = draftFor(field);
    const entry = draft.entry;
    if (part === "mode") { entry.mode = t.value; paint(); return; }
    if (part === "additem" || part === "newitem") {
      if (!t.value.trim()) return;
      entry.list.push(t.value.trim());
      touch(draft);
    } else if (part === "i") { entry.i = Number(t.value); delete entry.typed; touch(draft); }
    else if (part === "tvar") { entry.table.variable = t.value; entry.table.x_unit = t.value === "t" ? "s" : "K"; touch(draft); }
    else if (part === "extrapolate") { entry.table.extrapolate = t.value; touch(draft); }
    else if (field.kind === "bool") { entry.v = t.checked; touch(draft); }
    else if (field.kind === "selection") { entry.v = t.value; delete entry.target; if (!t.value) return; touch(draft); }
    if (shown.type === "add") { paint(); return; }
    if (draft.dirty) commit(key);
  });

  async function setUnits(control) {
    if (readOnly()) return;
    let units;
    if (control.dataset.do === "quantity") units = { [control.dataset.q]: control.value };
    else {
      if (!control.value) return;
      const r = await api("tools/units", {});
      units = r.ok ? r.data.presets?.[control.value] : null;
      if (!units) return;
    }
    const res = await ctx.edit(editOps("model:settings", "units", units), "Display units");
    note = res.ok ? "" : res.error;
    views.clear();
    await load();
  }

  // leaving a field sends what is still unsent there (a restored draft fires no change event)
  host.addEventListener("focusout", (e) => {
    const box = e.target.closest?.("[data-f]");
    if (!box || !shown || shown.type === "add" || !e.target.isConnected || box.contains(e.relatedTarget)) return;
    const key = keyOf(box.dataset.f), draft = drafts.get(key);
    if (draft?.dirty && !draft.error) commit(key);
  });

  host.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && pick) { e.preventDefault(); ctx.canvas?.cancelPick?.(); return; }
    if (e.key !== "Enter" || e.target.tagName !== "INPUT" || e.target.type === "radio") return;
    if (shown.type === "add") return;
    const field = fieldOf(e.target);
    if (field) { e.preventDefault(); commit(keyOf(field.name)); }
  });

  host.addEventListener("paste", (e) => {
    const t = e.target;
    if (t.dataset.p !== "cell") return;
    const rows = parsePaste(e.clipboardData?.getData("text"));
    if (!rows.length) return;
    e.preventDefault();
    const field = fieldOf(t), { draft } = draftFor(field);
    const list = field.kind === "xy_list" ? draft.entry.rows : draft.entry.table.rows;
    list.splice(Number(t.dataset.r), rows.length, ...rows);
    touch(draft);
    paint();
  });

  host.addEventListener("toggle", (e) => { if (e.target.classList?.contains("wbp-advanced")) advancedOpen = e.target.open; }, true);

  host.addEventListener("click", async (e) => {
    const t = e.target.closest("button");
    if (!t || t.disabled) return;
    const d = t.dataset;
    if (d.goto) { ctx.select(d.goto); return; }
    if (d.highlight) { ctx.canvas?.select(d.highlight); return; }
    if (d.issue !== undefined) { openIssue(issueList(model())[Number(d.issue)], ctx); return; }
    if (d.op) {
      const label = d.op[0].toUpperCase() + d.op.slice(1);
      const res = await ctx.edit([actionOp(d.on, d.op, { state: shown.propsList?.[0]?.fields.find((x) => x.name === "active")?.value === false ? "suppressed" : "ok" })], label);
      note = res.ok ? "" : res.error;
      if (res.ok && d.op === "remove") {
        // refinement addresses are positions, so their drafts must not move to a neighbor
        for (const key of [...drafts.keys()]) if (key.startsWith(`${d.on}/`) || key.startsWith("meshrule:refinement:")) drafts.delete(key);
        if (current === d.on) { ctx.select(d.on.startsWith("meshrule:") ? "mesh:settings" : null); }
      }
      if (res.ok && d.op === "copy") ctx.select(res.data?.results?.[0]?.address || d.on);
      await load();
      return;
    }
    switch (d.do) {
      case "pickfinish": ctx.canvas?.finishPick?.(); return;
      case "pickcancel": ctx.canvas?.cancelPick?.(); return;
      case "kind": drafts.set(addKey("kind"), { entry: { v: d.v }, field: f("kind", "Kind", "str") }); note = ""; paint(); return;
      case "create": await create(); return;
      case "reset": clearAdd(shown.group); note = ""; paint(); return;
      case "place": await place(); return;
      case "materials": ctx.openTool?.("materials", {}); return;
      case "htc": ctx.openTool?.("htc", {}); return;
      case "restore": {
        const res = await ctx.edit([{ op: "edit_material", material: shown.addresses[0].slice("material:".length), restore: true }], "Restore library values");
        note = res.ok ? "" : res.error;
        await load();
        return;
      }
      case "savelib": {
        const r = await api("tools/library-save", { material: shown.addresses[0] });
        if (r.ok) ctx.notify?.("Saved to your material library.");
        return;
      }
      case "members": {
        const address = shown.addresses[0], entity = model().drawing?.entities?.[address];
        const dim = entity?.dim ?? shown.propsList[0].fields.find((x) => x.name === "dim")?.value ?? 1;
        const mode = d.mode, name = address.slice("selection:".length);
        startPick(null, {
          dim, initial: mode === "replace" ? entity?.tags || [] : [], text: `${mode} members of ${name}.`,
          apply: async (tags) => {
            if (!tags?.length) return;
            const res = await ctx.edit([{ op: "edit_selection", selection: name, mode, target: { entities: tags } }], `Change selection ${name}`);
            note = res.ok ? "" : res.error;
            await load();
          },
        });
        return;
      }
      default:
    }
    const field = fieldOf(t);
    if (!field) return;
    if (d.do === "pick") {
      if (field.pickSurfaces) pickFeatures(field);
      else pickTarget(field);
      return;
    }
    const { key, draft } = draftFor(field);
    const entry = draft.entry;
    const rows = field.kind === "xy_list" ? entry.rows : entry.table?.rows;
    if (d.do === "revert") { drafts.delete(key); paint(); return; }
    if (d.do === "suggest") { entry.v = d.v; touch(draft); commit(key); return; }
    if (d.do === "commit") { touch(draft); if (shown.type !== "add") commit(key); paint(); return; }
    if (d.do === "pickxy") {
      startPick(field, {
        dim: 0, mode: "coordinate", text: `${field.label}: click the points in order.`,
        apply: (result) => {
          const points = pickedPoints(result);
          if (!points.length) return;
          Object.assign(entry, { rows: xyRows(points), unit: "m" });
          touch(draft);
          if (shown.type !== "add") commit(key);
        },
      });
      return;
    }
    if (d.do === "addrow") rows.push(["", ""]);
    if (d.do === "delrow") rows.splice(Number(d.r), 1);
    if (d.do === "clearrows") rows.length = 0;
    if (d.do === "delitem") entry.list.splice(Number(d.r), 1);
    if (d.do !== "addrow") touch(draft);
    paint();
    if (d.do === "delitem" && shown.type !== "add") commit(key);
    if (d.do === "delrow" && shown.type !== "add") commit(key);
  });

  const unsent = () => [...drafts].filter(([k, d]) => d.dirty && !k.startsWith("add:"));

  return {
    show(address) {
      if (JSON.stringify(address) !== JSON.stringify(current)) {
        if (pick) ctx.canvas?.cancelPick?.();
        note = "";
        advancedOpen = false;
      }
      current = address;
      return load();
    },
    showIssues(element = host, m = model()) {
      if (element === host) { current = "issues"; return load(); }
      return showIssues(element, m, ctx);
    },
    refresh() { return load(); },
    pending: () => unsent().length > 0,
    /** Send what can be sent; resolves {ok, unsent: ["address/field"]}. */
    async flush() {
      for (const [key] of unsent()) commit(key);
      await chain;
      const left = unsent().map(([k]) => k);
      return { ok: !left.length, unsent: left };
    },
  };
}
