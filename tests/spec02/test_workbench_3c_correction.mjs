// 3C correction: the limits card in Solve and the load groups in Properties (pure render rules).
// Run: node tests/spec02/test_workbench_3c_correction.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { limitsHtml } from "../../web/workbench/study_views.js";
import { loadGroupsHtml } from "../../web/workbench/wb_props.js";

const allowance = (extra = {}) => ({
  solve_attempts: { limit: 2, used: 2, left: 0, default: 12 },
  wall_time_s: { limit: 1800, used: 30, left: 1770, default: 1800 },
  job_wall_time_s: { limit: 600, default: 600 },
  highest: { solve_attempts: 1000, wall_time_s: 2592000, job_wall_time_s: 604800 }, stopped: null, ...extra,
});
const tag = (html, id) => html.match(new RegExp(`<[^>]*data-testid="${id}"[^>]*>`))?.[0] || "";

test("the limits card states limit, use and rest, and marks what is used up", () => {
  const html = limitsHtml({ allowance: allowance() });
  assert.match(html, /sx-limit-solve_attempts.*?<td>2<\/td><td>2<\/td><td class="sx-bad">none<\/td>/);
  assert.match(html, /30 min<small>1,800 s<\/small>/);
  assert.match(html, /sx-limit-next">No attempt is left: all 2 are used/);
  assert.ok(html.includes("Change limits") && !html.includes("sx-limit-form"));
  assert.equal(limitsHtml({ allowance: null }), "");
});

test("the form keeps unfinished text, escapes it and shows why a limit was refused", () => {
  const edit = { solve_attempts: '4"><b>', wall_time_s: "", job_wall_time_s: "600" };
  const html = limitsHtml({ allowance: allowance(), edit, error: "Enter 1 to 1,000" });
  assert.ok(html.includes('value="4&quot;&gt;&lt;b&gt;"') && !html.includes("<b>\""));
  assert.match(html, /role="alert"[^>]*>Enter 1 to 1,000/);
});

test("a stop stays visible beside the limits; a busy or closed study cannot edit", () => {
  const html = limitsHtml({ allowance: allowance({ stopped: { reason: "owner <stop>" } }), off: "A job is active" });
  assert.match(html, /owner &lt;stop&gt;.*Changing a limit does not lift the stop/);
  assert.match(html, /<button[^>]*disabled title="A job is active"/);
});

test("load groups list their loads and offer only what can change", () => {
  const load = (address, label, active) => ({ address, label, active });
  const model = {
    tree: { groups: [{ key: "loads", children: [{ address: "load:a", label: "Hot" }, { address: "load:b", label: "Cold" }] }] },
    load_groups: [{ name: "Ends <1>", loads: [load("load:a", "Hot", true), load("load:b", "Cold", false)] }, { name: "On", loads: [load("load:a", "Hot", true)] }, { name: "Empty", loads: [] }],
  };
  const html = loadGroupsHtml(model);
  assert.ok(html.includes("Ends &lt;1&gt;") && html.includes("2 loads, 1 active") && html.includes("Cold (suppressed)"));
  assert.ok(!tag(html, "wbp-group-off-0").includes("disabled") && !tag(html, "wbp-group-on-0").includes("disabled"));
  assert.ok(tag(html, "wbp-group-on-1").includes("disabled"));
  assert.ok(html.includes("no load of this model") && tag(html, "wbp-group-remove-2").includes("disabled"));
  assert.equal(loadGroupsHtml({ tree: { groups: [] } }), "");
});

test("the group form ticks its members; a read-only study disables every action", () => {
  const model = { tree: { groups: [{ key: "loads", children: [{ address: "load:a", label: "Hot" }] }] }, load_groups: [{ name: "G", loads: [{ address: "load:a", label: "Hot", active: true }] }] };
  const html = loadGroupsHtml(model, { was: "G", name: "G", picked: new Set(["load:a"]) }, true);
  assert.match(html, /data-groupload="load:a"[^>]* checked disabled/);
  for (const id of ["off-0", "on-0", "remove-0", "edit-0", "drop-0", "save"]) assert.ok(tag(html, `wbp-group-${id}`).includes("disabled"), id);
});
