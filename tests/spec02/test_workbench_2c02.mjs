/**
 * Dependency-free Node tests for Workbench 2C.0.2 browser modules (WB-23 to WB-26).
 *
 * Run: node --test tests/spec02/test_workbench_2c02.mjs
 * Uses only local files; the vendored KaTeX module is imported from web/workbench/vendor.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  createExecutionView,
  eventOrdinal,
  minimalRevealScrollTop,
  neighborSeq,
  reconcileExecutionView,
} from "../../web/workbench/exec_nav.js";
import { renderAgentInspector, resetExecutionViewState } from "../../web/workbench/inspector.js";
import { containsMathMarkup, renderSafeMarkdown } from "../../web/workbench/markdown.js";
import {
  markMathUnavailable,
  renderMathExpression,
  setMathRenderer,
} from "../../web/workbench/math.js";
import { buildLiveIntentNoteHtml } from "../../web/workbench/panels.js";
import { buildReviewApplyPlan, createEmptyInspectorState } from "../../web/workbench/state.js";
import * as katex from "../../web/workbench/vendor/katex/katex.mjs";

const ev = (seq, type = "provider_started", payload = {}) => ({
  seq,
  type,
  elapsed_ms: seq * 3,
  ts_utc: "2026-12-17T00:00:00Z",
  payload,
});

// Representative Astra display equations (Q2–Q6) including the 22 mm derivation.
const ASTRA_BLOCKS = [
  "\\[\nR_{\\text{total}}=\\frac{L}{k_{\\text{eq}}A}\n\\]",
  "\\[\n\\boxed{k_{\\text{eq}}=6.667\\ \\text{W/(m·K)}}\n\\]",
  "\\[\nQ_{\\text{new}}=\\frac{\\Delta T}{R_{\\text{total}}}\n=\\frac{400-300}{0.400}\n\\]",
  "\\[\n\\boxed{h_c=750\\ \\text{W/(m²·K)}}\n\\]",
  "\\[\n\\boxed{h_c=-3{,}000\\ \\text{W/(m²·K)}}\n\\]",
  "\\[\nh_c\\rightarrow\\infty,\\qquad R_{\\text{joint}}\\rightarrow0\n\\]",
  "\\[\nh_c=\\frac{1}{(0.13333\\ldots)(0.010)}\n\\]",
  "\\[\nL_{\\text{hot}}=0.220\\times10\\times0.010\n=0.022\\ \\text{m}\n\\]",
  "\\[\n\\boxed{L_{\\text{hot}}=22\\ \\text{mm}}\n\\]",
  "\\[\n\\Delta T_{\\text{joint}}=QR_{\\text{joint}}\n=250\\times0.080\n=\\boxed{20\\ \\text{K}}\n\\]",
];

const DIAGRAM = [
  "```text",
  "  400 K ●",
  "         ╲",
  "           ╲  55 K drop",
  "  345 K       ●",
  "              │ 20 K drop",
  "```",
].join("\n");

test("WB-24: navigation helpers follow the actual ordered events, including gaps", () => {
  const gaps = [1, 4, 8, 9].map((s) => ev(s));
  assert.equal(neighborSeq(gaps, 4, 1), 8);
  assert.equal(neighborSeq(gaps, 8, -1), 4);
  assert.equal(neighborSeq(gaps, 9, 1), 9); // clamped at the end
  assert.equal(neighborSeq(gaps, 1, -1), 1); // clamped at the start
  assert.deepEqual(eventOrdinal(gaps, 8), { position: 3, total: 4, atStart: false, atEnd: false });
  assert.equal(eventOrdinal(gaps, 1).atStart, true);
  assert.equal(eventOrdinal(gaps, 9).atEnd, true);
  const sixteen = Array.from({ length: 16 }, (_, i) => ev(i + 1));
  assert.deepEqual(eventOrdinal(sixteen, 11), {
    position: 11,
    total: 16,
    atStart: false,
    atEnd: false,
  });
});

test("WB-24: minimal reveal never recenters a visible row", () => {
  assert.equal(minimalRevealScrollTop({ rowTop: 300, rowBottom: 340, viewTop: 280, viewHeight: 200 }), null);
  assert.equal(minimalRevealScrollTop({ rowTop: 100, rowBottom: 140, viewTop: 280, viewHeight: 200 }), 100);
  assert.equal(minimalRevealScrollTop({ rowTop: 500, rowBottom: 540, viewTop: 280, viewHeight: 200 }), 340);
});

test("WB-24: follow latest selects new events; paused view keeps selection and counts newer", () => {
  const running = { status: "running", events: [ev(1), ev(2), ev(3)] };
  let view = createExecutionView(running);
  assert.equal(view.follow, true);
  assert.equal(view.selectedSeq, 3);
  view = reconcileExecutionView(view, [...running.events, ev(4)]);
  assert.equal(view.selectedSeq, 4);
  assert.equal(view.pendingReveal, true);
  // Pause on #2 (manual investigation), then more events arrive.
  view = { ...view, follow: false, selectedSeq: 2, seenMaxSeq: 4, pendingReveal: false };
  view = reconcileExecutionView(view, [1, 2, 3, 4, 5, 6].map((s) => ev(s)));
  assert.equal(view.selectedSeq, 2);
  assert.equal(view.newerCount, 2);
  assert.equal(view.pendingReveal, false);
  const done = createExecutionView({ status: "answer_ready", events: [ev(1), ev(2)] });
  assert.equal(done.follow, false);
  assert.equal(done.selectedSeq, 2);
});

test("WB-24: Execution tab renders ordinal, accessible nav and per-question selection", () => {
  resetExecutionViewState();
  const events = [1, 4, 8, 9].map((s, i) =>
    ev(s, i === 3 ? "question_completed" : "provider_started", i === 3
      ? { status: "clarification_needed", intent: "clarification", intent_basis: "inferred", next_action: "user_input", intent_signal_status: "absent" }
      : {}),
  );
  const trace = { request_id: "rq-1", status: "clarification_needed", events, invocations: [] };
  const state = {
    liveSession: { conversationId: "conv-x", traces: [trace], calculationsById: new Map() },
    liveStatus: {},
    inspector: { ...createEmptyInspectorState(), mode: "dock", tab: "Execution", selectedRequestId: "rq-1" },
  };
  const el = { innerHTML: "", hidden: false };
  renderAgentInspector(el, state);
  assert.ok(el.innerHTML.includes("4 of 4"));
  assert.ok(el.innerHTML.includes('aria-label="Previous event"'));
  assert.ok(el.innerHTML.includes('data-exec-nav="next" aria-label="Next event" disabled'));
  assert.ok(el.innerHTML.includes('role="listbox"'));
  assert.ok(/data-insp-event-seq="9" aria-selected="true" tabindex="0"/.test(el.innerHTML));
  assert.ok(el.innerHTML.includes("Intent:</b> clarification"));
  assert.ok(el.innerHTML.includes('data-exec-key="conv-x|rq-1"'));
  // Clearing view state never carries a selection into another conversation.
  resetExecutionViewState();
  const other = { ...state, liveSession: { ...state.liveSession, conversationId: "conv-y" } };
  renderAgentInspector(el, other);
  assert.ok(el.innerHTML.includes('data-exec-key="conv-y|rq-1"'));
});

test("WB-23: Context tab states effective exclusion; legacy records say not recorded", () => {
  resetExecutionViewState();
  const proj = {
    history_mode: "full",
    included_count: 1,
    excluded_count: 0,
    included_question_ids: ["q1"],
    excluded_questions: [],
    retain_prior_tool_payloads: false,
    policy_note: "Earlier exchanges can include assistant replies and calculation summaries. Original tool requests and results are excluded.",
    prior_tool_payloads: { requested: false, effective: false },
  };
  const base = {
    liveStatus: {},
    inspector: { ...createEmptyInspectorState(), mode: "dock", tab: "Context", selectedRequestId: "q2",
      contextPreview: { history_projection: proj, capacity: {}, attached_objects: [] } },
  };
  const mk = (p) => ({ ...base, liveSession: { conversationId: "c", traces: [{ request_id: "q2", status: "answer_ready", events: [], invocations: [], history_projection: p }] } });
  const el = { innerHTML: "", hidden: false };
  renderAgentInspector(el, mk(proj));
  assert.ok(el.innerHTML.includes("requested off · effective excluded"));
  assert.ok(el.innerHTML.includes("Original tool requests and results are excluded."));
  const legacy = { history_mode: "full", included_count: 0, excluded_count: 0, retain_prior_tool_payloads: true };
  renderAgentInspector(el, mk(legacy));
  assert.ok(el.innerHTML.includes("effective not recorded (record predates 2C.0.2)"));
});

test("WB-23: review blocks a saved revision that requests raw tool retention", () => {
  const saved = {
    profile_id: "p1",
    revision: 3,
    name: "Legacy",
    settings_fingerprint: "f".repeat(64),
    settings: {
      gateway: "openrouter", model: "v/m", reasoning_effort: null, max_output_tokens: 8192,
      history_mode: "full", recent_exchanges: 6, retain_prior_tool_payloads: true,
      max_provider_calls_per_ask: 20, max_tool_calls_per_ask: 50, repeated_failure_guard: 3,
      context_capacity_tokens: null, advisory_cost_warning_usd: null,
    },
  };
  const res = buildReviewApplyPlan({ profile_id: "p1", revision: 3, name: "Legacy", settings: { ...saved.settings } }, [saved]);
  assert.equal(res.ok, false);
  assert.equal(res.reason, "unsupported_setting");
  // Turning it off in the draft requires saving first (WB-19 binding preserved).
  const edited = buildReviewApplyPlan(
    { profile_id: "p1", revision: 3, name: "Legacy", settings: { ...saved.settings, retain_prior_tool_payloads: false } },
    [saved],
  );
  assert.equal(edited.reason, "unsaved_edits");
});

test("WB-25: conversation intent note reflects typed fields only", () => {
  const html = buildLiveIntentNoteHtml({ intent: "clarification", intentBasis: "inferred" }, 1);
  assert.ok(html.includes("Awaiting your input"));
  assert.ok(html.includes("inferred from wording (approximate)"));
  assert.ok(html.includes("1 ThermalFEA calculation completed in this turn"));
  assert.equal(buildLiveIntentNoteHtml({ text: "Which goal?" }, 0), "");
  assert.ok(buildLiveIntentNoteHtml({ intent: "answer", intentBasis: "explicit_signal" }).includes("model signal"));
});

test("WB-26: renderer unavailable keeps escaped source with a discreet marker", () => {
  markMathUnavailable();
  const html = renderSafeMarkdown("\\[\nR=\\frac{L}{kA}\n\\]");
  assert.ok(html.includes("md-math-fallback"));
  assert.ok(html.includes("TeX source · not typeset"));
  assert.ok(html.includes("R=\\frac{L}{kA}"));
  assert.ok(!html.includes('class="katex'));
});

test("WB-26: Astra equations typeset; diagrams, code, currency and hostile input stay literal", () => {
  setMathRenderer(katex);
  for (const src of ASTRA_BLOCKS) {
    const html = renderSafeMarkdown(src);
    assert.ok(html.includes('class="katex-display"'), src);
    assert.ok(!html.includes("md-math-fallback"), src);
    assert.ok(html.includes('<annotation encoding="application/x-tex">'), src);
  }
  const mm = renderSafeMarkdown("\\[\n\\boxed{h_c=750\\ \\text{W/(m²·K)}}\n\\]");
  assert.ok(mm.includes("m²·K"), "Unicode SI units survive");

  const diagram = renderSafeMarkdown(DIAGRAM);
  assert.ok(diagram.startsWith('<pre class="md-code"><code>'));
  assert.ok(diagram.includes("           ╲  55 K drop\n  345 K       ●"));

  const inline = renderSafeMarkdown(
    "Use \\(R=\\frac{L}{kA}\\) and $$Q=\\Delta T/R$$; `\\(not math\\)` costs $5 or $0.05.",
  );
  assert.equal((inline.match(/md-math-inline/g) || []).length, 2);
  assert.ok(inline.includes("<code>\\(not math\\)</code>"));
  assert.ok(inline.includes("costs $5 or $0.05."));

  const fenced = renderSafeMarkdown("```\n\\[ x^2 \\]\n**not bold**\n```");
  assert.ok(!fenced.includes("katex") && fenced.includes("**not bold**"));

  const hostile = renderSafeMarkdown(
    "\\[ \\href{javascript:alert(1)}{x} \\]\n\n\\(\\htmlClass{x}{y}\\)\n\n<script>alert(1)</script> \\(\\text{<img src=x onerror=alert(1)>}\\)",
  );
  // No active markup: no dangerous tags and no event/link attributes inside any tag.
  // (Escaped source text such as "javascript:" may appear as inert characters.)
  assert.ok(!/<(a|script|img|iframe|style)\b/i.test(hostile));
  assert.ok(!/<[^>]*\s(on\w+|href|src)\s*=/i.test(hostile));
  assert.ok(hostile.includes("md-math-fallback"));

  const bad = renderSafeMarkdown("\\[ \\frac{1}{ \\]");
  assert.ok(bad.includes("unsupported or invalid expression"));
  const unclosed = renderSafeMarkdown("\\[\nR = \\frac{L}{kA}\npartial reply");
  assert.ok(unclosed.includes("partial reply") && !unclosed.includes("katex"));

  // Bounded input: oversized expressions fall back instead of rendering.
  const huge = renderMathExpression("x+".repeat(2000), { display: true });
  assert.equal(huge.ok, false);
  assert.equal(huge.reason, "too_long");

  // Macros never persist between expressions.
  renderSafeMarkdown("\\(\\gdef\\foo{1}\\foo\\)");
  assert.ok(renderSafeMarkdown("\\(\\foo\\)").includes("md-math-fallback"));

  assert.equal(containsMathMarkup("cost $5"), false);
  assert.equal(containsMathMarkup("\\(x\\)"), true);
});
