/**
 * The ThermalFEA Workbench for local studies (3A.2, 3B, 3C): one study across Define, Inspect,
 * Review, Solve and Evaluate, for any native model. All decisions, conversions and measurements
 * happen on the server; this module renders server views, sends what the owner entered and
 * guards late replies. A stage only changes the view: it never approves, starts work, discards
 * or switches study. (Review asks the server to show the draft; that approves nothing.)
 */

import {
  activeJob, applyBlockers, autoPreviewDecision, createApplyTracker, createDraftTracker, createReplyGuard,
  draftStatus, hasUnsaved, isLeaseConflict, keepNewerReading, pairKey, revisionLine, revisionStatus, sharedSelection, shortRun, solutionStatus,
  sourceLabel, stageInfo, unconfirmedCurrent, withSolutionFacts,
} from "./study_model.js";
import { LIMITS, btn, esc, evidenceHtml, mono, outdatedHtml, solveHtml, stageNav, studiesHtml } from "./study_views.js";
import { createAssistant, noWant } from "./wb_chat.js";
import { createConnection, modeText } from "./wb_connection.js";
import { createEvaluate, viewRequest } from "./wb_eval.js";
import { createHistory, noHistory } from "./wb_history.js";
import { openExport, openImportGeometry, missingFile, openNew, openRelink, openSummary } from "./wb_files.js";
import { initLayout } from "./wb_layout.js";
import { createWorkspace } from "./wb_page.js";
import { createPlan, noPlan } from "./wb_plan.js";
import { historyHtml, meshPanelHtml, qualityField, recoveryHtml, reviewPanelHtml, selectionHtml, startsHtml } from "./wb_review.js";
import { openHtc, openMaterials, openUnits } from "./wb_tools.js";
import { REV0_NOTE, revName } from "./rev.js";

const $ = (id) => document.getElementById(id);
const TABS = { define: ["props", "assistant"], inspect: ["mesh", "props", "assistant"], review: [], solve: ["run", "assistant"], evaluate: ["results", "assistant"] };
const TAB_TEXT = { props: "Properties", assistant: "Assistant", mesh: "Mesh", run: "Run", results: "Results" };
const firstTabs = () => Object.fromEntries(Object.entries(TABS).map(([k, v]) => [k, v[0]]));
const noRun = () => ({ busy: false, error: null, submit: null, link: "ok", from: "" });
const noEvaluate = () => ({ results: null, busy: false, error: null, picks: { baseline: "", comparison: "" } });

const S = {
  token: "", status: null, view: null, lease: null, model: null, saved: null,
  stage: "define", tabs: firstTabs(), collapsed: {}, handoff: null, copied: "", refreshed: "",
  evaluate: noEvaluate(), run: noRun(),
  mesh: { op: null, data: null, busy: false, error: null }, draftMesh: { data: null, busy: false, error: null },
  quality: "", clearedMesh: null, stored: null, changes: [], variants: { list: [], name: "", error: null, busy: false },
  captured: [], autoPending: false, reviewing: false, applying: false, notice: null, op: null,
  chat: { handle: null, conv: null, items: [], busy: false, n: 0, revision: null, expired: null },
  want: noWant(), // capabilities ticked, not yet allowed
  wantOpen: false, plan: noPlan(), hist: noHistory(),
  inspector: { open: false, export: null, rid: null, records: {}, call: null },
};
const drafts = createDraftTracker();
const reads = createReplyGuard(); // stored-result reads: only the newest selection is shown
const meshes = createReplyGuard();
const plans = createReplyGuard();
const models = createReplyGuard();
const applies = createApplyTracker(() => crypto.getRandomValues(new Uint32Array(3)).join("-"));
let workspace = null, workspaceKey = "", evaluate = null, shownRunIds = [], qualityShown = "";

/**
 * 3A.1 correction (C1/C3): a visible interlock. While an adoption or Discard is pending, or
 * a save's outcome is unknown, the draft cannot be edited, so a late reply can never replace
 * a newer edit and an uncertain save can never be mixed with one.
 */
const locked = () => !!S.op || applies.uncertain || !!activeJob(S.view) || !!S.run.submit;
/** Why the model cannot be edited now, or null. */
function readOnly() {
  if (!S.view) return "No study is open.";
  if (S.leaseLost) return "Editing moved to another tab.";
  if (applies.uncertain) return "The outcome of your save is unknown. Check save status first.";
  if (S.view.study.needs_reconcile) return "Reconcile the study with the saved file first.";
  if (activeJob(S.view) || S.run.submit) return "A job is running. Editing waits for it.";
  if (S.op) return `${S.op.label}.`;
  if (S.view.native?.recovery) return "Choose first whether to continue the unfinished work.";
  return null;
}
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
  S.run = noRun();
  dropNative();
  applies.settle();
}

/** 3B: an edit, save or study change: the shown inspection mesh and prepared run are obsolete. */
function dropNative() {
  meshes.next(""); plans.next("");
  S.mesh = { op: null, data: null, busy: false, error: null };
  S.draftMesh = { data: null, busy: false, error: null };
  S.clearedMesh = null;
  S.run.error = null; S.run.busy = false;
  if (S.view) {
    S.view.run_plan = null;
    if (S.view.inspection?.current) S.view.inspection = { ...S.view.inspection, current: null };
  }
}

/** An editing-context change: replies requested before it can no longer apply (3A.1 R1). */
function newContext() {
  drafts.edit();
  S.reviewing = false;
}

async function api(path, body) {
  try {
    const res = await fetch(path, {
      method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-ThermalFEA-Token": S.token },
      body: JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (path.startsWith("/api/study/")) window.dispatchEvent(new CustomEvent("sx-reply", { detail: { path, ok: res.ok, data } }));
    return { ok: res.ok, status: res.status, data };
  } catch (err) {
    console.warn(path, err);
    return { ok: false, status: 0, data: { error_code: "network", error: "The server did not answer." } };
  }
}

const auth = () => ({ study_handle: S.view?.study?.handle, lease: S.lease });
const ctxKey = () => `${S.view?.study?.handle}|${S.lease}`;
const unsaved = () => !S.leaseLost && hasUnsaved({ view: S.view });

/** One ``/api/study/<path>`` request of the model panels: replies for another study are dropped. */
async function studyApi(path, body = {}) {
  const ctx = ctxKey();
  const res = await api(`/api/study/${path}`, S.view ? { ...auth(), ...body } : body);
  if (ctx !== ctxKey()) return { ok: false, status: 0, data: { error: "The study changed meanwhile." } };
  if (!res.ok && isLeaseConflict(res)) handleError(res, "Editing");
  return res;
}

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

const fieldNames = (list) => list.map((k) => k.replace(/^[a-z]+:/, "").replace("/", " · ")).join(", ");

/** Send what was typed. Text the server cannot take stays in its field and is named. */
async function flushTyped({ tell = true } = {}) {
  if (!workspace || !S.view || !workspace.pending()) return { ok: true, unsent: [] };
  const r = await workspace.flush();
  if (!r.ok && tell) banner(`<span data-testid="sx-unsent">Not sent yet: ${esc(fieldNames(r.unsent))}. What you typed is still in its field.</span>`, "warn");
  return r;
}

/**
 * Before leaving this study (close, switch, new study): an unresolved save must be settled.
 * A draft is kept by the server and offered again on reopening; giving it up is explicit.
 * Returns false to stay, otherwise ``{discard}``.
 */
async function mayLeave(next) {
  if (!S.view || S.leaseLost) return { discard: false };
  if (applies.uncertain || S.applying || S.view.study.needs_reconcile) {
    await ask({ title: "Resolve the save first", html: "<p>The outcome of the last save is not settled. Check it before leaving this study, so nothing is lost or saved twice.</p>", actions: [["stay", "Return to study", "p"]] });
    return false;
  }
  if (activeJob(S.view) || S.run.submit) {
    await ask({ title: "A job is running", html: `<p>${esc(next)} would stop the job for ${revName(S.view.study.saved_revision)}. Wait for it to finish, or cancel it in Solve first.</p>`, actions: [["stay", "Return to study", "p"]] });
    return false;
  }
  const typed = await flushTyped({ tell: false });
  const dirty = !!S.view.native?.dirty;
  if (!unsaved() && typed.ok) return { discard: false };
  const canSave = (dirty || !!S.view.preview) && !readOnly();
  const choice = await ask({
    title: "Unsaved work",
    html: `<p><b>${esc(S.view.study.title)}</b> has work that is not saved. Saved ${revName(S.view.study.saved_revision)} is not affected.</p>
      ${dirty ? `<p>${esc(next)} can keep the draft: it is offered again when you reopen this study.</p>` : ""}
      ${typed.ok ? "" : `<p data-testid="sx-leave-unsent">Typed but not sent, and lost if you leave: ${esc(fieldNames(typed.unsent))}.</p>`}`,
    actions: [["stay", "Keep working", "p"], ...(canSave ? [["save", "Save…"]] : []), ["leave", dirty ? "Keep the draft and leave" : "Give up the draft"], ...(dirty ? [["discard", "Discard the draft and leave"]] : [])],
  });
  if (choice === "save") await reviewDraft(); // saving stays the owner's approval in Review
  if (choice !== "leave" && choice !== "discard") return false;
  return { discard: choice === "discard" };
}

/** Close every open menu, except the one that holds ``target``. */
function closeMenus(target = null) {
  for (const d of document.querySelectorAll("details.sx-menu[open], details.wbg-menu[open]")) if (!d.contains(target)) d.open = false;
  if (!target?.closest?.(".wbp-menu, [data-menu]")) workspace?.tree.closeMenu();
}

/** Stay in this study and show the draft in Review (nothing is approved or saved). */
async function reviewDraft() {
  for (const id of ["sx-dialog", "sx-tool"]) if ($(id).open) $(id).close();
  await openReview();
}

/** Ctrl+S and Ctrl+O. Ctrl+N is reserved by the browser (new window), so it has none. */
async function shortcut(key) {
  if ($("sx-confirm").open) return; // a question is waiting for its answer
  if (key === "o") {
    if ($("sx-tool").open) $("sx-tool").close();
    return openStudies();
  }
  if (S.view && !(await flushTyped()).ok) return;
  if (S.view && (S.view.native?.dirty || S.view.preview)) return reviewDraft();
  banner("Nothing to save: there are no unsaved changes.");
}

async function setStage(id, { tab } = {}) {
  if (S.stage !== id && workspace?.pending()) await flushTyped();
  const before = S.stage;
  S.stage = id;
  if (tab) S.tabs[id] = tab;
  if (S.notice && ["info", "ok"].includes(S.notice.kind)) S.notice = null; // it described the previous step
  S.copied = "";
  if (before === "evaluate" && id !== "evaluate") leaveEvaluate();
  render();
  $("sx-right-scroll").scrollTop = 0;
  if (id === "evaluate") loadResults(); // stored results are re-verified on every visit
  if (id === "inspect") loadMesh();
  if (id === "solve") { preparePlan(); loadSavedDrawing(); }
  if (id === "review") requestReview();
}

// ------------------------------------------------------------------ this tab's own lease
const TAB_KEY = "thermalfea-study-tab";
/**
 * A reload (or a visit to another page in this tab) keeps this tab's own study: the lease and
 * conversation are handed over once, only while the page is hidden, and consumed on return.
 * The draft itself is held by the server.
 */
function stashTab() {
  if (!S.view || S.leaseLost) return;
  const chat = S.chat.conv ? { ...S.chat, busy: false } : null;
  try {
    sessionStorage.setItem(TAB_KEY, JSON.stringify({ key: S.view.study.study_key, ...auth(), seq: drafts.seq, chat, stage: S.stage, tabs: S.tabs, pending: applies.pending }));
  } catch { /* storage unavailable: the study is reopened normally */ }
}
function takeStash() {
  try {
    const raw = sessionStorage.getItem(TAB_KEY);
    sessionStorage.removeItem(TAB_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch { return null; }
}

// ------------------------------------------------------------------ server views and the model
function applyView(data) {
  if (data.lease) { S.lease = data.lease; S.leaseLost = false; }
  const changedStudy = S.view?.study?.study_key !== data.study?.study_key;
  if (changedStudy) { dropWorkspace(); S.evaluate = noEvaluate(); S.lastApply = null; S.lastIssues = []; S.want = noWant(); S.wantOpen = false; S.plan = noPlan(); S.hist = noHistory(); S.run = noRun(); S.quality = ""; S.stored = null; S.changes = []; S.variants = { list: [], name: "", error: null, busy: false, shut: true }; }
  S.view = keepNewerReading(S.view, data);
  assistant.scopeSeen(data.assistant_scope);
  if (S.view.inspection?.current?.operation_id !== S.mesh.op) S.mesh = { op: null, data: null, busy: false, error: S.mesh.error };
  const reread = !changedStudy && !!S.evaluate.results && S.stage === "evaluate"; // shown numbers follow the study
  S.evaluate.results = null;
  S.handoff = null;
  if (S.view?.study?.study_key) {
    const u = new URL(window.location.href);
    u.searchParams.set("study", S.view.study.study_key);
    window.history.replaceState(null, "", u);
  }
  ensureWorkspace();
  loadPlots();
  loadModel();
  loadVariants();
  if (reread) loadResults();
  else render();
  watchJob();
  if (S.stage === "inspect") loadMesh();
  if (S.stage === "solve") preparePlan();
}

function ensureWorkspace() {
  const key = S.view.study.study_key;
  if (workspace && workspaceKey === key) return;
  dropWorkspace();
  workspaceKey = key;
  workspace = createWorkspace({ canvas: $("sx-canvas"), tree: $("sx-tree"), props: $("sx-props"), undo: $("sx-undo"), tools: $("sx-tools"), issues: $("sx-issues") }, {
    api: studyApi,
    edit: (operations, label) => draftStep("model/edit", { operations, label }),
    loadGroups,
    undo: () => history_("undo"),
    redo: () => history_("redo"),
    readOnly,
    notify: (text) => banner(esc(text), "warn"),
    view: () => S.view,
    openTool,
    navigate,
    resultAction,
  });
}

// ------------------------------------------------------------------ named plots in the Explorer
let plots = { key: "", list: [] }, wantedPlot = null;

function showPlots(list) {
  plots = { ...plots, list };
  workspace?.tree.decorate({ results: list });
}

/** Read once per study and saved revision (an imported file brings its plots with it). */
async function loadPlots() {
  const key = `${S.view?.study?.study_key}|${S.view?.study?.saved_revision}`;
  if (!S.view?.study?.study_key || plots.key === key) return showPlots(plots.list);
  plots = { key, list: [] };
  const res = await studyApi("result/views", {});
  if (res.ok && plots.key === key) showPlots(res.data.views || []);
}

async function resultAction(name, action, newName) {
  if (action === "show") {
    wantedPlot = name;
    if (S.stage !== "evaluate" || !evaluate || !S.evaluate.results) return setStage("evaluate");
    return openWantedPlot();
  }
  const body = viewRequest(plots.list, action, name, newName);
  if (!body) return showPlots(plots.list);
  const res = await studyApi("result/views", body);
  if (!res.ok) return banner(esc(res.data?.error || "The plot could not be changed."), "warn");
  showPlots(res.data.views || []);
  if (S.stage === "evaluate") evaluate?.reloadViews();
}

async function openWantedPlot() {
  const name = wantedPlot;
  wantedPlot = null;
  if (name === null || !evaluate) return;
  if (!S.evaluate.results?.runs?.some((r) => r.eligible)) return banner("Solve the model to show this plot.", "warn");
  await evaluate.openView(name);
}

function dropWorkspace() {
  leaveEvaluate();
  evaluate?.destroy();
  evaluate = null;
  workspace?.destroy();
  workspace = null;
  qualityShown = "";
  S.model = null;
  S.saved = null;
}

/** Selection moved (tree, drawing, Properties or a link): keep the panes in step. */
function navigate(selected, from) {
  if (from !== "facts") {
    const adds = typeof selected === "string" && /^(add|group):/.test(selected);
    if (adds && !["define", "inspect"].includes(S.stage)) S.stage = "define";
    if (selected && !String(selected).startsWith("rev:") && ["define", "inspect"].includes(S.stage)) S.tabs[S.stage] = "props";
    workspace?.showProps(); // also for a link inside Properties (rule Edit, "Used by", Add)
  }
  render();
}

/** Open an object where it can be read and edited. */
async function goTo(address) {
  await setStage("define", { tab: "props" });
  workspace?.select(address);
  workspace?.tree.focus(address);
}

async function loadModel() {
  if (!S.view || !workspace) return;
  const t = models.next(`${ctxKey()}|${drafts.gen}`);
  const res = await api("/api/study/model", { ...auth(), which: "draft" });
  if (!models.current(t, `${ctxKey()}|${drafts.gen}`)) return;
  if (!res.ok) { if (isLeaseConflict(res)) handleError(res, "Model"); return; }
  applyModel(res.data.model);
}

/** The draft model as the server now holds it. */
function applyModel(model) {
  const first = !S.model;
  S.model = model;
  S.view.native = { ...S.view.native, dirty: model.dirty, undo: model.undo, redo: model.redo, recovery: model.recovery };
  workspace.render(model);
  if (model.draft_problem) banner(esc(model.draft_problem), "warn");
  render();
  if (first && S.stage === "solve") loadSavedDrawing();
}

/** Drawing of the saved revision, needed only while the draft differs from it. */
async function loadSavedDrawing() {
  if (!S.view?.native?.dirty || !S.view.study.saved_revision) return;
  const rev = S.view.study.saved_revision, ctx = ctxKey();
  if (S.saved?.revision === rev) return;
  const res = await api("/api/study/model", { ...auth(), which: "saved" });
  if (!res.ok || ctx !== ctxKey()) return;
  S.saved = { revision: rev, drawing: res.data.model.drawing };
  render();
}

// ------------------------------------------------------------------ draft changes (one at a time)
let chain = Promise.resolve();
/** Draft writes leave in the order the owner made them; each carries its own sequence number. */
function queueDraft(fn) {
  const next = chain.then(fn);
  chain = next.catch(() => {});
  return next;
}

/** One change of the server's draft (edit, undo, redo, restore, recovery). */
function draftStep(route, body, { recover = false } = {}) {
  if (!S.view) return Promise.resolve({ ok: false, error: "No study is open." });
  const ctx = ctxKey();
  if (!recover) drafts.edit(); // 3A.1 R1: at once, so an older reply can no longer apply
  return queueDraft(async () => {
    if (ctx !== ctxKey()) return { ok: false, error: "The study changed." };
    const why = readOnly();
    if (why && !(recover && S.view.native?.recovery && !S.leaseLost)) return { ok: false, error: why };
    if (recover) drafts.edit();
    dropNative(); // 3B: the shown mesh and prepared run describe the earlier model
    const t = drafts.ticket(ctx);
    const res = await api(`/api/study/${route}`, { ...auth(), ...body, draft_seq: t.seq });
    if (ctx !== ctxKey()) return { ok: false, error: "The study changed." };
    if (!res.ok) {
      if (isLeaseConflict(res)) handleError(res, "Edit");
      else if (res.data?.error_code === "stale_draft") loadModel();
      render();
      return { ok: false, error: res.data?.error || (res.status === 0 ? "The server did not answer." : "The change was refused."), data: res.data };
    }
    // a changed draft supersedes the review that was shown (the server does the same)
    const model = res.data.model;
    if (model && (model.dirty || route !== "model/edit")) {
      S.view = { ...S.view, preview: null, draft: { ...S.view.draft, definition: null, source: model.dirty ? "direct" : "saved" } };
      S.lastIssues = [];
    }
    if (model && drafts.latest(t)) applyModel(model);
    else loadModel();
    // display units are no change of the model: show the server's mesh and prepared run again
    if (body.operations?.every((o) => o.op === "set_units")) refreshNative();
    return { ok: true, data: res.data };
  });
}

/** Name, change or dissolve a group of loads: presentation only, so the draft and mesh stay. */
function loadGroups(body) {
  const ctx = ctxKey();
  return queueDraft(async () => {
    if (ctx !== ctxKey()) return { ok: false, error: "The study changed." };
    const why = readOnly();
    if (why) return { ok: false, error: why };
    const res = await studyApi("model/load-groups", body);
    if (!res.ok) return { ok: false, error: res.data?.error || "The server did not answer." };
    applyModel(res.data.model);
    return { ok: true, data: res.data };
  });
}

async function history_(name) {
  await flushTyped();
  const res = await draftStep(`model/${name}`, {});
  if (!res.ok) banner(esc(res.error), "info");
}

async function restoreRevision(revision) {
  const res = await draftStep("model/restore", { revision: Number(revision) });
  if (!res.ok) return banner(esc(res.error), "error");
  await refreshState();
  banner(res.data.changed ? `${revName(revision)} is in your draft. Review and save it to make a new revision.` : `The draft already matches ${revName(revision)}.`);
}

// ------------------------------------------------------------------ named variants
/** The study's variants, or one change of them (``create``); nothing is saved or solved. */
async function loadVariants(body = { action: "list" }) {
  if (!S.view || S.leaseLost) return false;
  const key = S.view.study.study_key;
  const res = await studyApi("variants", body);
  if (S.view?.study?.study_key !== key) return false;
  if (res.ok) S.variants = { ...S.variants, list: res.data.variants, error: null, name: body.action === "create" ? "" : S.variants.name };
  else if (body.action !== "list") S.variants = { ...S.variants, error: res.data?.error || "The server did not answer." };
  render();
  return res.ok;
}

async function keepVariant(from) {
  if (S.variants.busy || !(await flushTyped()).ok) return;
  S.variants = { ...S.variants, busy: true, error: null };
  const name = S.variants.name;
  if (await loadVariants({ action: "create", name, from })) banner(`Kept the ${from === "draft" ? "draft" : "saved revision"} as variant <b>${esc(name.trim())}</b>.`);
  S.variants.busy = false;
  render();
}

async function openVariant(name) {
  await flushTyped();
  const res = await draftStep("variants", { action: "open", name });
  if (!res.ok) return banner(esc(res.error), "error");
  await refreshState();
  banner(`Variant <b>${esc(name)}</b> is in your draft. Review and save it before solving it.`);
}

async function recover(choice) {
  S.recovering = true;
  render();
  const res = await draftStep("model/recover", { choice }, { recover: true });
  S.recovering = false;
  if (!res.ok) return banner(esc(res.error), "error");
  await refreshState();
  banner(choice === "continue" ? "The unfinished work is your draft again." : "The unfinished work was discarded.");
}

async function draftMesh() {
  if (S.draftMesh.busy || !(await flushTyped()).ok) return;
  const t = meshes.next(ctxKey()), gen = drafts.gen;
  S.draftMesh = { data: null, busy: true, error: null };
  render();
  const res = await api("/api/study/model/mesh", auth());
  if (!meshes.current(t, ctxKey()) || gen !== drafts.gen) return;
  S.draftMesh = res.ok ? { busy: false, error: null, data: { general: res.data.mesh, drawn: res.data.arrays } }
    : { data: null, busy: false, error: res.data.error || "The mesh could not be generated." };
  render();
}

// ------------------------------------------------------------------ study views and errors
function banner(html, kind = "info") {
  S.notice = html ? { html, kind } : null;
  renderBanner();
}

function handleError(res, what) {
  if (isLeaseConflict(res)) {
    newContext();
    S.leaseLost = true;
    assistant.expire("editing was taken over in another tab");
    banner(`<span data-testid="sx-lease-lost">Editing moved to another tab. This tab can no longer save, and its assistant session has ended.</span>`, "warn");
    render();
    workspace?.refreshProps();
    return;
  }
  const d = res.data || {};
  let extra = "";
  if (d.error_code === "save_failed") {
    extra = ` The study is still at saved ${revName(d.persisted_revision)}.`;
    if (d.view) applyView(d.view);
  }
  if (["reconcile_required", "save_uncertain"].includes(d.error_code) && S.view) {
    S.view.study.needs_reconcile = d.reconcile || true; // the recovery panel offers Reconcile
    render();
  }
  banner(`<b>${esc(what)}:</b> ${esc(d.error || "request failed")}${extra}`, "error");
}

// ------------------------------------------------------------------ study lifecycle
const RECENT = "thermalfea.recentCleared"; // a preference of this browser; the studies and their history stay
const clearedAt = () => { try { return +localStorage.getItem(RECENT) || 0; } catch { return 0; } };
async function openStudies() {
  const res = await api("/api/study/list", S.view ? auth() : {});
  if (!res.ok) return handleError(res, "Studies");
  const since = clearedAt();
  const studies = (res.data.studies || []).map((s) => (s.last_opened > since ? s : { ...s, last_opened: null })).sort((a, b) => (b.last_opened || b.time || 0) - (a.last_opened || a.time || 0));
  $("sx-dialog-title").textContent = "Studies";
  $("sx-dialog-body").innerHTML = studiesHtml({ studies, sources: res.data.read_only_sources, folder: res.data.folder_label, currentKey: S.view?.study?.study_key || "", unsaved: unsaved() });
  if (!$("sx-dialog").open) { $("sx-dialog").showModal(); $("sx-dialog").scrollTop = 0; }
}

/** Open a new context, then release the study this tab leaves (it never blocks itself). */
async function enter(res, message, previous) {
  closeMenus();
  leaveContext();
  if ($("sx-dialog").open) $("sx-dialog").close();
  await assistant.captureEvidence("the study was left");
  assistant.reset();
  S.stage = "define"; S.tabs = firstTabs();
  applyView(res.data);
  if (previous?.study_handle && previous.study_handle !== res.data.study.handle) await api("/api/study/close", previous);
  banner(message);
  render();
}

async function createStudy() {
  const title = $("sx-new-title")?.value || "New study";
  const leave = await mayLeave("Creating a new study");
  if (!leave) return;
  const previous = S.view ? { ...auth(), ...(leave.discard ? { discard_draft: true } : {}) } : null;
  newContext();
  const t = drafts.ticket("study");
  const res = await api("/api/study/create", { title });
  if (!drafts.latest(t)) return; // a newer study action superseded this reply
  if (!res.ok) return handleError(res, "New study");
  await enter(res, `Created <b>${esc(res.data.study.title)}</b>. Build the model, open an example, import a file or ask the assistant.`, previous);
}

/** Open by selection. ``how`` is the listed access; the server decides again. */
async function openStudy(key, how) {
  if (how === "return" && S.view?.study?.study_key === key) { $("sx-dialog").close(); render(); return true; }
  const leave = await mayLeave("Opening another study");
  if (!leave) return false;
  const previous = S.view && S.view.study.study_key !== key ? { ...auth(), ...(leave.discard ? { discard_draft: true } : {}) } : null;
  newContext();
  let t = drafts.ticket("study");
  let res = await api("/api/study/reopen", { study_key: key });
  if (!drafts.latest(t)) return false;
  while (res.status === 409 && res.data.error_code === "study_open_elsewhere") {
    const d = res.data;
    const go = await ask({
      title: "Transfer editing to this tab?",
      html: `<p><b>${esc(d.title)}</b> (saved ${revName(d.saved_revision)}) is being edited in another tab.</p><ul><li>That tab can no longer save.</li><li>Its assistant session ends.</li><li>Its unfinished draft stays with the study and can be continued here${d.unsaved_review ? ". <b>It has unsaved work now.</b>" : "."}</li></ul>`,
      actions: [["cancel", "Cancel", "p"], ["transfer", "Transfer editing"]],
    });
    if (go !== "transfer") { if (!S.view) openStudies(); return false; }
    t = drafts.ticket("study");
    res = await api("/api/study/reopen", { study_key: key, take_over: true, transfer_token: d.transfer_token });
    if (!drafts.latest(t)) return false;
  }
  if (!res.ok) { handleError(res, "Open study"); if (res.data?.error_code === "study_locked") openStudies(); return false; }
  const chk = res.data.saved?.check;
  const rev = res.data.study.saved_revision;
  await enter(res, chk && chk.ok === false
    ? `<b>Opened ${revName(rev)}, but its saved edges did not resolve:</b> ${esc((chk.issues || []).map((i) => i.message).join(" "))}`
    : `Opened <b>${esc(res.data.study.title)}</b> at saved ${revName(rev)}. No analysis was started.`, previous);
  if (chk && chk.ok === false && S.notice) { S.notice.kind = "error"; renderBanner(); }
  return true;
}

async function closeStudy({ forSolve = false } = {}) {
  if (!S.view) return;
  const leave = await mayLeave("Closing the study");
  if (!leave) return;
  newContext();
  const t = drafts.ticket("study");
  const res = await api("/api/study/close", { ...auth(), ...(leave.discard ? { discard_draft: true } : {}) });
  if (!drafts.latest(t)) return;
  if (!res.ok) return handleError(res, "Close study");
  closeMenus();
  leaveContext();
  await assistant.captureEvidence("the study was closed");
  dropWorkspace();
  S.view = null;
  S.lease = null;
  S.evaluate = noEvaluate();
  assistant.reset();
  const x = res.data.external_solve;
  S.handoff = x?.revision ? { key: res.data.study_key, title: res.data.title, external_solve: x } : null;
  S.refreshed = "";
  S.stage = forSolve ? "solve" : "define";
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

// ------------------------------------------------------------------ files and tools
function download(file) {
  if (!file?.data_base64) return;
  const bytes = Uint8Array.from(atob(file.data_base64), (c) => c.charCodeAt(0));
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([bytes], { type: file.media_type }));
  a.download = file.name;
  a.click();
  URL.revokeObjectURL(a.href);
}

const panelContext = (close, discard = false) => ({
  api: studyApi,
  edit: (operations, label) => draftStep("model/edit", { operations, label }),
  relink: (address, asset) => draftStep("model/relink", { address, asset }),
  notify: (text) => banner(esc(text)),
  close,
  model: () => S.model,
  download,
  openStudy: async (view) => {
    const previous = S.view && S.view.study.study_key !== view.study.study_key ? { ...auth(), ...(discard ? { discard_draft: true } : {}) } : null;
    newContext();
    await enter({ data: view }, `Opened <b>${esc(view.study.title)}</b>.`, previous);
  },
  runs: () => evalRuns(),
  select: (address) => goTo(address),
});

function toolDialog() {
  if ($("sx-dialog").open) $("sx-dialog").close();
  const host = $("sx-tool-body"), dlg = $("sx-tool");
  host.wbtAbort?.abort();
  const next = host.cloneNode(false);
  host.replaceWith(next);
  if (!dlg.open) dlg.showModal();
  return next;
}
const closeTool = () => { if ($("sx-tool").open) $("sx-tool").close(); };

async function openTool(name, options = {}) {
  $("sx-menu").open = false;
  if (!S.view) return banner("Open a study first.", "info");
  const open = { materials: openMaterials, htc: openHtc, units: openUnits, summary: openSummary }[name];
  if (open) await open(toolDialog(), panelContext(closeTool), options);
}

async function openFiles(kind) {
  if (kind === "new") {
    const leave = await mayLeave("Opening another study");
    if (!leave) return;
    return openNew(toolDialog(), panelContext(closeTool, leave.discard));
  }
  if (!S.view) return;
  if (kind === "cad") return openImportGeometry(toolDialog(), panelContext(closeTool));
  if (kind === "export") return openExport(toolDialog(), panelContext(closeTool));
  // Save a copy: a new study from this one (the saved revision and the draft stay here)
  const title = `${S.view.study.title} copy`.slice(0, 60);
  const leave = await mayLeave("Saving a copy");
  if (!leave) return;
  const previous = { ...auth(), ...(leave.discard ? { discard_draft: true } : {}) };
  newContext();
  const t = drafts.ticket("study");
  const res = await api("/api/study/files/new-from", { ...auth(), source: "study", id: S.view.study.study_key, title });
  if (!drafts.latest(t)) return;
  if (!res.ok) return handleError(res, "Save a copy");
  await enter(res, `Saved a copy as <b>${esc(res.data.study.title)}</b>.`, previous);
}

async function importChoice() {
  const go = await ask({ title: "Import a file", html: "<p>Bring CAD geometry into this study, or open a study or model file as a new study.</p>", actions: [["cad", "CAD geometry into this study", "p"], ["file", "A study or model file"], ["cancel", "Cancel"]] });
  if (go === "cad") openFiles("cad");
  if (go === "file") openFiles("new");
}

// ------------------------------------------------------------------ stored results
/**
 * B1: the one way the ordered Compare pair changes (Swap, either selector, None, or the
 * server's choice when nothing is selected). The displayed contour is separate. Shared
 * results belong to the pair the owner saw, so a different pair or order ends that permission;
 * reading the same pair again does not. `settled: false`: the server will choose the pair.
 */
function setPair(next, { settled = true } = {}) {
  S.evaluate.picks = { baseline: next.baseline || "", comparison: next.comparison || "" };
  const chat = S.chat;
  if (!settled || !chat.grants?.results?.length || chat.expired) return;
  const now = pairKey(S.evaluate.picks);
  if (chat.pair == null) chat.pair = now; // Compare had not been read when one run was shared
  else if (chat.pair !== now) {
    // Compare also drops a run by itself when its stored results are refused: say that instead
    const lost = chat.grants.results.map((id) => S.view?.runs?.find((r) => r.run_id === id)).filter((r) => r && !r.solution_available);
    assistant.endPermission(lost.length ? `the stored results of ${lost.map((r) => revName(r.revision)).join(" and ")} no longer pass verification` : "the runs or their order changed in Compare");
  }
}

/** Every visit verifies the recorded results again; then the chosen runs are shown. */
async function loadResults() {
  const E = S.evaluate;
  if (!S.view) return;
  const readKey = () => `${ctxKey()}|r${S.view?.study?.saved_revision}`; // a reading belongs to one revision
  const t = reads.next(readKey());
  E.busy = true;
  E.error = null;
  E.results = null; // never show unverified numbers
  evaluate?.hide();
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
    if (res.data.runs?.some((r) => r.run_id === refused.id && !r.eligible)) refused = { id: null, at: 0 }; // settled
    S.view = put.view; // R1: header, stages, History and Solve take the same verdict as the reading
    E.results = res.data;
    if (!explicit) setPair({ baseline: res.data.baseline?.run_id, comparison: res.data.comparison?.run_id });
  } else { // no verdict was obtained: that is neither "solved" nor "failed verification"
    S.view = { ...S.view, unconfirmed: true };
    E.error = put ? "The saved revision on the server differs from the one shown here. Settle the pending save, then read again."
      : res.status === 0 ? "The server did not answer." : res.data.error || "The request failed.";
  }
  render();
  if (E.results && S.stage === "evaluate") await showRuns();
}

/** What changed in the model since each shown run was solved (asked again on every showing). */
async function loadChanges() {
  const key = ctxKey(), ids = [...shownRunIds];
  const replies = await Promise.all(ids.map((run_id) => studyApi("result/changes", { run_id })));
  if (key !== ctxKey() || ids.join() !== shownRunIds.join()) return;
  S.changes = replies.filter((r) => r.ok).map((r) => r.data);
  if (S.stage === "evaluate") render();
}

// ------------------------------------------------------------------ stored steps of a cancelled run
/** Read one stored step; the server labels it as no finished solution. Nothing is solved. */
async function readStored(run_id, step = null) {
  const key = ctxKey();
  const kept = S.stored?.run_id === run_id ? S.stored : { run_id };
  S.stored = { ...kept, busy: true, error: null };
  render();
  const info = kept.steps ? null : await studyApi("result/info", { run_id, partial: true });
  const fail = (r) => (!r.ok ? r.data?.error || "The server did not answer." : r.data.eligible === false ? (r.data.reasons || []).join("; ") : null);
  let error = info ? fail(info) : null;
  const steps = info && !error ? info.data.result.steps : kept.steps || [];
  const at = step ?? steps.at(-1)?.index;
  let field = null, flows = null;
  if (!error) {
    const [f, q] = await Promise.all([studyApi("result/field", { run_id, partial: true, step: at, quantity: "temperature" }), studyApi("result/heat_flows", { run_id, partial: true, step: at })]);
    error = fail(f) || fail(q);
    if (!error) { field = f.data.result; flows = q.data.result; }
    if (!error) S.stored.note = f.data.source?.note || "";
  }
  if (key !== ctxKey() || S.stored?.run_id !== run_id) return;
  S.stored = { ...S.stored, busy: false, error, steps, step: at, field, flows };
  render();
}

const evalRuns = () => (S.view?.runs || []).map((r) => ({ run_id: r.run_id, label: shortRun(r.run_id), finished: S.evaluate.results?.runs?.find((x) => x.run_id === r.run_id)?.finished, revision: r.revision, solution_available: r.solution_available, current: r.binding === "current", evidence: r.evidence, evidence_problems: r.evidence_problems }));

let resultTitle = "";
let refused = { id: null, at: 0 };
function ensureEvaluate() {
  if (evaluate || !workspace) return;
  evaluate = createEvaluate($("sx-eval"), $("sx-lower"), {
    api: studyApi,
    units: () => S.model?.units || {},
    runs: evalRuns,
    canvas: workspace.canvas,
    download,
    notify: (text) => banner(esc(text)),
    onViews: showPlots,
    onTitle: (text) => {
      if (text === resultTitle) return;
      resultTitle = text;
      if (S.stage === "evaluate" && S.view) setHtml($("sx-view-label"), viewLabel());
    },
    // a shown run whose stored results are refused now: its plots are gone; every verdict is read again
    onRefused: (id) => {
      if (S.stage !== "evaluate" || S.evaluate.busy || (refused.id === id && Date.now() - refused.at < 10000)) return;
      refused = { id, at: Date.now() };
      loadResults();
    },
    assistantAllowed: () => !!S.chat.grants?.results?.length && !S.chat.expired,
    onRuns: (ids) => {
      shownRunIds = ids;
      if (S.stage !== "evaluate") return;
      setPair({ baseline: ids[0], comparison: ids[1] });
      loadChanges();
      render();
    },
  });
}

/** The chosen runs (or the server's choice) in the Evaluate panel. */
async function showRuns(want = null) {
  ensureEvaluate();
  if (!evaluate) return;
  const E = S.evaluate, ok = new Set((E.results?.runs || []).filter((r) => r.eligible).map((r) => r.run_id));
  // a run solved since the last visit is shown first, unless runs are shared with the assistant
  const newest = [...ok].at(-1), solved = E.newest && E.newest !== newest && (S.chat.expired || !S.chat.grants?.results?.length);
  E.newest = newest;
  const picks = solved ? [] : [E.picks.baseline, E.picks.comparison].filter((id) => ok.has(id));
  const ids = picks.length ? picks : [...ok].slice(-1);
  syncCanvas();
  await evaluate.show(ids, E.results?.facts);
  loadChanges();
  if (want && S.stage === "evaluate") {
    const state = evaluate.saveState();
    state.runIds = [want.run_id];
    state.view = 0;
    if (want.quantity && state.contour) state.contour.quantity = want.quantity;
    if (Number.isInteger(want.step) && want.step >= 0) state.step = want.step;
    await evaluate.restoreState(state);
  }
  await openWantedPlot();
  render();
}

function leaveEvaluate() {
  S.changes = [];
  if (!evaluate) return;
  evaluate.hide();
  shownRunIds = [];
}

// ------------------------------------------------------------------ inspection mesh (3B)
const cleanSaved = () => !!S.view && !S.leaseLost && !applies.uncertain && !S.view.study.needs_reconcile && !S.view.preview && !S.view.native?.dirty && !S.view.native?.recovery && !workspace?.pending() && S.view.study.saved_revision > 0;

async function generateMesh() {
  if (!cleanSaved() || S.mesh.busy) return;
  S.clearedMesh = null;
  const t = meshes.next(ctxKey()), gen = drafts.gen;
  S.mesh = { op: null, data: null, busy: true, error: null };
  render();
  const res = await api("/api/study/mesh", { ...auth(), expected_revision: S.view.study.saved_revision });
  if (!meshes.current(t, ctxKey()) || gen !== drafts.gen) return; // the owner moved on: the server drops it too
  S.mesh.busy = false;
  if (!res.ok) {
    if (isLeaseConflict(res)) return handleError(res, "Mesh");
    S.mesh.error = res.status === 0 ? "The server did not answer. Try again." : res.data.error || "The mesh could not be generated.";
    return render();
  }
  S.view.inspection = res.data.inspection;
  render();
  return loadMesh();
}

/** Fetch the drawing of the current inspection mesh (only when it is looked at). */
async function loadMesh() {
  const cur = S.view?.inspection?.current;
  if (!cur || !cleanSaved() || S.mesh.op === cur.operation_id || S.mesh.busy) return;
  const t = meshes.next(ctxKey()), gen = drafts.gen;
  const res = await api("/api/study/mesh/view", { ...auth(), operation_id: cur.operation_id });
  if (!meshes.current(t, ctxKey()) || gen !== drafts.gen) return;
  if (res.ok) S.mesh = { op: cur.operation_id, data: res.data, busy: false, error: null };
  else if (res.data.error_code === "mesh_not_current") { S.view.inspection.current = null; S.mesh.error = res.data.error; }
  else if (isLeaseConflict(res)) return handleError(res, "Mesh");
  else S.mesh.error = "The mesh drawing could not be loaded.";
  render();
}

/** The mesh that may be drawn in Inspect: the draft's preview, else the saved inspection mesh. */
function inspectMesh() {
  if (S.view?.native?.dirty || S.view?.preview) return S.draftMesh.data;
  return S.mesh.data && cleanSaved() && S.mesh.op !== S.clearedMesh && S.view.inspection?.current?.operation_id === S.mesh.op ? S.mesh.data : null;
}

/** Take the mesh off the screen. The model, its rules and every saved run stay as they are. */
function clearMesh(which) {
  if (which === "preview") S.draftMesh = { data: null, busy: false, error: null };
  else S.clearedMesh = S.view?.inspection?.current?.operation_id || null;
  render();
}

function locateWorst(measure) {
  const data = inspectMesh();
  const worst = data?.drawn?.worst?.[measure] || data?.general?.worst?.[measure];
  if (worst) workspace?.locate({ ...data.general?.worst?.[measure], ...worst });
}

// ------------------------------------------------------------------ authorized jobs (3B)
/** Ask the server to describe the one job. This starts and records nothing. */
async function preparePlan() {
  if (!cleanSaved() || S.run.busy || S.run.submit || activeJob(S.view) || S.view.run_plan || unconfirmedCurrent(S.view) || !S.view.external_solve?.eligible) return;
  const t = plans.next(ctxKey()), gen = drafts.gen;
  S.run = { ...S.run, busy: true, error: null };
  const res = await api("/api/study/run/prepare", { ...auth(), ...(S.run.from ? { continue_from: S.run.from } : {}) });
  if (!plans.current(t, ctxKey()) || gen !== drafts.gen) return;
  S.run.busy = false;
  if (!res.ok) {
    if (isLeaseConflict(res)) return handleError(res, "Run");
    S.run.error = res.status === 0 ? "The server did not answer. Open Solve again to check the model." : res.data.error;
  } else {
    takeJobs(res.data);
    if (!res.data.run_plan && res.data.message) S.run.error = res.data.message;
  }
  render();
}

/** Why the owner cannot change the solve limits now, or null (unsaved work does not matter). */
const limitsOff = () => (S.leaseLost ? "Editing moved to another tab." : S.view?.study.needs_reconcile ? "Reconcile the study with the saved file first." : S.run.submit ? "Check first whether the job started." : null);

function editLimits(open) {
  const a = S.view?.jobs?.allowance;
  const edit = open && a ? Object.fromEntries(LIMITS.map(([k]) => [k, String(a[k].limit)])) : null;
  S.run.limits = edit && { edit, seen: Object.fromEntries(LIMITS.map(([k]) => [k, a[k].limit])) };
  render();
  document.querySelector(open ? '[data-testid="sx-limit-in-solve_attempts"]' : '[data-testid="sx-limits-edit"]')?.focus();
}

/** The owner's own limits of local solving. The prepared run is described again under them. */
async function saveLimits() {
  const form = S.run.limits, ctx = ctxKey();
  if (!form?.edit || form.busy || limitsOff()) return;
  const limits = Object.fromEntries(LIMITS.map(([k]) => [k, /^\s*\d+(\.\d+)?\s*$/.test(form.edit[k]) ? Number(form.edit[k]) : form.edit[k]]));
  Object.assign(form, { busy: true, error: null });
  render();
  const res = await api("/api/study/run/limits", { ...auth(), limits, seen: form.seen });
  if (ctx !== ctxKey() || S.run.limits !== form) return;
  form.busy = false;
  if (!res.ok) {
    if (isLeaseConflict(res)) return handleError(res, "Limits");
    if (res.data?.allowance) { // changed elsewhere: show the present limits, keep what was typed
      S.view.jobs = { ...S.view.jobs, allowance: res.data.allowance };
      form.seen = Object.fromEntries(LIMITS.map(([k]) => [k, res.data.allowance[k].limit]));
    }
    form.error = res.status === 0 ? "The server did not answer, so it is not known whether the limits changed. Set them again to see the present ones." : res.data.error;
    return render();
  }
  plans.next(""); // a plan still being described used the earlier limits
  S.run = { ...S.run, limits: null, busy: false, error: null };
  takeJobs(res.data);
  render();
  document.querySelector('[data-testid="sx-limits-edit"]')?.focus();
  preparePlan();
}

/** Put one job reply into the open study: one verdict for every surface. */
function takeJobs(d) {
  const put = withSolutionFacts(S.view, d.facts);
  if (put.problem) return;
  S.view = { ...put.view, jobs: d.jobs, timeline: d.timeline || put.view.timeline, run_plan: d.run_plan || null };
}

/**
 * Run RevN: the owner's one authorization of the plan on screen. A repeated click or a retry
 * after a lost reply sends the same decision, which the server answers with the same job.
 */
async function runNow() {
  const plan = S.view?.run_plan;
  const send = S.run.submit || (plan?.ready && cleanSaved() ? { ...auth(), plan_id: plan.plan_id, plan_digest: plan.plan_digest } : null);
  if (!send || S.run.busy) return;
  const ctx = ctxKey();
  S.run = { ...S.run, busy: true, error: null, submit: send };
  render();
  const res = await api("/api/study/run/submit", send);
  if (ctx !== ctxKey()) return;
  S.run.busy = false;
  if (res.status === 0) { // keep the same decision; only its outcome is unknown
    S.run.error = "The server did not answer, so it is not known whether the job started. Check again: it can never start twice.";
    return render();
  }
  S.run.submit = null;
  if (!res.ok) {
    if (isLeaseConflict(res)) return handleError(res, "Run");
    S.view.run_plan = null;
    S.run.error = res.data.error;
    if (res.data.jobs) takeJobs(res.data);
    return render();
  }
  takeJobs(res.data);
  render();
  watchJob();
}

async function cancelRun() {
  const job = activeJob(S.view);
  if (!job || S.run.busy) return;
  S.run.busy = true;
  render();
  const res = await api("/api/study/run/cancel", { ...auth(), run_id: job.run_id });
  S.run.busy = false;
  if (!S.view) return;
  if (!res.ok) return handleError(res, "Cancel");
  takeJobs(res.data);
  render();
  watchJob();
}

let watchTimer = null;
/** Follow a recorded job while it is active. The worker and its supervisor never depend on this. */
function watchJob() {
  clearTimeout(watchTimer);
  if (!activeJob(S.view)) return;
  watchTimer = setTimeout(async () => {
    const ctx = ctxKey(), before = activeJob(S.view);
    if (!before) return;
    const res = await api("/api/study/run/status", auth());
    if (ctx !== ctxKey() || !S.view) return;
    if (res.ok) {
      S.run.link = "ok";
      if (!res.data.lease_valid && !S.leaseLost) handleError({ status: 409, data: { error_code: "lease_superseded" } }, "Editing");
      takeJobs(res.data);
      const job = S.view.jobs?.job;
      if (job?.final && job.run_id === before.run_id) {
        if (job.phase === "verified") banner(`<b>${revName(job.revision)} is solved.</b> Its stored results are verified. ${btn("view-results", "View results", { cls: "link", id: "sx-banner-results" })}`, "ok");
        else banner(`<b>The job for ${revName(job.revision)} ended without a usable result.</b> See Solve for the reason.`, "warn");
        if (S.stage === "solve") preparePlan();
      }
      render();
    } else if (res.status === 404) {
      banner("The Workbench server was restarted. Open the study again to see what happened to its job.", "warn");
      return;
    } else if (S.run.link !== "lost") { S.run.link = "lost"; render(); }
    watchJob();
  }, S.run.link === "lost" ? 1000 : 400);
}

function viewResults() {
  const job = S.view?.jobs?.job;
  if (job?.phase === "verified") setPair({ baseline: job.run_id }, { settled: false });
  setStage("evaluate");
}

// ------------------------------------------------------------------ review and save
/** Ask the server to show the draft against the saved revision. Approves and saves nothing. */
async function requestReview() {
  if (!S.view || S.reviewing || S.view.preview || !S.view.native?.dirty || readOnly() || S.applying) return;
  const typed = await flushTyped();
  if (!typed.ok || S.reviewing || !S.view || S.view.preview) return;
  S.reviewing = true;
  render();
  const done = await queueDraft(async () => {
    const ticket = drafts.ticket(ctxKey());
    const res = await api("/api/study/model/review", { ...auth(), draft_seq: ticket.seq });
    return { res, mine: drafts.accept(ticket, ctxKey()) };
  });
  S.reviewing = false;
  if (!done.mine) return render(); // a newer change or another study owns the screen now
  if (!done.res.ok) { render(); return handleError(done.res, "Review"); }
  S.lastIssues = done.res.data.ok === false ? done.res.data.issues || [] : [];
  applyView(done.res.data);
}

async function openReview() {
  if (!(await flushTyped()).ok) return;
  await setStage("review");
}

const currentBlockers = () => applyBlockers({ view: S.view, dirty: false, stale: false, busy: S.reviewing, applying: S.applying, uncertain: applies.uncertain, op: S.op?.label });

/** A NEW Apply of the shown review (refused while an earlier save's outcome is unknown). */
async function applySave() {
  if (!(await flushTyped()).ok) return;
  const pv = S.view?.preview;
  if (!pv || currentBlockers().length) return;
  const t = drafts.ticket(ctxKey());
  const p = applies.begin({
    proposalId: pv.proposal_id, definition: pv.kind === "model" ? undefined : pv.definition, gen: drafts.gen, seq: t.seq,
    body: { ...auth(), expected_revision: pv.base_revision, candidate_hash: pv.candidate_hash },
  });
  if (!p) return;
  p.ctx = ctxKey();
  S.applying = true;
  render();
  const res = await queueDraft(() => api("/api/study/apply", p.body)); // edits made meanwhile follow the save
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
    banner("<b>No response from the server.</b> The save outcome is unknown.", "warn");
    render();
    workspace?.refreshProps();
    return;
  }
  applies.settle();
  const editedDuringSave = drafts.gen !== p.gen;
  if (p.ctx !== ctxKey()) { render(); return; } // another study or lease is shown now
  if (!res.ok) {
    render();
    handleError(res, "Approve and save");
    return;
  }
  S.lastApply = res.data;
  newContext();
  dropNative();
  S.saved = null;
  assistant.captureEvidence(`${revName(res.data.revision)} was saved`); // the session record, before it can be replaced
  assistant.expire(`${revName(res.data.revision)} was saved`);
  applyView(res.data);
  const planned = S.view.plan && !S.view.plan.empty ? ` <span data-testid="sx-plan-here">Your plan is here. Choose what to share for the next request.</span> ${btn("plan-share", "Choose what to share", { cls: "link", id: "sx-plan-share" })}` : "";
  if (S.inspector.open) history.load();
  banner(`<b data-testid="sx-saved-banner">Saved ${revName(res.data.revision)}.</b>${planned} No analysis was started.${editedDuringSave ? " Edits you made during the save are kept as an unsaved draft." : ""}`, "ok");
}

/** From the save message: a new session, and the choices open. Nothing is ticked or shared. */
async function choosePlanSharing() {
  S.wantOpen = true;
  await setStage(TABS[S.stage].includes("assistant") ? S.stage : "define", { tab: "assistant" });
  if (S.chat.expired) await assistant.freshConversation();
  render();
  document.querySelector('[data-testid="sx-grants"] input:not(:disabled)')?.focus();
}

/** The stored results behind a kept reading, in Evaluate. */
async function showReading(ids) {
  S.tabs.evaluate = "results";
  setPair({ baseline: ids[0], comparison: ids[1] || "" });
  await setStage("evaluate");
}

/** Re-read the server's view (after a change of the draft); ordered like any reply. */
async function refreshState() {
  const t = drafts.ticket(ctxKey());
  const res = await api("/api/study/state", auth());
  if (!drafts.accept(t, ctxKey()) || !res.ok) return;
  applyView(res.data);
}

async function discard() {
  if (locked() || !S.view) return;
  const rev = S.view.study.saved_revision;
  const sure = await ask({ title: "Discard the draft?", html: `<p>All unsaved changes are removed. ${rev ? `Saved ${revName(rev)} is not affected.` : "The study becomes blank again."} This cannot be undone.</p>`, actions: [["keep", "Keep my draft", "p"], ["discard", "Discard draft"]] });
  if (sure !== "discard" || locked()) return;
  const pv = S.view?.preview;
  newContext();
  const t = drafts.ticket(ctxKey());
  beginOp("discard", "Discarding the draft", t);
  const res = await queueDraft(() => api("/api/study/discard", { ...auth(), proposal_id: pv?.proposal_id, draft_seq: t.seq }));
  const mine = drafts.accept(t, ctxKey());
  endOp(t);
  if (!mine) { render(); return; } // a newer action or another study owns the screen now
  if (!res.ok) {
    if (["stale_discard", "stale_draft"].includes(res.data?.error_code)) {
      banner("That review was already replaced. The current draft was kept.", "info");
      return refreshState();
    }
    render();
    return handleError(res, "Discard");
  }
  dropNative();
  applyView(res.data);
  S.lastIssues = [];
  banner(`Draft discarded. ${res.data.study.saved_revision ? `Showing saved ${revName(res.data.study.saved_revision)}.` : "The study is blank again."}`);
}

async function reconcile() {
  const t = drafts.ticket(ctxKey());
  const res = await api("/api/study/reconcile", auth());
  if (!drafts.latest(t)) return;
  if (!res.ok) return handleError(res, "Reconcile");
  applyView(res.data);
  banner(`The study on disk is at saved ${revName(res.data.study.saved_revision)}.`, "ok");
}

// ------------------------------------------------------------------ assistant actions on the draft
/** Take the mesh, prepared run and jobs an assistant request changed; never the owner's draft. */
async function refreshNative() {
  const ctx = ctxKey(), gen = drafts.gen;
  const res = await api("/api/study/state", auth());
  if (!res.ok || ctx !== ctxKey() || gen !== drafts.gen || !cleanSaved()) return;
  S.view = { ...S.view, inspection: res.data.inspection, run_plan: res.data.run_plan, jobs: res.data.jobs };
  if (S.view.inspection?.current?.operation_id !== S.mesh.op) S.mesh = { op: null, data: null, busy: false, error: null };
  if (S.stage === "inspect") loadMesh();
}

/**
 * The application's own preview of one fresh proposal (never an owner decision). Editing
 * stays possible meanwhile: a change makes the reply stale, and the owner's draft wins.
 */
async function autoPreview(ticket, item) {
  const apid = item.proposals[0].proposal_id;
  S.autoPending = true;
  render();
  const res = await api("/api/study/adopt", { ...auth(), conversation_id: S.chat.conv, proposal_id: apid, draft_seq: ticket.seq, auto: true });
  S.autoPending = false;
  if (!drafts.accept(ticket, ctxKey())) {
    item.note = "You changed the draft while the proposal was being prepared. Your draft was kept.";
    return;
  }
  if (!res.ok) { item.note = res.data.error; return; }
  applyView(res.data);
  if (S.view.preview) setStage("review");
}

/** An explicit owner choice; it names the review it replaces, so a newer one is never lost. */
async function adopt(apid, { onNewer = false } = {}) {
  if (locked() || !(await flushTyped()).ok) return;
  const expected = S.view?.preview?.proposal_id ?? null;
  const conversation = assistant.conversationOf(apid);
  newContext();
  const t = drafts.ticket(ctxKey());
  beginOp("adopt", "Putting the proposal into your draft", t);
  const res = await queueDraft(() => api("/api/study/adopt", { ...auth(), conversation_id: conversation, proposal_id: apid, draft_seq: t.seq, expected_review: expected, ...(onNewer ? { on_newer_draft: true } : {}) }));
  const mine = drafts.accept(t, ctxKey());
  endOp(t);
  if (!mine) { render(); return; }
  if (!res.ok) {
    render();
    if (res.data?.error_code === "stale_draft") return banner("A newer edit was already sent, so your draft was kept.", "info");
    if (res.data?.error_code === "review_changed") { banner(esc(res.data.error), "info"); return refreshState(); }
    if (res.data?.error_code === "draft_changed" && !onNewer) {
      const go = await ask({ title: "Your draft changed", html: `<p>${esc(res.data.error)}</p><p>The proposed changes can be applied on top of your newer draft. You can undo them as one step.</p>`, actions: [["keep", "Keep my draft", "p"], ["apply", "Apply on my newer draft"]] });
      return go === "apply" ? adopt(apid, { onNewer: true }) : undefined;
    }
    return handleError(res, "Use in my draft");
  }
  dropNative();
  applyView(res.data);
  if (S.view.preview) setStage("review");
}

/** The page follows what the assistant showed (the caller checked that the owner stayed put). */
function follow(result) {
  if (result.address) return goTo(result.address);
  if (result.stage) return setStage(result.stage);
  if (result.run_id) {
    S.tabs.evaluate = "results";
    setPair({ baseline: result.run_id }, { settled: false });
    setStage("evaluate").then(() => waitResults()).then(() => showRuns(result));
  }
}
const waitResults = () => new Promise((resolve) => { const tick = () => (S.evaluate.busy ? setTimeout(tick, 60) : resolve()); tick(); });

const assistant = createAssistant({
  S, api, drafts, auth, ctxKey, handleError, banner, render: () => render(), cleanSaved, unsaved, autoPreview, refreshNative, follow, download, setPair, refreshStatus: () => link.refresh(),
  plan: () => plan, history: () => history,
});
const history = createHistory({ S, studyApi, handleError, renderInspector: () => assistant.renderInspector(), loadInspector: () => assistant.loadInspector() });
const plan = createPlan({ S, api, studyApi, banner, history, render: () => render(), orderOf: (runs) => sharedSelection(runs, S.evaluate.picks, S.view?.runs).order });
const link = createConnection({ S, api, $, assistant, render: () => render(), powers: () => (S.chat.scope?.sent || []).join("; ") || "your messages and what you allowed" });

// ------------------------------------------------------------------ rendering
/** Replace markup only when it changed, so a click is never lost to a re-render. */
function setHtml(el, html) {
  if (el.sxHtml === html && el.innerHTML !== "") return;
  el.sxHtml = html;
  el.innerHTML = html;
}

/** Re-render while keeping keyboard focus and caret in the same form control. */
function withFocus(fn) {
  const a = document.activeElement;
  const id = a?.getAttribute?.("data-testid") || a?.id;
  const caret = a && typeof a.selectionStart === "number" ? [a.selectionStart, a.selectionEnd] : null;
  const pane = a?.closest?.("section, aside, nav, dialog")?.id;
  fn();
  if (!id || a.isConnected) return;
  const q = `[data-testid="${CSS.escape(id)}"], #${CSS.escape(id)}`;
  const again = (pane && document.querySelector(`#${pane} :is(${q})`)) || document.querySelector(q);
  if (!again) return;
  again.focus({ preventScroll: true });
  if (caret && typeof again.setSelectionRange === "function") { try { again.setSelectionRange(...caret); } catch { /* not a text control */ } }
}

let rendering = false;
function render() {
  if (rendering) return;
  rendering = true;
  try { withFocus(renderAll); } finally { rendering = false; }
}

function renderAll() {
  renderBanner();
  renderHeader();
  setHtml($("sx-stages"), stageNav(stageInfo(facts()), S.stage));
  renderLeft();
  renderPanels();
  renderCenter();
  renderRecovery();
  renderStrip();
  renderActions();
  if (S.inspector.open) assistant.renderInspector();
}

const facts = () => ({ view: S.view, dirty: false, busy: S.reviewing, uncertain: applies.uncertain, handoff: S.handoff });

const isDraft = (v) => hasUnsaved({ view: v });
/** The draft chip stands before this one: "Unsaved draft", "Saved Rev1", "Rev1 remains solved". */
function headerRev(v) {
  const rev = v.study.saved_revision;
  if (!rev) return `${revName(rev)} · ${isDraft(v) ? "Nothing saved yet" : "Blank study"}`;
  return `Saved ${revName(rev)}`;
}

function renderHeader() {
  const v = S.view;
  const title = v ? v.study.title : S.handoff ? S.handoff.title : "No study open";
  $("sx-title").textContent = title;
  $("sx-title").title = title;
  const chip = (id, x) => { const el = $(id); el.hidden = !x?.text; el.className = `sx-chip ${x?.tone || ""}`; el.textContent = x?.text || ""; };
  chip("sx-access", v ? S.leaseLost ? { text: "Read-only here", tone: "bad" } : { text: "Editing here", tone: "ok" } : S.handoff ? { text: "Closed", tone: "none" } : null);
  chip("sx-rev", v || S.handoff ? { text: v ? headerRev(v) : `Saved ${revName(S.handoff.external_solve.revision)}`, tone: "none" } : null);
  $("sx-rev").title = v && !v.study.saved_revision ? REV0_NOTE : "";
  chip("sx-draft", v ? draftStatus(facts()) : null);
  chip("sx-state", v ? { ...solutionStatus(v), ...(isDraft(v) && solutionStatus(v).word === "solved" ? { text: `${revName(v.study.saved_revision)} remains solved` } : {}) } : null);
  $("sx-close").hidden = !v || S.leaseLost;
  $("sx-menu").hidden = !v;
  const mode = modeText(S.status);
  $("sx-mode").textContent = mode.text;
  $("sx-mode").title = `${mode.title} Open the connection.`;
}

function renderLeft() {
  const v = S.view;
  $("sx-tree").hidden = !v;
  $("sx-none").hidden = !!v;
  if (v) workspace?.status();
  // the Explorer always describes the model being edited, also while a stored run is on the canvas
  const rev = v?.study?.saved_revision, now = $("sx-now");
  now.hidden = !v;
  now.textContent = !v ? "" : v.native?.dirty || v.preview ? `Draft on ${revName(rev)}` : rev ? `Current model · ${revName(rev)}` : `${revName(rev)} · Blank study`;
  now.title = v ? "The Explorer and Properties describe this model" : "";
  setHtml($("sx-history"), v ? historyHtml({ view: v, selected: workspace?.selected, shut: !!S.collapsed.history, variants: { ...S.variants, readOnly: !!readOnly() } }) : "");
  setHtml($("sx-selection-body"), v ? selectionHtml({ view: v, model: S.model, selected: workspace?.selected, entity: workspace?.entity }) : "");
}

const tabNow = () => (TABS[S.stage].includes(S.tabs[S.stage]) ? S.tabs[S.stage] : TABS[S.stage][0]);

function renderPanels() {
  const v = S.view;
  const tab = tabNow();
  const tabs = v ? TABS[S.stage] : [];
  $("sx-tabs").hidden = tabs.length < 2;
  setHtml($("sx-tabs"), tabs.map((t) => `<button type="button" role="tab" data-sx-tab="${t}" data-testid="sx-tab-${t}" class="${t === tab ? "sel" : ""}" aria-selected="${t === tab}">${TAB_TEXT[t]}</button>`).join(""));
  const show = (id, on) => { $(id).hidden = !on; return on; };
  const blank = !!v && !!S.model && !S.model.drawing?.surfaces?.length && !S.model.dirty;
  if (show("sx-define", (S.stage === "define" && tab === "props" && blank) || (!v && S.stage === "define"))) {
    setHtml($("sx-define"), v ? startsHtml(!!readOnly()) : '<div class="sx-card"><h3>No study open</h3><p>Open or create a study from Studies.</p></div>');
  }
  show("sx-props", !!v && tab === "props");
  if (show("sx-plan", !!v && tab === "assistant")) { keepOpen("sx-plan", () => setHtml($("sx-plan"), plan.html())); plan.loadContext(); }
  if (show("sx-assistant", !!v && tab === "assistant")) assistant.render();
  if (show("sx-inspect", S.stage === "inspect" && tab === "mesh" && !!v)) {
    const hold = S.leaseLost ? "Editing moved to another tab, so no mesh can be generated here." : applies.uncertain ? "The outcome of your save is unknown. Check it before generating a mesh." : v.study.needs_reconcile ? "The last save is not confirmed on disk. Reconcile it before generating a mesh." : "";
    keepOpen("sx-inspect", () => setHtml($("sx-inspect"), meshPanelHtml({ view: v, plan: S.model?.mesh_plan, saved: { ...S.mesh, hold }, preview: S.draftMesh, quality: S.quality, cleared: S.clearedMesh })));
  }
  if (show("sx-review", S.stage === "review")) {
    keepOpen("sx-review", () => setHtml($("sx-review"), v ? reviewPanelHtml({ view: v, updating: S.reviewing, blockers: currentBlockers(), issues: S.lastIssues || [], lastApply: S.lastApply }) : ""));
  }
  if (show("sx-solve", S.stage === "solve" && (tab === "run" || !v))) {
    keepOpen("sx-solve", () => setHtml($("sx-solve"), solveHtml({ view: v, handoff: S.handoff, unsaved: unsaved() || applies.uncertain, copied: S.copied, refreshed: S.refreshed, run: S.run, stored: S.stored, readOnly: limitsOff() })));
  }
  const results = S.stage === "evaluate" && tab === "results" && !!v;
  if (show("sx-evaluate", S.stage === "evaluate" && tab === "results")) {
    const E = S.evaluate;
    const out = (E.results?.runs || []).filter((r) => !r.eligible);
    setHtml($("sx-eval-note"), !v ? '<div class="sx-card"><h3>No study open</h3></div>'
      : E.busy ? '<div class="sx-card" role="status">Reading stored results…</div>'
        : E.error ? `<div class="sx-card" data-testid="sx-eval-error"><h3>Stored results could not be read</h3><p>${esc(E.error)}</p><p>The solution status of this study is not confirmed until a read succeeds. Nothing was changed.</p>${btn("refresh-results", "Read again")}</div>`
          : `${outdatedHtml(S.changes)}${E.results && !E.results.runs.some((r) => r.eligible) ? '<div class="sx-card" data-testid="sx-eval-none">${out.length ? "No run of this study has usable results now." : "There is no verified result yet. Solve a saved revision first."}</div>' : ""}${out.length ? `<details class="sx-card" data-testid="sx-excluded"${out.length === E.results.runs.length ? " open" : ""}><summary>${out.length} run${out.length === 1 ? "" : "s"} not available</summary><ul class="sx-plain">${out.map((r) => `<li><b>${r.revision != null ? revName(r.revision) : "No revision"}</b> ${mono(r.run_id)} · ${esc(r.binding)} · recorded ${esc(r.lifecycle)}${evidenceHtml(r.reasons)}</li>`).join("")}</ul></details>` : ""}`);
    $("sx-eval").hidden = !E.results;
  }
  $("sx-lower").hidden = !results || !S.evaluate.results;
  $("sx-center").classList.toggle("evaluate", results);
}

/** Keep the owner's opened details open across a re-render of one panel. */
function keepOpen(id, fn) {
  const name = (d) => d.dataset.testid || d.querySelector("summary")?.textContent;
  const open = new Set([...$(id).querySelectorAll("details")].filter((d) => d.open).map(name));
  fn();
  for (const d of $(id).querySelectorAll("details")) if (open.has(name(d))) d.open = true;
}

/** Which model drawing the canvas shows in this stage, and which mesh. */
function syncCanvas() {
  if (!workspace || !S.view) return;
  const v = S.view, rev = v.study.saved_revision, dirty = !!v.native?.dirty;
  workspace.setStage(S.stage, v.preview?.touched || [], v.preview?.before || null);
  let drawing = S.model?.drawing || null;
  if (S.stage === "solve" && dirty) drawing = S.saved?.drawing || null;
  if (S.stage === "evaluate") {
    const first = evalRuns().find((r) => r.run_id === shownRunIds[0]);
    drawing = !first || first.revision !== rev ? null : dirty ? S.saved?.drawing || null : drawing;
  }
  if (S.stage !== "evaluate") workspace.setMesh(S.stage === "inspect" ? inspectMesh()?.drawn || null : null);
  else workspace.setMesh(null);
  workspace.setDrawing(drawing);
  // cells colored by the chosen quality measure (Inspect only; Evaluate draws its own fields)
  const colored = S.stage === "inspect" && S.quality ? qualityField(inspectMesh()?.drawn, S.quality) : null;
  const key = colored ? `${S.quality}|${inspectMesh().general?.mesh_id || S.mesh.op}|${drafts.gen}` : "";
  if (key !== qualityShown) { workspace.canvas.setField(colored); qualityShown = key; }
}

function renderCenter() {
  const v = S.view;
  const empty = $("sx-empty");
  const blank = !!v && !!S.model && !S.model.drawing?.surfaces?.length && !S.model.drawing?.construction?.length;
  empty.hidden = !!v && !blank;
  empty.textContent = v ? "The geometry appears here once you create it." : S.handoff ? "Open the study again to see its model." : "Open or create a study from Studies.";
  $("sx-toolrow").hidden = !v;
  if (!v) { setHtml($("sx-view-label"), v ? "" : S.handoff ? "Study closed" : "No study open"); return; }
  syncCanvas();
  setHtml($("sx-view-label"), viewLabel());
}

function viewLabel() {
  const v = S.view, rev = v.study.saved_revision, dirty = !!v.native?.dirty;
  if (S.stage === "evaluate") {
    const shown = evalRuns().filter((r) => shownRunIds.includes(r.run_id));
    if (!shown.length) return '<span class="sub" data-testid="sx-view-source">No stored result is shown.</span>';
    const other = shown.every((r) => r.revision !== rev);
    return `<b class="sx-tag wide ${other ? "hist" : "saved"}" data-testid="sx-view-mesh" title="Stored results of ${shown.map((r) => `${revName(r.revision)}`).join(" and ")}; the values and the shape are those of that run">${esc(resultTitle || `Stored results of ${shown.map((r) => `${revName(r.revision)}`).join(" and ")}`)}</b>${other ? ` <span class="sub" data-testid="sx-view-current">Viewing ${shown.map((r) => revName(r.revision)).join(" and ")} results · Current model: ${revName(rev)}, ${v.study.model_state === "solved" ? "solved" : "unsolved"}</span>` : ""}`;
  }
  if (S.stage === "inspect" && inspectMesh()) {
    return dirty || v.preview ? '<b class="sx-tag prop" data-testid="sx-view-mesh">Draft preview mesh · not used by a run</b>'
      : `<b class="sx-tag saved" data-testid="sx-view-mesh">${esc(sourceLabel({ kind: "inspection", revision: rev }, v))}</b>`;
  }
  if (S.stage === "solve") return `<span class="sx-tag saved" data-testid="sx-view-saved">Saved ${revName(rev)}</span>`;
  const line = revisionLine(v, { dirty }), draft = dirty || v.preview;
  return `<span class="sx-tag ${draft ? "prop" : rev ? "saved" : ""}" data-testid="${draft ? "sx-view-proposed" : rev ? "sx-view-saved" : "sx-view-blank"}">${esc(line)}</span>`;
}

/**
 * 3A.1 correction (C3) and 3A.2: recovery belongs to the pending operation. It stays on
 * every stage until settled, whatever happens to the notice above.
 */
function renderRecovery() {
  const el = $("sx-recovery");
  let html = "", id = "sx-recovery-text";
  if (applies.uncertain) html = `<b>The outcome of your save is unknown.</b> Editing is paused. Checking re-sends the same save; it is never saved twice. ${btn("save-status", "Check save status", { cls: "p", id: "sx-save-status", attrs: S.applying ? "disabled" : "" })}`;
  else if (S.view?.study?.needs_reconcile) html = `<b>The last save could not be confirmed on disk.</b> ${btn("reconcile", "Reconcile", { cls: "p", id: "sx-reconcile" })}`;
  else if (S.leaseLost) html = `<b>Editing moved to another tab.</b> This view is read-only and unsaved changes here cannot be saved. ${btn("retake", "Transfer editing back…", { id: "sx-retake" })}`;
  else if (S.run.submit && !S.run.busy) html = `<b>It is not known whether the job started.</b> Checking sends the same decision again; it can never start twice. ${btn("run", "Check run status", { cls: "p", id: "sx-run-check" })}`;
  else if (S.op) { html = `${esc(S.op.label)}. Editing is paused until the server answers.`; id = "sx-op-pending"; }
  else if (S.view?.native?.recovery) { html = recoveryHtml(S.view.native.recovery, S.recovering); id = "sx-draft-recovery"; }
  const lost = html ? null : missingFile(S.view && !readOnly() ? S.model : null);
  if (lost) { html = `<b>A file this model reads is missing: ${esc(lost.file)}.</b> Choose it again to go on. ${btn("relink", "Choose the file…", { cls: "p", id: "sx-relink", attrs: `data-address="${esc(lost.address)}"` })}`; id = "sx-missing-file"; }
  el.hidden = !html;
  setHtml(el, html ? `<span role="status" data-testid="${id}">${html}</span>` : "");
}

/** The one application-owned status of the draft; the decision itself is in Review. */
function renderStrip() {
  const el = $("sx-status-strip");
  const v = S.view;
  let html = "";
  if (v && !S.leaseLost && !applies.uncertain && ["define", "inspect"].includes(S.stage)) {
    if (activeJob(v)) html = `${revName(v.jobs.job.revision)} is running. Editing waits until it finishes. ${btn("stage-solve", "Open Solve", { cls: "link" })}`;
    else if (S.autoPending) html = "Checking the proposal…";
    else if (v.preview?.unchanged) html = `The draft matches saved ${revName(v.study.saved_revision)}.`;
    else if (v.preview) html = `<b>${v.preview.blocking ? "Draft needs attention" : "Draft ready for review"}</b> · Unsaved · Based on ${revName(v.preview.base_revision)} ${btn("stage-review", "Open review", { cls: "link", id: "sx-open-review" })}`;
    else if (v.native?.dirty) html = `<b>Unsaved changes</b> on ${revName(v.study.saved_revision)}${S.model?.errors ? ` · ${esc(S.model.errors)} item(s) still open` : ""}`;
  }
  el.hidden = !html;
  setHtml(el, html);
}

/** The current stage's actions stay in view below the one scrolling panel. */
function renderActions() {
  const v = S.view;
  const el = $("sx-actions");
  const off = (x) => (x ? "disabled" : "");
  if (v && tabNow() === "assistant" && S.stage !== "review") { assistant.renderComposer(); return; }
  let html = "";
  if (!v && !(S.stage === "solve" && S.handoff)) html = btn("studies", "Open Studies", { cls: "p" });
  else if (S.stage === "define") html = `${v.native?.dirty || v.preview ? btn("discard", "Discard draft", { id: "sx-discard", attrs: off(locked() || S.leaseLost) }) : v.study.saved_revision ? btn("stage-solve", "Go to Solve") : ""}${btn("preview", "Review changes", { cls: "p", id: "sx-preview", attrs: off(locked() || S.leaseLost || !(v.native?.dirty || v.preview)) })}`;
  else if (S.stage === "inspect") html = v.preview || v.native?.dirty ? btn("preview", "Review changes", { cls: "p", id: "sx-preview" }) : `${btn("stage-define", "Edit in Define")}${v.study.saved_revision ? btn("stage-solve", "Go to Solve", { cls: "p" }) : ""}`;
  else if (S.stage === "review" && v.preview) {
    html = `${btn("discard", "Discard draft", { id: "sx-discard", attrs: off(locked() || S.applying || S.leaseLost) })}${btn("stage-edit", "Back to editing", { id: "sx-edit" })}${btn("apply", S.applying ? "Saving…" : `Approve and save ${revName(v.preview.base_revision + 1)}`, { cls: "p", id: "sx-apply", attrs: off(currentBlockers().length || S.leaseLost) })}`;
  } else if (S.stage === "review") html = `${btn("stage-edit", "Go to Define")}${v.study.saved_revision && !v.native?.dirty ? btn("stage-solve", "Go to Solve", { cls: "p" }) : ""}`;
  else if (S.stage === "solve" && v) html = solveActions(v);
  else if (S.stage === "solve") html = `${btn("refresh-handoff", "Refresh", { id: "sx-refresh" })}${btn("open-after", `Open ${esc(S.handoff.title)}`, { cls: "p sx-elide", id: "sx-open-after" })}`;
  else if (S.stage === "evaluate") html = btn("stage-define", "Prepare a new revision");
  el.dataset.kind = "buttons";
  setHtml(el, html);
}

/** Solve's own actions: authorize, cancel, look at the result. */
function solveActions(v) {
  const off = (x) => (x ? "disabled" : ""), job = activeJob(v), rev = v.study.saved_revision;
  if (unconfirmedCurrent(v)) return btn("stage-evaluate", "Go to Evaluate", { cls: "p" });
  if (job) return btn("cancel-run", job.phase === "cancelling" ? "Stopping…" : "Cancel job", { id: "sx-cancel-run", attrs: off(S.run.busy || S.leaseLost || job.phase !== "active" && job.phase !== "queued") });
  if (v.study.model_state === "solved") return btn("view-results", "View results", { cls: "p", id: "sx-view-results" });
  if (!v.external_solve?.eligible) return btn("stage-define", "Go to Define");
  if (S.run.submit) return S.run.busy ? btn("run", "Starting…", { cls: "p", id: "sx-run", attrs: "disabled" }) : "";
  if (S.run.error) return btn("prepare", "Check again", { cls: "p", id: "sx-prepare", attrs: off(S.run.busy || S.leaseLost) });
  return btn("run", `Run ${revName(rev)}`, { cls: "p", id: "sx-run", attrs: off(!v.run_plan?.ready || S.run.busy || !cleanSaved()) });
}

function renderBanner() {
  const el = $("sx-banner");
  el.hidden = !S.notice;
  el.className = `sx-banner ${S.notice?.kind || ""}`;
  setHtml(el, S.notice ? `<span class="grow">${S.notice.html}</span><button type="button" class="plain" data-sx-act="dismiss" aria-label="Dismiss">✕</button>` : "");
}

// ------------------------------------------------------------------ events
function wire() {
  document.body.addEventListener("click", (ev) => {
    const act = ev.target.closest("[data-sx-act]");
    if (act) {
      const a = act.dataset.sxAct;
      if (a === "connection" || a.startsWith("conn-")) { link.act(a, act.dataset); return; }
      if (plan.act[a]) { plan.act[a](act.dataset); return; }
      if (history.act[a]) { history.act[a](act.dataset); return; }
      if (a.startsWith("stage-")) {
        if (a === "stage-edit") setStage("define", { tab: "props" });
        else setStage(a.slice(6));
        return;
      }
      ({
        create: createStudy, apply: applySave, discard, preview: openReview, send: assistant.send, reconcile,
        "save-status": saveStatus, studies: openStudies, dismiss: () => banner(null),
        "open-study": () => openStudy(act.dataset.key, act.dataset.how),
        retake: () => openStudy(S.view.study.study_key, "transfer"),
        "close-solve": () => closeStudy({ forSolve: true }), "copy-command": copyCommand,
        "refresh-handoff": refreshHandoff, "open-after": openAfterSolve,
        "refresh-results": () => loadResults(),
        mesh: generateMesh, "draft-mesh": draftMesh, worst: () => locateWorst(act.dataset.measure), run: runNow, "cancel-run": cancelRun, "view-results": viewResults,
        "limits-edit": () => editLimits(true), "limits-cancel": () => editLimits(false), "limits-save": saveLimits,
        prepare: () => { S.run.error = null; preparePlan(); render(); },
        goto: () => goTo(act.dataset.address),
        restore: () => restoreRevision(act.dataset.revision),
        "clear-recent": () => { try { localStorage.setItem(RECENT, String(Date.now() / 1000)); } catch { /* storage unavailable: nothing to remember */ } return openStudies(); },
        "clear-mesh": () => clearMesh("saved"), "clear-preview": () => clearMesh("preview"),
        "stored-steps": () => readStored(act.dataset.run),
        "variant-saved": () => keepVariant("saved"), "variant-draft": () => keepVariant("draft"), "variant-open": () => openVariant(act.dataset.name),
        "recover-continue": () => recover("continue"), "recover-discard": () => recover("discard"),
        "start-geometry": () => goTo("add:geometry"), "start-example": () => openFiles("new"), "start-import": importChoice,
        "start-assistant": async () => { await setStage("define", { tab: "assistant" }); $("sx-ask")?.focus(); },
        "files-new": () => openFiles("new"), "files-cad": () => openFiles("cad"), "files-export": () => openFiles("export"), "files-copy": () => openFiles("copy"),
        "tool-materials": () => openTool("materials"), "tool-htc": () => openTool("htc"), "tool-units": () => openTool("units"), "tool-summary": () => openTool("summary"), relink: () => openRelink(toolDialog(), panelContext(closeTool), act.dataset.address),
        adopt: () => adopt(act.dataset.apid), "keep-draft": () => assistant.keepDraft(act.dataset.apid),
        "compare-draft": () => { for (const m of S.chat.items) if ((m.proposals || []).some((p) => p.proposal_id === act.dataset.apid)) { m.compare = act.dataset.apid; m.kept = false; } render(); },
        "request-once": () => assistant.answerRequest(true), "request-session": () => assistant.answerRequest(false), "request-decline": assistant.decline,
        "assistant-export": () => assistant.assistantExport(act.dataset.index),
        "inspector-close": () => { S.inspector.open = false; assistant.renderInspector(); $("sx-inspector-btn").focus(); },
        records: () => assistant.loadRecords(act.dataset.rid),
        "export-json": () => assistant.downloadExport("json"), "export-md": () => assistant.downloadExport("md"),
        "captured-json": () => assistant.captured("json", act.dataset.k), "captured-md": () => assistant.captured("md", act.dataset.k),
        "fresh-chat": assistant.freshConversation, allow: assistant.allowSelected, revoke: () => assistant.endPermission(), "stop-assistant": () => assistant.endPermission("you stopped the assistant"),
        "plan-share": choosePlanSharing, "plan-reading": () => showReading(act.dataset.runs.split(",")),
        "change-grants": async () => { if (await assistant.endPermission("you changed its permission")) await assistant.freshConversation(); },
      })[a]?.();
      return;
    }
    const callBtn = ev.target.closest("[data-insp-action='select-call']");
    if (callBtn) { S.inspector.call = Number(callBtn.dataset.call); assistant.renderInspector(); return; }
    const stage = ev.target.closest("[data-sx-stage]");
    if (stage) { setStage(stage.dataset.sxStage); return; }
    const grp = ev.target.closest("[data-sx-group]");
    if (grp && grp.dataset.sxGroup === "variants") { S.variants.shut = !S.variants.shut; render(); return; }
    if (grp) { S.collapsed[grp.dataset.sxGroup] = !S.collapsed[grp.dataset.sxGroup]; render(); return; }
    const sel = ev.target.closest("[data-sx-sel]");
    if (sel) { workspace?.select(sel.dataset.sxSel); return; }
    const tab = ev.target.closest("[data-sx-tab]");
    if (tab) {
      S.tabs[S.stage] = tab.dataset.sxTab;
      render();
      if (tab.dataset.sxTab === "props") workspace?.showProps();
    }
  });
  $("sx-issues").addEventListener("click", async () => {
    await setStage("define", { tab: "props" });
    workspace?.showIssues();
    render();
  });
  document.body.addEventListener("input", (ev) => {
    if (ev.target.id === "sx-ask") S.askText = ev.target.value;
    if (ev.target.dataset.sxPlan) plan.typed(ev.target.dataset.sxPlan, ev.target.value);
    if (ev.target.dataset.sxLimit && S.run.limits?.edit) S.run.limits.edit[ev.target.dataset.sxLimit] = ev.target.value;
    if (ev.target.dataset.sxVariantName !== undefined) S.variants.name = ev.target.value;
  });
  document.body.addEventListener("change", (ev) => {
    const t = ev.target;
    if (t.dataset.sxPlanUse) { plan.choose(t.dataset.sxPlanUse, t.checked); return; }
    if (t.dataset.sxHist) { history.change(t.dataset.sxHist, t); return; }
    if (t.dataset.sxGrant) {
      const k = t.dataset.sxGrant;
      if (k.startsWith("run:")) S.want.runs = t.checked ? [...S.want.runs, k.slice(4)].slice(0, 2) : S.want.runs.filter((id) => id !== k.slice(4));
      else S.want[k] = t.checked; // selecting grants nothing
      render();
      document.querySelector(`[data-sx-grant="${k}"]`)?.focus();
      return;
    }
    if (t.dataset.sxStoredStep !== undefined && S.stored) { readStored(S.stored.run_id, Number(t.value)); return; }
    if (t.dataset.sxQuality !== undefined) { S.quality = t.value; render(); return; }
    if (t.dataset.sxContinue !== undefined) {
      S.run = { ...S.run, from: t.value, error: null };
      if (S.view) S.view.run_plan = null;
      plans.next("");
      S.run.busy = false;
      render();
      preparePlan();
    }
  });
  document.body.addEventListener("keydown", (ev) => {
    if (ev.target.dataset?.sxLimit && ev.key === "Enter") { ev.preventDefault(); saveLimits(); return; }
    if (ev.target.id === "sx-ask" && ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) assistant.send();
    const typing = ev.target.closest?.("input, textarea, select, dialog");
    const key = ev.key.toLowerCase();
    if (key === "escape") closeMenus();
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && !ev.shiftKey && (key === "s" || key === "o")) {
      ev.preventDefault();
      if (!ev.repeat) shortcut(key);
      return;
    }
    if (!typing && (ev.ctrlKey || ev.metaKey) && (key === "z" || key === "y") && S.view && ["define", "inspect", "review"].includes(S.stage)) {
      ev.preventDefault();
      history_(key === "y" || ev.shiftKey ? "redo" : "undo");
    }
  });
  document.addEventListener("click", (ev) => closeMenus(ev.target));
  window.addEventListener("beforeunload", (ev) => { if (unsaved() || applies.uncertain || workspace?.pending()) ev.preventDefault(); });
  window.addEventListener("pagehide", stashTab);
  window.addEventListener("pageshow", (ev) => { if (ev.persisted) takeStash(); });
  $("sx-studies").addEventListener("click", openStudies);
  $("sx-close").addEventListener("click", () => closeStudy());
  $("sx-dialog-close").addEventListener("click", () => $("sx-dialog").close());
  $("sx-tool-close").addEventListener("click", closeTool);
  $("sx-tool").addEventListener("close", () => render());
  $("sx-inspector-btn").addEventListener("click", () => { S.inspector.open = !S.inspector.open; assistant.renderInspector(); if (S.inspector.open) { assistant.loadInspector(); history.load(); } });
}

async function init() {
  wire();
  initLayout({
    root: $("sx-ws"), storageKey: "thermalfea-study-layout",
    panes: { left: $("sx-left"), center: $("sx-center"), right: $("sx-right"), selection: $("sx-selection"), splitBefore: $("sx-selection-head") },
    onResize: () => workspace?.canvas.resize(),
  });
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
  if (!res.data.returned) { applyView(res.data); banner("The server was restarted. Showing the saved study. Unfinished work, if any, is offered above.", "warn"); return true; }
  drafts.floor(Math.max(kept.seq || 0, res.data.study.draft_seq || 0));
  if (kept.chat) S.chat = kept.chat;
  applies.restore(kept.pending);
  if (applies.pending) applies.pending.ctx = `${res.data.study.handle}|${res.data.lease}`;
  S.stage = kept.stage || "define";
  S.tabs = { ...firstTabs(), ...kept.tabs };
  applyView(res.data);
  if (applies.pending) applies.pending.gen = drafts.gen;
  if (S.stage === "evaluate" && !S.evaluate.busy) loadResults();
  return true;
}

document.addEventListener("DOMContentLoaded", init);
