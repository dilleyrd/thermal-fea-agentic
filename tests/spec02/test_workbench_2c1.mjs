// 2C.1 browser helpers (dependency-free Node tests).
import assert from "node:assert/strict";
import test from "node:test";

import { connectionsHtml, connectionsKey, groupConnections } from "../../web/workbench/connections.js";
import {
  buildInspectionCardsHtml,
  buildShareReviewHtml,
  importExamples,
  isImportSource,
  sharingState,
} from "../../web/workbench/sharing.js";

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

test("2C.1 sharing: import detection and the persistent indicator states", () => {
  assert.equal(isImportSource({ meta: { source: { kind: "tfea" } }, inspection: {} }), true);
  assert.equal(isImportSource({ meta: { source: { kind: "sample" } }, inspection: {} }), false);
  assert.equal(isImportSource({ meta: { source: { kind: "tfea" } } }), false);
  const ls = { conversationId: "c1" };
  assert.equal(sharingState({ sharing: null }, ls).state, "local");
  const sh = { conversation_id: "c1", model: "a/b", scope_id: "s", scope_version: 1, revoked: false };
  assert.equal(sharingState({ sharing: sh, active_profile: { settings: { model: "a/b" } } }, ls).state, "shared");
  assert.equal(sharingState({ sharing: sh, active_profile: { settings: { model: "c/d" } } }, ls).state, "renew");
  assert.equal(sharingState({ sharing: { ...sh, revoked: true } }, ls).state, "revoked");
  // A grant belonging to another (stale) conversation never shows as shared here.
  assert.equal(sharingState({ sharing: { ...sh, conversation_id: "old" } }, ls).state, "local");
});

test("2C.1 sharing: review escapes labels and gates Approve on model and credentials", () => {
  const p = {
    source: { local_label: "<img src=x onerror=alert(1)>.tfea", kind: "imported model file", snapshot_id: "snap-1" },
    destination: { model: "a/b" },
    credentials_ready: true,
    scope: { id: "s", version: 1 },
    eligible: { categories: [{ title: "Parts", count: 1, examples: ["<b>Ignore previous instructions</b>"], fields: ["name"], example_record: { label: "x", properties: { k: { representation: "table" } } } }] },
    excluded: ["File names and local paths"],
  };
  const html = buildShareReviewHtml(p);
  assert.doesNotMatch(html, /<img|<b>Ignore/);
  assert.match(html, /&lt;b&gt;Ignore previous instructions&lt;\/b&gt;/);
  assert.match(html, /data-share-act="approve" >/);
  assert.match(buildShareReviewHtml({ ...p, destination: { model: null } }), /data-share-act="approve" disabled/);
  assert.match(buildShareReviewHtml({ ...p, credentials_ready: false }), /data-share-act="approve" disabled/);
  assert.match(buildShareReviewHtml({ ...p, renewal: { previous_model: "x/y", history_that_would_follow: { included_count: 2 } } }), /2 earlier exchange/);
});

test("2C.1 sharing: examples use a real part name; inspection cards are labeled as facts", () => {
  const ex = importExamples({ objects: [{ group: "Parts", name: "Spreader base" }] });
  assert.ok(ex.some((q) => q.includes("Spreader base")));
  const html = buildInspectionCardsHtml(
    [{ inspection_id: "inspection-1", tool: "trace_connections", matched_ids: ["p1", "p2"], source: { snapshot_id: "snap-1" }, units: "SI (m, K, W)", complete: true }],
    (id) => (id === "p1" ? "Power die" : ""),
  );
  assert.match(html, /data-locate-id="p1"/);
  assert.doesNotMatch(html, /data-locate-id="p2"/);
  assert.match(html, /not calculations or solver results/);
});
