/**
 * Constrained, strictly allowlisted Markdown renderer for ThermalFEA Workbench (2B.2 B1, WB-26).
 *
 * Security invariants:
 * - All untrusted text is HTML-escaped BEFORE any inline formatting runs.
 * - Raw HTML tags, scripts, event attributes, iframes, forms, active links (<a>),
 *   remote images (<img>), executable URLs, and application data-* hooks are NEVER emitted.
 * - Supports only: headings (#..####), paragraphs with line breaks, strong (**),
 *   emphasis (*), inline code (`), fenced code (``` / ~~~), ordered/unordered lists,
 *   simple pipe tables, and math (display \[ … \] / $$ … $$, inline \( … \)).
 * - Code (fenced and inline) is parsed as literal text BEFORE math and emphasis.
 * - Math is typeset by the restricted local renderer in math.js; anything it cannot
 *   typeset stays visible as escaped source. A single `$` is always ordinary text.
 * - Malformed or truncated Markdown degrades safely to escaped plain text.
 */

import { MAX_MATH_PER_MESSAGE, mathGeneration, renderMathExpression } from "./math.js";
import { esc } from "./viewport.js";

const FENCE_RE = /^(```+|~~~+)/;
const MAX_DISPLAY_MATH_LINES = 60;

/** True when text contains display or inline math delimiters this renderer recognizes. */
export function containsMathMarkup(text) {
  return /\\\(|\\\[|\$\$/.test(String(text ?? ""));
}

function makeMathBudget() {
  return { used: 0 };
}

function typeset(tex, display, source, budget) {
  budget.used += 1;
  if (budget.used > MAX_MATH_PER_MESSAGE) {
    return renderMathExpression("", { display, source }).html; // escaped source fallback
  }
  return renderMathExpression(tex, { display, source }).html;
}

/**
 * Format inline Markdown strictly on already-escaped text.
 * Links and images are flattened to inert text (no <a> or <img> emitted).
 */
function formatInline(rawLine, budget = makeMathBudget()) {
  let s = String(rawLine ?? "");

  // 1. Protect inline code spans first so markers (math, emphasis, links) stay literal.
  const slots = [];
  const hold = (html) => {
    const idx = slots.length;
    slots.push(html);
    return `\u0000S${idx}\u0000`;
  };
  s = s.replace(/`([^`\n]+)`/g, (_m, code) => hold(`<code>${esc(code)}</code>`));

  // 2. Inline math \( … \) and single-line $$ … $$ (a lone `$` is never math).
  s = s.replace(/\\\((.+?)\\\)/g, (m, tex) => hold(typeset(tex, false, m, budget)));
  s = s.replace(/\$\$(.+?)\$\$/g, (m, tex) => hold(typeset(tex, false, m, budget)));

  // 3. Neutralize Markdown images and links -> inert plain text (never emits <img>/<a>).
  s = s.replace(/!\[([^\]]*)\]\([^)]*\)/g, (_m, alt) => {
    const cleanAlt = String(alt || "").trim();
    return cleanAlt ? `[image omitted: ${cleanAlt}]` : "[image omitted]";
  });
  s = s.replace(/\[([^\]]+)\]\(([^)]*)\)/g, (_m, label) => String(label));

  // 4. Escape all remaining HTML characters so raw tags/attributes can NEVER execute.
  s = esc(s);

  // 5. Strong (**text**) and emphasis (*text*) — non-greedy, single-line safe.
  s = s.replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^\w*])\*([^*\n]+?)\*(?!\*)/g, "$1<em>$2</em>");

  // 6. Restore protected code and math islands.
  s = s.replace(/\u0000S(\d+)\u0000/g, (_m, i) => slots[Number(i)] || "");
  return s;
}

function splitTableRow(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map((cell) => cell.trim());
}

function isTableSeparator(line) {
  if (!line || !line.includes("|")) return false;
  const cells = splitTableRow(line);
  if (cells.length < 2) return false;
  return cells.every((c) => /^:?-{3,}:?$/.test(c));
}

function parseTableAlignments(sepLine) {
  return splitTableRow(sepLine).map((c) => {
    const left = c.startsWith(":");
    const right = c.endsWith(":");
    if (right && !left) return "num";
    if (left && right) return "center";
    return "";
  });
}

/**
 * Try to read a display-math block starting at `lines[i]`.
 * Returns `{ html, next }` or null when the block is unclosed/invalid (then the caller
 * renders the lines as ordinary escaped text).
 */
function readDisplayMath(lines, i, budget) {
  const first = lines[i].trim();
  let open;
  let close;
  if (first.startsWith("\\[")) {
    open = "\\[";
    close = "\\]";
  } else if (first.startsWith("$$")) {
    open = "$$";
    close = "$$";
  } else {
    return null;
  }
  const collected = [];
  let rest = first.slice(open.length);
  for (let j = i; j < lines.length && j < i + MAX_DISPLAY_MATH_LINES; j += 1) {
    const seg = j === i ? rest : lines[j];
    const segTrim = seg.trimEnd();
    const idx = segTrim.indexOf(close);
    if (idx >= 0) {
      const after = segTrim.slice(idx + close.length).trim();
      if (after) return null; // trailing prose after the closer: leave as text
      collected.push(segTrim.slice(0, idx));
      const tex = collected.join("\n");
      const source = [lines[i].trim(), ...lines.slice(i + 1, j + 1).map((l) => l.trimEnd())]
        .join("\n")
        .trim();
      return { html: typeset(tex, true, j === i ? first : source, budget), next: j + 1 };
    }
    collected.push(seg);
    rest = "";
  }
  return null;
}

function isBlockStart(curTrim, lines, i) {
  return (
    FENCE_RE.test(curTrim) ||
    curTrim.startsWith("\\[") ||
    curTrim.startsWith("$$") ||
    /^#{1,4}\s+/.test(curTrim) ||
    /^[-*]\s+/.test(curTrim) ||
    /^\d+\.\s+/.test(curTrim) ||
    (curTrim.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
  );
}

function renderUncached(rawText) {
  const input = String(rawText ?? "").replace(/\r\n?/g, "\n");
  if (!input.trim()) return "";

  const budget = makeMathBudget();
  const lines = input.split("\n");
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code blocks -> inert escaped <pre><code>, whitespace preserved, never executed.
    const fence = FENCE_RE.exec(trimmed);
    if (fence) {
      const marker = fence[1][0].repeat(3);
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith(marker)) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length && lines[i].trim().startsWith(marker)) i += 1;
      out.push(`<pre class="md-code"><code>${esc(codeLines.join("\n"))}</code></pre>`);
      continue;
    }

    // Display math \[ … \] or $$ … $$ (possibly spanning lines).
    if (trimmed.startsWith("\\[") || trimmed.startsWith("$$")) {
      const dm = readDisplayMath(lines, i, budget);
      if (dm) {
        out.push(dm.html);
        i = dm.next;
        continue;
      }
      out.push(`<p class="md-p">${formatInline(line, budget)}</p>`);
      i += 1;
      continue;
    }

    // Headings (# to ####), scaled to the assistant pane
    const hMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (hMatch) {
      const level = hMatch[1].length;
      const tag = level <= 2 ? "h4" : level === 3 ? "h5" : "h6";
      out.push(`<${tag} class="md-h md-h${level}">${formatInline(hMatch[2], budget)}</${tag}>`);
      i += 1;
      continue;
    }

    // Pipe table: header line + separator line (| --- | --- |)
    if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const headers = splitTableRow(line);
      const aligns = parseTableAlignments(lines[i + 1]);
      i += 2;
      const bodyRows = [];
      while (i < lines.length) {
        const rowLine = lines[i].trim();
        if (!rowLine || !rowLine.includes("|")) break;
        bodyRows.push(splitTableRow(lines[i]));
        i += 1;
      }
      const headHtml = headers
        .map((cell, idx) => {
          const cls = aligns[idx] ? ` class="${aligns[idx]}"` : "";
          return `<th${cls}>${formatInline(cell, budget)}</th>`;
        })
        .join("");
      const bodyHtml = bodyRows
        .map((cells) => {
          const tds = headers
            .map((_h, idx) => {
              const cls = aligns[idx] ? ` class="${aligns[idx]}"` : "";
              return `<td${cls}>${formatInline(cells[idx] ?? "", budget)}</td>`;
            })
            .join("");
          return `<tr>${tds}</tr>`;
        })
        .join("");
      out.push(
        `<div class="md-table-wrap"><table class="md-table"><thead><tr>${headHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></div>`,
      );
      continue;
    }

    // Unordered list (- or *)
    if (/^[-*]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
        items.push(`<li>${formatInline(lines[i].trim().replace(/^[-*]\s+/, ""), budget)}</li>`);
        i += 1;
      }
      out.push(`<ul class="md-list">${items.join("")}</ul>`);
      continue;
    }

    // Ordered list (1. 2. ...)
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(`<li>${formatInline(lines[i].trim().replace(/^\d+\.\s+/, ""), budget)}</li>`);
        i += 1;
      }
      out.push(`<ol class="md-list">${items.join("")}</ol>`);
      continue;
    }

    // Paragraph (coalesce consecutive plain lines, preserving intentional line breaks)
    const paraLines = [];
    while (i < lines.length) {
      const cur = lines[i];
      const curTrim = cur.trim();
      if (!curTrim || isBlockStart(curTrim, lines, i)) break;
      paraLines.push(formatInline(cur, budget));
      i += 1;
    }
    if (paraLines.length) {
      out.push(`<p class="md-p">${paraLines.join("<br>")}</p>`);
    } else {
      out.push(`<p class="md-p">${formatInline(line, budget)}</p>`);
      i += 1;
    }
  }

  return out.join("");
}

// Presentation cache: unchanged replies are not re-typeset on every poll/render.
const _cache = new Map();
const CACHE_MAX = 96;

/**
 * Render a constrained, safe Markdown subset to allowlisted HTML markup.
 */
export function renderSafeMarkdown(rawText) {
  const key = `${mathGeneration()}\u0001${String(rawText ?? "")}`;
  const hit = _cache.get(key);
  if (hit !== undefined) return hit;
  const html = renderUncached(rawText);
  _cache.set(key, html);
  if (_cache.size > CACHE_MAX) _cache.delete(_cache.keys().next().value);
  return html;
}
