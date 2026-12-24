/**
 * Dependency-free Node regression tests for ThermalFEA Workbench Increment 2A
 * (`web/workbench/assistant_demo.js`).
 *
 * Run with:
 *   node --test tests/spec02/test_workbench_demo.mjs
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  applyDemoProposal,
  chooseClarificationGoal,
  compute1DConduction,
  createInitialDemoState,
  declineDemoProposal,
  extractAnalyticalModel,
  generateAssistantReply,
  isDemoEligible,
  resolveMessageCalculation,
  resolveTopEdgeCoverage,
  runDemoComparison,
  submitUserMessage,
  undoDemoChange,
  updateDraftConductance,
  validateConductanceInput,
} from "../../web/workbench/assistant_demo.js";
import {
  buildApplyRequestPayload,
  buildConversationResetPatch,
  buildReviewApplyPlan,
  createEmptyInspectorState,
  createEmptyLiveSession,
  hasUnsavedProfileChanges,
  isAsyncConversationResultCurrent,
} from "../../web/workbench/state.js";
import { INSPECTOR_TABS, renderAgentInspector } from "../../web/workbench/inspector.js";
import { renderSafeMarkdown } from "../../web/workbench/markdown.js";
import {
  buildActivityModalContent,
  buildMethodModalContent,
  renderReadout,
  renderStudyPane,
  resetPanelRenderCache,
} from "../../web/workbench/panels.js";

function approx(actual, expected, tol = 1e-4, label = "") {
  assert.ok(
    typeof actual === "number" && Number.isFinite(actual) && Math.abs(actual - expected) <= tol,
    `${label}: expected ${expected} ± ${tol}, got ${actual}`,
  );
}

function makeWallSnapshot({
  sourceKind = "sample",
  sampleKey = "wall",
  modelName = "Two slabs",
  revision = 6,
  wLeft = 0.01,
  wRight = 0.01,
  height = 0.1,
  depth = 0.1,
  kLeft = 10.0,
  kRight = 10.0,
  matLeft = "Slab k10",
  matRight = "Slab k10",
  tHot = 400.0,
  tCold = 300.0,
  h = 1000.0,
  proposedH = 2000.0,
  uncoveredTop = false,
} = {}) {
  const area = height * depth;
  const source =
    sourceKind === "sample"
      ? { kind: "sample", sample_key: sampleKey, label: modelName }
      : { kind: sourceKind, label: modelName, path: `C:/tmp/${modelName}.tfea` };

  const objects = [
    {
      id: "part-hot-uid",
      group: "Parts",
      name: "HotSlab",
      kind: "Part",
      status: "resolved",
      meta: {
        width_m: wLeft,
        height_m: height,
        depth_m: depth,
        bbox_m: [0, 0, wLeft, height],
        section_area_m2: wLeft * height,
        material: matLeft,
        k_W_mK: kLeft,
      },
      inspector: [
        { label: "Dimensions (x × y)", value: `${wLeft * 1000} × ${height * 1000} mm` },
        { label: "Material", value: `${matLeft} (${kLeft} W/(m·K))` },
      ],
    },
    {
      id: "part-cold-uid",
      group: "Parts",
      name: "ColdSlab",
      kind: "Part",
      status: "resolved",
      meta: {
        width_m: wRight,
        height_m: height,
        depth_m: depth,
        bbox_m: [wLeft, 0, wLeft + wRight, height],
        section_area_m2: wRight * height,
        material: matRight,
        k_W_mK: kRight,
      },
      inspector: [
        { label: "Dimensions (x × y)", value: `${wRight * 1000} × ${height * 1000} mm` },
        { label: "Material", value: `${matRight} (${kRight} W/(m·K))` },
      ],
    },
    {
      id: "contact-joint-uid",
      group: "Interfaces",
      name: "Joint",
      kind: "Contact",
      status: "resolved",
      meta: {
        conductance_W_m2K: h,
        area_m2: area,
        resistance_K_W: 1 / (h * area),
        between: ["HotSlab", "ColdSlab"],
      },
      inspector: [
        { label: "Connected parts", value: "HotSlab ↔ ColdSlab" },
        { label: "Physical area", value: area, unit: "m²", kind: "number" },
        { label: "Conductance h", value: h, unit: "W/(m²·K)", kind: "number" },
      ],
    },
    {
      id: "bc-hot-uid",
      group: "Loads & conditions",
      name: "Hot face",
      kind: "Fixed temperature",
      status: "resolved",
      meta: {
        bc_kind: "FixedTemperature",
        active: true,
        temperature_K: tHot,
        area_m2: area,
        owners: ["HotSlab"],
        side: "Left",
      },
      inspector: [{ label: "Temperature", value: tHot, si_K: tHot, unit: "K", kind: "temperature" }],
    },
    {
      id: "bc-cold-uid",
      group: "Loads & conditions",
      name: "Cold face",
      kind: "Fixed temperature",
      status: "resolved",
      meta: {
        bc_kind: "FixedTemperature",
        active: true,
        temperature_K: tCold,
        area_m2: area,
        owners: ["ColdSlab"],
        side: "Right",
      },
      inspector: [
        { label: "Temperature", value: tCold, si_K: tCold, unit: "K", kind: "temperature" },
      ],
    },
    {
      id: "bc-bot-uid",
      group: "Loads & conditions",
      name: "Insulated edge 1",
      kind: "Explicit adiabatic",
      status: "resolved",
      meta: {
        bc_kind: "Adiabatic",
        active: true,
        area_m2: (wLeft + wRight) * depth,
        owners: ["HotSlab", "ColdSlab"],
        side: "Bottom",
      },
      inspector: [{ label: "Heat flux", value: 0, unit: "W/m²", kind: "number" }],
    },
  ];

  if (uncoveredTop) {
    objects.push(
      {
        id: "uncovered:exterior:3",
        group: "Uncovered exteriors",
        name: "Top · HotSlab (c3)",
        kind: "Uncovered exterior (implicit zero-flux)",
        status: "implicit_zero_flux",
        meta: { side: "Top", owner: "HotSlab" },
        inspector: [{ label: "Thermal treatment", value: "Implicit zero-flux (no active BC assigned)" }],
      },
      {
        id: "uncovered:exterior:7",
        group: "Uncovered exteriors",
        name: "Top · ColdSlab (c7)",
        kind: "Uncovered exterior (implicit zero-flux)",
        status: "implicit_zero_flux",
        meta: { side: "Top", owner: "ColdSlab" },
        inspector: [{ label: "Thermal treatment", value: "Implicit zero-flux (no active BC assigned)" }],
      },
    );
  } else {
    objects.push({
      id: "bc-top-uid",
      group: "Loads & conditions",
      name: "Insulated edge 2",
      kind: "Explicit adiabatic",
      status: "resolved",
      meta: {
        bc_kind: "Adiabatic",
        active: true,
        area_m2: (wLeft + wRight) * depth,
        owners: ["HotSlab", "ColdSlab"],
        side: "Top",
      },
      inspector: [{ label: "Heat flux", value: 0, unit: "W/m²", kind: "number" }],
    });
  }

  return {
    meta: {
      schema_version: "workbench-snapshot/1",
      model_name: modelName,
      analysis: "planar",
      solution_kind: "steady",
      depth_m: depth,
      source,
      counts: {
        parts: 2,
        contacts: 1,
        bcs: uncoveredTop ? 3 : 4,
        uncovered_exteriors: uncoveredTop ? 2 : 0,
        uncovered_edge_groups: uncoveredTop ? 1 : 0,
      },
    },
    geometry: { build_id: "build-test-0001" },
    objects,
    study: {
      present: sourceKind !== "tfea",
      revision,
      open_proposals:
        sourceKind === "tfea"
          ? []
          : [
              {
                id: "prop-sample-1",
                title: `Change Joint conductance ${h} -> ${proposedH} W/(m^2 K)`,
                status: "proposed",
                base_revision: revision,
                targets: [
                  {
                    object_id: "contact-joint-uid",
                    contact: "Joint",
                    current_W_m2K: h,
                    proposed_W_m2K: proposedH,
                  },
                ],
              },
            ],
      proposals: [],
    },
  };
}

function makeAsymmetricSnapshot() {
  return makeWallSnapshot({
    sourceKind: "sample",
    sampleKey: "wall_asymmetric",
    modelName: "Asymmetric wall",
    revision: 5,
    wLeft: 0.015,
    wRight: 0.025,
    height: 0.08,
    depth: 0.05,
    kLeft: 45.0,
    kRight: 2.5,
    matLeft: "Carbon steel",
    matRight: "Ceramic tile",
    tHot: 450.0,
    tCold: 290.0,
    h: 600.0,
    proposedH: 1200.0,
    uncoveredTop: true,
  });
}

test("analytical 1D reference calculations match independent checks for both walls", () => {
  const mRef = extractAnalyticalModel(makeWallSnapshot());
  const mAsym = extractAnalyticalModel(makeAsymmetricSnapshot());
  assert.ok(mRef, "reference analytical model extracted");
  assert.ok(mAsym, "asymmetric analytical model extracted");

  // Reference wall: baseline (1000), modified (1500), doubled (2000)
  const r1000 = compute1DConduction(mRef, 1000);
  approx(r1000.R_joint_K_W, 0.1, 1e-6, "ref 1000 R_joint");
  approx(r1000.R_total_K_W, 0.3, 1e-6, "ref 1000 R_total");
  approx(r1000.Q_W, 333.333333, 1e-4, "ref 1000 Q");
  approx(r1000.dT_joint_K, 33.333333, 1e-4, "ref 1000 dT");

  const r1500 = compute1DConduction(mRef, 1500);
  approx(r1500.R_joint_K_W, 0.066667, 1e-5, "ref 1500 R_joint");
  approx(r1500.R_total_K_W, 0.266667, 1e-5, "ref 1500 R_total");
  approx(r1500.Q_W, 375.0, 1e-6, "ref 1500 Q");
  approx(r1500.dT_joint_K, 25.0, 1e-6, "ref 1500 dT");

  const r2000 = compute1DConduction(mRef, 2000);
  approx(r2000.R_joint_K_W, 0.05, 1e-6, "ref 2000 R_joint");
  approx(r2000.R_total_K_W, 0.25, 1e-6, "ref 2000 R_total");
  approx(r2000.Q_W, 400.0, 1e-6, "ref 2000 Q");
  approx(r2000.dT_joint_K, 20.0, 1e-6, "ref 2000 dT");

  // Asymmetric wall: baseline (600), doubled (1200)
  const a600 = compute1DConduction(mAsym, 600);
  approx(a600.R_joint_K_W, 0.416667, 1e-5, "asym 600 R_joint");
  approx(a600.R_total_K_W, 3.0, 1e-6, "asym 600 R_total");
  approx(a600.Q_W, 53.333333, 1e-4, "asym 600 Q");
  approx(a600.dT_joint_K, 22.222222, 1e-4, "asym 600 dT");

  const a1200 = compute1DConduction(mAsym, 1200);
  approx(a1200.R_joint_K_W, 0.208333, 1e-5, "asym 1200 R_joint");
  approx(a1200.R_total_K_W, 2.791667, 1e-5, "asym 1200 R_total");
  approx(a1200.Q_W, 57.313433, 1e-3, "asym 1200 Q");
  approx(a1200.dT_joint_K, 11.940299, 1e-3, "asym 1200 dT");
});

test("demo eligibility is gated strictly on built-in sample metadata", () => {
  assert.equal(isDemoEligible(makeWallSnapshot()), true);
  assert.equal(isDemoEligible(makeAsymmetricSnapshot()), true);

  const importedTfea = makeWallSnapshot({
    sourceKind: "tfea",
    modelName: "Reference wall",
  });
  const importedStudy = makeWallSnapshot({
    sourceKind: "tfstudy",
    modelName: "Reference wall",
  });
  assert.equal(isDemoEligible(importedTfea), false);
  assert.equal(isDemoEligible(importedStudy), false);
  assert.equal(createInitialDemoState(importedTfea), null);
});

test("WB-06: rejects unsupported targets, mismatched units, and ambiguous commas", () => {
  const snap = makeWallSnapshot();
  const demo = createInitialDemoState(snap, { seeded: false });
  const coldFace = snap.objects.find((o) => o.name === "Cold face");

  const unsupportedCases = [
    "Set cold face to 320 K",
    "Set the wall thickness to 15 mm",
    "Set h to 1.5 kW/(m²·K)",
    "Set h to 1.5kW/(m²·K)",
    "Set h to 320 K",
    "Set this to 320 K",
  ];
  for (const prompt of unsupportedCases) {
    const reply = generateAssistantReply({
      message: prompt,
      attachedObject: coldFace,
      selectedObject: coldFace,
      snapshot: snap,
      demoState: demo,
    });
    assert.equal(reply.kind, "unsupported", `expected unsupported for "${prompt}", got ${reply.kind}`);
    const after = submitUserMessage(demo, {
      message: prompt,
      attachedObject: coldFace,
      selectedObject: coldFace,
      snapshot: snap,
    });
    assert.equal(after.pendingProposal, null, `"${prompt}" must not create a conductance preview`);
    assert.equal(after.phase, "ready");
  }

  // Ambiguous decimal comma "1,5" must never become 15
  assert.equal(validateConductanceInput("1,5", 1000, demo.analytical).ok, false);
  const commaReply = generateAssistantReply({
    message: "Set h to 1,5",
    snapshot: snap,
    demoState: demo,
  });
  assert.equal(commaReply.kind, "validation_error");
  const afterComma = submitUserMessage(demo, { message: "Set h to 1,5", snapshot: snap });
  assert.equal(afterComma.pendingProposal, null);

  // Explicitly supported conductance requests and W/(m²·K) units succeed as preview only
  for (const goodPrompt of [
    "Set h to 1500",
    "Set h to 1,500",
    "Set h to 1500 W/(m²·K)",
    "Set joint conductance to 1500 W/(m^2 K)",
    "h = 1500",
  ]) {
    const reply = generateAssistantReply({
      message: goodPrompt,
      snapshot: snap,
      demoState: demo,
    });
    assert.equal(reply.kind, "prepare_proposal", `expected preview for "${goodPrompt}"`);
    assert.equal(reply.proposed_h, 1500);
  }
});

test("WB-07: starting a new investigation clears previous analytical comparison state", () => {
  const snap = makeWallSnapshot();
  let st = createInitialDemoState(snap, { seeded: true });

  // 1. Apply 2000 conductance proposal and run comparison
  st = applyDemoProposal(st);
  st = runDemoComparison(st);
  assert.equal(st.phase, "compared");
  assert.ok(st.demoApplied);
  assert.ok(st.comparison);
  approx(st.comparison.after.Q_W, 400.0, 1e-6, "initial 2000 comparison");

  // Read-only question while compared keeps active comparison intact
  const coldObj = snap.objects.find((o) => o.name === "ColdSlab");
  const stAfterExplain = submitUserMessage(st, {
    message: "Explain this selection",
    attachedObject: coldObj,
    selectedObject: coldObj,
    snapshot: snap,
  });
  assert.equal(stAfterExplain.phase, "compared");
  assert.ok(stAfterExplain.comparison);

  // 2. Request "Set h to 1500" -> previous comparison and demoApplied must clear immediately
  st = submitUserMessage(st, { message: "Set h to 1500", snapshot: snap });
  assert.equal(st.phase, "review");
  assert.equal(st.pendingProposal?.proposed_h, 1500);
  assert.equal(st.demoApplied, null);
  assert.equal(st.comparison, null);

  // 3. Decline the new proposal -> no orphaned comparison or applied state remains
  st = declineDemoProposal(st);
  assert.equal(st.phase, "declined");
  assert.equal(st.pendingProposal, null);
  assert.equal(st.demoApplied, null);
  assert.equal(st.comparison, null);

  // Clarification ("Improve the joint") after a comparison also clears prior comparison
  st = submitUserMessage(st, { message: "Set h to 2000", snapshot: snap });
  st = applyDemoProposal(st);
  st = runDemoComparison(st);
  assert.ok(st.comparison);
  st = submitUserMessage(st, { message: "Improve the joint", snapshot: snap });
  assert.equal(st.phase, "clarify");
  assert.equal(st.demoApplied, null);
  assert.equal(st.comparison, null);
});

test("WB-08: extreme numerical inputs cannot produce a null analytical preview", () => {
  const snap = makeWallSnapshot();
  const st = createInitialDemoState(snap, { seeded: true });

  for (const extreme of ["1e-310", "1e-20", "1e-4", "0", "-50", "NaN", "Infinity", "1e9"]) {
    const check = validateConductanceInput(extreme, 1000, st.analytical);
    assert.equal(check.ok, false, `expected validation rejection for ${extreme}`);

    const afterMod = updateDraftConductance(st, extreme);
    assert.equal(afterMod.editing, true, `Modify should stay in edit mode for ${extreme}`);
    assert.ok(afterMod.editError, `Modify should show clear error for ${extreme}`);
    assert.equal(afterMod.pendingProposal.proposed_h, 2000, `draft must remain valid for ${extreme}`);

    const afterChat = submitUserMessage(createInitialDemoState(snap, { seeded: false }), {
      message: `Set h to ${extreme}`,
      snapshot: snap,
    });
    assert.equal(afterChat.pendingProposal, null, `chat must not create preview for ${extreme}`);
  }

  // Valid low conductance within bounds evaluates cleanly
  const validLow = validateConductanceInput("0.01", 1000, st.analytical);
  assert.equal(validLow.ok, true);
  const calcLow = compute1DConduction(st.analytical, validLow.value);
  assert.ok(calcLow && Number.isFinite(calcLow.R_joint_K_W) && Number.isFinite(calcLow.Q_W));
});

test("attachment independence and text-approval guardrails hold", () => {
  const snap = makeWallSnapshot();
  const st = createInitialDemoState(snap, { seeded: true });
  const coldObj = snap.objects.find((o) => o.name === "ColdSlab");
  const hotObj = snap.objects.find((o) => o.name === "HotSlab");

  // Attached ColdSlab stays distinct from selected HotSlab and proposal target Joint
  const reply = generateAssistantReply({
    message: "Explain this selection",
    attachedObject: coldObj,
    selectedObject: hotObj,
    snapshot: snap,
    demoState: st,
  });
  assert.equal(reply.kind, "explain_object");
  assert.ok(reply.text.includes("ColdSlab"));
  assert.ok(!reply.text.includes("HotSlab"));
  assert.equal(st.pendingProposal.targetName, "Joint");

  // Typed approval / apply / decline / run comparison cannot mutate demo state
  for (const cmd of ["approve", "apply", "accept", "decline", "run comparison", "undo"]) {
    const guard = generateAssistantReply({
      message: cmd,
      snapshot: snap,
      demoState: st,
    });
    assert.equal(guard.kind, "guardrail", `expected guardrail for "${cmd}"`);
    const next = submitUserMessage(st, { message: cmd, snapshot: snap });
    assert.equal(next.phase, "review");
    assert.equal(next.demoApplied, null);
    assert.equal(next.pendingProposal.proposed_h, 2000);
  }
});

test("asymmetric wall enforces top-edge boundary assumption without altering source coverage", () => {
  const snap = makeAsymmetricSnapshot();
  let st = createInitialDemoState(snap, { seeded: true });

  assert.equal(st.phase, "coverage");
  assert.equal(st.topEdgeAssumption, "pending");
  assert.equal(st.analytical.uncoveredObjs.length, 2);

  // Leave unresolved stops guided comparison
  st = resolveTopEdgeCoverage(st, snap, false);
  assert.equal(st.phase, "coverage_stopped");
  assert.equal(st.pendingProposal, null);
  assert.equal(st.comparison, null);

  // Clarifying goal while unresolved still routes through coverage first
  st = chooseClarificationGoal(st, snap, "better_contact");
  assert.equal(st.phase, "coverage");

  // Assume insulation for this comparison proceeds, marks comparison assumption, leaves source uncovered
  st = resolveTopEdgeCoverage(st, snap, true);
  assert.equal(st.phase, "review");
  assert.equal(st.topEdgeAssumption, "assumed_insulated");
  st = applyDemoProposal(st);
  st = runDemoComparison(st);
  assert.equal(st.phase, "compared");
  assert.equal(st.comparison.topEdgeAssumed, true);
  approx(st.comparison.after.Q_W, 57.313433, 1e-3, "asymmetric comparison Q");
  assert.equal(snap.meta.counts.uncovered_exteriors, 2);
  assert.equal(snap.meta.counts.uncovered_edge_groups, 1);

  // Undo restores clean ready state
  st = undoDemoChange(st);
  assert.equal(st.phase, "ready");
  assert.equal(st.demoApplied, null);
  assert.equal(st.comparison, null);
});

test("WB-09: historical message calculation links resolve original immutable evidence", () => {
  const snap = makeWallSnapshot();
  let st = createInitialDemoState(snap, { seeded: true });

  // 1. Complete first comparison at h = 2000 -> 400.00 W
  st = applyDemoProposal(st);
  st = runDemoComparison(st);
  const msg400 = st.messages.findLast((m) => m.calculation?.kind === "comparison");
  assert.ok(msg400?.calculation?.id);
  const calc400Id = msg400.calculation.id;
  approx(msg400.calculation.primary.Q_W, 400.0, 1e-6, "400 W evidence");
  assert.equal(Object.isFrozen(msg400.calculation), true);

  // 2. Ask "Explain the current heat rate" WHILE the 2000 comparison is active
  //    Baseline message link must open 333.33 W, while Evidence panel Method opens active 400.00 W
  st = submitUserMessage(st, { message: "Explain the current heat rate", snapshot: snap });
  const msgBase = st.messages.findLast((m) => m.calculation?.kind === "baseline");
  assert.ok(msgBase?.calculation?.id);
  const calcBaseId = msgBase.calculation.id;

  const baseEv = resolveMessageCalculation(st, calcBaseId);
  approx(baseEv.primary.Q_W, 333.333333, 1e-4, "baseline message link during active comparison");
  const baseModal = buildMethodModalContent(snap, st, "K", baseEv);
  assert.ok(baseModal.html.includes("333.33 W"));
  assert.ok(!baseModal.html.includes("400.00 W"));

  const activePanelModal = buildMethodModalContent(snap, st, "K", null);
  assert.ok(activePanelModal.html.includes("400.00 W"));

  // 3. Enter "Set h to 1500" and decline -> active comparison clears, but 400 W link STILL opens 400 W
  st = submitUserMessage(st, { message: "Set h to 1500", snapshot: snap });
  assert.equal(st.comparison, null);
  st = declineDemoProposal(st);
  assert.equal(st.comparison, null);

  const ev400AfterDecline = resolveMessageCalculation(st, calc400Id);
  assert.ok(ev400AfterDecline);
  approx(ev400AfterDecline.primary.Q_W, 400.0, 1e-6, "400 W link after subsequent decline");
  const modal400AfterDecline = buildMethodModalContent(snap, st, "K", ev400AfterDecline);
  assert.ok(modal400AfterDecline.html.includes("400.00 W"));
  assert.ok(modal400AfterDecline.html.includes("20.00 K"));
  assert.ok(modal400AfterDecline.html.includes("Compared against source baseline (Rev6)"));

  // Evidence panel Method (explicitEvidence = null) now describes current baseline (333.33 W)
  const panelAfterDecline = buildMethodModalContent(snap, st, "K", null);
  assert.ok(panelAfterDecline.html.includes("333.33 W"));

  // 4. Complete a second comparison at h = 1500 -> 375.00 W
  //    Original 400 W link STILL opens 400 W; new 375 W link opens 375 W
  st = submitUserMessage(st, { message: "Set h to 1500", snapshot: snap });
  st = applyDemoProposal(st);
  st = runDemoComparison(st);
  const msg375 = st.messages.findLast((m) => m.calculation?.kind === "comparison");
  const calc375Id = msg375.calculation.id;
  assert.notEqual(calc375Id, calc400Id);

  const modal400After375 = buildMethodModalContent(
    snap,
    st,
    "K",
    resolveMessageCalculation(st, calc400Id),
  );
  assert.ok(modal400After375.html.includes("400.00 W"));
  assert.ok(modal400After375.html.includes("0.250000 K/W"));

  const modal375 = buildMethodModalContent(
    snap,
    st,
    "K",
    resolveMessageCalculation(st, calc375Id),
  );
  assert.ok(modal375.html.includes("375.00 W"));
  assert.ok(modal375.html.includes("25.00 K"));

  // 5. Temperature unit toggle (°C) converts absolute temperatures in historical evidence
  //    while keeping ΔT (20.00 K), R_total, and Q (400.00 W) unchanged
  const modal400C = buildMethodModalContent(
    snap,
    st,
    "°C",
    resolveMessageCalculation(st, calc400Id),
  );
  assert.ok(modal400C.html.includes("126.85 °C"));
  assert.ok(modal400C.html.includes("26.85 °C"));
  assert.ok(modal400C.html.includes("86.85 °C"));
  assert.ok(modal400C.html.includes("66.85 °C"));
  assert.ok(modal400C.html.includes("400.00 W"));
  assert.ok(modal400C.html.includes("20.00 K"));
});

test("WB-10: transition notice, current question, and asymmetric boundary assumptions persist", () => {
  // Reference wall transition clarity + currentQuestion distinct from sample objective
  const snapRef = makeWallSnapshot();
  let st = createInitialDemoState(snapRef, { seeded: true });
  assert.equal(st.currentQuestion, "Would doubling the joint conductance reduce heat loss?");

  st = applyDemoProposal(st);
  st = runDemoComparison(st);
  const calc1Id = st.messages.findLast((m) => m.calculation)?.calculation.id;

  // Replacing active comparison records explicit notice naming original baseline and clears active comparison
  st = submitUserMessage(st, { message: "Set h to 1500", snapshot: snapRef });
  assert.equal(st.comparison, null);
  assert.equal(st.currentQuestion, "Set h to 1500");
  assert.ok(resolveMessageCalculation(st, calc1Id), "historical evidence preserved across transition");

  const transitionNotice = st.messages.find(
    (m) => m.who === "notice" && m.text.includes("Cleared active comparison"),
  );
  assert.ok(transitionNotice, "conversation records explicit transition notice");
  assert.ok(transitionNotice.text.includes("source baseline Rev6"));
  assert.ok(transitionNotice.text.includes("1,000"));
  assert.ok(
    st.activity.some((a) => a.text.includes("Cleared active comparison")),
    "activity log records transition",
  );

  // Asymmetric wall retains original boundary assumptions distinctly on both baseline & comparison evidence
  const snapAsym = makeAsymmetricSnapshot();
  let ast = createInitialDemoState(snapAsym, { seeded: true });
  ast = submitUserMessage(ast, { message: "Explain the current heat rate", snapshot: snapAsym });
  const asymBaseCalc = ast.messages.findLast((m) => m.calculation?.kind === "baseline")?.calculation;
  assert.ok(asymBaseCalc);
  assert.equal(asymBaseCalc.assumptions.hasUnassignedEdge, true);
  assert.equal(asymBaseCalc.assumptions.topEdgeAssumed, false);
  assert.ok(asymBaseCalc.assumptions.boundaryBasis.includes("steady conduction formulation"));
  assert.ok(asymBaseCalc.assumptions.boundaryBasis.includes("not explicitly assigned insulation"));

  ast = resolveTopEdgeCoverage(ast, snapAsym, true);
  ast = applyDemoProposal(ast);
  ast = runDemoComparison(ast);
  const asymCompCalc = ast.messages.findLast((m) => m.calculation?.kind === "comparison")?.calculation;
  assert.ok(asymCompCalc);
  assert.equal(asymCompCalc.assumptions.hasUnassignedEdge, true);
  assert.equal(asymCompCalc.assumptions.topEdgeAssumed, true);
  assert.ok(asymCompCalc.assumptions.boundaryBasis.includes("not assigned insulation"));

  // Clearing active comparison later does NOT alter either historical boundary assumption record
  ast = submitUserMessage(ast, { message: "Set h to 900", snapshot: snapAsym });
  assert.equal(ast.comparison, null);
  assert.equal(
    resolveMessageCalculation(ast, asymBaseCalc.id).assumptions.topEdgeAssumed,
    false,
  );
  assert.equal(
    resolveMessageCalculation(ast, asymCompCalc.id).assumptions.topEdgeAssumed,
    true,
  );
});

test("WB-11 & WB-13: live renderer flags unverified prose without calculations and partial/refusal states", () => {
  const snap = makeWallSnapshot();
  const fakeEl = () => ({
    innerHTML: "",
    textContent: "",
    hidden: false,
    className: "",
    disabled: false,
    placeholder: "",
    title: "",
    scrollTop: 0,
    scrollHeight: 0,
    classList: {
      toggle() {},
      add() {},
      remove() {},
    },
    querySelector() {
      return null;
    },
    querySelectorAll() {
      return [];
    },
  });
  const dom = {
    rightTitle: fakeEl(),
    rightDemoPill: fakeEl(),
    activityBtn: fakeEl(),
    action: fakeEl(),
    chatFeed: fakeEl(),
    studyScroll: fakeEl(),
    assistantDock: fakeEl(),
    dockStatus: fakeEl(),
    dockStatusText: fakeEl(),
    stopBtn: fakeEl(),
    returnReviewBtn: fakeEl(),
    askInput: fakeEl(),
    sendBtn: fakeEl(),
    examplesBtn: fakeEl(),
    attachChip: fakeEl(),
    rightScroll: fakeEl(),
  };

  const mRef = extractAnalyticalModel(snap);
  const c2000 = compute1DConduction(mRef, 2000);
  const cBase = compute1DConduction(mRef, 1000);
  const sampleCalc = {
    id: "live-calc-1",
    kind: "comparison",
    label: "Hypothetical 1D steady estimate (r6: h = 1,000 → 2,000 W/(m²·K))",
    sourceRevision: 6,
    pctHeatRate: 20.0,
    assumptions: { hasUnassignedEdge: false, boundaryBasis: "Explicit adiabatic." },
    primary: c2000,
    baseline: cBase,
  };

  resetPanelRenderCache();
  renderStudyPane(dom, {
    snapshot: snap,
    index: null,
    tempUnit: "K",
    assistantMode: "live",
    demo: null,
    liveStatus: {
      config: { configured: true, model: "test/model", max_usd: 5.0, is_fixture: false },
      spending: { spent_usd: 0.001, provider_calls: 2, prompt_tokens: 100, completion_tokens: 20 },
    },
    liveSession: {
      authorized: true,
      conversationId: "conv-1",
      model: "test/model",
      status: "partial",
      busy: false,
      currentQuestion: "What about 1500 instead?",
      messages: [
        { who: "user", text: "What about 1500 instead?" },
        {
          who: "assistant",
          status: "answer_ready",
          text: "It increases by 20%.",
          calculations: [],
          hasNewCalculation: false,
        },
        {
          who: "assistant",
          status: "partial",
          termination: "length",
          truncated: true,
          text: "Doubling h raises Q to 400 W and",
          calculations: [sampleCalc],
          hasNewCalculation: true,
        },
        {
          who: "assistant",
          status: "refusal",
          termination: "content_filter",
          text: "The provider declined or filtered this response.",
          calculations: [],
          hasNewCalculation: false,
        },
      ],
      calculationsById: new Map([[sampleCalc.id, sampleCalc]]),
      activeCalcId: sampleCalc.id,
      activity: [],
      error: null,
    },
    feedVersion: 1,
  });

  // WB-13: "It increases by 20%." with no calculations shows explicit no-calculation/unverified note
  assert.ok(
    dom.chatFeed.innerHTML.includes("No new ThermalFEA calculation ran for this reply"),
    "unverified prose indicator must render whenever no new ThermalFEA calculation ran",
  );
  // WB-11: truncated partial reply displays explicit truncation pill AND preserves 400 W calculation
  assert.ok(dom.chatFeed.innerHTML.includes("Partial · truncated at token limit"));
  assert.ok(dom.chatFeed.innerHTML.includes("400.00 W"));
  assert.ok(dom.chatFeed.innerHTML.includes('data-calc-id="live-calc-1"'));
  // WB-11: refusal displays explicit provider refusal pill
  assert.ok(dom.chatFeed.innerHTML.includes("Provider refusal"));
  // WB-14: Live settings disclosure documents workspace-level BYOK limitation accurately
  const actionText = dom.action.innerHTML.replace(/\s+/g, " ");
  assert.ok(actionText.includes("dedicated OpenRouter account or workspace without configured BYOK"));
});

test("2B.1: Live settings, Activity observability, and truncation diagnostics distinguish unavailable from zero", () => {
  const snap = makeWallSnapshot();
  const fakeEl = () => ({
    innerHTML: "",
    textContent: "",
    hidden: false,
    className: "",
    disabled: false,
    placeholder: "",
    title: "",
    scrollTop: 0,
    scrollHeight: 0,
    classList: {
      toggle() {},
      add() {},
      remove() {},
    },
    querySelector() {
      return null;
    },
    querySelectorAll() {
      return [];
    },
  });
  const dom = {
    rightTitle: fakeEl(),
    rightDemoPill: fakeEl(),
    activityBtn: fakeEl(),
    action: fakeEl(),
    chatFeed: fakeEl(),
    studyScroll: fakeEl(),
    assistantDock: fakeEl(),
    dockStatus: fakeEl(),
    dockStatusText: fakeEl(),
    stopBtn: fakeEl(),
    returnReviewBtn: fakeEl(),
    askInput: fakeEl(),
    sendBtn: fakeEl(),
    examplesBtn: fakeEl(),
    attachChip: fakeEl(),
    rightScroll: fakeEl(),
  };

  const liveStatus = {
    config: {
      configured: true,
      key_present: true,
      model: "anthropic/claude-opus-5.5",
      max_usd: 2.0,
      max_output_tokens: 4096,
      reasoning_effort: "medium",
      is_fixture: false,
    },
    spending: {
      spent_usd: 0.0033,
      provider_calls: 2,
      prompt_tokens: 550,
      completion_tokens: 820,
      reasoning_tokens: 610,
    },
  };
  const liveSession = {
    authorized: true,
    conversationId: "conv-2b1",
    model: "anthropic/claude-opus-5.5",
    status: "partial",
    busy: false,
    currentQuestion: "Would doubling h reduce heat loss?",
    messages: [
      {
        who: "assistant",
        status: "partial",
        termination: "length",
        truncated: true,
        truncationNotice:
          "Response truncated (finish_reason=length): used 700 of 700 max output tokens (100.0%) including 610 reasoning tokens, 90 non-reasoning.",
        text: "Doubling conductance raises heat loss because",
        calculations: [],
        hasNewCalculation: false,
      },
    ],
    calculationsById: new Map(),
    activeCalcId: null,
    activity: [
      {
        kind: "provider",
        model: "anthropic/claude-opus-5.5",
        description: "Generated response",
        finish_reason: "length",
        outcome: "length",
        elapsed_ms: 1420.5,
        prompt_tokens: 350,
        completion_tokens: 700,
        reasoning_tokens: 610,
        non_reasoning_completion_tokens: 90,
        max_output_tokens: 700,
        output_utilization_pct: 100.0,
        cost_usd: 0.0025,
      },
      {
        kind: "provider",
        model: "openai/non-reasoning-test",
        description: "Generated response",
        finish_reason: "stop",
        outcome: "stop",
        elapsed_ms: 210.0,
        prompt_tokens: 200,
        completion_tokens: 120,
        reasoning_tokens: null,
        non_reasoning_completion_tokens: null,
        max_output_tokens: 4096,
        output_utilization_pct: 2.9,
        cost_usd: null,
      },
    ],
    error: null,
  };

  resetPanelRenderCache();
  renderStudyPane(dom, {
    snapshot: snap,
    index: null,
    tempUnit: "K",
    assistantMode: "live",
    demo: null,
    liveStatus,
    liveSession,
    feedVersion: 1,
  });

  // Live settings & spending displays effective max output tokens and reasoning effort
  assert.ok(dom.action.innerHTML.includes("Max output tokens"));
  assert.ok(dom.action.innerHTML.includes("4,096"));
  assert.ok(dom.action.innerHTML.includes("Reasoning effort"));
  assert.ok(dom.action.innerHTML.includes("medium"));
  // Truncation diagnostic rendered inside assistant bubble
  assert.ok(dom.chatFeed.innerHTML.includes("truncation-note"));
  assert.ok(dom.chatFeed.innerHTML.includes("610 reasoning tokens"));

  // Activity modal reports all 10 observability fields and keeps unavailable distinct from 0
  const actModal = buildActivityModalContent(null, snap, {
    assistantMode: "live",
    liveSession,
    liveStatus,
  });
  assert.ok(actModal.html.includes("anthropic/claude-opus-5.5"));
  assert.ok(actModal.html.includes("1420.5 ms"));
  assert.ok(actModal.html.includes("$0.0025"));
  assert.ok(actModal.html.includes("Input: 350 · Output: 700 / 700 (100.0%)"));
  assert.ok(actModal.html.includes("Reasoning: 610 · Non-reasoning: 90"));
  assert.ok(actModal.html.includes("length"));
  // Second call without reasoning metadata displays Unavailable and Unknown cost (never 0 / $0.00)
  assert.ok(actModal.html.includes("openai/non-reasoning-test"));
  assert.ok(actModal.html.includes("Reasoning: Unavailable · Non-reasoning: Unavailable"));
  assert.ok(actModal.html.includes("Unknown"));
  assert.ok(actModal.html.includes("Input: 200 · Output: 120 / 4,096 (2.9%)"));
});

test("2B.2 B1: safe Markdown renderer formats tables/lists/code and blocks HTML, links, images, and UI actions", () => {
  const md = [
    "### Baseline wall summary",
    "",
    "Heat rate is **333.33 W** using `Q = ΔT / R_total` (*1D steady*).",
    "",
    "| Case | Heat rate | Joint temperature drop |",
    "| --- | ---: | ---: |",
    "| Source wall | 333.33 W | 33.33 K |",
    "| Double HotSlab (derived) | 250.00 W | 25.00 K |",
    "| Equivalent h = 500 trial | 250.00 W | 50.00 K |",
    "",
    "- First item with **bold**",
    "- Second item with `h = 500 W/(m²·K)`",
    "",
    "1. Ordered one",
    "2. Ordered two",
  ].join("\n");

  const html = renderSafeMarkdown(md);
  assert.ok(html.includes('<h5 class="md-h md-h3">Baseline wall summary</h5>'));
  assert.ok(html.includes("<strong>333.33 W</strong>"));
  assert.ok(html.includes("<code>Q = ΔT / R_total</code>"));
  assert.ok(html.includes("<em>1D steady</em>"));
  assert.ok(html.includes('<div class="md-table-wrap"><table class="md-table">'));
  assert.ok(html.includes("<td>Double HotSlab (derived)</td>"));
  assert.ok(html.includes('<ul class="md-list">'));
  assert.ok(html.includes('<ol class="md-list">'));

  // Hostile HTML / XSS / active link / image / UI button injection
  const hostile = [
    '<script>alert("xss")</script>',
    '<img src="https://evil.example/x.png" onerror="alert(1)">',
    '<a href="javascript:alert(1)">click</a>',
    '[External link](https://evil.example/phish)',
    '![Remote image](https://evil.example/pic.png)',
    '<button data-action="open-method" data-calc-id="x">Spoofed</button>',
  ].join("\n\n");
  const safeHtml = renderSafeMarkdown(hostile);
  assert.ok(!/<script\b/i.test(safeHtml), "must not emit <script>");
  assert.ok(!/<img\b/i.test(safeHtml), "must not emit <img>");
  assert.ok(!/<a\b/i.test(safeHtml), "must not emit active <a> links");
  assert.ok(!/<button\b/i.test(safeHtml), "must not emit <button>");
  assert.ok(!/<[^>]*\bonerror=/i.test(safeHtml), "must not emit event handler attributes");
  assert.ok(!/<[^>]*\bdata-action=/i.test(safeHtml), "must not emit Workbench UI attributes");
  assert.ok(safeHtml.includes("&lt;script&gt;"));
  assert.ok(safeHtml.includes("External link"));
  assert.ok(safeHtml.includes("[image omitted: Remote image]"));

  // Truncated / unclosed Markdown degrades safely without throwing
  const truncated = "### Partial\n\n| A | B |\n| --- | --- |\n| 1 | **unclosed `code\n```js\nconst x = 1;";
  const truncHtml = renderSafeMarkdown(truncated);
  assert.ok(truncHtml.includes("Partial"));
  assert.ok(truncHtml.includes("const x = 1;"));
});

test("2B.2 B3-B7: grouped Activity modal, recovery badge, basis attribution, and Input context render accurately", () => {
  const snap = makeWallSnapshot();
  const mRef = extractAnalyticalModel(snap);
  const c500 = compute1DConduction(mRef, 500);
  const cBase = compute1DConduction(mRef, 1000);
  const equivCalc = {
    id: "live-calc-500",
    kind: "comparison",
    label: "Hypothetical 1D steady estimate (r6: h = 1,000 → 500 W/(m²·K))",
    executedCase: "ThermalFEA · Joint trial only · h = 500 W/(m²·K) · Both slabs 10 mm",
    assistantBasisNote:
      "Used h = 500 W/(m²·K) to verify total wall R = 0.40 K/W and Q = 250 W for doubled HotSlab; joint drop is 25 K for the thicker slab vs. 50 K in this joint trial.",
    sourceRevision: 6,
    pctHeatRate: -25.0,
    inputs: {
      leftPart: mRef.leftPart,
      rightPart: mRef.rightPart,
      contactName: mRef.contact.name,
      area_m2: mRef.area_m2,
      height_m: mRef.height_m,
      depth_m: mRef.depth_m,
      T_left_K: mRef.T_left_K,
      T_right_K: mRef.T_right_K,
      T_hot_K: mRef.T_hot_K,
      T_cold_K: mRef.T_cold_K,
      uncoveredCount: 0,
      uncoveredEdgeGroups: 0,
    },
    assumptions: { hasUnassignedEdge: false, boundaryBasis: "Explicit adiabatic." },
    primary: c500,
    baseline: cBase,
  };

  // B5: Method modal & literal executed case + Joint temperature drop + assistant attribution
  const methodModal = buildMethodModalContent(snap, null, "K", equivCalc);
  assert.ok(methodModal.html.includes("ThermalFEA · Joint trial only · h = 500 W/(m²·K) · Both slabs 10 mm"));
  assert.ok(methodModal.html.includes("Assistant-stated applicability:"));
  assert.ok(methodModal.html.includes("Joint temperature drop"));
  assert.ok(methodModal.html.includes("50.00 K"));

  const trace = {
    request_id: "req-2b2-1",
    question: "Can you verify that 250 W result with ThermalFEA's tool?",
    attached_object: null,
    sample_key: "wall",
    model_name: "Reference wall",
    source_revision: 6,
    models_reported: ["offline-fixture/simulated-openrouter"],
    status: "answer_ready",
    termination: "stop",
    error: null,
    limit_notice: null,
    incomplete: false,
    limits: { max_provider_calls: 3, max_tool_calls: 4 },
    counts: {
      provider_calls: 3,
      tool_attempts: 4,
      tool_succeeded: 3,
      tool_rejected: 1,
      tool_skipped: 0,
    },
    summary: {
      provider_time_ms: 22280.0,
      tool_time_ms: 4.5,
      question_elapsed_ms: 22290.0,
      prompt_tokens: 7145,
      prompt_tokens_calls: 3,
      completion_tokens: 1290,
      completion_tokens_calls: 3,
      reasoning_tokens: 112,
      reasoning_tokens_calls: 1,
      non_reasoning_completion_tokens: 42,
      non_reasoning_calls: 1,
      cost_usd: 0.0058,
      cost_known_calls: 3,
      cost_complete: true,
      cost_approximate: true,
    },
    cumulative_input_context: {
      total_bytes: 12000,
      reported_prompt_tokens: 7145,
      note: "Cumulative input processed across 3 provider call(s). Repeated context counts on each call where sent; this is not context-window occupancy.",
      categories: [
        { key: "system_instructions", label: "System instructions", bytes: 3000, share_pct: 25.0, estimated_tokens: 1786 },
        { key: "current_tool_results", label: "Current tool results", bytes: 4500, share_pct: 37.5, estimated_tokens: 2679 },
      ],
    },
    invocations: [
      {
        invocation_index: 1,
        model: "offline-fixture/simulated-openrouter",
        finish_reason: "tool_calls",
        elapsed_ms: 4100.0,
        prompt_tokens: 1488,
        completion_tokens: 154,
        reasoning_tokens: 112,
        non_reasoning_completion_tokens: 42,
        max_output_tokens: 4096,
        output_utilization_pct: 3.8,
        cost_usd: 0.0009,
        input_context: {
          reported_prompt_tokens: 1488,
          total_bytes: 4000,
          method_note: "Estimated share by serialized UTF-8 byte size.",
          categories: [
            {
              key: "system_instructions",
              label: "System instructions",
              bytes: 1000,
              share_pct: 25.0,
              estimated_tokens: 372,
              description: "Hidden prompt omitted.",
              preview: null,
              preview_omitted: true,
            },
            {
              key: "current_question",
              label: "Current question",
              bytes: 200,
              share_pct: 5.0,
              estimated_tokens: 74,
              description: "Engineer question",
              preview: "Can you verify that 250 W result?",
              preview_omitted: false,
            },
          ],
        },
        tool_attempts: [
          {
            attempt_index: 2,
            invocation_index: 1,
            tool: "compare_joint",
            status: "rejected",
            ok: false,
            elapsed_ms: 0.5,
            summary: "Unknown joint_id",
            submitted_args: { joint_id: "r6" },
            omitted_args: ["h_W_m2K", "basis_note"],
            unknown_keys: [],
            result_lines: ["Validation error: Unknown joint_id 'r6'."],
            result_preview: '{"ok": false}',
            calculation_id: null,
            recovery: {
              status: "corrected",
              by_attempt_index: 3,
              summary: "Followed by valid call #3 (joint_id: 'r6' → 'c_joint').",
            },
          },
          {
            attempt_index: 4,
            invocation_index: 1,
            tool: "compare_joint",
            status: "ok",
            ok: true,
            elapsed_ms: 1.2,
            summary: "Joint trial h = 500",
            submitted_args: { joint_id: "c_joint", h_W_m2K: 500 },
            omitted_args: [],
            unknown_keys: [],
            result_lines: ["Heat rate: 250.00 W", "Joint temperature drop: 50.00 K"],
            result_preview: '{"ok": true}',
            calculation_id: "live-calc-500",
            recovery: null,
          },
        ],
      },
    ],
  };

  const actModal = buildActivityModalContent(null, snap, {
    assistantMode: "live",
    focusRequestId: "req-2b2-1",
    liveStatus: {
      config: { is_fixture: true, max_provider_calls_per_ask: 3, max_tool_calls_per_ask: 4 },
      spending: { spent_usd: 0.01, provider_calls: 5, prompt_tokens: 9000, completion_tokens: 1500 },
    },
    liveSession: {
      isFixture: true,
      traces: [trace],
      activity: [],
    },
  });

  // B3/B4/B6/B7 checks on grouped Activity modal HTML
  assert.ok(actModal.html.includes("Current conversation:"));
  assert.ok(actModal.html.includes("Cumulative server total"));
  assert.ok(actModal.html.includes("3/3 model calls"));
  assert.ok(actModal.html.includes("4/4 tool attempts"));
  assert.ok(actModal.html.includes("1 rejected"));
  assert.ok(actModal.html.includes("22.28 s provider time"));
  assert.ok(actModal.html.includes("≈ $0.0058"));
  assert.ok(actModal.html.includes("112 reported (1 of 3 calls)"));
  assert.ok(actModal.html.includes("Followed by valid call #3"));
  assert.ok(actModal.html.includes("Omitted defaults:"));
  assert.ok(actModal.html.includes('data-calc-id="live-calc-500"'));
  assert.ok(actModal.html.includes("Omitted — Hidden prompt omitted."));
  assert.ok(actModal.html.includes("not context-window occupancy"));
});

test("2B.2 closeout: server token partial coverage and stopped-question incomplete Activity record", () => {
  const snap = makeWallSnapshot();
  const stoppedTrace = {
    request_id: "req-stopped-local",
    question: "Analyze the asymmetric wall",
    attached_object: null,
    sample_key: "wall",
    model_name: "Reference wall",
    source_revision: 6,
    models_reported: ["offline-fixture/thermal-wall-sim"],
    status: "stopped",
    termination: "stopped_client_abort",
    error:
      "Stopped while waiting for provider response; final server diagnostics were unavailable. Upstream execution or billing may still have occurred.",
    limit_notice: null,
    incomplete: true,
    limits: { max_provider_calls: 3, max_tool_calls: 4 },
    counts: {
      provider_calls: 0,
      tool_attempts: 0,
      tool_succeeded: 0,
      tool_rejected: 0,
      tool_skipped: 0,
    },
    summary: {
      provider_time_ms: null,
      tool_time_ms: null,
      question_elapsed_ms: 1450,
      prompt_tokens: null,
      prompt_tokens_calls: 0,
      completion_tokens: null,
      completion_tokens_calls: 0,
      reasoning_tokens: null,
      reasoning_tokens_calls: 0,
      non_reasoning_completion_tokens: null,
      non_reasoning_calls: 0,
      cost_usd: null,
      cost_known_calls: 0,
      cost_complete: false,
      cost_approximate: false,
    },
    cumulative_input_context: null,
    invocations: [],
  };

  const actModal = buildActivityModalContent(null, snap, {
    assistantMode: "live",
    focusRequestId: "req-stopped-local",
    liveStatus: {
      config: { is_fixture: true, max_provider_calls_per_ask: 3, max_tool_calls_per_ask: 4 },
      spending: {
        spent_usd: 0.0005,
        provider_calls: 2,
        prompt_tokens: 300,
        prompt_tokens_calls: 1,
        completion_tokens: 100,
        completion_tokens_calls: 1,
        reasoning_tokens: 60,
        reasoning_tokens_calls: 1,
      },
    },
    liveSession: {
      isFixture: true,
      traces: [stoppedTrace],
      activity: [],
    },
  });

  // Incomplete coverage clearly identified in Cumulative server total
  assert.ok(actModal.html.includes("300 reported (1 of 2 calls) input"));
  assert.ok(actModal.html.includes("100 reported (1 of 2 calls) completion"));
  assert.ok(actModal.html.includes("60 reported (1 of 2 calls) reasoning"));
  // Stopped question retains incomplete Activity record with honest unavailable diagnostics
  assert.ok(actModal.html.includes("Stopped before final server diagnostics"));
  assert.ok(actModal.html.includes("1.45 s elapsed"));
  assert.ok(actModal.html.includes("Stopped locally while waiting for the server"));
  assert.ok(!actModal.html.includes("No provider calls were dispatched for this question."));
});

test("2C.0 C18: Agent Inspector depends strictly on structured records, never assistant prose or selection", () => {
  const snap = makeWallSnapshot();
  const fakeEl = () => ({
    innerHTML: "",
    textContent: "",
    hidden: false,
    className: "",
    disabled: false,
    classList: { toggle() {}, add() {}, remove() {} },
    setAttribute() {},
  });

  const trace = {
    request_id: "req-c18",
    question: "Compare h = 500 equivalent joint conductance",
    attached_objects: [{ id: "obj-hot", name: "HotSlab", group: "Parts" }],
    source_revision: 6,
    models_reported: ["offline-fixture/thermal-wall-sim"],
    status: "answer_ready",
    termination: "stop",
    incomplete: false,
    limits: { max_provider_calls: 3, max_tool_calls: 4, repeated_failure_guard: 3 },
    counts: {
      provider_calls: 2,
      tool_attempts: 2,
      tool_succeeded: 1,
      tool_rejected: 1,
      tool_skipped: 0,
    },
    profile_snapshot: {
      profile_id: "prof-a",
      name: "Eval A",
      revision: 1,
      settings: {
        gateway: "openrouter",
        model: "offline-fixture/thermal-wall-sim",
        max_output_tokens: 4096,
        history_mode: "full",
        max_provider_calls_per_ask: 3,
        max_tool_calls_per_ask: 4,
        repeated_failure_guard: 3,
      },
    },
    history_projection: {
      history_mode: "full",
      total_prior_questions: 1,
      included_count: 1,
      excluded_count: 0,
      included_question_ids: ["req-prior"],
      excluded_questions: [],
    },
    events: [
      { seq: 1, type: "question_accepted", elapsed_ms: 0.1, payload: { model: "offline-fixture/thermal-wall-sim" } },
      { seq: 2, type: "provider_started", elapsed_ms: 1.0, invocation_index: 1, payload: {} },
      { seq: 3, type: "tool_rejected", elapsed_ms: 2.0, invocation_index: 1, call_id: "c1", payload: { tool: "compare_joint" } },
      { seq: 4, type: "question_completed", elapsed_ms: 5.0, payload: { status: "answer_ready" } },
    ],
    summary: {
      provider_time_ms: 120.5,
      tool_time_ms: 3.2,
      question_elapsed_ms: 125.0,
      prompt_tokens: 1488,
      prompt_tokens_calls: 2,
      completion_tokens: 400,
      completion_tokens_calls: 2,
      reasoning_tokens: 112,
      reasoning_tokens_calls: 2,
      non_reasoning_completion_tokens: 288,
      non_reasoning_calls: 2,
      cost_usd: 0.0023,
      cost_known_calls: 2,
      cost_complete: true,
      cost_approximate: true,
    },
    invocations: [
      {
        invocation_index: 1,
        model: "offline-fixture/thermal-wall-sim",
        requested_model: "offline-fixture/thermal-wall-sim",
        finish_reason: "tool_calls",
        elapsed_ms: 60.0,
        prompt_tokens: 700,
        completion_tokens: 150,
        reasoning_tokens: 50,
        non_reasoning_completion_tokens: 100,
        cost_usd: 0.001,
        input_context: {
          reported_prompt_tokens: 700,
          total_bytes: 2800,
          categories: [{ key: "system_instructions", label: "System instructions", bytes: 1400, share_pct: 50.0, estimated_tokens: 350 }],
          previews: [],
        },
        tool_attempts: [
          {
            attempt_index: 1,
            invocation_index: 1,
            tool: "compare_joint",
            status: "rejected",
            elapsed_ms: 0.5,
            submitted_args: { h_W_m2K: 500, joint_id: "r6" },
            omitted_defaults: [],
            unsupported_keys: [],
            error_message: "Unknown joint_id 'r6'",
            result_lines: [],
            recovery: { status: "corrected", label: "Followed by valid call #2" },
          },
        ],
      },
    ],
  };

  const calc = {
    id: "live-calc-c18",
    kind: "comparison",
    executedCase: "ThermalFEA · Joint trial only · h = 500 W/(m²·K) · Both slabs 10 mm",
    sourceRevision: 6,
    primary: { h_W_m2K: 500, Q_W: 250.0, dT_joint_K: 50.0, R_total_K_W: 0.4 },
    baseline: { h_W_m2K: 1000, Q_W: 333.3333, dT_joint_K: 33.3333, R_total_K_W: 0.3 },
  };

  const makeState = (proseText, selectedId) => ({
    snapshot: snap,
    selectedId,
    tempUnit: "K",
    assistantMode: "live",
    liveStatus: {
      authorized: true,
      config: { configured: true, credentials_ready: true, model: "offline-fixture/thermal-wall-sim", is_fixture: true },
      active_profile: trace.profile_snapshot,
      tool_catalog: {
        schema_version: "workbench-tools/1",
        catalog_sha256: "abc123",
        tools: [{ name: "inspect_wall", authority_class: "read_only", units: "SI", description: "Read wall", defaults: {} }],
      },
      usage: {
        active_mode: "simulated",
        real: { provider_calls: 0, reported_usd: 0, interrupted_questions: 0, unobserved_in_flight_calls: 0 },
        simulated: { provider_calls: 2, reported_usd: 0.0023, prompt_tokens: 1488, completion_tokens: 400, interrupted_questions: 0, unobserved_in_flight_calls: 0 },
      },
      spending: { spent_usd: 0.0023, provider_calls: 2, spending_policy: "advisory_owner_managed" },
      profiles_state: { ok: true, corrupt: false, profiles: [trace.profile_snapshot] },
    },
    liveSession: {
      authorized: true,
      conversationId: "conv-c18",
      model: "offline-fixture/thermal-wall-sim",
      isFixture: true,
      busy: false,
      messages: [
        { who: "user", text: trace.question },
        { who: "assistant", text: proseText, calculations: [calc], trace },
      ],
      calculationsById: new Map([[calc.id, calc]]),
      traces: [trace],
      activity: [],
    },
    inspector: {
      open: true,
      expanded: false,
      tab: "Overview",
      selectedRequestId: "req-c18",
      selectedEventSeq: null,
      liveEvents: trace.events,
      profiles: [trace.profile_snapshot],
      profileCorruptError: null,
      draftProfileId: "prof-a",
      draftForm: null,
      dirtyDraft: false,
      contextPreview: null,
      exportPreview: null,
    },
  });

  const renderAllTabs = (prose, selectedId) => {
    const out = {};
    for (const t of INSPECTOR_TABS) {
      const el = fakeEl();
      const st = makeState(prose, selectedId);
      st.inspector.tab = t.id;
      renderAgentInspector(el, st);
      out[t.id] = el.innerHTML;
    }
    return out;
  };

  const baselineHtml = renderAllTabs(
    "The equivalent h = 500 joint trial gives Q = 250 W and 50 K joint drop.",
    "obj-hot",
  );
  const mutatedHtml = renderAllTabs(
    "COMPLETELY FABRICATED PROSE: heat rate is 99999 W, tool failed 42 times, cost $999.00!",
    "obj-cold",
  );

  for (const t of INSPECTOR_TABS) {
    assert.equal(
      mutatedHtml[t.id],
      baselineHtml[t.id],
      `Inspector tab '${t.id}' must be strictly invariant to assistant prose and viewport selection`,
    );
    assert.ok(
      !mutatedHtml[t.id].includes("FABRICATED PROSE"),
      `Inspector tab '${t.id}' must never parse or echo unverified prose`,
    );
  }
  assert.ok(baselineHtml.Execution.includes("provider_started"));
  assert.ok(baselineHtml.Execution.includes("tool_rejected"));
  assert.ok(baselineHtml.Tools.includes("compare_joint"));
  assert.ok(baselineHtml.Usage.includes("0.0023"));
});

test("2C.0: Multi-reference chips, advisory spending non-blocking Send, and Source QN link", () => {
  const snap = makeWallSnapshot();
  const fakeEl = () => ({
    innerHTML: "",
    textContent: "",
    hidden: false,
    className: "",
    disabled: false,
    placeholder: "",
    title: "",
    scrollTop: 0,
    scrollHeight: 0,
    classList: { toggle() {}, add() {}, remove() {} },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  });
  const dom = {
    rightTitle: fakeEl(),
    rightDemoPill: fakeEl(),
    activityBtn: fakeEl(),
    clearConvBtn: fakeEl(),
    action: fakeEl(),
    chatFeed: fakeEl(),
    studyScroll: fakeEl(),
    assistantDock: fakeEl(),
    dockStatus: fakeEl(),
    dockStatusText: fakeEl(),
    stopBtn: fakeEl(),
    returnReviewBtn: fakeEl(),
    askInput: fakeEl(),
    sendBtn: fakeEl(),
    examplesBtn: fakeEl(),
    attachChip: fakeEl(),
    refChips: fakeEl(),
    rightScroll: fakeEl(),
    readout: fakeEl(),
  };

  const m = extractAnalyticalModel(snap);
  const calc = {
    id: "live-calc-q1",
    kind: "comparison",
    label: "ThermalFEA · Joint trial only · h = 2,000 W/(m²·K)",
    sourceRevision: 6,
    sourceQuestionId: "req-1",
    sourceQuestionOrder: 1,
    pctHeatRate: 20.0,
    inputs: {
      leftPart: m.leftPart,
      rightPart: m.rightPart,
      T_hot_K: m.T_hot_K,
      T_cold_K: m.T_cold_K,
      area_m2: m.area_m2,
      uncoveredCount: 0,
      uncoveredEdgeGroups: 0,
    },
    assumptions: { hasUnassignedEdge: false, boundaryBasis: "Explicit adiabatic." },
    primary: compute1DConduction(m, 2000),
    baseline: compute1DConduction(m, 1000),
  };

  resetPanelRenderCache();
  const st = {
    snapshot: snap,
    index: null,
    selectedId: "obj-cold",
    tempUnit: "K",
    assistantMode: "live",
    demo: null,
    attachedObjects: [
      { id: "obj-hot", name: "HotSlab", group: "Parts" },
      { id: "obj-joint", name: "Joint", group: "Contacts" },
    ],
    liveStatus: {
      config: { configured: true, credentials_ready: true, model: "vendor/m", is_fixture: false },
      spending: {
        spending_policy: "advisory_owner_managed",
        spent_usd: 0.002,
        unknown_charge: true,
        provider_calls: 1,
      },
    },
    liveSession: {
      authorized: true,
      conversationId: "conv-multi",
      model: "vendor/m",
      status: "answer_ready",
      busy: false,
      messages: [
        { who: "user", text: "Compare these two", attachedNames: ["HotSlab", "Joint"] },
      ],
      calculationsById: new Map([[calc.id, calc]]),
      activeCalcId: calc.id,
      traces: [{ request_id: "req-1", invocations: [{ tool_attempts: [{ calculation_id: calc.id }] }] }],
      activity: [],
      error: null,
    },
    feedVersion: 1,
  };

  renderStudyPane(dom, st);
  assert.equal(dom.sendBtn.disabled, false);
  assert.ok(dom.refChips.innerHTML.includes("HotSlab"));
  assert.ok(dom.refChips.innerHTML.includes("Joint"));
  assert.ok(dom.chatFeed.innerHTML.includes("HotSlab"));
  assert.ok(dom.chatFeed.innerHTML.includes("Joint"));

  renderReadout(dom, st);
  assert.ok(dom.readout.innerHTML.includes("Source Q1"));
});

test("2C.0.1 WB-19: frontend review-to-apply blocks unsaved edits and freezes exact reviewed config", () => {
  const savedA = {
    profile_id: "prof-a",
    name: "Profile A",
    revision: 1,
    settings_fingerprint: "a".repeat(64),
    settings: {
      gateway: "openrouter",
      model: "vendor-a/model-a",
      reasoning_effort: "low",
      max_output_tokens: 4096,
      history_mode: "full",
      recent_exchanges: 6,
      retain_prior_tool_payloads: false,
      max_provider_calls_per_ask: 3,
      max_tool_calls_per_ask: 4,
      repeated_failure_guard: 3,
      context_capacity_tokens: 32000,
      advisory_cost_warning_usd: 2.0,
    },
  };

  // WB19-01: Edit saved Profile A's model to B without saving -> blocked, cannot silently use A
  const editedModelForm = {
    profile_id: "prof-a",
    revision: 1,
    name: "Profile A",
    settings: { ...savedA.settings, model: "vendor-b/model-b" },
  };
  assert.equal(hasUnsavedProfileChanges(editedModelForm, savedA), true);
  const res01 = buildReviewApplyPlan(editedModelForm, [savedA]);
  assert.equal(res01.ok, false);
  assert.equal(res01.reason, "unsaved_edits");

  // WB19-02: Same model ID, changed effort / history policy / limits without saving -> blocked
  const editedParamsForm = {
    profile_id: "prof-a",
    revision: 1,
    name: "Profile A",
    settings: {
      ...savedA.settings,
      reasoning_effort: "high",
      history_mode: "recent",
      recent_exchanges: 2,
      max_provider_calls_per_ask: 8,
      max_tool_calls_per_ask: 12,
    },
  };
  assert.equal(hasUnsavedProfileChanges(editedParamsForm, savedA), true);
  const res02 = buildReviewApplyPlan(editedParamsForm, [savedA]);
  assert.equal(res02.ok, false);
  assert.equal(res02.reason, "unsaved_edits");

  // WB19-06: Saved profile matching form produces frozen review plan & exact bound payload
  const unchangedForm = {
    profile_id: "prof-a",
    revision: 1,
    name: "Profile A",
    settings: { ...savedA.settings },
  };
  const res06 = buildReviewApplyPlan(unchangedForm, [savedA]);
  assert.equal(res06.ok, true);
  assert.equal(res06.plan.mode, "saved");
  assert.equal(res06.plan.revision, 1);
  assert.equal(res06.plan.settings_fingerprint, "a".repeat(64));
  const payloadSaved = buildApplyRequestPayload(res06.plan, {
    clearConversation: false,
    expectedActiveVersion: 2,
    conversationId: "conv-1",
  });
  assert.deepEqual(payloadSaved, {
    profile_id: "prof-a",
    expected_profile_revision: 1,
    expected_settings_fingerprint: "a".repeat(64),
    clear_conversation: false,
    expected_active_version: 2,
    conversation_id: "conv-1",
  });

  // WB19-07: Ad hoc configuration (profile_id empty) produces exact reviewed ad_hoc_settings.
  // 2C.0.2 (WB-23): a true retention request is blocked at review; false is the only
  // supported value and is carried exactly.
  const adHocTrue = buildReviewApplyPlan(
    {
      profile_id: "",
      revision: null,
      name: "Ad Hoc Trial",
      settings: { ...savedA.settings, model: "vendor-c/model-c", retain_prior_tool_payloads: true },
    },
    [savedA],
  );
  assert.equal(adHocTrue.ok, false);
  assert.equal(adHocTrue.reason, "unsupported_setting");
  assert.equal(adHocTrue.field, "retain_prior_tool_payloads");
  const adHocForm = {
    profile_id: "",
    revision: null,
    name: "Ad Hoc Trial",
    settings: {
      ...savedA.settings,
      model: "vendor-c/model-c",
      retain_prior_tool_payloads: false,
    },
  };
  const res07 = buildReviewApplyPlan(adHocForm, [savedA]);
  assert.equal(res07.ok, true);
  assert.equal(res07.plan.mode, "ad_hoc");
  const payloadAdHoc = buildApplyRequestPayload(res07.plan, {
    clearConversation: true,
    expectedActiveVersion: 2,
    conversationId: "conv-1",
  });
  assert.equal(payloadAdHoc.ad_hoc_settings.model, "vendor-c/model-c");
  assert.equal(payloadAdHoc.ad_hoc_settings.retain_prior_tool_payloads, false);
  assert.equal(payloadAdHoc.clear_conversation, true);
  assert.equal("profile_id" in payloadAdHoc, false);
});

test("2C.0.1 WB-20: unified conversation reset wipes all previews/drafts/buffers and rejects stale async results", () => {
  const populated = {
    tempUnit: "°C",
    snapshot: { meta: { model_name: "Two slabs" } },
    feedVersion: 4,
    conversationEpoch: 2,
    attachedId: "obj-hot",
    attachedName: "HotSlab",
    attachedObjects: [
      { id: "obj-hot", name: "HotSlab" },
      { id: "obj-joint", name: "Joint" },
    ],
    liveSession: {
      ...createEmptyLiveSession(),
      authorized: true,
      conversationId: "conv-old",
      snapshotHandle: "snap-h1",
      sampleKey: "wall",
      model: "vendor-a/model-a",
      isFixture: true,
      status: "answer_ready",
      currentQuestion: "Old question",
      messages: [{ who: "user", text: "Old question" }],
      calculationsById: new Map([["live-calc-1", { id: "live-calc-1" }]]),
      activeCalcId: "live-calc-1",
      activity: [{ kind: "tool" }],
      traces: [{ request_id: "req-old" }],
      error: "Old error",
    },
    inspector: {
      ...createEmptyInspectorState(),
      mode: "dock",
      tab: "Context",
      selectedRequestId: "req-old",
      selectedEventSeq: 12,
      liveEvents: [{ seq: 12, type: "question_completed" }],
      liveEventSeq: 12,
      contextPreview: { total_bytes: 5000, question: "Old question" },
      exportPreview: { schema: "thermalfea-investigation/1", questions: [{ question_id: "req-old" }] },
    },
  };

  // WB20-01: Independent Clear wipes every conversation field & preview while keeping auth/prefs
  const clearPatch = buildConversationResetPatch(populated, {
    kind: "clear",
    conversationId: "conv-new-1",
    activeProfile: { settings: { model: "vendor-a/model-a" } },
  });
  const afterClear = { ...populated, ...clearPatch };
  assert.equal(afterClear.liveSession.authorized, true);
  assert.equal(afterClear.liveSession.conversationId, "conv-new-1");
  assert.equal(afterClear.liveSession.messages.length, 0);
  assert.equal(afterClear.liveSession.traces.length, 0);
  assert.equal(afterClear.liveSession.activity.length, 0);
  assert.equal(afterClear.liveSession.calculationsById.size, 0);
  assert.equal(afterClear.liveSession.activeCalcId, null);
  assert.equal(afterClear.liveSession.error, null);
  assert.equal(afterClear.attachedObjects.length, 0);
  assert.equal(afterClear.attachedId, null);
  assert.equal(afterClear.attachedName, null);
  assert.equal(afterClear.inspector.selectedRequestId, null);
  assert.equal(afterClear.inspector.selectedEventSeq, null);
  assert.equal(afterClear.inspector.liveEvents.length, 0);
  assert.equal(afterClear.inspector.liveEventSeq, 0);
  assert.equal(afterClear.inspector.contextPreview, null);
  assert.equal(afterClear.inspector.exportPreview, null);
  assert.equal(afterClear.tempUnit, "°C");
  assert.equal(afterClear.conversationEpoch, 3);

  // WB20-02: Clear & apply also wipes contextPreview, exportPreview, refs, and switches model
  const clearSwitchPatch = buildConversationResetPatch(populated, {
    kind: "clear_and_switch",
    conversationId: "conv-new-2",
    activeProfile: { settings: { model: "vendor-b/model-b" } },
    profileMessage: "Applied Profile B and cleared conversation.",
  });
  const afterSwitch = { ...populated, ...clearSwitchPatch };
  assert.equal(afterSwitch.liveSession.model, "vendor-b/model-b");
  assert.equal(afterSwitch.liveSession.conversationId, "conv-new-2");
  assert.equal(afterSwitch.inspector.contextPreview, null);
  assert.equal(afterSwitch.inspector.exportPreview, null);
  assert.equal(afterSwitch.attachedObjects.length, 0);

  // WB20-05 & WB20-06: Delayed async context/export/resync responses from conv-old are rejected
  assert.equal(
    isAsyncConversationResultCurrent(afterClear, {
      conversationEpoch: populated.conversationEpoch,
      conversationId: "conv-old",
    }),
    false,
  );
  assert.equal(
    isAsyncConversationResultCurrent(afterSwitch, {
      conversationEpoch: populated.conversationEpoch,
      conversationId: "conv-old",
      requireAuthorized: true,
    }),
    false,
  );
  // Current epoch + conversationId is accepted
  assert.equal(
    isAsyncConversationResultCurrent(afterClear, {
      conversationEpoch: afterClear.conversationEpoch,
      conversationId: "conv-new-1",
      requireAuthorized: true,
    }),
    true,
  );

  // WB20-09: Revoke clears authorized flag and rejects subsequent stale callbacks
  const revokePatch = buildConversationResetPatch(populated, { kind: "revoke" });
  const afterRevoke = { ...populated, ...revokePatch };
  assert.equal(afterRevoke.liveSession.authorized, false);
  assert.equal(afterRevoke.liveSession.conversationId, null);
  assert.equal(afterRevoke.inspector.contextPreview, null);
  assert.equal(afterRevoke.inspector.exportPreview, null);
  assert.equal(
    isAsyncConversationResultCurrent(afterRevoke, {
      conversationEpoch: afterRevoke.conversationEpoch,
      requireAuthorized: true,
    }),
    false,
  );
});

test("2C.0.1 WB-21: Inspector Usage tab renders unreported, canonical variant, and mismatch distinctly", () => {
  const el = {
    innerHTML: "",
    textContent: "",
    hidden: false,
    className: "",
    classList: { toggle() {}, add() {}, remove() {} },
    setAttribute() {},
  };
  const trace = {
    request_id: "req-wb21",
    question: "Model identity display test",
    status: "answer_ready",
    counts: { provider_calls: 3, tool_attempts: 0, tool_succeeded: 0, tool_rejected: 0, tool_skipped: 0 },
    summary: { prompt_tokens: 300, prompt_tokens_calls: 3, completion_tokens: 60, completion_tokens_calls: 3 },
    invocations: [
      {
        invocation_index: 1,
        requested_model: "vendor/req-a",
        provider_reported_model: null,
        actual_model: null,
        model_identity_status: "unreported",
        finish_reason: "stop",
        prompt_tokens: 100,
        completion_tokens: 20,
        max_output_tokens: 4096,
        elapsed_ms: 10,
        cost_usd: 0.0001,
      },
      {
        invocation_index: 2,
        requested_model: "vendor/req-a",
        provider_reported_model: "vendor/req-a-20250514",
        actual_model: "vendor/req-a-20250514",
        model_identity_status: "accepted_canonical_variant",
        finish_reason: "stop",
        prompt_tokens: 100,
        completion_tokens: 20,
        max_output_tokens: 4096,
        elapsed_ms: 10,
        cost_usd: 0.0001,
      },
      {
        invocation_index: 3,
        requested_model: "vendor/req-a",
        provider_reported_model: "rogue/other",
        actual_model: "rogue/other",
        model_identity_status: "mismatch",
        model_mismatch: true,
        finish_reason: "stop",
        prompt_tokens: 100,
        completion_tokens: 20,
        max_output_tokens: 4096,
        elapsed_ms: 10,
        cost_usd: 0.0001,
      },
    ],
  };
  renderAgentInspector(el, {
    snapshot: makeWallSnapshot(),
    tempUnit: "K",
    liveStatus: { usage: { real: {}, simulated: {} }, active_profile: null, profiles_state: { ok: true, profiles: [] } },
    liveSession: { authorized: true, conversationId: "c1", traces: [trace], messages: [], calculationsById: new Map() },
    inspector: { mode: "dock", tab: "Usage", selectedRequestId: "req-wb21" },
  });
  assert.ok(el.innerHTML.includes("Requested: vendor/req-a"));
  assert.ok(el.innerHTML.includes("unreported"));
  assert.ok(el.innerHTML.includes("canonical variant"));
  assert.ok(el.innerHTML.includes("mismatch"));
});

