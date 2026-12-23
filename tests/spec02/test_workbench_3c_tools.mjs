// 3C reference-tool and file dialogs: requests, operations, escaping and keyboard behavior.
// Run: node tests/spec02/test_workbench_3c_tools.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { assetOf, openExport, openImportGeometry, openNew, outlineSvg, toBase64, uploadProblem } from "../../web/workbench/wb_files.js";
import {
  boundarySelections, copyOperations, customOperations, functionPreview, functionPreviewSvg, loadOperation, openHtc, openMaterials, openUnits,
} from "../../web/workbench/wb_tools.js";

const EVIL = '<img src=x onerror="alert(1)">';
const tick = () => new Promise((r) => setTimeout(r, 5));

/** The little of an element the dialogs use: markup, listeners and synthetic events. */
function fakeHost() {
  const on = {};
  const host = {
    innerHTML: "",
    querySelector: () => null,
    addEventListener(type, fn, { signal }) { (on[type] ??= []).push({ fn, signal }); },
    fire(type, event) { for (const { fn, signal } of on[type] || []) if (!signal.aborted) fn({ preventDefault() {}, ...event }); },
    el(attrs, more = {}) { return { getAttribute: (n) => attrs[n] ?? null, ...more }; },
    async click(act, arg = "") {
      const el = host.el({ "data-act": act, "data-arg": arg });
      host.fire("click", { target: { closest: () => el } });
      await tick();
    },
    async type(key, value) { host.fire("input", { target: host.el({ "data-f": key }, { value, type: "text" }) }); await tick(); },
    async choose(key, value) { host.fire("change", { target: host.el({ "data-f": key }, { value, tagName: "SELECT" }) }); await tick(); },
    async file(file) { host.fire("change", { target: host.el({ "data-f": "file" }, { type: "file", files: [file] }) }); await tick(); },
  };
  return host;
}

const MODEL = {
  units: null,
  tree: { groups: [
    { key: "materials", children: [{ label: "Copper" }] },
    { key: "selections", children: [{ label: "left", address: "selection:left" }, { label: "body", address: "selection:body" }] },
  ] },
  drawing: { entities: { "selection:left": { dim: 1 }, "selection:body": { dim: 2 } } },
};

function fakeCtx(replies, editReply = { ok: true }) {
  const log = { api: [], edits: [], closed: 0, downloads: [], studies: [] };
  return {
    log,
    async api(path, body) {
      log.api.push([path, body]);
      const r = typeof replies[path] === "function" ? replies[path](body) : replies[path];
      return r?.error ? { ok: false, status: 422, data: r } : { ok: true, status: 200, data: r ?? {} };
    },
    model: () => MODEL,
    async edit(operations, label) { log.edits.push([operations, label]); return editReply; },
    notify() {},
    close() { log.closed += 1; },
    download(f) { log.downloads.push(f); },
    async openStudy(v) { log.studies.push(v); },
  };
}

const tempUnits = [{ id: "K", label: "K" }, { id: "degC", label: "°C" }];
const UNITS = {
  presets: { "SI (mm)": { temperature: "K", length: "mm" } },
  current: { temperature: "degC", length: "m" },
  quantities: [
    { quantity: "temperature", label: "Temperature", si_unit: "K", si_label: "K", unit: "degC", units: tempUnits },
    { quantity: "temperature_difference", label: "Temperature difference", si_unit: "K", si_label: "K", unit: "degC", units: tempUnits, follows: "temperature" },
    { quantity: "length", label: "Length", si_unit: "m", si_label: "m", unit: "m", units: [{ id: "m", label: "m" }, { id: "mm", label: "mm" }] },
    { quantity: "velocity", label: "Velocity", si_unit: "m/s", si_label: "m/s", unit: "m/s", units: [{ id: "m/s", label: "m/s" }] },
  ],
};
const table = { mode: "table", si: null, curve: { T_K: [300, 400], T: [300, 400], si: [10, 20], value: [10, 20], T_unit: "K" }, label: "Conductivity", unit_label: "W/(m K)" };
const constant = { mode: "constant", si: 5, value: 5, label: "Density", unit_label: "kg/m^3", curve: null };

test("library copies are renamed, assigned, and user entries carry their values", () => {
  const builtin = { name: "Copper", library: "builtin", properties: {} };
  assert.deepEqual(copyOperations(builtin, ["Copper"], "part:ab"), [
    { op: "add_material", library: "Copper", name: "Copper 2" }, { op: "edit_part", part: "part:ab", fields: { material: "Copper 2" } },
  ]);
  const [user] = copyOperations({ name: "Mine", library: "user", properties: { k: table, rho: constant } }, []);
  assert.deepEqual(user.fields.k, { table: { variable: "T", x: [300, 400], y: [10, 20], x_unit: "K", unit: "W/(m K)" } });
  assert.deepEqual(user.fields.rho, { value: 5, unit: "kg/m^3" });
});

test("a custom material sends units, tables, expressions and k2 only when orthotropic", () => {
  const f = { "new.name": "Lam", "k.mode": "table", "k.rows": "20, 1.5\n100\t2.5", "k.xunit": "degC", "rho.value": "8000", "cp.mode": "expression", "cp.expr": "400+T", "k2.value": "3" };
  const [op] = customOperations(f, [], null, { temperature: "K" });
  assert.deepEqual(op.fields, {
    k: { table: { variable: "T", x: [20, 100], y: [1.5, 2.5], x_unit: "degC", unit: "W/(m K)" } },
    rho: { value: 8000, unit: "kg/m^3" }, cp: { expression: "400+T", unit: "J/(kg K)" },
  });
  assert.deepEqual(customOperations({ ...f, ortho: true }, [], null)[0].fields.k2, { value: 3, unit: "W/(m K)" });
  assert.throws(() => customOperations({ "new.name": "Copper" }, ["Copper"]), /already/);
  assert.throws(() => customOperations({ "new.name": "x", "k.mode": "table", "k.rows": "1" }, []), /table row/);
});

test("curves, targets and load operations", () => {
  assert.match(functionPreviewSvg({ x: [1, 2], y: [3, 4] }), /polyline/);
  assert.match(functionPreviewSvg({ mode: "expression", expression: EVIL }), /&lt;img/);
  const host = {};
  functionPreview(host, { x: [1], y: [1] });
  assert.match(host.innerHTML, /at least two/);
  assert.deepEqual(boundarySelections(MODEL), ["left"]);
  const load = { type: "correlation_convection", fields: { selection: "", correlation: "c", T_inf: { value: 300, unit: "K" } } };
  const result = { h_W_per_m2K: 12.5, T_inf_K: 300 };
  const corr = loadOperation(result, load, { type: "correlation_convection", target: "left" });
  assert.deepEqual(corr, { op: "add_load", kind: "correlation_convection", target: { selection: "left" }, fields: { correlation: "c", T_inf: { value: 300, unit: "K" } } });
  assert.deepEqual(loadOperation(result, load, { type: "convection", target: "left", name: " film " }).fields.h, { value: 12.5, unit: "W/(m^2 K)" });
});

test("materials dialog escapes library text, copies, restores and saves", async () => {
  const host = fakeHost();
  const ctx = fakeCtx({
    "tools/units": UNITS,
    "tools/materials": { materials: [{ name: EVIL, library: "builtin", reference: EVIL, note: EVIL, properties: { k: table }, range_K: [300, 400] }], warnings: [EVIL] },
    "tools/fluids": { fluids: [] },
  });
  await openMaterials(host, ctx, {});
  assert.ok(!host.innerHTML.includes("<img"));
  assert.match(host.innerHTML, /Valid temperature range: 300 K to 400 K/);
  assert.match(host.innerHTML, /data-testid="wbt-preview"/);
  await host.click("copy", `builtin:${EVIL}`);
  assert.equal(ctx.log.edits[0][0][0].library, EVIL);
  assert.equal(ctx.log.closed, 1);
  const again = fakeHost();
  await openMaterials(again, ctx, {});
  await again.click("tab", "model");
  await again.click("restore", "Copper");
  assert.deepEqual(ctx.log.edits.at(-1)[0], [{ op: "edit_material", material: "Copper", restore: true }]);
  await again.click("save-user", "Copper");
  assert.ok(ctx.log.api.some(([p, b]) => p === "tools/library-save" && b.material === "material:Copper"));
});

test("the calculator sends only this correlation's inputs and adds exactly the shown load", async () => {
  const host = fakeHost();
  const corr = {
    id: "plate_forced_local", title: "Local plate", formula: "Nu", validity: "Re", length: "x", geometry_sketch: "flow", reference: "ref", needs_fluid: true, boundary_condition: true,
    params: { required: ["x0", "y0", "dir_x", "dir_y"], optional: [] },
    inputs: [{ name: "velocity", label: "Velocity", quantity: "velocity", required: true }, { name: "multiplier", label: "Multiplier", quantity: null, unit: "-", required: false }],
  };
  const q = (v) => ({ value: v, unit_label: "u" });
  const ctx = fakeCtx({
    "tools/correlations": { correlations: [corr] }, "tools/fluids": { fluids: [{ name: "Air" }] }, "tools/units": UNITS,
    "tools/htc": { result: { h: q(12), h_W_per_m2K: 12, T_film: q(40), T_inf_K: 300, T_surface_K: 350, Nu: 1, Re: 2, Ra: null, Pr: 0.7, length_m: null, warnings: [EVIL] },
      load: { type: "correlation_convection", fields: { selection: "", correlation: corr.id, fluid: "Air", T_inf: { value: 300, unit: "K" } }, warnings: [] } },
  });
  await openHtc(host, ctx);
  for (const [k, v] of [["T_surface", "77"], ["T_inf", "27"], ["in.velocity", "2"], ["in.length", "9"], ["param.x0", "0"]]) await host.type(k, v);
  await host.choose("fluid", "Air");
  await host.click("calculate");
  const spec = ctx.log.api.find(([p]) => p === "tools/htc")[1].spec;
  assert.deepEqual(spec, { correlation: corr.id, fluid: "Air", inputs: { velocity: { value: 2, unit: "m/s" } }, T_surface: { value: 77, unit: "degC" }, T_inf: { value: 27, unit: "degC" }, params: { x0: 0 } });
  assert.ok(!host.innerHTML.includes("<img"));
  assert.match(host.innerHTML, /data-testid="wbt-add-load" disabled/);
  await host.choose("target", "left");
  assert.match(host.innerHTML, /on boundary <b>left<\/b>/);
  await host.click("add-load");
  assert.deepEqual(ctx.log.edits[0][0], [{ op: "add_load", kind: "correlation_convection", target: { selection: "left" }, fields: { correlation: corr.id, fluid: "Air", T_inf: { value: 300, unit: "K" } } }]);
});

test("units convert on the server and apply only what changed", async () => {
  const host = fakeHost();
  const ctx = fakeCtx({ "tools/units": structuredClone(UNITS), "tools/convert": (b) => ({ value: 42, unit_label: b.to }) });
  await openUnits(host, ctx);
  assert.match(host.innerHTML, /physics does not change/);
  assert.ok(ctx.log.api.some(([p, b]) => p === "tools/convert" && b.quantity === "temperature_difference" && b.difference === true && b.to === "degC"));
  await host.choose("preset", "SI (mm)");
  assert.match(host.innerHTML, /0.01 m = 42 mm/);
  await host.click("apply");
  assert.deepEqual(ctx.log.edits[0][0], [{ op: "set_units", units: { length: "mm" } }]);
});

test("uploads are limited, and both reply shapes are read", () => {
  assert.match(uploadProblem({ name: "a.zip", size: 65 * 1024 * 1024 }), /64 MB/);
  assert.match(uploadProblem({ name: "a.tfea", size: 11 * 1024 * 1024 }), /10 MB/);
  assert.match(uploadProblem({ name: "a.exe", size: 1 }), /type/);
  assert.equal(uploadProblem({ name: "A.TFEA.H5", size: 1 }), "");
  assert.equal(toBase64(new TextEncoder().encode("hello")), "aGVsbG8=");
  assert.equal(assetOf({ asset: { id: "1", name: "a.dxf", format: "dxf" } }).geometry, true);
  assert.equal(assetOf({ asset_id: "2", kind: "model", name: "a.tfea", summary: { dependencies: [1] } }).missing.length, 1);
});

const upload = (name) => ({ name, size: 4, arrayBuffer: async () => new TextEncoder().encode("data").buffer });

test("new study: blank, plate, examples, and import with inspect or editable copy", async () => {
  const host = fakeHost();
  const ctx = fakeCtx({
    "files/examples": { examples: [{ id: "V-01", title: EVIL, description: "slab" }] },
    "files/upload": { asset: { id: "abc", name: EVIL + ".tfea", format: "model", sha256: "f00", summary: { title: EVIL }, warnings: [EVIL], unresolved: [{ file: "p.step" }] } },
    "files/inspect": { model: { name: EVIL, tree: { groups: [{ label: EVIL, summary: "1", children: [] }] } }, results: null },
    "files/new-from": { ok: 1 },
  });
  await openNew(host, ctx);
  assert.match(host.innerHTML, /Verification V-01/);
  await host.file(upload("m.tfea"));
  assert.match(host.innerHTML, /source file is unchanged/);
  assert.match(host.innerHTML, /Missing dependencies/);
  assert.match(host.innerHTML, /f00/);
  await host.click("inspect");
  assert.match(host.innerHTML, /Read-only inspection/);
  assert.ok(!host.innerHTML.includes("<img"));
  assert.equal(ctx.log.studies.length, 0);
  for (const [act, arg] of [["copy", ""], ["example", "V-01"], ["start", "blank-axisymmetric"], ["start", "plate"]]) {
    const h = fakeHost();
    await openNew(h, ctx);
    if (act === "copy") await h.file(upload("m.tfea"));
    await h.click(act, arg);
  }
  assert.deepEqual(ctx.log.api.filter(([p]) => p === "files/new-from").map(([, b]) => b), [
    { source: "asset", id: "abc" }, { source: "example", id: "V-01" }, { source: "blank", analysis: "axisymmetric" }, { source: "plate" },
  ]);
  assert.equal(ctx.log.studies.length, 4);
});

test("CAD import previews at the chosen scale before it can be applied", async () => {
  const host = fakeHost();
  const ctx = fakeCtx({
    "files/upload": { asset: { id: "g1", name: "part.step", format: "step", summary: {} } },
    "files/geometry-preview": (b) => ({ ok: true, scale: b.scale, counts: { surfaces: 1, curves: 4, points: 4 }, bbox_m: [0, 0, 50 * b.scale, 40 * b.scale], warnings: [EVIL], curves: [[[0, 0], [1, 1]]] }),
  });
  await openImportGeometry(host, ctx);
  await host.file(upload("part.step"));
  assert.match(host.innerHTML, /50 × 40 mm/);
  assert.match(host.innerHTML, /wbt-outline/);
  assert.ok(!host.innerHTML.includes("<img"));
  await host.type("scale", "0.0254");
  assert.match(host.innerHTML, /data-testid="wbt-import" disabled/);
  await host.click("import");
  assert.equal(ctx.log.edits.length, 0);
  await host.click("scale", "0.0254");
  await host.click("import");
  assert.deepEqual(ctx.log.edits[0][0], [{ op: "import_geometry", asset: "g1", scale: 0.0254 }]);
  assert.equal(outlineSvg([]), "");
});

test("export shows losses and refusals, and Escape closes", async () => {
  const host = fakeHost();
  const file = { name: "m.tfea", bytes: 3, sha256: "aa", data_base64: "" };
  const ctx = fakeCtx({
    "export/model": { file, notes: [EVIL] },
    "export/model_schema1": { error: "cannot write a file for the original application: a rule" },
    "export/portable": { file, notes: [] },
  });
  await openExport(host, ctx);
  await host.click("build", "model");
  assert.match(host.innerHTML, /Not represented by the original reader/);
  assert.ok(!host.innerHTML.includes("<img"));
  await host.click("build", "model_schema1");
  assert.match(host.innerHTML, /wbt-refused-model_schema1[^>]*>cannot write/);
  await host.click("download", "model_schema1");
  await host.click("download", "model");
  assert.deepEqual(ctx.log.downloads, [file]);
  await host.click("build", "portable");
  assert.deepEqual(ctx.log.api.at(-1), ["export/portable", { include_results: false }]);
  host.fire("keydown", { key: "Escape" });
  assert.equal(ctx.log.closed, 1);
});
