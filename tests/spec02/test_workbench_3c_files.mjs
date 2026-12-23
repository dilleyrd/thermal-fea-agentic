// Pure logic of the model summary and the read-only results inspection (3C files).
import assert from "node:assert/strict";
import { test } from "node:test";

import { inspectionHtml, meshRows, missingFile, resultRows, summaryRows, summaryView } from "../../web/workbench/wb_files.js";

const group = (key, n, summary = "") => ({ key, label: key, summary, children: Array.from({ length: n }, () => ({})) });
const model = {
  name: "<b>plate</b>", analysis: "planar", build: { ok: true },
  drawing: { surfaces: [{}, {}], curves: [{}, {}, {}], points: [{}] },
  tree: { groups: [group("parts", 2), group("materials", 1), group("loads", 4), group("contacts", 1), group("flow", 3, "1 stream"), group("analysis", 4, "steady")] },
};

test("summary counts come from the server's tree and drawing", () => {
  const rows = Object.fromEntries(summaryRows(model));
  assert.equal(rows.Analysis, "planar, steady");
  assert.equal(rows.Geometry, "2 surfaces, 3 curves, 1 point");
  assert.deepEqual([rows.Parts, rows.Materials, rows["Loads and boundary conditions"], rows.Contacts, rows.Streams], [2, 1, 4, 1, "1 stream"]);
});

test("mesh facts are shown as reported, with a dash where unknown", () => {
  const rows = Object.fromEntries(meshRows({ nodes: 44, cells: 20, families: { quad4: 20 }, quality: { min_angle_deg: 90, max_aspect_ratio: null } }));
  assert.equal(rows.Elements, "20 (20 quad4)");
  assert.equal(rows["Smallest angle [degrees]"], "90.0");
  assert.equal(rows["Largest aspect ratio"], "–");
  assert.deepEqual(meshRows(null), []);
});

test("names and results are escaped and written in words", () => {
  assert.ok(summaryView({ model, mesh: null, meshText: "None" }).includes("&lt;b&gt;plate&lt;/b&gt;"));
  const results = { status: "complete", analysis: "planar", kind: "steady", n_nodes: 22, n_elements: 10, n_steps: 1, parts: [{ name: "<i>a</i>" }], streams: [] };
  assert.deepEqual(Object.fromEntries(resultRows(results)).Mesh, "22 nodes, 10 elements");
  const html = inspectionHtml({ model: null, results });
  assert.ok(html.includes("&lt;i&gt;a&lt;/i&gt;") && !html.includes("<i>a") && !html.includes("{"));
});

test("a missing file is named with the object that reads it", () => {
  const issues = [
    { address: "part:a", message: "thickness is missing" },
    { address: "geometry:step1", message: "operation 'step1' (ImportFile): file not found: my plate.step", missing_file: "my plate.step" },
  ];
  assert.deepEqual(missingFile({ issues }), { address: "geometry:step1", file: "my plate.step" });
  assert.equal(missingFile({ issues: issues.slice(0, 1) }), null);
  assert.equal(missingFile({ issues: [{ missing_file: "a.step" }] }), null);
  assert.equal(missingFile(null), null);
});
