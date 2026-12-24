// Same-state pictures of the Workbench for a before/after gallery: the same models, stages, sizes
// and selections in whatever revision REPO points at. It uses only controls both revisions have.
// Usage: node tests/browser/wb3d/visual.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
// For another checkout set PYTHONPATH to its src folder, so its own services are imported.
import { writeFileSync } from "node:fs";
import { OUT, W, check, serve, sleep, tab } from "../wb3c/lib.mjs";
import { Q, physics, sections } from "../wb3c/help_physics.mjs";
import { CROWDED, DRILLED } from "./models.mjs";

await serve();
const p = physics(await tab());
await p.start();
const gallery = [];
/** One picture with the state it shows, as both revisions state it themselves. */
async function shot(name, caption) {
  await sleep(350);
  await p.shot(name);
  const one = async (id) => (await p.txt(id)).replace(/\s+/g, " ").trim();
  gallery.push({ name: `${name}-${W}.png`, caption, saved: await one("sx-rev"), draft: await one("sx-draft"), solution: await one("sx-state") });
}
const read = async (route, body) => { const r = await p.post(route, body); if (!r.ok) throw new Error(`${route}: ${r.data.error}`); return r.data.result ?? r.data; };
const lastRun = async () => (await read("state", {})).runs.at(-1).run_id;
const numbers = {};
async function stored(name) {
  const run_id = await lastRun();
  const flows = (await read("result/heat_flows", { run_id })).flows.map((f) => [f.name, f.value_W]);
  numbers[name] = { flows, probes: [] };
  for (const [x, y] of name.startsWith("crowded") ? [[0.02, 0.0004]] : [[0.02, 0.01], [0.04, 0.03], [0.06, 0.02]]) {
    const r = await read("result/probe", { run_id, x_m: x, y_m: y });
    numbers[name].probes.push([x, y, r.sides.map((s) => s.values.temperature.value)]);
  }
  return run_id;
}
const pickRuns = async (a, b) => {
  const list = await p.ev(`[...document.querySelector('[data-testid="wbe-run-baseline"]').options].map(o=>o.text)`);
  await p.choose("wbe-run-baseline", list.find((o) => o.startsWith(`Rev${a} `)));
  await sleep(1200);
  if (b) { await p.choose("wbe-run-comparison", list.find((o) => o.startsWith(`Rev${b} `))); await sleep(1500); }
};

async function plate() {
  await p.click("sx-files-new");
  await p.waitId("wbt-file");
  await p.click("wbt-new-plate");
  await p.wait(`!document.getElementById('sx-tool').open && !!document.querySelector('[data-testid="wbp-node-mesh:settings"]')`, 30000);
  await sleep(600);
  await p.reload();
  await shot("plate-1-define", "Plate, Define, unsaved first draft, nothing selected");
  await p.node(await p.addressOf("selection", "Bottom edge"));
  await shot("plate-2-selection", "Plate, Define, selection Bottom edge open in Properties");
  await p.node(await p.addressOf("load", "Left condition"));
  await shot("plate-3-condition", "Plate, Define, fixed temperature Left condition open in Properties");
  await p.click("sx-preview");
  await p.waitId("sx-apply", 30000);
  await shot("plate-4-review", "Plate, Review of the first draft");
  await p.click("sx-apply");
  await p.wait(`/Saved Rev1/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`);
  await p.click("sx-stage-inspect");
  await p.click("sx-tab-mesh");
  await p.click("sx-generate-mesh");
  await p.waitId("sx-mesh-stats", 30000);
  await shot("plate-5-inspect", "Plate, Inspect, inspection mesh of saved Rev1");
  await p.click("sx-stage-solve");
  await p.waitId("sx-run", 30000);
  await shot("plate-6-solve", "Plate, Solve, saved Rev1 ready to run");
  await p.click("sx-run");
  await p.wait(`/Rev1 solved/.test(document.querySelector('[data-testid="sx-state"]').innerText)`, 90000);
  await p.click("sx-stage-evaluate");
  await p.waitId("wbe-section-contour", 30000);
  await sleep(1200);
  await stored("plate Rev1");
  await shot("plate-7-evaluate", "Plate, Evaluate, temperature of Rev1, banded");
  // a narrower plate: the right edge keeps its old position rule and loses its boundary
  const plateFeature = (await p.model()).tree.groups[0].children[0].address;
  await p.click("sx-stage-define");
  await p.node(plateFeature);
  await p.set("wbp-field-width", 75);
  await sleep(700);
  await p.node(await p.addressOf("load", "Right condition"));
  await shot("plate-8-missing", "Plate, Define, width 75 mm, Right condition has no boundary any more");
  await p.click("sx-preview");
  await p.waitId("sx-review-card", 30000);
  await shot("plate-9-review-missing", "Plate, Review of the draft whose right edge is missing");
  // repair through the native operation the Properties panel sends
  await p.seed([{ op: "edit_selection", selection: "Right edge", mode: "replace", target: { dim: 1, x: [75, 75], unit: "mm", status: "exterior" } }], "Repair Right edge");
  await p.click("sx-stage-review"); // the review of the repaired draft opens by itself
  await p.waitId("sx-apply", 30000);
  await p.click("sx-apply");
  await p.wait(`/Saved Rev2/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`);
  await p.click("sx-stage-solve");
  await p.waitId("sx-run", 30000);
  await p.click("sx-run");
  await p.wait(`/Rev2 solved/.test(document.querySelector('[data-testid="sx-state"]').innerText)`, 90000);
  await p.click("sx-stage-evaluate");
  await p.waitId("wbe-run-baseline", 30000);
  await sleep(1200);
  await stored("plate Rev2");
  await pickRuns(1, 2);
  await shot("plate-10-historical", "Plate, Evaluate, historical Rev1 (100 mm) as baseline while the model is Rev2 (75 mm)");
}

async function drilled() {
  await p.newStudy("Drilled contact");
  await p.seed(DRILLED);
  await shot("drilled-1-define", "Two plates with a hole and a contact, Define, nothing selected");
  await p.node(await p.addressOf("contact", "Joint contact"));
  await shot("drilled-2-contact", "Two plates, Define, the contact open in Properties");
  await p.solve(1);
  await stored("drilled Rev1");
  await p.wait(`document.querySelectorAll('.wb-raster').length>0`);
  await shot("drilled-3-evaluate", "Two plates, Evaluate, temperature of Rev1");
  await p.click("sx-stage-inspect");
  await p.click("sx-tab-mesh");
  await p.click("sx-generate-mesh");
  await p.waitId("sx-mesh-stats", 30000);
  await shot("drilled-4-inspect", "Two plates, Inspect, inspection mesh of saved Rev1");
}

async function crowded() {
  await p.newStudy("Crowded strip");
  await p.seed(CROWDED);
  await shot("crowded-1-define", "Thin strip with nine conditions, Define, nothing selected");
  for (let i = 0; i < 4; i += 1) await p.click("sx-zoom-in");
  await shot("crowded-2-zoom", "Thin strip, Define, four zoom steps in");
  await p.solve(1);
  await stored("crowded Rev1");
  await shot("crowded-3-evaluate", "Thin strip, Evaluate, temperature of Rev1");
}

const write = () => {
  writeFileSync(`${OUT}/gallery.json`, JSON.stringify(gallery, null, 1));
  writeFileSync(`${OUT}/numbers.json`, JSON.stringify(numbers, null, 1));
};
const list = [["plate", ["visual"], plate], ["drilled", ["visual"], drilled], ["crowded", ["visual"], crowded]];
await sections(p, list.map(([n, ids, fn]) => [n, ids, async () => { try { await fn(); check(`${n}: every picture was taken`, true); } finally { write(); } }]));
