// 3G, the direct path: the electronics cooling study from a blank page by the ordinary controls,
// four named cases against one limit, a finer mesh for the three cases near or above it, the
// comparison, a restart and the exported summary. No assistant takes part. Every value is typed by
// the test operator; every expected value is read back from the stored results or recomputed by
// readback_electronics.py. The published reference values of the reviewer are not in this file.
// Usage: node tests/browser/wb3g/direct.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { readFileSync, writeFileSync } from "node:fs";
import { BASE, OUT, ROOT, check, env, finish, serve, sleep, stopServer, tab } from "../wb3c/lib.mjs";
import { CARD, LIMIT_C, electronics } from "./help_electronics.mjs";

env.THERMALFEA_OPERATOR = "Test operator";
let server = await serve();
const h = await tab();
const e = electronics(h);
const J = JSON.stringify;
const seen = { runs: {}, reviews: {} };
const cases = "wbe-table-cases";
const waitText = (id, re, ms = 20000) => h.wait(`(()=>{const x=document.querySelector(${J(/^[#.[]/.test(id) ? id : `[data-testid="${id}"]`)}); return !!x&&${re}.test(x.innerText)})()`, ms);
const table = async () => h.ev(`[...document.querySelectorAll('[data-testid="${cases}"] tbody tr')].map(r=>[...r.children].map(c=>c.innerText.trim()))`);

try {
  await e.start();
  await e.newStudy("Electronics cooling");
  const key = await h.ev("new URL(location.href).searchParams.get('study')");
  check("A1 a blank study is Rev0", /Rev0/.test(await h.txt("sx-rev")));
  // ---- the question and the model card, before any geometry
  await h.click("sx-start-assistant");
  await h.click("sx-plan-edit-btn");
  await h.type("sx-plan-edit-question", "Does Component A or Component B exceed 85 °C when the ceramic/base contact deteriorates, and which remedy restores a margin?", { leave: false });
  await h.type("sx-plan-edit-criterion", "Peak of each component at or below 85 °C, on its own elements.", { leave: false });
  await h.type("sx-plan-edit-assumptions", CARD, { leave: false });
  await h.click("sx-plan-save");
  await waitText("sx-plan-question", "/Component A or Component B/");
  await h.click("sx-stage-define");
  if (await h.vis("sx-tab-props")) await h.click("sx-tab-props");
  await e.geometry(); await e.materials(); await e.parts(); await e.powers();
  await e.cooling(500); await e.contact(4000); await e.mesh(0.5, 0.25);
  const m = await e.model();
  writeFileSync(`${OUT}/model.json`, J(m, null, 1));
  check("A1 no open issue in the model", m.issues.filter((i) => i.severity === "error").length === 0, m.issues);
  check("A1 no object is said to miss its target", !/Missing target/.test(await h.txt("#sx-left")), await h.txt("#sx-left"));
  await h.shot("g01-model");
  await e.celsius();
  seen.reviews.Rev1 = await e.save(1);
  check("A1 each power is reviewed once, in total watts", /Power A: Heat Power · P 18 W\b/.test(seen.reviews.Rev1) && /Power B: Heat Power · P 9 W\b/.test(seen.reviews.Rev1), seen.reviews.Rev1.slice(0, 2500));
  await h.click("sx-stage-inspect");
  await h.click("sx-tab-mesh");
  await h.click("sx-generate-mesh");
  await h.waitId("sx-mesh-stats", 40000);
  await sleep(400);
  seen.mesh = await h.txt("#sx-right");
  check("A4 the inspection mesh is not a solution", /inspection|not solved|not a solution/i.test(seen.mesh), seen.mesh.slice(0, 900));
  await h.shot("g02-inspection-mesh");
  seen.runs.Nominal = await e.run(1);

  // ---- the limits belong to the study; the first case is named
  const evaluate = async () => { await h.click("sx-stage-evaluate"); await h.waitId("wbe-section-cases", 20000); await sleep(600); await h.click("wbe-section-cases"); await h.waitId("wbe-limits-keep", 20000); await sleep(500); };
  const name = async (label, reference) => {
    if (!(await waitText("wbe-case-name", "/^/", 8000))) throw new Error("no name field");
    await h.type("wbe-case-name", label);
    if (reference) await h.choose("wbe-case-reference", reference);
    await h.click("wbe-case-add");
    if (!(await h.waitId(`wbe-case-remove-${label}`, 20000))) throw new Error(`${label} not named: ${await h.txt("#sx-eval")}`);
    await sleep(500);
  };
  await evaluate();
  check("A3 without a limit nothing is judged", !/K, (within|over)/.test(await h.txt("#sx-lower")), await h.txt("#sx-lower"));
  check("A3 the unit of a limit stands beside its field", /Component A \[°C\]/.test(await h.txt("#sx-eval")), await h.txt("#sx-eval"));
  await h.type("wbe-limit-Component A", LIMIT_C);
  await h.type("wbe-limit-Component B", LIMIT_C);
  await h.type("wbe-limit-basis", "Owner requirement for this study");
  await h.shot("g03-limits");
  await h.click("wbe-limits-keep");
  check("A3 the limits are kept as version 1", await waitText("wbe-options-limits", "/version 1/"), await h.txt("#sx-eval"));
  await name("Nominal");
  await h.shot("g04-nominal");

  // ---- one change at a time; the last one restores the contact before it changes the cooling
  const change = async (rev, label, reference, edits) => {
    for (const [kind, object, field, value] of edits) await e.edit(kind, object, field, value);
    seen.reviews[label] = await e.save(rev);
    seen.runs[label] = await e.run(rev);
    await evaluate();
    await name(label, reference);
  };
  const contact = (v) => ["contact", "Ceramic/base contact", "conductance", v], cool = (v) => ["load", "Coolant", "h", v];
  await change(2, "Degraded", "Nominal", [contact(2000)]);
  await h.shot("g05-degraded");
  await change(3, "Improve contact", "Degraded", [contact(3000)]);
  await change(4, "Increase cooling", "Degraded", [contact(2000), cool(650)]);
  check("A2 the review names both edits against its real base", /3[,\s]?000[\s\S]*2[,\s]?000/.test(seen.reviews["Increase cooling"]) && /500[\s\S]*650/.test(seen.reviews["Increase cooling"]), seen.reviews["Increase cooling"].slice(0, 1500));

  // ---- the table against the stored results
  const four = await table();
  writeFileSync(`${OUT}/table.json`, J(four, null, 1));
  check("A5 four rows, each with its revision", four.length === 4 && ["Rev1", "Rev2", "Rev3", "Rev4"].every((r, i) => four[i][0].includes(r)), four);
  const minus = (s) => s.replace("\u2212", "-");
  for (const [i, label] of Object.keys(seen.runs).entries()) {
    const stored = await e.read("result/part_temperatures", { run_id: seen.runs[label] });
    for (const [j, part] of ["Component A", "Component B"].entries()) {
      const peak = stored.parts.find((p) => p.name === part).max.value_K, cell = minus(four[i][four[i].length - 3 + j]);
      const margin = LIMIT_C + 273.15 - peak;
      check(`A3 ${label}, ${part}: the page shows the stored peak and margin`, cell.includes((peak - 273.15).toFixed(2)) && cell.includes(`${margin > 0 ? "+" : ""}${margin.toFixed(2)} K`) && cell.includes(margin >= 0 ? "within" : "over"), { cell, peak, margin });
    }
  }
  check("A2 only the changed input separates a case from its reference", /Coolant/.test(await h.txt("wbe-case-changes")) && !/conductance/i.test(await h.txt("wbe-case-changes")), await h.txt("wbe-case-changes"));
  check("A5 the page fits the window", await h.fits());
  const overflow = await h.ev(`(()=>{const x=document.querySelector('[data-testid="${cases}"]').parentElement; return [x.scrollWidth,x.clientWidth]})()`);
  check("A5 the table needs no sideways scrolling", overflow[0] <= overflow[1] + 1, overflow);

  // ---- every case on one color scale, with the peaks marked
  const bar = [];
  for (const label of Object.keys(seen.runs)) {
    await h.click(`wbe-case-${label}`);
    await waitText("wbe-cases-note", "/one scale for 4 cases/");
    await sleep(900);
    bar.push(await h.ev(`document.querySelector('[data-testid="wbe-cases-note"]').innerText.match(/one scale.*/)[0]`));
    const marks = await h.ev(`document.getElementById('sx-center').innerText`);
    check(`A5 ${label}: both component peaks are on the drawing`, /Component A: /.test(marks) && /Component B: /.test(marks), marks.slice(0, 600));
    await h.shot(`g06-${label.toLowerCase().replace(/ /g, "-")}`);
  }
  check("A5 the scale is the same for all four", new Set(bar).size === 1, bar);
  // the same scale in both color displays; only the colors differ
  const ends = async () => { const x = (await h.txt("wb-legend")).match(/-?\d+(\.\d+)?/g).map(Number); return [Math.max(...x.slice(0, 7)), Math.min(...x.slice(0, 7))]; };
  await h.click("wbe-section-contour");
  await h.waitId("wbe-contour-continuous");
  const banded = await ends();
  await h.click("wbe-contour-continuous");
  await sleep(900);
  const smooth = await ends();
  check("A5 continuous colors keep the common scale", J(banded) === J(smooth) && /Continuous|continuous/.test(await h.txt("wb-legend")), [banded, smooth, await h.txt("wb-legend")]);
  await h.click("wbe-section-cases"); await sleep(700);
  await h.click("wbe-case-Nominal"); await sleep(900);
  check("A5 another case has the same scale in continuous colors", J(await ends()) === J(smooth), [await ends(), smooth]);
  await h.shot("g07-continuous-nominal");
  await h.click("wbe-section-contour"); await h.waitId("wbe-contour-banded"); await h.click("wbe-contour-banded"); await sleep(600);

  // ---- a pair, change in kelvin and no percentage of a temperature
  await h.click("wbe-section-cases");
  await sleep(500);
  await h.click("wbe-case-compare-Increase cooling");
  await waitText("wbe-table-compare", "/Peak of Component A/");
  const pair = await h.txt("wbe-table-compare");
  check("A2 the pair starts at Degraded", /Rev2 → Rev4/.test(await h.txt("wbe-compare-title")), await h.txt("wbe-compare-title"));
  check("A3 a temperature has no percentage", pair.split("\n").filter((l) => /Peak of/.test(l)).every((l) => !/%/.test(l)), pair);
  await h.shot("g08-compare");

  // ---- heat, contact and cooled face of the shown case
  await h.click("wbe-section-cases"); await sleep(400);
  await h.click("wbe-case-Degraded"); await sleep(900);
  await h.click("wbe-section-heat"); await sleep(900);
  seen.heat = await h.txt("#sx-lower");
  check("A4 the page closes the heat at 27 W and shows the contact", /27/.test(seen.heat) && /Ceramic\/base contact/.test(seen.heat), seen.heat.slice(0, 1500));
  await h.shot("g09-heat");

  // ---- the same cases on a finer mesh, each against its own coarse case
  const finer = [["Degraded, finer mesh", "Degraded", [cool(500)]], ["Improve contact, finer mesh", "Improve contact", [contact(3000)]], ["Increase cooling, finer mesh", "Increase cooling", [contact(2000), cool(650)]]];
  for (const [i, [label, reference, edits]] of finer.entries()) {
    if (!i) await e.mesh(0.25, 0.125);
    await change(5 + i, label, reference, edits);
  }
  const mesh = await h.txt("wbe-cases-mesh");
  seen.sensitivity = mesh;
  check("A4 three mesh checks are named as such", (mesh.match(/finer mesh/g) || []).length === 3 && /Component A/.test(mesh), mesh);
  await h.shot("g10-mesh-sensitivity");

  // ---- the limit changes: earlier verdicts stay as they were given
  await h.click("wbe-options-limits");
  await h.type("wbe-limit-Component A", 80);
  await h.click("wbe-limits-keep");
  await waitText("wbe-options-limits", "/version 2/");
  await sleep(500);
  const older = await h.ev(`document.querySelector('[data-testid="wbe-cases-older"]')?.textContent||''`);
  check("A3 the earlier verdicts keep the limit they used", /version 1/.test(older) && /85/.test(older), older);
  await h.shot("g11-limit-80");
  await h.click("wbe-options-limits");
  await h.type("wbe-limit-Component A", LIMIT_C);
  await h.click("wbe-limits-keep");
  await waitText("wbe-options-limits", "/version 3/");
  await sleep(500);
  const before = await table();

  // ---- close, restart, reopen: the same table and the same summary
  const out = async (format) => { const r = await e.post("cases/export", { format }); if (r.status !== 200) throw new Error(`export ${format}: ${r.status} ${J(r.data)}`); return r.data; };
  const first = await out("markdown");
  await h.click("sx-close");
  await waitText("sx-banner", "/is closed/");
  await stopServer(server);
  server = await serve();
  await h.c.send("Page.navigate", { url: `${BASE}/study.html?study=${key}` });
  await h.waitId("sx-stage-evaluate", 20000);
  await sleep(500);
  await evaluate();
  await waitText(cases, "/Increase cooling/");
  await sleep(1500);
  const after = await table();
  check("A5 the table is the same after a restart", J(after.map((r) => r.map((c) => c.replace("▸ ", "")))) === J(before.map((r) => r.map((c) => c.replace("▸ ", "")))), [before, after]);
  const second = await out("markdown"), file = await out("json");
  const plain = (t) => t.split("\n").filter((l) => !/^(Written|Exported|Generated)/i.test(l)).join("\n");
  check("A5 the summary is the same after a restart", plain(first.text) === plain(second.text));
  check("A5 the files hold no path, lease or handle", ![second.text, file.text].some((t) => /AppData|[A-Z]:\\\\|"lease"|study_handle/.test(t)));
  writeFileSync(`${OUT}/engineering-summary.md`, second.text);
  writeFileSync(`${OUT}/design-cases.json`, file.text);

  // ---- from one number back to what led to it
  await h.click("wbe-case-Increase cooling");
  await sleep(800);
  await h.click("wbe-history");
  await h.waitId("sx-hist-count", 15000);
  await sleep(1200);
  const history = await h.txt("sx-hist");
  check("A6 the trace of the result names its approval and its solve", /Solved Rev4/.test(history) && /saved Rev4/.test(history), history.slice(0, 1500));
  await h.shot("g12-trace");
  await h.click("sx-hist-all"); await sleep(800);
  const hist = (await e.post("history/export", { format: "markdown", filter_text: "" })).data;
  writeFileSync(`${OUT}/decision-history.md`, hist.text);
  check("the study has seven revisions and seven runs", /Rev7/.test(await h.txt("sx-rev")), await h.txt("sx-rev"));
  writeFileSync(`${OUT}/seen.json`, J({ key, root: "studies", ...seen, before }, null, 1));
  check("nothing was refused on the way", (await h.refused()).length === 0, await h.refused());
} catch (err) {
  check("the direct path finished", false, String(err?.stack || err));
  console.log("banner", await h.txt("sx-banner"), (await h.txt("#sx-right")).slice(0, 1200));
  await h.shot("error").catch(() => {});
}
finish(h);
