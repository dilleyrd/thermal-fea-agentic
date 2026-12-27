// 3G: the table of the design cases, the limits on the plan card and the values in Review.
import assert from "node:assert/strict";
import test from "node:test";
import { SECTIONS, caseCell, casesTable, defaultState, inputColumn } from "../../web/workbench/wb_eval.js";
import { noPlan, planHtml } from "../../web/workbench/wb_plan.js";
import { modelReviewHtml } from "../../web/workbench/wb_review.js";

const part = (id, name, value, margin, status, more = {}) => ({
  peak: { part_id: id, name, max: { value, unit: "°C" } },
  verdict: { part_id: id, part: name, margin_K: margin, status, state: status, ...more } });
const row = (id, name, parts, more = {}) => ({
  id, name, run_id: `run-${id}`, revision: 1, current: false, reference: null, mesh_check: false,
  peaks: parts.map((p) => p.peak), verdict: { parts: parts.map((p) => p.verdict) },
  inputs: [{ name: "Coolant", text: "h = 500 W/(m^2 K)" }], limiting: { part: "A", margin_K: 1 }, ...more });
const text = (html) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

test("a cell states peak, signed margin and verdict in words and with a mark", () => {
  const cell = (margin, status, more) => caseCell(row("a", "Case", [part("p", "A", 90.876, margin, status, more)]), "p");
  assert.deepEqual(cell(-5.876, "failed"), { value: "90.88 °C", note: "✕ −5.88 K, over", state: "bad" });
  assert.deepEqual(cell(4.647, "passed"), { value: "90.88 °C", note: "✓ +4.65 K, within", state: "ok" });
  assert.equal(cell(0, "passed").note, "✓ 0.00 K, within");
});

test("a tiny violation is never shown as a margin of zero", () => {
  const at = (m, s) => caseCell(row("a", "Case", [part("p", "A", 85, m, s)]), "p").note;
  assert.match(at(-3e-7, "failed"), /✕ −3\.0e-7 K, over/);
  assert.match(at(3e-7, "passed"), /✓ \+3\.0e-7 K, within/);
});

test("a missing part or value is named and never colored as a pass", () => {
  const r = row("a", "Case", [part("p", "A", 80, 5, "passed")]);
  assert.deepEqual(caseCell(r, "gone"), { value: "not available", note: "this run has no such part", state: "open" });
  const lost = row("b", "Case", [part("p", "A", 80, null, "unavailable", { state: "not available", reason: "no nodes" })]);
  assert.equal(caseCell(lost, "p").state, "open");
  assert.match(caseCell(lost, "p").note, /no nodes/);
});

test("a shared unit moves to the heading only when every cell has it", () => {
  assert.deepEqual(inputColumn("Coolant", ["h = 500 W/(m²·K)", "h = 650 W/(m²·K)"]), { head: ["Coolant", "h [W/(m²·K)]"], cells: ["500", "650"] });
  assert.deepEqual(inputColumn("Coolant", ["h = 500 W/(m²·K)", "suppressed"]), { head: ["Coolant", ""], cells: ["h = 500 W/(m²·K)", "suppressed"] });
  assert.deepEqual(inputColumn("Coolant", ["", "h = 1 W"]).cells, ["—", "h = 1 W"]);
});

test("the table keeps mesh checks out, marks the shown run and escapes names", () => {
  const cases = [
    row("a", "<b>Nominal</b>", [part("p", "A", 80, 5, "passed")]),
    row("b", "Worse", [part("p", "A", 90, -5, "failed")], { reference: { name: "<i>x</i>" }, inputs: [{ name: "Coolant", text: "h = 400 W/(m^2 K)" }] }),
    row("c", "Finer", [part("p", "A", 91, -6, "failed")], { mesh_check: true }),
    { id: "d", name: "Lost", run_id: "run-d", revision: 2, reference: null, mesh_check: false, reason: "The run has no verified results." }];
  const html = casesTable({ cases, varying: ["Coolant"] }, [{ part_id: "p", name: "A" }], "run-b");
  assert.equal((html.match(/<tr/g) || []).length, 4);
  assert.ok(!html.includes("<b>Nominal") && !html.includes("<i>x") && !html.includes("Finer"));
  assert.match(html, /aria-pressed="true"[^>]*>▸ Worse/);
  assert.match(text(html), /Coolant h \[W\/\(m² K\)\]/);
  assert.match(text(html), /Lost Rev2 Not usable: The run has no verified results\./);
  assert.ok(!/%/.test(text(html)));
});

test("Evaluate has one Cases section and starts without a limit", () => {
  assert.equal(SECTIONS.filter(([k]) => k === "cases").length, 1);
  assert.deepEqual(defaultState().cases, { unit: "", basis: "", name: "", reference: "" });
});

test("the plan card names limits and cases, also without an objective", () => {
  const plan = { fields: [], labels: { question: "Engineering question" }, observations: [], suggestion: null, empty: false, limits: { version: 2, items: [{}] }, limit_texts: ["A: peak temperature ≤ 85 °C"], cases: [{ name: "Nominal", revision: 1 }] };
  const html = planHtml({ plan, ui: noPlan(), revision: 1 });
  assert.match(text(html), /Limits, version 2: A: peak temperature ≤ 85 °C\. Design cases: Nominal \(Rev1\)\./);
  assert.match(text(html), /No objective is recorded/);
});

test("Review shows the values of an added load beside its name", () => {
  const preview = { base_revision: 0, changes: ["Added load Power A", "Added selection X"], added: { "Added load Power A": "Heat Power · P 18 W → <Power>" } };
  const html = modelReviewHtml({ view: { preview }, updating: false, blockers: [] });
  assert.match(html, /<li>Added load Power A: Heat Power · P 18 W → &lt;Power&gt;<\/li><li>Added selection X<\/li>/);
});
