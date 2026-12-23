/**
 * The visual vocabulary of the Workbench (3D): one entry per engineering type, used by the
 * Explorer, the drawing, its legend and the review. ``icon`` names a symbol of the page's SVG
 * sprite, ``word`` is what the type is called, ``mark`` is how the drawing shows it on its target
 * and ``tone`` is the color of that mark.
 *
 * Types come from the server (``node.type``, ``symbol.kind``); no name is ever parsed. The marks
 * take screen points [px] and return SVG text. Importing this module touches no DOM.
 */

const geometry = (icon, word) => ({ icon, word, mark: null });
const condition = (icon, word, mark, tone) => ({ icon, word, mark, tone });

export const TYPES = {
  rectangle: geometry("box", "Rectangle"), circle: geometry("circle", "Circle"), polygon: geometry("polygon", "Polygon"),
  point: geometry("point", "Point"), line: geometry("curve", "Line"), arc: geometry("curve", "Arc"), spline: geometry("curve", "Spline"),
  surface_from_curves: geometry("polygon", "Surface from curves"), boolean: geometry("boolean", "Combined shapes"),
  transform: geometry("move", "Moved shapes"), import_file: geometry("import", "Imported geometry"), delete: geometry("trash", "Deleted shapes"),
  geometry: geometry("box", "Geometry feature"),
  selection_0: { icon: "target", word: "Point selection" }, selection_1: { icon: "edge", word: "Boundary selection" },
  selection_2: { icon: "area", word: "Surface selection" },
  part: { icon: "part", word: "Part" }, material: { icon: "layers", word: "Material" },
  fixed_temperature: condition("therm", "Fixed temperature", "level", "#3f5566"),
  adiabatic: condition("ins", "Insulated", "hatch", "#526a7d"),
  symmetry: condition("sym", "Symmetry", "mirror", "#526a7d"),
  heat_flux: condition("flux", "Heat flux (per area)", "arrows", "#a35a00"),
  heat_flow: condition("power", "Heat rate (total)", "total", "#a35a00"),
  convection: condition("conv", "Convection", "air", "#1762a0"),
  correlation_convection: condition("conv", "Convection (correlation)", "air", "#1762a0"),
  radiation_ambient: condition("heat", "Radiation", "waves", "#7a4b9c"),
  heat_generation: condition("gen", "Heat generation (per volume)", "volume", "#8a2414"),
  heat_power: condition("gen", "Heat generation (total)", "volume", "#8a2414"),
  contact: condition("contact", "Contact", "pairs", "#006f70"),
  stream: condition("stream", "Stream", "path", "#2b6f86"),
  loadgroup: { icon: "folder", word: "Load group" },
  node: { icon: "node", word: "Network node" }, branch: { icon: "branch", word: "Network branch" },
  mesh: { icon: "mesh", word: "Mesh" }, meshrule: { icon: "meshrule", word: "Mesh rule" }, refinement: { icon: "meshrule", word: "Mesh refinement" },
  analysis: { icon: "settings", word: "Analysis settings" }, initial: { icon: "initial", word: "Initial state" }, model: { icon: "ruler", word: "Model and units" },
  plot: { icon: "evaluate", word: "Named plot" }, run: { icon: "hist", word: "Historical run" },
};

/** Icons of the group headers of the Explorer. */
export const GROUPS = { geometry: "box", selections: "area", parts: "part", materials: "layers", loads: "therm", contacts: "contact", flow: "stream", streams: "stream", nodes: "node", branches: "branch", mesh: "mesh", meshrules: "meshrule", analysis: "settings", solution: "hist", results: "evaluate" };

/** States that need more than color: [icon, word]. "ok" has no mark. */
export const STATES = { warning: ["warning", "Warning"], error: ["error", "Error"], unresolved: ["incomplete", "Incomplete"], suppressed: ["suppressed", "Suppressed"] };

export const typeInfo = (type) => TYPES[type] || { icon: "box", word: String(type || "Object").replace(/_/g, " "), mark: null, tone: "#193044" };

/** One icon of the sprite. */
export const icon = (name, className = "wbp-ico") => `<svg class="${className}" viewBox="0 0 24 24" aria-hidden="true" data-icon="${name}"><use href="#tfea-${name}"/></svg>`;

/* ------------------------------------------------------------------ relative temperature */

export const WARM = "#b8401f", COOL = "#1c63a6", NEUTRAL = "#3f5566";

/**
 * Colors of prescribed temperatures by their place between the lowest and the highest active one:
 * equal values look alike, a single value is neutral. It states nothing about the heat direction.
 * ``symbols``: [{object, kind, level, active}]; returns object address to color.
 */
export function levelTones(symbols) {
  const fixed = (symbols || []).filter((s) => s.kind === "fixed_temperature");
  const levels = fixed.filter((s) => s.active !== false && Number.isFinite(s.level)).map((s) => s.level);
  const lo = Math.min(...levels), hi = Math.max(...levels), out = {};
  for (const s of fixed) {
    const t = Number.isFinite(s.level) && hi - lo > 1e-9 * Math.max(1, Math.abs(hi)) ? (s.level - lo) / (hi - lo) : null;
    out[s.object] = t === null || s.active === false ? NEUTRAL : t > 2 / 3 ? WARM : t < 1 / 3 ? COOL : NEUTRAL;
  }
  return out;
}

/* ------------------------------------------------------------------ marks along an edge */

const n1 = (v) => (Math.round(v * 10) / 10).toString();
const P = (x, y) => `${n1(x)} ${n1(y)}`;

/**
 * Evenly spaced stations on a screen polyline: [{x, y, tx, ty}] with the unit tangent. There is
 * always at least one (the middle), never more than ``most``.
 */
export function stations(points, spacing, most = 80) {
  const lengths = points.slice(1).map((p, i) => Math.hypot(p[0] - points[i][0], p[1] - points[i][1]));
  const total = lengths.reduce((a, b) => a + b, 0);
  if (!(total > 0)) return [];
  const count = Math.min(most, Math.max(1, Math.floor(total / spacing))), step = total / count, out = [];
  let i = 0, before = 0;
  for (let k = 0; k < count; k += 1) {
    const s = (k + 0.5) * step;
    while (i < lengths.length - 1 && before + lengths[i] < s) { before += lengths[i]; i += 1; }
    const f = lengths[i] ? (s - before) / lengths[i] : 0, [ax, ay] = points[i], [bx, by] = points[i + 1];
    out.push({ x: ax + f * (bx - ax), y: ay + f * (by - ay), tx: (bx - ax) / (lengths[i] || 1), ty: (by - ay) / (lengths[i] || 1) });
  }
  return out;
}

/** Height [px] a mark needs outside its edge; coincident conditions are stacked by it. */
export const LANE = { level: 5, hatch: 9, mirror: 10, arrows: 24, total: 30, air: 18, waves: 22, pairs: 7, path: 9 };

const arrow = (x0, y0, x1, y1, h = 5) => {
  const d = Math.hypot(x1 - x0, y1 - y0) || 1, ux = (x1 - x0) / d, uy = (y1 - y0) / d;
  return `M${P(x0, y0)}L${P(x1, y1)}M${P(x1 - h * (ux + 0.6 * uy), y1 - h * (uy - 0.6 * ux))}L${P(x1, y1)}L${P(x1 - h * (ux - 0.6 * uy), y1 - h * (uy + 0.6 * ux))}`;
};

/**
 * The marks of one condition on one boundary: SVG paths. ``points`` [px], ``out`` 1 or −1 is the
 * side of the tangent's left normal that faces away from the part, ``sign`` 1 into the part, −1 out
 * of it, null when it is not fixed, ``base`` the offset [px] of this mark's lane from the edge.
 */
export function edgeMarks(mark, points, { out = 1, sign = null, base = 0, tone = "#193044" } = {}) {
  const line = (d, extra = "") => (d ? `<path class="wb-mk" d="${d}" stroke="${tone}"${extra}/>` : "");
  // the left normal of a tangent on the screen, where y points down
  const at = (s, h) => [s.x + out * s.ty * (base + h), s.y - out * s.tx * (base + h)];
  const each = (spacing, fn, most) => stations(points, spacing, most).map(fn).join("");
  const edge = (h) => { // the boundary itself, moved outward
    const ends = points.map((p, i) => {
      const a = points[Math.max(0, i - 1)], b = points[Math.min(points.length - 1, i + 1)], d = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
      return [p[0] + out * ((b[1] - a[1]) / d) * (base + h), p[1] - out * ((b[0] - a[0]) / d) * (base + h)];
    });
    return `M${ends.map((p) => P(...p)).join("L")}`;
  };
  if (mark === "level") return line(edge(0), ' style="stroke-width:6"');
  if (mark === "hatch") {
    return line(edge(1)) + line(each(9, (s) => { const [x, y] = at(s, 1), [u, v] = at(s, 8); return `M${P(x, y)}L${P(u - 5 * s.tx, v - 5 * s.ty)}`; }));
  }
  if (mark === "mirror") {
    return line(edge(3), ' style="stroke-dasharray:12 4 2 4"') + line(each(30, (s) => [-3, 3].map((k) => { const [x, y] = at(s, 0), [u, v] = at(s, 9); return `M${P(x + k * s.tx, y + k * s.ty)}L${P(u + k * s.tx, v + k * s.ty)}`; }).join("")));
  }
  if (mark === "arrows") {
    return line(edge(22), ' style="stroke-width:1"') + line(each(24, (s) => {
      const [x, y] = at(s, 3), [u, v] = at(s, 22);
      return sign === null ? arrow(u, v, x, y, 4) + arrow(x, y, u, v, 4) : sign > 0 ? arrow(u, v, x, y) : arrow(x, y, u, v);
    }, 40));
  }
  if (mark === "total") {
    // one arrow for the whole boundary, with a bracket that spans it
    const [s] = stations(points, Infinity);
    if (!s) return "";
    const [x, y] = at(s, 7), [u, v] = at(s, 29);
    return line(edge(5), ' style="stroke-width:1.2"') + line(sign === null ? arrow(u, v, x, y, 7) + arrow(x, y, u, v, 7) : sign > 0 ? arrow(u, v, x, y, 8) : arrow(x, y, u, v, 8), ' style="stroke-width:3.4"');
  }
  if (mark === "air") {
    return line(each(34, (s) => [6, 13].map((h) => {
      const [x, y] = at(s, h), a = (k, up) => `${P(x + k * s.tx + out * s.ty * up, y + k * s.ty - out * s.tx * up)}`;
      return `M${a(-11, 0)}Q${a(-7, 4)} ${a(-3, 0)}T${a(6, 0)}L${a(11, 0)}M${a(7, 3)}L${a(11, 0)}L${a(7, -3)}`;
    }).join(""), 30));
  }
  if (mark === "waves") {
    return line(each(22, (s) => {
      const p = (h, k) => { const [x, y] = at(s, h); return P(x + k * s.tx, y + k * s.ty); };
      return `M${p(3, 0)}Q${p(6, 5)} ${p(9, 0)}T${p(15, 0)}T${p(21, 0)}`;
    }, 40));
  }
  if (mark === "pairs") {
    const side = (h) => each(12, (s) => { const [x, y] = [s.x + out * s.ty * h, s.y - out * s.tx * h], k = Math.sign(h) * 5; return `M${P(x, y)}L${P(x + out * s.ty * k, y - out * s.tx * k)}`; });
    return line(edge(3 - base)) + line(edge(-3 - base)) + line(side(3) + side(-3));
  }
  if (mark === "path") return line(edge(4)) + line(each(46, (s) => { const [x, y] = at(s, 4); return arrow(x - 5 * s.tx, y - 5 * s.ty, x + 6 * s.tx, y + 6 * s.ty, 6); }, 30));
  return line(edge(3));
}

/** Marks spread over a surface: small crosses on a grid, kept where ``inside(x, y)`` says so. */
export function areaMarks([x0, y0, x1, y1], inside, tone) {
  const w = x1 - x0, h = y1 - y0, nx = Math.min(24, Math.max(1, Math.round(w / 26))), ny = Math.min(16, Math.max(1, Math.round(h / 22)));
  let d = "";
  for (let j = 0; j < ny; j += 1) {
    for (let i = 0; i < nx; i += 1) {
      const x = x0 + ((i + 0.5) * w) / nx, y = y0 + ((j + 0.5) * h) / ny;
      if (inside(x, y)) d += `M${P(x - 3, y)}H${n1(x + 3)}M${P(x, y - 3)}V${n1(y + 3)}`;
    }
  }
  return d ? `<path class="wb-mk" d="${d}" stroke="${tone}"/>` : "";
}
