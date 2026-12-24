// Offline Node checks for 2C.2A.1 Investigations on the loaded source (pure helpers).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { portableSuite, sourceText, suiteFromLines, suiteSourceKey } from "../../web/workbench/runner.js";

const owner = (name) => JSON.parse(readFileSync(new URL(`./golden/${name}`, import.meta.url), "utf8"));

test("2C.2A.1: create-from-lines can target the loaded source (no references)", () => {
  const s = suiteFromLines("  What k is stored?  \nSecond\n", { suiteId: "x", name: "X", sampleKey: "loaded" });
  assert.deepEqual(s.source, { kind: "loaded" });
  assert.deepEqual(
    s.prompts.map((p) => [p.id, p.text, p.references]),
    [
      ["P01", "  What k is stored?  ", []],
      ["P02", "Second", []],
    ],
  );
  assert.deepEqual(suiteFromLines("a", { suiteId: "w", name: "W" }).source, { kind: "sample", sample_key: "wall" });
});

test("2C.2A.1: owner suites export literally (portable shape, text and order unchanged)", () => {
  for (const name of ["pump-behavior-12.json", "pump-original-7.json"]) {
    const raw = owner(name);
    assert.deepEqual(portableSuite(raw), raw);
    assert.equal(suiteSourceKey(raw), "loaded");
  }
  assert.equal(suiteSourceKey({ source: { kind: "sample", sample_key: "wall_asymmetric" } }), "wall_asymmetric");
});

test("2C.2A.1: source labels name kind, revision and snapshot, never a path", () => {
  const tfea = { kind: "loaded", source_kind: "tfea", revision: null, snapshot_id: "snap-1" };
  assert.equal(sourceText(tfea), "Loaded model · snapshot snap-1");
  assert.equal(sourceText(tfea, "closure.tfea"), "Loaded model · closure.tfea · snapshot snap-1");
  const st = { kind: "loaded", source_kind: "tfstudy", revision: 4, snapshot_id: "snap-2" };
  assert.equal(sourceText(st), "Loaded study · Rev4 · snapshot snap-2");
  assert.equal(sourceText({ kind: "sample", sample_key: "wall" }), "Reference wall");
});
