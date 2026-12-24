/**
 * Engineering decision history in the Agent Inspector (3F): one readable sequence from the
 * request to the verified result, filtered by revision, run or object. The server joins the
 * study's own records; this module only shows them. Recorded text is inert.
 */

import { btn, esc } from "./study_views.js";
import { revName } from "./rev.js";

const pre = (text) => `<pre class="sx-hist-pre">${esc(text)}</pre>`;
const json = (x) => pre(JSON.stringify(x, null, 1));
const word = (key) => { const t = key.replace(/_/g, " "); return t.charAt(0).toUpperCase() + t.slice(1); };
const blank = (x) => x === null || x === undefined || x === "" || (Array.isArray(x) && !x.length) || (typeof x === "object" && !Array.isArray(x) && !Object.keys(x).length);

export const noHistory = () => ({ events: null, all: null, labels: {}, filter: {}, about: "", open: {}, busy: false, error: "", unreadable: 0, hasLog: true, seq: 0, every: false });

/** One kept original text with what is known about how faithful it is. */
export function originalHtml(o) {
  if (typeof o === "string") return `<p class="sub">${esc(o)}</p>`;
  if (!o) return "";
  const how = { exact: "Exactly as received.", reserialized: "Received as an object. Written out again here, so spacing may differ.", missing: "The message had none." }[o.form] || "";
  const marks = [how, o.redacted && "A credential was removed.", o.truncated && "Shortened: the original was longer."].filter(Boolean).join(" ");
  return `${o.text === null || o.text === undefined ? "" : pre(o.text)}<small class="sub">${esc(marks)}</small>`;
}

function valuesHtml(rows, labels) {
  return `<table class="sx-table" data-testid="sx-hist-values"><thead><tr><th>Object</th><th>Field</th><th>Value</th><th>Source</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${esc(r.object)}</td><td>${esc(r.field)}</td><td>${esc(r.value)}</td><td>${esc(labels[r.label] || r.label)}${r.note ? `<br><small class="sub">${esc(r.note)}</small>` : ""}</td></tr>`).join("")}</tbody></table>`;
}

function conversionsHtml(rows) {
  return `<table class="sx-table" data-testid="sx-hist-conversions"><thead><tr><th>Entered</th><th>In SI units</th><th>Value</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${esc(typeof r.given === "object" && r.given ? `${r.given.value} ${r.given.unit ?? ""}` : r.given)}</td><td>${esc(r.si)}</td><td>${esc(r.what || "")}</td></tr>`).join("")}</tbody></table>`;
}

/** The recorded facts of one entry. */
export function detailHtml(event, labels = {}) {
  const parts = Object.entries(event.details || {}).filter(([, v]) => !blank(v)).map(([k, v]) => {
    let body;
    if (k === "values" && Array.isArray(v)) body = valuesHtml(v, labels);
    else if (k === "conversions" && Array.isArray(v)) body = conversionsHtml(v);
    else if (["question", "original", "original_arguments", "original_message"].includes(k)) body = originalHtml(v);
    else if (k === "calls") body = v.map((c) => `<p><b>${esc(c.tool)}</b></p>${originalHtml(c.arguments)}`).join("");
    else if (k === "plan" && v.text) body = pre(v.text);
    else if (Array.isArray(v) && v.every((x) => typeof x === "string")) body = `<ul class="sx-plain">${v.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
    else if (typeof v === "string") body = v.includes("\n") || v.length > 300 ? pre(v) : `<p>${esc(v)}</p>`;
    else body = typeof v === "object" ? json(v) : `<p>${esc(v)}</p>`;
    return `<div class="sx-caps">${esc(word(k))}</div>${body}`;
  });
  const refs = Object.entries(event.refs || {});
  return `${parts.join("") || '<p class="sub">No further details were recorded.</p>'}${refs.length ? `<details><summary>Record identifiers</summary>${refs.map(([k, v]) => `<div class="sx-kv"><span>${esc(word(k))}</span><b class="sx-mono">${esc(v)}</b></div>`).join("")}</details>` : ""}`;
}

function eventHtml(e, { open, labels, titles, runs }) {
  const link = (id) => btn("history-go", esc(titles[id] || "an earlier entry"), { cls: "link", attrs: `data-event="${esc(id)}"` });
  const revs = e.runs.map((id) => runs.find((r) => r.run_id === id)).filter(Boolean).map((r) => revName(r.revision));
  const facts = [e.revision === null || e.revision === undefined ? "" : revName(e.revision), revs.length ? `results of ${[...new Set(revs)].join(" and ")}` : "", e.objects.map((o) => o.label).slice(0, 4).join(", ") + (e.objects.length > 4 ? ` and ${e.objects.length - 4} more` : "")].filter(Boolean).join(" · ");
  const bad = ["refused", "failed", "invalid", "rejected", "error", "skipped"].includes(e.state);
  return `<li class="sx-ev ${esc(e.role)}" data-testid="sx-ev" data-event-id="${esc(e.id)}" data-kind="${esc(e.kind)}"><button type="button" class="sx-ev-head" data-sx-act="history-toggle" data-event="${esc(e.id)}" aria-expanded="${!!open}">
    <span class="sx-ev-who">${esc(e.who)}</span><span class="sx-ev-title">${esc(e.title)}</span>${e.state && !["ok", "applied"].includes(e.state) ? `<span class="sx-tag ${bad ? "bad" : "saved"}">${esc(e.state.replace(/_/g, " "))}</span>` : ""}</button>
    <small class="sub">${esc(e.time ? new Date(e.time * 1000).toLocaleString() : "time not recorded")}${facts ? ` · ${esc(facts)}` : ""}</small>
    ${open ? `<div class="sx-ev-body" data-testid="sx-ev-body">${open === true ? '<p class="sub" role="status">Reading…</p>' : open.error ? `<p class="sx-note" role="alert">${esc(open.error)}</p>` : detailHtml(open, labels)}
      ${e.from.length ? `<p class="sx-ev-links"><b>Comes from:</b> ${e.from.map(link).join(" · ")}</p>` : ""}${e.to.length ? `<p class="sx-ev-links"><b>Led to:</b> ${e.to.map(link).join(" · ")}</p>` : ""}</div>` : ""}</li>`;
}

/** The section of the Inspector. ``h`` is this page's state (:func:`noHistory`). */
export function historyPanelHtml(h, view) {
  if (!view) return "";
  const f = h.filter, all = h.all || [], runs = view.runs || [];
  const option = (v, text, on) => `<option value="${esc(v)}"${on ? " selected" : ""}>${esc(text)}</option>`;
  const revs = [0, ...(view.revisions || []).map((r) => r.revision)];
  const objects = new Map(all.flatMap((e) => e.objects.map((o) => [`${o.address.split(":")[0]}|${o.label}`, o])));
  if (f.address && ![...objects.values()].some((o) => o.address === f.address)) objects.set("now", { address: f.address, label: f.label || f.address });
  const KIND = { selection: "selection", meshrule: "mesh rule", mesh: "mesh settings", load: "load", contact: "contact", geometry: "shape", material: "material", part: "part", stream: "stream" };
  const picked = (o) => f.address && (o.address === f.address || (f.label === o.label && o.address.split(":")[0] === f.address.split(":")[0]));
  const any = Object.keys(f).some((k) => k !== "sources");
  const titles = Object.fromEntries(all.map((e) => [e.id, `${e.who}: ${e.title}`]));
  const shown = (h.events || []).filter((e) => h.every || !e.routine), hidden = (h.events || []).length - shown.length;
  const rows = shown.map((e) => eventHtml(e, { open: h.open[e.id], labels: h.labels, titles, runs })).join("");
  return `<section class="sx-card" data-testid="sx-hist" aria-label="Engineering decision history"><h3>Engineering decision history</h3>
    <p class="sub">Requests, original replies, checks, your decisions and verified runs, in order. “Engineer” is the person at this Workbench; ThermalFEA does not check who that is.</p>
    <div class="sx-hist-filter"><label>Revision<select data-sx-hist="revision" data-testid="sx-hist-revision">${option("", "All", f.revision === undefined)}${revs.map((n) => option(n, revName(n), f.revision === n)).join("")}</select></label>
      <label>Run<select data-sx-hist="run_id" data-testid="sx-hist-run">${option("", "All", !f.run_id)}${runs.map((r) => option(r.run_id, `${revName(r.revision)} · ${r.run_id}`, f.run_id === r.run_id)).join("")}</select></label>
      <label>Object<select data-sx-hist="address" data-testid="sx-hist-object">${option("", "All", !f.address)}${[...objects.values()].map((o) => option(o.address, `${o.label} (${KIND[o.address.split(":")[0]] || "object"})`, picked(o))).join("")}</select></label></div>
    ${any ? `<p data-testid="sx-hist-about">${h.about ? `Showing: ${esc(h.about)}. ` : ""}<label class="sx-inline"><input type="checkbox" data-sx-hist="sources" data-testid="sx-hist-sources"${f.sources ? " checked" : ""}> Include where it came from</label> ${btn("history-all", "Show everything", { cls: "link", id: "sx-hist-all" })}</p>` : ""}
    ${h.error ? `<p class="sx-note" role="alert">${esc(h.error)}</p>` : ""}${h.hasLog ? "" : '<p class="sub" data-testid="sx-hist-nolog">This study has no assistant log. Original messages from before it, or from the study this copy was made from, are not available.</p>'}
    ${h.unreadable ? `<p class="sx-note">${esc(h.unreadable)} lines of the assistant log could not be read.</p>` : ""}
    ${h.events ? `<p class="sub"><span role="status" data-testid="sx-hist-count">${h.events.length} of ${all.length} entries</span>${hidden || h.every ? ` · <label class="sx-inline"><input type="checkbox" data-sx-hist="every" data-testid="sx-hist-every"${h.every ? " checked" : ""}> Show every call and check${hidden ? ` (${hidden} hidden)` : ""}</label>` : ""}</p><ol class="sx-hist">${rows}</ol>` : `<p class="sub" role="status">${h.busy ? "Reading…" : ""}</p>`}
    <div class="row">${btn("history-json", "Export JSON", { id: "sx-hist-json" })}${btn("history-md", "Export Markdown", { id: "sx-hist-md" })}</div><small class="sub">The export holds the entries shown, with your questions and the original replies. Paths and credentials are removed.</small></section>`;
}

export function createHistory(ctx) {
  const { S } = ctx;
  const draw = () => { if (S.inspector.open) ctx.renderInspector(); };

  async function load() {
    if (!S.view || !S.inspector.open) return;
    const h = S.hist, seq = ++h.seq, filtered = Object.keys(h.filter).some((k) => k !== "sources");
    h.busy = true;
    draw();
    const [all, some] = await Promise.all([ctx.studyApi("history"), filtered ? ctx.studyApi("history", h.filter) : null]);
    if (S.hist !== h || h.seq !== seq) return;
    const bad = !all.ok ? all : some && !some.ok ? some : null;
    Object.assign(h, { busy: false, error: bad ? bad.data.error || "The history could not be read." : "" });
    if (!bad) Object.assign(h, { all: all.data.events, events: (some || all).data.events, labels: all.data.labels, unreadable: all.data.unreadable_lines, hasLog: all.data.has_log });
    draw();
  }

  async function detail(id) {
    const h = S.hist;
    h.open[id] = true;
    draw();
    const res = await ctx.studyApi("history", { event_id: id });
    if (S.hist !== h || !h.open[id]) return;
    h.open[id] = res.ok ? res.data.event : { error: res.data.error || "The entry could not be read." };
    draw();
  }

  const setFilter = (filter, about = "") => { Object.assign(S.hist, { filter, about, open: {} }); return load(); };

  /** From a selected object, proposal, reply or result: its entries and what led to them. */
  function open(d) {
    S.inspector.open = true;
    const filter = { sources: true };
    let about = "";
    if (d.address) { Object.assign(filter, { address: d.address, label: d.label || undefined }); about = d.label || "the selected object"; }
    if (d.ref) { filter.proposal_id = d.ref; about = d.about || "the assistant's question"; }
    if (d.run) { filter.run_id = d.run; about = `the result of ${revName((S.view.runs || []).find((r) => r.run_id === d.run)?.revision)}`; }
    if (d.revision !== undefined) { filter.revision = Number(d.revision); about = revName(filter.revision); }
    ctx.loadInspector();
    return setFilter(JSON.parse(JSON.stringify(filter)), about).then(() => { const top = document.querySelector("#sx-inspector .scroll"); if (top) top.scrollTop = 0; });
  }

  async function save(format) {
    const h = S.hist;
    const res = await ctx.studyApi("history/export", { ...h.filter, format, filter_text: h.about ? `Showing: ${h.about}.` : "" });
    if (!res.ok) return ctx.handleError(res, "Export");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([res.data.text], { type: format === "json" ? "application/json" : "text/markdown" }));
    a.download = res.data.filename;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  return {
    load, open,
    html: () => historyPanelHtml(S.hist, S.view),
    change: (key, el) => {
      const f = { ...S.hist.filter };
      if (key === "every") { S.hist.every = el.checked; return draw(); }
      if (key === "sources") { if (el.checked) f.sources = true; else delete f.sources; return setFilter(f, S.hist.about); }
      if (el.value === "") delete f[key]; else f[key] = key === "revision" ? Number(el.value) : el.value;
      if (key === "address") { if (el.value) f.label = el.selectedOptions[0].textContent.replace(/ \([^()]*\)$/, ""); else delete f.label; }
      return setFilter(f);
    },
    act: {
      "history-open": open,
      "history-all": () => setFilter({}),
      "history-toggle": (d) => { if (S.hist.open[d.event]) { delete S.hist.open[d.event]; draw(); } else return detail(d.event); },
      "history-go": async (d) => {
        if (!(S.hist.events || []).some((e) => e.id === d.event)) await setFilter({});
        if ((S.hist.events || []).find((e) => e.id === d.event)?.routine) S.hist.every = true;
        await detail(d.event);
        const el = document.querySelector(`#sx-inspector [data-event-id="${CSS.escape(d.event)}"]`);
        el?.scrollIntoView({ block: "start" });
        el?.querySelector("button")?.focus({ preventScroll: true });
      },
      "history-json": () => save("json"), "history-md": () => save("markdown"),
    },
  };
}
