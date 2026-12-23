// 3C ledger, solved physics: every number is solved by the page's Review, Approve and save, Run,
// Evaluate, and compared with a formula written here.
// Usage: node tests/browser/wb3c/ledger_solve.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { readFileSync } from "node:fs";
import { REPO, check, serve, sleep, tab } from "./lib.mjs";
import { physics, Q, q, rel, sections } from "./help_physics.mjs";

await serve();
const p = physics(await tab());
await p.start();

const SIGMA = 5.670374419e-8;
const DEPTH = 0.01;
const k50 = { op: "add_material", name: "Solid", fields: { k: Q(50, "W/(m K)") } };
const mesh = (mm) => ({ op: "set_mesh", fields: { global_size: Q(mm, "mm") } });
/** A rectangle with its part and named left, right, bottom and top edges (all in mm). */
function plate(id, x, y, w, h, material = "Solid") {
  const edge = (name, xs, ys) => ({ op: "add_selection", name: `${id} ${name}`, target: { dim: 1, x: xs, y: ys, unit: "mm" } });
  return [
    { op: "add_geometry", kind: "rectangle", id, fields: { x: Q(x, "mm"), y: Q(y, "mm"), width: Q(w, "mm"), height: Q(h, "mm") } },
    { op: "add_part", name: `${id} part`, target: { geometry: [id] }, material, thickness: Q(DEPTH * 1000, "mm") },
    edge("left", [x, x], [y, y + h]), edge("right", [x + w, x + w], [y, y + h]), edge("bottom", [x, x + w], [y, y]), edge("top", [x, x + w], [y + h, y + h]),
  ];
}
const hot = (id, T) => ({ op: "add_load", kind: "fixed_temperature", name: `${id} held`, target: `${id} left`, fields: { T: Q(T, "K") } });
const load = (kind, name, target, fields) => ({ op: "add_load", kind, name, target, fields });

/** Heat into the body by load name, read by the page's Heat section. */
async function heats() {
  const s = await p.section("heat", "heat_flows");
  if (!s.data) throw new Error(`no heat flows: ${s.text.slice(0, 300)}`);
  return { ...Object.fromEntries(s.data.flows.map((f) => [f.name, f.value_W])), text: s.text };
}
const runId = async () => (await p.replies("/api/study/result/info")).at(-1).data.facts.runs.at(-1).run_id;
/** Temperatures (K) at a point, one per part holding it. */
async function temps(x, y, id) {
  const r = await p.post("result/probe", { run_id: id || (await runId()), x_m: x / 1000, y_m: y / 1000 });
  if (!r.ok || !r.data.result) throw new Error(`probe ${x},${y}: ${JSON.stringify(r.data)}`);
  return r.data.result.sides.map((s) => s.values.temperature.value);
}
const num = (v) => Number(v.toPrecision(6));

const annulus = async () => {
  await p.newStudy("Annulus");
  const [ri, ro, L, k, Ti, To] = [0.01, 0.03, 0.02, 50, 400, 300];
  await p.seed([k50,
    { op: "add_geometry", kind: "rectangle", id: "wall", fields: { x: Q(10, "mm"), y: Q(0, "mm"), width: Q(20, "mm"), height: Q(20, "mm") } },
    { op: "add_part", name: "Wall", target: { geometry: ["wall"] }, material: "Solid" },
    load("fixed_temperature", "Inner", { x: [10, 10], unit: "mm" }, { T: Q(Ti, "K") }),
    load("fixed_temperature", "Outer", { x: [30, 30], unit: "mm" }, { T: Q(To, "K") }),
    mesh(1)]);
  // the row's control: switch the geometry type to axisymmetric
  await p.click("wbp-node-analysis:settings");
  await sleep(500);
  await p.pickOption("wbp-field-analysis", (await p.ev(`[...document.querySelector('[data-testid="wbp-field-analysis"]').options].map(o=>o.text)`)).find((o) => /axi/i.test(o)));
  await sleep(600);
  const open = (await p.model()).unresolved.map((u) => `${u.field}`);
  check("C15 after switching to axisymmetric no thickness is asked for", !open.includes("thickness"), open);
  await p.solve();
  const want = (2 * Math.PI * k * L * (Ti - To)) / Math.log(ro / ri);
  const q = await heats();
  check(`C15 radial annulus: heat 2 pi k L dT / ln(ro/ri) = ${num(want)} W, computed ${num(q.Inner)} W`, rel(q.Inner, want, 2e-3) && rel(q.Outer, -want, 2e-3), q);
  const [Tm] = await temps(17.3205, 10);
  const Twant = Ti - (Ti - To) * (Math.log(0.0173205 / ri) / Math.log(ro / ri));
  check(`C15.1 axisymmetric: temperature at r = 17.32 mm is logarithmic ${num(Twant)} K, computed ${num(Tm)} K`, rel(Tm, Twant, 1e-3) && Math.abs(Tm - 363.4) > 0.5);
  await p.shot("C15-annulus");
};

const orthotropic = async () => {
  await p.newStudy("Orthotropic");
  const [k1, k2, side, dT] = [40, 10, 0.04, 100];
  await p.seed([{ op: "add_material", name: "Solid", fields: { k: Q(k1, "W/(m K)"), k2: Q(k2, "W/(m K)") } },
    ...plate("Sheet", 0, 0, 40, 40), hot("Sheet", 400), load("fixed_temperature", "Cool", "Sheet right", { T: Q(300, "K") }), mesh(4)]);
  await p.solve(1);
  const a = await heats();
  const along = (k1 * side * DEPTH * dT) / side;
  check(`C17 axis along x: heat k1 A dT / L = ${num(along)} W, computed ${num(a["Sheet held"])} W`, rel(a["Sheet held"], along), a);
  await p.click("sx-stage-define");
  const part = await p.addressOf("part", "Sheet part");
  await p.node(part);
  await p.choose("wbp-unit-material_angle", (await p.ev(`[...document.querySelector('[data-testid="wbp-unit-material_angle"]').options].map(o=>o.text)`)).find((o) => /deg/i.test(o)));
  await sleep(400);
  await p.set("wbp-field-material_angle", "90");
  await p.solve(2);
  const b = await heats();
  const across = (k2 * side * DEPTH * dT) / side;
  check(`C17 rotated 90 deg: heat k2 A dT / L = ${num(across)} W, computed ${num(b["Sheet held"])} W; ratio k1/k2 = ${num(a["Sheet held"] / b["Sheet held"])}`, rel(b["Sheet held"], across) && rel(a["Sheet held"] / b["Sheet held"], k1 / k2), b);
  check("C17.2 the 90 deg typed in the part panel changes the solved heat", rel(b["Sheet held"], across), b["Sheet held"]);
  await p.shot("C17-rotated");
};

const sources = async () => {
  await p.newStudy("Sources");
  const L = 0.1, H = 0.02, A = H * DEPTH, V = L * H * DEPTH, flux = 5000, gen = 1e5, T0 = 300, k = 50;
  await p.seed([k50,
    ...plate("Flux", 0, 0, 100, 20), ...plate("Flow", 0, 30, 100, 20), ...plate("Gen", 0, 60, 100, 20), ...plate("Power", 0, 90, 100, 20),
    hot("Flux", T0), hot("Flow", T0), hot("Gen", T0), hot("Power", T0),
    load("heat_flux", "Flux in", "Flux right", { q: Q(flux, "W/m^2") }),
    load("heat_flow", "Flow in", "Flow right", { P: Q(flux * A, "W") }),
    load("heat_generation", "Volume source", "Gen part", { Q: Q(gen, "W/m^3") }),
    load("heat_power", "Total source", "Power part", { P: Q(gen * V, "W") }),
    mesh(5)]);
  await p.solve(1);
  const h = await heats();
  check(`C24.2 heat flux q A = ${num(flux * A)} W, heat drawn by the held edge ${num(h["Flux held"])} W`, rel(h["Flux held"], -flux * A) && rel(h["Flux in"], flux * A), h);
  check(`C24.3 total heat flow ${num(flux * A)} W gives ${num(h["Flow held"])} W`, rel(h["Flow held"], -flux * A), h);
  check(`C24.4 generation Q V = ${num(gen * V)} W, computed ${num(-h["Gen held"])} W`, rel(h["Gen held"], -gen * V), h);
  check(`C24.5 total power ${num(gen * V)} W on a part, computed ${num(-h["Power held"])} W`, rel(h["Power held"], -gen * V), h);
  const id = await runId();
  const tip = async (y) => (await temps(100, y, id))[0];
  const [a, b, c, d] = [await tip(10), await tip(40), await tip(70), await tip(100)];
  const flat = T0 + (flux * L) / k, body = T0 + (gen * L * L) / (2 * k);
  check(`C24 equivalent flux and total heat: end at T0 + q L / k = ${num(flat)} K, computed ${num(a)} and ${num(b)} K`, rel(a, flat, 1e-6) && rel(b, flat, 1e-6));
  check(`C24 equivalent generation and power: end at T0 + Q L^2 / 2k = ${num(body)} K, computed ${num(c)} and ${num(d)} K`, rel(c, body, 1e-5) && rel(d, body, 1e-5));
  // double the depth: per-area and per-volume sources scale, totals do not
  await p.click("sx-stage-define");
  for (const id2 of ["Flux", "Flow", "Gen", "Power"]) {
    await p.node(await p.addressOf("part", `${id2} part`));
    await p.set("wbp-field-thickness", 20);
  }
  await p.solve(2);
  const g = await heats();
  check(`C24 depth doubled: flux ${num(-g["Flux held"])} W = 2 q A, total heat stays ${num(-g["Flow held"])} W`, rel(g["Flux held"], -2 * flux * A) && rel(g["Flow held"], -flux * A), g);
  check(`C24 volume doubled: generation ${num(-g["Gen held"])} W = 2 Q V, total power stays ${num(-g["Power held"])} W`, rel(g["Gen held"], -2 * gen * V) && rel(g["Power held"], -gen * V), g);
  await p.shot("C24-heat");
};

const surfaces = async () => {
  await p.newStudy("Surfaces");
  const L = 0.1, A = 0.02 * DEPTH, k = 50, h = 25, Ta = 300, eps = 0.8;
  await p.seed([k50,
    ...plate("Film", 0, 0, 100, 20), ...plate("Ins", 0, 30, 100, 20), ...plate("Glow", 0, 60, 100, 20),
    hot("Film", 400), hot("Ins", 400), hot("Glow", 800),
    load("convection", "Film h", "Film right", { h: Q(h, "W/(m^2 K)"), T_inf: Q(Ta, "K") }),
    load("convection", "Ins h", "Ins right", { h: Q(h, "W/(m^2 K)"), T_inf: Q(Ta, "K") }),
    load("symmetry", "Mirror", "Ins bottom", {}), load("adiabatic", "Lagging", "Ins top", {}),
    load("radiation_ambient", "Glow out", "Glow right", { emissivity: 0.8, T_inf: Q(Ta, "K") }),
    mesh(5)]);
  await p.solve();
  const q = await heats(), id = await runId();
  const want = (400 - Ta) / (L / (k * A) + 1 / (h * A));
  check(`C25.1 convection plate: dT / (L/kA + 1/hA) = ${num(want)} W, computed ${num(-q["Film h"])} W`, rel(q["Film h"], -want), q);
  const [a] = await temps(100, 10, id), [b] = await temps(100, 40, id);
  check(`C25.7 symmetry and insulated edges change nothing: ${num(b)} K against ${num(a)} K, heat ${num(-q["Ins h"])} W`, rel(a, b, 1e-9) && rel(q["Ins h"], q["Film h"], 1e-9), [a, b, q]);
  const [Ts] = await temps(100, 70, id);
  const rad = eps * SIGMA * A * (Ts ** 4 - Ta ** 4), cond = (k * A * (800 - Ts)) / L;
  check(`C25 radiation: eps sigma A (Ts^4 - Ta^4) at Ts = ${num(Ts)} K is ${num(rad)} W, computed ${num(-q["Glow out"])} W`, rel(q["Glow out"], -rad, 1e-3) && rel(rad, cond, 1e-3), { q, rad, cond });
  check("C25 signed balance: heat into each held edge equals heat leaving its free end", rel(q["Film held"], -q["Film h"], 1e-6) && rel(q["Glow held"], -q["Glow out"], 1e-4) && q["Film held"] > 0, q);
  await p.shot("C25-surfaces");
};

/** Linear interpolation in the air table of the program's own data file. */
const air = JSON.parse(readFileSync(`${REPO}/src/thermalfea/materials/data/fluids.json`, "utf8")).find((f) => f.name === "Air");
const at = (key, T) => {
  const i = Math.max(1, air.T.findIndex((t) => t >= T));
  return air[key][i - 1] + ((air[key][i] - air[key][i - 1]) * (T - air.T[i - 1])) / (air.T[i] - air.T[i - 1]);
};

const correlation = async () => {
  await p.newStudy("Film correlation");
  const A = 0.02 * DEPTH, k = 50, V = 4, length = 0.1, mult = 1.5, Ta = 300;
  await p.seed([k50, ...plate("Blow", 0, 0, 100, 20), ...plate("Still", 0, 30, 100, 20), hot("Blow", 500), hot("Still", 500),
    load("correlation_convection", "Forced", "Blow right", { correlation: "plate_forced_avg", fluid: "Air", T_inf: Q(Ta, "K"), velocity: Q(1, "m/s") }),
    load("correlation_convection", "Natural", "Still right", { correlation: "hplate_up_natural", fluid: "Air", T_inf: Q(Ta, "K") }),
    mesh(5)]);
  // C25.4 every setting by its control
  await p.node(await p.addressOf("load", "Forced"));
  await p.set("wbp-field-velocity", V);
  if (!(await p.ev(`document.querySelector('[data-testid="wbp-advanced"]').open`))) await p.click('[data-testid="wbp-advanced"] > summary');
  await p.set("wbp-field-char_length", 100);
  await p.set("wbp-field-multiplier", mult);
  await p.node(await p.addressOf("load", "Natural"));
  if (!(await p.ev(`document.querySelector('[data-testid="wbp-advanced"]').open`))) await p.click('[data-testid="wbp-advanced"] > summary');
  const pick = async (name, re) => p.pickOption(`wbp-field-${name}`, (await p.ev(`[...document.querySelector('[data-testid="wbp-field-${name}"]').options].map(o=>o.text)`)).find((o) => re.test(o)));
  await pick("face_direction", /up/i);
  await pick("wall_T_mode", /mean/i);
  await p.set("wbp-field-char_length", 10);
  const set = async (label, name) => (await p.field(await p.addressOf("load", label), name)).si;
  check("C25.4 velocity, length, multiplier, face direction and wall temperature are stored as set", (await set("Forced", "velocity")).value === V && rel((await set("Forced", "char_length")).value ?? (await set("Forced", "char_length")), length) && /up/.test(await set("Natural", "face_direction")) && /average|mean/.test(await set("Natural", "wall_T_mode")),
    [await set("Forced", "velocity"), await set("Forced", "char_length"), await set("Forced", "multiplier"), await set("Natural", "face_direction"), await set("Natural", "wall_T_mode")]);

  // C25.6 preview at two wall temperatures, nothing stored
  await p.node(await p.addressOf("load", "Forced"));
  const info = await p.txt("wbp-film-info");
  const before = await p.edits(), results = [];
  for (const T of [320, 450]) {
    await p.type("wbp-film-T", T);
    await p.click("wbp-film-run");
    await p.wait(`!!document.querySelector('[data-testid="wbp-film-result"]')`, 8000);
    results.push(await p.txt("wbp-film-result"));
    await p.ev(`document.querySelector('[data-testid="wbp-film"]').scrollIntoView({block:'end'})`);
    if (T === 450) await p.shot("C25.6-preview");
  }
  const formula = (Ts) => {
    const Tf = (Ts + Ta) / 2, nu = at("mu", Tf) / at("rho", Tf), Re = (V * length) / nu, Pr = (at("cp", Tf) * at("mu", Tf)) / at("k", Tf);
    return { h: (mult * 0.664 * Math.sqrt(Re) * Math.cbrt(Pr) * at("k", Tf)) / length, Re };
  };
  const shownH = results.map((t) => Number(/h = ([0-9.]+)/.exec(t)?.[1]));
  check(`C25.6 preview at 320 and 450 K: h = ${shownH.join(" and ")} against Nu = 0.664 Re^0.5 Pr^(1/3): ${num(formula(320).h)} and ${num(formula(450).h)}`, rel(shownH[0], formula(320).h, 0.01) && rel(shownH[1], formula(450).h, 0.01) && /Re \d/.test(results[0]) && /Nu \d/.test(results[0]), results);
  check("C25.6 the panel shows formula, validity and property temperature, and stores nothing", /Valid for/.test(info) && /Fluid properties at/.test(info) && /Nu/.test(info) && (await p.edits()) === before, info);

  await p.solve();
  const q = await heats(), id = await runId();
  const [Ts] = await temps(100, 10, id), [Tn] = await temps(100, 40, id);
  const f = formula(Ts), want = f.h * A * (Ts - Ta), cond = (k * A * (500 - Ts)) / length;
  check(`C25 correlated film solved: h A (Ts - Ta) = ${num(want)} W at Ts = ${num(Ts)} K, computed ${num(-q.Forced)} W`, rel(-q.Forced, want, 0.01) && rel(-q.Forced, cond, 1e-3), { q, want, cond, Re: f.Re });
  const films = (await p.post("result/films", { run_id: id })).data.result.films;
  const nat = films.find((x) => x.name === "Natural");
  const calc = (await p.post("tools/htc", { spec: { correlation: "hplate_up_natural", fluid: "Air", T_surface: Q(Tn, "K"), T_inf: Q(Ta, "K"), inputs: { length: Q(0.01, "m"), face_direction: "up" } } })).data.result;
  const hv = nat.h?.value ?? nat.h;
  check(`C25.4 natural film with face up and average wall temperature: solved h = ${num(hv)}, calculator at ${num(Tn)} K = ${num(calc.h_W_per_m2K)}`, rel(hv, calc.h_W_per_m2K, 0.01), nat);
};

const temperature = async () => {
  await p.newStudy("k of T");
  const L = 0.1, A = 0.02 * DEPTH;
  await p.seed([{ op: "add_material", name: "Table", fields: { k: Q(1, "W/(m K)") } }, { op: "add_material", name: "Formula", fields: { k: Q(1, "W/(m K)") } },
    ...plate("Tab", 0, 0, 100, 20, "Table"), ...plate("Exp", 0, 30, 100, 20, "Formula"),
    hot("Tab", 500), hot("Exp", 500), load("fixed_temperature", "Tab cold", "Tab right", { T: Q(300, "K") }), load("fixed_temperature", "Exp cold", "Exp right", { T: Q(300, "K") }), mesh(2)]);
  await p.node("material:Table");
  await p.click("wbp-mode-k-table");
  await p.paste("wbp-cell-k-0-0", "300\t10\n500\t30");
  let n = await p.edits();
  await p.click("wbp-apply-k");
  await p.edited(n);
  await p.node("material:Formula");
  await p.click("wbp-mode-k-expression");
  await p.set("wbp-field-k", "10 + 0.1*(T - 300)");
  await p.solve();
  const q = await heats();
  const want = (A / L) * ((10 + 30) / 2) * 200;
  check(`C18 k(T) table: (A/L) integral k dT = ${num(want)} W, computed ${num(q["Tab held"])} W`, rel(q["Tab held"], want, 1e-3), q);
  check(`C18.1 k(T) expression agrees with the table at known temperatures: ${num(q["Exp held"])} W`, rel(q["Exp held"], want, 1e-3) && rel(q["Exp held"], q["Tab held"], 1e-6), q);
  const id = await runId();
  const [Tm] = await temps(50, 10, id);
  // k = 10 + 0.1 (T - 300); the midpoint temperature halves the integral of k
  const Tw = 300 + (-10 + Math.sqrt(100 + 0.2 * (want * L / A / 2))) / 0.1;
  check(`C18 temperature at mid length ${num(Tw)} K, computed ${num(Tm)} K`, rel(Tm, Tw, 1e-3));

  // density and heat capacity are required for a transient
  await p.newStudy("Transient needs");
  await p.seed([...plate("Tab", 0, 0, 100, 20), k50, { op: "set_analysis", fields: { kind: "transient", end_time: Q(10, "s") } }].sort((a) => (a.op === "add_material" ? -1 : 0)));
  await p.click("wbp-tree-add-materials");
  await p.waitId("wbp-create");
  await p.choose("wbp-field-source", "Custom values");
  await p.type("wbp-field-name", "No mass");
  await p.type("wbp-field-k", 5);
  await p.create();
  const open = (await p.model()).unresolved.map((u) => u.field);
  check("C18 a transient material without density and specific heat is unfinished and blocks solving", open.includes("rho") && open.includes("cp"), open);
};

const contact = async () => {
  await p.newStudy("Contact");
  const L = 0.05, k = 50, h = 1000, A = 0.02 * DEPTH;
  await p.seed([k50, ...plate("Near", 0, 0, 50, 20), ...plate("Far", 50, 0, 50, 20),
    { op: "add_selection", name: "Joint", target: { dim: 1, x: [50, 50], unit: "mm" } },
    hot("Near", 400), load("fixed_temperature", "Far cold", "Far right", { T: Q(300, "K") }), mesh(5)]);
  await p.click("wbp-tree-add-contacts");
  await p.waitId("wbp-create");
  await p.choose("wbp-field-target", "Joint");
  await p.type("wbp-field-conductance", h);
  await p.create();
  await p.solve(1);
  const flux = 100 / ((2 * L) / k + 1 / h);
  const c = await heats();
  const reply = (await p.post("result/contacts", { run_id: await runId() })).data.result.contacts[0];
  const [a, b] = reply.sides.map((s) => s.mean.value);
  check(`C27.2 contact jump q/h = ${num(flux / h)} K, computed ${num(Math.abs(a - b))} K`, rel(Math.abs(a - b), flux / h), reply.sides);
  check(`C27 finite contact: heat q A = ${num(flux * A)} W, held edge ${num(c["Near held"])} W, contact transfers ${num(Math.abs(reply.heat.value))} W, counted once`, rel(c["Near held"], flux * A) && rel(Math.abs(reply.heat.value), flux * A) && rel(c["Far cold"], -flux * A), [c, reply.heat]);
  const both = await temps(50, 10);
  check(`C27 both sides are reported at the joint: ${both.map(num).join(" and ")} K`, both.length === 2 && rel(Math.max(...both), 400 - (flux * L) / k, 1e-5) && rel(Math.min(...both), 300 + (flux * L) / k, 1e-5));
  await p.shot("C27-contact");
  await p.click("sx-stage-define");
  const gap = await p.addressOf("contact", "Contact");
  await p.node(gap);
  const n = await p.edits();
  await p.click("wbp-action-remove");
  await p.edited(n);
  await p.solve(2);
  const perfect = await heats(), one = await temps(50, 10);
  check(`C27 without a contact the joint is perfect: ${num(perfect["Near held"])} W = k A dT / 2L = ${num((k * A * 100) / (2 * L))} W, one temperature`, rel(perfect["Near held"], (k * A * 100) / (2 * L)) && Math.abs(Math.max(...one) - Math.min(...one)) < 1e-6 && rel(one[0], 350, 1e-6), [perfect, one]);
};

const resultUnits = async () => {
  await p.newStudy("Result units");
  await p.seed([k50, ...plate("Bar", 0, 0, 100, 20), hot("Bar", 373.15), load("fixed_temperature", "Bar cold", "Bar right", { T: Q(293.15, "K") }), mesh(5)]);
  await p.solve();
  const page = async () => {
    await p.click("sx-stage-evaluate");
    await sleep(1500);
    return `${await p.txt("sx-evaluate")}\n${await p.html("#sx-main")}\n${await p.txt("sx-lower")}`;
  };
  const kelvin = await page();
  const solved = await p.txt("sx-state");
  const chooseUnit = async (preset) => {
    await p.click("sx-stage-define");
    await p.click("sx-menu");
    await p.click("sx-tool-units");
    await p.waitId("wbt-preset");
    await sleep(600);
    await p.choose("wbt-preset", preset);
    await sleep(400);
    const all = await p.ev(`[...document.querySelector('[data-testid="wbt-unit.temperature"]').options].map(o=>o.text)`);
    await p.choose("wbt-unit.temperature", all.find((o) => /C/.test(o)));
    await sleep(400);
    const before = await p.edits();
    await p.click("wbt-apply");
    await p.edited(before);
    if (await p.vis("sx-tool")) await p.click("sx-tool-close");
  };
  await chooseUnit("US customary");
  const celsius = await page();
  await p.shot("C07.3-results");
  const has = (t, re) => re.test(t);
  check("C07.3 results follow the chosen units: kelvin and mm before, degC and inches after, the same temperatures", has(kelvin, /373\.1/) && has(celsius, /°C/) && has(celsius, /\b100(\.0+)?\b/) && !has(celsius, /373\.1/), { kelvin: kelvin.slice(0, 700), celsius: celsius.slice(0, 700) });
  check("C07.3 changing units needs no new solution", (await p.txt("sx-state")) === solved && /solved/.test(solved), [solved, await p.txt("sx-state")]);
};

await sections(p, [
  ["resultUnits", ["C07.3"], resultUnits],
  ["annulus", ["C15"], annulus],
  ["orthotropic", ["C17"], orthotropic],
  ["sources", ["C24"], sources],
  ["surfaces", ["C25"], surfaces],
  ["correlation", ["C25.4", "C25.6"], correlation],
  ["temperature", ["C18"], temperature],
  ["contact", ["C27"], contact],
]);
