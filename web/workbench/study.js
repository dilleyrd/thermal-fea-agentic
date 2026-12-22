/**
 * The ThermalFEA Workbench for local studies (3A.2): one study across Define, Inspect,
 * Review, Solve and Evaluate. All decisions, conversions and measurements happen on the
 * server; this module renders server views, sends entered values and guards late replies.
 * A stage only changes the view: it never approves, starts work, discards or switches study.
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
  createReplyGuard,
  definitionForServer,
  edgeConditionText,
  edgeTemperatureStyles,
  edgesBBox,
  fitTransform,
  formFromDefinition,
  formatQty,
  isLeaseConflict,
  issuesByField,
  originLabel,
  parseNumber,
  shortCondition,
  truncate,
  createApplyTracker,
  autoPreviewDecision,
  cleanBlank,
  draftStatus,
  hasUnsaved,
  keepNewerReading,
  plateSummary,
  proposalDifferences,
  revisionStatus,
  solutionStatus,
  stageInfo,
  unconfirmedCurrent,
  withSolutionFacts,
} from "./study_model.js";
import {
  btn, compareTable, esc, evaluateHtml, icon, inspectHtml, kv, mono, reviewHtml, runsTable, solveHtml, stageNav, studiesHtml,
  timelineHtml, whenText,
} from "./study_views.js";

const $ = (id) => document.getElementById(id);
const mm = (m) => (m == null ? "—" : `${+(m * 1000).toPrecision(6)} mm`);

const S = {
  token: "", status: null, view: null, lease: null,
  form: blankDefinition(), dirty: false, stale: false, selected: null,
  stage: "define", tab: "define", collapsed: {}, handoff: null, copied: "", refreshed: "",
  evaluate: { results: null, busy: false, error: null, picks: { baseline: "", comparison: "" } },
  captured: [], autoPending: false, previewBusy: false, applying: false, notice: null, op: null,
  chat: { handle: null, conv: null, items: [], busy: false, n: 0, revision: null, expired: null },
  inspector: { open: false, export: null, rid: null, records: {}, call: null },
};
const drafts = createDraftTracker();
const reads = createReplyGuard(); // stored-result reads: only the newest selection is shown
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
const unsaved = () => !S.leaseLost && hasUnsaved({ view: S.view, dirty: S.dirty, busy: S.previewBusy });

/** An owner question in the page; resolves to the chosen action's id (null: dismissed). */
function ask({ title, html, actions }) {
  return new Promise((resolve) => {
    const dlg = $("sx-confirm");
    $("sx-confirm-title").textContent = title;
    $("sx-confirm-body").innerHTML = html;
    $("sx-confirm-actions").innerHTML = actions.map(([id, text, cls]) => `<button type="button" class="${cls || ""}" data-choice="${id}" data-testid="sx-choice-${id}">${esc(text)}</button>`).join("");
    const done = (v) => { dlg.removeEventListener("click", onClick); dlg.removeEventListener("close", onClose); if (dlg.open) dlg.close(); resolve(v); };
    const onClick = (ev) => { const b = ev.target.closest("[data-choice]"); if (b) done(b.dataset.choice); };
    const onClose = () => done(null);
    dlg.addEventListener("click", onClick);
    dlg.addEventListener("close", onClose);
    dlg.showModal();
  });
}

/**
 * Before leaving this study (close, switch, new study): an unresolved save must be settled,
 * and unsaved work is given up only by the owner's explicit choice.
 */
async function mayLeave(next) {
  if (!S.view || S.leaseLost) return true;
  if (applies.uncertain || S.applying || S.view.study.needs_reconcile) {
    await ask({ title: "Resolve the save first", html: "<p>The outcome of the last save is not settled. Check it before leaving this study, so nothing is lost or saved twice.</p>", actions: [["stay", "Return to study", "p"]] });
    return false;
  }
  if (!unsaved()) return true;
  return (await ask({ title: "Unsaved work", html: `<p><b>${esc(S.view.study.title)}</b> has a draft that is not saved. ${esc(next)} gives it up. Saved r${esc(S.view.study.saved_revision)} is not affected.</p>`, actions: [["stay", "Keep working", "p"], ["leave", "Give up the draft"]] })) === "leave";
}

function setStage(id) {
  S.stage = id;
  if (S.notice && ["info", "ok"].includes(S.notice.kind)) S.notice = null; // it described the previous step
  S.copied = "";
  render();
  $("sx-right-scroll").scrollTop = 0;
  if (id === "evaluate") loadResults(); // stored results are re-verified on every visit
}

// ------------------------------------------------------------------ this tab's own lease
const TAB_KEY = "thermalfea-study-tab";
/**
 * A reload (or a visit to another page in this tab) keeps this tab's own study: the lease,
 * draft and conversation are handed over once, only while the page is hidden, and consumed
 * on return. They are never kept for another tab or a later session.
 */
function stashTab() {
  if (!S.view || S.leaseLost) return;
  const chat = S.chat.conv ? { ...S.chat, busy: false } : null;
  try {
    sessionStorage.setItem(TAB_KEY, JSON.stringify({ key: S.view.study.study_key, ...auth(), seq: drafts.seq, form: S.dirty ? S.form : null, chat, stage: S.stage, tab: S.tab, pending: applies.pending }));
  } catch { /* storage unavailable: the study is reopened normally */ }
}
function takeStash() {
  try {
    const raw = sessionStorage.getItem(TAB_KEY);
    sessionStorage.removeItem(TAB_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch { return null; }
}

// ------------------------------------------------------------------ server views
function applyView(data, { keepForm = false } = {}) {
  if (data.lease) { S.lease = data.lease; S.leaseLost = false; }
  if (S.view?.study?.study_key !== data.study?.study_key) { S.selected = null; S.evaluate.results = null; S.evaluate.picks = { baseline: "", comparison: "" }; S.lastApply = null; S.lastIssues = []; }
  S.view = keepNewerReading(S.view, data);
  const reread = !!S.evaluate.results && S.stage === "evaluate"; // shown numbers follow the study
  S.evaluate.results = null;
  S.handoff = null;
  if (S.selected?.startsWith("edge:") && !shownModel()) S.selected = null; // no geometry: no stale selection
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
  if (reread) loadResults();
  else render();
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
    banner(`<span data-testid="sx-lease-lost">Editing moved to another tab. This tab can no longer save, and its assistant session has ended.</span>`, "warn");
    render();
    return;
  }
  const d = res.data || {};
  let extra = "";
  if (d.error_code === "save_failed") {
    extra = ` The study is still at saved r${esc(d.persisted_revision)}.`;
    if (d.view) applyView(d.view, { keepForm: true });
  }
  if (["reconcile_required", "save_uncertain"].includes(d.error_code) && S.view) {
    S.view.study.needs_reconcile = d.reconcile || true; // the recovery panel offers Reconcile
    render();
  }
  banner(`<b>${esc(what)}:</b> ${esc(d.error || "request failed")}${extra}`, "error");
}

// ------------------------------------------------------------------ study lifecycle
async function openStudies() {
  const res = await api("/api/study/list", S.view ? auth() : {});
  if (!res.ok) return handleError(res, "Studies");
  $("sx-dialog-title").textContent = "Studies";
  $("sx-dialog-body").innerHTML = studiesHtml({ studies: res.data.studies || [], sources: res.data.read_only_sources, folder: res.data.folder_label, currentKey: S.view?.study?.study_key, unsaved: unsaved() });
  if (!$("sx-dialog").open) $("sx-dialog").showModal();
}

/** Open a new context, then release the study this tab leaves (it never blocks itself). */
async function enter(res, message, previous) {
  leaveContext();
  if ($("sx-dialog").open) $("sx-dialog").close();
  await captureEvidence("the study was left");
  resetChat();
  applyView(res.data);
  S.stage = "define"; S.tab = "define";
  if (previous?.study_handle && previous.study_handle !== res.data.study.handle) await api("/api/study/close", previous);
  banner(message);
  render();
}

/** The switch did not happen: a draft whose check was interrupted is checked again. */
function stayed() {
  if (S.view && S.dirty && !S.leaseLost) markEdited();
}

async function createStudy() {
  const title = $("sx-new-title")?.value || "Plate exercise";
  if (!(await mayLeave("Creating a new study"))) return;
  const previous = S.view ? auth() : null;
  newContext();
  const t = drafts.ticket("study");
  const res = await api("/api/study/create", { title });
  if (!drafts.latest(t)) return; // a newer study action superseded this reply
  if (!res.ok) { stayed(); return handleError(res, "New study"); }
  await enter(res, `Created <b>${esc(res.data.study.title)}</b>. Enter the plate, or ask the assistant.`, previous);
}

/** Open by selection. ``how`` is the listed access; the server decides again. */
async function openStudy(key, how) {
  if (how === "return" && S.view?.study?.study_key === key) { $("sx-dialog").close(); render(); return true; }
  if (!(await mayLeave("Opening another study"))) return false;
  const previous = S.view && S.view.study.study_key !== key ? auth() : null;
  newContext();
  let t = drafts.ticket("study");
  let res = await api("/api/study/reopen", { study_key: key });
  if (!drafts.latest(t)) return false;
  while (res.status === 409 && res.data.error_code === "study_open_elsewhere") {
    const d = res.data;
    const go = await ask({
      title: "Transfer editing to this tab?",
      html: `<p><b>${esc(d.title)}</b> (saved r${esc(d.saved_revision)}) is being edited in another tab.</p><ul><li>That tab can no longer save.</li><li>Its assistant session ends.</li><li>Unsaved changes there do not transfer${d.unsaved_review ? ". <b>It has an unsaved plate now.</b>" : "."}</li></ul>`,
      actions: [["cancel", "Cancel", "p"], ["transfer", "Transfer editing"]],
    });
    if (go !== "transfer") { stayed(); if (!S.view) openStudies(); return false; }
    t = drafts.ticket("study");
    res = await api("/api/study/reopen", { study_key: key, take_over: true, transfer_token: d.transfer_token });
    if (!drafts.latest(t)) return false;
  }
  if (!res.ok) { stayed(); handleError(res, "Open study"); if (res.data?.error_code === "study_locked") openStudies(); return false; }
  const chk = res.data.saved?.check;
  const rev = res.data.study.saved_revision;
  await enter(res, chk && chk.ok === false
    ? `<b>Opened r${esc(rev)}, but its saved edges did not resolve:</b> ${esc((chk.issues || []).map((i) => i.message).join(" "))}`
    : `Opened <b>${esc(res.data.study.title)}</b> at saved r${esc(rev)}. No analysis was started.`, previous);
  if (chk && chk.ok === false && S.notice) { S.notice.kind = "error"; renderBanner(); }
  return true;
}

async function closeStudy({ forSolve = false } = {}) {
  if (!S.view) return;
  if (!(await mayLeave("Closing the study"))) return;
  const definition = S.view.saved?.definition;
  newContext();
  const t = drafts.ticket("study");
  const res = await api("/api/study/close", auth());
  if (!drafts.latest(t)) return;
  if (!res.ok) { stayed(); return handleError(res, "Close study"); }
  leaveContext();
  await captureEvidence("the study was closed");
  S.view = null;
  S.lease = null;
  S.form = blankDefinition();
  S.selected = null;
  S.evaluate.results = null;
  resetChat();
  const x = res.data.external_solve;
  S.handoff = x?.revision ? { key: res.data.study_key, title: res.data.title, external_solve: x, definition } : null;
  S.refreshed = "";
  S.stage = forSolve ? "solve" : S.stage;
  render();
  banner(`<b>${esc(res.data.title)} is closed.</b> Other ThermalFEA processes may write to it now.`);
  if (!forSolve) openStudies();
}

/** After an external solve: is the study free, and does it have a new recorded run? */
async function refreshHandoff() {
  const res = await api("/api/study/list", {});
  const s = (res.data?.studies || []).find((x) => x.study_key === S.handoff?.key);
  S.refreshed = !s ? "The study was not found in this folder."
    : s.access === "other_process" ? "The command is still using this study. Refresh again when it has finished."
      : s.solution === "check_on_open" ? "A completed job is recorded. Open the study to verify its results." : "No completed job for this revision yet.";
  render();
}

async function openAfterSolve() {
  if (await openStudy(S.handoff.key, "open")) setStage(S.view.study.model_state === "solved" ? "evaluate" : "solve");
}

async function copyCommand() {
  const text = (S.view?.external_solve || S.handoff?.external_solve)?.command || "";
  try {
    await navigator.clipboard.writeText(text);
    S.copied = "Copied. Nothing has run.";
  } catch {
    const r = document.createRange();
    r.selectNodeContents(document.querySelector('[data-testid="sx-command"]'));
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(r);
    S.copied = "The browser refused the clipboard. The command is selected: press Ctrl+C.";
  }
  document.querySelector('[data-testid="sx-copied"]').textContent = S.copied; // keeps the selection
}

// ------------------------------------------------------------------ stored results
async function loadResults(picks = null) {
  const E = S.evaluate;
  if (!S.view) return;
  if (picks) E.picks = picks;
  const readKey = () => `${ctxKey()}|r${S.view?.study?.saved_revision}`; // a reading belongs to one revision
  const t = reads.next(readKey());
  E.busy = true;
  E.error = null;
  if (E.results) E.results = { ...E.results, rows: [], attribution: null }; // never show unverified numbers
  render();
  const explicit = E.picks.baseline || E.picks.comparison;
  const res = await api("/api/study/results", { study_handle: S.view.study.handle, ...(explicit ? { baseline: E.picks.baseline || null, comparison: E.picks.comparison || null } : {}) });
  if (!reads.newest(t)) return; // a newer reading was requested; it will settle the panel
  const again = () => { E.busy = false; E.results = null; if (S.view && S.stage === "evaluate") loadResults(); else render(); };
  if (!reads.current(t, readKey())) return again(); // the study, lease or revision changed meanwhile
  const put = res.ok ? withSolutionFacts(S.view, res.data.facts) : null;
  if (put?.problem === "older") return again();
  E.busy = false;
  if (put && !put.problem) {
    S.view = put.view; // R1: header, stages, History and Solve take the same verdict as the comparison
    E.results = res.data;
    if (!explicit) E.picks = { baseline: res.data.baseline?.run_id || "", comparison: res.data.comparison?.run_id || "" };
  } else { // no verdict was obtained: that is neither "solved" nor "failed verification"
    S.view = { ...S.view, unconfirmed: true };
    E.results = null;
    E.error = put ? "The saved revision on the server differs from the one shown here. Settle the pending save, then read again."
      : res.status === 0 ? "The server did not answer." : res.data.error || "The request failed.";
  }
  render();
}

// ------------------------------------------------------------------ preview / review
function markEdited() {
  drafts.edit(); // 3A.1 R1: any in-flight review is now for an older draft
  S.dirty = true;
  if (S.view?.preview) S.stale = true; // the shown review no longer matches the draft
  renderTask(); // never re-render the form while the owner types
  clearTimeout(previewTimer);
  previewTimer = setTimeout(() => preview(), 650);
}

async function preview(source, { show = false } = {}) {
  if (!S.view) return;
  clearTimeout(previewTimer);
  // the draft stays dirty; the review is rebuilt once the pending operation settles
  if (locked() || S.applying) return;
  if (show && !S.dirty && S.view.preview) return setStage("review");
  const ticket = drafts.ticket(ctxKey());
  S.previewBusy = true;
  renderTask();
  const src = source || (S.view.draft?.assistant ? "assistant" : "direct");
  const res = await api("/api/study/preview", { ...auth(), definition: definitionForServer(S.form), source: src, draft_seq: ticket.seq, assistant_proposal_id: S.view.draft?.assistant?.proposal_id ?? null });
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
  if (show && S.view.preview) setStage("review");
  else render();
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
  renderTask();
  const res = await api("/api/study/apply", p.body);
  S.applying = false;
  settleApply(res, p);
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
    banner("<b>No response from the server.</b> The save outcome is unknown.", "warn");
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
  captureEvidence(`r${res.data.revision} was saved`); // the session record, before it can be replaced
  expireChat(`r${res.data.revision} was saved`);
  applyView(res.data, { keepForm: editedDuringSave });
  banner(`<b data-testid="sx-saved-banner">Saved r${esc(res.data.revision)}.</b> No analysis was started.${editedDuringSave ? " Edits you made during the save are kept as an unsaved draft." : ""}`, "ok");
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
  beginOp("discard", "Discarding the draft", t);
  const res = await api("/api/study/discard", { ...auth(), proposal_id: pv?.proposal_id, draft_seq: t.seq });
  const mine = drafts.accept(t, ctxKey());
  endOp(t);
  if (!mine) { render(); return; } // a newer action or another study owns the screen now
  if (!res.ok) {
    if (["stale_discard", "stale_draft"].includes(res.data?.error_code)) {
      banner("That plate was already replaced. The current one was kept.", "info");
      return refreshState();
    }
    render();
    return handleError(res, "Discard");
  }
  applyView(res.data);
  S.lastIssues = [];
  banner(`Draft discarded. ${res.data.study.saved_revision ? `Showing saved r${esc(res.data.study.saved_revision)}.` : "The study is blank again."}`);
}

async function reconcile() {
  const t = drafts.ticket(ctxKey());
  const res = await api("/api/study/reconcile", auth());
  if (!drafts.latest(t)) return;
  if (!res.ok) return handleError(res, "Reconcile");
  applyView(res.data);
  banner(`The study on disk is at saved r${esc(res.data.study.saved_revision)}.`, "ok");
}

// ------------------------------------------------------------------ assistant
function resetChat() {
  S.chat = { handle: null, conv: null, items: [], busy: false, n: 0, revision: null, expired: null, scope: null };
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
  await captureEvidence("a fresh conversation was started");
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
  // 3A.2 §4: the automatic preview's place in the edit order is reserved NOW, so any later
  // owner action outranks it here and on the server, whenever the reply arrives
  const reserved = cleanBlank({ view: S.view, dirty: S.dirty, busy: S.previewBusy }) ? drafts.ticket(ctxKey()) : null;
  chat.busy = true;
  chat.items.push({ role: "user", text: q });
  S.askText = "";
  render();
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
    const item = {
      role: "assistant", rid, text: res.data.text || "", status: res.data.status,
      original: res.data.original_response?.original?.text ?? null,
      proposals: res.data.proposals || [], attempts: (res.data.activity || []).filter((a) => a.kind === "tool"),
    };
    chat.items.push(item);
    const d = autoPreviewDecision({ ticket: reserved, fresh: !!reserved && drafts.accept(reserved, ctxKey()), status: item.status, proposals: item.proposals });
    item.note = d.reason;
    if (d.auto) await autoPreview(reserved, item);
  }
  S.inspector.export = null;
  render();
  if (S.inspector.open) loadInspector();
}

/**
 * The application's own preview of one fresh proposal (never an owner decision). Editing
 * stays possible meanwhile: a change makes the reply stale, and the owner's draft wins.
 */
async function autoPreview(ticket, item) {
  const apid = item.proposals[0].proposal_id;
  S.autoPending = true;
  renderTask();
  const res = await api("/api/study/adopt", { ...auth(), conversation_id: S.chat.conv, proposal_id: apid, draft_seq: ticket.seq, auto: true });
  S.autoPending = false;
  if (!drafts.accept(ticket, ctxKey())) {
    item.note = "You changed the draft while the plate was being prepared. Your draft was kept.";
    return;
  }
  if (!res.ok) { item.note = res.data.error; return; }
  applyView(res.data);
  if (S.view.preview) setStage("review");
}

/** The owner keeps their own work; recorded as their decision, nothing else changes. */
async function keepDraft(apid) {
  for (const m of S.chat.items) if ((m.proposals || []).some((p) => p.proposal_id === apid)) m.kept = true;
  renderAssistant();
  await api("/api/study/keep-draft", { ...auth(), conversation_id: S.chat.conv, proposal_id: apid });
}

/** An explicit owner choice; it names the review it replaces, so a newer one is never lost. */
async function adopt(apid) {
  if (locked()) return;
  const expected = S.view?.preview?.proposal_id ?? null;
  newContext();
  const t = drafts.ticket(ctxKey());
  beginOp("adopt", "Preparing the proposed plate", t);
  const res = await api("/api/study/adopt", { ...auth(), conversation_id: S.chat.conv, proposal_id: apid, draft_seq: t.seq, expected_review: expected });
  const mine = drafts.accept(t, ctxKey());
  endOp(t);
  if (!mine) { render(); return; }
  if (!res.ok) {
    render();
    if (res.data?.error_code === "stale_draft") return banner("A newer edit was already sent, so your draft was kept.", "info");
    if (res.data?.error_code === "review_changed") { banner(esc(res.data.error), "info"); return refreshState(); }
    return handleError(res, "Preview proposal");
  }
  applyView(res.data);
  if (S.view.preview) setStage("review");
}

// ------------------------------------------------------------------ rendering
/** Re-render while keeping keyboard focus and caret in the same form control. */
function withFocus(fn) {
  const a = document.activeElement;
  const sel = a && a.dataset ? Object.entries(a.dataset).find(([k, v]) => k.startsWith("sx") && v) || (a.id ? ["id", a.id] : null) : null;
  const caret = a && typeof a.selectionStart === "number" ? [a.selectionStart, a.selectionEnd] : null;
  fn();
  if (!sel) return;
  const attr = sel[0].replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);
  const pane = a.closest("section, aside, nav, dialog")?.id;
  const q = sel[0] === "id" ? `#${CSS.escape(sel[1])}` : `[data-${attr}="${CSS.escape(sel[1])}"]`;
  const again = (pane && document.querySelector(`#${pane} ${q}`)) || document.querySelector(q);
  if (again && again !== document.activeElement) {
    again.focus({ preventScroll: true });
    if (caret && typeof again.setSelectionRange === "function") again.setSelectionRange(...caret);
  }
}

function render() {
  withFocus(renderAllPanes);
}

function renderAllPanes() {
  renderBanner();
  renderDefine();
  renderAssistant();
  renderTask();
  if (S.inspector.open) renderInspector();
}

/** Everything except the form and the composer, so typing is never interrupted. */
function renderTask() {
  renderHeader();
  renderStages();
  renderTree();
  renderProps();
  renderViewport();
  renderPanels();
  renderRecovery();
  renderStrip();
  renderActions();
}

const facts = () => ({ view: S.view, dirty: S.dirty, busy: S.previewBusy, uncertain: applies.uncertain, handoff: S.handoff });

function renderHeader() {
  const v = S.view;
  const title = v ? v.study.title : S.handoff ? S.handoff.title : "No study open";
  $("sx-title").textContent = title;
  $("sx-title").title = title;
  const chip = (id, x) => { const el = $(id); el.hidden = !x?.text; el.className = `sx-chip ${x?.tone || ""}`; el.textContent = x?.text || ""; };
  chip("sx-access", v ? S.leaseLost ? { text: "Read-only here", tone: "bad" } : { text: "Editing here", tone: "ok" } : S.handoff ? { text: "Closed", tone: "none" } : null);
  chip("sx-rev", v || S.handoff ? { text: `Saved r${v ? v.study.saved_revision : S.handoff.external_solve.revision}`, tone: "none" } : null);
  chip("sx-draft", v ? draftStatus(facts()) : null);
  chip("sx-state", v ? solutionStatus(v) : null);
  $("sx-close").hidden = !v || S.leaseLost;
  const path = S.status?.config?.execution_path;
  $("sx-mode").textContent = path?.key === "offline_fixture" ? "Offline" : path?.label || "Assistant unavailable";
  $("sx-mode").title = path?.key === "offline_fixture" ? "The assistant is a local scripted fixture. Nothing leaves this computer." : "The assistant uses a remote provider after your consent.";
}

function renderStages() {
  $("sx-stages").innerHTML = stageNav(stageInfo(facts()), S.stage);
}

function renderPanels() {
  const show = (id, on, html) => { $(id).hidden = !on; if (on && html !== undefined) $(id).innerHTML = html; };
  $("sx-tabs").hidden = S.stage !== "define";
  $("sx-tabs").querySelectorAll("[data-sx-tab]").forEach((b) => { const on = b.dataset.sxTab === S.tab; b.classList.toggle("sel", on); b.setAttribute("aria-selected", String(on)); });
  show("sx-define", S.stage === "define" && S.tab === "define");
  show("sx-assistant", S.stage === "define" && S.tab === "assistant");
  const v = S.view;
  const none = '<div class="sx-card"><h3>No study open</h3><p>Open or create a study from Studies.</p></div>';
  const actual = (() => { // an identified, verified run of exactly what is drawn
    const r = v && !v.preview && !S.dirty && !v.unconfirmed ? (v.runs || []).find((x) => x.solves_current && x.mesh) : null;
    return r ? { run_id: r.run_id, revision: r.revision, ...r.mesh } : null;
  })();
  keepOpen("sx-inspect", () => show("sx-inspect", S.stage === "inspect", v ? inspectHtml({ model: shownModel(), view: v, selected: S.selected, mesh: actual }) : none));
  keepOpen("sx-review", () => show("sx-review", S.stage === "review", v ? reviewHtml({ view: v, updating: S.dirty || S.stale || S.previewBusy, blockers: currentBlockers(), issues: S.lastIssues || [], lastApply: S.lastApply }) : none));
  keepOpen("sx-solve", () => show("sx-solve", S.stage === "solve", solveHtml({ view: v, handoff: S.handoff, unsaved: unsaved() || applies.uncertain, copied: S.copied, refreshed: S.refreshed })));
  const E = S.evaluate;
  keepOpen("sx-evaluate", () => show("sx-evaluate", S.stage === "evaluate", v ? evaluateHtml(E) : none));
  $("sx-lower").hidden = S.stage !== "evaluate" || !v;
  $("sx-center").classList.toggle("evaluate", S.stage === "evaluate" && !!v);
  if (!$("sx-lower").hidden) $("sx-lower").innerHTML = compareTable({ ...E, selected: S.selected });
}

/** Keep the owner's opened details open across a re-render of one panel. */
function keepOpen(id, fn) {
  const open = [...$(id).querySelectorAll("details")].map((d) => d.open);
  fn();
  [...$(id).querySelectorAll("details")].forEach((d, i) => { if (open[i]) d.open = true; });
}

/**
 * 3A.1 correction (C3) and 3A.2: recovery belongs to the pending operation. It stays on
 * every stage until settled, whatever happens to the notice above.
 */
function renderRecovery() {
  const el = $("sx-recovery");
  let html = "";
  if (applies.uncertain) html = `<b>The outcome of your save is unknown.</b> Editing is paused. Checking re-sends the same save; it is never saved twice. ${btn("save-status", "Check save status", { cls: "p", id: "sx-save-status", attrs: S.applying ? "disabled" : "" })}`;
  else if (S.view?.study?.needs_reconcile) html = `<b>The last save could not be confirmed on disk.</b> ${btn("reconcile", "Reconcile", { cls: "p", id: "sx-reconcile" })}`;
  else if (S.leaseLost) html = `<b>Editing moved to another tab.</b> This view is read-only and unsaved changes here cannot be saved. ${btn("retake", "Transfer editing back…", { id: "sx-retake" })}`;
  else if (S.op) html = `${esc(S.op.label)}. Editing is paused until the server answers.`;
  el.hidden = !html;
  el.className = "sx-op";
  el.innerHTML = html ? `<span role="status" data-testid="${S.op ? "sx-op-pending" : "sx-recovery-text"}">${html}</span>` : "";
}

/** The one application-owned status while preparing a plate; the decision itself is in Review. */
function renderStrip() {
  const el = $("sx-status-strip");
  const v = S.view;
  let html = "";
  if (v && !S.leaseLost && !applies.uncertain && ["define", "inspect"].includes(S.stage)) {
    if (S.autoPending) html = "Checking the proposed plate…";
    else if (S.dirty || S.previewBusy) html = "Checking your edits…";
    else if (v.preview?.unchanged) html = `The draft matches saved r${esc(v.study.saved_revision)}.`;
    else if (v.preview) html = `<b>${v.preview.blocking ? "Plate needs attention" : "Plate ready for review"}</b> · Unsaved · Based on r${esc(v.preview.base_revision)} ${btn("stage-review", "Open review", { cls: "link", id: "sx-open-review" })}`;
    else if ((S.lastIssues || []).some((i) => i.severity === "error")) html = `${S.lastIssues.filter((i) => i.severity === "error").length} value(s) need attention before a plate can be built.`;
    else if (S.lastIssues?.length) html = esc(S.lastIssues[0].message);
  }
  el.hidden = !html;
  el.innerHTML = html;
}

/** The current stage's actions stay in view below the one scrolling panel. */
function renderActions() {
  const v = S.view;
  const off = (x) => (x ? "disabled" : "");
  let html = "";
  if (!v && !(S.stage === "solve" && S.handoff)) html = btn("studies", "Open Studies", { cls: "p" });
  else if (S.stage === "define" && S.tab === "define") html = btn("preview", "Preview and review", { cls: "p", id: "sx-preview", attrs: off(locked() || S.leaseLost) });
  else if (S.stage === "define") { renderComposer(); return; }
  else if (S.stage === "inspect") html = v.preview ? btn("stage-review", "Go to review", { cls: "p" }) : btn("stage-define", "Edit in Define");
  else if (S.stage === "review" && v.preview) {
    html = `${btn("discard", "Discard", { id: "sx-discard", attrs: off(locked() || S.applying || S.leaseLost) })}${btn("stage-edit", "Edit", { id: "sx-edit" })}${btn("apply", S.applying ? "Saving…" : "Accept and save", { cls: "p", id: "sx-apply", attrs: off(currentBlockers().length || S.leaseLost) })}`;
  } else if (S.stage === "review") html = `${btn("stage-edit", "Go to Define")}${v.study.saved_revision && !unsaved() ? btn("stage-solve", "Go to Solve", { cls: "p" }) : ""}`;
  else if (S.stage === "solve" && v) html = unconfirmedCurrent(v) ? btn("stage-evaluate", "Go to Evaluate", { cls: "p" }) : v.external_solve?.eligible ? btn("close-solve", "Close for external solve", { cls: "p", id: "sx-close-solve", attrs: off(unsaved() || applies.uncertain || S.leaseLost) }) : v.study.model_state === "solved" ? btn("stage-evaluate", "Go to Evaluate", { cls: "p" }) : btn("stage-define", "Go to Define");
  else if (S.stage === "solve") html = `${btn("refresh-handoff", "Refresh", { id: "sx-refresh" })}${btn("open-after", `Open ${esc(S.handoff.title)}`, { cls: "p sx-elide", id: "sx-open-after" })}`;
  else if (S.stage === "evaluate") html = btn("stage-define", "Prepare a new revision");
  $("sx-actions").dataset.kind = "buttons";
  $("sx-actions").innerHTML = html;
}

/** The composer is created once per context and never re-rendered while the owner types. */
function renderComposer() {
  const el = $("sx-actions");
  if (el.dataset.kind !== "composer") {
    el.dataset.kind = "composer";
    el.innerHTML = `<textarea id="sx-ask" rows="3" aria-label="Request to the assistant" placeholder="Describe the plate: size, depth, conductivity, edge conditions and mesh target." data-testid="sx-ask"></textarea>${btn("send", "Send", { cls: "p", id: "sx-send" })}`;
    $("sx-ask").value = S.askText || "";
  }
  const stop = S.chat.busy || !S.view || !!S.chat.expired || S.leaseLost;
  if ($("sx-ask").value !== (S.askText || "")) $("sx-ask").value = S.askText || "";
  el.querySelector('[data-testid="sx-send"]').disabled = stop;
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
  if (!v) { el.innerHTML = '<p class="sub sx-pad">Open a study to see its model.</p>'; return; }
  const m = shownModel();
  const def = m?.def;
  const item = (id, ico, label, sub, tid = "") => `<button type="button" class="sx-node${S.selected === id ? " sel" : ""}" data-sx-sel="${esc(id)}" title="${esc(label)}${sub ? ` · ${esc(sub)}` : ""}" ${tid ? `data-testid="${tid}"` : ""}>${icon(ico)}<span class="sx-node-label">${esc(label)}</span>${sub ? `<small>${esc(sub)}</small>` : ""}</button>`;
  const group = (id, label, html) => { const shut = !!S.collapsed[id]; return `<div class="sx-group"><button type="button" data-sx-group="${id}" aria-expanded="${!shut}" data-testid="sx-group-${id}">${icon(shut ? "right" : "down")}${esc(label)}</button>${shut ? "" : html}</div>`; };
  const edges = def ? EDGES.map((e) => { const ed = (def.edges || []).find((x) => x.edge === e); return item(`edge:${e}`, ed?.kind === "adiabatic" ? "ins" : "therm", `${EDGE_LABEL[e]} edge`, edgeConditionText(ed), `sx-node-edge-${e}`); }).join("") : "";
  const what = m?.kind === "proposed" ? S.stale || S.dirty ? "Previous plate, out of date" : "Unsaved plate" : m ? `Saved r${v.study.saved_revision}` : "Nothing built yet";
  const history = [...v.revisions].reverse().map((r) => item(`rev:${r.revision}`, r.revision === v.study.saved_revision ? "eye" : "hist", `r${r.revision}`, revisionStatus(v, r), `sx-node-rev-${r.revision}`)).join("");
  el.innerHTML = `<p class="sx-tree-what" data-testid="sx-tree-what">${esc(what)}</p>${m ? group("model", "Geometry and material", item("part", "box", "Plate", `${formatQty(def.width)} × ${formatQty(def.height)}`) + item("material", "layers", def.material?.name || "Material", `k ${formatQty(def.material?.k)}`, "sx-node-material")) + group("bc", "Boundary conditions", edges) + group("mesh", "Mesh settings", item("mesh", "mesh", "Target size", formatQty(def.mesh_size))) : ""}${history ? group("history", "History", history) : ""}`;
}

function renderProps() {
  const el = $("sx-props");
  const m = shownModel();
  const v = S.view;
  if (!v) { el.innerHTML = ""; return; }
  const sel = S.selected || "";
  const from = (f) => (m?.origins ? kv("Value", esc(originLabel(m.origins[f]))) : "");
  let html = "";
  if (sel.startsWith("edge:") && m) {
    const e = (m.edges || []).find((x) => `edge:${x.edge}` === sel);
    if (e) {
      const x = e.extent_m || {};
      const span = (a) => (a?.[0] === a?.[1] ? mm(a?.[0]) : `${mm(a?.[0])} to ${mm(a?.[1])}`);
      html = `<h4>${esc(EDGE_LABEL[e.edge])} edge</h4>${kv("Condition", esc(edgeConditionText((m.def.edges || []).find((d) => d.edge === e.edge))))}${kv("Length", mm(e.length_m))}${kv("Heat-flow area", e.physical_area_m2 != null ? `${+e.physical_area_m2.toPrecision(6)} m²` : "—")}${kv("x", span(x.x_m))}${kv("y", span(x.y_m))}${e.ok ? "" : kv("Check", '<span class="sx-bad">problem</span>')}${from(`edges.${e.edge}`)}`;
    }
  } else if (sel === "material" && m) {
    html = `<h4>${esc(m.def.material?.name)}</h4>${kv("Conductivity", esc(formatQty(m.def.material?.k)))}${kv("Type", "constant, isotropic")}${kv("Assigned to", "whole plate")}${from("material.k")}`;
  } else if (sel === "part" && m) {
    html = `<h4>Plate</h4>${kv("Width", esc(formatQty(m.def.width)))}${kv("Height", esc(formatQty(m.def.height)))}${kv("Depth", esc(formatQty(m.def.depth)))}${kv("Analysis", "steady planar conduction")}`;
  } else if (sel === "mesh" && m) {
    html = `<h4>Mesh settings</h4>${kv("Target size", esc(formatQty(m.def.mesh_size)))}${kv("Elements", "linear triangles")}`;
  } else if (sel.startsWith("rev:")) {
    const r = v.revisions.find((x) => `rev:${x.revision}` === sel);
    if (r) {
      const runs = (v.runs || []).filter((x) => x.revision === r.revision);
      html = `<h4>Revision r${esc(r.revision)}</h4>${kv("Status", esc(revisionStatus(v, r)))}${kv("Saved", esc(whenText(r.time)))}${kv("Journal entry", esc(r.journal_seq))}${runs.map((x) => kv("Job", mono(x.run_id))).join("")}${r.revision !== v.study.saved_revision ? `<small class="sub">The drawing still shows ${m?.kind === "proposed" ? "your unsaved plate" : `saved r${esc(v.study.saved_revision)}`}.</small>` : ""}`;
    }
  }
  el.innerHTML = html || '<p class="sub">Select an item in the Explorer or an edge in the drawing.</p>';
}

function renderViewport() {
  const svg = $("sx-svg");
  const m = shownModel();
  const v = S.view;
  const label = $("sx-view-label");
  const low = S.stage === "evaluate" && !!v; // a flatter drawing beside the comparison, still legible
  const VH = low ? 250 : 460;
  svg.setAttribute("viewBox", `0 0 760 ${VH}`);
  if (!v || !m) {
    label.textContent = v ? "Nothing built yet" : S.handoff ? "Study closed" : "No study open";
    svg.innerHTML = `<text x="380" y="${VH / 2}" text-anchor="middle" class="sx-empty">${v ? "The plate appears here once its values are complete." : S.handoff ? "Open the study again to see its plate." : "Open or create a study from Studies."}</text>`;
    return;
  }
  const outdated = m.kind === "proposed" && (S.stale || S.dirty);
  const evalNote = S.stage === "evaluate" && S.evaluate.results?.rows?.length ? ' <span class="sub" data-testid="sx-view-source">Geometry only. It is not the mesh or temperature field of a compared run.</span>' : "";
  label.innerHTML = `${m.kind === "proposed"
    ? outdated
      ? '<span class="sx-tag stale" data-testid="sx-view-outdated">Previous plate · out of date</span>'
      : `<span class="sx-tag prop" data-testid="sx-view-proposed">Unsaved plate</span> based on r${esc(v.preview.base_revision)}`
    : `<span class="sx-tag saved" data-testid="sx-view-saved">Saved r${esc(v.study.saved_revision)}</span>${S.dirty ? ' <span class="sx-tag stale" data-testid="sx-view-outdated">your edits are not shown</span>' : ""}`}${evalNote}`;
  const moved = (v.preview?.definition_changes || []).some((c) => c.field === "width" || c.field === "height");
  const savedEdges = m.kind === "proposed" && moved ? v.saved?.check?.edges : null;
  const bbox = edgesBBox([...(m.edges || []), ...(savedEdges || [])]);
  if (!bbox) { svg.innerHTML = ""; return; }
  const T = fitTransform(bbox, 760, VH, 135, low ? 68 : 135);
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
      html += `<polyline points="${poly(pts)}" class="sx-edge ${cls}${S.selected === `edge:${e.edge}` ? " sel" : ""}${e.ok ? "" : " bad"}" data-sx-sel="edge:${e.edge}" tabindex="0" role="button" aria-label="${esc(full)}" aria-pressed="${S.selected === `edge:${e.edge}`}" data-testid="sx-edge-${e.edge}" data-style="${esc(styles[e.edge] || "")}"><title>${esc(full)}</title></polyline>`;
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
  html += `<text x="380" y="${VH - 8}" text-anchor="middle" class="sx-depth-label">Depth ${esc(formatQty(m.def.depth))}, perpendicular to the drawing${savedEdges ? " · dashed outline: saved r" + esc(v.study.saved_revision) : ""}</text>`;
  svg.innerHTML = html;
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
  if (!S.view) { el.innerHTML = '<div class="sx-card"><h3>No study open</h3><p>Open or create a study from Studies.</p></div>'; return; }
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
  el.innerHTML = `<fieldset class="sx-fs"${locked() || S.leaseLost ? " disabled" : ""}><div class="sx-card">
    <p class="sub">Steady conduction in one rectangular plate, with no internal heat generation. Every value is required, with its unit.</p>
    <div class="sx-grid2">${field("Width", "width", f.width, UNITS.length, issues, org.width)}${field("Height", "height", f.height, UNITS.length, issues, org.height)}</div>
    ${field("Depth", "depth", f.depth, UNITS.length, issues, org.depth)}
    <div class="sx-field${(issues["material.name"] || []).length ? " invalid" : ""}" data-field="material.name"><label for="sx-f-matname">Material name</label>
      <input id="sx-f-matname" type="text" maxlength="64" value="${esc(f.material.name)}" data-sx-matname data-testid="sx-in-matname">
      ${org["material.name"] ? `<small class="sx-origin ${esc(org["material.name"].source)}">${esc(originLabel(org["material.name"]))}</small>` : ""}
      ${(issues["material.name"] || []).map((i) => `<small class="sx-issue">${esc(i.message)}</small>`).join("")}</div>
    ${field("Conductivity k", "material.k", f.material.k, UNITS.conductivity, issues, org["material.k"])}
    <div class="sx-caps">Edges</div>${edgeRows}
    ${general.map((i) => `<small class="sx-issue">${esc(i.message)}</small>`).join("")}
    ${field("Mesh target size", "mesh_size", f.mesh_size, UNITS.length, issues, org.mesh_size)}
    </div></fieldset>`;
}

/** What became of one proposal, from server facts; its decision lives in Review. */
function proposalCard(m, p) {
  const v = S.view;
  const pv = v?.preview;
  const id = p.proposal_id;
  const open = pv?.origin?.proposal_id === id;
  if (open) return `<div class="sx-prop-card" data-testid="sx-proposal-card"><b>${S.dirty || S.previewBusy ? "Updating" : pv.blocking ? "Plate needs attention" : "Plate ready for review"}</b> · Unsaved · Based on r${esc(pv.base_revision)} ${btn("stage-review", "Open review", { cls: "link" })}</div>`;
  const saved = (v?.timeline || []).find((t) => t.event === "review_built" && t.assistant_proposal === id && t.status === "applied");
  if (saved) return '<div class="sx-prop-card" data-testid="sx-proposal-card">You accepted and saved this plate.</div>';
  if (S.chat.expired) return '<div class="sx-prop-card" data-testid="sx-proposal-card">This proposal can no longer be previewed. It stays available as evidence.</div>';
  const mine = unsaved();
  const lines = `<ul class="sx-plain sx-summary">${plateSummary(p.definition).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>`;
  const note = m.note ? `<p data-testid="sx-proposal-note">${esc(m.note)}</p>` : "";
  if (m.kept) return `<div class="sx-prop-card" data-testid="sx-proposal-card">${note}You kept your draft. ${btn("compare-draft", "Compare again", { cls: "link", attrs: `data-apid="${esc(id)}"` })}</div>`;
  if (!mine) return `<div class="sx-prop-card" data-testid="sx-proposal-card"><b>Proposed plate</b>${note}${lines}<div class="row">${btn("adopt", "Preview this plate", { cls: "p", id: "sx-adopt", attrs: `data-apid="${esc(id)}"` })}</div></div>`;
  const diff = m.compare === id ? (() => {
    const rows = proposalDifferences(definitionForServer(S.form), p.definition);
    return rows.length ? `<table class="sx-table" data-testid="sx-proposal-diff"><thead><tr><th>Value</th><th>My draft</th><th>Proposed</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${esc(r.label)}</td><td>${esc(r.draft)}</td><td>${esc(r.proposal)}</td></tr>`).join("")}</tbody></table>
      <div class="row">${btn("keep-draft", "Keep my draft", { cls: "p", id: "sx-keep-draft", attrs: `data-apid="${esc(id)}"` })}${btn("adopt", "Replace my draft", { id: "sx-replace-draft", attrs: `data-apid="${esc(id)}"` })}</div>` : "<p>The proposal has the same values as your draft.</p>";
  })() : `<div class="row">${btn("keep-draft", "Keep my draft", { cls: "p", id: "sx-keep-draft", attrs: `data-apid="${esc(id)}"` })}${btn("compare-draft", "Compare with my draft", { id: "sx-compare-draft", attrs: `data-apid="${esc(id)}"` })}</div>`;
  return `<div class="sx-prop-card" data-testid="sx-proposal-card"><b>Proposed plate, not used</b>${note}${diff}</div>`;
}

function renderAssistant() {
  const el = $("sx-assistant");
  const path = S.status?.config?.execution_path;
  const items = S.chat.items.map((m) => {
    if (m.role === "user") return `<div class="sx-msg user">${esc(m.text)}</div>`;
    if (m.role === "error") return `<div class="sx-msg err" role="alert">${esc(m.text)}</div>`;
    const cards = (m.proposals || []).map((p) => proposalCard(m, p)).join("");
    const reply = `<div class="sx-md">${renderSafeMarkdown(m.text)}</div>`;
    const raw = `<details class="sx-orig"><summary>View execution details</summary>${(m.attempts || []).length ? `<ul class="sx-plain">${m.attempts.map((a) => `<li>${mono(a.tool)}: ${esc(a.outcome)}, ${esc(a.description)}</li>`).join("")}</ul>` : ""}${m.original != null ? `<div class="sx-caps">Original response, unchanged</div><pre>${esc(m.original)}</pre>` : ""}</details>`;
    return `<div class="sx-msg bot" data-testid="sx-reply">${cards ? `${cards}<details data-testid="sx-reply-text"><summary>Assistant's reply</summary>${reply}</details>` : `${m.note ? `<p class="sub">${esc(m.note)}</p>` : ""}${reply}`}${raw}</div>`;
  }).join("");
  const expired = S.chat.expired ? `<div class="sx-note" data-testid="sx-chat-expired">This assistant session ended because ${esc(S.chat.expired.reason)}. Earlier messages stay readable. <div class="row">${btn("export-json", "Download evidence", { cls: "link" })}${btn("fresh-chat", "Start a new session", { cls: "p", id: "sx-fresh-chat" })}</div></div>` : "";
  el.innerHTML = `<p class="sub sx-pad0">${path?.key === "offline_fixture" ? "Offline scripted assistant: it always proposes the same example plate. " : ""}It can only propose. You review and save.</p>
    <div class="sx-chat" data-testid="sx-chat">${items}</div>${S.chat.busy ? '<p class="sub" role="status">Waiting for the assistant. You can keep working.</p>' : ""}${expired}`;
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
  saveFile(fmt, res.data.export, res.data.markdown);
}

function saveFile(fmt, json, md) {
  const text = fmt === "md" ? md : JSON.stringify(json, null, 2);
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
  const studyTrace = v ? `<div class="sx-card"><div class="sx-caps">Decisions saved with the study</div>
    <p class="sub">These records survive closing, reopening and a restart.</p>${timelineHtml(v.timeline)}
    <details><summary>Study identifiers</summary>${kv("Study key", mono(v.study.study_key))}${kv("Saved revision", `r${esc(v.study.saved_revision)}`)}${v.preview ? kv("Open review", mono(v.preview.proposal_id)) + kv("Candidate", mono(v.preview.candidate_hash)) : ""}${(v.revisions || []).map((r) => kv(`r${r.revision}`, `${mono(r.proposal_id)} · journal ${esc(r.journal_seq)}`)).join("")}</details>
    <details><summary>Recorded jobs</summary>${runsTable(v)}</details>
    <div class="sx-kv"><span>Assistant scope</span><b data-testid="sx-insp-scope">${v.assistant_scope?.active ? `active for saved r${esc(v.assistant_scope.saved_revision)}` : v.assistant_scope?.expired ? `ended: ${esc(v.assistant_scope.expired.reason)}` : "none"}</b></div></div>` : "";
  const kept = S.captured.length ? `<div class="sx-card" data-testid="sx-captured"><div class="sx-caps">Earlier sessions kept in this page</div>
    <p class="sub">Kept until this page is closed or reloaded. Download what you need.</p>${S.captured.map((c, k) => `<div class="row"><span class="grow">${esc(c.title)} r${esc(c.revision)}: ${esc(c.reason)}</span>${btn("captured-json", "JSON", { cls: "link", attrs: `data-k="${k}"` })}${btn("captured-md", "Markdown", { cls: "link", attrs: `data-k="${k}"` })}</div>`).join("")}</div>` : "";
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
    const props = (exp.proposals || []).map((p) => `<li><span class="sx-mono">${esc(p.proposal_id)}</span> (question ${esc(p.source_question_order)}, attempt ${esc(p.source_attempt_index)}) → ${(p.decisions || []).map((d) => `${esc(d.decision)}${d.actor ? ` [${esc(d.actor)}]` : ""}${d.reason ? ` (${esc(d.reason)})` : ""}${d.native_proposal_id ? ` <span class="sx-mono">${esc(d.native_proposal_id)}</span>` : ""}${d.revision ? ` r${esc(d.revision)}` : ""}${d.approval_id ? ` approval <span class="sx-mono">${esc(d.approval_id)}</span>` : ""}${(d.owner_corrections || []).length ? ` (owner corrected ${esc(d.owner_corrections.join(", "))})` : ""}`).join(" → ") || "no owner decision yet"}</li>`).join("");
    conv = `<div class="sx-card"><div class="sx-caps">Assistant session (this server session only)</div>
      <div class="sx-kv"><span>Execution path</span><b>${esc(exp.export?.mode)}</b></div>
      <div class="sx-kv"><span>Tool catalog</span><b class="sx-mono">${esc(cat.catalog_id)} (${esc(cat.schema_version)})</b></div>
      <div class="sx-kv"><span>Allowed tools</span><b class="sx-mono">${esc((exp.authority?.tool_allowlist || []).join(", "))}</b></div>
      <div class="sx-kv"><span>Powers (server-enforced)</span><b>${esc((exp.authority?.powers || []).join(", "))}</b></div>
      <div class="sx-kv"><span>Instructions</span><b class="sx-mono">${esc((exp.instructions || []).map((i) => `${i.version} (${i.instruction_id})`).join(", "))}</b></div>
      ${exp.authority?.engineering_scope ? `<div class="sx-kv"><span>Scope and consent</span><b>${esc(exp.authority.engineering_scope.decision)} · ${esc(exp.authority.engineering_scope.destination)} · r${esc(exp.authority.engineering_scope.saved_revision)} · ${exp.authority.engineering_scope.valid_now ? "valid now" : "expired"}</b></div>` : ""}
      <div class="sx-kv"><span>Denied actions</span><b>${esc((exp.authority?.denied_actions || []).map((d) => d.tool).join(", ") || "none")}</b></div>
      <div class="sx-caps">Proposals and decisions</div><ul data-testid="sx-insp-proposals">${props || "<li>none</li>"}</ul>
      <div class="row sx-actions"><button type="button" data-sx-act="export-json" data-testid="sx-export-json">Download export (JSON)</button><button type="button" data-sx-act="export-md">Download export (Markdown)</button></div></div>${qs}`;
  }
  el.innerHTML = `<div class="top row"><h3>Agent Inspector</h3><button type="button" class="plain right" data-sx-act="inspector-close" aria-label="Close Agent Inspector">✕</button></div>
    <div class="scroll sx-insp-scroll">${studyTrace}${conv}${kept}</div>`;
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
      if (a.startsWith("stage-")) {
        if (a === "stage-edit") S.tab = "define";
        setStage(a === "stage-edit" ? "define" : a.slice(6));
        if (a === "stage-edit") $("sx-define").querySelector("input")?.focus();
        return;
      }
      ({
        create: createStudy, apply: applySave, discard, preview: () => preview(undefined, { show: true }), send, reconcile,
        "save-status": saveStatus, studies: openStudies, dismiss: () => banner(null),
        "open-study": () => openStudy(act.dataset.key, act.dataset.how),
        retake: () => { const k = S.view.study.study_key; openStudy(k, "transfer"); },
        "close-solve": () => closeStudy({ forSolve: true }), "copy-command": copyCommand,
        "refresh-handoff": refreshHandoff, "open-after": openAfterSolve,
        "refresh-results": () => loadResults(),
        swap: () => loadResults({ baseline: S.evaluate.picks.comparison, comparison: S.evaluate.picks.baseline }),
        adopt: () => adopt(act.dataset.apid), "keep-draft": () => keepDraft(act.dataset.apid),
        "compare-draft": () => { for (const m of S.chat.items) if ((m.proposals || []).some((p) => p.proposal_id === act.dataset.apid)) { m.compare = act.dataset.apid; m.kept = false; } renderAssistant(); },
        "inspector-close": () => { S.inspector.open = false; renderInspector(); $("sx-inspector-btn").focus(); },
        records: () => loadRecords(act.dataset.rid),
        "export-json": () => downloadExport("json"), "export-md": () => downloadExport("md"),
        "captured-json": () => saveFile("json", S.captured[act.dataset.k].json), "captured-md": () => saveFile("md", null, S.captured[act.dataset.k].md),
        "fresh-chat": freshConversation,
      })[a]?.();
      return;
    }
    const callBtn = ev.target.closest("[data-insp-action='select-call']");
    if (callBtn) { S.inspector.call = Number(callBtn.dataset.call); renderInspector(); return; }
    const stage = ev.target.closest("[data-sx-stage]");
    if (stage) { setStage(stage.dataset.sxStage); return; }
    const grp = ev.target.closest("[data-sx-group]");
    if (grp) { S.collapsed[grp.dataset.sxGroup] = !S.collapsed[grp.dataset.sxGroup]; renderTree(); document.querySelector(`[data-sx-group="${grp.dataset.sxGroup}"]`)?.focus(); return; }
    const sel = ev.target.closest("[data-sx-sel]");
    if (sel && !ev.target.closest("input,select,textarea")) {
      S.selected = sel.dataset.sxSel;
      render();
      document.querySelector(`[data-field="${S.selected.replace("edge:", "edges.")}"]`)?.scrollIntoView({ block: "nearest" });
    }
    const tab = ev.target.closest("[data-sx-tab]");
    if (tab) {
      S.tab = tab.dataset.sxTab;
      render();
    }
  });
  document.body.addEventListener("input", (ev) => {
    const t = ev.target;
    if (t.id === "sx-ask") { S.askText = t.value; return; }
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
    if (t.dataset.sxPick) { loadResults({ ...S.evaluate.picks, [t.dataset.sxPick]: t.value }); return; }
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
    if ((ev.key === "Enter" || ev.key === " ") && ev.target.matches("[data-sx-sel][tabindex]")) { ev.preventDefault(); ev.target.dispatchEvent(new MouseEvent("click", { bubbles: true })); }
  });
  window.addEventListener("beforeunload", (ev) => { if (unsaved() || applies.uncertain) ev.preventDefault(); });
  window.addEventListener("pagehide", stashTab);
  window.addEventListener("pageshow", (ev) => { if (ev.persisted) takeStash(); });
  $("sx-studies").addEventListener("click", openStudies);
  $("sx-close").addEventListener("click", () => closeStudy());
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
  const kept = takeStash();
  if (kept && (!key || key === kept.key) && (await resume(kept))) return;
  if (key) await openStudy(key, "open");
  if (!S.view) await openStudies();
}

/** Return to this tab's own study after a reload; false when the lease is no longer ours. */
async function resume(kept) {
  const res = await api("/api/study/reopen", { study_key: kept.key, study_handle: kept.study_handle, lease: kept.lease });
  if (!res.ok) return false;
  if (!res.data.returned) { applyView(res.data); banner("The server was restarted. Showing the saved study; unsaved work was not kept.", "warn"); return true; }
  drafts.floor(Math.max(kept.seq || 0, res.data.study.draft_seq || 0));
  if (kept.chat) S.chat = kept.chat;
  applies.restore(kept.pending);
  if (applies.pending) applies.pending.ctx = `${res.data.study.handle}|${res.data.lease}`;
  S.stage = kept.stage || "define";
  S.tab = kept.tab || "define";
  applyView(res.data);
  if (kept.form) { S.form = kept.form; markEdited(); render(); }
  else if (applies.pending) applies.pending.gen = drafts.gen;
  if (S.stage === "evaluate") loadResults();
  return true;
}

document.addEventListener("DOMContentLoaded", init);
