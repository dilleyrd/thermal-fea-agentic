/**
 * SVG line (and bar) chart for the Evaluate stage (3C). One y axis; null values are gaps.
 *
 * spec = {title, x_label, y_label, series: [{label, x, y, x_unit, y_unit, bars?}],
 *         markers: [{x, label}], gaps: [[i0, i1]] (index ranges drawn as missing)}.
 * The pure parts (ticks, segments, SVG and table markup) touch no DOM; drawChart adds the
 * crosshair, keyboard reading, table view and resize.
 */

export const SERIES_COLORS = ["#2a78d6", "#1baa7a", "#e0a100", "#8a5cd0", "#d6453d"];
export const SERIES_DASHES = ["", "7 4", "2 3", "10 3 2 3", "14 4"];

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
const num = (v) => typeof v === "number" && Number.isFinite(v);
const r1 = (v) => Math.round(v * 10) / 10;

export function fmt(v) {
  if (!num(v)) return "—";
  const a = Math.abs(v);
  return a && (a >= 1e6 || a < 1e-3) ? v.toExponential(3) : String(+v.toPrecision(6));
}

/** Round tick values covering [lo, hi]. */
export function niceTicks(lo, hi, target = 5) {
  if (!num(lo) || !num(hi)) return [0, 1];
  if (hi < lo) [lo, hi] = [hi, lo];
  if (hi - lo <= 1e-12 * Math.max(1, Math.abs(hi))) {
    const d = Math.abs(hi) * 0.05 || 1;
    lo -= d;
    hi += d;
  }
  const raw = (hi - lo) / Math.max(1, target), p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw * (1 - 1e-9));
  const first = Math.floor(lo / step + 1e-9), last = Math.ceil(hi / step - 1e-9);
  return Array.from({ length: last - first + 1 }, (_, i) => +((first + i) * step).toPrecision(12));
}

/** Index runs of drawable points: a null, non-finite or gap index breaks the line. */
export function segments(x, y, gaps = []) {
  const out = [];
  let run = [];
  for (let i = 0; i < x.length; i += 1) {
    if (num(x[i]) && num(y[i]) && !gaps.some(([a, b]) => i >= a && i <= b)) run.push(i);
    else if (run.length) {
      out.push(run);
      run = [];
    }
  }
  if (run.length) out.push(run);
  return out;
}

export const styleOf = (i) => ({
  color: SERIES_COLORS[i % SERIES_COLORS.length],
  dash: SERIES_DASHES[(i + Math.floor(i / SERIES_COLORS.length)) % SERIES_DASHES.length],
});

const withUnit = (name, unit) => (unit && unit !== "-" ? `${name} [${unit}]` : name);

/** SVG markup plus the scales used by the crosshair. */
export function chartSvg(spec, width = 560, height = 300) {
  const series = spec.series || [];
  const xs = series.flatMap((s) => s.x.filter(num)), ys = series.flatMap((s) => s.y.filter(num));
  const bars = series.some((s) => s.bars);
  if (bars) ys.push(0);
  const pad = { l: 66, r: 14, t: spec.title ? 26 : 10, b: 40 };
  const xt = niceTicks(xs.length ? Math.min(...xs) : 0, xs.length ? Math.max(...xs) : 1, Math.max(2, Math.floor(width / 90)));
  const yt = niceTicks(ys.length ? Math.min(...ys) : 0, ys.length ? Math.max(...ys) : 1, Math.max(2, Math.floor(height / 55)));
  const x0 = xt[0], x1 = xt[xt.length - 1], y0 = yt[0], y1 = yt[yt.length - 1];
  const w = Math.max(10, width - pad.l - pad.r), h = Math.max(10, height - pad.t - pad.b);
  const px = (v) => pad.l + ((v - x0) / (x1 - x0)) * w, py = (v) => pad.t + h - ((v - y0) / (y1 - y0)) * h;
  const out = [`<svg class="wbe-svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(spec.title || spec.y_label || "Chart")}">`];
  if (spec.title) out.push(`<text class="wbe-chart-title" x="${pad.l}" y="16">${esc(spec.title)}</text>`);
  for (const v of yt) out.push(`<line class="wbe-grid" x1="${pad.l}" x2="${pad.l + w}" y1="${r1(py(v))}" y2="${r1(py(v))}"/><text class="wbe-tick" text-anchor="end" x="${pad.l - 6}" y="${r1(py(v) + 4)}">${esc(fmt(v))}</text>`);
  for (const v of xt) out.push(`<line class="wbe-grid" y1="${pad.t}" y2="${pad.t + h}" x1="${r1(px(v))}" x2="${r1(px(v))}"/><text class="wbe-tick" text-anchor="middle" x="${r1(px(v))}" y="${pad.t + h + 15}">${esc(fmt(v))}</text>`);
  out.push(`<path class="wbe-axis" d="M${pad.l} ${pad.t}V${pad.t + h}H${pad.l + w}"/>`);
  out.push(`<text class="wbe-label" text-anchor="middle" x="${r1(pad.l + w / 2)}" y="${height - 6}">${esc(spec.x_label || "")}</text>`);
  out.push(`<text class="wbe-label" text-anchor="middle" transform="translate(13 ${r1(pad.t + h / 2)}) rotate(-90)">${esc(spec.y_label || "")}</text>`);
  for (const m of spec.markers || []) {
    if (!num(m.x) || m.x < x0 || m.x > x1) continue;
    out.push(`<line class="wbe-marker" x1="${r1(px(m.x))}" x2="${r1(px(m.x))}" y1="${pad.t}" y2="${pad.t + h}"/><text class="wbe-tick" x="${r1(px(m.x) + 3)}" y="${pad.t + 11}">${esc(m.label || "")}</text>`);
  }
  series.forEach((s, i) => {
    const { color, dash } = styleOf(i);
    for (const run of segments(s.x, s.y, spec.gaps || [])) {
      if (s.bars) {
        const bw = Math.max(1, (w / Math.max(1, s.x.length)) * 0.85);
        for (const k of run) out.push(`<rect class="wbe-bar" fill="${color}" x="${r1(px(s.x[k]) - bw / 2)}" y="${r1(py(Math.max(0, s.y[k])))}" width="${r1(bw)}" height="${r1(Math.abs(py(s.y[k]) - py(0)))}"/>`);
      } else if (run.length === 1) {
        out.push(`<circle fill="${color}" cx="${r1(px(s.x[run[0]]))}" cy="${r1(py(s.y[run[0]]))}" r="3.5"/>`);
      } else {
        out.push(`<path class="wbe-line" stroke="${color}"${dash ? ` stroke-dasharray="${dash}"` : ""} d="M${run.map((k) => `${r1(px(s.x[k]))} ${r1(py(s.y[k]))}`).join("L")}"/>`);
      }
    }
  });
  out.push(`<line class="wbe-cross" data-cross x1="0" x2="0" y1="${pad.t}" y2="${pad.t + h}" visibility="hidden"/></svg>`);
  return { svg: out.join(""), px, py, x0, x1, pad, w, h };
}

export function legendHtml(spec) {
  if ((spec.series || []).length < 2) return "";
  return `<ul class="wbe-legend">${spec.series.map((s, i) => {
    const { color, dash } = styleOf(i);
    return `<li><svg width="30" height="8" aria-hidden="true"><line x1="0" y1="4" x2="30" y2="4" stroke="${color}" stroke-width="2.5" stroke-dasharray="${dash}"/></svg> ${esc(s.label)}</li>`;
  }).join("")}</ul>`;
}

/** Sorted distinct x values with each series' y at that x (null where it has none). */
export function tableRows(spec) {
  const maps = (spec.series || []).map((s) => {
    const m = new Map();
    s.x.forEach((x, i) => { if (num(x) && !m.has(x)) m.set(x, (spec.gaps || []).some(([a, b]) => i >= a && i <= b) ? null : s.y[i]); });
    return m;
  });
  const xs = [...new Set(maps.flatMap((m) => [...m.keys()]))].sort((a, b) => a - b);
  return xs.map((x) => [x, ...maps.map((m) => m.get(x) ?? null)]);
}

export function tableHtml(spec, limit = 2000) {
  const rows = tableRows(spec), s = spec.series || [];
  const head = `<tr><th>${esc(withUnit(spec.x_label || "x", s[0]?.x_unit && !String(spec.x_label).includes("[") ? s[0].x_unit : ""))}</th>${s.map((q) => `<th>${esc(withUnit(q.label, q.y_unit))}</th>`).join("")}</tr>`;
  return `<table class="wbe-table"><thead>${head}</thead><tbody>${rows.slice(0, limit).map((r) => `<tr>${r.map((v) => `<td>${esc(fmt(v))}</td>`).join("")}</tr>`).join("")}</tbody></table>${rows.length > limit ? `<p class="wbe-note">${limit} of ${rows.length} rows shown; export the chart CSV for all.</p>` : ""}`;
}

/** Text of the values nearest to data x (crosshair and keyboard readout). */
export function readoutAt(spec, x) {
  const s = spec.series || [];
  let best = null;
  for (const q of s) for (const v of q.x) if (num(v) && (best === null || Math.abs(v - x) < Math.abs(best - x))) best = v;
  if (best === null) return { x: null, text: "" };
  const parts = s.map((q) => {
    const i = q.x.indexOf(best);
    return i < 0 ? null : `${q.label}: ${fmt(q.y[i])}${num(q.y[i]) && q.y_unit && q.y_unit !== "-" ? ` ${q.y_unit}` : ""}`;
  }).filter(Boolean);
  const unit = s[0]?.x_unit ? ` ${s[0].x_unit}` : "";
  return { x: best, text: `${spec.x_label || "x"} = ${fmt(best)}${unit} · ${parts.join(" · ")}` };
}

/* ------------------------------------------------------------------ copy cells and pictures */

/** Rows of cell texts as tab-separated text; a formula-like text is not left runnable. */
export function cellText(rows) {
  const safe = (t) => {
    const v = String(t).replace(/[\t\r\n]+/g, " ");
    return /^[=@]/.test(v) || (/^[+-]/.test(v) && !/^[+-]?[\d.]/.test(v)) ? `'${v}` : v;
  };
  return rows.map((r) => r.map(safe).join("\t")).join("\n");
}

/** Mark one body cell, or with ``extend`` the block from the first marked cell to this one. */
export function selectCell(cell, extend = false) {
  const table = cell.closest("table"), rows = [...table.tBodies[0].rows];
  const at = (c) => [rows.indexOf(c.parentElement), c.cellIndex];
  const from = extend && table.anchor?.isConnected ? table.anchor : cell;
  table.anchor = from;
  const [a, b] = [at(from), at(cell)];
  rows.forEach((r, i) => [...r.cells].forEach((c, j) => c.classList.toggle("wbe-sel",
    i >= Math.min(a[0], b[0]) && i <= Math.max(a[0], b[0]) && j >= Math.min(a[1], b[1]) && j <= Math.max(a[1], b[1]))));
}

/** Copy the marked block, or the whole table with its headings; returns the number of cells. */
export async function copyCells(table) {
  if (!table) return 0;
  const all = [...table.rows].map((r) => [...r.cells]);
  const marked = all.map((r) => r.filter((c) => c.classList.contains("wbe-sel"))).filter((r) => r.length);
  const rows = (marked.length ? marked : all).map((r) => r.map((c) => c.textContent));
  const text = cellText(rows), doc = table.ownerDocument;
  try {
    await doc.defaultView.navigator.clipboard.writeText(text);
  } catch {
    const box = doc.createElement("textarea");
    box.value = text;
    doc.body.append(box);
    box.select();
    const done = doc.execCommand("copy");
    box.remove();
    if (!done) return 0;
  }
  return rows.reduce((n, r) => n + r.length, 0);
}

/** PNG bytes of an SVG ``width`` x ``height`` [px] scaled by ``scale``, with optional layers. */
export async function svgPng(svg, width, height, scale, layers = {}) {
  if (width * height * scale * scale > 40e6) throw new Error("the image would be too large; reduce the dpi");
  const image = new Image();
  image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  await image.decode();
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const g = canvas.getContext("2d");
  g.scale(scale, scale);
  g.fillStyle = "white";
  g.fillRect(0, 0, width, height);
  if (layers.under) g.drawImage(layers.under, 0, 0, layers.width, layers.height);
  g.drawImage(image, 0, 0, layers.width ?? width, layers.height ?? height);
  layers.over?.(g);
  const blob = await new Promise((done) => canvas.toBlob(done, "image/png"));
  return new Uint8Array(await blob.arrayBuffer());
}

/** Draw into ``host``; returns {redraw, destroy, toggleTable}. */
export function drawChart(host, spec) {
  const id = spec.id || "chart";
  host.innerHTML = `<div class="wbe-chart"><div class="wbe-chart-tools"><button type="button" data-testid="wbe-chart-table-${esc(id)}" aria-pressed="false">Table view</button> <button type="button" data-testid="wbe-chart-copy-${esc(id)}" data-chart-copy hidden>Copy cells</button></div>
<div class="wbe-plot" tabindex="0" data-testid="wbe-chart-plot-${esc(id)}" aria-label="Chart. Left and right arrows read values."></div>
<div class="wbe-readout" role="status" data-testid="wbe-chart-readout-${esc(id)}"></div>${legendHtml(spec)}<div class="wbe-tablewrap" hidden></div></div>`;
  const q = (s) => host.querySelector(s);
  const plot = q(".wbe-plot"), out = q(".wbe-readout"), table = q(".wbe-tablewrap"), button = q("button");
  let drawn = null, shown = false, at = null, width = 0;
  const redraw = () => {
    width = Math.max(240, Math.floor(plot.clientWidth || 560));
    drawn = chartSvg(spec, width, spec.height || 280);
    plot.innerHTML = drawn.svg;
  };
  const read = (x) => {
    const r = readoutAt(spec, x), line = plot.querySelector("[data-cross]");
    at = r.x;
    out.textContent = r.text;
    if (line && r.x !== null) {
      line.setAttribute("x1", drawn.px(r.x));
      line.setAttribute("x2", drawn.px(r.x));
      line.setAttribute("visibility", "visible");
    }
  };
  plot.addEventListener("pointermove", (e) => {
    const X = e.clientX - plot.getBoundingClientRect().left;
    read(drawn.x0 + ((X - drawn.pad.l) / drawn.w) * (drawn.x1 - drawn.x0));
  });
  plot.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const xs = tableRows(spec).map((r) => r[0]);
    const i = at === null ? (step > 0 ? -1 : xs.length) : xs.indexOf(at);
    const next = xs[Math.min(xs.length - 1, Math.max(0, i + step))];
    if (next !== undefined) read(next);
  });
  const toggleTable = () => {
    shown = !shown;
    button.setAttribute("aria-pressed", String(shown));
    table.hidden = !shown;
    plot.hidden = shown;
    table.innerHTML = shown ? tableHtml(spec) : "";
    if (copy) copy.hidden = !shown;
    if (!shown) redraw();
  };
  button.addEventListener("click", toggleTable);
  const copy = q("[data-chart-copy]");
  copy?.addEventListener("click", async () => {
    const n = await copyCells(table.querySelector("table"));
    copy.textContent = n ? `Copied ${n} cells` : "Copy failed";
  });
  table.addEventListener?.("click", (e) => {
    const cell = e.target.closest?.("td");
    if (cell) selectCell(cell, e.shiftKey);
  });
  const Observer = host.ownerDocument?.defaultView?.ResizeObserver;
  const observer = Observer ? new Observer(() => { if (!shown && Math.abs((plot.clientWidth || width) - width) > 4) redraw(); }) : null;
  observer?.observe(host);
  redraw();
  return { redraw, toggleTable, destroy() { observer?.disconnect(); host.innerHTML = ""; } };
}
