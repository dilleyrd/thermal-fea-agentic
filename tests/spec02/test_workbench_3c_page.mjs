// 3C study page: model review, mesh, request card and proposal markup (pure; no DOM).
// Run: node --test tests/spec02/test_workbench_3c_page.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { applyBlockers, draftStatus, hasUnsaved, stageInfo } from "../../web/workbench/study_model.js";
import { changesCardHtml, requestCardHtml, statusSentence } from "../../web/workbench/wb_access.js";
import { meshPanelHtml, recoveryHtml, reviewPanelHtml } from "../../web/workbench/wb_review.js";

const view = (x = {}) => ({ study: { saved_revision: 1, model_state: "analyst_confirmed" }, runs: [{ run_id: "run-a", revision: 1 }], revisions: [], preview: null, draft: { definition: null, source: "saved" }, native: { dirty: false }, ...x });

test("a server draft counts as unsaved work and is offered for review", () => {
  const dirty = view({ native: { dirty: true } });
  assert.equal(hasUnsaved({ view: dirty }), true);
  assert.equal(draftStatus({ view: dirty }).text, "Unsaved draft");
  assert.equal(stageInfo({ view: dirty }).review.note, "Draft changes to review");
  assert.ok(applyBlockers({ view: dirty }).length > 0, "no review, no save");
});

test("the model review names actors, open items and lost targets, escaped", () => {
  const pv = { kind: "model", base_revision: 1, changes: ["Owner: k <b> 50 → 25"], steps: [{ label: "Add <i>", actor: "assistant" }], unresolved: [{ label: "Width", message: "is <x>", address: "geometry:a" }], open_items: 1, solve_ready: false, blocking: false,
    references: [{ selection: "edge<1>", change: "lost", before: { dim: 1, count: 1, measure: 0.04 }, after: null, used_by: ["Hot"] }], invalidates: [{ revision: 1, run_id: "run-a" }], issues: [], proposal_id: "p", candidate_hash: "h", origin: { owner_corrections: [] } };
  const html = reviewPanelHtml({ view: view({ preview: pv }), blockers: [], issues: [] });
  assert.doesNotMatch(html, /<b> 50|<i>|<x>|edge<1>/);
  assert.match(html, /by assistant/);
  assert.match(html, /save an incomplete revision/);
  assert.match(html, /edge&lt;1&gt;<\/b> no longer found/);
  assert.match(html, /40 mm/);
  assert.match(html, /Saving makes Rev1 historical/);
});

test("a request card is pending until the owner decides and never shows tool names", () => {
  const request = { need: ["mesh", "results"], runs: ["run-a"], reason: "To check <b>." };
  const html = requestCardHtml({ request, view: view(), path: { key: "offline_fixture" }, state: "pending" });
  assert.match(html, /nothing granted/);
  assert.match(html, /Allow once/);
  assert.match(html, /Allow within Rev1/);
  assert.match(html, /Decline/);
  assert.doesNotMatch(html, /generate_mesh|request_access|<b>\./);
  assert.match(requestCardHtml({ request, view: view(), state: "declined" }), /Nothing was shared/);
  assert.match(statusSentence({ chat: {}, view: view() }), /cannot see this study's data/);
  assert.match(statusSentence({ chat: { conv: "c", revision: 1, grants: { model: true, results: [] } }, view: view() }), /may read the model of saved Rev1/);
});

test("a proposal of changes has one main action until it is used", () => {
  const p = { proposal_id: "a", purpose: "Add <part>", changes: ["x"], assumptions: ["k = 50"], issues: [{ severity: "error", message: "open" }] };
  const html = changesCardHtml({ proposal: p, state: "new" });
  assert.match(html, /class="p"[^>]*data-testid="sx-adopt"/);
  assert.match(html, /Keep my draft/);
  assert.doesNotMatch(html, /<part>/);
  assert.doesNotMatch(changesCardHtml({ proposal: p, state: "open" }), /sx-adopt/);
});

test("meshes are labeled by source; unsaved work is never meshed as saved", () => {
  const saved = meshPanelHtml({ view: view(), plan: null, saved: { hold: "" }, preview: {} });
  assert.match(saved, /sx-generate-mesh/);
  assert.doesNotMatch(saved, /sx-draft-mesh/);
  const dirty = meshPanelHtml({ view: view({ native: { dirty: true } }), plan: null, saved: { hold: "" }, preview: {} });
  assert.match(dirty, /sx-draft-mesh/);
  assert.match(dirty, /A run never uses it/);
  assert.doesNotMatch(dirty, /sx-generate-mesh/);
  assert.match(recoveryHtml({ saved_at: 1.7e9, base_revision: 2, steps: ["a", "b"], readable: true }), /2 step\(s\) on Rev2.*Continue this work.*Discard it/s);
});
