// Ledger rows C02 (readiness and issues), C03 (workspace layout) and C04 (undo and redo).
// Usage: node tests/browser/wb3c/ledger_geometry_2.mjs REPO OUT W H HTTP_PORT CDP_PORT [sections]
import { writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { OUT, REPO } from "./lib.mjs";
import { upload } from "./help_files.mjs";
import { check, mm, near, rect, run, sleep, start } from "./help_geometry.mjs";
import { TWO, areas, panel, seeded } from "./help_geometry_2.mjs";

const g = await start();
const p = panel(g);
const studyKey = () => g.ev(`new URLSearchParams(location.search).get('study')`);
const Q = (value, unit) => ({ value, unit });

async function doubleClick([x, y]) {
  for (const clickCount of [1, 2]) for (const type of ["mousePressed", "mouseReleased"]) await g.c.send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount });
  await sleep(400);
}
async function viewToggle(name) {
  await g.click("wbg-view");
  await g.click(`wbg-show-${name}`);
  if (await g.ev(`document.querySelector('.wbg-menu').open`)) await g.click("wbg-view");
  await sleep(300);
}

async function readiness() {
  await g.study("Incomplete", [rect("plate", 0, 0, 50, 40)]);
  const dots = () => g.ev(`Object.fromEntries([...document.querySelectorAll('[data-testid^="wbp-dot-"]')].map(e=>[e.dataset.testid.slice(8),[e.dataset.state,e.title]]))`);
  const before = await dots();
  check("C02.3 an incomplete model has a done dot on geometry and to-do dots on parts, materials and loads", before.geometry?.[0] === "done" && ["parts", "materials", "loads", "mesh", "solution"].every((k) => before[k]?.[0] === "todo"), before);
  check("C02.3 each dot explains itself on hover", Object.values(before).every(([, text]) => text.length > 8) && /material/i.test(before.parts?.[1] || ""), before.parts);
  const hover = await g.center("wbp-dot-parts");
  check("C02.3 the dot under the pointer carries the hover text", (await g.ev(`document.elementFromPoint(${hover[0]},${hover[1]})?.closest('[title]')?.title`)) === before.parts[1]);

  await g.click("wbg-validate");
  const rows = () => g.ev(`[...document.querySelectorAll('[data-testid^="wbg-row-"]')].map(e=>({kind:e.className.replace('wbg-',''),text:e.querySelector('span').innerText}))`);
  let list = await rows();
  const counts = await g.txt("wbg-counts");
  const todos = list.filter((r) => r.kind === "todo").length;
  check("C02.1 Validate lists to-do steps and counts them", todos >= 3 && counts.startsWith(`${todos} to do`), [counts, list]);
  await g.shot("C02.1-validate");

  // a part without a material beside a thinner one: an error that leads to the part, and a warning
  // about the unequal thickness of the shared boundary
  await g.study("Missing material", [...TWO, { op: "add_material", name: "Spare", fields: { k: Q(1, "W/(m K)") } },
    { op: "add_part", name: "Left", target: { geometry: ["left"] }, material: "Spare", thickness: Q(10, "mm") },
    { op: "add_part", name: "Body", target: { geometry: ["right"] }, thickness: Q(20, "mm") }]);
  await g.click("wbg-validate");
  list = await rows();
  const at = list.findIndex((r) => r.kind === "error" && /material/i.test(r.text));
  const counted = await g.txt("wbg-counts");
  check("C02.1 the list shows the missing material as an error and the status line counts errors and warnings", at >= 0 && new RegExp(`${list.filter((r) => r.kind === "error").length} errors? · ${list.filter((r) => r.kind === "warning").length} warnings?`).test(counted), [counted, list]);
  await p.open("geometry", "left");
  await doubleClick(await g.center(`wbg-row-${at}`));
  check("C02.2 double-clicking the missing-material row selects the part and shows its properties", (await g.txt("wbp-title")) === "Body", await g.txt("wbp-title"));
  check("C02 the located part offers the material field", await g.vis("wbp-field-material"));

  await g.add("materials");
  await g.choose("wbp-field-source", "Custom");
  await g.type("wbp-field-name", "Solid");
  await g.type("wbp-field-k", 50);
  await g.create();
  await p.open("part", "Body");
  await g.edited(() => g.choose("wbp-field-material", "Solid"));
  list = await rows();
  check("C02 assigning a material clears the blocker", !list.some((r) => r.kind === "error" && /material/i.test(r.text)), list);
  const w = list.findIndex((r) => r.kind === "warning" && /thickness/i.test(r.text));
  check("C02 the unequal-thickness warning stays listed after the blocker is cleared and names its values", w >= 0 && /\d/.test(list[w].text), list);
  const after = await dots();
  check("C02.3 the parts and materials dots turn done after the step is completed", after.parts?.[0] === "done" && after.materials?.[0] === "done" && /^Done/.test(after.parts[1]), after);
  await g.shot("C02-resolved");

  await viewToggle("issues");
  check("C02.1 the Issues pane can be closed", !(await g.vis("wbg-issues")));
  await p.open("analysis", null);
  await g.click("wbg-validate-analysis");
  check("C02.1 the button in Analysis settings validates too", (await g.vis("wbg-issues")) && /to do/.test(await g.txt("wbg-counts")), await g.txt("wbg-counts"));
  await viewToggle("issues");
}

async function correlation() {
  // a solve with a correlation far outside its range: the run's log carries the warning
  await seeded(g, "Range", [{ op: "add_load", kind: "fixed_temperature", name: "Hot", target: "West", fields: { T: Q(400, "K") } },
    { op: "add_load", kind: "correlation_convection", name: "Fan", target: "East", fields: { correlation: "plate_forced_avg", fluid: "air", T_inf: Q(300, "K"), velocity: Q(3000, "m/s"), char_length: mm(10000) } }]);
  await viewToggle("messages");
  await g.click("sx-preview");
  await g.click("sx-apply");
  await g.wait(`/Saved Rev[1-9]/.test(document.querySelector('[data-testid="sx-rev"]')?.textContent||"")`, 30000);
  await g.click("sx-stage-solve");
  await g.click("sx-run");
  await g.wait(`/ solved/.test(document.querySelector('[data-testid="sx-state"]')?.textContent||"")`, 60000);
  await g.click("sx-stage-define");
  const warned = `[...document.querySelectorAll('[data-testid="wbg-messages"] li[data-level="warning"]')]`;
  await g.wait(`${warned}.length>0`, 15000);
  const text = await g.ev(`${warned}.map(e=>e.innerText)`);
  check("C02.4 the correlation range warning is read in the Messages pane", text.some((t) => /plate_forced|Re\b|range|valid/i.test(t)), [text, await g.txt("wbg-messages")]);
  const color = await g.ev(`(()=>{const w=${warned}[0]; return w?[getComputedStyle(w.querySelector('b')).color, getComputedStyle(document.querySelector('[data-testid="wbg-messages"] header')).color]:[]})()`);
  check("C02.4 a warning is colored differently from ordinary text", color.length === 2 && color[0] !== color[1], color);
  await g.shot("C02.4-messages");
}

async function onhold() {
  const file = `${OUT}/onhold.tfea`;
  writeFileSync(`${OUT}/make_onhold.py`, `import json, sys
from thermalfea.materials.material import Material, PhaseChange
from thermalfea.model import geometry_ops as ops
from thermalfea.model.model import Model, RegionAssignment
from thermalfea.model.selections import Selection
from thermalfea.model.serialize import to_json
m = Model(name="onhold")
m.geometry.append(ops.Rectangle("plate", 0.0, 0.0, 0.1, 0.05))
m.materials["wax"] = Material("wax", k=0.2, rho=800.0, cp=2000.0, phase_change=PhaseChange(320.0, 330.0, 2e5))
m.selections["body"] = Selection("body", 2, recipe={"all": True})
m.regions.append(RegionAssignment("body", "wax", thickness=0.01, name="body"))
json.dump(to_json(m), open(sys.argv[1], "w"))
`);
  const made = spawnSync(`${REPO}/.venv/Scripts/python.exe`, [`${OUT}/make_onhold.py`, file], { encoding: "utf8" });
  if (made.status !== 0) throw new Error(made.stderr);
  await g.study("Carrier", [rect("a", 0, 0, 10, 10)]);
  await g.click("sx-studies");
  await g.click("sx-files-new");
  await sleep(500);
  if (await g.vis("sx-choice-leave")) await g.click("sx-choice-leave");
  await g.waitId("wbt-file");
  await sleep(800);
  await upload(g, file);
  await g.wait(`window.__got.some(g=>g[0].endsWith('files/upload'))`, 30000);
  await sleep(600);
  if (await g.vis("wbt-copy")) {
    await g.click("wbt-copy");
    await g.wait(`!document.getElementById('sx-tool').open && !!document.querySelector('[data-testid="wbg-validate"]')`, 30000);
    await sleep(800);
    await g.click("wbg-validate");
    await sleep(300);
    const list = await g.ev(`[...document.querySelectorAll('li.wbg-error span')].map(e=>e.innerText)`);
    check("C02.5 validation refuses the phase change and names the material", list.some((t) => /wax/.test(t) && /phase change/.test(t) && /not available/.test(t)), list);
    await g.shot("C02.5-onhold");
    // an incomplete model may be saved; solving it is refused
    await g.click("sx-preview");
    await g.click("sx-apply");
    await g.wait(`/Saved Rev[1-9]/.test(document.querySelector('[data-testid="sx-rev"]')?.textContent||"")`, 30000);
    await g.click("sx-stage-solve").catch(() => null);
    await sleep(1500);
    const open = await g.ev(`(()=>{const b=document.querySelector('[data-testid="sx-run"]'); return !!b&&!b.disabled&&b.getClientRects().length>0})()`);
    const said = `${await g.txt("sx-banner")} ${await g.txt("sx-solve")} ${await g.txt("#sx-right")}`;
    check("C02.5 the saved model cannot be solved and the reason names the material", !open && /wax/.test(said) && /phase change/.test(said), [open, said.slice(0, 600)]);
    await g.shot("C02.5-solve");
  } else {
    const said = await g.txt("#sx-tool");
    check("C02.5 the upload is refused and names the material", /wax/.test(said) && /phase change/.test(said), said.slice(0, 400));
  }
}

const box = (sel) => g.ev(`(()=>{const e=document.querySelector(${JSON.stringify(sel)}); if(!e) return null; const b=e.getBoundingClientRect(); return {w:Math.round(b.width),h:Math.round(b.height),shown:e.getClientRects().length>0&&b.width>4&&b.height>4}})()`);
const readAt = async (x, y) => {
  await g.c.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
  await sleep(150);
  const text = (await g.txt("wb-readout")).replaceAll("−", "-");
  const m = /[xr] (\S+) (\S+?), [yz] (\S+) /.exec(text);
  if (!m) throw new Error(`readout: ${text}`);
  return { x: Number(m[1]), y: Number(m[3]), unit: m[2], text };
};
const shows = async (sel) => { const b = await box(sel); return !!b && b.shown && b.w > 40; };
const widths = async () => [(await box("#sx-left")).w, (await box("#sx-right")).w, (await box('[data-testid="sx-selection"]')).h];

async function panes() {
  await g.study("Layout", TWO);
  const key = await studyKey();
  const natural = await widths();
  for (const [name, sel] of [["model", "#sx-left"], ["properties", "#sx-right"], ["messages", '[data-testid="wbg-messages"]'], ["issues", '[data-testid="wbg-issues"]']]) {
    const was = await shows(sel);
    await viewToggle(name);
    const first = await shows(sel);
    await g.open(key, false);
    const reloaded = await shows(sel);
    check(`C03.1 View toggles the ${name} pane and the choice survives a reload`, first === !was && reloaded === !was, [was, first, reloaded]);
    await viewToggle(name);
    check(`C03.1 the ${name} pane is restored`, (await shows(sel)) === was, await box(sel));
  }

  // separators: drag, keys, double-click, collapse, reload
  for (const [name, i, dx, dy, want] of [["left", 0, 60, 0, 60], ["right", 1, -50, 0, 50], ["split", 2, 0, -100, 100]]) {
    const was = (await widths())[i];
    const at = await g.center(`wb-sep-${name}`);
    await g.drag(at, [at[0] + dx, at[1] + dy]);
    const now = (await widths())[i];
    check(`C03 dragging the ${name} separator resizes that pane by the distance dragged`, Math.abs(now - was - want) <= 3, [was, now]);
  }
  const dragged = await widths();
  await g.open(key, false);
  check("C03 the resized layout survives a reload", (await widths()).every((v, i) => Math.abs(v - dragged[i]) <= 2), [dragged, await widths()]);
  check("C03 nothing overflows the window with the panes resized", await g.fits());
  await g.shot("C03-resized");
  await g.ev(`document.querySelector('[data-testid="wb-sep-left"]').focus()`);
  const w0 = (await widths())[0];
  await g.key("ArrowRight", 39);
  const w1 = (await widths())[0];
  await g.key("ArrowLeft", 37, 8);
  const w2 = (await widths())[0];
  check("C03 arrow keys resize a focused separator by 10 px, with Shift by 50", w1 - w0 === 10 && w1 - w2 === 50, [w0, w1, w2]);
  for (const [name, i] of [["left", 0], ["right", 1], ["split", 2]]) {
    await doubleClick(await g.center(`wb-sep-${name}`));
    check(`C03 double-clicking the ${name} separator restores its default size`, Math.abs((await widths())[i] - natural[i]) <= 3, [natural[i], (await widths())[i]]);
  }
  await g.click("wb-collapse-left");
  await g.click("wb-collapse-right");
  await sleep(300);
  const folded = [await shows("#sx-left"), await shows("#sx-right")];
  check("C03 both sidebars collapse", !folded[0] && !folded[1], folded);
  await g.shot("C03-collapsed");
  await g.click("wb-layout-reset");
  await sleep(300);
  check("C03 reset restores both sides and the left split", (await widths()).every((v, i) => Math.abs(v - natural[i]) <= 3), [natural, await widths()]);

  // the same entity is picked before and after resizing
  const pickRight = async () => {
    await g.mode("Select: part");
    await g.clickWorld(await g.mapping(), 75, 20);
    await sleep(200);
    const said = [await g.txt("wb-pickbar"), await g.txt("sx-selection")];
    await g.esc();
    return said.join(" | ");
  };
  const first = await pickRight();
  const at = await g.center("wb-sep-left");
  await g.drag(at, [at[0] + 80, at[1]]);
  const second = await pickRight();
  check("C03 the same part is picked before and after resizing", first === second && /1 surface picked/.test(first), [first, second]);
  await g.click("wb-layout-reset");

  // C03.2 summary column and heading
  const summaries = () => g.ev(`[...document.querySelectorAll('#sx-left .wbp-summary')].filter(e=>e.getClientRects().length&&e.textContent).length`);
  const had = await summaries();
  await viewToggle("summary");
  const hidden = await summaries();
  await viewToggle("summary");
  check("C03.2 the summary column can be hidden and shown", had > 0 && hidden === 0 && (await summaries()) === had, [had, hidden]);
  const heading = () => g.ev(`document.querySelector('#sx-left .top h3').textContent`);
  const planar = await heading();
  await p.open("analysis", null);
  const field = await g.ev(`[...document.querySelectorAll('#sx-right select')].find(s=>[...s.options].some(o=>/axisymmetric/i.test(o.text)))?.dataset.testid`);
  const option = await g.ev(`[...document.querySelector('[data-testid="${field}"]').options].find(o=>/axisymmetric/i.test(o.text)).text`);
  await g.edited(() => g.choose(field, option));
  const round = await heading();
  check("C03.2 the pane title follows planar and axisymmetric", /Planar$/.test(planar) && /Axisymmetric$/.test(round), [planar, round]);
  await g.click("wbp-undo");
  await g.waitModel((m) => m.analysis === "planar");
  await sleep(300);

  // C03.3 zoom, pan, fit, readout
  let map = await g.mapping();
  const P = map.to(20, 10);
  const a = await readAt(...P);
  const s0 = (await g.mapping()).scale;
  await g.c.send("Input.dispatchMouseEvent", { type: "mouseWheel", x: P[0], y: P[1], deltaX: 0, deltaY: -240 });
  await sleep(300);
  const b = await readAt(...P);
  const s1 = (await g.mapping()).scale;
  check("C03.3 the wheel zooms about the pointer: the point under it stays", s1 > s0 * 1.1 && Math.abs(a.x - b.x) < 1 && Math.abs(a.y - b.y) < 1, [a.text, b.text, s0, s1]);
  const moved = async (how) => {
    const k = (await g.mapping()).scale, before = await readAt(...P);
    await how();
    await sleep(200);
    const after = await readAt(...P);
    return { dx: (after.x - before.x) * k, dy: (after.y - before.y) * k };
  };
  let d = await moved(() => g.drag(P, [P[0] + 60, P[1] + 30], "middle"));
  check("C03.3 middle-button drag pans by the distance dragged", Math.abs(d.dx + 60) < 8 && Math.abs(d.dy - 30) < 8, d);
  d = await moved(async () => {
    await g.c.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: P[0], y: P[1] });
    await g.c.send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: " ", code: "Space", windowsVirtualKeyCode: 32 });
    await g.drag(P, [P[0] - 50, P[1]]);
    await g.c.send("Input.dispatchKeyEvent", { type: "keyUp", key: " ", code: "Space", windowsVirtualKeyCode: 32 });
  });
  check("C03.3 space-drag pans by the distance dragged", Math.abs(d.dx - 50) < 8 && Math.abs(d.dy) < 8, d);
  await g.ev(`document.querySelector('[data-testid="wb-svg"]').focus()`);
  d = await moved(() => g.key("ArrowRight", 39, 1));
  check("C03.3 Alt+arrow pans 40 px", Math.abs(Math.abs(d.dx) - 40) < 8 && Math.abs(d.dy) < 8, d);
  await g.c.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: P[0], y: P[1] });
  await g.key("f", 70, 0, "f");
  await sleep(300);
  const s2 = (await g.mapping()).scale;
  check("C03.3 F fits the whole model again", Math.abs(s2 / s0 - 1) < 0.02, [s0, s2]);
  await g.click("sx-menu");
  await g.click("sx-tool-units");
  await g.waitId("wbt-unit.length");
  await g.choose("wbt-unit.length", "m");
  await g.edited(() => g.click("wbt-apply"));
  await sleep(500);
  const inM = await readAt(...(await g.ev(`(()=>{const b=document.querySelector('[data-testid="wb-stage"]').getBoundingClientRect(); return [b.left+b.width/2,b.top+b.height/2]})()`)));
  check("C03.3 the pointer coordinates follow the display unit", inM.unit === "m" && Math.abs(inM.x - 0.05) < 0.02 && Math.abs(inM.y - 0.02) < 0.02, inM.text);
  await g.shot("C03-workspace");
}

async function undo() {
  await g.study("Undo", [rect("plate", 0, 0, 100, 60)]);
  await g.click("sx-preview");
  await g.click("sx-apply");
  await g.wait(`/Saved Rev[1-9]/.test(document.querySelector('[data-testid="sx-rev"]')?.textContent||"")`, 20000);
  const rev = await g.txt("sx-rev");
  await g.click("sx-stage-define");
  await sleep(300);
  const label = async (k) => g.ev(`(()=>{const b=document.querySelector('[data-testid="wbp-${k}"]'); return !b||b.disabled?null:b.title})()`);
  const state = async () => { await sleep(150); const m = await g.model(); return { area: Math.round(areas(m)[0] * 100) / 100, unit: m.units.length, steps: (m.tree.groups.find((x) => x.key === "geometry").children || []).length, names: (m.tree.groups.find((x) => x.key === "geometry").children || []).map((c) => c.label).join() }; };
  const s0 = await state();

  // three different edits: a width typed in another unit, a rename and a compound cut hole
  await p.open("geometry", "plate");
  await g.edited(async () => {
    await g.choose("wbp-unit-width", "m");
    await g.type("wbp-field-width", 0.15);
  });
  const s1 = await state();
  await g.click("wbp-menu-geometry:plate");
  await g.click("wbp-act-rename");
  await g.ev(`(()=>{const e=document.querySelector('[data-testid="wbp-rename-input"]'); e.value='base'; e.dispatchEvent(new Event('input',{bubbles:true}))})()`);
  await g.edited(() => g.enter());
  const s2 = await state();
  await g.add("geometry", "Cut a circular hole");
  await g.choose("wbp-field-object", "base");
  for (const [name, v] of [["x", 0.03], ["y", 0.03], ["radius", 0.01]]) {
    await g.choose(`wbp-unit-${name}`, "m");
    await g.type(`wbp-field-${name}`, v);
  }
  await g.create();
  const s3 = await state();
  const holed = Math.round((9000 - Math.PI * 100) * 100) / 100;
  check("C04 three edits: a width entered in meters, a rename and a compound cut hole", s0.area === 6000 && s1.area === 9000 && s2.names === "base" && near(s3.area, holed, 1e-4) && s3.steps > s2.steps, [s0, s1, s2, s3]);
  const title = await g.ev(`document.title`);
  check("C04.1 the title marks the unsaved state", title.startsWith("•") && /unsaved/.test(title), title);
  const names = [await label("undo")];

  const stepped = async (route, act) => {
    const count = async () => (await g.replies(`/api/study/model/${route}`)).length;
    const before = await count();
    await act();
    if (!(await g.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/model/${route}')).length>${before}`, 10000))) throw new Error(`no ${route} was sent`);
    await sleep(300);
  };
  const press = async (k) => {
    await g.ev(`document.activeElement?.blur?.()`);
    const vk = k === "z" ? 90 : 89;
    await stepped(k === "z" ? "undo" : "redo", async () => {
      await g.c.send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: k, code: `Key${k.toUpperCase()}`, windowsVirtualKeyCode: vk, modifiers: 2 });
      await g.c.send("Input.dispatchKeyEvent", { type: "keyUp", key: k, code: `Key${k.toUpperCase()}`, windowsVirtualKeyCode: vk, modifiers: 2 });
    });
    await sleep(300);
  };
  await press("z");
  const u1 = await state();
  names.push(await label("undo"));
  await press("z");
  const u2 = await state();
  names.push(await label("undo"));
  await press("z");
  const u3 = await state();
  check("C04.1 Undo names the next step, three different names", names.every((n) => /^Undo: \S/.test(n || "")) && new Set(names).size === 3, names);
  check("C04 Ctrl+Z undoes the hole with its references, then the rename, then the width, one step each", u1.area === 9000 && u1.names === "base" && u2.names === "plate" && u2.area === 9000 && u3.area === 6000, [u1, u2, u3]);
  const redo = await label("redo");
  await press("y");
  await press("y");
  await press("y");
  const r3 = await state();
  check("C04.1 Ctrl+Y redoes all three and names the next one", /^Redo: \S/.test(redo || "") && r3.area === s3.area && r3.names === s3.names && r3.steps === s3.steps, [redo, r3]);
  const kept = await g.txt("sx-rev");
  check("C04 the saved revision is unchanged by edits, undo and redo", /Saved Rev[1-9]/.test(rev) && kept === rev, [rev, kept]);
  await g.shot("C04-undo");
  await stepped("undo", () => g.click("wbp-undo"));
  check("C04 the Undo button does the same as Ctrl+Z", (await state()).area === 9000, await state());
  await stepped("redo", () => g.click("wbp-redo"));

  // specification UX-03: a display-unit change is presentation; it must not dirty the physics
  const before = await label("undo");
  await g.click("sx-menu");
  await g.click("sx-tool-units");
  await g.waitId("wbt-unit.length");
  await g.choose("wbt-unit.length", "m");
  await g.edited(() => g.click("wbt-apply"));
  await sleep(400);
  const after = await label("undo");
  check("C04.1 a display-unit change shows at once and is no model edit: the undo list is unchanged", (await state()).unit === "m" && after === before, [before, after]);
}

await run(g, [["readiness", readiness], ["correlation", correlation], ["onhold", onhold], ["panes", panes], ["undo", undo]]);
