// 3C ledger, convection tools and coolant flow: correlations, the calculator, streams, networks.
// Usage: node tests/browser/wb3c/ledger_flow.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { readFileSync } from "node:fs";
import { REPO, check, serve, sleep, tab } from "./lib.mjs";
import { physics, Q, q, rel, sections } from "./help_physics.mjs";

await serve();
const p = physics(await tab());
await p.start();

const fluidData = JSON.parse(readFileSync(`${REPO}/src/thermalfea/materials/data/fluids.json`, "utf8"));
/** Linear interpolation in the program's own fluid data file. */
function prop(fluid, key, T) {
  const f = (Array.isArray(fluidData) ? fluidData : fluidData.fluids).find((x) => x.name === fluid);
  if (key === "beta" && !f.beta) return 1 / T; // an ideal gas
  const i = Math.max(1, f.T.findIndex((t) => t >= T));
  return f[key][i - 1] + ((f[key][i] - f[key][i - 1]) * (T - f.T[i - 1])) / (f.T[i] - f.T[i - 1]);
}
const num = (v) => Number(v.toPrecision(6));
const text = () => p.txt("#sx-props");
const si = async (address, name) => (await p.field(address, name)).si;
const options = (id) => p.ev(`[...document.querySelector(${JSON.stringify(q(id))}).options].map(o=>o.text)`);
const pick = async (id, re) => {
  const all = await options(id);
  const found = all.find((o) => re.test(o));
  if (!found) throw new Error(`${id} has no option ${re}: ${all.join(" | ")}`);
  return p.choose(id, found);
};
const names = async (group) => (await p.model()).tree.groups.flatMap(function walk(g) { return [g, ...(g.children || []).flatMap(walk)]; }).find((g) => g.key === group)?.children.map((c) => c.label) || [];
async function act(id) {
  const n = await p.edits();
  await p.click(id);
  const r = await p.edited(n);
  await sleep(300);
  return r;
}
async function addForm(group) {
  if (!(await p.vis(`wbp-tree-add-${group}`))) {
    await p.click("sx-stage-define");
    if (!(await p.vis(`wbp-tree-add-${group}`))) await p.click("wbp-twist-flow");
  }
  await p.click(`wbp-tree-add-${group}`);
  await p.waitId("wbp-create");
  await sleep(400);
}
async function added() {
  const r = await p.create();
  if (r.status !== 200) throw new Error(`create refused: ${JSON.stringify(r.data)}`);
  return r.data?.results?.at(-1)?.address;
}
function plate(id, y, w = 200, h = 20) {
  const edge = (name, ys) => ({ op: "add_selection", name: `${id} ${name}`, target: { dim: 1, x: [0, w], y: [ys, ys], unit: "mm" } });
  return [
    { op: "add_geometry", kind: "rectangle", id, fields: { x: Q(0, "mm"), y: Q(y, "mm"), width: Q(w, "mm"), height: Q(h, "mm") } },
    { op: "add_part", name: `${id} part`, target: { geometry: [id] }, material: "Solid", thickness: Q(10, "mm") },
    edge("bottom", y), edge("top", y + h),
  ];
}
const solid = { op: "add_material", name: "Solid", fields: { k: Q(200, "W/(m K)") } };

// ------------------------------------------------------------------ calculator
const calculator = async () => {
  await p.newStudy("Calculator");
  await p.seed([solid, ...plate("Plate", 0)]);
  await p.click("sx-menu");
  await p.click("sx-tool-htc");
  await p.waitId("wbt-correlation");
  await sleep(500);
  const ids = await p.ev(`[...document.querySelector('[data-testid="wbt-correlation"]').options].map(o=>[o.value,o.text])`);
  const choose = async (id) => { await p.choose("wbt-correlation", ids.find((i) => i[0] === id)[1]); await sleep(300); };
  const bare = [];
  for (const [id] of ids) {
    await choose(id);
    const t = await p.txt("wbt-htc");
    if (!(/Validity: \S/.test(t) && /Characteristic length: \S/.test(t) && (await p.ev(`!!document.querySelector('[data-testid="wbt-htc"] code')?.innerText.trim()`)))) bare.push(id);
  }
  const families = ["plate_forced_avg", "plate_forced_local", "cylinder", "square", "hexagon", "sphere_forced", "slot_jet", "round_jet", "duct_internal", "vplate_natural", "inclined_natural", "hplate_up", "hplate_down", "hcyl", "sphere_natural", "vchannel", "power_law"];
  const absent = families.filter((f) => !ids.some(([id]) => id.includes(f)));
  check(`C28.2 every correlation (${ids.length}) shows formula, validity and length definition`, bare.length === 0 && ids.length >= 23 && !absent.length, { count: ids.length, bare, absent, ids: ids.map((i) => i[0]) });
  const calc = async () => {
    await p.click("wbt-calculate");
    await p.wait(`!!document.querySelector('[data-testid="wbt-htc-result"]') || !!document.querySelector('[data-testid="wbt-error"]')?.innerText`, 8000);
    await sleep(300);
    const rows = await p.ev(`Object.fromEntries([...document.querySelectorAll('[data-testid="wbt-htc-result"] tr')].map(r=>[r.cells[0].innerText,r.cells[1].innerText]))`);
    return { rows, h: parseFloat(rows.h), warnings: await p.ev(`[...document.querySelectorAll('[data-testid="wbt-htc-result"] .wbt-warn li')].map(e=>e.innerText)`), error: await p.txt("wbt-error") };
  };
  const inputsOf = () => p.ev(`[...document.querySelectorAll('input[data-testid^="wbt-in."]')].map(e=>e.dataset.testid)`);
  const Ts = 350, Ti = 300, Tf = 325, L = 0.2;
  const setup = async (id, fluid = /^Air$/, ts = Ts, ti = Ti) => {
    await choose(id);
    await pick("wbt-fluid", fluid);
    await p.type("wbt-T_surface", ts);
    await p.type("wbt-T_inf", ti);
  };
  const input = async (key, value, unit) => {
    await p.type(`wbt-in.${key}`, value);
    if (unit) await pick(`wbt-in.${key}.unit`, unit);
  };
  // natural: vertical plate, Churchill-Chu
  await setup("vplate_natural");
  await input("length", L, /^m$/);
  const nat = await calc();
  const nu = prop("Air", "mu", Tf) / prop("Air", "rho", Tf), al = prop("Air", "k", Tf) / (prop("Air", "rho", Tf) * prop("Air", "cp", Tf)), Pr = nu / al;
  const Ra = (9.80665 * prop("Air", "beta", Tf) * (Ts - Ti) * L ** 3) / (nu * al);
  const Nu = (0.825 + (0.387 * Ra ** (1 / 6)) / (1 + (0.492 / Pr) ** (9 / 16)) ** (8 / 27)) ** 2;
  const hN = (Nu * prop("Air", "k", Tf)) / L;
  check(`C28.1 natural convection, vertical plate: h = ${num(nat.h)} against Churchill-Chu ${num(hN)}; Nu, Ra, Pr, regime shown`, rel(nat.h, hN, 0.015) && ["Nu", "Ra", "Pr", "Regime"].every((k) => nat.rows[k] && nat.rows[k] !== "–"), nat);
  // forced: flat plate, laminar
  await setup("plate_forced_avg");
  await input("length", L, /^m$/);
  await input("velocity", 2);
  const forced = await calc();
  const Re = (2 * L) / nu, hF = (0.664 * Math.sqrt(Re) * Math.cbrt(Pr) * prop("Air", "k", Tf)) / L;
  check(`C28.1 forced flat plate: h = ${num(forced.h)} against 0.664 Re^0.5 Pr^(1/3) = ${num(hF)}; Re ${forced.rows.Re}`, rel(forced.h, hF, 0.015) && rel(parseFloat(forced.rows.Re), Re, 0.015) && forced.warnings.length === 0, forced);
  await setup("sphere_forced");
  for (const id of (await inputsOf()).filter((i) => !/multiplier/.test(i))) await p.type(id, /velocity/.test(id) ? 5000 : 1);
  const out = await calc();
  check("C28 out-of-range inputs give validity warnings", out.warnings.length > 0 && /range|valid|Re/i.test(out.warnings.join(" ")), out);
  await p.shot("C28-warnings");
  // duct: annulus, inner surface heated, outer insulated
  await setup("duct_internal", /^Water$/, 320, 300);
  await input("mass_flow", 0.002);
  await input("area", 1e-4, /^(m\^?2|m²)$/);
  await input("wetted_perimeter", 0.04, /^m$/);
  await pick("wbt-in.cross_section", /annulus.*inner/i);
  await input("diameter_ratio", 0.5);
  await pick("wbt-in.wall", /temperature/i);
  const ann = await calc();
  check(`C28.3 annulus, ratio 0.5, inner wall heated, laminar: Nu = ${ann.rows.Nu} against the textbook 5.74`, rel(parseFloat(ann.rows.Nu), 5.74, 0.01), ann);
  await input("mass_flow", 0.2);
  await pick("wbt-in.cross_section", /^circular/i);
  await pick("wbt-in.option", /dittus/i);
  const turb = await calc();
  const Dh = 0.01, mu = prop("Water", "mu", 300), kw = prop("Water", "k", 300);
  const ReD = (0.2 * Dh) / (1e-4 * mu), PrW = (prop("Water", "cp", 300) * mu) / kw, dB = 0.023 * ReD ** 0.8 * PrW ** 0.4;
  check(`C28.3 the Nusselt option: Dittus-Boelter ${num(dB)}, computed Nu ${turb.rows.Nu}`, rel(parseFloat(turb.rows.Nu), dB, 0.03), { turb, ReD, PrW });
  // apply a result
  await setup("plate_forced_avg");
  await input("length", L, /^m$/);
  await input("velocity", 2);
  const before = (await names("loads")).length;
  const again = await calc();
  check("C28.1 nothing is stored by calculating", (await names("loads")).length === before && before === 0, before);
  await pick("wbt-target", /^Plate top$/);
  await sleep(300);
  const preview = await p.txt("wbt-load-preview");
  await p.ev(`document.querySelector('[data-testid="wbt-add-load"]').scrollIntoView({block:'end'})`);
  await p.shot("C28-apply");
  check("C28 the load preview is worded plainly", !/[a-z]_[a-z]|T_inf|\{/.test(preview), preview);
  await act("wbt-add-load");
  const load = await p.addressOf("load", (await names("loads"))[0]);
  check(`C28 the shown result (h ${num(again.h)}) is proposed as a load and added as previewed`, /Plate top/.test(preview) && (await si(load, "correlation")) === "plate_forced_avg" && rel((await si(load, "velocity")).value, 2) && (await si(load, "selection")) === "Plate top", { preview, sel: await si(load, "selection") });
  if (await p.vis("sx-tool")) await p.click("sx-tool-close");

  // C25.5 params per correlation on the load itself
  await addForm("loads");
  await p.click("wbp-add-load-correlation_convection");
  await pick("wbp-field-target", /^Plate bottom$/);
  await pick("wbp-field-correlation", /inclined/i);
  await pick("wbp-field-fluid", /^Air$/);
  await p.type("wbp-field-T_inf", 300);
  const inc = await added();
  await p.node(inc);
  const state = (await p.model());
  const missing = JSON.stringify([state.issues, state.unresolved]);
  await p.set("wbp-field-params-theta_deg", 30);
  check("C25.5 inclined plate: theta is asked for by name and stored", /theta/i.test(missing + (await text())) && rel((await si(inc, "params")).theta_deg, 30), [await si(inc, "params"), missing.slice(0, 300)]);
  await pick("wbp-field-correlation", /local at distance/i);
  await sleep(700);
  const rows = await p.ev(`[...document.querySelectorAll('[data-testid^="wbp-field-params-"]')].map(e=>e.dataset.testid.slice(17))`);
  for (const [key, v] of [["x0", 0], ["y0", 0], ["dir_x", 1], ["dir_y", 0]]) await p.set(`wbp-field-params-${key}`, v);
  const local = await si(inc, "params");
  check("C25.5 local flat plate: x0, y0, dir_x, dir_y are offered (SI) and stored", ["x0", "y0", "dir_x", "dir_y"].every((k) => rows.includes(k)) && local.dir_x === 1 && local.x0 === 0, [rows, local]);
  await p.shot("C25.5-params");
};

// ------------------------------------------------------------------ streams
const streams = async () => {
  await p.newStudy("Streams");
  await p.seed([solid, ...plate("Plate", 0), ...plate("Other", 30)]);
  await addForm("streams");
  await p.type("wbp-field-name", "Coolant");
  await pick("wbp-field-fluid", /^Water$/);
  await pick("wbp-field-cross_section", /^circular/i);
  await pick("wbp-field-walls", /^Plate top$/);
  await p.type("wbp-field-flow_area", 100);
  await pick("wbp-unit-flow_area", /^mm(\^?2|²)$/);
  await p.type("wbp-field-wetted_perimeter", 40);
  await p.type("wbp-field-T_inlet", 300);
  await p.type("wbp-field-mass_flow", 0.01);
  const one = await added();
  const got = async (a) => ({ area: await si(a, "flow_area"), per: await si(a, "wetted_perimeter"), section: await si(a, "cross_section"), inlet: (await si(a, "T_inlet"))?.value, fluid: await si(a, "fluid"), walls: await si(a, "walls") });
  const first = await got(one);
  check("C29.1 a stream takes fluid, area, perimeter, cross-section and inlet temperature", rel(first.area, 1e-4) && rel(first.per, 0.04) && first.section === "circular" && first.inlet === 300 && /water/i.test(first.fluid) && first.walls.join() === "Plate top", first);
  await addForm("streams");
  await sleep(600);
  await p.type("wbp-field-name", "Second");
  const prefilled = await p.value("wbp-field-flow_area");
  await pick("wbp-field-walls", /^Other bottom$/);
  const two = await added();
  const second = await got(two);
  check("C29.1 a later stream starts as a copy of the first, without its walls", Number(prefilled) > 0 && rel(second.area, first.area) && rel(second.per, first.per) && second.inlet === 300 && second.fluid === first.fluid && second.walls.join() === "Other bottom", { prefilled, second });

  await p.node(one);
  await p.pickOption("wbp-field-mode", (await options("wbp-field-mode")).find((o) => /through/i.test(o)));
  const through = (await si(one, "mode")) === "through_plane";
  await p.pickOption("wbp-field-mode", (await options("wbp-field-mode")).find((o) => /path/i.test(o)));
  check("C29.2 through-plane and in-plane modes and the wetted boundaries are set", through && (await si(one, "mode")) === "in_plane" && (await si(one, "walls")).join() === "Plate top", [through, await si(one, "mode")]);
  await p.seed([{ op: "set_analysis", type: "axisymmetric" }]);
  await p.node(two);
  const axisModes = await options("wbp-field-mode");
  check("C29.2 through-plane is not offered for an axisymmetric model", !axisModes.some((o) => /through/i.test(o)) || (await si(two, "mode")) === "through_plane", axisModes);
  await p.seed([{ op: "set_analysis", type: "planar" }]);

  await p.node(one);
  await p.pickOption("wbp-field-cross_section", (await options("wbp-field-cross_section")).find((o) => /annulus.*inner/i.test(o)));
  await sleep(500);
  const needs = await text();
  await p.set("wbp-field-diameter_ratio", "1.5");
  const bad = await text();
  const kept = await si(one, "diameter_ratio");
  await p.set("wbp-field-diameter_ratio", "0.5");
  await sleep(400);
  const ratio = await si(one, "diameter_ratio");
  const shapes = (await options("wbp-field-cross_section")).filter((o) => !/choose/i.test(o));
  check("C29.3 annulus needs a diameter ratio between 0 and 1; twelve shapes", /ratio/i.test(needs) && kept !== 1.5 && ratio === 0.5 && shapes.length === 12, { kept, ratio, shapes, bad: bad.slice(0, 300) });
  await p.pickOption("wbp-field-cross_section", (await options("wbp-field-cross_section")).find((o) => /^circular/i.test(o)));
  const open = async () => { if (!(await p.ev(`document.querySelector('[data-testid="wbp-advanced"]').open`))) await p.click('[data-testid="wbp-advanced"] > summary'); };
  await open();
  await p.set("wbp-field-roughness", 0.05);
  check("C29.3 area, perimeter, shape and roughness are stored", rel(await si(one, "flow_area"), 1e-4) && rel(await si(one, "wetted_perimeter"), 0.04) && (await si(one, "cross_section")) === "circular" && (await si(one, "roughness")) > 0, [await si(one, "roughness")]);

  await p.click("wbp-mode-mass_flow-table");
  if (await p.vis("wbp-tvar-mass_flow")) await pick("wbp-tvar-mass_flow", /^t\b|time/i);
  await p.paste("wbp-cell-mass_flow-0-0", "0\t0.01\n60\t0.02");
  await act("wbp-apply-mass_flow");
  const table = await si(one, "mass_flow");
  check("C29.4 mass flow as a time table; inlet temperature is a function of t", table.mode === "table" && table.variable === "t" && table.y.join() === "0.01,0.02" && (await p.field(one, "T_inlet")).variables.join() === "t", [table, (await p.field(one, "T_inlet")).variables]);
  await act("wbp-mode-mass_flow-none");
  check("C29.4 an empty mass flow is read as supplied by a network branch", (await si(one, "mass_flow")) === null && /network/i.test(await p.ev(`document.querySelector('[data-f="mass_flow"]').innerText`)), await si(one, "mass_flow"));

  // C29.5 the path: pick, clear, type
  await p.click("wbp-pick-path");
  const box = await p.ev(`(()=>{const b=document.querySelector('[data-testid="sx-canvas"]').getBoundingClientRect(); return {x:b.left,y:b.top,w:b.width,h:b.height}})()`);
  for (const [fx, fy] of [[0.3, 0.3], [0.5, 0.35], [0.7, 0.3]]) { await p.c.click(box.x + box.w * fx, box.y + box.h * fy); await sleep(150); }
  await act("wbp-pick-finish");
  const picked = await si(one, "path");
  check("C29.5 a path of three points is picked in the drawing and counted", picked?.length === 3 && /3 points/.test(await text()), picked);
  await p.click("wbp-clear-path");
  await act("wbp-apply-path");
  const cleared = await si(one, "path");
  check("C29.5 Clear empties the path", !cleared?.length && /0 points/.test(await text()), cleared);
  for (const [i, [x, y]] of [[0, 20], [200, 20]].entries()) {
    await p.click("wbp-addrow-path");
    await p.type(`wbp-cell-path-${i}-0`, x, { leave: false });
    await p.type(`wbp-cell-path-${i}-1`, y, { leave: false });
  }
  await act("wbp-apply-path");
  const typed = await si(one, "path");
  check("C29.5 the path typed as x, y pairs is stored in metres", typed?.length === 2 && rel(typed[1][0], 0.2) && rel(typed[1][1], 0.02) && /2 points/.test(await text()), typed);
  await p.shot("C29.5-path");
  await open();
  await p.set("wbp-field-n_cells", 20);
  await p.pickOption("wbp-field-nu_option", (await options("wbp-field-nu_option")).find((o) => /dittus/i.test(o)));
  await p.set("wbp-field-h_multiplier", 1.2);
  await p.click("wbp-mode-h_override-constant");
  await p.set("wbp-field-h_override", 500);
  check("C29.6 cells 20, Nusselt option, multiplier and override h", (await si(one, "n_cells")) === 20 && /dittus/.test(await si(one, "nu_option")) && (await si(one, "h_multiplier")) === 1.2 && (await si(one, "h_override"))?.value === 500, [await si(one, "n_cells"), await si(one, "nu_option"), await si(one, "h_override")]);

  // C29.7 to C29.10 nodes, branches, renaming
  const node = async (name, fill) => {
    await addForm("nodes");
    await p.type("wbp-field-id", name);
    if (fill) await p.type(`wbp-field-${fill[0]}`, fill[1]);
    return added();
  };
  await node("supply", ["inflow", 0.02]);
  await node("middle");
  await node("drain", ["pressure", 0]);
  check("C29.9 three nodes: inflow, free junction, fixed pressure", (await names("nodes")).join() === "supply,middle,drain" && (await si("node:supply", "inflow")) === 0.02 && (await si("node:drain", "pressure")) === 0 && (await si("node:middle", "pressure")) === null, await names("nodes"));
  const branch = async (name, from, to, fill) => {
    await addForm("branches");
    await p.type("wbp-field-id", name);
    await pick("wbp-field-node_from", new RegExp(`^${from}$`));
    await pick("wbp-field-node_to", new RegExp(`^${to}$`));
    await fill();
    return added();
  };
  await branch("feed", "supply", "middle", async () => { await pick("wbp-field-kind", /loss/i); await p.type("wbp-field-K_minor", 2); });
  await branch("upper", "middle", "drain", async () => { await p.type("wbp-field-length", 200); await pick("wbp-field-stream", /^Coolant$/); });
  await branch("lower", "middle", "drain", async () => { await p.type("wbp-field-length", 400); await pick("wbp-field-stream", /^Second$/); });
  check("C29.10 a loss branch and a two-branch split with length, stream and K", (await names("branches")).join() === "feed,upper,lower" && (await si("branch:feed", "kind")) === "loss" && (await si("branch:feed", "K_minor")) === 2 && rel(await si("branch:lower", "length"), 0.4) && (await si("branch:upper", "stream")) === "Coolant", [await names("branches"), await si("branch:lower", "length")]);
  await p.node("node:middle");
  const can = await p.ev(`(()=>{const b=document.querySelector('[data-testid="wbp-action-remove"]'); return {off:b.disabled, why:b.title}})()`);
  check("C29.9 a node used by a branch cannot be removed, with the reason", can.off && /feed|upper|lower/.test(can.why), can);
  await p.set("wbp-field-id", "junction");
  check("C29.9 renaming a node updates its branches", (await si("branch:upper", "node_from")) === "junction" && (await names("nodes")).includes("junction"), await si("branch:upper", "node_from"));
  await p.node(one);
  await p.set("wbp-field-name", "Main cooling");
  check("C29.7 renaming a stream updates the branch that uses it", (await si("branch:upper", "stream")) === "Main cooling", await si("branch:upper", "stream"));
  await p.shot("C29-network");
  for (const name of ["feed", "upper", "lower"]) { await p.node(`branch:${name}`); await act("wbp-action-remove"); }
  for (const name of ["supply", "junction", "drain"]) { await p.node(`node:${name}`); await act("wbp-action-remove"); }
  const removed = !(await names("nodes")).length && !(await names("branches")).length;
  await node("again", ["pressure", 0]);
  check("C29.8 the one network is removed completely and can be created anew", removed && (await names("nodes")).join() === "again" && !(await p.vis("wbp-tree-add-networks")), await names("nodes"));

  await p.node(two);
  await p.click("wbp-mode-mass_flow-constant");
  await p.set("wbp-field-mass_flow", "-0.01");
  const refusal = await p.txt("wbp-error-mass_flow");
  check("C29 a negative mass flow is refused", /at least|negative|positive|>/i.test(refusal) && (await si(two, "mass_flow"))?.value !== -0.01, [refusal, await si(two, "mass_flow")]);
};

// ------------------------------------------------------------------ solved flow
const stream = (name, wall, path, extra = {}) => ({ op: "add_stream", name, fields: { fluid: "Water", mode: "in_plane", walls: [wall], flow_area: Q(100, "mm^2"), wetted_perimeter: Q(40, "mm"), cross_section: "circular", T_inlet: Q(300, "K"), path: { points: path, unit: "mm" }, ...extra } });
const heated = async () => {
  await p.newStudy("Heated stream");
  const m = 0.005, Tin = 300;
  await p.seed([solid, ...plate("Plate", 0),
    { op: "add_load", kind: "fixed_temperature", name: "Held", target: "Plate bottom", fields: { T: Q(360, "K") } },
    stream("Coolant", "Plate top", [[0, 20], [200, 20]], { mass_flow: Q(m, "kg/s") }),
    { op: "set_mesh", fields: { global_size: Q(5, "mm") } }]);
  await p.solve();
  const s = await p.section("flow", "streams");
  const heat = await p.section("heat", "heat_flows");
  const row = s.data.streams[0];
  const out = row.T_out.value, dp = row.dp.value, wall = Math.abs(heat.data.flows.find((f) => f.name === "Held").value_W);
  const mean = (Tin + out) / 2, balance = m * prop("Water", "cp", mean) * (out - Tin);
  check(`C29 the fluid warms: outlet ${num(out)} K; wall heat ${num(wall)} W = m cp dT = ${num(balance)} W`, out > Tin + 0.5 && out < 360 && rel(wall, balance, 0.005), { row, wall });
  const V = m / (prop("Water", "rho", mean) * 1e-4), loss = (32 * prop("Water", "mu", mean) * V * 0.2) / 0.01 ** 2;
  check(`C29 laminar pressure loss ${num(dp)} Pa against 32 mu V L / D^2 = ${num(loss)} Pa`, rel(dp, loss, 0.08), { row, loss });
  check("C29 the Flow section shows the stream with its outlet temperature", /Coolant/.test(s.text) && s.text.includes(out.toFixed(0)), s.text.slice(0, 600));
  await p.shot("C29-heated");
};

const split = async () => {
  await p.newStudy("Split");
  const total = 0.02;
  await p.seed([solid, ...plate("Short", 0), ...plate("Long", 40),
    { op: "add_load", kind: "fixed_temperature", name: "Held short", target: "Short bottom", fields: { T: Q(300, "K") } },
    { op: "add_load", kind: "fixed_temperature", name: "Held long", target: "Long bottom", fields: { T: Q(300, "K") } },
    stream("Upper", "Short top", [[0, 20], [200, 20]]), stream("Lower", "Long top", [[0, 60], [200, 60]]),
    { op: "set_node", id: "in", inflow: Q(total, "kg/s") }, { op: "set_node", id: "out", pressure: Q(0, "Pa") },
    { op: "set_branch", id: "a", node_from: "in", node_to: "out", kind: "duct", length: Q(1, "m"), stream: "Upper" },
    { op: "set_branch", id: "b", node_from: "in", node_to: "out", kind: "duct", length: Q(2, "m"), stream: "Lower" },
    { op: "set_mesh", fields: { global_size: Q(10, "mm") } }]);
  await p.solve();
  const net = await p.section("flow", "network");
  const [a, b] = ["a", "b"].map((id) => net.data.branches.find((x) => x.id === id));
  const ma = a.mass_flow.value, mb = b.mass_flow.value;
  check(`C29 two-branch network conserves mass: ${num(ma)} + ${num(mb)} = ${total} kg/s`, rel(ma + mb, total, 1e-8), net.data.branches);
  check(`C29 equal pressure drop across parallel branches (${num(a.dp.value)} and ${num(b.dp.value)} Pa) and laminar split 2:1 = ${num(ma / mb)}`, rel(a.dp.value, b.dp.value, 1e-4) && rel(ma / mb, 2, 0.01), net.data.branches);
  check("C29 the Flow section lists both branches", /\ba\b/.test(net.text) && /\bb\b/.test(net.text), net.text.slice(0, 600));
  await p.shot("C29-split");
};

await sections(p, [
  ["calculator", ["C28.1", "C28.2", "C28.3", "C25.5"], calculator],
  ["streams", ["C29.1", "C29.2", "C29.3", "C29.4", "C29.5", "C29.6", "C29.7", "C29.8", "C29.9", "C29.10"], streams],
  ["heated", ["C29"], heated],
  ["split", ["C29"], split],
]);
