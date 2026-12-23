// Ledger row C13 (named selections).
// Usage: node tests/browser/wb3c/ledger_geometry_4.mjs REPO OUT W H HTTP_PORT CDP_PORT [sections]
import { check, point, run, sleep, start } from "./help_geometry.mjs";
import { LOADS, panel, seeded } from "./help_geometry_2.mjs";

const g = await start();
const p = panel(g);
const J = JSON.stringify;
const tags = async (name) => [...((await g.model()).drawing.entities[`selection:${name}`]?.tags || [])].sort((a, b) => a - b).join();
const loadTags = async (name) => {
  const m = await g.model();
  const node = m.tree.groups.find((x) => x.key === "loads").children.find((c) => c.label === name);
  return [...(m.drawing.entities[node.address]?.tags || [])].sort((a, b) => a - b).join();
};
const exists = async (name) => !!(await g.model()).drawing.entities[`selection:${name}`];
/** The testid of the set-choosing field of the object shown in Properties. */
const setField = () => g.ev(`document.querySelector('#sx-right [data-do="pick"]')?.parentElement.querySelector('select')?.dataset.testid`);
const setValue = () => g.ev(`document.querySelector('#sx-right [data-do="pick"]')?.parentElement.querySelector('select')?.value`);
const startFieldPick = async () => {
  const id = (await setField()).slice("wbp-field-".length);
  await g.click(`wbp-pick-${id}`);
  await g.wait(`!document.querySelector('[data-testid="wb-pickbar"]').hidden`, 8000);
};
const count = async () => Number(/^(\d+)/.exec(await g.txt("wbp-member-count"))?.[1] ?? NaN);
const rename = async (kind, name, to) => {
  const id = await g.ev(`[...document.querySelectorAll('[data-testid^="wbp-node-${kind}:"]')].find(e=>e.querySelector('.wbp-name')?.textContent===${J(name)}).dataset.testid.slice(9)`);
  await g.click(`wbp-menu-${id}`);
  await g.click("wbp-act-rename");
  await g.ev(`(()=>{const e=document.querySelector('[data-testid="wbp-rename-input"]'); e.value=${J(to)}; e.dispatchEvent(new Event('input',{bubbles:true}))})()`);
  await g.edited(() => g.enter());
};
const menu = async (kind, name) => {
  const id = await g.ev(`[...document.querySelectorAll('[data-testid^="wbp-node-${kind}:"]')].find(e=>e.querySelector('.wbp-name')?.textContent===${J(name)}).dataset.testid.slice(9)`);
  await g.click(`wbp-menu-${id}`);
};
const pickAt = async (...points) => {
  const map = await g.mapping();
  for (const [x, y] of points) await g.clickWorld(map, x, y);
};
/** Add a selection by the form: pick in the drawing, name it. */
async function newSet(name, dimLabel, ...points) {
  await g.add("selections");
  await g.type("wbp-field-name", name);
  await g.choose("wbp-field-dim", dimLabel);
  await g.click("wbp-pick-target");
  await pickAt(...points);
  await g.enter();
  await sleep(250);
  await g.create();
}

/** Press Undo or Redo and wait for the server's answer. */
async function history(name) {
  const route = `/api/study/model/${name}`;
  const before = (await g.replies(route)).length;
  await g.click(`wbp-${name}`);
  if (!(await g.wait(`window.__got.filter(g=>g[0].endsWith('${route}')).length>${before}`, 10000))) throw new Error(`no ${name} was sent`);
  await sleep(300);
}

async function make() {
  await seeded(g, "Sets", [point("probe", 20, 20)]);
  // C13.1 a boundary set made while a load is being defined
  await g.add("loads");
  await g.click("wbp-add-load-fixed_temperature");
  await g.click("wbp-pick-target");
  await pickAt([75, 0]);
  await g.type("wb-set-name", "Bottom", { leave: false });
  await g.edited(() => g.click("wb-set-create"));
  await sleep(500);
  const chosen = await g.ev(`document.querySelector('[data-testid="wbp-field-target"]').value`);
  await g.type("wbp-field-name", "Foot");
  await g.type("wbp-field-T", 350);
  await g.create();
  check("C13.1 a set named while defining a load is stored and used by it", chosen === "Bottom" && (await exists("Bottom")) && (await loadTags("Foot")) === (await tags("Bottom")) && (await tags("Bottom")).length > 0, [chosen, await tags("Bottom")]);
  await g.shot("C13.1-set-from-load");
  await newSet("Corners", "Points", [0, 0], [100, 40]);
  await newSet("Both", "Parts (surfaces)", [25, 20], [75, 20]);
  const m = await g.model();
  const dims = ["Corners", "Bottom", "Both"].map((n) => [m.drawing.entities[`selection:${n}`]?.dim, m.drawing.entities[`selection:${n}`]?.tags.length]);
  check("C13 point, boundary and part sets are created with their counts", J(dims) === J([[0, 2], [1, 1], [2, 2]]), dims);

  // C13 split an edge that a set holds, then repair the target
  await newSet("Top", "Boundaries", [75, 40]);
  const before = await tags("Top");
  await g.add("geometry", "Rectangle");
  for (const [n, v] of [["x", 60], ["y", 40], ["width", 20], ["height", 10]]) await g.type(`wbp-field-${n}`, v);
  await g.type("wbp-field-id", "lug");
  await g.create();
  await g.click("wbg-validate");
  const problem = await g.ev(`[...document.querySelectorAll('li.wbg-error span, li.wbg-warning span')].map(e=>e.innerText)`);
  const after = await tags("Top");
  console.log("after split:", J({ before, after, problem }));
  await p.open("selection", "Top");
  await g.click("wbp-members-replace");
  await g.wait(`!document.querySelector('[data-testid="wb-pickbar"]').hidden`, 8000);
  if (await g.vis("wb-pick-clear")) await g.click("wb-pick-clear");
  await pickAt([90, 40]);
  await g.edited(() => g.enter());
  await sleep(300);
  const fixed = await tags("Top");
  const length = (await g.model()).drawing.curves.filter((c) => fixed.split(",").includes(String(c.tag))).map((c) => Math.round(c.length_m * 1000));
  check("C13 after an edge is split the set is repaired by picking the wanted piece", length.join() === "20" && !(await g.ev(`[...document.querySelectorAll('li.wbg-error span')].some(e=>/Top/.test(e.innerText))`)), [before, after, fixed, length, problem]);
}

async function fields() {
  await seeded(g, "Targets", [...LOADS, { op: "set_mesh_rule", rule: "curve_sizes", target: "West", size: { value: 2, unit: "mm" } }]);
  const west = await tags("West"), east = await tags("East");
  // C13.2 another set is pending until Update
  await p.open("load", "Hot");
  const field = await setField();
  const sent = (await g.edits()).length;
  await g.choose(field, "Joint");
  await sleep(200);
  check("C13.2 choosing another set is pending: nothing is sent", (await g.vis("wbg-pending")) && (await g.edits()).length === sent && (await loadTags("Hot")) === west, await g.txt("wbg-pending"));
  await g.click("wbg-revert");
  await sleep(200);
  check("C13.2 Revert restores the field", (await setValue()) === "West" && !(await g.vis("wbg-pending")), await setValue());
  await g.choose(field, "Joint");
  await g.edited(() => g.click("wbg-update"));
  await sleep(300);
  check("C13.2 Update applies the other set", (await loadTags("Hot")) === (await tags("Joint")) && (await setValue()) === "Joint", [await loadTags("Hot"), await tags("Joint")]);
  await history("undo");
  await sleep(300);

  // C13.3 re-picking a shared set: change it, or save a new one for this field
  await p.open("load", "Hot");
  await startFieldPick();
  if (await g.vis("wb-pick-clear")) await g.click("wb-pick-clear");
  await pickAt([25, 0]);
  await g.enter();
  await sleep(300);
  const asked = await g.txt("wbg-choice");
  check("C13.3 a re-pick of a shared set asks first and names the users", /West/.test(asked) && /Hot/.test(asked) && (await tags("West")) === west, asked);
  await g.shot("C13.3-choice");
  await g.edited(() => g.click("wbg-change-set"));
  await sleep(400);
  const changed = await tags("West");
  check("C13.3 Change the set moves every user of it", changed !== west && (await loadTags("Hot")) === changed, [west, changed, await loadTags("Hot")]);
  await history("undo");
  await sleep(300);
  await p.open("load", "Hot");
  await startFieldPick();
  if (await g.vis("wb-pick-clear")) await g.click("wb-pick-clear");
  await pickAt([25, 40]);
  await g.enter();
  await sleep(300);
  await g.edited(() => g.click("wbg-new-set"));
  await sleep(400);
  const own = await setValue();
  check("C13.3 Save as new gives this field its own set and leaves the shared one", own !== "West" && (await tags("West")) === west && (await loadTags("Hot")) === (await tags(own)) && (await tags(own)) !== west, [own, await tags("West"), await loadTags("Hot")]);
  await history("undo");
  await sleep(300);

  // C13.4 members
  await p.open("selection", "West");
  const n0 = await count();
  await g.click("wbp-members-add");
  await g.wait(`!document.querySelector('[data-testid="wb-pickbar"]').hidden`, 8000);
  await pickAt([25, 0]);
  await g.edited(() => g.enter());
  await sleep(300);
  const n1 = await count();
  const about = await g.txt("wbg-members-about");
  check("C13.4 Add puts one more curve in the set and shows kind, count and parts", n0 === 1 && n1 === 2 && /Boundaries/.test(about) && /Left/.test(about), [n0, n1, about]);
  check("C13.4 the members are highlighted", (await g.ev(`document.querySelectorAll('[data-testid^="wb-entity-1-"].sel').length`)) === 2);
  await history("undo");
  await sleep(300);
  check("C13.4 the addition is one undo step", (await tags("West")) === west, await tags("West"));
  await history("redo");
  await sleep(300);
  await p.open("selection", "West");
  await g.click("wbp-members-remove");
  await g.wait(`!document.querySelector('[data-testid="wb-pickbar"]').hidden`, 8000);
  await pickAt([25, 0]);
  await g.edited(() => g.enter());
  await sleep(300);
  check("C13.4 Remove takes it out again", (await count()) === 1 && (await tags("West")) === west, [await count(), await tags("West")]);
  await p.open("selection", "all");
  check("C13.4 the set all is read-only", /cannot be edited/.test(await g.txt("#sx-right")) && !(await g.vis("wbp-members-add")), await g.txt("#sx-right"));

  // C13.5 consumers
  await p.open("selection", "West");
  const users = await g.ev(`[...document.querySelectorAll('[data-testid^="wbp-consumer-"]')].map(e=>e.textContent)`);
  check("C13.5 every user of the set is a button: the load and the size control", users.some((u) => /Hot/.test(u)) && users.length >= 2, users);
  const at = users.findIndex((u) => /Hot/.test(u));
  await g.click(`wbp-consumer-${at}`);
  await sleep(400);
  check("C13.5 the button selects the load", (await g.txt("wbp-title")) === "Hot", await g.txt("wbp-title"));

  // C13.6 rename
  await rename("selection", "West", "Wall");
  await p.open("load", "Hot");
  const value = await setValue();
  await p.open("selection", "Wall");
  const still = await g.ev(`[...document.querySelectorAll('[data-testid^="wbp-consumer-"]')].map(e=>e.textContent)`);
  const meshText = await g.ev(`[...document.querySelectorAll('[data-testid^="wbp-node-meshrule"], [data-testid="wbp-node-group:meshrules"], [data-testid="wbp-node-meshrules"]')].map(e=>e.textContent).join(' ')`);
  check("C13.6 renaming updates the load and the size control", value === "Wall" && still.length === users.length && /Wall/.test(meshText) && !/West/.test(meshText), [value, still, meshText]);
  await rename("selection", "Wall", "all").catch(() => null);
  check("C13.6 the reserved name all is refused", await exists("Wall"), await g.txt("sx-banner"));
  await g.esc();
  await rename("selection", "Wall", "East").catch(() => null);
  check("C13.6 a name already used is refused", (await exists("Wall")) && (await exists("East")) && (await tags("East")) === east);
  await g.esc();

  // C13.7 delete
  await menu("selection", "East");
  const why = await g.ev(`(()=>{const b=document.querySelector('[data-testid="wbp-act-remove"]'); return b?{off:b.disabled,text:b.nextElementSibling?.textContent||""}:null})()`);
  check("C13.7 a used set cannot be deleted and the reason names the user", why?.off && /Cold/.test(why.text), why);
  await g.esc();
  await menu("selection", "Joint");
  await g.edited(() => g.click("wbp-act-remove"));
  await sleep(400);
  if (await g.vis("sx-confirm-actions")) await g.click("sx-confirm-actions button:last-child");
  await g.waitModel((m) => !m.drawing.entities["selection:Joint"]);
  check("C13.7 an unused set is deleted", !(await exists("Joint")), Object.keys((await g.model()).drawing.entities));
}

async function steps() {
  await seeded(g, "Walls", [{ op: "add_stream", name: "Duct", fields: { walls: ["West"] } }]);
  // C13.8 Page Up and Down
  await p.open("selection", "East");
  const names = await g.ev(`[...document.querySelectorAll('[data-testid^="wbp-node-selection:"] .wbp-name')].map(e=>e.textContent)`);
  const shown = async () => [await g.txt("wbp-title"), await g.ev(`[...document.querySelectorAll('.wb-svg [data-testid^="wb-entity-"].sel')].map(e=>e.dataset.testid).join()`)];
  const seen = [await shown()];
  for (let i = 0; i < 2; i += 1) { await g.key("PageDown", 34); await sleep(350); seen.push(await shown()); }
  await g.key("PageUp", 33);
  await sleep(350);
  seen.push(await shown());
  const at = names.indexOf("East");
  check("C13.8 Page Down steps through the sets and Page Up back, each highlighted", seen.map((s) => s[0]).join() === [names[at], names[at + 1], names[at + 2], names[at + 1]].join() && seen.every((s) => s[1]) && new Set(seen.slice(0, 3).map((s) => s[1])).size === 3, [names, seen]);

  // C13.9 list field: stream walls
  await p.open("stream", "Duct");
  const walls = () => g.ev(`[...document.querySelectorAll('[data-testid^="wbp-delitem-walls-"]')].map(e=>e.parentElement.firstChild.textContent.trim()).join()`);
  const first = await walls();
  await g.edited(() => g.choose("wbp-field-walls", "East"));
  await sleep(400);
  await g.edited(() => g.choose("wbp-field-walls", "Joint"));
  await sleep(400);
  const three = await walls();
  check("C13.9 two walls are added to the list", first === "West" && three === "West,East,Joint", [first, three]);
  await g.shot("C13.9-walls");
  await g.edited(() => g.click("wbp-delitem-walls-1"));
  await sleep(400);
  check("C13.9 one wall is removed", (await walls()) === "West,Joint", await walls());
  await g.click("wbp-edititem-walls-0");
  await sleep(400);
  check("C13.9 an entry can be opened for editing", (await g.txt("wbp-title")) === "West" && (await g.vis("wbp-members-replace")), await g.txt("wbp-title"));
}

await run(g, [["make", make], ["fields", fields], ["steps", steps]]);
