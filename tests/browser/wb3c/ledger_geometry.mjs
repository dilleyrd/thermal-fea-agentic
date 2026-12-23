// Ledger rows C09 (primitives), C10 (Booleans and transforms) and C11 (history).
// Usage: node tests/browser/wb3c/ledger_geometry.mjs REPO OUT W H HTTP_PORT CDP_PORT [sections]
import { check, circle, mm, near, point, rect, run, sleep, start } from "./help_geometry.mjs";

const g = await start();
const areas = (m) => m.drawing.surfaces.map((s) => s.area_m2 * 1e6).sort((a, b) => a - b);
const lengths = (m) => m.drawing.curves.map((c) => c.length_m * 1000);
const xy = (m) => m.drawing.points.map((p) => [p.x * 1000, p.y * 1000]);
const free = (m) => (m.drawing.construction || []).filter((c) => c.kind === "point").map((c) => [c.points[0][0] * 1000, c.points[0][1] * 1000]);
const hasPoint = (m, x, y, tol = 0.001) => [...xy(m), ...free(m)].some(([a, b]) => Math.abs(a - x) < tol && Math.abs(b - y) < tol);
const op = (m, id) => m.drawing.entities[`geometry:${id}`];
const surfaceOf = (m, id) => m.drawing.surfaces.find((s) => op(m, id)?.tags.includes(s.tag));
const curveOf = (m, id) => m.drawing.curves.find((c) => op(m, id)?.tags.includes(c.tag));
const sum = (list) => list.reduce((s, v) => s + v, 0);

async function fill(values) { for (const [name, v] of Object.entries(values)) await g.type(`wbp-field-${name}`, v); }
async function chooseRef(name, id) {
  // the id list is chosen by the exact id
  await g.ev(`(()=>{const s=document.querySelector('[data-testid="wbp-field-${name}"]'); const o=[...s.options].find(o=>o.text==='${id}'); s.focus(); s.value=o.value; s.dispatchEvent(new Event('change',{bubbles:true}))})()`);
  await sleep(80);
}
/** Free points and curves arrive as "construction" geometry and are drawn. */
function drawnCheck(name, m, n) { const list = m.drawing.construction || []; check(name, list.filter((c) => c.kind === "point").length >= n, list.length); }
/** Snap on in the pick bar, so that clicked coordinates are exact. */
async function snap(size) {
  await g.click("wb-snap-on");
  await g.ev(`document.querySelector('[data-testid="wb-snap-size"]').select()`);
  await g.c.send("Input.insertText", { text: String(size) });
  await sleep(80);
}

async function create() {
  await g.study("Primitives");
  await g.click("sx-start-geometry");
  await g.waitId("wbp-field-width");

  // C09.1 typed, then clicked. A point is not drawn until a curve or surface uses it, so its
  // coordinates are read from its properties.
  const xyOf = async (id) => { await g.node(`geometry:${id}`); return g.ev(`['x','y'].map(n=>Number(document.querySelector('[data-testid="wbp-field-'+n+'"]').value))`); };
  await g.add("geometry", "Point");
  await fill({ x: 12, y: 34, id: "typed" });
  let r = await g.create();
  const typed = await xyOf("typed");
  check("C09.1 typed point with an id is at (12, 34) mm", typed.join() === "12,34", typed);
  await g.add("geometry", "Point");
  await g.click("wbp-place");
  let map = await g.mapping();
  await g.clickWorld(map, 60, 40);
  await sleep(300);
  r = await g.create();
  const auto = r.results.at(-1).label;
  const placed = await xyOf(auto);
  check("C09.1 clicked point is where it was clicked, with an automatic id", /^point/.test(auto) && Math.abs(placed[0] - 60) < 1 && Math.abs(placed[1] - 40) < 1, [auto, placed]);
  drawnCheck("C09.1 a new point is visible in the drawing", r.model, 2);
  await g.click("wb-construction-typed");
  await sleep(300);
  check("C09.1 clicking the drawn point opens its properties", (await g.txt("wbp-title")) === "typed", await g.txt("wbp-title"));

  // C09.2 to C09.4: the curves are checked through the surfaces they bound
  await g.study("Curves", [point("a", 0, 0), point("b", 30, 0), point("c", 0, 40), point("s", 100, 0), point("e", 90, 10), point("o", 90, 0), point("p1", 0, 100), point("p2", 10, 100), point("p3", 20, 100), point("p4", 30, 100), point("q1", 30, 120), point("q2", 0, 120)]);
  const line = async (id, p1, p2) => { await g.add("geometry", "Line"); await chooseRef("p1", p1); await chooseRef("p2", p2); await fill({ id }); return g.create(); };
  const face = async (id, curves) => { await g.add("geometry", "Surface from curves"); for (const n of curves) await chooseRef("curves", n); await fill({ id }); return g.create(); };
  await line("ab", "a", "b"); await line("bc", "b", "c"); await line("ca", "c", "a");
  r = await face("tri", ["ab", "bc", "ca"]);
  check("C09.2 three lines between points bound a 30-40-50 triangle", near(surfaceOf(r.model, "tri")?.area_m2 * 1e6, 600) && near(Math.max(...lengths(r.model)), 50), [areas(r.model), lengths(r.model)]);
  await g.add("geometry", "Arc");
  await chooseRef("p_start", "s"); await chooseRef("p_center", "o"); await chooseRef("p_end", "e");
  await fill({ id: "arc" });
  await g.create();
  await line("os", "o", "s"); await line("eo", "e", "o");
  r = await face("sector", ["os", "arc", "eo"]);
  const sector = surfaceOf(r.model, "sector");
  check("C09.3 quarter arc of radius 10 mm bounds a sector of area 25 pi", near(sector?.area_m2 * 1e6, 25 * Math.PI, 1e-6) && lengths(r.model).some((v) => near(v, 5 * Math.PI, 1e-6)), [sector?.area_m2, lengths(r.model)]);
  await g.add("geometry", "Spline");
  for (const id of ["p1", "p2", "p3", "p4"]) await chooseRef("points", id);
  await fill({ id: "spline" });
  await g.create();
  await line("r1", "p4", "q1"); await line("r2", "q1", "q2"); await line("r3", "q2", "p1");
  r = await face("strip", ["spline", "r1", "r2", "r3"]);
  check("C09.4 spline through four points in a row is a 30 mm straight side of a 30 x 20 strip", near(surfaceOf(r.model, "strip")?.area_m2 * 1e6, 600, 1e-4), [surfaceOf(r.model, "strip")?.area_m2, curveOf(r.model, "spline")?.length_m]);
  await g.shot("C09.2-curves");

  // C09.5 and C09.6
  await g.study("Shapes", []);
  await g.click("sx-start-geometry");
  await g.waitId("wbp-field-width");
  await fill({ x: 0, y: 0, width: 40, height: 20, corner_radius: 5, id: "round" });
  r = await g.create();
  const rounded = 40 * 20 - (4 - Math.PI) * 25;
  check("C09.5 rounded rectangle area is w h - (4 - pi) r^2", near(areas(r.model)[0], rounded, 1e-5), [areas(r.model)[0], rounded]);
  for (let i = 0; i < 4; i += 1) await g.click("sx-zoom-out"); // room beside the first shape
  await g.add("geometry", "Rectangle");
  await g.click("wbp-place");
  await snap(5);
  map = await g.mapping();
  await g.clickWorld(map, 50, 0);
  await g.clickWorld(map, 80, 20);
  await sleep(300);
  await fill({ id: "two" });
  r = await g.create();
  check("C09.5 rectangle from two clicks is 30 x 20 mm", near(surfaceOf(r.model, "two")?.area_m2 * 1e6, 600), areas(r.model));
  await g.add("geometry", "Circle");
  await g.click("wbp-place");
  await snap(5);
  map = await g.mapping();
  await g.clickWorld(map, 20, -15);
  await g.clickWorld(map, 30, -15);
  await sleep(300);
  await fill({ id: "disc" });
  r = await g.create();
  check("C09.6 disc from two clicks has radius 10 mm", near(surfaceOf(r.model, "disc")?.area_m2 * 1e6, Math.PI * 100, 1e-5), areas(r.model));
  await g.shot("C09-shapes");

  // C09.7 polygon by clicks: five vertices, remove the last, finish; escape cancels another
  await g.study("Polygon", []);
  await g.click("sx-start-geometry");
  await g.waitId("wbp-field-width");
  await g.choose("wbp-field-kind", "Polygon");
  await g.click("wbp-place");
  check("C09.9 snap is off until it is chosen", !(await g.ev(`document.querySelector('[data-testid="wb-snap-on"]').checked`)));
  await g.click("wb-pick-cancel");
  await g.click("wbp-place");
  await snap(5);
  map = await g.mapping();
  for (const [x, y] of [[0, 0], [40, 0], [40, 30], [0, 30], [60, 15]]) await g.clickWorld(map, x, y);
  check("C09.7 five clicked vertices are counted", /5 points/.test(await g.txt("wb-pickbar")), await g.txt("wb-pickbar"));
  await g.click("wb-pick-remove-last");
  check("C09.7 Remove last drops one vertex", /4 points/.test(await g.txt("wb-pickbar")), await g.txt("wb-pickbar"));
  await g.shot("C09.7-picking");
  await g.click("wb-pick-finish");
  await sleep(300);
  r = await g.create();
  check("C09.7 the finished polygon closes itself: 40 x 30 mm, four vertices", near(areas(r.model)[0], 1200) && r.model.drawing.curves.length === 4, [areas(r.model), r.model.drawing.curves.length]);
  await g.add("geometry", "Polygon");
  await g.click("wbp-place");
  await g.clickWorld(await g.mapping(), 10, 10);
  await g.esc();
  check("C09.7 Escape cancels the pick and adds nothing", !(await g.vis("wb-pickbar")) && (await g.model()).drawing.surfaces.length === 1);

  // C09.9 snapped click
  for (let i = 0; i < 3; i += 1) await g.click("sx-zoom-out");
  await g.add("geometry", "Point");
  await g.click("wbp-place");
  await snap(5);
  map = await g.mapping();
  await g.clickWorld(map, 63.4, 11.8);
  await sleep(300);
  await fill({ id: "p65" });
  r = await g.create();
  check("C09.9 a click at (63.4, 11.8) with 5 mm snap gives (65, 10)", hasPoint(r.model, 65, 10), [...xy(r.model), ...free(r.model)]);
  check("C09.9 snap is not stored in the model", !/snap/i.test(JSON.stringify(r.model.tree)));

  // C09.8 surface from curves with a hole, then an open loop
  const corners = [["o1", 0, 0], ["o2", 40, 0], ["o3", 40, 30], ["o4", 0, 30], ["i1", 10, 10], ["i2", 20, 10], ["i3", 20, 20], ["i4", 10, 20]];
  const lines = [["a", "o1", "o2"], ["b", "o2", "o3"], ["c", "o3", "o4"], ["d", "o4", "o1"], ["e", "i1", "i2"], ["f", "i2", "i3"], ["f2", "i3", "i4"], ["f3", "i4", "i1"]];
  await g.study("Surface", [...corners.map(([id, x, y]) => point(id, x, y)), ...lines.map(([id, p1, p2]) => ({ op: "add_geometry", kind: "line", id, fields: { p1, p2 } }))]);
  await g.add("geometry", "Surface from curves");
  for (const id of ["a", "b", "c"]) await chooseRef("curves", id);
  await fill({ id: "face" });
  const open = await g.edited(() => g.click("wbp-create"));
  const stale = open.status === 200 ? open.data.model.build : null;
  const said = open.status === 200 ? stale.error : open.data.error;
  check("C09.8 an open loop is named as not closed", /clos|loop/i.test(said || ""), [open.status, said]);
  await g.shot("C09.8-open-loop");
  if (open.status === 200) { await g.click("wbp-undo"); await g.waitModel((m) => !m.build.error); await g.add("geometry", "Surface from curves"); for (const id of ["a", "b", "c"]) await chooseRef("curves", id); await fill({ id: "face" }); }
  await chooseRef("curves", "d");
  await g.type("wbp-field-holes", "e, f, f2, f3");
  r = await g.create();
  check("C09.8 surface with one hole has area 40 x 30 - 10 x 10", near(areas(r.model)[0], 1100) && surfaceOf(r.model, "face")?.loops.length === 2, [areas(r.model), surfaceOf(r.model, "face")?.loops.length]);

  // C09.10 the combo and the Selection button
  await g.study("Ids", [rect("plate", 0, 0, 100, 60), circle("hole", 30, 30, 10)]);
  await g.mode("Select: part");
  map = await g.mapping();
  await g.clickWorld(map, 80, 50);
  await g.clickWorld(map, 30, 30);
  await g.add("geometry", "Union, cut or intersect");
  await g.click("wbg-use-objects");
  await sleep(200);
  const chips = [await g.ev(`document.querySelector('[data-testid="wbp-delitem-objects-0"]')?.parentElement.textContent`), await g.ev(`document.querySelector('[data-testid="wbp-delitem-tools-0"]')?.parentElement.textContent`)];
  check("C09.10 Use selection fills the ids from two picked shapes", /plate|hole/.test(chips[0] || "") && /plate|hole/.test(chips[1] || "") && chips[0] !== chips[1], chips);
  await g.shot("C09.10-use-selection");
}

async function transforms() {
  await g.study("Cut", [rect("plate", 0, 0, 100, 60), circle("hole", 30, 30, 10)]);
  await g.mode("Select: part");
  let map = await g.mapping();
  await g.clickWorld(map, 80, 50);
  check("C10.1 the pick strip counts one part", /1 surface picked/.test(await g.txt("wb-pickbar")), await g.txt("wb-pickbar"));
  await g.clickWorld(map, 30, 30);
  await g.add("geometry", "Union, cut or intersect");
  await g.choose("wbp-field-op_kind", "cut");
  await g.click("wbg-use-objects");
  const first = await g.ev(`document.querySelector('[data-testid="wbp-delitem-objects-0"]')?.parentElement.textContent`);
  check("C10.1 the first picked shape is the object", /^plate/.test(first || ""), first);
  await fill({ id: "cut" });
  let r = await g.create();
  const holed = 6000 - Math.PI * 100;
  check("C10.1 cut: plate minus circle area", r.model.drawing.surfaces.length === 1 && near(areas(r.model)[0], holed, 1e-5), [areas(r.model), holed]);
  const rim = sum(r.model.drawing.curves.map((c) => c.length_m * 1000)) - 320;
  check("C10.1 the hole boundary is 2 pi r long", near(rim, 2 * Math.PI * 10, 1e-4), rim);
  await g.shot("C10.1-cut");

  for (const [kind, expected] of [["union", 150], ["intersect", 50]]) {
    await g.study(kind, [rect("a", 0, 0, 10, 10), rect("b", 5, 0, 10, 10)]);
    await g.add("geometry", "Union, cut or intersect");
    await g.choose("wbp-field-op_kind", kind);
    await chooseRef("objects", "a"); await chooseRef("tools", "b");
    r = await g.create();
    check(`C10.1 ${kind} of two overlapping squares has area ${expected}`, near(sum(areas(r.model)), expected), areas(r.model));
  }

  // C10.2 copy-translate a disc with two clicks
  await g.study("Move", [circle("disc", 20, 20, 5), rect("guide", 0, 0, 80, 40)]);
  await g.add("geometry", "Move, rotate, mirror, scale");
  await chooseRef("targets", "disc");
  await g.click("wbg-place-move");
  await snap(5);
  map = await g.mapping();
  await g.clickWorld(map, 0, 0);
  await g.clickWorld(map, 20, 10);
  await sleep(400);
  const moved = await g.ev(`['dx','dy'].map(n=>document.querySelector('[data-testid="wbp-field-'+n+'"]').value)`);
  check("C10.2 two clicks give dx 20 and dy 10", moved[0] === "20" && moved[1] === "10", moved);
  await g.click("wbp-field-copy");
  await fill({ id: "copy" });
  r = await g.create();
  const discs = r.model.drawing.surfaces.filter((s) => near(s.area_m2 * 1e6, Math.PI * 25, 1e-4)).map((s) => s.center_m.map((v) => Math.round(v * 1e5) / 100));
  check("C10.2 the copy is at (40, 30) and the original stays", discs.length === 2 && discs.some(([x, y]) => x === 20 && y === 20) && discs.some(([x, y]) => x === 40 && y === 30), discs);

  // C10.3 rotate
  await g.study("Rotate", [rect("a", 0, 0, 20, 10)]);
  await g.add("geometry", "Move, rotate, mirror, scale");
  await g.choose("wbp-field-op_kind", "rotate");
  await chooseRef("targets", "a");
  await g.choose("wbp-unit-angle", "deg");
  await fill({ angle: 45, cx: 0, cy: 0 });
  r = await g.create();
  const c45 = 20 * Math.SQRT1_2;
  check("C10.3 rotating 45 degrees moves corner (20, 0) to (14.142, 14.142)", hasPoint(r.model, c45, c45) && near(areas(r.model)[0], 200), xy(r.model));
  await g.shot("C10.3-rotate");

  // C10.4 mirror
  await g.study("Mirror", [rect("half", 5, 0, 10, 20)]);
  await g.add("geometry", "Move, rotate, mirror, scale");
  await g.choose("wbp-field-op_kind", "mirror");
  await chooseRef("targets", "half");
  await fill({ x0: 0, y0: 0, x1: 0, y1: 10 });
  await g.click("wbp-field-copy");
  r = await g.create();
  const cx = r.model.drawing.surfaces.map((s) => Math.round(s.center_m[0] * 1e5) / 100).sort((a, b) => a - b);
  check("C10.4 mirroring about x = 0 adds the other half at x = -10", cx.join() === "-10,10", cx);

  // C10.5 scale
  await g.study("Scale", [rect("a", 0, 0, 10, 10)]);
  await g.add("geometry", "Move, rotate, mirror, scale");
  await g.choose("wbp-field-op_kind", "scale");
  await chooseRef("targets", "a");
  await fill({ factor: 2, cx: 0, cy: 0 });
  r = await g.create();
  check("C10.5 scaling by 2 gives four times the area", near(areas(r.model)[0], 400) && hasPoint(r.model, 20, 20), [areas(r.model), xy(r.model)]);

  // C10.6 delete and undo
  await g.study("Delete", [rect("a", 0, 0, 10, 10), rect("b", 20, 0, 30, 10)]);
  await g.add("geometry", "Delete shapes");
  await chooseRef("targets", "b");
  r = await g.create();
  check("C10.6 the delete step removes the shape", areas(r.model).length === 1 && near(areas(r.model)[0], 100), areas(r.model));
  await g.click("wbp-undo");
  const m = await g.waitModel((x) => x.drawing.surfaces.length === 2);
  check("C10.6 undo brings it back", areas(m).join() && near(areas(m)[1], 300), areas(m));
}

async function history() {
  await g.study("History", [rect("plate", 0, 0, 100, 60), point("pa", 0, 100), point("pb", 30, 100), { op: "add_geometry", kind: "line", id: "edge", fields: { p1: "pa", p2: "pb" } }]);
  await g.node("geometry:plate");
  check("C11.1 selecting a step shows its editable parameters", (await g.ev(`document.querySelector('[data-testid="wbp-field-width"]').value`)) === "100");
  const idBox = await g.ev(`(()=>{const e=document.querySelector('[data-testid="wbp-field-id"]'); return e?e.tagName:""})()`);
  check("C11.1 the id is shown, not an editable parameter", idBox === "OUTPUT" || idBox === "", idBox);
  let r = await g.edited(() => g.type("wbp-field-width", 150));
  check("C11.1 changing the width rebuilds: 150 x 60", near(areas(r.data.model)[0], 9000), areas(r.data.model));

  await g.click("wbp-menu-geometry:pa");
  await g.click("wbp-act-rename");
  await g.c.send("Input.insertText", { text: "start" });
  await g.ev(`document.querySelector('[data-testid="wbp-rename-input"]').value='start'; document.querySelector('[data-testid="wbp-rename-input"]').dispatchEvent(new Event('input',{bubbles:true}))`);
  r = await g.edited(() => g.enter());
  await g.node("geometry:edge");
  const p1 = await g.ev(`(()=>{const e=document.querySelector('[data-testid="wbp-field-p1"]'); return e.selectedOptions?e.selectedOptions[0].text:e.textContent})()`);
  check("C11.2 renaming a point updates the line that uses it", p1 === "start" && !r.data.model.build.error, p1);

  await g.click("wbp-menu-geometry:start");
  const why = await g.ev(`(()=>{const b=document.querySelector('[data-testid="wbp-act-remove"]'); return {off:b.disabled, text:b.nextElementSibling?.textContent||""}})()`);
  check("C11.3 a used step cannot be deleted and the message names the user", why.off && /edge/.test(why.text), why);
  await g.shot("C11.3-protected");

  // C11.4 a failing Boolean keeps the last good geometry, marked as out of date: a union that
  // names the tool an earlier cut has already used up
  await g.study("Failing", [rect("plate", 0, 0, 100, 60), circle("hole", 30, 30, 10), rect("tab", 100, 0, 20, 20), { op: "add_geometry", kind: "boolean", id: "cut", fields: { kind: "cut", objects: ["plate"], tools: ["hole"] } }]);
  const holed = 6000 - Math.PI * 100;
  await g.add("geometry", "Union, cut or intersect");
  await g.choose("wbp-field-op_kind", "union");
  await chooseRef("objects", "hole"); await chooseRef("tools", "tab");
  await fill({ id: "join" });
  r = await g.edited(() => g.click("wbp-create"));
  const bad = r.status === 200 ? r.data.model : null;
  check("C11.4 a failing Boolean is reported and names the step", /join/.test(bad?.build.error || ""), [r.status, bad?.build, r.data.error]);
  if (bad?.build.error) {
    check("C11.4 the last good drawing stays, marked out of date", bad.drawing.stale === true && bad.drawing.surfaces.length === 2 && /Out of date/.test(await g.txt("wb-stretch")), [bad.drawing.stale, await g.txt("wb-stretch")]);
    await g.shot("C11.4-stale");
    await g.click("wbg-view");
    await g.click("wbg-rebuild");
    await sleep(500);
    check("C11.4 Rebuild reports the failure again", !!(await g.model()).build.error, (await g.model()).build);
    await g.node("geometry:join");
    await g.click("wbp-delitem-objects-0");
    await sleep(500);
    r = await g.edited(async () => { await chooseRef("objects", "cut"); });
    const m = await g.waitModel((x) => !x.build.error);
    check("C11.4 correcting the Boolean rebuilds: the holed plate joined to the tab", !m.build.error && !m.drawing.stale && near(sum(areas(m)), holed + 400, 1e-5), [areas(m), m.build]);
  }
}

await run(g, [["create", create], ["transforms", transforms], ["history", history]]);
