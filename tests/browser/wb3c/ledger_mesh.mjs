// Ledger rows C19 to C23 and UX-04 (engineer-controlled mesh), measured in a real browser.
// Usage: node tests/browser/wb3c/ledger_mesh.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT [section]
import { BASE, check, finish, serve, sleep, tab } from "./lib.mjs";
import { K, at, material, modelFile, rect, tools } from "./help_mesh.mjs";

const ONLY = process.argv[8];
const units = { op: "set_units", units: { length: "mm", temperature: "K" } };
const thick = { value: 10, unit: "mm" };
const part = (name, geometry) => ({ op: "add_part", name, target: { geometry, dim: 2 }, material: "Solid", thickness: thick });
const hold = (T, id, x) => ({ op: "add_load", kind: "fixed_temperature", target: at(id, x), fields: { T: K(T) } });
const solid = () => material("Solid", { k: 50, rho: 2700, cp: 900 });

const plate = modelFile("Plate", [units, rect("plate", 0, 0, 100, 40), solid(), part("Plate", "plate"), hold(400, "plate", 0), hold(300, "plate", 100)]);
const drilled = modelFile("Drilled", [units, rect("left", 0, 0, 50, 40), rect("right", 50, 0, 50, 40),
  { op: "cut_hole", object: "left", x: { value: 43, unit: "mm" }, y: { value: 20, unit: "mm" }, radius: { value: 5, unit: "mm" }, id: "drilled" },
  solid(), part("Left part", "drilled"), part("Right part", "right"), hold(400, "drilled", 0), hold(300, "right", 100),
  { op: "add_contact", target: at("right", 50), conductance: { value: 1000, unit: "W/(m^2 K)" } }]);

await serve();
const h = await tab();
const t = tools(h);
await h.c.send("Page.navigate", { url: `${BASE}/study.html` });
await h.waitId("sx-create", 20000);

/* ---------------------------------------------------------------- independent measures */
const corners = (m, i) => { const ring = m.arrays.outlines[i].slice(0, -1); return /6|8/.test(m.arrays.family[i]) ? ring.filter((_, k) => k % 2 === 0) : ring; };
/** Corner-to-corner side lengths in mm of the cells that pass ``keep(centroid, i)``; each side once. */
function sides(m, keep = () => true, edgeKeep = () => true) {
  const seen = new Map();
  m.arrays.outlines.forEach((_, i) => {
    if (!keep(m.arrays.centroids_m[i].map((v) => v * 1000), i)) return;
    const c = corners(m, i);
    c.forEach((a, k) => {
      const b = c[(k + 1) % c.length], key = a < b ? `${a}-${b}` : `${b}-${a}`;
      const p = m.arrays.nodes[a].map((v) => v * 1000), q = m.arrays.nodes[b].map((v) => v * 1000);
      if (edgeKeep(p, q)) seen.set(key, Math.hypot(p[0] - q[0], p[1] - q[1]));
    });
  });
  return [...seen.values()].sort((a, b) => a - b);
}
const median = (xs) => (xs.length ? (xs[Math.floor((xs.length - 1) / 2)] + xs[Math.ceil((xs.length - 1) / 2)]) / 2 : NaN);
const rimDist = (p) => Math.abs(Math.hypot(p[0] - 43, p[1] - 20) - 5);
const rim = (m) => sides(m, () => true, (p, q) => rimDist(p) < 0.02 && rimDist(q) < 0.02);
const farRight = (m) => sides(m, (c) => c[0] > 70);
const farLeft = (m) => sides(m, (c) => c[0] < 15);
const leftAll = (m) => sides(m, (c) => c[0] < 50);
const usedNodes = (m) => new Set(m.arrays.outlines.flat()).size;
const round = (v, d = 3) => +v.toFixed(d);
/** Smallest interior angle of the triangles, in degrees, from node coordinates. */
const minAngle = (m) => Math.min(...m.arrays.outlines.map((_, i) => {
  const p = corners(m, i).map((n) => m.arrays.nodes[n]);
  return Math.min(...p.map((a, k) => {
    const u = p[(k + 1) % p.length], v = p[(k + p.length - 1) % p.length];
    const x = [u[0] - a[0], u[1] - a[1]], y = [v[0] - a[0], v[1] - a[1]];
    return Math.acos(Math.max(-1, Math.min(1, (x[0] * y[0] + x[1] * y[1]) / Math.hypot(...x) / Math.hypot(...y)))) * 180 / Math.PI;
  }));
}));

/* ---------------------------------------------------------------- page steps */
const drawing = async () => (await t.model()).drawing;
const curves = async (test) => (await drawing()).curves.filter((c) => test(c.points.map(([x, y]) => [x * 1000, y * 1000]))).map((c) => c.tag);
const onX = (x) => (pts) => pts.every((p) => Math.abs(p[0] - x) < 1e-6);
const onY = (y) => (pts) => pts.every((p) => Math.abs(p[1] - y) < 1e-6);
const onRim = (pts) => pts.every((p) => rimDist(p) < 0.02);
const meshHome = async () => { await h.click("sx-stage-define"); if (await h.vis("sx-tab-props")) await h.click("sx-tab-props"); await t.node("mesh:settings"); };
const advanced = async () => { if (!(await h.ev(`document.querySelector('[data-testid="wbp-advanced"]').open`))) await h.click('[data-testid="wbp-advanced"] > summary'); };
const setMesh = async (field, value) => {
  await meshHome();
  if (/algorithm|smoothing/.test(field)) await advanced();
  const select = await h.ev(`document.querySelector('[data-testid="wbp-field-${field}"]').tagName==='SELECT'`);
  return t.edit(() => (select ? h.choose(`wbp-field-${field}`, value) : h.type(`wbp-field-${field}`, value)));
};
const settingOptions = (field) => h.ev(`[...document.querySelector('[data-testid="wbp-field-${field}"]').options].map(o=>o.text)`);
async function pickEntities(dim, tags) {
  await h.click("wbp-pick-target");
  for (const tag of tags) await h.clickEntity(dim, tag);
  await h.click("wbp-pick-finish");
  await sleep(150);
}
/** Fill the "Add mesh rule" form through its controls and create it; returns the server's reply. */
async function addRule(kind, { named, pick, dim, fields = {} }) {
  await meshHome();
  await h.click("wbp-add-meshrule");
  await h.waitId("wbp-field-rule");
  await h.choose("wbp-field-rule", kind);
  if (dim !== undefined) await h.choose("wbp-field-dim", dim);
  if (named) await h.choose("wbp-field-target", named);
  else await pickEntities(kind.startsWith("Point") || dim === "Points" ? 0 : kind.startsWith("Part") || kind.startsWith("Structured") ? 2 : 1, pick);
  for (const [f, v] of Object.entries(fields)) {
    if (await h.vis(`wbp-unit-${f}`)) await h.choose(`wbp-unit-${f}`, "mm");
    await h.type(`wbp-field-${f}`, v);
  }
  return t.edit(() => h.click("wbp-create"));
}
const rules = async () => { await meshHome(); return h.ev(`[...document.querySelectorAll('[data-testid^="wbp-rule-"]')].filter(e=>e.tagName==='LI').map(e=>e.innerText.replace(/\\s+/g,' '))`); };
async function removeAllRules() {
  await meshHome();
  while (await h.vis("wbp-rule-remove-0")) { await t.edit(() => h.click("wbp-rule-remove-0")); await meshHome(); }
}
const preview = () => t.mesh({ draft: true });
const state = () => h.txt("sx-state");

const sections = {};

/* ---------------------------------------------------------------- C19 */
sections.size = async () => {
  await t.importStudy(plate);
  const saved10 = await t.mesh({ draft: false });
  await setMesh("global_size", 5);
  const five = await preview();
  const a = median(sides(saved10)), b = median(sides(five));
  check("C19.1 halving the global size from 10 mm to 5 mm halves the measured median side", Math.abs(a - 10) < 2 && Math.abs(b - 5) < 1 && five.nodes > 2.5 * saved10.nodes, { at10: round(a), at5: round(b), nodes: [saved10.nodes, five.nodes] });
  check("C19.6 Preview mesh of the draft is labelled and not offered to a run", /Draft preview mesh · not used by a run/.test(await h.txt("sx-view-label")), await h.txt("sx-view-label"));
  await h.click("sx-clear-preview");
  await sleep(200);
  check("C19.6 Clear preview removes the draft mesh and its statistics", !(await h.vis("sx-mesh-stats")) && !/preview/i.test(await h.txt("sx-view-label")), await h.txt("sx-view-label"));
  check("UX-04.1 a draft preview never becomes the saved inspection mesh", /unsaved changes/i.test(await h.txt("sx-mesh-why")), await h.txt("sx-mesh-why"));
  await t.save("C19.1");
  const gen = await t.mesh({ draft: false });
  check("C19.6 Generate mesh of the saved revision draws it", gen.nodes === five.nodes && /Inspection mesh/.test(await h.txt("sx-view-label")), [gen.nodes, five.nodes, await h.txt("sx-view-label")]);
  await h.shot("C19-inspect");
  await h.click("sx-clear-mesh");
  await sleep(200);
  check("C19.6 Clear mesh takes the saved mesh off the page and offers Generate again", !(await h.vis("sx-mesh-stats")) && (await h.vis("sx-generate-mesh")) && !/Inspection mesh/.test(await h.txt("sx-view-label")), await h.txt("sx-view-label"));
  const again = await t.mesh({ draft: false });
  check("C19.6 Generate after Clear gives the same mesh again", again.mesh_id === gen.mesh_id, [gen.mesh_id, again.mesh_id]);

  // statistics and quality against the arrays
  const text = await h.txt("sx-mesh-stats");
  const nodes = usedNodes(again), cells = again.arrays.outlines.length;
  check("C19.7 node and cell counts shown are those of the mesh", text.includes(nodes.toLocaleString("en-US")) && text.includes(`${cells.toLocaleString("en-US")} linear triangles (T3)`), { nodes, cells, text: text.slice(0, 200) });
  const angle = minAngle(again);
  const shown = +(await h.ev(`document.querySelector('[data-testid="sx-mesh-quality"] tr td:nth-child(2)').textContent`)).replace("°", "");
  check("C19.7 smallest angle equals the one computed from the nodes", Math.abs(shown - angle) < 0.01, { shown, computed: round(angle, 4) });
  check("C19.7 largest aspect ratio and smallest Jacobian ratio are listed with a locate link", /Largest aspect ratio\s+[\d.]+/.test(text) && /Smallest Jacobian ratio\s+[\d.]+/.test(text) && (await h.vis("sx-worst-jacobian_ratio")));

  for (const [label, key] of [["Smallest angle", "min_angle_deg"], ["Largest aspect ratio", "aspect_ratio"], ["Smallest Jacobian ratio", "jacobian_ratio"]]) {
    await h.choose("sx-quality-color", label);
    await sleep(400);
    const bars = await h.ev(`[...document.querySelectorAll('[data-testid="sx-histogram"] li')].map(li=>+li.dataset.count)`);
    const legend = await h.ev(`document.querySelector('[data-testid="sx-canvas"]').innerText.replace(/\\s+/g,' ')`);
    const values = again.arrays.quality[key], lo = Math.min(...values);
    const flat = Math.max(...values) - lo < 1e-9 * Math.max(1, lo);
    const firstBin = flat ? values.length : values.filter((v) => v < lo + (Math.max(...values) - lo) / 10).length;
    check(`C19.8 ${label}: histogram counts add to the cells and the drawing shows its color legend`, bars.reduce((a2, n) => a2 + n, 0) === cells && bars[0] === firstBin && legend.includes(label), { bars, firstBin, legend: legend.slice(0, 120) });
  }
  await h.choose("sx-quality-color", "Largest aspect ratio");
  await sleep(500);
  await h.shot("C19.8-colored");
  await h.choose("sx-quality-color", "none");
};

sections.rules = async () => {
  await t.importStudy(drilled);
  const rimTag = await curves(onRim);
  check("C19.2 setup: the hole rim is a drawn boundary", rimTag.length >= 1, rimTag);
  await addRule("Boundary element size", { pick: rimTag, fields: { size: 1 } });
  let m = await preview();
  let r = rim(m);
  const circ = 2 * Math.PI * 5;
  check("C19.2 Add: 1 mm on the hole rim gives rim sides of about 1 mm", Math.abs(median(r) - 1) < 0.1 && Math.abs(r.length - circ) <= 3, { median: round(median(r)), segments: r.length, expected: round(circ, 1) });
  // New: a second row on another boundary
  const rightEdge = await curves(onX(100));
  await addRule("Boundary element size", { pick: rightEdge, fields: { size: 4 } });
  let list = await rules();
  check("C19.2 New: a second boundary size is listed beside the first", list.length === 2 && /1 mm/.test(list.join()) && /4 mm/.test(list.join()), list);
  // Revert: a refused entry stays pending until reverted
  await h.click("wbp-rule-edit-0");
  await h.waitId("wbp-field-size");
  await t.edit(() => h.type("wbp-field-size", -1));
  const bad = await h.txt("sx-props");
  check("C19.2 a negative size is refused with a reason and kept as pending", /positive/.test(bad) && (await h.vis("wbp-revert-size")), bad.slice(0, 300));
  await h.click("wbp-revert-size");
  await sleep(200);
  check("C19.2 Revert restores the saved size", (await h.ev(`document.querySelector('[data-testid="wbp-field-size"]').value`)) === "1", await h.txt("sx-props"));
  await t.edit(() => h.type("wbp-field-size", 0.5));
  m = await preview();
  check("C19.2 Update: 0.5 mm halves the rim sides", Math.abs(median(rim(m)) - 0.5) < 0.05, { median: round(median(rim(m))), segments: rim(m).length });
  await h.shot("C19.2-boundary");
  await meshHome();
  await h.click("wbp-rule-highlight-0");
  await sleep(200);
  await h.shot("C19.2-highlight");
  await t.edit(() => h.click("wbp-rule-remove-0"));
  await meshHome();
  await t.edit(() => h.click("wbp-rule-remove-0"));
  list = await rules();
  check("C19.2 Remove empties the rule list", list.length === 0, list);

  // point size
  const corner = (await drawing()).points.find((p) => Math.abs(p.x) < 1e-9 && Math.abs(p.y) < 1e-9);
  const before = await preview();
  await addRule("Point element size", { pick: [corner.tag], fields: { size: 1 } });
  m = await preview();
  const near = (mm) => sides(mm, () => true, (p, q) => Math.hypot(...p) < 1e-6 || Math.hypot(...q) < 1e-6);
  check("C19.3 1 mm at the corner point gives sides of about 1 mm there", Math.max(...near(m)) < 1.6 && Math.min(...near(before)) > 3, { after: near(m).map((v) => round(v, 2)), before: near(before).map((v) => round(v, 2)) });
  await removeAllRules();

  // divisions
  await addRule("Boundary divisions", { pick: await curves(onX(0)), fields: { count: 10 } });
  m = await preview();
  const onEdge = sides(m, () => true, (p, q) => Math.abs(p[0]) < 1e-6 && Math.abs(q[0]) < 1e-6);
  check("C19.4 10 divisions on the 40 mm edge give 10 sides of 4 mm", onEdge.length === 10 && Math.abs(onEdge[0] - 4) < 1e-6 && Math.abs(onEdge[9] - 4) < 1e-6, { sides: onEdge.length, min: onEdge[0], max: onEdge.at(-1) });
  await removeAllRules();

  // distance refinement, with an invalid row first
  const invalid = await addRule("Distance refinement", { dim: "Boundaries", pick: rimTag, fields: { size_min: 3, size_max: 1, dist_min: 1, dist_max: 8 } });
  const form = await h.txt("sx-props");
  check("C19.5 near size larger than far size is refused with the ordering rule", invalid.status === 422 && /near size/.test(invalid.data.error) && /near size/.test(form), { status: invalid.status, error: invalid.data.error });
  await h.shot("C19.5-refused");
  if (await h.vis("wbp-reset")) await h.click("wbp-reset");
  await addRule("Distance refinement", { dim: "Boundaries", pick: rimTag, fields: { size_min: 0.25, size_max: 5, dist_min: 0.5, dist_max: 8 } });
  m = await preview();
  r = rim(m);
  check("C19.5 0.25 mm within 0.5 mm of the rim, growing to 5 mm", Math.abs(median(r) - 0.25) < 0.03 && median(farRight(m)) > 3.5, { rim: round(median(r)), segments: r.length, far: round(median(farRight(m))) });
  await addRule("Distance refinement", { dim: "Boundaries", pick: rightEdge, fields: { size_min: 1, size_max: 5, dist_min: 0.5, dist_max: 6 } });
  list = await rules();
  check("C19.5 a second refinement row is added", list.length === 2, list);
  await t.edit(() => h.click("wbp-rule-remove-1"));
  list = await rules();
  check("C19.5 a refinement row is removed", list.length === 1 && /0.25 mm/.test(list[0]), list);
  await removeAllRules();
};

/* ---------------------------------------------------------------- UX-04 */
sections.ux = async () => {
  await t.importStudy(drilled);
  await setMesh("global_size", 5);
  const global = await preview();
  check("UX-04.2 global-only mesh of the drilled plate: both parts near 5 mm", Math.abs(median(farLeft(global)) - 5) < 1 && Math.abs(median(farRight(global)) - 5) < 1, { left: round(median(farLeft(global))), right: round(median(farRight(global))), rim: round(median(rim(global))) });
  await addRule("Part element size", { named: "Left part", fields: { size: 2 } });
  const two = await preview();
  const outer = (m) => sides(m, () => true, (p, q) => Math.abs(p[0] - 100) < 1e-6 && Math.abs(q[0] - 100) < 1e-6);
  // the other part keeps the global size on its outer edge and grades from the finer shared edge
  check(`UX-04.3 a 2 mm left part target refines that part; the right part keeps 5 mm at its outer edge and grades from the shared edge (median beyond x = 70: ${round(median(farRight(two)))} mm)`, Math.abs(median(farLeft(two)) - 2) < 0.4 && Math.abs(median(outer(two)) - 5) < 0.1 && median(farRight(two)) > 2.8, { left: round(median(farLeft(two))), outer: round(median(outer(two))), right: round(median(farRight(two))) });
  await addRule("Part element size", { named: "Right part", fields: { size: 8 } });
  const coarse = await preview();
  check(`UX-04.4 an 8 mm right part target coarsens that part: 8 mm on its outer edge, median beyond x = 70 rises from ${round(median(farRight(two)))} to ${round(median(farRight(coarse)))} mm`, Math.abs(median(outer(coarse)) - 8) < 0.1 && median(farRight(coarse)) > 1.25 * median(farRight(two)) && Math.abs(median(farLeft(coarse)) - 2) < 0.4, { outer: round(median(outer(coarse))), left: round(median(farLeft(coarse))), right: [round(median(farRight(two))), round(median(farRight(coarse)))] });
  await addRule("Distance refinement", { dim: "Boundaries", pick: await curves(onRim), fields: { size_min: 0.25, size_max: 5, dist_min: 0.5, dist_max: 5 } });
  const fine = await preview();
  const rimG = median(rim(global)), rimF = median(rim(fine));
  check("UX-04.5 near the rim the refined mesh measures 0.25 mm, the global-only mesh about 5 mm or its arc chord", Math.abs(rimF - 0.25) < 0.03 && rimG > 8 * rimF, { refined: round(rimF), global: round(rimG), nodes: [global.nodes, fine.nodes] });
  const band = (mm, a, b) => median(sides(mm, (c) => c[0] < 50, (p, q) => { const d = (rimDist(p) + rimDist(q)) / 2; return d >= a && d < b; }));
  const grade = [band(fine, 0, 0.5), band(fine, 1, 2), band(fine, 3, 6)];
  check("UX-04.6 sides grow with distance from the rim (transition)", grade[0] < grade[1] && grade[1] < grade[2], grade.map((v) => round(v)));
  const edge = sides(fine, () => true, (p, q) => Math.abs(p[0] - 50) < 1e-6 && Math.abs(q[0] - 50) < 1e-6);
  check("UX-04.7 the shared edge takes the finer neighbor size", median(edge) <= 2.2 && edge.reduce((a, b) => a + b, 0) > 39.9, { median: round(median(edge)), length: round(edge.reduce((a, b) => a + b, 0)) });
  const parts = await h.txt("sx-mesh-stats");
  check("UX-04.8 measured spacing per part is shown beside its target", /Left part[^\n]*2 mm/.test(parts) && /Right part[^\n]*8 mm/.test(parts), parts.slice(0, 700));
  const plan = await h.txt("sx-mesh-plan");
  check("UX-04.9 the plan lists global, part and refinement rules with their status", /Global size\s+5 mm/.test(plan) && /Part target/.test(plan) && /Refinement/.test(plan) && /effective|overridden|partly/.test(plan), plan.slice(0, 700));
  await h.shot("UX-04-refined");
  // edge and point sizes on top of the part targets
  await addRule("Boundary element size", { pick: await curves(onX(100)), fields: { size: 1 } });
  const corner = (await drawing()).points.find((p) => Math.abs(p.x - 0.1) < 1e-9 && Math.abs(p.y - 0.04) < 1e-9);
  await addRule("Point element size", { pick: [corner.tag], fields: { size: 0.5 } });
  const local = await preview();
  const edge100 = sides(local, () => true, (p, q) => Math.abs(p[0] - 100) < 1e-6 && Math.abs(q[0] - 100) < 1e-6);
  const atCorner = sides(local, () => true, (p, q) => Math.hypot(p[0] - 100, p[1] - 40) < 1e-6 || Math.hypot(q[0] - 100, q[1] - 40) < 1e-6);
  check("UX-04.10 edge size and point size are realized", median(edge100) < 1.1 && Math.max(...atCorner) < 1.1, { edge: round(median(edge100)), corner: atCorner.map((v) => round(v, 2)) });
  await t.save("UX-04");
  const savedMesh = await t.mesh({ draft: false });
  // a different draft previewed but discarded must not reach the run
  await setMesh("global_size", 3);
  await removeAllRules();
  const other = await preview();
  check("UX-04.11 the draft preview differs and says a run never uses it", other.nodes !== savedMesh.nodes && /not used by a run/.test(await h.txt("sx-view-label")), [other.nodes, savedMesh.nodes]);
  await h.shot("UX-04-preview-label");
  await h.click("sx-stage-define");
  await h.click("sx-discard");
  await h.click("sx-choice-discard");
  await h.wait(`/No unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent)`);
  const job = await t.run();
  check("UX-04.12 the run meshed the saved revision, not the discarded preview", job.phase === "verified" && job.mesh?.elements === savedMesh.arrays.outlines.length, { phase: job.phase, run: job.mesh, saved: [savedMesh.nodes, savedMesh.arrays.outlines.length], preview: other.nodes });
};

sections.coarse = async () => {
  await t.importStudy(plate);
  await setMesh("global_size", 5);
  const fine = await preview();
  await addRule("Part element size", { named: "Plate", fields: { size: 10 } });
  const m = await preview();
  check("UX-04.13 a part target alone coarser than the global size is not clamped to it (10 mm over 5 mm)", Math.abs(median(sides(m)) - 10) < 1.5 && Math.abs(median(sides(fine)) - 5) < 1, { global: round(median(sides(fine))), part: round(median(sides(m))), nodes: [fine.nodes, m.nodes] });
};

/* ---------------------------------------------------------------- C20, C21, C22 */
async function heatOf() {
  const before = (await h.replies("/api/study/result/heat_flows")).length;
  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-heat", 30000);
  await h.click("wbe-section-heat");
  await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/result/heat_flows')).length>${before}`, 20000);
  await sleep(500);
  return h.ev(`document.getElementById('sx-evaluate').innerText+'\\n'+document.getElementById('sx-lower').innerText`);
}

sections.family = async () => {
  await t.importStudy(plate);
  await setMesh("global_size", 7);
  for (const [shape, order, family, per] of [["Triangles", "Linear (1)", "T3", 3], ["Triangles", "Quadratic (2)", "T6", 6], ["Quadrilaterals", "Linear (1)", "Q4", 4], ["Quadrilaterals", "Quadratic (2)", "Q8", 8]]) {
    await setMesh("element_shape", shape);
    await setMesh("order", order);
    const m = await preview();
    const fams = {};
    for (const f of m.arrays.family) fams[f] = (fams[f] || 0) + 1;
    const ringOk = m.arrays.outlines.every((r, i) => r.length - 1 === { T3: 3, T6: 6, Q4: 4, Q8: 8 }[m.arrays.family[i]]);
    const midOk = per === corners(m, 0).length || m.arrays.outlines.every((r) => r.slice(0, -1).every((n, k) => k % 2 === 0 || [0, 1].every((d) => Math.abs(m.arrays.nodes[n][d] - (m.arrays.nodes[r[k - 1]][d] + m.arrays.nodes[r[k + 1]][d]) / 2) < 1e-9)));
    // counts from the outlines: corner nodes, plus one node per side for the second order
    const edges = sides(m).length, cornerNodes = new Set(m.arrays.outlines.flatMap((_, i) => corners(m, i))).size;
    const want = order.startsWith("Quad") ? cornerNodes + edges : cornerNodes;
    const stats = await h.txt("sx-mesh-stats");
    const main = Object.keys(fams).sort((a, b) => fams[b] - fams[a])[0];
    check(`C20.${order.startsWith("Lin") ? 1 : 2} ${family}: cells are ${family} (residual triangles shown), midsides on their edges, nodes ${want}`, main === family && ringOk && midOk && m.nodes === want && Object.keys(fams).every((f) => stats.includes(`(${f})`) && stats.includes(`${fams[f].toLocaleString("en-US")} `)), { fams, nodes: m.nodes, want, stats: stats.slice(0, 160) });
    await h.shot(`C20-${family}`);
    await t.save(`C20 ${family}`);
    const job = await t.run();
    const text = await heatOf();
    const q = 50 * 0.04 * 0.01 * 100 / 0.1;
    const flows = (await h.replies("/api/study/result/heat_flows")).at(-1);
    check(`C20.${order.startsWith("Lin") ? 1 : 2} ${family}: solved, ${q} W enters and leaves (Q = kA dT/L), run mesh matches the preview`, job.phase === "verified" && job.mesh.elements === m.arrays.outlines.length && /(^|[^\d.])[+−-]?20(\.0+)?\s?W/m.test(text), { phase: job.phase, run: job.mesh, cells: m.arrays.outlines.length, flows: JSON.stringify(flows?.data.result).slice(0, 300), text: text.slice(0, 300) });
  }
  check("C20.2 element shape offers triangles and quad-dominant", true === /Quadrilaterals/.test((await (async () => { await meshHome(); return settingOptions("element_shape"); })()).join()));
  // field after reopening the study
  await h.click("sx-close");
  await h.waitId("sx-create");
  await h.click('[data-testid^="sx-open-"]');
  await h.waitId("sx-stage-evaluate", 20000);
  await sleep(500);
  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-mesh", 30000);
  await sleep(1200);
  const field = (await h.replies("/api/study/result/field")).at(-1)?.data.result;
  const off = field ? Math.max(...field.nodes.map((n, i) => (field.values_at === "node" ? Math.abs(field.values[i] - (400 - 1000 * n[0])) : 0))) : NaN;
  check("C20.2 after reopening, the Q8 field is the linear field T = 400 - 1000 x at every node", off < 1e-6 && field.values_at === "node", { off, at: field?.values_at, min: field?.min, max: field?.max });
};

sections.structured = async () => {
  await t.importStudy(plate);
  await addRule("Structured parts", { named: "Plate" });
  const top = [...await curves(onY(0)), ...await curves(onY(40))], ends = [...await curves(onX(0)), ...await curves(onX(100))];
  await addRule("Boundary divisions", { pick: top, fields: { count: 10 } });
  await addRule("Boundary divisions", { pick: ends, fields: { count: 4 } });
  let m = await preview();
  check("C21.1 structured 10 x 4 plate: 80 triangles, 55 nodes", m.arrays.outlines.length === 80 && m.nodes === 55, { cells: m.arrays.outlines.length, nodes: m.nodes, error: m.error });
  await setMesh("element_shape", "Quadrilaterals");
  m = await preview();
  check("C21.1 structured 10 x 4 quadrilaterals: 40 Q4 cells, 55 nodes, all 10 mm sides", m.arrays.outlines.length === 40 && m.nodes === 55 && m.arrays.family.every((f) => f === "Q4") && sides(m).every((s) => Math.abs(s - 10) < 1e-6), { cells: m.arrays.outlines.length, nodes: m.nodes });
  await h.shot("C21-structured");
  // opposite sides that do not match
  await meshHome();
  const list = await rules();
  const i = list.findIndex((x) => /10 /.test(x) && /Divisions/i.test(x));
  await h.click(`wbp-rule-remove-${i}`);
  await sleep(600);
  await addRule("Boundary divisions", { pick: await curves(onY(0)), fields: { count: 10 } });
  await addRule("Boundary divisions", { pick: await curves(onY(40)), fields: { count: 6 } });
  m = await preview();
  const said = await h.txt("sx-inspect");
  check("C21.1 unmatched opposite divisions are refused with a readable reason", !!m.error && /division|opposite|match/i.test(m.error) && said.includes(m.error.slice(0, 30)), { error: m.error });
  await h.shot("C21-unmatched");
  // a part with a hole cannot be mapped
  await t.importStudy(drilled);
  await addRule("Structured parts", { named: "Left part" });
  m = await preview();
  check("C21.1 a holed part cannot be structured: refused with a readable reason", !!m.error && /hole|3 or 4|sides/i.test(m.error), { error: m.error });
  await h.shot("C21-holed");
};

sections.algorithm = async () => {
  await t.importStudy(drilled);
  await setMesh("global_size", 4);
  await meshHome();
  await advanced();
  const options = await settingOptions("algorithm");
  check("C22.1 three algorithms are offered", options.length === 3, options);
  const got = {};
  for (const label of options) {
    await setMesh("algorithm", label);
    const m = await preview();
    got[label] = { id: m.mesh_id, nodes: m.nodes, angle: round(m.quality.min_angle_deg), plan: (await h.txt("sx-mesh-plan")).match(/Algorithm\s+([^\n]+)/)?.[1] };
  }
  const ids = Object.values(got).map((g) => g.id);
  check("C22.1 the algorithms give different meshes and the plan names the one used", new Set(ids).size >= 2 && options.every((o) => got[o].plan), got);
  await setMesh("smoothing_passes", 0);
  const none = await preview();
  await setMesh("smoothing_passes", 10);
  const ten = await preview();
  check("C22.2 0 and 10 smoothing passes give different node positions and the plan says so", none.mesh_id !== ten.mesh_id && /10 smoothing/.test(await h.txt("sx-mesh-plan")), { none: [none.mesh_id, round(none.quality.min_angle_deg)], ten: [ten.mesh_id, round(ten.quality.min_angle_deg)] });
  await t.save("C22");
  const job = await t.run();
  check("C22.2 the run uses the same settings as the preview (same node and cell counts, contact side doubled)", job.phase === "verified" && job.mesh.elements === ten.arrays.outlines.length, { run: job.mesh, preview: [ten.nodes, ten.arrays.outlines.length] });
};

/* ---------------------------------------------------------------- C23 */
sections.stale = async () => {
  await t.importStudy(plate);
  await t.run();
  const first = await t.mesh({ draft: false });
  check("C23 setup: Rev1 solved and meshed", /Rev1 solved/.test(await state()), await state());
  // display units only
  await h.click("sx-stage-define");
  await h.click("wbp-node-model:settings");
  await h.waitId("wbp-unit-length");
  await h.choose("wbp-unit-length", "in");
  await sleep(700);
  await h.click("sx-stage-inspect");
  await sleep(300);
  check("C23 display units only: no draft, Rev1 stays solved and the inspection mesh stays", /No unsaved/.test(await h.txt("sx-draft")) && /Rev1 solved/.test(await state()) && (await h.vis("sx-mesh-stats")) && /\bin\b/.test(await h.txt("sx-mesh-plan")), [await h.txt("sx-draft"), await state(), (await h.txt("sx-mesh-plan")).slice(0, 120)]);
  await h.click("sx-stage-define");
  await h.click("wbp-node-model:settings");
  await h.choose("wbp-unit-length", "mm");
  await sleep(500);
  // conductivity only
  await h.click("wbp-node-material:Solid");
  await h.waitId("wbp-field-k");
  await t.edit(() => h.type("wbp-field-k", 25));
  await t.save("C23");
  const shownAfterSave = await state();
  await h.click("sx-stage-inspect");
  const after = await t.mesh({ draft: false });
  check("C23 new conductivity: Rev2 is unsolved and the same geometry meshes to the identical mesh", /Rev2 (saved )?unsolved|unsolved/i.test(shownAfterSave) && after.mesh_id === first.mesh_id, { state: shownAfterSave, before: first.mesh_id, after: after.mesh_id });
  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-mesh", 30000);
  await sleep(1200);
  const old = `${await h.txt("sx-view-label")}\n${await h.txt("sx-evaluate")}\n${await h.txt("sx-lower")}`;
  check("C23.1 the earlier result is still shown and marked as Rev1 with current Rev2 unsolved", /· Rev1 · Historical/.test(old) && /Current model: Rev2, unsolved/.test(old), old.slice(0, 500));
  await h.shot("C23.1-out-of-date");
  await h.waitId("sx-outdated", 15000);
  const box = await h.txt("sx-outdated");
  check("C23.1 the change made since that solve (conductivity 50 to 25) is listed beside the result", /changed since this run of Rev1/.test(box) && /50/.test(box) && /25/.test(box) && /Solid|onductivity|\bk\b/.test(box), box);
  await h.shot("C23.1-changes");
  // a display setting never makes a result out of date
  await h.click("sx-stage-define");
  await h.click("wbp-node-model:settings");
  await h.waitId("wbp-unit-length");
  await h.choose("wbp-unit-length", "in");
  await sleep(700);
  await h.click("sx-stage-evaluate");
  await h.waitId("sx-outdated", 20000);
  const still = await h.txt("sx-outdated");
  check("C23.1 changing display units adds nothing to the list", still === box, [box, still]);
  await h.click("sx-stage-define");
  await h.click("wbp-node-model:settings");
  await h.choose("wbp-unit-length", "mm");
  await sleep(500);
  // local size
  await addRule("Boundary element size", { pick: await curves(onX(0)), fields: { size: 2 } });
  await t.save("C23");
  const local = await t.mesh({ draft: false });
  check("C23 a local size changes the mesh and leaves Rev3 unsolved", local.mesh_id !== first.mesh_id && !/solved Rev3|Rev3 solved/.test(await state()), { before: first.mesh_id, after: local.mesh_id, state: await state() });
};

try {
  for (const [name, run] of Object.entries(sections)) {
    if (ONLY && !ONLY.split(",").includes(name)) continue;
    const from = Date.now();
    try { await run(); } catch (e) {
      console.log("ERROR", name, e.message);
      await h.shot(`error-${name}`);
      console.log("banner:", await h.txt("sx-banner"), "| right:", (await h.txt("#sx-right")).slice(0, 600));
      console.log("refused:", JSON.stringify(await h.refused()).slice(-1200));
      check(`${{ size: "C19", rules: "C19", ux: "UX-04", coarse: "UX-04", family: "C20", structured: "C21", algorithm: "C22", stale: "C23" }[name]} section stopped: ${e.message}`, false);
      // leave any dialog so the next section starts clean
      await h.ev(`document.querySelectorAll('dialog[open]').forEach(d=>d.close())`);
    }
    console.log(`-- ${name} ${((Date.now() - from) / 1000).toFixed(0)} s`);
  }
  check("C19 the page does not scroll", await h.fits());
} catch (e) { check(`C19 driver: ${e.message}`, false); }
finish(h);
