// 3E: the assistant's connection in words (pure functions, no DOM).
// Run: node tests/spec02/test_workbench_3e_connection.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { connection, connectionHtml, connectionLine, costText, modeText } from "../../web/workbench/wb_connection.js";

const settings = { model: "openai/gpt-6-luna", max_provider_calls_per_ask: 8, max_tool_calls_per_ask: 16, max_output_tokens: 8192, reasoning_effort: "medium" };
const profile = { profile_id: "p1", name: "<Luna>", revision: 2, settings, settings_fingerprint: "f" };
const budget = { enforced: true, model: settings.model, route: "openai", limit_usd: "10.00", settled_usd: "0.0123", reserved_usd: "0.0980", remaining_usd: "9.8897", calls: 3, unresolved_calls: 1, stopped: null };
const path = (key, label) => ({ key, label });
const live = (more = {}) => ({ config: { key_present: true, execution_path: path("live_openrouter", "Live OpenRouter") }, active_profile: profile, profiles_state: { profiles: [profile] }, spending: { provider_calls: 3, reported_usd_decimal: "0.0123" }, ...more });
const fixture = { config: { key_present: true, execution_path: path("offline_fixture", "Offline fixture") }, active_profile: profile };

test("the header names the mode; a test provider never reads as live", () => {
  assert.equal(modeText(fixture).text, "Offline");
  assert.equal(modeText(live()).text, "Live · gpt-6-luna");
  assert.equal(modeText(live({ active_profile: null })).text, "Assistant off");
  assert.equal(modeText(null).text, "Assistant unavailable");
  const mock = live({ config: { key_present: true, execution_path: path("simulated_test_provider", "Simulated test provider") } });
  assert.equal(modeText(mock).text, "Simulated test provider · gpt-6-luna");
  assert.equal(connection(live({ config: { key_present: false, execution_path: path("live_openrouter", "") } })).state, "off");
});

test("cost keeps reported, held and free amounts apart, and says when nothing is enforced", () => {
  assert.match(costText(live()), /\$0\.0123 reported for 3 calls\. No spending limit is enforced here/);
  const text = costText(live({ spending: { budget } }));
  assert.match(text, /\$0\.0123 reported for 3 calls, \$0\.0980 held for 1 unresolved\. \$9\.8897 of the enforced \$10\.00 is free/);
  assert.match(costText(live({ spending: { budget: { ...budget, stopped: "a reply did not state its cost" } } })), /Paid calls are stopped: a reply did not state its cost/);
});

test("the dialog states model, limits, consent, sharing and end; names are escaped", () => {
  const html = connectionHtml({ status: live({ spending: { budget } }), chat: { conv: "c", revision: 3 }, powers: "your messages" });
  for (const words of ["openai/gpt-6-luna", "8192 output tokens", "no fallback model or provider", "given for saved Rev3", "your messages", "when you save", "&lt;Luna&gt;", "sx-conn-stop", "sx-conn-offline"]) assert.ok(html.includes(words), words);
  assert.ok(!html.includes("<Luna>"));
  const none = connectionHtml({ status: live(), chat: { conv: null }, powers: "x" });
  assert.match(none, /not given; you are asked before the first message is sent/);
  assert.ok(none.includes("nothing") && !none.includes("sx-conn-stop"));
});

test("offline offers no send control and tells how to start live", () => {
  const html = connectionHtml({ status: fixture, chat: null, powers: "x" });
  assert.match(html, /workbench\.ps1 -Live/);
  assert.ok(!html.includes("conn-create"));
  assert.equal(connectionLine(fixture), "");
});
