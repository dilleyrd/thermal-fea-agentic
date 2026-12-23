// 3C resizable layout: clamping, keys and stored preferences (no DOM).
// Run: node tests/spec02/test_workbench_3c_layout.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { clampLayout, keyStep, LIMITS, parseStored } from "../../web/workbench/wb_layout.js";

const open = { left: false, right: false, split: false };
const space = { width: 1366, height: 600 };

test("wanted sizes are kept when they fit at 1366x768 and 1920x1080", () => {
  for (const width of [1366, 1920]) {
    const c = clampLayout({ left: 252, right: 404, split: 200, collapsed: open }, { width, height: 600 });
    assert.deepEqual([c.left, c.right, c.split], [252, 404, 200]);
    assert.equal(c.max.left, width - LIMITS.gaps - LIMITS.centerMin - 404);
    assert.equal(c.max.split, 600 - LIMITS.explorerMin);
  }
});

test("a narrow window shrinks the right sidebar first and respects minimums", () => {
  const c = clampLayout({ left: 500, right: 700, split: 900, collapsed: open }, space);
  assert.equal(c.right, 1366 - 14 - 360 - 500);
  assert.equal(c.left, 500);
  assert.equal(c.split, 480);
  const tight = clampLayout({ left: 500, right: 700, split: 10, collapsed: open }, { width: 700, height: 100 });
  assert.deepEqual([tight.left, tight.right, tight.split], [LIMITS.leftMin, LIMITS.rightMin, LIMITS.splitMin]);
});

test("unset sizes stay with the stylesheet and collapsed panes take no width", () => {
  const c = clampLayout({ left: null, right: null, split: null }, space);
  assert.deepEqual([c.left, c.right, c.split], [null, null, null]);
  const off = clampLayout({ left: 300, right: 400, split: 200, collapsed: { left: true, split: true } }, space);
  assert.deepEqual([off.left, off.right, off.split], [0, 400, 0]);
  assert.equal(off.max.right, 1366 - 14 - 360);
});

test("a stylesheet default counts at its measured width and gives way only if needed", () => {
  const natural = { left: 252, right: 404 };
  const c = clampLayout({ left: 712, right: null, split: null }, { ...space, natural });
  assert.equal(c.right, 280);
  assert.equal(c.left, 1366 - 14 - 360 - 280);
  assert.equal(clampLayout({ left: 300, right: null, split: null }, { ...space, natural }).right, null);
});

test("keys resize in the direction of the separator", () => {
  const at = (key, dir, shift = false) => keyStep(300, key, { min: 180, max: 500, shift, dir });
  assert.equal(at("ArrowRight", "ArrowRight"), 310);
  assert.equal(at("ArrowLeft", "ArrowRight", true), 250);
  assert.equal(at("ArrowLeft", "ArrowLeft"), 310);
  assert.equal(at("ArrowUp", "ArrowUp"), 310);
  assert.equal(at("ArrowDown", "ArrowUp"), 290);
  assert.equal(at("Home", "ArrowLeft"), 180);
  assert.equal(at("End", "ArrowLeft"), 500);
  assert.equal(at("ArrowUp", "ArrowRight"), null);
  assert.equal(at("a", "ArrowUp"), null);
  assert.equal(keyStep(495, "ArrowRight", { min: 180, max: 500, dir: "ArrowRight" }), 500);
  assert.equal(keyStep(0, "ArrowRight", { min: 180, max: 500, dir: "ArrowRight" }), 180);
});

test("stored preferences survive damage", () => {
  const none = { left: null, right: null, split: null, collapsed: open };
  for (const text of [null, "", "{", "3", "null", "[]", '{"left":"9","right":-4,"split":1e9}']) assert.deepEqual(parseStored(text), none, String(text));
  assert.deepEqual(parseStored('{"left":250.4,"collapsed":{"right":true,"split":"yes"},"x":1}'), { ...none, left: 250, collapsed: { ...open, right: true } });
});
