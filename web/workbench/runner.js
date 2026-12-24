/**
 * Investigations (2C.0.4): Configure -> Review -> Run -> Results, plus the editable AI agent
 * list. Presentation follows the approved prototype; behavior is the server's:
 * plans, consent, execution, records and the ZIP are all server-owned (RunnerService).
 *
 * Nothing here grades, ranks or interprets replies. Simulated runs are labeled as such.
 * Polling uses the request-scoped poll manager (WB-28/30) and repaints only this panel.
 */

import { renderTraceExecution } from "./inspector.js";
import { createPollManager } from "./live_poll.js";
import { renderSafeMarkdown } from "./markdown.js";
import { esc } from "./viewport.js";
import { revName } from "./rev.js";

const SUITE_SCHEMA = "thermalfea-prompt-suite/1";
const STAGES = ["Configure", "Review", "Run", "Results"];
const WALLS = {
  wall: { label: "Reference wall", desc: "Two equal 10 mm slabs · 400 → 300 K", split: 28 },
  wall_asymmetric: {
    label: "Asymmetric wall",
    desc: "15 mm + 25 mm slabs · 450 → 290 K · top edge unassigned",
    split: 20,
  },
};

// ---------------------------------------------------------------------------
// Pure helpers (unit-tested in Node)
// ---------------------------------------------------------------------------

/** Source key of a suite: "loaded" (2C.2A.1) or its built-in sample key. */
export function suiteSourceKey(s) {
  return s?.source?.kind === "loaded" ? "loaded" : s?.source?.sample_key || null;
}

/** Plain label of a plan or run source (no path; the local file label only if given). */
/**
 * WB-45: the engineering source of a new configuration: the displayed import when one is
 * loaded, otherwise the displayed supported sample, otherwise the reference wall.
 */
export function defaultSource({ loaded = false, sample = null } = {}) {
  if (loaded) return "loaded";
  return sample && Object.hasOwn(WALLS, sample) ? sample : "wall";
}

/** WB-45: question sets usable with a source ("loaded" or a wall key). */
export function compatibleSuites(suites, sourceKey) {
  return (suites || []).filter((s) =>
    sourceKey === "loaded" ? s?.source?.kind === "loaded" : s?.source?.kind === "sample",
  );
}

/** WB-45: keep the current set when it fits the source, else the first one that does. */
export function pickSuite(suites, sourceKey, currentId) {
  const ok = compatibleSuites(suites, sourceKey);
  return ok.find((s) => s.suite_id === currentId)?.suite_id || ok[0]?.suite_id || null;
}

export function sourceText(src, localLabel = null) {
  if (!src) return "—";
  if (src.kind === "loaded") {
    const kind = src.source_kind === "tfstudy" ? "Loaded study" : "Loaded model";
    const rev = src.revision != null ? ` · ${revName(src.revision)}` : "";
    return `${kind}${localLabel ? ` · ${localLabel}` : ""}${rev} · snapshot ${src.snapshot_id}`;
  }
  return WALLS[src.sample_key]?.label || src.sample_key || "—";
}

/** One prompt per non-empty line; ids P01, P02, ... (text kept exactly, minus the newline). */
export function suiteFromLines(text, { suiteId, name, sampleKey = "wall" }) {
  const lines = String(text ?? "")
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .filter((l) => l.trim());
  return {
    schema: SUITE_SCHEMA,
    suite_id: suiteId,
    name,
    source: sampleKey === "loaded" ? { kind: "loaded" } : { kind: "sample", sample_key: sampleKey },
    prompts: lines.map((t, i) => ({
      id: `P${String(i + 1).padStart(2, "0")}`,
      text: t,
      references: [],
    })),
  };
}

/** Move item `i` by `delta` (clamped); returns a new array. */
export function moveItem(list, i, delta) {
  const out = [...list];
  const j = Math.max(0, Math.min(out.length - 1, i + delta));
  if (i < 0 || i >= out.length || i === j) return out;
  const [item] = out.splice(i, 1);
  out.splice(j, 0, item);
  return out;
}

/** First unused prompt id of the form Pnn. */
export function nextPromptId(prompts) {
  const used = new Set((prompts || []).map((p) => p.id));
  for (let n = 1; n < 10000; n += 1) {
    const id = `P${String(n).padStart(2, "0")}`;
    if (!used.has(id)) return id;
  }
  return `P${Date.now()}`;
}

/** Questions = agents x repeats x questions; shared = agents x repeats; separate = total. */
export function planCounts({ profiles, prompts, repetitions, mode }) {
  const questions = profiles * prompts * repetitions;
  const conversations = profiles * repetitions * (mode === "independent" ? prompts : 1);
  return { questions, conversations };
}

/** Sum of per-profile upper bounds (provider calls and tool calls). */
export function ceilings(settingsList, prompts, repetitions) {
  let calls = 0;
  let tools = 0;
  for (const st of settingsList) {
    calls += prompts * repetitions * Number(st.max_provider_calls_per_ask || 0);
    tools += prompts * repetitions * Number(st.max_tool_calls_per_ask || 0);
  }
  return { calls, tools };
}

/** Client-side checks mirrored by the server (server remains authoritative). */
export function draftProblems(draft) {
  const out = [];
  if (!draft || !Array.isArray(draft.prompts) || !draft.prompts.length) {
    return ["Add at least one question."];
  }
  const seen = new Set();
  draft.prompts.forEach((p, i) => {
    if (!String(p.text || "").trim()) out.push(`Question ${i + 1} is empty.`);
    if (seen.has(p.id)) out.push(`Duplicate question id ${p.id}.`);
    seen.add(p.id);
  });
  return out;
}

/** Plain-language outcome label for a slot (never a quality judgment). */
/** WB-37: disjoint reply categories (answers + clarifications + incomplete = processed). */
export function resultCategories(counts) {
  const c = counts || {};
  const n = (v) => (typeof v === "number" ? v : 0);
  const clarifications = n(c.clarifications);
  const incomplete = c.incomplete ?? n(c.returned_incomplete) + n(c.failed) + n(c.interrupted);
  const answers = c.answers ?? n(c.completed) - clarifications;
  return {
    planned: n(c.planned),
    processed: c.processed ?? answers + clarifications + incomplete,
    answers,
    clarifications,
    incomplete,
    unattempted: n(c.unattempted),
  };
}

/** WB-35: an async record reply may update the view only if nothing has moved on since. */
export function isRecordReplyCurrent(ticket, current) {
  return Boolean(
    ticket &&
      current &&
      ticket.gen === current.gen &&
      ticket.runId === current.runId &&
      ticket.slot === current.slot,
  );
}

export function outcomeLabel(slot) {
  const o = typeof slot === "string" ? slot : slot?.outcome;
  if (o === "completed") {
    return slot?.status === "clarification_needed" ? "Clarification requested" : "Answer received";
  }
  return (
    {
      returned_incomplete: "Returned incomplete",
      failed: "Failed",
      interrupted: "Interrupted",
      unattempted: "Not attempted",
      running: "Running",
    }[o] || String(o || "")
  );
}

/** Strip store annotations for a portable suite file. */
export function portableSuite(s) {
  return {
    schema: SUITE_SCHEMA,
    suite_id: s.suite_id,
    revision: s.revision || 1,
    name: s.name,
    source: { ...s.source },
    prompts: (s.prompts || []).map((p) => ({
      id: p.id,
      text: p.text,
      references: [...(p.references || [])],
    })),
  };
}

/** Readable duration: "0.8 s", "42 s", "3 min 05 s". */
/**
 * WB-44: the execution path of a plan or run (server classification). Older plans without
 * `execution_path` fall back to their execution mode, and never to "live" for a non-fixture.
 */
export function runPath(entity, fallbackStatus = null) {
  const key = entity?.execution_path?.key
    || (entity?.execution_mode === "simulated" ? "offline_fixture"
      : entity?.execution_mode === "live" ? "live_openrouter"
        : fallbackStatus?.config?.execution_path?.key
          || (fallbackStatus?.config?.is_fixture ? "offline_fixture" : "unknown"));
  const by = {
    live_openrouter: { label: "Live via OpenRouter", by: "" },
    offline_fixture: { label: "Offline fixture", by: "simulated by the offline fixture" },
    simulated_test_provider: { label: "Simulated test provider", by: "simulated by the test provider" },
    unknown: { label: "Unknown transport", by: "unknown transport (not verified)" },
  };
  const info = by[key] || by.unknown;
  return { key: by[key] ? key : "unknown", ...info, simulated: key === "offline_fixture" || key === "simulated_test_provider", live: key === "live_openrouter" };
}

/** WB-44: a selected model is never credited for simulated or unverified output. */
export function attributedModel(model, path) {
  return path.live ? model : `${model} · ${path.by}`;
}

/** WB-46 package states after which status polling ends. */
export const PACKAGE_SETTLED = ["complete", "partial", "failed"];

/** WB-46: execution ended AND the package settled (mirrors the server's `terminal`). */
export function runFinished(run) {
  return Boolean(run) && run.state !== "running" && PACKAGE_SETTLED.includes(run.package?.status);
}

/**
 * WB-46: what the Results aside shows for the package. Pure, so it is unit tested.
 * @returns {{kind: string, title: string, detail: string, download: string|null}}
 */
export function packageView(run, statusError = false) {
  const pkg = run?.package || {};
  const errs = pkg.validation_errors || [];
  if (pkg.status === "complete") {
    return { kind: "complete", title: "Records ready", detail: "", download: "Download ZIP ↓" };
  }
  if (pkg.status === "partial") {
    return {
      kind: "partial",
      title: "Partial package",
      detail: `${errs.length} ${errs.length === 1 ? "limitation" : "limitations"}; the ZIP contains only the records that were published and is named …-partial.zip.`,
      download: "Download partial ZIP ↓",
    };
  }
  if (pkg.status === "failed") {
    const kept = pkg.recovery?.committed_checkpoints?.length || 0;
    return {
      kind: "failed",
      title: "No package could be prepared",
      detail: `${errs.join("; ") || "Packaging failed."} ${kept ? `${kept} committed conversation record${kept === 1 ? "" : "s"} remain` : "Any committed records remain"} in this run's folder under the runner output root on this computer.`,
      download: null,
    };
  }
  if (statusError) {
    return { kind: "status_error", title: "Status could not be refreshed", detail: "The records may already be ready. Refresh to check again.", download: null };
  }
  return { kind: "pending", title: "Preparing investigation records…", detail: "Results are shown; the download becomes available here when the package is ready.", download: null };
}

export function fmtDuration(ms) {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "—";
  if (ms < 10000) return `${(ms / 1000).toFixed(1)} s`;
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s} s`;
  return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const num2 = (n) => String(n).padStart(2, "0");

// ---------------------------------------------------------------------------
// Panel
// ---------------------------------------------------------------------------

export function initRunner({ button, dialog, body, pop, getState, api }) {
  const S = {
    stage: 0,
    suites: [],
    suiteId: "historical",
    sampleKey: null,
    agents: { initialized: false, entries: [], hidden: [] },
    selected: [],
    mode: "continuous",
    reps: 1,
    plan: null,
    run: null,
    events: [],
    trace: null,
    filter: "all",
    open: new Set(),
    msg: "",
    err: false,
    busy: false,
    catalog: null,
    catalogMsg: "",
    loaded: false,
    approveSharing: false,
    statusError: false,
    sourceChosen: false, // WB-45: an explicit source choice survives later reloads
  };
  const popBody = pop.querySelector("[data-pop-body]");
  const popTitle = pop.querySelector("[data-pop-title]");
  let popReturn = null;
  let popView = null; // { kind, slot? } for live refresh

  // --------------------------------------------------------------- server data
  const say = (m, err = false) => {
    S.msg = m;
    S.err = err;
  };
  const suite = () => S.suites.find((s) => s.suite_id === S.suiteId) || null;
  const activeProfile = () => getState().liveStatus?.active_profile || null;
  const pageSnapshot = () => getState().snapshot || null;
  const pageSample = () => pageSnapshot()?.meta?.source?.sample_key || null;
  // 2C.2A.1: a run uses the loaded import only when "Loaded model/study" is chosen with a
  // question set written for it. A run never switches between a wall and an import silently.
  const pageIsImport = () => ["tfea", "tfstudy"].includes(pageSnapshot()?.meta?.source?.kind);
  /** The import the page shows: kind, local label (shown here only), revision and handle. */
  const pageLoaded = () => {
    const snap = pageSnapshot();
    if (!pageIsImport() || !snap?.meta?.snapshot_handle) return null;
    const rev = snap.study?.revision;
    return {
      kind: snap.meta.source.kind,
      label: snap.meta.source.label || "",
      revision: Number.isInteger(rev) ? rev : null,
      handle: snap.meta.snapshot_handle,
    };
  };
  const loadedTitle = (l) => (l?.kind === "tfstudy" ? "Loaded study" : "Loaded model");
  const importWarning = () =>
    pageIsImport() && S.sampleKey !== "loaded"
      ? `<p class="inv-warn" data-testid="runner-import-warning">The Workbench is showing an imported model, but this run uses the built-in wall selected here (${esc(WALLS[S.sampleKey]?.label || S.sampleKey || "none")}). The imported model is not used and nothing from it is sent.</p>`
      : "";
  const NO_IMPORT_HELP =
    "No imported model or study is loaded. Start the Workbench with --model <file>.tfea or --study <folder>.tfstudy, then reopen Investigations. A built-in wall is never used instead.";
  const currentPath = () => runPath(S.run || S.plan || null, getState().liveStatus);
  const simulated = () => currentPath().simulated;

  /** Honest model attribution: simulated or unverified replies never credit a model. */
  function modelLabel(model, path = currentPath()) {
    return attributedModel(model, path);
  }

  function agentCards() {
    const act = activeProfile();
    const cards = [];
    if (act) {
      cards.push({ key: "active", name: "Current agent settings", sub: act.name, settings: act.settings, ok: true });
    }
    for (const p of S.agents.entries) {
      cards.push({
        key: p.profile_id,
        name: p.name,
        sub: `Saved profile v${p.revision}`,
        settings: p.settings,
        ok: p.support ? p.support.activatable !== false : true,
        profile: p,
      });
    }
    return cards;
  }
  const cardFor = (key) => agentCards().find((c) => c.key === key) || null;

  async function loadSuites(selectId = null) {
    const { ok, data } = await api("/api/live/runner/suites", {});
    if (!ok) return say(data?.error || "Could not load question sets.", true);
    S.suites = data.suites || [];
    // WB-45: the source is chosen first; only sets compatible with it are offered.
    if (!S.sampleKey) S.sampleKey = defaultSource({ loaded: Boolean(pageLoaded()), sample: pageSample() });
    S.suiteId = pickSuite(S.suites, S.sampleKey, selectId || S.suiteId);
    return null;
  }

  async function loadAgents() {
    const { ok, data } = await api("/api/live/runner/agents", {});
    if (!ok) return say(data?.error || "Could not load the agent list.", true);
    S.agents = data;
    const valid = new Set(agentCards().map((c) => c.key));
    S.selected = S.selected.filter((k) => valid.has(k)); // removal also clears selection
    return null;
  }

  function invalidatePlan() {
    S.plan = null;
  }

  // --------------------------------------------------------------- polling
  const statusPoll = createPollManager({
    request: (owner) =>
      api("/api/live/runner/status", {
        run_id: owner.batchId,
        ...(owner.token ? { since_token: owner.token } : {}),
      }),
    onUpdate: (owner, data) => {
      if (!data.run || data.run.run_id !== owner.batchId) return; // stale run (WB-46)
      S.run = data.run;
      S.statusError = false;
      const cur = data.run.current;
      const ev = eventsPoll.active();
      if (cur && cur.request_id && (!ev || ev.requestId !== cur.request_id)) {
        S.events = [];
        S.trace = null;
        eventsPoll.start({ scope: "runner-events", batchId: owner.batchId, slot: cur.slot, requestId: cur.request_id });
      }
      if (data.run.state !== "running") {
        // WB-46: execution ended. Question events stop; status polling continues until the
        // package settles (server `terminal`).
        if (!cur) eventsPoll.stop();
        if (S.stage === 2) S.stage = 3;
      }
      if (!patchRun()) render();
    },
    onTerminal: () => {
      eventsPoll.stop();
      if (S.stage === 2) S.stage = 3;
      render();
    },
    onError: () => {
      S.statusError = true; // WB-46: no permanent spinner; offer Refresh status
      render();
    },
    maxFailures: 5,
    intervalMs: 400,
    firstDelayMs: 0,
  });

  function pollRun(runId) {
    S.statusError = false;
    statusPoll.start({ scope: "runner", batchId: runId });
  }

  const eventsPoll = createPollManager({
    request: (owner) =>
      api("/api/live/runner/events", {
        run_id: owner.batchId,
        request_id: owner.requestId,
        after_seq: owner.cursor,
        ...(owner.token ? { since_token: owner.token } : {}),
      }),
    onUpdate: (owner, data) => {
      if (!data.trace) return;
      S.trace = { ...data.trace, request_id: owner.requestId };
      S.events = Array.isArray(data.trace.events) ? data.trace.events : [];
      renderLiveEvents();
      if (pop.open && popView?.kind === "inspector") {
        // The Inspector stays on the question it was opened for; a newer question is only
        // announced, never swapped in under the reader.
        if (popView.requestId === owner.requestId) {
          popView.trace = S.trace;
          renderPopInspector();
        } else {
          // Space is reserved, so announcing it never moves the trace being read.
          const note = popBody.querySelector("[data-newer]");
          if (note) note.style.visibility = "visible";
        }
      }
    },
    intervalMs: 400,
    firstDelayMs: 0,
  });

  // --------------------------------------------------------------- rendering helpers
  const btn = (label, act, cls = "", extra = "") =>
    `<button type="button" class="${cls}" data-act="${act}" ${extra}>${label}</button>`;
  const tag = (t, warn = false) => `<span class="inv-tag ${warn ? "warn" : ""}">${esc(t)}</span>`;
  const kv = (k, v) => `<div class="inv-kv"><span>${esc(k)}</span><b>${esc(v)}</b></div>`;
  const fold = (id, title, inner) =>
    `<details data-fold="${id}" ${S.open.has(id) ? "open" : ""}><summary>${title}</summary>${inner}</details>`;
  const jsonBlock = (o) => `<pre class="inv-raw">${esc(JSON.stringify(o, null, 2))}</pre>`;
  const histLabel = (st) =>
    st.history_mode === "recent" ? `last ${st.recent_exchanges}` : st.history_mode === "current_only" ? "off" : "full";
  const settingsLine = (st) =>
    st
      ? `${esc(st.reasoning_effort || "default")} effort · ${Number(st.max_output_tokens).toLocaleString()} output tokens · history ${esc(histLabel(st))}`
      : "";

  function wallDiagram(key) {
    const x = WALLS[key]?.split || 28;
    return `<svg class="inv-diagram" viewBox="0 0 56 46" aria-hidden="true"><rect x="2" y="3" width="${x - 2}" height="40" fill="#ffdbce" stroke="#bd5632"/><rect x="${x}" y="3" width="${54 - x}" height="40" fill="#beddf4" stroke="#23648d"/><path d="M${x} 3v40" stroke="#ad7c24" stroke-width="3"/><path d="M1 3h54M1 43h54" stroke="#315f70" stroke-dasharray="3 2"/></svg>`;
  }

  function stepper() {
    return `<nav class="inv-steps" aria-label="Investigation steps">${STAGES.map((t, i) => {
      const cls = i === S.stage ? "on" : i < S.stage ? "done" : "";
      return `<span class="${cls}" ${i === S.stage ? 'aria-current="step"' : ""}><i aria-hidden="true">${i < S.stage ? "✓" : i + 1}</i>${t}${i < S.stage ? '<span class="sr-only"> (done)</span>' : ""}</span>`;
    }).join("")}</nav>`;
  }

  function notice() {
    const xp = currentPath();
    if (xp.key === "offline_fixture") {
      return '<div class="inv-note" role="status" data-testid="runner-path"><b>Offline simulation</b> The offline fixture answers locally. No questions are sent to OpenRouter and no API charges apply. Replies are not live model evidence.</div>';
    }
    if (xp.key === "simulated_test_provider") {
      return '<div class="inv-note" role="status" data-testid="runner-path"><b>Simulated test provider</b> A scripted test double answers locally. No questions are sent to OpenRouter; selected models are not credited for its replies and its usage is synthetic.</div>';
    }
    if (xp.key === "unknown") {
      return '<div class="inv-warn" role="status" data-testid="runner-path"><b>Unknown transport</b> Replies are not verified as coming from OpenRouter or the listed models. Treat them as test output.</div>';
    }
    return '<div class="inv-note live" role="status" data-testid="runner-path"><b>Live investigation</b> Questions are sent to the selected OpenRouter models and billed to your OpenRouter account.</div>';
  }

  function refName(id) {
    const o = (pageSnapshot()?.objects || []).find((x) => x.id === id);
    return o ? o.name : null;
  }

  function questionList(prompts, resolved = null) {
    return prompts
      .map((q, i) => {
        const refs = resolved
          ? (resolved[i] || []).map((r) => r.name)
          : (q.references || []).map((r) => refName(r) || "Unresolved reference");
        return `<div class="inv-q"><span>${num2(i + 1)}</span><div><div class="inv-text">${esc(q.text)}</div>${refs.length ? `<small>Attached · ${esc(refs.join(", "))}</small>` : ""}</div></div>`;
      })
      .join("");
  }

  function unresolvedRefs() {
    const s = suite();
    if (!s) return 0;
    if (S.sampleKey === "loaded") return 0; // loaded-source sets carry no references
    if (pageSample() !== S.sampleKey) return null; // cannot check against an unloaded wall
    return s.prompts.reduce((n, p) => n + (p.references || []).filter((r) => !refName(r)).length, 0);
  }

  // --------------------------------------------------------------- Configure
  function configure() {
    const s = suite();
    const cards = agentCards();
    const unresolved = unresolvedRefs();
    const refCount = s ? s.prompts.reduce((n, p) => n + (p.references || []).length, 0) : 0;
    const histNotes = S.selected
      .map((k) => cardFor(k))
      .filter((c) => c && c.settings && c.settings.history_mode !== "full" && S.mode === "continuous")
      .map(
        (c) =>
          `${esc(c.name)}: ${c.settings.history_mode === "current_only" ? "history is off, so each question starts empty even in a shared conversation" : `only the last ${c.settings.recent_exchanges} exchanges are sent`}.`,
      );
    const sameModel = {};
    S.selected.forEach((k) => {
      const c = cardFor(k);
      if (c?.settings) (sameModel[c.settings.model] ||= []).push(c);
    });
    const dupNotes = Object.values(sameModel)
      .filter((cs) => cs.length > 1)
      .map((cs) => {
        const fps = new Set(cs.map((c) => JSON.stringify(c.settings)));
        return fps.size < cs.length
          ? `${cs.map((c) => esc(c.name)).join(" and ")} have identical settings for ${esc(cs[0].settings.model)}; their results repeat the same configuration.`
          : `${cs.map((c) => esc(c.name)).join(" and ")} use the same model with different settings.`;
      });
    const compat = compatibleSuites(S.suites, S.sampleKey);
    const other = S.suites.length - compat.length;
    const forImport = S.sampleKey === "loaded";
    const fileActions = `${btn("Create from lines", "lines", "inv-link")}<label class="inv-link inv-file">Import JSON<input type="file" accept="application/json,.json" data-act="import" class="sr-only"></label>`;
    const suiteBody = compat.length
      ? `<div class="inv-row inv-block"><label class="sr-only" for="inv-suite">Question set</label>
          <select id="inv-suite" data-act="suite">${compat.map((x) => `<option value="${esc(x.suite_id)}" ${x.suite_id === S.suiteId ? "selected" : ""}>${esc(x.name)} · ${plural(x.prompts.length, "question")}</option>`).join("")}</select>
          ${btn("Preview questions", "preview")}</div>
        <div class="inv-row">${btn(s?.builtin ? "Edit a copy" : "Edit", "edit", "inv-link")}${fileActions}${btn("Export JSON", "export", "inv-link")}</div>`
      : `<p class="inv-block" data-testid="runner-no-sets">${forImport ? "No question sets are written for a loaded model or study yet. Create one from lines (one question per line) or import a question-set JSON whose source is “loaded”." : "No question sets are written for the built-in walls."} The built-in wall sets are not used for an import.</p><div class="inv-row">${fileActions}</div>`;
    return `<div class="inv-grid"><div class="inv-main">
      <section><h2>Engineering model</h2>${modelChoices(s)}
        ${s && !forLoaded(s) && S.sampleKey !== s.source.sample_key ? `<p class="inv-warn">This question set was written for the ${esc(WALLS[s.source.sample_key]?.label)}. Your choice is recorded in the plan.</p>` : ""}
        ${importWarning()}
      </section>
      <section><div class="inv-line"><h2>Question set</h2>${s ? tag(s.builtin ? "Built-in" : `Saved copy · version ${s.revision}`) : ""}</div>
        ${suiteBody}
        ${other > 0 ? `<p class="inv-block"><small data-testid="runner-other-sets">${plural(other, "other question set")} ${other === 1 ? "is" : "are"} written for ${forImport ? "the built-in walls" : "a loaded model or study"}. Choose that engineering model above to use ${other === 1 ? "it" : "them"}.</small></p>` : ""}
        ${refCount && unresolved === null ? `<p class="inv-warn">${plural(refCount, "attached reference")} cannot be checked until the ${esc(WALLS[S.sampleKey]?.label || S.sampleKey)} is loaded in the Workbench. Review refuses references that do not resolve.</p>` : ""}
        ${unresolved ? `<p class="inv-warn">${unresolved === 1 ? "1 reference no longer resolves" : `${unresolved} references no longer resolve`} on this wall. Open ${s?.builtin ? "a copy" : "Edit"} to rebind ${unresolved === 1 ? "it" : "them"}.</p>` : ""}
      </section>
      <section><div class="inv-line"><h2>AI agents</h2><span class="inv-row">${btn("＋ Add model", "add-model", "inv-link")}${btn("Manage list", "manage")}</span></div>
        <div class="inv-pair inv-block">${
          cards
            .map((c) => {
              const pos = S.selected.indexOf(c.key);
              return `<label class="inv-choice ${c.ok ? "" : "disabled"}"><input type="checkbox" value="${esc(c.key)}" data-act="agent" ${pos >= 0 ? "checked" : ""} ${c.ok ? "" : "disabled"}><div><b>${esc(c.name)}</b><small class="inv-mono">${esc(c.settings?.model || "")}</small><small>${esc(c.sub)}${pos >= 0 ? ` · Run order ${pos + 1}` : ""}</small>${c.ok ? "" : '<small class="inv-danger">Needs correction before use</small>'}</div></label>`;
            })
            .join("") || "<p>No agents in the list. Use ＋ Add model or Manage list.</p>"
        }</div>
        ${dupNotes.map((n) => `<p class="inv-warn">${n}</p>`).join("")}
        ${fold("order", "Agent order and settings", agentOrder(true))}
      </section>
      <section id="inv-structure"><h2>Conversation structure</h2><div class="inv-pair inv-block">
        <label class="inv-choice"><input type="radio" name="inv-mode" value="continuous" data-act="mode" ${S.mode === "continuous" ? "checked" : ""}><div><b>Shared conversation</b><small>One conversation per agent per repeat. Each agent sees earlier exchanges allowed by its history setting.</small></div></label>
        <label class="inv-choice"><input type="radio" name="inv-mode" value="independent" data-act="mode" ${S.mode === "independent" ? "checked" : ""}><div><b>Separate conversations</b><small>Every question starts with an empty history.</small></div></label></div>
        ${histNotes.map((n) => `<p class="inv-warn">${n}</p>`).join("")}
        <div class="inv-row inv-block"><b id="inv-rep-l">Repeat investigation</b>${btn("−", "rep-down", "inv-thin", `aria-label="Fewer repeats" ${S.reps <= 1 ? "disabled" : ""}`)}<span aria-labelledby="inv-rep-l" aria-live="polite">${S.reps}</span>${btn("+", "rep-up", "inv-thin", `aria-label="More repeats" ${S.reps >= 20 ? "disabled" : ""}`)}<small>Each repeat starts fresh (1–20).</small></div>
      </section></div>${summaryAside()}</div>`;
  }

  const forLoaded = (s) => s?.source?.kind === "loaded";

  /** WB-45: the engineering source is chosen first; the loaded import is listed first. */
  function modelChoices(s) {
    const walls = Object.entries(WALLS)
      .map(
        ([key, w]) =>
          `<label class="inv-choice"><input type="radio" name="inv-wall" value="${key}" data-act="wall" ${S.sampleKey === key ? "checked" : ""}><div><b>${esc(w.label)}</b><small>${esc(w.desc)}</small>${s && !forLoaded(s) && s.source.sample_key === key ? "<small>Designed for this question set</small>" : ""}</div>${wallDiagram(key)}</label>`,
      )
      .join("");
    const l = pageLoaded();
    const loadedCard = l
      ? `<label class="inv-choice" data-testid="runner-loaded-choice"><input type="radio" name="inv-wall" value="loaded" data-act="wall" ${S.sampleKey === "loaded" ? "checked" : ""}><div><b>${loadedTitle(l)}</b><small class="inv-mono">${esc(l.label)}</small><small>${l.revision != null ? `Study ${revName(l.revision)}` : "No study revision"} · read-only inspection tools</small><small>The model or study open in the Workbench</small></div></label>`
      : `<label class="inv-choice disabled" data-testid="runner-loaded-choice"><input type="radio" name="inv-wall" value="loaded" data-act="wall" disabled><div><b>Loaded model or study</b><small>None is open in the Workbench.</small></div></label>`;
    const help = S.sampleKey === "loaded"
      ? l
        ? '<p class="inv-block"><small>Question sets are portable text; a set’s name does not show which model it was written for. Confirm this is the model or study you mean. The file name is shown here only and is never sent.</small></p>'
        : `<p class="inv-warn" data-testid="runner-no-import">${esc(NO_IMPORT_HELP)}</p>`
      : "";
    return `<div class="inv-pair inv-block">${loadedCard}${walls}</div>${help}`;
  }

  function agentOrder(editable) {
    if (!S.selected.length) return "<p>Select at least one agent.</p>";
    return S.selected
      .map((k, i) => {
        const c = cardFor(k);
        if (!c) return "";
        const tools = editable
          ? btn("↑", `order-up:${i}`, "inv-thin", `aria-label="Move ${esc(c.name)} earlier" ${i ? "" : "disabled"}`) +
            btn("↓", `order-down:${i}`, "inv-thin", `aria-label="Move ${esc(c.name)} later" ${i < S.selected.length - 1 ? "" : "disabled"}`)
          : "";
        return `<div class="inv-line inv-q"><div><b>${i + 1} · ${esc(c.name)}</b><small class="inv-mono">${esc(c.settings?.model || "")}</small><small>${settingsLine(c.settings)}</small></div><span>${tools}</span></div>`;
      })
      .join("");
  }

  function summaryAside() {
    const s = suite();
    const n = s ? s.prompts.length : 0;
    const counts = planCounts({ profiles: S.selected.length, prompts: n, repetitions: S.reps, mode: S.mode });
    const settings = S.selected.map((k) => cardFor(k)?.settings).filter(Boolean);
    const lim = ceilings(settings, n, S.reps);
    const noImport = forLoaded(s) && !pageLoaded();
    const reason = !S.selected.length
      ? "Select at least one agent."
      : !s
        ? "Choose a question set."
        : noImport
          ? "Load an imported model or study first (see Engineering model)."
          : "";
    const l = pageLoaded();
    const modelKv =
      S.sampleKey === "loaded" && l
        ? kv(loadedTitle(l), `${l.label}${l.revision != null ? ` · ${revName(l.revision)}` : ""}`)
        : kv("Model (built-in sample)", WALLS[S.sampleKey]?.label || "—");
    const tech = {
      suite_id: s?.suite_id,
      suite_revision: s?.revision,
      suite_fingerprint: s?.fingerprint,
      source: S.sampleKey === "loaded" ? { kind: "loaded", snapshot: "shown in Review" } : S.sampleKey,
      mode: S.mode,
      repetitions: S.reps,
      requested_agents: S.selected.map((k) => ({ key: k, settings: cardFor(k)?.settings })),
      note: "Requested settings. Review shows the effective settings the server will use.",
    };
    return `<aside class="inv-aside"><div class="inv-label">Investigation summary</div><h2 class="inv-block">${esc(s?.name || "—")}</h2>
      <div class="inv-metrics"><div><b>${counts.questions}</b><small>Total questions</small></div><div><b>${counts.conversations}</b><small>${counts.conversations === 1 ? "Conversation" : "Conversations"}</small></div></div>
      ${modelKv}${kv("Questions per set", n)}${kv("AI agents", S.selected.length)}${kv("Repeats", S.reps)}${kv("History", S.mode === "independent" ? "Fresh start" : "Shared")}
      ${btn("Change history or repeats ↓", "to-structure", "inv-link")}
      ${fold("limits", "Execution limits", `${kv("Model requests", `${lim.calls.toLocaleString()} maximum`)}${kv("Tool calls", `${lim.tools.toLocaleString()} maximum`)}<small>Upper bounds from each agent's own per-question limits, summed. Actual use is usually far lower.</small>`)}
      ${fold("tech-config", "Technical details", jsonBlock(tech))}
      ${reason ? `<p class="inv-block">${esc(reason)}</p>` : btn("Review investigation →", "review", "inv-primary inv-full inv-block", S.busy ? "disabled" : "")}
    </aside>`;
  }

  // --------------------------------------------------------------- Review
  function review() {
    const p = S.plan;
    const xp = runPath(p, getState().liveStatus);
    const sim = xp.simulated;
    const order = p.profiles
      .map(
        (x) =>
          `<div class="inv-line inv-q"><div><b>${x.index} · ${esc(x.name)}${x.ad_hoc ? " (current settings snapshot)" : ` · v${x.revision}`}</b><small class="inv-mono">${esc(modelLabel(x.settings.model, xp))}</small><small>${settingsLine(x.settings)} · up to ${x.settings.max_provider_calls_per_ask} model requests and ${x.settings.max_tool_calls_per_ask} tool calls per question</small></div></div>`,
      )
      .join("");
    const tech = {
      plan_id: p.plan_id,
      plan_fingerprint: p.plan_fingerprint,
      suite: p.suite,
      source: p.source,
      mode: p.mode,
      repetitions: p.repetitions,
      counts: p.counts,
      instructions: p.instructions,
      tool_catalog_sha256: p.tool_catalog_sha256,
      profiles: p.profiles.map((x) => ({ index: x.index, profile_id: x.profile_id, revision: x.revision, settings_fingerprint: x.settings_fingerprint, settings: x.settings })),
    };
    const loaded = p.source.kind === "loaded";
    const sr = p.sharing_review || null;
    const localLabel = sr?.source?.local_label || null;
    const sharing = loaded
      ? `<section data-testid="runner-sharing"><h2>Sharing review</h2>
        <p class="inv-block">${esc(sourceText(p.source, localLabel))}. ${esc(sr?.source?.local_label_note || "")}</p>
        <h3 class="inv-block">Sent with each question</h3><ul>${(sr?.transmitted_per_send || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul>
        <h3 class="inv-block">Each agent's destination and context policy</h3>${p.profiles
          .map((x) => `<div class="inv-q"><div><b>${x.index} · ${esc(x.name)}</b><small class="inv-mono">${xp.live ? "OpenRouter → " : ""}${esc(modelLabel(x.settings.model, xp))}</small><small>${esc(x.sharing_disclosure?.summary || "")}</small></div></div>`)
          .join("")}
        ${fold("rv-excluded", "Never sent", `<ul>${(sr?.excluded || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul>`)}
        <p class="inv-warn">${esc(sr?.sensitivity_note || "")} ${esc(sr?.destination_note || "")}</p>
        <label class="inv-choice inv-block"><input type="checkbox" data-act="approve-sharing" ${S.approveSharing ? "checked" : ""}><div><b>Approve sharing for this plan</b><small>Send the information above to each listed model via OpenRouter, under its context policy, for this plan only. Manual chat sharing is not used or changed.</small></div></label>
        <div class="inv-row">${btn("Decline", "decline-sharing", "inv-link")}<small>Declining sends nothing and returns to setup.</small></div>
      </section>`
      : "";
    return `<div class="inv-grid"><div class="inv-main"><section><h2>Review investigation</h2>
      <p class="inv-block">Each agent will work through ${plural(p.prompts.length, "question")} ${p.mode === "independent" ? "in separate conversations" : "in a single conversation per repeat"}. The sequence will run ${p.repetitions === 1 ? "once" : `${p.repetitions} times`} for each agent, in the order below.</p>
      <h3 class="inv-block">Agent order</h3>${order}
      ${p.warnings.map((w) => `<p class="inv-warn">${esc(w)}</p>`).join("")}
      ${importWarning()}
      ${fold("rv-questions", `Questions and references (${p.prompts.length})`, questionList(p.prompts, p.prompt_references))}
      ${fold("rv-data", "What information is used?", `<p>${esc(p.disclosure)}</p><p>${sim ? `This is a local simulation (${esc(xp.label)}): replies are produced on this computer and no question is sent to OpenRouter.` : !xp.live ? "The transport is not verified as OpenRouter; replies are test output." : "Each question goes to OpenRouter for the model shown, under your OpenRouter account. Starting authorizes this plan only; a new investigation needs a new review."}</p>`)}
      ${fold("rv-tech", "Technical details", jsonBlock(tech))}
      </section>${sharing}<section><h2>What to expect</h2><p class="inv-block">You can open the Agent Inspector for the current question or stop early. Closing this window does not stop the investigation. Completed answers stay available after a stop, and every result can be downloaded as a ZIP.</p></section></div>
      <aside class="inv-aside"><div class="inv-label">Investigation summary</div><h2 class="inv-block">${esc(p.suite.name)}</h2>
        <div class="inv-metrics"><div><b>${p.counts.questions}</b><small>Total questions</small></div><div><b>${p.counts.conversations}</b><small>${p.counts.conversations === 1 ? "Conversation" : "Conversations"}</small></div></div>
        ${loaded ? kv(p.source.source_kind === "tfstudy" ? "Loaded study" : "Loaded model", `${localLabel || "—"}${p.source.revision != null ? ` · ${revName(p.source.revision)}` : ""}`) : kv("Model (built-in sample)", WALLS[p.source.sample_key]?.label || p.source.sample_key)}${kv("Questions per set", p.prompts.length)}${kv("AI agents", p.profiles.length)}${kv("Repeats", p.repetitions)}${kv("History", p.mode === "independent" ? "Fresh start" : "Shared")}
        ${fold("rv-limits", "Execution limits", `${kv("Model requests", `${p.counts.provider_call_ceiling.toLocaleString()} maximum`)}${kv("Tool calls", `${p.counts.tool_call_ceiling.toLocaleString()} maximum`)}<small>Upper bounds, not estimates.</small>`)}
        ${loaded && !S.approveSharing ? '<p class="inv-block"><small>Approve sharing (left) to enable Start.</small></p>' : ""}
        ${btn(sim ? "Start simulation →" : "Start investigation →", "start", "inv-primary inv-full inv-block", S.busy || (loaded && !S.approveSharing) ? "disabled" : "")}
        ${btn("← Back to setup", "back", "inv-link inv-full")}
      </aside></div>`;
  }

  // --------------------------------------------------------------- Run
  const EVENT_LABELS = {
    question_accepted: "Question accepted",
    context_assembled: "Context assembled",
    provider_started: "Model request sent",
    provider_completed: "Model reply received",
    tool_requested: "Tool requested",
    tool_started: "Tool running",
    tool_validated: "Tool inputs checked",
    tool_completed: "Tool finished",
    tool_rejected: "Tool call rejected",
    evidence_recorded: "Calculation recorded",
    stop_requested: "Stop requested",
    question_completed: "Question completed",
    question_partial: "Question ended incomplete",
    question_failed: "Question failed",
    question_stopped: "Question stopped",
    question_refused: "Reply refused",
  };

  function liveEventsHtml() {
    const evs = S.events.slice(-8);
    if (!evs.length) return '<p class="inv-muted">Waiting for the first event…</p>';
    return evs
      .map(
        (e, i) =>
          `<div class="inv-event ${i === evs.length - 1 ? "active" : ""}"><i aria-hidden="true">${i === evs.length - 1 ? "•" : "✓"}</i>${esc(EVENT_LABELS[e.type] || e.type)}<small>${fmtDuration(e.elapsed_ms)}</small></div>`,
      )
      .join("");
  }

  function renderLiveEvents() {
    const el = body.querySelector("#inv-live-events");
    if (el) el.innerHTML = liveEventsHtml();
  }

  function runStatus(r) {
    const c = r.current;
    const finished = r.counts.planned - r.counts.unattempted - (r.counts.running || 0);
    const stopping = r.stop_requested && r.state === "running";
    return `${tag(stopping ? "Stopping" : "Running", stopping)}<b>${c ? `Question ${c.slot} of ${r.counts.planned}` : `${finished} of ${r.counts.planned} finished`}</b>`;
  }

  function runHead(r) {
    const c = r.current;
    const finished = r.counts.planned - r.counts.unattempted - (r.counts.running || 0);
    return `<progress max="${r.counts.planned}" value="${finished}" aria-label="Questions finished">${finished}</progress>
      ${c ? `<div class="inv-label">${esc(c.profile_name)} · <span class="inv-mono">${esc(modelLabel(c.model))}</span> · Repeat ${c.repetition}</div><h2 class="inv-hero inv-text">${esc(c.prompt_text)}</h2>` : ""}`;
  }

  function runStats(r) {
    const k = resultCategories(r.counts);
    return `${kv("Answers", k.answers)}${kv("Clarifications", k.clarifications)}${kv("Incomplete, failed or interrupted", k.incomplete)}${kv("Not yet started", k.unattempted)}${kv("Elapsed", fmtDuration(r.wall_ms))}`;
  }

  function runStage() {
    const r = S.run;
    if (!r) return "<p>Starting…</p>";
    const stopping = r.stop_requested && r.state === "running";
    const tech = { run_id: r.run_id, plan_id: r.plan_id, state: r.state, usage_scope: "process-wide", usage: r.usage?.active };
    return `<div class="inv-grid"><div class="inv-main"><section>
      <div class="inv-line" id="inv-run-status">${runStatus(r)}</div>
      <div class="inv-row inv-block">${btn("Open Agent Inspector ↗", "inspector", "inv-link", r.current ? "" : "disabled")}${btn(stopping ? "Stopping…" : "Stop investigation", "stop", "inv-danger inv-end", stopping ? "disabled" : "")}</div>
      <div id="inv-run-head">${runHead(r)}</div>
      <div id="inv-live-events" aria-live="polite">${liveEventsHtml()}</div>
      </section></div>
      <aside class="inv-aside"><h2>Progress</h2><div id="inv-run-stats">${runStats(r)}</div>
        <p class="inv-block">Closing this window does not stop the investigation. Reopen Investigations to return here.</p>
        ${fold("run-tech", "Technical details", jsonBlock(tech))}
      </aside></div>`;
  }

  /** Update the Run stage in place so buttons are never replaced under the pointer. */
  function patchRun() {
    const r = S.run;
    const head = body.querySelector("#inv-run-head");
    const stats = body.querySelector("#inv-run-stats");
    if (!r || !head || !stats || S.stage !== 2) return false;
    head.innerHTML = runHead(r);
    stats.innerHTML = runStats(r);
    const status = body.querySelector("#inv-run-status");
    if (status) status.innerHTML = runStatus(r);
    const stopping = r.stop_requested && r.state === "running";
    const stop = body.querySelector('[data-act="stop"]');
    if (stop) {
      stop.disabled = stopping;
      stop.textContent = stopping ? "Stopping…" : "Stop investigation";
    }
    const insp = body.querySelector('[data-act="inspector"]');
    if (insp) insp.disabled = !r.current;
    return true;
  }

  // --------------------------------------------------------------- Results
  function resultRows() {
    return S.run.slots.filter((s) => S.filter === "all" || String(s.profile_index) === S.filter);
  }

  function results() {
    const r = S.run;
    const xp = runPath(r, getState().liveStatus);
    const sim = xp.simulated;
    const k = resultCategories(r.counts);
    const title =
      r.state === "completed"
        ? "Investigation complete"
        : r.state === "stopped"
          ? "Investigation stopped"
          : r.state === "halted"
            ? "Investigation halted"
            : "Investigation";
    const pkg = r.package || {};
    const sum = r.results || {};
    const tot = sum.totals || {};
    const rows = resultRows()
      .map((s) => {
        const prof = r.profiles[s.profile_index - 1];
        const q = (r.prompts || [])[s.prompt_index - 1];
        const warn = s.outcome !== "completed" || s.status === "clarification_needed";
        return `<button type="button" class="inv-result" data-act="inspect:${s.index}"><span>${num2(s.index)}</span><div><div class="inv-text">${esc(q?.text || s.prompt_id)}</div><small>${esc(prof?.name || "")} · Repeat ${s.repetition}</small></div>${tag(outcomeLabel(s), warn)}<strong aria-hidden="true">›</strong></button>`;
      })
      .join("");
    const intent = sum.intent || null;
    const metrics = [
      [`${k.processed} / ${k.planned}`, "Processed"],
      [k.answers, k.answers === 1 ? "Answer" : "Answers"],
      [k.clarifications, k.clarifications === 1 ? "Clarification" : "Clarifications"],
      [k.incomplete, "Incomplete, failed or interrupted"],
      [k.unattempted, "Not attempted"],
    ];
    const cost =
      tot.reported_usd != null
        ? `$${tot.reported_usd.toFixed(4)}${tot.questions_missing_cost ? " + unknown" : ""}`
        : "Unknown";
    const stats = `${kv("Model requests", tot.provider_calls ?? "—")}${kv("Tool calls", tot.tool_attempts ?? "—")}${kv("Prompt / completion tokens", tot.prompt_tokens != null ? `${tot.prompt_tokens.toLocaleString()} / ${tot.completion_tokens.toLocaleString()}` : "—")}${kv(sim ? "Simulated cost" : "Reported cost", cost)}${kv("Provider time", fmtDuration(tot.provider_ms))}${kv("Total time", fmtDuration(r.wall_ms))}<small>Investigation totals from its own records.${sim ? " Simulated usage, not money spent." : " Unknown costs are not counted as zero."}</small>`;
    return `<div class="inv-grid"><div class="inv-main"><section>
      <h2>${title}</h2><p>${esc(r.suite?.name || "")} · ${esc(sourceText(r.source))} · <span data-testid="runner-path-label">${esc(xp.live ? "Live via OpenRouter" : sim ? `Simulated (${xp.label})` : xp.label)}</span></p>
      <div class="inv-metrics">${metrics.map(([n, t]) => `<div><b>${n}</b><small>${t}</small></div>`).join("")}</div>
      ${r.reason && r.state !== "completed" ? `<p>${esc(r.message || r.reason)}</p>` : ""}
      <div class="inv-line inv-block"><h2>Questions and responses</h2>${
        r.profiles.length > 1
          ? `<label class="sr-only" for="inv-filter">Filter by agent</label><select id="inv-filter" data-act="filter" class="inv-filter"><option value="all">All agents</option>${r.profiles.map((p) => `<option value="${p.index}" ${S.filter === String(p.index) ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select>`
          : ""
      }</div>${rows}</section></div>
      <aside class="inv-aside"><h2>Investigation records</h2><p class="inv-block">Download the questions, replies, events and calculation records for review.</p>
        ${packageBlock(r)}
        ${btn("New investigation", "new", "inv-full inv-block")}
        ${fold("res-export", "Export contents", `<small>${(pkg.files || []).map((f) => esc(f)).join("<br>") || "Preparing…"}</small>`)}
        ${fold("res-stats", "Execution details", stats)}
        ${intent ? fold("res-intent", "Intent-signal counts", `${kv("Eligible replies", intent.eligible_completed)}${kv("Valid marker", `${intent.signal_valid.count} of ${intent.signal_valid.of}`)}${intent.signal_valid_inline ? kv("· as inline suffix", `${intent.signal_valid_inline.count} of ${intent.signal_valid_inline.of}`) : ""}${kv("Marker absent", `${intent.signal_absent.count} of ${intent.signal_absent.of}`)}${kv("Basis inferred", `${intent.basis_inferred.count} of ${intent.basis_inferred.of}`)}<small>Factual counts, not a quality measure.</small>`) : ""}
      </aside></div>`;
  }

  /** WB-46 package panel: pending, ready, partial, failed or status unavailable. */
  function packageBlock(r) {
    const v = packageView(r, S.statusError);
    const cls = v.kind === "failed" || v.kind === "status_error" ? "inv-warn" : v.kind === "partial" ? "inv-warn" : "inv-note";
    const role = v.kind === "failed" ? "alert" : "status";
    const head = `<div class="${cls} inv-block" role="${role}" data-testid="runner-package" data-package="${v.kind}"><b>${esc(v.title)}</b>${v.detail ? `<br><small>${esc(v.detail)}</small>` : ""}</div>`;
    if (v.kind === "status_error") return head + btn("Refresh status", "refresh-status", "inv-full inv-block");
    if (v.download) return head + btn(v.download, "download", "inv-primary inv-full inv-block");
    if (v.kind === "pending") return head + btn("Download ZIP ↓", "download", "inv-primary inv-full inv-block", "disabled");
    return head;
  }

  // --------------------------------------------------------------- main render
  function render() {
    if (!dialog.open) return;
    const scroll = body.scrollTop;
    const ae = document.activeElement;
    const focusKey = ae && body.contains(ae) ? ae.getAttribute("data-act") : null;
    const views = [configure, () => (S.plan ? review() : configure()), runStage, () => (S.run ? results() : configure())];
    body.innerHTML = `<div class="inv-title"><h1 id="runner-title">Investigations</h1>${stepper()}</div>${notice()}${S.msg ? `<p class="${S.err ? "inv-danger" : "inv-ok"}" role="status">${esc(S.msg)}</p>` : ""}${views[S.stage]()}`;
    body.scrollTop = scroll;
    if (focusKey) body.querySelector(`[data-act="${CSS.escape(focusKey)}"]`)?.focus({ preventScroll: true });
  }

  // --------------------------------------------------------------- pop dialog
  let recordGen = 0; // WB-35 view generation for asynchronous record replies
  let recordWant = null;
  function openPop(title, html, view = null) {
    if (!pop.open) popReturn = document.activeElement;
    popView = view;
    popTitle.textContent = title;
    popBody.innerHTML = html;
    if (!pop.open) pop.showModal();
  }
  pop.addEventListener("close", () => {
    recordGen += 1; // WB-35
    popView = null;
    if (popReturn && popReturn.isConnected) popReturn.focus({ preventScroll: true });
    popReturn = null;
  });
  pop.querySelector("[data-pop-close]").addEventListener("click", () => pop.close());
  dialog.addEventListener("close", () => {
    recordGen += 1; // WB-35: closing the Investigations window invalidates pending records
  });

  function renderPopInspector() {
    const box = popBody.querySelector("[data-trace]");
    const trace = popView?.trace || S.trace;
    if (box && trace) renderTraceExecution(box, { trace, conversationId: `run:${S.run?.run_id}` });
  }

  function openRunInspector() {
    const cur = S.run?.current;
    const title = cur ? `Agent Inspector · question ${cur.slot}` : "Agent Inspector";
    openPop(
      title,
      `<p class="inv-muted">Read-only execution record. Selecting an event does not affect the investigation.</p><p class="inv-warn" data-newer style="visibility:hidden">A newer question has started. ${btn("Show current question", "inspector")}</p><div data-trace class="inv-trace"></div>`,
      { kind: "inspector", requestId: S.trace?.request_id || cur?.request_id || null, trace: S.trace },
    );
    renderPopInspector();
  }

  // Suite editor (copy of a built-in, or a saved copy edited in place)
  let edit = null;
  function editorHtml() {
    const loadedSet = edit.source.kind === "loaded";
    const canPick = !loadedSet && pageSample() === edit.source.sample_key;
    const objs = canPick ? pageSnapshot()?.objects || [] : [];
    const items = edit.prompts
      .map((q, i) => {
        const chips = (q.references || [])
          .map((r, ri) => `<span class="inv-chip ${refName(r) ? "" : "stale"}">${esc(refName(r) || "Unresolved reference · rebind")} ${btn("✕", `ref-del:${i}:${ri}`, "inv-link", `aria-label="Remove reference ${esc(refName(r) || r)}"`)}</span>`)
          .join("");
        const picker = canPick
          ? `<select data-edit="ref:${i}" aria-label="Attach a reference to question ${i + 1}"><option value="">＋ Attach…</option>${objs.filter((o) => !(q.references || []).includes(o.id)).map((o) => `<option value="${esc(o.id)}">${esc(o.name)}</option>`).join("")}</select>`
          : "";
        return `<div class="inv-block inv-edit-q"><div class="inv-line"><b>Question ${i + 1}</b><span>${btn("↑", `q-up:${i}`, "inv-thin", `aria-label="Move question ${i + 1} up" ${i ? "" : "disabled"}`)}${btn("↓", `q-down:${i}`, "inv-thin", `aria-label="Move question ${i + 1} down" ${i < edit.prompts.length - 1 ? "" : "disabled"}`)}${btn("Remove", `q-del:${i}`, "inv-link inv-danger")}</span></div>
          <textarea rows="3" data-edit="text:${i}" aria-label="Question ${i + 1} text">${esc(q.text)}</textarea><div class="inv-row">${chips}${picker}</div></div>`;
      })
      .join("");
    return `<label>Question set name<input class="inv-full inv-block" data-edit="name" value="${esc(edit.name)}"></label>
      <small class="inv-block">${edit.isNew ? "Saved as a new local question set." : `Saving creates revision ${edit.revision + 1}.`} Built-in sets never change. Text is kept exactly as typed.</small>
      ${loadedSet ? '<p class="inv-block"><small>Question sets for the loaded model or study have no references. Name objects in the question text.</small></p>' : canPick ? "" : `<p class="inv-warn">References are picked from the wall loaded in the Workbench. Load the ${esc(WALLS[edit.source.sample_key]?.label)} to add or rebind references.</p>`}
      ${items}<p class="inv-danger" role="alert">${esc(edit.error || "")}</p>
      <div class="inv-line inv-block">${btn("＋ Add question", "q-add")}${btn("Save", "save-set", "inv-primary")}</div>`;
  }
  function openEditor() {
    const s = suite();
    if (!s) return;
    edit = JSON.parse(JSON.stringify(portableSuite(s)));
    edit.isNew = Boolean(s.builtin);
    if (edit.isNew) {
      edit.name = `${s.name} · copy`;
      edit.suite_id = `local-${Date.now().toString(36)}`;
      edit.revision = 1;
      if (edit.source.kind === "sample" && S.sampleKey !== "loaded") {
        edit.source.sample_key = S.sampleKey || s.source.sample_key;
      }
    }
    openPop(edit.isNew ? "Edit a copy" : "Edit question set", editorHtml(), { kind: "editor" });
  }
  const refreshPop = (html) => openPop(popTitle.textContent, html, popView);

  // Agent list manager and add/edit form
  function manageHtml() {
    const hidden = S.agents.hidden || [];
    const list = S.agents.entries
      .map((p) => `<div class="inv-line inv-q"><div><b>${esc(p.name)}</b><small class="inv-mono">${esc(p.settings.model)}</small><small>${settingsLine(p.settings)} · v${p.revision}</small></div><span>${btn("Edit", `edit-model:${p.profile_id}`, "inv-link")}${btn("Remove", `remove-model:${p.profile_id}`, "inv-link inv-danger")}</span></div>`)
      .join("");
    const restore = hidden.length
      ? `<div class="inv-row inv-block"><label for="inv-restore">Add existing profile</label><select id="inv-restore">${hidden.map((p) => `<option value="${esc(p.profile_id)}">${esc(p.name)} · ${esc(p.settings.model)}</option>`).join("")}</select>${btn("Add to list", "restore-model")}</div>`
      : "";
    return `<p>Add models to your list, then select the ones to include in an investigation. Removing an entry only hides it here; the saved profile and past records stay.</p>
      <div class="inv-row inv-block">${btn("＋ Add model", "add-model", "inv-primary")}<a href="https://openrouter.ai/models" target="_blank" rel="noopener noreferrer">Browse OpenRouter ↗</a></div>
      <div class="inv-block">${list || (S.agents.initialized ? "<p>The list is empty.</p>" : "<p>No saved profiles yet.</p>")}</div>
      ${restore}${btn("Done", "pop-close", "inv-full inv-block")}`;
  }

  let form = null; // { profileId?, revision?, mid, mn, preview?, error?, search? }
  function modelFormHtml() {
    const pv = form.preview;
    const editing = Boolean(form.profileId);
    let previewHtml = "";
    if (pv) {
      let actions;
      if (editing) {
        actions =
          btn(`Update profile (v${form.revision} → v${form.revision + 1})`, "model-save", "inv-primary", pv.name_conflict ? "disabled" : "") +
          btn("Save as a copy", "model-copy");
      } else if (pv.identical) {
        actions = btn(`Use "${esc(pv.identical.name)}"`, "model-reuse", "inv-primary") + btn("Create another profile", "model-save");
      } else {
        actions = btn("Add to list", "model-save", "inv-primary", pv.name_conflict ? "disabled" : "");
      }
      previewHtml = `<div class="inv-preview inv-block"><div class="inv-label">Will be saved as</div>${kv("Model ID", pv.model)}${kv("Display name", pv.name)}${kv("Settings", pv.settings_source)}<small>${settingsLine(pv.settings)} · ≤${pv.settings.max_provider_calls_per_ask} requests, ≤${pv.settings.max_tool_calls_per_ask} tool calls per question</small>
        ${(pv.changes || []).length ? `<div class="inv-block"><div class="inv-label">Changes</div>${pv.changes.map((c) => kv(c.field, `${c.from} → ${c.to}`)).join("")}</div>` : ""}
        ${(pv.unsupported || []).map((u) => `<p class="inv-warn">${esc(u.message)}</p>`).join("")}
        ${pv.identical ? `<p class="inv-warn">An identical saved profile already exists: <b>${esc(pv.identical.name)}</b>.</p>` : ""}
        ${pv.name_conflict ? `<p class="inv-danger">A profile named "${esc(pv.name)}" already exists. Try "${esc(pv.suggested_name)}".</p>` : ""}
        <small>Syntax check only: availability is confirmed when the model is first used.</small></div>
        <div class="inv-row inv-block">${actions}</div>`;
    }
    const cat = S.catalog
      ? `<input class="inv-full inv-block" aria-label="Search models" placeholder="Search by provider, name or ID" data-edit="catalog-search" value="${esc(form.search || "")}"><div data-hits>${catalogHits()}</div>`
      : `<div data-hits>${esc(S.catalogMsg)}</div>`;
    return `<form data-model-form><label><b>OpenRouter model ID or model page URL</b><input id="inv-mid" class="inv-full inv-block" data-edit="mid" required autocomplete="off" maxlength="500" placeholder="provider/model" value="${esc(form.mid || "")}"></label>
      <small>Paste the ID from <a href="https://openrouter.ai/models" target="_blank" rel="noopener noreferrer">OpenRouter ↗</a>. Nothing is fetched from the address you paste. No API key is needed.</small>
      <div class="inv-block"><label>Display name (optional)<input id="inv-mn" class="inv-full" data-edit="mn" maxlength="80" placeholder="Use model ID" value="${esc(form.mn || "")}"></label></div>
      <p class="inv-danger" role="alert">${esc(form.error || "")}</p>
      <div class="inv-row inv-block">${btn("Cancel", "manage")}<button type="submit" class="inv-primary">${pv ? "Check again" : "Check"}</button></div></form>
      ${previewHtml}
      <details data-fold="catalog" ${S.open.has("catalog") ? "open" : ""}><summary>Search the OpenRouter catalog</summary><small>Loads the public model list from OpenRouter when you ask. No investigation data, prompts or keys are sent.</small>${btn(S.catalog ? "Refresh catalog" : "Load catalog", "catalog-load", "inv-block")}${cat}</details>`;
  }
  function catalogHits() {
    const term = (form?.search || "").toLowerCase().trim();
    const hits = (S.catalog || []).filter((m) => `${m.name} ${m.id}`.toLowerCase().includes(term));
    return `<small>${hits.length === 1 ? "1 match" : `${hits.length} matches`} · showing up to 20</small>${hits
      .slice(0, 20)
      .map((m) => `<button type="button" class="inv-full inv-block inv-hit" data-act="pick:${esc(m.id)}">${esc(m.name)}<small class="inv-mono">${esc(m.id)}</small></button>`)
      .join("")}`;
  }
  function openModelForm(profile = null) {
    form = profile
      ? { profileId: profile.profile_id, revision: profile.revision, mid: profile.settings.model, mn: profile.name }
      : { mid: "", mn: "" };
    openPop(profile ? "Edit model" : "Add model", modelFormHtml(), { kind: "model" });
    pop.querySelector("#inv-mid")?.focus();
  }
  async function previewModel() {
    const { ok, data } = await api("/api/live/runner/agents/preview", {
      model_input: form.mid,
      display_name: form.mn,
      profile_id: form.profileId || null,
    });
    form.preview = ok ? data : null;
    form.error = ok ? "" : data?.error || "Check failed.";
    refreshPop(modelFormHtml());
  }
  async function saveModel(kind) {
    const payload = { model_input: form.mid, display_name: form.mn };
    let res;
    if (kind === "reuse") {
      res = await api("/api/live/runner/agents/restore", { profile_id: form.preview.identical.profile_id });
    } else if (form.profileId) {
      res = await api("/api/live/runner/agents/edit", { ...payload, profile_id: form.profileId, expected_revision: form.revision, save_as_copy: kind === "copy" });
    } else {
      res = await api("/api/live/runner/agents/add", { ...payload, allow_identical: Boolean(form.preview?.identical) });
    }
    if (!res.ok) {
      form.error = res.data?.error || "Save failed.";
      refreshPop(modelFormHtml());
      return;
    }
    await loadAgents();
    openPop("Manage AI models", manageHtml(), { kind: "manage" });
    render();
  }

  // Result inspector (one recorded question with Previous/Next in plan order)
  async function inspectSlot(index) {
    const rows = resultRows();
    const pos = rows.findIndex((s) => s.index === index);
    const slot = rows[pos];
    if (!slot || !S.run) return;
    recordGen += 1;
    const ticket = { gen: recordGen, runId: S.run.run_id, slot: index };
    recordWant = ticket;
    const { ok, data } = await api("/api/live/runner/record", { run_id: ticket.runId, slot: index });
    // WB-35: drop a reply that arrives after navigation, close, filter or a new investigation.
    if (!isRecordReplyCurrent(ticket, { gen: recordGen, runId: S.run?.run_id, slot: recordWant?.slot })) return;
    if (ok && (data?.run_id !== ticket.runId || data?.slot?.index !== index)) return;
    const prof = S.run.profiles[slot.profile_index - 1];
    const promptText = (S.run.prompts || [])[slot.prompt_index - 1]?.text || "";
    const rec = ok ? data.record : null;
    const q = rec?.question || null;
    const warn = slot.outcome !== "completed" || slot.status === "clarification_needed";
    const OUT = [
      ["Q_W", "Heat rate", "W"],
      ["dT_joint_K", "Joint temperature drop", "K"],
      ["R_total_K_W", "Total resistance", "K/W"],
      ["R_joint_K_W", "Joint resistance", "K/W"],
    ];
    const evidenceHtml = (rec?.evidence || [])
      .map((e) => {
        const out = e.si_outputs || {};
        const cells = OUT.filter(([k]) => typeof out[k] === "number")
          .map(([k, label, unit]) => `<div><b>${esc(Number(out[k]).toLocaleString(undefined, { maximumSignificantDigits: 5 }))} ${unit}</b><small>${label}</small></div>`)
          .join("");
        return `<div class="inv-evidence"><div class="inv-label">ThermalFEA calculation · ${esc(e.calculation_id || "")}</div><div class="inv-metrics">${cells}</div><small>${esc(e.executed_case || "")} · ${esc(e.method || "")}</small>${fold(`ev-${e.calculation_id}`, "Calculation basis", `${(e.assumptions || []).length ? `<ul>${e.assumptions.map((a) => `<li>${esc(typeof a === "string" ? a : JSON.stringify(a))}</li>`).join("")}</ul>` : ""}${jsonBlock(e)}`)}<small>Computed by ThermalFEA (read-only analytical estimate), separate from the model's interpretation.</small></div>`;
      })
      .join("");
    // 2C.2A: the original is the stored text exactly as the model returned it (before
    // trimming and intent-marker removal); older records fall back to the displayed text.
    const lastResp = (q?.responses || []).slice(-1)[0];
    const origText = typeof lastResp?.original?.text === "string" ? lastResp.original.text : null;
    const origLabel = origText != null ? "Original response (as returned by the model)" : "Displayed text (no original recorded)";
    const reply = q?.response_text
      ? `<div class="inv-answer md-body">${renderSafeMarkdown(q.response_text)}</div>${fold(`orig-${index}`, origLabel, `<pre class="inv-raw">${esc(origText ?? q.response_text)}</pre>${(lastResp?.transformations || []).length ? `<small>Application transformations: ${esc(lastResp.transformations.join("; "))}</small>` : ""}`)}`
      : `<p>${esc(slot.error || (slot.outcome === "unattempted" ? "This question was not attempted." : "No reply text was recorded."))}</p>`;
    const refs = q && (q.attached_object_ids || []).length
      ? `<small>Attached · ${esc((q.sent_summaries || []).map((r) => r.name || r.id).join(", "))}</small>`
      : "";
    const exe = rec?.execution || null;
    const simNote = exe?.simulated
      ? `<p class="inv-note" role="note"><b>Simulated invocation</b> Selected profile ${esc(exe.selected_profile?.name || "")} (<span class="inv-mono">${esc(exe.selected_profile?.model || "")}</span>). Executed by: ${esc(exe.execution_label || "offline fixture")}; usage is synthetic. Not live model evidence.</p>`
      : exe && exe.execution_path === "unknown"
        ? `<p class="inv-warn" role="note"><b>Unknown transport</b> This reply is not verified as coming from ${esc(exe.selected_profile?.model || "the selected model")}.</p>`
      : "";
    const html = `<div class="inv-line">${tag(outcomeLabel(slot), warn)}<small>${esc(prof?.name || "")} · <span class="inv-mono">${esc(modelLabel(rec?.provider_reported_model || prof?.model || "", exe?.execution_path ? runPath({ execution_path: { key: exe.execution_path } }) : currentPath()))}</span> · Repeat ${slot.repetition}</small></div>${simNote}
      <h2 class="inv-hero inv-text">${esc(promptText)}</h2>${refs}${reply}${evidenceHtml}
      ${q ? fold(`insp-${index}`, "Agent Inspector · execution", '<div data-trace class="inv-trace"></div>') : ""}
      ${q ? fold(`raw-${index}`, "Structured record", jsonBlock(q)) : ""}
      ${!ok && slot.outcome !== "unattempted" ? `<p class="inv-muted">${esc(data?.error || "Record unavailable.")}</p>` : ""}
      <div class="inv-line inv-block">${pos > 0 ? btn("← Previous", `inspect:${rows[pos - 1].index}`) : "<span></span>"}<small>${pos + 1} of ${rows.length}</small>${pos < rows.length - 1 ? btn("Next →", `inspect:${rows[pos + 1].index}`) : "<span></span>"}</div>`;
    openPop(`Question ${slot.index} of ${S.run.counts.planned}`, html, { kind: "record", slot: index });
    const box = popBody.querySelector("[data-trace]");
    if (box && q) renderTraceExecution(box, { trace: { ...q, request_id: q.question_id }, conversationId: `run:${S.run.run_id}` });
  }

  // --------------------------------------------------------------- actions
  async function makePlan() {
    S.busy = true;
    render();
    await loadAgents(); // review always binds the latest saved revisions
    const prof = S.selected.map((k) => {
      if (k === "active") return { kind: "active", settings_fingerprint: activeProfile()?.settings_fingerprint };
      const c = cardFor(k);
      return { kind: "saved", profile_id: k, revision: c?.profile?.revision, settings_fingerprint: c?.profile?.settings_fingerprint };
    });
    const s = suite();
    const source = forLoaded(s)
      ? { snapshot_handle: pageLoaded()?.handle || "" }
      : { sample_key: S.sampleKey, confirm_sample_override: Boolean(s && S.sampleKey !== s.source.sample_key) };
    const { ok, data } = await api("/api/live/runner/plan", {
      suite_id: S.suiteId,
      suite_revision: s?.revision,
      ...source,
      profiles: prof,
      mode: S.mode,
      repetitions: S.reps,
    });
    S.busy = false;
    if (!ok) {
      say(data?.error || "The investigation could not be prepared.", true);
    } else {
      S.plan = data.plan;
      S.approveSharing = false; // each plan needs its own explicit approval
      S.stage = 1;
      say("");
    }
    render();
  }

  async function startRun() {
    if (!S.plan) return;
    S.busy = true;
    render();
    const approval = S.plan.source?.kind === "loaded" ? { approve_sharing: S.approveSharing === true } : {};
    const { ok, data } = await api("/api/live/runner/start", { plan_id: S.plan.plan_id, plan_fingerprint: S.plan.plan_fingerprint, ...approval });
    S.busy = false;
    if (!ok || !data?.run) {
      say(data?.error || "The investigation could not start. Review it again.", true);
      S.plan = null;
      S.stage = 0;
      await loadAgents();
      render();
      return;
    }
    S.run = data.run;
    S.plan = null; // a reviewed plan authorizes exactly one run
    S.approveSharing = false;
    S.stage = 2;
    S.events = [];
    say(data.duplicate_start ? "This plan was already started; showing its run." : "");
    pollRun(data.run.run_id);
    render();
  }

  function saveBlob(blob, name) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 3000);
  }

  async function downloadZip() {
    const token = getState().liveStatus?.csrf_token || "";
    const res = await fetch("/api/live/runner/download", {
      method: "POST",
      cache: "no-store",
      headers: { "Content-Type": "application/json", "X-ThermalFEA-Token": token },
      body: JSON.stringify({ run_id: S.run.run_id }),
    });
    if (!res.ok) {
      let msg = "Download failed.";
      try {
        msg = (await res.json())?.error || msg; // WB-46: pending or failed package
      } catch {
        /* keep the generic message */
      }
      say(msg, true);
      render();
      return;
    }
    const disp = res.headers.get("Content-Disposition") || "";
    const m = /filename="([^"]+)"/.exec(disp);
    saveBlob(await res.blob(), m ? m[1] : `thermalfea-${S.run.run_id}.zip`);
  }

  async function saveSuiteDoc(doc, expectedRevision) {
    const { ok, data } = await api("/api/live/runner/suites/save", { suite: portableSuite(doc), expected_revision: expectedRevision });
    if (!ok) return data?.error || "Save failed.";
    // WB-45: saving or importing never switches the engineering source.
    const fits = compatibleSuites([data.suite], S.sampleKey).length > 0;
    await loadSuites(fits ? data.suite.suite_id : null);
    invalidatePlan();
    say(
      fits
        ? `Saved "${data.suite.name}" (revision ${data.suite.revision}).`
        : `Saved "${data.suite.name}" (revision ${data.suite.revision}). It is written for ${suiteSourceKey(data.suite) === "loaded" ? "a loaded model or study" : "a built-in wall"}, so it is not offered for the engineering model chosen above. Choose that model to use it.`,
    );
    return null;
  }

  async function recover() {
    const { ok, data } = await api("/api/live/runner/status", {});
    if (S.run || S.stage !== 0) return; // a run was started or chosen meanwhile
    if (ok && data?.run) {
      S.run = data.run;
      S.stage = data.run.state === "running" ? 2 : 3;
      // WB-46: keep polling while either execution or packaging is unfinished.
      if (!data.terminal) pollRun(data.run.run_id);
    }
  }

  async function handle(act, el) {
    const [name, a1, a2] = act.split(":");
    switch (name) {
      case "preview": {
        const s = suite();
        if (s) openPop(`${s.name} · ${plural(s.prompts.length, "question")}`, questionList(s.prompts), { kind: "preview" });
        break;
      }
      case "edit":
        openEditor();
        break;
      case "lines":
        openPop(
          "Create from lines",
          `<label>Name<input class="inv-full" data-edit="lines-name" value="Pasted questions"></label><label class="inv-block">Written for<select class="inv-full" data-edit="lines-source">${pageLoaded() ? `<option value="loaded" ${S.sampleKey === "loaded" ? "selected" : ""}>${loadedTitle(pageLoaded())} (no references)</option>` : ""}${Object.entries(WALLS).map(([k, w]) => `<option value="${k}" ${(S.sampleKey || "wall") === k ? "selected" : ""}>${esc(w.label)}</option>`).join("")}</select></label><label class="inv-block">One question per line<textarea rows="8" class="inv-full" data-edit="lines-text"></textarea></label><p class="inv-danger" role="alert" data-lines-err></p>${btn("Save question set", "lines-save", "inv-primary inv-block")}`,
          { kind: "lines" },
        );
        break;
      case "lines-save": {
        const nm = pop.querySelector('[data-edit="lines-name"]').value.trim() || "Pasted questions";
        const doc = suiteFromLines(pop.querySelector('[data-edit="lines-text"]').value, {
          suiteId: `lines-${Date.now().toString(36)}`,
          name: nm,
          sampleKey: pop.querySelector('[data-edit="lines-source"]')?.value || S.sampleKey || "wall",
        });
        const err = doc.prompts.length ? await saveSuiteDoc(doc, null) : "Enter at least one non-empty line.";
        if (err) pop.querySelector("[data-lines-err]").textContent = err;
        else {
          pop.close();
          render();
        }
        break;
      }
      case "export": {
        const s = suite();
        if (s) saveBlob(new Blob([`${JSON.stringify(portableSuite(s), null, 2)}\n`], { type: "application/json" }), `${s.suite_id}-r${s.revision}.json`);
        break;
      }
      case "add-model":
        openModelForm();
        break;
      case "manage":
        openPop("Manage AI models", manageHtml(), { kind: "manage" });
        break;
      case "edit-model":
        openModelForm(S.agents.entries.find((p) => p.profile_id === a1));
        break;
      case "remove-model": {
        const p = S.agents.entries.find((x) => x.profile_id === a1);
        openPop(
          "Remove model?",
          `<p>Remove <b>${esc(p?.name)}</b> from this list${S.selected.includes(a1) ? " and the current selection" : ""}? The saved profile, your OpenRouter account and all past records are unaffected. You can add it back with Add existing profile.</p><div class="inv-row inv-block">${btn("Cancel", "manage")}${btn("Remove model", `remove-confirm:${a1}`, "inv-danger")}</div>`,
          { kind: "remove" },
        );
        break;
      }
      case "remove-confirm":
        await api("/api/live/runner/agents/remove", { profile_id: a1 });
        S.selected = S.selected.filter((k) => k !== a1);
        invalidatePlan();
        await loadAgents();
        openPop("Manage AI models", manageHtml(), { kind: "manage" });
        render();
        break;
      case "restore-model": {
        const pid = pop.querySelector("#inv-restore")?.value;
        if (pid) await api("/api/live/runner/agents/restore", { profile_id: pid });
        await loadAgents();
        openPop("Manage AI models", manageHtml(), { kind: "manage" });
        render();
        break;
      }
      case "model-save":
        await saveModel("save");
        break;
      case "model-copy":
        await saveModel("copy");
        break;
      case "model-reuse":
        await saveModel("reuse");
        break;
      case "catalog-load": {
        el.disabled = true;
        el.textContent = "Loading…";
        const { ok, data } = await api("/api/live/runner/catalog", {});
        S.catalog = ok ? data.models : null;
        S.catalogMsg = ok ? "" : data?.error || "Catalog unavailable. Paste an ID or model URL above.";
        S.open.add("catalog");
        refreshPop(modelFormHtml());
        break;
      }
      case "pick": {
        const m = (S.catalog || []).find((x) => x.id === act.slice(5));
        if (m) {
          form.mid = m.id;
          form.mn = m.name.slice(0, 80);
          form.preview = null;
          refreshPop(modelFormHtml());
          pop.querySelector("#inv-mid")?.focus();
        }
        break;
      }
      case "pop-close":
        pop.close();
        break;
      case "q-add":
        edit.prompts.push({ id: nextPromptId(edit.prompts), text: "", references: [] });
        refreshPop(editorHtml());
        break;
      case "q-up":
      case "q-down":
        edit.prompts = moveItem(edit.prompts, Number(a1), name === "q-up" ? -1 : 1);
        refreshPop(editorHtml());
        break;
      case "q-del":
        edit.prompts.splice(Number(a1), 1);
        refreshPop(editorHtml());
        break;
      case "ref-del":
        edit.prompts[Number(a1)].references.splice(Number(a2), 1);
        refreshPop(editorHtml());
        break;
      case "save-set": {
        const problems = draftProblems(edit);
        const err = problems.length ? problems.join(" ") : await saveSuiteDoc(edit, edit.isNew ? null : edit.revision);
        if (err) {
          edit.error = err;
          refreshPop(editorHtml());
        } else {
          pop.close();
          render();
        }
        break;
      }
      case "order-up":
      case "order-down":
        S.selected = moveItem(S.selected, Number(a1), name === "order-up" ? -1 : 1);
        invalidatePlan();
        render();
        break;
      case "rep-down":
      case "rep-up":
        S.reps = Math.max(1, Math.min(20, S.reps + (name === "rep-up" ? 1 : -1)));
        invalidatePlan();
        render();
        break;
      case "to-structure":
        body.querySelector("#inv-structure")?.scrollIntoView({ block: "center" });
        break;
      case "review":
        await makePlan();
        break;
      case "back":
        S.stage = 0;
        S.plan = null; // changes always require a fresh review
        render();
        break;
      case "start":
        await startRun();
        break;
      case "stop": {
        el.disabled = true;
        el.textContent = "Stopping…";
        const { data } = await api("/api/live/runner/stop", { run_id: S.run.run_id });
        if (data?.run) S.run = data.run;
        if (!patchRun()) render();
        break;
      }
      case "inspector":
        openRunInspector();
        break;
      case "inspect":
        await inspectSlot(Number(a1));
        break;
      case "download":
        await downloadZip();
        break;
      case "refresh-status":
        if (S.run) pollRun(S.run.run_id);
        render();
        break;
      case "new":
        recordGen += 1; // WB-35
        statusPoll.stop();
        eventsPoll.stop();
        S.run = null;
        S.plan = null;
        S.events = [];
        S.trace = null;
        S.filter = "all";
        S.stage = 0;
        say("");
        // WB-45: a new configuration starts from the engineering model on display.
        S.sourceChosen = false;
        S.sampleKey = defaultSource({ loaded: Boolean(pageLoaded()), sample: pageSample() });
        await Promise.all([loadSuites(S.suiteId), loadAgents()]);
        render();
        break;
      case "decline-sharing":
        S.plan = null;
        S.approveSharing = false;
        S.stage = 0;
        say("Sharing declined. Nothing was sent.");
        render();
        break;
      default:
        break;
    }
  }

  // --------------------------------------------------------------- events
  const onClick = async (e) => {
    const el = e.target.closest?.("[data-act]");
    if (!el || el.tagName === "SELECT" || el.tagName === "INPUT") return;
    e.preventDefault();
    await handle(el.getAttribute("data-act"), el);
  };
  body.addEventListener("click", onClick);
  pop.addEventListener("click", (e) => {
    if (e.target.closest?.("[data-trace]")) return; // Inspector navigation handles its own clicks
    onClick(e);
  });

  body.addEventListener("change", async (e) => {
    const act = e.target.getAttribute?.("data-act");
    if (act === "suite") {
      S.suiteId = e.target.value; // WB-45: the set never changes the chosen source
      invalidatePlan();
    } else if (act === "wall") {
      S.sampleKey = e.target.value;
      S.sourceChosen = true;
      S.suiteId = pickSuite(S.suites, S.sampleKey, S.suiteId);
      invalidatePlan();
    } else if (act === "approve-sharing") {
      S.approveSharing = e.target.checked;
    } else if (act === "agent") {
      const k = e.target.value;
      S.selected = e.target.checked ? [...S.selected, k] : S.selected.filter((x) => x !== k);
      invalidatePlan();
    } else if (act === "mode") {
      S.mode = e.target.value;
      invalidatePlan();
    } else if (act === "filter") {
      recordGen += 1; // WB-35
      S.filter = e.target.value;
    } else if (act === "import") {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const doc = JSON.parse(await file.text());
        const exists = S.suites.find((s) => s.suite_id === doc.suite_id);
        const err = exists?.builtin
          ? "That set uses a built-in identifier. Change suite_id in the file, or edit a copy of the built-in."
          : await saveSuiteDoc(doc, exists ? exists.revision : null);
        if (err) say(err, true);
      } catch (err) {
        say(`Import failed: ${err.message}`, true);
      }
      e.target.value = "";
    } else return;
    render();
  });

  pop.addEventListener("input", (e) => {
    const k = e.target.getAttribute?.("data-edit");
    if (!k) return;
    if (k === "name" && edit) edit.name = e.target.value;
    else if (k.startsWith("text:") && edit) edit.prompts[Number(k.slice(5))].text = e.target.value;
    else if (k === "mid" && form) {
      form.mid = e.target.value;
      form.preview = null;
    } else if (k === "mn" && form) {
      form.mn = e.target.value;
      form.preview = null;
    } else if (k === "catalog-search" && form) {
      form.search = e.target.value;
      const hits = pop.querySelector("[data-hits]");
      if (hits) hits.innerHTML = catalogHits();
    }
  });
  pop.addEventListener("change", (e) => {
    const k = e.target.getAttribute?.("data-edit");
    if (k?.startsWith("ref:") && e.target.value && edit) {
      edit.prompts[Number(k.slice(4))].references.push(e.target.value);
      refreshPop(editorHtml());
    }
  });
  pop.addEventListener("submit", async (e) => {
    if (!e.target.matches("[data-model-form]")) return;
    e.preventDefault();
    await previewModel();
  });
  // Remember disclosure choices for the page session (survives re-renders and polling).
  const onToggle = (e) => {
    const id = e.target?.dataset?.fold;
    if (id && e.target.isConnected) S.open[e.target.open ? "add" : "delete"](id);
  };
  body.addEventListener("toggle", onToggle, true);
  pop.addEventListener("toggle", onToggle, true);

  button.addEventListener("click", async () => {
    if (!dialog.open) dialog.showModal();
    render();
    if (!S.loaded) {
      S.loaded = true;
      await Promise.all([loadSuites(), loadAgents()]);
      if (!S.run && S.stage === 0) await recover();
    } else {
      await loadAgents();
    }
    // WB-46: a reopened window resumes status polling for an unfinished package.
    if (S.run && !runFinished(S.run) && !statusPoll.active()) pollRun(S.run.run_id);
    render();
  });
  dialog.querySelector("[data-run-close]")?.addEventListener("click", () => dialog.close());

  return { state: S, render };
}
