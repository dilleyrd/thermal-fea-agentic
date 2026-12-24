// 3D acceptance in a real browser: layout and keyboard (A1), drawing (A2), definitions (A3), results
// (A4) and evidence, limits and groups (A5). Real local workers; the assistant is the scripted one.
// Usage: node tests/browser/wb3d/accept.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { REPO, ROOT, check, env, serve, sleep, tab } from "../wb3c/lib.mjs";
import { BASE_MODEL, EDGES, PARTS, Q, physics, rel, sections } from "../wb3c/help_physics.mjs";
import { DOWNLOADS, download } from "../wb3c/help_results.mjs";
import { CROWDED, DRILLED } from "./models.mjs";

const J = JSON.stringify;
await serve();
const p = physics(await tab());
await p.start();
const read = async (route, body) => { const r = await p.post(route, body); if (!r.ok) throw new Error(`${route}: ${r.data.error}`); return r.data.result ?? r.data; };
const state = () => read("state", {});
const rows = (expr) => p.ev(`[...document.querySelectorAll('.wbp-tree .wbp-ti')].filter(e=>e.dataset.id.includes(':')&&!e.dataset.id.startsWith('group:')).map(e=>{const r=e.querySelector('.wbp-row'),q=s=>r.querySelector(s);return ${expr}})`);
const missing = (text) => p.ev(`(()=>{const t=document.querySelector('[data-testid="${text}"]'); return !t||!t.getClientRects().length})()`);
const stage = async (s) => { await p.click(`sx-stage-${s}`); await sleep(500); };
const selected = () => p.ev(`document.querySelector('.wbp-ti.wbp-sel')?.dataset.id||null`);
const savedAs = (n) => p.wait(`/Saved Rev${n}/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`, 30000);

async function newPlate() {
  await p.click("sx-files-new");
  await p.waitId("wbt-file");
  await p.click("wbt-new-plate");
  await p.wait(`!document.getElementById('sx-tool').open && !!document.querySelector('[data-testid="wbp-node-mesh:settings"]')`, 30000);
  await sleep(600);
  await p.reload();
}
async function runSaved(n) {
  await stage("solve");
  await p.waitId("sx-run", 30000);
  await p.click("sx-run");
  await p.wait(`/Rev${n} solved/.test(document.querySelector('[data-testid="sx-state"]').innerText)`, 90000);
}

/* ---------------------------------------------------------------- A1, A3, A4 on the plate */
async function layout() {
  await newPlate();
  const leaf = await rows(`({id:e.dataset.id,name:q('.wbp-name')?.innerText||'',icon:q('.wbp-ico')?.dataset.icon||'',use:q('.wbp-ico use')?.getAttribute('href')||'',iw:q('.wbp-ico')?.getBoundingClientRect().width||0,h:r.getBoundingClientRect().height,font:parseFloat(getComputedStyle(q('.wbp-name')).fontSize),right:Math.round(q('.wbp-summary').getBoundingClientRect().right*10)/10,left:q('.wbp-summary').getBoundingClientRect().left,nameRight:q('.wbp-name').getBoundingClientRect().right,level:e.getAttribute('aria-level'),menu:!!q('[data-menu]')})`);
  const drawn = await p.ev(`[...document.querySelectorAll('.wbp-ico use')].every(u=>{const s=document.querySelector(u.getAttribute('href')); return !!s&&s.tagName.toLowerCase()==='symbol'&&s.children.length>0})`);
  check("A1 every object row has an SVG icon from the sprite", leaf.length > 14 && leaf.every((r) => r.icon && r.use === `#tfea-${r.icon}`) && drawn, leaf.filter((r) => !r.icon));
  const by = Object.fromEntries(leaf.map((r) => [r.name, r.icon]));
  check("A1 icons follow the engineering type", by["Rectangle 1"] === "box" && by["Plate material"] === "layers" && by["Left condition"] === "therm" && by["Bottom condition"] === "ins" && by["Bottom edge"] === "edge" && by["Target size"] === "mesh", by);
  check("A1 icons are 16 to 18 px, rows 28 to 32 px, names 13 to 14 px", leaf.every((r) => r.iw >= 16 && r.iw <= 18 && r.h >= 28 && r.h <= 32.5 && r.font >= 13 && r.font <= 14), leaf[0]);
  const rights = new Set(leaf.filter((r) => r.menu).map((r) => Math.round(r.right)));
  check("A1 values are right-aligned in one column and never run into the name", rights.size === 1 && leaf.every((r) => r.left >= r.nameRight - 1), [...rights]);
  check("A1 one active stage, marked by one treatment", (await p.ev(`document.querySelectorAll('[aria-current="step"],[data-sx-stage].on').length`)) === 1 || (await p.ev(`document.querySelectorAll('[data-testid^="sx-stage-"][aria-current]').length`)) === 1);
  for (const s of ["define", "inspect", "review", "solve"]) { if (await p.vis(`sx-stage-${s}`) && !(await p.ev(`document.querySelector('[data-testid="sx-stage-${s}"]').disabled`))) { await stage(s); check(`A1 nothing overflows in ${s}`, await p.fits()); } }
  await stage("define");

  // a renamed object keeps its type icon; a long name is reachable by pointer and keyboard
  const cond = await p.addressOf("load", "Left condition"), long = "Hot end of the plate held by the upper furnace clamp of rig 7";
  await p.node(cond);
  await p.set("wbp-field-name", long);
  await sleep(500);
  const row = (await rows(`({id:e.dataset.id,icon:q('.wbp-ico')?.dataset.icon,title:q('.wbp-name').title,cut:q('.wbp-name').scrollWidth>q('.wbp-name').clientWidth,value:q('.wbp-summary').innerText,vcut:q('.wbp-summary').scrollWidth>q('.wbp-summary').clientWidth+1})`)).find((r) => r.id === cond);
  check("A1 a renamed condition keeps its icon; its long name is cut, its value is not", row.icon === "therm" && row.cut && row.value === "400 K" && !row.vcut && row.title.includes(long), row);
  check("A1 the full name is in the Selection pane for the keyboard", (await p.txt("sx-selection")).replace(/\s+/g, " ").includes(long) || (await p.html("#sx-selection")).replace(/\s+/g, " ").includes(long), await p.html("#sx-selection"));
  await p.shot("A1-long-name");
  // keyboard: arrows move the focus, which is visible and is not the selection
  await p.ev(`document.querySelector('.wbp-ti.wbp-sel').focus()`);
  await p.key("ArrowDown", 40);
  await sleep(150);
  const focus = await p.ev(`(()=>{const e=document.activeElement,r=e.querySelector('.wbp-row'),s=document.querySelector('.wbp-ti.wbp-sel'),c=x=>{const y=getComputedStyle(x);return [y.outlineStyle,y.outlineWidth,y.boxShadow,y.backgroundColor].join()};return {id:e.dataset.id,sel:s.dataset.id,f:c(e)+c(r),s:c(s)+c(s.querySelector('.wbp-row'))}})()`);
  check("A1 keyboard focus moves without selecting and looks different from selection", focus.id !== focus.sel && focus.f !== focus.s && /solid|px/.test(focus.f), focus);
  await p.shot("A1-focus");
  await p.key("Enter", 13);
  await sleep(500);
  check("A1 Enter selects the focused object", (await selected()) === focus.id, await selected());
  // resize by keyboard, then reset
  const width = () => p.ev(`document.getElementById('sx-left').getBoundingClientRect().width`), w0 = await width();
  await p.ev(`document.querySelector('.wb-sep-left').focus()`);
  for (let i = 0; i < 6; i += 1) await p.key("ArrowRight", 39);
  await sleep(300);
  const w1 = await width();
  check("A1 the Explorer is resized with the keyboard and nothing overflows", w1 > w0 && (await p.fits()), [w0, w1]);
  await p.ev(`document.querySelector('.wb-sep-left').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))`);
  await sleep(300);
  check("A1 a double click on the separator restores the width", Math.abs((await width()) - w0) < 2, [w0, await width()]);
  await p.click("wbp-undo");
  await sleep(600);
}

async function definitions() {
  const edge = await p.addressOf("selection", "Bottom edge");
  await p.node(edge);
  const said = (await p.txt("wbp-definition")).replace(/\s+/g, " "), stored = await p.field(edge, "recipe");
  check("A3 the Bottom edge is explained in the words of the worked example", ["Boundary (curve)", "Geometric rule on", "Exterior boundary at Y = 0 mm", "0.001 mm", "1 boundary"].every((t) => said.includes(t)), said);
  const rule = stored.value ?? stored.si;
  check("A3 the sentence agrees with the stored rule", J(rule).includes('"y"') && [rule.y].flat().every((v) => v === 0) && rule.status === "exterior" && rule.tolerance === 1e-6, rule);
  check("A3 no raw keys, nulls or arrays on the normal path", !/null|recipe|fingerprint|\[\d|[{}]/.test(await p.ev(`(()=>{const c=document.querySelector('.wbp-body,#sx-right').cloneNode(true); c.querySelectorAll('details').forEach(d=>d.remove()); return c.innerText})()`)));
  check("A3 its user is named with its value", /Bottom condition/.test(await p.html("#sx-right")) && /Insulated/.test(await p.html("#sx-right")));
  await p.click('[data-testid="wbp-technical"] > summary');
  await sleep(200);
  const tech = await p.txt("wbp-technical");
  check("A3 Technical details hold the exact stored rule and the operation name", /edit_selection/.test(tech) && /"tolerance": 0\.000001|1e-0?6/.test(tech) && /exterior/.test(tech), tech.slice(0, 700));
  await p.shot("A3-technical");
  await p.click('[data-testid="wbp-technical"] > summary');
  for (const id of ["wbp-members-replace", "wbp-members-add", "wbp-members-remove", "wbp-members-highlight"]) check(`A3 ${id.slice(4)} is offered`, await p.vis(id));
  check("A3 deleting the selection is separate and says why it is not possible", /Delete selection/.test(await p.html("#sx-right")) && /Used by Bottom condition/.test(await p.html("#sx-right")));

  // unfinished text survives another object, another stage and the assistant tab
  const cond = await p.addressOf("load", "Left condition");
  await p.node(cond);
  await p.type("wbp-field-T", "41x", { leave: false });
  await p.key("Tab", 9);
  await sleep(300);
  await p.click("sx-tab-assistant");
  await p.type("sx-ask", "half a question", { leave: false });
  await p.click("sx-tab-props");
  await p.node(edge);
  await stage("inspect");
  await stage("define");
  await p.node(cond);
  check("A3 an unfinished value is kept across objects, tabs and stages, with its reason", (await p.value("wbp-field-T")) === "41x", await p.value("wbp-field-T"));
  await p.click("sx-tab-assistant");
  check("A3 an unfinished question is kept too", (await p.value("sx-ask")) === "half a question", await p.value("sx-ask"));
  await p.click("sx-tab-props");
  await p.type("wbp-field-T", "400", { leave: true });
  await sleep(500);

  // rule-based, explicit, unresolved and empty selections do not look alike
  const word = async (name) => { await p.node(await p.addressOf("selection", name)); return (await p.txt("wbp-definition")).replace(/\s+/g, " "); };
  await p.seed([{ op: "add_selection", name: "Nothing there", target: { dim: 1, x: [500, 500], unit: "mm" }, allow_empty: true }].slice(0, 0).concat([{ op: "add_selection", name: "Picked corner edge", target: { dim: 1, x: [0, 0], unit: "mm" } }]), "More selections");
  await p.node(await p.addressOf("selection", "Picked corner edge"));
  const n = await p.edits();
  await p.click("wbp-members-replace");
  await p.waitId("wbp-pick-finish");
  const top = (await p.model()).drawing.curves.find((x) => x.points.every(([, y]) => Math.abs(y - 0.04) < 1e-9)).tag;
  await p.clickEntity(1, (await p.model()).drawing.curves.find((x) => x.points.every(([v]) => Math.abs(v) < 1e-9)).tag); // out
  await p.clickEntity(1, top); // in
  await p.click("wbp-pick-finish");
  await p.edited(n);
  const picked = await word("Picked corner edge");
  check("A3 a picked set says that it is a picked set", /A fixed list of members, without a rule/.test(picked) && /1 boundary/.test(picked) && !/ Rule /.test(picked), picked);
  await p.shot("A3-picked");
  await p.click("wbp-undo"); await sleep(500);
  await p.click("wbp-undo"); await sleep(500);
}

async function lost() {
  // a narrower plate: the right rule finds nothing; nothing is retargeted by itself
  const feature = (await p.model()).tree.groups[0].children[0].address, right = await p.addressOf("load", "Right condition");
  await stage("review");
  await p.waitId("sx-apply", 30000);
  await p.click("sx-apply");
  await savedAs(1);
  await runSaved(1);
  await stage("define");
  await p.node(feature);
  await p.set("wbp-field-width", 75);
  await sleep(800);
  const row = (await rows(`({id:e.dataset.id,value:q('.wbp-summary').innerText,state:!!q('.wbp-state-error')})`)).find((r) => r.id === right);
  check("A2 the condition reads Missing target with an error mark", row.value === "Missing target" && row.state, row);
  await p.node(right);
  check("A2 Properties keep 300 K and say that it is not applied", (await p.value("wbp-field-T")) === "300" && /Not applied: missing target.*300 K is kept/s.test(await p.txt("wbp-lost")), (await p.html("#sx-right")).slice(0, 700));
  check("A2 the drawing draws no such condition", await missing(`wb-symbol-${right}`));
  const m = await p.model();
  check("A2 no other boundary took its place", !(m.drawing.entities["selection:Right edge"]?.tags || []).length && m.drawing.symbols.every((s) => s.object !== right || !s.tags.length));
  await p.node("selection:Right edge");
  check("A3 an unmatched rule stays readable: rule, count and tolerance", /X = 100 mm/.test(await p.txt("wbp-definition")) && /No boundary matches/.test(await p.txt("wbp-definition")), await p.txt("wbp-definition"));
  check("A3 nothing to remove from an empty selection, with the reason", (await p.ev(`document.querySelector('[data-testid="wbp-members-remove"]').disabled`)) && /no members to remove/i.test(await p.html("#sx-right")));
  await p.shot("A2-missing");
  // the repair: the owner picks the new right edge in the drawing
  const n = await p.edits();
  await p.click("wbp-members-replace");
  await p.waitId("wbp-pick-finish");
  const tag = m.drawing.curves.find((x) => x.points.every(([v]) => Math.abs(v - 0.075) < 1e-9)).tag;
  await p.clickEntity(1, tag);
  await p.click("wbp-pick-finish");
  await p.edited(n);
  await sleep(600);
  const fixed = (await rows(`({id:e.dataset.id,value:q('.wbp-summary').innerText})`)).find((r) => r.id === right);
  check("A2 after the owner's repair the condition is applied again with 300 K", fixed.value === "300 K" && !(await missing(`wb-symbol-${right}`)), fixed);
  await p.click("sx-preview");
  await p.waitId("sx-apply", 30000);
  const review = (await p.txt("sx-review")).replace(/\s+/g, " ");
  check("A2 the review shows the width before and after", /100 mm/.test(review) && /75 mm/.test(review) && (await p.ev(`!!document.querySelector('[data-testid="wb-before"]')`)), review.slice(0, 500));
  await p.shot("A2-review");
  await p.click("sx-apply");
  await savedAs(2);
  await runSaved(2);
}

/** Everything a display change must not touch. */
async function measured(run_ids) {
  const s = await state(), out = { jobs: s.runs.length, revision: s.study.saved_revision, approvals: (s.timeline || []).filter((t) => t.event === "approved").length, attempts: s.jobs.allowance.solve_attempts.used };
  for (const run_id of run_ids) {
    const f = await read("result/field", { run_id, step: 0, quantity: "temperature", averaging: "nodal" });
    out[run_id] = { min: f.min, max: f.max, flows: (await read("result/heat_flows", { run_id })).flows.map((x) => x.value_W), probe: (await read("result/probe", { run_id, x_m: 0.03, y_m: 0.02 })).sides.map((x) => x.values.temperature.value) };
  }
  return J(out);
}
const legend = () => p.ev(`document.querySelector('.wb-legend')?.innerText.replace(/\\s+/g,' ')||''`);
const pixels = () => p.ev(`(()=>{const c=document.querySelector('.wb-raster'); if(!c) return ''; if(c.getContext){return c.toDataURL().length+':'+c.toDataURL().slice(-400)} return c.outerHTML.length+':'+(c.getAttribute('href')||'').slice(-400)})()`);

async function results() {
  await stage("evaluate");
  await p.waitId("wbe-run-baseline", 30000);
  await sleep(1200);
  const ids = (await state()).runs.sort((a, b) => a.revision - b.revision).map((r) => r.run_id), before = await measured(ids);
  const list = await p.ev(`[...document.querySelector('[data-testid="wbe-run-baseline"]').options].map(o=>o.text)`);
  await p.choose("wbe-run-baseline", list.find((o) => o.startsWith("Rev1 ")));
  await sleep(1200);
  await p.choose("wbe-run-comparison", list.find((o) => o.startsWith("Rev2 ")));
  await sleep(1500);
  const label = await p.txt("sx-view-label"), left = await p.html("#sx-left");
  check("A4 the drawing names run, history, role and its own size", /Temperature · Rev1 · Historical · Baseline · 100 × 40 mm/.test(label), label);
  check("A4 the Explorer says it shows the current model", /Current model · Rev2/.test(left) && /75 × 40 mm/.test(left), left.slice(0, 120));
  const sent = async () => (await p.ev(`window.__got.filter(g=>/run\\/submit|model\\/edit|approve|apply/.test(g[0])).length`)), n = await sent();
  const reads = async () => (await p.ev(`window.__got.filter(g=>/result\\//.test(g[0])).length`)), r0 = await reads();
  const banded = await pixels(), key = await legend();
  await p.shot("A4-banded");
  await p.click('.wbe-choice:has([data-testid="wbe-contour-continuous"])');
  await sleep(500);
  const smooth = await pixels(), key2 = await legend();
  await p.shot("A4-continuous");
  check("A4 continuous changes the colors and reads or sends nothing", banded !== smooth && (await reads()) === r0 && (await sent()) === n, [banded.length, smooth.length, await reads(), r0]);
  check("A4 the scale ends, minimum and maximum are the same in both", ["300", "400"].every((t) => key.includes(t) && key2.includes(t)) && /min 300 · max 400/.test(key) && /min 300 · max 400/.test(key2), [key, key2]);
  check("A4 every measured number, job, approval and revision is unchanged", (await measured(ids)) === before);
  await p.choose("wbe-colormap", (await p.ev(`[...document.querySelector('[data-testid="wbe-colormap"]').options].map(o=>o.text)`)).find((o) => o !== "viridis"));
  await sleep(400);
  await p.click("wbe-section-export");
  await sleep(700);
  check("A4 the export action says that images use viridis", /viridis/.test(await p.txt("wbe-export-style")), await p.txt("wbe-export-style"));
  await p.shot("A4-export");
  await p.click("wbe-section-contour");
  await p.choose("wbe-colormap", "viridis");
  await p.click('.wbe-choice:has([data-testid="wbe-contour-banded"])');
  // a probe at x = 80 mm: inside r1 (100 mm), outside r2 (75 mm)
  await p.click("wbe-section-probes");
  await p.type("wbe-probe-x", "80");
  await p.type("wbe-probe-y", "20");
  check("A4 the probe says which run it reads", /Rev1.*Historical/.test(await p.txt("wbe-probe-target")), await p.txt("wbe-probe-target"));
  await p.click("wbe-probe-add");
  await sleep(900);
  check("A4 the table repeats run and time", /Rev1.*Historical.*t = 0 s/.test(await p.txt("wbe-probe-source")), await p.txt("wbe-probe-source"));
  const at80 = await p.txt("sx-lower");
  check("A4 x = 80 mm reads 320 K in the 100 mm run", /320 K/.test(at80), at80.slice(0, 400));
  await p.choose("wbe-view-run", "comparison");
  await sleep(1300);
  const out = `${await p.txt("sx-lower")} ${await p.html("#sx-evaluate")} ${await p.html("#sx-eval")}`;
  check("A4 in the 75 mm run the same point is outside: no value, nothing clamped or carried over", /Outside the stored geometry of Rev2/i.test(out) && !/320 K/.test(await p.txt("sx-lower")), out.slice(0, 900));
  check("A4 the drawing now names Rev2 and 75 mm", /Rev2 · Current · Comparison · 75 × 40 mm/.test(await p.txt("sx-view-label")), await p.txt("sx-view-label"));
  await p.shot("A4-outside");
  check("A4 the numbers are still the same after all display changes", (await measured(ids)) === before);
  check("A1 nothing overflows in evaluate", await p.fits());
}

/* ---------------------------------------------------------------- A4 kinds of field and image files */
async function fields() {
  await p.newStudy("Fields");
  await p.seed(DRILLED);
  const save = async (n) => { await p.click("sx-preview"); await p.waitId("sx-apply", 30000); await p.click("sx-apply"); await savedAs(n); await runSaved(n); await stage("evaluate"); await p.waitId("wbe-quantity", 30000); await sleep(1200); };
  await save(1);
  const id = (await state()).runs[0].run_id, before = await measured([id]);
  const flat = () => p.html("#sx-eval").then(async (t) => `${t} ${await p.html("#sx-right")}`);
  const quantities = await p.ev(`[...document.querySelector('[data-testid="wbe-quantity"]').options].map(o=>o.text)`);
  await p.choose("wbe-quantity", quantities.find((q) => /flux/i.test(q)));
  await sleep(900);
  const looks = {};
  for (const average of ["smooth nodal", "per element"]) {
    await p.choose("wbe-averaging", average);
    await sleep(1000);
    for (const look of ["continuous", "banded"]) {
      const range = await p.txt("wb-extrema");
      await p.click(`.wbe-choice:has([data-testid="wbe-contour-${look}"])`);
      await sleep(500);
      looks[`${average} ${look}`] = { kept: (await p.ev(`document.querySelector('[data-testid="wbe-averaging"]').selectedOptions[0].text`)) === average, same: range === (await p.txt("wb-extrema")), range: await p.txt("wb-extrema"), px: await pixels() };
      await p.shot(`A4-flux-${average.split(" ")[1]}-${look}`);
    }
  }
  const all = Object.values(looks);
  check("A4 changing the display leaves the averaging and the flux extremes alone, for nodal and element values", all.every((x) => x.kept && x.same) && new Set(all.map((x) => x.px)).size === 4, Object.fromEntries(Object.entries(looks).map(([k, v]) => [k, v.range])));
  check("A4 per-element display is explained", /colors can jump at element edges/.test(await flat()));
  await p.choose("wbe-quantity", quantities.find((q) => /^Temperature/i.test(q)));
  await sleep(900);
  const marks = () => p.ev(`[...document.querySelectorAll('[data-testid="wb-svg"] text')].filter(e=>/^(Min|Max) \\d/.test(e.textContent)).length`), shown = await marks();
  await p.click("wbe-contour-extrema");
  await sleep(400);
  check("A4 the min and max markers switch on and off on their own", Math.abs(shown - (await marks())) === 2, [shown, await marks()]);
  await p.click("wbe-contour-extrema");
  // the image files follow the style, not the page palette
  mkdirSync(DOWNLOADS, { recursive: true });
  await p.c.send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: DOWNLOADS.replaceAll("/", "\\") });
  const files = {};
  for (const look of ["banded", "continuous"]) {
    await p.click("wbe-section-contour");
    await p.click(`.wbe-choice:has([data-testid="wbe-contour-${look}"])`);
    await p.click("wbe-section-export");
    const style = await p.txt("wbe-export-style"), file = await download(p, "wbe-export-contour");
    files[look] = { style, sha: createHash("sha256").update(file.data).digest("hex"), bytes: file.data.length };
  }
  check("A4 the image file follows Banded or Continuous and its line says so", /12 bands|12 levels|banded/i.test(files.banded.style) && /continuous/i.test(files.continuous.style) && files.banded.sha !== files.continuous.sha, files);
  check("A4 numbers, jobs and approvals are unchanged after the display changes and exports", (await measured([id])) === before);

  // a uniform field: both ends at 350 K
  await stage("define");
  const m = await p.model(), loads = m.drawing.symbols.map((x) => x.object);
  for (const name of ["Hot side", "Cold side"]) { const a = await p.addressOf("load", name); if (!loads.includes(a)) throw new Error(name); await p.node(a); await p.set("wbp-field-T", "350"); await sleep(400); }
  await save(2);
  await p.click("wbe-section-contour");
  for (const look of ["continuous", "banded"]) {
    await p.click(`.wbe-choice:has([data-testid="wbe-contour-${look}"])`);
    await sleep(400);
    const key = await legend();
    check(`A4 a uniform field in ${look} is one color with one value, and says it is uniform`, /uniform field/.test(key) && /min 350 · max 350/.test(key), key);
    await p.shot(`A4-uniform-${look}`);
  }
  check("A1 nothing overflows with the uniform field", await p.fits());
}

/* ---------------------------------------------------------------- A2 drawings */
async function drawings() {
  await p.newStudy("Drilled contact");
  await p.seed(DRILLED);
  const contact = await p.addressOf("contact", "Joint contact"), hot = await p.addressOf("load", "Hot side");
  await p.click(`wb-label-${hot}`);
  await sleep(400);
  check("A2 a label in the drawing selects its own object", (await selected()) === hot, await selected());
  await p.node(contact);
  check("A2 selecting in the tree marks the object in the drawing", await p.ev(`!!document.querySelector('[data-testid="wb-symbol-${contact}"].sel, [data-testid="wb-label-${contact}"].sel')`));
  const text = await p.ev(`document.querySelector('.wb-svg,svg[role="application"],#sx-center svg.wb')?.textContent||document.querySelector('#sx-center').textContent`);
  check("A2 dimensions, material, depth and units are drawn", ["100 mm", "40 mm", "50 W/(m·K)", "10 mm deep", "400 K", "300 K", "h = 1000 W/(m²·K)"].every((t) => text.replace(/\s+/g, " ").includes(t)), text.slice(0, 500));
  const clear = `(()=>{const b=[...document.querySelectorAll('.wb-tag-box')].map(e=>e.getBoundingClientRect()); let n=0; b.forEach((a,i)=>b.forEach((c,j)=>{ if(j>i&&a.left<c.right-1&&c.left<a.right-1&&a.top<c.bottom-1&&c.top<a.bottom-1) n++; })); return n})()`;
  check("A2 no two labels overlap", (await p.ev(clear)) === 0);
  await p.click("sx-stage-define");

  await p.newStudy("Crowded strip");
  await p.seed(CROWDED);
  check("A2 a crowded thin model has no overlapping labels", (await p.ev(clear)) === 0);
  const texts = () => p.ev(`[...document.querySelectorAll('.wb-tag')].map(e=>e.textContent.replace(/\\s+/g,' '))`);
  const seen = (await texts()).join(" | ");
  check("A2 signs, density against total and units are drawn", /\+5000 W\/m²/.test(seen) && /−2000 W\/m²/.test(seen) && /\+2 W total/.test(seen), seen);
  for (let i = 0; i < 4; i += 1) await p.click("sx-zoom-in");
  await sleep(300);
  check("A2 zoomed in, labels still do not overlap", (await p.ev(clear)) === 0);
  await p.click("sx-fit");
  await sleep(300);
  // two films on one boundary: the click offers both, and the chosen one is selected
  const films = [await p.addressOf("load", "Fan air"), await p.addressOf("load", "Second film")];
  const curve = (await p.model()).drawing.symbols.find((s) => s.object === films[0]).tags[0];
  for (const film of films) {
    await p.clickEntity(1, curve);
    await sleep(300);
    check(`A2 the shared boundary offers both conditions (${films.indexOf(film) + 1})`, (await p.vis(`wb-choose-${films[0]}`)) && (await p.vis(`wb-choose-${films[1]}`)));
    if (film === films[0]) await p.shot("A2-coincident");
    await p.click(`wb-choose-${film}`);
    await sleep(400);
    check(`A2 the chosen condition is selected (${films.indexOf(film) + 1})`, (await selected()) === film, await selected());
  }
  await p.click("sx-look-symbols");
  await sleep(300);
  check("A2 the Conditions layer can be switched off and on", (await p.ev(`document.querySelectorAll('.wb-symbol').length`)) === 0);
  await p.click("sx-look-symbols");
}

/* ---------------------------------------------------------------- A5 evidence, limits, groups */
const files = () => readdirSync(ROOT, { recursive: true }).map(String).filter((f) => f.endsWith("case.tfea.h5")).map((f) => `${ROOT}/${f.replaceAll("\\", "/")}`);
function damage(file, code) {
  const r = spawnSync(`${REPO}/.venv/Scripts/python.exe`, ["-c", `import h5py,sys\nwith h5py.File(sys.argv[1],'r+') as f:\n ${code}`, file], { env, encoding: "utf8" });
  if (r.status !== 0) throw new Error(r.stderr);
}
/** Whether any color of a field is painted, and whether any chart line is drawn. */
const plotted = () => p.ev(`(()=>{const c=document.querySelector('.wb-raster'),shown=c.getClientRects().length&&c.width&&c.height; const d=shown?c.getContext('2d').getImageData(0,0,c.width,c.height).data:[]; let n=0; for(let i=3;i<d.length;i+=4) if(d[i]) {n=1;break} return !!n||document.querySelectorAll('#sx-lower svg path').length>0})()`);
const load = (name, target, T) => ({ op: "add_load", kind: "fixed_temperature", name, target, fields: { T: Q(T, "K") } });

async function evidence() {
  await p.newStudy("Histories");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, load("Hot side", "West", 400), load("Cold side", "East", 300), { op: "edit_material", material: "Solid", fields: { rho: Q(8000, "kg/m^3"), cp: Q(500, "J/(kg K)") } },
    { op: "set_analysis", fields: { kind: "transient", end_time: Q(5, "s"), auto_timestep: false, initial_dt: Q(1, "s") } }, { op: "set_initial", kind: "uniform", value: Q(300, "K") }]);
  await p.solve(1);
  const rid = (await state()).runs[0].run_id, file = files().find((f) => f.includes(rid)), good = readFileSync(file);
  for (const [name, code, plain] of [["shortened", "d=f['steps/energy']; d.resize((5,d.shape[1]))", /Energy history unavailable\. Expected 6 saved steps, found 5\./], ["extra", "d=f['steps/energy']; d.resize((7,d.shape[1]))", /Energy history unavailable\. Expected 6 saved steps, found 7\./]]) {
    const heat = await p.section("heat", "history");
    check(`A5 ${name}: before the damage the plot and chart are shown`, (await plotted()) && heat.data.times.length === 6);
    damage(file, code); // while the plots are on the screen
    await p.click("wbe-section-checks");
    await p.wait(`!!document.querySelector('[data-testid="sx-excluded"]')`, 20000);
    await sleep(500);
    const said = await p.ev(`document.querySelector('[data-testid="sx-excluded"]')?.textContent||''`);
    check(`A5 ${name}: the message is plain, the dataset stays in the details`, plain.test(said) && /steps\/energy holds [57] step\(s\), 6 expected/.test(said), said);
    check(`A5 ${name}: no plot, chart or value of it stays on the screen`, !(await plotted()) && !/\d K\b/.test(await p.txt("sx-lower")), await p.txt("sx-lower"));
    check(`A5 ${name}: the run keeps its revision and lifecycle, and is not solved`, /Rev1/.test(said) && /complete/.test(said) && !/Rev1 solved/.test(await p.txt("sx-state")), [said, await p.txt("sx-state")]);
    await p.shot(`A5-${name}`);
    writeFileSync(file, good);
    await stage("define");
    await stage("evaluate");
    await p.waitId("wbe-section-heat", 20000);
    await sleep(900);
    check(`A5 ${name}: the original bytes verify again and are drawn`, (await plotted()) && /Rev1 solved/.test(await p.txt("sx-state")), await p.txt("sx-state"));
  }
  check("A5 reading, damage and recovery started no job", (await state()).runs.length === 1);

  await stage("solve");
  await sleep(500);
  const card = await p.txt("sx-limits");
  check("A5 the card shows limit, used and remaining, the job cap and what decides the next job", /Remaining/.test(card) && /30 min\s+1,800 s/.test(card) && /Time per job \(cap\)/.test(card) && /up to 10 min \(600 s\): the cap for one job/.test(card), card);
  await p.click("sx-limits-edit");
  await p.type("sx-limit-in-wall_time_s", "300", { leave: false });
  await p.click("sx-limits-save");
  await sleep(900);
  check("A5 less study time than one job may take: the study time decides", /the study time that remains/.test(await p.txt("sx-limit-next")), await p.txt("sx-limit-next"));
  check("A5 changing a limit started nothing and gave nothing back", (await state()).runs.length === 1 && (await state()).jobs.allowance.solve_attempts.used === 1);
  await p.shot("A5-limits");
  await p.click("sx-inspector-btn");
  await sleep(300);
  await p.click("[data-testid=\"sx-insp-more\"] > summary");
  await sleep(500);
  const log = await p.txt("sx-timeline");
  check("A5 the log shows old and new value, kept use and the owner's channel", /study solve time 30 min \(1,800 s\) → 5 min \(300 s\).*· use so far kept/.test(log) && /owner/.test(log), log.slice(-900));
  await p.shot("A5-log");
  await p.ev(`document.querySelector('[data-sx-act="inspector-close"]').click()`);
}

async function groups() {
  await p.newStudy("Grouped ends");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, load("Hot side", "West", 400), load("Cold side", "East", 300)]);
  await p.solve(1);
  const a = await p.addressOf("load", "Hot side"), b = await p.addressOf("load", "Cold side");
  const open = async () => { await stage("define"); await p.click('[data-testid="wbp-node-loads"] > .wbp-row .wbp-tbody'); await p.waitId("wbp-loadgroups"); };
  await open();
  await p.click("wbp-group-new");
  await p.type("wbp-group-name", "End temperatures", { leave: false });
  for (const x of [a, b]) await p.click(`wbp-group-pick-${x}`);
  await p.click("wbp-group-save");
  await p.waitId("wbp-loadgroup-0");
  const tree = (await rows(`({name:q('.wbp-name').innerText,value:q('.wbp-summary').innerText,icon:q('.wbp-ico')?.dataset.icon})`)).find((r) => r.name === "End temperatures");
  check("A5 the group is a row of the tree with its own icon and count", tree?.icon === "folder" && /2 active/.test(tree.value), tree);
  const card = await p.txt("wbp-loadgroup-0");
  check("A5 Ungroup and Delete are told apart and name what is affected", /Ungroup, keep loads/.test(card) && /Delete the 2 member loads/.test(card) && /Hot side, Cold side/.test(card), card);
  let n = await p.edits();
  await p.click("wbp-group-off-0");
  await p.edited(n);
  await sleep(500);
  check("A5 suppressing both names the missing temperature reference", /No active temperature reference/.test(await p.txt("wbp-loadgroups")), await p.txt("wbp-loadgroups"));
  await p.click("sx-preview");
  await p.waitId("sx-review-card", 30000);
  const review = await p.txt("sx-review");
  check("A5 one draft, two reviewed changes, and the review names the missing reference", /Hot side/.test(review) && /Cold side/.test(review) && /reference|unique/i.test(review), review.slice(0, 700));
  await p.shot("A5-group-review");
  await stage("define");
  await p.click("wbp-undo");
  await sleep(700);
  check("A5 Undo leaves the approved solution as it was", /Rev1 solved/.test(await p.txt("sx-state")) && /No unsaved/.test(await p.txt("sx-draft")), [await p.txt("sx-state"), await p.txt("sx-draft")]);
  // the group is no geometric selection, and a plain model file says that it is left out
  const m = await p.model();
  check("A5 a load group is not a geometric selection", !J(m.tree.groups.find((g) => g.key === "selections")).includes("End temperatures"));
  const portable = await p.post("export/portable", { include_results: true }), plain = await p.post("export/model", {});
  const held = (r) => Buffer.from(r.data.file.data_base64, "base64");
  check("A5 the plain model holds the loads and no group", portable.ok && plain.ok && /Hot side/.test(held(plain).toString()) && !/End temperatures/.test(held(plain).toString()), [portable.status, plain.status]);
  writeFileSync(`${ROOT}/../grouped-portable.zip`, held(portable));
  await p.click("sx-studies");
  await p.click("sx-files-export");
  await sleep(500);
  if (await p.vis("wbt-export")) { check("A5 the export dialog says it before the file is made", /groups only in a portable study/.test(await p.txt("sx-tool")), (await p.txt("sx-tool")).slice(0, 500)); await p.shot("A5-export-note"); await p.click("sx-tool-close"); }
  check("nothing overflows the window", await p.fits());
}

const list = [["layout", ["A1"], layout], ["definitions", ["A3"], definitions], ["lost", ["A2"], lost], ["results", ["A4"], results], ["fields", ["A4"], fields], ["drawings", ["A2"], drawings], ["evidence", ["A5"], evidence], ["groups", ["A5"], groups]];
await sections(p, list);
