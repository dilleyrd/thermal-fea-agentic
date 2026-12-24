// Ledger rows C30, C31, C32 and N02, history restore and named variants, in a real browser.
// Usage: node tests/browser/wb3c/ledger_run.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT [section,...]
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { BASE, OUT, REPO, ROOT, check, env, finish, serve, sleep, tab } from "./lib.mjs";
import { K, at, material, modelFile, rect, tools } from "./help_mesh.mjs";

const ONLY = process.argv[8];
const units = { op: "set_units", units: { length: "mm", temperature: "K" } };
const thick = { value: 10, unit: "mm" };
const sec = (v) => ({ value: v, unit: "s" });
const part = (name, geometry) => ({ op: "add_part", name, target: { geometry, dim: 2 }, material: "Solid", thickness: thick });
const hold = (T, id, x) => ({ op: "add_load", kind: "fixed_temperature", target: at(id, x), fields: { T: K(T) } });
const film = { op: "add_load", kind: "convection", target: { geometry: "plate", dim: 1 }, fields: { h: { value: 100, unit: "W/(m^2 K)" }, T_inf: K(300) } };
const transient = (end) => ({ op: "set_analysis", fields: { kind: "transient", end_time: sec(end) } });
const start = (T) => ({ op: "set_initial", kind: "uniform", value: K(T) });

// lumped cooling: tau = rho c V / (h A) = 2700 * 900 * 4e-6 / (100 * 8e-4) = 121.5 s, Bi = 5e-4
const TAU = 2700 * 900 * (0.02 * 0.02 * 0.01) / (100 * 4 * 0.02 * 0.01);
const block = (name, extra = [], end = 120) => modelFile(name, [units, rect("plate", 0, 0, 20, 20), material("Solid", { k: 1000, rho: 2700, cp: 900 }), part("Plate", "plate"), film, start(400), transient(end), ...extra]);
// Theory 6.1: the first step after loads switch on is backward Euler; the rest use theta.
const amp = (th, dt) => (1 - (1 - th) * dt / TAU) / (1 + th * dt / TAU);
const theta = (th, dt, n) => 300 + 100 * amp(1, dt) * amp(th, dt) ** (n - 1);
const fixed = (dt) => ({ op: "set_analysis", fields: { auto_timestep: false, initial_dt: sec(dt) } });

const linear = (name, extra = []) => modelFile(name, [units, rect("plate", 0, 0, 100, 40), material("Solid", { k: 50, rho: 2700, cp: 900 }), part("Plate", "plate"), hold(400, "plate", 0), hold(300, "plate", 100), ...extra]);
const twoParts = (name) => modelFile(name, [units, rect("left", 0, 0, 50, 40), rect("right", 50, 0, 50, 40), material("Solid", { k: 50, rho: 2700, cp: 900 }), part("Left part", "left"), part("Right part", "right"), hold(400, "left", 0), hold(300, "right", 100), transient(10), start(350)]);

await serve();
const h = await tab();
const t = tools(h);
await h.c.send("Page.navigate", { url: `${BASE}/study.html` });
await h.waitId("sx-create", 20000);
const round = (v, d = 3) => (typeof v === "number" ? +v.toFixed(d) : v);

/** A stored result, read through the route the Evaluate panels use, with this tab's own lease. */
async function read(route, body) {
  return h.ev(`(async()=>{const s=(await (await fetch('/api/live/status')).json()).csrf_token;
    const sent=window.__got.flatMap(g=>{let b=null; try{b=JSON.parse(g[2])}catch{}; const d=g[3]; return [b&&b.lease&&b.study_handle?b:null, d&&d.lease&&d.study?{lease:d.lease,study_handle:d.study.handle}:null]}).filter(Boolean).at(-1);
    const r=await fetch('/api/study/${route}',{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':s},body:JSON.stringify({study_handle:sent.study_handle,lease:sent.lease,...${JSON.stringify(body)}})});
    const d=await r.json(); return d.result??d})()`);
}
const info = (job) => read("result/info", { run_id: job.run_id });
const field = (job, step) => read("result/field", { run_id: job.run_id, quantity: "temperature", ...(step === undefined ? {} : { step }) });
const mean = (xs) => xs.reduce((a, b) => a + b, 0) / xs.length;

/** Set one field of an object in Properties, through its control. */
async function set(address, name, value) {
  await h.click("sx-stage-define");
  if (await h.vis("sx-tab-props")) await h.click("sx-tab-props");
  await t.node(address);
  await h.wait(`!!document.querySelector('[data-testid="wbp-field-${name}"]')`, 8000);
  const where = await h.ev(`(()=>{const e=document.querySelector('[data-testid="wbp-field-${name}"]'); if(!e) return null; const d=e.closest('details'); return {tag:e.tagName,type:e.type,checked:e.checked,shut:!!d&&!d.open,value:e.value}})()`);
  if (!where) throw new Error(`no field ${name} on ${address}: ${(await h.txt("sx-props")).slice(0, 300)}`);
  if (where.shut) await h.click('[data-testid="wbp-advanced"] > summary');
  if (where.type === "checkbox") { if (where.checked !== value) await t.edit(() => h.click(`wbp-field-${name}`)); return null; }
  return t.edit(() => (where.tag === "SELECT" ? h.choose(`wbp-field-${name}`, value) : h.type(`wbp-field-${name}`, value)));
}
const A = (name, value) => set("analysis:settings", name, value);
const solve = async (tag, ms) => { await t.save(tag); return t.run(ms); };
const stageSolve = async () => { await h.click("sx-stage-solve"); await h.wait(`!!document.querySelector('[data-testid="sx-plan"]')||!!document.querySelector('[data-testid="sx-run-error"]')`, 30000); };

const sections = {};

/* ---------------------------------------------------------------- C30 */
sections.controls = async () => {
  await t.importStudy(linear("Switch"));
  await t.node("analysis:settings");
  const steady = await h.txt("sx-props");
  await A("kind", "transient");
  await sleep(300);
  const now = await h.txt("sx-props");
  check("C30.1 switching to transient shows the time fields and asks for the end time", !/End time/.test(steady) && /End time/.test(now) && /Output steps/.test(now) && /enter the end time/.test(now), now.slice(0, 500));
  await h.shot("C30.1-transient");

  await t.importStudy(block("Cooling"));
  // four time controls, adaptive on
  await A("initial_dt", 2);
  await A("dt_min", 0.001);
  await A("dt_max", 15);
  let job = await solve("C30.5");
  let i = await info(job);
  const dts = i.steps.slice(1).map((s) => s.dt_s), last = i.steps.at(-1);
  check("C30.5 end time, first step and largest step are obeyed", Math.abs(last.time_s - 120) < 1e-9 && Math.abs(dts[0] - 2) < 1e-9 && Math.max(...dts) <= 15 + 1e-9 && Math.min(...dts) > 0.001, { end: last.time_s, first: dts[0], max: Math.max(...dts), steps: dts.length });
  check("C30.6 adaptive stepping (on by default) changes the step size", new Set(dts.map((d) => d.toFixed(3))).size > 1 && job.phase === "verified", dts.map((d) => round(d)));
  const adaptiveCount = dts.length;
  await A("time_tol", 0.001);
  job = await solve("C30.6 tolerance");
  i = await info(job);
  check("C30.6 a tighter time-step tolerance takes more steps", i.steps.length - 1 > adaptiveCount, { loose: adaptiveCount, tight: i.steps.length - 1 });
  await A("time_tol", 0.5);
  await A("dt_max", 60);
  await A("max_dT_per_step", 4);
  job = await solve("C30.6 limit");
  i = await info(job);
  const jumps = i.steps.slice(1).map((s, k) => 100 * (Math.exp(-i.steps[k].time_s / TAU) - Math.exp(-s.time_s / TAU)));
  check("C30.6 the largest temperature change per step (4 K) limits the steps", Math.max(...jumps) <= 4.4 && i.steps.length > 17, { largest_K: round(Math.max(...jumps)), steps: i.steps.length - 1 });
  await h.shot("C30.6-solved");
};

sections.theta = async () => {
  await t.importStudy(block("Theta", [fixed(30)]));
  for (const [name, th, lumped] of [["backward Euler", 1, false], ["Galerkin", 0.6666666667, false], ["Crank-Nicolson", 0.5, true], ["custom 0.6", 0.6, false]]) {
    if (th !== 1) await A("theta", th);
    await A("lumped_capacitance", lumped);
    const job = th === 1 ? await t.run() : await solve(`C30.7 ${name}`);
    const i = await info(job), f = await field(job);
    const want = theta(th, 30, 4), got = (f.min + f.max) / 2;
    check(`C30.7 ${name}${lumped ? ", lumped capacitance" : ""}: T(120 s) = ${round(want, 2)} K from four fixed 30 s steps`, i.steps.length === 5 && i.steps.slice(1).every((s) => Math.abs(s.dt_s - 30) < 1e-9) && Math.abs(got - want) < 0.05, { got: round(got, 4), want: round(want, 4), exact: round(300 + 100 * Math.exp(-120 / TAU), 4), steps: i.steps.length - 1 });
    if (th === 1) check("C30.6 adaptive off: the step is fixed at the first step", i.steps.length === 5 && i.steps.slice(1).every((s) => Math.abs(s.dt_s - 30) < 1e-9), i.steps.map((s) => s.dt_s));
  }
  await t.importStudy(block("Kept", [fixed(30), { op: "set_analysis", fields: { theta: 0.6 } }]));
  await t.node("analysis:settings");
  const text = await h.txt("sx-props");
  const shown = await h.ev(`document.querySelector('[data-testid="wbp-field-theta"]').value`);
  check("C30.7 a file with theta 0.6 opens with 0.6 kept and named as a changed setting", shown === "0.6" && /Time integration/.test(text), { shown, text: text.slice(0, 400) });
};

sections.output = async () => {
  await t.importStudy(block("Output", [fixed(10)], 100));
  let job = await t.run();
  let i = await info(job);
  check("C30.8 all steps: 11 stored states from 0 to 100 s", i.steps.length === 11 && i.steps.at(-1).time_s === 100, i.steps.map((s) => s.time_s));
  await A("output", "Every n-th step");
  await A("output_every", 5);
  job = await solve("C30.8 every");
  i = await info(job);
  check("C30.8 every 5th step: 0, 50 and 100 s", JSON.stringify(i.steps.map((s) => s.time_s)) === "[0,50,100]", i.steps.map((s) => s.time_s));
  await A("output", "At given times");
  await A("output_times", "30, 70");
  job = await solve("C30.8 times");
  i = await info(job);
  const times = i.steps.map((s) => +s.time_s.toFixed(6));
  check("C30.8 listed times 30 and 70 s are stored (with the start and end)", times.includes(30) && times.includes(70) && times.length <= 4, times);
  const f = await field(job, times.indexOf(30));
  check("C30.8 the stored state at 30 s is the backward Euler value", Math.abs((f.min + f.max) / 2 - theta(1, 10, 3)) < 0.05, { got: (f.min + f.max) / 2, want: theta(1, 10, 3) });
};

sections.initial = async () => {
  await t.importStudy(block("Start", [fixed(10)], 20));
  let job = await t.run();
  let f = await field(job, 0);
  check("C30.2 uniform initial temperature 400 K is the stored first state", Math.abs(f.min - 400) < 1e-9 && Math.abs(f.max - 400) < 1e-9, [f.min, f.max]);
  await set("initial:settings", "kind", "expression");
  await t.edit(() => h.type("wbp-field-value", "300 + 5000*x"));
  job = await solve("C30.2 expression");
  f = await field(job, 0);
  const off = Math.max(...f.nodes.map((n, k) => Math.abs(f.values[k] - (300 + 5000 * n[0]))));
  check("C30.2 the expression 300 + 5000*x sets the first state node by node (300 to 400 K)", off < 1e-6 && Math.abs(f.min - 300) < 1e-6 && Math.abs(f.max - 400) < 1e-6, { off, min: f.min, max: f.max });

  await t.importStudy(twoParts("Halves"));
  await set("initial:settings", "kind", "a value per part");
  await h.wait(`!!document.querySelector('[data-testid^="wbp-field-per_region-"]')`);
  const rows = await h.ev(`[...document.querySelectorAll('[data-testid^="wbp-field-per_region-"]')].map(e=>[e.dataset.testid,e.getAttribute('aria-label')])`);
  for (const [id, label] of rows) await t.edit(() => h.type(id, /Left/i.test(label) ? 380 : 320));
  job = await solve("C30.3");
  f = await field(job, 0);
  const side = (keep) => f.values.filter((_, k) => keep(f.nodes[k][0]));
  const L = side((x) => x > 0.001 && x < 0.045), R = side((x) => x > 0.055 && x < 0.099);
  check("C30.3 two parts start at their own temperatures, 380 and 320 K", rows.length === 2 && L.every((v) => Math.abs(v - 380) < 1e-6) && R.every((v) => Math.abs(v - 320) < 1e-6) && L.length > 3 && R.length > 3, { rows, left: [Math.min(...L), Math.max(...L)], right: [Math.min(...R), Math.max(...R)] });
  await h.shot("C30.3-parts");

  // from the last step of a results file: a steady solve of the same plate gives the file
  const before = new Set(resultFiles());
  await t.importStudy(linear("Source"));
  await t.run();
  const file = resultFiles().find((p) => !before.has(p));
  const hash = sha(file);
  await t.importStudy(linear("From results", [transient(20), fixed(10)]));
  await t.node("initial:settings");
  await t.edit(() => t.files('[data-testid="wbp-file-results"]', file));
  job = await solve("C30.4");
  f = await field(job, 0);
  const err = f.nodes ? Math.max(...f.nodes.map((n, k) => Math.abs(f.values[k] - (400 - 1000 * n[0])))) : NaN;
  check("C30.4 the steady result 400 - 1000 x is the first state of the transient; the source file is unchanged", job.phase === "verified" && err < 1e-6 && sha(file) === hash, { phase: job.phase, reason: job.reason, err });
  await set("mesh:settings", "global_size", 7);
  await t.save("C30.4 other mesh");
  await h.click("sx-stage-solve");
  await h.waitId("sx-run", 30000).catch(() => {});
  const enabled = await h.ev(`(()=>{const b=document.querySelector('[data-testid="sx-run"]'); return !!b&&!b.disabled})()`);
  if (enabled) job = await t.run();
  const said = await h.txt("sx-solve");
  check("C30.4 a results file on another mesh is refused with a readable reason", /mesh/i.test(said) && /(results|initial)/i.test(said) && (!enabled || job.phase !== "verified"), { enabled, phase: enabled ? job.phase : "not started", said: said.slice(0, 700) });
  await h.shot("C30.4-wrong-mesh");
};
const resultFiles = () => (existsSync(ROOT) ? readdirSync(ROOT, { recursive: true }).map(String).filter((p) => p.endsWith("case.tfea.h5")).map((p) => `${ROOT}/${p.replaceAll("\\", "/")}`).sort((a, b) => statSync(a).mtimeMs - statSync(b).mtimeMs) : []);
const sha = (p) => createHash("sha256").update(readFileSync(p)).digest("hex");

/* ---------------------------------------------------------------- C31 */
sections.continue = async () => {
  // the uninterrupted reference to 200 s
  await t.importStudy(block("Whole", [fixed(10)], 200));
  let job = await t.run();
  const whole = await field(job), wholeSteps = (await info(job)).steps.length;
  await t.importStudy(block("Parts", [fixed(10)], 100));
  const parent = await t.run();
  const parentFile = resultFiles().at(-1), parentHash = sha(parentFile);
  await A("end_time", 200);
  await t.save("C31");
  await stageSolve();
  await h.choose("sx-continue", "the end of Rev1");
  await h.wait(`!!document.querySelector('[data-testid="sx-continuation"]')`, 20000);
  const plan = await h.txt("sx-continuation");
  check("C31.1 the plan names the source run, the time span and the changed end time", /Rev1/.test(plan) && /100 s to 200 s/.test(plan) && /end/i.test(plan) && /not modified/.test(plan), plan);
  await h.shot("C31.1-plan");
  job = await t.run();
  const joined = await field(job), joinedSteps = (await info(job)).steps;
  const diff = Math.max(...whole.values.map((v, k) => Math.abs(v - joined.values[k])));
  check("C31.1 continued to 200 s equals the uninterrupted run at every node", job.phase === "verified" && diff < 1e-9 && joinedSteps.length === wholeSteps && job.continued_from === parent.run_id, { diff, steps: [joinedSteps.length, wholeSteps], from: job.continued_from, parent: parent.run_id });
  check("C31.1 the value at 200 s is the backward Euler value", Math.abs((joined.min + joined.max) / 2 - theta(1, 10, 20)) < 0.05, { got: (joined.min + joined.max) / 2, want: theta(1, 10, 20) });
  check("C31.1 the parent result file is byte for byte unchanged", sha(parentFile) === parentHash, parentFile);
  // a different mesh cannot continue
  const second = resultFiles().at(-1), secondHash = sha(second);
  await set("mesh:settings", "global_size", 4);
  await A("end_time", 300);
  await t.save("C31 mesh");
  await stageSolve();
  await h.choose("sx-continue", "the end of Rev2");
  await h.wait(`/cannot be continued/.test(document.getElementById('sx-solve').innerText)`, 20000);
  const said = await h.txt("sx-solve");
  const disabled = await h.ev(`document.querySelector('[data-testid="sx-run"]').disabled`);
  check("C31.1 after a mesh change continuation is refused with a readable reason and Run is disabled", /cannot be continued:.*mesh/i.test(said) && disabled, said.slice(0, 500));
  check("C31.1 the refused source run is unchanged", sha(second) === secondHash, second);
  await h.shot("C31.1-refused");
};

/* ---------------------------------------------------------------- C32 */
const radiation = { op: "add_load", kind: "radiation_ambient", target: at("plate", 100), fields: { emissivity: 0.9, T_inf: K(300) } };
const hot = () => modelFile("Radiating", [units, rect("plate", 0, 0, 100, 40), material("Solid", { k: 5 }), part("Plate", "plate"), hold(1500, "plate", 0), radiation]);

sections.nonlinear = async () => {
  await t.importStudy(hot());
  let job = await t.run();
  let i = await info(job);
  const its = i.steps[0].iterations;
  check("C32.1 default limits converge the radiating plate in several iterations", job.phase === "verified" && i.steps[0].converged && its >= 2 && its <= 30, { phase: job.phase, its });
  await A("max_iterations", 1);
  await A("line_search", false);
  await A("rtol", "1e-10");
  await A("ttol", "1e-9");
  job = await solve("C32.1");
  const said = await h.txt("sx-solve");
  check("C32.1 with one iteration the run is not accepted and the reason says it did not converge", job.phase !== "verified" && /converg/i.test(`${job.reason} ${said}`), { phase: job.phase, reason: job.reason, said: said.slice(0, 500) });
  check("C32.1 the page never calls that revision solved", !/Rev2 solved/.test(await h.txt("sx-state")), await h.txt("sx-state"));
  await h.shot("C32.1-unusable");
  await A("max_iterations", 30);
  await A("line_search", true);
  job = await solve("C32.1 recovery");
  i = await info(job);
  check("C32.1 owner-authorized recovery with the limit restored converges under the tight tolerances", job.phase === "verified" && i.steps[0].converged && i.steps[0].iterations >= its, { phase: job.phase, its: i.steps[0].iterations });
  await h.click("sx-view-results");
  await h.waitId("wbe-section-convergence", 30000);
  await h.click("wbe-section-convergence");
  await sleep(800);
  const conv = `${await h.txt("sx-evaluate")}\n${await h.txt("sx-lower")}`;
  check("C32.3 Convergence lists the stored iterations and says residual histories are not stored", new RegExp(`\\b${i.steps[0].iterations}\\b`).test(conv) && /Residual histories are not stored/.test(conv), conv.slice(-600));
  await h.shot("C32.3-convergence");
};

sections.blocked = async () => {
  // a transient without an end time is saved incomplete and cannot be solved
  const submitted = (await h.replies("/api/study/run/submit")).length;
  await t.importStudy(linear("Incomplete"));
  await A("kind", "transient");
  await t.save("C32.2");
  await h.click("sx-stage-solve");
  await h.wait(`!!document.querySelector('[data-testid="sx-plan-problems"]')`, 30000);
  const said = await h.txt("sx-solve");
  check("C32.2 a model without an end time names the problem and Run is disabled", /end time/i.test(said) && (await h.ev(`document.querySelector('[data-testid="sx-run"]').disabled`)) && (await h.replies("/api/study/run/submit")).length === submitted, said.slice(0, 500));
  await h.shot("C32.2-blocked");
  await A("end_time", 5);
  const job = await solve("C32.2 ready");
  check("C32.2 with the end time entered the same model solves", job.phase === "verified", { phase: job.phase, reason: job.reason });
};

sections.long = async () => {
  await t.importStudy(linear("Long", [transient(1000), start(300), fixed(0.05), { op: "set_mesh", fields: { global_size: { value: 1.2, unit: "mm" } } }, { op: "set_analysis", fields: { output: "every_n", output_every: 20 } }]));
  await h.click("sx-stage-solve");
  await h.waitId("sx-run", 30000);
  await h.click("sx-run");
  const seen = await h.wait(`!!document.querySelector('[data-testid="sx-progress"]')`, 60000);
  const first = await h.txt("sx-solve");
  check("C32.3 a running transient shows its job, the time used and the share of the simulated time", seen && /Running/.test(first) && /Time so far/.test(first), first.slice(0, 500));
  await h.wait(`!!document.querySelector('[data-testid="sx-residual"] svg path.wbe-line')`, 15000);
  const running = await h.txt("sx-solver");
  check("C32.3 step number, time, time step, iterations, residual and a residual plot are shown while it runs", /Step\s+\d+/.test(running) && /Time\s+[\d.]+ s/.test(running) && /Time step\s+0\.05 s/.test(running) && /Iterations of this step\s+\d+/.test(running) && /Residual\s+[\d.e+-]+ W/.test(running) && (await h.ev(`!!document.querySelector('[data-testid="sx-residual"] svg path.wbe-line')`)), running.slice(0, 500));
  const stepNow = async () => +(await h.txt("sx-solver")).match(/Step\s+(\d+)/)?.[1];
  const s1 = await stepNow();
  await sleep(1500);
  const s2 = await stepNow();
  check("C32.3 the step number advances", s2 > s1, [s1, s2]);
  const fraction = () => h.ev(`document.querySelector('.sx-progress')?.value ?? null`);
  const a = await fraction();
  await sleep(2500);
  const b = await fraction();
  check("C32.3 the progress advances while the page stays usable", a !== null && b > a, [a, b]);
  await h.shot("C32.3-running");
  await h.click("sx-cancel-run");
  await h.wait(`/Cancelled/.test(document.getElementById('sx-solve').innerText)`, 30000);
  await sleep(1500);
  const job = await h.ev(`window.__got.filter(g=>g[3]&&g[3].jobs&&g[3].jobs.job).at(-1)[3].jobs.job`);
  const said = await h.txt("sx-solve");
  check("C32.4 cancel ends the job as cancelled, never as complete", job.phase === "cancelled" && job.final && !/Rev1 solved/.test(await h.txt("sx-state")), { phase: job.phase, state: await h.txt("sx-state") });
  await h.shot("C32.4-cancelled");
  const after = await h.txt("sx-job");
  check("C32.3 step, residual and chart stay on the job card after the run ended", /Step\s+\d+/.test(after) && /Residual/.test(after) && (await h.vis("sx-residual")), after.slice(0, 500));
  await h.click("sx-stored-steps");
  await h.wait(`!!document.querySelector('[data-testid="sx-stored-field"]')`, 30000);
  const i = (await h.replies("/api/study/result/info")).at(-1).data;
  const n = i.result?.steps.length, lastT = i.result?.steps.at(-1).time_s;
  const panel = await h.txt("sx-stored");
  check("C32.4 the steps stored before the cancel can be read: count, last time, temperatures and heat flows", i.partial === true && n > 1 && lastT < 1000 && panel.includes(`t = ${+lastT.toPrecision(6)} s`) && /Lowest temperature\s+300/.test(panel) && /Highest temperature\s+400/.test(panel) && (await h.vis("sx-stored-heat")), { n, lastT, panel: panel.slice(0, 600) });
  check("C32.4 the stored steps are marked as cancelled, not a finished solution", new RegExp(`Cancelled at t = [\\d.]+ s\\. These stored steps are not a finished solution of Rev1`).test(panel) && !/Rev1 solved/.test(await h.txt("sx-state")), panel.slice(0, 300));
  await h.choose("sx-stored-step", "step 1 ·");
  await h.wait(`/Shown time\s+1 s/.test(document.querySelector('[data-testid="sx-stored"]').innerText)`, 15000);
  check("C32.4 an earlier stored step (step 1, t = 1 s) can be chosen and read", /Shown time\s+1 s/.test(await h.txt("sx-stored")), (await h.txt("sx-stored")).slice(0, 600));
  await h.shot("C32.4-stored");
  await stageSolve();
  await h.choose("sx-continue", "the last stored step of cancelled Rev1");
  await h.wait(`!!document.querySelector('[data-testid="sx-continuation"]')`, 30000);
  const offer = await h.txt("sx-continuation");
  const stored = +(offer.match(/Stored steps of the source\s+(\d+)/)?.[1] || 0);
  check("C32.4 the steps stored before the cancel are kept: counted, with their time, and offered to continue", stored > 1 && /to 1000 s/.test(offer) && !/cannot/i.test(await h.txt("sx-solve")), { stored, offer });
  await h.shot("C32.4-continue");
};

/* ---------------------------------------------------------------- N02 */
sections.cli = async () => {
  await t.importStudy(block("Command", [fixed(10)], 50));
  await h.click("sx-stage-solve");
  await h.waitId("sx-run", 30000);
  // the command the page offers, run as the owner would, in this driver's own studies folder
  await h.click('[data-testid="sx-cli"] > summary');
  const command = await h.txt("sx-command");
  await h.click("sx-close-solve");
  if (await h.vis("sx-choice-leave")) await h.click("sx-choice-leave");
  await h.waitId("sx-copy");
  const ran = spawnSync("powershell", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command], { cwd: REPO, env: { ...env, THERMALFEA_STUDIES_ROOT: ROOT }, encoding: "utf8", timeout: 90000 });
  check("N02 the command shown by the page solves the saved revision headless", /--authorize/.test(command) && ran.status === 0, { command, status: ran.status, out: `${ran.stdout}${ran.stderr}`.slice(-600) });
  await h.click("sx-open-after");
  await h.waitId("sx-stage-evaluate", 20000);
  check("N02 the reopened study shows the command-line result as verified", await t.waitText("sx-state", "/Rev1 solved/", 30000), await h.txt("sx-state"));

  // the headless solve and restart of the exported model
  const made = await read("export/model", {});
  const file = made.file || made;
  if (!file.data_base64) throw new Error(`export: ${JSON.stringify(made).slice(0, 300)}`);
  const model = `${OUT}/exported.tfea`, out = `${OUT}/exported.tfea.h5`;
  writeFileSync(model, Buffer.from(file.data_base64, "base64"));
  const cli = (...args) => spawnSync(`${REPO}/.venv/Scripts/python.exe`, ["-m", "thermalfea.cli", "-v", "solve", ...args], { env: { ...env, PYTHONPATH: `${REPO}/src` }, encoding: "utf8", timeout: 90000 });
  let r = cli(model, "-o", out);
  check("N02 cli solve -v writes results, prints per-step progress and a summary, exit 0", r.status === 0 && existsSync(out) && /step/i.test(`${r.stdout}${r.stderr}`), { status: r.status, out: `${r.stdout}${r.stderr}`.slice(-700) });
  const later = JSON.parse(readFileSync(model, "utf8"));
  later.solution.end_time = 100;
  writeFileSync(model, JSON.stringify(later));
  r = cli(model, "-o", out, "--restart");
  check("N02 cli solve --restart continues the stored results to the later end time", r.status === 0 && /100/.test(r.stdout), { status: r.status, out: `${r.stdout}${r.stderr}`.slice(-700) });
  const hash = sha(model);
  r = cli(model, "-o", model);
  check("N02 cli refuses to overwrite the model file", r.status !== 0 && sha(model) === hash, { status: r.status, out: r.stderr.slice(-300) });
  const bad = modelFile("Noconverge", [units, rect("plate", 0, 0, 100, 40), material("Solid", { k: 5 }), part("Plate", "plate"), hold(1500, "plate", 0), radiation, { op: "set_analysis", fields: { max_iterations: 1, line_search: false, rtol: 1e-10, ttol: 1e-9 } }]);
  r = cli(bad, "-o", `${OUT}/bad.tfea.h5`);
  check("N02 cli exits 2 when the solve does not converge", r.status === 2, { status: r.status, out: `${r.stdout}${r.stderr}`.slice(-400) });
};

/* ---------------------------------------------------------------- history and variants */
sections.history = async () => {
  const jobs = (await h.replies("/api/study/run/submit")).length;
  await t.importStudy(linear("Alternatives"));
  const k = async () => (await h.ev(`document.querySelector('[data-testid="wbp-field-k"]').value`));
  await set("material:Solid", "k", 25);
  await t.save("C23 history");
  await h.click("sx-node-rev-1");
  await h.waitId("sx-restore");
  await h.click("sx-restore");
  await h.wait(`/Unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent)`);
  await t.node("material:Solid");
  check("C23 history: restoring Rev1 puts its conductivity 50 into the draft; Rev2 stays the saved revision", (await k()) === "50" && /Saved Rev2/.test(await h.txt("sx-rev")), [await k(), await h.txt("sx-rev")]);
  await h.click("sx-group-variants");
  await h.type("sx-variant-name", "copper side", { leave: false });
  await h.click("sx-variant-draft");
  await h.waitId("sx-variant-open-0");
  await h.click("sx-stage-define");
  await h.click("sx-discard");
  await h.click("sx-choice-discard");
  await h.wait(`/No unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent)`);
  await h.type("sx-variant-name", "as saved", { leave: false });
  await h.click("sx-variant-saved");
  await h.waitId("sx-variant-open-1");
  const list = await h.txt("sx-variants");
  check("C23 variants: one kept from the draft and one from the saved revision are listed with their differences", /copper side/.test(list) && /as saved/.test(list) && /from Rev2/.test(list) && /(25|50)/.test(list) && /same as the saved revision/.test(list), list);
  await h.type("sx-variant-name", "as saved", { leave: false });
  await h.click("sx-variant-saved");
  await sleep(700);
  check("C23 variants: a name that is already used is refused with a reason", /already exists/.test(await h.txt("sx-variant-error")), await h.txt("sx-variants"));
  await h.click("sx-variant-open-0");
  await h.wait(`/Unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent)`);
  await t.node("material:Solid");
  check("C23 variants: opening a variant brings it into the draft only; nothing is solved", (await k()) === "50" && /Saved Rev2/.test(await h.txt("sx-rev")) && (await h.replies("/api/study/run/submit")).length === jobs, [await k(), await h.txt("sx-rev")]);
  await h.ev(`document.querySelector('[data-testid="sx-variants"]').scrollIntoView()`);
  await h.shot("C23-variants");
  await h.click("wbp-undo");
  await sleep(700);
  check("C23 variants: opening is one undoable step", /No unsaved/.test(await h.txt("sx-draft")), await h.txt("sx-draft"));
};

const ID = { controls: "C30", theta: "C30.7", output: "C30.8", initial: "C30", continue: "C31.1", nonlinear: "C32.1", blocked: "C32.2", long: "C32.3", cli: "N02", history: "C23" };
try {
  for (const [name, run] of Object.entries(sections)) {
    if (ONLY && !ONLY.split(",").includes(name)) continue;
    const from = Date.now();
    try { await run(); } catch (e) {
      console.log("ERROR", name, e.message);
      await h.shot(`error-${name}`);
      console.log("banner:", await h.txt("sx-banner"), "| right:", (await h.txt("#sx-right")).slice(0, 600));
      console.log("refused:", JSON.stringify(await h.refused()).slice(-1200));
      check(`${ID[name]} section ${name} stopped: ${e.message}`, false);
      await h.ev(`document.querySelectorAll('dialog[open]').forEach(d=>d.close())`);
    }
    console.log(`-- ${name} ${((Date.now() - from) / 1000).toFixed(0)} s`);
  }
  check("C32 the page does not scroll", await h.fits());
} catch (e) { check(`C32 driver: ${e.message}`, false); }
finish(h);
