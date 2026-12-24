// 3C mesh and run markup: quality histogram and colors, variants, job progress (pure; no DOM).
// Run: node --test tests/spec02/test_workbench_3c_mesh.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { jobCard, outdatedHtml, solverHtml, storedHtml } from "../../web/workbench/study_views.js";
import { histogram, meshPanelHtml, qualityField, variantsHtml } from "../../web/workbench/wb_review.js";

test("the quality histogram counts every finite value once", () => {
  const h = histogram([1, 1.5, 2, null, 3], 2);
  assert.deepEqual([h.lo, h.hi, h.counts], [1, 3, [2, 2]]);
  assert.deepEqual(histogram([1, 1, 1]).counts, [3], "one bin when all cells are alike");
  assert.equal(histogram([null]), null);
});

test("cells are colored by their own value, three corners per drawn triangle", () => {
  const drawn = { nodes: [[0, 0], [1, 0], [0, 1], [1, 1]], outlines: [[0, 1, 2, 0], [1, 3, 2, 1]], triangles: [[0, 1, 2], [1, 3, 2]], triangle_element: [0, 1], quality: { aspect_ratio: [1.2, 2.5] } };
  const f = qualityField(drawn, "aspect_ratio");
  assert.deepEqual(f.values, [[1.2, 1.2, 1.2], [2.5, 2.5, 2.5]]);
  assert.deepEqual([f.min, f.max, f.values_at], [1.2, 2.5, "corner"]);
  assert.equal(qualityField(drawn, "min_angle_deg"), null);
});

test("a cleared saved mesh is not shown and can be generated again", () => {
  const view = { study: { saved_revision: 1, model_state: "analyst_confirmed" }, runs: [], native: { dirty: false }, preview: null, inspection: { current: { operation_id: "op", revision: 1, elapsed_s: 1 } } };
  const html = meshPanelHtml({ view, plan: null, saved: {}, preview: {}, cleared: "op" });
  assert.match(html, /data-testid="sx-generate-mesh"/);
  assert.doesNotMatch(html, /sx-clear-mesh/);
  assert.match(meshPanelHtml({ view, plan: null, saved: {}, preview: {} }), /sx-clear-mesh/);
});

test("variants are listed with their differences, escaped", () => {
  const html = variantsHtml({ study: { saved_revision: 2 } }, { list: [{ name: "a<b>", source_revision: 2, changes: ["k <i> 50 → 25"] }], name: "x\"y" });
  assert.doesNotMatch(html, /<b>"|<i>|a<b>/);
  assert.match(html, /from Rev2/);
  assert.match(html, /value="x&quot;y"/);
});

test("a running job shows the share of the simulated time; a stopped one its stored steps", () => {
  const job = { run_id: "run-1", revision: 1, phase: "active", final: false, progress: 0.25, elapsed_s: 2 };
  assert.match(jobCard(job, "ok"), /25% of the end time/);
  const done = { ...job, phase: "cancelled", final: true, progress: 0.25, steps: 12, time_s: 99 };
  assert.match(jobCard(done, "ok"), /12, up to 99 s/);
  assert.doesNotMatch(jobCard(done, "ok"), /sx-progress/);
});

test("solver progress shows the reported numbers and plots only positive residuals", () => {
  const html = solverHtml({ step: 3, time_s: 0.15, dt_s: 0.05, iterations: 2, residual_W: 1e-9, converged: true,
    trace: [[1, 0.05, 0.05, 2, null], [2, 0.1, 0.05, 2, 1e-6], [3, 0.15, 0.05, 2, 1e-9]] });
  assert.match(html, /sx-residual/);
  assert.match(html, /1e-9 W/);
  assert.doesNotMatch(html, /NaN|Infinity/);
  assert.equal(solverHtml(null), "");
  assert.doesNotMatch(solverHtml({ step: 0, trace: [[0, 0, 0.05, 1, null]] }), /sx-residual/);
});

test("stored steps of a cancelled run always carry the server's note, escaped", () => {
  const html = storedHtml({ run_id: "run-1", note: "Cancelled at t = 2 s. <b>", step: 2,
    steps: [{ index: 1, time_s: 1, dt_s: 1, iterations: 1 }, { index: 2, time_s: 2, dt_s: 1, iterations: 1 }],
    field: { time_s: 2, min: 300, max: 400, unit: "K" }, flows: { unit: "W", flows: [{ name: "<hot>", value: 5 }] } });
  assert.match(html, /sx-stored-note/);
  assert.match(html, /&lt;b&gt;/);
  assert.match(html, /&lt;hot&gt;/);
  assert.equal(storedHtml(null), "");
});

test("the out-of-date box appears only for a run whose model has changed", () => {
  assert.equal(outdatedHtml([{ current: true, changes: [] }]), "");
  const html = outdatedHtml([{ current: false, revision: 1, changes: ["k 50 -> <25>"], more: 4 }]);
  assert.match(html, /sx-outdated/);
  assert.match(html, /&lt;25&gt;/);
  assert.match(html, /4 more/);
});
