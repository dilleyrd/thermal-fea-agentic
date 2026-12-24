// Offline Node checks for 2C.2A.2 (pure browser helpers; no DOM, no network).
import assert from "node:assert/strict";
import test from "node:test";

import {
  describeIntentSignal,
  evidenceVisibilityHtml,
  findInspectionOrigin,
  previewStatusBanner,
} from "../../web/workbench/inspector.js";
import { diagnosticsRows } from "../../web/workbench/connections.js";
import { createPollManager } from "../../web/workbench/live_poll.js";
import {
  attributedModel,
  compatibleSuites,
  defaultSource,
  packageView,
  pickSuite,
  runFinished,
  runPath,
} from "../../web/workbench/runner.js";
import { executionPathInfo, isPreviewReplyCurrent, previewInvalidationKey } from "../../web/workbench/state.js";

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

// ---------------------------------------------------------------------------
// WB-44: execution path labels
// ---------------------------------------------------------------------------

test("WB-44: execution path info from the server, with honest fallbacks", () => {
  const view = (key, label) => ({ config: { execution_path: { key, label } } });
  assert.equal(executionPathInfo(view("live_openrouter", "Live via OpenRouter")).live, true);
  const sim = executionPathInfo(view("simulated_test_provider", "Simulated test provider"));
  assert.equal(sim.simulated, true);
  assert.equal(sim.live, false);
  // Older servers: an injected transport is never shown as live.
  assert.equal(executionPathInfo({ config: { transport_kind: "injected_test_transport" } }).key, "unknown");
  assert.equal(executionPathInfo({ config: { is_fixture: true } }).key, "offline_fixture");
  assert.equal(executionPathInfo({ config: {} }).live, false);
});

test("WB-44: a selected model is never credited for synthetic or unverified output", () => {
  const plan = (key) => ({ execution_path: { key } });
  assert.equal(attributedModel("v/m", runPath(plan("live_openrouter"))), "v/m");
  assert.match(attributedModel("v/m", runPath(plan("offline_fixture"))), /simulated by the offline fixture/);
  assert.match(attributedModel("v/m", runPath(plan("simulated_test_provider"))), /simulated by the test provider/);
  assert.match(attributedModel("v/m", runPath(plan("unknown"))), /unknown transport/);
  // Older plans without the field: mode only.
  assert.equal(runPath({ execution_mode: "simulated" }).key, "offline_fixture");
  assert.equal(runPath({}, { config: {} }).key, "unknown");
});

// ---------------------------------------------------------------------------
// WB-45: engineering source first
// ---------------------------------------------------------------------------

const SUITES = [
  { suite_id: "historical", source: { kind: "sample", sample_key: "wall" } },
  { suite_id: "screening", source: { kind: "sample", sample_key: "wall_asymmetric" } },
  { suite_id: "pump", source: { kind: "loaded" } },
];

test("WB-45: a new configuration defaults to the displayed import, else the displayed sample", () => {
  assert.equal(defaultSource({ loaded: true, sample: null }), "loaded");
  assert.equal(defaultSource({ loaded: false, sample: "wall_asymmetric" }), "wall_asymmetric");
  assert.equal(defaultSource({ loaded: false, sample: "unknown-sample" }), "wall");
  assert.equal(defaultSource(), "wall");
});

test("WB-45: only compatible sets are offered; both walls accept sample sets", () => {
  assert.deepEqual(compatibleSuites(SUITES, "loaded").map((s) => s.suite_id), ["pump"]);
  assert.deepEqual(compatibleSuites(SUITES, "wall").map((s) => s.suite_id), ["historical", "screening"]);
  assert.deepEqual(compatibleSuites(SUITES, "wall_asymmetric").map((s) => s.suite_id), ["historical", "screening"]);
  // The prior compatible choice is kept; an incompatible one is replaced; none is null.
  assert.equal(pickSuite(SUITES, "wall_asymmetric", "screening"), "screening");
  assert.equal(pickSuite(SUITES, "loaded", "historical"), "pump");
  assert.equal(pickSuite(SUITES.slice(0, 2), "loaded", "historical"), null);
});

// ---------------------------------------------------------------------------
// Intent markers: canonical, inline, missing, literal and invalid stay distinct
// ---------------------------------------------------------------------------

test("intent signals are distinguishable in the Inspector", () => {
  const p = "thermalfea-intent-parser/2";
  assert.match(describeIntentSignal({ status: "valid", value: "answer", placement: "standalone_line", format: "canonical", parser_policy: p }), /canonical line/);
  assert.match(describeIntentSignal({ status: "valid", value: "answer", placement: "inline_suffix", parser_policy: p }), /inline suffix, noncanonical/);
  assert.match(describeIntentSignal({ status: "absent", decision_basis: "no_marker", parser_policy: p }), /^signal missing$/);
  assert.match(describeIntentSignal({ status: "absent", decision_basis: "marker_text_in_block_quotation", parser_policy: p }), /left literal/);
  assert.match(describeIntentSignal({ status: "absent", decision_basis: "marker_text_inside_indented_code", parser_policy: "thermalfea-intent-parser/3" }), /left literal \(marker text inside indented code\)/);
  assert.match(describeIntentSignal({ status: "malformed", parser_policy: p }), /malformed/);
  assert.match(describeIntentSignal({ status: "valid", value: "answer", raw: ["x"] }), /parser policy not recorded/);
  assert.equal(describeIntentSignal(null), "signal not recorded");
});

// ---------------------------------------------------------------------------
// Object Inspector engineering details (same facts as inspect_object)
// ---------------------------------------------------------------------------

test("Object Inspector details: contact area basis and derived resistance", () => {
  const rows = Object.fromEntries(
    diagnosticsRows({
      kind: "contact",
      properties: {
        conductance: { representation: "constant", value: 5000, unit: "W/(m²·K)" },
        length_m: 0.006486486486,
        area_m2: 0.030159289474461705,
        area_basis: "geometry_axisymmetric_revolution",
        resistance_K_W: 0.006631455962162374,
        sides_from: "built topology",
      },
    }),
  );
  assert.match(rows["Contact area"], /0\.0301593 m² \(full 360° revolution/);
  assert.match(rows.Resistance, /0\.00663146 K\/W, derived 1\/\(h·A\) from inputs; not a solved result/);
  assert.match(rows["Conductance h"], /5000 W\/\(m²·K\) \(constant input\)/);
});

test("Object Inspector details: section area is not a heat-flow area; tables show their domain", () => {
  const part = Object.fromEntries(diagnosticsRows({ kind: "part", properties: { section_area_m2: 0.037378, thickness_m: [], thickness_basis: "not applicable: axisymmetric section" } }));
  assert.match(part["Section area"], /not a heat-flow area/);
  assert.match(part.Thickness, /not applicable/);
  const mat = Object.fromEntries(
    diagnosticsRows({
      kind: "material",
      properties: {
        k: { representation: "table", variable: "temperature", points: 2, domain: { min: 300, max: 400, unit: "K" }, beyond_domain: "end values held" },
        input_range_check: { result: "inputs_extend_beyond_table_domain", input_temperature_range_K: [298.15, 313.15] },
        user_count: 1,
      },
    }),
  );
  assert.match(mat.k, /points 300–400 K; beyond: end values held/);
  assert.match(mat["Input temperatures vs table"], /not the solved range/);
});

// ---------------------------------------------------------------------------
// Evidence traceability (local only, selected conversation only)
// ---------------------------------------------------------------------------

const ev = (seq, id, inv, snap = "snap-a") => ({ seq, type: "evidence_recorded", invocation_index: inv, attempt_index: 1, payload: { inspection_id: id, tool: "inspect_object", source_snapshot_id: snap, source_revision: null } });

test("an inspection ID resolves only within the given conversation, never rebound", () => {
  const convA = [{ request_id: "q1", order: 1, events: [ev(4, "inspection-1", 1)] }, { request_id: "q2", order: 2, events: [ev(9, "inspection-2", 2)] }];
  const convB = [{ request_id: "b1", order: 1, events: [ev(3, "inspection-1", 1, "snap-b")] }];
  const a = findInspectionOrigin(convA, "inspection-1");
  assert.deepEqual([a.requestId, a.invocationIndex, a.seq, a.snapshotId], ["q1", 1, 4, "snap-a"]);
  assert.equal(findInspectionOrigin(convB, "inspection-1").requestId, "b1");
  assert.equal(findInspectionOrigin(convA, "inspection-7"), null);
});

test("a call distinguishes current, supplied and locally excluded evidence", () => {
  const cur = {
    source: { kind: "import", snapshot_id: "snap-b" },
    evidence_visibility: {
      current_turn: ["inspection-3"],
      supplied_prior: [],
      excluded_prior: [{ reason: "policy_calculation_summaries", ids: ["inspection-1"] }, { reason: "unknown", ids: ["inspection-2"] }],
      note: "Local records only.",
    },
  };
  const html = evidenceVisibilityHtml(cur, "snap-b", { "inspection-1": { snapshotId: "snap-a", revision: 3 } });
  assert.match(html, /data-testid="ev-current"[\s\S]*inspection-3/);
  assert.match(html, /data-testid="ev-supplied"[\s\S]*none/);
  assert.match(html, /policy sends calculation summaries only[\s\S]*inspection-1/);
  assert.match(html, /snapshot snap-a Rev3/); // older evidence keeps its original snapshot label
  assert.match(html, /reason not recorded[\s\S]*inspection-2/);
  assert.match(evidenceVisibilityHtml({ source: { kind: "import" } }), /unknown/); // older record
  assert.equal(evidenceVisibilityHtml({ source: { kind: "sample" } }), "");
});
