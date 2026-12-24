// 3F: the study plan, the context preview and the decision history as pure HTML.
import assert from "node:assert/strict";
import test from "node:test";
import { contextHtml, noPlan, planHtml, readingOf } from "../../web/workbench/wb_plan.js";
import { detailHtml, historyPanelHtml, noHistory, originalHtml } from "../../web/workbench/wb_history.js";
import { grantHtml, operationCard } from "../../web/workbench/study_views.js";
import { needLines, statusSentence } from "../../web/workbench/wb_access.js";

const labels = { question: "Engineering question", quantity: "Quantity of interest", criterion: "Decision criterion", assumptions: "Assumptions", next_step: "Next step", decision: "Decision needed", discrepancy: "Difference" };
const field = (key, text, more = {}) => ({ key, label: labels[key], text, by: "engineer", revision: 0, time: 1, note: null, source: null, edited_from: null, ...more });
const plan = (more = {}) => ({ fields: [], labels, problem: null, empty: true, suggestion: null, observations: [], changes: 0, ...more });
const EVIL = '<img src=x onerror="1">';

test("an empty plan invites one; a written one keeps author and revision", () => {
  assert.match(planHtml({ plan: plan(), ui: noPlan(), revision: 0 }), /Write what you want to find out/);
  const html = planHtml({ plan: plan({ empty: false, fields: [field("question", EVIL), field("next_step", "Refine", { by: "assistant", revision: 2, source: { question_id: "q1" }, note: "Written at Rev2. Check it again: the model changed: A." })] }), ui: noPlan(), revision: 3 });
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /engineer · Rev0/);
  assert.match(html, /suggested by the assistant · Rev2/);
  assert.match(html, /data-ref="q1"/);
  assert.match(html, /Written at Rev2\. Check it again\./);
  assert.equal(html.match(/The model changed: A\./g).length, 1);
});

test("a suggestion is attributed, partly usable and says what it does not do", () => {
  const s = { suggestion_id: "s", fields: { next_step: "Halve", decision: "Enough?" }, keep: { loads: ["Hot side"] }, revision: 1, source: {}, late: true };
  const html = planHtml({ plan: plan({ suggestion: s }), ui: { ...noPlan(), skip: ["decision"] }, revision: 2 });
  assert.match(html, /The assistant suggests/);
  assert.match(html, /data-sx-plan-use="next_step"[^>]*checked/);
  assert.doesNotMatch(html, /data-sx-plan-use="decision"[^>]*checked/);
  assert.match(html, /written at Rev1, before the latest save/);
  assert.match(html, /gives no permission/);
});

test("the editor keeps what is typed and cannot be used read-only", () => {
  assert.match(planHtml({ plan: plan(), ui: { ...noPlan(), edit: { question: "half a sent" } }, revision: 1 }), /half a sent<\/textarea>/);
  assert.match(planHtml({ plan: plan(), ui: noPlan(), revision: 1, readOnly: true }), /sx-plan-edit-btn"\s+disabled/);
});

test("the context preview names order, plan text and what stays with its reason", () => {
  const c = { revision: 2, header: "H", grants: null, runs: [{ revision: 1, role: "baseline" }, { revision: 2, role: "comparison" }], powers: ["read"], not_sent: ["paths"], note: "N",
    plan: { text: "- Engineering question: x", included: [], withheld: [{ item: "a", label: "Next step", text: EVIL, reason: "Not shared." }, { item: "b", label: "Kept reading", text: "Rev1: 5 W", reason: "Not shared." }] } };
  const html = contextHtml(c, { active: false });
  assert.match(html, /Nothing is shared yet/);
  assert.match(html, /Rev1 \(baseline\) → Rev2 \(comparison\)/);
  assert.equal(html.match(/Not shared\./g).length, 1);
  assert.match(html, /Reading Rev1: 5 W/);
  assert.match(contextHtml({ ...c, runs: [], plan: { text: null } }, { active: true }), /Nothing of the plan is sent/);
  assert.equal(readingOf([{ revision: 1 }, { revision: 2 }]), "Rev1 → Rev2");
});

test("sharing the plan is its own choice, offered at Rev0 only when there is one", () => {
  const view = { study: { saved_revision: 0 }, runs: [], plan: plan() };
  const want = { plan: false, model: false, mesh: false, prepare: false, runs: [] };
  const base = { view, want, picks: {}, chat: {}, clean: true, busy: false };
  assert.equal(grantHtml(base), "");
  const html = grantHtml({ ...base, view: { ...view, plan: plan({ empty: false }) } });
  assert.match(html, /sx-grant-plan/);
  assert.doesNotMatch(html, /sx-grant-model|checked/);
  assert.match(statusSentence({ chat: { conv: "c", revision: 2, grants: { plan: true, results: [] } }, view: {} }), /read the study plan of saved Rev2/);
  assert.match(needLines(["plan"], [], { study: { saved_revision: 1 } })[0], /study plan/);
  assert.match(operationCard({ tool: "compare_results", outcome: "completed", result: { baseline: { revision: 1 }, comparison: { revision: 2 } } }), /Rev1 \(baseline\) and Rev2 \(comparison\)/);
});

const event = (id, more = {}) => ({ id, time: 1, role: "engineer", who: "Engineer", kind: "save", title: `Entry ${id}`, revision: 1, runs: [], objects: [], refs: {}, state: null, from: [], to: [], routine: false, ...more });
const view = { runs: [{ run_id: "run-1", revision: 1 }], revisions: [{ revision: 1 }] };

test("the history hides routine steps, never a refusal, and says how many", () => {
  const rows = [event("a", { to: ["b"] }), event("b", { routine: true }), event("c", { state: "refused", title: EVIL, from: ["a"] })];
  const h = { ...noHistory(), events: rows, all: rows, labels: {} };
  const html = historyPanelHtml(h, view);
  assert.match(html, /1 hidden/);
  assert.doesNotMatch(html, /Entry b/);
  assert.match(html, /refused/);
  assert.doesNotMatch(html, /<img/);
  assert.match(historyPanelHtml({ ...h, every: true }, view), /Entry b/);
  const open = historyPanelHtml({ ...h, open: { c: { ...rows[2], details: { values: [{ object: "Rim", field: "x", value: EVIL, label: "assistant_proposed", note: null }] } } }, labels: { assistant_proposed: "assistant proposed" } }, view);
  assert.match(open, /assistant proposed/);
  assert.match(open, /Comes from:/);
  assert.doesNotMatch(open, /<img/);
  assert.match(historyPanelHtml({ ...h, hasLog: false }, view), /not available/);
});

test("an original text says how faithful it is", () => {
  assert.match(originalHtml({ form: "exact", text: "{", redacted: false, truncated: false }), /Exactly as received/);
  assert.match(originalHtml({ form: "reserialized", text: "{}", redacted: true, truncated: true }), /spacing may differ.*credential was removed.*Shortened/);
  assert.match(originalHtml({ form: "missing", text: null }), /had none/);
  assert.match(detailHtml({ details: { conversions: [{ what: "size", given: { value: 1, unit: "mm" }, si: 0.001 }] } }), /1 mm.*0\.001/s);
  assert.match(detailHtml({ details: {} }), /No further details/);
});
