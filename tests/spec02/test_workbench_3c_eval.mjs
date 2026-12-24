// 3C Evaluate stage: chart markup, pure rules and the panel's requests (no DOM, no server).
// Run: node tests/spec02/test_workbench_3c_eval.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { cellText, chartSvg, legendHtml, niceTicks, readoutAt, segments, styleOf, tableHtml, tableRows } from "../../web/workbench/wb_chart.js";
import {
  defaultState, inLengthUnit,
  createEvaluate, histogram, mp4Size, viewRequest, nearestNode, nearestStep, parsePoints, parseSteps, runLabels, runUsable, runWording, sequencer, stepLabel, worstElements,
} from "../../web/workbench/wb_eval.js";
import { withResults } from "../../web/workbench/wb_tree.js";

test("ticks are round and cover the data, also when it is flat", () => {
  assert.deepEqual(niceTicks(0, 10, 5), [0, 2, 4, 6, 8, 10]);
  const t = niceTicks(293.15, 401.2, 5);
  assert.ok(t[0] <= 293.15 && t.at(-1) >= 401.2 && t.length <= 8);
  const flat = niceTicks(350, 350);
  assert.ok(flat[0] < 350 && flat.at(-1) > 350);
});

test("missing values are gaps, never joined or invented", () => {
  assert.deepEqual(segments([0, 1, 2, 3], [1, null, 3, 4]), [[0], [2, 3]]);
  assert.deepEqual(segments([0, 1, 2, 3], [1, 2, 3, 4], [[1, 2]]), [[0], [3]]);
  const spec = { x_label: "s [m]", series: [{ label: "<a>", x: [0, 1, 2], y: [1, null, 3], x_unit: "m", y_unit: "K" }, { label: "b", x: [0, 2], y: [2, 4], y_unit: "K" }] };
  assert.deepEqual(tableRows(spec), [[0, 1, 2], [1, null, null], [2, 3, 4]]);
  assert.match(tableHtml(spec), /&lt;a&gt; \[K\]/);
  assert.match(readoutAt(spec, 0.9).text, /s \[m\] = 1 m · <a>: —/);
  assert.doesNotMatch(chartSvg(spec).svg, /NaN|<a>/);
  assert.equal(legendHtml({ series: [spec.series[0]] }), "");
  assert.match(legendHtml(spec), /stroke-dasharray="7 4"/);
  assert.equal(styleOf(0).color, "#2a78d6");
  assert.equal(styleOf(4).color, "#d6453d");
});

test("typed points, step lists and times", () => {
  assert.deepEqual(parsePoints("0, 50\n300 50", "mm"), [[0, 0.05], [0.3, 0.05]]);
  assert.throws(() => parsePoints("1, a", "m"), /not two numbers/);
  assert.deepEqual(parseSteps("0, 2-4, 2", 5), [0, 2, 3, 4]);
  assert.throws(() => parseSteps("5", 5), /between 0 and 4/);
  const steps = [{ time_s: 0, converged: true }, { time_s: 60, converged: false }, { time_s: 120, converged: true }];
  assert.equal(nearestStep(steps, 70), 1);
  assert.equal(stepLabel(steps, 1, "min"), "step 1 · t = 1 min · not final · unconverged");
  assert.match(stepLabel(steps, 2), /final$/);
});

test("run wording, sequence tokens, histogram and worst elements", () => {
  const bad = { run_id: "x", revision: 1, solution_available: true, current: false, evidence_problems: ["results changed on disk"] };
  assert.equal(runUsable(bad), false);
  assert.match(runWording(bad), /historical.*not usable: results changed on disk/);
  const seq = sequencer();
  const a = seq.next("probes");
  seq.all();
  assert.equal(seq.fresh("probes", a), false);
  assert.deepEqual(histogram([1, 2, null, 3], 2), { x: [1.5, 2.5], y: [1, 2] });
  const mesh = { quality: { min_angle_deg: [40, 10, 25], aspect_ratio: [1, 5, 2] } };
  assert.deepEqual(worstElements(mesh, "min_angle_deg", 2), [1, 2]);
  assert.deepEqual(worstElements(mesh, "aspect_ratio", 1), [1]);
});

/* ---------------- the panel against a recorded server */

const element = () => ({
  innerHTML: "", on: {}, regions: {},
  addEventListener(type, fn) { this.on[type] = fn; },
  querySelector(s) { const m = /data-wbe-region="(\w+)"/.exec(s); return m ? (this.regions[m[1]] ||= element()) : null; },
});
const INFO = {
  kind: "transient", axisymmetric: false, parts: [{ address: "part:a", name: "<a>" }, { address: "part:b", name: "b" }],
  steps: [0, 10, 20].map((t, i) => ({ index: i, time_s: t, dt_s: 10, iterations: 2, converged: i !== 1 })),
  quantities: [{ id: "temperature", label: "Temperature", unit: "°C" }], selections: [], streams: [], contacts: [], heat_flows: ["hot"], term_results: [],
};
const FIELD = (step) => ({ step, quantity: "temperature", unit: "°C", label: "Temperature [°C]", min: 20 + step, max: 80 + step, min_at: [0, 0], max_at: [0.1, 0], parts: [] });

function panel({ hold = {}, refuse = {}, differs = ["Added geometry step <hole>"] } = {}) {
  const host = element(), lower = element(), sent = [], drawn = {}, waiting = [], files = [];
  const canvas = new Proxy({}, { get: (_, name) => (...args) => { drawn[name] = args; } });
  const reply = (path, body) => {
    if (path === "result/info") return INFO;
    if (path === "result/field") return FIELD(body.step);
    if (path === "result/probe") return { step: body.step, x_m: body.x_m, y_m: body.y_m, interface: true, sides: ["<a>", "b"].map((n, i) => ({ part_name: n, values: { temperature: { value: 30 + i + body.step, unit: "°C" } } })) };
    if (path === "result/compare") return { unit: "°C", delta_unit: "K", compatible: false, reason: "different times", baseline: { run_id: "r1", step: 2, time_s: 20 }, comparison: { run_id: "r2", step: 2, time_s: 20 }, min: { baseline: 1, comparison: 2, delta: null, reason: "different times" }, max: { baseline: 1, comparison: 2, delta: 1 }, probes: [], loads: [] };
    if (path === "tools/convert") return { si: body.value + 273.15 };
    if (path === "export/contour_image") return { file: { name: "c.png", media_type: "image/png", bytes: 3, sha256: "abc123", data_base64: "" }, trace: { run_id: body.run_id, step: body.step }, notes: [] };
    return { views: [] };
  };
  const ctx = {
    canvas, units: () => ({ length: "mm", time: "s" }), assistantAllowed: () => false, notify() {}, download: (f) => files.push(f),
    runs: () => ["r1", "r2"].map((id, i) => ({ run_id: id, revision: i + 1, label: `<${id}>`, solution_available: true, current: !i })),
    api: (path, body) => {
      sent.push([path, structuredClone(body)]);
      const answer = refuse[path] ? { ok: true, data: { eligible: false, reasons: [refuse[path]] } }
        : { ok: true, data: path.startsWith("result/") && path !== "result/views" ? { result: reply(path, body), eligible: true, ...(path === "result/compare" ? { input_differences: differs } : {}) } : reply(path, body) };
      return hold[path]?.(body) ? new Promise((done) => waiting.push(() => done(answer))) : Promise.resolve(answer);
    },
  };
  const ev = createEvaluate(host, lower, ctx);
  return {
    ev, sent, drawn, waiting, files,
    html: () => Object.values(host.regions).map((r) => r.innerHTML).join(""),
    out: () => lower.regions.out.innerHTML,
    click: (act, arg) => host.on.click({ target: { dataset: { act, arg } }, preventDefault() {} }),
    change: (k, value, extra = {}) => host.on.change({ target: { dataset: { k }, value, ...extra } }),
    of: (path) => sent.filter(([p]) => p === path).map(([, b]) => b),
  };
}

test("show loads the last step; text is escaped and every control has a test id", async () => {
  const p = panel();
  await p.ev.show(["r1"], {});
  assert.deepEqual(p.of("result/info"), [{ run_id: "r1" }]);
  assert.deepEqual(p.of("result/field").at(-1), { run_id: "r1", step: 2, quantity: "temperature", averaging: "nodal" });
  assert.equal(p.drawn.setField[0].step, 2);
  assert.doesNotMatch(p.html(), /<r1>|<a>/);
  assert.match(p.html(), /revision r1 · current/);
  assert.match(p.html(), /step 1 · t = 10 s · not final · unconverged/);
  for (const control of p.html().match(/<(button|select|input|textarea)\b[^>]*>/g)) assert.match(control, /data-testid="wbe-/);
});

test("a named probe lists both sides and follows the step", async () => {
  const p = panel();
  await p.ev.show(["r1"], {});
  await p.click("section", "probes");
  await p.change("probe.x", "100");
  await p.change("probe.y", "50");
  await p.click("probe-add");
  assert.deepEqual([p.of("result/probe")[0].x_m, p.of("result/probe")[0].y_m], [0.1, 0.05]);
  assert.match(p.out(), /&lt;a&gt;.*32 °C.*<td>b<\/td>/s);
  await p.click("prev");
  assert.equal(p.of("result/probe").at(-1).step, 1);
  assert.match(p.out(), /31 °C/);
  assert.equal(p.drawn.setOverlays[0].probes[0].label, "P1");
});

test("a late reply for an earlier step is ignored", async () => {
  let slow = false;
  const p = panel({ hold: { "result/field": (b) => slow && b.step === 0 } });
  await p.ev.show(["r1"], {});
  slow = true;
  const first = p.change("step", "0");
  await p.change("step", "1");
  p.waiting.forEach((release) => release());
  await first;
  assert.equal(p.drawn.setField[0].step, 1);
});

test("an ineligible run shows the server's reason", async () => {
  const p = panel({ refuse: { "result/field": "the results file changed" } });
  await p.ev.show(["r1"], {});
  assert.match(p.html(), /Not usable: the results file changed/);
  assert.equal(p.drawn.setField[0], null);
});

test("3D R1: evidence that becomes invalid removes the plots and values read before", async () => {
  const refuse = {}, p = panel({ refuse });
  await p.ev.show(["r1"], {});
  await p.click("section", "probes");
  await p.change("probe.x", "100");
  await p.change("probe.y", "50");
  await p.click("probe-add");
  assert.match(p.out(), /32 °C/);
  refuse["result/field"] = "steps/energy holds 5 step(s), 6 expected";
  await p.click("prev");
  assert.match(p.html(), /Energy history unavailable\. Expected 6 saved steps, found 5\. The plots and values read before were removed/);
  assert.equal(p.drawn.setField[0], null);
  assert.doesNotMatch(p.out(), /3[12] °C/);
  delete refuse["result/field"]; // the original file is back
  await p.ev.show(["r1"], {});
  assert.ok(p.drawn.setField[0]);
  assert.doesNotMatch(p.html(), /Not usable/);
});

test("3D: banded and continuous differ on the drawing only; no request is sent", async () => {
  const p = panel();
  await p.ev.show(["r1"], {});
  const n = p.sent.length, field = p.drawn.setField[0], before = p.drawn.setField[1];
  assert.equal(before.banded, true);
  await p.change("contour.look", "continuous");
  assert.equal(p.drawn.setField[1].banded, false);
  assert.equal(p.sent.length, n);
  assert.equal(p.drawn.setField[0], field);
  assert.deepEqual({ ...p.drawn.setField[1], banded: true }, before);
});

test("two runs: common scale, comparison request and the reason for no difference", async () => {
  const p = panel();
  await p.ev.show(["r1", "r2"], {});
  assert.deepEqual([p.drawn.setField[1].min, p.drawn.setField[1].max], [22, 82]);
  await p.click("section", "compare");
  assert.deepEqual(p.of("result/compare")[0], { run_ids: ["r1", "r2"], quantity: "temperature", steps: [2, 2], probes: [], loads: [] });
  assert.match(p.out(), /not given: different times/);
  assert.match(p.out(), /<td>1 K<\/td>/, "a temperature difference uses the difference unit");
  await p.click("swap");
  assert.deepEqual(p.of("result/compare").at(-1).run_ids, ["r2", "r1"]);
  // 3E: the server sends the model differences beside the result; the page must not lose them
  assert.match(p.html() + p.out(), /wbe-compare-inputs[^]*Added geometry step &lt;hole&gt;[^]*also changes the mesh/);
});

test("an export sends SI limits and shows the trace; state restores", async () => {
  const p = panel();
  await p.ev.show(["r1"], {});
  await p.change("contour.range", "manual");
  await p.change("contour.min", "25");
  await p.click("section", "export");
  await p.click("export", "contour_image");
  const body = p.of("export/contour_image")[0];
  assert.deepEqual([body.run_id, body.quantity, body.step, body.fmt, body.vmin, body.vmax], ["r1", "T", 2, "png", 298.15, undefined]);
  assert.equal(p.files.length, 1);
  assert.match(p.out(), /abc123/);
  const saved = p.ev.saveState();
  const q = panel();
  await q.ev.restoreState(saved);
  assert.equal(q.ev.saveState().contour.min, "25");
  assert.equal(q.of("result/field").at(-1).run_id, "r1");
});

test("runs are named by revision and time, and told apart only as far as needed", () => {
  const at = (s) => new Date(2026, 0, 2, 14, 32, s).getTime() / 1000;
  const names = (runs) => [...runLabels(runs).values()];
  assert.deepEqual(names([{ run_id: "a", revision: 1, finished: at(0) }]), ["r1 · 14:32"]);
  assert.deepEqual(names([{ run_id: "a", revision: 1, finished: at(1) }, { run_id: "b", revision: 1, finished: at(9) }]), ["r1 · 14:32:01", "r1 · 14:32:09"]);
  assert.deepEqual(names([{ run_id: "a", revision: 2 }, { run_id: "b", revision: 2 }]), ["r2 (1)", "r2 (2)"]);
  const dated = names([{ run_id: "a", revision: 1, finished: at(0) }, { run_id: "b", revision: 1, finished: at(0) + 86400 }]);
  assert.ok(dated[0] !== dated[1] && dated.every((t) => /\d{4}-\d\d-\d\d|\d\d-\d\d/.test(t)), dated.join(" | "));
});

test("a canvas pick selects the nearest node", () => {
  assert.equal(nearestNode([[0, 0], [1, 0], [0, 1]], 0.8, 0.1), 1);
  assert.equal(nearestNode([], 0, 0), -1);
});

test("copied cells are tab separated and cannot start a spreadsheet formula", () => {
  assert.equal(cellText([["=1+1", "@x", "+A1", "-13.3", "+.5"], ["a\tb", "c\nd"]]), "'=1+1\t'@x\t'+A1\t-13.3\t+.5\na b\tc d");
});

test("named plots are one group of the tree and share their requests with the panel", () => {
  const model = { tree: { groups: [{ key: "geometry" }] } };
  assert.equal(withResults(model, []), model);
  const group = withResults(model, [{ name: "a", kind: "contour" }]).tree.groups.at(-1);
  assert.deepEqual(group.children[0].actions.map((a) => a.action), ["show", "rename", "duplicate", "delete"]);
  assert.equal(model.tree.groups.length, 1);
  const views = [{ name: "a", kind: "contour", settings: { step: 1 } }, { name: "a copy", kind: "paths" }];
  assert.equal(viewRequest(views, "duplicate", "a").view.name, "a copy 2");
  assert.equal(viewRequest(views, "rename", "a", " b ").view.new_name, "b");
  assert.equal(viewRequest(views, "rename", "a", "a"), null);
  assert.equal(viewRequest(views, "delete", "gone"), null);
});

test("the MP4 frame size is stated as it will be written", () => {
  assert.match(mp4Size({ width: "", height: "", animDpi: 100 }), /7\.5 × 5\.5 in \(750 × 550 pixels\) whatever/);
  assert.match(mp4Size({ width: "6", height: "4", animDpi: 100 }), /600 × 400 pixels\) as set/);
});

test("typed positions keep their place when the display length unit changes", () => {
  const s = defaultState({ length: "mm" });
  Object.assign(s.probe, { x: "25.4", y: "" });
  s.path.points = "0, 12.7\n50.8 0";
  const inch = inLengthUnit(s, "in");
  assert.deepEqual([inch.lenUnit, inch.probe.x, inch.probe.y, inch.path.points], ["in", "1", "", "0, 0.5\n2 0"]);
  assert.equal(inLengthUnit(inch, "mm").path.points, s.path.points);
});
