// Reading saved pictures of the two-plate fixture (100 x 40 mm, joint at 50 mm) pixel by pixel.
// The regions come from the model geometry; nothing here uses the drawing code of the page.
import { deflateSync, inflateSync, crc32 } from "node:zlib";

/** Size and content of an 8-bit RGB(A) PNG: pixels unlike the corner, and distinct colors. */
export function decode(bytes) {
  const width = bytes.readUInt32BE(16), height = bytes.readUInt32BE(20), step = bytes[25] === 6 ? 4 : 3;
  const data = [];
  for (let at = 8; at < bytes.length; at += 12 + bytes.readUInt32BE(at)) if (bytes.toString("ascii", at + 4, at + 8) === "IDAT") data.push(bytes.subarray(at + 8, at + 8 + bytes.readUInt32BE(at)));
  const raw = inflateSync(Buffer.concat(data)), row = width * step, px = Buffer.alloc(row * height);
  for (let y = 0; y < height; y += 1) {
    const filter = raw[y * (row + 1)];
    for (let x = 0; x < row; x += 1) {
      const a = x >= step ? px[y * row + x - step] : 0, b = y ? px[(y - 1) * row + x] : 0, c = x >= step && y ? px[(y - 1) * row + x - step] : 0;
      const pa = Math.abs(b - c), pb = Math.abs(a - c), pc = Math.abs(a + b - 2 * c);
      const guess = [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][filter];
      px[y * row + x] = (raw[y * (row + 1) + 1 + x] + guess) & 255;
    }
  }
  const colors = new Set();
  let inked = 0, dark = 0, red = 0;
  for (let i = 0; i < px.length; i += step) {
    const color = px.readUIntBE(i, 3);
    colors.add(color);
    if (color !== px.readUIntBE(0, 3)) inked += 1;
    if (px[i] < 90 && px[i + 1] < 110 && px[i + 2] < 130) dark += 1;
    if (px[i] > 140 && px[i + 1] < 110 && px[i + 2] < 90) red += 1; // the fixed temperature glyphs and lines
  }
  // letters: dark pixels that are part of no long line, so that a drawing fitted larger adds none
  const isDark = (x, y) => { const i = y * row + x * step; return px[i] < 90 && px[i + 1] < 110 && px[i + 2] < 130; };
  let letters = 0;
  for (let y = 0; y < height; y += 1) for (let x = 0; x < width; x += 1) {
    if (!isDark(x, y)) continue;
    let h = 1, v = 1;
    for (let k = x - 1; k >= 0 && h < 16 && isDark(k, y); k -= 1) h += 1;
    for (let k = x + 1; k < width && h < 16 && isDark(k, y); k += 1) h += 1;
    for (let k = y - 1; k >= 0 && v < 16 && isDark(x, k); k -= 1) v += 1;
    for (let k = y + 1; k < height && v < 16 && isDark(x, k); k += 1) v += 1;
    if (h < 16 && v < 16) letters += 1;
  }
  return { px, step, letters, width, height, inked: inked / (width * height), dark, red, colors: colors.size };
}

/** An 8-bit PNG of the pixels, without row filters. */
export function encode(px, width, height, step) {
  const raw = Buffer.alloc((width * step + 1) * height);
  for (let y = 0; y < height; y += 1) px.copy(raw, y * (width * step + 1) + 1, y * width * step, (y + 1) * width * step);
  const chunk = (type, data) => { const out = Buffer.alloc(data.length + 12); out.writeUInt32BE(data.length, 0); out.write(type, 4, "ascii"); data.copy(out, 8); out.writeUInt32BE(crc32(out.subarray(4, data.length + 8)), data.length + 8); return out; };
  const head = Buffer.alloc(13);
  head.writeUInt32BE(width, 0); head.writeUInt32BE(height, 4); head[8] = 8; head[9] = step === 4 ? 6 : 2;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", head), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}

/** A copy of the pixels with one box painted in one color. */
export function painted({ px, step, width, height }, [x0, y0], [x1, y1], color) {
  const out = Buffer.from(px), at = (v, most) => Math.min(most, Math.max(0, Math.round(v)));
  for (let y = at(y0, height); y < at(y1, height); y += 1) for (let x = at(x0, width); x < at(x1, width); x += 1) color.forEach((c, k) => { out[(y * width + x) * step + k] = c; });
  return out;
}

const far = (a, b) => Math.max(...[0, 1, 2].map((i) => Math.abs(a[i] - b[i])));
/** First and last color of the maps of the page, as matplotlib publishes them. */
const MAPS = { viridis: [[68, 1, 84], [253, 231, 37]], inferno: [[0, 0, 4], [252, 255, 164]], coolwarm: [[59, 76, 192], [180, 4, 38]] };

/**
 * What can be recognized in a picture of the fixture. ``to`` maps mm to picture pixels, ``ratio``
 * is picture pixels per page pixel and ``at`` the page size of the drawing beside its legend.
 */
export function features({ px, step, width, height, to, ratio, at }) {
  const rgb = (x, y) => { const i = (Math.min(height - 1, Math.max(0, Math.round(y))) * width + Math.min(width - 1, Math.max(0, Math.round(x)))) * step; return [px[i], px[i + 1], px[i + 2]]; };
  const ground = rgb(3, 3);
  /** The middle color of a 9 x 9 pixel patch, and the share of the patch that has it. */
  const patch = (x, y) => {
    const [cx, cy] = to(x, y), all = [];
    for (let j = -4; j <= 4; j += 1) for (let i = -4; i <= 4; i += 1) all.push(rgb(cx + i, cy + j));
    const mid = [0, 1, 2].map((k) => all.map((c) => c[k]).sort((a, b) => a - b)[40]);
    return { color: mid, even: all.filter((c) => far(c, mid) <= 6).length / 81 };
  };
  const part = (xs) => { const p = xs.flatMap((x) => [6, 34].map((y) => patch(x, y))), color = p[0].color; return { color, ok: p.every((q) => q.even > 0.95 && far(q.color, color) <= 3 && far(q.color, ground) >= 6) }; };
  const left = part([8, 20, 42]), right = part([58, 80, 92]);
  const dark = (c) => c[0] < 90 && c[1] < 110 && c[2] < 130, warm = (c) => c[0] > c[2] + 60 && c[0] > c[1] + 40, cool = (c) => c[2] > c[0] + 60;
  /** Share of 13 places along a line of the model that have such a pixel across it. */
  const along = (x0, y0, x1, y1, test, reach0, reach1) => {
    let hit = 0;
    for (let k = 1; k <= 13; k += 1) {
      const [x, y] = to(x0 + ((x1 - x0) * k) / 14, y0 + ((y1 - y0) * k) / 14), across = y0 === y1 ? [0, 1] : [1, 0];
      for (let d = Math.round(reach0 * ratio); d <= reach1 * ratio; d += 1) if (test(rgb(x + across[0] * d, y + across[1] * d))) { hit += 1; break; }
    }
    return Math.round((hit / 13) * 100) / 100;
  };
  // a boundary is drawn dark, or in the color of the temperature it is held at
  const line = (...e) => along(...e, (c) => dark(c) || warm(c) || cool(c), -3, 3);
  const lines = [line(0, 0, 0, 40), line(100, 0, 100, 40), line(0, 0, 100, 0), line(0, 40, 100, 40), along(50, 0, 50, 40, (c) => far(c, left.color) > 60 && far(c, right.color) > 60, -3, 3)];
  const hot = along(0, 0, 0, 40, warm, -14, -2), cold = along(100, 0, 100, 40, cool, 2, 14);
  const text = (x, y) => { const [cx, cy] = to(x, y); let n = 0; for (let j = -10 * ratio; j <= 10 * ratio; j += 1) for (let i = -40 * ratio; i <= 40 * ratio; i += 1) if (dark(rgb(cx + i, cy + j))) n += 1; return n; };
  /** Colored pixels of the thermometer beside a temperature label, outside the plate. */
  const mark = (mm, sign, test) => { const [cx, cy] = to(mm, 20); let n = 0; for (let j = -40 * ratio; j <= 40 * ratio; j += 1) for (let i = 10 * ratio; i <= 130 * ratio; i += 1) if (cx + sign * i < at.w * ratio && test(rgb(cx + sign * i, cy + j))) n += 1; return n; };
  const out = { hotLabel: mark(0, -1, warm) > 15, coldLabel: mark(100, 1, cool) > 15, left, right, partsDiffer: far(left.color, right.color) >= 6, lines, hot, cold, partText: text(25, 20) > 40 && text(75, 20) > 40 };

  // the color scale: the tallest run of saturated colors in the legend column
  const x = (at.w + 12 + 8) * ratio, full = (c) => Math.max(...c) - Math.min(...c) > 60;
  let best = [0, 0], from = -1;
  for (let y = 0; y <= height; y += 1) { const on = y < height && full(rgb(x, y)); if (on && from < 0) from = y; if (!on && from >= 0) { if (y - from > best[1] - best[0]) best = [from, y]; from = -1; } }
  const [top, end] = best;
  if (end - top < 40 * ratio) return out;
  const scale = (t) => rgb(x, Math.min(end - 2, Math.max(top + 2, end - t * (end - top))));
  const map = Object.keys(MAPS).sort((a, b) => far(scale(0), MAPS[a][0]) + far(scale(1), MAPS[a][1]) - far(scale(0), MAPS[b][0]) - far(scale(1), MAPS[b][1]))[0];
  // places near the middles of the 12 bands: a band edge is a drawn line
  const beside = (y) => { let n = 0; for (let j = -8 * ratio; j <= 8 * ratio; j += 1) for (let i = 14 * ratio; i < 60 * ratio; i += 1) if (dark(rgb(x + i, y + j))) n += 1; return n > 8; };
  const read = [4, 12.5, 21, 29, 37.5, 46, 54, 62.5, 71, 79, 87.5, 96].flatMap((mm) => [7, 33].map((y) => {
    const { color } = patch(mm, y);
    let t = 0, gap = 999, ties = [];
    for (let k = 0; k <= 200; k += 1) { const d = far(scale(k / 200), color); if (d < gap) { gap = d; ties = [k / 200]; } else if (d === gap) ties.push(k / 200); }
    t = ties.reduce((a, b) => a + b, 0) / ties.length;
    return { mm, y, color, gap, K: Math.round((300 + 100 * t) * 10) / 10, want_K: 400 - mm };
  }));
  const known = read.every((r) => r.gap <= 12);
  return { ...out, field: { scale: { map, low: scale(0), high: scale(1), top, end, ends: far(scale(0), MAPS[map][0]) <= 45 && far(scale(1), MAPS[map][1]) <= 45, texts: beside(top) && beside(end) }, worst_K: known ? Math.max(...read.map((r) => Math.abs(r.K - r.want_K))) : null, read } };
}
