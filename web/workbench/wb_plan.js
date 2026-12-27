/**
 * The study plan in the Assistant panel (3F): objective, next step and kept readings, the
 * assistant's suggestion beside them, and a preview of what the next request would carry.
 * The plan stays with the study over saves. It gives no permission: sharing is chosen anew,
 * and the server decides what a request may contain. All text is escaped.
 */

import { btn, esc } from "./study_views.js";
import { revChange, revName } from "./rev.js";

const list = (xs) => [xs ?? []].flat();
/** Entries under "Study objective"; the others stand under "Next step". */
const OBJECTIVE = ["question", "quantity", "criterion", "assumptions"];
const HINT = {
  question: "What do you want to find out?", quantity: "Which result answers it?", criterion: "How will you decide?",
  assumptions: "What do you take as given?", next_step: "What comes next?", decision: "What is yours to decide?",
  discrepancy: "Where do the objective and the model differ?",
};

export const noPlan = () => ({ edit: null, skip: [], busy: false, error: "", context: null, contextKey: "", contextOpen: false, contextBusy: false });

const who = (f) => (f.by === "assistant" ? "suggested by the assistant" : f.edited_from ? "engineer, edited from a suggestion" : "engineer");
const sourceLink = (source, id) => (source?.question_id ? btn("history-open", "Source", { cls: "link", id, attrs: `data-ref="${esc(source.question_id)}" title="Show the question and the original reply"` }) : "");

/** "Written at Rev2. Check it again"; what changed since stands once above the entries. */
const shortNote = (note) => note.split(": ")[0].replace(/\.?$/, ".");

function entry(f, off) {
  const check = f.note ? `<p class="sx-recheck" data-testid="sx-plan-note-${esc(f.key)}" title="${esc(f.note)}">${esc(shortNote(f.note))} ${btn("plan-confirm", "Still valid", { cls: "link", id: `sx-plan-confirm-${esc(f.key)}`, attrs: `data-field="${esc(f.key)}"${off}` })}</p>` : "";
  return `<div class="sx-plan-entry" data-testid="sx-plan-${esc(f.key)}" data-by="${esc(f.by)}"><p>${f.key === "next_step" ? "" : `<span class="sx-plan-label">${esc(f.label)}</span> `}${esc(f.text)}</p>
    <small class="sub">${esc(who(f))} · ${revName(f.revision)} ${sourceLink(f.source || f.edited_from, `sx-plan-source-${esc(f.key)}`)}</small>${check}</div>`;
}

function reading(o, off) {
  const ids = o.runs.map((r) => r.run_id).join(",");
  return `<li data-testid="sx-plan-reading">${esc(o.text)} ${btn("plan-reading", "Open in Evaluate", { cls: "link", attrs: `data-runs="${esc(ids)}"` })} ${btn("plan-remove", "Remove", { cls: "link", attrs: `data-id="${esc(o.id)}" aria-label="Remove this reading from the plan"${off}` })}
    ${o.note ? `<p class="sx-recheck">${esc(o.note)}</p>` : ""}</li>`;
}

function suggestionHtml(s, labels, skip, off) {
  if (!s) return "";
  const keep = s.keep?.loads?.length ? `<p>Keep the heat rate at ${esc(s.keep.loads.join(", "))}. ThermalFEA reads it from the stored results.</p>` : "";
  return `<div class="sx-plan-suggest" data-testid="sx-plan-suggestion"><b>The assistant suggests for the plan</b> <small class="sub">${revName(s.revision)} ${sourceLink(s.source, "sx-plan-suggest-source")}</small>
    ${s.late ? `<p class="sx-recheck">It was written at ${revName(s.revision)}, before the latest save.</p>` : ""}
    ${Object.entries(s.fields).map(([k, text]) => `<label class="sx-check"><input type="checkbox" data-sx-plan-use="${esc(k)}" data-testid="sx-plan-use-${esc(k)}"${skip.includes(k) ? "" : " checked"}> <span><b>${esc(labels[k] || k)}</b><br>${esc(text)}</span></label>`).join("")}${keep}
    <div class="row">${btn("plan-use", "Use in the plan", { cls: "p", id: "sx-plan-use", attrs: off })}${btn("plan-dismiss", "Dismiss", { id: "sx-plan-dismiss", attrs: off })}</div>
    <small class="sub">This changes the plan only. It saves no revision, starts nothing and gives no permission.</small></div>`;
}

function editHtml(edit, labels, busy) {
  return `<div data-testid="sx-plan-edit">${Object.keys(labels).map((k) => `<label class="sx-plan-field">${esc(labels[k])}<textarea rows="2" maxlength="1200" data-sx-plan="${esc(k)}" data-testid="sx-plan-edit-${esc(k)}" placeholder="${esc(HINT[k] || "")}">${esc(edit[k] || "")}</textarea></label>`).join("")}
    <p class="sub">An empty field is removed. The plan is yours: changing it saves no revision and makes no result out of date.</p>
    <div class="row">${btn("plan-save", "Keep plan", { cls: "p", id: "sx-plan-save", attrs: busy ? "disabled" : "" })}${btn("plan-cancel", "Cancel", { id: "sx-plan-cancel" })}</div></div>`;
}

/** Entries that are not sent, grouped by the reason. */
function withheldHtml(rows, bullets) {
  return [...new Set(rows.map((r) => r.reason))].map((why) => {
    const mine = rows.filter((r) => r.reason === why);
    return `<p>${esc(why)}</p>${bullets(mine.map((r) => (r.label === "Kept reading" ? `Reading ${esc(r.text)}` : esc(r.label))))}`;
  }).join("");
}

/** What the next request would carry, as the server would build it now. */
export function contextHtml(c, { active, busy, error } = {}) {
  if (error) return `<p class="sx-note" role="alert" data-testid="sx-context-error">${esc(error)}</p>`;
  if (!c) return `<p class="sub" role="status">${busy ? "Reading…" : ""}</p>`;
  const runs = list(c.runs).map((r) => `${revName(r.revision)}${r.role ? ` (${r.role})` : ""}`);
  const bullets = (xs) => `<ul class="sx-plain">${xs.map((x) => `<li>${x}</li>`).join("")}</ul>`;
  return `<div data-testid="sx-context"><p>${active ? "This is allowed now." : "Nothing is shared yet. This shows what the ticked choices below would send."}</p>
    <dl class="sx-terms"><dt>Study</dt><dd>${c.revision ? `saved ${revName(c.revision)}` : `${revName(0)}, nothing saved yet`}</dd>
    <dt>Runs</dt><dd>${runs.length === 2 ? esc(`${runs[0]} → ${runs[1]}`) : runs.length ? esc(runs[0]) : "none"}</dd>
    <dt>Can use</dt><dd>${esc(list(c.powers).join("; ") || "propose changes for your review")}</dd></dl>
    <div class="sx-caps">From the plan</div>${c.plan?.text ? `<pre class="sx-context-text" data-testid="sx-context-plan">${esc(c.plan.text)}</pre>` : '<p class="sub" data-testid="sx-context-plan">Nothing of the plan is sent.</p>'}
    ${c.plan?.withheld?.length ? `<div class="sx-caps">Stays here</div><div data-testid="sx-context-withheld">${withheldHtml(c.plan.withheld, bullets)}</div>` : ""}
    <div class="sx-caps">Never in this request</div>${bullets(list(c.not_sent).map(esc))}
    <details><summary>Fixed line about the study</summary><pre class="sx-context-text">${esc(c.header)}</pre></details><p class="sub">${esc(c.note)}</p></div>`;
}

/** The card. ``ui`` is this page's own state (:func:`noPlan`), ``plan`` the server's view. */
export function planHtml({ plan, ui, revision, readOnly = false, active = false }) {
  if (!plan) return "";
  const off = readOnly || ui.busy ? " disabled" : "";
  const problem = plan.problem ? `<p class="sx-note" role="alert">${esc(plan.problem)}</p>` : "";
  const error = ui.error ? `<p class="sx-note" role="alert" data-testid="sx-plan-error">${esc(ui.error)}</p>` : "";
  const context = `<div>${btn("plan-context", `${ui.contextOpen ? "▾" : "▸"} Context for next request`, { cls: "link", id: "sx-plan-context", attrs: `aria-expanded="${ui.contextOpen}"` })}${ui.contextOpen ? contextHtml(ui.context, { active, busy: ui.contextBusy, error: ui.contextError }) : ""}</div>`;
  if (ui.edit) return `<section class="sx-card sx-plan" data-testid="sx-plan-card" aria-label="Study objective"><h3>Study objective</h3>${error}${editHtml(ui.edit, plan.labels, ui.busy)}</section>`;
  const part = (keys) => plan.fields.filter((f) => keys.includes(f.key)).map((f) => entry(f, off)).join("");
  const goal = part(OBJECTIVE), next = part(Object.keys(plan.labels).filter((k) => !OBJECTIVE.includes(k)));
  const rows = [...plan.observations].reverse().map((o) => reading(o, off)), ul = (xs) => `<ul class="sx-plan-readings">${xs.join("")}</ul>`;
  const kept = rows.length ? `<h3>Completed readings</h3>${ul(rows.slice(0, 2))}${rows.length > 2 ? `<details data-testid="sx-plan-older"><summary>${rows.length - 2} earlier</summary>${ul(rows.slice(2))}</details>` : ""}` : "";
  const why = [...new Set(plan.fields.filter((f) => f.note).map((f) => f.note.split("Check it again: ")[1]))];
  const changed = why.length ? `<p class="sx-recheck" data-testid="sx-plan-changed">Some entries should be checked again. ${why.map((w) => esc(w.charAt(0).toUpperCase() + w.slice(1))).join(" ")}</p>` : "";
  const written = plan.fields.length > 0 || plan.observations.length > 0;
  // limits and design cases are edited in Evaluate, Cases; the card only names them
  const limits = plan.limit_texts?.length ? `<p class="sub" data-testid="sx-plan-limits">Limits, version ${esc(plan.limits.version)}: ${esc(plan.limit_texts.join("; "))}.${plan.cases.length ? ` Design cases: ${esc(plan.cases.map((c) => `${c.name} (${revName(c.revision)})`).join(", "))}.` : ""}</p>` : "";
  const blank = !written ? `<p class="sub" data-testid="sx-plan-empty">${revision ? "No objective is recorded for this study." : "Write what you want to find out."} The assistant can also suggest one. It stays with the study when you save.</p>` : "";
  return `<section class="sx-card sx-plan" data-testid="sx-plan-card" aria-label="Study objective and next step"><div class="row"><h3 class="grow">Study objective</h3>${btn("plan-edit", written ? "Edit" : "Write", { cls: "link", id: "sx-plan-edit-btn", attrs: `${off}${plan.problem ? " disabled" : ""}` })}</div>
    ${problem}${error}${blank}${changed}${goal}${limits}${next ? `<h3>Next step</h3>${next}` : ""}${kept}${suggestionHtml(plan.suggestion, plan.labels, ui.skip, off)}${context}</section>`;
}

/** "Rev1 → Rev2" of a kept reading, for messages. */
export const readingOf = (runs) => (runs.length === 2 ? revChange(runs[0].revision, runs[1].revision) : revName(runs[0]?.revision));

export function createPlan(ctx) {
  const { S, api } = ctx;
  const ui = () => S.plan;

  /** The capabilities in force, or the ticked ones when nothing is allowed. */
  function grants() {
    const g = S.chat.grants;
    if (S.chat.conv && !S.chat.expired && !S.chat.used) return { active: !!g, grants: g || null };
    const w = S.want, any = w.plan || w.model || w.mesh || w.prepare || w.runs.length;
    return { active: false, grants: any ? { plan: w.plan, model: w.model, mesh: w.mesh, prepare: w.prepare, results: ctx.orderOf(w.runs) } : null };
  }

  /** Read the preview again when what it depends on has changed. */
  async function loadContext() {
    const u = ui();
    if (!u.contextOpen || !S.view || S.leaseLost) return;
    const g = grants().grants;
    const key = JSON.stringify([S.view.study.handle, S.view.study.saved_revision, g, S.view.plan]);
    if (u.contextKey === key) return;
    Object.assign(u, { contextKey: key, contextBusy: true, contextError: "" });
    const res = await ctx.studyApi("plan/context", g ? { grants: g } : {});
    if (S.plan !== u || u.contextKey !== key) return;
    Object.assign(u, { contextBusy: false, context: res.ok ? res.data : null, contextError: res.ok ? "" : res.data.error || "The preview could not be read." });
    ctx.render();
  }

  async function change(body, done) {
    const u = ui();
    if (u.busy) return false;
    Object.assign(u, { busy: true, error: "" });
    ctx.render();
    const res = await ctx.studyApi("plan", body);
    if (S.plan !== u) return false;
    u.busy = false;
    if (res.ok) { S.view = { ...S.view, plan: res.data.plan }; done?.(u); } else u.error = res.data.error || "The plan was not changed.";
    ctx.render();
    if (S.inspector.open) ctx.history.load();
    return res.ok;
  }

  /** The assistant may have suggested something: read the plan only, never the draft. */
  async function refresh() {
    let res = await ctx.studyApi("state");
    if (res.status === 0) { await new Promise((done) => setTimeout(done, 500)); res = await ctx.studyApi("state"); } // a lost reply would hide the suggestion
    if (res.ok && S.view) { S.view = { ...S.view, plan: res.data.plan }; ctx.render(); }
  }

  return {
    refresh, loadContext,
    html: () => planHtml({ plan: S.view?.plan, ui: ui(), revision: S.view?.study?.saved_revision, readOnly: S.leaseLost, active: grants().active }),
    typed: (key, value) => { if (ui().edit) ui().edit[key] = value; },
    choose: (key, on) => { ui().skip = on ? ui().skip.filter((k) => k !== key) : [...ui().skip, key]; ctx.render(); },
    act: {
      "plan-edit": () => { ui().edit = Object.fromEntries(S.view.plan.fields.map((f) => [f.key, f.text])); ui().error = ""; ctx.render(); document.querySelector('[data-sx-plan="question"]')?.focus(); },
      "plan-cancel": () => { ui().edit = null; ui().error = ""; ctx.render(); },
      "plan-save": () => {
        const old = Object.fromEntries(S.view.plan.fields.map((f) => [f.key, f.text]));
        const fields = Object.fromEntries(Object.entries(ui().edit).filter(([k, v]) => v.trim() !== (old[k] || "")));
        if (!Object.keys(fields).length) { ui().edit = null; return ctx.render(); }
        return change({ action: "set", fields }, (u) => { u.edit = null; });
      },
      "plan-confirm": (d) => change({ action: "confirm", field: d.field }),
      "plan-use": () => {
        const s = S.view.plan.suggestion;
        return change({ action: "use", suggestion_id: s.suggestion_id, fields: Object.keys(s.fields).filter((k) => !ui().skip.includes(k)) }, (u) => { u.skip = []; });
      },
      "plan-dismiss": () => change({ action: "dismiss", suggestion_id: S.view.plan.suggestion.suggestion_id }, (u) => { u.skip = []; }),
      "plan-remove": (d) => change({ action: "remove", observation_id: d.id }),
      "plan-keep": async (d) => {
        const ids = d.runs.split(",");
        const ok = await change({ action: "keep", run_ids: ids, load: d.load, ...(ids.length === 2 && d.pair ? { pair: JSON.parse(d.pair) } : {}) });
        ctx.banner(ok ? `<span data-testid="sx-plan-kept">Kept in the plan: heat rate at ${esc(d.load)}.</span>` : `The reading was not kept. ${esc(ui().error)}`, ok ? "ok" : "error");
      },
      "plan-context": () => { ui().contextOpen = !ui().contextOpen; ui().contextKey = ""; ctx.render(); },
    },
  };
}
