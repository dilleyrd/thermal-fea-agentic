// 3B browser meshing, runs and results: pure drawing, lookup and HTML rules (no DOM).
// Run: node --test tests/spec02/test_workbench_3b.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  clampView, elementFacts, fieldScale, heatColor, legendTicks, locateTriangle, rasterField, scaleOf, uniqueSides, zoomAt, zoomTransform,
} from "../../web/workbench/study_field.js";
import { activeJob, jobText, pairKey, sharedSelection, solutionStatus } from "../../web/workbench/study_model.js";
import { expiredHtml, grantHtml, operationCard } from "../../web/workbench/study_views.js";

// two triangles on a 2 x 1 rectangle with native ids and an asymmetric field
const A = { nodes_m: [[0, 0], [2, 0], [2, 1], [0, 1]], triangles: [[0, 1, 2], [0, 2, 3]], element_ids: [41, 97], min_angle_deg: [26.565, 26.565], aspect_ratio: [2.236, 2.236], temperature_K: [300, 340, 400, 310] };

test("the color scale is monotonic in lightness and safe for a uniform field", () => {
  const light = Array.from({ length: 50 }, (_, i) => heatColor(i / 49)).map(([r, g, b]) => 0.2126 * r + 0.7152 * g + 0.0722 * b);
  for (let i = 1; i < light.length; i += 1) assert.ok(light[i] <= light[i - 1] + 0.6, `step ${i}`);
  const flat = scaleOf({ min: 350, max: 350 });
  assert.equal(flat.flat, true);
  assert.equal(flat.at(350), 0.5);
  assert.deepEqual(legendTicks(flat), [350]);
  assert.equal(scaleOf({ min: 350, max: 350 + 1e-12 }).flat, true, "round-off is not a gradient");
  assert.deepEqual(legendTicks(scaleOf({ min: 300, max: 400 })), [400, 375, 350, 325, 300]);
});

test("pixels follow the linear field inside each triangle, in both directions", () => {
  const W = 200, H = 100, data = new Uint8ClampedArray(W * H * 4), scale = scaleOf({ min: 300, max: 400 });
  const xy = new Float64Array(A.nodes_m.flatMap(([x, y]) => [x * 100, (1 - y) * 100]));
  assert.ok(rasterField(data, W, H, A, xy, scale) >= W * H - 2, "every pixel of the plate is covered");
  const at = (x, y) => { const o = 4 * (Math.floor((1 - y) * 100) * W + Math.floor(x * 100)); return [...data.slice(o, o + 3)]; };
  const T = (x, y) => (y <= x / 2 ? 300 + 20 * x + 60 * y : 300 + 45 * x + 10 * y); // the two planes
  for (const [x, y] of [[0.505, 0.105], [1.505, 0.505], [1.905, 0.905], [0.305, 0.805], [1.005, 0.755]]) {
    at(x, y).forEach((c, k) => assert.ok(Math.abs(c - heatColor((T(x, y) - 300) / 100)[k]) <= 3, `${x},${y}`));
  }
  assert.notDeepEqual(at(1.505, 0.105), at(1.505, 0.905), "not a horizontal gradient");
});

test("picking uses native element ids and rejects points outside", () => {
  assert.equal(A.element_ids[locateTriangle(A, 1.5, 0.2)], 41);
  assert.equal(A.element_ids[locateTriangle(A, 0.5, 0.8)], 97);
  assert.equal(locateTriangle(A, 2.01, 0.5), -1);
  assert.deepEqual(elementFacts(A, 97).nodes, [0, 2, 3]);
  assert.equal(elementFacts(A, 5), null);
  assert.equal(uniqueSides(A.triangles).length, 5);
});

test("zoom keeps equal scale and the point under the pointer", () => {
  const box = [0, 0, 2, 1], base = { s: 100 };
  const T0 = zoomTransform(base, box, 400, 300, { z: 1 });
  const w = [T0.wx(120), T0.wy(90)];
  const v = zoomAt(T0, 3, 120, 90, 400, 300, box), T1 = zoomTransform(base, box, 400, 300, v);
  assert.ok(Math.abs(T1.px(w[0]) - 120) < 1e-9 && Math.abs(T1.py(w[1]) - 90) < 1e-9);
  assert.deepEqual(zoomAt(T1, 0.01, 0, 0, 400, 300, box), { z: 1 });
  assert.equal(clampView({ z: 2, cx: 9, cy: -4 }, box).cx, 2);
});

test("a shared scale covers both compared runs only when the drawn run is one of them", () => {
  const r = (id, lo, hi) => ({ run_id: id, eligible: true, revision: 1, field: { T_min_K: lo, T_max_K: hi } });
  const results = { baseline: r("a", 300, 400), comparison: r("b", 280, 350) }, own = { min_K: 280, max_K: 350 };
  assert.deepEqual([fieldScale({ run: "b", own, results, mode: "shared" })].map((s) => [s.min, s.max]), [[280, 400]]);
  assert.equal(fieldScale({ run: "b", own, results, mode: "own" }).max, 350);
  assert.equal(fieldScale({ run: "c", own, results, mode: "shared" }).shared, null);
  assert.equal(fieldScale({ run: "b", own, results: { ...results, baseline: { ...results.baseline, eligible: false } }, mode: "shared" }).shared, null);
});

const view = (x = {}) => ({ study: { saved_revision: 2, model_state: "analyst_confirmed" }, runs: [{ run_id: "run-aaaa1111", revision: 1, solution_available: true }, { run_id: "run-bbbb2222", revision: 2, solution_available: true }, { run_id: "run-cccc3333", revision: 2, solution_available: true }], ...x });

test("the permission panel preselects nothing and blocks a mesh of unsaved work", () => {
  const want = { mesh: false, prepare: false, runs: [] };
  const html = grantHtml({ view: view(), want, chat: {}, clean: false, busy: false });
  assert.ok(!/ checked/.test(html));
  assert.match(html, /Save or discard your changes first/);
  assert.match(html, /data-testid="sx-allow" disabled/);
  const two = grantHtml({ view: view(), want: { ...want, runs: ["run-aaaa1111", "run-bbbb2222"] }, chat: {}, clean: true });
  assert.match(two, /sx-grant-run:run-cccc3333"\s+disabled/, "at most two runs");
  assert.equal(grantHtml({ view: view({ study: { saved_revision: 0 } }), want, chat: {}, clean: true }), "");
  const on = grantHtml({ view: view(), want, chat: { conv: "c", revision: 2, grants: { mesh: true, results: ["run-aaaa1111"] } }, clean: true });
  assert.match(on, /generate the inspection mesh; read the results of r1/);
  assert.match(on, /cannot start or cancel a job/);
  assert.match(on, /sx-revoke/);
});

test("operation cards name ThermalFEA, never a started job, and escape refusals", () => {
  const op = (tool, result, x = {}) => ({ tool, outcome: "completed", study_revision: 2, result, ...x });
  assert.match(operationCard(op("generate_mesh", { mesh: { triangles: 402 } }, { outcome: "reused" })), /reused by ThermalFEA.*402 triangles · not a solution/);
  assert.match(operationCard(op("prepare_solve", { status: "prepared" })), /not started, your decision/);
  assert.match(operationCard(op("probe_temperature", null, { outcome: "refused", error: "<b>no</b>" })), /refused this request.*&lt;b&gt;/);
});

test("an active job shows as running, not as solved or unsolved", () => {
  const job = { run_id: "run-1", revision: 2, phase: "active", stage: "solve", elapsed_s: 3 };
  const v = view({ jobs: { job, active: job } });
  assert.equal(activeJob(v)?.run_id, "run-1");
  assert.doesNotMatch(solutionStatus(v).text, /solved/);
  assert.equal(jobText(job).text, "Running: solving");
});

test("B1: shared runs follow the Compare order, or are named as a separate selection", () => {
  const runs = view().runs, [a, b, c] = runs.map((r) => r.run_id);
  assert.deepEqual(sharedSelection([a, b], { baseline: b, comparison: a }, runs), { order: [b, a], relation: "compare" });
  assert.deepEqual(sharedSelection([b, a], { baseline: a, comparison: b }, runs), { order: [a, b], relation: "compare" });
  assert.deepEqual(sharedSelection([c, a], { baseline: a, comparison: b }, runs), { order: [a, c], relation: "separate" });
  assert.deepEqual(sharedSelection([a], { baseline: a, comparison: b }, runs), { order: [a], relation: "separate" });
  assert.deepEqual(sharedSelection([a], { baseline: "", comparison: a }, runs), { order: [a], relation: "compare" });
  assert.deepEqual(sharedSelection([b, a], { baseline: "", comparison: "" }, runs), { order: [a, b], relation: "unset" });
  assert.notEqual(pairKey({ baseline: a, comparison: b }), pairKey({ baseline: b, comparison: a }));
  assert.notEqual(pairKey({ baseline: a }), pairKey({ comparison: a }));
});

test("B1: the permission panel names baseline and comparison with revision and full run", () => {
  const want = { mesh: false, prepare: false, runs: ["run-aaaa1111", "run-bbbb2222"] };
  const html = grantHtml({ view: view(), want, picks: { baseline: "run-bbbb2222", comparison: "run-aaaa1111" }, chat: {}, clean: true });
  assert.match(html, /data-order="run-bbbb2222 run-aaaa1111" data-relation="compare"/);
  assert.match(html, /Baseline.*r2 · .*run-bbbb2222.*Comparison.*r1 · .*run-aaaa1111/s);
  const one = grantHtml({ view: view(), want: { ...want, runs: ["run-aaaa1111"] }, picks: { baseline: "run-aaaa1111", comparison: "run-bbbb2222" }, chat: {}, clean: true });
  assert.match(one, /Separate selection/);
  assert.match(one, /Only the run listed here is shared/);
});

test("B1: an unconfirmed end is not presented as confirmed", () => {
  const chat = (server) => ({ conv: "c", grants: { results: ["run-aaaa1111", "run-bbbb2222"] }, expired: { reason: "x", server } });
  assert.match(expiredHtml(chat("pending"), view().runs), /Ending it on the server.*sx-fresh-chat"? disabled/s);
  const failed = expiredHtml(chat("failed"), view().runs);
  assert.match(failed, /has not confirmed/);
  assert.doesNotMatch(failed, /The server confirmed|Start a new session/);
  assert.match(expiredHtml(chat("ended"), view().runs), /covered r1 · .*\(baseline\) and r2 · .*\(comparison\).*The server confirmed it/s);
});
