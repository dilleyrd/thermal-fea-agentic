// Ledger rows C38 to C41 and N03, N05 to N08: every file is saved by the page's own button and
// then read by an independent parser.
// Usage: node ledger_exports.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT [steady,transient]
import { spawnSync } from "node:child_process";
import { check, finish, sleep } from "./lib.mjs";
import {
  ONLY, buildModels, csvRows, disclose, download, fail, lower, near, pngSize, read, section, solveStudy, start, table,
} from "./help_results.mjs";

const Q = 100 / 7.5, FLUX = Q / (0.04 * 0.01);
const T = (x_mm, leftSide) => (x_mm < 50 - 1e-6 || (leftSide && x_mm <= 50 + 1e-6) ? 400 - (Q * 2.5 * x_mm) / 50 : 400 - Q * 5 - (Q * 2.5 * (x_mm - 50)) / 50);
const TIMES = [0, 20, 40, 80, 120, 200];
const want = (name) => !ONLY.length || ONLY.includes(name);

const h = await start();
const c = h.c;
const J = JSON.stringify;
const settle = () => sleep(600);
const body = async (route) => JSON.parse((await h.replies(route)).at(-1).body);
const result = async (route) => (await h.replies(route)).at(-1)?.data?.result;
async function typed(id, value) { await h.type(id, value); await settle(); }
async function choose(id, label) { await h.choose(id, label); await settle(); }
const options = async (name) => { await disclose(h, `wbe-options-${name}`); await sleep(200); };
const exportTab = async () => { await section(h, "export"); };
const matches = (rows) => rows.every((r) => {
  const [x, T_, qx, qy] = [r.x * 1000, r.T, r.qx, r.qy];
  return (near(T_, T(x, true), 1e-6) || near(T_, T(x, false), 1e-6)) && near(qx, FLUX, 1e-3) && near(qy, 0, 1e-3);
});

async function steady() {
  await solveStudy(h, "contact", "Contact study");
  await exportTab();

  // C38.1 nodal CSV in SI
  const csv = csvRows((await download(h, "wbe-export-nodal-csv")).data);
  const rows = csv.slice(1).map((r) => Object.fromEntries(csv[0].map((k, i) => [k, +r[i]])));
  const joint = rows.filter((r) => near(r.x, 0.05, 1e-9)).map((r) => r.T);
  check("C38.1 CSV of a steady run: every node in SI matches the exact solution, both contact sides", J(csv[0]) === J("step,time,node,x,y,T,qx,qy".split(",")) && rows.length > 100 && matches(rows)
    && joint.some((v) => near(v, 400 - Q * 2.5, 1e-6)) && joint.some((v) => near(v, 400 - Q * 5, 1e-6)), { head: csv[0], n: rows.length, sample: rows[0] });

  // C38.2 one VTU
  const file = await download(h, "wbe-export-vtu");
  const v = read("files", file.path).vtu[0];
  const nodes = v.points.map((p, i) => ({ x: p[0], T: v.point.T[i] }));
  const qName = Object.keys(v.point).find((k) => k !== "T");
  const q = qName ? v.point[qName] : Object.values(v.cell).find((a) => Array.isArray(a[0]));
  check("C38.2 VTU parsed as XML: points in m, T in K and flux in W/m^2", file.name.endsWith(".vtu") && v.cells > 0 && nodes.length === rows.length && near(Math.max(...nodes.map((n) => n.x)), 0.1, 1e-12)
    && nodes.every((n) => near(n.T, T(n.x * 1000, true), 1e-6) || near(n.T, T(n.x * 1000, false), 1e-6)) && q && q.every((f) => near(f[0], FLUX, 1e-3) && near(f[1], 0, 1e-3)), { name: file.name, arrays: [Object.keys(v.point), Object.keys(v.cell)], q: q?.[0] });

  // C38.3 contour image and the picture of the view
  await options("image");
  await typed("wbe-export-width", 6);
  await typed("wbe-export-height", 4);
  await typed("wbe-export-dpi", 100);
  const contour = await download(h, "wbe-export-contour");
  const ci = read("image", contour.path);
  check("C38.3 the contour PNG has the asked size: 6 x 4 in at 100 dpi", J(pngSize(contour.data)) === J([600, 400]) && ci.colors > 10, [pngSize(contour.data), ci.colors]);
  const box = await h.ev(`(()=>{const b=document.querySelector('[data-testid="wb-svg"]').getBoundingClientRect(); return [Math.round(b.width),Math.round(b.height)]})()`);
  const view = await download(h, "wbe-view-image");
  const vi = read("image", view.path);
  const expected = [Math.round((box[0] * 100) / 96), Math.round(((box[1] + 52) * 100) / 96)];
  check("C38.3 the picture of the current view is the view at the export dpi, with its color scale", near(vi.size[0], expected[0], 1) && near(vi.size[1], expected[1], 1) && vi.colors > 10, { size: vi.size, expected, colors: vi.colors });
  await h.ev(`window.__png=${J(view.data.toString("base64"))}`);

  // N07 options of the native figures
  await typed("wbe-export-density", 5);
  const a5 = await download(h, "wbe-export-vectors");
  await typed("wbe-export-density", 20);
  await typed("wbe-export-vectorScale", 500000);
  const a20 = await download(h, "wbe-export-vectors");
  const sent = await body("/api/study/export/vector_image");
  check("N07 the arrow figure takes size, dpi, arrows across and arrow scale", J(pngSize(a5.data)) === J([600, 400]) && !a5.data.equals(a20.data) && sent.density === 20 && sent.scale === 500000, [pngSize(a5.data), sent.density, sent.scale]);
  await section(h, "contour");
  await typed("wbe-contour-levels", 6);
  await choose("wbe-range", "manual");
  await typed("wbe-contour-min", 320);
  await typed("wbe-contour-max", 380);
  await h.click("wbe-contour-continuous");
  await h.click("wbe-contour-mesh");
  await settle();
  await exportTab();
  const styled = await download(h, "wbe-export-contour");
  const s = await body("/api/study/export/contour_image");
  check("N07 the contour figure takes levels, limits in SI, smooth and mesh", s.levels === 6 && s.vmin === 320 && s.vmax === 380 && s.banded === false && s.mesh_overlay === true && !styled.data.equals(contour.data), s);
  await options("image");
  await choose("wbe-export-image-format", "SVG");
  const svg = await download(h, "wbe-export-contour");
  check("N07 the figure can be saved as SVG", svg.name.endsWith(".svg") && svg.data.toString().includes("<svg"), svg.name);
  await choose("wbe-export-image-format", "PNG");
  await section(h, "paths");
  await typed("wbe-path-points", "0, 20\n30, 30\n100, 20");
  await choose("wbe-path-kind", "polyline");
  await typed("wbe-path-samples", 7);
  await h.click("wbe-path-plot");
  await sleep(900);
  await exportTab();
  await choose("wbe-export-chart", "path");
  const pathCsv = csvRows((await download(h, "wbe-export-chart-csv")).data);
  const pathPng = await download(h, "wbe-export-chart-image");
  check("N07 a path figure of any polyline with a chosen sample count", pathCsv.length === 8 && near(+pathCsv.at(-1)[0], Math.hypot(30, 10) + Math.hypot(70, 10), 1e-6) && near(+pathCsv[1][1], 400, 1e-6) && J(pngSize(pathPng.data)) === J([600, 400]), [pathCsv.length, pathCsv.at(-1), pngSize(pathPng.data)]);

  // known defect: a histogram is exported as bars
  await section(h, "mesh");
  await sleep(600);
  await exportTab();
  await choose("wbe-export-chart", "quality");
  await typed("wbe-export-width", "");
  await typed("wbe-export-height", "");
  await choose("wbe-export-image-format", "SVG");
  const hist = (await download(h, "wbe-export-chart-image")).data.toString();
  await choose("wbe-export-image-format", "PNG");
  const histPng = await download(h, "wbe-export-chart-image");
  const bins = csvRows((await download(h, "wbe-export-chart-csv")).data).slice(1).map((r) => +r[1]);
  const bars = (hist.match(/class="wbe-bar"/g) || []).length;
  check("C38.3 a histogram is exported as bars, one per bin, not as a line", bars === bins.length && bars > 0 && !hist.includes('class="wbe-line"') && J(pngSize(histPng.data)) === J([750, 550]) && read("image", histPng.path).colors > 3, { bars, bins: bins.length, size: pngSize(histPng.data) });

  // N03 summary of a step
  await choose("wbe-summary-step", "step 0");
  await h.click("wbe-summary");
  await h.wait(`!!document.querySelector('[data-testid="wbe-summary"]')`);
  const text = await h.txt("wbe-summary");
  check("N03 the text summary gives extrema, heat flows and energy", /400/.test(text) && /300/.test(text) && /hot/.test(text) && /13\.33/.test(text) && /heat in/i.test(text), text);
  await h.shot("N03-summary");

  // N08 and C39.1 report of two fields
  await section(h, "contour");
  await choose("wbe-quantity", "Heat flux qx");
  await choose("wbe-quantity", "Temperature [");
  await exportTab();
  const one = (await download(h, "wbe-export-report")).data.toString("utf-8");
  const images = (s) => (s.match(/<img /g) || []).length;
  check("C39.1 by default the report embeds the displayed field", J((await body("/api/study/export/report_html")).fields) === J(["T"]), await body("/api/study/export/report_html"));
  await options("report");
  await h.click("wbe-export-field-flux_magnitude");
  await settle();
  const two = (await download(h, "wbe-export-report")).data.toString("utf-8");
  check("N08 the report embeds temperature and flux magnitude", J((await body("/api/study/export/report_html")).fields) === J(["T", "qmag"]) && images(two) === images(one) + 1, [images(one), images(two)]);
  return two;
}

async function offline(html, id, expect) {
  await c.send("Page.navigate", { url: "about:blank" });
  await sleep(300);
  await c.send("Network.emulateNetworkConditions", { offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0 });
  const tree = await c.send("Page.getFrameTree");
  await c.send("Page.setDocumentContent", { frameId: tree.frameTree.frame.id, html });
  await sleep(800);
  const got = await h.ev(`({ text: document.body.innerText, b: document.querySelectorAll('b, i').length, active: document.querySelectorAll('script, link, iframe').length,
    external: [...document.querySelectorAll('[src],[href]')].map(e=>e.getAttribute('src')||e.getAttribute('href')).filter(u=>!/^(data:|#)/.test(u)),
    images: [...document.images].map(i=>i.naturalWidth), sections: [...document.querySelectorAll('h2')].map(e=>e.innerText) })`);
  check(`${id} the report opens offline with its figures and nothing external`, got.external.length === 0 && got.active === 0 && got.images.length >= expect.images && got.images.every((w) => w > 100), { images: got.images, external: got.external.slice(0, 3) });
  check(`${id} model, materials, mesh, loads, solver, energy and plots are in it`, ["Model", "Materials", "Mesh", "Loads", "Solver", "Energy", "Plots"].every((w) => got.sections.some((s) => s.includes(w))), got.sections);
  check(`${id} names that look like markup stay text`, got.b === 0 && expect.names.every((n) => got.text.includes(n)), { elements: got.b, missing: expect.names.filter((n) => !got.text.includes(n)) });
  await h.shot(`${id.split(".")[0]}-report`);
  await c.send("Network.emulateNetworkConditions", { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
}

async function transient() {
  await solveStudy(h, "transient", "Cooling slab");
  await exportTab();
  await choose("wbe-export-steps", "all steps");
  const csv = csvRows((await download(h, "wbe-export-nodal-csv")).data).slice(1);
  const steps = [...new Set(csv.map((r) => +r[0]))];
  check("C38.1 all steps: six blocks with their times; the initial state is 400 K everywhere", J(steps) === J([0, 1, 2, 3, 4, 5]) && J([...new Set(csv.map((r) => +r[1]))]) === J(TIMES)
    && csv.filter((r) => +r[0] === 0).every((r) => +r[5] === 400) && csv.filter((r) => +r[0] === 5).every((r) => +r[5] > 300 && +r[5] < 400), { steps, rows: csv.length });
  const zip = await download(h, "wbe-export-vtu");
  const z = read("files", zip.path);
  check("C38.2 the zip holds one VTU per step and a .pvd with their times", z.vtu.length === 6 && z.names.filter((n) => n.endsWith(".pvd")).length === 1 && J(z.sets.map((s) => +s.timestep)) === J(TIMES)
    && z.vtu[0].point.T.every((t) => t === 400) && z.vtu[5].point.T.every((t) => t > 300 && t < 400), { names: z.names, times: z.sets.map((s) => s.timestep) });

  // N06 chosen steps and a VTU name
  await choose("wbe-export-steps", "listed steps");
  await typed("wbe-export-list", "0, 3");
  const part = csvRows((await download(h, "wbe-export-nodal-csv")).data).slice(1);
  check("N06 CSV of two listed steps", J([...new Set(part.map((r) => +r[0]))]) === J([0, 3]) && part.length === (csv.length / 6) * 2, [part.length, csv.length]);
  await typed("wbe-export-list", "1, 4");
  await options("data");
  await typed("wbe-export-vtuName", "mybase");
  const some = read("files", (await download(h, "wbe-export-vtu")).path);
  check("N06 VTU of two listed steps under a chosen name", some.vtu.length === 2 && some.names.every((n) => n.includes("mybase")) && J(some.sets.map((s) => +s.timestep)) === J([20, 120]), some.names);

  // C40.1 GIF: all steps, 5 fps, one color range
  const anim = await download(h, "wbe-export-animation");
  const g = read("gif", anim.path);
  const sent = await body("/api/study/export/animation");
  check("C40.1 GIF of all stored steps: six frames of 200 ms", anim.name.endsWith(".gif") && g.count === 6 && g.durations.every((d) => d === 200) && sent.steps == null && sent.fps === 5 && sent.dpi === 100, { count: g.count, durations: g.durations, sent });
  check("C40.1 the color range is the same in every frame", g.bar.every((d) => d < 0.5), g.bar);
  // order and time labels: frame i must be the still figure of step i (same limits and dpi)
  await section(h, "contour");
  await choose("wbe-range", "manual");
  await typed("wbe-contour-min", 350);
  await typed("wbe-contour-max", 400);
  await exportTab();
  await options("image");
  await typed("wbe-export-dpi", 100);
  const stills = [];
  for (let k = 0; k < 6; k += 1) {
    await choose("wbe-step", `step ${k}`);
    stills.push((await download(h, "wbe-export-contour")).path);
  }
  const fixed = read("gif", (await download(h, "wbe-export-animation")).path, ...stills);
  check("C40.1 frames are in step order, each with its step's time label", J(fixed.match) === J([0, 1, 2, 3, 4, 5]), { match: fixed.match, size: fixed.size, stills: fixed.size_stills });
  await options("animation");
  await choose("wbe-export-animation-steps", "listed steps");
  await typed("wbe-export-animList", "1, 4");
  await typed("wbe-export-fps", 2);
  const two = read("gif", (await download(h, "wbe-export-animation")).path, ...stills);
  check("N06 animation of two listed steps at a chosen rate", two.count === 2 && J(two.match) === J([1, 4]) && two.durations.every((d) => d === 500), two);
  await choose("wbe-export-animation-steps", "all steps");
  await typed("wbe-export-fps", 5);

  // C41.1 MP4
  const ffprobe = spawnSync("ffprobe", ["-version"]).status === 0;
  if (ffprobe) {
    await choose("wbe-export-animation-format", "MP4");
    const mp4 = await download(h, "wbe-export-animation", 90000);
    const probe = spawnSync("ffprobe", ["-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate,nb_read_frames", "-of", "json", mp4.path], { encoding: "utf-8" });
    const m = JSON.parse(probe.stdout || "{}").streams?.[0] || {};
    check("C41.1 MP4: six frames at 5 fps, 750 x 550 at 100 dpi (ffprobe)", mp4.name.endsWith(".mp4") && +m.nb_read_frames === 6 && m.r_frame_rate === "5/1" && m.width === 750 && m.height === 550, m);
    // decoded frames in order, against the same stills
    const gif = `${mp4.path}.gif`;
    spawnSync("ffmpeg", ["-v", "error", "-i", mp4.path, "-r", "5", gif]);
    const back = read("gif", gif, ...stills);
    check("C41.1 MP4 frames are in step order", J(back.match) === J([0, 1, 2, 3, 4, 5]), back.match);
    await choose("wbe-export-animation-format", "GIF");
  } else {
    await choose("wbe-export-animation-format", "MP4");
    const note = await h.txt("wbe-export-ffmpeg");
    check("C41.1 without ffmpeg the guidance is shown and MP4 is off", /ffmpeg/.test(note) && /GIF/.test(note) && (await h.ev(`document.querySelector('[data-testid="wbe-export-animation"]').disabled`)), note);
  }

  // N03 a chosen step
  await choose("wbe-summary-step", "step 2");
  await h.click("wbe-summary");
  await h.wait(`/step 2/.test(document.querySelector('[data-testid="sx-lower"]').innerText)`);
  const text = await h.txt("wbe-summary");
  const max = Math.max(...csv.filter((r) => +r[0] === 2).map((r) => +r[5]));
  check("N03 the summary of a chosen step names its time and its hottest node", /\b40 s\b/.test(text) && text.includes(`max ${+max.toPrecision(6)} K`), { text, max });

  // N05 node temperatures and a heat flow in one CSV; N07 history figure
  await section(h, "histories");
  await typed("wbe-history-nodes", "0, 1");
  await h.click("wbe-history-plot");
  await sleep(900);
  const node = await result("/api/study/result/history");
  await disclose(h, "wbe-history-options");
  await h.click("wbe-history-csvFlows-conv");
  await settle();
  const both = csvRows((await download(h, "wbe-history-csv")).data);
  const zero = new Map(csv.filter((r) => +r[2] === 0).map((r) => [+r[1], +r[5]]));
  check("N05 times, two node temperatures and one heat flow in one CSV", J(both[0]) === J(["x [s]", "T node 0 [K]", "T node 1 [K]", "heat conv [W]"]) && both.length === 7
    && both.slice(1).every((r, i) => +r[0] === TIMES[i] && near(+r[1], zero.get(TIMES[i]), 1e-6) && near(+r[1], node.series[0].values[i], 1e-9)) && both.slice(2).every((r) => +r[3] < 0), both.slice(0, 3));
  await exportTab();
  await choose("wbe-export-chart", "history");
  const hist = await download(h, "wbe-export-chart-image");
  check("N07 a history figure of chosen nodes", J(node.series.map((s) => s.node)) === J([0, 1]) && J(pngSize(hist.data)) === J([750, 550]) || J(pngSize(hist.data)) === J([1500, 1100]), pngSize(hist.data));

  // C39.1 transient report at a middle step
  await choose("wbe-step", "step 2");
  const html = (await download(h, "wbe-export-report")).data.toString("utf-8");
  const request = await body("/api/study/export/report_html");
  check("C39.1 the transient report is of the chosen middle step, with a heat flow chart", request.step === 2 && /Reported step: time \[s\]<\/td><td>40</.test(html) && /Heat flow/i.test(html), [request.step, html.match(/Reported step[^/]*<\/td><td>[^<]*/)?.[0]]);
  await h.shot("C40-exports");
  return html;
}

try {
  buildModels();
  const first = want("steady") ? await steady() : null;
  const second = want("transient") ? await transient() : null;
  if (first) await offline(first, "C39.1", { images: 2, names: ["Contact <i>pair</i>", "<b>x"] });
  if (second) await offline(second, "C39.1", { images: 2, names: ["Cooling slab"] });
} catch (e) {
  await fail(h, check, e);
}
finish(h);
