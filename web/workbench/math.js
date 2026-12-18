/**
 * Restricted, locally packaged math typesetting for assistant replies (WB-26).
 *
 * - The renderer (vendored KaTeX, see vendor/katex/README.md) is injected or lazily loaded
 *   from the local Workbench server. No CDN, network fetch, or build step.
 * - Every expression is rendered with `trust: false`, bounded size/expansion, a fresh macro
 *   table (no persistence between expressions or messages) and `throwOnError: true`.
 * - Output is checked defensively; any failure, unsupported command, oversized input or
 *   missing library degrades to escaped source with a discreet "not typeset" marker.
 * - Presentation only: callers keep the original assistant text unchanged.
 */

import { esc } from "./viewport.js";

export const MAX_MATH_SOURCE_CHARS = 3000;
export const MAX_MATH_PER_MESSAGE = 240;

let _katex = null;
let _status = "pending"; // "pending" | "ready" | "unavailable"
let _generation = 0;
let _loading = null;

const FORBIDDEN_OUTPUT = [
  /<\s*(script|style|iframe|object|embed|form|input|button|link|meta|img|a)\b/i,
  /\son[a-z]+\s*=/i,
  /\s(href|src|xlink:href|action|formaction)\s*=/i,
  /\sdata-[a-z-]*\s*=/i,
  /url\s*\(/i,
  /javascript:/i,
];

/** Inject a KaTeX-compatible module (object exposing `renderToString`). */
export function setMathRenderer(katexModule) {
  const lib = katexModule?.default ?? katexModule;
  if (lib && typeof lib.renderToString === "function") {
    _katex = lib;
    _status = "ready";
  } else {
    _katex = null;
    _status = "unavailable";
  }
  _generation += 1;
}

/** Record that the local renderer could not be loaded (fallback stays active). */
export function markMathUnavailable() {
  _katex = null;
  _status = "unavailable";
  _generation += 1;
}

export function mathRendererStatus() {
  return _status;
}

/** Increments whenever renderer availability changes (used to invalidate caches). */
export function mathGeneration() {
  return _generation;
}

/** Lazily import the vendored renderer from the local static route (browser only). */
export function loadLocalMathRenderer(url = "./vendor/katex/katex.mjs") {
  if (_status === "ready") return Promise.resolve(true);
  if (_loading) return _loading;
  _loading = import(url)
    .then((mod) => {
      setMathRenderer(mod);
      return _status === "ready";
    })
    .catch(() => {
      markMathUnavailable();
      return false;
    });
  return _loading;
}

function fallbackHtml(source, display, reason) {
  const title = esc(`Shown as source: ${reason}`);
  if (display) {
    return `<div class="md-math-fallback md-math-block" title="${title}"><span class="md-math-flag">TeX source · not typeset</span><pre class="md-math-src">${esc(source)}</pre></div>`;
  }
  return `<span class="md-math-fallback" title="${title}"><code class="md-math-src">${esc(source)}</code><span class="md-math-flag" aria-label="not typeset">TeX</span></span>`;
}

/**
 * Typeset one expression. `tex` is the body without delimiters; `source` is the original
 * text including delimiters (shown on fallback). Returns `{ ok, html, reason }`.
 */
export function renderMathExpression(tex, { display = false, source = null } = {}) {
  const original = source ?? (display ? `\\[${tex}\\]` : `\\(${tex}\\)`);
  const body = String(tex ?? "");
  if (!body.trim()) {
    return { ok: false, html: fallbackHtml(original, display, "empty expression"), reason: "empty" };
  }
  if (body.length > MAX_MATH_SOURCE_CHARS) {
    return {
      ok: false,
      html: fallbackHtml(original, display, "expression too long"),
      reason: "too_long",
    };
  }
  if (_status !== "ready" || !_katex) {
    return {
      ok: false,
      html: fallbackHtml(original, display, "math renderer unavailable"),
      reason: "unavailable",
    };
  }
  let out;
  try {
    out = _katex.renderToString(body, {
      displayMode: Boolean(display),
      throwOnError: true,
      trust: false,
      strict: "ignore",
      maxSize: 20,
      maxExpand: 300,
      output: "htmlAndMathml",
      macros: {},
      globalGroup: false,
    });
  } catch {
    return {
      ok: false,
      html: fallbackHtml(original, display, "unsupported or invalid expression"),
      reason: "parse_error",
    };
  }
  if (typeof out !== "string" || FORBIDDEN_OUTPUT.some((re) => re.test(out))) {
    return {
      ok: false,
      html: fallbackHtml(original, display, "renderer output rejected"),
      reason: "rejected_output",
    };
  }
  const wrapped = display
    ? `<div class="md-math md-math-block">${out}</div>`
    : `<span class="md-math md-math-inline">${out}</span>`;
  return { ok: true, html: wrapped, reason: null };
}
