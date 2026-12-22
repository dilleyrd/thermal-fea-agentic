/**
 * Drawing of native meshes and stored temperature fields (3B).
 *
 * Input is always one server response: node coordinates [m], triangles, element ids and,
 * for a run, its stored nodal temperature [K]. Nothing is meshed, refined, sampled or
 * smoothed here: colors are the linear interpolation inside each triangle, and every number
 * shown as a result is read from the server, never from these pixels.
 * Everything except paintSource is pure and tested with Node.
 */

/** Light (cooler) to dark (hotter): one direction of lightness, readable without hue. */
export const HEAT_STOPS = [[255, 246, 208], [254, 217, 118], [253, 141, 60], [214, 39, 32], [105, 0, 32]];

export function heatColor(t) {
  const u = Math.min(1, Math.max(0, Number.isFinite(t) ? t : 0.5)) * (HEAT_STOPS.length - 1);
  const i = Math.min(HEAT_STOPS.length - 2, Math.floor(u));
  const f = u - i;
  return HEAT_STOPS[i].map((c, k) => Math.round(c + f * (HEAT_STOPS[i + 1][k] - c)));
}
export const heatCss = (stops = 10, dir = "to top") => `linear-gradient(${dir}, ${Array.from({ length: stops + 1 }, (_, i) => `rgb(${heatColor(i / stops).join(",")}) ${(100 * i) / stops}%`).join(", ")})`;

/** Position of a value on the color scale; a uniform field sits in the middle. */
export function scaleOf(range) {
  const span = range.max - range.min;
  const flat = !(span > 1e-9 * Math.max(1, Math.abs(range.max)));
  return { ...range, flat, at: (v) => (flat ? 0.5 : (v - range.min) / span) };
}

/** The scale of the drawing: shared by the compared runs, or this run's own extrema. */
export function fieldScale({ run, own, results, mode }) {
  const pair = [results?.baseline, results?.comparison].filter((r) => r?.eligible && r.field);
  if (mode !== "own" && pair.length === 2 && pair[0].run_id !== pair[1].run_id && pair.some((r) => r.run_id === run)) {
    return { min: Math.min(...pair.map((r) => r.field.T_min_K)), max: Math.max(...pair.map((r) => r.field.T_max_K)),
      shared: pair.map((r) => r.revision) };
  }
  return { min: own.min_K, max: own.max_K, shared: null };
}

/** World to viewBox at a zoom about a world point (y up, equal scale on both axes). */
export function zoomTransform(base, [x0, y0, x1, y1], width, height, view) {
  const z = view?.z || 1;
  const cx = z > 1 ? view.cx : (x0 + x1) / 2;
  const cy = z > 1 ? view.cy : (y0 + y1) / 2;
  const s = base.s * z;
  return { s, z, cx, cy, px: (x) => width / 2 + s * (x - cx), py: (y) => height / 2 - s * (y - cy),
    wx: (p) => cx + (p - width / 2) / s, wy: (p) => cy - (p - height / 2) / s };
}

/** Zoom about a viewBox point, keeping the world point under it in place. */
export function zoomAt(T, factor, px, py, width, height, bbox) {
  const z = Math.min(200, Math.max(1, T.z * factor));
  if (z === 1) return { z: 1 };
  const wx = T.wx(px), wy = T.wy(py), s = (T.s / T.z) * z;
  return clampView({ z, cx: wx - (px - width / 2) / s, cy: wy + (py - height / 2) / s }, bbox);
}
export function clampView(v, [x0, y0, x1, y1]) {
  return { ...v, cx: Math.min(x1, Math.max(x0, v.cx)), cy: Math.min(y1, Math.max(y0, v.cy)) };
}

const row = (a, i) => a.triangles[i].map((n) => a.nodes_m[n]);

/** Row of the triangle containing a world point, or -1 (points on a side belong to it). */
export function locateTriangle(a, x, y) {
  let best = -1, most = -1e-9;
  for (let i = 0; i < a.triangles.length; i += 1) {
    const [p, q, r] = row(a, i);
    if (x < Math.min(p[0], q[0], r[0]) - 1e-12 || x > Math.max(p[0], q[0], r[0]) + 1e-12 || y < Math.min(p[1], q[1], r[1]) - 1e-12 || y > Math.max(p[1], q[1], r[1]) + 1e-12) continue;
    const d = (q[0] - p[0]) * (r[1] - p[1]) - (r[0] - p[0]) * (q[1] - p[1]);
    const l1 = ((q[0] - x) * (r[1] - y) - (r[0] - x) * (q[1] - y)) / d;
    const l2 = ((r[0] - x) * (p[1] - y) - (p[0] - x) * (r[1] - y)) / d;
    const least = Math.min(l1, l2, 1 - l1 - l2);
    if (least > most) { best = i; most = least; }
  }
  return best;
}

/** What is known about one element, joined by its native element id. */
export function elementFacts(a, id) {
  const i = a.element_ids.indexOf(id);
  if (i < 0) return null;
  return { id, nodes: a.triangles[i], points_m: row(a, i), min_angle_deg: a.min_angle_deg[i], aspect_ratio: a.aspect_ratio[i],
    center_m: [0, 1].map((k) => row(a, i).reduce((s, p) => s + p[k], 0) / 3) };
}

/** Every triangle side once, so the whole mesh is one drawing path. */
export function uniqueSides(triangles) {
  const seen = new Set(), out = [];
  for (const t of triangles) {
    for (let k = 0; k < 3; k += 1) {
      const a = Math.min(t[k], t[(k + 1) % 3]), b = Math.max(t[k], t[(k + 1) % 3]);
      const key = a * 67108864 + b;
      if (!seen.has(key)) { seen.add(key); out.push([a, b]); }
    }
  }
  return out;
}

/** Fill RGBA pixels with the linear field; only pixels inside a triangle are written. */
export function rasterField(data, W, H, a, xy, scale) {
  const T = a.temperature_K;
  const lut = new Uint8Array(1024 * 3);
  for (let i = 0; i < 1024; i += 1) lut.set(heatColor(i / 1023), i * 3);
  let count = 0;
  for (const [n0, n1, n2] of a.triangles) {
    const x0 = xy[2 * n0], y0 = xy[2 * n0 + 1], x1 = xy[2 * n1], y1 = xy[2 * n1 + 1], x2 = xy[2 * n2], y2 = xy[2 * n2 + 1];
    const d = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0);
    if (d === 0) continue;
    const t0 = scale.at(T[n0]), t1 = scale.at(T[n1]), t2 = scale.at(T[n2]);
    const xa = Math.max(0, Math.ceil(Math.min(x0, x1, x2) - 0.5)), xb = Math.min(W - 1, Math.floor(Math.max(x0, x1, x2) - 0.5));
    const ya = Math.max(0, Math.ceil(Math.min(y0, y1, y2) - 0.5)), yb = Math.min(H - 1, Math.floor(Math.max(y0, y1, y2) - 0.5));
    for (let py = ya; py <= yb; py += 1) {
      for (let px = xa; px <= xb; px += 1) {
        const x = px + 0.5, y = py + 0.5;
        const l1 = ((x - x0) * (y2 - y0) - (x2 - x0) * (y - y0)) / d;
        const l2 = ((x1 - x0) * (y - y0) - (x - x0) * (y1 - y0)) / d;
        const l0 = 1 - l1 - l2;
        if (l0 < -1e-7 || l1 < -1e-7 || l2 < -1e-7) continue;
        const c = Math.min(1023, Math.max(0, Math.round((l0 * t0 + l1 * t1 + l2 * t2) * 1023))) * 3;
        const o = 4 * (py * W + px);
        data[o] = lut[c]; data[o + 1] = lut[c + 1]; data[o + 2] = lut[c + 2]; data[o + 3] = 255;
        count += 1;
      }
    }
  }
  return count;
}

/** Legend values from hottest to coolest. */
export function legendTicks(scale, n = 5) {
  if (scale.flat) return [scale.max];
  return Array.from({ length: n }, (_, i) => scale.max - ((scale.max - scale.min) * i) / (n - 1));
}
export const kelvin = (v) => (typeof v === "number" && Number.isFinite(v) ? `${(+v.toFixed(3)).toString().replace("-", "−")} K` : "—");

const sidesOf = new WeakMap();

/**
 * Draw one source on the canvas under the SVG. ``map`` gives canvas pixels for a world
 * point; ``element`` is the selected element.
 */
export function paintSource(ctx, W, H, a, map, { temperature, lines, scale, element, dpr = 1 }) {
  ctx.clearRect(0, 0, W, H);
  const xy = new Float64Array(a.nodes_m.length * 2);
  a.nodes_m.forEach(([x, y], i) => { const p = map(x, y); xy[2 * i] = p[0]; xy[2 * i + 1] = p[1]; });
  let pixels = 0;
  if (temperature) {
    const img = ctx.createImageData(W, H);
    pixels = rasterField(img.data, W, H, a, xy, scale);
    ctx.putImageData(img, 0, 0);
  }
  if (lines) {
    if (!sidesOf.has(a)) sidesOf.set(a, uniqueSides(a.triangles));
    ctx.beginPath();
    for (const [i, j] of sidesOf.get(a)) { ctx.moveTo(xy[2 * i], xy[2 * i + 1]); ctx.lineTo(xy[2 * j], xy[2 * j + 1]); }
    ctx.lineWidth = (temperature ? 0.6 : 0.9) * dpr;
    ctx.strokeStyle = temperature ? "rgba(20,34,46,.45)" : "#3d6376";
    ctx.stroke();
  }
  if (element) {
    ctx.beginPath();
    element.points_m.forEach((p, k) => { const q = map(p[0], p[1]); if (k) ctx.lineTo(q[0], q[1]); else ctx.moveTo(q[0], q[1]); });
    ctx.closePath();
    ctx.fillStyle = "rgba(242,177,59,.55)"; ctx.fill();
    ctx.lineWidth = 2.5 * dpr; ctx.strokeStyle = "#0b263c"; ctx.stroke();
  }
  return pixels;
}
