// 3A.1 corrective pass (C1/C3, C4): deterministic promise/barrier tests of the editor's
// ordering, interlock and history helpers (pure; no DOM, no timers).
// Run: node --test tests/spec02/test_workbench_3a1_corrections.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyBlockers,
  createApplyTracker,
  createDraftTracker,
  runStatusLabel,
  unlistedRuns,
} from "../../web/workbench/study_model.js";

/** A promise the test releases explicitly (a held server reply). */
function barrier() {
  let release;
  const p = new Promise((ok) => { release = ok; });
  return { p, release };
}

/**
 * A miniature editor using the same rules as study.js: every view-changing reply takes a
 * ticket; draft operations need accept(), study switches need latest().
 */
function editor() {
  const drafts = createDraftTracker();
  const st = { ctx: "A|lease-a", width: 100, shown: "A", chat: { items: [] }, applied: [] };
  return {
    drafts, st,
    edit(w) { drafts.edit(); st.width = w; },
    async adopt(reply) {
      drafts.edit();
      const t = drafts.ticket(st.ctx);
      const res = await reply;
      if (drafts.accept(t, st.ctx)) st.width = res.width;
    },
    async discard(reply) {
      drafts.edit();
      const t = drafts.ticket(st.ctx);
      const res = await reply;
      if (drafts.accept(t, st.ctx)) st.shown = res.study;
    },
    async reopen(reply) {
      drafts.edit();
      const t = drafts.ticket("study");
      const res = await reply;
      if (drafts.latest(t)) { st.ctx = `${res.study}|lease`; st.shown = res.study; }
    },
    async ask(reply) {
      const chat = st.chat;
      const res = await reply;
      if (st.chat === chat) chat.items.push(res);
    },
    fresh() { st.chat = { items: [] }; },
  };
}

test("C1: a held adoption reply (100 mm) never replaces a later edit to 120 mm", async () => {
  const e = editor();
  const b = barrier();
  const pending = e.adopt(b.p);
  e.edit(120); // owner edits after the adoption was requested
  b.release({ width: 100 });
  await pending;
  assert.equal(e.st.width, 120);
  // error replies are dropped the same way (nothing is applied from a stale reply)
  const b2 = barrier();
  const p2 = e.adopt(b2.p);
  e.edit(130);
  b2.release({ width: undefined, error: "proposal_stale" });
  await p2;
  assert.equal(e.st.width, 130);
});

test("C1: a held Discard reply for study A never replaces study B opened meanwhile", async () => {
  const e = editor();
  const held = barrier();
  const pending = e.discard(held.p);
  const openB = barrier();
  const switching = e.reopen(openB.p);
  openB.release({ study: "B" });
  await switching;
  held.release({ study: "A" });
  await pending;
  assert.equal(e.st.shown, "B");
  // reverse completion order: A's reply first, then B's; B still wins
  const e2 = editor();
  const h2 = barrier();
  const d2 = e2.discard(h2.p);
  const o2 = barrier();
  const s2 = e2.reopen(o2.p);
  h2.release({ study: "A" });
  await d2;
  o2.release({ study: "B" });
  await s2;
  assert.equal(e2.st.shown, "B");
});

test("C1: an old assistant reply or error never enters a fresh conversation", async () => {
  for (const reply of [{ role: "assistant", text: "late" }, { role: "error", text: "late failure" }]) {
    const e = editor();
    const held = barrier();
    const pending = e.ask(held.p);
    e.fresh();
    held.release(reply);
    await pending;
    assert.deepEqual(e.st.chat.items, []);
  }
  const e = editor();
  const held = barrier();
  const pending = e.ask(held.p);
  held.release({ role: "assistant", text: "on time" });
  await pending;
  assert.equal(e.st.chat.items.length, 1); // an ordinary reply still lands
});

test("C3: a lost save locks Apply; the status check re-sends the exact original request", () => {
  let n = 0;
  const a = createApplyTracker(() => `id${++n}`);
  const body = { study_handle: "h", lease: "l", expected_revision: 0, candidate_hash: "c" };
  const def100 = { width: { value: 100, unit: "mm" } };
  const p = a.begin({ proposalId: "prop-1", definition: def100, body, gen: 3, seq: 7 });
  assert.equal(p.body.operation_id, "op-id1");
  assert.equal(p.body.draft_seq, 7);
  a.lost();
  assert.equal(a.uncertain, true);
  // a new Apply is refused while the outcome is unknown (no second operation, no rebase)
  assert.equal(a.begin({ proposalId: "prop-2", definition: { width: { value: 120, unit: "mm" } }, body, gen: 4, seq: 8 }), null);
  const retry = a.retryBody();
  assert.deepEqual(retry, p.body); // same operation ID, review, definition and sequence
  assert.deepEqual(retry.definition, def100);
  assert.ok(applyBlockers({ view: { preview: { proposal_id: "prop-1" } }, uncertain: true })
    .some((x) => /unknown/.test(x)));
  const settled = a.settle();
  assert.equal(settled.opId, "op-id1");
  assert.equal(a.uncertain, false);
  assert.equal(a.retryBody(), null);
  // edits made while the save was in flight (gen advanced) are detected for a fresh review
  assert.notEqual(settled.gen, 4);
});

test("C3: a pending operation is a visible Apply blocker", () => {
  const out = applyBlockers({ view: { preview: { proposal_id: "p" } }, op: "Loading the assistant proposal" });
  assert.ok(out.some((x) => /Waiting for the server \(Loading the assistant proposal\)/.test(x)));
});

test("C4: history labels keep binding, lifecycle and evidence distinct", () => {
  const ok = runStatusLabel({ binding: "current", lifecycle: "complete", evidence: "verified" });
  assert.match(ok.text, /current revision · complete · verified results · solves this revision/);
  assert.equal(ok.tone, "saved");
  const bad = runStatusLabel({ binding: "current", lifecycle: "complete", evidence: "invalid",
    evidence_problems: ["the results file belongs to a different run"] });
  assert.doesNotMatch(bad.text, /solves/);
  assert.equal(bad.tone, "bad");
  assert.deepEqual(bad.problems, ["the results file belongs to a different run"]);
  assert.match(runStatusLabel({ binding: "historical", lifecycle: "complete", evidence: "verified" }).text,
    /^historical · complete · verified results$/);
  assert.match(runStatusLabel({ binding: "conflict", lifecycle: "complete", evidence: "verified" }).text, /identity conflict/);
  assert.equal(runStatusLabel({ binding: "conflict", lifecycle: "complete", evidence: "verified" }).tone, "bad");
  assert.match(runStatusLabel({ binding: "current", lifecycle: "queued", evidence: "not_applicable" }).text,
    /^current revision · queued$/);
  assert.match(runStatusLabel({ binding: "historical", lifecycle: "complete", evidence: "pending" }).text,
    /verification pending/);
});

test("C4: unbound, conflicting and variant runs are listed, never hidden", () => {
  const runs = [
    { run_id: "r1", revision: 1, binding: "historical" },
    { run_id: "u", revision: null, binding: "unbound" },
    { run_id: "c9", revision: 9, binding: "conflict" },
    { run_id: "c1", revision: 1, binding: "conflict" },
    { run_id: "v", revision: 1, binding: "variant" },
  ];
  const other = unlistedRuns(runs, [{ revision: 1 }, { revision: 2 }]).map((r) => r.run_id);
  assert.deepEqual(other, ["u", "c9", "c1", "v"]);
});
