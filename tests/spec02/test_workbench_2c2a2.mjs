// Offline Node checks for 2C.2A.2 (pure browser helpers; no DOM, no network).
import assert from "node:assert/strict";
import test from "node:test";

import { createPollManager } from "../../web/workbench/live_poll.js";
import { packageView, runFinished } from "../../web/workbench/runner.js";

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
