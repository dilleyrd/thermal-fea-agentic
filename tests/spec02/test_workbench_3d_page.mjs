// 3D: words, icons, marks and rules of the redesigned Workbench (pure functions, no DOM).
// Run: node tests/spec02/test_workbench_3d_page.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { duration, exactSeconds, longTime, plainEvidence } from "../../web/workbench/study_model.js";
import { evidenceHtml, groupedChanges, limitsHtml, nextJobText, runsTable, timelineHtml } from "../../web/workbench/study_views.js";
import { labelLayout, outwardSide } from "../../web/workbench/wb_canvas.js";
import { colorWords, defaultState, exportDiffers, resultTitle } from "../../web/workbench/wb_eval.js";
import { EXPORTS } from "../../web/workbench/wb_files.js";
import { STAGE_LOOK, notApplied } from "../../web/workbench/wb_page.js";
import { grouped, loadGroupsHtml, valueText } from "../../web/workbench/wb_props.js";
import { COOL, GROUPS, NEUTRAL, STATES, TYPES, WARM, edgeMarks, levelTones, stations } from "../../web/workbench/wb_symbols.js";
import { extentText } from "../../web/workbench/wb_review.js";
import { menuActions, plainIssue, rowText, treeHtml } from "../../web/workbench/wb_tree.js";

const page = readFileSync(new URL("../../web/workbench/study.html", import.meta.url), "utf8");
const node = (address, label, more = {}) => ({ key: address, address, label, summary: "", state: "ok", children: [], actions: [], ...more });
const loads = (children) => ({ tree: { groups: [{ key: "loads", label: "Loads", children, actions: [], state: "ok" }] }, issues: [] });

test("every icon that the page names exists as one SVG symbol of the sprite", () => {
  const names = [...Object.values(TYPES).map((t) => t.icon), ...Object.values(GROUPS), ...Object.values(STATES).map(([n]) => n)];
  for (const n of new Set(names)) assert.equal(page.split(`id="tfea-${n}"`).length, 2, n);
  assert.doesNotMatch(treeHtml(loads([node("load:1", "A", { type: "fixed_temperature", value: "400 K" })])), /\p{Extended_Pictographic}/u);
});

test("a row shows status, icon, name, value and actions in that order", () => {
  const html = treeHtml(loads([node("load:1", "Heater", { type: "heat_flux", value: "+5000 W/m²", state: "warning", actions: [{ action: "remove", enabled: true }] })]));
  const row = html.slice(html.indexOf('data-testid="wbp-node-load:1"'));
  const at = ["wbp-state-warning", 'data-icon="flux"', ">Heater<", "+5000 W/m²", 'data-testid="wbp-menu-load:1"'].map((s) => row.indexOf(s));
  assert.ok(at.every((v, i) => v > 0 && (!i || v > at[i - 1])), at.join());
});

test("an automatic name gets a readable alias; the exact identifier stays in the tooltip", () => {
  const n = node("geometry:rect_1", "rect_1", { alias: "Rectangle 1", type: "rectangle", value: "75 × 40 mm" });
  assert.equal(rowText(n).name, "Rectangle 1");
  assert.match(rowText(n).title, /rect_1/);
});

test("a condition without a target says so and is counted as not applied", () => {
  const lost = node("load:2", "Right condition", { type: "fixed_temperature", value: "Missing target", stored: "300 K", state: "error", target: { label: "Right edge", ok: false, why: "No boundary matches" } });
  const html = treeHtml(loads([lost]));
  assert.match(html, /Missing target/);
  assert.match(html, /wbp-missing/);
  assert.match(rowText(lost).title, /No boundary matches/);
  assert.equal([...notApplied(loads([lost]))].length, 1);
  assert.equal(menuActions({ address: "selection:x", actions: [{ action: "remove", enabled: true }] })[0].label, "Delete selection");
  assert.match(plainIssue("selection recipe 'Right edge' resolved to no entities"), /“Right edge” matches nothing/);
});

test("warm and cool are relative among active fixed temperatures only", () => {
  const s = (object, level, more = {}) => ({ object, kind: "fixed_temperature", level, active: true, ...more });
  assert.deepEqual(levelTones([s("a", 400), s("b", 300)]), { a: WARM, b: COOL });
  assert.deepEqual(levelTones([s("a", 400)]), { a: NEUTRAL });
  assert.deepEqual(levelTones([s("a", 350), s("b", 350)]), { a: NEUTRAL, b: NEUTRAL });
  assert.deepEqual(levelTones([s("a", 400), s("b", 300, { active: false })]), { a: NEUTRAL, b: NEUTRAL });
  assert.deepEqual(levelTones([{ object: "q", kind: "heat_flux", level: 900 }]), {});
});

test("flux arrows follow the sign; an unknown sign draws no direction", () => {
  const edge = [[0, 100], [100, 100]], into = edgeMarks("arrows", edge, { sign: 1 }), away = edgeMarks("arrows", edge, { sign: -1 }), open = edgeMarks("arrows", edge, { sign: null });
  assert.notEqual(into, away);
  assert.notEqual(open, into);
  assert.notEqual(open, away);
  assert.equal(stations(edge, 1000).length, 1);
  assert.deepEqual(stations([[0, 0], [0, 0]], 5), []);
  for (const mark of ["level", "hatch", "mirror", "total", "air", "waves", "pairs", "path"]) assert.doesNotMatch(edgeMarks(mark, edge, { sign: 1 }), /NaN|undefined/, mark);
});

test("marks stand outside the part, whichever way a boundary runs", () => {
  const square = [[0, 0], [1, 0], [1, 1], [0, 1]], drawing = (points) => ({ surfaces: [{ tag: 1, loops: [square] }], curves: [{ tag: 1, points, surfaces: [1] }] });
  const a = drawing([[0, 0], [1, 0]]), b = drawing([[1, 0], [0, 0]]);
  assert.equal(outwardSide(a, a.curves[0]), -outwardSide(b, b.curves[0]));
});

test("labels never overlap marks or each other; the preferred side and own places are kept", () => {
  const box = { width: 400, height: 300 }, it = (more) => ({ x: 200, y: 150, w: 80, h: 18, ...more });
  const [up] = labelLayout([it({ prefer: [0, -1] })], box);
  assert.ok(up.visible && up.top + up.h <= 150);
  const many = labelLayout(Array.from({ length: 9 }, (_, i) => it({ priority: i, prefer: [0, -1] })), { ...box, blocked: [{ left: 180, top: 140, w: 40, h: 20 }] }).filter((l) => l.visible);
  for (const a of many) for (const b of many) if (a !== b) assert.ok(a.left >= b.left + b.w || b.left >= a.left + a.w || a.top >= b.top + b.h || b.top >= a.top + a.h);
  const [selected] = labelLayout([it({ priority: 9, spots: [[10, 10]] }), it({ priority: 1, spots: [[10, 10]] })], box);
  assert.ok(selected.visible);
  assert.equal(labelLayout([it({ spots: [[390, 10]] })], box)[0].visible, false);
});

test("Evaluate hides the inputs by default; each stage has its own emphasis", () => {
  assert.equal(defaultState().contour.symbols, false);
  assert.equal(defaultState().contour.banded, true);
  assert.equal(defaultState().contour.levels, 12);
  for (const stage of ["define", "inspect", "review", "solve", "evaluate"]) assert.ok(STAGE_LOOK[stage], stage);
});

test("the line above a result names the run, its role and the stored size", () => {
  const run = { revision: 3, current: false };
  assert.equal(resultTitle({ quantity: "Temperature", run, role: "Baseline", bounds_m: [0, 0, 0.1, 0.04] }), "Temperature · Rev3 · Historical · Baseline · 100 × 40 mm");
  assert.equal(resultTitle({ quantity: "Temperature", run: { revision: 4, current: true }, bounds_m: [0, 0, 0.075, 0.04], length: "m", time: "t = 5 s" }), "Temperature · Rev4 · Current · 0.075 × 0.04 m · t = 5 s");
});

test("what an exported image does differently is listed, and nothing when nothing differs", () => {
  const c = defaultState().contour;
  assert.deepEqual(exportDiffers(c), []);
  assert.match(exportDiffers({ ...c, colormap: "gray" }).join(), /always use viridis/);
  assert.match(exportDiffers({ ...c, quantity: "flux_x", averaging: "element" }).join(), /per-element/);
  assert.match(exportDiffers({ ...c, smooth: false, hidden: ["part:a"], symbols: true }).join(), /interpolated.*hidden.*Condition symbols/i);
  assert.equal(colorWords(c), "Banded, 12 levels");
  assert.equal(colorWords({ ...c, banded: false }), "Continuous");
});

test("fields keep their server order under headings and none is lost", () => {
  const f = (name) => ({ name });
  const out = grouped(["name", "active", "selection", "q", "future"].map(f), "load");
  assert.deepEqual(out.map(([title, list]) => [title, list.map((x) => x.name)]), [["Name and state", ["name", "active"]], ["Where it acts", ["selection"]], ["What it applies", ["q", "future"]]]);
  assert.deepEqual(grouped([f("a")], "unknown"), [["", [f("a")]]]);
  assert.doesNotMatch(valueText({ kind: "data", value: { a: [1, null] } }), /[{}]|null/);
});

test("R1: a shortened history is said in plain words with the dataset in the details", () => {
  const raw = "steps/energy holds 5 step(s), 6 expected";
  assert.equal(plainEvidence(raw), "Energy history unavailable. Expected 6 saved steps, found 5.");
  assert.equal(plainEvidence("reactions/0 (Hot side) holds 7 step(s), 6 expected"), "Heat rate history of Hot side unavailable. Expected 6 saved steps, found 7.");
  assert.equal(plainEvidence("steps/time is missing"), "Time history unavailable. The results file does not contain it.");
  assert.equal(plainEvidence("results changed on disk"), "results changed on disk"); // never rewritten
  const html = evidenceHtml([raw]);
  assert.ok(html.includes("Expected 6 saved steps, found 5.") && html.includes("<details") && html.includes(raw));
  assert.ok(!evidenceHtml(["results <b>"]).includes("<details") && evidenceHtml(["results <b>"]).includes("&lt;b&gt;"));
  assert.equal(evidenceHtml([]), "");
  assert.match(runsTable({ runs: [{ run_id: "run-1", revision: 1, binding: "current", state: "complete", evidence: "invalid", evidence_problems: [raw] }] }), /found 5\..*steps\/energy holds 5/s);
});

test("R2: durations read naturally and the exact seconds stay visible", () => {
  assert.equal(longTime(1800), "30 min (1,800 s)");
  assert.equal(longTime(2592000), "30 days (2,592,000 s)");
  assert.equal(longTime(604800), "7 days (604,800 s)");
  assert.equal(duration(90061), "1 day 1 h 1 min 1 s");
  assert.equal(longTime(1.5), "1.5 s");
  assert.equal(exactSeconds(1769.4), "1,769.4 s");
  assert.equal(duration(null), "—");
});

const allowance = (attempts, left, cap) => ({ solve_attempts: { limit: 12, used: 12 - attempts, left: attempts, default: 12 }, wall_time_s: { limit: 1800, used: 1800 - left, left, default: 1800 }, job_wall_time_s: { limit: cap, default: 600 }, highest: { solve_attempts: 1000, wall_time_s: 2592000, job_wall_time_s: 604800 }, stopped: null });

test("R2: the card states which limit decides the next job", () => {
  assert.match(nextJobText(allowance(3, 1800, 600)), /up to 10 min \(600 s\): the cap for one job/);
  assert.match(nextJobText(allowance(3, 300, 600)), /up to 5 min \(300 s\): the study time that remains/);
  assert.match(nextJobText(allowance(0, 300, 600)), /No attempt is left/);
  assert.match(nextJobText(allowance(3, 0, 600)), /No solve time is left/);
  const html = limitsHtml({ allowance: allowance(3, 1800, 600) });
  assert.ok(html.includes("Remaining") && html.includes("Time per job (cap)"));
  assert.ok(!limitsHtml({ allowance: { ...allowance(3, 1800, 600), stopped: { reason: "x" } } }).includes("sx-limit-next"));
});

test("R2: the record of a changed limit shows old, new, kept use and who changed it", () => {
  const html = timelineHtml([{ event: "limits_changed", actor: "owner", source: "Workbench", limits: [{ limit: "wall_time_s", from: 1800, to: 3600 }, { limit: "solve_attempts", from: null, to: 20 }] }]);
  assert.match(html, /owner.*Workbench.*study solve time 30 min \(1,800 s\) → 1 h \(3,600 s\).*solve attempts preset → 20 · use so far kept/s);
});

test("R3: ungrouping and deleting are told apart, with names; an empty group is kept", () => {
  const load = (address, label, active = true) => ({ address, label, active });
  const model = { ...loads([node("load:a", "Hot"), node("load:b", "Cold")]), load_groups: [{ name: "Ends", loads: [load("load:a", "Hot"), load("load:b", "Cold")] }, { name: "Empty", loads: [] }], issues: [{ code: "no-temperature-reference", severity: "error", message: "no reference" }] };
  const html = loadGroupsHtml(model);
  assert.ok(html.includes("Ungroup, keep loads") && html.includes("Delete the 2 member loads"));
  assert.match(html, /Deleting removes 2 loads from the model: Hot, Cold/);
  assert.match(html, /the empty group is kept until you ungroup it/);
  assert.match(html, /wbp-group-reference.*No active temperature reference/);
  const said = Object.fromEntries(EXPORTS.map(([kind, , text]) => [kind, text]));
  assert.match(said.model, /groups only in a portable study/);
});

test("redefined selections are one line; every other change stays", () => {
  assert.deepEqual(groupedChanges(["Width 100 mm → 75 mm", "Selection A redefined", "Selection B redefined", "Selection C: rule unchanged, members changed"]), ["Width 100 mm → 75 mm", "2 selections with another definition: A, B", "Selection with the same rule and other members: C"]);
  assert.deepEqual(groupedChanges(null), []);
});

test("an extent is read without the box margin of the geometry kernel, and keeps real small sizes", () => {
  assert.equal(extentText(0.0009999, 0.0010001), "at 1 mm");
  assert.equal(extentText(-1e-7, 0.0500001), "0 mm to 50 mm");
  assert.match(extentText(0, 4e-7), /^0 mm to 0.0004 mm$/);
});
