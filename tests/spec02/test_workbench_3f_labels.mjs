// 3F: revision wording in the browser, with the same cases as revision_label.py.
// Run: node tests/spec02/test_workbench_3f_labels.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { REV0_NOTE, revChange, revName } from "../../web/workbench/rev.js";
import { revisionLine, solutionStatus } from "../../web/workbench/study_model.js";

const cases = JSON.parse(readFileSync(new URL("../data/revision_labels.json", import.meta.url), "utf8"));
const view = (rev, model_state, more = {}) => ({ study: { saved_revision: rev, model_state }, runs: [], revisions: [], draft: { source: "saved" }, ...more });

test("the shared cases", () => {
  for (const [n, text] of cases.labels) assert.equal(revName(n), text, String(n));
  for (const [a, b, text] of cases.changes) assert.equal(revChange(a, b), text);
  assert.equal(REV0_NOTE, "Rev0 is the study before its first saved model.");
});

test("one line says what is saved, what is a draft and what is solved", () => {
  const draft = { native: { dirty: true } };
  assert.equal(revisionLine(view(0, "blank")), "Rev0 · Blank study");
  assert.equal(revisionLine(view(0, "blank", draft)), "Rev0 · Unsaved draft");
  assert.equal(revisionLine(view(1, "unsolved")), "Rev1 · Saved · Unsolved");
  assert.equal(revisionLine(view(1, "solved")), "Rev1 · Solved");
  assert.equal(revisionLine(view(1, "solved", draft)), "Unsaved draft based on Rev1 · Saved Rev1 remains solved");
  assert.equal(revisionLine(view(1, "unsolved", draft)), "Unsaved draft based on Rev1 · Saved Rev1 is unsolved");
  assert.match(revisionLine(view(2, "evidence_invalid")), /^Rev2 · Saved · Not solved: its results failed verification$/);
  assert.equal(revisionLine(view(2, "unsolved", { jobs: { active: true, job: { revision: 2, phase: "active" } } })), "Rev2 · Saved · Running");
  assert.equal(solutionStatus(view(0, "blank")).text, "No solution");
});
