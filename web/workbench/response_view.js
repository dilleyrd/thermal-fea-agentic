// 2C.2A: Formatted response, Original response and Execution record views for one reply.
// Switching views is local presentation only: it never rewrites the answer, changes history
// or sends a request. The original is the stored safe text exactly as the model returned it.
import { esc } from "./viewport.js";

const VIEWS = new Map(); // request ID -> "formatted" | "original"

export function responseViewFor(requestId) {
  return VIEWS.get(requestId) || "formatted";
}

export function setResponseView(requestId, view) {
  if (requestId) VIEWS.set(requestId, view === "original" ? "original" : "formatted");
}

export function resetResponseViews() {
  VIEWS.clear();
}

const AVAIL = {
  present: "As returned by the model",
  empty: "The model returned an empty text",
  absent: "The model returned no text content",
  redacted: "As returned, with a secret-like value removed before storage",
  unavailable: "Not recorded",
};

/** HTML for the view switch and the inert original text of one reply. */
export function responseViewHtml(m) {
  const rec = m?.original;
  const rid = m?.trace?.request_id || "";
  if (!rec || !rid) return { switchHtml: "", originalHtml: "", view: "formatted" };
  const view = responseViewFor(rid);
  const orig = rec.original || {};
  const btn = (v, label) =>
    `<button type="button" class="resp-view-btn${view === v ? " sel" : ""}" data-resp-view="${v}" data-request-id="${esc(rid)}" aria-pressed="${view === v}">${label}</button>`;
  const switchHtml = `<div class="resp-views" role="group" aria-label="Reply views">${btn("formatted", "Formatted response")}${btn("original", "Original response")}<button type="button" class="resp-view-btn" data-action="open-question-activity" data-request-id="${esc(rid)}">Execution record ↗</button></div>`;
  const text = typeof orig.text === "string" ? orig.text : null;
  const transforms = (rec.transformations || []).length
    ? `<p class="sub">Application transformations (not model text): ${esc(rec.transformations.join("; "))}</p>`
    : "";
  const originalHtml = `<div class="resp-original" ${view === "original" ? "" : "hidden"} data-testid="original-response">
      <p class="sub">${esc(AVAIL[orig.availability] || orig.availability || "Unavailable")}${orig.bytes != null ? ` · ${orig.bytes} bytes` : ""}</p>
      ${text != null ? `<pre class="orig-text" tabindex="0">${esc(text)}</pre><button type="button" class="link" data-action="copy-original-reply" data-request-id="${esc(rid)}">Copy original</button>` : ""}
      ${transforms}
    </div>`;
  return { switchHtml, originalHtml, view };
}

/** Toggle an already rendered bubble in place (no re-render, focus stays on the button). */
export function applyResponseViewDom(bubble, view) {
  const md = bubble.querySelector(".chat-md");
  const orig = bubble.querySelector(".resp-original");
  if (md) md.hidden = view === "original";
  if (orig) orig.hidden = view !== "original";
  for (const b of bubble.querySelectorAll("[data-resp-view]")) {
    const on = b.getAttribute("data-resp-view") === view;
    b.classList.toggle("sel", on);
    b.setAttribute("aria-pressed", String(on));
  }
}
