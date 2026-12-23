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

import { drawChart, fmt } from "./wb_chart.js";

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);

export const LENGTH = { m: 1, mm: 0.001, in: 0.0254 };
export const TIME = { s: 1, min: 60, h: 3600 };
export const SECTIONS = [["contour", "Contour"], ["probes", "Probes"], ["paths", "Paths"], ["histories", "Histories"],
  ["heat", "Heat and energy"], ["flow", "Flow"], ["convergence", "Convergence"], ["mesh", "Mesh"], ["compare", "Compare"], ["export", "Export"]];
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

export const runUsable = (r) => !!r && r.solution_available !== false && !problems(r).length;
const problems = (r) => [r?.evidence_problems ?? []].flat().filter(Boolean);

export function runWording(r) {
  if (!r) return "Unknown run";
  const when = r.current ? "current: solved from the saved revision" : "historical: solved from an earlier revision";
  const evidence = runUsable(r) ? String(r.evidence ?? "") : `not usable: ${problems(r).join("; ") || "no stored solution"}`;
  return [`${r.label || r.run_id} · revision r${r.revision}`, when, evidence].filter(Boolean).join(" · ");
}

export function defaultState(units = {}) {
  return {
    runIds: [], view: 0, section: "contour", step: null, stepB: "",
    lenUnit: LENGTH[units.length] ? units.length : "mm", timeUnit: TIME[units.time] ? units.time : "s",
    rate: 200, loop: false,
    contour: { quantity: "temperature", averaging: "nodal", range: "step", min: "", max: "", levels: 12, banded: true, smooth: true, extrema: true, mesh: false, colormap: "viridis", hidden: [], vectors: false, scale: 1, arrows: 500, symbols: true, common: true },
    probe: { x: "", y: "", node: "", name: "", kept: [] },
    path: { kind: "two_points", points: "", selection: "", side: "", samples: 100, snap: false, reverse: false, axis: "distance", quantity: "temperature", times: "", drawn: false },
    history: { type: "node", nodes: "", x: "", y: "", quantity: "temperature", selection: "", stat: "mean", names: [], columns: [], stream: "", drawn: false },
    flow: { stream: "" },
    mesh: { measure: "min_angle_deg", count: 1 },
    compare: { loads: [] },
    export: { steps: "current", list: "", image: "png", dpi: 200, width: "", height: "", fps: 5, animation: "gif", fields: ["temperature"], chart: "" },
    viewName: "",
  };
}

/* ------------------------------------------------------------------ markup */

const tid = (k) => `wbe-${k.replace(/[._]/g, "-")}`;
const opts = (list, value) => list.map(([v, l]) => `<option value="${esc(v)}"${String(v) === String(value) ? " selected" : ""}>${esc(l)}</option>`).join("");
const field = (label, control) => `<label class="wbe-field"><span>${esc(label)}</span>${control}</label>`;
const select = (k, list, value, id = tid(k)) => `<select data-k="${k}" data-testid="${id}">${opts(list, value)}</select>`;
const input = (k, value, { type = "text", id = tid(k), extra = "" } = {}) => `<input type="${type}" data-k="${k}" data-testid="${id}" value="${esc(value)}" ${extra}>`;
const check = (k, label, on, { list = null, id = tid(k) } = {}) => `<label class="wbe-check"><input type="checkbox" data-k="${k}" data-testid="${id}"${list === null ? "" : ` data-item="${esc(list)}"`}${on ? " checked" : ""}> ${esc(label)}</label>`;
const button = (act, label, { id = `wbe-${act}`, arg = null, cls = "", off = false } = {}) => `<button type="button" class="${cls}" data-act="${act}" data-testid="${esc(id)}"${arg === null ? "" : ` data-arg="${esc(arg)}"`}${off ? " disabled" : ""}>${esc(label)}</button>`;
const shown = (v) => (v?.value === null || v?.value === undefined ? "—" : `${fmt(v.value)}${v.unit && v.unit !== "-" ? ` ${v.unit}` : ""}`);
const table = (id, head, rows) => `<div class="wbe-scroll"><table class="wbe-table" data-testid="wbe-table-${id}"><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
const note = (text) => `<p class="wbe-note">${esc(text)}</p>`;
const multi = (k, items, chosen) => `<div class="wbe-list">${items.map((n) => check(k, n, chosen.includes(n), { list: n, id: `${tid(k)}-${n}` })).join("")}</div>`;

/* ------------------------------------------------------------------ controller */

export function createEvaluate(host, lowerHost, ctx) {
  const units = () => ctx.units?.() || {};
  let S = defaultState(units()), D = {}, errors = {}, charts = [], mounted = [], lowerKey = "", playing = false, timer = null, playToken = 0;
  const seq = sequencer(), infos = new Map(), fields = new Map(), cache = {}, chartStore = new Map();
  const canvas = ctx.canvas;

  host.innerHTML = `<div class="wbe-root">${["runs", "play", "step", "tabs", "body", "views"].map((r) => `<div data-wbe-region="${r}" class="wbe-${r}"></div>`).join("")}</div>`;
  lowerHost.innerHTML = `<div class="wbe-lower" data-wbe-region="out"></div>`;
  const regions = Object.fromEntries(["runs", "play", "step", "tabs", "body", "views"].map((r) => [r, host.querySelector(`[data-wbe-region="${r}"]`)]));
  regions.out = lowerHost.querySelector('[data-wbe-region="out"]');

  const runs = () => ctx.runs?.() || [];
  const runOf = (id) => runs().find((r) => r.run_id === id);
  const runId = () => S.runIds[S.view] ?? S.runIds[0] ?? null;
  const info = () => infos.get(runId()) || null;
  const steps = () => info()?.steps || [];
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
    else if (data.eligible === false) errors[section] = `Not usable: ${[data.reasons || data.facts?.reasons || "the run cannot be read"].flat().join("; ")}`;
    else return data.result ?? data;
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
    if (got && c.common && S.runIds.length === 2 && S.runIds.every((r) => infos.has(r))) {
      const both = [];
      for (let i = 0; i < 2; i += 1) {
        const f = await fetchField("contour", token, S.runIds[i], otherStep(i));
        if (f === STALE) return;
        if (f) both.push(f);
      }
      if (both.length === 2) D.range = { ...outer(both), why: "common to both runs at the compared steps" };
    } else if (got && c.range === "all") {
      const all = [];
      for (let i = 0; i < steps().length; i += 1) {
        const f = await fetchField("contour", token, id, i);
        if (f === STALE) return;
        if (!f) break;
        all.push(f);
      }
      if (all.length === steps().length) D.range = { ...outer(all), why: `over all ${all.length} stored steps` };
    }
    D.vectors = null;
    if (got && c.vectors) {
      const v = await req("contour", token, "result/vectors", { run_id: id, step: stepIndex(), max_arrows: Math.max(1, Math.round(+c.arrows) || 500) });
      if (v === STALE) return;
      D.vectors = v;
    }
    paintCanvas();
    render();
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
    errors.probes = out.find((o) => o.error)?.error;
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
    if (!got) return render();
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
    } else if (h.type === "point") {
      const [[x_m, y_m]] = parsePoints(`${h.x}, ${h.y}`, S.lenUnit);
      Object.assign(spec, { x_m, y_m, quantity: h.quantity });
    } else if (h.type === "selection_stat") Object.assign(spec, { selection: h.selection || info().selections[0]?.name || "", stat: h.stat });
    else if (h.type === "energy") { if (h.columns.length) spec.columns = h.columns; }
    else if (h.type === "stream") Object.assign(spec, { name: h.stream || info().streams[0]?.name || "", ...(h.columns.length ? { columns: h.columns } : {}) });
    else if (h.names.length) spec.names = h.names;
    return spec;
  }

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
    const got = await req("histories", token, "result/history", { run_id: runId(), spec });
    if (got === STALE) return;
    D.history = got;
    S.history.drawn = !!got;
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
      probes: S.probe.kept.map((p) => ({ name: p.name, x_m: p.x_m, y_m: p.y_m })), loads: [...S.compare.loads],
    });
    if (got === STALE) return;
    D.compare = got;
    render();
  }

  async function loadViews(body = { action: "list" }) {
    const token = start("views");
    const got = await req("views", token, "result/views", body);
    if (got === STALE) return;
    if (got) D.views = got.views || [];
    render();
  }

  function loadSection() {
    const s = S.section;
    if (s === "paths" && S.path.drawn) return loadPath();
    if (s === "histories" && S.history.drawn) return loadHistory();
    if (s === "heat") return loadGroup("heat", ["heat_flows", "contacts", "films", "energy"]).then((t) => t && render());
    if (s === "flow") return loadFlow();
    if (s === "mesh") return loadMesh();
    if (s === "compare") return loadCompare();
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
    D = { views: D.views, ffmpeg: D.ffmpeg };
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
    for (const k of ["contour", "probes", "heat", "flow", "compare", "paths"]) seq.next(k);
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

  function paintCanvas() {
    if (!canvas) return;
    const c = S.contour, f = S.section === "mesh" ? null : D.field || null;
    const manual = c.range === "manual" && !D.range?.why?.startsWith("common");
    const bound = (v) => (v !== "" && Number.isFinite(+v) ? +v : undefined);
    canvas.setVisibility?.({ symbols: c.symbols, hiddenParts: [...c.hidden] });
    canvas.setField(f, {
      min: manual ? bound(c.min) : D.range?.min, max: manual ? bound(c.max) : D.range?.max,
      levels: Math.round(+c.levels) || 12, banded: c.banded, smooth: c.smooth, colormap: c.colormap, showMesh: c.mesh, extrema: c.extrema,
    });
    const v = c.vectors && S.section !== "mesh" ? D.vectors : null;
    canvas.setVectors(v ? { points: v.points, vectors: v.q, unit: v.unit, label: "Heat flux" } : null, { scale: +c.scale || 1 });
    const m = D.mesh;
    canvas.setMesh(S.section === "mesh" && m ? { nodes: m.nodes, outlines: m.outlines, highlight: worstElements(m, S.mesh.measure, +S.mesh.count) } : null);
    canvas.setOverlays({
      paths: S.section === "paths" && D.path ? [{ points: D.path.points, label: "A" }] : [],
      probes: S.probe.kept.map((p, i) => {
        const r = D.probes?.[i]?.probe === p ? D.probes[i].result : null;
        const at = r?.sides?.length === 1 ? r.sides[0].values[c.quantity] : null;
        const value = r?.node !== undefined && c.quantity === "temperature" ? r.temperature : at;
        return { x: p.x_m, y: p.y_m, label: p.name, ...(value?.value === null || value?.value === undefined ? {} : { value: value.value, unit: value.unit }) };
      }),
      markers: [],
    });
  }

  /* ---------------- markup by section */

  const quantityList = () => (info()?.quantities || QUANTITIES).map((q) => [q.id, q.unit ? `${q.label} [${q.unit}]` : q.label]);
  const lengthSelect = () => field("Length unit", select("lenUnit", Object.keys(LENGTH).map((u) => [u, u]), S.lenUnit, "wbe-length-unit"));
  const at = (x_m, y_m) => `(${fmt(x_m / LENGTH[S.lenUnit])}, ${fmt(y_m / LENGTH[S.lenUnit])}) ${S.lenUnit}`;

  function runsHtml() {
    const all = runs(), list = all.map((r) => [r.run_id, `${r.label || r.run_id} (r${r.revision})`]);
    const two = S.runIds.length === 2;
    return `${field(two ? "Baseline" : "Run", select("run.0", [["", "choose a run"], ...list], S.runIds[0] ?? "", "wbe-run-baseline"))}
${field("Comparison", select("run.1", [["", "none"], ...list.filter(([v]) => v !== S.runIds[0])], S.runIds[1] ?? "", "wbe-run-comparison"))}
${two ? `<div class="wbe-row">${button("swap", "Swap")}${field("Shown on canvas", select("view", [[0, "baseline"], [1, "comparison"]], S.view, "wbe-view-run"))}</div>` : ""}
${S.runIds.map((id, i) => `<p class="wbe-run${runUsable(runOf(id)) ? "" : " bad"}" data-testid="wbe-run-facts-${i}">${two ? `<b>${i ? "Comparison" : "Baseline"}:</b> ` : ""}${esc(runWording(runOf(id)))}</p>`).join("")}
${ctx.assistantAllowed ? note(ctx.assistantAllowed() ? "The assistant may read results." : "The assistant has not been given these results.") : ""}
${errors.run ? `<p class="wbe-error" role="alert" data-testid="wbe-run-error">${esc(errors.run)}</p>` : ""}`;
  }

  function playHtml() {
    const off = steps().length < 2;
    return `<div class="wbe-row">${button("prev", "Previous", { off })}${button("play", playing ? "Stop" : "Play", { off })}${button("next", "Next", { off })}
${check("loop", "Loop", S.loop)}</div><div class="wbe-row">${field("Frame interval [ms]", input("rate", S.rate, { type: "number", extra: 'min="10" max="10000" step="10"' }))}
${field("Time unit", select("timeUnit", Object.keys(TIME).map((u) => [u, u]), S.timeUnit, "wbe-time-unit"))}</div>`;
  }

  function stepHtml() {
    const list = steps();
    if (!list.length) return "";
    const i = stepIndex();
    return `${field("Step", select("step", list.map((_, k) => [k, stepLabel(list, k, S.timeUnit)]), i))}
<input type="range" min="0" max="${list.length - 1}" value="${i}" data-k="step" data-testid="wbe-step-slider" aria-label="Step" aria-valuetext="${esc(stepLabel(list, i, S.timeUnit))}">
${field(`Go to time [${S.timeUnit}] (nearest stored step)`, input("gotoTime", fmt(list[i].time_s / TIME[S.timeUnit]), { id: "wbe-time" }))}`;
  }

  const tabsHtml = () => `<div class="wbe-tabbar" role="tablist" aria-label="Result sections">${SECTIONS.map(([id, label]) => `<button type="button" role="tab" aria-selected="${S.section === id}" tabindex="${S.section === id ? 0 : -1}" data-act="section" data-arg="${id}" data-testid="wbe-section-${id}">${label}</button>`).join("")}</div>`;

  const bodies = {
    contour() {
      const c = S.contour, parts = info()?.parts || [], common = S.runIds.length === 2 && c.common;
      return `${field("Quantity", select("contour.quantity", quantityList(), c.quantity, "wbe-quantity"))}
${c.quantity === "temperature" ? "" : field("Values", select("contour.averaging", [["nodal", "smooth nodal"], ["element", "per element"]], c.averaging, "wbe-averaging"))}
${S.runIds.length === 2 ? check("contour.common", "Common color scale for both runs", c.common) : ""}
${common ? "" : field("Color range", select("contour.range", [["step", "auto, this step"], ["all", "auto, all steps"], ["manual", "manual"]], c.range, "wbe-range"))}
${!common && c.range === "manual" ? `<div class="wbe-row">${field(`Minimum [${D.field?.unit || ""}]`, input("contour.min", c.min))}${field(`Maximum [${D.field?.unit || ""}]`, input("contour.max", c.max))}</div>` : ""}
<div class="wbe-row">${field("Levels", input("contour.levels", c.levels, { type: "number", extra: 'min="1" max="64"' }))}${field("Colormap", select("contour.colormap", ["viridis", "cividis", "inferno", "heat", "gray"].map((m) => [m, m]), c.colormap, "wbe-colormap"))}</div>
<div class="wbe-checks">${check("contour.banded", "Banded", c.banded)}${check("contour.smooth", "Smooth interpolation", c.smooth)}${check("contour.extrema", "Min and max markers", c.extrema)}${check("contour.mesh", "Mesh overlay", c.mesh)}${check("contour.symbols", "Load symbols", c.symbols)}${check("contour.vectors", "Heat-flux vectors", c.vectors)}</div>
${c.vectors ? `<div class="wbe-row">${field("Arrow scale", input("contour.scale", c.scale, { type: "number", extra: 'min="0.1" max="10" step="0.1"' }))}${field("Most arrows", input("contour.arrows", c.arrows, { type: "number", extra: 'min="1" max="5000"' }))}</div>` : ""}
${c.vectors && D.vectors?.simplified ? note(D.vectors.reason) : ""}
${parts.length > 1 ? `<fieldset><legend>Parts shown</legend>${parts.map((p) => check("contour.hidden", p.name, !c.hidden.includes(p.address), { list: p.address, id: `wbe-part-${p.address}` })).join("")}</fieldset>` : ""}`;
    },
    probes() {
      const p = S.probe;
      return `${lengthSelect()}<div class="wbe-row">${field(`x [${S.lenUnit}]`, input("probe.x", p.x))}${field(`y [${S.lenUnit}]`, input("probe.y", p.y))}</div>
${field("Name (optional)", input("probe.name", p.name))}
<div class="wbe-row">${button("probe-add", "Probe point", { cls: "p" })}${button("probe-pick", "Pick on canvas")}</div>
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
      if (h.type === "node") more = field("Node numbers", input("history.nodes", h.nodes));
      else if (h.type === "point") more = `${lengthSelect()}<div class="wbe-row">${field(`x [${S.lenUnit}]`, input("history.x", h.x))}${field(`y [${S.lenUnit}]`, input("history.y", h.y))}</div>${field("Quantity", select("history.quantity", quantityList(), h.quantity, "wbe-history-quantity"))}`;
      else if (h.type === "selection_stat") more = `${field("Selection", select("history.selection", (i?.selections || []).map((s) => [s.name, s.name]), h.selection, "wbe-history-selection"))}${field("Statistic (nodes)", select("history.stat", ["min", "max", "mean"].map((s) => [s, s]), h.stat, "wbe-history-stat"))}`;
      else if (h.type === "energy") more = `${multi("history.columns", ENERGY, h.columns)}${note("None checked means every term.")}`;
      else if (h.type === "stream") more = `${field("Stream", select("history.stream", (i?.streams || []).map((s) => [s.name, s.name]), h.stream, "wbe-history-stream"))}${multi("history.columns", STREAM, h.columns)}${note("None checked means outlet temperature and heat.")}`;
      else more = names?.length ? `${multi("history.names", names, h.names)}${note("None checked means all.")}` : note("This run stores none.");
      return `${field("History of", select("history.type", HISTORY_TYPES, h.type, "wbe-history-type"))}${more}<div class="wbe-row">${button("history-plot", "Plot history", { cls: "p" })}</div>${i && i.steps.length < 2 ? note("A steady run has one step.") : ""}`;
    },
    heat: () => note("Reactions and boundary heat flows, contact transfer with both side temperatures, convection films and the energy balance of the shown step are listed below."),
    flow: () => (D.streams?.streams?.length ? field("Stream curve", select("flow.stream", D.streams.streams.map((s) => [s.name, s.name]), S.flow.stream, "wbe-flow-stream")) : note("Streams and the flow network of the shown step are listed below. This run has no stream results.")),
    convergence: () => note("Iterations and time steps as stored. Residual histories are not stored in the results."),
    mesh: () => `${field("Quality measure", select("mesh.measure", MEASURES.map((m) => [m[0], m[1]]), S.mesh.measure, "wbe-mesh-measure"))}
${field("Worst elements highlighted", input("mesh.count", S.mesh.count, { type: "number", extra: 'min="1" max="50"' }))}${note("Measured shapes only; no pass or fail limit is applied, and shape does not show solution accuracy.")}`,
    compare() {
      if (S.runIds.length !== 2) return note("Choose a baseline and a comparison run above.");
      const b = infos.get(S.runIds[1]), loads = info()?.heat_flows || [];
      return `${field("Quantity", select("contour.quantity", quantityList(), S.contour.quantity, "wbe-compare-quantity"))}
${b ? field("Comparison step", select("stepB", [["", "match the time"], ...b.steps.map((_, k) => [k, stepLabel(b.steps, k, S.timeUnit)])], S.stepB, "wbe-compare-step")) : ""}
<fieldset><legend>Heat flows to compare</legend>${multi("compare.loads", loads, S.compare.loads)}</fieldset>
${note("Named probes are compared too. Every difference is comparison minus baseline.")}`;
    },
    export() {
      const e = S.export, list = [...chartStore.keys()];
      const fieldsList = quantityList();
      return `<fieldset><legend>Data</legend>${field("Steps", select("export.steps", [["current", "shown step"], ["all", "all steps"], ["selected", "listed steps"]], e.steps, "wbe-export-steps"))}
${e.steps === "selected" ? field("Step numbers, e.g. 0, 3, 5-8", input("export.list", e.list)) : ""}
<div class="wbe-row">${button("export", "Nodal CSV", { id: "wbe-export-nodal-csv", arg: "nodal_csv" })}${button("export", "VTU", { id: "wbe-export-vtu", arg: "vtu" })}</div></fieldset>
<fieldset><legend>Images and animation</legend><div class="wbe-row">${field("Image format", select("export.image", [["png", "PNG"], ["svg", "SVG"]], e.image, "wbe-export-image-format"))}${field("dpi", input("export.dpi", e.dpi, { type: "number", extra: 'min="50" max="600"' }))}</div>
<div class="wbe-row">${field("Width [in]", input("export.width", e.width))}${field("Height [in]", input("export.height", e.height))}</div>
<div class="wbe-row">${button("export", "Contour image", { id: "wbe-export-contour", arg: "contour_image" })}</div>
${S.contour.colormap === "viridis" ? "" : note("Exported images use viridis; other colormaps are for the screen.")}
<div class="wbe-row">${field("Animation", select("export.animation", [["gif", "GIF"], ["mp4", "MP4"]], e.animation, "wbe-export-animation-format"))}${field("Frames per second", input("export.fps", e.fps, { type: "number", extra: 'min="0.5" max="60" step="0.5"' }))}</div>
${D.ffmpeg && !D.ffmpeg.available ? `<p class="wbe-note" data-testid="wbe-export-ffmpeg">${esc(D.ffmpeg.message)}</p>` : ""}
${button("export", "Animate quantity over the chosen steps", { id: "wbe-export-animation", arg: "animation", off: e.animation === "mp4" && D.ffmpeg?.available === false })}
${note('Animations use "Steps" above; choose all steps for the whole run.')}</fieldset>
<fieldset><legend>Charts</legend>${list.length ? `${field("Chart", select("export.chart", list.map((n) => [n, n]), e.chart, "wbe-export-chart"))}<div class="wbe-row">${button("export", "Chart image", { id: "wbe-export-chart-image", arg: "chart_image" })}${button("export", "Chart CSV", { id: "wbe-export-chart-csv", arg: "chart_csv" })}</div>` : note("Plot a path, history or other chart first.")}</fieldset>
<fieldset><legend>HTML report of the shown step</legend>${fieldsList.map(([v, l]) => check("export.fields", l, e.fields.includes(v), { list: v, id: `wbe-export-field-${v}` })).join("")}${button("export", "HTML report", { id: "wbe-export-report", arg: "report_html" })}</fieldset>`;
    },
  };

  function viewsHtml() {
    return `<details${S.viewsOpen ? " open" : ""}><summary data-act="views-toggle" data-testid="wbe-views">Named plots (${(D.views || []).length})</summary>
<div class="wbe-row">${field("Name", input("viewName", S.viewName, { id: "wbe-view-name" }))}${button("view-save", "Save plot")}</div>
${(D.views || []).map((v) => `<div class="wbe-row wbe-item"><span>${esc(v.name)} <small>${esc(v.kind)} · ${esc(v.settings?.run_ids?.join(", "))}</small></span>${button("view-open", "Open", { id: `wbe-view-open-${v.name}`, arg: v.name })}${button("view-rename", "Rename", { id: `wbe-view-rename-${v.name}`, arg: v.name })}${button("view-delete", "Delete", { id: `wbe-view-delete-${v.name}`, arg: v.name })}</div>`).join("")}
${errors.views ? `<p class="wbe-error" role="alert">${esc(errors.views)}</p>` : ""}</details>`;
  }

  /* ---------------- lower panel: tables and charts */

  const chart = (name, spec) => {
    charts.push({ name, spec: { id: name.replace(/\W+/g, "-"), ...spec } });
    chartStore.set(name, spec);
    return `<div data-wbe-chart="${charts.length - 1}" data-testid="wbe-chart-${esc(name.replace(/\W+/g, "-"))}"></div>`;
  };

  const outputs = {
    contour() {
      const f = D.field;
      if (!f) return "";
      const r = D.range;
      return `<p data-testid="wbe-field-facts">${esc(f.label)} · ${esc(stepLabel(steps(), f.step, S.timeUnit))} · min ${esc(shown({ value: f.min, unit: f.unit }))}${f.min_at ? ` at ${esc(at(...f.min_at))}` : ""} · max ${esc(shown({ value: f.max, unit: f.unit }))}${f.max_at ? ` at ${esc(at(...f.max_at))}` : ""}</p>
${r ? note(`Color scale ${fmt(r.min)} to ${fmt(r.max)} ${f.unit}, ${r.why}.`) : ""}`;
    },
    probes() {
      const rows = [];
      for (const { probe, result, error } of D.probes || []) {
        if (!result) {
          rows.push([probe.name, at(probe.x_m, probe.y_m), "—", "—", error || "no value"]);
          continue;
        }
        const where = at(result.x_m, result.y_m);
        if (result.temperature) rows.push([probe.name, where, `node ${result.node}`, "temperature", shown(result.temperature)]);
        for (const side of result.sides) {
          for (const [q, v] of Object.entries(side.values)) rows.push([probe.name, where, side.part_name, q.replace(/_/g, " "), `${shown(v)}${v.element_range ? ` (elements ${fmt(v.element_range[0])} to ${fmt(v.element_range[1])})` : ""}`]);
        }
      }
      const interfaces = (D.probes || []).filter((o) => o.result?.interface).map((o) => o.probe.name);
      return rows.length ? `${interfaces.length ? note(`${interfaces.join(", ")}: on an interface; each side is listed with its part.`) : ""}${table("probes", ["Probe", "Location", "Part", "Quantity", "Value"], rows)}` : note("No probes yet.");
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
      const byUnit = new Map();
      for (const s of h.series) byUnit.set(s.unit, [...(byUnit.get(s.unit) || []), s]);
      return [...byUnit].map(([unit, list]) => chart(byUnit.size > 1 ? `history ${unit}` : "history", {
        title: `${(HISTORY_TYPES.find((t) => t[0] === h.type) || [h.type, h.type])[1]} history`, x_label: `Time [${h.time_unit}]`,
        y_label: list.length === 1 ? `${list[0].name} [${unit}]` : `Value [${unit}]`,
        series: list.map((s) => ({ label: s.name, x: h.times, y: s.values, x_unit: h.time_unit, y_unit: unit })),
        markers: steps()[stepIndex()] && h.times.length > 1 ? [{ x: h.times[stepIndex()], label: "shown" }] : [],
      })).join("");
    },
    heat() {
      const { heat_flows: q, contacts: c, films: f, energy: e } = D;
      let out = q ? `<p data-testid="wbe-heat-step">${esc(stepLabel(steps(), q.step, S.timeUnit))}</p>` : "";
      if (q) out += `<h4>Reactions and heat flows</h4>${note(`Sign convention: ${q.convention}.`)}${table("heat-flows", ["Condition or load", "Heat"], q.flows.map((x) => [x.name, shown(x)]))}`;
      if (c) {
        out += `<h4>Contacts</h4>${c.contacts.length ? table("contacts", ["Contact", "Transferred heat", "Sign", "Side", "Mean T", "Min T", "Max T", "Note"],
          c.contacts.flatMap((x) => (x.sides.length ? x.sides : [null]).map((s) => [x.name, shown(x.heat), x.convention, s?.part_name ?? "—", shown(s?.mean), shown(s?.min), shown(s?.max), x.reason || ""]))) : note("No contacts in this run.")}`;
      }
      if (f) out += `<h4>Films</h4>${f.films.length ? table("films", ["Name", "Type", "h", "Wall T", "Fluid T", "Heat", "Note"], f.films.map((x) => [x.name, x.type, shown(x.h), shown(x.wall_temperature), shown(x.fluid_temperature), shown(x.heat), x.reasons.join("; ")])) : note("No convection films.")}`;
      if (e) out += `<h4>Energy balance</h4>${note(e.convention)}${table("energy", ["Term", "Value"], Object.entries(e.terms).map(([k, v]) => [k.replace(/_/g, " "), shown(v)]))}`;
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
      const row = (name, r, unit) => [name, shown({ value: r.baseline, unit }), shown({ value: r.comparison, unit }),
        r.delta === null ? `not given: ${r.reason}` : shown({ value: r.delta, unit: unit === c.unit ? c.delta_unit : unit })];
      return `<p data-testid="wbe-compare-facts">Baseline ${esc(c.baseline.run_id)} step ${esc(c.baseline.step)} (t = ${esc(fmt(c.baseline.time_s / TIME[S.timeUnit]))} ${esc(S.timeUnit)}) · comparison ${esc(c.comparison.run_id)} step ${esc(c.comparison.step)} (t = ${esc(fmt(c.comparison.time_s / TIME[S.timeUnit]))} ${esc(S.timeUnit)})</p>
${c.compatible ? "" : `<p class="wbe-error" data-testid="wbe-compare-reason">No differences: ${esc(c.reason)}</p>`}
${table("compare", ["Item", "Baseline", "Comparison", "Comparison minus baseline"], [row("Minimum", c.min, c.unit), row("Maximum", c.max, c.unit),
    ...c.probes.map((p) => row(`Probe ${p.name}`, p, c.unit)), ...c.loads.map((l) => row(`Heat ${l.name}`, l, l.unit))])}`;
    },
    export() {
      const t = D.trace;
      if (!t) return note("Each export lists its run, revision, step and SHA-256 here.");
      return `<h4>Last export</h4><div data-testid="wbe-trace">${table("trace", ["Item", "Value"], [["File", t.name], ["Bytes", t.bytes], ["Run id", t.run_id], ["Revision", t.revision], ["Step", t.step ?? "—"], ["SHA-256", t.sha256]])}</div>${[t.notes || []].flat().map(note).join("")}`;
    },
  };

  /* ---------------- render */

  function put(name, html) {
    if (cache[name] === html) return;
    cache[name] = html;
    regions[name].innerHTML = html;
  }

  function render() {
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
    const html = info() ? (outputs[s]?.() || "") : note(S.runIds.length ? "No readable results for this run." : "Choose a run to evaluate.");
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
      const size = e.width !== "" || e.height !== "" ? { size_in: [+e.width, +e.height] } : {};
      const look = { quantity: NATIVE[c.quantity], levels: Math.round(+c.levels) || 12, banded: c.banded, extrema: c.extrema, mesh_overlay: c.mesh, cmap: "viridis", dpi: +e.dpi, ...size };
      if (kind === "nodal_csv" || kind === "vtu") body = { run_id: id, steps: picked() };
      else if (kind === "report_html") body = { run_id: id, step: stepIndex(), fields: e.fields.map((f) => NATIVE[f]) };
      else if (kind === "chart_image" || kind === "chart_csv") {
        const name = chartStore.has(e.chart) ? e.chart : chartStore.keys().next().value, spec = chartStore.get(name);
        // nulls are sent as they are, so that the exported chart keeps its gaps
        const series = spec.series.map(({ label, x, y, x_unit, y_unit }) => ({ label, x, y, x_unit, y_unit }));
        body = kind === "chart_csv" ? { run_id: id, series, name }
          : { run_id: id, series, title: spec.title, x_label: spec.x_label.replace(/ \[.*\]$/, ""), y_label: spec.y_label.replace(/ \[.*\]$/, ""), fmt: e.image, dpi: +e.dpi, ...size };
      } else {
        body = { run_id: id, ...look };
        if (kind === "contour_image") Object.assign(body, { step: stepIndex(), fmt: e.image });
        else Object.assign(body, { steps: picked(), fmt: e.animation, fps: +e.fps });
        const bounds = {};
        if (D.range?.why?.startsWith("common") || (c.range === "all" && D.range)) Object.assign(bounds, { vmin: D.range.min, vmax: D.range.max });
        else if (c.range === "manual") Object.assign(bounds, { vmin: c.min, vmax: c.max });
        for (const [key, value] of Object.entries(bounds)) {
          if (value === "" || value === null) continue;
          const unit = D.field?.unit;
          if (unit === "K" || unit === "K/m" || unit === "W/m^2") body[key] = +value;
          else {
            const quantity = c.quantity === "temperature" ? "temperature" : c.quantity.startsWith("flux") ? "heat_flux" : null;
            if (!quantity) throw new Error(`A color range in ${unit} cannot be exported; use the automatic range.`);
            const got = await req("export", token, "tools/convert", { value: +value, quantity, from: unit, to: quantity === "temperature" ? "K" : "W/m^2", difference: false });
            if (got === STALE || !got) return render();
            body[key] = got.si ?? got.value;
          }
        }
      }
    } catch (x) {
      errors.export = x.message;
      return render();
    }
    const revision = runOf(id)?.revision;
    const got = await req("export", token, `export/${kind}`, body);
    if (got === STALE) return;
    if (got?.file) {
      ctx.download?.(got.file);
      const t = got.trace || {};
      D.trace = { name: got.file.name, bytes: got.file.bytes, sha256: got.file.sha256, run_id: t.run_id ?? id, revision: t.revision ?? revision, step: t.steps ? t.steps.join(", ") : t.step, notes: got.notes };
      ctx.notify?.(`Exported ${got.file.name}`);
    }
    render();
  }

  const settings = () => ({ run_ids: [...S.runIds], view: S.view, step: S.step, stepB: S.stepB, lenUnit: S.lenUnit, timeUnit: S.timeUnit,
    ...JSON.parse(JSON.stringify({ contour: S.contour, probe: S.probe, path: S.path, history: S.history, flow: S.flow, mesh: S.mesh, compare: S.compare })) });

  function apply(saved) {
    for (const [k, v] of Object.entries(saved || {})) {
      if (k === "run_ids" || k === "runIds") S.runIds = [...v];
      else if (v && typeof v === "object" && !Array.isArray(v) && S[k]) Object.assign(S[k], JSON.parse(JSON.stringify(v)));
      else if (k in S) S[k] = v;
    }
  }

  /* ---------------- events */

  function pick(multiple, done) {
    canvas?.startPick({ dim: 0, mode: "coordinate", multi: multiple, initial: [], onFinish: done, onCancel: () => paintCanvas() });
  }

  const actions = {
    section(id) {
      if (S.section === id) return undefined;
      S.section = id;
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
    "probe-pick": () => pick(false, (pts) => (pts[0] ? addProbe({ x_m: pts[0].x_m, y_m: pts[0].y_m }) : null)),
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
      const next = S.viewName.trim(), view = D.views.find((v) => v.name === name);
      if (!view || !next || next === name) {
        errors.views = "Type the new name in the name box, then choose Rename.";
        return render();
      }
      return loadViews({ action: "rename", view: { ...view, new_name: next } });
    },
    "view-delete": (name) => loadViews({ action: "delete", view: D.views.find((v) => v.name === name) }),
    async "view-open"(name) {
      const view = D.views.find((v) => v.name === name);
      if (!view) return;
      stop();
      S = { ...defaultState(units()), viewsOpen: true, viewName: view.name };
      apply(view.settings);
      S.section = SECTIONS.some(([id]) => id === view.kind) ? view.kind : "contour";
      const missing = S.runIds.filter((id) => !runOf(id));
      await setRuns(S.runIds);
      if (missing.length) {
        errors.run = `The plot was saved for run ${missing.join(", ")}, which is not available.`;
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
    const parts = k.split("."), target = parts.length > 1 ? S[parts[0]] : S, key = parts[parts.length - 1];
    if (el.dataset.item !== undefined) {
      const item = el.dataset.item, on = k === "contour.hidden" ? !el.checked : el.checked;
      target[key] = on ? [...new Set([...target[key], item])] : target[key].filter((v) => v !== item);
    } else target[key] = value;
    if (k === "contour.quantity") {
      for (const s of ["contour", "compare"]) seq.next(s);
      D.field = D.compare = null;
      S.contour.min = S.contour.max = "";
      return reload();
    }
    if (["contour.averaging", "contour.hidden", "contour.common", "contour.range", "contour.vectors", "contour.arrows"].includes(k)) return reload();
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
    if (act === "views-toggle") event.preventDefault?.();
    return actions[act]?.(el.dataset.arg);
  };
  const onChange = (event) => (event.target.dataset?.k ? changed(event.target.dataset.k, event.target) : undefined);
  // typing only stores the text; "change" and buttons act on it
  const onInput = (event) => {
    const el = event.target, k = el.dataset?.k;
    if (!k || el.type === "checkbox" || el.type === "range" || k === "step" || k.startsWith("run.") || k === "view" || k === "gotoTime" || el.tagName === "SELECT") return;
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
  render();

  return {
    async show(run_ids, facts) {
      D.facts = facts;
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
      return setRuns(S.runIds);
    },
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
      canvas?.setVisibility?.({ symbols: true, hiddenParts: [] });
      canvas?.setField(null, {});
      canvas?.setVectors(null, {});
      canvas?.setMesh(null);
      canvas?.setOverlays({});
    },
    destroy() {
      this.hide();
      for (const c of mounted) c.destroy();
      for (const [type, fn] of listeners) host.removeEventListener?.(type, fn);
      host.innerHTML = lowerHost.innerHTML = "";
    },
  };
}
