/**
 * The assistant session of the study page and the Agent Inspector (3A.2, 3B, 3C UX-02).
 * Permission is the owner's: nothing is shared until a button grants it, the server enforces
 * it, and a late reply stays with the session that asked. Navigation and downloads the
 * assistant prepares are the owner's page doing what the owner could do by hand.
 */

import { renderRequestView } from "./inspector.js";
import { renderSafeMarkdown } from "./markdown.js";
import { autoPreviewDecision, cleanBlank, eligibleRuns, pairKey, plateSummary, proposalDifferences, sharedSelection } from "./study_model.js";
import { btn, esc, expiredHtml, grantHtml, kv, mono, operationCard, runsTable, timelineHtml } from "./study_views.js";
import { connectionLine } from "./wb_connection.js";
import { changesCardHtml, exportCardHtml, requestCardHtml, shownCardHtml, statusSentence } from "./wb_access.js";
import { revName } from "./rev.js";

const $ = (id) => document.getElementById(id);
const NONE = () => ({ plan: false, model: false, mesh: false, prepare: false, runs: [] });

export { NONE as noWant };

export function createAssistant(ctx) {
  const { S, api } = ctx;
  let watch = 0;

  function reset() {
    S.chat = { handle: null, conv: null, items: [], busy: false, n: 0, revision: null, expired: null, scope: null, grants: null, pair: null, ending: null, used: false };
    S.inspector.export = null;
    S.inspector.records = {};
    S.askText = "";
  }

  /**
   * Keep the session's assistant record before it can be replaced (3A.2). It lives in this
   * page only: the study's own decision record is what survives closing and reopening.
   */
  async function captureEvidence(reason) {
    const chat = S.chat;
    if (!chat.conv || !chat.items.length) return;
    const get = (format) => api("/api/live/export", { conversation_id: chat.conv, format });
    const [j, m] = await Promise.all([get("json"), get("markdown")]);
    if (!j.ok || !m.ok) return;
    S.captured = [...S.captured.filter((c) => c.conv !== chat.conv), { conv: chat.conv, revision: chat.revision, reason, title: S.view?.study?.title || "", json: j.data.export, md: m.data.markdown }].slice(-5);
    if (S.inspector.open) renderInspector();
  }

  /** The server ended the permission by itself because shared results changed; a refresh shows it. */
  function scopeSeen(scope) {
    if (S.chat.conv && S.chat.grants && !S.chat.expired && scope?.active === false && scope.expired?.results) S.chat.expired = { reason: scope.expired.reason };
  }

  /**
   * 3A.1 R4: the server expires an assistant scope on save, takeover or close. The previous
   * conversation stays readable and exportable here until the owner starts a fresh one.
   */
  function expire(reason) {
    if (S.chat.conv && !S.chat.expired) S.chat.expired = { reason };
    else if (!S.chat.conv) {
      const typed = S.askText; // nothing was sent yet: the words stay in the composer
      reset();
      S.askText = typed;
    }
  }

  /** Owner decision on what a remote engineering conversation would send (never for the fixture). */
  function confirmConsent(d) {
    return new Promise((resolve) => {
      $("sx-dialog-title").textContent = "Send to a remote assistant?";
      $("sx-dialog-body").innerHTML = `<div class="sx-dialog-sec" data-testid="sx-consent">
        <p><b>Destination:</b> ${esc(d.destination)} · model <span class="sx-mono">${esc(d.model)}</span>${d.profile ? ` · profile ${esc(d.profile)} (revision ${esc(d.profile_revision)}, activation ${esc(d.activation)})` : ""}</p>
        <p><b>Scope:</b> study <span class="sx-mono">${esc(d.study_key)}</span>, saved ${revName(d.saved_revision)} · powers: ${esc((d.powers || []).join(", "))} · tool: <span class="sx-mono">${esc((d.allowed_tools || []).join(", "))}</span></p>
        <p><b>Sent:</b> ${esc((d.sent || []).join("; "))}. These may contain engineering values.</p>
        <p><b>Never sent:</b> ${esc((d.not_sent || []).join(", "))}.</p>
        <p class="sub">${esc(d.cost)} The approval expires ${esc(d.expires)}.</p>
        <div class="row sx-actions"><button type="button" data-consent="no" data-testid="sx-consent-cancel">Cancel (send nothing)</button><button type="button" class="p" data-consent="yes" data-testid="sx-consent-approve">Approve and send</button></div></div>`;
      const dlg = $("sx-dialog");
      const done = (v) => { dlg.removeEventListener("click", onClick); dlg.removeEventListener("close", onClose); if (dlg.open) dlg.close(); resolve(v); };
      const onClick = (ev) => { const b = ev.target.closest("[data-consent]"); if (b) done(b.dataset.consent === "yes"); };
      const onClose = () => done(false);
      dlg.addEventListener("click", onClick);
      dlg.addEventListener("close", onClose);
      if (!dlg.open) dlg.showModal();
    });
  }

  async function ensureConversation(chat) {
    if (chat.conv && chat.handle && !chat.expired) return true;
    if (chat.expired) return false;
    const src = await api("/api/study/assistant", { ...ctx.auth(), ...(chat.grants ? { grants: chat.grants } : {}) });
    if (S.chat !== chat || chat.expired) return false; // ended meanwhile: nothing was authorized
    if (!src.ok) { ctx.handleError(src, "Assistant"); return false; }
    if (chat.grants && JSON.stringify((src.data.grants?.results || []).map((r) => r.run_id)) !== JSON.stringify(chat.grants.results)) {
      ctx.banner("The server did not confirm the runs and order you allowed. Nothing was shared.", "error");
      return false;
    }
    let conv = await api("/api/live/authorize", { snapshot_handle: src.data.snapshot_handle });
    if (S.chat !== chat) return false;
    if (conv.status === 428 && conv.data.error_code === "engineering_consent_required") {
      const d = conv.data.disclosure;
      if (!(await confirmConsent(d))) { ctx.banner("Nothing was sent. The assistant needs your approval for this remote destination.", "info"); return false; }
      if (S.chat !== chat) return false;
      // 3A.1 correction (C5): echo exactly the fields the server binds consent to (profile and
      // activation included); the server recomputes them and refuses any mismatch
      const fields = d.consent_fields || ["study_key", "saved_revision", "model", "destination"];
      conv = await api("/api/live/authorize", { snapshot_handle: src.data.snapshot_handle, engineering_consent: {
        acknowledged: true, ...Object.fromEntries(fields.map((k) => [k, d[k]])) } });
      if (S.chat !== chat) return false;
    }
    if (!conv.ok) { ctx.handleError(conv, "Assistant"); return false; }
    chat.handle = src.data.snapshot_handle;
    chat.conv = conv.data.conversation_id;
    chat.revision = src.data.saved_revision;
    chat.scope = conv.data.engineering_scope || null;
    if (chat.expired) { await endPermission(); return false; } // B1: ended while it was being set up
    return true;
  }

  async function freshConversation() {
    const old = S.chat;
    if (old.expired?.server && !(await endPermission())) return; // stays visible until confirmed
    if (S.chat !== old) return;
    await captureEvidence("a fresh conversation was started");
    const typed = S.askText; // written while the old record was being kept
    reset();
    S.askText = typed;
    ctx.render(); // the composer and its Send button are drawn by the page
    if (S.inspector.open) renderInspector();
  }

  /** A new session with exactly these grants. Earlier messages stay readable, marked as old. */
  async function grant(grants, { keep = false } = {}) {
    const E = S.evaluate.picks;
    const old = keep ? S.chat.items.map((m) => ({ ...m, old: true })) : [];
    await captureEvidence("a new permission was given");
    const typed = S.askText;
    reset();
    S.askText = typed;
    if (grants.results.length === 2 && pairKey(E) === "|") ctx.setPair({ baseline: grants.results[0], comparison: grants.results[1] });
    const chat = S.chat;
    chat.items = old;
    chat.grants = grants;
    chat.pair = pairKey(S.evaluate.picks) === "|" ? null : pairKey(S.evaluate.picks);
    chat.busy = true;
    ctx.render();
    const ok = await ensureConversation(chat);
    chat.busy = false;
    if (S.chat !== chat) return false;
    if (ok || chat.expired) S.want = NONE();
    else if (!chat.conv) {
      reset();
      S.chat.items = old;
      if (chat.expired) ctx.banner("The selection in Compare changed before the assistant session started. Nothing was shared. Check the runs and allow again.", "info");
    }
    ctx.render();
    return ok;
  }

  /** The owner allows the ticked capabilities: a new session, for this saved revision only. */
  async function allowSelected() {
    const want = S.want;
    if (S.chat.busy || !(want.plan || want.model || want.mesh || want.prepare || want.runs.length)) return;
    const { order: results } = sharedSelection(want.runs, S.evaluate.picks, S.view.runs); // as shown to the owner
    await grant({ ...(want.plan ? { plan: true } : {}), ...(want.model ? { model: true } : {}), mesh: want.mesh, prepare: want.prepare, results });
  }

  /** Only the newest unanswered request can be answered. */
  const openRequest = () => {
    const last = [...S.chat.items].reverse().find((m) => m.request);
    return last && !last.answer && !last.old ? last : undefined;
  };

  /** A request for results that names no run: the newest verified one is named on the card. */
  function namedRequest(request) {
    if (!request?.need?.includes("results") || request.runs?.length) return request;
    const ok = eligibleRuns(S.view).slice(-1).map((r) => r.run_id);
    return { ...request, runs: ok };
  }

  /** The owner answers the assistant's request card. Allowing never sends a question. */
  async function answerRequest(once) {
    const item = openRequest();
    if (!item || S.chat.busy) return;
    const { need = [], runs = [] } = item.request;
    const have = !once && S.chat.grants && !S.chat.expired ? S.chat.grants : {};
    const results = need.includes("results") ? runs.map((r) => (typeof r === "string" ? r : r.run_id)) : have.results || [];
    item.answer = "granted";
    const grants = { ...(need.includes("plan") || have.plan ? { plan: true } : {}), model: need.includes("model") || !!have.model, mesh: need.includes("mesh") || !!have.mesh, prepare: need.includes("prepare") || !!have.prepare, results, ...(once ? { once: true } : {}) };
    const ok = await grant(grants, { keep: true });
    const mine = S.chat.items.find((m) => m.rid === item.rid && m.request);
    if (mine) mine.answer = ok ? "granted" : undefined;
    if (ok) S.askText = item.question || ""; // ready to send again; the owner decides
    ctx.render();
    if (ok) $("sx-ask")?.focus();
  }

  function decline() {
    const item = openRequest();
    if (!item) return;
    item.answer = "declined";
    render();
  }

  /**
   * End the session's permission: at once in this page, then on the server. True only when the
   * server confirmed it. After a failure the page stays blocked and the same call tries again.
   */
  async function endPermission(reason = "you ended its permission") {
    const chat = S.chat;
    if (chat.expired && !chat.expired.server) return true; // ended by a save, transfer or close
    if (chat.ending) return chat.ending;
    chat.expired = { reason: chat.expired?.reason || reason, server: "pending" };
    ctx.render();
    if (!chat.conv) return false; // still being set up: ensureConversation() finishes this
    chat.ending = api("/api/live/revoke", { conversation_id: chat.conv }).then((res) => {
      const done = res.ok && res.data.authorized === false;
      chat.expired.server = done ? "ended" : "failed";
      chat.ending = null;
      ctx.render();
      if (S.inspector.open) loadInspector();
      return done;
    });
    return chat.ending;
  }

  /** Bring the newest message to the top of the task panel; nothing else on the page moves. */
  function showNewest() {
    const pane = $("sx-right-scroll"), last = document.querySelector('#sx-assistant [data-testid="sx-chat"]')?.lastElementChild;
    if (pane && last?.getClientRects().length) pane.scrollTop += last.getBoundingClientRect().top - pane.getBoundingClientRect().top - 8;
  }

  async function send() {
    const q = $("sx-ask")?.value || "";
    if (!q.trim() || S.chat.busy || !S.view) return;
    if (S.chat.expired || $("sx-actions").querySelector('[data-testid="sx-send"]')?.disabled) { render(); return; }
    // 3A.1 correction (C1/C3): this request belongs to THIS conversation object; a reply or
    // error for it never enters a fresh conversation (it stays in the Inspector export)
    const chat = S.chat;
    // 3A.2 §4: the automatic preview's place in the edit order is reserved NOW, so any later
    // owner action outranks it here and on the server, whenever the reply arrives
    const reserved = cleanBlank({ view: S.view, dirty: false, busy: false }) ? ctx.drafts.ticket(ctx.ctxKey()) : null;
    const moved = `${ctx.drafts.gen}|${S.stage}|${++watch}`;
    chat.busy = true;
    chat.items.push({ role: "user", text: q });
    S.askText = "";
    S.plan.contextOpen = false; // it described this request; the Inspector keeps what was sent
    ctx.render();
    showNewest();
    if (!(await ensureConversation(chat))) {
      chat.busy = false;
      if (S.chat !== chat) return;
      // 3E: declined or refused before anything was sent: the words go back to the composer
      if (!chat.expired) { chat.items.pop(); S.askText = S.askText || q; }
      ctx.render(); // the page draws the composer and enables Send again
      return;
    }
    chat.n += 1;
    const rid = `q${chat.n}-${crypto.getRandomValues(new Uint32Array(1))[0].toString(36)}`;
    const res = await api("/api/live/ask", { conversation_id: chat.conv, snapshot_handle: chat.handle, request_id: rid, question: q });
    chat.busy = false;
    await ctx.refreshStatus(); // what the question cost, also when its session was replaced
    if (S.chat !== chat) return;
    if (chat.grants?.once) chat.used = true;
    if (!res.ok) {
      chat.items.push({ role: "error", text: res.data.error || "The assistant request failed." });
      if (["engineering_scope_expired", "engineering_consent_stale", "engineering_consent_required", "engineering_consent_revoked", "conversation_replaced"].includes(res.data.error_code) && !chat.expired) {
        // the study says why in few words; the refusal itself stands in the conversation
        const now = await api("/api/study/state", ctx.auth());
        if (S.chat !== chat) return;
        const ended = now.ok ? now.data.assistant_scope?.expired?.reason : "";
        if (now.ok && S.view) S.view = { ...S.view, plan: now.data.plan, assistant_scope: now.data.assistant_scope };
        chat.expired = { reason: ended || res.data.error };
      }
      ctx.render();
    } else {
      const operations = res.data.operations || [];
      const asked = operations.find((o) => o.tool === "request_access" && o.outcome === "requested");
      const item = {
        role: "assistant", rid, question: q, conv: chat.conv, text: res.data.text || "", status: res.data.status,
        original: res.data.original_response?.original?.text ?? null,
        proposals: res.data.proposals || [], operations, limit: res.data.trace?.limit_notice || "", request: namedRequest(asked?.result) || null,
      };
      chat.items.push(item);
      item.late = !!chat.expired; // B1: kept as evidence, never presented as the current answer
      const plates = item.proposals.filter((p) => p.tool !== "propose_changes");
      const d = item.late || plates.length !== item.proposals.length ? { auto: false, reason: "" } : autoPreviewDecision({ ticket: reserved, fresh: !!reserved && ctx.drafts.accept(reserved, ctx.ctxKey()), status: item.status, proposals: item.proposals });
      item.note = d.reason;
      if (d.auto) await ctx.autoPreview(reserved, item);
      if (item.operations.length) await ctx.refreshNative();
      if (operations.some((o) => o.tool === "suggest_plan" && o.outcome === "suggested")) await ctx.plan().refresh();
      const view = item.late ? null : [...operations].reverse().find((o) => o.tool === "show_in_workbench" && o.outcome === "shown");
      S.inspector.export = null;
      ctx.render();
      // the page follows a shown view only if the owner has not moved on since asking
      if (view && moved === `${ctx.drafts.gen}|${S.stage}|${watch}`) ctx.follow(view.result);
      showNewest();
    }
    if (S.inspector.open) loadInspector();
  }

  /** The owner keeps their own work; recorded as their decision, nothing else changes. */
  async function keepDraft(apid) {
    let conv = S.chat.conv;
    for (const m of S.chat.items) if ((m.proposals || []).some((p) => p.proposal_id === apid)) { m.kept = true; conv = m.conv || conv; }
    render();
    await api("/api/study/keep-draft", { ...ctx.auth(), conversation_id: conv, proposal_id: apid });
  }

  const conversationOf = (apid) => S.chat.items.find((m) => (m.proposals || []).some((p) => p.proposal_id === apid))?.conv || S.chat.conv;

  async function assistantExport(index) {
    const m = S.chat.items[Number(index)];
    const op = m?.operations.find((o) => o.tool === "prepare_export" && o.outcome === "prepared");
    if (!op) return;
    const res = await api(`/api/study/export/${op.result.kind}`, { ...ctx.auth(), ...op.result.body });
    if (!res.ok) return ctx.handleError(res, "Export");
    ctx.download(res.data.file || res.data.result?.file);
  }

  /* ---------------------------------------------------------------- rendering */

  /** What became of one plate proposal, from server facts; its decision lives in Review. */
  function plateCard(m, p) {
    const v = S.view;
    const pv = v?.preview;
    const id = p.proposal_id;
    if (pv?.origin?.proposal_id === id) return `<div class="sx-prop-card" data-testid="sx-proposal-card"><b>${pv.blocking ? "Plate needs attention" : "Plate ready for review"}</b> · Unsaved · Based on ${revName(pv.base_revision)} ${btn("stage-review", "Open review", { cls: "link" })}</div>`;
    const saved = (v?.timeline || []).find((t) => ["review_built", "model_reviewed"].includes(t.event) && t.assistant_proposal === id && t.status === "applied");
    if (saved) return '<div class="sx-prop-card" data-testid="sx-proposal-card">You accepted and saved this plate.</div>';
    if (S.chat.expired || m.old) return '<div class="sx-prop-card" data-testid="sx-proposal-card">This proposal can no longer be previewed. It stays available as evidence.</div>';
    const lines = `<ul class="sx-plain sx-summary">${plateSummary(p.definition).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>`;
    const note = m.note ? `<p data-testid="sx-proposal-note">${esc(m.note)}</p>` : "";
    if (m.kept) return `<div class="sx-prop-card" data-testid="sx-proposal-card">${note}You kept your draft. ${btn("compare-draft", "Compare again", { cls: "link", attrs: `data-apid="${esc(id)}"` })}</div>`;
    if (!ctx.unsaved()) return `<div class="sx-prop-card" data-testid="sx-proposal-card"><b>Proposed plate</b>${note}${lines}<div class="row">${btn("adopt", "Preview this plate", { cls: "p", id: "sx-adopt", attrs: `data-apid="${esc(id)}"` })}</div></div>`;
    const mine = v?.draft?.definition || v?.preview?.definition;
    const rows = m.compare === id && mine ? proposalDifferences(mine, p.definition) : null;
    const diff = rows?.length ? `<table class="sx-table" data-testid="sx-proposal-diff"><thead><tr><th>Value</th><th>My draft</th><th>Proposed</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${esc(r.label)}</td><td>${esc(r.draft)}</td><td>${esc(r.proposal)}</td></tr>`).join("")}</tbody></table>` : lines;
    return `<div class="sx-prop-card" data-testid="sx-proposal-card"><b>Proposed plate, not used</b>${note}${diff}<div class="row">${btn("keep-draft", "Keep my draft", { cls: "p", id: "sx-keep-draft", attrs: `data-apid="${esc(id)}"` })}${rows ? btn("adopt", "Replace my draft", { id: "sx-replace-draft", attrs: `data-apid="${esc(id)}"` }) : mine ? btn("compare-draft", "Compare with my draft", { id: "sx-compare-draft", attrs: `data-apid="${esc(id)}"` }) : btn("adopt", "Preview this plate", { id: "sx-adopt", attrs: `data-apid="${esc(id)}"` })}</div></div>`;
  }

  function changeCard(m, p) {
    const v = S.view, id = p.proposal_id;
    const open = v?.preview?.origin?.proposal_id === id;
    const saved = (v?.timeline || []).some((t) => ["review_built", "model_reviewed"].includes(t.event) && t.assistant_proposal === id && t.status === "applied");
    const state = saved ? "saved" : open ? "open" : S.chat.expired || m.old ? "expired" : m.kept ? "kept" : "new";
    return changesCardHtml({ proposal: p, state, note: m.note });
  }

  function replyHtml(m, k) {
    if (m.role === "user") return `<div class="sx-msg user">${esc(m.text)}</div>`;
    if (m.role === "error") return `<div class="sx-msg err" role="alert">${esc(m.text)}</div>`;
    const cards = (m.proposals || []).map((p) => (p.tool === "propose_changes" ? changeCard(m, p) : plateCard(m, p))).join("");
    const done = (m.operations || []).map((o) => {
      if (o.outcome !== "refused" && o.tool === "request_access") return "";
      if (o.tool === "show_in_workbench" && o.outcome === "shown") return shownCardHtml(o.result);
      if (o.tool === "prepare_export" && o.outcome === "prepared") return exportCardHtml(o.result, k);
      return operationCard(o, { late: m.late });
    }).join("");
    const request = m.request && S.view ? requestCardHtml({ request: m.request, view: S.view, path: S.status?.config?.execution_path, state: m.answer || (m.late || m.old || S.chat.expired || m !== openRequest() ? "ended" : "pending") }) : "";
    const reply = `<div class="sx-md">${renderSafeMarkdown(m.text)}</div>`;
    const raw = m.original != null ? `<details class="sx-orig"><summary>View original response</summary><pre>${esc(m.original)}</pre></details>` : "";
    const late = m.late ? '<p class="sx-note" data-testid="sx-late">This reply arrived after its permission ended. It belongs to the earlier selection, not to what Compare shows now.</p>' : "";
    // 3E: ThermalFEA's own limit, not the assistant, ended the work of this question
    const limit = m.limit ? `<p class="sx-note" data-testid="sx-limit">ThermalFEA stopped this question at a limit of the model profile: ${esc(m.limit)} Ask for a smaller part, or use a profile with a higher limit under Connection.</p>` : "";
    return `<div class="sx-msg bot" data-testid="sx-reply">${late}${limit}${cards ? `${cards}<details data-testid="sx-reply-text"><summary>Assistant's reply</summary>${reply}</details>` : `${m.note ? `<p class="sub">${esc(m.note)}</p>` : ""}${reply}${done}`}${cards ? done : ""}${request}${raw}</div>`;
  }

  function render() {
    const el = $("sx-assistant");
    if (el.hidden) return;
    const offline = S.status?.config?.execution_path?.key === "offline_fixture";
    const open = new Set([...el.querySelectorAll("details")].map((d, i) => (d.open ? i : -1)));
    const expired = S.chat.expired ? expiredHtml(S.chat, S.view?.runs) : "";
    const grants = S.view && !S.leaseLost ? grantHtml({ view: S.view, want: S.want, picks: S.evaluate.picks, chat: S.chat, clean: ctx.cleanSaved(), busy: S.chat.busy, open: S.wantOpen }) : "";
    const chat = { ...S.chat, grants: S.chat.used ? null : S.chat.grants };
    el.innerHTML = `${offline ? '<p class="sub sx-pad0" data-testid="sx-scripted">Offline scripted assistant: replies are prepared examples computed on this computer. Nothing leaves it.</p>' : connectionLine(S.status)}
      ${S.view ? `<p class="sx-access-now" data-testid="sx-access-now">${esc(S.chat.used ? "The one-question access has been used. The assistant no longer sees study data." : statusSentence({ chat, view: S.view }))}</p>` : ""}${grants}
      <div class="sx-chat" data-testid="sx-chat">${S.chat.items.map(replyHtml).join("")}${S.chat.items.length && S.chat.items.at(-1).old ? '<p class="sx-note" data-testid="sx-new-session">New session. The assistant does not remember the messages above. Repeat what it needs.</p>' : ""}</div>${S.chat.busy ? `<div class="sx-note" data-testid="sx-working"><span role="status">Waiting for the assistant. You can keep working.</span> <div class="row">${btn("stop-assistant", "Stop and end access", { id: "sx-stop-assistant" })}</div><small>No further operation or model call follows. A request already sent to the provider can still finish there and may be billed.</small></div>` : ""}${expired}`;
    [...el.querySelectorAll("details")].forEach((d, i) => { if (open.has(i)) d.open = true; });
  }

  /** The composer is created once per context and never re-rendered while the owner types. */
  function renderComposer() {
    const el = $("sx-actions");
    if (el.dataset.kind !== "composer") {
      el.dataset.kind = "composer";
      el.innerHTML = `<textarea id="sx-ask" rows="3" aria-label="Request to the assistant" data-testid="sx-ask"></textarea>${btn("send", "Send", { cls: "p", id: "sx-send" })}`;
      $("sx-ask").value = S.askText || "";
    }
    const ticked = S.want.plan || S.want.model || S.want.mesh || S.want.prepare || S.want.runs.length > 0; // decide first
    const stop = S.chat.busy || !S.view || !!S.chat.expired || S.leaseLost || ticked;
    $("sx-ask").placeholder = S.chat.grants ? "Ask about what you allowed." : "Describe the problem or ask for a change.";
    if ($("sx-ask").value !== (S.askText || "")) $("sx-ask").value = S.askText || "";
    el.querySelector('[data-testid="sx-send"]').disabled = stop;
  }

  /* ---------------------------------------------------------------- Agent Inspector */

  async function loadInspector() {
    if (!S.chat.conv) { renderInspector(); return; }
    const res = await api("/api/live/export", { conversation_id: S.chat.conv, format: "json" });
    S.inspector.export = res.ok ? res.data.export : null;
    renderInspector();
  }

  async function loadRecords(rid) {
    const res = await api("/api/live/requests", { conversation_id: S.chat.conv, request_id: rid });
    if (res.ok) S.inspector.records[rid] = res.data;
    S.inspector.rid = rid;
    renderInspector();
  }

  async function downloadExport(fmt) {
    const res = await api("/api/live/export", { conversation_id: S.chat.conv, format: fmt === "md" ? "markdown" : "json" });
    if (!res.ok) return ctx.handleError(res, "Export");
    saveFile(fmt, res.data.export, res.data.markdown);
  }

  function saveFile(fmt, json, md) {
    const text = fmt === "md" ? md : JSON.stringify(json, null, 2);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: fmt === "md" ? "text/markdown" : "application/json" }));
    a.download = `thermalfea-investigation.${fmt === "md" ? "md" : "json"}`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  function renderInspector() {
    const el = $("sx-inspector");
    el.hidden = !S.inspector.open;
    if (!S.inspector.open) return;
    const exp = S.inspector.export;
    const v = S.view;
    const studyTrace = v ? `<div class="sx-card"><div class="sx-caps">Decisions saved with the study</div>
      <p class="sub">These records survive closing, reopening and a restart.</p>${timelineHtml(v.timeline)}
      <details><summary>Study identifiers</summary>${kv("Study key", mono(v.study.study_key))}${kv("Saved revision", revName(v.study.saved_revision))}${v.preview ? kv("Open review", mono(v.preview.proposal_id)) + kv("Candidate", mono(v.preview.candidate_hash)) : ""}${(v.revisions || []).map((r) => kv(revName(r.revision), `${mono(r.proposal_id)} · journal ${esc(r.journal_seq)}`)).join("")}</details>
      <details><summary>Recorded jobs</summary>${runsTable(v)}</details>
      <div class="sx-kv"><span>Assistant scope</span><b data-testid="sx-insp-scope">${S.chat.conv ? (S.chat.expired ? `ended: ${esc(S.chat.expired.reason)}` : `active for saved ${revName(S.chat.revision)}`) : v.assistant_scope?.active ? `active for saved ${revName(v.assistant_scope.saved_revision)}` : v.assistant_scope?.expired ? `ended: ${esc(v.assistant_scope.expired.reason)}` : "none"}</b></div></div>` : "";
    const kept = S.captured.length ? `<div class="sx-card" data-testid="sx-captured"><div class="sx-caps">Earlier sessions kept in this page</div>
      <p class="sub">Kept until this page is closed or reloaded. Download what you need.</p>${S.captured.map((c, k) => `<div class="row"><span class="grow">${esc(c.title)} ${revName(c.revision)}: ${esc(c.reason)}</span>${btn("captured-json", "JSON", { cls: "link", attrs: `data-k="${k}"` })}${btn("captured-md", "Markdown", { cls: "link", attrs: `data-k="${k}"` })}</div>`).join("")}</div>` : "";
    let conv = '<p class="sub">No assistant session yet.</p>';
    if (exp) {
      const cat = (exp.tool_catalogs || [])[0] || {};
      const qs = (exp.questions || []).map((q) => {
        const atts = (q.attempts || []).map((a) => `<tr><td>${esc(a.attempt_index)}</td><td class="sx-mono">${esc(a.tool)}</td><td>${esc(a.status)}</td><td><pre>${esc(JSON.stringify(a.submitted_args ?? null, null, 1))}</pre></td><td>${esc(a.summary || "")}${a.proposal_id ? ` → <span class="sx-mono">${esc(a.proposal_id)}</span>` : ""}</td></tr>`).join("");
        const orig = (q.responses || []).map((r) => `<details><summary>Call #${esc(r.invocation_index)} original response</summary><pre>${esc(r.original?.text ?? "(no text)")}</pre></details>`).join("");
        const recs = S.inspector.records[q.question_id];
        return `<div class="sx-card"><div class="sx-caps">Question ${esc(q.order)} · ${esc(q.status)}</div>
          <p><b>Request:</b> ${esc(q.user_text)}</p>
          <table class="sx-table"><thead><tr><th>#</th><th>Tool</th><th>Outcome</th><th>Original arguments</th><th>Result</th></tr></thead><tbody>${atts || '<tr><td colspan="5">No tool calls</td></tr>'}</tbody></table>
          ${orig}<p><b>Displayed reply:</b> ${esc(q.response_text)}</p>
          <button type="button" class="link" data-sx-act="records" data-rid="${esc(q.question_id)}">Requests sent for this question</button>
          ${recs ? renderRequestView(recs, S.inspector.call, q.question_id) : ""}</div>`;
      }).join("");
      const props = (exp.proposals || []).map((p) => `<li><span class="sx-mono">${esc(p.proposal_id)}</span> (question ${esc(p.source_question_order)}, attempt ${esc(p.source_attempt_index)}) → ${(p.decisions || []).map((d) => `${esc(d.decision)}${d.actor ? ` [${esc(d.actor)}]` : ""}${d.reason ? ` (${esc(d.reason)})` : ""}${d.native_proposal_id ? ` <span class="sx-mono">${esc(d.native_proposal_id)}</span>` : ""}${d.revision ? ` ${revName(d.revision)}` : ""}${d.approval_id ? ` approval <span class="sx-mono">${esc(d.approval_id)}</span>` : ""}${(d.owner_corrections || []).length ? ` (owner corrected ${esc(d.owner_corrections.join(", "))})` : ""}`).join(" → ") || "no owner decision yet"}</li>`).join("");
      conv = `<div class="sx-card"><div class="sx-caps">Assistant session (this server session only)</div>
        <div class="sx-kv"><span>Execution path</span><b>${esc(exp.export?.mode)}</b></div>
        <div class="sx-kv"><span>Tool catalog</span><b class="sx-mono">${esc(cat.catalog_id)} (${esc(cat.schema_version)})</b></div>
        <div class="sx-kv"><span>Allowed tools</span><b class="sx-mono">${esc((exp.authority?.tool_allowlist || []).join(", "))}</b></div>
        <div class="sx-kv"><span>Powers (server-enforced)</span><b>${esc((exp.authority?.powers || []).join(", "))}</b></div>
        <div class="sx-kv"><span>Instructions</span><b class="sx-mono">${esc((exp.instructions || []).map((i) => `${i.version} (${i.instruction_id})`).join(", "))}</b></div>
        ${exp.authority?.engineering_scope ? `<div class="sx-kv"><span>Scope and consent</span><b>${esc(exp.authority.engineering_scope.decision)} · ${esc(exp.authority.engineering_scope.destination)} · ${revName(exp.authority.engineering_scope.saved_revision)} · ${exp.authority.engineering_scope.valid_now ? "valid now" : "expired"}</b></div>` : ""}
        <div class="sx-kv"><span>Denied actions</span><b>${esc((exp.authority?.denied_actions || []).map((d) => d.tool).join(", ") || "none")}</b></div>
        <div class="sx-caps">Proposals and decisions</div><ul data-testid="sx-insp-proposals">${props || "<li>none</li>"}</ul>
        ${exp.native_operations ? `<div class="sx-caps">Operations done by ThermalFEA for the assistant</div><ul data-testid="sx-insp-ops">${exp.native_operations.map((o) => `<li>${mono(o.native_operation_id)} ${mono(o.tool)} · ${revName(o.study_revision)} · ${esc(o.outcome)}${o.error ? ` (${esc(o.error)})` : ""} · question ${esc(o.source_question_order)}, attempt ${esc(o.source_attempt_index)} · ${esc(Math.round(o.elapsed_ms))} ms<details><summary>Result</summary><pre>${esc(JSON.stringify(o.result, null, 1))}</pre></details></li>`).join("") || "<li>none</li>"}</ul><p class="sub">These requests started no job. Your Run decisions are listed with the study's saved decisions.</p>` : ""}
        <div class="row sx-actions"><button type="button" data-sx-act="export-json" data-testid="sx-export-json">Download export (JSON)</button><button type="button" data-sx-act="export-md">Download export (Markdown)</button></div></div>${qs}`;
    }
    // redrawn often: keep the reader's place and what they opened
    const at = el.querySelector(".scroll")?.scrollTop || 0;
    const shown = new Set([...el.querySelectorAll(".sx-insp-more details")].map((d, i) => (d.open ? i : -1)));
    const more = el.querySelector('[data-testid="sx-insp-more"]')?.open;
    el.innerHTML = `<div class="top row"><h3>Agent Inspector</h3><button type="button" class="plain right" data-sx-act="inspector-close" aria-label="Close Agent Inspector">✕</button></div>
      <div class="scroll sx-insp-scroll">${v ? ctx.history().html() : ""}<details class="sx-insp-more" data-testid="sx-insp-more"${more ?? !v ? " open" : ""}><summary>Session record and requests sent</summary>${studyTrace}${conv}${kept}</details></div>`;
    [...el.querySelectorAll(".sx-insp-more details")].forEach((d, i) => { if (shown.has(i)) d.open = true; });
    el.querySelector(".scroll").scrollTop = at;
  }

  return {
    grantsInForce: () => (S.chat.conv && !S.chat.expired ? S.chat.grants : null),
    reset, captureEvidence, expire, scopeSeen, freshConversation, allowSelected, answerRequest, decline, endPermission, send, keepDraft,
    conversationOf, assistantExport, render, renderComposer, renderInspector, loadInspector, loadRecords, downloadExport, saveFile,
    captured: (fmt, k) => (fmt === "json" ? saveFile("json", S.captured[k].json) : saveFile("md", null, S.captured[k].md)),
  };
}
