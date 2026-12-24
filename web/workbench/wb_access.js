/**
 * Pure HTML of the assistant pane (3C, UX-02): the plain status sentence, the request card,
 * proposals of typed changes and prepared exports. No tool names or codes appear here; they
 * stay in the Agent Inspector. All text is escaped.
 */

import { btn, esc } from "./study_views.js";
import { revName } from "./rev.js";

const list = (xs) => [xs ?? []].flat();
const textOf = (x) => (typeof x === "string" ? x : x?.text || x?.message || [x?.subject, x?.value, x?.unit].filter((v) => v !== undefined && v !== null).join(" "));

/** "Rev2 · run-1a2b (baseline)" for one run of the study. */
export function runName(id, runs, role = "") {
  const r = (runs || []).find((x) => x.run_id === id);
  return `${revName(r?.revision)} · ${id}${role ? ` (${role})` : ""}`;
}
const runNames = (ids, runs) => ids.map((id, i) => runName(id, runs, ids.length === 2 ? (i ? "comparison" : "baseline") : "")).join(", ");

/** What the assistant can access now, as one plain sentence. */
export function statusSentence({ chat, view }) {
  const base = "It can propose changes, look up materials, convert units and calculate film coefficients.";
  const g = chat?.grants;
  if (!g || chat.expired || !chat.conv) return `The assistant cannot see this study's data. ${base}`;
  const can = [g.plan && "read the study plan", g.model && "read the model", g.mesh && "generate the inspection mesh", g.prepare && "prepare a run and read job status",
    g.results?.length && `read the results of ${runNames(g.results, view?.runs)}`].filter(Boolean);
  return `The assistant may ${can.join(", ")} ${chat.revision ? `of saved ${revName(chat.revision)}` : `of ${revName(0)}`}${g.once ? ", for one question only" : ""}. It cannot save, approve or start a job.`;
}

/** Plain words of what one need covers. */
export function needLines(need, runs, view) {
  const rev = view.study.saved_revision;
  return [
    need.includes("plan") && "Read the study plan: objective, next step and the kept readings of the runs you share.",
    need.includes("model") && `Read saved ${revName(rev)}: geometry, materials, loads and mesh settings.`,
    need.includes("mesh") && `Generate an inspection mesh of saved ${revName(rev)} and read its element quality. The saved model does not change and no solve starts.`,
    need.includes("prepare") && `Prepare a run of saved ${revName(rev)} for your decision and read job status. Only you can start it.`,
    need.includes("results") && (runs.length ? `Read the stored results of ${runNames(runs, view.runs)}.` : "Read stored results. There is no verified result yet, so this cannot be allowed now."),
  ].filter(Boolean);
}

/**
 * The assistant asked for access: what is asked, where the data would go, for how long and at
 * what cost. Nothing is granted until one of the two Allow buttons is chosen.
 */
export function requestCardHtml({ request, view, path, state }) {
  const need = list(request.need), runs = list(request.runs).map((r) => (typeof r === "string" ? r : r.run_id));
  const offline = path?.key === "offline_fixture";
  const lines = needLines(need, runs, view);
  const body = `<ul class="sx-plain" data-testid="sx-request-need">${lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
    ${request.reason ? `<p class="sub">Why: ${esc(request.reason)}</p>` : ""}`;
  if (state === "declined") return `<div class="sx-request done" data-testid="sx-request" data-state="declined"><b>You declined.</b> Nothing was shared.${body}</div>`;
  if (state === "ended") return `<div class="sx-request done" data-testid="sx-request" data-state="ended"><b>This request has ended without an answer.</b> Nothing was shared.${body}</div>`;
  if (state === "granted") return `<div class="sx-request done" data-testid="sx-request" data-state="granted"><b>You allowed this.</b>${body}</div>`;
  const rev = view.study.saved_revision;
  const off = need.includes("results") && !runs.length ? "disabled" : "";
  return `<div class="sx-request" data-testid="sx-request" data-state="pending"><b>The assistant asks for access</b> <span class="sx-tag stale">Pending · nothing granted</span>${body}
    <dl class="sx-terms"><dt>Data goes to</dt><dd>${offline ? "Nowhere: the offline scripted assistant runs on this computer." : esc(`${path?.label || "the selected remote provider"}; you confirm the destination before anything is sent.`)}</dd>
    <dt>Ends</dt><dd>“Once”: after your next question. “Within ${revName(rev)}”: when you save, transfer or close the study, or revoke it.</dd>
    <dt>Cost</dt><dd>${offline ? "None." : "Provider charges may apply to your account."}</dd></dl>
    <div class="row">${btn("request-once", "Allow once", { cls: "p", id: "sx-allow-once", attrs: off })}${btn("request-session", `Allow within ${revName(rev)}`, { id: "sx-allow-request", attrs: off })}${btn("request-decline", "Decline", { id: "sx-decline" })}</div></div>`;
}

/** A proposal of typed changes: purpose, changes, assumptions, issues and one main action. */
export function changesCardHtml({ proposal: p, state, note = "" }) {
  const id = esc(p.proposal_id);
  const block = (title, xs, cls = "sx-changes") => (xs.length ? `<div class="sx-caps">${title}</div><ul class="${cls}">${xs.join("")}</ul>` : "");
  const body = `<p>${esc(p.purpose || "Proposed changes")}</p>${block("Changes", list(p.changes).map((c) => `<li>${esc(textOf(c))}</li>`))}
    ${block("Assumptions", list(p.assumptions).map((a) => `<li>${esc(textOf(a))}</li>`))}${block("Notes", list(p.notes).map((a) => `<li>${esc(textOf(a))}</li>`))}
    ${block("Open issues", list(p.issues).map((i) => `<li class="${esc(i.severity || "warning")}">${esc(textOf(i))}</li>`), "sx-issues")}`;
  const n = note ? `<p data-testid="sx-proposal-note">${esc(note)}</p>` : "";
  const card = (head, extra) => `<div class="sx-prop-card" data-testid="sx-proposal-card"><b>${head}</b>${n}${extra}${btn("history-open", "Decision history", { cls: "link", attrs: `data-ref="${id}" data-about="this proposal"` })}</div>`;
  if (state === "open") return card("These changes are in your draft · not saved", `<div class="row">${btn("stage-review", "Open review", { cls: "p" })}</div>`);
  if (state === "saved") return card("You accepted and saved these changes.", "");
  if (state === "expired") return card("This proposal can no longer be used", "<p class=\"sub\">It stays readable as evidence.</p>");
  if (state === "kept") return card("You kept your draft", `<details><summary>Show the proposal</summary>${body}</details><div class="row">${btn("adopt", "Use in my draft", { attrs: `data-apid="${id}"` })}</div>`);
  return card("Proposed changes, not used yet", `${body}<div class="row">${btn("adopt", "Use in my draft", { cls: "p", id: "sx-adopt", attrs: `data-apid="${id}"` })}${btn("keep-draft", "Keep my draft", { id: "sx-keep-draft", attrs: `data-apid="${id}"` })}</div>`);
}

/** A file the assistant prepared the request for; only the owner downloads it. */
export function exportCardHtml(result, index) {
  return `<div class="sx-prop-card" data-testid="sx-op-card" data-outcome="prepared"><b>Export prepared</b><p>${esc(result?.summary || "An export is ready to download.")}</p>
    ${btn("assistant-export", "Download", { id: "sx-assistant-export", attrs: `data-index="${esc(index)}"` })}</div>`;
}

export const shownCardHtml = (result) => `<div class="sx-prop-card" data-testid="sx-op-card" data-outcome="shown">Shown in the Workbench: ${esc(result?.stage || (result?.run_id ? "stored result" : "the selected object"))}.</div>`;
