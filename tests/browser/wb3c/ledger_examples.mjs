// Ledger C08.6: every catalog example is started, saved, solved and evaluated through the page,
// and compared with the reference of its own verification case (examples/vNN_*.py).
// Usage: node tests/browser/wb3c/ledger_examples.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT [1|2|V-05,V-16]
// One server runs one job at a time, so the catalog can be run as two halves.
import { readFileSync } from "node:fs";
import { BASE, REPO, check, finish, serve, sleep, tab, W } from "./lib.mjs";
import { evaluate, openExample, probe, py, read, save, solve, text, waitText } from "./help_files.mjs";

const SIGMA = 5.670374419e-8;
const K = 50, RHO = 7800, CP = 500, ALPHA = K / (RHO * CP);
const bisect = (f, a, b) => { for (let i = 0; i < 200; i += 1) { const m = (a + b) / 2; if (f(a) * f(m) <= 0) b = m; else a = m; } return (a + b) / 2; };
const erf = (x) => { let s = x, t = x; for (let n = 1; n < 80; n += 1) { t *= -x * x / n; s += t / (2 * n + 1); } return (2 / Math.sqrt(Math.PI)) * s; };
const seriesSquare = (x, y) => {
  let s = 0;
  for (let n = 1; n < 200; n += 2) s += (2 / n) * Math.sin(n * Math.PI * x) * Math.exp(n * Math.PI * (y - 1)) * ((1 - Math.exp(-2 * n * Math.PI * y)) / (1 - Math.exp(-2 * n * Math.PI)));
  return 300 + 100 * (2 / Math.PI) * s;
};
const slab17 = (xl, fo) => {
  const bi = 500 * 0.05 / K;
  let s = 0;
  for (let n = 1; n <= 20; n += 1) {
    const z = bisect((v) => v * Math.tan(v) - bi, (n - 1) * Math.PI + 1e-12, (n - 0.5) * Math.PI - 1e-12);
    s += (4 * Math.sin(z)) / (2 * z + Math.sin(2 * z)) * Math.exp(-z * z * fo) * Math.cos(z * xl);
  }
  return 300 + 100 * s;
};
/** rho c V dT/dt = -eps sigma A (T^4 - 300^4), RK4 (V-20). */
const radiative = (end) => {
  const C = RHO * CP * 1e-4, f = (T) => -0.8 * SIGMA * 0.04 * (T ** 4 - 300 ** 4) / C;
  let T = 800; const n = 30000, dt = end / n;
  for (let i = 0; i < n; i += 1) { const a = f(T), b = f(T + dt * a / 2), c = f(T + dt * b / 2), d = f(T + dt * c); T += dt * (a + 2 * b + 2 * c + d) / 6; }
  return T;
};
const fin = (x) => {
  const m = Math.sqrt(2 * 50 / (200 * 0.004)), r = 50 / (m * 200);
  return 300 + 100 * (Math.cosh(m * (0.1 - x)) + r * Math.sinh(m * (0.1 - x))) / (Math.cosh(m * 0.1) + r * Math.sinh(m * 0.1));
};
const annulus = (r) => 400 - 100 * Math.log(r / 0.05) / Math.log(2);
const lumped = (t) => 300 + 100 * Math.exp(-t / (RHO * CP * 1e-4 / (20 * 0.04)));
const layers = (hc) => { const q = 100 / (0.001 + 0.01 + (hc ? 1 / hc : 0)); return { q, a: 400 - q * 0.001, b: 400 - q * 0.001 - (hc ? q / hc : 0) }; };

/**
 * Reference points per case: [x m, y m, expected K, time s or null, side index]. ``rel`` is the
 * relative tolerance of the case (``abs`` in K where the case states one).
 */
const CASES = {
  "V-01": { rel: 1e-10, at: [[0.03, 0.005, 370], [0.07, 0.005, 330]], heat: ["hot", 50 * 100 / 0.1 * 0.01, 1e-10] },
  "V-02": { rel: 1e-10, at: [[0.1, 0.005, 300 + 100 / 1.2]] },
  "V-03": { rel: 1e-3, at: [[0.05, 0.005, 300 + 1e6 / 100 * 0.05 * 0.05]] },
  "V-04": { rel: 1e-10, at: [[0, 0.005, 300 + 5000 * 0.1 / 50]] },
  "V-05": { rel: 1e-3, at: [[0.075, 0.0025, annulus(0.075)]] },
  "V-06": { rel: 2e-3, at: [[0.075 / Math.SQRT2, 0.075 / Math.SQRT2, annulus(0.075)]] },
  "V-07": { rel: 1e-3, at: [[0, 0.0025, 300 + 1e6 * 0.05 / 1000 + 1e6 * 0.0025 / 200]] },
  "V-08": { rel: 5e-3, at: [[0.05, 0.002, fin(0.05)], [0.1, 0.002, fin(0.1)]] },
  "V-09": { rel: 1e-3, at: [[0.5, 0.5, seriesSquare(0.5, 0.5)], [0.5, 0.75, seriesSquare(0.5, 0.75)]] },
  "V-10": { abs: 0.15, at: [[0.6, 0.2, 18.3 + 273.15]] },
  "V-11": { rel: 1e-10, at: [[0.05, 0.005, layers(0).a]] },
  "V-12": { rel: 1e-3, at: [[0.5, 0.5, 300 + 12.5 + 7.5 + 5]], note: "the case states a tolerance for quadratic elements only; the example is linear" },
  "V-13": { rel: 1e-4, at: [[0.05, 0.005, 300 + (-1 + Math.sqrt(1 + 2 * 0.01 * (100 + 0.01 * 1e4 / 2) / 2)) / 0.01]] },
  "V-14": { abs: 0.1, at: [[0.1, 0.005, 927.0]], also: [[0.1, 0.005, bisect((t) => 55.6 * (1000 - t) / 0.1 - 0.98 * SIGMA * (t ** 4 - 300 ** 4), 300, 1000), "balance root"]] },
  "V-15": { rel: 1e-5, at: [[0.1, 0.005, null]], python: "import sys;sys.path.insert(0,'examples');import v15_natural_convection as m;print(repr(float(m.root())))" },
  "V-16": { rel: 1e-4, at: [[0.005, 0.005, lumped(487.5), 487.5], [0.005, 0.005, lumped(1462.5), 1462.5]] },
  "V-17": { rel: 2e-3, at: [[0, 0.0025, slab17(0, 0.2), 39], [0.05, 0.0025, slab17(1, 0.2), 39], [0, 0.0025, slab17(0, 1), 195], [0.05, 0.0025, slab17(1, 1), 195]] },
  "V-18": { rel: 1e-2, at: [0.01, 0.02].map((x) => [x, 0.0025, 400 - 100 * erf(x / (2 * Math.sqrt(ALPHA * 30))), 30]) },
  "V-19": { abs: 0.3, at: [[0.08, 0.005, 36.6 + 273.15, 32]] },
  "V-20": { rel: 2e-3, at: [[0.005, 0.005, radiative(750), 750], [0.005, 0.005, radiative(3000), 3000]] },
  "V-21": { rel: 1e-4, at: [[0.005, 0.005, lumped(487.5), 487.5]], note: "the shipped step size; the order is checked separately" },
  "V-27": { rel: 1e-6, outlet: { file: "v27_stream_constant_wall.tfea", of: (mcp) => 350 - 50 * Math.exp(-1000 * 1 / mcp) } },
  "V-28": { rel: 1e-6, outlet: { file: "v28_stream_constant_flux.tfea", of: (mcp) => 300 + 5000 * 1 / mcp }, wall: [0.75, 500, 5000] },
  "V-29": { balance: 290 },
  "V-32": { rel: 1e-3, at: [[0.5, 0.5, 350], [0.25, 0.25, 325]] },
  "V-35": { rel: 1e-9, contact: layers(2000) },
};

const waterCp = (T) => Number(py(["-c", `from thermalfea.materials import library;print(repr(float(library.fluid('Water').props(${T}).cp)))`]).trim());
const want = process.argv[8] || "";
await serve();
const h = await tab();
const c = h.c;
const num = (v) => Number(v.toPrecision(10));

async function compare(id, spec, run) {
  const info = await read(h, "result/info", { run_id: run });
  const stepAt = (t) => info.steps.find((s) => Math.abs(s.time_s - t) < 1e-6 * Math.max(1, t))?.index;
  const judge = (name, got, expected) => {
    const tol = spec.abs ?? spec.rel * Math.abs(expected);
    const ok = Number.isFinite(got) && Math.abs(got - expected) <= tol;
    const info_ = { computed: got, reference: expected, tolerance: num(tol) };
    check(`C08.6 ${id} ${name}: ${num(got)} against ${num(expected)}`, ok, info_);
    table.push({ id, quantity: name, computed: num(got), reference: num(expected), tolerance: num(tol), ok, note: spec.note });
  };
  if (spec.python) { const ref = Number(py(["-c", spec.python]).trim()); spec.at = spec.at.map((p) => [p[0], p[1], ref]); }
  for (const [x, y, expected, time] of spec.at || []) {
    const step = time === undefined ? undefined : stepAt(time);
    if (time !== undefined && step === undefined) { check(`C08.6 ${id} stored step at ${time} s`, false, info.steps.map((s) => s.time_s).slice(0, 8)); continue; }
    const [t] = await probe(h, run, x, y, step);
    if (t.unit !== "K") check(`C08.6 ${id} temperatures are reported in K`, false, t.unit);
    judge(`T(${num(x)}, ${num(y)})${time === undefined ? "" : ` at ${time} s`} K`, t.value, expected);
  }
  for (const [x, y, expected, label] of spec.also || []) judge(`T(${x}, ${y}) K, ${label}`, (await probe(h, run, x, y))[0].value, expected);
  if (spec.heat) {
    const [name, watts, rel] = spec.heat;
    const got = (await read(h, "result/heat_flows", { run_id: run })).flows.find((f) => f.name === name)?.value_W;
    spec.rel = rel;
    judge(`heat through ${name} W`, got, watts);
  }
  if (spec.outlet) {
    // The shipped file keeps the mass flow of the original program's example (today's script
    // gives a slightly different one), so the case's formula is evaluated with the STORED mass
    // flow and c_p of water at the inlet temperature (300 K), as the stream equations take it.
    // The tolerance stays the case's 1e-6: the stream scheme is exact for these two cases.
    const model = JSON.parse(readFileSync(`${REPO}/src/thermalfea/gui/examples/${spec.outlet.file}`, "utf8"));
    const s = (await read(h, "result/streams", { run_id: run })).streams[0];
    judge("stream outlet temperature K (stored mass flow, c_p at 300 K)", s.T_out.value, spec.outlet.of(model.streams[0].mass_flow.value * waterCp(300)));
  }
  if (spec.wall) {
    const [x, hc, q] = spec.wall;
    const curves = await read(h, "result/stream_curves", { run_id: run, stream: "coolant" });
    const { s_m, T } = curves.fluid;
    const i = s_m.findIndex((s) => s >= x);
    const fluid = T[i - 1] + (T[i] - T[i - 1]) * (x - s_m[i - 1]) / (s_m[i] - s_m[i - 1]);
    const wall = (await probe(h, run, x, 0))[0].value;
    spec.rel = 1e-2;
    judge(`wall minus fluid at x = ${x} m, K (q/h)`, wall - fluid, q / hc);
  }
  if (spec.balance) {
    const cp = waterCp(spec.balance);
    const streams = (await read(h, "result/streams", { run_id: run })).streams;
    const names = new Set(streams.map((s) => s.name));
    const boundary = (await read(h, "result/heat_flows", { run_id: run })).flows.filter((f) => !names.has(f.name)).map((f) => f.value_W);
    const carried = streams.map((s) => s.mass_flow.value * cp * (s.T_in.value - s.T_out.value));
    const total = [...boundary, ...carried].reduce((a, b) => a + b, 0);
    const scale = Math.max(...[...boundary, ...carried].map(Math.abs));
    const ok = Math.abs(total) / scale < 1e-8 && carried.reduce((a, b) => a + b, 0) < -1000;
    check(`C08.6 ${id} boundary heat plus stream enthalpy closes: ${num(total)} W of ${num(scale)} W`, ok, { boundary, carried });
    table.push({ id, quantity: "heat balance residual / largest term", computed: num(Math.abs(total) / scale), reference: 0, tolerance: 1e-8, ok });
  }
  if (spec.contact) {
    const sides = await probe(h, run, 0.05, 0.005);
    check(`C08.6 ${id} the interface has two side temperatures`, sides.length === 2, sides);
    const got = sides.map((s) => s.value).sort((a, b) => b - a);
    judge("interface temperature, hot side K", got[0], spec.contact.a);
    judge("interface temperature, cold side K", got[1], spec.contact.b);
  }
}

const table = [];

/** Open one object in the Model Explorer and give its fields new values. */
async function edit(address, values) {
  const node = `wbp-node-${address}`;
  if (!(await h.vis(node))) await h.click("wbp-node-mesh:rules");
  await h.click(node);
  const before = (await h.replies("/api/study/model/edit")).length;
  for (const [field, value] of Object.entries(values)) {
    if (await h.ev(`!!document.querySelector('[data-testid="wbp-field-${field}"]')?.closest('details:not([open])')`)) await h.click('[data-testid="wbp-advanced"] > summary');
    await h.type(`wbp-field-${field}`, value);
  }
  await h.wait(`window.__got.filter(g=>g[0].endsWith('model/edit')).length>=${before + Object.keys(values).length}`, 15000);
  const last = (await h.replies("/api/study/model/edit")).at(-1);
  if (last.status !== 200) throw new Error(`${address} refused: ${last.data.error}`);
}
/** Save revision ``rev`` of a changed model, solve it and read one temperature. */
async function again(rev, at, time) {
  await save(h, rev);
  await solve(h, 90000, rev);
  await h.click("sx-view-results"); // the earlier run stays selected otherwise
  await waitText(h, "wbe-run-facts-0", `/revision r${rev} /`, 30000);
  const facts = await text(h, '[data-testid="wbe-run-facts-0"]');
  if (!facts.includes(`revision r${rev} `)) throw new Error(`Evaluate does not show r${rev}: ${facts}`);
  const run = (await h.replies("/api/study/results")).at(-1).data.runs.find((r) => r.revision === rev && r.eligible).run_id;
  const step = time === undefined ? undefined : (await read(h, "result/info", { run_id: run })).steps.find((s) => Math.abs(s.time_s - time) < 1e-6 * time).index;
  return (await probe(h, run, ...at, step))[0].value;
}
/** V-32 is about the mesh: halve the divisions twice; the center error of linear cells falls by 4. */
async function meshOrder(run) {
  const at = [0.5, 0.5];
  const errors = [Math.abs((await probe(h, run, ...at))[0].value - 350)];
  for (const [rev, n] of [[2, 20], [3, 10]]) {
    await h.click("sx-stage-define");
    for (const side of ["bottom", "top", "left", "right"]) await edit(`meshrule:curve_divisions:${side}`, { divisions: n });
    await edit("mesh:settings", { global_size: 1 / n });
    errors.push(Math.abs((await again(rev, at)) - 350));
  }
  const ratios = [errors[1] / errors[0], errors[2] / errors[1]];
  check(`C08.6 V-32 the error falls as h² when the mesh is refined: ${num(ratios[0])} and ${num(ratios[1])} for h halved`, ratios.every((r) => r > 3.7 && r < 4.3), { errors_K_at_h_025_05_1: errors });
  table.push({ id: "V-32", quantity: "center error at h = 0.025, 0.05, 0.1 m [K]", computed: errors.map(num).join(", "), reference: "ratio 4", tolerance: "3.7 to 4.3", ok: ratios.every((r) => r > 3.7 && r < 4.3) });
}
/** V-21 is about the time step: dt, dt/2, dt/4 of the case (the file holds dt/4), theta = 1/2. */
async function timeOrder(run) {
  const at = [0.005, 0.005], end = 487.5, dt = end / 800; // dt/4 of the case, as shipped
  const t = { 1: await (async () => { const s = (await read(h, "result/info", { run_id: run })).steps.find((x) => Math.abs(x.time_s - end) < 1e-3); return (await probe(h, run, ...at, s.index))[0].value; })() };
  for (const [rev, k] of [[2, 2], [3, 4]]) {
    await h.click("sx-stage-define");
    await edit("analysis:settings", { initial_dt: k * dt });
    t[k] = await again(rev, at, end);
  }
  const order = Math.log2(Math.abs(t[4] - t[2]) / Math.abs(t[2] - t[1]));
  check(`C08.6 V-21 observed time-stepping order ${num(order)} (theta = 1/2: 2 within 0.15)`, Math.abs(order - 2) < 0.15, t);
  table.push({ id: "V-21", quantity: "observed order in time", computed: num(order), reference: 2, tolerance: 0.15, ok: Math.abs(order - 2) < 0.15 });
}
try {
  await c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-files-new", 20000);
  const list = await h.ev(`fetch('/api/live/status').then(r=>r.json()).then(s=>fetch('/api/study/files/examples',{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':s.csrf_token},body:'{}'})).then(r=>r.json()).then(d=>d.examples)`);
  check("C08.6 every catalog example has a reference here", list.length === Object.keys(CASES).length && list.every((e) => CASES[e.id]), list.map((e) => e.id).filter((i) => !CASES[i]));
  const ids = list.map((e) => e.id);
  const half = Math.ceil(ids.length / 2);
  const chosen = want === "1" ? ids.slice(0, half) : want === "2" ? ids.slice(half) : want ? want.split(",") : ids;
  for (const id of chosen) {
    try {
      await openExample(h, id);
      const draft = await h.txt("sx-draft");
      check(`C08.6 ${id} opens as an unsaved, editable copy`, /Unsaved/.test(draft) && /Editing here/.test(await h.txt("sx-access")), draft);
      await save(h);
      await solve(h);
      const run = await evaluate(h);
      const facts = await text(h, '[data-testid="wbe-run-facts-0"]');
      check(`C08.6 ${id} saved r1, solved and shown in Evaluate`, /r1/.test(facts) && !!run, facts);
      await compare(id, CASES[id], run);
      if (id === "V-32") await meshOrder(run);
      if (id === "V-21") await timeOrder(run);
      if (["V-05", "V-35", "V-27"].includes(id)) { await sleep(500); await h.shot(`C08.6-${id}`); }
    } catch (e) {
      await h.shot(`error-${id}`);
      check(`C08.6 ${id} journey: ${e.message}`, false, { banner: await h.txt("sx-banner"), refused: (await h.refused()).slice(-2) });
      await c.send("Page.navigate", { url: `${BASE}/study.html` });
      await h.waitId("sx-studies", 20000);
      await sleep(600);
    }
  }
  check("C08.6 the page does not scroll after the examples", await h.fits(), W);
} catch (e) {
  check(`C08.6 journey: ${e.message}`, false);
}
console.log("TABLE", JSON.stringify(table));
finish(h);
