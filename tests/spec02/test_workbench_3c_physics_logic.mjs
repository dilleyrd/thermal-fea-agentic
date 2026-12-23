// Pure logic added for the 3C physics ledger: run with node.
import assert from "node:assert/strict";
import test from "node:test";
import { decimalComma, filmSpec, libraryOps, loadMissing, plainLabel, sectionPair } from "../../web/workbench/wb_props.js";
import { entry, htcSpec, previewLine } from "../../web/workbench/wb_tools.js";

test("a cross-section and its diameter ratio are sent together", () => {
  const circular = { cross_section: "circular", diameter_ratio: null };
  assert.ok(sectionPair("cross_section", "annulus_inner", undefined, circular).wait);
  assert.deepEqual(sectionPair("diameter_ratio", 0.5, "annulus_inner", circular).fields,
    { cross_section: "annulus_inner", diameter_ratio: 0.5 });
  assert.deepEqual(sectionPair("cross_section", "square", undefined, circular).fields, { cross_section: "square" });
});

test("a ratio left in the calculator is not sent for a circular duct", () => {
  const c = { id: "duct_internal", needs_fluid: false, inputs: [{ name: "cross_section" }, { name: "diameter_ratio" }] };
  const form = { "in.cross_section": "circular", "in.diameter_ratio": "0.5" };
  assert.deepEqual(htcSpec(c, form, {}).inputs, { cross_section: "circular" });
});

test("a radiation or correlation load names what is missing", () => {
  assert.match(loadMissing({ kind: "radiation_ambient" }), /emissivity.*temperature/);
  assert.match(loadMissing({ kind: "radiation_ambient", emissivity: { value: 1.5 }, T_inf: { value: 300 } }), /at most 1/);
  assert.equal(loadMissing({ kind: "radiation_ambient", emissivity: 0.8, T_inf: { value: 300 } }), null);
  assert.match(loadMissing({ kind: "correlation_convection", fluid: "Air" }), /correlation/);
  assert.equal(loadMissing({ kind: "heat_flux" }), null);
});

test("the film preview sends the load's own inputs and the trial wall temperature", () => {
  const fields = [{ name: "correlation", si: "plate_forced_avg" }, { name: "fluid", si: "Air" },
    { name: "T_inf", si: { mode: "constant", value: 300 } }, { name: "velocity", si: { mode: "constant", value: 2 } }];
  const info = { id: "plate_forced_avg", inputs: [{ name: "velocity", quantity: "velocity", unit: "m/s" }] };
  const spec = filmSpec(fields, info, { T: "350", unit: "K" });
  assert.deepEqual(spec.T_surface, { value: 350, unit: "K" });
  assert.deepEqual(spec.T_inf, { value: 300, unit: "K" });
  assert.deepEqual(spec.inputs.velocity, { value: 2, unit: "m/s" });
});

test("a library entry replaces a model material and keeps its parts", () => {
  const ops = libraryOps("Solid", "Copper", [{ address: "part:p1" }, { address: "mesh:x" }], ["Solid", "Copper (new)"]);
  assert.deepEqual(ops.map((o) => o.op), ["add_material", "edit_part", "remove_object", "rename_object"]);
  assert.equal(ops[0].name, "Copper (new 2)");
  assert.equal(ops.at(-1).name, "Solid");
});

test("stored identifiers are worded plainly", () => {
  assert.equal(plainLabel("per_region"), "a value per part");
  assert.equal(plainLabel("from_results"), "from a stored result");
  assert.equal(plainLabel("circular"), "circular");
});

test("the load preview names fields and the correlation in words", () => {
  const c = { id: "plate_forced_avg", title: "Flat plate, average" };
  assert.equal(previewLine("correlation", "plate_forced_avg", c), "Correlation: Flat plate, average");
  assert.equal(previewLine("T_inf", { value: 300, unit: "K" }, c), "Fluid temperature: 300 K");
  assert.equal(previewLine("char_length", { value: 0.2, unit: "m" }, c), "Characteristic length: 0.2 m");
});

test("a decimal comma is a point, but 1,000 is never guessed to be one", () => {
  for (const [typed, read] of [["2,5", "2.5"], ["0,125", "0.125"], ["-12,75 mm", "-12.75 mm"], ["1,000", "1,000"], ["12,500 W", "12,500 W"], ["1,0000", "1.0000"]]) {
    assert.equal(decimalComma(typed), read);
  }
  assert.equal(entry("1,000"), "1,000");
  assert.equal(entry("2,5"), 2.5);
});
