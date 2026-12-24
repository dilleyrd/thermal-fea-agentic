// Ledger rows C05 (picking), C06 (viewport display) and C38.3 (picture of the view).
// Usage: node tests/browser/wb3c/ledger_geometry_3.mjs REPO OUT W H HTTP_PORT CDP_PORT [sections]
import { writeFileSync } from "node:fs";
import { allowDownloads, download, evaluate, save as saveRevision, solve } from "./help_files.mjs";
import { check, near, run, sleep, start } from "./help_geometry.mjs";
import { LOADS, panel, seeded } from "./help_geometry_2.mjs";
import { decode, encode, features, painted } from "./help_pictures.mjs";
import { OUT } from "./lib.mjs";

const g = await start();
const p = panel(g);
const bar = () => g.txt("wb-pickbar");
const picked = () => g.ev(`[...document.querySelectorAll('.wb-svg .sel[data-testid^="wb-entity-"], .wb-mesh-pick.sel')].map(e=>e.dataset.testid)`);
const bold = () => g.ev(`[...document.querySelectorAll('#sx-left .wbp-related .wbp-name')].map(e=>e.textContent)`);

async function viewItem(act) {
  await g.click("wbg-view");
  await act();
  if (await g.ev(`document.querySelector('.wbg-menu').open`)) await g.click("wbg-view");
  await sleep(300);
}
/** A drag around a model rectangle [mm], left to right: takes what is enclosed. */
async function boxAround(map, x0, y0, x1, y1) { await g.drag(map.to(x0, y1), map.to(x1, y0)); await sleep(200); }

async function modes() {
  await seeded(g, "Picking", LOADS);
  check("C05.1 the selection mode is none at first and offers point, boundary, part, node and element", (await g.ev(`(()=>{const s=document.querySelector('[data-testid="wbg-mode"]'); return s.selectedOptions[0].text+'|'+[...s.options].map(o=>o.text.slice(8)).join()})()`)) === "Select: any|any,point,boundary,part,mesh node,element");
  let map = await g.mapping();
  for (const [mode, x, y, noun] of [["Select: point", 0, 0, "point"], ["Select: boundary", 0, 20, "curve"], ["Select: part", 25, 20, "surface"]]) {
    await g.mode(mode);
    map = await g.mapping();
    await g.clickWorld(map, x, y);
    await sleep(200);
    check(`C05.1 ${mode.slice(8)} mode picks one ${noun}`, new RegExp(`^1 ${noun} picked`).test(await bar()) && (await picked()).length === 1, [await bar(), await picked()]);
    await g.esc();
  }
  for (const [mode, noun] of [["Select: mesh node", "node"], ["Select: element", "element"]]) {
    await g.mode(mode);
    await g.wait(`!document.querySelector('[data-testid="wb-pickbar"]').hidden`, 20000);
    map = await g.mapping();
    await g.clickWorld(map, mode.includes("node") ? 0 : 20, mode.includes("node") ? 0 : 20);
    await sleep(300);
    check(`C05.1 ${noun} mode picks one mesh ${noun} and reports it`, new RegExp(`^1 ${noun} picked`).test(await bar()) && new RegExp(`${noun} \\d+`, "i").test(await g.txt("sx-selection")), [await bar(), await g.txt("sx-selection")]);
    await g.esc();
  }

  // C05.2 hover, click toggle, box
  map = await g.mapping();
  await g.c.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: map.to(0, 20)[0], y: map.to(0, 20)[1] });
  await sleep(300);
  check("C05.2 hovering highlights the nearest boundary", (await g.ev(`[...document.querySelectorAll('.wb-svg .hover')].length`)) >= 1 && /boundary|curve/i.test(await g.txt("wb-readout")), await g.txt("wb-readout"));
  await g.mode("Select: point");
  map = await g.mapping();
  await boxAround(map, -2, -2, 55, 43);
  check("C05.2 a box around the left plate picks its four points", /^4 points picked/.test(await bar()), await bar());
  await g.clickWorld(map, 0, 0);
  await sleep(150);
  check("C05.2 a click removes one of them again", /^3 points picked/.test(await bar()), await bar());
  await g.clickWorld(map, 100, 0);
  await sleep(150);
  check("C05.2 a click adds another", /^4 points picked/.test(await bar()), await bar());
  await boxAround(map, 45, -5, 105, 45);
  check("C05.2 a second box adds to the pick", /^5 points picked/.test(await bar()), await bar());
  await g.shot("C05.2-box");
  // the box also picks mesh nodes; a click then takes one of them out
  await g.esc();
  await g.mode("Select: mesh node");
  await g.wait(`!document.querySelector('[data-testid="wb-pickbar"]').hidden`, 20000);
  map = await g.mapping();
  await boxAround(map, -3, -3, 53, 43);
  const boxed = Number((/^(\d+) nodes picked/.exec(await bar()) || [])[1]);
  await g.clickWorld(map, 0, 0);
  await sleep(200);
  check("C05.2 a box picks mesh nodes and a click takes one out", boxed > 4 && new RegExp(`^${boxed - 1} nodes picked`).test(await bar()), [boxed, await bar()]);
  await g.esc();
  for (const [mode, noun, n] of [["Select: boundary", "curves", 4], ["Select: part", "surface", 1]]) {
    await g.mode(mode);
    map = await g.mapping();
    await boxAround(map, -2, -2, 55, 43);
    check(`C05.2 a box in ${mode.slice(8)} mode picks the enclosed ${noun}`, new RegExp(`^${n} ${noun} picked`).test(await bar()), await bar());
    await g.esc();
  }
  await g.mode("Select: point");
  map = await g.mapping();
  await boxAround(map, -2, -2, 55, 43);
  await g.clickWorld(map, 100, 0);
  await g.enter();
  check("C05.3 Enter confirms: the strip closes and the five stay highlighted", !(await g.vis("wb-pickbar")) && (await picked()).length === 5, await picked());

  // C05.3 one pick at a time
  await g.mode("Select: point");
  map = await g.mapping();
  await g.clickWorld(map, 0, 0);
  await g.mode("Select: boundary");
  check("C05.3 starting another pick cancels the first", (await g.ev(`document.querySelectorAll('[data-testid="wb-pickbar"]:not([hidden])').length`)) === 1 && /^0 curves picked/.test(await bar()), await bar());
  check("C05.3 the strip gives an instruction or a count", /picked/.test(await bar()), await bar());
  await g.esc();
  check("C05.3 Escape cancels and the mode returns to any", !(await g.vis("wb-pickbar")) && (await g.ev(`document.querySelector('[data-testid="wbg-mode"]').value`)) === "none");
  await g.add("loads");
  await g.click("wbp-pick-target");
  const strip = await g.vis("wb-pickbar");
  await g.mode("Select: part");
  check("C05.3 a toolbar pick takes over from a form pick", strip && /surface/.test(await bar()) && !(await g.vis("wbp-pickstrip")), [await bar(), await g.vis("wbp-pickstrip")]);
  await g.esc();

  // C05.4 inspect
  map = await g.mapping();
  await g.clickWorld(map, 0, 32);
  await sleep(400);
  const about = await g.txt("sx-selection");
  check("C05.4 clicking a loaded boundary reports its set and load", /West/.test(about) && /Hot/.test(about), about);
  check("C05.4 and bolds them in the tree", (await bold()).includes("Hot") && !(await bold()).includes("Cold"), await bold());
  check("C05.4 the bold row is really heavier", (await g.ev(`(()=>{const a=document.querySelector('#sx-left .wbp-related .wbp-name'); return a?Number(getComputedStyle(a).fontWeight):0})()`)) >= 700);
  await g.shot("C05.4-inspect");
  await g.c.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: map.to(100, 20)[0], y: map.to(100, 20)[1] });
  await sleep(300);
  check("C05.4 hovering another boundary names what uses it", /Cold|East/.test(await g.txt("wb-readout")), await g.txt("wb-readout"));
}

async function contact() {
  // The mesh that is picked before a solve has one node per place, also on a contact boundary
  // (the solver duplicates them later): the node there must be pickable and report both parts.
  await seeded(g, "Split", [{ op: "add_contact", name: "Gap", target: "Joint", conductance: { value: 1000, unit: "W/(m^2 K)" } }]);
  await g.mode("Select: mesh node");
  await g.wait(`!document.querySelector('[data-testid="wb-pickbar"]').hidden`, 20000);
  const map = await g.mapping();
  await boxAround(map, 48, -2, 52, 2);
  const ids = await picked();
  const facts = await g.txt("sx-selection");
  check("C05 the node on the contact boundary is picked once and reports both parts", /^1 node picked/.test(await bar()) && ids.length === 1 && /Left/.test(facts) && /Right/.test(facts), [await bar(), ids, facts]);
  await g.shot("C05-contact-nodes");
  await g.esc();
}

async function display() {
  await seeded(g, "Display", [...LOADS, { op: "add_material", name: "Other", fields: { k: { value: 5, unit: "W/(m K)" } } }]);
  const legend = () => g.txt("wb-color-legend");
  const fills = () => g.ev(`[...document.querySelectorAll('[data-testid^="wb-entity-2-"]')].map(e=>getComputedStyle(e).fill)`);
  const byPart = [await legend(), await fills()];
  check("C06.1 color by Part is the default, with a legend", /Left/.test(byPart[0]) && /Right/.test(byPart[0]) && byPart[1][0] !== byPart[1][1], byPart);
  await viewItem(() => g.choose("wbg-colorBy", "Material"));
  const byMaterial = [await legend(), await fills()];
  check("C06.1 Material names the material once and gives both parts one color", /Solid/.test(byMaterial[0]) && !/Left/.test(byMaterial[0]) && byMaterial[1][0] === byMaterial[1][1], byMaterial);
  await viewItem(() => g.choose("wbg-colorBy", "None"));
  const none = [await g.vis("wb-color-legend"), await fills()];
  check("C06.1 None removes the legend and the colors", !none[0] && none[1][0] === none[1][1], none);
  await viewItem(() => g.choose("wbg-colorBy", "Part"));

  const words = () => g.ev(`[...document.querySelectorAll('.wb-svg text')].map(e=>e.textContent)`);
  const off = await words();
  await viewItem(() => g.click("wbg-show-partNames"));
  const named = await words();
  check("C06.2 part names can be shown on the drawing", !off.includes("Left") && named.includes("Left") && named.includes("Right"), [off, named]);
  check("C06.2 load values are shown in display units", named.some((t) => /400 K/.test(t)) && named.some((t) => /300 K/.test(t)), named);
  await g.click("sx-menu");
  await g.click("sx-tool-units");
  await g.waitId("wbt-unit.temperature");
  await g.choose("wbt-unit.temperature", "°C");
  await g.edited(() => g.click("wbt-apply"));
  await sleep(600);
  const celsius = await words();
  check("C06.2 changing the unit changes the load values", celsius.some((t) => /126\.\d* ?°C/.test(t)) && !celsius.some((t) => /400 K/.test(t)), celsius);
  await g.shot("C06.2-labels");
  await viewItem(() => g.click("wbg-show-labels"));
  check("C06.2 load values can be hidden", !(await words()).some((t) => /°C/.test(t)), await words());
  await viewItem(() => g.click("wbg-show-partNames"));
  check("C06.2 part names can be hidden again", !(await words()).includes("Left"), await words());
  await viewItem(() => g.click("wbg-show-labels"));

  // C06.3 symbols and highlight
  const symbols = () => g.ev(`document.querySelectorAll('.wb-symbol').length`);
  const shown = await symbols();
  await viewItem(() => g.click("wbg-show-symbols"));
  const hidden = await symbols();
  await viewItem(() => g.click("wbg-show-symbols"));
  check("C06.3 load symbols toggle off and on", shown >= 2 && hidden === 0 && (await symbols()) === shown, [shown, hidden]);
  const lit = async (kind, name) => { await p.open(kind, name); await sleep(300); return picked(); };
  const hot = await lit("load", "Hot");
  const cold = await lit("load", "Cold");
  check("C06.3 selecting a load highlights its own boundary", hot.length === 1 && cold.length === 1 && hot[0] !== cold[0] && /wb-entity-1-/.test(hot[0]), [hot, cold]);
  const part = await lit("part", "Right");
  check("C06.3 selecting a part highlights its surface", part.length === 1 && /wb-entity-2-/.test(part[0]), part);
  await g.add("contacts");
  await g.choose("wbp-field-target", "Joint");
  await g.type("wbp-field-name", "Gap");
  await g.choose("wbp-unit-conductance", "W/").catch(() => null);
  await g.type("wbp-field-conductance", 1000);
  await g.create();
  const gap = await lit("contact", "Gap");
  check("C06.3 selecting a contact highlights the shared boundary", gap.length === 1 && /wb-entity-1-/.test(gap[0]) && gap[0] !== hot[0], gap);
  await g.shot("C06.3-symbols");

  // C06.4 stretch
  await g.study("Thin", [{ op: "add_geometry", kind: "rectangle", id: "foil", fields: { x: { value: 0, unit: "mm" }, y: { value: 0, unit: "mm" }, width: { value: 100, unit: "mm" }, height: { value: 2, unit: "mm" } } }]);
  const size = () => g.ev(`(()=>{const b=document.querySelector('[data-testid^="wb-entity-2-"]').getBoundingClientRect(); return [b.width,b.height]})()`);
  const flat = await size();
  check("C06.4 true scale is the default", near(flat[0] / flat[1], 50, 0.05) && !(await g.vis("wb-stretch")), [flat, await g.txt("wb-stretch")]);
  const factors = await g.ev(`(async()=>{document.querySelector('.wbg-menu').open=true; await new Promise(r=>setTimeout(r,200)); const f=[...document.querySelector('[data-testid="wbg-factor"]').options].map(o=>o.value).join(); document.querySelector('.wbg-menu').open=false; return f})()`);
  check("C06.4 the factors are 2, 5, 10, 20, 50 and 100", factors === "2,5,10,20,50,100", factors);
  await viewItem(async () => { await g.choose("wbg-factor", "×20"); await g.choose("wbg-stretch", "y"); });
  const tall = await size();
  check("C06.4 y by 20 draws 100 x 2 mm with a ratio of 2.5", near(tall[0] / tall[1], 2.5, 0.05) && /y x20/.test(await g.txt("wb-stretch")) && /not to scale/.test(await g.txt("wb-stretch")), [tall, await g.txt("wb-stretch")]);
  await g.mode("Select: point");
  let map = await g.mapping();
  await g.clickWorld(map, 100, 2);
  await sleep(300);
  await g.c.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: map.to(50, 1)[0], y: map.to(50, 1)[1] });
  await sleep(300);
  const probe = (await g.txt("wb-readout")).replaceAll("−", "-");
  const at = /x (\S+) mm, y (\S+) mm/.exec(probe) || [];
  check("C06.4 the pointer reads true coordinates while stretched: the middle is (50, 1) mm", Math.abs(at[1] - 50) < 0.5 && Math.abs(at[2] - 1) < 0.05, probe);
  check("C06.4 and picking works while stretched: the corner (100, 2) mm", /^1 point picked/.test(await bar()) && /100 mm/.test(await g.txt("sx-selection")) && /\b2 mm/.test(await g.txt("sx-selection")), [await bar(), await g.txt("sx-selection")]);
  await g.shot("C06.4-stretch");
  await g.esc();
  await viewItem(() => g.choose("wbg-stretch", "True scale"));
  check("C06.4 true scale comes back", near((await size())[0] / (await size())[1], 50, 0.05) && !(await g.vis("wb-stretch")), await size());
}

async function picture() {
  await seeded(g, "Picture", LOADS);
  await allowDownloads(g);
  const view = () => g.ev(`(()=>{const s=document.querySelector('[data-testid="wb-stage"]').getBoundingClientRect(), l=document.querySelector('[data-testid="wb-legend"]').getBoundingClientRect(); return {w:s.width,h:s.height,side:l.top>=s.bottom-1?190:Math.max(150,Math.ceil(l.width))}})()`);
  const save = async (dpi, name) => {
    await g.click("wbg-view");
    await g.choose("wbg-dpi", `${dpi} dpi`);
    const file = await download(g, "wbg-save-picture", name);
    const at = await view(), map = await g.mapping();
    // model mm to picture pixels, measured with the pointer and the page's own readout
    const to = (x, y) => { const [px, py] = map.to(x, y); return [((px - map.box.l) * dpi) / 96, ((py - map.box.t) * dpi) / 96]; };
    const shot = { file, at, to, ratio: dpi / 96, ...decode(file.bytes) };
    return note(name, shot);
  };
  const facts = {}, note = (name, shot) => {
    shot.seen = features(shot);
    facts[name] = { width: shot.width, height: shot.height, inked_fraction: +shot.inked.toFixed(4), colors: shot.colors, dark: shot.dark, letters: shot.letters, features: shot.seen };
    writeFileSync(`${OUT}/pictures.json`, JSON.stringify(facts, null, 1));
    return shot;
  };
  /** The same saved picture with one region painted over: margins and legend stay. */
  const without = (name, shot, x0, y0, x1, y1, color) => {
    const px = painted(shot, shot.to(x0, y1), shot.to(x1, y0), color), bytes = encode(px, shot.width, shot.height, shot.step);
    writeFileSync(`${OUT}/${name}`, bytes);
    return note(name, { ...shot, ...decode(bytes) });
  };
  const low = await save(96, "view96.png");
  check("C38.3 Save picture downloads a PNG of the view without any result", low.file.name === `${(await g.model()).name}.png` && low.file.bytes.subarray(1, 4).toString() === "PNG", low.file.name);
  check("C38.3 at 96 dpi it has one pixel per page pixel, drawing plus legend", Math.abs(low.width - (low.at.w + low.at.side)) <= 2 && Math.abs(low.height - low.at.h) <= 2, [low.width, low.height, low.at]);
  check("C38.3 the picture is not blank: colored parts, lines and text", low.inked > 0.1 && low.colors > 20 && low.dark > 500, { inked: low.inked, colors: low.colors, dark: low.dark });
  const high = await save(300, "view300.png");
  check("C38.3 at 300 dpi both sides are 3.125 times larger", Math.abs(high.width - low.width * 3.125) <= 4 && Math.abs(high.height - low.height * 3.125) <= 4 && high.inked > 0.1, [low.width, low.height, high.width, high.height, high.inked]);
  // labels first (only text goes), then the load symbols (the colored glyphs and lines go)
  await viewItem(() => g.click("wbg-show-labels"));
  const unlabeled = await save(96, "unlabeled.png");
  await viewItem(() => g.click("wbg-show-symbols"));
  const bare = await save(96, "bare.png");
  check("C38.3 hidden labels and loads are absent from the picture, as on screen", unlabeled.letters < low.letters - 40 && low.red > 500 && bare.red === 0 && bare.inked > 0.1, [low.letters, unlabeled.letters, low.red, bare.red]);
  for (const [name, shot] of [["96 dpi", low], ["300 dpi", high]]) check(`C38.3 at ${name} both parts, the five boundaries, both temperature edges with their labels and the part texts are where the model has them`, shot.seen.left.ok && shot.seen.right.ok && shot.seen.partsDiffer && shot.seen.lines.every((n) => n >= 0.9) && shot.seen.hot >= 0.8 && shot.seen.cold >= 0.8 && shot.seen.hotLabel && shot.seen.coldLabel && shot.seen.partText, shot.seen);
  check("C38.3 without labels only the condition labels are gone", !unlabeled.seen.hotLabel && !unlabeled.seen.coldLabel && unlabeled.seen.partText && unlabeled.seen.hot >= 0.8 && unlabeled.seen.cold >= 0.8 && unlabeled.seen.left.ok && unlabeled.seen.lines.every((n) => n >= 0.9), unlabeled.seen);
  check("C38.3 without conditions the temperature edges are gone too, the parts, their texts and all boundaries stay", !bare.seen.hotLabel && bare.seen.partText && bare.seen.hot === 0 && bare.seen.cold === 0 && bare.seen.left.ok && bare.seen.right.ok && bare.seen.lines.every((n) => n >= 0.9), bare.seen);
  const edgeless = without("control-no-hot-edge.png", low, -12, -2, 1.2, 42, [255, 255, 255]);
  check("C38.3 control: with the hot edge painted out the feature check fails while the area check still passes", edgeless.seen.hot === 0 && edgeless.seen.lines[0] === 0 && edgeless.seen.cold >= 0.8 && edgeless.inked > 0.1, [edgeless.seen, edgeless.inked]);
  await viewItem(() => g.click("wbg-show-labels"));
  await viewItem(() => g.click("wbg-show-symbols"));
  await g.shot("C38.3-view");

  // with results: the contour and its color scale are in the picture
  await saveRevision(g);
  await solve(g);
  await evaluate(g);
  await sleep(800);
  const contour = await save(150, "contour.png");
  check("C38.3 the contour picture holds the field colors and the color scale", contour.colors > 200 && contour.inked > 0.2 && contour.width > contour.at.w * 1.5, { colors: contour.colors, inked: contour.inked, width: contour.width, view: contour.at });
  // one-dimensional conduction without a contact: T = 400 K - 1 K/mm x, read back through the scale
  const f = contour.seen.field;
  check("C38.3 the color scale runs from the hottest to the coldest color of its map, with a text at both ends", f.scale.ends && f.scale.texts, f.scale);
  check("C38.3 the colors in both parts read T = 400 K - 1 K/mm x on that scale", typeof f.worst_K === "number" && f.worst_K <= 6 && !contour.seen.partText, f);
  const empty = without("control-no-field.png", contour, 0.5, 0.5, 99.5, 39.5, [252, 254, 255]);
  check("C38.3 control: with the field painted out its colors cannot be read while the legend stays", empty.seen.field.worst_K === null && empty.seen.field.scale.ends && empty.inked > 0.2, [empty.inked, empty.seen.field]);
  await g.shot("C38.3-contour");
}

await run(g, [["modes", modes], ["contact", contact], ["display", display], ["picture", picture]]);
