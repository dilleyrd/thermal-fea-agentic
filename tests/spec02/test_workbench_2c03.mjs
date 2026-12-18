// Offline Node regressions for Workbench 2C.0.3 polling (WB-28 ownership, WB-30 coalescing).
// Deterministic: a fake scheduler and manually resolved promises replace timers and network.
import assert from "node:assert/strict";
import test from "node:test";

import { createPollManager, liveTraceUsagePatch } from "../../web/workbench/live_poll.js";

function fakeClock() {
  const timers = [];
  return {
    timers,
    schedule: (fn, ms) => {
      const t = { fn, ms, cancelled: false, fired: false };
      timers.push(t);
      return t;
    },
    cancel: (t) => {
      if (t) t.cancelled = true;
    },
    pending: () => timers.filter((t) => !t.cancelled && !t.fired),
    async fireNext() {
      const t = timers.find((x) => !x.cancelled && !x.fired);
      assert.ok(t, "expected a pending timer");
      t.fired = true;
      await t.fn();
    },
  };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const flush = () => new Promise((r) => setImmediate(r));

function harness() {
  const clock = fakeClock();
  const calls = []; // { owner, cursor, token, d }
  const updates = [];
  const mgr = createPollManager({
    request: (owner) => {
      const d = deferred();
      calls.push({ owner, cursor: owner.cursor, token: owner.token, d });
      return d.promise;
    },
    onUpdate: (owner, data) => updates.push({ owner, data }),
    schedule: clock.schedule,
    cancel: clock.cancel,
  });
  return { clock, calls, updates, mgr };
}

const reply = (data) => ({ ok: true, data });

for (const terminal of [true, false]) {
  test(`WB-28: delayed Q1 ${terminal ? "terminal" : "nonterminal"} reply cannot disturb Q2`, async () => {
    const { clock, calls, updates, mgr } = harness();
    const q1 = mgr.start({ scope: "manual", conversationId: "c1", requestId: "q1" });
    const q1Tick = clock.fireNext(); // Q1 poll in flight
    await flush();
    assert.equal(calls.length, 1);

    const q2 = mgr.start({ scope: "manual", conversationId: "c1", requestId: "q2" });
    assert.ok(q2.generation > q1.generation);
    const q2Tick = clock.fireNext(); // Q2 poll in flight
    await flush();
    assert.equal(calls[1].owner, q2);
    calls[1].d.resolve(reply({ last_seq: 3, state_token: "t2", trace: { request_id: "q2" },
      usage: { n: 2 } }));
    await q2Tick;
    assert.equal(q2.cursor, 3);
    const q2Timer = clock.pending();
    assert.equal(q2Timer.length, 1, "Q2 scheduled its next poll");

    // Now the late Q1 reply arrives (cursor 16, maybe terminal).
    calls[0].d.resolve(reply({ last_seq: 16, terminal, state_token: "t1",
      trace: { request_id: "q1" }, usage: { n: 99 } }));
    await q1Tick;

    assert.equal(mgr.active(), q2, "Q2 still owns polling");
    assert.equal(q2.cursor, 3, "Q2 cursor untouched");
    assert.equal(q2.token, "t2");
    assert.equal(q1.cursor, 0, "stale reply did not even advance its own cursor");
    assert.deepEqual(updates.map((u) => u.data.trace.request_id), ["q2"], "no stale trace/usage");
    assert.equal(clock.pending().length, 1, "Q2 timer neither cancelled nor duplicated");
    assert.equal(clock.pending()[0], q2Timer[0]);
    assert.equal(mgr.stats.stale, 1);

    // Q2 continues normally.
    const next = clock.fireNext();
    await flush();
    assert.equal(calls[2].owner, q2);
    assert.equal(calls[2].cursor, 3);
    assert.equal(calls[2].token, "t2");
    calls[2].d.resolve(reply({ last_seq: 3, state_token: "t2", unchanged: true }));
    await next;
  });
}

test("WB-28: superseded runner slot reply is ignored, including errors", async () => {
  const { clock, calls, updates, mgr } = harness();
  mgr.start({ scope: "runner", batchId: "b1", slot: 1, conversationId: "c-a", requestId: "r1" });
  const t1 = clock.fireNext();
  await flush();
  const s2 = mgr.start({ scope: "runner", batchId: "b1", slot: 2, conversationId: "c-b",
    requestId: "r2" });
  calls[0].d.reject(new Error("network")); // stale failure must not schedule a retry
  await t1;
  assert.equal(clock.pending().length, 1, "only slot 2's first poll is pending");
  const t2 = clock.fireNext();
  await flush();
  calls[1].d.resolve(reply({ last_seq: 7, state_token: "s", trace: { request_id: "r2" } }));
  await t2;
  assert.equal(s2.cursor, 7);
  assert.equal(updates.length, 1);
});

test("WB-28: stop() silences an in-flight reply and schedules nothing", async () => {
  const { clock, calls, updates, mgr } = harness();
  mgr.start({ conversationId: "c", requestId: "q" });
  const t = clock.fireNext();
  await flush();
  mgr.stop();
  calls[0].d.resolve(reply({ last_seq: 5, trace: { request_id: "q" } }));
  await t;
  assert.equal(updates.length, 0);
  assert.equal(clock.pending().length, 0);
  assert.equal(mgr.active(), null);
});

test("WB-30: idle polls send the token and cause no updates; changes are applied once", async () => {
  const { clock, calls, updates, mgr } = harness();
  const o = mgr.start({ conversationId: "c", requestId: "q" });
  let t = clock.fireNext();
  await flush();
  assert.equal(calls[0].token, null, "first poll is a full sync (no token)");
  calls[0].d.resolve(reply({ last_seq: 4, state_token: "A", trace: { request_id: "q" },
    usage: { u: 1 } }));
  await t;
  for (let i = 1; i <= 3; i += 1) {
    t = clock.fireNext();
    await flush();
    assert.equal(calls[i].token, "A");
    calls[i].d.resolve(reply({ last_seq: 4, state_token: "A", unchanged: true }));
    await t;
  }
  assert.equal(updates.length, 1, "three idle polls produced no updates");
  assert.equal(mgr.stats.unchanged, 3);
  // Late accounting: same last_seq, different token -> applied.
  t = clock.fireNext();
  await flush();
  calls[4].d.resolve(reply({ last_seq: 4, state_token: "B", trace: { request_id: "q" },
    usage: { u: 2 } }));
  await t;
  assert.equal(updates.length, 2);
  assert.deepEqual(updates[1].data.usage, { u: 2 });
  assert.equal(o.cursor, 4);
  // Terminal unchanged reply ends polling.
  t = clock.fireNext();
  await flush();
  calls[5].d.resolve(reply({ last_seq: 4, state_token: "B", unchanged: true, terminal: true }));
  await t;
  assert.equal(mgr.active(), null);
  assert.equal(clock.pending().length, 0);
});

test("WB-30: liveTraceUsagePatch coalesces and skips unchanged state", () => {
  const trace = { request_id: "q", events: [{ seq: 1 }] };
  const cur = {
    liveSession: { traces: [{ request_id: "p" }, trace] },
    liveStatus: { usage: { n: 1 }, other: true },
  };
  assert.equal(liveTraceUsagePatch(cur, { trace: { ...trace }, usage: { n: 1 } }), null);
  const both = liveTraceUsagePatch(cur, {
    trace: { request_id: "q", events: [{ seq: 1 }, { seq: 2 }] },
    usage: { n: 2 },
  });
  assert.deepEqual(Object.keys(both).sort(), ["liveSession", "liveStatus"]);
  assert.equal(both.liveSession.traces.length, 2, "merged by identity, no duplicate");
  assert.equal(both.liveStatus.other, true);
  const usageOnly = liveTraceUsagePatch(cur, { usage: { n: 3 } });
  assert.deepEqual(Object.keys(usageOnly), ["liveStatus"]);
});

// ---------------------------------------------------------------------------
// 2C.0.3 Investigations panel helpers
// ---------------------------------------------------------------------------
import {
  ceilings,
  draftProblems,
  fmtDuration,
  moveItem,
  nextPromptId,
  outcomeLabel,
  planCounts,
  portableSuite,
  suiteFromLines,
  resultCategories,
  isRecordReplyCurrent,
} from "../../web/workbench/runner.js";

test("Runner: pasted lines become literal prompts (blank lines skipped, text exact)", () => {
  const s = suiteFromLines("  First  prompt \n\n\r\nΔT = Q·R in W/(m²·K)\n", {
    suiteId: "p", name: "P", sampleKey: "wall_asymmetric",
  });
  assert.equal(s.schema, "thermalfea-prompt-suite/1");
  assert.deepEqual(s.prompts.map((p) => p.id), ["P01", "P02"]);
  assert.equal(s.prompts[0].text, "  First  prompt ");
  assert.equal(s.prompts[1].text, "ΔT = Q·R in W/(m²·K)");
  assert.equal(s.source.sample_key, "wall_asymmetric");
});

test("Runner: reorder, ids, counts and draft checks", () => {
  assert.deepEqual(moveItem(["a", "b", "c"], 2, -1), ["a", "c", "b"]);
  assert.deepEqual(moveItem(["a", "b"], 0, -1), ["a", "b"]);
  assert.equal(nextPromptId([{ id: "P01" }, { id: "P03" }]), "P02");
  assert.deepEqual(planCounts({ profiles: 2, prompts: 2, repetitions: 2, mode: "continuous" }),
    { questions: 8, conversations: 4 });
  assert.deepEqual(planCounts({ profiles: 2, prompts: 2, repetitions: 2, mode: "independent" }),
    { questions: 8, conversations: 8 });
  assert.deepEqual(draftProblems({ prompts: [{ id: "A", text: " " }, { id: "A", text: "x" }] }),
    ["Question 1 is empty.", "Duplicate question id A."]);
  assert.equal(outcomeLabel("returned_incomplete"), "Returned incomplete");
  assert.equal(outcomeLabel({ outcome: "completed", status: "clarification_needed" }),
    "Clarification requested");
  assert.equal(outcomeLabel({ outcome: "completed", status: "answer_ready" }), "Answer received");
  assert.deepEqual(ceilings([{ max_provider_calls_per_ask: 20, max_tool_calls_per_ask: 50 },
    { max_provider_calls_per_ask: 3, max_tool_calls_per_ask: 4 }], 7, 2),
  { calls: 322, tools: 756 });
  assert.equal(planCounts({ profiles: 2, prompts: 7, repetitions: 2, mode: "continuous" })
    .questions, 28);
  assert.equal(fmtDuration(850), "0.8 s");
  assert.equal(fmtDuration(185000), "3 min 05 s");
  assert.equal(fmtDuration(undefined), "—");
  const port = portableSuite({ suite_id: "x", revision: 3, name: "X", builtin: true,
    fingerprint: "f", source: { kind: "sample", sample_key: "wall" },
    prompts: [{ id: "P1", text: "t", references: ["r1"] }] });
  assert.deepEqual(Object.keys(port).sort(), ["name", "prompts", "revision", "schema", "source",
    "suite_id"]);
});

test("WB-37: answers + clarifications + incomplete = processed, no double counting", () => {
  const k = resultCategories({ completed: 28, clarifications: 4, answers: 24, processed: 28, incomplete: 0, planned: 28, unattempted: 0 });
  assert.deepEqual([k.processed, k.answers, k.clarifications], [28, 24, 4]);
  // Older status payloads without the new fields derive the same disjoint categories.
  const legacy = resultCategories({ completed: 28, clarifications: 4, returned_incomplete: 1, failed: 1, interrupted: 1, planned: 32, unattempted: 1 });
  assert.deepEqual([legacy.answers, legacy.incomplete, legacy.processed], [24, 3, 31]);
});

test("WB-35: a record reply is applied only to the view that asked for it", () => {
  const t1 = { gen: 1, runId: "run-aaaaaaaa", slot: 1 };
  assert.equal(isRecordReplyCurrent(t1, { gen: 1, runId: "run-aaaaaaaa", slot: 1 }), true);
  // Q1 returns after Q2 was requested (navigation advanced the generation).
  assert.equal(isRecordReplyCurrent(t1, { gen: 2, runId: "run-aaaaaaaa", slot: 2 }), false);
  // After a reset (new investigation) or a different run.
  assert.equal(isRecordReplyCurrent(t1, { gen: 3, runId: undefined, slot: undefined }), false);
  assert.equal(isRecordReplyCurrent(t1, { gen: 1, runId: "run-bbbbbbbb", slot: 1 }), false);
  assert.equal(isRecordReplyCurrent(null, { gen: 1, runId: "run-aaaaaaaa", slot: 1 }), false);
});
