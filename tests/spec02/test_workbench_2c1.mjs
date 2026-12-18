// 2C.1 browser helpers (dependency-free Node tests).
import assert from "node:assert/strict";
import test from "node:test";

import { connectionsHtml, connectionsKey, groupConnections } from "../../web/workbench/connections.js";

const RESULT = {
  outcome: "ok",
  complete: true,
  connections: [
    { relation: "assigned_material", to_id: "material:Al", to_kind: "material", to_label: "Al", state: "assigned" },
    { relation: "adjacent_part", to_id: "p2", to_kind: "part", to_label: "Fin <b>block</b>", state: "perfect_continuity" },
    { relation: "adjacent_part", to_id: "p3", to_kind: "part", to_label: "Die", state: "explicit_contact" },
    { relation: "exterior_segment", to_id: "exterior:13", to_kind: "exterior_segment", to_label: "Exterior c13", state: "uncovered" },
  ],
};

test("2C.1 connections: grouped in server order with readable state labels", () => {
  const g = groupConnections(RESULT);
  assert.deepEqual(g.map((x) => [x.label, x.items.length]), [["Material", 1], ["Adjacent part", 2], ["Exterior segment", 1]]);
  const html = connectionsHtml({ status: "ok", result: RESULT }, (id) => id !== "exterior:13");
  assert.match(html, /perfect continuity, no contact/);
  assert.match(html, /no condition \(solver default q = 0\)/);
  assert.match(html, /data-locate-id="p2"/);
  assert.doesNotMatch(html, /data-locate-id="exterior:13"/); // no Explorer entry: plain text
  assert.match(html, /Fin &lt;b&gt;block&lt;\/b&gt;/); // labels are escaped data
  assert.match(html, /Nothing was sent/);
});

test("2C.1 connections: loading, failure and non-ok outcomes are explicit", () => {
  assert.match(connectionsHtml({ status: "loading" }, () => true), /Tracing/);
  assert.match(connectionsHtml({ status: "error", error: "x<y" }, () => true), /x&lt;y/);
  assert.match(connectionsHtml({ status: "ok", result: { outcome: "not_found" } }, () => true), /No typed relationships/);
  assert.equal(connectionsKey("h1", "id"), "h1|id");
});
