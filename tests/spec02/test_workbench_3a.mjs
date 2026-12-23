// 3A study editor helpers (pure; no DOM). Run: node --test tests/spec02/test_workbench_3a.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  createReplyGuard,
  edgeConditionText,
  isLeaseConflict,
  modelStateLabel,
} from "../../web/workbench/study_model.js";

test("states and conditions have plain labels", () => {
  assert.equal(modelStateLabel("analyst_confirmed"), "Analyst-confirmed, unsolved");
  assert.equal(edgeConditionText({ kind: "adiabatic" }), "Insulated");
  assert.equal(edgeConditionText({ kind: "fixed_temperature", temperature: { value: 400, unit: "K" } }), "400 K");
});

test("late replies for an older edit or another study are ignored", () => {
  const g = createReplyGuard();
  const a = g.next("h1|L1");
  const b = g.next("h1|L1");
  assert.equal(g.current(a, "h1|L1"), false);
  assert.equal(g.current(b, "h1|L1"), true);
  assert.equal(g.current(b, "h2|L2"), false);
});

test("a superseded lease is recognized", () => {
  assert.equal(isLeaseConflict({ status: 409, data: { error_code: "lease_superseded" } }), true);
  assert.equal(isLeaseConflict({ status: 409, data: { error_code: "proposal_superseded" } }), false);
});
