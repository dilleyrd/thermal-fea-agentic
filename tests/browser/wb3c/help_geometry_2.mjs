// Shared by the second and third geometry drivers: a two-part plate and tree helpers.
import { rect } from "./help_geometry.mjs";

const Q = (value, unit) => ({ value, unit });
export const areas = (m) => m.drawing.surfaces.map((s) => s.area_m2 * 1e6).sort((a, b) => a - b);
/** Two 50 x 40 mm plates side by side. */
export const TWO = [rect("left", 0, 0, 50, 40), rect("right", 50, 0, 50, 40)];
export const EDGES = [["West", 0], ["Joint", 50], ["East", 100]].map(([name, x]) => ({ op: "add_selection", name, target: { dim: 1, x: [x, x], unit: "mm" } }));
export const PARTS = [{ op: "add_material", name: "Solid", fields: { k: Q(50, "W/(m K)") } },
  { op: "add_part", name: "Left", target: { geometry: ["left"] }, material: "Solid", thickness: Q(10, "mm") },
  { op: "add_part", name: "Right", target: { geometry: ["right"] }, material: "Solid", thickness: Q(10, "mm") }];
export const seeded = (g, title, more = []) => g.study(title, [...TWO, ...EDGES, ...PARTS, ...more]);

export function panel(g) {
  return {
    /** Click the tree row of a named object, or of a settings row when ``name`` is null. */
    async open(kind, name) {
      const id = name === null ? `${kind}:settings` : await g.ev(`(()=>{const li=[...document.querySelectorAll('[data-testid^="wbp-node-${kind}:"]')].find(e=>e.querySelector('.wbp-name')?.textContent===${JSON.stringify(name)}||e.dataset.testid==='wbp-node-${kind}:${name}'); return li?li.dataset.testid.slice(9):null})()`);
      if (!id) throw new Error(`no ${kind} ${name} in the tree`);
      await g.node(id);
    },
  };
}

/** A fixed temperature on each outer edge. */
export const LOADS = [{ op: "add_load", kind: "fixed_temperature", name: "Hot", target: "West", fields: { T: Q(400, "K") } },
  { op: "add_load", kind: "fixed_temperature", name: "Cold", target: "East", fields: { T: Q(300, "K") } }];
