// Offline Node checks for 2C.2A.2 (pure browser helpers; no DOM, no network).
import assert from "node:assert/strict";
import test from "node:test";

import { previewStatusBanner } from "../../web/workbench/inspector.js";
import { createPollManager } from "../../web/workbench/live_poll.js";
import { packageView, runFinished } from "../../web/workbench/runner.js";
import { isPreviewReplyCurrent, previewInvalidationKey } from "../../web/workbench/state.js";

/** Manual scheduler: ticks run only when the test flushes them. */
function manualClock() {
  const queue = [];
  return {
    schedule: (fn) => {
      queue.push(fn);
      return queue.length;
    },
    cancel: () => {},
    async flush() {
      while (queue.length) await queue.shift()();
    },
    async step() {
      const fn = queue.shift();
      if (fn) await fn();
    },
  };
}

const run = (state, pkg) => ({ run_id: "run_a", state, package: { status: pkg, validation_errors: [], files: [] } });

test("WB-46: runFinished needs execution ended AND a settled package", () => {
  assert.equal(runFinished(run("running", "pending")), false);
  assert.equal(runFinished(run("completed", "pending")), false);
  assert.equal(runFinished(run("stopped", "pending")), false);
  for (const p of ["complete", "partial", "failed"]) assert.equal(runFinished(run("halted", p)), true);
  assert.equal(runFinished(null), false);
});

test("WB-46: package panel states (pending, ready, partial, failed, status error)", () => {
  assert.equal(packageView(run("completed", "pending")).kind, "pending");
  assert.equal(packageView(run("completed", "pending")).download, null);
  assert.equal(packageView(run("completed", "complete")).download, "Download ZIP ↓");
  const partial = packageView({ ...run("completed", "partial"), package: { status: "partial", validation_errors: ["a", "b"] } });
  assert.match(partial.download, /partial ZIP/);
  assert.match(partial.detail, /2 limitations/);
  const failed = packageView({
    ...run("halted", "failed"),
    package: { status: "failed", validation_errors: ["package files could not be listed (OSError)"], recovery: { committed_checkpoints: ["runs/p001/r001"] } },
  });
  assert.equal(failed.kind, "failed");
  assert.equal(failed.download, null);
  assert.match(failed.detail, /1 committed conversation record remain/);
  // A failing status request never leaves a permanent spinner.
  assert.equal(packageView(run("completed", "pending"), true).kind, "status_error");
  // A settled package wins over a stale status error flag.
  assert.equal(packageView(run("completed", "complete"), true).kind, "complete");
});

test("WB-46: status polling continues through pending and stops only on terminal", async () => {
  const clock = manualClock();
  const replies = [
    { ok: true, data: { state_token: "t1", terminal: false, execution_terminal: true, package_status: "pending", run: run("completed", "pending") } },
    { ok: true, data: { state_token: "t1", unchanged: true, terminal: false, run_id: "run_a" } },
    { ok: true, data: { state_token: "t2", terminal: true, package_status: "complete", run: run("completed", "complete") } },
  ];
  const seen = [];
  let terminal = 0;
  const mgr = createPollManager({
    request: async () => replies.shift(),
    onUpdate: (_o, d) => seen.push(d.run.package.status),
    onTerminal: () => {
      terminal += 1;
    },
    schedule: clock.schedule,
    cancel: clock.cancel,
  });
  mgr.start({ scope: "runner", batchId: "run_a" });
  await clock.step();
  assert.deepEqual(seen, ["pending"]);
  assert.ok(mgr.active(), "pending package keeps the owner alive");
  await clock.step();
  assert.ok(mgr.active());
  await clock.step();
  assert.deepEqual(seen, ["pending", "complete"]);
  assert.equal(terminal, 1);
  assert.equal(mgr.active(), null);
});

test("WB-46: repeated status failures stop polling and report once (refresh offered)", async () => {
  const clock = manualClock();
  let errors = 0;
  const mgr = createPollManager({
    request: async () => ({ ok: false, data: { error: "unreachable" } }),
    onUpdate: () => assert.fail("no update on failure"),
    onError: () => {
      errors += 1;
    },
    maxFailures: 3,
    schedule: clock.schedule,
    cancel: clock.cancel,
  });
  mgr.start({ scope: "runner", batchId: "run_a" });
  await clock.flush();
  assert.equal(errors, 1);
  assert.equal(mgr.active(), null);
});

test("WB-46: a delayed reply from a previous run's owner is ignored", async () => {
  const clock = manualClock();
  let resolveOld;
  const seen = [];
  const mgr = createPollManager({
    request: (owner) =>
      owner.batchId === "run_old"
        ? new Promise((r) => {
            resolveOld = r;
          })
        : Promise.resolve({ ok: true, data: { state_token: "n", terminal: false, run: run("running", "pending") } }),
    onUpdate: (o, d) => seen.push([o.batchId, d.run.run_id]),
    schedule: clock.schedule,
    cancel: clock.cancel,
  });
  mgr.start({ scope: "runner", batchId: "run_old" });
  const oldTick = clock.step();
  mgr.start({ scope: "runner", batchId: "run_a" });
  resolveOld({ ok: true, data: { state_token: "o", terminal: true, run: { ...run("completed", "complete"), run_id: "run_old" } } });
  await oldTick;
  await clock.step();
  assert.deepEqual(seen, [["run_a", "run_a"]]);
  assert.equal(mgr.stats.stale, 1);
});

// ---------------------------------------------------------------------------
// WB-43: next-send preview freshness
// ---------------------------------------------------------------------------

const baseState = () => ({
  snapshot: { meta: { snapshot_handle: "h1" } },
  conversationEpoch: 1,
  attachedObjects: [{ id: "part:a" }],
  liveSession: { conversationId: "c1", activeRequestId: "q1", messages: [{}, {}], traces: [{ request_id: "q1", status: "running" }] },
  liveStatus: {
    active_profile: { profile_id: "p", revision: 2, settings_fingerprint: "f" },
    selected_evidence: [],
    sharing: { grant_id: "g", conversation_id: "c1", revoked: false, context_policy: { history: "full" } },
  },
});

test("WB-43: every next-send input changes the invalidation key", () => {
  const k0 = previewInvalidationKey(baseState());
  const variants = {
    terminal: (s) => {
      s.liveSession.activeRequestId = null;
      s.liveSession.traces[0].status = "answer_ready";
    },
    admission: (s) => {
      s.liveSession.activeRequestId = "q2";
    },
    references: (s) => {
      s.attachedObjects = [];
    },
    profile: (s) => {
      s.liveStatus.active_profile.revision = 3;
    },
    policy: (s) => {
      s.liveStatus.sharing.context_policy = { history: "recent" };
    },
    selection: (s) => {
      s.liveStatus.selected_evidence = ["inspection-1"];
    },
    revoke: (s) => {
      s.liveStatus.sharing.revoked = true;
    },
    clear: (s) => {
      s.conversationEpoch = 2;
    },
    source: (s) => {
      s.snapshot.meta.snapshot_handle = "h2";
    },
  };
  for (const [name, mutate] of Object.entries(variants)) {
    const s = baseState();
    mutate(s);
    assert.notEqual(previewInvalidationKey(s), k0, name);
  }
  // Rendering-only changes do not invalidate (no continuous preview polling).
  const s = baseState();
  s.inspector = { tab: "Context", contextCall: { q1: 2 } };
  assert.equal(previewInvalidationKey(s), k0);
});

test("WB-43: a delayed preview A cannot overwrite a newer B (same conversation)", () => {
  const key = previewInvalidationKey(baseState());
  const A = { gen: 1, key, draft: "" };
  const B = { gen: 2, key, draft: "" };
  const now = { gen: 2, key, draft: "" };
  assert.equal(isPreviewReplyCurrent(A, now), false);
  assert.equal(isPreviewReplyCurrent(B, now), true);
  // Q1 finished while B was in flight: B described the in-progress state and is discarded.
  const done = baseState();
  done.liveSession.activeRequestId = null;
  done.liveSession.traces[0].status = "answer_ready";
  assert.equal(isPreviewReplyCurrent(B, { ...now, key: previewInvalidationKey(done) }), false);
  // Draft edited while in flight.
  assert.equal(isPreviewReplyCurrent(B, { ...now, draft: "new text" }), false);
});

test("WB-43: stale, updating and failed previews are labelled, never shown as current", () => {
  assert.equal(previewStatusBanner("current", true), "");
  assert.match(previewStatusBanner("stale", true), /Out of date/);
  assert.match(previewStatusBanner("updating", true), /may be out of date/);
  assert.match(previewStatusBanner("error", true), /Preview unavailable/);
  assert.match(previewStatusBanner("error", false), /Preview unavailable/);
});
