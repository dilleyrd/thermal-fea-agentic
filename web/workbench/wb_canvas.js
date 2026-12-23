/**
 * The Workbench graphical canvas (3C): one world transform shared by an SVG layer (geometry,
 * load symbols, labels) and a <canvas> below it (mesh lines, contour field, vectors).
 *
 * Input is server data only (see docs/3c/architecture.md): coordinates are SI metres, values
 * come with their unit. Nothing is meshed or solved here; colors are the linear interpolation
 * inside each drawn triangle. Importing this module touches no DOM; the exported helpers are pure.
 */

import { LANE, areaMarks, edgeMarks, levelTones, stations, typeInfo } from "./wb_symbols.js";

/* ------------------------------------------------------------------ transform */

/** View transform: ``scale`` px per metre about world center (cx, cy), display stretch sx, sy. */
export function makeTransform({ scale = 1, cx = 0, cy = 0, width = 1, height = 1, sx = 1, sy = 1 } = {}) {
  const ok = (v) => (Number.isFinite(v) && v > 0 ? v : 1);
  return { scale: ok(scale), cx, cy, width, height, sx: ok(sx), sy: ok(sy) };
}

/** World [m] to screen [px]; screen y points down. */
export function worldToScreen(T, x, y) {
  return [T.width / 2 + T.scale * T.sx * (x - T.cx), T.height / 2 - T.scale * T.sy * (y - T.cy)];
}

/** Exact inverse of worldToScreen, including the display stretch. */
export function screenToWorld(T, X, Y) {
  return [T.cx + (X - T.width / 2) / (T.scale * T.sx), T.cy - (Y - T.height / 2) / (T.scale * T.sy)];
}

/** Transform that shows the whole box with a pixel margin: one number, or {l, r, t, b}. */
export function fitTransform([x0, y0, x1, y1], width, height, sx = 1, sy = 1, pad = 40) {
  const { l, r, t, b } = typeof pad === "number" ? { l: pad, r: pad, t: pad, b: pad } : pad;
  const w = (x1 - x0) * sx, h = (y1 - y0) * sy, span = Math.max(w, h) || 1;
  const scale = Math.min(Math.max(1, width - l - r) / (w || span), Math.max(1, height - t - b) / (h || span));
  return makeTransform({ scale, cx: (x0 + x1) / 2 + (r - l) / (2 * scale * sx), cy: (y0 + y1) / 2 + (t - b) / (2 * scale * sy), width, height, sx, sy });
}

/**
 * The side of a boundary that faces away from its part: 1 for the left of its direction, −1 for
 * the right. A boundary between two surfaces has no outside; it answers 1.
 */
export function outwardSide(drawing, curve) {
  const loops = (drawing?.surfaces || []).filter((s) => curve.surfaces?.includes(s.tag)).map((s) => s.loops);
  if (loops.length !== 1) return 1;
  const [x0, y0, x1, y1] = drawing.bbox_m || [0, 0, 1, 1], i = (curve.points.length - 1) >> 1;
  const [ax, ay] = curve.points[i], [bx, by] = curve.points[i + 1], d = Math.hypot(bx - ax, by - ay) || 1;
  const step = Math.min(1e-3 * Math.hypot(x1 - x0, y1 - y0), 0.2 * d);
  return insideLoops(loops[0], (ax + bx) / 2 - (step * (by - ay)) / d, (ay + by) / 2 + (step * (bx - ax)) / d) ? -1 : 1;
}

/** Zoom by ``factor`` keeping the world point under screen point (X, Y) in place. */
export function zoomAbout(T, factor, X, Y, minScale = 0, maxScale = Infinity) {
  const scale = Math.min(maxScale, Math.max(minScale, T.scale * factor));
  const [wx, wy] = screenToWorld(T, X, Y);
  return { ...T, scale, cx: wx - (X - T.width / 2) / (scale * T.sx), cy: wy + (Y - T.height / 2) / (scale * T.sy) };
}

/** Round world coordinates to a grid of ``step`` metres; no step, no rounding. */
export function snapPoint([x, y], step) {
  if (!(step > 0)) return [x, y];
  return [x, y].map((v) => +(Math.round(v / step) * step).toPrecision(12) + 0);
}

/* ------------------------------------------------------------------ geometry and picking */

const KEY = { 0: "points", 1: "curves", 2: "surfaces" };
const NOUN = { 0: "Point", 1: "Curve", 2: "Surface", node: "Node", element: "Element" };

function segmentDistance(px, py, ax, ay, bx, by) {
  const dx = bx - ax, dy = by - ay, d = dx * dx + dy * dy;
  const t = d ? Math.min(1, Math.max(0, ((px - ax) * dx + (py - ay) * dy) / d)) : 0;
  return Math.hypot(px - ax - t * dx, py - ay - t * dy);
}

export function insideLoops(loops, x, y) {
  let inside = false;
  for (const loop of loops) {
    for (let i = 0, j = loop.length - 1; i < loop.length; j = i, i += 1) {
      const [xi, yi] = loop[i], [xj, yj] = loop[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
  }
  return inside;
}

/**
 * The entities of one dimension that pass a filter: null, "exterior" or "interface" (a curve
 * between two surfaces, or a point on one). Surfaces are never filtered.
 */
export function entitiesOf(drawing, dim, filter = null) {
  const all = drawing?.[KEY[dim]] || [];
  if (!filter || dim === 2) return all;
  const wanted = (c) => (filter === "exterior" ? c.exterior === true : c.exterior !== true && (c.surfaces?.length || 0) > 1);
  if (dim === 1) return all.filter(wanted);
  const [x0, y0, x1, y1] = drawing.bbox_m || [0, 0, 1, 1];
  const tol = 1e-9 * (Math.hypot(x1 - x0, y1 - y0) || 1);
  const ends = (drawing.curves || []).filter(wanted).flatMap((c) => [c.points[0], c.points[c.points.length - 1]]);
  return all.filter((p) => ends.some(([x, y]) => Math.hypot(x - p.x, y - p.y) <= tol));
}

/**
 * The entity under screen point (x, y) [px]: {dim, tag, distance} or null. ``dim`` null tries
 * points, then curves, then surfaces.
 */
export function hitTest(drawing, T, x, y, dim = null, tolPx = 6, filter = null) {
  if (!drawing) return null;
  for (const d of dim === null || dim === undefined ? [0, 1, 2] : [dim]) {
    let best = null;
    if (d === 2) {
      const [wx, wy] = screenToWorld(T, x, y);
      for (const s of entitiesOf(drawing, 2)) {
        // the smallest surface wins where loops are nested
        if (insideLoops(s.loops, wx, wy) && (!best || (s.area_m2 ?? Infinity) < best.area)) best = { dim: 2, tag: s.tag, distance: 0, area: s.area_m2 ?? Infinity };
      }
      if (best) delete best.area;
    } else {
      for (const e of entitiesOf(drawing, d, filter)) {
        let dist = Infinity;
        if (d === 0) {
          const [px, py] = worldToScreen(T, e.x, e.y);
          dist = Math.hypot(px - x, py - y);
        } else {
          let a = worldToScreen(T, ...e.points[0]);
          for (let i = 1; i < e.points.length; i += 1) {
            const b = worldToScreen(T, ...e.points[i]);
            dist = Math.min(dist, segmentDistance(x, y, a[0], a[1], b[0], b[1]));
            a = b;
          }
        }
        if (dist <= tolPx && (!best || dist < best.distance)) best = { dim: d, tag: e.tag, distance: dist };
      }
    }
    if (best) return best;
  }
  return null;
}

function segmentHitsBox([ax, ay], [bx, by], [x0, y0, x1, y1]) {
  // Liang-Barsky clipping
  let t0 = 0, t1 = 1;
  const dx = bx - ax, dy = by - ay;
  for (const [p, q] of [[-dx, ax - x0], [dx, x1 - ax], [-dy, ay - y0], [dy, y1 - ay]]) {
    if (p === 0) { if (q < 0) return false; continue; }
    const t = q / p;
    if (p < 0) t0 = Math.max(t0, t); else t1 = Math.min(t1, t);
    if (t0 > t1) return false;
  }
  return true;
}

/**
 * Tags picked by a screen box dragged from (x0, y0) to (x1, y1). Left to right takes what is
 * fully enclosed; right to left takes everything touched.
 */
export function boxPick(drawing, T, { x0, y0, x1, y1 }, dim, { filter = null, touching = x1 < x0 } = {}) {
  const box = [Math.min(x0, x1), Math.min(y0, y1), Math.max(x0, x1), Math.max(y0, y1)];
  const inBox = ([x, y]) => x >= box[0] && x <= box[2] && y >= box[1] && y <= box[3];
  const out = [];
  for (const e of entitiesOf(drawing, dim, filter)) {
    if (dim === 0) {
      if (inBox(worldToScreen(T, e.x, e.y))) out.push(e.tag);
      continue;
    }
    const lines = (dim === 1 ? [e.points] : e.loops).map((l) => l.map((p) => worldToScreen(T, ...p)));
    if (!touching) {
      if (lines.every((l) => l.every(inBox))) out.push(e.tag);
      continue;
    }
    const crossed = lines.some((l) => l.some((p, i) => (i ? segmentHitsBox(l[i - 1], p, box) : dim === 2 && segmentHitsBox(l[l.length - 1], p, box))));
    if (crossed || (dim === 2 && insideLoops(e.loops, ...screenToWorld(T, box[0], box[1])))) out.push(e.tag);
  }
  return out;
}

/** New selection after a click or box. ``how`` is "toggle", "add" or "remove". */
export function applyPick(current, tags, how, multi = true) {
  if (!multi) {
    if (how === "remove" || (how === "toggle" && tags.length === 1 && current.includes(tags[0]))) return current.filter((t) => !tags.includes(t));
    return tags.length ? [tags[0]] : current.slice();
  }
  const set = new Set(current);
  for (const t of tags) {
    if (how === "remove" || (how === "toggle" && set.has(t))) set.delete(t); else set.add(t);
  }
  return [...set];
}

/* ------------------------------------------------------------------ names and numbers */

const trim = (v, digits = 4) => String(+v.toPrecision(digits)).replace("-", "−");

export function formatLength(m, unit = null) {
  if (!Number.isFinite(m)) return "—";
  if (LENGTH_UNITS[unit]) return `${trim(m / LENGTH_UNITS[unit], 5)} ${unit}`;
  return Math.abs(m) < 1 ? `${trim(m * 1000)} mm` : `${trim(m)} m`;
}

/** Metres per display unit (drawing coordinates only). */
export const LENGTH_UNITS = { m: 1, mm: 0.001, in: 0.0254 };

/** Corner nodes of every element that holds a node: node index to element indices. */
export function nodeElements(outlines) {
  const out = new Map();
  (outlines || []).forEach((e, i) => e.forEach((n) => (out.has(n) ? out.get(n).push(i) : out.set(n, [i]))));
  return out;
}

/**
 * The mesh node or element under screen point (x, y): {dim, tag, distance} or null. ``tag`` is the
 * index in the mesh. Where two nodes coincide (the two sides of a contact) the node of the element
 * under the pointer wins.
 */
export function meshHit(mesh, T, x, y, dim, tolPx = 7) {
  const nodes = mesh?.nodes, outlines = mesh?.outlines || [];
  if (!nodes) return null;
  const [wx, wy] = screenToWorld(T, x, y);
  const under = outlines.findIndex((e) => insideLoops([e.map((n) => nodes[n])], wx, wy));
  if (dim === "element") return under < 0 ? null : { dim, tag: under, distance: 0 };
  let best = null;
  const own = new Set(under < 0 ? [] : outlines[under]);
  for (let i = 0; i < nodes.length; i += 1) {
    const [px, py] = worldToScreen(T, nodes[i][0], nodes[i][1]);
    const d = Math.hypot(px - x, py - y) - (own.has(i) ? 0.01 : 0);
    if (d <= tolPx && (!best || d < best.distance)) best = { dim, tag: i, distance: d };
  }
  return best;
}

/** Mesh nodes or elements fully inside a screen box. */
export function meshBox(mesh, T, { x0, y0, x1, y1 }, dim) {
  const inBox = (n) => {
    const [x, y] = worldToScreen(T, mesh.nodes[n][0], mesh.nodes[n][1]);
    return x >= Math.min(x0, x1) && x <= Math.max(x0, x1) && y >= Math.min(y0, y1) && y <= Math.max(y0, y1);
  };
  const all = dim === "element" ? mesh.outlines.map((e, i) => (e.every(inBox) ? i : -1)) : mesh.nodes.map((_, i) => (inBox(i) ? i : -1));
  return all.filter((i) => i >= 0);
}

/** Accessible name of an entity, e.g. "Curve 4, 40 mm, exterior". */
export function entityName(drawing, dim, tag, unit = null) {
  if (dim === "node" || dim === "element") return `${NOUN[dim]} ${tag + 1}`;
  const e = (drawing?.[KEY[dim]] || []).find((v) => v.tag === tag);
  const head = `${NOUN[dim]} ${tag}`;
  if (!e) return head;
  if (dim === 0) return `${head}, x ${formatLength(e.x, unit)}, y ${formatLength(e.y, unit)}`;
  if (dim === 1) return `${head}, ${formatLength(e.length_m, unit)}, ${e.exterior ? "exterior" : (e.surfaces?.length || 0) > 1 ? "interface" : "interior"}`;
  return [head, Number.isFinite(e.area_m2) ? `${trim(e.area_m2 * 1e6)} mm²` : null, e.part ? e.part : "no part"].filter(Boolean).join(", ");
}

/* ------------------------------------------------------------------ color */

/** Perceptually ordered maps (matplotlib samples) and the Workbench heat ramp. */
export const COLORMAPS = {
  viridis: [[68, 1, 84], [72, 40, 120], [62, 74, 137], [49, 104, 142], [38, 130, 142], [31, 158, 137], [53, 183, 121], [109, 205, 89], [180, 222, 44], [253, 231, 37]],
  cividis: [[0, 34, 78], [18, 53, 112], [59, 73, 108], [87, 92, 109], [112, 113, 115], [138, 135, 121], [165, 156, 116], [195, 179, 105], [225, 204, 85], [254, 232, 56]],
  inferno: [[0, 0, 4], [27, 12, 65], [74, 12, 107], [120, 28, 109], [165, 44, 96], [207, 68, 70], [237, 105, 37], [251, 155, 6], [247, 209, 61], [252, 255, 164]],
  heat: [[255, 246, 208], [254, 217, 118], [253, 141, 60], [214, 39, 32], [105, 0, 32]],
  gray: [[20, 24, 28], [235, 238, 240]],
};

/** RGB at t in [0, 1]; a non-finite t takes the middle. */
export function colorAt(t, name = "viridis") {
  const stops = COLORMAPS[name] || COLORMAPS.viridis;
  const u = Math.min(1, Math.max(0, Number.isFinite(t) ? t : 0.5)) * (stops.length - 1);
  const i = Math.min(stops.length - 2, Math.floor(u)), f = u - i;
  return stops[i].map((c, k) => Math.round(c + f * (stops[i + 1][k] - c)));
}

/**
 * Band edges over [min, max]. ``levels`` is a band count or an explicit ascending edge list.
 * A uniform field is one "flat" band.
 */
export function contourBands(min, max, levels = 10) {
  const flat = !(max - min > 1e-9 * Math.max(1, Math.abs(max)));
  let edges;
  if (flat) edges = [min, max];
  else if (Array.isArray(levels)) edges = [...new Set([min, ...levels.filter((v) => v > min && v < max), max])].sort((a, b) => a - b);
  else {
    const n = Math.min(256, Math.max(1, Math.round(levels) || 10));
    edges = Array.from({ length: n + 1 }, (_, i) => (i === n ? max : min + ((max - min) * i) / n));
  }
  const count = edges.length - 1;
  return {
    edges, flat, count,
    index(v) {
      let lo = 0, hi = count - 1;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (v >= edges[mid]) lo = mid; else hi = mid - 1; }
      return lo;
    },
    /** color-scale position of a band */
    mid: (i) => (flat || count === 1 ? 0.5 : ((edges[i] + edges[i + 1]) / 2 - min) / (max - min)),
  };
}

/** A unit as an engineer writes it: W/m^2 becomes W/m². For display only, never for a request. */
export const raised = (text) => String(text ?? "").replace(/\^2/g, "²").replace(/\^3/g, "³");

export function formatValue(v, span = 0) {
  if (!Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  if (a && (a >= 1e6 || a < 1e-3)) return v.toExponential(3).replace(/-/g, "−");
  const step = Math.abs(span) / 20;
  const digits = step > 0 ? Math.min(6, Math.max(0, 1 - Math.floor(Math.log10(step)))) : 3;
  return String(+v.toFixed(digits)).replace("-", "−");
}

/* ------------------------------------------------------------------ labels */

/**
 * Greedy non-overlapping placement. Items are {x, y, w, h, priority?} anchored at (x, y) [px];
 * returns, in input order, {left, top, w, h, visible, leader}. ``blocked`` rectangles
 * ({left, top, w, h}) are kept clear. A label with no free place is hidden rather than overlapped.
 * ``prefer`` [nx, ny] tries the places on that side of the anchor first.
 */
export function labelLayout(items, { width, height, blocked = [] }) {
  const out = items.map((it) => ({ ...it, left: 0, top: 0, visible: false, leader: false }));
  const placed = blocked.slice();
  const free = (l, t, w, h) => l >= 0 && t >= 0 && l + w <= width && t + h <= height
    && !placed.some((p) => l < p.left + p.w && l + w > p.left && t < p.top + p.h && t + h > p.top);
  const order = out.map((_, i) => i).sort((a, b) => (out[b].priority || 0) - (out[a].priority || 0) || a - b);
  for (const i of order) {
    const it = out[i], { x, y, w, h } = it;
    // a text that belongs inside its part has its own places, or is left out
    for (const d of it.spots ? [0] : it.prefer ? [0, 1, 2, 3, 4, 5] : [0, 1, 2, 3]) {
      const g = 6 + d * (h + 2);
      let spots = it.spots || [[x - w / 2, y - h - g], [x - w / 2, y + g], [x + g, y - h / 2], [x - w - g, y - h / 2], [x + g, y - h - g], [x - w - g, y + g]];
      if (it.prefer) {
        const [nx, ny] = it.prefer, side = ([l, t]) => ((l + w / 2 - x) * nx) / (w / 2 + g) + ((t + h / 2 - y) * ny) / (h / 2 + g);
        // along the boundary as well, so that neighbours on one edge do not push each other away
        spots.push([x - w / 2 - 0.6 * w, y - h - g], [x - w / 2 + 0.6 * w, y - h - g], [x - w / 2 - 0.6 * w, y + g], [x - w / 2 + 0.6 * w, y + g], [x - w - g, y - h - g], [x + g, y + g]);
        spots = spots.map((s) => [s, side(s)]).sort((a, b) => b[1] - a[1]).filter(([, k]) => d > 1 || k > 0).map(([s]) => s);
      }
      const spot = spots.find(([l, t]) => free(l, t, w, h));
      if (spot) {
        Object.assign(it, { left: spot[0], top: spot[1], visible: true, leader: d > 0 });
        placed.push(it);
        break;
      }
    }
  }
  return out;
}

/* ------------------------------------------------------------------ the canvas */

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const n1 = (v) => (Math.round(v * 10) / 10).toString();

const elide = (text, most) => (String(text).length > most ? `${String(text).slice(0, most - 1).trimEnd()}…` : String(text));
/** The text of a condition in the drawing: its name and its value. */
export const symbolText = (s, most = 26) => [elide(s.name || s.label || "", most), s.value].filter(Boolean).join(" · ");

let instance = 0;

/**
 * Build the canvas inside ``host``.
 *
 * callbacks: onSelect(address|null, {dim, tag, addresses, additive, subtract}),
 * onHover(info|null) with {x_m, y_m, value, unit, part, entity}, onTransform(transform).
 */
export function createCanvas(host, callbacks = {}) {
  const doc = host.ownerDocument, win = doc.defaultView;
  const uid = `wbc${++instance}`;
  const root = doc.createElement("div");
  root.className = "wb-canvas";
  root.innerHTML = `<div class="wb-stage" data-testid="wb-stage">
<canvas class="wb-raster" aria-hidden="true"></canvas>
<svg class="wb-svg" tabindex="0" role="application" data-testid="wb-svg" aria-label="Model canvas. Tab or arrow keys walk entities, Space selects, plus and minus zoom, 0 fits, Alt with arrows pans."></svg>
<div class="wb-badge" data-testid="wb-stretch" role="status" hidden></div>
<div class="wb-pickbar" data-testid="wb-pickbar" hidden><span data-testid="wb-pick-count" role="status"></span>
<button type="button" data-testid="wb-pick-remove-last" hidden>Remove last</button>
<button type="button" data-testid="wb-pick-clear" hidden>Clear</button>
<label class="wb-pick-snap" hidden><input type="checkbox" data-testid="wb-snap-on"> Snap</label>
<label class="wb-pick-snap" hidden><input type="text" data-testid="wb-snap-size" aria-label="Snap spacing" size="4"> <span data-testid="wb-snap-unit"></span></label>
<span class="wb-pick-name" hidden><input type="text" data-testid="wb-set-name" aria-label="Name of the new set" placeholder="set name" size="10"><button type="button" data-testid="wb-set-create">Create set</button></span>
<button type="button" data-testid="wb-pick-finish">Finish (Enter)</button><button type="button" data-testid="wb-pick-cancel">Cancel (Esc)</button></div>
<div class="wb-readout" data-testid="wb-readout" hidden></div>
<div class="wb-candidates" data-testid="wb-candidates" role="group" aria-label="Conditions at this place" hidden></div>
<div class="wb-sr" aria-live="polite" data-testid="wb-live"></div>
</div><div class="wb-legend" data-testid="wb-legend" hidden></div>`;
  host.appendChild(root);
  const q = (s) => root.querySelector(s);
  const stage = q(".wb-stage"), canvas = q(".wb-raster"), svg = q(".wb-svg"), legend = q(".wb-legend"),
    badge = q(".wb-badge"), chooser = q(".wb-candidates"), pickbar = q(".wb-pickbar"), readout = q(".wb-readout"), live = q(".wb-sr");

  let drawing = null, field = null, fieldOpts = {}, mesh = null, vectors = null, vectorScale = 1,
    overlays = {}, autoFit = true, selected = null, selectedSet = new Set(), pick = null, focus = -1, fitted = false,
    T = makeTransform(), frame = 0, dirtyRaster = true, box = null, drag = null, hover = null,
    spaceHeld = false, spaceUsed = false, pointerOver = false, leaving = false, vectorNote = "",
    unit = null, coloring = null, pictureRatio = 0;
  let visibility = { labels: true, symbols: true, colors: true, points: true, hiddenParts: [], dimensions: false, materials: false, quiet: false, suppressed: false, changed: [], before: null, notes: [] };
  let codes = false, omitted = 0, sides = new WeakMap();
  /** Path of a sprite icon: the drawing uses the same line icons as the Explorer, and pictures need the path itself. */
  const iconPath = (name) => doc.getElementById(`tfea-${name}`)?.querySelector("path")?.getAttribute("d") || "";
  const outward = (curve) => {
    if (!sides.has(curve)) sides.set(curve, outwardSide(drawing, curve));
    return sides.get(curve);
  };
  const isQuiet = (s) => visibility.quiet && s.kind !== "contact" && selected !== s.object && !visibility.changed.includes(s.object);
  const shownSymbols = () => (visibility.symbols ? (drawing?.symbols || []).filter((s) => s.active !== false || visibility.suppressed || selected === s.object || visibility.changed.includes(s.object)) : []);

  const hidden = () => new Set(visibility.hiddenParts);
  /** Which condition acts where: an open list of conditions stays while this stays the same. */
  const targetsOf = (d) => JSON.stringify((d?.symbols || []).map((s) => [s.object, s.tags]));
  const request = (raster = true) => {
    dirtyRaster = dirtyRaster || raster;
    if (!frame) frame = win.requestAnimationFrame(render);
  };
  const say = (text) => { live.textContent = text; };

  function visibleDrawing() {
    if (!drawing) return null;
    const off = hidden();
    if (!off.size) return drawing;
    const surfaces = drawing.surfaces.filter((s) => !off.has(s.part));
    const shown = new Set(surfaces.map((s) => s.tag)), gone = new Set(drawing.surfaces.filter((s) => off.has(s.part)).map((s) => s.tag));
    const curves = drawing.curves.filter((c) => !c.surfaces?.length || c.surfaces.some((t) => shown.has(t) || !gone.has(t)));
    // points that belonged only to curves now hidden go with them
    const on = (p, c) => c.points.some(([x, y]) => Math.hypot(x - p.x, y - p.y) < 1e-9);
    const points = drawing.points.filter((p) => curves.some((c) => on(p, c)) || !drawing.curves.some((c) => on(p, c)));
    return { ...drawing, points, surfaces, curves };
  }

  function bounds() {
    // an empty model opens on a 100 mm sheet, so that clicked coordinates are sensible
    if (drawing && !drawing.points?.length && !drawing.curves?.length && !drawing.surfaces?.length && !drawing.construction?.length) return [0, 0, 0.1, 0.07];
    const was = !field && visibility.before?.bbox_m, now = drawing?.bbox_m;
    if (now && was) return [Math.min(now[0], was[0]), Math.min(now[1], was[1]), Math.max(now[2], was[2]), Math.max(now[3], was[3])];
    if (now) return now;
    const nodes = field?.nodes || mesh?.nodes || mesh?.nodes_m;
    if (!nodes?.length) return null;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const [x, y] of nodes) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
    return [x0, y0, x1, y1];
  }

  /** Pixels to keep free around the model for the condition labels and the dimensions. */
  function margins() {
    if (field || !drawing?.curves) return 40;
    const need = { l: 40, r: 40, t: 40, b: 40 };
    if (visibility.symbols && visibility.labels) {
      for (const s of shownSymbols()) {
        if (s.dim !== 1 || isQuiet(s)) continue;
        for (const tag of s.tags || []) {
          const c = drawing.curves.find((v) => v.tag === tag);
          if (!c?.exterior || c.points.length < 2) continue;
          const a = c.points[0], e = c.points[c.points.length - 1], d = Math.hypot(e[0] - a[0], e[1] - a[1]);
          if (!d) continue;
          const nx = (-(e[1] - a[1]) / d) * outward(c), ny = ((e[0] - a[0]) / d) * outward(c), lane = LANE[typeInfo(s.kind).mark] || 5;
          if (Math.abs(nx) > 0.7) { const k = nx > 0 ? "r" : "l"; need[k] = Math.max(need[k], labelWidth(sideLines(s, 26, nx)) + lane + 16); }
          else if (Math.abs(ny) > 0.7) { const k = ny > 0 ? "t" : "b"; need[k] = Math.max(need[k], lane + 48); }
        }
      }
    }
    if (visibility.dimensions) { need.l += 30; need.t += 26; }
    const kx = Math.min(1, (0.6 * T.width) / (need.l + need.r)), ky = Math.min(1, (0.5 * T.height) / (need.t + need.b));
    return { l: need.l * kx, r: need.r * kx, t: need.t * ky, b: need.b * ky };
  }
  const labelWidth = (lines) => Math.max(...[lines].flat().map((t) => t.length)) * 6.7 + 28;
  /** A label beside a vertical boundary is stacked when one line would take the plate's room. */
  const sideLines = (s, most, nx) => {
    const one = symbolText(s, most) + tailOf(s);
    return Math.abs(nx) > 0.7 && labelWidth(one) > 112 && s.value ? [elide(s.name || s.label || "", most), s.value + tailOf(s)] : [one];
  };
  const tailOf = (s) => {
    const was = visibility.changed.includes(s.object) ? visibility.before?.values?.[s.object] : null;
    return `${was !== null && was !== undefined && was !== s.value ? ` (was ${was})` : ""}${s.active === false ? " (off)" : ""}`;
  };
  const fitted_ = (b) => fitTransform(b, T.width, T.height, T.sx, T.sy, margins());

  function setView(next) {
    T = next;
    callbacks.onTransform?.({ ...T });
    request();
  }
  function fit() {
    const b = bounds();
    if (!b || T.width < 2 || T.height < 2) { fitted = false; return; }
    fitted = true;
    autoFit = true;
    setView(fitted_(b));
  }
  const ensureFit = () => { if (!fitted) fit(); };
  function zoom(f, X = T.width / 2, Y = T.height / 2) {
    const b = bounds();
    const base = b ? fitted_(b).scale : T.scale;
    autoFit = false;
    setView(zoomAbout(T, f, X, Y, base / 20, base * 2000));
  }
  const pan = (dx, dy) => {
    autoFit = false;
    setView({ ...T, cx: T.cx - dx / (T.scale * T.sx), cy: T.cy + dy / (T.scale * T.sy) });
  };

  function resize() {
    const r = stage.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return;
    // The transform is centred, so the world point at the middle stays there. A view the user
    // has not zoomed or panned is refitted, so that a legend or a narrower pane cuts nothing off.
    T = { ...T, width: r.width, height: r.height };
    if (autoFit || !fitted) fit();
    request();
  }

  /* ---------------- canvas layer */

  const elementValues = (i, tri) => {
    const v = field.values;
    if (field.values_at === "corner") return Array.isArray(v[i]) ? v[i] : [v[3 * i], v[3 * i + 1], v[3 * i + 2]];
    return [v[tri[0]], v[tri[1]], v[tri[2]]];
  };
  const range = () => ({ min: fieldOpts.min ?? field.min, max: fieldOpts.max ?? field.max });
  const partHidden = (i, off) => off.size && off.has(field.parts?.[field.triangle_part?.[i]]?.address);

  function screenNodes(nodes, dpr) {
    const xy = new Float64Array(nodes.length * 2);
    const kx = T.scale * T.sx * dpr, ky = T.scale * T.sy * dpr, ox = (T.width / 2) * dpr, oy = (T.height / 2) * dpr;
    for (let i = 0; i < nodes.length; i += 1) {
      xy[2 * i] = ox + kx * (nodes[i][0] - T.cx);
      xy[2 * i + 1] = oy - ky * (nodes[i][1] - T.cy);
    }
    return xy;
  }

  function paintField(ctx, W, H, xy) {
    const { min, max } = range(), bands = contourBands(min, max, fieldOpts.levels);
    const smooth = fieldOpts.smooth !== false, banded = !!fieldOpts.banded, off = hidden();
    const lut = new Uint8Array(1024 * 3);
    for (let i = 0; i < 1024; i += 1) lut.set(colorAt(i / 1023, fieldOpts.colormap), i * 3);
    const bandColor = Array.from({ length: bands.count }, (_, i) => Math.round(bands.mid(i) * 1023) * 3);
    const span = bands.flat ? 0 : max - min;
    const colorOf = (v) => (banded ? bandColor[bands.index(v)] : Math.min(1023, Math.max(0, Math.round((span ? (v - min) / span : 0.5) * 1023))) * 3);
    const img = ctx.createImageData(W, H), data = img.data;
    field.triangles.forEach((tri, i) => {
      if (partHidden(i, off)) return;
      const x0 = xy[2 * tri[0]], y0 = xy[2 * tri[0] + 1], x1 = xy[2 * tri[1]], y1 = xy[2 * tri[1] + 1], x2 = xy[2 * tri[2]], y2 = xy[2 * tri[2] + 1];
      const xa = Math.max(0, Math.ceil(Math.min(x0, x1, x2) - 0.5)), xb = Math.min(W - 1, Math.floor(Math.max(x0, x1, x2) - 0.5));
      const ya = Math.max(0, Math.ceil(Math.min(y0, y1, y2) - 0.5)), yb = Math.min(H - 1, Math.floor(Math.max(y0, y1, y2) - 0.5));
      if (xa > xb || ya > yb) return;
      const d = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0);
      const [v0, v1, v2] = elementValues(i, tri);
      if (!d || !Number.isFinite(v0 + v1 + v2)) return; // missing values are left blank, never invented
      const flat = smooth ? -1 : colorOf((v0 + v1 + v2) / 3);
      for (let py = ya; py <= yb; py += 1) {
        for (let px = xa; px <= xb; px += 1) {
          const x = px + 0.5, y = py + 0.5;
          const l1 = ((x - x0) * (y2 - y0) - (x2 - x0) * (y - y0)) / d;
          const l2 = ((x1 - x0) * (y - y0) - (x - x0) * (y1 - y0)) / d;
          const l0 = 1 - l1 - l2;
          if (l0 < -1e-7 || l1 < -1e-7 || l2 < -1e-7) continue;
          const c = flat >= 0 ? flat : colorOf(l0 * v0 + l1 * v1 + l2 * v2);
          const o = 4 * (py * W + px);
          data[o] = lut[c]; data[o + 1] = lut[c + 1]; data[o + 2] = lut[c + 2]; data[o + 3] = 255;
        }
      }
    });
    ctx.putImageData(img, 0, 0);
    if (banded && smooth && !bands.flat) paintIsolines(ctx, xy, bands, off);
  }

  function paintIsolines(ctx, xy, bands, off) {
    const levels = bands.edges.slice(1, -1);
    let n = 0;
    ctx.beginPath();
    const flush = () => { ctx.stroke(); ctx.beginPath(); n = 0; };
    ctx.lineWidth = 0.8 * (win.devicePixelRatio || 1);
    ctx.strokeStyle = "rgba(11,38,60,.65)";
    field.triangles.forEach((tri, i) => {
      if (partHidden(i, off)) return;
      const v = elementValues(i, tri);
      const lo = Math.min(...v), hi = Math.max(...v);
      for (const level of levels) {
        if (!(level > lo && level <= hi)) continue;
        const ends = [];
        for (let k = 0; k < 3; k += 1) {
          const a = v[k], b = v[(k + 1) % 3];
          if ((a < level) === (b < level)) continue;
          const t = (level - a) / (b - a), p = tri[k], r = tri[(k + 1) % 3];
          ends.push(xy[2 * p] + t * (xy[2 * r] - xy[2 * p]), xy[2 * p + 1] + t * (xy[2 * r + 1] - xy[2 * p + 1]));
        }
        if (ends.length === 4) { ctx.moveTo(ends[0], ends[1]); ctx.lineTo(ends[2], ends[3]); if ((n += 1) > 4000) flush(); }
      }
    });
    ctx.stroke();
  }

  function paintOutlines(ctx, xy, outlines, style, width, skip) {
    ctx.strokeStyle = style;
    ctx.lineWidth = width;
    ctx.beginPath();
    outlines.forEach((e, i) => {
      if (skip?.(i)) return;
      ctx.moveTo(xy[2 * e[0]], xy[2 * e[0] + 1]);
      for (let k = 1; k < e.length; k += 1) ctx.lineTo(xy[2 * e[k]], xy[2 * e[k] + 1]);
      ctx.closePath();
      if (i % 4000 === 3999) { ctx.stroke(); ctx.beginPath(); }
    });
    ctx.stroke();
  }

  const worstOf = (m) => [m.highlight ?? m.worst ?? []].flat().map((w) => (typeof w === "number" ? w : w?.element)).filter((w) => w >= 0);

  function paintVectors(ctx, dpr) {
    const pts = vectors.points || vectors.nodes, vals = vectors.vectors || vectors.values;
    let big = 0;
    for (const [u, v] of vals) big = Math.max(big, Math.hypot(u, v) || 0);
    if (!big) return;
    const taken = new Set();
    let shown = 0;
    ctx.beginPath();
    for (let i = 0; i < pts.length; i += 1) {
      const [x, y] = worldToScreen(T, pts[i][0], pts[i][1]);
      if (x < 0 || y < 0 || x > T.width || y > T.height) continue;
      const cell = `${Math.floor(x / 18)},${Math.floor(y / 18)}`;
      if (taken.has(cell)) continue;
      taken.add(cell);
      // a physical direction stretches with the geometry it is drawn on
      const dx = vals[i][0] * T.sx, dy = -vals[i][1] * T.sy, m = Math.hypot(dx, dy);
      if (!(m > 0)) continue;
      const len = (26 * vectorScale * Math.hypot(vals[i][0], vals[i][1])) / big;
      const ux = dx / m, uy = dy / m, ax = x - (ux * len) / 2, ay = y - (uy * len) / 2, bx = x + (ux * len) / 2, by = y + (uy * len) / 2;
      const h = Math.min(6, len * 0.45);
      ctx.moveTo(ax * dpr, ay * dpr); ctx.lineTo(bx * dpr, by * dpr);
      ctx.moveTo((bx - h * (ux + 0.55 * uy)) * dpr, (by - h * (uy - 0.55 * ux)) * dpr);
      ctx.lineTo(bx * dpr, by * dpr);
      ctx.lineTo((bx - h * (ux - 0.55 * uy)) * dpr, (by - h * (uy + 0.55 * ux)) * dpr);
      shown += 1;
    }
    ctx.lineCap = "round";
    ctx.lineWidth = 3.4 * dpr; ctx.strokeStyle = "rgba(255,255,255,.8)"; ctx.stroke();
    ctx.lineWidth = 1.4 * dpr; ctx.strokeStyle = "#0b263c"; ctx.stroke();
    vectorNote = `${vectors.label || "Vectors"}: longest ${formatValue(big)} ${vectors.unit || ""}; ${shown} of ${pts.length} arrows drawn`;
  }

  function paintRaster() {
    const dpr = pictureRatio || win.devicePixelRatio || 1;
    const W = Math.max(1, Math.round(T.width * dpr)), H = Math.max(1, Math.round(T.height * dpr));
    if (canvas.width !== W) canvas.width = W;
    if (canvas.height !== H) canvas.height = H;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, W, H);
    vectorNote = "";
    if (field) {
      const xy = screenNodes(field.nodes, dpr);
      paintField(ctx, W, H, xy);
      if (fieldOpts.showMesh && field.edges) {
        const off = hidden();
        // outlines are per element; hide those whose first node belongs only to hidden parts
        const shown = off.size ? new Set(field.triangles.flatMap((t, i) => (partHidden(i, off) ? [] : t))) : null;
        paintOutlines(ctx, xy, field.edges, "rgba(20,34,46,.45)", 0.6 * dpr, shown && ((i) => !field.edges[i].every((n) => shown.has(n))));
      }
    }
    if (mesh) {
      const nodes = mesh.nodes || mesh.nodes_m, outlines = mesh.outlines || mesh.edges || mesh.triangles || [];
      const xy = screenNodes(nodes, dpr);
      paintOutlines(ctx, xy, outlines, field ? "rgba(20,34,46,.45)" : visibility.quiet ? "#3d6376" : "#b4c4ce", (field ? 0.6 : 0.9) * dpr);
      for (const w of worstOf(mesh)) {
        if (!outlines[w]) continue;
        ctx.beginPath();
        outlines[w].forEach((n, k) => (k ? ctx.lineTo(xy[2 * n], xy[2 * n + 1]) : ctx.moveTo(xy[2 * n], xy[2 * n + 1])));
        ctx.closePath();
        // magenta belongs to the worst element alone: amber is a selection or a warning
        ctx.fillStyle = "rgba(196,0,122,.38)"; ctx.fill();
        ctx.lineWidth = 3 * dpr; ctx.strokeStyle = "#a10064"; ctx.stroke();
      }
    }
    if (pick?.mesh) {
      const xy = screenNodes(pick.mesh.nodes, dpr);
      paintOutlines(ctx, xy, pick.mesh.outlines, "#3d6376", 0.9 * dpr);
      if (pick.dim === "element") {
        for (const i of pick.tags) {
          ctx.beginPath();
          pick.mesh.outlines[i]?.forEach((n, k) => (k ? ctx.lineTo(xy[2 * n], xy[2 * n + 1]) : ctx.moveTo(xy[2 * n], xy[2 * n + 1])));
          ctx.closePath();
          ctx.fillStyle = "rgba(242,177,59,.65)"; ctx.fill();
          ctx.lineWidth = 2 * dpr; ctx.strokeStyle = "#0b263c"; ctx.stroke();
        }
      }
    }
    if (vectors) paintVectors(ctx, dpr);
  }

  /* ---------------- SVG layer */

  const path = (pts, close) => `M${pts.map((p) => worldToScreen(T, p[0], p[1]).map(n1).join(" ")).join("L")}${close ? "Z" : ""}`;

  function walkList() {
    const d = visibleDrawing();
    if (!d) return [];
    if (pick?.mesh) return (pick.dim === "node" ? pick.mesh.nodes : pick.mesh.outlines).map((_, tag) => ({ dim: pick.dim, tag }));
    const dims = pick && pick.mode !== "coordinate" ? [pick.dim] : visibility.points ? [1, 2, 0] : [1, 2];
    return dims.flatMap((dim) => entitiesOf(d, dim, pick?.filter).map((e) => ({ dim, tag: e.tag })));
  }

  function chosen(dim, tag) {
    if (pick && pick.mode !== "coordinate") return pick.dim === dim && pick.tags.includes(tag);
    return selectedSet.has(`${dim}:${tag}`);
  }

  function anchorOf(d, dim, tag) {
    const e = d[KEY[dim]]?.find((v) => v.tag === tag); // mesh nodes and elements have no key
    if (!e) return null;
    if (dim === 0) return worldToScreen(T, e.x, e.y);
    if (dim === 2) return worldToScreen(T, ...e.center_m);
    const p = e.points, i = (p.length - 1) >> 1;
    return p.length % 2 ? worldToScreen(T, ...p[i]) : worldToScreen(T, (p[i][0] + p[i + 1][0]) / 2, (p[i][1] + p[i + 1][1]) / 2);
  }

  function paintSvg() {
    const d = visibleDrawing(), out = [], labels = [];
    const list = walkList(), current = list[focus];
    const attrs = (dim, tag) => `id="${uid}-${dim}-${tag}" role="option" aria-label="${esc(entityName(drawing, dim, tag))}" aria-selected="${chosen(dim, tag)}" data-testid="wb-entity-${dim}-${tag}"`;
    const cls = (dim, tag, base) => `${base}${chosen(dim, tag) ? " sel" : ""}${current?.dim === dim && current.tag === tag ? " focus" : ""}${hover?.dim === dim && hover.tag === tag ? " hover" : ""}`;
    const blocked = []; // glyphs and marks that no label may cover
    const block = (x, y) => blocked.push({ left: x - 9, top: y - 9, w: 18, h: 18 });
    const label = (x, y, text, className, priority, more = {}) => {
      if (x >= 0 && y >= 0 && x <= T.width && y <= T.height) labels.push({ x, y, w: text.length * 6.6 + 8, h: 17, text, className, priority, ...more });
    };
    /** One or several lines of text about the middle of a placed label. */
    const words = (l, x) => {
      const lines = l.lines || [l.text], y = l.top + l.h / 2 + 4.5 - 8 * (lines.length - 1);
      return `<text class="${l.className}" x="${n1(x)}" y="${n1(y)}">${lines.length === 1 ? esc(lines[0]) : lines.map((t, i) => `<tspan x="${n1(x)}" y="${n1(y + 16 * i)}">${esc(t)}</tspan>`).join("")}</text>`;
    };
    const inView = (s) => s.x >= 4 && s.y >= 4 && s.x <= T.width - 4 && s.y <= T.height - 4;

    if (d) {
      if (d.axisymmetric) {
        const x = worldToScreen(T, 0, 0)[0];
        out.push(`<line class="wb-axis" x1="${n1(x)}" y1="0" x2="${n1(x)}" y2="${n1(T.height)}"/><text class="wb-axis-text" x="${n1(x + 4)}" y="${n1(T.height - 6)}">axis r = 0</text>`);
      }
      const partNames = [...new Set((drawing.surfaces || []).map((s) => s.part).filter(Boolean))];
      if (!field && visibility.before?.curves?.length) out.push(`<path class="wb-before" data-testid="wb-before" d="${visibility.before.curves.map((c) => path(c)).join("")}"><title>Saved revision, before this change</title></path>`);
      for (const s of d.surfaces) {
        const group = coloring ? coloring.groups.findIndex((g) => g.tags.includes(s.tag)) : partNames.indexOf(s.part);
        const tone = visibility.colors && group >= 0 ? ` wb-part-${group % 6}` : "";
        out.push(`<path ${attrs(2, s.tag)} class="${cls(2, s.tag, `wb-surface${tone}${field || mesh || vectors ? " clear" : ""}`)}" fill-rule="evenodd" d="${s.loops.map((l) => path(l, true)).join("")}"/>`);
      }
      for (const c of d.curves) {
        const dPath = path(c.points);
        if (chosen(1, c.tag)) out.push(`<path class="wb-halo" d="${dPath}"/>`);
        out.push(`<path ${attrs(1, c.tag)} class="${cls(1, c.tag, `wb-curve${c.exterior ? "" : " inner"}`)}" d="${dPath}"/>`);
      }
      if (visibility.points) {
        for (const p of d.points) {
          const [x, y] = worldToScreen(T, p.x, p.y);
          out.push(`<circle ${attrs(0, p.tag)} class="${cls(0, p.tag, "wb-point")}" cx="${n1(x)}" cy="${n1(y)}" r="${chosen(0, p.tag) ? 5.5 : 3}"/>`);
        }
      }
      if (visibility.partNames) {
        for (const s of d.surfaces) {
          const name = coloring?.names?.[s.tag];
          if (name && s.center_m) label(...worldToScreen(T, ...s.center_m), name, "wb-label wb-part-name", 0);
        }
      }
      paintSymbols(d, out, label, blocked, inView);
      if (visibility.materials && !field) paintMaterials(d, label);
      if (visibility.labels) {
        // entity codes are for walking and picking; an object selected by name needs none
        const marked = list.filter((e, i) => i === focus || (codes && chosen(e.dim, e.tag))).slice(0, 60);
        for (const e of marked) {
          const at = anchorOf(d, e.dim, e.tag);
          if (at) label(at[0], at[1], `${NOUN[e.dim][0]}${e.tag}`, "wb-label", 2);
        }
      }
    }

    if (pick?.mesh && pick.dim !== "coordinate") {
      const on = new Set(pick.tags);
      const all = pick.dim === "node" ? pick.mesh.nodes.map((p, i) => [p, i]) : pick.mesh.outlines.map((e, i) => [[0, 1].map((k) => e.reduce((s, n) => s + pick.mesh.nodes[n][k], 0) / e.length), i]);
      for (const [p, i] of all.length > 4000 ? all.filter(([, i]) => on.has(i)) : all) {
        const [x, y] = worldToScreen(T, p[0], p[1]);
        out.push(`<circle class="wb-mesh-pick${on.has(i) ? " sel" : ""}${hover?.dim === pick.dim && hover.tag === i ? " hover" : ""}" data-testid="wb-${pick.dim}-${i + 1}" aria-selected="${on.has(i)}" cx="${n1(x)}" cy="${n1(y)}" r="${on.has(i) ? 4.5 : pick.dim === "node" ? 2.2 : 1.4}"/>`);
      }
    }

    // points and curves that bound no surface yet: drawn dashed, selected by a click
    if (d && !pick?.mesh) {
      for (const c of drawing.construction || []) {
        const id = String(c.object).slice(c.object.indexOf(":") + 1);
        const attrs_ = `class="wb-construction${selected === c.object ? " sel" : ""}" data-object="${esc(c.object)}" data-testid="wb-construction-${esc(id)}" aria-label="${esc(id)}, ${c.kind}"`;
        if (c.kind === "point") {
          const [x, y] = worldToScreen(T, ...c.points[0]);
          out.push(`<g ${attrs_} transform="translate(${n1(x)} ${n1(y)})"><title>${esc(id)}</title><circle class="wb-hit" r="8"/><circle class="wb-mark" r="3.5"/></g>`);
          if (visibility.labels) label(x, y, id, "wb-label", 0);
        } else if (c.points.length > 1) {
          out.push(`<g ${attrs_}><title>${esc(id)}</title><path class="wb-hit" d="${path(c.points)}"/><path class="wb-draft" d="${path(c.points)}"/></g>`);
        }
      }
    }

    for (const p of overlays.paths || []) {
      if (!p.points?.length) continue;
      out.push(`<path class="wb-path" d="${path(p.points)}"/>`);
      const [x, y] = worldToScreen(T, ...p.points[0]);
      out.push(`<circle class="wb-path-start" cx="${n1(x)}" cy="${n1(y)}" r="3.5"/>`);
      if (p.label) label(x, y, p.label, "wb-label", 2);
    }
    const mark = (m, shape, text, className = "wb-label") => {
      const [wx, wy] = m.at || [m.x ?? m.x_m, m.y ?? m.y_m];
      if (!Number.isFinite(wx) || !Number.isFinite(wy)) return;
      const [x, y] = worldToScreen(T, wx, wy);
      out.push(`<path class="wb-mark" transform="translate(${n1(x)} ${n1(y)})" d="${shape}"><title>${esc(text)}</title></path>`);
      block(x, y);
      // the text of a mark stays outside a stored field where it can
      const dx = x - T.width / 2, dy = y - T.height / 2, d_ = Math.hypot(dx, dy * 1.6) || 1;
      if (text) label(x, y, text, className, 4, m.outside ? { prefer: [dx / d_, (dy * 1.6) / d_] } : {});
    };
    const cross = "M-8 0H8M0-8V8M-4 0A4 4 0 1 0 4 0A4 4 0 1 0-4 0";
    for (const m of overlays.probes || []) mark(m, cross, [m.label, Number.isFinite(m.value) ? `${formatValue(m.value)} ${m.unit || field?.unit || ""}` : null].filter(Boolean).join(": "));
    for (const m of overlays.markers || []) mark(m, "M0-7L7 0L0 7L-7 0Z", m.label || "");
    if (field && fieldOpts.extrema) {
      for (const [at, name, v, shape] of [[field.max_at, "Max", field.max, "M0-7L6 5H-6Z"], [field.min_at, "Min", field.min, "M0 7L6-5H-6Z"]]) {
        if (at) mark({ at, outside: true }, shape, `${name} ${formatValue(v, field.max - field.min)} ${raised(field.unit)}`);
      }
    }
    if (mesh) {
      const nodes = mesh.nodes || mesh.nodes_m, outlines = mesh.outlines || mesh.edges || mesh.triangles || [];
      for (const w of worstOf(mesh)) {
        const e = outlines[w];
        if (e) mark({ at: [0, 1].map((k) => e.reduce((s, n) => s + nodes[n][k], 0) / e.length) }, "M0 0", "Worst element", "wb-label wb-worst");
      }
    }
    if (pick?.mode === "coordinate") {
      if (pick.points.length > 1) out.push(`<path class="wb-path" d="${path(pick.points.map((p) => [p.x_m, p.y_m]))}"/>`);
      for (const p of pick.points) mark({ at: [p.x_m, p.y_m] }, cross, `${formatLength(p.x_m, unit)}, ${formatLength(p.y_m, unit)}`);
      if (pick.cursor) mark({ at: pick.cursor }, "M-12 0H12M0-12V12", "");
    }
    const placed = labelLayout(labels, { width: T.width, height: T.height, blocked }), shown = placed.filter((l) => l.visible);
    omitted = placed.filter((l) => l.object && !l.visible).length;
    for (const l of shown) {
      if (!l.leader) continue;
      // the leader ends at the near side of its label, not under the text
      const near = ([px, py]) => [Math.min(Math.max(px, l.left), l.left + l.w), Math.min(Math.max(py, l.top), l.top + l.h)];
      const far = (p) => { const q = near(p); return Math.hypot(p[0] - q[0], p[1] - q[1]); };
      // it starts at the nearest place of its boundary, so that it crosses as little as possible
      const from = (l.ends || []).reduce((a, b) => (far(b) < far(a) - 1 ? b : a), [l.x, l.y]), [x, y] = near(from);
      out.push(`<line class="wb-leader" x1="${n1(from[0])}" y1="${n1(from[1])}" x2="${n1(x)}" y2="${n1(y)}"/>`);
    }
    for (const l of shown) {
      if (!l.object) { out.push(words(l, l.left + l.w / 2)); continue; }
      const d_ = iconPath(l.icon);
      out.push(`<g class="wb-tag${selected === l.object ? " sel" : ""}${l.state}" data-object="${esc(l.object)}" data-testid="wb-label-${esc(l.object)}"><title>${esc(l.title)}</title><rect class="wb-tag-box" x="${n1(l.left)}" y="${n1(l.top)}" width="${n1(l.w)}" height="${n1(l.h)}" rx="4"/>${d_ ? `<g transform="translate(${n1(l.left + 3)} ${n1(l.top + 2)}) scale(0.54)"><path class="wb-mk" d="${d_}" stroke="${l.tone}" style="stroke-width:2.4"/></g>` : ""}${words(l, l.left + (l.w + 14) / 2)}</g>`);
    }
    if (d && visibility.dimensions && !field) out.push(paintDimensions(d, shown));
    if (box) out.push(`<rect class="wb-box${box.x1 < box.x0 ? " touching" : ""}" x="${n1(Math.min(box.x0, box.x1))}" y="${n1(Math.min(box.y0, box.y1))}" width="${n1(Math.abs(box.x1 - box.x0))}" height="${n1(Math.abs(box.y1 - box.y0))}"/>`);
    if (!d && !field && !mesh) out.push(`<text class="wb-empty" x="${n1(T.width / 2)}" y="${n1(T.height / 2)}">Nothing to draw yet</text>`);
    svg.setAttribute("viewBox", `0 0 ${T.width} ${T.height}`);
    svg.innerHTML = out.join("");
    if (current) svg.setAttribute("aria-activedescendant", `${uid}-${current.dim}-${current.tag}`);
    else svg.removeAttribute("aria-activedescendant");
  }

  /** The conditions on their targets. Coincident ones are stacked outward, each with its own marks. */
  function paintSymbols(d, out, label, blocked, inView) {
    const list = shownSymbols(), tones = levelTones(drawing?.symbols), lanes = new Map();
    for (const c of d.curves) for (const s of stations(c.points.map((p) => worldToScreen(T, ...p)), 14, 60)) if (inView(s)) blocked.push({ left: s.x - 3, top: s.y - 3, w: 6, h: 6 });
    for (const s of list) {
      const info = typeInfo(s.kind), tone = s.active === false ? "#7b8b97" : tones[s.object] || info.tone || "#193044";
      const quiet = isQuiet(s), state = `${s.active === false ? " inactive" : ""}${quiet ? " quiet" : ""}${visibility.changed.includes(s.object) ? " changed" : ""}`;
      let anchor = null, best = -1;
      for (const tag of s.tags || []) {
        const e = d[KEY[s.dim]]?.find((v) => v.tag === tag);
        if (!e) continue;
        let marks = "", hit = "";
        if (s.dim === 1) {
          const points = e.points.map((p) => worldToScreen(T, ...p)), side = outward(e), base = lanes.get(tag) || 0;
          lanes.set(tag, base + (LANE[info.mark] || 8) + 3);
          marks = edgeMarks(info.mark, points, { out: side, sign: s.sign ?? null, base, tone });
          hit = `<path class="wb-hit" d="${path(e.points)}" style="stroke-width:${2 * (base + 9)}"/>`;
          const seen = stations(points, 10, 200).filter(inView), top = base + (LANE[info.mark] || 8);
          for (const p of stations(points, 16, 60)) if (inView(p)) { const h = base + top; blocked.push({ left: p.x + (side * p.ty * h) / 2 - 8, top: p.y - (side * p.tx * h) / 2 - 8, w: 16, h: 16 }); }
          if (seen.length > best) {
            best = seen.length;
            const p = seen[seen.length >> 1] || { x: points[0][0], y: points[0][1], tx: 1, ty: 0 };
            const off = (q) => [q.x + side * q.ty * top, q.y - side * q.tx * top], [x, y] = off(p);
            anchor = { x, y, prefer: [side * p.ty, -side * p.tx], ends: seen.map(off) };
          }
        } else if (s.dim === 2) {
          const ring = e.loops.flat().map((p) => worldToScreen(T, ...p)), xs = ring.map((p) => p[0]), ys = ring.map((p) => p[1]);
          const box_ = [Math.max(0, Math.min(...xs)), Math.max(0, Math.min(...ys)), Math.min(T.width, Math.max(...xs)), Math.min(T.height, Math.max(...ys))];
          if (box_[2] > box_[0] && box_[3] > box_[1]) marks = areaMarks(box_, (x, y) => insideLoops(e.loops, ...screenToWorld(T, x, y)), tone);
          const at = worldToScreen(T, ...e.center_m);
          if (!anchor) anchor = { x: at[0], y: at[1] + Math.min(26, (box_[3] - box_[1]) / 2), prefer: [0, 1] };
        } else {
          const [x, y] = worldToScreen(T, e.x, e.y);
          marks = `<circle class="wb-mk" cx="${n1(x)}" cy="${n1(y)}" r="7" stroke="${tone}" style="stroke-width:3"/>`;
          if (!anchor) anchor = { x, y: y - 8, prefer: [0, -1] };
        }
        out.push(`<g class="wb-symbol${state}${selected === s.object ? " sel" : ""}" data-object="${esc(s.object)}" data-kind="${esc(s.kind)}" data-testid="wb-symbol-${esc(s.object)}"><title>${esc(s.label || s.kind)}${s.active === false ? " (inactive)" : ""}</title>${hit}${marks}</g>`);
      }
      if (!anchor || !visibility.labels || quiet) continue;
      const lines = sideLines(s, selected === s.object ? 48 : 26, anchor.prefer[0]), text = lines.join(" · ");
      label(anchor.x, anchor.y, text, "wb-label", selected === s.object ? 3.5 : visibility.changed.includes(s.object) ? 3 : s.dim === 2 ? 0.9 : 1,
        { lines, w: labelWidth(lines), h: 2 + 16 * lines.length, object: s.object, icon: info.icon, tone, prefer: anchor.prefer, ends: anchor.ends, state, title: s.label || s.kind });
    }
  }

  /** Material and depth inside each part, only where the text fits in the part itself. */
  function paintMaterials(d, label) {
    for (const p of drawing.parts || []) {
      const tags = drawing.entities?.[p.object]?.tags || [];
      const s = d.surfaces.filter((v) => tags.includes(v.tag)).sort((a, b) => (b.area_m2 || 0) - (a.area_m2 || 0))[0];
      if (!s || !p.material) continue;
      const lines = [[p.material, p.value].filter(Boolean).join(" · "), ...(p.depth ? [`${p.depth} deep`] : [])];
      const [x, y] = worldToScreen(T, ...s.center_m), w = Math.max(...lines.map((t) => t.length)) * 6.9 + 10, h = 18 * lines.length + 10;
      const inside = (dy) => [[-1, -1], [1, -1], [-1, 1], [1, 1], [0, 0], [-0.5, 0], [0.5, 0]].every(([i, j]) => insideLoops(s.loops, ...screenToWorld(T, x + (i * w) / 2, y + dy + (j * h) / 2)));
      const quarter = 0.28 * ((d.bbox_m || [0, 0, 0, 0])[3] - (d.bbox_m || [0, 0, 0, 0])[1]) * T.scale * T.sy;
      const spots = [0, -quarter, quarter].filter(inside).map((dy) => [x - w / 2, y + dy - 8.5 * lines.length]);
      if (spots.length) label(x, y, lines.join(" · "), "wb-label wb-material", 0.5, { lines, w, h: 17 * lines.length, spots });
    }
  }

  /** Overall width and height with their end marks, clear of the labels already placed. */
  function paintDimensions(d, shown) {
    const b = d.bbox_m;
    if (!b || !(b[2] > b[0]) || !(b[3] > b[1])) return "";
    const [x0, y1] = worldToScreen(T, b[0], b[1]), [x1, y0] = worldToScreen(T, b[2], b[3]);
    const text = (x, y, value, turn = "") => `<text class="wb-label wb-dim-text" x="${n1(x)}" y="${n1(y)}"${turn}>${esc(value)}</text>`;
    const was = visibility.before?.bbox_m;
    const size = (k) => { const now = formatLength(b[k + 2] - b[k], unit), then = was ? formatLength(was[k + 2] - was[k], unit) : now; return then === now ? now : `${now} (was ${then})`; };
    const over = (l) => l.left < x1 && l.left + l.w > x0, low = y1 - y0 < 44, room = low ? 12 : 0, beside = (l) => l.top < y1 + room && l.top + l.h > y0 - room;
    const y = Math.min(y0 - 26, ...shown.filter((l) => over(l) && l.top + l.h <= y0 + 2).map((l) => l.top - 9));
    let x = Math.min(x0 - 26, ...shown.filter((l) => beside(l) && l.left + l.w <= x0 + 2).map((l) => l.left - 9));
    let html = "";
    if (y > 18 && x0 >= 0 && x1 <= T.width) html += `<path class="wb-dim" d="M${n1(x0)} ${n1(y - 5)}V${n1(y + 5)}M${n1(x1)} ${n1(y - 5)}V${n1(y + 5)}M${n1(x0)} ${n1(y)}H${n1(x1)}"/>${text((x0 + x1) / 2, y - 5, size(0))}`;
    // at the left; at the right when a label leaves no room there
    const right = Math.max(x1 + 34, ...shown.filter((l) => beside(l) && l.left >= x1 - 2).map((l) => l.left + l.w + 22));
    if (x <= (low ? 70 : 18) && right < T.width - 6) x = right;
    if (x > (low ? 70 : 18) && y0 >= 0 && y1 <= T.height) {
      const m = (y0 + y1) / 2;
      html += `<path class="wb-dim" d="M${n1(x - 5)} ${n1(y0)}H${n1(x + 5)}M${n1(x - 5)} ${n1(y1)}H${n1(x + 5)}M${n1(x)} ${n1(y0)}V${n1(y1)}"/>${low ? text(x - 12 - 3.4 * size(1).length, m + 4, size(1)) : text(x - 5, m, size(1), ` transform="rotate(-90 ${n1(x - 5)} ${n1(m)})"`)}`;
    }
    return html ? `<g class="wb-dims" data-testid="wb-dimensions">${html}</g>` : "";
  }

  /* ---------------- chrome */

  /** One line per kind of condition that is drawn now, with the icon of the Explorer. */
  function symbolKey() {
    const seen = new Map();
    const off = hidden();
    for (const s of shownSymbols()) {
      if (off.size && !visibleDrawing()?.[KEY[s.dim]]?.some((e) => s.tags.includes(e.tag))) continue;
      const info = typeInfo(s.kind), key = s.active === false ? "off" : info.word;
      if (!seen.has(key)) seen.set(key, s.active === false ? ["suppressed", "Suppressed: not applied", "#7b8b97"] : [info.icon, info.word, info.tone]);
    }
    const kinds = new Set(shownSymbols().map((s) => s.kind));
    const notes = [visibility.before?.curves?.length ? "Dashed gray outline: the saved revision." : "", ["heat_flux", "heat_flow"].some((k) => kinds.has(k)) ? "Arrows point into the part for heat put in." : "", new Set(Object.values(levelTones(drawing?.symbols))).size > 1 ? "Red and blue edges: higher and lower set temperature." : "",
      omitted ? `${omitted} label${omitted === 1 ? "" : "s"} left out: zoom in or select the condition.` : ""].filter(Boolean);
    if (!seen.size) return "";
    return `<strong>Conditions</strong><ul class="wb-key" data-testid="wb-symbol-legend">${[...seen.values()].map(([name, word, tone]) => `<li data-icon="${name}" data-tone="${tone}"><svg class="wb-key-ico" viewBox="0 0 24 24" aria-hidden="true" style="color:${tone}"><use href="#tfea-${name}"/></svg>${esc(word)}</li>`).join("")}</ul>${notes.map((t) => `<small>${t}</small>`).join("")}`;
  }

  function paintLegend() {
    const groups = !field && !vectors && coloring?.legend && drawing?.surfaces?.length ? coloring.groups : null;
    const conditions = drawing ? symbolKey() : "";
    legend.hidden = !field && !vectors && !groups?.length && !conditions;
    // without a color scale the key is a short strip below, and the drawing takes the full width
    root.classList.toggle("wb-key-below", !field && !vectors);
    if (legend.hidden) return;
    let html = groups ? `<strong>${esc(coloring.title)}</strong><ul class="wb-key" data-testid="wb-color-legend">${groups.map((g, i) => `<li><i class="wb-swatch wb-part-${i % 6}"></i>${esc(g.label)}</li>`).join("")}</ul>` : "";
    if (field) {
      const { min, max } = range(), bands = contourBands(min, max, fieldOpts.levels), name = fieldOpts.colormap || "viridis";
      const rgb = (t) => `rgb(${colorAt(t, name).join(",")})`;
      const pos = (v) => (bands.flat ? 50 : (100 * (v - min)) / (max - min));
      const stops = bands.flat ? [`${rgb(0.5)} 0% 100%`]
        : fieldOpts.banded ? Array.from({ length: bands.count }, (_, i) => `${rgb(bands.mid(i))} ${pos(bands.edges[i])}% ${pos(bands.edges[i + 1])}%`)
          : Array.from({ length: 21 }, (_, i) => `${rgb(i / 20)} ${5 * i}%`);
      const every = Math.max(1, Math.ceil(bands.count / 10));
      const ticks = bands.flat ? [max] : bands.edges.filter((_, i) => i % every === 0 || i === bands.count);
      const clipped = [field.min < min - 1e-12 * Math.abs(min) ? "values below the scale take its lowest color" : "", field.max > max + 1e-12 * Math.abs(max) ? "values above the scale take its highest color" : ""].filter(Boolean);
      html = `<strong>${esc(raised(field.label || field.quantity))}</strong>${String(field.label || "").includes(`[${field.unit}]`) ? "" : `<span>${esc(raised(field.unit))}</span>`}
<div class="wb-bar-row"><i style="background:linear-gradient(to top, ${stops.join(", ")})" aria-hidden="true"></i>
<ol aria-label="${fieldOpts.banded ? "Band levels" : "Scale levels"}, ${esc(field.unit)}">${ticks.slice().reverse().map((v) => `<li>${esc(formatValue(v, max - min))}</li>`).join("")}</ol></div>
<small data-testid="wb-extrema">min ${esc(formatValue(field.min, field.max - field.min))} · max ${esc(formatValue(field.max, field.max - field.min))} ${esc(raised(field.unit))}</small>
${bands.flat ? "<small>uniform field</small>" : fieldOpts.banded ? `<small data-testid="wb-bands">${bands.count} bands${fieldOpts.smooth !== false ? ", lines at the levels" : ", one color per triangle"}</small>` : `<small data-testid="wb-bands">Continuous colors${fieldOpts.smooth !== false ? "" : ", one per triangle"}</small>`}
${clipped.map((c) => `<small>${c}</small>`).join("")}
${field.simplified ? `<small>simplified for display${field.reason ? `: ${esc(field.reason)}` : ""}</small>` : ""}`;
    }
    html += conditions;
    if (vectorNote) html += `<small data-testid="wb-vector-note">${esc(vectorNote)}</small>`;
    if (legend.innerHTML !== html) legend.innerHTML = html;
  }

  function paintChrome() {
    const stretched = T.sx !== 1 || T.sy !== 1;
    const [h, v] = drawing?.axisymmetric ? ["r", "z"] : ["x", "y"];
    const notes = [drawing?.stale && drawing.surfaces?.length ? "Out of date: the last geometry that could be built" : "", stretched ? `Display stretched ${h} x${trim(T.sx)}, ${v} x${trim(T.sy)} – not to scale` : "", ...(visibility.notes || [])].filter(Boolean);
    badge.hidden = !notes.length;
    badge.textContent = notes.join(" · ");
    pickbar.hidden = !pick;
    if (pick) {
      const n = pick.mode === "coordinate" ? pick.points.length : pick.tags.length;
      const noun = pick.mode === "coordinate" ? "point" : NOUN[pick.dim].toLowerCase();
      const coordinate = pick.mode === "coordinate";
      q('[data-testid="wb-pick-remove-last"]').hidden = !(coordinate && pick.multi && n);
      q('[data-testid="wb-pick-clear"]').hidden = !(!coordinate && pick.multi && n);
      for (const el of root.querySelectorAll(".wb-pick-snap")) el.hidden = !coordinate;
      q(".wb-pick-name").hidden = !(pick.onName && !coordinate);
      const count = pickbar.firstElementChild, text = `${n} ${noun}${n === 1 ? "" : "s"} picked${pick.filter ? ` (${pick.filter} only)` : ""}`;
      if (count.textContent !== text) count.textContent = text;
    }
  }

  function render() {
    frame = 0;
    if (T.width < 2) return;
    const raster = dirtyRaster;
    dirtyRaster = false;
    if (raster) paintRaster();
    paintSvg();
    paintLegend();
    paintChrome();
  }

  /* ---------------- picking */

  /* ---------------- picture */

  const SVG_STYLE = ["fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity", "stroke-dasharray", "stroke-linecap", "stroke-linejoin",
    "opacity", "display", "visibility", "paint-order", "font-family", "font-size", "font-weight", "font-style", "text-anchor", "dominant-baseline"];

  /** The drawing as a standalone SVG: the page's style sheets do not travel, so styles are copied. */
  function styledSvg(width, height) {
    const copy = svg.cloneNode(true), from = [svg, ...svg.querySelectorAll("*")], to = [copy, ...copy.querySelectorAll("*")];
    from.forEach((node, i) => {
      const style = win.getComputedStyle(node);
      to[i].setAttribute("style", SVG_STYLE.map((p) => `${p}:${style.getPropertyValue(p)}`).join(";"));
    });
    copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    copy.setAttribute("viewBox", `0 0 ${T.width} ${T.height}`);
    copy.setAttribute("width", String(width));
    copy.setAttribute("height", String(height));
    return new win.XMLSerializer().serializeToString(copy);
  }

  /** The legend beside the drawing: part or material swatches, or the color scale of a field. */
  function drawLegend(ctx, x) {
    const text = (value, tx, ty, bold = false) => {
      ctx.fillStyle = "#14222e";
      ctx.font = `${bold ? 700 : 400} 12.5px sans-serif`;
      ctx.fillText(value, tx, ty);
    };
    let y = 22;
    const wide = Math.max(150, Math.ceil(legend.getBoundingClientRect().width)) - 32;
    const heads = [...legend.querySelectorAll(":scope > strong, :scope > span, .wb-key li")];
    // with a field its scale comes first and the conditions follow it
    const later = field ? heads.filter((e) => e.dataset.icon || e.textContent === "Conditions") : [];
    const item = (e) => {
      const swatch = e.querySelector("i");
      if (e.tagName !== "LI") text(e.textContent, x, y, e.tagName === "STRONG");
      else if (swatch) {
        ctx.fillStyle = win.getComputedStyle(swatch).backgroundColor;
        ctx.fillRect(x, y - 10, 12, 12);
        ctx.strokeStyle = "#4a5d6b";
        ctx.strokeRect(x + 0.5, y - 9.5, 11, 11);
        text(e.textContent, x + 18, y);
      } else {
        ctx.save();
        ctx.translate(x - 1, y - 12);
        ctx.scale(0.62, 0.62);
        ctx.strokeStyle = e.dataset.tone;
        ctx.lineWidth = 2;
        ctx.stroke(new win.Path2D(iconPath(e.dataset.icon)));
        ctx.restore();
        const words = e.textContent.split(" ");
        let row = "";
        for (const [i, w] of words.entries()) {
          const next = row ? `${row} ${w}` : w;
          if (row && ctx.measureText(next).width > wide) { text(row, x + 18, y); y += 15; row = w; } else row = next;
          if (i === words.length - 1) text(row, x + 18, y);
        }
      }
      y += 18;
    };
    heads.filter((e) => !later.includes(e)).forEach(item);
    if (!field) return;
    const { min, max } = range(), bands = contourBands(min, max, fieldOpts.levels), tall = Math.max(40, Math.min(240, T.height - y - 40));
    const n = bands.flat ? 1 : fieldOpts.banded ? bands.count : 64;
    for (let i = 0; i < n; i += 1) {
      const t = bands.flat ? 0.5 : fieldOpts.banded ? bands.mid(i) : (i + 0.5) / n;
      const [a, b] = fieldOpts.banded && !bands.flat ? [(bands.edges[i] - min) / (max - min), (bands.edges[i + 1] - min) / (max - min)] : [i / n, (i + 1) / n];
      ctx.fillStyle = `rgb(${colorAt(t, fieldOpts.colormap || "viridis").join(",")})`;
      ctx.fillRect(x, y + tall * (1 - b), 16, tall * (b - a) + 0.5);
    }
    const ticks = [...legend.querySelectorAll("ol li")].map((li) => li.textContent);
    ticks.forEach((value, i) => text(value, x + 22, y + 4 + (ticks.length > 1 ? (tall * i) / (ticks.length - 1) : tall / 2)));
    y += tall + 28;
    later.forEach(item);
  }

  /**
   * A PNG of the view as shown (drawing, field, labels, loads, legend and notes) at ``dpi``,
   * where 96 dpi is one picture pixel per page pixel.
   */
  async function picture(dpi = 150) {
    const ratio = dpi / 96, side = legend.hidden ? 0 : root.classList.contains("wb-key-below") ? 190 : Math.max(150, Math.ceil(legend.getBoundingClientRect().width));
    const out = doc.createElement("canvas");
    out.width = Math.round((T.width + side) * ratio);
    out.height = Math.round(T.height * ratio);
    const ctx = out.getContext("2d");
    render();
    const image = new win.Image();
    image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(styledSvg(Math.round(T.width * ratio), out.height))}`;
    await image.decode();
    pictureRatio = ratio;
    try { paintRaster(); ctx.fillStyle = "#ffffff"; ctx.fillRect(0, 0, out.width, out.height); ctx.drawImage(canvas, 0, 0); }
    finally { pictureRatio = 0; paintRaster(); }
    ctx.drawImage(image, 0, 0);
    ctx.scale(ratio, ratio);
    if (side) drawLegend(ctx, T.width + 12);
    if (!badge.hidden) { ctx.fillStyle = "#6a4a00"; ctx.font = "700 12.5px sans-serif"; ctx.fillText(badge.textContent, 10, 18); }
    return new Promise((resolve, reject) => out.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("no picture"))), "image/png"));
  }

  function paintSnap() {
    const size = q('[data-testid="wb-snap-size"]');
    const u = LENGTH_UNITS[unit] ? unit : "mm";
    q('[data-testid="wb-snap-unit"]').textContent = u;
    q('[data-testid="wb-snap-on"]').checked = pick.snap > 0;
    size.value = pick.snap > 0 ? trim(pick.snap / LENGTH_UNITS[u], 6) : "";
  }
  function readSnap() {
    if (!pick) return;
    const u = LENGTH_UNITS[unit] ? unit : "mm";
    const size = q('[data-testid="wb-snap-size"]');
    if (q('[data-testid="wb-snap-on"]').checked && !size.value.trim()) size.value = u === "mm" ? "1" : u === "m" ? "0.001" : "0.1";
    const v = Number(size.value);
    pick.snap = q('[data-testid="wb-snap-on"]').checked && v > 0 ? v * LENGTH_UNITS[u] : 0;
  }

  function addresses(dim, tag) {
    const order = ["part", "load", "contact", "stream", "selection", "geometry"];
    const rank = (a) => { const i = order.indexOf(a.split(":")[0]); return i < 0 ? order.length : i; };
    return Object.entries(drawing?.entities || {}).filter(([, e]) => e.dim === dim && e.tags.includes(tag)).map(([a]) => a).sort((a, b) => rank(a) - rank(b));
  }

  function endPick() {
    pick = null;
    box = null;
    focus = -1;
    q('[data-testid="wb-set-name"]').value = "";
    request();
  }
  const picked = () => (pick.mode === "coordinate" ? pick.points.slice() : pick.tags.slice());
  function finishPick() {
    if (!pick) return;
    const done = pick.onFinish, value = picked();
    endPick();
    say("Picking finished");
    done?.(value);
  }
  function cancelPick() {
    if (!pick) return;
    const done = pick.onCancel;
    endPick();
    say("Picking cancelled");
    done?.();
  }
  function startPick(options = {}) {
    const { dim = 1, mode = "entities", multi = false, initial = [], filter = null, snap = 0, mesh: picks = null, onChange, onFinish, onCancel, onName = null } = options;
    cancelPick();
    pick = { dim, mode, multi, filter, snap, mesh: picks, tags: initial.slice(), points: [], cursor: null, onChange, onFinish, onCancel, onName };
    focus = -1;
    if (mode === "coordinate") paintSnap();
    svg.focus({ preventScroll: true });
    say(mode === "coordinate" ? "Pick a point. Arrow keys move the cursor, Space places it." : `Pick ${NOUN[dim].toLowerCase()}s. ${pick.tags.length} selected.`);
    request();
  }
  function change(tags, how) {
    pick.tags = applyPick(pick.tags, tags, how, pick.multi);
    say(`${pick.tags.length} selected`);
    request(!!pick.mesh);
    pick.onChange?.(pick.tags.slice(), { dim: pick.dim, count: pick.tags.length });
  }
  function place(world) {
    const [x_m, y_m] = snapPoint(world, pick.snap);
    pick.points = pick.multi ? [...pick.points, { x_m, y_m }] : [{ x_m, y_m }];
    say(`Point ${formatLength(x_m, unit)}, ${formatLength(y_m, unit)}`);
    request(false);
    const p = pick;
    p.onChange?.(p.points.slice(), { dim: 0, count: p.points.length });
    if (!p.multi && pick === p) finishPick();
  }

  /** Several conditions share the clicked place: name them all, so that any one can be chosen. */
  function offer(all, x, y) {
    const list = all.filter((a) => /^(load|contact|stream):/.test(a)).map((a) => (drawing?.symbols || []).find((s) => s.object === a)).filter(Boolean);
    chooser.hidden = list.length < 2;
    if (chooser.hidden) return;
    chooser.innerHTML = `<b>${list.length} conditions here</b>${list.map((s) => `<button type="button" data-choose="${esc(s.object)}" data-testid="wb-choose-${esc(s.object)}"><svg viewBox="0 0 24 24" aria-hidden="true"><use href="#tfea-${typeInfo(s.kind).icon}"/></svg>${esc(symbolText(s, 40))}${s.active === false ? " (off)" : ""}</button>`).join("")}`;
    const w = Math.min(280, T.width - 16), h = 30 + 30 * list.length;
    Object.assign(chooser.style, { width: `${w}px`, left: `${n1(Math.min(Math.max(8, x + 14), T.width - w - 8))}px`, top: `${n1(Math.min(Math.max(8, y + 14), Math.max(8, T.height - h - 8)))}px` });
  }

  function choose(hit, event) {
    const how = event.ctrlKey || event.metaKey ? "remove" : event.shiftKey ? "add" : "toggle";
    if (pick) { if (hit) change([hit.tag], how); return; }
    const all = hit ? addresses(hit.dim, hit.tag) : [];
    if (hit?.dim === 1) offer(all, ...(Number.isFinite(event.clientX) ? local(event) : anchorOf(drawing, 1, hit.tag) || [8, 8]));
    callbacks.onSelect?.(all[0] || null, { dim: hit?.dim ?? null, tag: hit?.tag ?? null, addresses: all, additive: event.shiftKey, subtract: !!(event.ctrlKey || event.metaKey) });
  }

  /* ---------------- pointer */

  const local = (e) => { const r = stage.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  const hitAt = (x, y) => {
    const d = visibleDrawing();
    if (pick?.mesh) return meshHit(pick.mesh, T, x, y, pick.dim);
    if (pick) return pick.mode === "coordinate" ? null : hitTest(d, T, x, y, pick.dim, 7, pick.filter);
    return (visibility.points && hitTest(d, T, x, y, 0, 6)) || hitTest(d, T, x, y, 1, 7) || hitTest(d, T, x, y, 2);
  };

  function valueAt(wx, wy) {
    if (!field) return null;
    const off = hidden();
    for (let i = 0; i < field.triangles.length; i += 1) {
      const t = field.triangles[i], p = field.nodes[t[0]], q_ = field.nodes[t[1]], r = field.nodes[t[2]];
      if ((wx < p[0] && wx < q_[0] && wx < r[0]) || (wx > p[0] && wx > q_[0] && wx > r[0]) || (wy < p[1] && wy < q_[1] && wy < r[1]) || (wy > p[1] && wy > q_[1] && wy > r[1])) continue;
      const d = (q_[0] - p[0]) * (r[1] - p[1]) - (r[0] - p[0]) * (q_[1] - p[1]);
      const l1 = ((wx - p[0]) * (r[1] - p[1]) - (r[0] - p[0]) * (wy - p[1])) / d;
      const l2 = ((q_[0] - p[0]) * (wy - p[1]) - (wx - p[0]) * (q_[1] - p[1])) / d;
      if (l1 < -1e-9 || l2 < -1e-9 || l1 + l2 > 1 + 1e-9 || partHidden(i, off)) continue;
      const v = elementValues(i, t);
      return { value: (1 - l1 - l2) * v[0] + l1 * v[1] + l2 * v[2], part: field.parts?.[field.triangle_part?.[i]] || null };
    }
    return null;
  }

  function showHover(x, y) {
    const [x_m, y_m] = screenToWorld(T, x, y);
    const hit = hitAt(x, y), at = valueAt(x_m, y_m);
    const entity = hit ? { dim: hit.dim, tag: hit.tag, name: entityName(drawing, hit.dim, hit.tag, unit) } : null;
    const changed = hover?.dim !== hit?.dim || hover?.tag !== hit?.tag;
    hover = hit;
    const value = at && Number.isFinite(at.value) ? at.value : null;
    readout.hidden = false;
    const [hn, vn] = drawing?.axisymmetric ? ["r", "z"] : ["x", "y"];
    const about = hit && !pick ? callbacks.describe?.(hit.dim, hit.tag) : null;
    readout.textContent = [`${hn} ${formatLength(x_m, unit)}, ${vn} ${formatLength(y_m, unit)}`, value === null ? null : `${formatValue(value, field.max - field.min)} ${field.unit}`, at?.part?.name, entity?.name, about].filter(Boolean).join("  ·  ");
    if (changed) request(false);
    callbacks.onHover?.({ x_m, y_m, value, unit: field?.unit ?? null, part: at?.part ?? null, entity });
  }

  let hoverAt = null, hoverFrame = 0;
  const listeners = [];
  const on = (target, type, fn, options) => { target.addEventListener(type, fn, options); listeners.push([target, type, fn, options]); };

  on(chooser, "click", (e) => {
    const address = e.target.closest("[data-choose]")?.dataset.choose;
    if (!address) return;
    chooser.hidden = true;
    svg.focus({ preventScroll: true });
    callbacks.onSelect?.(address, { dim: null, tag: null, addresses: [address], additive: false, subtract: false });
  });
  on(chooser, "keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); chooser.hidden = true; svg.focus({ preventScroll: true }); } });
  on(svg, "pointerdown", (e) => {
    chooser.hidden = true;
    svg.focus({ preventScroll: true });
    const [x, y] = local(e);
    const panning = e.button === 1 || (e.button === 0 && spaceHeld);
    if (!panning && e.button !== 0) return;
    e.preventDefault();
    if (spaceHeld) spaceUsed = true;
    drag = { x, y, lastX: x, lastY: y, panning, moved: false, id: e.pointerId, symbol: e.target.closest?.("[data-object]")?.getAttribute("data-object"), tag: !!e.target.closest?.(".wb-tag") };
    svg.setPointerCapture?.(e.pointerId);
  });
  on(svg, "pointermove", (e) => {
    const [x, y] = local(e);
    if (drag) {
      if (Math.hypot(x - drag.x, y - drag.y) > 4) drag.moved = true;
      if (drag.panning) pan(x - drag.lastX, y - drag.lastY);
      else if (drag.moved && pick && pick.mode !== "coordinate" && pick.multi) { box = { x0: drag.x, y0: drag.y, x1: x, y1: y }; request(false); }
      drag.lastX = x; drag.lastY = y;
      return;
    }
    hoverAt = [x, y];
    if (!hoverFrame) hoverFrame = win.requestAnimationFrame(() => { hoverFrame = 0; if (hoverAt) showHover(...hoverAt); });
  });
  on(svg, "pointerup", (e) => {
    const d = drag;
    drag = null;
    if (!d || d.panning) return;
    const [x, y] = local(e);
    if (box) {
      const tags = pick.mesh ? meshBox(pick.mesh, T, box, pick.dim) : boxPick(visibleDrawing(), T, box, pick.dim, { filter: pick.filter });
      box = null;
      change(tags, e.ctrlKey || e.metaKey ? "remove" : "add");
    } else if (!d.moved) {
      if (pick?.mode === "coordinate") place(screenToWorld(T, x, y));
      else if (!pick && d.symbol) {
        const hit = hitAt(x, y);
        if (hit?.dim === 1 && !d.tag) { choose(hit, e); return; } // on the boundary itself: every condition there
        callbacks.onSelect?.(d.symbol, { dim: null, tag: null, addresses: [d.symbol], additive: e.shiftKey, subtract: e.ctrlKey || e.metaKey });
      }
      else if (pick?.mode !== "box") choose(hitAt(x, y), e);
      else { const hit = hitAt(x, y); if (hit) choose(hit, e); }
    }
  });
  on(svg, "pointercancel", () => { drag = null; box = null; request(false); });
  on(stage, "pointerenter", () => { pointerOver = true; });
  on(stage, "pointerleave", () => {
    pointerOver = false;
    hoverAt = null;
    readout.hidden = true;
    if (hover) { hover = null; request(false); }
    callbacks.onHover?.(null);
  });
  on(svg, "wheel", (e) => {
    e.preventDefault();
    zoom(Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015)), ...local(e));
  }, { passive: false });
  on(svg, "mousedown", (e) => { if (e.button === 1) e.preventDefault(); });

  /* ---------------- keyboard */

  function move(step) {
    const list = walkList();
    if (!list.length) return false;
    const next = focus < 0 ? (step > 0 ? 0 : list.length - 1) : focus + step;
    if (next < 0 || next >= list.length) return false;
    focus = next;
    say(entityName(drawing, list[focus].dim, list[focus].tag));
    request(false);
    return true;
  }

  on(svg, "keydown", (e) => {
    const coordinate = pick?.mode === "coordinate";
    const arrow = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    let used = true;
    if (arrow && e.altKey) pan(-40 * arrow[0], -40 * arrow[1]);
    else if (arrow && coordinate) {
      const [cx, cy] = pick.cursor || [T.cx, T.cy];
      const k = e.shiftKey ? 5 : 1;
      const stepX = pick.snap > 0 ? pick.snap : 10 / (T.scale * T.sx), stepY = pick.snap > 0 ? pick.snap : 10 / (T.scale * T.sy);
      pick.cursor = snapPoint([cx + arrow[0] * stepX * k, cy - arrow[1] * stepY * k], pick.snap);
      say(`Cursor ${formatLength(pick.cursor[0])}, ${formatLength(pick.cursor[1])}`);
      request(false);
    } else if (arrow) {
      const step = arrow[0] + arrow[1], n = walkList().length;
      if (!move(step) && n) { focus = step > 0 ? -1 : n; move(step); }
    } else if (e.key === "Tab" && !coordinate && !leaving) used = move(e.shiftKey ? -1 : 1); // past either end, focus leaves
    else if (e.key === "+" || e.key === "=") zoom(1.25);
    else if (e.key === "-") zoom(0.8);
    else if (e.key === "0" || ((e.key === "f" || e.key === "F") && !e.ctrlKey && !e.metaKey)) fit();
    else if (e.key === "Enter" && pick) { if (coordinate && !pick.multi) place(pick.cursor || [T.cx, T.cy]); else finishPick(); }
    else if (e.key === "Enter") { const c = walkList()[focus]; if (c) choose(c, e); else used = false; }
    else if (e.key === "Escape") { if (pick) cancelPick(); else { focus = -1; leaving = true; say("Press Tab to leave the canvas"); request(false); } }
    else used = false;
    if (e.key !== "Escape" && e.key !== "Tab") leaving = false;
    if (used) { e.preventDefault(); e.stopPropagation(); }
  });
  // Space is a pan modifier while held and a toggle when released unused
  const engaged = () => pointerOver || doc.activeElement === svg;
  // F fits also while the pointer is over the drawing and the focus is elsewhere
  on(win, "keydown", (e) => {
    if ((e.key !== "f" && e.key !== "F") || e.ctrlKey || e.metaKey || !pointerOver || doc.activeElement === svg) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName)) return;
    e.preventDefault();
    fit();
  });
  // Enter and Esc end a pick from anywhere except a text field
  on(win, "keydown", (e) => {
    if (!pick || e.defaultPrevented || (e.key !== "Enter" && e.key !== "Escape") || doc.activeElement === svg) return;
    if (/^(INPUT|TEXTAREA|SELECT|BUTTON|SUMMARY)$/.test(e.target?.tagName)) return;
    e.preventDefault();
    if (e.key === "Escape") cancelPick(); else finishPick();
  });
  on(win, "keydown", (e) => {
    if (e.code !== "Space" || !engaged() || /^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(e.target?.tagName)) return;
    e.preventDefault();
    if (!e.repeat) { spaceHeld = true; spaceUsed = false; stage.classList.add("panning"); }
  });
  on(win, "keyup", (e) => {
    if (e.code !== "Space" || !spaceHeld) return;
    spaceHeld = false;
    stage.classList.remove("panning");
    if (spaceUsed || doc.activeElement !== svg) return;
    if (pick?.mode === "coordinate") place(pick.cursor || [T.cx, T.cy]);
    else { const c = walkList()[focus]; if (c) choose(c, e); }
  });
  on(win, "blur", () => { spaceHeld = false; stage.classList.remove("panning"); });
  on(q('[data-testid="wb-pick-finish"]'), "click", finishPick);
  on(q('[data-testid="wb-pick-cancel"]'), "click", cancelPick);
  on(q('[data-testid="wb-pick-remove-last"]'), "click", () => {
    if (!pick?.points.length) return;
    pick.points = pick.points.slice(0, -1);
    say(`${pick.points.length} points`);
    request(false);
    pick.onChange?.(pick.points.slice(), { dim: 0, count: pick.points.length });
  });
  on(q('[data-testid="wb-pick-clear"]'), "click", () => { if (pick) change(pick.tags.slice(), "remove"); });
  on(q('[data-testid="wb-snap-on"]'), "change", readSnap);
  on(q('[data-testid="wb-snap-size"]'), "input", () => { q('[data-testid="wb-snap-on"]').checked = !!q('[data-testid="wb-snap-size"]').value.trim(); readSnap(); });
  const createSet = () => {
    const name = q('[data-testid="wb-set-name"]').value.trim();
    if (!pick?.onName || !name || !pick.tags.length) return;
    pick.onName(name, pick.tags.slice(), pick.dim);
  };
  on(q('[data-testid="wb-set-create"]'), "click", createSet);
  on(q('[data-testid="wb-set-name"]'), "keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); createSet(); } });

  const observer = win.ResizeObserver ? new win.ResizeObserver(() => resize()) : null;
  observer?.observe(stage);
  resize();

  return {
    setDrawing(d) { if (targetsOf(d) !== targetsOf(drawing)) chooser.hidden = true; drawing = d; sides = new WeakMap(); focus = -1; hover = null; ensureFit(); request(); },
    setField(f, opts = {}) {
      const was = !!field;
      field = f || null;
      fieldOpts = opts;
      if (was !== !!field && autoFit && fitted) fit();
      ensureFit();
      request();
    },
    setMesh(m) { mesh = m || null; ensureFit(); request(); },
    setVectors(v, { scale = 1 } = {}) { vectors = v || null; vectorScale = scale; request(); },
    setOverlays(o) { overlays = o || {}; request(false); },
    select(address, entities = []) {
      selected = address || null;
      codes = entities.length > 0;
      const list = entities.length ? entities : drawing?.entities?.[address] ? [drawing.entities[address]] : [];
      selectedSet = new Set(list.flatMap((e) => (e.tags || [e.tag]).map((t) => `${e.dim}:${t}`)));
      request(false);
    },
    setVisibility(v) {
      const before = JSON.stringify(visibility);
      visibility = { ...visibility, ...v };
      if (before === JSON.stringify(visibility)) return;
      focus = -1;
      if (autoFit && fitted) fit(); // the margins follow what is drawn
      request();
    },
    /** Display length unit of the readout and the pick marks ("m", "mm", "in"). */
    setUnits(length) { unit = LENGTH_UNITS[length] ? length : null; request(false); },
    /** {title, legend, groups: [{label, tags}], names: {tag: part name}} or null. */
    setColoring(next) { coloring = next; request(false); },
    get picking() { return pick ? { dim: pick.dim, mode: pick.mode, tags: pick.tags.slice() } : null; },
    startPick,
    finishPick,
    cancelPick,
    fit,
    zoom: (f) => zoom(f),
    setExaggeration(sx = 1, sy = 1) {
      setView(makeTransform({ ...T, sx, sy }));
      if (autoFit) fit();
    },
    getTransform: () => ({ ...T }),
    picture,
    setTransform(t) { fitted = true; autoFit = false; setView(makeTransform({ ...T, ...t, width: T.width, height: T.height })); },
    resize,
    destroy() {
      observer?.disconnect();
      if (frame) win.cancelAnimationFrame(frame);
      if (hoverFrame) win.cancelAnimationFrame(hoverFrame);
      frame = -1; // no further frames
      for (const [target, type, fn, options] of listeners) target.removeEventListener(type, fn, options);
      root.remove();
    },
  };
}
