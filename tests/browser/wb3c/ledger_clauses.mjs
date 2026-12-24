// Clauses of ledger rows that no earlier check named (3C correction review of coverage.csv):
// C18.1 rho(T) and k2(T), C24.2 and C26 time functions in a solved run, C27.1 duplicate contact,
// C29.7 duplicate and delete a stream, C29.9 and C29.10 remove a node and a branch, C30.5 smallest
// step, C31.1 other refusals, C33 colormap, C36.6 frame interval, C37.1 stream values by step.
// Usage: node tests/browser/wb3c/ledger_clauses.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { check, serve, sleep, tab } from "./lib.mjs";
import { BASE_MODEL, EDGES, PARTS, Q, physics, rel, sections } from "./help_physics.mjs";

await serve();
const p = physics(await tab());
await p.start();
const read = async (route, body = {}) => (await p.post(route, body)).data;
const state = () => read("state");
const newest = async () => (await state()).runs.filter((r) => r.solution_available).sort((a, b) => a.revision - b.revision).at(-1).run_id;
const info = async (rid) => (await read("result/info", { run_id: rid })).result;
const field = async (rid) => (await read("result/field", { run_id: rid, quantity: "temperature" })).result;
const heatHistory = async (rid) => (await read("result/history", { run_id: rid, spec: { type: "heat_flow" } })).result;
const load = (kind, name, target, fields) => ({ op: "add_load", kind, name, target, fields });
const HOT = load("fixed_temperature", "Hot side", "West", { T: Q(400, "K") });
const COLD = load("fixed_temperature", "Cold side", "East", { T: Q(300, "K") });
const thermal = { op: "edit_material", material: "Solid", fields: { rho: Q(8000, "kg/m^3"), cp: Q(500, "J/(kg K)") } };
const transient = (end, dt, more = {}) => [{ op: "set_analysis", fields: { kind: "transient", end_time: Q(end, "s"), auto_timestep: false, initial_dt: Q(dt, "s"), ...more } }, { op: "set_initial", kind: "uniform", value: Q(300, "K") }];
const names = async (key) => { const all = []; const walk = (n) => { if (n.key === key) all.push(...(n.children || []).map((x) => x.label)); (n.children || []).forEach(walk); }; (await p.model()).tree.groups.forEach(walk); return all; };
const act = async (id) => { const n = await p.edits(); await p.click(id); return p.edited(n); };
const run = async (rev) => {
  if (!(await p.vis("sx-apply"))) { await p.click("sx-stage-define"); await p.click("sx-preview"); await p.waitId("sx-apply", 30000); }
  await p.click("sx-apply");
  await p.wait(`/Saved Rev${rev}/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`);
  await p.click("sx-stage-solve");
};

const advanced = async () => { if (await p.ev(`!document.querySelector('[data-testid="wbp-advanced"]').open`)) await p.click('[data-testid="wbp-advanced"] > summary'); };

/** Loads and properties that vary, entered by hand and checked in the solved numbers. */
async function functions() {
  await p.newStudy("Functions");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, thermal, COLD, load("heat_flux", "Ramp", "West", { q: Q(1, "W/m^2") }), load("heat_flow", "Pump", "Joint", { P: Q(1, "W") }), ...transient(20, 2)]);
  await p.node(await p.addressOf("load", "Ramp"));
  await p.click("wbp-mode-q-table");
  if (await p.vis("wbp-table-var-q")) await p.choose("wbp-table-var-q", "t").catch(() => {});
  await p.paste("wbp-cell-q-0-0", "0\t0\n10\t1000\n20\t1000");
  await act("wbp-apply-q");
  const q = (await p.field(await p.addressOf("load", "Ramp"), "q")).si;
  await p.node(await p.addressOf("load", "Pump"));
  await p.click("wbp-mode-P-expression");
  await p.set("wbp-field-P", "0.5*t");
  await p.shot("C26-functions");
  await p.solve(1);
  const h = await heatHistory(await newest()), ramp = h.series.find((s) => s.name === "Ramp"), pump = h.series.find((s) => s.name === "Pump");
  const A = 0.02 * 0.01, want = (t) => 1000 * Math.min(t / 10, 1) * A;
  check("C24.2 C26 a time table gives q(t) A at every stored time of the solved run", q.variable === "t" && h.times.length === 11 && h.times.every((t, i) => i === 0 || rel(ramp.values[i], want(t), 1e-6)), { q, times: h.times, got: ramp?.values });
  check("C26 a time expression gives P = 0.5 t at every stored time", h.times.every((t, i) => i === 0 || rel(pump.values[i], 0.5 * t, 1e-6)), pump?.values);
}

async function properties() {
  // adiabatic body, 8 W for 100 s: V cp (8000 x + 20 x^2) = 800 J with rho = 8000 + 40 (T - 300)
  await p.newStudy("Density table");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, thermal, load("heat_power", "Heater", "all", { P: Q(8, "W") }), ...transient(100, 2)]);
  await p.node("material:Solid");
  await p.click("wbp-mode-rho-table");
  await p.paste("wbp-cell-rho-0-0", "300\t8000\n400\t12000");
  await act("wbp-apply-rho");
  await p.solve(1);
  const f = await field(await newest()), x = (-8000 + Math.sqrt(8000 ** 2 + 4 * 20 * 800 / (2e-5 * 500))) / 40;
  check(`C18.1 a rho(T) table sets the heating: ${x.toFixed(3)} K rise, computed ${(f.max - 300).toFixed(3)} K (10 K with constant density)`, Math.abs(f.max - 300 - x) < 0.03, [f.min, f.max]);
  // conduction along the second axis: Q = (A/L) integral k2 dT = 2e-3 (1000 + 500) = 3 W
  await p.newStudy("Second conductivity");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, HOT, COLD, { op: "edit_material", material: "Solid", fields: { k2: Q(20, "W/(m K)") } },
    ...["Left", "Right"].map((part) => ({ op: "edit_part", part, fields: { material_angle: Q(90, "deg") } }))]);
  await p.node("material:Solid");
  await p.click("wbp-mode-k2-expression");
  await p.set("wbp-field-k2", "10 + 0.1*(T - 300)");
  await p.solve(1);
  const flows = (await read("result/heat_flows", { run_id: await newest() })).result.flows, hot = flows.find((r) => r.name === "Hot side").value_W;
  check(`C18.1 a k2(T) expression sets the heat along the second axis: 3 W, computed ${hot.toFixed(5)} W`, rel(hot, 3, 1e-3), flows);
}

async function objects() {
  await p.newStudy("Objects");
  const stream = { op: "add_stream", name: "Main", fields: { fluid: "Water", mode: "through_plane", walls: ["East"], flow_area: Q(100, "mm^2"), wetted_perimeter: Q(40, "mm"), T_inlet: Q(300, "K"), mass_flow: Q(0.01, "kg/s") } };
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, { op: "add_contact", name: "Gap", target: "Joint", conductance: Q(1000, "W/(m^2 K)") }, stream,
    { op: "set_node", id: "in", inflow: Q(0.01, "kg/s") }, { op: "set_node", id: "out", pressure: Q(0, "Pa") }, { op: "set_node", id: "spare" },
    { op: "set_branch", id: "b1", node_from: "in", node_to: "out", kind: "duct", length: Q(1, "m"), stream: "Main" }, { op: "set_branch", id: "b2", node_from: "in", node_to: "out", kind: "loss", K_minor: 2 }]);
  await p.node(await p.addressOf("contact", "Gap"));
  await act("wbp-action-copy");
  const contacts = await names("contacts");
  check("C27.1 a contact can be duplicated", contacts.length === 2 && contacts[0] === "Gap" && contacts[1] !== "Gap", contacts);
  await p.node(await p.addressOf("stream", "Main"));
  await act("wbp-action-copy");
  let streams = await names("streams");
  check("C29.7 a stream can be duplicated; the branch keeps the original", streams.length === 2 && streams[1] !== "Main" && (await p.field("branch:b1", "stream")).si === "Main", streams);
  await p.node(await p.addressOf("stream", streams[1]));
  await act("wbp-action-remove");
  streams = await names("streams");
  check("C29.7 the duplicate can be deleted", streams.join() === "Main", streams);
  await p.node("branch:b2");
  await act("wbp-action-remove");
  check("C29.10 a branch can be removed", (await names("branches")).join() === "b1", await names("branches"));
  await p.node("node:spare");
  await act("wbp-action-remove");
  check("C29.9 a node that no branch uses can be removed", (await names("nodes")).join() === "in,out", await names("nodes"));
}

async function steps() {
  await p.newStudy("Smallest step");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, thermal, HOT, COLD, ...transient(20, 1, { auto_timestep: true, time_tol: 1e-7 })]);
  const dts = async () => (await info(await newest())).steps.slice(1).map((s) => s.dt_s);
  await p.node("analysis:settings");
  await advanced();
  await p.set("wbp-field-dt_min", 1);
  await p.solve(1);
  const one = await dts();
  await p.click("sx-stage-define");
  await p.node("analysis:settings");
  await advanced();
  await p.set("wbp-field-dt_min", 0.25);
  await p.solve(2);
  const quarter = await dts();
  check("C30.5 the smallest time step is the floor of the adaptive steps: 1 s, then 0.25 s", Math.min(...one) >= 1 - 1e-9 && Math.min(...quarter) >= 0.25 - 1e-9 && Math.min(...quarter) < 0.9, { one: Math.min(...one), quarter: Math.min(...quarter), steps: [one.length, quarter.length] });
  // C31.1: the end is already reached, then another material
  const said = async (rev, want) => {
    await run(rev);
    await p.waitId("sx-continue", 20000);
    await p.choose("sx-continue", "the end of Rev2");
    await p.wait(`${want}.test(document.getElementById('sx-solve').innerText)`, 20000);
    return { text: await p.txt("sx-solve"), off: await p.ev(`(()=>{const b=document.querySelector('[data-testid="sx-run"]'); return !b||b.disabled})()`) };
  };
  await p.post("model/edit", { operations: [{ op: "edit_load", load: "Hot side", fields: { T: Q(390, "K") } }], label: "x" });
  await p.reload();
  const reached = await said(3, "/cannot be continued/");
  check("C31.1 a run that already reached the end time is refused with the reason", /cannot be continued:.*(end|later|time)/i.test(reached.text) && reached.off, reached.text.slice(0, 600));
  await p.post("model/edit", { operations: [{ op: "edit_material", material: "Solid", fields: { k: Q(60, "W/(m K)") } }, { op: "set_analysis", fields: { end_time: Q(40, "s") } }], label: "x" });
  await p.reload();
  const other = await said(4, "/cannot be continued/");
  check("C31.1 a changed material is refused with the reason", /cannot be continued:.*(material|Solid|propert|conductivity)/i.test(other.text) && other.off, other.text.slice(0, 600));
  await p.shot("C31.1-material");
}

async function views() {
  await p.newStudy("Views");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, thermal, HOT, { op: "add_stream", name: "Coolant", fields: { fluid: "Water", mode: "through_plane", walls: ["East"], flow_area: Q(100, "mm^2"), wetted_perimeter: Q(40, "mm"), T_inlet: Q(300, "K"), mass_flow: Q(0.01, "kg/s") } }, ...transient(100, 20)]);
  await p.solve(1);
  // C37.1 the table follows the step: the wall warms, so the coolant gains more heat later
  const rows = async (step) => { await p.choose("wbe-step", `step ${step} `); await sleep(900); return (await p.replies("/api/study/result/streams")).at(-1).data.result; };
  await p.section("flow", "streams");
  const early = await rows(1), late = await rows(5), at = (r) => r.streams[0].heat?.value ?? r.streams[0].heat;
  check("C37.1 the stream table follows the chosen step", at(late) > at(early) && at(early) >= 0 && new RegExp(String(Math.trunc(at(late)))).test(await p.txt("sx-lower")), [at(early), at(late), (await p.txt("sx-lower")).slice(0, 400)]);
  // C33 the palette: the same field in other colors
  await p.click("wbe-section-contour");
  await sleep(800);
  const picture = () => p.ev(`(()=>{const c=[...document.querySelectorAll('#sx-center canvas')].find(c=>c.width>50&&c.getClientRects().length); if(!c) return null; const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data; let gray=0,color=0; for(let i=0;i<d.length;i+=4){ if(!d[i+3]) continue; if(Math.max(d[i],d[i+1],d[i+2])-Math.min(d[i],d[i+1],d[i+2])<=8) gray++; else color++; } return {gray,color}})()`);
  const viridis = await picture();
  await p.choose("wbe-colormap", "gray");
  await sleep(700);
  const gray = await picture();
  check("C33 the colormap choice recolors the drawn field", viridis && gray && viridis.color > 1000 && gray.color < viridis.color / 20 && gray.gray > viridis.gray, { viridis, gray });
  await p.shot("C33-gray");
  await p.choose("wbe-colormap", "viridis");
  // C36.6 the frame interval sets the pace: five frames at 600 ms take about 3 s
  const step = () => p.ev(`document.querySelector('[data-testid="wbe-step"]').selectedOptions[0].text`);
  const play = async (ms) => {
    await p.wait(`document.querySelector('[data-testid="wbe-play"]').textContent==='Play'`, 10000);
    await p.choose("wbe-step", "step 0 ");
    await p.type("wbe-rate", String(ms));
    await sleep(300);
    const began = Date.now();
    await p.click("wbe-play");
    await p.wait(`/^step 5 /.test(document.querySelector('[data-testid="wbe-step"]').selectedOptions[0].text)`, 20000);
    return Date.now() - began;
  };
  const slow = await play(800), quick = await play(100);
  check("C36.6 the frame interval sets the pace of playback", slow > 3000 && slow - quick > 2000, { slow, quick, at: await step() });
}

await sections(p, [["functions", ["C24.2", "C26"], functions], ["properties", ["C18.1"], properties], ["objects", ["C27.1", "C29.7", "C29.9", "C29.10"], objects], ["steps", ["C30.5", "C31.1"], steps], ["views", ["C33", "C36.6", "C37.1"], views]]);
