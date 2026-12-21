/**
 * 3A study editor: New study → define (direct or assistant) → Preview → Apply and save →
 * Close / Reopen → conductivity-only revision. All decisions and conversions happen on the
 * server; this module renders server views, sends entered values and guards late replies.
 */

import { renderRequestView } from "./inspector.js";
import { renderSafeMarkdown } from "./markdown.js";
import {
  EDGES,
  EDGE_LABEL,
  UNITS,
  UNIT_TEXT,
  applyBlockers,
  blankDefinition,
  createDraftTracker,
  definitionForServer,
  edgeConditionText,
  edgeTemperatureStyles,
  edgesBBox,
  fitTransform,
  formFromDefinition,
  formatQty,
  isLeaseConflict,
  issuesByField,
  modelStateLabel,
  originLabel,
  parseNumber,
  shortCondition,
  truncate,
  createApplyTracker,
  runStatusLabel,
  unlistedRuns,
} from "./study_model.js";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const mm = (m) => (m == null ? "—" : `${+(m * 1000).toPrecision(6)} mm`);

const S = {
  token: "", status: null, view: null, lease: null,
  form: blankDefinition(), dirty: false, stale: false, selected: null,
  tab: "define", previewBusy: false, applying: false, notice: null, op: null,
  chat: { handle: null, conv: null, items: [], busy: false, n: 0, revision: null, expired: null },
  inspector: { open: false, export: null, rid: null, records: {}, call: null },
};
const drafts = createDraftTracker();
const applies = createApplyTracker(() => crypto.getRandomValues(new Uint32Array(3)).join("-"));
let previewTimer = null;

/**
 * 3A.1 correction (C1/C3): a visible interlock. While an adoption or Discard is pending, or
 * a save's outcome is unknown, the draft cannot be edited, so a late reply can never replace
 * a newer edit and an uncertain save can never be mixed with one.
 */
const locked = () => !!S.op || applies.uncertain;
function beginOp(kind, label, ticket) {
  S.op = { kind, label, seq: ticket.seq };
  render();
}
function endOp(ticket) {
  if (S.op && S.op.seq === ticket.seq) S.op = null;
}
/** Leaving a study or lease: its pending interlock and any uncertain save no longer apply. */
function leaveContext() {
  S.op = null;
  applies.settle();
}

/** An editing-context change: replies requested before it can no longer apply (3A.1 R1). */
function newContext() {
  drafts.edit();
  clearTimeout(previewTimer);
  S.previewBusy = false;
}

async function api(path, body) {
  try {
    const res = await fetch(path, {
      method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-ThermalFEA-Token": S.token },
      body: JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  } catch (err) {
    return { ok: false, status: 0, data: { error_code: "network", error: String(err) } };
  }
}

const auth = () => ({ study_handle: S.view?.study?.handle, lease: S.lease });
const ctxKey = () => `${S.view?.study?.handle}|${S.lease}`;

// ------------------------------------------------------------------ server views
function applyView(data, { keepForm = false } = {}) {
  if (data.lease) { S.lease = data.lease; S.leaseLost = false; }
  S.view = data;
  if (!keepForm) {
    const def = data.preview?.definition || data.draft?.definition || data.saved?.definition;
    S.form = formFromDefinition(def);
    S.dirty = false;
  }
  S.stale = false;
  if (S.view?.study?.study_key) {
    const u = new URL(window.location.href);
    u.searchParams.set("study", S.view.study.study_key);
    window.history.replaceState(null, "", u);
  }
  render();
}

function banner(html, kind = "info") {
  S.notice = html ? { html, kind } : null;
  renderBanner();
}

function handleError(res, what) {
  if (isLeaseConflict(res)) {
    newContext();
    S.leaseLost = true;
    expireChat("editing was taken over in another tab");
    banner(`<span data-testid="sx-lease-lost">${esc(res.data.error)}</span> <button type="button" class="link" data-sx-act="take-over">Take over editing here</button>`, "warn");
    render();
    return;
  }
  const d = res.data || {};
  let extra = "";
  if (d.error_code === "save_failed") {
    extra = ` <span class="sx-mono">persisted r${esc(d.persisted_revision)}, journal ${esc(d.journal_count)} entries; ${esc(d.recovery)}</span>`;
    if (d.view) applyView(d.view, { keepForm: true });
  }
  if (d.error_code === "reconcile_required" || d.error_code === "save_uncertain") {
    extra += ' <button type="button" class="link" data-sx-act="reconcile">Reconcile</button>';
  }
  banner(`<b>${esc(what)}:</b> ${esc(d.error || "request failed")}${extra}`, "error");
}

// ------------------------------------------------------------------ study lifecycle
async function openStudies() {
  const res = await api("/api/study/list", {});
  const list = res.data?.studies || [];
  const rows = list.length
    ? list.map((s) => `<li class="sx-study-row"><span class="grow"><b>${esc(s.title)}</b> <span class="sx-mono">${esc(s.study_key)}</span> · saved r${esc(s.saved_revision)} · ${esc(s.status)} · ${esc(s.runs)} run(s)${s.open_here ? " · open in another tab" : ""}${s.writer_held_elsewhere ? " · writer held by another process" : ""}</span>
      <button type="button" data-sx-act="reopen" data-key="${esc(s.study_key)}" data-testid="sx-reopen-${esc(s.study_key)}">${s.open_here ? "Take over" : "Reopen"}</button></li>`).join("")
    : '<li class="sub">No studies created by this editor yet.</li>';
  $("sx-dialog-title").textContent = "Studies";
  $("sx-dialog-body").innerHTML = `
    <div class="sx-dialog-sec"><h3>New study</h3>
      <p class="sub">Creates a blank local study in the server's study folder (${esc(res.data?.folder_label || "")}). Nothing is built or solved.</p>
      <div class="row"><label class="grow">Title <input id="sx-new-title" type="text" value="Plate exercise" maxlength="60" data-testid="sx-new-title"></label>
      <button type="button" class="p" data-sx-act="create" data-testid="sx-create">New study</button></div></div>
    <div class="sx-dialog-sec"><h3>Reopen</h3><ul class="sx-study-list">${rows}</ul></div>
    <div class="sx-dialog-sec"><h3>Inspect an existing model</h3><p class="sub">Imported models and studies open read-only in the <a href="/">Workbench</a> (launch with <span class="sx-mono">--model</span> or <span class="sx-mono">--study</span>). They never become writable here.</p></div>`;
  if (!$("sx-dialog").open) $("sx-dialog").showModal();
}

async function createStudy() {
  const title = $("sx-new-title")?.value || "Plate exercise";
  newContext();
  const t = drafts.ticket("study");
  const res = await api("/api/study/create", { title });
  if (!drafts.latest(t)) return; // a newer study action superseded this reply
  if (!res.ok) return handleError(res, "New study");
  leaveContext();
  $("sx-dialog").close();
  expireChat("another study was opened");
  applyView(res.data);
  banner(`New study <b>${esc(res.data.study.title)}</b> at revision r0. Enter the plate or ask the offline assistant, then review the proposed model.`);
}

async function reopen(key, takeOver = false) {
  newContext();
  let t = drafts.ticket("study");
  let res = await api("/api/study/reopen", { study_key: key, take_over: takeOver });
  if (!drafts.latest(t)) return;
  if (res.status === 409 && res.data.error_code === "study_open_elsewhere") {
    if (!window.confirm(`${res.data.error}\n\nTake over editing in this tab?`)) return;
    t = drafts.ticket("study");
    res = await api("/api/study/reopen", { study_key: key, take_over: true });
    if (!drafts.latest(t)) return;
  }
  if (!res.ok) return handleError(res, "Reopen");
  leaveContext();
  if ($("sx-dialog").open) $("sx-dialog").close();
  expireChat(takeOver ? "editing was taken over" : "the study was reopened");
  applyView(res.data);
  const chk = res.data.saved?.check;
  banner(chk && chk.ok === false
    ? `<b>Reopened r${esc(res.data.study.saved_revision)}</b>, but the saved edges did not resolve: ${esc((chk.issues || []).map((i) => i.message).join(" "))}`
    : `Reopened <b>${esc(res.data.study.title)}</b> at saved revision r${esc(res.data.study.saved_revision)}; edges re-resolved on the rebuilt geometry. No analysis was started.`,
    chk && chk.ok === false ? "error" : "info");
}

async function closeStudy() {
  if (!S.view) return;
  const key = S.view.study.study_key;
  newContext();
  const t = drafts.ticket("study");
  const res = await api("/api/study/close", auth());
  if (!drafts.latest(t)) return;
  if (!res.ok) return handleError(res, "Close study");
  leaveContext();
  S.view = null;
  S.lease = null;
  S.form = blankDefinition();
  expireChat("the study was closed");
  render();
  banner(`<b>Study closed; writer released.</b> Key <span class="sx-mono" data-testid="sx-closed-key">${esc(key)}</span>. You can now run the verification command, then reopen the study from <b>Studies</b>.`);
}

// ------------------------------------------------------------------ preview / review
function markEdited() {
  drafts.edit(); // 3A.1 R1: any in-flight review is now for an older draft
  S.dirty = true;
  if (S.view?.preview) S.stale = true; // the shown review no longer matches the draft
  renderReview(); // never re-render the form while the owner types
  renderViewport();
  renderTree();
  clearTimeout(previewTimer);
  previewTimer = setTimeout(() => preview(), 650);
}

async function preview(source) {
  if (!S.view) return;
  clearTimeout(previewTimer);
  // the draft stays dirty; the review is rebuilt once the pending operation settles
  if (locked() || S.applying) return;
  const ticket = drafts.ticket(ctxKey());
  S.previewBusy = true;
  renderReview();
  const src = source || (S.view.draft?.assistant ? "assistant" : "direct");
  const res = await api("/api/study/preview", { ...auth(), definition: definitionForServer(S.form), source: src, draft_seq: ticket.seq });
  // a reply (success or error) for an older draft, study, lease or context is ignored
  if (!drafts.accept(ticket, ctxKey())) return;
  S.previewBusy = false;
  if (!res.ok) {
    if (res.data?.error_code === "stale_draft") return;
    return handleError(res, "Preview");
  }
  const issues = res.data.issues || [];
  applyView(res.data, { keepForm: true });
  S.dirty = false;
  S.lastIssues = res.data.ok === false ? issues : [];
  render();
}

const currentBlockers = () => applyBlockers({ view: S.view, dirty: S.dirty, stale: S.stale, busy: S.previewBusy, applying: S.applying, uncertain: applies.uncertain, op: S.op?.label });

/** A NEW Apply of the shown review (refused while an earlier save's outcome is unknown). */
async function applySave() {
  const pv = S.view?.preview;
  if (!pv || currentBlockers().length) return;
  const t = drafts.ticket(ctxKey());
  const p = applies.begin({
    proposalId: pv.proposal_id, definition: definitionForServer(S.form), gen: drafts.gen, seq: t.seq,
    body: { ...auth(), expected_revision: pv.base_revision, candidate_hash: pv.candidate_hash },
  });
  if (!p) return;
  p.ctx = ctxKey();
  S.applying = true;
  renderReview();
  const res = await api("/api/study/apply", p.body);
  S.applying = false;
  settleApply(res, p);
}

/**
 * 3A.1 correction (C3, second review): the recovery action belongs to the pending operation,
 * not to the transient notice. It stays in the define and review panes until settled.
 */
function saveStatusButton(where) {
  return `<button type="button" class="link" data-sx-act="save-status" data-testid="sx-save-status-${where}"${S.applying ? " disabled" : ""}>Check save status</button>`;
}

/**
 * "Check save status": re-send the uncertain operation exactly (same operation ID, review,
 * definition and sequence). The ledger returns the recorded outcome, or this one reviewed
 * save happens once. It is distinct from Apply and never carries a newer edit.
 */
async function saveStatus() {
  const p = applies.pending;
  const body = applies.retryBody();
  if (!body || S.applying) return;
  S.applying = true;
  render();
  const res = await api("/api/study/apply", body);
  S.applying = false;
  settleApply(res, p);
}

function settleApply(res, p) {
  if (res.status === 0) {
    applies.lost();
    clearTimeout(previewTimer);
    banner(`<span data-testid="sx-save-uncertain"><b>No response from the server: the outcome of Apply and save is unknown.</b> Editing is paused. <b>Check save status</b> re-sends the same request (operation <span class="sx-mono">${esc(p.opId)}</span>, review <span class="sx-mono">${esc(p.proposalId)}</span>): the server returns the recorded save, or saves this reviewed model once. It never saves a newer edit.</span> <button type="button" class="link" data-sx-act="save-status" data-testid="sx-save-status">Check save status</button>`, "warn");
    render();
    return;
  }
  applies.settle();
  const editedDuringSave = drafts.gen !== p.gen;
  if (p.ctx !== ctxKey()) { render(); return; } // another study or lease is shown now
  if (!res.ok) {
    render();
    handleError(res, "Apply and save");
    if (editedDuringSave) markEdited(); // edits made during the save get a fresh review
    return;
  }
  S.lastApply = res.data;
  newContext();
  expireChat(`saved revision r${res.data.revision}`);
  applyView(res.data, { keepForm: editedDuringSave });
  banner(`<b>Saved revision r${esc(res.data.revision)}</b>${res.data.replayed ? " (already saved; recorded outcome returned)" : ""}. Review <span class="sx-mono" data-testid="sx-saved-review">${esc(res.data.proposal_id)}</span>, approval <span class="sx-mono" data-testid="sx-saved-approval">${esc(res.data.approval_id)}</span>, journal entry <span data-testid="sx-saved-journal">${esc(res.data.journal_seq)}</span>. No analysis was started.${editedDuringSave ? " Your edits made during the save are kept as an unreviewed draft on the new revision." : ""}`, "ok");
  if (editedDuringSave) markEdited();
}

/** Re-read the server's view (after a refused stale request); ordered like any reply. */
async function refreshState() {
  const t = drafts.ticket(ctxKey());
  const res = await api("/api/study/state", auth());
  if (!drafts.accept(t, ctxKey()) || !res.ok) return;
  applyView(res.data);
}

async function discard() {
  if (locked()) return;
  const pv = S.view?.preview;
  newContext();
  const t = drafts.ticket(ctxKey());
  beginOp("discard", "Discarding the review", t);
  const res = await api("/api/study/discard", { ...auth(), proposal_id: pv?.proposal_id, draft_seq: t.seq });
  const mine = drafts.accept(t, ctxKey());
  endOp(t);
  if (!mine) { render(); return; } // a newer action or another study owns the screen now
  if (!res.ok) {
    if (["stale_discard", "stale_draft"].includes(res.data?.error_code)) {
      banner("That review was already replaced; the current review was kept and nothing was changed.", "info");
      return refreshState();
    }
    render();
    return handleError(res, "Discard");
  }
  applyView(res.data);
  banner(`Discarded the proposed model; showing saved revision r${esc(res.data.study.saved_revision)}. Nothing was saved.`);
}

async function reconcile() {
  const t = drafts.ticket(ctxKey());
  const res = await api("/api/study/reconcile", auth());
  if (!drafts.latest(t)) return;
  if (!res.ok) return handleError(res, "Reconcile");
  applyView(res.data);
  banner(`Reconciled with the study on disk: saved revision r${esc(res.data.study.saved_revision)}.`, "ok");
}

// ------------------------------------------------------------------ assistant
function resetChat() {
  S.chat = { handle: null, conv: null, items: [], busy: false, n: 0, revision: null, expired: null, scope: null };
  S.inspector.export = null;
  S.inspector.records = {};
}

/**
 * 3A.1 R4: the server expires an assistant scope on save, takeover or close. The previous
 * conversation stays readable and exportable here until the owner starts a fresh one.
 */
function expireChat(reason) {
  if (S.chat.conv && !S.chat.expired) S.chat.expired = { reason };
  else if (!S.chat.conv) resetChat();
}

/** Owner decision on what a remote engineering conversation would send (never for the fixture). */
function confirmConsent(d) {
  return new Promise((resolve) => {
    $("sx-dialog-title").textContent = "Send to a remote assistant?";
    $("sx-dialog-body").innerHTML = `<div class="sx-dialog-sec" data-testid="sx-consent">
      <p><b>Destination:</b> ${esc(d.destination)} · model <span class="sx-mono">${esc(d.model)}</span>${d.profile ? ` · profile ${esc(d.profile)} (revision ${esc(d.profile_revision)}, activation ${esc(d.activation)})` : ""}</p>
      <p><b>Scope:</b> study <span class="sx-mono">${esc(d.study_key)}</span>, saved revision r${esc(d.saved_revision)} · powers: ${esc((d.powers || []).join(", "))} · tool: <span class="sx-mono">${esc((d.allowed_tools || []).join(", "))}</span></p>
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
  const src = await api("/api/study/assistant", auth());
  if (S.chat !== chat) return false;
  if (!src.ok) { handleError(src, "Assistant"); return false; }
  let conv = await api("/api/live/authorize", { snapshot_handle: src.data.snapshot_handle });
  if (S.chat !== chat) return false;
  if (conv.status === 428 && conv.data.error_code === "engineering_consent_required") {
    const d = conv.data.disclosure;
    if (!(await confirmConsent(d))) { banner("Nothing was sent. The assistant needs your approval for this remote destination.", "info"); return false; }
    if (S.chat !== chat) return false;
    // 3A.1 correction (C5): echo exactly the fields the server binds consent to (profile and
    // activation included); the server recomputes them and refuses any mismatch
    const fields = d.consent_fields || ["study_key", "saved_revision", "model", "destination"];
    conv = await api("/api/live/authorize", { snapshot_handle: src.data.snapshot_handle, engineering_consent: {
      acknowledged: true, ...Object.fromEntries(fields.map((k) => [k, d[k]])) } });
    if (S.chat !== chat) return false;
  }
  if (!conv.ok) { handleError(conv, "Assistant"); return false; }
  chat.handle = src.data.snapshot_handle;
  chat.conv = conv.data.conversation_id;
  chat.revision = src.data.saved_revision;
  chat.scope = conv.data.engineering_scope || null;
  return true;
}

async function freshConversation() {
  resetChat();
  renderAssistant();
  if (S.inspector.open) renderInspector();
}

async function send() {
  const box = $("sx-ask");
  const q = box?.value || "";
  if (!q.trim() || S.chat.busy || !S.view) return;
  if (S.chat.expired) { renderAssistant(); return; }
  // 3A.1 correction (C1/C3): this request belongs to THIS conversation object; a reply or
  // error for it never enters a fresh conversation (it stays in the Inspector export)
  const chat = S.chat;
  chat.busy = true;
  chat.items.push({ role: "user", text: q });
  box.value = "";
  renderAssistant();
  if (!(await ensureConversation(chat))) { chat.busy = false; if (S.chat === chat) renderAssistant(); return; }
  chat.n += 1;
  const rid = `q${chat.n}-${crypto.getRandomValues(new Uint32Array(1))[0].toString(36)}`;
  const res = await api("/api/live/ask", { conversation_id: chat.conv, snapshot_handle: chat.handle, request_id: rid, question: q });
  chat.busy = false;
  if (S.chat !== chat) return;
  if (!res.ok) {
    chat.items.push({ role: "error", text: res.data.error || "The assistant request failed." });
    if (["engineering_scope_expired", "engineering_consent_stale", "engineering_consent_required", "engineering_consent_revoked", "conversation_replaced"].includes(res.data.error_code)) {
      chat.expired = { reason: res.data.error };
    }
  } else {
    chat.items.push({
      role: "assistant", rid, text: res.data.text || "", status: res.data.status,
      original: res.data.original_response?.original?.text ?? null,
      proposals: res.data.proposals || [], attempts: (res.data.activity || []).filter((a) => a.kind === "tool"),
    });
  }
  S.inspector.export = null;
  renderAssistant();
  if (S.inspector.open) loadInspector();
}

async function adopt(apid) {
  if (locked()) return;
  newContext();
  const t = drafts.ticket(ctxKey());
  beginOp("adopt", "Loading the assistant proposal into the review", t);
  const res = await api("/api/study/adopt", { ...auth(), conversation_id: S.chat.conv, proposal_id: apid, draft_seq: t.seq });
  const mine = drafts.accept(t, ctxKey());
  endOp(t);
  if (!mine) { render(); return; }
  if (!res.ok) {
    render();
    if (res.data?.error_code === "stale_draft") return banner("A newer edit already reached the server; the proposal was not loaded.", "info");
    return handleError(res, "Review proposal");
  }
  applyView(res.data);
  banner(`Loaded assistant proposal <span class="sx-mono">${esc(apid)}</span> into the review. Check the highlighted edges and values; change anything before deciding.`);
}

// ------------------------------------------------------------------ rendering
/** Re-render while keeping keyboard focus and caret in the same form control. */
function withFocus(fn) {
  const a = document.activeElement;
  const sel = a && a.dataset ? Object.entries(a.dataset).find(([k]) => k.startsWith("sx")) : null;
  const caret = a && typeof a.selectionStart === "number" ? [a.selectionStart, a.selectionEnd] : null;
  fn();
  if (!sel) return;
  const attr = sel[0].replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);
  const again = document.querySelector(`[data-${attr}="${CSS.escape(sel[1])}"]`);
  if (again && again !== document.activeElement) {
    again.focus({ preventScroll: true });
    if (caret && typeof again.setSelectionRange === "function") again.setSelectionRange(...caret);
  }
}

function render() {
  withFocus(renderAllPanes);
}

function renderAllPanes() {
  renderHeader();
  renderBanner();
  renderTree();
  renderProps();
  renderViewport();
  renderHistory();
  renderDefine();
  renderAssistant();
  renderReview();
  if (S.inspector.open) renderInspector();
}

function renderHeader() {
  const v = S.view;
  $("sx-title").textContent = v ? v.study.title : "No study open";
  $("sx-title").title = v ? `Study key ${v.study.study_key}` : "";
  $("sx-rev").hidden = !v;
  $("sx-state").hidden = !v;
  $("sx-close").hidden = !v;
  if (v) {
    $("sx-rev").textContent = `Saved r${v.study.saved_revision}`;
    $("sx-state").textContent = modelStateLabel(v.study.model_state);
  }
  const path = S.status?.config?.execution_path;
  $("sx-status").textContent = !v ? "● No study open"
    : S.leaseLost ? "● Editing taken over in another tab · read-only here" : `● Writer ${v.study.writer}`;
  $("sx-foot").textContent = `Assistant: ${path?.label || "unavailable"} · proposal-only (cannot apply, save or solve)`;
}

function renderBanner() {
  const el = $("sx-banner");
  el.hidden = !S.notice;
  el.className = `sx-banner ${S.notice?.kind || ""}`;
  el.innerHTML = S.notice ? `<span class="grow">${S.notice.html}</span><button type="button" class="plain" data-sx-act="dismiss" aria-label="Dismiss">✕</button>` : "";
}

function shownModel() {
  const v = S.view;
  if (!v) return null;
  if (v.preview) return { kind: "proposed", edges: v.preview.edges, def: v.preview.definition, origins: v.preview.origins };
  if (v.saved?.check?.edges) return { kind: "saved", edges: v.saved.check.edges, def: v.saved.definition, origins: null };
  return null;
}

function renderTree() {
  const v = S.view;
  const el = $("sx-tree");
  if (!v) { el.innerHTML = '<p class="sub sx-pad">Open or create a study from <b>Studies</b>.</p>'; return; }
  const m = shownModel();
  const def = m?.def || definitionForServer(S.form);
  const item = (id, label, sub, extra = "") => `<button type="button" class="sx-node${S.selected === id ? " sel" : ""}" data-sx-sel="${esc(id)}" title="${esc(label)}${sub ? ` · ${esc(sub)}` : ""}" ${extra}><span class="sx-node-label">${esc(label)}</span>${sub ? `<small>${esc(sub)}</small>` : ""}</button>`;
  const edges = EDGES.map((e) => {
    const ed = (def.edges || []).find((x) => x.edge === e);
    return item(`edge:${e}`, `${EDGE_LABEL[e]} edge`, edgeConditionText(ed), `data-testid="sx-node-edge-${e}"`);
  }).join("");
  el.innerHTML = `
    <div class="sx-group">Study <span class="sx-mono">${esc(v.study.study_key)}</span></div>
    ${item("study", "Study", `saved r${v.study.saved_revision} · ${modelStateLabel(v.study.model_state)}`)}
    <div class="sx-group">${m?.kind === "proposed" ? (S.stale || S.dirty ? "Previous review (out of date)" : "Proposed model (not saved)") : m ? `Saved revision r${v.study.saved_revision}${S.dirty ? " (draft changed)" : ""}` : "No geometry yet"}</div>
    ${m ? item("part", "Plate", `${formatQty(def.width)} × ${formatQty(def.height)} · depth ${formatQty(def.depth)}`) : ""}
    ${m ? item("material", def.material?.name || "Material", `k = ${formatQty(def.material?.k)}`, 'data-testid="sx-node-material"') : ""}
    ${m ? edges : ""}
    ${m ? item("mesh", "Mesh", `target ${formatQty(def.mesh_size)} · linear triangles`) : ""}`;
}

function renderProps() {
  const el = $("sx-props");
  const m = shownModel();
  const v = S.view;
  if (!v) { el.innerHTML = ""; return; }
  const kv = (k, val) => `<div class="sx-kv"><span>${esc(k)}</span><b>${val}</b></div>`;
  const sel = S.selected || "study";
  let html = "";
  if (sel === "study") {
    html = kv("Study key", `<span class="sx-mono">${esc(v.study.study_key)}</span>`) + kv("Saved revision", `r${esc(v.study.saved_revision)}`)
      + kv("State", esc(modelStateLabel(v.study.model_state))) + kv("Journal entries", esc(v.study.journal_count))
      + kv("Pending owner action", esc(v.pending_action)) + kv("Writer", esc(v.study.writer));
  } else if (sel.startsWith("edge:") && m) {
    const e = (m.edges || []).find((x) => `edge:${x.edge}` === sel);
    const de = (m.def.edges || []).find((x) => `edge:${x.edge}` === sel);
    if (e) {
      const ext = e.extent_m || {};
      html = kv("Selection", esc(e.selection)) + kv("Condition", `${esc(e.condition)}: ${esc(edgeConditionText(de))}`)
        + kv("Resolved curves", `${esc(e.members)} (geometry tags ${esc((e.tags || []).join(", "))})`)
        + kv("Owner", esc((e.owners || []).join(", "))) + kv("Length", mm(e.length_m))
        + kv("x extent", `${mm(ext.x_m?.[0])} – ${mm(ext.x_m?.[1])}`) + kv("y extent", `${mm(ext.y_m?.[0])} – ${mm(ext.y_m?.[1])}`)
        + kv("Heat-flow area", e.physical_area_m2 != null ? `${+e.physical_area_m2.toPrecision(6)} m² (length × depth)` : "—")
        + kv("Check", e.ok ? "resolved as intended" : '<span class="sx-bad">problem — see review</span>')
        + (m.origins ? kv("Value from", esc(originLabel(m.origins[`edges.${e.edge}`]))) : "");
    }
  } else if (sel === "material" && m) {
    html = kv("Name", esc(m.def.material?.name)) + kv("k (constant, isotropic)", esc(formatQty(m.def.material?.k)))
      + kv("Assigned to", "Plate (whole body)") + kv("Source", m.origins ? esc(originLabel(m.origins["material.k"])) : `saved r${esc(v.study.saved_revision)}`)
      + kv("Density, specific heat", "1000 placeholders (steady results do not use them)");
  } else if (sel === "part" && m) {
    html = kv("Shape", "Rectangle at (0, 0)") + kv("Width", esc(formatQty(m.def.width))) + kv("Height", esc(formatQty(m.def.height)))
      + kv("Out-of-plane depth", esc(formatQty(m.def.depth))) + kv("Analysis", "Planar steady conduction, no generation");
  } else if (sel === "mesh" && m) {
    html = kv("Global target size", esc(formatQty(m.def.mesh_size))) + kv("Elements", "Linear triangles (native)");
  }
  el.innerHTML = html || '<p class="sub">Select an object.</p>';
}

function renderViewport() {
  const svg = $("sx-svg");
  const m = shownModel();
  const v = S.view;
  const label = $("sx-view-label");
  $("sx-next").textContent = v ? v.next_step : "";
  if (!v || !m) {
    label.textContent = v ? "Blank study · nothing built yet" : "No study open";
    svg.innerHTML = `<text x="380" y="215" text-anchor="middle" class="sx-empty">${v ? "Blank study at r0. Enter the plate or ask the offline assistant;" : "Open or create a study from Studies."}</text>
      <text x="380" y="240" text-anchor="middle" class="sx-empty">${v ? "the geometry appears here after the server builds the proposed model." : ""}</text>`;
    return;
  }
  const outdated = m.kind === "proposed" && (S.stale || S.dirty);
  label.innerHTML = m.kind === "proposed"
    ? (outdated
      ? `<span class="sx-tag stale" data-testid="sx-view-outdated">Previous review · out of date</span> the draft changed; a fresh review is being built`
      : `<span class="sx-tag prop">Proposed model · not saved</span> on base r${esc(v.preview.base_revision)}`)
    : `<span class="sx-tag saved">Saved revision r${esc(v.study.saved_revision)}</span>${S.dirty ? ' <span class="sx-tag stale" data-testid="sx-view-outdated">last saved view · draft has unreviewed changes</span>' : ""}`;
  const savedEdges = m.kind === "proposed" ? v.saved?.check?.edges : null;
  const bbox = edgesBBox([...(m.edges || []), ...(savedEdges || [])]);
  if (!bbox) { svg.innerHTML = ""; return; }
  const T = fitTransform(bbox, 760, 460, 135);
  const poly = (pts) => pts.map((p) => `${T.px(p[0]).toFixed(1)},${T.py(p[1]).toFixed(1)}`).join(" ");
  const [x0, y0, x1, y1] = edgesBBox(m.edges);
  let html = `<defs><pattern id="sx-hatch" width="8" height="8" patternUnits="userSpaceOnUse"><path d="M0 8L8 0" stroke="#7d93a3" stroke-width="1.2"/></pattern></defs>`;
  if (savedEdges) {
    html += savedEdges.map((e) => (e.points_m || []).map((pts) => `<polyline points="${poly(pts)}" class="sx-saved-outline"/>`).join("")).join("");
  }
  html += `<rect x="${T.px(x0)}" y="${T.py(y1)}" width="${T.px(x1) - T.px(x0)}" height="${T.py(y0) - T.py(y1)}" class="sx-body ${m.kind}${outdated ? " outdated" : ""}"/>`;
  // 3A.1 R5: hot/cold from the server's validated kelvin values, never raw entries
  const styles = edgeTemperatureStyles(m.edges);
  for (const e of m.edges || []) {
    const de = (m.def.edges || []).find((x) => x.edge === e.edge) || {};
    const cls = `${styles[e.edge] || "fix"}${outdated ? " outdated" : ""}`;
    const kText = e.kind === "fixed_temperature" && typeof e.temperature_K === "number" ? ` (${+e.temperature_K.toFixed(2)} K)` : "";
    const full = `${EDGE_LABEL[e.edge]} edge · ${edgeConditionText(de)}${kText}${styles[e.edge] === "hot" ? " · hotter" : styles[e.edge] === "cold" ? " · colder" : styles[e.edge] === "equal" ? " · equal temperatures" : ""}`;
    for (const pts of e.points_m || []) {
      html += `<polyline points="${poly(pts)}" class="sx-edge ${cls}${S.selected === `edge:${e.edge}` ? " sel" : ""}${e.ok ? "" : " bad"}" data-sx-sel="edge:${e.edge}" data-testid="sx-edge-${e.edge}" data-style="${esc(styles[e.edge] || "")}"><title>${esc(full)}</title></polyline>`;
    }
    const mid = (e.points_m?.[0] || [[0, 0]])[Math.floor(((e.points_m?.[0] || []).length - 1) / 2)] || [0, 0];
    const side = e.edge === "left" || e.edge === "right";
    const off = { left: [-14, -4, "end"], right: [14, -4, "start"], top: [0, -14, "middle"], bottom: [0, 24, "middle"] }[e.edge];
    const tx = T.px(mid[0]) + off[0];
    const ty = T.py(mid[1]) + off[1];
    const mark = styles[e.edge] === "hot" ? " ▲" : styles[e.edge] === "cold" ? " ▼" : "";
    html += side
      ? `<text x="${tx}" y="${ty}" text-anchor="${off[2]}" class="sx-edge-label ${cls}" data-sx-sel="edge:${e.edge}" data-testid="sx-label-${e.edge}"><title>${esc(full)}</title><tspan x="${tx}">${esc(EDGE_LABEL[e.edge])}${mark}</tspan><tspan x="${tx}" dy="16">${esc(truncate(shortCondition(de), 12))}</tspan></text>`
      : `<text x="${tx}" y="${ty}" text-anchor="${off[2]}" class="sx-edge-label ${cls}" data-sx-sel="edge:${e.edge}" data-testid="sx-label-${e.edge}"><title>${esc(full)}</title>${esc(EDGE_LABEL[e.edge])} · ${esc(truncate(shortCondition(de), 14))}</text>`;
  }
  const ytop = T.py(y1) - 44;
  html += `<line x1="${T.px(x0)}" y1="${ytop}" x2="${T.px(x1)}" y2="${ytop}" class="sx-dim"/><text x="${(T.px(x0) + T.px(x1)) / 2}" y="${ytop - 6}" text-anchor="middle" class="sx-dim-label" data-testid="sx-dim-width">${esc(formatQty(m.def.width))}</text>`;
  const xl = T.px(x0) - 112;
  html += `<line x1="${xl}" y1="${T.py(y0)}" x2="${xl}" y2="${T.py(y1)}" class="sx-dim"/><text transform="translate(${xl - 8} ${(T.py(y0) + T.py(y1)) / 2}) rotate(-90)" text-anchor="middle" class="sx-dim-label">${esc(formatQty(m.def.height))}</text>`;
  const matFull = `${m.def.material?.name || ""} · k ${formatQty(m.def.material?.k)}`;
  const matMax = Math.max(8, Math.floor((T.px(x1) - T.px(x0) - 16) / 7.5));
  html += `<text x="${(T.px(x0) + T.px(x1)) / 2}" y="${(T.py(y0) + T.py(y1)) / 2}" text-anchor="middle" class="sx-mat-label" data-testid="sx-mat-label"><title>${esc(matFull)}</title>${esc(truncate(matFull, matMax))}</text>`;
  html += `<text x="380" y="448" text-anchor="middle" class="sx-depth-label">Depth ${esc(formatQty(m.def.depth))} perpendicular to the screen · mesh target ${esc(formatQty(m.def.mesh_size))}${savedEdges ? " · dashed: saved r" + esc(v.study.saved_revision) : ""}</text>`;
  svg.innerHTML = html;
}

function renderHistory() {
  const v = S.view;
  const el = $("sx-history");
  if (!v || !v.revisions.length) { el.innerHTML = ""; return; }
  const runs = v.runs || [];
  // 3A.1 C4: binding, lifecycle and evidence are shown separately; nothing is hidden
  const runHtml = (x) => {
    const l = runStatusLabel(x);
    return `<span class="sx-run" data-testid="sx-run-${esc(x.run_id)}"><span class="sx-mono">${esc(x.run_id)}</span>${x.mesh ? ` (${esc(x.mesh.nodes)} nodes)` : ""} · <span class="sx-tag ${l.tone}">${esc(l.text)}</span>${l.problems.length ? ` <small class="sx-issue">${esc(l.problems.join("; "))}</small>` : ""}</span>`;
  };
  const listed = new Set(unlistedRuns(runs, v.revisions).map((x) => x.run_id));
  const rows = v.revisions.map((r) => {
    const rr = runs.filter((x) => x.revision === r.revision && !listed.has(x.run_id));
    const runTxt = rr.length ? rr.map(runHtml).join("; ") : '<span class="sub">no run · unsolved</span>';
    return `<tr><td>r${esc(r.revision)}</td><td class="sx-mono">${esc(r.proposal_id)}</td><td>${esc(r.journal_seq)}</td><td>${runTxt}</td></tr>`;
  }).join("");
  const other = runs.filter((x) => listed.has(x.run_id));
  const otherRow = other.length ? `<tr data-testid="sx-other-runs"><td>—</td><td colspan="2">Not bound to a saved baseline revision</td><td>${other.map((x) => `${x.revision != null ? `names r${esc(x.revision)}: ` : ""}${runHtml(x)}`).join("; ")}</td></tr>` : "";
  el.innerHTML = `<table class="sx-table" data-testid="sx-revisions"><thead><tr><th>Revision</th><th>Reviewed proposal</th><th>Journal</th><th>Runs (verification command)</th></tr></thead><tbody>${rows}${otherRow}</tbody></table>`;
}

function field(label, key, q, units, fieldIssues, origin, extra = "") {
  const issues = fieldIssues[key] || [];
  const opts = units.map((u) => `<option value="${esc(u)}"${q?.unit === u ? " selected" : ""}>${esc(UNIT_TEXT[u] || u)}</option>`).join("");
  return `<div class="sx-field${issues.length ? " invalid" : ""}" data-field="${esc(key)}">
    <label for="sx-f-${esc(key)}">${esc(label)}</label>
    <div class="row"><input id="sx-f-${esc(key)}" type="text" inputmode="decimal" value="${esc(q?.value ?? "")}" data-sx-in="${esc(key)}" data-testid="sx-in-${esc(key)}" aria-invalid="${issues.length > 0}" ${extra}>
    <select data-sx-unit="${esc(key)}" aria-label="${esc(label)} unit">${opts}</select></div>
    ${origin ? `<small class="sx-origin ${esc(origin.source)}">${esc(originLabel(origin))}${origin.assistant_value ? ` (assistant proposed ${esc(formatQty(origin.assistant_value))})` : ""}</small>` : ""}
    ${issues.map((i) => `<small class="sx-issue">${esc(i.message)}</small>`).join("")}</div>`;
}

function renderDefine() {
  const el = $("sx-define");
  el.hidden = S.tab !== "define";
  if (S.tab !== "define") return;
  if (!S.view) { el.innerHTML = '<p class="sub sx-pad">No study open.</p>'; return; }
  const f = S.form;
  const seen = new Set();
  const issues = issuesByField([...(S.view.preview?.issues || []), ...(S.lastIssues || []), ...(S.view.draft?.issues || [])]
    .filter((i) => { const k = `${i.field}|${i.code}|${i.message}`; if (seen.has(k)) return false; seen.add(k); return true; }));
  const org = S.view.preview?.origins || S.view.draft?.origins || {};
  const edgeRows = EDGES.map((e) => {
    const ed = f.edges.find((x) => x.edge === e) || { edge: e, kind: "" };
    const iss = issues[`edges.${e}`] || [];
    const tq = ed.temperature || { value: null, unit: "K" };
    return `<div class="sx-edge-row${S.selected === `edge:${e}` ? " sel" : ""}${iss.length ? " invalid" : ""}" data-field="edges.${e}" data-sx-sel="edge:${e}" data-testid="sx-edge-row-${e}">
      <b>${EDGE_LABEL[e]}</b>
      <select data-sx-kind="${e}" aria-label="${EDGE_LABEL[e]} edge condition" data-testid="sx-kind-${e}">
        <option value=""${!ed.kind ? " selected" : ""}>Choose…</option>
        <option value="fixed_temperature"${ed.kind === "fixed_temperature" ? " selected" : ""}>Fixed temperature</option>
        <option value="adiabatic"${ed.kind === "adiabatic" ? " selected" : ""}>Insulated (adiabatic)</option></select>
      ${ed.kind === "fixed_temperature" ? `<input type="text" inputmode="decimal" value="${esc(tq.value ?? "")}" data-sx-temp="${e}" aria-label="${EDGE_LABEL[e]} edge temperature" data-testid="sx-temp-${e}">
        <select data-sx-tunit="${e}" aria-label="${EDGE_LABEL[e]} temperature unit">${UNITS.temperature.map((u) => `<option value="${u}"${tq.unit === u ? " selected" : ""}>${esc(UNIT_TEXT[u] || u)}</option>`).join("")}</select>` : ""}
      ${org[`edges.${e}`] ? `<small class="sx-origin ${esc(org[`edges.${e}`].source)}">${esc(originLabel(org[`edges.${e}`]))}</small>` : ""}
      ${iss.map((i) => `<small class="sx-issue">${esc(i.message)}</small>`).join("")}</div>`;
  }).join("");
  const general = [...(issues.edges || []), ...(issues.general || []), ...(issues.definition || [])];
  const lock = S.op ? `${S.op.label}: editing is paused until the server answers.`
    : applies.uncertain ? "The outcome of Apply and save is unknown: editing is paused until Check save status settles it." : "";
  el.innerHTML = `${lock ? `<p class="sx-op" role="status" data-testid="sx-op-pending">${esc(lock)}${applies.uncertain ? ` ${saveStatusButton("define")}` : ""}</p>` : ""}<fieldset class="sx-fs"${lock ? " disabled" : ""}><div class="sx-card"><div class="sx-caps">Plate · planar steady conduction</div>
    <p class="sub">One rectangle at (0, 0), no internal generation, no other heat exchange. Enter every value with its unit; ThermalFEA converts to SI and never assumes a missing value.</p>
    <div class="sx-grid2">${field("Width", "width", f.width, UNITS.length, issues, org.width)}${field("Height", "height", f.height, UNITS.length, issues, org.height)}</div>
    ${field("Out-of-plane depth (required)", "depth", f.depth, UNITS.length, issues, org.depth)}
    <div class="sx-field${(issues["material.name"] || []).length ? " invalid" : ""}" data-field="material.name"><label for="sx-f-matname">Material name</label>
      <input id="sx-f-matname" type="text" maxlength="64" value="${esc(f.material.name)}" data-sx-matname data-testid="sx-in-matname">
      ${org["material.name"] ? `<small class="sx-origin ${esc(org["material.name"].source)}">${esc(originLabel(org["material.name"]))}</small>` : ""}
      ${(issues["material.name"] || []).map((i) => `<small class="sx-issue">${esc(i.message)}</small>`).join("")}</div>
    ${field("Thermal conductivity k (constant, isotropic)", "material.k", f.material.k, UNITS.conductivity, issues, org["material.k"])}
    <div class="sx-caps">Edges (each needs one condition)</div>${edgeRows}
    ${general.map((i) => `<small class="sx-issue">${esc(i.message)}</small>`).join("")}
    ${field("Mesh target size (linear triangles)", "mesh_size", f.mesh_size, UNITS.length, issues, org.mesh_size)}
    <div class="row sx-actions"><button type="button" class="p" data-sx-act="preview" data-testid="sx-preview">Preview proposed model</button></div></div></fieldset>`;
}

function renderAssistant() {
  const el = $("sx-assistant");
  el.hidden = S.tab !== "assistant";
  if (S.tab !== "assistant") return;
  const path = S.status?.config?.execution_path;
  const items = S.chat.items.map((m) => {
    if (m.role === "user") return `<div class="sx-msg user">${esc(m.text)}</div>`;
    if (m.role === "error") return `<div class="sx-msg err">${esc(m.text)}</div>`;
    const props = (m.proposals || []).map((p) => `<div class="sx-prop-card" data-testid="sx-proposal-card"><b>Proposal <span class="sx-mono">${esc(p.proposal_id)}</span></b> · ${esc(p.tool)} · not applied
      <button type="button" class="p" data-sx-act="adopt" data-apid="${esc(p.proposal_id)}" data-testid="sx-adopt">Review proposal</button></div>`).join("");
    const att = (m.attempts || []).map((a) => `<li>${esc(a.tool)}: ${esc(a.outcome)} — ${esc(a.description)}</li>`).join("");
    return `<div class="sx-msg bot" data-testid="sx-reply"><div class="sx-md">${renderSafeMarkdown(m.text)}</div>
      ${att ? `<ul class="sx-attempts">${att}</ul>` : ""}${props}
      ${m.original != null ? `<details class="sx-orig"><summary>Original response (as received)</summary><pre>${esc(m.original)}</pre></details>` : ""}</div>`;
  }).join("");
  const scope = S.chat.scope;
  const scopeLine = S.chat.conv
    ? `<p class="sub" data-testid="sx-chat-scope">Context: study <span class="sx-mono">${esc(S.view?.study?.study_key || "")}</span>, saved r${esc(S.chat.revision)} · ${esc(scope?.destination || "")} · proposal-only · ${S.chat.expired ? "<b>expired</b>" : "expires on save, takeover or close"}</p>` : "";
  // 3A.1 correction: the explanation gets the full row; the actions wrap underneath it
  const expiredBox = S.chat.expired ? `<div class="sx-banner warn stack" data-testid="sx-chat-expired"><span class="sx-banner-msg">The assistant context expired (${esc(S.chat.expired.reason)}). Earlier messages stay readable; proposals from it can no longer be reviewed. Export them first if you need them.</span>
      <span class="sx-banner-actions"><button type="button" class="link" data-sx-act="export-json">Download evidence (JSON)</button>
      <button type="button" class="p" data-sx-act="fresh-chat" data-testid="sx-fresh-chat">Start a fresh conversation</button></span></div>` : "";
  el.innerHTML = `<div class="sx-card"><div class="sx-caps">Assistant · ${esc(path?.label || "unavailable")}</div>${scopeLine}${expiredBox}
    <p class="sub">Proposal-only: the assistant can propose a plate with <span class="sx-mono">propose_plate</span>. It cannot apply, save, approve or solve, and it receives no model values.${path?.key === "offline_fixture" ? " This server uses the offline scripted fixture: it supplies one scripted tool call; ThermalFEA validates it." : ""}</p>
    <div class="sx-chat" data-testid="sx-chat">${items || '<p class="sub">No messages yet.</p>'}</div>
    <textarea id="sx-ask" rows="4" placeholder="Describe the plate (dimensions, depth, material k, edge conditions, mesh size)…" data-testid="sx-ask" ${S.view ? "" : "disabled"}></textarea>
    <div class="row sx-actions"><span class="sub grow">${S.chat.busy ? "Waiting for the assistant…" : ""}</span><button type="button" class="p" data-sx-act="send" data-testid="sx-send" ${S.chat.busy || !S.view || S.chat.expired ? "disabled" : ""}>Send</button></div></div>`;
}

function renderReview() {
  const el = $("sx-review");
  const v = S.view;
  if (!v) { el.innerHTML = ""; return; }
  const pv = v.preview;
  if (!pv) {
    const iss = S.lastIssues || [];
    el.innerHTML = `<div class="sx-card review"><div class="sx-caps">Review</div><p class="sub">${esc(v.next_step)}</p>
      ${S.previewBusy ? '<p class="sub">Building the proposed model…</p>' : ""}
      ${iss.length ? `<ul class="sx-issues" data-testid="sx-review-issues">${iss.map((i) => `<li class="${esc(i.severity)}">${esc(i.field ? `${i.field}: ` : "")}${esc(i.message)}</li>`).join("")}</ul>` : ""}</div>`;
    return;
  }
  const blockers = currentBlockers();
  const blocking = blockers.length > 0;
  const changes = (pv.changes || []).map((c) => `<li>${esc(c)}</li>`).join("") || "<li>No change</li>";
  const issues = (pv.issues || []).map((i) => `<li class="${esc(i.severity)}">${esc(i.field ? `${i.field}: ` : "")}${esc(i.message)}</li>`).join("");
  const edges = (pv.edges || []).map((e) => `<li data-sx-sel="edge:${e.edge}" class="${e.ok ? "" : "error"}">${esc(e.label)}: ${esc(e.condition)} → ${e.members} curve, ${mm(e.length_m)}, area ${e.physical_area_m2 != null ? +e.physical_area_m2.toPrecision(4) : "—"} m²${e.ok ? "" : " — not as intended"}</li>`).join("");
  const assumptions = (pv.assumptions || []).map((a) => `<li>${esc(a.subject)}: ${esc(typeof a.value === "number" ? +a.value.toPrecision(6) : a.value)}${a.unit ? ` ${esc(a.unit)}` : ""} <small>(${esc(a.source)})</small></li>`).join("");
  const origin = pv.origin?.input === "assistant"
    ? `Assistant proposal <span class="sx-mono">${esc(pv.origin.proposal_id)}</span>${(pv.origin.owner_corrections || []).length ? `; owner corrected ${esc(pv.origin.owner_corrections.join(", "))}` : "; no owner corrections"}`
    : "Direct entry by the owner";
  el.innerHTML = `<div class="sx-card review" data-testid="sx-review-card"><div class="sx-caps">Review · ${esc(pv.title)}</div>
    <div class="sx-kv"><span>Native review</span><b class="sx-mono" data-testid="sx-proposal-id">${esc(pv.proposal_id)}</b></div>
    <div class="sx-kv"><span>Base</span><b>saved r${esc(pv.base_revision)}</b></div>
    <div class="sx-kv"><span>Input</span><b>${origin}</b></div>
    <div class="sx-kv"><span>Authority</span><b>${esc(pv.authority?.class)}: the owner approves in this editor</b></div>
    ${S.stale || S.dirty ? '<p class="sx-issue" data-testid="sx-stale">The draft changed after this review was built; the review is refreshing. Apply is disabled until it matches.</p>' : ""}
    ${applies.uncertain ? `<div class="sx-op" role="status" data-testid="sx-save-uncertain-review">The outcome of Apply and save is unknown (operation <span class="sx-mono">${esc(applies.pending?.opId)}</span>). ${saveStatusButton("review")}</div>` : ""}
    ${blocking ? `<p class="sub" data-testid="sx-apply-why">Apply unavailable: ${esc(blockers.join(" "))}</p>` : ""}
    <div class="sx-caps">What changes</div><ul class="sx-changes" data-testid="sx-changes">${changes}</ul>
    <div class="sx-caps">Resolved edges (built geometry)</div><ul class="sx-edge-list">${edges}</ul>
    ${issues ? `<div class="sx-caps">Validation</div><ul class="sx-issues">${issues}</ul>` : '<p class="sub">Native validation: no findings.</p>'}
    <details><summary>Assumptions and steady-only placeholders</summary><ul>${assumptions}</ul></details>
    ${(pv.invalidates || []).length ? `<p class="sub">Saving makes ${esc(pv.invalidates.map((r) => r.run_id).join(", "))} historical (kept).</p>` : ""}
    <div class="row sx-actions">
      <button type="button" data-sx-act="discard" data-testid="sx-discard"${locked() ? " disabled" : ""}>Discard</button>
      <button type="button" class="p" data-sx-act="apply" data-testid="sx-apply" ${blocking ? "disabled" : ""} title="Approve exactly this reviewed model and save one revision (no analysis is started)">Apply and save</button>
    </div></div>`;
}

// ------------------------------------------------------------------ Agent Inspector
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
  if (!res.ok) return handleError(res, "Export");
  const text = fmt === "md" ? res.data.markdown : JSON.stringify(res.data.export, null, 2);
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: fmt === "md" ? "text/markdown" : "application/json" }));
  a.download = `thermalfea-3a-investigation.${fmt === "md" ? "md" : "json"}`;
  a.click();
  URL.revokeObjectURL(a.href);
}

function renderInspector() {
  const el = $("sx-inspector");
  el.hidden = !S.inspector.open;
  if (!S.inspector.open) return;
  const exp = S.inspector.export;
  const v = S.view;
  const studyTrace = v ? `<div class="sx-card"><div class="sx-caps">Study record (engineering state)</div>
    <div class="sx-kv"><span>Study key</span><b class="sx-mono">${esc(v.study.study_key)}</b></div>
    <div class="sx-kv"><span>Saved revision</span><b>r${esc(v.study.saved_revision)} (${esc(modelStateLabel(v.study.model_state))})</b></div>
    ${v.preview ? `<div class="sx-kv"><span>Open review</span><b class="sx-mono">${esc(v.preview.proposal_id)}</b></div><div class="sx-kv"><span>Candidate hash</span><b class="sx-mono">${esc(v.preview.candidate_hash)}</b></div>` : ""}
    ${(v.revisions || []).map((r) => `<div class="sx-kv"><span>r${esc(r.revision)}</span><b><span class="sx-mono">${esc(r.proposal_id)}</span> · journal ${esc(r.journal_seq)}</b></div>`).join("")}
    ${S.lastApply ? `<div class="sx-kv"><span>Last Apply</span><b>approval <span class="sx-mono">${esc(S.lastApply.approval_id)}</span> (owner, channel workbench)</b></div>` : ""}
    <div class="sx-kv"><span>Assistant scope</span><b data-testid="sx-insp-scope">${v.assistant_scope?.active ? `active for saved r${esc(v.assistant_scope.saved_revision)} (server-enforced)` : v.assistant_scope?.expired ? `expired: ${esc(v.assistant_scope.expired.reason)}` : "none"}</b></div>
    <p class="sub">Model instructions are guidance to the assistant; the restrictions below are enforced by the server.</p></div>` : "";
  let conv = '<p class="sub">No assistant conversation in this study yet.</p>';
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
    const props = (exp.proposals || []).map((p) => `<li><span class="sx-mono">${esc(p.proposal_id)}</span> (question ${esc(p.source_question_order)}, attempt ${esc(p.source_attempt_index)}) → ${(p.decisions || []).map((d) => `${esc(d.decision)}${d.native_proposal_id ? ` <span class="sx-mono">${esc(d.native_proposal_id)}</span>` : ""}${d.revision ? ` r${esc(d.revision)}` : ""}${d.approval_id ? ` approval <span class="sx-mono">${esc(d.approval_id)}</span>` : ""}${(d.owner_corrections || []).length ? ` (owner corrected ${esc(d.owner_corrections.join(", "))})` : ""}`).join(" → ") || "no owner decision yet"}</li>`).join("");
    conv = `<div class="sx-card"><div class="sx-caps">Assistant conversation</div>
      <div class="sx-kv"><span>Execution path</span><b>${esc(exp.export?.mode)}</b></div>
      <div class="sx-kv"><span>Tool catalog</span><b class="sx-mono">${esc(cat.catalog_id)} (${esc(cat.schema_version)})</b></div>
      <div class="sx-kv"><span>Allowed tools</span><b class="sx-mono">${esc((exp.authority?.tool_allowlist || []).join(", "))}</b></div>
      <div class="sx-kv"><span>Powers (server-enforced)</span><b>${esc((exp.authority?.powers || []).join(", "))}</b></div>
      <div class="sx-kv"><span>Instructions</span><b class="sx-mono">${esc((exp.instructions || []).map((i) => `${i.version} (${i.instruction_id})`).join(", "))}</b></div>
      ${exp.authority?.engineering_scope ? `<div class="sx-kv"><span>Scope and consent</span><b>${esc(exp.authority.engineering_scope.decision)} · ${esc(exp.authority.engineering_scope.destination)} · r${esc(exp.authority.engineering_scope.saved_revision)} · ${exp.authority.engineering_scope.valid_now ? "valid now" : "expired"}</b></div>` : ""}
      <div class="sx-kv"><span>Denied actions</span><b>${esc((exp.authority?.denied_actions || []).map((d) => d.tool).join(", ") || "none")}</b></div>
      <div class="sx-caps">Proposals and owner decisions</div><ul data-testid="sx-insp-proposals">${props || "<li>none</li>"}</ul>
      <div class="row sx-actions"><button type="button" data-sx-act="export-json" data-testid="sx-export-json">Download export (JSON)</button><button type="button" data-sx-act="export-md">Download export (Markdown)</button></div></div>${qs}`;
  }
  el.innerHTML = `<div class="top row"><h3>Agent Inspector</h3><button type="button" class="plain right" data-sx-act="inspector-close" aria-label="Close Agent Inspector">✕</button></div>
    <div class="scroll sx-insp-scroll">${studyTrace}${conv}</div>`;
}

// ------------------------------------------------------------------ events
function setQty(key, patch) {
  if (key === "material.k") S.form.material.k = { ...S.form.material.k, ...patch };
  else S.form[key] = { ...S.form[key], ...patch };
}

function wire() {
  document.body.addEventListener("click", (ev) => {
    const act = ev.target.closest("[data-sx-act]");
    if (act) {
      const a = act.dataset.sxAct;
      ({
        create: createStudy, apply: applySave, discard, preview: () => preview(), send, reconcile,
        "save-status": saveStatus,
        dismiss: () => banner(null),
        reopen: () => reopen(act.dataset.key, act.textContent.trim() === "Take over"),
        "take-over": () => reopen(S.view?.study?.study_key, true),
        adopt: () => adopt(act.dataset.apid),
        "inspector-close": () => { S.inspector.open = false; renderInspector(); },
        records: () => loadRecords(act.dataset.rid),
        "export-json": () => downloadExport("json"), "export-md": () => downloadExport("md"),
        "fresh-chat": freshConversation,
      })[a]?.();
      return;
    }
    const callBtn = ev.target.closest("[data-insp-action='select-call']");
    if (callBtn) { S.inspector.call = Number(callBtn.dataset.call); renderInspector(); return; }
    const sel = ev.target.closest("[data-sx-sel]");
    if (sel && !ev.target.closest("input,select,textarea")) {
      S.selected = sel.dataset.sxSel;
      render();
      document.querySelector(`[data-field="${S.selected.replace("edge:", "edges.")}"]`)?.scrollIntoView({ block: "nearest" });
    }
    const tab = ev.target.closest("[data-sx-tab]");
    if (tab) {
      S.tab = tab.dataset.sxTab;
      document.querySelectorAll("[data-sx-tab]").forEach((b) => { b.classList.toggle("sel", b === tab); b.setAttribute("aria-selected", String(b === tab)); });
      renderDefine();
      renderAssistant();
    }
  });
  document.body.addEventListener("input", (ev) => {
    const t = ev.target;
    if (locked() && t.closest("#sx-define")) return; // interlock: no edit reaches the draft
    if (t.dataset.sxIn) { setQty(t.dataset.sxIn, { value: parseNumber(t.value) }); markEdited(); }
    else if (t.dataset.sxMatname !== undefined) { S.form.material.name = t.value; markEdited(); }
    else if (t.dataset.sxTemp) {
      const e = S.form.edges.find((x) => x.edge === t.dataset.sxTemp);
      e.temperature = { ...(e.temperature || { unit: "K" }), value: parseNumber(t.value) };
      markEdited();
    }
  });
  document.body.addEventListener("change", (ev) => {
    const t = ev.target;
    if (locked() && t.closest("#sx-define")) return;
    if (t.dataset.sxUnit) { setQty(t.dataset.sxUnit, { unit: t.value }); markEdited(); }
    else if (t.dataset.sxKind) {
      const e = S.form.edges.find((x) => x.edge === t.dataset.sxKind);
      e.kind = t.value;
      if (e.kind === "fixed_temperature" && !e.temperature) e.temperature = { value: null, unit: "K" };
      if (e.kind !== "fixed_temperature") delete e.temperature;
      markEdited();
      renderDefine();
    } else if (t.dataset.sxTunit) {
      const e = S.form.edges.find((x) => x.edge === t.dataset.sxTunit);
      e.temperature = { ...(e.temperature || {}), unit: t.value };
      markEdited();
    }
  });
  document.body.addEventListener("keydown", (ev) => {
    if (ev.target.id === "sx-ask" && ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) send();
  });
  $("sx-studies").addEventListener("click", openStudies);
  $("sx-close").addEventListener("click", closeStudy);
  $("sx-dialog-close").addEventListener("click", () => $("sx-dialog").close());
  $("sx-inspector-btn").addEventListener("click", () => { S.inspector.open = !S.inspector.open; renderInspector(); if (S.inspector.open) loadInspector(); });
}

async function init() {
  wire();
  const st = await fetch("/api/live/status", { cache: "no-store" }).then((r) => r.json()).catch(() => null);
  S.status = st;
  S.token = st?.csrf_token || "";
  render();
  const key = new URLSearchParams(window.location.search).get("study");
  if (key) await reopen(key);
  else await openStudies();
}

document.addEventListener("DOMContentLoaded", init);
