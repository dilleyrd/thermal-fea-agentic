// 3A.2 five-stage Workbench: pure rules and HTML builders (no DOM, no timers).
// Run: node --test tests/spec02/test_workbench_3a2.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  autoPreviewDecision, blankDefinition, cleanBlank, createApplyTracker, createDraftTracker, definitionForServer, draftStatus,
  formatMeasure, hasUnsaved, listSolutionText, plateSummary, proposalDifferences, solutionStatus, stageInfo, studyAccess,
} from "../../web/workbench/study_model.js";
import { compareTable, evaluateHtml, reviewHtml, solveHtml, sourceText, studiesHtml, timelineHtml } from "../../web/workbench/study_views.js";

const q = (value, unit = "mm") => ({ value, unit });
const PLATE = { width: q(100), height: q(40), depth: q(10), material: { name: "Steel <b>", k: q(50, "W/(m K)") },
  edges: [{ edge: "left", kind: "fixed_temperature", temperature: q(400, "K") }, { edge: "right", kind: "fixed_temperature", temperature: q(300, "K") },
    { edge: "bottom", kind: "adiabatic" }, { edge: "top", kind: "adiabatic" }], mesh_size: q(5) };
const view = (rev = 0, x = {}) => ({ preview: null, runs: [], revisions: [], draft: { definition: null, source: rev ? "saved" : "blank" }, ...x, study: { saved_revision: rev, model_state: rev ? "analyst_confirmed" : "blank", title: "T", ...x.study } });

test("automatic preview: only one answered proposal, reserved in a clean blank r0 and still fresh", () => {
  const d = createDraftTracker();
  assert.equal(cleanBlank({ view: view(0), dirty: false, busy: false }), true);
  assert.equal(cleanBlank({ view: view(1), dirty: false, busy: false }), false);
  assert.equal(cleanBlank({ view: view(0), dirty: true }), false);
  assert.equal(cleanBlank({ view: view(0, { draft: { definition: {}, source: "direct" } }) }), false);
  const ticket = d.ticket("h|l");
  const base = { ticket, status: "answer_ready", proposals: [{ proposal_id: "a" }] };
  assert.equal(autoPreviewDecision({ ...base, fresh: d.accept(ticket, "h|l") }).auto, true);
  d.edit(); // the owner typed while the assistant was replying
  const late = autoPreviewDecision({ ...base, fresh: d.accept(ticket, "h|l") });
  assert.equal(late.auto, false);
  assert.match(late.reason, /Your draft was kept/);
  assert.ok(d.ticket("h|l").seq > ticket.seq, "a later owner action always outranks the reserved sequence");
  assert.match(autoPreviewDecision({ ...base, fresh: true, proposals: [{}, {}] }).reason, /more than one/);
  assert.match(autoPreviewDecision({ ...base, fresh: true, status: "clarification_needed" }).reason, /asked a question/);
  assert.match(autoPreviewDecision({ ...base, fresh: true, ticket: null }).reason, /nothing was replaced/);
  assert.deepEqual(autoPreviewDecision({ ...base, fresh: true, proposals: [] }), { auto: false, reason: null });
});

test("resume: the sequence continues above the server's and an unresolved save stays identical", () => {
  const d = createDraftTracker();
  d.floor(9); d.floor(3);
  assert.equal(d.ticket("x").seq, 10);
  const a = createApplyTracker(() => "id");
  a.begin({ proposalId: "p", definition: PLATE, body: { lease: "l" }, gen: 1, seq: 4 });
  a.lost();
  const b = createApplyTracker(() => "other");
  b.restore(JSON.parse(JSON.stringify(a.pending)));
  assert.equal(b.uncertain, true);
  assert.deepEqual(b.retryBody(), a.retryBody());
});

test("saved revision, draft and solution are separate facts; incomplete drafts count as unsaved", () => {
  assert.equal(hasUnsaved({ view: view(0) }), false);
  const partial = view(0, { draft: { definition: { width: q(90) }, source: "direct" } });
  assert.equal(hasUnsaved({ view: partial }), true);
  assert.equal(draftStatus({ view: partial }).text, "Unsaved draft");
  const solved = view(2, { study: { model_state: "solved" }, preview: { blocking: false } });
  assert.equal(solutionStatus(solved).text, "r2 solved");
  assert.equal(draftStatus({ view: solved }).text, "Unsaved · ready for review");
  assert.equal(solutionStatus(view(3)).text, "r3 unsolved");
  assert.match(solutionStatus(view(3, { study: { model_state: "evidence_invalid" } })).text, /failed verification/);
});

test("stages give readiness or a reason, and never an authority", () => {
  const blank = stageInfo({ view: view(0) });
  assert.match(blank.solve.note, /Save a revision first/);
  assert.equal(blank.evaluate.ready, undefined);
  const r3 = stageInfo({ view: view(3, { runs: [{ solution_available: true }, { solution_available: true }, { solution_available: false }] }) });
  assert.equal(r3.evaluate.note, "2 verified runs");
  assert.match(r3.solve.note, /r3 unsolved/);
  assert.match(stageInfo({ view: null, handoff: { external_solve: { revision: 1 } } }).solve.note, /r1: run the command/);
  assert.equal(stageInfo({ view: view(0, { preview: {} }), uncertain: true }).review.note, "Check save status");
});

test("Studies: contextual actions, no solved claim from metadata, escaped and disambiguated titles", () => {
  assert.equal(studyAccess({ access: "current_tab" }).act, "return");
  assert.equal(studyAccess({ access: "other_process" }).act, "refresh");
  assert.equal(listSolutionText({ solution: "check_on_open" }), "Check on open");
  const s = (k, access) => ({ study_key: k, title: "A <i>", saved_revision: 1, solution: "unsolved", access, runs: 2, time: 1.7e9, time_basis: "last saved" });
  const html = studiesHtml({ studies: [s("study-1", "available"), s("study-2", "other_process")], sources: [{ href: "/?sample=wall", label: "Wall example" }], folder: "x" });
  assert.doesNotMatch(html, /<i>/);
  assert.match(html, /<small><span class="sx-mono">study-1/); // duplicate titles show their keys
  assert.match(html, /View Wall example · read-only/);
  assert.doesNotMatch(html.split("study-2")[1], /Transfer/);
});

test("review: one surface, unit-aware changes, actor and correction named, escaped values", () => {
  const pv = { base_revision: 1, definition: { ...PLATE, material: { ...PLATE.material, k: q(25, "W/(m K)") } }, blocking: false, issues: [],
    definition_changes: [{ field: "material.k", label: "Conductivity", old: q(50, "W/(m K)"), new: q(25, "W/(m K)") }],
    invalidates: [{ run_id: "run-1", revision: 1 }], origin: {}, origins: {}, changes: [], assumptions: [] };
  const html = reviewHtml({ view: view(1, { preview: pv }), blockers: [], issues: [] });
  assert.match(html, /50 W\/\(m·K\)<\/td><td>→<\/td><td><b>25 W\/\(m·K\)/);
  assert.match(html, /Saving makes r1 historical/);
  assert.match(html, /Steel &lt;b&gt;/);
  assert.match(sourceText({ origin: { proposal_id: "a", adoption: "automatic", built_by: "owner" }, origins: { width: { source: "owner_correction", assistant_value: q(100) } } }),
    /Proposed by the assistant, then updated by you\. You changed width \(proposed 100 mm\)/);
  assert.match(sourceText({ origin: { proposal_id: "a", adoption: "automatic", built_by: "application" } }), /previewed automatically by ThermalFEA/);
  assert.deepEqual(plateSummary(PLATE)[0], "100 × 40 mm · Depth 10 mm");
  assert.match(plateSummary(PLATE)[2], /Left 400 K · Right 300 K · Bottom and top insulated/);
  const mine = definitionForServer({ ...blankDefinition(), width: q(120) });
  assert.deepEqual(proposalDifferences(mine, PLATE).find((r) => r.key === "width"), { key: "width", label: "Width", draft: "120 mm", proposal: "100 mm" });
});

test("solve text needs a saved revision and says when unsaved work blocks it", () => {
  const x = { eligible: true, revision: 1, command: "py solve --key 'study-1'", needs_root: true, root_variable: "ROOT" };
  const html = solveHtml({ view: view(1, { external_solve: x, saved: { definition: PLATE } }), unsaved: true });
  assert.match(html, /Save or discard it first/);
  assert.match(html, /&#39;study-1&#39;/);
  assert.match(solveHtml({ view: view(0, { external_solve: { eligible: false, reason: "Save a revision first." } }) }), /Save a revision first/);
});

test("comparison: rounding is display only, withheld differences say why, unusable runs show no number", () => {
  const w = { unit: "W", group: "measured" };
  assert.equal(formatMeasure(-9.99999999, w, { signed: true }), "−10.000 W");
  assert.equal(formatMeasure(20.0000004, w), "+20.000 W");
  assert.equal(formatMeasure(-1e-13, { unit: "K", group: "measured" }, { signed: true }), "0.000 K");
  assert.equal(formatMeasure(0.1, { unit: "m", group: "input" }), "100 mm");
  assert.equal(formatMeasure(null, w), "—");
  const run = (r, eligible, extra = {}) => ({ run_id: `run-${r}`, revision: r, binding: "historical", lifecycle: "complete", current: false, eligible, reasons: eligible ? [] : ["damaged"], ...extra });
  const results = { saved_revision: 3, runs: [run(1, true), run(2, false)], baseline: null, comparison: null, attribution: null,
    rows: [{ id: "T_center", label: "T", group: "measured", unit: "K", baseline: 350, comparison: 350, delta: null, withheld: "a different point" }] };
  assert.match(compareTable({ results }), /not compared<small>a different point/);
  const html = evaluateHtml({ results, picks: { baseline: "", comparison: "run-1" } });
  assert.match(html, /recorded complete<small class="sx-issue">damaged/);
  assert.match(html, /value="run-2" disabled/);
  const picked = evaluateHtml({ results: { ...results, comparison: run(2, false) }, picks: { baseline: "", comparison: "run-2" } });
  assert.match(picked, /No other run was used in its place/);
});

test("the durable timeline separates application, owner and solver", () => {
  const html = timelineHtml([{ event: "review_built", actor: "application (automatic)", source: "assistant proposal", assistant_proposal: "aprop-1" },
    { event: "approved", actor: "owner", source: "channel workbench", revision: 1 }, { event: "run_authorized", actor: "owner", source: "channel cli", revision: 1 }, { event: "job_complete", actor: "local solver", source: "native worker" }]);
  assert.match(html, /Plate previewed<\/b> · application \(automatic\)/);
  assert.match(html, /Solve authorized<\/b> · r1 · owner <small>channel cli/);
});
