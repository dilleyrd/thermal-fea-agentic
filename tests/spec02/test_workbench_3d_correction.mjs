// 3D correction: the review names what a changed selection selects (pure markup, no DOM).
// Run: node tests/spec02/test_workbench_3d_correction.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { modelReviewHtml } from "../../web/workbench/wb_review.js";

const said = (rule, more = {}) => ({ defined_by: "Combination of geometric rules", rule, complete: true, tolerance: null, ...more });
const review = (selections) => modelReviewHtml({ view: { preview: { base_revision: 1, changes: [], selections } }, blockers: [], updating: false });
const row = (name, before, after, matches = "1 boundary") => ({ selection: name, address: `selection:${name}`, before, after, matches });

test("a redefined rule shows the old sentence, the new one and its matches", () => {
  const html = review([row("Bottom", said("[Boundary of part A]"), said("[Boundary of part B]", { tolerance: { text: "0.1 mm" } }))]);
  assert.match(html, /was Combination of geometric rules · \[Boundary of part A\]/);
  assert.match(html, /\[Boundary of part B\] · matching tolerance 0\.1 mm/);
  assert.match(html, /Matches 1 boundary/);
  assert.match(html, /data-address="selection:Bottom"/);
  assert.doesNotMatch(html, /partial/);
});

test("a partial sentence says so, an equal one does not pretend a change", () => {
  const html = review([row("New", null, said("[X]", { complete: false })), row("Same", said("[Y]"), said("[Y]"))]);
  assert.match(html, /This sentence is partial/);
  assert.match(html, /The rule reads the same/);
  assert.equal(html.split("was Combination").length, 1);
});

test("names are escaped and a review without selections has no such section", () => {
  assert.doesNotMatch(review([row("<b>x", null, said("<i>"))]), /<b>x|<i>/);
  assert.doesNotMatch(review([]), /sx-review-selections/);
  assert.doesNotMatch(review(undefined), /sx-review-selections/);
});
