// The electronics cooling study by the page's own controls: every value is typed, every target is
// picked on the drawing or in a list. Nothing is seeded.
import { sleep } from "./../wb3c/lib.mjs";
import { physics, q } from "./../wb3c/help_physics.mjs";

export const PARTS = [
  { name: "Metal base", id: "base", x: 0, y: 0, w: 80, h: 6, k: 180 },
  { name: "Ceramic substrate", id: "ceramic", x: 0, y: 6, w: 80, h: 1, k: 25 },
  { name: "Component A", id: "comp_a", x: 14, y: 7, w: 12, h: 2, k: 100, watts: 18 },
  { name: "Component B", id: "comp_b", x: 54, y: 7, w: 12, h: 2, k: 100, watts: 9 },
];
export const LIMIT_C = 85;
/** The model card as an operator types it: no reference output and no remedy. */
export const CARD = "Model card: steady planar conduction, 20 mm depth, origin lower left. Metal base X 0-80, Y 0-6 mm, k 180 W/(m·K). Ceramic substrate X 0-80, Y 6-7 mm, k 25. Component A X 14-26, Y 7-9 mm, k 100, 18 W total. Component B X 54-66, Y 7-9 mm, k 100, 9 W total. Components are perfectly bonded to the ceramic. Contact between ceramic and base over the full 80 mm. Convection only on the underside of the base, fluid 25 °C. Everything else insulated.";

export function electronics(h) {
  const p = physics(h);
  const e = { ...p };
  /** Tags of the drawn curves whose every point satisfies ``test`` (mm). */
  e.curves = async (test) => (await p.model()).drawing.curves.filter((c) => c.points.every(([x, y]) => test(x * 1000, y * 1000))).map((c) => c.tag);
  e.surfaceAt = async (x, y) => {
    const tag = await h.ev(`(()=>{const svg=[...document.querySelectorAll('[data-testid^="wb-entity-2-"]')]; return svg.map(s=>+s.dataset.testid.split('-').pop())})()`);
    const all = (await p.model()).drawing.surfaces || [];
    const inside = (s) => { const pts = (s.loops?.[0] || s.outline || s.points || []).map(([a, b]) => [a * 1000, b * 1000]); const X = pts.map((v) => v[0]), Y = pts.map((v) => v[1]); return pts.length && x > Math.min(...X) && x < Math.max(...X) && y > Math.min(...Y) && y < Math.max(...Y); };
    return all.find(inside)?.tag ?? tag[0];
  };
  e.add = async (group) => {
    if (!(await h.vis(`wbp-tree-add-${group}`))) await h.click("sx-stage-define");
    await h.click(`wbp-tree-add-${group}`);
    await h.waitId("wbp-create");
    await sleep(150);
  };
  e.created = async (what) => {
    const r = await p.create();
    if (r.status !== 200) throw new Error(`${what} refused: ${r.data.error}`);
    return r.data.results?.at(-1)?.address;
  };
  e.pick = async (dim, tags) => {
    await h.click("wbp-pick-target");
    for (const tag of tags) await h.clickEntity(dim, tag);
    await h.click("wbp-pick-finish");
    await sleep(200);
  };
  e.unit = async (field, text) => { if (await h.vis(`wbp-unit-${field}`)) await h.choose(`wbp-unit-${field}`, text); };
  /** Tools, Display units: temperatures in °C. Stored values stay in SI. */
  e.celsius = async () => {
    await h.click("sx-menu");
    await h.click("sx-tool-units");
    await h.waitId("wbt-unit.temperature");
    await h.choose("wbt-unit.temperature", "°C");
    await sleep(300);
    await h.click("wbt-apply");
    await h.wait(`!document.querySelector('[data-testid="wbt-apply"]')`, 8000);
    await sleep(400);
  };
  e.byName = (kind, label) => p.addressOf(kind, label);
  /** Set one field of a saved object by selecting it in the tree. */
  e.edit = async (kind, label, field, value) => {
    await h.click("sx-stage-define");
    if (await h.vis("sx-tab-props")) await h.click("sx-tab-props");
    await p.node(await p.addressOf(kind, label));
    const r = await p.set(`wbp-field-${field}`, value);
    if (r?.status !== 200) throw new Error(`${label} ${field}: ${r?.data?.error || await h.txt(`wbp-error-${field}`)}`);
    return r.data;
  };
  e.geometry = async () => {
    for (const [i, part] of PARTS.entries()) {
      if (i || !(await h.vis("sx-start-geometry"))) await e.add("geometry"); else { await h.click("sx-start-geometry"); await h.waitId("wbp-field-width"); }
      for (const [f, v] of [["x", part.x], ["y", part.y], ["width", part.w], ["height", part.h]]) await h.type(`wbp-field-${f}`, v);
      await h.type("wbp-field-id", part.id);
      await e.created(part.name);
    }
    await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===4`);
  };
  e.materials = async () => {
    for (const part of PARTS) {
      await e.add("materials");
      await h.choose("wbp-field-source", "Custom values");
      await h.type("wbp-field-name", `${part.name} material`);
      await h.type("wbp-field-k", part.k);
      await e.created(`${part.name} material`);
    }
  };
  e.parts = async () => {
    for (const part of PARTS) {
      await e.add("parts");
      await h.type("wbp-field-name", part.name);
      await e.pick(2, [await e.surfaceAt(part.x + part.w / 2, part.y + part.h / 2)]);
      await h.choose("wbp-field-material", `${part.name} material`);
      await h.type("wbp-field-thickness", 20);
      await e.created(part.name);
    }
  };
  e.powers = async () => {
    for (const part of PARTS.filter((x) => x.watts)) {
      await e.add("loads");
      await h.click("wbp-add-load-heat_power");
      await h.type("wbp-field-name", `Power ${part.name.slice(-1)}`);
      await e.pick(2, [await e.surfaceAt(part.x + part.w / 2, part.y + part.h / 2)]);
      await h.type("wbp-field-P", part.watts);
      await e.created(`power of ${part.name}`);
    }
  };
  e.cooling = async (coefficient) => {
    await e.add("loads");
    await h.click("wbp-add-load-convection");
    await h.type("wbp-field-name", "Coolant");
    await e.pick(1, await e.curves((_x, y) => Math.abs(y) < 1e-6));
    await h.type("wbp-field-h", coefficient);
    await e.unit("T_inf", "°C");
    await h.type("wbp-field-T_inf", 25);
    await e.created("Coolant");
  };
  e.contact = async (conductance) => {
    await e.add("contacts");
    await h.type("wbp-field-name", "Ceramic/base contact");
    await e.pick(1, await e.curves((_x, y) => Math.abs(y - 6) < 1e-6));
    await h.type("wbp-field-conductance", conductance);
    await e.created("contact");
  };
  /** One mesh policy: the global size, and a smaller size inside the ceramic and both components. */
  e.mesh = async (global, local) => {
    await h.click("sx-stage-define");
    if (await h.vis("sx-tab-props")) await h.click("sx-tab-props");
    await p.node("mesh:settings");
    await p.set("wbp-field-global_size", global);
    if (await h.vis("wbp-rule-edit-0")) {
      await h.click("wbp-rule-edit-0");
      await h.waitId("wbp-field-size");
      await p.set("wbp-field-size", local);
      return;
    }
    await h.click("wbp-add-meshrule");
    await h.waitId("wbp-field-rule");
    await h.ev(`document.querySelector('[data-testid="wbp-field-rule"]').scrollIntoView()`);
    const kind = await h.ev(`[...document.querySelector('[data-testid="wbp-field-rule"]').options].map(o=>o.text).find(t=>/part/i.test(t))`);
    await h.choose("wbp-field-rule", kind);
    const tags = [];
    for (const part of PARTS.slice(1)) tags.push(await e.surfaceAt(part.x + part.w / 2, part.y + part.h / 2));
    await e.pick(2, tags);
    await e.unit("size", "mm");
    await h.type("wbp-field-size", local);
    await e.created("mesh rule");
  };
  e.save = async (rev) => {
    await h.click("sx-preview");
    if (!(await h.waitId("sx-apply", 30000))) throw new Error(`cannot be approved: ${await h.txt("#sx-right")}`);
    const review = await h.txt("#sx-right");
    await h.click("sx-apply");
    if (!(await h.wait(`/Saved Rev${rev}\\b/.test(document.querySelector('[data-testid="sx-rev"]')?.innerText||'')`, 30000))) throw new Error(`Rev${rev} not saved: ${await h.txt("sx-banner")}`);
    return review;
  };
  e.run = async (rev) => {
    await h.click("sx-stage-solve");
    if (!(await h.waitId("sx-run", 30000))) throw new Error(`cannot run: ${await h.txt("sx-solve")}`);
    await h.click("sx-run");
    if (!(await h.wait(`/Rev${rev} solved/.test(document.querySelector('[data-testid="sx-state"]')?.innerText||'')`, 120000))) throw new Error(`Rev${rev} not solved: ${await h.txt("#sx-right")}`);
    return (await h.replies("/api/study/run/submit")).at(-1).data.run_id;
  };
  e.read = async (route, body) => { const r = await p.post(route, body); if (r.status !== 200) throw new Error(`${route}: ${r.data.error}`); return r.data.result ?? r.data; };
  return e;
}
export { q };
/** The question of the exercise, word for word. */
export const OPENING = "Two heat-generating components share a ceramic substrate on a cooled base. Determine whether either exceeds its 85 °C limit when thermal contact deteriorates. Ask for the missing inputs, check the thermal model and recommend a remedy. Show me how you would verify the improvement. I will approve changes and start each solution.";
