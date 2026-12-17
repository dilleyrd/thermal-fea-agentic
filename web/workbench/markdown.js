/**
 * Constrained, strictly allowlisted Markdown renderer for ThermalFEA Workbench (2B.2 B1).
 *
 * Security invariants:
 * - All untrusted text is HTML-escaped BEFORE any inline formatting runs.
 * - Raw HTML tags, scripts, event attributes, iframes, forms, active links (<a>),
 *   remote images (<img>), executable URLs, and application data-* hooks are NEVER emitted.
 * - Supports only: headings (#..####), paragraphs with line breaks, strong (**),
 *   emphasis (*), inline code (`), ordered/unordered lists, and simple pipe tables.
 * - Malformed or truncated Markdown degrades safely to escaped plain text.
 */

import { esc } from "./viewport.js";

/**
 * Format inline Markdown strictly on already-escaped text.
 * Links and images are flattened to inert text (no <a> or <img> emitted).
 */
function formatInline(rawLine) {
  let s = String(rawLine ?? "");

  // Neutralize Markdown images ![alt](url) -> inert plain label before escaping
  s = s.replace(/!\[([^\]]*)\]\([^)]*\)/g, (_m, alt) => {
    const cleanAlt = String(alt || "").trim();
    return cleanAlt ? `[image omitted: ${cleanAlt}]` : "[image omitted]";
  });

  // Neutralize Markdown links [label](url) -> inert plain label (never emits <a>)
  s = s.replace(/\[([^\]]+)\]\(([^)]*)\)/g, (_m, label) => String(label));

  // Protect inline code spans first so markers inside backticks stay literal
  const codeSlots = [];
  s = s.replace(/`([^`\n]+)`/g, (_m, code) => {
    const idx = codeSlots.length;
    codeSlots.push(`<code>${esc(code)}</code>`);
    return `\u0000CODE${idx}\u0000`;
  });

  // Escape all remaining HTML characters so raw tags/attributes can NEVER execute
  s = esc(s);

  // Strong (**text**) and emphasis (*text*) — non-greedy, single-line safe
  s = s.replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^\w*])\*([^*\n]+?)\*(?!\*)/g, "$1<em>$2</em>");

  // Restore escaped inline code spans
  s = s.replace(/\u0000CODE(\d+)\u0000/g, (_m, i) => codeSlots[Number(i)] || "");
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
 * Render a constrained, safe Markdown subset to allowlisted HTML markup.
 */
export function renderSafeMarkdown(rawText) {
  const input = String(rawText ?? "").replace(/\r\n?/g, "\n");
  if (!input.trim()) return "";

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

    // Fenced code blocks (``` ... ```) -> inert escaped <pre><code>
    if (trimmed.startsWith("```")) {
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length && lines[i].trim().startsWith("```")) i += 1;
      out.push(`<pre class="md-code"><code>${esc(codeLines.join("\n"))}</code></pre>`);
      continue;
    }

    // Headings (# to ####), scaled to the assistant pane
    const hMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (hMatch) {
      const level = hMatch[1].length;
      const tag = level <= 2 ? "h4" : level === 3 ? "h5" : "h6";
      out.push(`<${tag} class="md-h md-h${level}">${formatInline(hMatch[2])}</${tag}>`);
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
          return `<th${cls}>${formatInline(cell)}</th>`;
        })
        .join("");
      const bodyHtml = bodyRows
        .map((cells) => {
          const tds = headers
            .map((_h, idx) => {
              const cls = aligns[idx] ? ` class="${aligns[idx]}"` : "";
              return `<td${cls}>${formatInline(cells[idx] ?? "")}</td>`;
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
        items.push(`<li>${formatInline(lines[i].trim().replace(/^[-*]\s+/, ""))}</li>`);
        i += 1;
      }
      out.push(`<ul class="md-list">${items.join("")}</ul>`);
      continue;
    }

    // Ordered list (1. 2. ...)
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(`<li>${formatInline(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`);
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
      if (
        !curTrim ||
        curTrim.startsWith("```") ||
        /^#{1,4}\s+/.test(curTrim) ||
        /^[-*]\s+/.test(curTrim) ||
        /^\d+\.\s+/.test(curTrim) ||
        (curTrim.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
      ) {
        break;
      }
      paraLines.push(formatInline(cur));
      i += 1;
    }
    if (paraLines.length) {
      out.push(`<p class="md-p">${paraLines.join("<br>")}</p>`);
    } else {
      out.push(`<p class="md-p">${formatInline(line)}</p>`);
      i += 1;
    }
  }

  return out.join("");
}
