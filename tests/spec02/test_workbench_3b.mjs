// 3B browser meshing, runs and results: pure status and HTML rules (no DOM).
// Run: node --test tests/spec02/test_workbench_3b.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { activeJob, jobText, pairKey, sharedSelection, solutionStatus } from "../../web/workbench/study_model.js";
import { expiredHtml, grantHtml, operationCard } from "../../web/workbench/study_views.js";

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
  assert.match(on, /generate the inspection mesh; read the results of Rev1/);
  assert.match(on, /cannot start or cancel a job/);
  assert.match(on, /sx-revoke/);
});

test("operation cards name ThermalFEA, never a started job, and escape refusals", () => {
  const op = (tool, result, x = {}) => ({ tool, outcome: "completed", study_revision: 2, result, ...x });
  assert.match(operationCard(op("generate_mesh", { mesh: { triangles: 402 } }, { outcome: "reused" })), /reused by ThermalFEA.*402 cells · not a solution/);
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
  assert.match(html, /Baseline.*Rev2 · .*run-bbbb2222.*Comparison.*Rev1 · .*run-aaaa1111/s);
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
  assert.match(expiredHtml(chat("ended"), view().runs), /covered Rev1 · .*\(baseline\) and Rev2 · .*\(comparison\).*The server confirmed it/s);
});
