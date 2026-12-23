// 3C ledger, physics inputs: parts, review, tree nodes, function editors, axisymmetric labels.
// Usage: node tests/browser/wb3c/ledger_physics.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
// LEDGER_ONLY=name,name runs single sections.
import { check, serve, sleep, tab } from "./lib.mjs";
import { physics, Q, q, rel, sections, BASE_MODEL, EDGES, PARTS } from "./help_physics.mjs";

await serve();
const p = physics(await tab());
await p.start();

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

const parts = async () => {
  await p.newStudy("Parts");
  await p.seed(BASE_MODEL);
  await addForm("parts");
  await p.type("wbp-field-name", "Left");
  await pickSurface(0);
  await p.choose("wbp-field-material", "Solid");
  await p.type("wbp-field-thickness", 10);
  const left = await added("parts");
  check("C14.2 first part takes a picked surface, material and 10 mm", (await si(left, "material")) === "Solid" && rel(await si(left, "thickness"), 0.01), await si(left, "thickness"));
  const model = await p.model();
  check("C14 the surface without a part is named as an issue", model.issues.some((i) => /part|surface|assign|material/i.test(i.message)), model.issues.map((i) => i.message));
  await p.click("sx-issues");
  await sleep(300);
  check("C14 the unassigned surface is listed in the page", /assign|without|no part/i.test(await text()), (await text()).slice(0, 300));
  await addForm("parts");
  await p.type("wbp-field-name", "Again");
  await pickSurface(0);
  await p.choose("wbp-field-material", "Solid");
  await p.type("wbp-field-thickness", 5);
  const dup = await p.create();
  const overlap = (await p.model()).issues.filter((i) => /Again/.test(i.message) || /more than one|already|twice|overlap/i.test(i.message));
  check("C14 a second part on the same surface is refused or reported as an error", dup.status === 422 || overlap.some((i) => i.severity === "error"), [dup.status, (await p.model()).issues.map((i) => `${i.severity} ${i.message}`)]);
  if (dup.status === 200) {
    await p.click("sx-issues");
    await sleep(300);
    check("C14 the duplicate assignment is listed in the page", /Again/.test(await text()), (await text()).slice(0, 400));
    await p.click("wbp-undo");
    await sleep(900);
  }
  await p.click("wbp-reset").catch(() => {});
  await addForm("parts");
  await p.type("wbp-field-name", "Left");
  await pickSurface(1);
  await p.choose("wbp-field-material", "Solid");
  const same = await p.create();
  check("C14.1 a part name in use is refused", same.status === 422 && /name|used|already/i.test(same.data.error), same.data?.error);
  await p.type("wbp-field-name", "Right");
  await p.choose("wbp-field-material", "Aluminum, Pure");
  await p.type("wbp-field-thickness", "4");
  const right = await added("parts");
  check("C14.2 second part takes a library material and another thickness", /alumin/i.test(await si(right, "material")) && rel(await si(right, "thickness"), 0.004), [await si(right, "material"), await si(right, "thickness")]);
  await p.node(left);
  await p.set("wbp-field-name", "West part");
  check("C14.1 rename by the Name field", (await p.addressOf("part", "West part")) === left && /West part/.test(await p.html(q(`wbp-node-${left}`))), await text());
  await p.set("wbp-field-thickness", "-3");
  const err = await refusal("thickness");
  check("C14.2 thickness must be positive: message under the field, no negative number stored", /positive|at least|more than|greater/i.test(err) && (await si(left, "thickness")) !== -0.003, [err, await si(left, "thickness")]);
  check("C01.4 an out-of-range value is explained under the field and kept out of the model", !!err && (await si(left, "thickness")) !== -0.003, err);
  await p.set("wbp-field-thickness", "abc");
  check("C01.4 an unreadable value is explained under the field", /number/i.test(await refusal("thickness")), await refusal("thickness"));
  await p.set("wbp-field-thickness", "2,5");
  check("C01.4 decimal comma 2,5 mm is stored as 0.0025 m", rel(await si(left, "thickness"), 0.0025) && !(await has("wbp-error-thickness")), await si(left, "thickness"));
  await p.click(q(`wbp-menu-${right}`));
  await act("wbp-act-remove");
  check("C14.1 delete by the node menu", !(await p.addressOf("part", "Right")));
  await p.shot("C14-parts");
};

const review = async () => {
  await p.newStudy("Review");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS,
    { op: "add_load", kind: "fixed_temperature", name: "Hot", target: "West", fields: { T: Q(400, "K") } },
    { op: "add_load", kind: "fixed_temperature", name: "Cold", target: "East", fields: { T: Q(300, "K") } }]);
  await p.click("sx-preview");
  await p.waitId("sx-apply", 30000);
  await p.click("sx-apply");
  await p.wait(`/Saved r1/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`, 30000);
  await p.click("sx-stage-define");
  const part = await p.addressOf("part", "Left"), mat = "material:Solid", load = await p.addressOf("load", "Hot");
  await p.node(part);
  await p.type("wbp-field-thickness", "12", { leave: false });
  await p.node(mat);
  const partOnly = !(await has("wbp-field-thickness")) && (await has("wbp-field-k")) && !(await has("wbp-field-T"));
  await p.type("wbp-field-k", "61", { leave: false });
  await p.node(load);
  const loadOnly = !(await has("wbp-field-k")) && (await has("wbp-field-T"));
  await p.type("wbp-field-T", "411", { leave: false });
  await p.node(part);
  check("C01 each selection shows only its own properties", partOnly && loadOnly && (await has("wbp-field-thickness")) && !(await has("wbp-field-T")), { partOnly, loadOnly });
  await sleep(500);
  check("C01 edits left pending by switching objects are all applied", rel(await si(part, "thickness"), 0.012) && (await si(mat, "k")).value === 61 && (await si(load, "T")).value === 411 && (await p.value(q("wbp-field-thickness"))) === "12");
  await p.click("sx-preview");
  await p.waitId("sx-apply", 30000);
  const card = await p.txt("sx-review");
  check("C01 one review holds the part, material and load edits", /12/.test(card) && /61/.test(card) && /411/.test(card) && /Approve and save r2/.test(await p.txt("sx-apply")), card.slice(0, 700));
  await p.shot("C01-review");
};

const nodes = async () => {
  await p.newStudy("Nodes");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS,
    { op: "add_load", kind: "fixed_temperature", name: "Hot", target: "West", fields: { T: Q(400, "K") } },
    { op: "add_contact", name: "Gap", target: "Joint", conductance: Q(1000, "W/(m^2 K)") },
    { op: "add_stream", name: "Cooling", fields: { fluid: "water", mode: "through_plane", walls: ["East"], flow_area: Q(100, "mm^2"), wetted_perimeter: Q(40, "mm"), T_inlet: Q(300, "K"), mass_flow: Q(0.01, "kg/s") } },
    { op: "set_node", id: "in", inflow: Q(0.01, "kg/s") }, { op: "set_node", id: "out", pressure: Q(0, "Pa") },
    { op: "set_branch", id: "b1", node_from: "in", node_to: "out", kind: "duct", length: Q(1, "m"), stream: "Cooling" }]);
  const seen = {};
  for (const [name, address, field] of [
    ["geometry", "geometry:left", "width"], ["selection", "selection:West", null], ["material", "material:Solid", "k"], ["part", await p.addressOf("part", "Left"), "thickness"],
    ["load", await p.addressOf("load", "Hot"), "T"], ["contact", await p.addressOf("contact", "Gap"), "conductance"], ["stream", await p.addressOf("stream", "Cooling"), "flow_area"],
    ["node", "node:in", "inflow"], ["branch", "branch:b1", "length"]]) {
    await p.node(address);
    seen[name] = field ? await has(`wbp-field-${field}`) : await has("wbp-member-count");
  }
  for (const [name, node, field] of [["mesh", "mesh:settings", "global_size"], ["analysis", "analysis:settings", "analysis"], ["initial", "initial:settings", "kind"], ["model", "model:settings", "name"]]) {
    await p.click(`wbp-node-${node}`);
    await sleep(500);
    seen[name] = await p.ev(`!!document.querySelector('#sx-props [data-testid^="wbp-field-${field}"]')`);
  }
  await p.click("wbp-node-solution");
  await sleep(500);
  const solution = await p.txt("#sx-right");
  seen["result item"] = /solution|solve|result|run/i.test(solution);
  check("C01.1 every kind of tree node shows its own form", Object.values(seen).every(Boolean), { seen, solution: solution.slice(0, 200) });
  await p.shot("C01.1-solution");
  await p.click("sx-stage-define");
  check("C01.1 streams, nodes and branches are folded under one Flow node", (await has("wbp-node-flow")) && (await has("wbp-node-streams")) && (await has("wbp-node-nodes")));

  // C01.2 advanced line: hidden change counted, open state remembered
  await p.click("wbp-node-analysis:settings");
  await sleep(500);
  const shut = !(await p.ev(`document.querySelector('[data-testid="wbp-advanced"]')?.open`));
  await p.click('[data-testid="wbp-advanced"] > summary');
  await p.set("wbp-field-rtol", "1e-7");
  await p.click('[data-testid="wbp-advanced"] > summary');
  const summary = await p.html('[data-testid="wbp-advanced"] > summary');
  check("C01.2 the collapsed line counts the changed advanced value", shut && /1 changed/.test(summary), summary);
  await p.click('[data-testid="wbp-advanced"] > summary');
  await p.node("material:Solid");
  await p.click("wbp-node-analysis:settings");
  await sleep(500);
  check("C01.2 the advanced box stays open for the session", await p.ev(`document.querySelector('[data-testid="wbp-advanced"]').open`));

  // C01.3 rows that do not apply
  const steady = !(await has("wbp-field-end_time")) && !(await has("wbp-field-theta"));
  await p.pickOption("wbp-field-kind", (await options("wbp-field-kind")).find((o) => /trans/i.test(o)));
  await sleep(500);
  check("C01.3 transient fields appear only for a transient analysis", steady && (await has("wbp-field-end_time")), { steady });
  await p.click("wbp-node-initial:settings");
  await sleep(500);
  const uniform = (await has("wbp-field-value")) && !(await has("wbp-field-per_region-Left"));
  await p.pickOption("wbp-field-kind", (await options("wbp-field-kind")).find((o) => /part|region/i.test(o)));
  await sleep(600);
  const shown = await p.ev(`[...document.querySelector('[data-testid="wbp-field-kind"]').options].map(o=>o.text)`);
  check("C01.3 initial-condition choices are worded plainly", ["a value per part", "from a stored result"].every((t) => shown.includes(t)) && !shown.some((t) => /_/.test(t)), shown);
  check("C01.3 initial-condition rows follow the kind", uniform && !(await has("wbp-field-value")) && (await has("wbp-field-per_region-Left")) && (await has("wbp-field-per_region-Right")), (await text()).slice(0, 300));
  const part = await p.addressOf("part", "Left");
  await p.node(part);
  const noAngle = !(await has("wbp-field-material_angle"));
  await p.node("material:Solid");
  await act("wbp-field-orthotropic");
  await p.node(part);
  check("C01.3 the material angle row appears only for a directional material", noAngle && (await has("wbp-field-material_angle")), { noAngle });
  check("C17.2 the angle is offered for a directional material only", noAngle && (await has("wbp-field-material_angle")));
  await p.node(await p.addressOf("stream", "Cooling"));
  const noRatio = !(await has("wbp-field-diameter_ratio"));
  const noPath = !(await has("wbp-pick-path"));
  await p.pickOption("wbp-field-mode", (await options("wbp-field-mode")).find((o) => /path/i.test(o)));
  await sleep(400);
  const path = await has("wbp-pick-path");
  await p.pickOption("wbp-field-cross_section", (await options("wbp-field-cross_section")).find((o) => /annulus/i.test(o)));
  await sleep(500);
  check("C01.3 stream path and diameter ratio rows follow mode and cross-section", noRatio && noPath && path && (await has("wbp-field-diameter_ratio")), { noRatio, noPath, path, ratio: await has("wbp-field-diameter_ratio"), text: (await text()).slice(0, 400) });
  await p.shot("C01-stream");
};

const functions = async () => {
  await p.newStudy("Functions");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS,
    { op: "add_load", kind: "convection", name: "Film", target: "East", fields: { h: Q(25, "W/(m^2 K)"), T_inf: Q(20, "degC") } },
    { op: "add_stream", name: "Duct", fields: { fluid: "water", mode: "through_plane", walls: ["West"], flow_area: Q(100, "mm^2"), wetted_perimeter: Q(40, "mm"), T_inlet: Q(300, "K"), mass_flow: Q(0.01, "kg/s") } }]);
  const load = await p.addressOf("load", "Film");
  check("C25.1 h = 25 and a 20 degC fluid are stored as 25 W/m2K and 293.15 K", (await si(load, "h")).value === 25 && rel((await si(load, "T_inf")).value, 293.15), [await si(load, "h"), await si(load, "T_inf")]);
  await p.node(load);
  let n = await p.edits();
  await p.click("wbp-mode-h-table");
  await p.paste("wbp-cell-h-0-0", "300\t10\n350\t20\n400\t30\n450\t45");
  await sleep(300);
  check("C01.6 two pasted columns fill the table rows", (await p.value(q("wbp-cell-h-3-1"))) === "45" && (await has("wbp-cell-h-3-0")));
  await p.click("wbp-delrow-h-1");
  await p.edited(n);
  n = await p.edits();
  await p.click("wbp-addrow-h");
  await p.type("wbp-cell-h-3-0", "500", { leave: false });
  await p.type("wbp-cell-h-3-1", "60", { leave: false });
  await p.choose("wbp-extrapolate-h", "extend linearly");
  await p.edited(n);
  await sleep(600);
  let f = await si(load, "h");
  check("C01.6 delete a row, add a row, choose linear extrapolation", f.mode === "table" && f.x.join() === "300,400,450,500" && f.y.join() === "10,30,45,60" && f.extrapolate === "linear", f);
  await p.node(load);
  n = await p.edits();
  await p.type("wbp-cell-h-1-0", "200");
  await p.click("wbp-apply-h");
  await p.edited(n, 4000);
  await sleep(500);
  f = await si(load, "h");
  const said = await text();
  check("C01.6 temperatures that do not increase are refused with a message", /increas/i.test(said) && (!f || f.x.join() === "300,400,450,500"), [await refusal("h"), f]);
  await p.set("wbp-cell-h-1-0", "400");
  await act("wbp-apply-h");

  // C01.7 expressions: checked while typing, with a plot, before anything is applied
  await p.click("wbp-mode-T_inf-expression");
  n = await p.edits();
  await p.type("wbp-field-T_inf", "300 + 20*sin(t/600)", { leave: false });
  await p.wait(`!!document.querySelector('[data-testid="wbp-check-T_inf"] svg')`, 5000);
  const plot = await p.ev(`!!document.querySelector('[data-testid="wbp-check-T_inf"] svg')`);
  check("C01.7 a valid expression of t is previewed as a plot while typing", plot && (await p.edits()) === n, await p.html(q("wbp-check-T_inf")));
  await p.ev(`document.querySelector('[data-testid="wbp-check-T_inf"]').scrollIntoView({block:'center'})`);
  await p.shot("C01.7-expression");
  await p.type("wbp-field-T_inf", "300 + open(t)", { leave: false });
  await p.wait(`/✖/.test(document.querySelector('[data-testid="wbp-check-T_inf"]').innerText)`, 5000);
  check("C01.7 a function outside the set is refused while typing", /✖/.test(await p.html(q("wbp-check-T_inf"))) && (await p.edits()) === n, await p.html(q("wbp-check-T_inf")));
  await p.set("wbp-field-T_inf", "300 + 0.5*t");
  f = await si(load, "T_inf");
  check("C01.5 a field can be an expression", f.mode === "expression" && /0\.5/.test(f.expression), f);

  // C01.5 none for an optional field, then a reload
  const stream = await p.addressOf("stream", "Duct");
  await p.node(stream);
  await act("wbp-mode-mass_flow-none");
  check("C01.5 an optional function field can be set to none", (await si(stream, "mass_flow")) === null, await si(stream, "mass_flow"));
  await p.reload();
  await p.node(stream);
  const none = await p.ev(`document.querySelector('[data-testid="wbp-mode-mass_flow-none"]').checked`);
  await p.node(load);
  const kept = await p.ev(`[document.querySelector('[data-testid="wbp-mode-h-table"]').checked, document.querySelector('[data-testid="wbp-mode-T_inf-expression"]').checked]`);
  check("C01.5 none, table and expression modes survive a reload", none && kept[0] && kept[1] && (await p.value(q("wbp-field-T_inf"))).includes("0.5"), { none, kept });
  await p.click("wbp-mode-T_inf-constant");
  await p.set("wbp-field-T_inf", "310");
  check("C01.5 and back to a constant", (await si(load, "T_inf")).mode === "constant" && rel((await si(load, "T_inf")).value, 310), await si(load, "T_inf"));
};

const axis = async () => {
  await p.newStudy("Axis labels");
  await p.seed([BASE_MODEL[0]]);
  await p.click("wbp-node-analysis:settings");
  await sleep(500);
  const planar = await selectedText("wbp-field-analysis");
  await p.pickOption("wbp-field-analysis", (await options("wbp-field-analysis")).find((o) => /axi/i.test(o)));
  await sleep(800);
  await addForm("geometry");
  const form = await text();
  check("C15.1 the geometry type switches planar to axisymmetric and lengths are named r and z", /planar/i.test(planar) && /Lower-left r/.test(form) && /Lower-left z/.test(form), [planar, form.slice(0, 300)]);
  await p.node("geometry:left");
  const edit = await text();
  check("C15.1 an existing shape is labeled with r and z too", /\br\b/.test(edit) && /\bz\b/.test(edit), edit.slice(0, 300));
  const canvas = await p.ev(`document.querySelector('[data-testid="sx-canvas"]').innerHTML`);
  check("C15.1 the symmetry axis is drawn", /axis/i.test(canvas), canvas.slice(0, 200));
  await p.shot("C15.1-axis");
  await p.set("wbp-field-x", "-5");
  await sleep(800);
  const model = await p.model();
  const seen = JSON.stringify([model.issues, model.build]) + (await text()) + (await p.txt("sx-banner"));
  check("C15 a negative radius is refused", /radius|negative|r < 0|r >= 0|axis/i.test(seen), [model.build, model.issues.map((i) => i.message), (await text()).slice(0, 300)]);
  await p.shot("C15-negative");
};

await sections(p, [
  ["parts", ["C14.1", "C14.2", "C01.4"], parts],
  ["review", ["C01"], review],
  ["nodes", ["C01.1", "C01.2", "C01.3"], nodes],
  ["functions", ["C01.5", "C01.6", "C01.7", "C25.1"], functions],
  ["axis", ["C15.1"], axis],
]);
