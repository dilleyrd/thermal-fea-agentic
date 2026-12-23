// Pure helpers of the geometry side of the model workspace.
import assert from "node:assert/strict";
import { test } from "node:test";
import { formatLength, makeTransform, meshBox, meshHit, worldToScreen } from "../../web/workbench/wb_canvas.js";
import { checkRows, colorGroups, featureIds, pictureName, relatedTo, stepsFor } from "../../web/workbench/wb_geo.js";
import { shortLabel } from "../../web/workbench/wb_page.js";

const mesh = { nodes: [[0, 0], [1, 0], [1, 1], [0, 1]], outlines: [[0, 1, 2], [0, 2, 3]] };
const T = makeTransform({ scale: 100, cx: 0.5, cy: 0.5, width: 200, height: 200 });

test("mesh nodes and elements are picked by point and by box", () => {
  const [x, y] = worldToScreen(T, 1, 0);
  assert.equal(meshHit(mesh, T, x + 2, y, "node").tag, 1);
  assert.equal(meshHit(mesh, T, ...worldToScreen(T, 0.8, 0.2), "element").tag, 0);
  assert.equal(meshHit(mesh, T, 500, 500, "node"), null);
  const all = { x0: 0, y0: 0, x1: 200, y1: 200 };
  assert.deepEqual(meshBox(mesh, T, all, "node"), [0, 1, 2, 3]);
  assert.deepEqual(meshBox(mesh, T, all, "element"), [0, 1]);
});

test("lengths are shown in the display unit", () => {
  assert.equal(formatLength(0.05, "mm"), "50 mm");
  assert.equal(formatLength(0.05, "m"), "0.05 m");
});

const node = (address, label, summary = "") => ({ address, label, summary, children: [] });
const model = {
  dirty: true, build: { ok: true },
  drawing: {
    surfaces: [{ tag: 1, ops: ["a"] }], curves: [{ tag: 1, ops: ["a"] }, { tag: 2, ops: ["a", "cut"] }], points: [],
    entities: { "part:p": { dim: 2, tags: [1] }, "material:Steel": { dim: 2, tags: [1] }, "load:l": { dim: 1, tags: [2] } },
  },
  tree: { groups: [{ key: "parts", children: [node("part:p", "Body")] }, { key: "materials", children: [node("material:Steel", "Steel")] }] },
  issues: [], unresolved: [],
};

test("to-do steps and the Validate counts", () => {
  const steps = stepsFor(model);
  assert.equal(steps.geometry.state, "done");
  assert.equal(steps.loads.state, "todo");
  const list = checkRows(model);
  assert.equal(list.rows.filter((r) => r.kind === "todo").length, 3);
  assert.match(list.text, /^3 to do · 0 errors · 0 warnings$/);
});

test("who uses an entity, which feature made it and how parts are colored", () => {
  assert.deepEqual(relatedTo(model.drawing, 1, 2), ["load:l"]);
  assert.deepEqual(featureIds(model.drawing, 1, [1, 2]), ["a", "cut"]);
  assert.deepEqual(colorGroups(model, "material").groups, [{ label: "Steel", tags: [1] }]);
  assert.equal(colorGroups(model, "none").legend, false);
});

test("the picture file has a usable name", () => {
  assert.equal(pictureName("Wall (2) / test: a"), "Wall (2) - test- a.png");
  assert.equal(pictureName("  "), "model.png");
});

test("drawing labels carry no internal names", () => {
  assert.equal(shortLabel("Fan: correlation · velocity 3 m/s · char_length 10 mm, multiplier 1 → East"),
    "Fan · velocity 3 m/s · length 10 mm");
});
