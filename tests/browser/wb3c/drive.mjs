// The 3C page journey: two parts with a contact, all by direct controls, in a real browser.
// Usage: node tests/browser/wb3c/drive.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { BASE, check, finish, serve, sleep, tab } from "./lib.mjs";

await serve();
const h = await tab();
const c = h.c;
const fail = async (e) => {
  console.log("ERROR", e.message);
  await h.shot("error");
  console.log("banner:", await h.txt("sx-banner"), "| right:", (await h.txt("#sx-right")).slice(0, 700));
  console.log("refused:", JSON.stringify(await h.refused()).slice(0, 1500));
  check(`journey: ${e.message}`, false);
  finish(h);
};
const waitText = (id, re, ms = 15000) => h.wait(`(()=>{const e=document.querySelector(${JSON.stringify(id.startsWith("#") ? id : `[data-testid="${id}"]`)}); return !!e&&${re}.test(e.innerText)})()`, ms);
const count = (dim) => h.ev(`document.querySelectorAll('[data-testid^="wb-entity-${dim}-"]').length`);
/** Entity tags of one dimension with the center of each on screen. */
const entities = (dim) => h.ev(`[...document.querySelectorAll('[data-testid^="wb-entity-${dim}-"]')].map(e=>{const b=e.getBoundingClientRect(); return {tag:+e.dataset.testid.split('-').pop(), x:b.left+b.width/2, y:b.top+b.height/2, w:b.width, h:b.height}})`);
async function pick(dim, choose) {
  await h.click("wbp-pick-target");
  const list = await entities(dim);
  await h.clickEntity(dim, choose(list).tag);
  await h.click("wbp-pick-finish");
  await sleep(150);
}
const vertical = (list) => list.filter((e) => e.h > e.w * 3).sort((a, b) => a.x - b.x);
async function add(group) { await h.click(`wbp-tree-add-${group}`); await h.waitId("wbp-create"); }
async function create() {
  const before = (await h.replies("/api/study/model/edit")).length;
  await h.click("wbp-create");
  await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/model/edit')).length>${before}`);
  const last = (await h.replies("/api/study/model/edit")).at(-1);
  if (last.status !== 200) throw new Error(`create refused: ${last.data.error}`);
  await sleep(250);
}

try {
  await c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-create", 20000);
  await h.shot("01-studies");
  await h.type("sx-new-title", "Two parts", { leave: false });
  await h.click("sx-create");
  await h.waitId("sx-start-geometry");
  await sleep(300);
  await h.shot("02-blank");
  check("a blank study offers four starts", (await Promise.all(["sx-start-geometry", "sx-start-example", "sx-start-import", "sx-start-assistant"].map((i) => h.vis(i)))).every(Boolean));
  check("the page does not scroll (blank)", await h.fits());

  // new studies start in millimeters; changing the unit and back does not make a draft
  await h.click('[data-testid^="wbp-node-model"]');
  await h.waitId("wbp-unit-length");
  check("a new study uses millimeters", (await h.ev(`document.querySelector('[data-testid="wbp-unit-length"]').selectedOptions[0].text`)) === "mm");
  await h.shot("02b-settings");
  check("opening the settings does not make a draft", /No unsaved/.test(await h.txt("sx-draft")), await h.txt("sx-draft"));
  await h.click("sx-start-geometry");
  await h.waitId("wbp-field-width");
  await h.shot("03-add-geometry");
  for (const [i, [x, name]] of [[0, "left"], [50, "right"]].entries()) {
    if (i) await add("geometry");
    for (const [f, v] of [["x", x], ["y", 0], ["width", 50], ["height", 40]]) await h.type(`wbp-field-${f}`, v);
    await h.type("wbp-field-id", name);
    await create();
  }
  await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===2`);
  check("two rectangles are drawn", (await count(2)) === 2);

  await add("materials");
  await h.choose("wbp-field-source", "Custom values");
  await h.type("wbp-field-name", "Solid");
  await h.type("wbp-field-k", 50);
  await create();

  for (const [name, side] of [["Left part", 0], ["Right part", 1]]) {
    await add("parts");
    await h.type("wbp-field-name", name);
    await pick(2, (list) => list.sort((a, b) => a.x - b.x)[side]);
    await h.choose("wbp-field-material", "Solid");
    check("thickness says it is needed to solve", (await h.ev(`document.querySelector('[data-testid="wbp-field-thickness"]').placeholder`)) === "needed to solve");
    await h.type("wbp-field-thickness", 10);
    await create();
  }
  await h.shot("04-parts");

  for (const [t, side] of [[400, 0], [300, -1]]) {
    await add("loads");
    await h.click("wbp-add-load-fixed_temperature");
    await pick(1, (list) => vertical(list).at(side));
    await h.type("wbp-field-T", t);
    await create();
  }
  await add("contacts");
  await pick(1, (list) => vertical(list)[1]);
  await h.type("wbp-field-conductance", 1000);
  await create();

  await h.click("wbp-node-mesh:settings");
  await h.waitId("wbp-field-global_size_m").catch(() => {});
  const sizeId = await h.ev(`[...document.querySelectorAll('[data-testid^="wbp-field-"]')].map(e=>e.dataset.testid).find(t=>/size/.test(t))`);
  await h.type(sizeId, 5);
  await sleep(600);
  await h.shot("05-mesh-settings");
  const banner = await h.txt("sx-banner");
  check("no error banner after building the model", !/Error/i.test(banner), banner);
  check("the draft is unsaved and reviewable", /Unsaved/.test(await h.txt("sx-draft")), await h.txt("sx-draft"));
  check("the page does not scroll (model)", await h.fits());

  // undo and redo, by button and by keys
  const loads = () => h.ev(`document.querySelectorAll('[data-testid^="wbp-node-contact:"]').length`);
  const title = await h.ev(`document.querySelector('[data-testid="wbp-undo"]').title`);
  await h.click("wbp-undo"); await sleep(500);
  await h.click("wbp-undo"); await sleep(500);
  check("undo removes the last steps", (await loads()) === 0, [title, await loads()]);
  await h.click("wbp-redo"); await sleep(500);
  await h.ev(`document.activeElement.blur()`);
  await h.key("y", 89, 2, true); await sleep(700);
  check("redo by button and Ctrl+Y restores them", (await loads()) === 1);

  await h.click("sx-preview");
  await h.waitId("sx-review-card", 20000);
  await h.waitId("sx-apply");
  await h.shot("06-review");
  check("review lists the changes and is ready", /Ready to solve/.test(await h.txt("sx-solve-ready")), await h.txt("sx-review-card"));
  check("the save button names the revision", /Approve and save Rev1/.test(await h.txt("sx-apply")), await h.txt("sx-apply"));
  await h.click("sx-apply");
  check("saved Rev1", await waitText("sx-rev", "/Saved Rev1/"), await h.txt("sx-banner"));

  await h.click("sx-stage-inspect");
  await h.click("sx-generate-mesh");
  check("inspection mesh statistics", await h.waitId("sx-mesh-stats", 30000), await h.txt("sx-inspect"));
  await sleep(500);
  await h.click("sx-worst-min_angle_deg");
  await sleep(400);
  await h.shot("07-inspect");
  check("the mesh is labeled as an inspection mesh", /Inspection mesh/.test(await h.txt("sx-view-label")), await h.txt("sx-view-label"));
  check("the page does not scroll (inspect)", await h.fits());

  await h.click("sx-stage-solve");
  await h.waitId("sx-run", 20000);
  await h.shot("08-plan");
  await h.click("sx-run");
  check("solved", await waitText("sx-state", "/Rev1 solved/", 60000), await h.txt("sx-solve"));
  await h.shot("09-solved");

  await h.click("sx-stage-evaluate");
  await h.wait(`/13\\.33/.test(document.getElementById('sx-ws').innerText)`, 20000);
  await sleep(800);
  await h.shot("10-evaluate");
  const all = () => h.ev(`document.getElementById('sx-evaluate').innerText+'\\n'+document.getElementById('sx-lower').innerText`);
  const sections = await h.ev(`[...document.querySelectorAll('[data-testid^="wbe-section-"]')].map(e=>e.dataset.testid)`);
  let seen = await all();
  for (const s of sections) { await h.click(s); await sleep(600); seen += `\n${await all()}`; await h.shot(`11-${s.slice(12)}`); }
  check("13.3333 W flows through the contact", /13\.3333/.test(seen), seen.slice(0, 600));
  check("interface temperatures 366.667 and 333.333 K", /366\.6(67)?/.test(seen) && /333\.3(33)?/.test(seen), sections);
  check("the page does not scroll (evaluate)", await h.fits());

  // an unsaved draft survives a reload, and is offered again after closing
  await h.click("sx-stage-define");
  await h.click("wbp-node-contact:Contact 1").catch(async () => h.click('[data-testid^="wbp-node-contact:"]'));
  await h.waitId("wbp-field-conductance");
  await h.type("wbp-field-conductance", 2000);
  await h.wait(`/Unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent)`);
  await c.send("Page.reload");
  check("a reload keeps the draft", await h.wait(`/Unsaved/.test(document.querySelector('[data-testid="sx-draft"]')?.textContent||'')`, 20000), await h.txt("sx-banner"));
  await sleep(500);
  await h.click("sx-close");
  await h.waitId("sx-choice-leave");
  await h.shot("12-leave");
  await h.click("sx-choice-leave");
  await h.waitId("sx-create");
  const key = await h.ev(`document.querySelector('[data-testid^="sx-open-"]').dataset.testid`);
  await h.click(key);
  check("the stored draft is offered", await h.waitId("sx-recover-continue"), await h.txt("sx-banner"));
  await h.shot("13-recovery");
  await h.click("sx-recover-continue");
  check("continuing restores the unsaved draft", await h.wait(`/Unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent) && !document.querySelector('[data-testid="sx-recover-continue"]')`), await h.txt("sx-banner"));
  await h.shot("14-recovered");
} catch (e) {
  await fail(e);
}
finish(h);
