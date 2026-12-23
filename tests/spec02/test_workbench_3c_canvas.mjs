// 3C canvas: pure transform, picking, contour and label rules (no DOM).
// Run: node tests/spec02/test_workbench_3c_canvas.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyPick, boxPick, colorAt, COLORMAPS, contourBands, entitiesOf, entityName, fitTransform, hitTest,
  labelLayout, makeTransform, screenToWorld, snapPoint, worldToScreen, zoomAbout,
} from "../../web/workbench/wb_canvas.js";

// two 40 mm squares side by side sharing curve 7 (an interface)
const P = [[0, 0], [0.04, 0], [0.08, 0], [0.08, 0.04], [0.04, 0.04], [0, 0.04]];
const curve = (tag, a, b, surfaces) => ({ tag, points: [P[a], P[b]], length_m: 0.04, surfaces, exterior: surfaces.length === 1 });
const D = {
  bbox_m: [0, 0, 0.08, 0.04],
  points: P.map(([x, y], i) => ({ tag: i + 1, x, y })),
  curves: [curve(1, 0, 1, [1]), curve(2, 1, 2, [2]), curve(3, 2, 3, [2]), curve(4, 3, 4, [2]), curve(5, 4, 5, [1]), curve(6, 5, 0, [1]), curve(7, 1, 4, [1, 2])],
  surfaces: [
    { tag: 1, loops: [[P[0], P[1], P[4], P[5]]], center_m: [0.02, 0.02], area_m2: 0.0016, part: "part:a" },
    { tag: 2, loops: [[P[1], P[2], P[3], P[4]]], center_m: [0.06, 0.02], area_m2: 0.0016, part: "part:b" },
  ],
};
const T = fitTransform(D.bbox_m, 800, 600);
const near = (a, b, tol = 1e-12) => assert.ok(Math.abs(a - b) <= tol, `${a} != ${b}`);

test("the screen transform inverts exactly, including display stretch and y up", () => {
  for (const [sx, sy] of [[1, 1], [1, 25], [0.2, 7]]) {
    const S = makeTransform({ scale: 4000, cx: 0.031, cy: -0.02, width: 731, height: 409, sx, sy });
    for (const [x, y] of [[0, 0], [0.08, 0.04], [-1.5, 2.25]]) {
      const [wx, wy] = screenToWorld(S, ...worldToScreen(S, x, y));
      near(wx, x); near(wy, y);
    }
    assert.ok(worldToScreen(S, 0, 1)[1] < worldToScreen(S, 0, 0)[1]);
    near(worldToScreen(S, 0.131, -0.02)[0] - 731 / 2, 400 * sx, 1e-9);
  }
  assert.deepEqual(worldToScreen(T, 0.04, 0.02), [400, 300]);
  assert.equal(makeTransform({ scale: 0, sx: -2 }).sx, 1);
});

test("zoom keeps the point under the cursor and snapping rounds to the grid", () => {
  const before = screenToWorld(T, 123, 456);
  const Z = zoomAbout(T, 3, 123, 456);
  screenToWorld(Z, 123, 456).forEach((v, i) => near(v, before[i]));
  near(Z.scale, T.scale * 3, 1e-9);
  assert.deepEqual(snapPoint([0.01234, -0.0071], 0.005), [0.01, -0.005]);
  assert.deepEqual(snapPoint([0.01234, 0.3], 0), [0.01234, 0.3]);
});

test("hit testing by dimension, tolerance, stretch and filter", () => {
  const at = (x, y, S = T) => worldToScreen(S, x, y);
  assert.equal(hitTest(D, T, ...at(0.02, 0), 1, 6).tag, 1);
  assert.equal(hitTest(D, T, at(0.02, 0)[0], at(0.02, 0)[1] - 5, 1, 6).tag, 1);
  assert.equal(hitTest(D, T, at(0.02, 0)[0], at(0.02, 0)[1] - 9, 1, 6), null);
  assert.equal(hitTest(D, T, ...at(0.06, 0.02), 2).tag, 2);
  assert.equal(hitTest(D, T, ...at(0.04, 0.04), null).dim, 0, "points win");
  assert.equal(hitTest(D, T, ...at(0.04, 0.02), 1, 6, "exterior"), null);
  assert.equal(hitTest(D, T, ...at(0.04, 0.02), 1, 6, "interface").tag, 7);
  const S = fitTransform(D.bbox_m, 800, 600, 1, 5);
  assert.equal(hitTest(D, S, ...at(0.08, 0.02, S), 1).tag, 3);
  assert.deepEqual(entitiesOf(D, 0, "interface").map((p) => p.tag), [2, 5]);
  assert.equal(entitiesOf(D, 1, "exterior").length, 6);
});

test("a box takes enclosed entities left to right and touched ones right to left", () => {
  const [x0, y0] = worldToScreen(T, -0.005, 0.045), [x1, y1] = worldToScreen(T, 0.05, -0.005);
  assert.deepEqual(boxPick(D, T, { x0, y0, x1, y1 }, 1).sort(), [1, 5, 6, 7]);
  assert.deepEqual(boxPick(D, T, { x0: x1, y0, x1: x0, y1 }, 1).sort(), [1, 2, 4, 5, 6, 7]);
  assert.deepEqual(boxPick(D, T, { x0, y0, x1, y1 }, 2), [1]);
  assert.deepEqual(boxPick(D, T, { x0: x1, y0, x1: x0, y1 }, 2), [1, 2]);
  assert.deepEqual(boxPick(D, T, { x0, y0, x1, y1 }, 0).sort(), [1, 2, 5, 6]);
  const [a, b] = worldToScreen(T, 0.01, 0.03), [c, d] = worldToScreen(T, 0.02, 0.01);
  assert.deepEqual(boxPick(D, T, { x0: c, y0: b, x1: a, y1: d }, 2), [1], "a box inside a surface touches it");
  assert.deepEqual(boxPick(D, T, { x0: c, y0: b, x1: a, y1: d }, 1), []);
});

test("click toggles, add and remove; single selection keeps one", () => {
  assert.deepEqual(applyPick([1], [2], "toggle"), [1, 2]);
  assert.deepEqual(applyPick([1, 2], [2], "toggle"), [1]);
  assert.deepEqual(applyPick([1], [1, 3], "add"), [1, 3]);
  assert.deepEqual(applyPick([1, 3], [3], "remove"), [1]);
  assert.deepEqual(applyPick([1], [2], "toggle", false), [2]);
  assert.deepEqual(applyPick([2], [2], "toggle", false), []);
});

test("entities have plain accessible names", () => {
  assert.equal(entityName(D, 1, 4), "Curve 4, 40 mm, exterior");
  assert.equal(entityName(D, 1, 7), "Curve 7, 40 mm, interface");
  assert.equal(entityName(D, 2, 1), "Surface 1, 1600 mm², part:a");
  assert.equal(entityName(D, 0, 3), "Point 3, x 80 mm, y 0 mm");
});

test("contour bands cover the range and a uniform field is one band", () => {
  const b = contourBands(300, 400, 4);
  assert.deepEqual(b.edges, [300, 325, 350, 375, 400]);
  assert.deepEqual([299, 300, 325, 374.9, 400, 500].map((v) => b.index(v)), [0, 0, 1, 2, 3, 3]);
  near(b.mid(0), 0.125);
  assert.deepEqual(contourBands(0, 10, [2, 7, 99]).edges, [0, 2, 7, 10]);
  const flat = contourBands(350, 350 + 1e-12, 8);
  assert.equal(flat.count, 1);
  assert.equal(flat.mid(0), 0.5);
});

test("every ordered color map changes lightness in one direction", () => {
  const light = ([r, g, b]) => 0.2126 * r + 0.7152 * g + 0.0722 * b;
  for (const name of Object.keys(COLORMAPS)) {
    const l = Array.from({ length: 40 }, (_, i) => light(colorAt(i / 39, name)));
    const up = l[39] > l[0] ? 1 : -1;
    for (let i = 1; i < l.length; i += 1) assert.ok(up * (l[i] - l[i - 1]) >= -0.6, `${name} step ${i}`);
  }
  assert.deepEqual(colorAt(0), [68, 1, 84]);
  assert.deepEqual(colorAt(5, "nope"), [253, 231, 37]);
});

test("labels never overlap and stay inside; important ones win", () => {
  const items = Array.from({ length: 40 }, (_, i) => ({ x: 100 + (i % 3), y: 80 + (i % 2), w: 70, h: 16, priority: i === 39 ? 5 : 0 }));
  const out = labelLayout(items, { width: 320, height: 200 });
  const shown = out.filter((l) => l.visible);
  assert.ok(shown.length > 3 && shown.length < 40);
  assert.ok(out[39].visible);
  const [kept] = labelLayout([{ x: 50, y: 50, w: 40, h: 16 }], { width: 200, height: 100, blocked: [{ left: 20, top: 20, w: 60, h: 30 }] });
  assert.ok(kept.visible && (kept.top >= 50 || kept.left >= 80 || kept.left + kept.w <= 20 || kept.top + kept.h <= 20));
  for (const l of shown) assert.ok(l.left >= 0 && l.top >= 0 && l.left + l.w <= 320 && l.top + l.h <= 200);
  for (let i = 0; i < shown.length; i += 1) {
    for (let j = i + 1; j < shown.length; j += 1) {
      const a = shown[i], b = shown[j];
      assert.ok(a.left + a.w <= b.left || b.left + b.w <= a.left || a.top + a.h <= b.top || b.top + b.h <= a.top);
    }
  }
});
