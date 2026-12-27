/**
 * The Evaluate stage (3C, C33-C41): run and step choice, contour, probes, paths, histories,
 * heat and energy, flow, convergence, mesh, comparison, export and named plots.
 *
 * Every engineering value comes from ``POST /api/study/result/<fn>`` (native_results). The page
 * only converts typed coordinates and shown times with exact unit factors, picks stored steps,
 * bins mesh quality for a histogram and takes the outer limits of fetched ranges.
 * Controls are bound by delegation (``data-k`` state path, ``data-act`` action), so the panel is
 * a function of its state. A sequence number per section drops late replies.
 */

import { colorAt, contourBands, raised } from "./wb_canvas.js";
import { chartSvg, copyCells, drawChart, fmt, selectCell, svgPng } from "./wb_chart.js";
import { plainEvidence } from "./study_model.js";
import { revChange, revName } from "./rev.js";

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);

export const LENGTH = { m: 1, mm: 0.001, in: 0.0254 };
export const TIME = { s: 1, min: 60, h: 3600 };
export const SECTIONS = [["contour", "Contour"], ["cases", "Cases"], ["probes", "Probes"], ["paths", "Paths"], ["histories", "Histories"],
  ["heat", "Heat and energy"], ["flow", "Flow"], ["checks", "Checks"], ["convergence", "Convergence"], ["mesh", "Mesh"], ["compare", "Compare"], ["export", "Export"]];
/** Public quantity id to the native field key that the export functions take. */
export const NATIVE = { temperature: "T", flux_magnitude: "qmag", flux_x: "qx", flux_y: "qy", gradient_magnitude: "gradmag", gradient_x: "gradx", gradient_y: "grady" };
const QUANTITIES = Object.keys(NATIVE).map((id) => ({ id, label: id.replace(/_/g, " ") }));
const HISTORY_TYPES = [["node", "Nodes"], ["point", "Point"], ["selection_stat", "Selection min/max/mean"], ["heat_flow", "Heat flow"], ["contact", "Contact heat"], ["h_mean", "Mean h"], ["energy", "Energy balance"], ["stream", "Stream"]];
const ENERGY = ["heat_in", "heat_out", "net", "stored_rate", "imbalance", "relative_imbalance"];
const STREAM = ["mass_flow", "h_mean", "dp", "T_in", "T_out", "heat", "Re"];
const MEASURES = [["min_angle_deg", "Smallest angle [deg]", "low"], ["aspect_ratio", "Aspect ratio", "high"], ["jacobian_ratio", "Jacobian ratio", "low"]];
const STALE = Symbol("stale");

/* ------------------------------------------------------------------ pure helpers */

export function sequencer() {
  const n = {};
  return {
    next: (k) => (n[k] = (n[k] || 0) + 1),
    fresh: (k, t) => n[k] === t,
    all() { for (const k of Object.keys(n)) n[k] += 1; },
  };
}

/** Lines of "x, y" in ``unit`` to [[x_m, y_m]]; throws with the line that is wrong. */
export function parsePoints(text, unit = "m") {
  return String(text).split(/[\n;]+/).map((l) => l.trim()).filter(Boolean).map((line) => {
    const p = line.split(/[\s,]+/).map(Number);
    if (p.length !== 2 || !p.every(Number.isFinite)) throw new Error(`"${line}" is not two numbers x, y`);
    return p.map((v) => +(v * LENGTH[unit]).toPrecision(12));
  });
}

/** "0, 3, 5-8" to step indices in [0, n). */
export function parseSteps(text, n) {
  const out = [];
  for (const part of String(text).split(",").map((s) => s.trim()).filter(Boolean)) {
    const m = /^(\d+)(?:\s*-\s*(\d+))?$/.exec(part);
    const a = m ? +m[1] : NaN, b = m ? +(m[2] ?? m[1]) : NaN;
    if (!m || b < a || b >= n) throw new Error(`"${part}" is not a step or range between 0 and ${n - 1}`);
    for (let i = a; i <= b; i += 1) out.push(i);
  }
  if (!out.length) throw new Error("name at least one step");
  return [...new Set(out)];
}

/** Stored step nearest to a time in seconds. */
export function nearestStep(steps, time_s) {
  let best = 0;
  steps.forEach((s, i) => { if (Math.abs(s.time_s - time_s) < Math.abs(steps[best].time_s - time_s)) best = i; });
  return best;
}

export function stepLabel(steps, i, unit = "s") {
  const s = steps[i];
  if (!s) return "no step";
  return `step ${i} · t = ${fmt(s.time_s / TIME[unit])} ${unit} · ${i === steps.length - 1 ? "final" : "not final"}${s.converged ? "" : " · unconverged"}`;
}

export function histogram(values, bins = 20) {
  const v = values.filter((x) => typeof x === "number" && Number.isFinite(x));
  if (!v.length) return { x: [], y: [] };
  const lo = v.reduce((a, b) => Math.min(a, b)), hi = v.reduce((a, b) => Math.max(a, b));
  const n = hi > lo ? bins : 1, w = hi > lo ? (hi - lo) / n : 1;
  const y = new Array(n).fill(0);
  for (const x of v) y[Math.min(n - 1, Math.floor((x - lo) / w))] += 1;
  return { x: y.map((_, i) => (n === 1 ? lo : lo + w * (i + 0.5))), y };
}

/** Positions in ``mesh.elements`` of the ``count`` most extreme values of one measure. */
export function worstElements(mesh, measure, count = 1) {
  const low = (MEASURES.find((m) => m[0] === measure) || MEASURES[0])[2] === "low";
  return mesh.quality[measure].map((v, i) => [v, i]).filter(([v]) => typeof v === "number")
    .sort((a, b) => (low ? a[0] - b[0] : b[0] - a[0])).slice(0, Math.max(1, count)).map(([, i]) => i);
}

/**
 * What the drawing shows, in one line: "Temperature · r3 · Historical · Baseline · 100 × 40 mm".
 * ``bounds_m`` are those of the stored mesh, never of the current model.
 */
export function resultTitle({ quantity, run, role = "", bounds_m = null, length = "mm", time = "" }) {
  const size = bounds_m ? `${fmt((bounds_m[2] - bounds_m[0]) / LENGTH[length])} × ${fmt((bounds_m[3] - bounds_m[1]) / LENGTH[length])} ${length}` : "";
  return [quantity, run ? revName(run.revision) : "", run ? (run.current ? "Current" : "Historical") : "", role, size, time].filter(Boolean).join(" · ");
}

/** How the colors are drawn, for the control's note, the export note and the export record. */
export const colorWords = (c) => (c.banded ? `Banded, ${Math.round(+c.levels) || 12} levels` : "Continuous");

/** What an exported contour image does differently from the drawing on screen. */
export function exportDiffers(c) {
  return [
    c.colormap === "viridis" ? "" : `The screen uses ${c.colormap}; exported images always use viridis.`,
    c.quantity !== "temperature" && c.averaging === "element" ? "The screen shows per-element values; exported images show smooth nodal values." : "",
    c.smooth ? "" : "The screen shows one color per triangle; exported images are interpolated.",
    c.hidden.length ? "Parts hidden on the screen are included in exported images." : "",
    c.symbols ? "Condition symbols are not part of exported images." : "",
  ].filter(Boolean);
}

export const runUsable = (r) => !!r && r.solution_available !== false && !problems(r).length;
const problems = (r) => [r?.evidence_problems ?? []].flat().filter(Boolean);

const clock = (d, seconds) => `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}${seconds ? `:${String(d.getSeconds()).padStart(2, "0")}` : ""}`;
const day = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** Short names of runs, "Rev1 · 14:32"; the date and then seconds are added only to tell runs apart. */
export function runLabels(runs) {
  const at = (r) => (Number.isFinite(r.finished) ? new Date(r.finished * 1000) : null);
  const dated = new Set(runs.map(at).filter(Boolean).map(day)).size > 1;
  const text = (r, seconds) => {
    const d = at(r);
    return d ? `${revName(r.revision)} · ${dated ? `${day(d)} ` : ""}${clock(d, seconds)}` : revName(r.revision);
  };
  const count = (list) => list.reduce((m, t) => m.set(t, (m.get(t) || 0) + 1), new Map());
  const short = count(runs.map((r) => text(r, false)));
  const names = runs.map((r) => (short.get(text(r, false)) > 1 ? text(r, true) : text(r, false)));
  const total = count(names), seen = new Map();
  return new Map(runs.map((r, i) => {
    const t = names[i];
    seen.set(t, (seen.get(t) || 0) + 1);
    return [r.run_id, total.get(t) > 1 ? `${t} (${seen.get(t)})` : t];
  }));
}

/** Index of the node nearest a picked point [m]; for selecting a node, not for reading values. */
export function nearestNode(nodes, x, y) {
  let best = -1, d = Infinity;
  nodes.forEach(([a, b], i) => {
    const q = (a - x) ** 2 + (b - y) ** 2;
    if (q < d) { d = q; best = i; }
  });
  return best;
}

/** What the MP4 writer is given: the typed image size, else a fixed frame whatever the model. */
export function mp4Size(e) {
  const typed = e.width !== "" || e.height !== "", w = typed ? +e.width : 7.5, h = typed ? +e.height : 5.5, dpi = +e.animDpi;
  return `MP4 frames are ${w} × ${h} in (${Math.round(w * dpi)} × ${Math.round(h * dpi)} pixels) ${typed ? "as set under Images › Options" : "whatever the model's shape; set Width and Height under Images › Options to change it. GIF follows the model's shape"}.`;
}

/** Temperatures and margins of a case: two decimals, enough to see a small margin. */
export const fmt2 = (v) => (Number.isFinite(v) ? v.toFixed(2).replace("-", "\u2212") : "\u2014");
const signed = (v) => (v > 0 ? `+${fmt2(v)}` : fmt2(v));
const MARK = { passed: "\u2713", failed: "\u2715" };

const SHORT = { passed: "within", failed: "over" };
/** One part of one case: peak, signed margin and the native verdict, in words and with a mark. */
export function caseCell(row, part_id) {
  const peak = row.peaks?.find((p) => p.part_id === part_id), v = row.verdict?.parts.find((p) => p.part_id === part_id);
  const value = peak?.max ? `${fmt2(peak.max.value)} ${raised(peak.max.unit)}` : "";
  if (!v) return value ? { value, note: "", state: "" } : { value: "not available", note: peak?.reason || "this run has no such part", state: "open" };
  if (v.margin_K === null) return { value: value || "not available", note: `${v.state}: ${v.reason || ""}`, state: "open" };
  // the exact comparison decides; a margin that rounds to zero is written out
  const margin = v.margin_K !== 0 && Math.abs(v.margin_K) < 0.005 ? `${v.margin_K > 0 ? "+" : "\u2212"}${Math.abs(v.margin_K).toExponential(1)}` : signed(v.margin_K);
  return { value, note: `${MARK[v.status] || "?"} ${margin} K, ${SHORT[v.status] || v.state}`, state: v.status === "passed" ? "ok" : v.status === "failed" ? "bad" : "open" };
}

/** A changed input as a column: what all cells share ("h = \u2026 W/(m\u00b2\u00b7K)") moves to the heading. */
export function inputColumn(name, texts) {
  const parts = texts.map((t) => /^(\S+) = (\S+) (.+)$/.exec(t || ""));
  if (!parts.length || parts.some((p) => !p || p[1] !== parts[0][1] || p[3] !== parts[0][3])) return { head: [name, ""], cells: texts.map((t) => t || "\u2014") };
  return { head: [name, `${parts[0][1]} [${parts[0][3]}]`], cells: parts.map((p) => p[2]) };
}

/** The table of the design cases; its first column shows a case on the drawing. Mesh checks stay out. */
export function casesTable(d, parts, shownRun) {
  const rows = d.cases.filter((r) => !r.mesh_check), usable = rows.filter((r) => !r.reason);
  const inputs = d.varying.map((n) => inputColumn(n, usable.map((r) => raised(r.inputs?.find((i) => i.name === n)?.text ?? ""))));
  const head = [["Case", "against"], ...inputs.map((c) => c.head), ...parts.map((p) => [p.name, "peak, margin to limit"]), ["Limiting", "part"]];
  const line = (r) => {
    const on = r.run_id === shownRun, ref = r.reference;
    const first = `<th scope="row"><button type="button" class="link" data-act="case-show" data-arg="${esc(r.id)}" data-testid="wbe-case-${esc(r.name)}" aria-pressed="${on}" title="Show run ${esc(r.run_id)}${r.current ? "" : ", historical: solved from an earlier revision"}">${on ? "\u25b8 " : ""}${esc(r.name)}</button><small>${esc(revName(r.revision))}${ref ? ` against ${esc(ref.name)}` : ""}</small></th>`;
    if (r.reason) return `<tr${on ? ' class="on"' : ""}>${first}<td colspan="${head.length - 1}" class="open">Not usable: ${esc(r.reason)}</td></tr>`;
    const low = r.limiting, k = usable.indexOf(r);
    return `<tr${on ? ' class="on"' : ""}>${first}${inputs.map((c) => `<td>${esc(c.cells[k])}</td>`).join("")}${parts.map((p) => { const c = caseCell(r, p.part_id); return `<td class="${c.state}"><b>${esc(c.value)}</b><small>${esc(c.note)}</small></td>`; }).join("")}<td>${low.part ? esc(low.part) : `<small>${esc(low.reason)}</small>`}</td></tr>`;
  };
  return `<div class="wbe-block"><div class="wbe-scroll"><table class="wbe-table wbe-cases" data-testid="wbe-table-cases"><thead><tr>${head.map(([x, more]) => `<th scope="col">${esc(x)}${more ? `<small>${esc(more)}</small>` : ""}</th>`).join("")}</tr></thead><tbody>${rows.map(line).join("")}</tbody></table></div></div>`;
}

/** The request that renames, duplicates or deletes a named plot; null when there is nothing to do. */
export function viewRequest(views, action, name, newName = "") {
  const view = (views || []).find((v) => v.name === name), next = String(newName).trim();
  if (!view) return null;
  if (action === "delete") return { action, view };
  if (action === "rename") return next && next !== name ? { action, view: { ...view, new_name: next } } : null;
  const used = new Set(views.map((v) => v.name));
  let copy = `${name} copy`, n = 2;
  while (used.has(copy)) copy = `${name} copy ${n++}`;
  return { action: "save", view: { name: copy, kind: view.kind, settings: view.settings } };
}

export function runWording(r) {
  if (!r) return "Unknown run";
  const when = r.current ? "current: solved from the saved revision" : "historical: solved from an earlier revision";
  const evidence = runUsable(r) ? String(r.evidence ?? "") : `not usable: ${problems(r).map(plainEvidence).join(" ") || "no stored solution"}`;
  const solved = Number.isFinite(r.finished) ? `finished ${clock(new Date(r.finished * 1000), false)}` : null;
  return [`${revName(r.revision)}`, solved, when, evidence].filter(Boolean).join(" · ");
}

/** The panel state after a change of the display length unit: typed positions keep their place. */
export function inLengthUnit(state, unit) {
  const ratio = LENGTH[state.lenUnit] / LENGTH[unit];
  const n = (v) => (String(v).trim() === "" || !Number.isFinite(+v) ? v : String(+(+v * ratio).toPrecision(9)));
  return {
    ...state, lenUnit: unit,
    probe: { ...state.probe, x: n(state.probe.x), y: n(state.probe.y) },
    history: { ...state.history, x: n(state.history.x), y: n(state.history.y) },
    path: { ...state.path, points: String(state.path.points).replace(/[-+]?\d*\.?\d+(?:e[-+]?\d+)?/gi, n) },
  };
}

export function defaultState(units = {}) {
  return {
    runIds: [], view: 0, section: "contour", step: null, time_s: null, stepB: "",
    lenUnit: LENGTH[units.length] ? units.length : "mm", timeUnit: TIME[units.time] ? units.time : "s",
    rate: 200, loop: false,
    contour: { quantity: "temperature", averaging: "nodal", range: "step", min: "", max: "", minSI: null, maxSI: null, rangeUnit: "", density: 30, levels: 12, banded: true, smooth: true, extrema: true, mesh: false, colormap: "viridis", hidden: [], vectors: false, fill: true, scale: 1, symbols: false, common: true },
    probe: { x: "", y: "", node: "", name: "", kept: [] },
    path: { kind: "two_points", points: "", selection: "", side: "", samples: 100, snap: false, reverse: false, axis: "distance", quantity: "temperature", times: "", drawn: false },
    history: { type: "node", nodes: "", points: [], markers: true, csvFlows: [], x: "", y: "", quantity: "temperature", selection: "", stat: "mean", names: [], columns: [], stream: "", drawn: false },
    flow: { stream: "" },
    mesh: { measure: "min_angle_deg", count: 1 },
    compare: { loads: [] },
    cases: { unit: "", basis: "", name: "", reference: "" },
    export: { steps: "current", list: "", vtuName: "", image: "png", dpi: 200, width: "", height: "", vectorScale: "", fps: 5, animation: "gif", animSteps: "all", animList: "", animDpi: 100, fields: null, chart: "" },
    viewName: "", openView: "", hiddenView: false, renaming: "",
  };
}

/* ------------------------------------------------------------------ markup */

const tid = (k) => `wbe-${k.replace(/[._]/g, "-")}`;
const opts = (list, value) => list.map(([v, l]) => `<option value="${esc(v)}"${String(v) === String(value) ? " selected" : ""}>${esc(l)}</option>`).join("");
const field = (label, control) => `<label class="wbe-field"><span>${esc(label)}</span>${control}</label>`;
const select = (k, list, value, id = tid(k)) => `<select data-k="${k}" data-testid="${id}">${opts(list, value)}</select>`;
const input = (k, value, { type = "text", id = tid(k), extra = "" } = {}) => `<input type="${type}" data-k="${k}" data-testid="${id}" value="${esc(value)}" ${extra}>`;
const check = (k, label, on, { list = null, id = tid(k) } = {}) => `<label class="wbe-check"><input type="checkbox" data-k="${k}" data-testid="${id}"${list === null ? "" : ` data-item="${esc(list)}"`}${on ? " checked" : ""}> ${esc(label)}</label>`;
const radio = (k, value, label, on, id) => `<label class="wbe-choice"><input type="radio" name="wbe-${tid(k)}" data-k="${k}" data-testid="${id}" value="${value}"${on ? " checked" : ""}><span>${esc(label)}</span></label>`;
const button = (act, label, { id = `wbe-${act}`, arg = null, cls = "", off = false } = {}) => `<button type="button" class="${cls}" data-act="${act}" data-testid="${esc(id)}"${arg === null ? "" : ` data-arg="${esc(arg)}"`}${off ? " disabled" : ""}>${esc(label)}</button>`;
const shown = (v) => (v?.value === null || v?.value === undefined ? "—" : `${fmt(v.value)}${v.unit && v.unit !== "-" ? ` ${raised(v.unit)}` : ""}`);
const table = (id, head, rows) => `<div class="wbe-block"><button type="button" class="wbe-copy" data-copy data-testid="wbe-copy-${id}" title="Click a cell and shift-click another to copy only that block">Copy cells</button><div class="wbe-scroll"><table class="wbe-table" data-testid="wbe-table-${id}"><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div></div>`;
const note = (text) => `<p class="wbe-note">${esc(text)}</p>`;
const multi = (k, items, chosen) => `<div class="wbe-list">${items.map((n) => check(k, n, chosen.includes(n), { list: n, id: `${tid(k)}-${n}` })).join("")}</div>`;

/* ------------------------------------------------------------------ controller */

export function createEvaluate(host, lowerHost, ctx) {
  const units = () => ctx.units?.() || {};
  let S = defaultState(units()), shownLength = S.lenUnit, D = {}, errors = {}, charts = [], mounted = [], lowerKey = "", playing = false, timer = null, playToken = 0;
  const seq = sequencer(), infos = new Map(), fields = new Map(), ranges = new Map(), cache = {}, chartStore = new Map();
  const canvas = ctx.canvas;

  host.innerHTML = `<div class="wbe-root">${["runs", "play", "step", "tabs", "body", "views"].map((r) => `<div data-wbe-region="${r}" class="wbe-${r}"></div>`).join("")}</div>`;
  lowerHost.innerHTML = `<div class="wbe-lower" data-wbe-region="out"></div>`;
  const regions = Object.fromEntries(["runs", "play", "step", "tabs", "body", "views"].map((r) => [r, host.querySelector(`[data-wbe-region="${r}"]`)]));
  regions.out = lowerHost.querySelector('[data-wbe-region="out"]');

  const runs = () => ctx.runs?.() || [];
  const runOf = (id) => runs().find((r) => r.run_id === id);
  const runId = () => S.runIds[S.view] ?? S.runIds[0] ?? null;
  const labelOf = (id) => runLabels(runs()).get(id) || "a run that is no longer available";
  const info = () => infos.get(runId()) || null;
  const revs = (ids) => ids.map((id) => runOf(id)?.revision);
  /** "Rev1 → Rev2", with the run times when both runs belong to one revision. */
  const changeOf = (ids) => (revs(ids)[0] === revs(ids)[1] ? ids.map(labelOf).join(" → ") : revChange(...revs(ids)));
  const changeText = (ids) => (revs(ids)[0] === revs(ids)[1] ? "Change = comparison minus baseline." : `Change = ${revName(revs(ids)[1])} minus ${revName(revs(ids)[0])}.`);
  const steps = () => info()?.steps || [];
  const lastStep = () => stepIndex() === steps().length - 1;
  /** 3F: a reading of the final step goes into the study plan; the server reads it again. */
  const keepRow = (loads) => (loads.length ? `<p class="wbe-note" data-testid="wbe-keep">Keep in the study plan (final step): ${loads.map((l) => `<button type="button" class="link" data-sx-act="plan-keep" data-runs="${esc(S.runIds.join(","))}" data-load="${esc(l.name)}" data-pair="${esc(JSON.stringify([l.baseline_name ?? null, l.comparison_name ?? null]))}">${esc(l.baseline_name && l.comparison_name && l.baseline_name !== l.comparison_name ? `${l.baseline_name} → ${l.comparison_name}` : l.name)}</button>`).join(" ")}</p>` : "");
  const historyLink = () => `<p class="wbe-note"><button type="button" class="link" data-sx-act="history-open" data-run="${esc(S.runIds.at(-1))}" data-testid="wbe-history">Decision history of ${esc(labelOf(S.runIds.at(-1)))}</button></p>`;
  const stepIndex = () => Math.min(Math.max(0, S.step ?? steps().length - 1), Math.max(0, steps().length - 1));
  const otherStep = (i) => {
    const other = infos.get(S.runIds[i]);
    if (!other) return 0;
    if (i === S.view) return stepIndex();
    if (i === 1 && S.stepB !== "" && other.steps[+S.stepB]) return +S.stepB;
    const t = steps()[stepIndex()]?.time_s;
    return t === undefined || info().kind !== "transient" ? other.steps.length - 1 : nearestStep(other.steps, t);
  };

  /** One request of a section; STALE when a newer one has started, null when refused. */
  /** The stored results of a shown run are refused now: nothing read before may stay on screen. */
  function refuse(id, reasons) {
    stop();
    seq.all();
    infos.clear();
    fields.clear();
    cache.meshRun = null;
    chartStore.clear();
    D = { views: D.views, ffmpeg: D.ffmpeg };
    errors = { run: `Not usable: ${reasons.map(plainEvidence).join("; ").replace(/\.$/, "")}. The plots and values read before were removed${runOf(id) ? ` (${revName(runOf(id).revision)})` : ""}.` };
    canvas?.setVectors(null, {});
    canvas?.setOverlays({});
    paintCanvas();
    render();
    ctx.onRefused?.(id);
    return STALE;
  }

  async function req(section, token, path, body) {
    let r;
    try {
      r = await ctx.api(path, body);
    } catch (e) {
      r = { ok: false, data: { error: "The server did not answer." } };
    }
    if (!seq.fresh(section, token)) return STALE;
    const data = r?.data || {};
    if (!r?.ok) errors[section] = data.error || `The request failed (${r?.status ?? "no reply"}).`;
    else if (data.eligible === false) return refuse(data.run_id ?? body.run_id ?? null, [data.reasons || data.facts?.reasons || "the run cannot be read"].flat());
    else return data.input_differences ? { ...data.result, input_differences: data.input_differences } : data.result ?? data;
    return null;
  }
  const start = (section) => {
    delete errors[section];
    return seq.next(section);
  };

  /* ---------------- loading */

  async function loadInfo() {
    const token = start("run");
    for (const id of S.runIds) {
      const r = runOf(id);
      if (r && r.solution_available === false) {
        errors.run = runWording(r);
        continue;
      }
      if (infos.has(id)) continue;
      const got = await req("run", token, "result/info", { run_id: id });
      if (got === STALE) return false;
      if (got) infos.set(id, got);
    }
    return true;
  }

  const fieldBody = (id, step) => {
    const c = S.contour, parts = (infos.get(id)?.parts || []).map((p) => p.address);
    const visible = parts.filter((p) => !c.hidden.includes(p));
    return { run_id: id, step, quantity: c.quantity, averaging: c.quantity === "temperature" ? "nodal" : c.averaging, ...(visible.length < parts.length && visible.length ? { parts: visible } : {}) };
  };

  async function fetchField(section, token, id, step) {
    const body = fieldBody(id, step), key = JSON.stringify(body);
    if (fields.has(key)) return fields.get(key);
    const got = await req(section, token, "result/field", body);
    if (got && got !== STALE) {
      fields.set(key, got);
      if (fields.size > 60) fields.delete(fields.keys().next().value);
    }
    return got;
  }

  /** Outer limits of several fetched fields. */
  const outer = (list) => {
    const lo = list.map((f) => f.min).filter((v) => v !== null), hi = list.map((f) => f.max).filter((v) => v !== null);
    return lo.length ? { min: lo.reduce((a, b) => Math.min(a, b)), max: hi.reduce((a, b) => Math.max(a, b)) } : null;
  };

  async function loadField() {
    const id = runId(), token = start("contour");
    if (!infos.has(id)) {
      D.field = D.vectors = D.range = null;
      paintCanvas();
      return;
    }
    const got = await fetchField("contour", token, id, stepIndex());
    if (got === STALE) return;
    D.field = got;
    D.range = null;
    const c = S.contour;
    if (got) await syncLimits();
    if (!seq.fresh("contour", token)) return;
    if (got && c.common && S.runIds.length === 2 && S.runIds.every((r) => infos.has(r))) {
      const both = [];
      for (let i = 0; i < 2; i += 1) {
        const f = await fetchField("contour", token, S.runIds[i], otherStep(i));
        if (f === STALE) return;
        if (f) both.push(f);
      }
      if (both.length === 2) D.range = { ...outer(both), why: "common to both runs at the compared steps" };
    } else if (got && c.range === "cases" && c.quantity === "temperature") {
      if (!D.cases) await readCases();
      if (!seq.fresh("contour", token)) return;
      const r = D.cases?.range;
      if (r && r.unit === got.unit) D.range = { min: r.min, max: r.max, why: `common to ${r.cases} design cases` };
    } else if (got && c.range === "all") {
      const range = await allStepsRange(id);
      if (!seq.fresh("contour", token)) return;
      D.range = range;
    }
    D.vectors = null;
    if (got && c.vectors) {
      const v = await req("contour", token, "result/vectors", { run_id: id, step: stepIndex(), density: across() });
      if (v === STALE) return;
      D.vectors = v;
    }
    paintCanvas();
    render();
  }

  const across = () => Math.min(200, Math.max(1, Math.round(+S.contour.density) || 30));

  /** Color limits over every stored step; fetched once, so playback cannot cancel it. */
  function allStepsRange(id) {
    const { step, ...rest } = fieldBody(id, 0), key = JSON.stringify(rest), count = infos.get(id).steps.length;
    if (!ranges.has(key)) {
      const section = `range ${key}`, token = start(section);
      ranges.set(key, (async () => {
        const all = [];
        for (let i = 0; i < count; i += 1) {
          const f = await fetchField(section, token, id, i);
          if (!f || f === STALE) {
            ranges.delete(key);
            if (errors[section]) errors.contour = errors[section];
            return null;
          }
          all.push(f);
        }
        return { ...outer(all), why: `over all ${count} stored steps` };
      })());
    }
    return ranges.get(key);
  }

  /* Manual color limits are kept in SI; only the server converts them. */
  const siUnit = () => (S.contour.quantity === "temperature" ? "K" : S.contour.quantity.startsWith("flux") ? "W/m^2" : "K/m");
  async function convertLimit(section, token, value, from, to) {
    if (from === to) return value;
    if (siUnit() === "K/m") return convertGradient(section, token, value, from, to);
    const quantity = siUnit() === "K" ? "temperature" : "heat_flux";
    const got = await req(section, token, "tools/convert", { value, quantity, from, to, difference: false });
    if (!got || got === STALE) return null;
    return to === siUnit() ? got.si ?? got.value : got.value;
  }
  /** A gradient unit is "temperature difference / length"; the server converts each part. */
  async function convertGradient(section, token, value, from, to) {
    const [degrees, length] = (from === "K/m" ? to : from).split("/");
    const t = await req(section, token, "tools/convert", { value: 1, quantity: "temperature_difference", from: degrees, to: "K", difference: true });
    const l = await req(section, token, "tools/convert", { value: 1, quantity: "length", from: "m", to: length, difference: false });
    if (!t || !l || t === STALE || l === STALE) return null;
    const factor = t.value * l.value;
    return from === "K/m" ? value / factor : value * factor;
  }
  async function limitsTyped() {
    const c = S.contour, unit = D.field?.unit, token = start("limits");
    if (!unit) return;
    c.rangeUnit = unit;
    for (const k of ["min", "max"]) {
      c[`${k}SI`] = c[k] !== "" && Number.isFinite(+c[k]) ? await convertLimit("limits", token, +c[k], unit, siUnit()) : null;
    }
  }
  /** After a change of display units, show the same SI limits in the new unit. */
  async function syncLimits() {
    const c = S.contour, unit = D.field.unit;
    if (!c.rangeUnit || c.rangeUnit === unit) return;
    const token = start("limits");
    for (const k of ["min", "max"]) {
      const si = c[`${k}SI`], v = si === null ? null : await convertLimit("limits", token, si, siUnit(), unit);
      c[k] = v === null ? "" : String(+v.toPrecision(10));
    }
    c.rangeUnit = unit;
  }

  async function loadProbes() {
    const id = runId(), token = start("probes");
    const list = [...S.probe.kept];
    if (!infos.has(id) || !list.length) {
      D.probes = [];
      paintCanvas();
      render();
      return;
    }
    const out = [];
    for (const p of list) {
      delete errors.probes;
      const got = p.node === undefined
        ? await req("probes", token, "result/probe", { run_id: id, step: stepIndex(), x_m: p.x_m, y_m: p.y_m, quantities: info().quantities.map((q) => q.id) })
        : await req("probes", token, "result/nodal_probe", { run_id: id, step: stepIndex(), node: p.node });
      if (got === STALE) return;
      out.push({ probe: p, result: got, error: got ? null : errors.probes });
    }
    D.probes = out;
    errors.probes = outsideWords(out.find((o) => o.error)?.error);
    paintCanvas();
    render();
  }

  /** A probe is kept only when the server finds it inside the model. */
  async function addProbe(p) {
    const id = runId(), token = start("probes");
    if (!infos.has(id)) return;
    const got = p.node === undefined
      ? await req("probes", token, "result/probe", { run_id: id, step: stepIndex(), x_m: p.x_m, y_m: p.y_m, quantities: info().quantities.map((q) => q.id) })
      : await req("probes", token, "result/nodal_probe", { run_id: id, step: stepIndex(), node: p.node });
    if (got === STALE) return;
    if (!got) {
      errors.probes = outsideWords(errors.probes);
      return render();
    }
    const used = new Set(S.probe.kept.map((k) => k.name));
    let name = p.name || S.probe.name.trim(), n = S.probe.kept.length + 1;
    while (!name || used.has(name)) name = `${name && !p.name ? `${name} ` : "P"}${n++}`;
    S.probe.kept = [...S.probe.kept, { ...p, name, ...(p.node === undefined ? {} : { x_m: got.x_m, y_m: got.y_m }) }];
    S.probe.name = "";
    await loadProbes();
  }

  function pathSpec() {
    const p = S.path, spec = { kind: p.kind, quantity: p.quantity, axis: p.axis, reverse: p.reverse };
    if (p.kind === "boundaries") {
      if (!p.selection) throw new Error("Choose a boundary selection.");
      spec.selection = p.selection;
    } else {
      spec.points = parsePoints(p.points, S.lenUnit);
      if (spec.points.length < 2) throw new Error("A path needs two points, one x, y per line.");
      if (p.kind === "two_points") Object.assign(spec, { points: spec.points.slice(0, 2), snap: p.snap });
      spec.samples = Math.round(+p.samples);
    }
    if (p.side) spec.side = p.side;
    return spec;
  }
  const pathSteps = () => (S.path.times.trim()
    ? [...new Set(S.path.times.split(",").map((t) => t.trim()).filter(Boolean).map((t) => {
      if (!Number.isFinite(+t)) throw new Error(`"${t}" is not a time`);
      return nearestStep(steps(), +t * TIME[S.timeUnit]);
    }))]
    : [stepIndex()]);

  async function loadPath() {
    const token = start("paths");
    if (!info()) return;
    let body;
    try {
      body = { run_id: runId(), step: pathSteps(), spec: pathSpec() };
    } catch (e) {
      errors.paths = e.message;
      D.path = null;
      return render();
    }
    const got = await req("paths", token, "result/path", body);
    if (got === STALE) return;
    D.path = got;
    S.path.drawn = !!got;
    paintCanvas();
    render();
  }

  function historySpec() {
    const h = S.history, spec = { type: h.type };
    if (h.type === "node") {
      const nodes = h.nodes.split(/[\s,]+/).filter(Boolean).map(Number);
      if (!nodes.length || !nodes.every((n) => Number.isInteger(n) && n >= 0)) throw new Error("Give node numbers, separated by commas.");
      spec.nodes = nodes;
    } else if (h.type === "point" && h.x === "" && h.y === "" && h.points?.length) {
      const [x_m, y_m] = h.points[0];
      Object.assign(spec, { x_m, y_m, quantity: h.quantity });
    } else if (h.type === "point") {
      const [[x_m, y_m]] = parsePoints(`${h.x}, ${h.y}`, S.lenUnit);
      Object.assign(spec, { x_m, y_m, quantity: h.quantity });
    } else if (h.type === "selection_stat") Object.assign(spec, { selection: h.selection || info().selections[0]?.name || "", stat: h.stat });
    else if (h.type === "energy") { if (h.columns.length) spec.columns = h.columns; }
    else if (h.type === "stream") Object.assign(spec, { name: h.stream || info().streams[0]?.name || "", ...(h.columns.length ? { columns: h.columns } : {}) });
    else if (h.names.length) spec.names = h.names;
    return spec;
  }

  async function needMesh(section, token) {
    const id = runId();
    if (cache.meshRun === id && D.mesh) return true;
    const got = await req(section, token, "result/mesh", { run_id: id });
    if (got === STALE || !got) return false;
    D.mesh = got;
    cache.meshRun = id;
    return true;
  }
  const chosenNodes = () => S.history.nodes.split(/[\s,]+/).filter(Boolean).map(Number).filter((n) => Number.isInteger(n) && n >= 0);

  async function loadHistory() {
    const token = start("histories");
    if (!info()) return;
    let spec;
    try {
      spec = historySpec();
    } catch (e) {
      errors.histories = e.message;
      D.history = null;
      return render();
    }
    let got = await req("histories", token, "result/history", { run_id: runId(), spec });
    if (got === STALE) return;
    const h = S.history;
    if (got && h.type === "point" && h.x === "" && h.y === "" && h.points?.length > 1) {
      const series = [];
      for (const [i, [x_m, y_m]] of h.points.entries()) {
        const one = i ? await req("histories", token, "result/history", { run_id: runId(), spec: { ...spec, x_m, y_m } }) : got;
        if (one === STALE || !one) return;
        series.push(...one.series.map((q) => ({ ...q, name: `${q.name} (point ${i + 1})` })));
      }
      got = { ...got, series };
    }
    D.history = got;
    S.history.drawn = !!got;
    if (got && S.history.type === "node" && !(await needMesh("histories", token))) return render();
    paintCanvas();
    render();
  }

  /** Chosen temperatures and heat flows as one CSV (the values are the server's). */
  async function historyCsv() {
    const token = start("histories"), id = runId(), h = S.history;
    let specs;
    try {
      specs = [historySpec(), ...(h.csvFlows.length ? [{ type: "heat_flow", names: h.csvFlows }] : [])];
    } catch (e) {
      errors.histories = e.message;
      return render();
    }
    const series = [];
    for (const spec of specs) {
      const got = await req("histories", token, "result/history", { run_id: id, spec });
      if (got === STALE || !got) return render();
      const prefix = spec.type === "heat_flow" ? "heat " : spec.type === "node" || h.quantity === "temperature" ? "T " : "";
      series.push(...got.series.map((s) => ({ label: `${prefix}${s.name}`, x: got.times, y: s.values, x_unit: got.time_unit, y_unit: s.unit })));
    }
    const got = await req("histories", token, "export/chart_csv", { run_id: id, series, name: "history" });
    if (got === STALE) return;
    finishExport(got, id);
  }

  async function loadHeat() {
    const token = await loadGroup("heat", ["heat_flows", "contacts", "films", "energy"]);
    if (!token) return;
    D.energyHistory = null;
    if (steps().length > 1) {
      const got = await req("heat", token, "result/history", { run_id: runId(), spec: { type: "energy" } });
      if (got === STALE) return;
      D.energyHistory = got;
    }
    render();
  }

  async function loadChecks() {
    const token = start("checks");
    if (!info()) return;
    const got = await req("checks", token, "result/checks", { run_id: runId() });
    if (got === STALE) return;
    D.checks = got;
    render();
  }

  async function loadGroup(section, names, extra = {}) {
    const token = start(section);
    if (!info()) return false;
    for (const fn of names) {
      const got = await req(section, token, `result/${fn}`, { run_id: runId(), step: stepIndex(), ...extra });
      if (got === STALE) return false;
      D[fn] = got;
    }
    return token;
  }

  async function loadFlow() {
    const token = await loadGroup("flow", ["streams", "network"]);
    if (!token) return;
    const list = D.streams?.streams || [];
    const stream = list.find((s) => s.name === S.flow.stream)?.name ?? list.find((s) => s.mode === "in_plane")?.name ?? list[0]?.name;
    D.curves = null;
    if (stream) {
      S.flow.stream = stream;
      const got = await req("flow", token, "result/stream_curves", { run_id: runId(), step: stepIndex(), stream });
      if (got === STALE) return;
      D.curves = got;
    }
    render();
  }

  async function loadMesh() {
    const token = start("mesh"), id = runId();
    if (!info()) return;
    if (cache.meshRun !== id) {
      const got = await req("mesh", token, "result/mesh", { run_id: id });
      if (got === STALE) return;
      D.mesh = got;
      cache.meshRun = got ? id : null;
    }
    paintCanvas();
    render();
  }

  async function loadCompare() {
    const token = start("compare");
    D.compare = null;
    if (S.runIds.length !== 2 || !S.runIds.every((r) => infos.has(r))) return render();
    const got = await req("compare", token, "result/compare", {
      run_ids: [...S.runIds], quantity: S.contour.quantity, steps: [otherStep(0), otherStep(1)],
      probes: S.probe.kept.map((p) => ({ name: p.name, x_m: p.x_m, y_m: p.y_m })), ...(S.compare.loads.length ? { loads: [...S.compare.loads] } : {}),
    });
    if (got === STALE) return;
    D.compare = got;
    render();
  }

  /* 3G: the limits and named cases of the study. The server reads every case and judges it. */
  async function readCases() {
    const token = start("cases");
    const got = await req("cases", token, "cases", {});
    if (got === STALE) return false;
    D.cases = got;
    return true;
  }
  async function loadCases() {
    if (!(await readCases())) return;
    const token = start("part peaks");
    D.peaks = null;
    if (info()) {
      const got = await req("part peaks", token, "result/part_temperatures", { run_id: runId(), step: stepIndex() });
      if (got === STALE) return;
      D.peaks = got;
    }
    paintCanvas();
    render();
  }
  /** The engineer changes the limits or a case. This saves no revision and gives no permission. */
  async function changeCases(body) {
    const token = start("cases");
    const got = await req("cases", token, "plan", body);
    if (got === STALE) return false;
    if (!got) { render(); return false; }
    ctx.onPlan?.(got.plan);
    const before = D.cases?.range;
    await loadCases();
    if (S.contour.range === "cases" && JSON.stringify(before) !== JSON.stringify(D.cases?.range)) await loadField();
    return true;
  }
  const caseOf = (id) => D.cases?.cases.find((k) => k.id === id);
  /** Parts that the table shows: those with a limit, else every part of the saved model. */
  const caseParts = () => (D.cases?.limits.items.length ? D.cases.limits.items.map((i) => ({ part_id: i.part_id, name: i.part })) : D.cases?.parts || []);

  async function loadViews(body = { action: "list" }) {
    const token = start("views");
    const got = await req("views", token, "result/views", body);
    if (got === STALE) return;
    if (got) D.views = got.views || [];
    if (got) ctx.onViews?.(D.views);
    render();
  }

  function loadSection() {
    const s = S.section;
    if (s === "paths" && S.path.drawn) return loadPath();
    if (s === "histories" && S.history.drawn) return loadHistory();
    if (s === "heat") return loadHeat();
    if (s === "checks") return loadChecks();
    if (s === "histories" && S.history.type === "node" && chosenNodes().length) return needMesh("histories", start("histories")).then(() => { paintCanvas(); render(); });
    if (s === "flow") return loadFlow();
    if (s === "mesh") return loadMesh();
    if (s === "compare") return loadCompare();
    if (s === "cases") return loadCases();
    if (s === "export" && !D.ffmpeg) {
      const token = start("export");
      return req("export", token, "export/ffmpeg", {}).then((got) => { if (got !== STALE) { D.ffmpeg = got; render(); } });
    }
    return Promise.resolve();
  }

  async function reload() {
    render();
    await Promise.all([loadField(), loadProbes(), loadSection()]);
    render();
  }

  async function setRuns(ids) {
    stop();
    seq.all();
    S.runIds = [...new Set(ids.filter(Boolean))].slice(0, 2);
    if (S.view >= S.runIds.length) S.view = 0;
    ctx.onRuns?.([...S.runIds]);
    D = { views: D.views, ffmpeg: D.ffmpeg, cases: D.cases };
    errors = {};
    cache.meshRun = null;
    chartStore.clear();
    paintCanvas();
    render();
    if (!(await loadInfo())) return;
    if (S.step !== null && S.step >= steps().length) S.step = null;
    await reload();
  }

  async function setStep(i) {
    const n = steps().length;
    if (!n) return;
    S.step = Math.min(n - 1, Math.max(0, i));
    for (const k of ["contour", "probes", "heat", "flow", "compare", "paths", "checks", "part peaks"]) seq.next(k);
    await reload();
  }

  function stop() {
    playing = false;
    playToken += 1;
    clearTimeout(timer);
  }
  function play() {
    if (steps().length < 2) return;
    if (stepIndex() === steps().length - 1) S.step = 0;
    playing = true;
    const token = ++playToken;
    const tick = async () => {
      if (token !== playToken) return;
      const last = steps().length - 1;
      if (stepIndex() >= last && !S.loop) {
        stop();
        return render();
      }
      await setStep(stepIndex() >= last ? 0 : stepIndex() + 1);
      if (token === playToken) timer = setTimeout(tick, Math.min(10000, Math.max(10, +S.rate || 200)));
    };
    timer = setTimeout(tick, Math.min(10000, Math.max(10, +S.rate || 200)));
    render();
  }

  /* ---------------- canvas */

  /** The model's conditions belong on a result only when the run was solved from this model. */
  const conditionsReason = () => (runOf(runId())?.current === false ? "Conditions of the current model are not drawn over a historical run. Its own inputs are in that revision." : "");

  /** The line above the drawing; it always names the run whose values are drawn. */
  function title() {
    const run = runOf(runId()), i = info(), list = steps();
    if (!run || !i || S.hiddenView) return "";
    const quantity = S.section === "mesh" ? "Stored mesh" : (i.quantities.find((q) => q.id === S.contour.quantity) || QUANTITIES.find((q) => q.id === S.contour.quantity) || { label: "Result" }).label.replace(/ \[.*\]$/, "");
    return resultTitle({ quantity, run, role: S.runIds.length === 2 ? (S.view ? "Comparison" : "Baseline") : "", bounds_m: i.bounds_m, length: S.lenUnit,
      time: list.length > 1 && S.section !== "mesh" ? `t = ${fmt(list[stepIndex()].time_s / TIME[S.timeUnit])} ${S.timeUnit}` : "" });
  }

  function paintCanvas() {
    if (!canvas) return;
    ctx.onTitle?.(title());
    const c = S.contour, f = S.section === "mesh" || S.hiddenView ? null : D.field || null;
    const manual = c.range === "manual" && !D.range?.why?.startsWith("common");
    const bound = (v) => (v !== "" && Number.isFinite(+v) ? +v : undefined);
    canvas.setVisibility?.({ symbols: !!c.symbols && !conditionsReason(), hiddenParts: [...c.hidden] });
    canvas.setField(c.vectors && c.fill === false && S.section !== "mesh" ? null : f, {
      min: manual ? bound(c.min) : D.range?.min, max: manual ? bound(c.max) : D.range?.max,
      levels: Math.round(+c.levels) || 12, banded: c.banded, smooth: c.smooth, colormap: c.colormap, showMesh: c.mesh, extrema: c.extrema && S.section !== "cases",
    });
    const v = c.vectors && S.section !== "mesh" && !S.hiddenView ? D.vectors : null;
    canvas.setVectors(v ? { points: v.points, vectors: v.q, unit: v.unit, label: "Heat flux" } : null, { scale: +c.scale || 1 });
    const m = D.mesh;
    canvas.setMesh(S.section === "mesh" && m ? { nodes: m.nodes, outlines: m.outlines, highlight: worstElements(m, S.mesh.measure, +S.mesh.count) } : null);
    const line = S.section === "paths" && D.path && !S.hiddenView ? D.path : null;
    const nodes = S.section === "histories" && S.history.type === "node" && S.history.markers && !S.hiddenView && m ? chosenNodes().filter((n) => m.nodes[n]) : [];
    canvas.setOverlays(S.hiddenView ? {} : {
      paths: line ? [{ points: line.points, label: "A" }] : [],
      probes: S.probe.kept.map((p, i) => {
        const r = D.probes?.[i]?.probe === p ? D.probes[i].result : null;
        const at = r?.sides?.length === 1 ? r.sides[0].values[c.quantity] : null;
        const value = r?.node !== undefined && c.quantity === "temperature" ? r.temperature : at;
        return { x: p.x_m, y: p.y_m, label: p.name, ...(value?.value === null || value?.value === undefined ? {} : { value: value.value, unit: value.unit }) };
      }),
      markers: [
        ...(S.section === "cases" && f && c.quantity === "temperature" ? peakMarkers() : []),
        ...(line ? [{ at: line.points[line.points.length - 1], label: "B" }] : []),
        ...nodes.map((n) => ({ x: m.nodes[n][0], y: m.nodes[n][1], label: `node ${n}` })),
      ],
    });
  }

  /** The peak of each part of the table, at the place that the stored results name. */
  const peakMarkers = () => {
    const wanted = new Set(caseParts().map((p) => p.part_id));
    return (D.peaks?.parts || []).filter((p) => p.max && wanted.has(p.part_id)).map((p) => ({
      x: p.max.x_m, y: p.max.y_m, label: `${p.name}: ${fmt2(p.max.value)} ${raised(p.max.unit)}` }));
  };

  /* ---------------- markup by section */

  const quantityList = () => (info()?.quantities || QUANTITIES).map((q) => [q.id, q.unit ? `${q.label} [${raised(q.unit)}]` : q.label]);
  const lengthSelect = () => field("Length unit", select("lenUnit", Object.keys(LENGTH).map((u) => [u, u]), S.lenUnit, "wbe-length-unit"));
  /** A point outside the stored geometry has no value there; say whose geometry that is. */
  const outsideWords = (error) => {
    if (!/is outside the model/.test(error || "")) return error;
    const b = info()?.bounds_m, k = LENGTH[S.lenUnit];
    return `Outside the stored geometry of ${revName(runOf(runId())?.revision)}${b ? ` (${fmt(b[0] / k)} to ${fmt(b[2] / k)} × ${fmt(b[1] / k)} to ${fmt(b[3] / k)} ${S.lenUnit})` : ""}: no value, and the point is not moved.`;
  };
  const at = (x_m, y_m) => `(${fmt(x_m / LENGTH[S.lenUnit])}, ${fmt(y_m / LENGTH[S.lenUnit])}) ${S.lenUnit}`;

  function runsHtml() {
    const all = runs(), names = runLabels(all), list = all.map((r) => [r.run_id, names.get(r.run_id)]);
    const two = S.runIds.length === 2;
    return `${field(two ? "Baseline" : "Run", select("run.0", [["", "choose a run"], ...list], S.runIds[0] ?? "", "wbe-run-baseline"))}
${field("Comparison", select("run.1", [["", "none"], ...list.filter(([v]) => v !== S.runIds[0])], S.runIds[1] ?? "", "wbe-run-comparison"))}
${two ? `<div class="wbe-row">${button("swap", "Swap")}${field("Shown on canvas", select("view", [[0, "baseline"], [1, "comparison"]], S.view, "wbe-view-run"))}</div>` : ""}
${S.runIds.map((id, i) => `<p class="wbe-run${runUsable(runOf(id)) ? "" : " bad"}" data-testid="wbe-run-facts-${i}">${two ? `<b>${i ? "Comparison" : "Baseline"}:</b> ` : ""}${esc(runWording(runOf(id)))}</p>`).join("")}
${S.runIds.length ? `<details class="wbe-ids"${S.idsOpen ? " open" : ""}><summary data-act="ids-toggle" data-testid="wbe-run-ids">Run details</summary>${S.runIds.map((id) => `<p class="wbe-note">${esc(labelOf(id))}: ${esc(id)}</p>`).join("")}</details>` : ""}
${ctx.assistantAllowed ? note(ctx.assistantAllowed() ? "The assistant may read results." : "The assistant has not been given these results.") : ""}
${errors.run ? `<p class="wbe-error" role="alert" data-testid="wbe-run-error">${esc(errors.run)}</p>` : ""}`;
  }

  function playHtml() {
    if (steps().length < 2) return "";
    return `<div class="wbe-row">${button("prev", "Previous")}${button("play", playing ? "Pause" : "Play")}${button("next", "Next")}
${check("loop", "Loop", S.loop)}</div><div class="wbe-row">${field("Frame interval [ms]", input("rate", S.rate, { type: "number", extra: 'min="10" max="10000" step="10"' }))}
${field("Time unit", select("timeUnit", Object.keys(TIME).map((u) => [u, u]), S.timeUnit, "wbe-time-unit"))}</div>`;
  }

  function stepHtml() {
    const list = steps();
    if (list.length < 2) return "";
    const i = stepIndex();
    return `${field("Step", select("step", list.map((_, k) => [k, stepLabel(list, k, S.timeUnit)]), i))}
<input type="range" min="0" max="${list.length - 1}" value="${i}" data-k="step" data-testid="wbe-step-slider" aria-label="Step" aria-valuetext="${esc(stepLabel(list, i, S.timeUnit))}">
${field(`Go to time [${S.timeUnit}] (nearest stored step)`, input("gotoTime", fmt(list[i].time_s / TIME[S.timeUnit]), { id: "wbe-time" }))}`;
  }

  const tabsHtml = () => `<div class="wbe-tabbar" role="tablist" aria-label="Result sections">${SECTIONS.map(([id, label]) => `<button type="button" role="tab" aria-selected="${S.section === id}" tabindex="${S.section === id ? 0 : -1}" data-act="section" data-arg="${id}" data-testid="wbe-section-${id}">${label}</button>`).join("")}</div>`;

  const bodies = {
    contour() {
      const c = S.contour, parts = info()?.parts || [], common = S.runIds.length === 2 && c.common, why = conditionsReason();
      return `<fieldset class="wbe-look" role="radiogroup" aria-label="Color display"><legend>Color display</legend><div class="wbe-choices">${radio("contour.look", "banded", "Banded", c.banded, "wbe-contour-banded")}${radio("contour.look", "continuous", "Continuous", !c.banded, "wbe-contour-continuous")}</div>
${note(c.banded ? "One color per level. The values are the same in both displays." : "A gradual scale; Levels sets only the marks beside it. The values are the same in both displays.")}</fieldset>
${field("Quantity", select("contour.quantity", quantityList(), c.quantity, "wbe-quantity"))}
${c.quantity === "temperature" ? "" : field("Values", select("contour.averaging", [["nodal", "smooth nodal"], ["element", "per element"]], c.averaging, "wbe-averaging"))}
${c.quantity !== "temperature" && c.averaging === "element" ? note("Each element shows its own values, so colors can jump at element edges.") : ""}
${c.smooth ? "" : note("Smooth interpolation is off: each triangle has the one color of its mean value, and no level lines are drawn.")}
${S.runIds.length === 2 ? check("contour.common", "Common color scale for both runs", c.common) : ""}
${common ? "" : field("Color range", select("contour.range", [["step", "auto, this step"], ["all", "auto, all steps"], ["cases", "common to the design cases"], ["manual", "manual"]], c.range, "wbe-range"))}
${!common && c.range === "manual" ? `<div class="wbe-row">${field(`Minimum [${D.field?.unit || ""}]`, input("contour.min", c.min))}${field(`Maximum [${D.field?.unit || ""}]`, input("contour.max", c.max))}</div>` : ""}
<div class="wbe-row">${field("Levels (1 to 256)", input("contour.levels", c.levels, { type: "number", extra: 'min="1" max="256"' }))}${field("Colormap", select("contour.colormap", ["viridis", "cividis", "inferno", "heat", "gray"].map((m) => [m, m]), c.colormap, "wbe-colormap"))}</div>
<div class="wbe-checks">${check("contour.smooth", "Smooth interpolation", c.smooth)}${check("contour.extrema", "Min and max markers", c.extrema)}${check("contour.mesh", "Mesh overlay", c.mesh)}${check("contour.vectors", "Heat-flux vectors", c.vectors)}
<label class="wbe-check"><input type="checkbox" data-k="contour.symbols" data-testid="wbe-contour-symbols"${c.symbols && !why ? " checked" : ""}${why ? ' disabled aria-describedby="wbe-symbols-why"' : ""}> Condition symbols</label></div>
${why ? `<p class="wbe-note" id="wbe-symbols-why" data-testid="wbe-symbols-why">${esc(why)}</p>` : ""}
${c.vectors ? `${check("contour.fill", "Color field under the arrows", c.fill !== false)}<div class="wbe-row">${field("Arrow scale", input("contour.scale", c.scale, { type: "number", extra: 'min="0.1" max="10" step="0.1"' }))}${field("Arrows across (about)", input("contour.density", c.density, { type: "number", extra: 'min="1" max="200"' }))}</div>` : ""}
${c.vectors && D.vectors?.simplified ? note(D.vectors.reason) : ""}
${parts.length > 1 ? `<fieldset><legend>Parts shown</legend>${parts.map((p) => check("contour.hidden", p.name, !c.hidden.includes(p.address), { list: p.address, id: `wbe-part-${p.address}` })).join("")}</fieldset>` : ""}`;
    },
    cases() {
      const d = D.cases, k = S.cases, run = runOf(runId());
      if (!d) return note("Reading the design cases.");
      const unit = k.unit || d.limits.items[0]?.unit || (units().temperature === "K" ? "K" : "degC"), basis = k.basis || d.limits.items[0]?.basis || "";
      const typed = (p) => k[`L${p.part_id}`] ?? d.limits.items.find((i) => i.part_id === p.part_id)?.limit ?? "";
      const mine = d.cases.find((r) => r.run_id === runId());
      const items = d.cases.map((r) => `<div class="wbe-row wbe-item"><span>${esc(r.name)} <small>${esc(revName(r.revision))}</small></span>${r.reference ? button("case-compare", "Compare", { id: `wbe-case-compare-${r.name}`, arg: r.id }) : ""}${button("case-remove", "Remove", { id: `wbe-case-remove-${r.name}`, arg: r.id })}</div>`).join("");
      return `${note("Name verified runs as design cases and compare their parts with your limits. This changes the study plan only: no revision is saved, nothing is solved and the assistant gets no access.")}
<details class="wbe-options"${d.limits.items.length && !S.limitsOpen ? "" : " open"}><summary data-act="options-toggle" data-arg="limits" data-testid="wbe-options-limits">Highest temperature allowed${d.limits.version ? `, version ${esc(d.limits.version)}` : ""}</summary>
<div class="wbe-row">${field("Unit of the limits", select("cases.unit", [["degC", "°C"], ["K", "K"], ["degF", "°F"]], unit, "wbe-limit-unit"))}</div>
${d.parts.map((p) => field(`${p.name} [${unit === "K" ? "K" : unit === "degF" ? "°F" : "°C"}]`, `<input type="text" inputmode="decimal" data-k="cases.L${esc(p.part_id)}" data-testid="wbe-limit-${esc(p.name)}" value="${esc(typed(p))}" placeholder="no limit">`)).join("")}
${field("Source of the limit", input("cases.basis", basis, { id: "wbe-limit-basis", extra: 'maxlength="300"' }))}
<div class="wbe-row">${button("limits-keep", "Keep limits", { cls: "p" })}</div></details>
<fieldset><legend>Name the shown run</legend>${mine ? note(`${labelOf(runId())} is the case “${mine.name}”.`) : run ? `${note(`Shown: ${labelOf(runId())}.`)}${field("Name", input("cases.name", k.name, { id: "wbe-case-name", extra: 'maxlength="60"' }))}${field("Compare with", select("cases.reference", [["", "nothing (a starting design)"], ...d.cases.map((r) => [r.id, r.name])], k.reference, "wbe-case-reference"))}<div class="wbe-row">${button("case-add", "Name this case", { cls: "p" })}</div>` : note("Choose a run first.")}</fieldset>
${items ? `<fieldset><legend>Design cases</legend>${items}</fieldset>` : ""}
<fieldset><legend>Files</legend><div class="wbe-row">${button("cases-export", "Summary", { id: "wbe-cases-summary", arg: "markdown", off: !d.cases.length })}${button("cases-export", "Case file", { id: "wbe-cases-file", arg: "json", off: !d.cases.length })}</div>${d.cases.length || d.limits.items.length ? "" : `<label class="wbe-field"><span>Load a case file into this copy</span><input type="file" accept=".json" data-k="casesFile" data-testid="wbe-cases-load"></label>`}${note("A portable study leaves limits and cases here. The case file carries them to a copy; the values are read again there.")}</fieldset>`;
    },
    probes() {
      const p = S.probe;
      return `${lengthSelect()}<div class="wbe-row">${field(`x [${S.lenUnit}]`, input("probe.x", p.x))}${field(`y [${S.lenUnit}]`, input("probe.y", p.y))}</div>
${field("Name (optional)", input("probe.name", p.name))}
<div class="wbe-row">${button("probe-add", "Probe point", { cls: "p" })}${button("probe-pick", "Click points on canvas")}</div>
<p class="wbe-note" data-testid="wbe-probe-target">${runOf(runId()) ? `A probe reads the stored results of <b>${revName(runOf(runId()).revision)} · ${runOf(runId()).current ? "Current" : "Historical"}</b>, the run on the canvas.` : "Choose a run first."} Each click adds one. Esc stops.</p>
<div class="wbe-row">${field("Node number", input("probe.node", p.node, { type: "number", extra: 'min="0"' }))}${button("probe-node", "Probe node")}</div>
${p.kept.map((k) => `<div class="wbe-row wbe-item"><span>${esc(k.name)} ${esc(at(k.x_m, k.y_m))}${k.node === undefined ? "" : esc(` node ${k.node}`)}</span>${button("probe-remove", "Remove", { id: `wbe-probe-remove-${k.name}`, arg: k.name })}</div>`).join("")}
${note("Named probes follow the step. Outside the model nothing is extrapolated.")}`;
    },
    paths() {
      const p = S.path, i = info(), lines = (i?.selections || []).filter((s) => s.dim === 1);
      return `${field("Path", select("path.kind", [["two_points", "two points"], ["points", "polyline"], ["boundaries", "along a boundary selection"]], p.kind, "wbe-path-kind"))}
${p.kind === "boundaries" ? field("Boundary selection", select("path.selection", [["", "choose"], ...lines.map((s) => [s.name, s.name])], p.selection, "wbe-path-selection"))
    : `${lengthSelect()}${field(`Points, one "x, y" per line [${S.lenUnit}]`, `<textarea rows="3" data-k="path.points" data-testid="wbe-path-points">${esc(p.points)}</textarea>`)}
<div class="wbe-row">${button("path-pick", "Pick points")}${button("path-clear", "Clear")}${field("Samples", input("path.samples", p.samples, { type: "number", extra: 'min="2" max="5000"' }))}</div>
${p.kind === "two_points" ? check("path.snap", "Snap ends to nodes", p.snap) : ""}`}
${field("Quantity", select("path.quantity", quantityList(), p.quantity, "wbe-path-quantity"))}
<div class="wbe-row">${field("Horizontal axis", select("path.axis", [["distance", "distance"], ["x", i?.axisymmetric ? "r" : "x"], ["y", i?.axisymmetric ? "z" : "y"]], p.axis, "wbe-path-axis"))}
${field("Side", select("path.side", [["", "first part"], ...(i?.parts || []).map((q) => [q.address, q.name])], p.side, "wbe-path-side"))}</div>
${field(`Times to overlay [${S.timeUnit}], comma separated; empty = shown step`, input("path.times", p.times))}
${check("path.reverse", "Reverse direction", p.reverse)}<div class="wbe-row">${button("path-plot", "Plot path", { cls: "p" })}</div>`;
    },
    histories() {
      const h = S.history, i = info();
      const names = h.type === "heat_flow" ? i?.heat_flows : h.type === "contact" ? i?.contacts.map((c) => c.name) : h.type === "h_mean" ? i?.term_results.filter((t) => t.startsWith("h_mean:")).map((t) => t.slice(7)) : null;
      let more = "";
      if (h.type === "node") {
        more = `<div class="wbe-row">${button("node-pick", "Pick nodes on canvas")}${check("history.markers", "Show markers", h.markers)}</div>
${field("Node numbers", input("history.nodes", h.nodes))}
${chosenNodes().map((n) => `<div class="wbe-row wbe-item"><span>node ${n}${D.mesh?.nodes[n] ? esc(` ${at(...D.mesh.nodes[n])}`) : ""}</span>${button("node-remove", "Remove", { id: `wbe-node-remove-${n}`, arg: n })}</div>`).join("")}`;
      }
      else if (h.type === "point") more = `${lengthSelect()}<div class="wbe-row">${field(`x [${S.lenUnit}]`, input("history.x", h.x))}${field(`y [${S.lenUnit}]`, input("history.y", h.y))}</div>${field("Quantity", select("history.quantity", quantityList(), h.quantity, "wbe-history-quantity"))}`;
      else if (h.type === "selection_stat") more = `${field("Selection", select("history.selection", (i?.selections || []).map((s) => [s.name, s.name]), h.selection, "wbe-history-selection"))}${field("Statistic (nodes)", select("history.stat", ["min", "max", "mean"].map((s) => [s, s]), h.stat, "wbe-history-stat"))}`;
      else if (h.type === "energy") more = `${multi("history.columns", ENERGY, h.columns)}${note("None checked means every term.")}`;
      else if (h.type === "stream") more = `${field("Stream", select("history.stream", (i?.streams || []).map((s) => [s.name, s.name]), h.stream, "wbe-history-stream"))}${multi("history.columns", STREAM, h.columns)}${note("None checked means outlet temperature and heat.")}`;
      else more = names?.length ? `${multi("history.names", names, h.names)}${note("None checked means all.")}` : note("This run stores none.");
      const csv = ["node", "point"].includes(h.type) ? `<details class="wbe-options"${S.csvOpen ? " open" : ""}><summary data-act="csv-toggle" data-testid="wbe-history-options">Options: CSV with heat flows</summary>${multi("history.csvFlows", i?.heat_flows || [], h.csvFlows)}${button("history-csv", "Temperatures and heat flows CSV")}</details>` : "";
      return `${field("History of", select("history.type", HISTORY_TYPES, h.type, "wbe-history-type"))}${more}<div class="wbe-row">${button("history-plot", "Plot history", { cls: "p" })}</div>${i && i.steps.length < 2 ? note("A steady run has one step, so a table is shown.") : ""}${csv}`;
    },
    heat: () => note("Reactions and boundary heat flows, contact transfer with both side temperatures, convection films and the energy balance of the shown step are listed below."),
    flow: () => (D.streams?.streams?.length ? field("Stream curve", select("flow.stream", D.streams.streams.map((s) => [s.name, s.name]), S.flow.stream, "wbe-flow-stream")) : note("Streams and the flow network of the shown step are listed below. This run has no stream results.")),
    checks: () => note("The run's own checks and, where a textbook case applies, the expected values."),
    convergence: () => note("Iterations and time steps as stored. Residual histories are not stored in the results."),
    mesh: () => `${field("Quality measure", select("mesh.measure", MEASURES.map((m) => [m[0], m[1]]), S.mesh.measure, "wbe-mesh-measure"))}
${field("Worst elements highlighted", input("mesh.count", S.mesh.count, { type: "number", extra: 'min="1" max="50"' }))}${note("Measured shapes only; no pass or fail limit is applied, and shape does not show solution accuracy.")}`,
    compare() {
      if (S.runIds.length !== 2) return note("Choose a baseline and a comparison run above.");
      const b = infos.get(S.runIds[1]), loads = info()?.heat_flows || [];
      return `${field("Quantity", select("contour.quantity", quantityList(), S.contour.quantity, "wbe-compare-quantity"))}
${b ? field("Comparison step", select("stepB", [["", "match the time"], ...b.steps.map((_, k) => [k, stepLabel(b.steps, k, S.timeUnit)])], S.stepB, "wbe-compare-step")) : ""}
<fieldset><legend>Heat flows to compare</legend>${multi("compare.loads", loads, S.compare.loads)}</fieldset>
${note(`None checked means all. Named probes are compared too. ${changeText(S.runIds)}`)}`;
    },
    export() {
      const e = S.export, list = [...chartStore.keys()];
      const fieldsList = quantityList(), chosen = e.fields ?? [S.contour.quantity];
      const options = (name, body) => `<details class="wbe-options"${S[`${name}Open`] ? " open" : ""}><summary data-act="options-toggle" data-arg="${name}" data-testid="wbe-options-${name}">Options</summary>${body}</details>`;
      return `<fieldset><legend>Data</legend>${field("Steps", select("export.steps", [["current", "shown step"], ["all", "all steps"], ["selected", "listed steps"]], e.steps, "wbe-export-steps"))}
${e.steps === "selected" ? field("Step numbers, e.g. 0, 3, 5-8", input("export.list", e.list)) : ""}
<div class="wbe-row">${button("export", "Nodal CSV", { id: "wbe-export-nodal-csv", arg: "nodal_csv" })}${button("export", "VTU for ParaView", { id: "wbe-export-vtu", arg: "vtu" })}</div>
${note("Values in these files are in SI units.")}
${options("data", field("VTU file name (optional)", input("export.vtuName", e.vtuName)))}</fieldset>
<fieldset><legend>Images</legend><div class="wbe-row">${button("export", "Contour image", { id: "wbe-export-contour", arg: "contour_image" })}${button("export", "Arrow image", { id: "wbe-export-vectors", arg: "vector_image" })}${button("view-image", "Picture of this view")}</div>
${options("image", `<div class="wbe-row">${field("Image format", select("export.image", [["png", "PNG"], ["svg", "SVG"]], e.image, "wbe-export-image-format"))}${field("dpi", input("export.dpi", e.dpi, { type: "number", extra: 'min="50" max="600"' }))}</div>
<div class="wbe-row">${field("Width [in]", input("export.width", e.width))}${field("Height [in]", input("export.height", e.height))}</div>
<div class="wbe-row">${field("Arrows across", input("contour.density", S.contour.density, { id: "wbe-export-density", type: "number", extra: 'min="1" max="200"' }))}${field("Arrow scale (empty = automatic)", input("export.vectorScale", e.vectorScale))}</div>`)}
${note("Quantity, levels, limits, banding, markers and mesh follow the Contour tab. The picture of this view is always a PNG.")}
<p class="wbe-note" data-testid="wbe-export-style">Contour image and animation: ${esc(colorWords(S.contour))}, viridis colors.${exportDiffers(S.contour).map((t) => ` ${esc(t)}`).join("")}</p></fieldset>
${steps().length > 1 ? `<fieldset><legend>Animation</legend><div class="wbe-row">${field("Format", select("export.animation", [["gif", "GIF"], ["mp4", "MP4"]], e.animation, "wbe-export-animation-format"))}${field("Steps", select("export.animSteps", [["all", "all steps"], ["selected", "listed steps"]], e.animSteps, "wbe-export-animation-steps"))}</div>
${e.animSteps === "selected" ? field("Step numbers, e.g. 0, 3, 5-8", input("export.animList", e.animList)) : ""}
${D.ffmpeg && !D.ffmpeg.available ? `<p class="wbe-note" data-testid="wbe-export-ffmpeg">${esc(D.ffmpeg.message)}</p>` : ""}
${e.animation === "mp4" ? `<p class="wbe-note" data-testid="wbe-export-mp4size">${esc(mp4Size(e))}</p>` : ""}
${button("export", "Animate the quantity", { id: "wbe-export-animation", arg: "animation", off: e.animation === "mp4" && D.ffmpeg?.available === false })}
${options("animation", `<div class="wbe-row">${field("Frames per second", input("export.fps", e.fps, { type: "number", extra: 'min="0.5" max="60" step="0.5"' }))}${field("dpi", input("export.animDpi", e.animDpi, { id: "wbe-export-animation-dpi", type: "number", extra: 'min="50" max="600"' }))}</div>`)}
${note("One color range for all frames.")}</fieldset>` : ""}
<fieldset><legend>Charts</legend>${list.length ? `${field("Chart", select("export.chart", list.map((n) => [n, n]), e.chart, "wbe-export-chart"))}<div class="wbe-row">${button("export", "Chart image", { id: "wbe-export-chart-image", arg: "chart_image" })}${button("export", "Chart CSV", { id: "wbe-export-chart-csv", arg: "chart_csv" })}</div>` : note("Plot a path, history or other chart first.")}</fieldset>
<fieldset><legend>HTML report of the shown step</legend>${button("export", "HTML report", { id: "wbe-export-report", arg: "report_html" })}
${options("report", `<p class="wbe-note">Contour figures in the report:</p>${fieldsList.map(([v, l]) => check("export.fields", l, chosen.includes(v), { list: v, id: `wbe-export-field-${v}` })).join("")}`)}</fieldset>
<fieldset><legend>Text summary</legend>${field("Step", select("summaryStep", [["", "shown step"], ...steps().map((_, k) => [k, stepLabel(steps(), k, S.timeUnit)])], S.summaryStep ?? "", "wbe-summary-step"))}${button("summary", "Show summary")}</fieldset>`;
    },
  };

  const kindName = (kind) => (SECTIONS.find(([id]) => id === kind) || [kind, kind])[1].toLowerCase();
  function viewsHtml() {
    const row = (v) => {
      if (S.renaming === v.name) {
        return `<div class="wbe-row wbe-item">${field("New name", input("renameTo", S.renameTo, { id: "wbe-view-new-name" }))}${button("view-rename-ok", "Rename", { arg: v.name })}${button("view-rename-cancel", "Cancel")}</div>`;
      }
      const hidden = v.settings?.visible === false, open = S.openView === v.name && !hidden;
      return `<div class="wbe-row wbe-item" data-testid="wbe-view-row-${esc(v.name)}"><span>${esc(v.name)} <small>${esc(kindName(v.kind))} · ${esc((v.settings?.run_ids || []).map(labelOf).join(", ") || "current run")}${hidden ? " · hidden" : open ? " · shown" : ""}</small></span>
${button("view-open", "Show", { id: `wbe-view-open-${v.name}`, arg: v.name })}${button("view-hide", "Hide", { id: `wbe-view-hide-${v.name}`, arg: v.name, off: hidden })}${button("view-rename", "Rename", { id: `wbe-view-rename-${v.name}`, arg: v.name })}${button("view-duplicate", "Duplicate", { id: `wbe-view-duplicate-${v.name}`, arg: v.name })}${button("view-delete", "Delete", { id: `wbe-view-delete-${v.name}`, arg: v.name })}</div>`;
    };
    return `<details${S.viewsOpen ? " open" : ""}><summary data-act="views-toggle" data-testid="wbe-views">Named plots (${(D.views || []).length})</summary>
<div class="wbe-row">${field("Name", input("viewName", S.viewName, { id: "wbe-view-name" }))}${button("view-save", "Save plot")}</div>
${(D.views || []).map(row).join("")}
${errors.views ? `<p class="wbe-error" role="alert" data-testid="wbe-views-error">${esc(errors.views)}</p>` : ""}</details>`;
  }

  /* ---------------- lower panel: tables and charts */

  const chart = (name, spec) => {
    charts.push({ name, spec: { id: name.replace(/\W+/g, "-"), ...spec } });
    chartStore.set(name, spec);
    return `<div data-wbe-chart="${charts.length - 1}" data-testid="wbe-chart-${esc(name.replace(/\W+/g, "-"))}"></div>`;
  };

  const historyCharts = (h, prefix, title) => {
    const byUnit = new Map();
    for (const s of h.series) byUnit.set(s.unit, [...(byUnit.get(s.unit) || []), s]);
    return [...byUnit].map(([unit, list]) => chart(byUnit.size > 1 ? `${prefix} ${unit === "-" ? "relative" : unit}` : prefix, {
      title: byUnit.size > 1 && unit === "-" ? `${title} (relative)` : title, x_label: `Time [${h.time_unit}]`,
      y_label: list.length === 1 ? `${list[0].name} [${unit}]` : `Value [${unit}]`,
      series: list.map((s) => ({ label: s.name, x: h.times, y: s.values, x_unit: h.time_unit, y_unit: unit })),
      markers: steps()[stepIndex()] && h.times.length > 1 ? [{ x: h.times[stepIndex()], label: "shown" }] : [],
    })).join("");
  };

  const outputs = {
    checks() {
      const c = D.checks;
      if (!c) return "";
      const words = (v) => String(v ?? "—").replace(/_/g, " ");
      const value = (f) => (f.observed && typeof f.observed === "object"
        ? `computed ${fmt(f.observed.value)}, expected ${fmt(f.observed.reference)}, difference ${fmt(f.observed.difference)}`
        : typeof f.observed === "number" ? fmt(f.observed) : words(f.observed));
      const rows = (list) => list.map((f) => [words(f.test), words(f.status), `${value(f)}${f.unit && f.unit !== "1" ? ` ${f.unit}` : ""}`, f.criterion, f.implication || ""]);
      const head = ["Check", "Result", "Observed", "Passes when", "Consequence"];
      return `<h4>Run checks</h4>${table("checks", head, rows(c.findings))}
<h4>Textbook reference</h4>${c.references.length ? c.references.map((r) => `${note(r.method === "series_slabs" ? "Slabs in series (one-dimensional conduction)." : "Counterflow heat exchanger (effectiveness-NTU).")}${table(`reference-${r.method}`, head, rows(r.findings))}`).join("") : note("No textbook case applies to this model.")}`;
    },
    contour() {
      const f = D.field;
      if (!f) return "";
      const r = D.range;
      return `<p data-testid="wbe-field-facts">${esc(raised(f.label))} · ${esc(stepLabel(steps(), f.step, S.timeUnit))} · min ${esc(shown({ value: f.min, unit: f.unit }))}${f.min_at ? ` at ${esc(at(...f.min_at))}` : ""} · max ${esc(shown({ value: f.max, unit: f.unit }))}${f.max_at ? ` at ${esc(at(...f.max_at))}` : ""}</p>
${r ? note(`Color scale ${fmt(r.min)} to ${fmt(r.max)} ${f.unit}, ${r.why}.`) : ""}`;
    },
    probes() {
      const rows = [];
      for (const { probe, result, error } of D.probes || []) {
        if (!result) {
          rows.push([probe.name, at(probe.x_m, probe.y_m), "—", "—", outsideWords(error) || "no value"]);
          continue;
        }
        const where = at(result.x_m, result.y_m);
        if (result.temperature) rows.push([probe.name, where, `node ${result.node}`, "temperature", shown(result.temperature)]);
        for (const side of result.sides) {
          for (const [q, v] of Object.entries(side.values)) rows.push([probe.name, where, side.part_name, q.replace(/_/g, " "), `${shown(v)}${v.element_range ? ` (elements ${fmt(v.element_range[0])} to ${fmt(v.element_range[1])})` : ""}`]);
        }
      }
      const read = `Read from ${labelOf(runId())} · ${runOf(runId())?.current ? "Current" : "Historical"} · ${stepLabel(steps(), stepIndex(), S.timeUnit)}`;
      const interfaces = (D.probes || []).filter((o) => o.result?.interface).map((o) => o.probe.name);
      return rows.length ? `<p class="wbe-note" data-testid="wbe-probe-source">${esc(read)}</p>${interfaces.length ? note(`${interfaces.join(", ")}: on an interface; each side is listed with its part.`) : ""}${table("probes", ["Probe", "Location", "Part", "Quantity", "Value"], rows)}` : note("No probes yet.");
    },
    paths() {
      const p = D.path;
      if (!p) return "";
      const many = p.series.length > 1;
      const spec = {
        title: p.label, x_label: `${p.axis_label} [${p.axis_unit}]`, y_label: p.label,
        series: p.series.map((s) => ({ label: many ? `t = ${fmt(s.time.value)} ${s.time.unit}` : p.label, x: p.x, y: s.values, x_unit: p.axis_unit, y_unit: p.unit })),
        markers: p.interface_points.map((q) => ({ x: p.x[q.index], label: "interface" })),
      };
      const jumps = p.interface_points.flatMap((q) => q.sides.map((s) => [at(q.x_m, q.y_m), stepLabel(steps(), s.step, S.timeUnit), s.part_name, shown({ value: s.value, unit: p.unit })]));
      return `${chart("path", spec)}${p.gaps.length ? note("Breaks in the curve are samples outside the model; nothing is extrapolated.") : ""}
${jumps.length ? `<h4>Interface values on both sides</h4>${table("interfaces", ["Point", "Step", "Part", "Value"], jumps)}` : ""}`;
    },
    histories() {
      const h = D.history;
      if (!h) return "";
      if (h.times.length < 2) return table("history", ["Item", "Value"], h.series.map((s) => [s.name, shown({ value: s.values[0], unit: s.unit })]));
      return historyCharts(h, "history", `${(HISTORY_TYPES.find((t) => t[0] === h.type) || [h.type, h.type])[1]} history`);
    },
    cases() {
      const d = D.cases, parts = caseParts();
      if (!d) return "";
      const r = d.range, mine = d.cases.find((k) => k.run_id === runId());
      const shownScale = D.range?.why?.startsWith("common to") && r ? `Colors: one scale for ${r.cases} cases, ${fmt2(r.min)} to ${fmt2(r.max)} ${raised(r.unit)}.` : "Colors: the scale of this run only.";
      const meshes = d.cases.filter((k) => k.mesh_check), older = d.earlier_verdicts;
      const peaks = (D.peaks?.parts || []).map((p) => [p.name, p.max ? `${fmt2(p.max.value)} ${raised(p.max.unit)}` : "not available", p.max ? `${at(p.max.x_m, p.max.y_m)}${p.max.equal_nodes > 1 ? `, one of ${p.max.equal_nodes} equal places` : ""}` : p.reason || "", p.min ? `${fmt2(p.min.value)} ${raised(p.min.unit)}` : ""]);
      return `<h4>Design cases${d.limits.version ? `, limits version ${esc(d.limits.version)}` : ""}</h4>${d.cases.length ? `${casesTable(d, parts, runId())}<p class="wbe-note" data-testid="wbe-cases-note">${d.limits.items.length ? `Limits: ${esc(d.limits.items.map((i) => `${i.part} ≤ ${i.limit} ${i.unit === "K" ? "K" : i.unit === "degF" ? "°F" : "°C"}`).join("; "))}. Margin = limit minus peak, within or over the limit. It compares numbers of the model; it does not confirm the design.` : "No limit is set, so no case is judged."} ${esc(shownScale)}</p>${d.same.length ? note(`The same in all cases: ${d.same.map((i) => `${i.name} ${raised(i.text)}`).join("; ")}.`) : ""}` : note("No design case yet. Name the shown run in the panel at the right.")}
${mine && !mine.reason ? `${mine.reference ? `<p data-testid="wbe-case-changes"><b>${esc(mine.name)} against ${esc(mine.reference.name)}:</b> ${esc(mine.input_differences.map(raised).join("; ") || "no input differs")}.${mine.changes.filter((c) => parts.some((p) => p.part_id === c.part_id)).map((c) => ` ${esc(c.name)} ${c.delta === null ? `no change given (${esc(c.reason)})` : `${esc(signed(c.si_K.difference))} K`}.`).join("")}</p>` : ""}` : ""}
${meshes.length ? `<h4>Mesh sensitivity</h4><ul class="sx-plain" data-testid="wbe-cases-mesh">${meshes.map((m) => `<li><button type="button" class="link" data-act="case-show" data-arg="${esc(m.id)}" data-testid="wbe-case-${esc(m.name)}">${esc(m.name)}</button> (${esc(revName(m.revision))}) against ${esc(m.reference.name)}: ${esc(m.refinement || "not available")}.</li>`).join("")}</ul>${note("A change under refinement shows sensitivity. It is not an error bound.")}` : ""}
${peaks.length ? `<h4>Parts of ${esc(labelOf(runId()))}</h4>${table("parts", ["Part", "Highest", "Place", "Lowest"], peaks)}${historyLink()}` : ""}
${older.length ? `<details data-testid="wbe-cases-older"><summary>${older.length} verdict${older.length === 1 ? "" : "s"} under earlier limits</summary>${table("older", ["Case", "Limits", "Verdicts"], older.map((o) => [`${o.case.name} (${revName(o.case.revision)})`, `version ${o.limits_version}`, o.parts.map((p) => `${p.part} ≤ ${p.limit} ${p.unit === "K" ? "K" : p.unit === "degF" ? "°F" : "°C"}: ${p.state}${p.margin_K === null ? "" : `, ${signed(p.margin_K)} K`}`).join("; ")]))}</details>` : ""}`;
    },
    heat() {
      const { heat_flows: q, contacts: c, films: f, energy: e } = D;
      let out = q ? `<p data-testid="wbe-heat-step">${esc(stepLabel(steps(), q.step, S.timeUnit))}</p>` : "";
      if (q) out += `<h4>Reactions and heat flows</h4>${note(`Sign convention: ${q.convention}.`)}${table("heat-flows", ["Condition or load", "Heat"], q.flows.map((x) => [x.name, shown(x)]))}${lastStep() && S.runIds.length === 1 ? keepRow(q.flows) : ""}${historyLink()}`;
      if (c) {
        out += `<h4>Contacts</h4>${c.contacts.length ? table("contacts", ["Contact", "Transferred heat", "Sign", "Side", "Mean T", "Min T", "Max T", "Note"],
          c.contacts.flatMap((x) => (x.sides.length ? x.sides : [null]).map((s) => [x.name, shown(x.heat), x.convention, s?.part_name ?? "—", shown(s?.mean), shown(s?.min), shown(s?.max), x.reason || ""]))) : note("No contacts in this run.")}`;
      }
      if (f) out += `<h4>Films</h4>${f.films.length ? table("films", ["Name", "Type", "h", "Wall T", "Fluid T", "Heat", "Note"], f.films.map((x) => [x.name, x.type, shown(x.h), shown(x.wall_temperature), shown(x.fluid_temperature), shown(x.heat), x.reasons.join("; ")])) : note("No convection films.")}`;
      if (e) out += `<h4>Energy balance</h4>${note(e.convention)}${table("energy", ["Term", "Value"], Object.entries(e.terms).map(([k, v]) => [k.replace(/_/g, " "), shown(v)]))}`;
      if (e && D.energyHistory?.times.length > 1) out += historyCharts(D.energyHistory, "energy", "Energy balance against time");
      return out;
    },
    flow() {
      const s = D.streams, n = D.network, c = D.curves;
      let out = s ? `<p data-testid="wbe-flow-step">${esc(stepLabel(steps(), s.step, S.timeUnit))}</p>` : "";
      if (s) out += `<h4>Streams</h4>${s.streams.length ? table("streams", ["Stream", "Mode", "Regime", "Re", "Mass flow", "Mean h", "Pressure drop", "T in", "T out", "Heat"], s.streams.map((x) => [x.name, x.mode, x.regime, fmt(x.Re), shown(x.mass_flow), shown(x.h_mean), shown(x.dp), shown(x.T_in), shown(x.T_out), shown(x.heat)])) : note("No streams in this run.")}`;
      if (c) {
        out += chart("stream", {
          title: `Stream ${c.stream}: fluid and mean wall temperature`, x_label: `s [${c.s_unit}]`, y_label: `Temperature [${c.temperature_unit}]`,
          series: [["Fluid", c.fluid], ["Mean wall", c.wall]].map(([label, v]) => ({ label, x: v.s, y: v.T, x_unit: c.s_unit, y_unit: c.temperature_unit })),
        });
      }
      if (n?.branches.length || n?.nodes.length) {
        out += `<h4>Network branches</h4>${table("branches", ["Branch", "From", "To", "Kind", "Stream", "Mass flow", "Pressure drop", "Note"], n.branches.map((b) => [b.id, b.from, b.to, b.kind, b.stream ?? "—", shown(b.mass_flow), shown(b.dp), b.reason || ""]))}
<h4>Network nodes (prescribed inputs)</h4>${table("nodes", ["Node", "Pressure", "Inflow", "Note"], n.nodes.map((x) => [x.id, shown(x.pressure), shown(x.inflow), x.reason || ""]))}`;
      }
      return out;
    },
    convergence() {
      const i = info();
      if (!i) return "";
      const list = i.steps, bad = list.filter((s) => !s.converged);
      const time = list.map((s) => s.time_s / TIME[S.timeUnit]);
      return `${bad.length ? `<p class="wbe-error" data-testid="wbe-unconverged">Unconverged steps: ${esc(bad.map((s) => s.index).join(", "))}</p>` : note("Every stored step is marked converged.")}
${chart("iterations", { title: "Iterations per step", x_label: "Step", y_label: "Iterations", series: [{ label: "Iterations", x: list.map((s) => s.index), y: list.map((s) => s.iterations), x_unit: "", y_unit: "" }] })}
${i.kind === "transient" ? chart("time step", { title: "Time step", x_label: `Time [${S.timeUnit}]`, y_label: `dt [${S.timeUnit}]`, series: [{ label: "dt", x: time, y: list.map((s) => s.dt_s / TIME[S.timeUnit]), x_unit: S.timeUnit, y_unit: S.timeUnit }] }) : ""}`;
    },
    mesh() {
      const m = D.mesh;
      if (!m) return "";
      const [key, label] = MEASURES.find((x) => x[0] === S.mesh.measure) || MEASURES[0];
      const h = histogram(m.quality[key]);
      const families = Object.entries(m.counts).map(([family, count]) => {
        const v = m.quality[key].filter((x, i) => m.family[i] === family && typeof x === "number");
        return [family, count, v.length ? fmt(v.reduce((a, b) => Math.min(a, b))) : "—", v.length ? fmt(v.reduce((a, b) => Math.max(a, b))) : "—"];
      });
      return `<p data-testid="wbe-mesh-facts">${esc(m.n_elements)} elements, ${esc(m.n_nodes)} nodes</p>${table("families", ["Cell family", "Elements", `Lowest ${label}`, `Highest ${label}`], families)}
${chart("quality", { title: `${label} by element`, x_label: label, y_label: "Elements", series: [{ label: "Elements", x: h.x, y: h.y, x_unit: "", y_unit: "", bars: true }] })}
<h4>Worst elements (highlighted on the canvas)</h4>${table("worst", ["Element", label, "Centroid"], worstElements(m, key, +S.mesh.count).map((i) => [m.elements[i], fmt(m.quality[key][i]), at(...m.centroids_m[i])]))}`;
    },
    compare() {
      const c = D.compare;
      if (!c) return "";
      const percent = (r) => (r.percent === undefined ? "" : r.percent === null ? `not given: ${r.percent_reason}` : `${fmt(r.percent)} %`);
      const row = (name, r, unit) => [name, shown({ value: r.baseline, unit }), shown({ value: r.comparison, unit }),
        r.delta === null ? `not given: ${r.reason}` : shown({ value: r.delta, unit: unit === c.unit ? c.delta_unit : unit }), percent(r)];
      return `<h4 data-testid="wbe-compare-title">Compare ${esc(changeOf(S.runIds))}</h4>${historyLink()}<p data-testid="wbe-compare-convention">${esc(changeText(S.runIds))} Percent is ${esc(c.percent_of || "")}.</p><p data-testid="wbe-compare-facts">Baseline ${esc(labelOf(c.baseline.run_id))} step ${esc(c.baseline.step)} (t = ${esc(fmt(c.baseline.time_s / TIME[S.timeUnit]))} ${esc(S.timeUnit)}) · comparison ${esc(labelOf(c.comparison.run_id))} step ${esc(c.comparison.step)} (t = ${esc(fmt(c.comparison.time_s / TIME[S.timeUnit]))} ${esc(S.timeUnit)})</p>
${c.compatible ? "" : `<p class="wbe-error" data-testid="wbe-compare-reason">No differences: ${esc(c.reason)}</p>`}
${table("compare", ["Item", "Baseline", "Comparison", "Change", "Change in %"], [row("Minimum", c.min, c.unit), row("Maximum", c.max, c.unit),
    ...(c.parts || []).map((p) => [`Peak of ${p.name}`, shown({ value: p.baseline, unit: p.unit }), shown({ value: p.comparison, unit: p.unit }), p.delta === null ? `not given: ${p.reason}` : shown({ value: p.delta, unit: p.delta_unit }), ""]),
    ...c.probes.map((p) => row(`Probe ${p.name}`, p, c.unit)), ...c.loads.map((l) => row(`Heat ${l.name}`, l, l.unit))])}${keepRow(c.loads)}
<h4>What differs between the two models</h4>${c.input_differences.length ? `<ul class="sx-plain" data-testid="wbe-compare-inputs">${c.input_differences.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>${note("A change of geometry or mesh settings also changes the mesh, so a difference in a result contains both effects.")}` : '<p data-testid="wbe-compare-inputs">No input differs.</p>'}`;
    },
    export() {
      const t = D.trace, text = D.summary;
      const summary = text ? `<h4>Summary of step ${esc(text.step)}</h4><pre class="wbe-summary" data-testid="wbe-summary">${esc(text.text)}</pre>` : "";
      if (!t) return `${summary}${note("Each export is listed here with its run, revision and step.")}`;
      return `${summary}<h4>Last export</h4><div data-testid="wbe-trace">${table("trace", ["Item", "Value"], [["File", t.name], ["Bytes", t.bytes], ["Run", t.run_id ? labelOf(t.run_id) : "—"], ["Revision", t.revision ?? "—"], ["Step", t.step ?? "—"], ...(t.style ? [["Style", t.style]] : [])])}<details class="wbe-ids"><summary data-testid="wbe-trace-ids">Identifiers</summary><p class="wbe-note">Run ${esc(t.run_id)} · SHA-256 ${esc(t.sha256)}</p></details></div>${[t.notes || []].flat().map(note).join("")}`;
    },
  };

  /* ---------------- render */

  function put(name, html) {
    if (cache[name] === html) return;
    cache[name] = html;
    regions[name].innerHTML = html;
  }

  // Leaving a typed field redraws the panel. While a button is held down that redraw waits,
  // or the button would be replaced under the pointer and the click lost.
  let held = false;

  function render() {
    if (held) return;
    const doc = host.ownerDocument, focused = doc?.activeElement;
    const focusId = focused?.getAttribute?.("data-testid"), caret = focused?.selectionStart;
    const s = S.section, err = errors[s];
    put("runs", runsHtml());
    put("play", playHtml());
    put("step", stepHtml());
    put("tabs", tabsHtml());
    put("body", `<div role="tabpanel" data-testid="wbe-panel-${s}">${bodies[s]()}${err ? `<p class="wbe-error" role="alert" data-testid="wbe-error">${esc(err)}</p>` : ""}</div>`);
    put("views", viewsHtml());
    charts = [];
    const html = !info() ? note(S.runIds.length ? "No readable results for this run." : "Choose a run to evaluate.")
      : S.hiddenView ? note("This plot is hidden. Choose Show in Named plots.") : (outputs[s]?.() || "");
    const key = html + JSON.stringify(charts);
    if (key !== lowerKey) {
      lowerKey = key;
      for (const c of mounted) c.destroy();
      mounted = [];
      regions.out.innerHTML = html;
      charts.forEach((c, i) => {
        const el = regions.out.querySelector?.(`[data-wbe-chart="${i}"]`);
        if (el) mounted.push(drawChart(el, c.spec));
      });
    }
    if (focusId && focused.isConnected === false) {
      const next = (host.querySelector(`[data-testid="${focusId}"]`) || lowerHost.querySelector(`[data-testid="${focusId}"]`));
      next?.focus?.();
      if (typeof caret === "number") next?.setSelectionRange?.(caret, caret);
    }
  }

  /* ---------------- export and views */

  async function runExport(kind) {
    const e = S.export, c = S.contour, token = start("export"), id = runId();
    if (!info()) return;
    let body;
    try {
      const picked = () => (e.steps === "all" ? null : e.steps === "current" ? [stepIndex()] : parseSteps(e.list, steps().length));
      const animated = () => (e.animSteps === "all" ? null : parseSteps(e.animList, steps().length));
      const size = e.width !== "" || e.height !== "" ? { size_in: [+e.width, +e.height] } : {};
      const look = { quantity: NATIVE[c.quantity], levels: Math.round(+c.levels) || 12, banded: c.banded, extrema: c.extrema, mesh_overlay: c.mesh, cmap: "viridis", dpi: +(kind === "animation" ? e.animDpi : e.dpi), ...size };
      if (kind === "nodal_csv") body = { run_id: id, steps: picked() };
      else if (kind === "vtu") body = { run_id: id, steps: picked(), ...(e.vtuName.trim() ? { name: e.vtuName.trim() } : {}) };
      else if (kind === "report_html") body = { run_id: id, step: stepIndex(), fields: (e.fields ?? [c.quantity]).map((f) => NATIVE[f]) };
      else if (kind === "vector_image") body = { run_id: id, step: stepIndex(), density: across(), ...(e.vectorScale === "" ? {} : { scale: +e.vectorScale }), fmt: e.image, dpi: +e.dpi, ...size };
      else if (kind === "chart_image" || kind === "chart_csv") {
        const name = chartStore.has(e.chart) ? e.chart : chartStore.keys().next().value, spec = chartStore.get(name);
        if (kind === "chart_image" && spec.series.some((q) => q.bars)) return await barImage(name, spec, id);
        // nulls are sent as they are, so that the exported chart keeps its gaps
        const series = spec.series.map(({ label, x, y, x_unit, y_unit }) => ({ label, x, y, x_unit, y_unit }));
        body = kind === "chart_csv" ? { run_id: id, series, name }
          : { run_id: id, series, title: spec.title, x_label: spec.x_label.replace(/ \[.*\]$/, ""), y_label: spec.y_label.replace(/ \[.*\]$/, ""), fmt: e.image, dpi: +e.dpi, ...size };
      } else {
        body = { run_id: id, ...look };
        if (kind === "contour_image") Object.assign(body, { step: stepIndex(), fmt: e.image });
        else Object.assign(body, { steps: animated(), fmt: e.animation, fps: +e.fps });
        const refuse = () => new Error(`A color range in ${D.field?.unit} cannot be exported; use the automatic range.`);
        if (D.range?.why?.startsWith("common") || (c.range === "all" && D.range)) {
          for (const [key, value] of [["vmin", D.range.min], ["vmax", D.range.max]]) {
            const si = await convertLimit("export", token, value, D.field.unit, siUnit());
            if (si === null) throw refuse();
            body[key] = si;
          }
        } else if (c.range === "manual") {
          for (const [key, typed, si] of [["vmin", c.min, c.minSI], ["vmax", c.max, c.maxSI]]) {
            if (typed === "") continue;
            if (si === null) throw refuse();
            body[key] = si;
          }
        }
      }
    } catch (x) {
      errors.export = x.message;
      return render();
    }
    const got = await req("export", token, `export/${kind}`, body);
    if (got === STALE) return;
    finishExport(got, id, body.cmap ? [`${colorWords(c)}, ${body.cmap} colors`, ...exportDiffers(c)].join(". ") : "");
  }

  function finishExport(got, id, style = "") {
    if (got?.file) {
      ctx.download?.(got.file);
      const t = got.trace || {};
      D.trace = { name: got.file.name, bytes: got.file.bytes, sha256: got.file.sha256, run_id: t.run_id ?? id, revision: t.revision ?? runOf(id)?.revision, step: t.steps ? t.steps.join(", ") : t.step, style, notes: got.notes };
      ctx.notify?.(`Exported ${got.file.name}`);
    }
    render();
  }

  /* Files drawn in the browser from what is already on screen: bar charts and the view. */
  async function saveDrawn(name, mediaType, bytes, id) {
    const hash = await crypto.subtle.digest("SHA-256", bytes);
    let text = "";
    for (let i = 0; i < bytes.length; i += 32768) text += String.fromCharCode(...bytes.subarray(i, i + 32768));
    finishExport({ file: { name, media_type: mediaType, bytes: bytes.length, sha256: [...new Uint8Array(hash)].map((b) => b.toString(16).padStart(2, "0")).join(""), data_base64: btoa(text) }, trace: { step: stepIndex() } }, id);
  }
  const drawnDpi = () => Math.min(600, Math.max(50, +S.export.dpi || 200));

  async function barImage(name, spec, id) {
    const e = S.export, w = +e.width > 0 ? Math.round(+e.width * 96) : 720, h = +e.height > 0 ? Math.round(+e.height * 96) : 528;
    const style = "text{font-family:sans-serif}.wbe-grid{stroke:#e6edf2}.wbe-axis{fill:none;stroke:#526a7d;stroke-width:1.2}.wbe-tick{font-size:11px;fill:#526a7d}.wbe-label{font-size:12px;fill:#0b263c}.wbe-chart-title{font-size:13px;font-weight:650;fill:#0b263c}";
    const svg = chartSvg(spec, w, h).svg.replace(/<line class="wbe-cross"[^>]*>/, "")
      .replace(/^<svg ([^>]*)>/, `<svg xmlns="http://www.w3.org/2000/svg" $1><style>${style}</style><rect width="100%" height="100%" fill="white"/>`);
    const file = name.replace(/\W+/g, "_");
    try {
      if (e.image === "svg") await saveDrawn(`${file}.svg`, "image/svg+xml", new TextEncoder().encode(svg), id);
      else await saveDrawn(`${file}.png`, "image/png", await svgPng(svg, w, h, drawnDpi() / 96), id);
    } catch (x) {
      errors.export = `The picture could not be made: ${x.message}`;
      render();
    }
  }

  /** The canvas as it looks now (drawing, field, labels and color scale) as a PNG. */
  async function viewImage() {
    const doc = host.ownerDocument, root = doc.querySelector(".wb-canvas"), raster = root?.querySelector(".wb-raster"), svg = root?.querySelector(".wb-svg");
    const box = svg?.getBoundingClientRect();
    if (!box?.width || !D.field) {
      errors.export = "There is no view to picture.";
      return render();
    }
    const win = doc.defaultView, copy = svg.cloneNode(true), from = [svg, ...svg.querySelectorAll("*")], to = [copy, ...copy.querySelectorAll("*")];
    from.forEach((el, i) => {
      const cs = win.getComputedStyle(el);
      to[i].setAttribute("style", ["fill", "stroke", "stroke-width", "stroke-dasharray", "opacity", "fill-opacity", "stroke-opacity", "font-family", "font-size", "font-weight", "text-anchor", "paint-order", "visibility", "display"].map((p) => `${p}:${cs.getPropertyValue(p)}`).join(";"));
    });
    const w = Math.round(box.width), h = Math.round(box.height), foot = 52;
    copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    copy.setAttribute("width", w);
    copy.setAttribute("height", h);
    const f = D.field, c = S.contour, manual = c.range === "manual" && !D.range?.why?.startsWith("common");
    const lo = (manual && c.min !== "" ? +c.min : D.range?.min) ?? f.min, hi = (manual && c.max !== "" ? +c.max : D.range?.max) ?? f.max;
    const bands = contourBands(lo, hi, Math.round(+c.levels) || 12);
    const over = (g) => {
      g.fillStyle = "#0b263c";
      g.font = "13px sans-serif";
      g.fillText(`${title()} · ${stepLabel(steps(), f.step, S.timeUnit)}`, 10, h + 16);
      const bar = Math.min(400, w - 20), n = 120;
      for (let i = 0; i < n; i += 1) {
        const v = lo + ((hi - lo) * (i + 0.5)) / n;
        g.fillStyle = `rgb(${colorAt(bands.flat ? 0.5 : c.banded ? bands.mid(bands.index(v)) : (i + 0.5) / n, c.colormap).join(",")})`;
        g.fillRect(10 + (bar * i) / n, h + 22, bar / n + 0.5, 12);
      }
      g.fillStyle = "#0b263c";
      g.font = "11px sans-serif";
      g.fillText(fmt(lo), 10, h + 46);
      g.textAlign = "right";
      g.fillText(`${fmt(hi)} ${f.unit}`, 10 + bar, h + 46);
    };
    try {
      const png = await svgPng(new win.XMLSerializer().serializeToString(copy), w, h + foot, drawnDpi() / 96, { under: raster, width: w, height: h, over });
      await saveDrawn(`view_step${f.step}.png`, "image/png", png, runId());
    } catch (x) {
      errors.export = `The picture could not be made: ${x.message}`;
      render();
    }
  }

  const settings = () => keepPlaces({ run_ids: [...S.runIds], view: S.view, visible: true, step: S.step, stepB: S.stepB, lenUnit: S.lenUnit, timeUnit: S.timeUnit,
    ...JSON.parse(JSON.stringify({ contour: S.contour, probe: S.probe, path: S.path, history: S.history, flow: S.flow, mesh: S.mesh, compare: S.compare })) });

  /** A model file stores a time and node positions, not step and node numbers. */
  function keepPlaces(out) {
    out.time_s = S.step === null ? null : steps()[stepIndex()]?.time_s ?? null;
    const nodes = out.history.type === "node" ? chosenNodes() : [];
    if (nodes.length && D.mesh && nodes.every((n) => D.mesh.nodes[n])) out.history.points = nodes.map((n) => D.mesh.nodes[n].slice(0, 2));
    return out;
  }

  /** A plot from a model file names a time and positions: find the stored step and nodes. */
  async function place() {
    let again = false;
    if (Number.isFinite(S.time_s) && S.step === null && steps().length) {
      S.step = nearestStep(steps(), S.time_s);
      again = true;
    }
    const h = S.history;
    if (h.type === "node" && !h.nodes && h.points?.length) {
      const token = start("histories");
      if (!(await needMesh("histories", token))) return;
      h.nodes = [...new Set(h.points.map(([x, y]) => nearestNode(D.mesh.nodes, x, y)))].join(", ");
      again = true;
    }
    if (again) await reload();
  }

  function apply(saved) {
    for (const [k, v] of Object.entries(saved || {})) {
      if (k === "run_ids" || k === "runIds") S.runIds = [...v];
      else if (v && typeof v === "object" && !Array.isArray(v) && S[k]) Object.assign(S[k], JSON.parse(JSON.stringify(v)));
      else if (k in S) S[k] = v;
    }
  }

  /* ---------------- events */

  function pick(multiple, done, each) {
    canvas?.startPick({ dim: 0, mode: "coordinate", multi: multiple, initial: [], onChange: each, onFinish: done, onCancel: () => paintCanvas() });
  }

  const actions = {
    section(id) {
      if (S.section === id) return undefined;
      canvas?.cancelPick?.();
      S.section = id;
      S.hiddenView = false;
      S.openView = "";
      paintCanvas();
      render();
      return loadSection().then(render);
    },
    swap() {
      stop();
      S.runIds.reverse();
      S.step = null;
      S.stepB = "";
      return setRuns(S.runIds);
    },
    prev: () => setStep(stepIndex() - 1),
    next: () => setStep(stepIndex() + 1),
    play() {
      if (!playing) return play();
      stop();
      return render();
    },
    "probe-add"() {
      let p;
      try {
        [p] = parsePoints(`${S.probe.x}, ${S.probe.y}`, S.lenUnit);
      } catch (e) {
        errors.probes = e.message;
        return render();
      }
      return addProbe({ x_m: p[0], y_m: p[1] });
    },
    "probe-pick"() {
      // one probe per click until Esc (or Enter)
      let done = 0, chain = Promise.resolve();
      pick(true, () => {}, (pts) => {
        for (const p of pts.slice(done)) chain = chain.then(() => addProbe({ x_m: p.x_m, y_m: p.y_m }));
        done = pts.length;
        return chain;
      });
    },
    async "node-pick"() {
      const token = start("histories");
      if (!(await needMesh("histories", token))) return render();
      let done = 0;
      pick(true, () => {}, (pts) => {
        const added = pts.slice(done).map((p) => nearestNode(D.mesh.nodes, p.x_m, p.y_m));
        done = pts.length;
        S.history.nodes = [...new Set([...chosenNodes(), ...added])].join(", ");
        S.history.points = [];
        paintCanvas();
        render();
      });
      return render();
    },
    "node-remove"(n) {
      S.history.nodes = chosenNodes().filter((k) => k !== +n).join(", ");
      S.history.points = [];
      paintCanvas();
      render();
      return S.history.drawn && S.history.nodes ? loadHistory() : null;
    },
    async "limits-keep"() {
      const k = S.cases, d = D.cases, unit = k.unit || d.limits.items[0]?.unit || (units().temperature === "K" ? "K" : "degC"), basis = k.basis || d.limits.items[0]?.basis || "";
      const rows = [];
      for (const p of d.parts) {
        const v = String(k[`L${p.part_id}`] ?? d.limits.items.find((i) => i.part_id === p.part_id)?.limit ?? "").trim().replace(",", ".");
        if (v === "") continue;
        if (!Number.isFinite(+v)) { errors.cases = `${p.name}: "${v}" is not a number.`; return render(); }
        rows.push({ part_id: p.part_id, limit: +v, unit, basis });
      }
      if (await changeCases({ action: "limits", limits: rows })) { S.cases = { ...defaultState().cases, name: k.name, reference: k.reference }; S.limitsOpen = false; render(); }
      return undefined;
    },
    async "case-add"() {
      const k = S.cases;
      if (await changeCases({ action: "case", run_id: runId(), name: k.name, reference: k.reference || null })) { Object.assign(S.cases, { name: "", reference: "" }); render(); }
    },
    "case-remove": (id) => changeCases({ action: "case_remove", case_id: id }),
    /** Show one case: its own run, the common scale and the peaks of its parts. */
    "case-show"(id) {
      const k = caseOf(id);
      if (!k) return null;
      if (S.contour.range === "step") S.contour.range = "cases";
      S.step = null;
      S.view = 0;
      return setRuns([k.run_id]);
    },
    "case-compare"(id) {
      const k = caseOf(id);
      if (!k?.reference) return null;
      Object.assign(S, { step: null, stepB: "", view: 0, section: "compare" });
      return setRuns([k.reference.run_id, k.run_id]);
    },
    async "cases-export"(format) {
      const token = start("cases");
      const got = await req("cases", token, "cases/export", { format });
      if (got === STALE) return;
      if (got) ctx.download?.({ name: got.filename, media_type: format === "json" ? "application/json" : "text/markdown", data_base64: btoa(String.fromCharCode(...new TextEncoder().encode(got.text))) });
      render();
    },
    "history-csv": () => historyCsv(),
    "view-image": () => viewImage(),
    async summary() {
      const token = start("export"), step = S.summaryStep === undefined || S.summaryStep === "" ? stepIndex() : +S.summaryStep;
      const got = await req("export", token, "result/summary", { run_id: runId(), step });
      if (got === STALE) return;
      D.summary = got;
      render();
    },
    "ids-toggle"() {
      S.idsOpen = !S.idsOpen;
      render();
    },
    "csv-toggle"() {
      S.csvOpen = !S.csvOpen;
      render();
    },
    "options-toggle"(name) {
      S[`${name}Open`] = !S[`${name}Open`];
      render();
    },
    "probe-node"() {
      const node = +S.probe.node;
      if (S.probe.node === "" || !Number.isInteger(node) || node < 0) {
        errors.probes = "Give a node number.";
        return render();
      }
      return addProbe({ node });
    },
    "probe-remove"(name) {
      S.probe.kept = S.probe.kept.filter((p) => p.name !== name);
      return loadProbes();
    },
    "path-pick": () => pick(true, (pts) => {
      S.path.points = pts.map((p) => `${+(p.x_m / LENGTH[S.lenUnit]).toPrecision(9)}, ${+(p.y_m / LENGTH[S.lenUnit]).toPrecision(9)}`).join("\n");
      render();
    }),
    "path-clear"() {
      S.path.points = "";
      S.path.drawn = false;
      D.path = null;
      seq.next("paths");
      paintCanvas();
      render();
    },
    "path-plot": () => loadPath(),
    "history-plot": () => loadHistory(),
    export: (kind) => runExport(kind),
    "views-toggle"() {
      S.viewsOpen = !S.viewsOpen;
      render();
    },
    "view-save"() {
      const name = S.viewName.trim();
      if (!name) {
        errors.views = "Name the plot first.";
        return render();
      }
      return loadViews({ action: "save", view: { name, kind: S.section, settings: settings() } });
    },
    "view-rename"(name) {
      Object.assign(S, { renaming: name, renameTo: name });
      delete errors.views;
      render();
    },
    "view-rename-cancel"() {
      S.renaming = "";
      render();
    },
    "view-rename-ok"(name) {
      const next = String(S.renameTo || "").trim(), body = viewRequest(D.views, "rename", name, next);
      S.renaming = "";
      if (!body) return render();
      if (S.openView === name) S.openView = next;
      return loadViews(body);
    },
    "view-duplicate"(name) {
      const body = viewRequest(D.views, "duplicate", name);
      return body ? loadViews(body) : null;
    },
    "view-hide"(name) {
      const view = D.views.find((v) => v.name === name);
      if (!view) return null;
      if (S.openView === name) {
        S.hiddenView = true;
        stop();
        paintCanvas();
      }
      return loadViews({ action: "save", view: { name, kind: view.kind, settings: { ...view.settings, visible: false } } });
    },
    "view-delete"(name) {
      const body = viewRequest(D.views, "delete", name);
      if (S.openView === name) Object.assign(S, { openView: "", hiddenView: false });
      paintCanvas();
      return body ? loadViews(body) : null;
    },
    async "view-open"(name) {
      const view = D.views.find((v) => v.name === name);
      if (!view) return;
      stop();
      canvas?.cancelPick?.();
      const before = S.runIds;
      S = { ...defaultState(units()), viewsOpen: true, viewName: view.name };
      apply(view.settings);
      // a plot from a model file names no run: show it on the open one, else the current one
      if (!S.runIds.length) {
        const usable = runs().filter(runUsable);
        S.runIds = before.length ? before : [(usable.find((r) => r.current) || usable.at(-1))?.run_id].filter(Boolean);
      }
      S.openView = view.name;
      S.section = SECTIONS.some(([id]) => id === view.kind) ? view.kind : "contour";
      const missing = S.runIds.filter((id) => !runOf(id));
      await setRuns(S.runIds);
      await place();
      if (view.settings?.visible === false) await loadViews({ action: "save", view: { name, kind: view.kind, settings: { ...view.settings, visible: true } } });
      if (missing.length) {
        errors.run = `The plot was saved for a run that is not available (${missing.join(", ")}).`;
        render();
      }
    },
  };

  /** State changes and what they need reloading. */
  function changed(k, el) {
    const value = el.type === "checkbox" ? el.checked : el.value;
    if (k === "step") return setStep(+value);
    if (k === "gotoTime") return Number.isFinite(+value) ? setStep(nearestStep(steps(), +value * TIME[S.timeUnit])) : null;
    if (k.startsWith("run.")) {
      const ids = [...S.runIds];
      ids[+k.slice(4)] = value;
      S.step = null;
      S.stepB = "";
      return setRuns(ids);
    }
    if (k === "view") {
      const t = steps()[stepIndex()]?.time_s;
      stop();
      S.view = +value;
      S.step = t === undefined || !info() ? null : nearestStep(steps(), t);
      cache.meshRun = null;
      seq.all();
      D = { views: D.views, ffmpeg: D.ffmpeg, facts: D.facts };
      errors = {};
      chartStore.clear();
      paintCanvas();
      return reload();
    }
    if (k === "casesFile") {
      const file = el.files?.[0];
      if (!file) return null;
      return file.text().then((text) => JSON.parse(text)).then((document) => changeCases({ action: "cases_import", document }), () => { errors.cases = "This file cannot be read as a case file."; render(); });
    }
    if (k === "contour.look") {
      S.contour.banded = value === "banded"; // display only: nothing is read or solved again
      paintCanvas();
      return render();
    }
    const parts = k.split("."), target = parts.length > 1 ? S[parts[0]] : S, key = parts[parts.length - 1];
    if (k === "export.fields") S.export.fields ??= [S.contour.quantity];
    if (el.dataset.item !== undefined) {
      const item = el.dataset.item, on = k === "contour.hidden" ? !el.checked : el.checked;
      target[key] = on ? [...new Set([...target[key], item])] : target[key].filter((v) => v !== item);
    } else target[key] = value;
    if (["history.x", "history.y", "history.nodes", "history.type"].includes(k)) S.history.points = [];
    if (k === "contour.quantity") {
      for (const s of ["contour", "compare"]) seq.next(s);
      D.field = D.compare = null;
      Object.assign(S.contour, { min: "", max: "", minSI: null, maxSI: null, rangeUnit: "" });
      return reload();
    }
    if (["contour.averaging", "contour.hidden", "contour.common", "contour.range", "contour.vectors", "contour.density"].includes(k)) return reload();
    if (k === "contour.min" || k === "contour.max") {
      paintCanvas();
      render();
      return limitsTyped();
    }
    if (k === "stepB") return reload();
    if (k === "compare.loads") return loadCompare();
    if (k === "flow.stream") return loadFlow();
    if (k === "history.type") {
      seq.next("histories");
      Object.assign(S.history, { names: [], columns: [], drawn: false });
      D.history = null;
    }
    if (k.startsWith("path.") && !["path.points", "path.times", "path.samples"].includes(k)) seq.next("paths");
    paintCanvas();
    render();
    return null;
  }

  const onClick = (event) => {
    const el = event.target.closest?.("[data-act]") || event.target;
    const act = el.dataset?.act;
    if (!act || el.disabled) return undefined;
    if (act.endsWith("-toggle")) event.preventDefault?.();
    return actions[act]?.(el.dataset.arg);
  };
  const onChange = (event) => (event.target.dataset?.k ? changed(event.target.dataset.k, event.target) : undefined);
  // typing only stores the text; "change" and buttons act on it
  const onInput = (event) => {
    const el = event.target, k = el.dataset?.k;
    if (!k || el.type === "checkbox" || el.type === "radio" || el.type === "range" || k === "step" || k.startsWith("run.") || k === "view" || k === "gotoTime" || el.tagName === "SELECT") return;
    const parts = k.split(".");
    (parts.length > 1 ? S[parts[0]] : S)[parts[parts.length - 1]] = el.value;
  };
  const onKey = (event) => {
    const el = event.target;
    if (el.dataset?.act !== "section") return undefined;
    const i = SECTIONS.findIndex(([id]) => id === S.section), n = SECTIONS.length;
    const next = { ArrowRight: (i + 1) % n, ArrowDown: (i + 1) % n, ArrowLeft: (i + n - 1) % n, ArrowUp: (i + n - 1) % n, Home: 0, End: n - 1 }[event.key];
    if (next === undefined) return undefined;
    event.preventDefault?.();
    const done = actions.section(SECTIONS[next][0]);
    host.querySelector(`[data-testid="wbe-section-${SECTIONS[next][0]}"]`)?.focus?.();
    return done;
  };
  const listeners = [["click", onClick], ["change", onChange], ["input", onInput], ["keydown", onKey]];
  for (const [type, fn] of listeners) host.addEventListener(type, fn);
  // tables below the drawing: click a cell, shift-click another, then "Copy cells"
  const onTable = async (event) => {
    if (event.target.closest?.("[data-act]")) return onClick(event);
    const el = event.target, cell = el.closest?.("td");
    if (cell && cell.closest(".wbe-block")) return selectCell(cell, event.shiftKey);
    if (el.dataset?.copy === undefined) return undefined;
    const n = await copyCells(el.closest(".wbe-block").querySelector("table"));
    el.textContent = n ? `Copied ${n} cell${n === 1 ? "" : "s"}` : "Copy failed";
    return undefined;
  };
  lowerHost.addEventListener?.("click", onTable);
  const onDown = (e) => { held = !!e.target.closest?.("button, summary, label"); };
  const onUp = () => { if (held) setTimeout(() => { held = false; render(); }, 0); };
  host.addEventListener("pointerdown", onDown);
  for (const type of ["pointerup", "pointercancel"]) host.ownerDocument?.addEventListener(type, onUp);
  render();

  return {
    async show(run_ids, facts) {
      D.facts = facts;
      // every visit reads again: a run may be withdrawn and display units may have changed
      infos.clear();
      fields.clear();
      ranges.clear();
      if (LENGTH[units().length] && units().length !== shownLength) {
        S = inLengthUnit(S, units().length);
        shownLength = units().length;
      }
      const ids = [run_ids ?? []].flat();
      if (ids.join() !== S.runIds.join()) {
        S.step = null;
        S.stepB = "";
        S.view = 0;
      }
      await Promise.all([setRuns(ids), loadViews()]);
    },
    refresh() {
      infos.clear();
      fields.clear();
      ranges.clear();
      return setRuns(S.runIds);
    },
    /** For the Explorer tree: show a named plot, or take up a change made there. */
    async openView(name) {
      await loadViews();
      return actions["view-open"](name);
    },
    reloadViews: () => loadViews(),
    saveState: () => JSON.parse(JSON.stringify(S)),
    restoreState(saved) {
      if (!saved) return Promise.resolve();
      stop();
      S = defaultState(units());
      apply(saved);
      return setRuns(S.runIds);
    },
    /** Leaving the stage: stop playback, drop late replies and clear what was drawn. */
    hide() {
      stop();
      seq.all();
      canvas?.cancelPick?.();
      canvas?.setVisibility?.({ hiddenParts: [] });
      canvas?.setField(null, {});
      canvas?.setVectors(null, {});
      canvas?.setMesh(null);
      canvas?.setOverlays({});
    },
    destroy() {
      this.hide();
      for (const c of mounted) c.destroy();
      for (const [type, fn] of listeners) host.removeEventListener?.(type, fn);
      lowerHost.removeEventListener?.("click", onTable);
      host.removeEventListener?.("pointerdown", onDown);
      for (const type of ["pointerup", "pointercancel"]) host.ownerDocument?.removeEventListener(type, onUp);
      host.innerHTML = lowerHost.innerHTML = "";
    },
  };
}
