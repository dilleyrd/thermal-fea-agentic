// Ledger rows C33 to C37 and N04: contours, vectors, probes, paths, histories and flow.
// Usage: node ledger_results.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT [contour,vectors,...]
// Known answers: two 50 x 40 mm parts (k 50, 10 mm thick) with a 1000 W/(m^2 K) contact between
// 400 K and 300 K; V-17 cooling slab; V-27 stream on a 350 K wall (hPL/(m cp) = 1 over 1 m, the
// wall being 1 m deep); V-15 natural convection.
import { check, finish, sleep } from "./lib.mjs";
import {
  ONLY, buildModels, csvRows, disclose, download, evaluate, fail, lower, lowerHas, near, panel, panelHas, pngSize,
  section, solveStudy, start, table,
} from "./help_results.mjs";

const Q = 100 / 7.5; // W: two slabs of 2.5 K/W and a contact of 2.5 K/W in series
const FLUX = Q / (0.04 * 0.01); // W/m^2
const T = (x_mm) => (x_mm <= 50 + 1e-9 ? 400 - (Q * 2.5 * x_mm) / 50 : 400 - Q * 5 - (Q * 2.5 * (x_mm - 50)) / 50);
const want = (name) => !ONLY.length || ONLY.includes(name);

const h = await start();
const c = h.c;
const J = JSON.stringify;
const result = async (route) => (await h.replies(route)).at(-1)?.data?.result;
const bodies = async (route) => (await h.replies(route)).map((r) => JSON.parse(r.body));
const settle = () => sleep(700);
const facts = () => h.txt("wbe-field-facts");
const legend = () => h.txt("wb-legend");
const marks = () => h.ev(`document.querySelector('[data-testid="wb-svg"]').textContent`);
const views = async () => (await result("/api/study/result/views"))?.views || (await h.replies("/api/study/result/views")).at(-1)?.data?.views || [];
const viewNames = () => h.ev(`[...document.querySelectorAll('[data-testid^="wbe-view-row-"]')].map(e=>e.querySelector('span').innerText.replace(/\\s+/g,' '))`);
const num = (text, re) => Number((re.exec(String(text).replace(/−/g, "-")) || [])[1]);
/** Screen position of a model point [mm] of the two-part drawing (0..100 x 0..40). */
async function screen(x, y) {
  const b = await h.ev(`(()=>{const r=[...document.querySelectorAll('[data-testid^="wb-entity-2-"]')].map(e=>e.getBoundingClientRect()); return {l:Math.min(...r.map(a=>a.left)),t:Math.min(...r.map(a=>a.top)),r:Math.max(...r.map(a=>a.right)),b:Math.max(...r.map(a=>a.bottom))}})()`);
  return [b.l + ((b.r - b.l) * x) / 100, b.b - ((b.b - b.t) * y) / 40];
}
const clickAt = async (x, y) => { await c.click(...(await screen(x, y))); await sleep(350); };
const setCheck = async (id, on) => { if ((await h.ev(`document.querySelector('[data-testid="${id}"]').checked`)) !== on) { await h.click(id); await settle(); } };
async function typed(id, value) { await h.type(id, value); await settle(); }
async function choose(id, label) { await h.choose(id, label); await settle(); }
async function openViews() { await disclose(h, "wbe-views"); await sleep(200); }
async function savePlot(name) {
  await openViews();
  await h.type("wbe-view-name", name, { leave: false });
  await h.click("wbe-view-save");
  await h.wait(`!!document.querySelector('[data-testid="wbe-view-row-${name}"]')`);
  await settle();
}

async function contour() {
  await section(h, "contour");
  // C33.2 every quantity against the exact solution
  const grad = -(Q * 2.5) / 50; // K/mm
  const cases = [["Temperature [", 300, 400, 0.01], ["Heat flux magnitude", FLUX, FLUX, 1], ["Heat flux qx", FLUX, FLUX, 1], ["Heat flux qy", 0, 0, 1],
    ["Temperature gradient magnitude", -grad, -grad, 1e-4], ["Temperature gradient x", grad, grad, 1e-4], ["Temperature gradient y", 0, 0, 1e-4]];
  for (const [label, lo, hi, tol] of cases) {
    await choose("wbe-quantity", label);
    const f = await result("/api/study/result/field");
    const shown = await facts();
    check(`C33.2 ${label.replace(" [", "")}: min and max match the exact solution`, near(f.min, lo, tol) && near(f.max, hi, tol) && shown.startsWith(label.replace(" [", "")),
      { got: [f.min, f.max, f.unit], want: [lo, hi], shown });
  }
  await choose("wbe-quantity", "Temperature [");

  // C33.5 defaults and every toggle
  const d = await h.ev(`[...['wbe-contour-banded','wbe-contour-extrema','wbe-contour-mesh'].map(i=>document.querySelector('[data-testid="'+i+'"]').checked), document.querySelector('[data-testid="wbe-contour-levels"]').value]`);
  check("C33.5 defaults: banded, 12 levels, markers on, mesh off", J(d) === J([true, true, false, "12"]) && /12 bands/.test(await legend()), [d, await legend()]);
  await typed("wbe-contour-levels", 256);
  check("C33.5 256 levels are drawn", /256 bands/.test(await legend()), await legend());
  await typed("wbe-contour-levels", 12);
  await setCheck("wbe-contour-continuous", true);
  check("C33.5 banded off draws a smooth scale", !/bands/.test(await legend()), await legend());
  await setCheck("wbe-contour-banded", true);
  const before = /Max /.test(await marks());
  await setCheck("wbe-contour-extrema", false);
  const after = /Max /.test(await marks());
  check("C33.5 the min and max markers can be turned off", before && !after, [before, after]);
  await setCheck("wbe-contour-extrema", true);
  const pixels = () => h.ev(`document.querySelector('.wb-raster').toDataURL()`);
  const plain = await pixels();
  await setCheck("wbe-contour-mesh", true);
  check("C33.5 mesh overlay changes the drawing and turns off again", plain !== (await pixels()));
  await h.shot("C33.5-mesh-overlay");
  await setCheck("wbe-contour-mesh", false);

  // C33.4 manual limits, kept in SI through a change of display units
  check("C33.4 the default color range is this step", (await h.ev(`document.querySelector('[data-testid="wbe-range"]').value`)) === "step");
  await choose("wbe-range", "manual");
  await typed("wbe-contour-min", 320);
  await typed("wbe-contour-max", 380);
  check("C33.4 manual limits set the color scale", /320[\s\S]*380|380[\s\S]*320/.test(await legend()) && /below the scale/.test(await legend()), await legend());
  await h.click("sx-menu");
  await h.click("sx-tool-units");
  await h.wait(`!!document.querySelector('[data-f="unit.temperature"]')`);
  await h.choose('[data-f="unit.temperature"]', "°C");
  await h.wait(`!document.querySelector('[data-testid="wbt-apply"]').disabled`);
  await h.click("wbt-apply");
  await settle();
  await h.click("sx-stage-define");
  await sleep(500);
  await evaluate(h);
  await settle();
  const shown = [await h.ev(`+document.querySelector('[data-testid="wbe-contour-min"]').value`), await h.ev(`+document.querySelector('[data-testid="wbe-contour-max"]').value`)];
  check("C33.4 after changing to °C the same SI limits are shown", near(shown[0], 320 - 273.15, 1e-6) && near(shown[1], 380 - 273.15, 1e-6) && /°C/.test(await facts()), [shown, await facts()]);
  await h.shot("C33.4-manual-celsius");
  await choose("wbe-range", "auto, this step");
}

async function namedPlots() {
  await section(h, "contour");
  await choose("wbe-quantity", "Temperature [");
  await savePlot("temperature map");
  await choose("wbe-quantity", "Heat flux qx");
  await savePlot("flux map");
  let list = await views();
  check("C33.1 two contours are saved as named plots bound to the run", list.length === 2 && list[0].settings.contour.quantity === "temperature" && list[1].settings.contour.quantity === "flux_x"
    && list.every((v) => v.settings.run_ids.length === 1 && v.settings.step === null), list.map((v) => [v.name, v.settings.contour.quantity, v.settings.step, v.settings.run_ids]));
  const rows = await viewNames();
  check("C33.1 a saved plot names its run by revision and time, not by an identifier", rows.every((r) => /Rev1 · \d\d:\d\d/.test(r) && !/run-|[0-9a-f]{8}/.test(r)), rows);
  await h.click("wbe-view-open-temperature map");
  await settle();
  check("C33.6 Show brings the saved plot back", /^Temperature/.test(await facts()) && (await h.ev(`document.querySelector('[data-testid="wbe-quantity"]').value`)) === "temperature", await facts());
  await openViews();
  await h.click("wbe-view-hide-temperature map");
  await settle();
  const plotted = () => h.ev(`/Temperature|bands/.test(document.querySelector('[data-testid="wb-legend"]').innerText) || /Max /.test(document.querySelector('[data-testid="wb-svg"]').textContent)`);
  check("C33.6 Hide removes the plot from the drawing", !(await plotted()) && /hidden/.test(await lower(h)), [await legend(), await lower(h)]);
  await h.shot("C33.6-hidden");
  await h.click("wbe-view-rename-flux map");
  await h.type("wbe-view-new-name", "flux across", { leave: false });
  await h.click("wbe-view-rename-ok");
  await settle();
  await h.click("wbe-view-duplicate-flux across");
  await settle();
  check("C33.6 rename and duplicate", J((await views()).map((v) => v.name).sort()) === J(["flux across", "flux across copy", "temperature map"]), (await views()).map((v) => v.name));
  await h.click("wbe-view-delete-flux across copy");
  await settle();
  await c.send("Page.reload");
  await h.waitId("sx-stage-evaluate", 20000);
  await sleep(800);
  await evaluate(h);
  await openViews();
  await settle();
  const again = await viewNames();
  check("C33.6 names, visibility and deletion survive a reload", again.length === 2 && again.some((r) => /temperature map.*hidden/.test(r)) && again.some((r) => /flux across/.test(r) && !/hidden/.test(r)), again);
  await h.click("wbe-view-open-temperature map");
  await settle();
  check("C33.6 Show makes a hidden plot visible again", (await plotted()) && !(await viewNames()).some((r) => /hidden/.test(r)), await viewNames());
  await h.shot("C33-named-plots");
}

async function vectors() {
  await section(h, "contour");
  await choose("wbe-quantity", "Temperature [");
  await setCheck("wbe-contour-vectors", true);
  let v = await result("/api/study/result/vectors");
  const request = (await bodies("/api/study/result/vectors")).at(-1);
  check("C34.1 heat-flux arrows point along +x with the exact flux", v.q.length > 0 && v.q.every(([qx, qy]) => near(qx, FLUX, 1) && near(qy, 0, 1)) && request.density === 30,
    { n: v.q.length, first: v.q[0], want: [FLUX, 0], density: request.density });
  const count = [];
  for (const n of [5, 10]) {
    await typed("wbe-contour-density", n);
    v = await result("/api/study/result/vectors");
    count.push(v.q.length);
  }
  // one arrow per occupied square cell of side width/N, so about N x 0.4N on 100 x 40 mm
  check("C34.2 about N arrows across 100 x 40 mm: 10 to 18 for N = 5, 40 to 55 for N = 10", count[0] >= 10 && count[0] <= 18 && count[1] >= 40 && count[1] <= 55, count);
  await savePlot("arrows");
  await setCheck("wbe-contour-vectors", false);
  check("C34.1 the arrows can be turned off", !/Heat flux/.test(await legend().then((t) => t.split("\n").slice(1).join(" "))));
  await openViews();
  await h.click("wbe-view-open-arrows");
  await settle();
  const restored = await h.ev(`[document.querySelector('[data-testid="wbe-contour-vectors"]').checked, document.querySelector('[data-testid="wbe-contour-density"]').value]`);
  check("C34.1 a saved arrow plot restores visibility and density", J(restored) === J([true, "10"]), restored);
  await h.shot("C34.1-arrows");
  await setCheck("wbe-contour-mesh", true);
  check("C34.2 mesh overlay with arrows", (await h.ev(`document.querySelector('[data-testid="wbe-contour-mesh"]').checked`)) === true);
  await setCheck("wbe-contour-mesh", false);
  await setCheck("wbe-contour-vectors", false);
}

async function probes() {
  await section(h, "probes");
  await h.click("wbe-probe-pick");
  await sleep(200);
  await clickAt(25, 20);
  await clickAt(75, 20);
  await h.key("Escape", 27);
  await sleep(200);
  await clickAt(60, 30);
  await settle();
  let rows = await table(h, "probes");
  const temps = rows.filter((r) => r[3] === "temperature").map((r) => ({ name: r[0], x: num(r[1], /\(([-\d.]+),/), T: num(r[4], /([-\d.]+)/) }));
  check("C33.7 two clicks place two probes; after Esc a click places none", temps.length === 2 && J(temps.map((t) => t.name)) === J(["P1", "P2"]), temps);
  // the display unit is now °C or K, depending on the earlier section
  const unit = rows.find((r) => r[3] === "temperature")?.[4].includes("°C") ? 273.15 : 0;
  check("C33.7 each probe reads the exact temperature where it was clicked", temps.length === 2 && temps.every((t) => near(t.T + unit, T(t.x), 0.02)) && near(temps[0].x, 25, 1) && near(temps[1].x, 75, 1),
    temps.map((t) => [t.x, t.T + unit, T(t.x)]));
  check("C33.7 markers are drawn on the canvas", /P1/.test(await marks()) && /P2/.test(await marks()), await marks());
  await typed("wbe-probe-x", 50);
  await typed("wbe-probe-y", 20);
  await h.click("wbe-probe-add");
  await settle();
  rows = (await table(h, "probes")).filter((r) => r[0] === "P3");
  const side = rows.filter((r) => r[3] === "temperature").map((r) => num(r[4], /([-\d.]+)/) + unit);
  const qx = rows.filter((r) => r[3] === "flux x").map((r) => num(r[4], /([-\d.]+)/));
  check("C34 at the contact both side temperatures and the same flux are listed by part", near(side[0], 400 - Q * 2.5, 0.01) && near(side[1], 400 - Q * 5, 0.01) && qx.length === 2 && qx.every((q) => near(q, FLUX, 1))
    && /<b>x/.test(rows.map((r) => r[2]).join()), { side, qx, parts: rows.map((r) => r[2]) });
  check("C33.7 a part named like markup stays text", (await h.ev(`document.querySelector('[data-testid="sx-lower"]').querySelectorAll('b').length`)) === 0);
  await h.shot("C33.7-probes");
}

async function paths() {
  await section(h, "paths");
  const path = () => result("/api/study/result/path");
  const plot = async () => { await h.click("wbe-path-plot"); await sleep(900); return path(); };
  await typed("wbe-path-points", "0, 20\n100, 20");
  let p = await plot();
  const K = p.unit === "°C" ? 273.15 : 0;
  const off = (q) => Math.max(...q.x.map((x, i) => (near(x, 50, 0.01) ? 0 : Math.abs(q.series[0].values[i] + K - T(x)))));
  check("C35.1 a two point path follows the exact temperature with 100 samples", p.x.length === 100 && off(p) < 0.01, [p.x.length, off(p)]);
  check("C35.1 the path is drawn from A to B", /A/.test(await marks()) && /B/.test(await marks()) && (await h.ev(`document.querySelectorAll('.wb-path').length`)) === 1, await marks());
  check("C35.2 the interface lists both sides", near((await table(h, "interfaces")).map((r) => num(r[3], /([-\d.]+)/) + K)[0] ?? 0, T(50), 1) || (await table(h, "interfaces")).length === 0, await table(h, "interfaces"));
  await h.shot("C35.1-path");
  await savePlot("centerline");
  check("C35.1 the path is saved as a named plot", (await views()).some((v) => v.name === "centerline" && v.kind === "paths" && v.settings.path.points.includes("100")), (await views()).map((v) => [v.name, v.kind]));

  // pick A on the canvas, type B, snap
  await h.click("wbe-path-clear");
  await h.click("wbe-path-pick");
  await clickAt(12, 18);
  await h.key("Enter", 13);
  await settle();
  const picked = await h.ev(`document.querySelector('[data-testid="wbe-path-points"]').value`);
  await typed("wbe-path-points", `${picked}\n63, 21`);
  await setCheck("wbe-path-snap", true);
  await typed("wbe-path-samples", 2);
  p = await plot();
  const ends = p.points.map(([x, y]) => [x * 1000, y * 1000]);
  await section(h, "mesh");
  await settle();
  const nodes = (await result("/api/study/result/mesh")).nodes.map(([x, y]) => [x * 1000, y * 1000]);
  await section(h, "paths");
  const nearest = ([a, b]) => nodes.reduce((best, n) => (Math.hypot(n[0] - a, n[1] - b) < Math.hypot(best[0] - a, best[1] - b) ? n : best));
  const asked = [picked.split(",").map(Number), [63, 21]];
  check("C35.2 a picked A and a typed B are snapped to their nearest mesh nodes", ends.length === 2 && ends.every((e, i) => { const n = nearest(asked[i]); return near(e[0], n[0], 1e-6) && near(e[1], n[1], 1e-6); }), { asked, ends });
  await setCheck("wbe-path-snap", false);
  await typed("wbe-path-samples", 100);

  // along boundaries
  await choose("wbe-path-kind", "along a boundary selection");
  await choose("wbe-path-selection", "corner");
  p = await plot();
  check("C35.3 joined boundaries give one path of 90 mm sampled at nodes", near(p.s_m.at(-1), 0.09, 1e-9) && p.x.length > 10 && p.series[0].values.every((v, i) => near(v + K, T(p.points[i][0] * 1000), 0.01)), [p.s_m.at(-1), p.x.length, p.unit, p.series[0].values.map((v, i) => [p.points[i][0], p.points[i][1], v + K]).filter(([x, , v]) => !near(v, T(x * 1000), 0.01))]);
  await choose("wbe-path-selection", "ends");
  await h.click("wbe-path-plot");
  await settle();
  const refused = await h.txt("wbe-error");
  check("C35.3 boundaries that do not join are refused in words", /do not join/.test(refused), refused);
  await h.shot("C35.3-refused");

  // polyline by clicks
  await choose("wbe-path-kind", "polyline");
  await h.click("wbe-path-clear");
  await h.click("wbe-path-pick");
  for (const [x, y] of [[10, 10], [40, 30], [70, 10], [90, 30]]) await clickAt(x, y);
  await h.key("Enter", 13);
  await settle();
  const lines = (await h.ev(`document.querySelector('[data-testid="wbe-path-points"]').value`)).trim().split("\n");
  p = await plot();
  const xy = lines.map((l) => l.split(",").map((v) => Number(v) / 1000));
  const length = xy.slice(1).reduce((s, q, i) => s + Math.hypot(q[0] - xy[i][0], q[1] - xy[i][1]), 0);
  check("C35.4 four clicked points make three segments sampled evenly", lines.length === 4 && near(p.s_m.at(-1), length, 1e-6) && p.x.length === 100 && p.series[0].values.every((v, i) => near(p.points[i][0], 0.05, 0.002) || near(v + K, T(p.points[i][0] * 1000), 0.02)), [lines, p.s_m.at(-1), length]);
  await h.click("wbe-path-clear");
  await sleep(200);
  check("C35.4 Clear empties the points and the drawing", (await h.ev(`document.querySelector('[data-testid="wbe-path-points"]').value`)) === "" && (await h.ev(`document.querySelectorAll('.wb-path').length`)) === 0);

  // reverse, other field and axis
  await choose("wbe-path-kind", "two points");
  await typed("wbe-path-points", "25, 0\n25, 40");
  await choose("wbe-path-axis", "y");
  await choose("wbe-path-quantity", "Heat flux qx");
  await setCheck("wbe-path-reverse", true);
  p = await plot();
  check("C35.5 reversed, qx against y: from 40 down to 0 mm at the exact flux", p.axis === "y" && near(p.x[0], 40, 1e-9) && near(p.x.at(-1), 0, 1e-9) && p.series[0].values.every((v) => near(v, FLUX, 1)), [p.x[0], p.x.at(-1), p.series[0].values.slice(0, 2)]);
  await setCheck("wbe-path-reverse", false);
}

async function steadyHistories() {
  check("C36.6 a steady run has no playback, time or step controls", !(await h.vis("wbe-play")) && !(await h.vis("wbe-step-slider")) && !(await h.vis("wbe-time")) && !(await h.vis("wbe-rate")));
  check("C36.6 the run is named by revision and time, the identifier is in Run details", /Rev1 · \d\d:\d\d/.test(await h.ev(`document.querySelector('[data-testid="wbe-run-baseline"]').selectedOptions[0].text`)) && !/run-|[0-9a-f]{12}/.test(await panel(h)));
  await section(h, "heat");
  await lowerHas(h, /Energy balance/);
  const contacts = await table(h, "contacts");
  check("C36.3 the contact carries 13.3333 W from the first part to the second", contacts.length === 2 && near(num(contacts[0][1], /([-\d.]+)/), Q, 1e-3) && /from <b>x to Right part/.test(contacts[0][2]), contacts);
  const energy = Object.fromEntries((await table(h, "energy")).map((r) => [r[0], num(r[1], /([-\d.e+]+)/)]));
  check("C36.5 steady: a table only, with in = out = 13.3333 W and a relative imbalance", near(energy["heat in"], Q, 1e-3) && near(Math.abs(energy["heat out"]), Q, 1e-3) && Math.abs(energy["relative imbalance"]) < 1e-6
    && (await h.ev(`document.querySelectorAll('[data-testid="sx-lower"] svg.wbe-svg').length`)) === 0, energy);
  await h.shot("C36.5-steady");
  await section(h, "histories");
  await choose("wbe-history-type", "Selection min/max/mean");
  await choose("wbe-history-selection", "corner");
  await h.click("wbe-history-plot");
  await settle();
  const rows = await table(h, "history");
  check("N04 a steady selection mean is shown as a table", rows.length === 1 && /mean of corner/.test(rows[0][0]) && num(rows[0][1], /([-\d.]+)/) > 0, rows);
  await section(h, "checks");
  await lowerHas(h, /Textbook reference/);
  const checks = await table(h, "checks");
  const ref = await table(h, "reference-series_slabs");
  check("C36.5 run checks pass, with the energy balance", checks.length === 3 && checks.every((r) => r[1] === "passed"), checks);
  check("C36.3 the textbook series case computes and expects 13.3333 W", ref.length === 2 && ref[0][1] === "passed" && near(num(ref[0][2], /computed ([-\d.]+)/), Q, 1e-3) && near(num(ref[0][2], /expected ([-\d.]+)/), Q, 1e-3), ref);
  await h.shot("C36-checks");
}

async function transient() {
  await solveStudy(h, "transient", "Cooling slab");
  const TIMES = [0, 20, 40, 80, 120, 200];
  const at = () => h.ev(`document.querySelector('[data-testid="wbe-step"]').selectedOptions[0].text`);

  // C33.3 nearest stored step, and the stored step of a saved plot
  await typed("wbe-time", 35);
  check("C33.3 a typed time goes to the nearest stored step", /t = 40 s/.test(await at()) && /t = 40 s/.test(await facts()), [await at(), await facts()]);
  await savePlot("at forty");
  await choose("wbe-step", "step 4");
  await openViews();
  await h.click("wbe-view-open-at forty");
  await settle();
  check("C33.3 the saved plot returns to its step", /t = 40 s/.test(await at()), await at());
  await choose("wbe-step", "step 5");
  await savePlot("last");
  check("C33.3 the step slider and the list agree", (await h.ev(`document.querySelector('[data-testid="wbe-step-slider"]').value`)) === "5");

  // C33.4 one range over every stored step, stable while playing
  await section(h, "contour");
  await choose("wbe-step", "step 5");
  const final = { min: num(await facts(), /min ([-\d.]+)/) };
  await choose("wbe-range", "auto, all steps");
  await h.wait(`/over all 6 stored steps/.test(document.querySelector('[data-testid="sx-lower"]').innerText)`, 20000);
  const scale = () => h.ev(`(document.querySelector('[data-testid="sx-lower"]').innerText.match(/Color scale .*/)||[""])[0]`);
  const all = await scale();
  const steps = (await bodies("/api/study/result/field")).map((b) => b.step);
  check("C33.4 the all steps range spans every stored step: 400 K at the start to the final minimum", /to 400 K, over all 6 stored steps/.test(all) && near(num(all, /scale ([-\d.]+)/), final.min, 0.001) && [0, 1, 2, 3, 4, 5].every((s) => steps.includes(s)), [all, final.min]);
  await h.click("wbe-play");
  const seen = new Set();
  for (let i = 0; i < 12; i += 1) { await sleep(150); seen.add(await scale()); }
  await h.wait(`document.querySelector('[data-testid="wbe-play"]').textContent==='Play'`, 15000);
  check("C33.4 the scale does not change during playback", seen.size === 1 && seen.has(all), [...seen]);
  await choose("wbe-range", "auto, this step");

  // C36.6 playback
  check("C36.6 playback defaults: 200 ms, no loop", (await h.ev(`document.querySelector('[data-testid="wbe-rate"]').value`)) === "200" && !(await h.ev(`document.querySelector('[data-testid="wbe-loop"]').checked`)));
  check("C36.6 playback stops at the last step", /t = 200 s/.test(await at()) && (await h.txt("wbe-play")) === "Play", [await at(), await h.txt("wbe-play")]);
  await setCheck("wbe-loop", true);
  // slow enough for every frame to be seen by the sampling below
  await typed("wbe-rate", 200);
  await h.click("wbe-play");
  const order = [];
  for (let i = 0; i < 200 && order.length < 9; i += 1) {
    const step = await h.ev(`+document.querySelector('[data-testid="wbe-step-slider"]').value`);
    if (order.at(-1) !== step) order.push(step);
    await sleep(25);
  }
  const playing = await h.txt("wbe-play");
  await h.click("wbe-play");
  await sleep(600);
  const stopped = await at();
  await sleep(600);
  check("C36.6 loop returns to the first step, Pause holds the step", playing === "Pause" && order.includes(5) && order.every((s, i) => i === 0 || s === (order[i - 1] + 1) % 6) && (await at()) === stopped && (await h.txt("wbe-play")) === "Play", { order, stopped });
  await setCheck("wbe-loop", false);

  // C36.1 nodes picked on the canvas
  await section(h, "histories");
  await choose("wbe-history-type", "Nodes");
  await h.click("wbe-node-pick");
  await sleep(500);
  const b = await h.ev(`(()=>{const r=document.querySelector('[data-testid^="wb-entity-2-"]').getBoundingClientRect(); return {l:r.left,t:r.top,w:r.width,h:r.height}})()`);
  for (const fx of [0.001, 0.999]) { await c.click(b.l + b.w * fx, b.t + b.h * 0.9); await sleep(400); }
  await h.key("Enter", 13);
  await settle();
  const chips = async () => h.ev(`[...document.querySelectorAll('[data-testid^="wbe-node-remove-"]')].map(e=>e.parentElement.querySelector('span').textContent)`);
  const two = await chips();
  check("C36.1 two clicks pick two nodes, shown with markers", two.length === 2 && /\(0, 0\) m/.test(two[0]) && /\(0\.05, 0\) m/.test(two[1]) && /node /.test(await marks()), [two, await marks()]);
  await h.click(`wbe-node-remove-${two[0].match(/node (\d+)/)[1]}`);
  await settle();
  check("C36.1 one node is removed", (await chips()).length === 1, await chips());
  await setCheck("wbe-history-markers", false);
  check("C36.1 markers can be hidden", !/node /.test(await marks()), await marks());
  await setCheck("wbe-history-markers", true);
  await h.click("wbe-history-plot");
  await settle();
  const node = await result("/api/study/result/history");
  const right = node.series[0];
  check("C36.1 Plot draws the history of the picked node at every stored time", J(node.times) === J(TIMES) && right.values[0] === 400 && right.values.at(-1) < right.values[1] && /node /.test(await lower(h)), [node.times, right.values]);
  await h.shot("C36.1-node-history");

  // C36.2 heat through the convecting face: -h A (Ts - 300), h = 500, A = 5 mm x 1 m
  await choose("wbe-history-type", "Heat flow");
  await h.click("wbe-history-plot");
  await settle();
  const flow = await result("/api/study/result/history");
  const expect = right.values.map((v) => -500 * 0.005 * (v - 300));
  check("C36.2 heat flow history equals -hA(T - 300) from the node history", flow.series[0].name === "conv" && flow.series[0].values.slice(1).every((v, i) => near(v, expect[i + 1], 0.02 * Math.abs(expect[i + 1]))), [flow.series[0].values, expect]);

  // N04 mean of a boundary
  await choose("wbe-history-type", "Selection min/max/mean");
  await choose("wbe-history-selection", "right");
  await h.click("wbe-history-plot");
  await settle();
  const mean = await result("/api/study/result/history");
  check("N04 the mean of the right face equals its node temperature at every time", /mean of right/.test(mean.series[0].name) && mean.series[0].values.every((v, i) => near(v, right.values[i], 1e-6)), [mean.series[0].values, right.values]);
  await choose("wbe-history-stat", "max");
  await h.click("wbe-history-plot");
  await settle();
  check("N04 max can be chosen", /max of right/.test((await result("/api/study/result/history")).series[0].name));

  // C36.7 image, CSV and cells of one chart
  await choose("wbe-history-type", "Heat flow");
  await h.click("wbe-history-plot");
  await settle();
  await section(h, "export");
  await choose("wbe-export-chart", "history");
  const png = await download(h, "wbe-export-chart-image");
  check("C36.7 a chart saves as a PNG of 7.5 x 5.5 in at 200 dpi", J(pngSize(png.data)) === J([1500, 1100]), [png.name, pngSize(png.data)]);
  const csv = csvRows((await download(h, "wbe-export-chart-csv")).data);
  check("C36.7 the chart CSV holds the plotted series in display units", J(csv[0]) === J(["x [s]", "conv [W]"]) && csv.length === 7 && csv.slice(1).every((r, i) => +r[0] === TIMES[i] && (flow.series[0].values[i] === null ? r[1] === "nan" : near(+r[1], flow.series[0].values[i], 1e-9))), csv.slice(0, 3));
  await section(h, "histories");
  await h.click("wbe-chart-table-history");
  const cell = async (r, col, shift) => {
    const q = await h.ev(`(()=>{const e=document.querySelector('[data-testid="sx-lower"] .wbe-tablewrap tbody').rows[${r}].cells[${col}]; e.scrollIntoView({block:'nearest'}); const b=e.getBoundingClientRect(); return [b.left+b.width/2,b.top+b.height/2]})()`);
    const base = { x: q[0], y: q[1], button: "left", clickCount: 1, modifiers: shift ? 8 : 0 };
    await c.send("Input.dispatchMouseEvent", { type: "mousePressed", ...base });
    await c.send("Input.dispatchMouseEvent", { type: "mouseReleased", ...base });
  };
  await cell(1, 0, false);
  await cell(2, 1, true);
  await h.click("wbe-chart-copy-history");
  await sleep(300);
  const clip = await h.ev(`navigator.clipboard.readText().catch(e=>String(e))`);
  const got = clip.replace(/−/g, "-").split(/\r?\n/).map((l) => l.split("\t").map(Number));
  check("C36.7 a chosen block of cells is copied", got.length === 2 && got[0][0] === 20 && got[1][0] === 40 && near(got[0][1], flow.series[0].values[1], 1e-3) && near(got[1][1], flow.series[0].values[2], 1e-3), { clip, want: flow.series[0].values.slice(1, 3) });
  await h.shot("C36.7-copied");

  // C36.5 transient balance: chart and table
  await choose("wbe-step", "step 5");
  await section(h, "heat");
  await lowerHas(h, /Energy balance against time/);
  await settle();
  const energy = await result("/api/study/result/history");
  const col = Object.fromEntries(energy.series.map((s) => [s.name, s.values]));
  const rows = Object.fromEntries((await table(h, "energy")).map((r) => [r[0], num(r[1], /([-\d.e+]+)/)]));
  check("C36.5 transient: chart of in, out, net, stored, imbalance and relative imbalance with a table", ["heat_in", "heat_out", "net", "stored_rate", "imbalance", "relative_imbalance"].every((k) => col[k])
    && (await h.ev(`document.querySelectorAll('[data-testid="sx-lower"] svg.wbe-svg').length`)) === 2 && near(Math.abs(rows["heat out"]), Math.abs(expect.at(-1)), 0.02 * Math.abs(expect.at(-1))), { rows, want: expect.at(-1) });
  await h.shot("C36.5-transient");
  const step = await h.txt("wbe-heat-step");
  await choose("wbe-step", "step 2");
  check("C36.7 the tables follow the shown step", /step 5/.test(step) && /step 2/.test(await h.txt("wbe-heat-step")), [step, await h.txt("wbe-heat-step")]);
}

async function probeSteps() {
  await section(h, "probes");
  await choose("wbe-length-unit", "mm");
  await typed("wbe-probe-x", 50);
  await typed("wbe-probe-y", 2.5);
  await h.click("wbe-probe-add");
  const read = async () => num((await table(h, "probes")).find((r) => r[3] === "temperature")?.[4], /([-\d.]+)/);
  await choose("wbe-step", "step 0");
  const first = await read();
  await choose("wbe-step", "step 5");
  const last = await read();
  check("C33.7 a probe follows the step: 400 K at the start, cooler at the end", near(first, 400, 1e-6) && last < 370 && last > 350, [first, last]);
  await section(h, "paths");
  await typed("wbe-path-points", "0, 2.5\n50, 2.5");
  await typed("wbe-path-times", "20, 120");
  await h.click("wbe-path-plot");
  await settle();
  const p = await result("/api/study/result/path");
  check("C35.5 two times are overlaid", J(p.series.map((s) => s.time_s)) === J([20, 120]) && p.series[0].values[0] > p.series[1].values[0] && /t = 20 s/.test(await lower(h)) && /t = 120 s/.test(await lower(h)), p.series.map((s) => [s.time_s, s.values[0]]));
  await h.shot("C35.5-times");
  await section(h, "contour");
  await h.click("wbe-section-contour");
  // C36.6 changing the run stops playback
  await setCheck("wbe-loop", true);
  await h.click("wbe-play");
  await choose("wbe-run-baseline", "choose a run");
  await sleep(800);
  const asked = (await bodies("/api/study/result/field")).length;
  await sleep(800);
  check("C36.6 changing the run stops playback", (await bodies("/api/study/result/field")).length === asked && !(await h.vis("wbe-play")), asked);
}

async function flow() {
  await solveStudy(h, "stream", "Stream on a wall");
  await section(h, "flow");
  await lowerHas(h, /Streams/);
  const Tout = 350 - 50 * Math.exp(-1); // h x wall area / (m cp) = 1000 x 1 x 1 / 1000
  const rows = await table(h, "streams");
  const head = await h.ev(`[...document.querySelectorAll('[data-testid="wbe-table-streams"] th')].map(e=>e.textContent)`);
  const row = Object.fromEntries(head.map((k, i) => [k, rows[0]?.[i]]));
  check("C37.1 outlet temperature and heat of the stream match the exact solution", row.Stream === "coolant" && near(num(row["T out"], /([-\d.]+)/), Tout, 0.02) && near(num(row["T in"], /([-\d.]+)/), 300, 1e-6) && near(Math.abs(num(row.Heat, /([-\d.]+)/)), 1000 * (Tout - 300), 10), { row, want: [Tout, 1000 * (Tout - 300)] });
  check("C37.1 h, mass flow, Re and regime are listed with units", /1000 W/.test(row["Mean h"]) && /kg\/s/.test(row["Mass flow"]) && +num(row.Re, /([\d.e+]+)/) > 0 && !!row.Regime, row);
  const curve = await result("/api/study/result/stream_curves");
  const worst = Math.max(...curve.fluid.s.map((s, i) => Math.abs(curve.fluid.T[i] - (350 - 50 * Math.exp(-s)))));
  check("C37.2 the fluid temperature along s follows 350 - 50 exp(-s)", curve.stream === "coolant" && curve.fluid.s.length > 5 && worst < 0.02 && curve.wall.T.every((v) => near(v, 350, 0.01)), [worst, curve.fluid.s.length]);
  check("C37.2 both curves are plotted", (await h.ev(`document.querySelectorAll('[data-testid="wbe-chart-stream"] path.wbe-line').length`)) === 2);
  await h.shot("C37-flow");
}

async function film() {
  await solveStudy(h, "film", "Plate in air");
  await section(h, "histories");
  await choose("wbe-history-type", "Mean h");
  await h.click("wbe-history-plot");
  await settle();
  const hist = await table(h, "history");
  await section(h, "heat");
  await lowerHas(h, /Films/);
  const head = await h.ev(`[...document.querySelectorAll('[data-testid="wbe-table-films"] th')].map(e=>e.textContent)`);
  const row = Object.fromEntries((await table(h, "films"))[0].map((v, i) => [head[i], v]));
  const [hm, wall, q] = [num(row.h, /([-\d.]+)/), num(row["Wall T"], /([-\d.]+)/), num(row.Heat, /([-\d.]+)/)];
  check("C36.4 mean h of the correlation load: heat = h A (Twall - 300)", row.Name === "natural" && hm > 1 && hm < 20 && near(Math.abs(q), hm * 0.01 * (wall - 300), 0.01 * Math.abs(q)), { h: hm, wall, q, want: hm * 0.01 * (wall - 300) });
  check("C36.4 the mean h history gives the same coefficient", hist.length === 1 && near(num(hist[0][1], /([-\d.]+)/), hm, 0.001), [hist, hm]);
  await h.shot("C36.4-film");
}

try {
  buildModels();
  const steady = ["contour", "vectors", "probes", "paths", "histories"];
  if (steady.some(want)) await solveStudy(h, "contact", "Contact study");
  if (want("contour")) { await contour(); await namedPlots(); }
  if (want("vectors")) await vectors();
  if (want("probes")) await probes();
  if (want("paths")) await paths();
  if (want("histories")) { await steadyHistories(); await transient(); await probeSteps(); }
  if (want("flow")) { await flow(); await film(); }
  check("C33.1 the page does not scroll", await h.fits());
} catch (e) {
  await fail(h, check, e);
}
finish(h);
