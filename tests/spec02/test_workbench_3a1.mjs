// 3A.1 study editor integrity helpers (pure; no DOM). Run: node --test tests/spec02/test_workbench_3a1.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyBlockers,
  createDraftTracker,
  createReplyGuard,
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
