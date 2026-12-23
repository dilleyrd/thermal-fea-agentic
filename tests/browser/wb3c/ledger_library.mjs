// 3C ledger, physics inputs: units, material and fluid libraries, loads and contacts.
// Usage: node tests/browser/wb3c/ledger_library.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
// LEDGER_ONLY=name,name runs single sections.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { OUT, REPO, check, serve, sleep, tab } from "./lib.mjs";
import { physics, Q, q, rel, sections, BASE_MODEL, EDGES, PARTS } from "./help_physics.mjs";

await serve();
const p = physics(await tab());
await p.start();

// a user library with one fluid, in the run's own APPDATA
const fluidData = JSON.parse(readFileSync(`${REPO}/src/thermalfea/materials/data/fluids.json`, "utf8"));
mkdirSync(`${OUT}/appdata/ThermalFEA`, { recursive: true });
writeFileSync(`${OUT}/appdata/ThermalFEA/materials.json`, JSON.stringify({ solids: [], fluids: [{ ...fluidData.find((r) => /^water$/i.test(r.name)), name: "test brine" }] }));

const text = () => p.txt("#sx-props");
const has = (id) => p.vis(id);
const si = async (address, name) => (await p.field(address, name)).si;
const selectedText = (id) => p.ev(`document.querySelector(${JSON.stringify(q(id))})?.selectedOptions[0]?.text ?? null`);
const options = (id) => p.ev(`[...document.querySelector(${JSON.stringify(q(id))}).options].map(o=>o.text)`);
const refusal = async (name) => (await p.txt(`wbp-error-${name}`));
/** Create from the open add form and report the reply. */
async function added(group) {
  const r = await p.create();
  if (r.status !== 200) check(`setup create ${group}`, false, r.data);
  return r.data?.results?.at(-1)?.address;
}
async function addForm(group) {
  if (!(await has(`wbp-tree-add-${group}`))) await p.click("sx-stage-define");
  await p.click(`wbp-tree-add-${group}`);
  await p.waitId("wbp-create");
  await sleep(150);
}
/** Pick the n-th drawn surface from the left with the mouse. */
async function pickSurface(n) {
  await p.click("wbp-pick-target");
  const list = await p.ev(`[...document.querySelectorAll('[data-testid^="wb-entity-2-"]')].map(e=>({tag:+e.dataset.testid.split('-').pop(), x:e.getBoundingClientRect().left}))`);
  await p.clickEntity(2, list.sort((a, b) => a.x - b.x)[n].tag);
  await p.click("wbp-pick-finish");
  await sleep(200);
}
/** Click a button that edits, and wait for its reply. */
async function act(id) {
  const n = await p.edits();
  await p.click(id);
  const r = await p.edited(n);
  await sleep(300);
  return r;
}
const names = async (group) => (await p.model()).tree.groups.find((g) => g.key === group).children.map((c) => c.label);

const units = async () => {
  await p.newStudy("Units");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, { op: "add_load", kind: "fixed_temperature", name: "Hot", target: "West", fields: { T: Q(373.15, "K") } }]);
  const part = await p.addressOf("part", "Left"), load = await p.addressOf("load", "Hot");
  const stored = async () => JSON.stringify([await si(part, "thickness"), await si(load, "T"), await si("material:Solid", "k"), await si("geometry:left", "width")]);
  const want = await stored();
  const openUnits = async () => {
    await p.click("sx-menu");
    await p.click("sx-tool-units");
    await p.waitId("wbt-preset");
    await sleep(600);
  };
  const shown = async () => {
    await p.node(part);
    const t = [await p.value(q("wbp-field-thickness")), await selectedText("wbp-unit-thickness")];
    await p.node(load);
    return [...t, await p.value(q("wbp-field-T")), await selectedText("wbp-unit-T")];
  };
  const first = await shown();
  check("C07.1 a new study starts in SI (mm)", first[0] === "10" && first[1] === "mm" && first[3] === "K", first);
  const length = { "SI (m)": [0.01, "m"], "US customary": [0.01 / 0.0254, "in"], "SI (mm)": [10, "mm"] };
  for (const preset of Object.keys(length)) {
    await openUnits();
    if (preset === "SI (m)") {
      const offered = await options("wbt-preset");
      check("C07.1 presets SI (m), SI (mm), US customary and the current choices are offered", ["SI (m)", "SI (mm)", "US customary", "Custom (keep current choices)"].every((x) => offered.includes(x)), offered);
    }
    await p.choose("wbt-preset", preset);
    await sleep(500);
    await act("wbt-apply");
    const got = await shown();
    check(`C07.1 ${preset}: the same stored values are shown converted`, (await stored()) === want && rel(Number(got[0]), length[preset][0], 1e-9) && got[1] === length[preset][1], got);
  }
  // Deviation from the row text (owner decision D/AD): display units are presentation, not an undo step
  const history = async () => JSON.stringify((await p.model()).undo);
  const steps = await history();
  await openUnits();
  await p.choose("wbt-preset", "US customary");
  await sleep(500);
  await act("wbt-apply");
  const us = await shown();
  await openUnits();
  await p.choose("wbt-preset", "SI (mm)");
  await sleep(500);
  await act("wbt-apply");
  const back = await shown();
  check("C07.1 deviation (units are presentation, no undo step): stored SI and undo list unchanged, the previous preset restores the display", (await stored()) === want && (await history()) === steps && us[1] === "in" && back[1] === "mm" && back[0] === "10", { us, back, steps });
  await openUnits();
  await p.choose("wbt-preset", "US customary");
  await sleep(500);
  await act("wbt-apply");
  await openUnits();
  await p.choose("wbt-unit.temperature", (await options("wbt-unit.temperature")).find((o) => /C/.test(o)));
  await sleep(500);
  await p.shot("C07-units");
  await act("wbt-apply");
  const after = await shown();
  check("C07.2 temperature alone switched to degC: 373.15 K reads 100, the length unit is unchanged", after[2] === "100" && after[3] === "°C" && after[1] === "in" && (await stored()) === want, after);
  await openUnits();
  const rows = await p.ev(`[...document.querySelectorAll('[data-testid^="wbt-unit."]')].map(e=>e.dataset.testid.slice(9))`);
  const all = ["temperature", "length", "area", "angle", "time", "velocity", "conductivity", "htc", "heat_flux", "heat_gen", "power", "density", "specific_heat", "mass_flow", "pressure"];
  check("C07.2 each of the 15 quantities is selectable on its own", all.every((x) => rows.includes(x)), rows);
  await p.click("wbt-close");
  await p.node(load);
  await p.choose("wbp-unit-T", "K");
  await sleep(600);
  check("C07 the absolute temperature read in K again is 373.15, stored unchanged", (await p.value(q("wbp-field-T"))) === "373.15" && (await stored()) === want, await p.value(q("wbp-field-T")));
};

const materials = async () => {
  await p.newStudy("Materials");
  await p.seed([BASE_MODEL[0]]);
  await addForm("materials");
  await p.choose("wbp-field-source", "Custom values");
  await p.type("wbp-field-name", "Blank");
  const blank = await added("materials");
  const f = await p.field(blank, "k");
  check("C16.1 a new material has no properties and is unfinished until set", f.unresolved && f.si === null && (await p.model()).unresolved.length >= 1, f);
  await p.node(blank);
  await p.set("wbp-field-k", "14");
  await p.set("wbp-field-rho", "7900");
  await p.set("wbp-field-cp", "477");
  await act("wbp-action-copy");
  check("C16.1 duplicate", (await names("materials")).length === 2, await names("materials"));
  await p.seed([{ op: "add_part", name: "Body", target: { geometry: ["left"] }, material: "Blank", thickness: Q(10, "mm") }]);
  await p.node("material:Blank");
  await p.set("wbp-field-name", "Steel 304");
  const body = await p.addressOf("part", "Body");
  check("C16.1 rename updates the part that uses it", (await si(body, "material")) === "Steel 304", await names("materials"));
  const other = (await names("materials")).find((x) => x !== "Steel 304");
  await p.node(`material:${other}`);
  await act("wbp-action-remove");
  check("C16.1 delete", (await names("materials")).join() === "Steel 304", await names("materials"));

  // C16.2 search the library inside the material
  await p.node("material:Steel 304");
  await p.type("wbp-library-search", "copper", { leave: false });
  await sleep(300);
  const found = await options("wbp-library-entry");
  check("C16.2 the From library box filters by the search text", found.length >= 1 && found.every((o) => /copper/i.test(o)), found);
  await p.choose("wbp-library-entry", found[0]);
  await act("wbp-library-use");
  const k = await si("material:Steel 304", "k"), source = async () => (await p.object("material:Steel 304")).source;
  check("C16.2 Use library values copies k, rho, cp and the source; the part keeps its material", k.value > 380 && k.value < 405 && (await si("material:Steel 304", "rho")).value > 8900 && (await source()).state === "library" && /copper/i.test((await source()).entry) && (await si(body, "material")) === "Steel 304" && (await names("materials")).join() === "Steel 304", [k, await source(), await names("materials")]);
  await p.node("material:Steel 304");
  check("C16.3 the panel says the values are the library's", /Source: library/.test(await p.txt("wbp-source")), await p.txt("wbp-source"));
  await p.set("wbp-field-k", "123");
  check("C16.3 an edit is reported with the changed field", /edited/.test(await p.txt("wbp-source")) && /differs: k/.test(await p.txt("wbp-source")), await p.txt("wbp-source"));
  await p.shot("C16.3-edited");
  if (await has("wbp-restore")) await act("wbp-restore");
  check("C16.3 Restore library values returns the entry's k", (await si("material:Steel 304", "k")).value === k.value && /Source: library/.test(await p.txt("wbp-source")), await si("material:Steel 304", "k"));

  // C16.4 and C16.5 the library dialog
  const openLib = async (search) => {
    await p.click("sx-menu");
    await p.click("sx-tool-materials");
    await p.waitId("wbt-tab-solids");
    await sleep(900);
    if (search) { await p.type("wbt-search", search, { leave: false }); await sleep(300); }
  };
  await openLib("copper");
  const detail = await p.txt("wbt-materials");
  check("C16.4 the Built-in and My library tabs list solids with a property summary", /Conductivity/.test(detail) && /Density/.test(detail) && /Source:/.test(detail) && (await has("wbt-tab-user")), detail.slice(0, 500));
  for (let i = 0; i < 2; i += 1) {
    if (i) await openLib("copper");
    await act("wbt-copy");
  }
  const copies = (await names("materials")).filter((x) => /copper/i.test(x));
  check("C16.4 copying the same solid twice renames the second", copies.length === 2 && copies[0] !== copies[1], await names("materials"));
  await p.node("material:Steel 304");
  await p.set("wbp-field-k", "123");
  await p.click("wbp-library-save");
  await sleep(900);
  const mine = () => p.txt("wbt-materials");
  const userTab = async () => { await openLib(); await p.click("wbt-tab-user"); await sleep(300); };
  await userTab();
  check("C16.5 the saved material is in My library with its values", /Steel 304/.test(await mine()) && /123/.test(await mine()), (await mine()).slice(0, 400));
  await p.shot("C16.5-mine");
  await p.click("wbt-close");
  await p.reload();
  await userTab();
  const restarted = /Steel 304/.test(await mine());
  await p.click("wbt-remove-user");
  await sleep(1200);
  const onDisk = readFileSync(`${OUT}/appdata/ThermalFEA/materials.json`, "utf8");
  check("C16.5 the entry is still there after a reload and can be removed from the file", restarted && /No match/.test(await mine()) && !/Steel 304/.test(onDisk) && /test brine/.test(onDisk), { restarted, now: (await mine()).slice(0, 300) });
  await p.click("wbt-close");
  check("C16 a model keeps its copied values after the library entry is gone", (await si("material:Steel 304", "k")).value === 123, await si("material:Steel 304", "k"));

  // C16.6 fluids for a stream
  await addForm("streams");
  const fluids = (await options("wbp-field-fluid")).filter((t) => !/choose|mixed/.test(t));
  check("C16.6 the fluid field offers the 16 built-in fluids and the file-defined one", fluidData.length === 16 && fluidData.every((x) => fluids.includes(x.name)) && fluids.includes("test brine"), fluids);

  // C17 and C18 editors
  await p.node("material:Steel 304");
  const iso = !(await has("wbp-field-k2"));
  await act("wbp-field-orthotropic");
  check("C17.1 choosing directional copies k into k2", iso && (await si("material:Steel 304", "k2"))?.value === 123 && (await has("wbp-field-k2")), await si("material:Steel 304", "k2"));
  await act("wbp-field-orthotropic");
  const cleared = (await si("material:Steel 304", "k2")) === null;
  await p.click("wbp-undo");
  await sleep(1000);
  check("C17.1 isotropic clears k2 and one undo brings it back", cleared && (await si("material:Steel 304", "k2"))?.value === 123, await si("material:Steel 304", "k2"));
  await p.node(body);
  await p.choose("wbp-unit-material_angle", (await options("wbp-unit-material_angle")).find((o) => /deg/i.test(o))).catch(() => {});
  await sleep(300);
  await p.set("wbp-field-material_angle", "90");
  check("C17.2 90 deg is stored as pi/2 rad", rel(await si(body, "material_angle"), Math.PI / 2, 1e-9), await si(body, "material_angle"));

  await p.node("material:Steel 304");
  await p.click("wbp-mode-k-table");
  await p.paste("wbp-cell-k-0-0", "300\t14\n600\t20");
  const applied = await act("wbp-apply-k");
  const table = await si("material:Steel 304", "k");
  check("C18.1 a k(T) table is stored", table.mode === "table" && table.variable === "T" && table.y.join() === "14,20", [table, applied?.status, applied?.data?.error, await refusal("k")]);
  // Apply pressed again while the saved table is still being read back: the old constant must not return
  await p.click("wbp-undo");
  await sleep(1000);
  const back = (await si("material:Steel 304", "k")).value === 123;
  await p.click("wbp-mode-k-table");
  await p.paste("wbp-cell-k-0-0", "300\t14\n600\t20");
  await p.ev(`window.__rules.push({route:'/api/study/model/object',mode:'hold'})`);
  const sent = await p.edits();
  await p.click("wbp-apply-k");
  const held = await p.ev(`new Promise(async z=>{for(let i=0;i<100&&!window.__q.length;i+=1) await new Promise(y=>setTimeout(y,50)); z(window.__q.length)})`);
  await p.click("wbp-apply-k");
  await p.ev(`window.__q.splice(0).forEach(z=>z())`);
  await sleep(1200);
  const kept = await si("material:Steel 304", "k");
  check("C18.1 pressing Apply twice stores the table once and keeps it", back && held === 1 && kept.mode === "table" && kept.y.join() === "14,20" && (await p.edits()) === sent + 1, [back, held, kept, sent, await p.edits()]);
  await p.click("wbp-mode-cp-expression");
  await p.set("wbp-field-cp", "450 + 0.2*T");
  check("C18.1 a cp(T) expression is stored", (await si("material:Steel 304", "cp")).mode === "expression", await si("material:Steel 304", "cp"));
  await p.click("wbp-mode-rho-expression");
  await p.set("wbp-field-rho", "7900 + t");
  check("C18.1 t is refused in a property", /may depend on T only/.test(await text()) && (await si("material:Steel 304", "rho"))?.mode !== "expression", await refusal("rho"));
  await p.set("wbp-field-rho", "7900 + x");
  check("C18.1 x is refused in a property", /may depend on T only/.test(await text()), await refusal("rho"));
  await p.click("wbp-mode-rho-constant");
  await p.set("wbp-field-rho", "-1");
  check("C18.1 a property must be positive", /positive|at least|more than|greater/i.test(await refusal("rho")), await refusal("rho"));
};

const loads = async () => {
  await p.newStudy("Loads");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS]);
  const TYPES = ["fixed_temperature", "heat_flux", "heat_flow", "heat_generation", "heat_power", "convection", "correlation_convection", "radiation_ambient", "symmetry", "adiabatic"];
  await addForm("loads");
  const offered = await p.ev(`[...document.querySelectorAll('[data-testid^="wbp-add-load-"]')].map(e=>e.dataset.testid.slice(13))`);
  check("C26.1 Add lists the ten load types", TYPES.every((t) => offered.includes(t)) && offered.length === 10, offered);
  const make = async (kind, target, fill = async () => {}) => {
    await addForm("loads");
    await p.click(`wbp-add-load-${kind}`);
    await p.choose("wbp-field-target", target);
    await fill();
    return added(kind);
  };
  const T = await make("fixed_temperature", "West", async () => { await p.click("wbp-mode-T-expression"); await p.type("wbp-field-T", "100 + 10*x"); });
  const flux = await make("heat_flux", "East", async () => { await p.click("wbp-mode-q-expression"); await p.type("wbp-field-q", "500*t"); });
  const flow = await make("heat_flow", "East", () => p.type("wbp-field-P", 10));
  const unit = async (name, re) => p.choose(`wbp-unit-${name}`, (await options(`wbp-unit-${name}`)).find((o) => re.test(o)));
  const gen = await make("heat_generation", "Left", async () => { await unit("Q", /mm/); await p.type("wbp-field-Q", 0.001); });
  const power = await make("heat_power", "Right", () => p.type("wbp-field-P", 5));
  check("C24.1 fixed temperature 100 + 10x on an edge", (await si(T, "T")).mode === "expression" && /10\s*\*\s*x/.test((await si(T, "T")).expression), await si(T, "T"));
  check("C24.2 heat flux as a function of time", (await si(flux, "q")).mode === "expression" && /500\s*\*\s*t/.test((await si(flux, "q")).expression), await si(flux, "q"));
  check("C24.3 total heat flow 10 W", (await si(flow, "P")).value === 10, await si(flow, "P"));
  check("C24.4 generation on one part, typed in W/mm^3 and stored in W/m^3", rel((await si(gen, "Q")).value, 1e6) && (await si(gen, "selection")) === "Left", [await si(gen, "Q"), await si(gen, "selection")]);
  check("C24.5 total power 5 W on one part", (await si(power, "P")).value === 5 && (await si(power, "selection")) === "Right", await si(power, "P"));
  await p.node(T);
  await p.set("wbp-field-T", "-5 + T");
  check("C24.1 a fixed temperature may not depend on T", /may depend on t, x, y only/.test(await text()), await refusal("T"));
  await p.set("wbp-field-T", "100 + 10*x");
  await p.node(flow);
  await p.click("wbp-mode-P-expression");
  await p.set("wbp-field-P", "10*x");
  check("C24.3 total heat flow may depend on time only", /may depend on t only/.test(await text()), await refusal("P"));
  await p.set("wbp-field-P", "10");
  await p.node(gen);
  const targets = await options("wbp-field-selection");
  check("C24.4 generation offers parts, not boundaries", targets.includes("Right") && !targets.includes("West"), targets);

  // C25.2 radiation needs its inputs before it exists
  await addForm("loads");
  await p.click("wbp-add-load-radiation_ambient");
  await p.choose("wbp-field-target", "West");
  let n = await p.edits();
  await p.click("wbp-create");
  await sleep(500);
  const why = await p.txt("wbp-panel-error");
  await p.type("wbp-field-emissivity", "1.5");
  await p.type("wbp-field-T_inf", "300");
  await p.click("wbp-create");
  await sleep(500);
  const why2 = await p.txt("wbp-panel-error");
  check("C25.2 no radiation load without emissivity and surroundings, or with emissivity 1.5", /emissivity/.test(why) && /surroundings/.test(why) && /at most 1/.test(why2) && (await p.edits()) === n, [why, why2]);
  await p.shot("C25.2-refused");
  await p.type("wbp-field-emissivity", "0.8");
  const rad = await added("radiation_ambient");
  await p.node(rad);
  await sleep(600);
  await p.click("wbp-mode-emissivity-table");
  await p.paste("wbp-cell-emissivity-0-0", "300\t0.8\n600\t0.6");
  await act("wbp-apply-emissivity");
  check("C25.2 emissivity stays editable as a function", (await si(rad, "emissivity")).mode === "table", await si(rad, "emissivity"));
  await addForm("loads");
  await p.click("wbp-add-load-correlation_convection");
  await p.choose("wbp-field-target", "East");
  n = await p.edits();
  await p.click("wbp-create");
  await sleep(500);
  const need = await p.txt("wbp-panel-error");
  check("C25.3 no correlation load without correlation, fluid and fluid temperature", /correlation/.test(need) && /fluid/.test(need) && /temperature/.test(need) && (await p.edits()) === n, need);
  const choices = await options("wbp-field-correlation");
  check("C25.3 only external correlations are offered for a load", choices.length >= 20 && !choices.some((c) => /duct/i.test(c)), choices);

  const conv = await make("convection", "West", async () => { await p.type("wbp-field-h", 25); await p.type("wbp-field-T_inf", 293.15); });
  const sym = await make("symmetry", "Joint");
  const ins = await make("adiabatic", "West");
  check("C25.7 symmetry and insulated are explicit boundary objects", !!sym && !!ins && (await p.object(sym)).title !== (await p.object(ins)).title, [sym, ins]);
  await addForm("loads");
  await p.click("wbp-add-load-correlation_convection");
  await p.choose("wbp-field-target", "East");
  await p.choose("wbp-field-correlation", choices.find((c) => /flat plate/i.test(c) && /average/i.test(c)));
  await p.choose("wbp-field-fluid", "Air");
  await p.type("wbp-field-T_inf", 300);
  await p.type("wbp-field-velocity", 2);
  const vel = await added("correlation");
  const list = await names("loads");
  check("C26.1 all ten types were added, each with its own default name", list.length === 10 && new Set(list).size === 10 && [T, flux, flow, gen, power, rad, conv, sym, ins, vel].every(Boolean), list);

  // C26.2 and C26.3
  await p.node(conv);
  await p.set("wbp-field-name", list[0]);
  check("C26.2 a load name in use is refused", /already used/.test(await text()), await refusal("name"));
  await p.click("wbp-revert-name").catch(() => {});
  await p.set("wbp-field-name", "Side film");
  await act("wbp-action-copy");
  const order = await names("loads");
  check("C26.2 the duplicate is inserted after its original", order.length === 11 && order[order.indexOf("Side film") + 1]?.startsWith("Side film"), order);
  const copy = await p.addressOf("load", order[order.indexOf("Side film") + 1]);
  await p.click(q(`wbp-menu-${copy}`));
  await act("wbp-act-remove");
  const removed = (await names("loads")).length;
  await p.click("wbp-undo");
  await sleep(1000);
  check("C26.2 delete is undone by Undo", removed === 10 && (await names("loads")).length === 11, [removed, (await names("loads")).length]);
  await p.node(conv);
  await act("wbp-action-suppress");
  const off = (await si(conv, "active")) === false && /Suppressed/i.test(await p.html(q(`wbp-node-${conv}`)));
  await p.shot("C26-suppressed");
  await act("wbp-action-suppress");
  check("C26.3 a suppressed load stays in the list, marked, and can be activated again", off && (await si(conv, "active")) === true && (await names("loads")).includes("Side film"));
  check("C26 named loads can be duplicated, renamed, suppressed, reactivated and removed", off && removed === 10);

  // C27 contacts
  const unit_ = unit;
  await addForm("contacts");
  await p.choose("wbp-field-target", "Joint");
  const gap = await added("contacts");
  const c0 = await p.field(gap, "conductance");
  check("C27.1 a contact added without a conductance is unfinished, not given a number", c0.unresolved && c0.si === null, c0);
  await p.node(gap);
  await p.set("wbp-field-conductance", "-5");
  check("C27.2 a negative conductance is refused", /at least|negative|positive/i.test(await refusal("conductance")), await refusal("conductance"));
  await unit_("conductance", /mm/);
  await sleep(600);
  await p.set("wbp-field-conductance", "0.001");
  check("C27.2 finite conductance typed in W/mm^2K is stored as 1000 W/m2K", rel((await si(gap, "conductance")).value, 1000), await si(gap, "conductance"));
  await p.click("wbp-mode-conductance-expression");
  await p.set("wbp-field-conductance", "0.001 + T");
  check("C27.2 temperature dependence is refused", /may depend on t, x, y only/.test(await text()), await refusal("conductance"));
  await p.click("wbp-mode-conductance-constant");
  await p.set("wbp-field-conductance", "1000");
  await p.set("wbp-field-name", "Paste gap");
  const renamed = (await names("contacts")).join() === "Paste gap";
  await act("wbp-action-remove");
  check("C27.1 a contact can be renamed and removed", renamed && !(await names("contacts")).length, await names("contacts"));
};

await sections(p, [
  ["units", ["C07.1", "C07.2"], units],
  ["materials", ["C16.1", "C16.2", "C16.3", "C16.4", "C16.5", "C16.6", "C17.1", "C17.2", "C18.1"], materials],
  ["loads", ["C24.1", "C25.2", "C25.3", "C25.7", "C26.1", "C26.2", "C26.3", "C27.1", "C27.2"], loads],
]);
