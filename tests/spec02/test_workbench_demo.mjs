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
  buildActivityModalContent,
  buildMethodModalContent,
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
  assert.ok(modal400AfterDecline.html.includes("Compared against source baseline (r6)"));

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
  assert.ok(transitionNotice.text.includes("source baseline r6"));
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
