// 3C Model Explorer and Properties: pure render and convert rules (no DOM).
// Run: node tests/spec02/test_workbench_3c_props.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  addFields, addOp, changedAdvanced, commitOps, editOps, entryFromField, entryFromText, fieldHtml, fieldsHtml, isVisible, issuesHtml, limitField, mergeFields, meshRulesHtml,
  parsePaste, payloadFromEntry, pickedPoints, placement, quantityValue, surfacesToFeatures, tableSvg, undoBarHtml,
} from "../../web/workbench/wb_props.js";
import { actionOp, issueCounts, keyMove, treeHtml, visibleRows } from "../../web/workbench/wb_tree.js";

const field = (name, kind, value, extra = {}) => ({ name, label: name, kind, value, unit: "", quantity: null, choices: null, optional: false, advanced: false, read_only: false, visible_when: [], visible: true, has_default: false, default: null, ...extra });
const length = { quantity: "length", unit: "mm", unit_choices: [{ id: "m", label: "m" }, { id: "mm", label: "mm" }] };
const thickness = field("thickness", "float", 5, length);
const temperature = field("T", "function", { mode: "constant", value: 300, unit: "K" }, { quantity: "temperature", unit: "K", variables: ["t", "x", "y"], modes: ["constant", "expression", "table"] });

const node = (address, label, extra = {}) => ({ key: address, address, label, summary: `${label} summary`, state: "ok", children: [], actions: [{ action: "edit", enabled: true, reason: "" }, { action: "rename", enabled: true, reason: "" }, { action: "suppress", enabled: true, reason: "" }, { action: "remove", enabled: false, reason: "Used by <x>." }], ...extra });
const group = (key, label, children) => ({ key, address: null, label, summary: String(children.length), state: "ok", children, actions: [{ action: "add", enabled: true, reason: "" }] });
const model = {
  tree: { groups: [group("loads", "Loads", [node("load:a", "Hot <wall>", { state: "suppressed" })]), group("meshrules", "Rules", [node("meshrule:part_sizes:plate", "plate", { summary: "2 mm" }), node("meshrule:refinement:0", "Refine hole", { summary: "1 mm to 5 mm" })])] },
  issues: [{ severity: "error", message: "load:a: 'T' has no value", address: "load:a", remedy: "Enter it.", stage: "loads" }],
  undo: ["Add load", "Older step"], redo: [],
};

test("quantities keep their unit and unreadable text is passed on", () => {
  assert.deepEqual(quantityValue("5", "mm", "length"), { value: 5, unit: "mm" });
  assert.equal(quantityValue("5 in", "mm", "length"), "5 in", "a typed unit wins");
  assert.deepEqual(quantityValue("abc", "mm", "length"), { value: "abc", unit: "mm" });
  assert.equal(quantityValue("  ", "mm", "length"), null);
  assert.equal(quantityValue("2", "", null), 2);
  assert.equal(quantityValue("two", "", null), "two");
});

test("function modes, tables and lists become the values native_values reads", () => {
  const e = entryFromField(temperature);
  assert.deepEqual(payloadFromEntry(temperature, e), { value: 300, unit: "K" });
  assert.deepEqual(payloadFromEntry(temperature, { ...e, mode: "expression", expr: "300 + 5*t" }), { expression: "300 + 5*t", unit: "K" });
  const table = { ...e, mode: "table", table: { ...e.table, rows: [["0", "300"], ["10", ""]] } };
  assert.equal(payloadFromEntry(temperature, table), undefined, "a half row is not sent");
  table.table.rows[1][1] = "310";
  assert.deepEqual(payloadFromEntry(temperature, table), { table: { variable: "t", x: [0, 10], y: [300, 310], x_unit: "s", unit: "K", extrapolate: "hold" } });
  const times = field("output_times", "float_list", [1, 2], { quantity: "time", unit: "s" });
  assert.deepEqual(payloadFromEntry(times, entryFromField(times)), { values: [1, 2], unit: "s" });
  const polygon = field("vertices", "xy_list", [[0, 0], [1, 0], [0, 1]], length);
  assert.deepEqual(payloadFromEntry(polygon, entryFromField(polygon)), { points: [[0, 0], [1, 0], [0, 1]], unit: "mm" });
  const order = field("order", "choice", 2, { choices: [{ value: 1, label: "Linear" }, { value: 2, label: "Quadratic" }] });
  assert.equal(payloadFromEntry(order, entryFromField(order)), 2);
});

test("paste reads tab or comma columns and skips headings; preview needs two rows", () => {
  assert.deepEqual(parsePaste("t\tT\n0\t300\r\n10, 320\n\nbad"), [["0", "300"], ["10", "320"]]);
  assert.match(tableSvg([["0", "1"], ["2", "3"]]), /<polyline/);
  assert.doesNotMatch(tableSvg([["0", "1"], ["", ""]]), /<polyline/);
});

test("typed text kept by the server stays on screen with its message", () => {
  const e = entryFromText(thickness, { value: "5..2", unit: "mm" });
  const html = fieldHtml(thickness, { entry: e, message: "'5..2 mm' is not a <number>" });
  assert.match(html, /data-testid="wbp-field-thickness"[^>]*/);
  assert.match(html, /value="5\.\.2"/);
  assert.match(html, /wbp-unit-thickness/);
  assert.match(html, /not a &lt;number&gt;/);
  const pending = fieldHtml(thickness, { entry: { v: "7", unit: "mm" }, draft: { dirty: true, error: "refused" } });
  assert.match(pending, /Pending, not applied\. Saved: 5 mm/);
  assert.match(pending, /wbp-revert-thickness/);
});

test("visibility follows the values on screen and advanced summarizes changes", () => {
  const annulus = field("diameter_ratio", "float", null, { visible_when: [{ field: "cross_section", in: ["annulus_inner"] }], visible: false });
  assert.equal(isVisible(annulus, { cross_section: "circular" }), false);
  assert.equal(isVisible(annulus, { cross_section: "annulus_inner" }), true);
  const theta = field("theta", "float", 0.5, { advanced: true, has_default: true, default: 1 });
  assert.deepEqual(changedAdvanced([theta, { ...theta, value: 1 }]), ["theta"]);
  const html = fieldsHtml([thickness, theta], (f) => ({ entry: entryFromField(f) }));
  assert.match(html, /<details[^>]*><summary>Advanced settings · 1 changed from default: theta<\/summary>/);
  assert.match(fieldHtml(temperature), /data-testid="wbp-mode-T"/);
});

test("each object kind sends its own typed operation", () => {
  const v = { value: 1, unit: "mm" };
  const first = (address, name, payload) => editOps(address, name, payload)[0];
  assert.deepEqual(first("geometry:r1", "width", v), { op: "edit_geometry", feature: "r1", fields: { width: v } });
  assert.deepEqual(first("part:u", "thickness", v), { op: "edit_part", part: "u", fields: { thickness: v } });
  assert.deepEqual(first("load:u", "selection", "left"), { op: "edit_load", load: "u", target: "left" });
  assert.deepEqual(first("load:u", "active", false), { op: "edit_load", load: "u", active: false });
  assert.deepEqual(first("contact:u", "conductance", v), { op: "edit_contact", contact: "u", conductance: v });
  assert.deepEqual(first("stream:u", "name", "s2"), { op: "edit_stream", stream: "u", name: "s2" });
  assert.deepEqual(first("node:a", "pressure", v), { op: "set_node", id: "a", pressure: v });
  assert.deepEqual(first("branch:b", "kind", "loss"), { op: "set_branch", id: "b", kind: "loss" });
  assert.deepEqual(first("mesh:settings", "global_size", v), { op: "set_mesh", fields: { global_size: v } });
  assert.deepEqual(first("analysis:settings", "analysis", "axisymmetric"), { op: "set_analysis", type: "axisymmetric" });
  assert.deepEqual(first("meshrule:part_sizes:plate", "size", v), { op: "set_mesh_rule", rule: "part_sizes", target: "plate", size: v });
  assert.deepEqual(first("meshrule:refinement:2", "size_min", v), { op: "set_refinement", index: 2, size_min: v });
  assert.deepEqual(first("material:Steel: mild", "name", "S"), { op: "rename_object", object: "material:Steel: mild", name: "S" });
  const material = { fields: [field("k", "function", { mode: "constant", value: 40, unit: "W/(m K)" }, { quantity: "conductivity", unit: "W/(m K)" })] };
  assert.deepEqual(editOps("material:m", "orthotropic", true, material)[0].fields, { k2: { value: 40, unit: "W/(m K)" } });
  assert.deepEqual(editOps("material:m", "orthotropic", false, material)[0].fields, { k2: null });
  assert.equal(commitOps(["load:a", "load:b"], "T", v).length, 2, "one batch for several objects");
});

test("initial state and read-only limits follow native_ops", () => {
  const initial = { fields: [field("kind", "choice", "uniform"), field("value", "function", { mode: "constant", value: 293.15, unit: "K" }, { quantity: "temperature", unit: "K" })] };
  assert.deepEqual(editOps("initial:settings", "kind", "expression", initial)[0], { op: "set_initial", kind: "expression", value: { value: 293.15, unit: "K" } });
  assert.deepEqual(limitField("initial:settings", initial.fields[1], initial).modes, ["constant"]);
  assert.equal(limitField("selection:all", field("name", "str", "all")).read_only, true);
  assert.equal(limitField("contact:u", field("sides", "str_list", [])).read_only, true);
});

test("several objects show common fields and mark differences as mixed", () => {
  const props = (value) => ({ fields: [field("name", "str", value), { ...thickness, value }] });
  const merged = mergeFields([props(1), props(2)]);
  assert.deepEqual(merged.map((f) => [f.name, f.mixed, f.value]), [["thickness", true, null]]);
  assert.match(fieldHtml(merged[0]), /placeholder="mixed"/);
});

test("add forms build creation operations, also incomplete ones", () => {
  const v = { value: 10, unit: "mm" };
  assert.deepEqual(addOp("loads", { kind: "convection", target: "left", h: v }), { op: "add_load", kind: "convection", target: { selection: "left" }, fields: { h: v } });
  assert.deepEqual(addOp("geometry", { kind: "boolean", op_kind: "cut", objects: ["a"], tools: ["b"] }), { op: "add_geometry", kind: "boolean", fields: { objects: ["a"], tools: ["b"], kind: "cut" } });
  assert.deepEqual(addOp("geometry", { kind: "transform", op_kind: "rotate", targets: ["a"], angle: v, cx: v, cy: v }).params, { angle: v, cx: v, cy: v });
  assert.deepEqual(addOp("selections", { name: "s", dim: 1, method: "rule", part: "p", x_min: v }).target, { dim: 1, part: "p", x: [v, null] });
  assert.deepEqual(addOp("meshrules", { rule: "curve_divisions", target: { dim: 1, entities: [3] }, count: 8 }), { op: "set_mesh_rule", rule: "curve_divisions", target: { dim: 1, entities: [3] }, count: 8 });
  assert.equal(addOp("materials", { source: "library", library: "Copper" }).library, "Copper");
  assert.deepEqual(addFields("loads", () => "fixed_temperature" && null, { model }).map((f) => f.name).slice(0, 2), ["target", "name"]);
  assert.ok(addFields("geometry", (n) => (n === "kind" ? "circle" : null), { model }).some((f) => f.name === "radius"));
});

test("canvas results: features behind surfaces and placed shapes", () => {
  assert.deepEqual(surfacesToFeatures({ surfaces: [{ tag: 1, ops: ["r1", "cut1"] }, { tag: 2, ops: ["cut1"] }] }, [1, 2]), ["cut1"]);
  assert.deepEqual(pickedPoints([{ x_m: 1, y_m: 2 }]), [[1, 2]]);
  assert.deepEqual(pickedPoints({ x: 3, y: 4 }), [[3, 4]]);
  const rect = placement("rectangle", [[2, 3], [0, 1]]);
  assert.deepEqual([rect.x.v, rect.y.v, rect.width.v, rect.height.v, rect.x.unit], ["0", "1", "2", "2", "m"]);
  assert.equal(placement("circle", [[0, 0]]), null);
  assert.equal(placement("circle", [[0, 0], [3, 4]]).radius.v, "5");
});

test("tree: roles, state text, badges, reasons, escaping and arrow keys", () => {
  const html = treeHtml(model, { selected: "load:a", menu: "load:a" });
  assert.match(html, /role="tree"/);
  assert.match(html, /role="treeitem"/);
  assert.match(html, /Hot &lt;wall&gt;/);
  assert.match(html, /Suppressed/);
  assert.match(html, />Activate</);
  assert.match(html, /Used by &lt;x&gt;\./);
  assert.match(html, /data-testid="wbp-tree-add-loads"/);
  assert.equal(issueCounts(model)["load:a"], 1);
  const expanded = new Map();
  const rows = visibleRows(model, expanded);
  assert.equal(rows.length, 5);
  assert.deepEqual(keyMove(rows, "group:loads", "ArrowRight"), { focus: "load:a" });
  assert.deepEqual(keyMove(rows, "load:a", "ArrowLeft"), { focus: "group:loads" });
  assert.deepEqual(keyMove(rows, "group:loads", "ArrowLeft"), { collapse: "loads" });
  expanded.set("loads", false);
  assert.equal(visibleRows(model, expanded).length, 4);
  assert.deepEqual(actionOp("load:a", "suppress", { state: "suppressed" }), { op: "edit_load", load: "a", active: true });
  assert.deepEqual(actionOp("part:p", "rename", { name: "n" }), { op: "rename_object", object: "part:p", name: "n" });
});

test("mesh rules, issues and the undo bar", () => {
  const rules = meshRulesHtml({ ...model, mesh_plan: { rules: [{ address: "meshrule:part_sizes:plate", effective: false, overridden_by: "hole" }] } });
  assert.match(rules, /Overridden · by hole/);
  assert.match(rules, /Not reported by the mesh plan/);
  assert.match(rules, /wbp-rule-highlight-1/);
  assert.match(issuesHtml(model), /Remedy: Enter it\./);
  const bar = undoBarHtml(model);
  assert.match(bar, /Undo: <span>Add load/);
  assert.match(bar, /data-testid="wbp-redo"[^>]*disabled/);
});
