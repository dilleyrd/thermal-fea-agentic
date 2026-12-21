// 3A.1 study editor integrity helpers (pure; no DOM). Run: node --test tests/spec02/test_workbench_3a1.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyBlockers,
  createDraftTracker,
  createReplyGuard,
  edgeTemperatureStyles,
  shortCondition,
  truncate,
} from "../../web/workbench/study_model.js";

test("C1: a reply for 100 mm released inside the debounce after an edit to 120 mm is ignored", () => {
  // before 3A.1 (kept for comparison): the guard only advanced when a request was sent
  const old = createReplyGuard();
  const oldTicket = old.next("h|lease"); // preview for 100 mm in flight
  // owner edits to 120 mm; the debounced preview has not been sent yet
  assert.equal(old.current(oldTicket, "h|lease"), true, "old guard accepted the stale reply");
  // 3A.1: the edit itself advances the generation
  const d = createDraftTracker();
  const t100 = d.ticket("h|lease");
  d.edit(); // 120 mm typed
  assert.equal(d.accept(t100, "h|lease"), false);
  const t120 = d.ticket("h|lease");
  assert.ok(t120.seq > t100.seq, "draft_seq rises so the server refuses the older request");
  assert.equal(d.accept(t120, "h|lease"), true);
});

test("C1: swapped completion order and context changes suppress older successes and errors", () => {
  const d = createDraftTracker();
  const first = d.ticket("h|a");
  const second = d.ticket("h|a"); // a newer request before the first returned
  assert.equal(d.accept(first, "h|a"), false); // late older reply (success or error)
  assert.equal(d.accept(second, "h|a"), true);
  const pending = d.ticket("h|a");
  d.edit(); // discard, close, reopen, takeover or adoption all advance the generation
  assert.equal(d.accept(pending, "h|a"), false);
  const other = d.ticket("h|a");
  assert.equal(d.accept(other, "h2|b"), false); // another study or lease
});

test("C1: Apply is unavailable while dirty, pending, invalid, superseded or reconciling", () => {
  const pv = { proposal_id: "prop-1", blocking: false };
  const view = { study: { needs_reconcile: null }, preview: pv };
  assert.deepEqual(applyBlockers({ view, dirty: false, stale: false, busy: false, applying: false }), []);
  for (const flags of [{ dirty: true }, { stale: true }, { busy: true }, { applying: true }]) {
    assert.ok(applyBlockers({ view, dirty: false, stale: false, busy: false, applying: false, ...flags }).length > 0, JSON.stringify(flags));
  }
  assert.ok(applyBlockers({ view: { ...view, preview: { ...pv, blocking: true } } }).length > 0);
  assert.ok(applyBlockers({ view: { ...view, preview: null } }).length > 0);
  assert.ok(applyBlockers({ view: { ...view, study: { needs_reconcile: { operation_id: "x" } } } }).length > 0);
  assert.deepEqual(applyBlockers({ view: null }), ["No study is open."]);
});

test("C6: edge order uses the validated kelvin values (100 °C is hotter than 300 K)", () => {
  // before 3A.1 the raw entries were compared: 100 < 300 painted the left edge cold
  const raw = [100, 300];
  assert.equal(Math.max(...raw) === 300, true);
  const edges = [
    { edge: "left", kind: "fixed_temperature", temperature_K: 373.15 },
    { edge: "right", kind: "fixed_temperature", temperature_K: 300 },
    { edge: "bottom", kind: "adiabatic" }, { edge: "top", kind: "adiabatic", temperature_K: null },
  ];
  assert.deepEqual(edgeTemperatureStyles(edges), { left: "hot", right: "cold", bottom: "ins", top: "ins" });
  const reversed = edges.map((e) => (e.edge === "left" ? { ...e, temperature_K: 273.15 } : e.edge === "right" ? { ...e, temperature_K: 300 } : e));
  assert.equal(edgeTemperatureStyles(reversed).left, "cold");
  assert.equal(edgeTemperatureStyles(reversed).right, "hot");
  // 0 °C and 273.15 K are equal: one neutral style for both
  const equal = edges.map((e) => (e.kind === "fixed_temperature" ? { ...e, temperature_K: 273.15 } : e));
  assert.deepEqual([edgeTemperatureStyles(equal).left, edgeTemperatureStyles(equal).right], ["equal", "equal"]);
  // a missing value is unresolved, never painted as a current assignment
  const missing = edges.map((e) => (e.edge === "left" ? { ...e, temperature_K: null } : e));
  assert.equal(edgeTemperatureStyles(missing).left, "unresolved");
});

test("C6: long labels truncate with an ellipsis; conditions stay compact", () => {
  assert.equal(truncate("Plate material", 40), "Plate material");
  const long = truncate("A very long material label that would cross the plate", 20);
  assert.equal(long.length, 20);
  assert.ok(long.endsWith("…"));
  assert.equal(shortCondition({ kind: "fixed_temperature", temperature: { value: 100, unit: "degC" } }), "100 °C");
  assert.equal(shortCondition({ kind: "fixed_temperature" }), "T missing");
  assert.equal(shortCondition({ kind: "adiabatic" }), "Insulated");
  assert.equal(shortCondition(null), "not set");
});
