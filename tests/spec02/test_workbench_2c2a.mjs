// 2C.2A browser helpers (dependency-free Node tests): reply views, request view, guard
// banner, evidence counts, contact-side provenance and construction-stage rows.
import assert from "node:assert/strict";
import test from "node:test";

import { constructionStagesHtml, provenanceLabel } from "../../web/workbench/connections.js";
import {
  diffCalls,
  pickCall,
  renderEvidenceCounts,
  renderRepeatGuard,
  renderRequestView,
} from "../../web/workbench/inspector.js";
import { responseViewFor, responseViewHtml, setResponseView } from "../../web/workbench/response_view.js";

const ORIGINAL = "  <script>alert(1)</script>\n```fence```\n$$x$$\n[[thermalfea-intent: answer]]\n";

test("2C.2A reply views: original is inert, copyable text and formatted is the default", () => {
  const m = {
    trace: { request_id: "q-1" },
    original: {
      original: { availability: "present", text: ORIGINAL, bytes: ORIGINAL.length },
      transformations: ["Intent marker line removed for display and history."],
    },
  };
  const rv = responseViewHtml(m);
  assert.equal(rv.view, "formatted");
  assert.match(rv.originalHtml, /hidden/);
  assert.ok(!rv.originalHtml.includes("<script>"));
  assert.match(rv.originalHtml, /&lt;script&gt;/);
  assert.match(rv.originalHtml, /Copy original/);
  assert.match(rv.switchHtml, /Execution record/);
  setResponseView("q-1", "original");
  assert.equal(responseViewFor("q-1"), "original");
  assert.ok(!responseViewHtml(m).originalHtml.includes("hidden"));
  // A record without an original renders no switch (older replies keep their disclosure).
  assert.equal(responseViewHtml({ trace: { request_id: "x" } }).switchHtml, "");
});

const RECORDS = {
  requests: [
    {
      invocation_index: 1, state: "returned", model: "v/m", transport: "injected_test_transport",
      byte_counts: { body_bytes: 900, messages_bytes: 600, tools_bytes: 300 },
      usage: { prompt_tokens: null, completion_tokens: null, basis: "unavailable" },
      messages: [
        { ordinal: 1, role: "system", origin: "system", entry_id: "c-sys", inclusion: "new", availability: "withheld", bytes: 100 },
        { ordinal: 2, role: "user", origin: "current_question", entry_id: "c-q", inclusion: "new", availability: "included", bytes: 50 },
      ],
      tools: [{ ordinal: 1, name: "inspect_model", entry_id: "c-t", inclusion: "new", bytes: 300 }],
      settings: { model: "v/m" },
      history: { excluded: [] },
      unknowns: ["Gateway transformations are not observable."],
    },
    {
      invocation_index: 2, state: "returned", model: "v/m", transport: "injected_test_transport",
      byte_counts: { body_bytes: 1200 }, usage: null,
      messages: [
        { ordinal: 1, role: "system", origin: "system", entry_id: "c-sys", inclusion: "repeated", availability: "withheld", bytes: 100 },
        { ordinal: 2, role: "user", origin: "current_question", entry_id: "c-q", inclusion: "repeated", availability: "included", bytes: 50 },
        { ordinal: 3, role: "assistant", origin: "current_turn", entry_id: "c-a", inclusion: "new", availability: "included", bytes: 80, tool_call_ids: ["k1"] },
        { ordinal: 4, role: "tool", origin: "current_turn", entry_id: "c-r", inclusion: "new", availability: "included", bytes: 90, tool_call_id: "k1", evidence_ids: ["inspection-1"] },
      ],
      tools: [{ ordinal: 1, name: "inspect_model", entry_id: "c-t", inclusion: "repeated", bytes: 300 }],
      settings: {}, history: { excluded: [{ question_id: "q0", reason: "excluded_incomplete_status:error" }] },
    },
  ],
  responses: [{ invocation_index: 2, original: { availability: "present", text: "<b>Done</b>", bytes: 11 }, transformations: [] }],
  content: {
    "c-sys": { text: null, note: "System instructions are identified by version and fingerprint only.", instruction_id: "inst-1" },
    "c-q": { text: "Engineer question: <img src=x>" },
    "c-a": { text: "", tool_calls: [{ call_id: "k1", tool: "inspect_model", arguments: {} }] },
    "c-r": { text: '{"outcome":"ok","inspection_id":"inspection-1"}' },
    "c-t": { text: '{"type":"function"}' },
  },
};

test("2C.2A request view: call selector, changes, ordered messages, tools field and original", () => {
  assert.deepEqual(diffCalls(RECORDS.requests[0], RECORDS.requests[1]), { added: 2, kept: 2, removed: 0 });
  assert.equal(pickCall(RECORDS, 1).invocation_index, 1);
  assert.equal(pickCall(RECORDS, undefined).invocation_index, 2);
  const html = renderRequestView(RECORDS, 2, "q1");
  assert.match(html, /Call #1/);
  assert.match(html, /aria-pressed="true">Call #2/);
  assert.match(html, /2 new, 2 included again, 0 no longer included/);
  assert.match(html, /Included again/);
  assert.match(html, /Withheld/);
  assert.match(html, /data-evidence-id="inspection-1"/);
  assert.match(html, /Tool definitions \(separate request field\)/);
  assert.match(html, /Unavailable \(not reported\)/);
  assert.match(html, /q0<\/span> · excluded_incomplete_status:error/);
  assert.ok(!html.includes("<img src=x>") && !html.includes("<b>Done</b>"));
  assert.match(html, /Copy original/);
  const first = renderRequestView(RECORDS, 1, "q1");
  assert.match(first, /First call of this question/);
});

test("2C.2A guard banner and evidence counts state specifics", () => {
  const g = {
    threshold: 3, observed_count: 3,
    signatures: [{ tool: "inspect_object", target: "name 'barrier_foot'", failure_category: "ambiguous", rounds: [1, 2, 3], attempt_indexes: [1, 3, 4] }],
    unsent_feedback_attempt_indexes: [4],
  };
  const html = renderRepeatGuard(g);
  assert.match(html, /3 consecutive model calls \(threshold 3\)/);
  assert.match(html, /#1, #2, #3/);
  assert.match(html, /attempts #4 were recorded but not sent/);
  assert.equal(renderRepeatGuard(null), "");
  const trace = { evidence_generated: false, invocations: [{ tool_attempts: [{ inspection_id: "inspection-1" }, { inspection_id: "inspection-2" }] }] };
  assert.equal(renderEvidenceCounts(trace), "2 inspections");
});

test("2C.2A contact sides provenance and construction-stage rows", () => {
  assert.equal(provenanceLabel({ relation: "side", provenance: "declared contact sides" }), "declared sides");
  assert.match(provenanceLabel({ relation: "contact", provenance: "built topology (shared boundary under the contact)" }), /built geometry/);
  assert.equal(provenanceLabel({ relation: "adjacent_part", provenance: "built topology" }), "");
  const stages = {
    candidates: [
      { part_ids: ["p1", "p2"], disposition: "resolved", treatments: ["explicit_contact"], uncertainty: null },
      { part_ids: ["p1", "p3"], disposition: "indeterminate", treatments: [], uncertainty: "No <mapping>.", next_check: "Inspect." },
    ],
  };
  const html = constructionStagesHtml(stages, "p1", (id) => ({ p2: "barrier", p3: "liner" })[id]);
  assert.match(html, /barrier<\/b> · connected in the final geometry \(explicit contact\)/);
  assert.match(html, /final state undetermined/);
  assert.match(html, /No &lt;mapping&gt;\./);
  assert.equal(constructionStagesHtml(stages, "p9", String), "");
});
