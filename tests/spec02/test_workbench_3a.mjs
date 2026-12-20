// 3A study editor helpers (pure; no DOM). Run: node --test tests/spec02/test_workbench_3a.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  blankDefinition,
  createReplyGuard,
  definitionForServer,
  edgeConditionText,
  edgesBBox,
  fitTransform,
  formFromDefinition,
  isLeaseConflict,
  issuesByField,
  modelStateLabel,
  originLabel,
  parseNumber,
} from "../../web/workbench/study_model.js";

const PLATE = {
  schema: "thermalfea-plate-definition/1",
  width: { value: 100, unit: "mm" }, height: { value: 40, unit: "mm" }, depth: { value: 10, unit: "mm" },
  material: { name: "Plate material", k: { value: 50, unit: "W/(m K)" } },
  edges: [
    { edge: "left", kind: "fixed_temperature", temperature: { value: 400, unit: "K" } },
    { edge: "right", kind: "fixed_temperature", temperature: { value: 300, unit: "K" } },
    { edge: "bottom", kind: "adiabatic" }, { edge: "top", kind: "adiabatic" },
  ],
  mesh_size: { value: 5, unit: "mm" },
};

test("the browser never fills in missing values", () => {
  const out = definitionForServer(blankDefinition());
  assert.deepEqual(out, { schema: "thermalfea-plate-definition/1", edges: [] });
  const f = formFromDefinition(PLATE);
  f.depth.value = null;
  const sent = definitionForServer(f);
  assert.equal("depth" in sent, false);
  assert.deepEqual(sent.width, { value: 100, unit: "mm" });
});

test("form round trip keeps entered values and units", () => {
  assert.deepEqual(definitionForServer(formFromDefinition(PLATE)), PLATE);
  const f = formFromDefinition(PLATE);
  f.edges[0].kind = "adiabatic";
  delete f.edges[0].temperature;
  assert.deepEqual(definitionForServer(f).edges[0], { edge: "left", kind: "adiabatic" });
});

test("numbers parse strictly; text stays text for the server to reject", () => {
  assert.equal(parseNumber(" 12.5 "), 12.5);
  assert.equal(parseNumber(""), null);
  assert.equal(parseNumber("ten"), "ten");
});

test("issues are grouped per field for localized display", () => {
  const g = issuesByField([
    { field: "depth", message: "a" }, { field: "edges.left.temperature", message: "b" },
    { field: "edges[3].edge", message: "c" }, { field: null, message: "d" },
  ]);
  assert.deepEqual(Object.keys(g).sort(), ["depth", "edges", "edges.left", "general"]);
});

test("origins and states have plain labels", () => {
  assert.equal(originLabel({ source: "assistant" }), "assistant proposal");
  assert.equal(originLabel({ source: "owner_correction" }), "owner correction");
  assert.equal(originLabel({ source: "saved", revision: 2 }), "saved r2");
  assert.equal(modelStateLabel("analyst_confirmed"), "Analyst-confirmed, unsolved");
  assert.equal(edgeConditionText({ kind: "adiabatic" }), "Insulated");
  assert.equal(edgeConditionText({ kind: "fixed_temperature", temperature: { value: 400, unit: "K" } }), "400 K");
});

test("late replies for an older edit or another study are ignored", () => {
  const g = createReplyGuard();
  const a = g.next("h1|L1");
  const b = g.next("h1|L1");
  assert.equal(g.current(a, "h1|L1"), false);
  assert.equal(g.current(b, "h1|L1"), true);
  assert.equal(g.current(b, "h2|L2"), false);
});

test("viewport keeps true scale and y up", () => {
  const edges = [{ points_m: [[[0, 0], [0.1, 0]]] }, { points_m: [[[0.1, 0.04], [0, 0.04]]] }];
  const bb = edgesBBox(edges);
  assert.deepEqual(bb, [0, 0, 0.1, 0.04]);
  const T = fitTransform(bb, 760, 460, 135);
  assert.ok(Math.abs((T.px(0.1) - T.px(0)) / (T.py(0) - T.py(0.04)) - 2.5) < 1e-9);
  assert.ok(T.py(0.04) < T.py(0));
});

test("a superseded lease is recognized", () => {
  assert.equal(isLeaseConflict({ status: 409, data: { error_code: "lease_superseded" } }), true);
  assert.equal(isLeaseConflict({ status: 409, data: { error_code: "proposal_superseded" } }), false);
});
