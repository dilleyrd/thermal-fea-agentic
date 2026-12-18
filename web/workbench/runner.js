/**
 * Investigations panel: Automated Investigation Runner UI (2C.0.3).
 *
 * Setup (suite, sample, profiles, mode) -> one explicit review -> start -> progress -> ZIP.
 * Server owns plans, progress and artifacts; this module only renders and sends explicit
 * owner actions. Polling uses the request-scoped poll manager (WB-28/WB-30) and repaints
 * only this panel. Nothing here grades, ranks or interprets model replies.
 */

import { createPollManager } from "./live_poll.js";
import { esc } from "./viewport.js";

const SUITE_SCHEMA = "thermalfea-prompt-suite/1";
const SAMPLES = [
  { key: "wall", label: "Reference wall" },
  { key: "wall_asymmetric", label: "Asymmetric wall" },
];

// ---------------------------------------------------------------------------
// Pure helpers (unit-tested in Node)
// ---------------------------------------------------------------------------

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
    source: { kind: "sample", sample_key: sampleKey },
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

/** Planned question and conversation counts shown before review. */
export function planCounts({ profiles, prompts, repetitions, mode }) {
  const questions = profiles * prompts * repetitions;
  const conversations = profiles * repetitions * (mode === "independent" ? prompts : 1);
  return { questions, conversations };
}

/** Client-side checks mirrored by the server (server remains authoritative). */
export function draftProblems(draft) {
  const out = [];
  if (!draft || !Array.isArray(draft.prompts) || !draft.prompts.length) {
    return ["Add at least one prompt."];
  }
  const seen = new Set();
  draft.prompts.forEach((p, i) => {
    if (!String(p.text || "").trim()) out.push(`Prompt ${i + 1} is empty.`);
    if (seen.has(p.id)) out.push(`Duplicate prompt id ${p.id}.`);
    seen.add(p.id);
  });
  return out;
}

/** Human label for an operational slot outcome (never a quality judgment). */
export function outcomeLabel(outcome) {
  return (
    {
      completed: "Completed",
      returned_incomplete: "Returned incomplete",
      failed: "Failed",
      interrupted: "Interrupted",
      unattempted: "Not attempted",
      running: "Running…",
    }[outcome] || outcome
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

// ---------------------------------------------------------------------------
// Panel
// ---------------------------------------------------------------------------

export function initRunner({ button, dialog, body, getState, api }) {
  const S = {
    view: "setup",
    suites: [],
    suiteId: "historical",
    draft: null,
    dirty: false,
    newSuiteName: "",
    pasteText: "",
    sampleKey: null,
    confirmOverride: false,
    selected: [], // ordered selection keys: "active" or saved profile_id
    mode: "continuous",
    reps: 1,
    plan: null,
    run: null,
    events: [],
    msg: "",
    err: false,
    busy: false,
  };

  const statusPoll = createPollManager({
    request: (owner) =>
      api("/api/live/runner/status", {
        run_id: owner.batchId,
        ...(owner.token ? { since_token: owner.token } : {}),
      }),
    onUpdate: (owner, data) => {
      if (!data.run) return;
      S.run = data.run;
      const cur = data.run.current;
      const evOwner = eventsPoll.active();
      if (cur && cur.request_id && (!evOwner || evOwner.requestId !== cur.request_id)) {
        S.events = [];
        eventsPoll.start({
          scope: "runner-events",
          batchId: owner.batchId,
          slot: cur.slot,
          requestId: cur.request_id,
        });
      }
      render();
    },
    onTerminal: () => {
      eventsPoll.stop();
      render();
    },
    intervalMs: 400,
    firstDelayMs: 0,
  });

  const eventsPoll = createPollManager({
    request: (owner) =>
      api("/api/live/runner/events", {
        run_id: owner.batchId,
        request_id: owner.requestId,
        after_seq: owner.cursor,
        ...(owner.token ? { since_token: owner.token } : {}),
      }),
    onUpdate: (_owner, data) => {
      if (data.trace && Array.isArray(data.trace.events)) {
        S.events = data.trace.events.slice(-14);
        renderEvents();
      }
    },
    intervalMs: 400,
    firstDelayMs: 0,
  });

  const say = (msg, err = false) => {
    S.msg = msg;
    S.err = err;
  };

  const current = () => S.suites.find((s) => s.suite_id === S.suiteId) || null;
  const savedProfiles = () => getState().liveStatus?.profiles_state?.profiles || [];
  const activeProfile = () => getState().liveStatus?.active_profile || null;
  const isFixture = () => Boolean(getState().liveStatus?.config?.is_fixture);
  const pageSnapshot = () => getState().snapshot || null;
  const pageSample = () => pageSnapshot()?.meta?.source?.sample_key || null;

  function invalidatePlan() {
    S.plan = null;
  }

  async function loadSuites(selectId = null) {
    const { ok, data } = await api("/api/live/runner/suites", {});
    if (!ok) {
      say(data?.error || "Could not load suites.", true);
      return;
    }
    S.suites = data.suites || [];
    if (selectId) S.suiteId = selectId;
    if (!current() && S.suites.length) S.suiteId = S.suites[0].suite_id;
    selectSuite(S.suiteId);
  }

  function selectSuite(id) {
    S.suiteId = id;
    const s = current();
    S.draft = s ? JSON.parse(JSON.stringify(s)) : null;
    S.dirty = false;
    S.sampleKey = s ? s.source.sample_key : null;
    S.confirmOverride = false;
    invalidatePlan();
  }

  async function recover() {
    const { ok, data } = await api("/api/live/runner/status", {});
    if (ok && data?.run) {
      S.run = data.run;
      S.view = "progress";
      if (data.run.state === "running") statusPoll.start({ scope: "runner", batchId: data.run.run_id });
    }
  }

  // ------------------------------------------------------------------ render
  function modeBanner() {
    const sim = S.plan ? S.plan.execution_mode === "simulated" : S.run
      ? S.run.execution_mode === "simulated" : isFixture();
    return sim
      ? '<div class="run-mode sim" role="status"><b>SIMULATED</b> · offline fixture answers locally. Nothing is sent to a model provider. Not live model evidence.</div>'
      : '<div class="run-mode live" role="status"><b>LIVE</b> · questions are sent to the selected OpenRouter models and billed to your account.</div>';
  }

  function refName(id) {
    const o = (pageSnapshot()?.objects || []).find((x) => x.id === id);
    return o ? o.name : null;
  }

  function renderPrompt(p, i, editable, canPick) {
    const objs = canPick ? pageSnapshot()?.objects || [] : [];
    const refs = (p.references || [])
      .map((r, ri) => {
        const nm = refName(r);
        return `<span class="run-chip ${nm ? "" : "stale"}" title="${esc(r)}">${esc(nm || "Unresolved ID · rebind")}${
          editable ? ` <button type="button" class="plain" data-run-act="ref-del" data-i="${i}" data-r="${ri}" aria-label="Remove reference ${esc(nm || r)}">✕</button>` : ""
        }</span>`;
      })
      .join("");
    const picker =
      editable && canPick
        ? `<select data-run-act="ref-add" data-i="${i}" aria-label="Add reference to prompt ${i + 1}"><option value="">+ Reference…</option>${objs
            .filter((o) => !(p.references || []).includes(o.id))
            .map((o) => `<option value="${esc(o.id)}">${esc(o.name)} (${esc(o.kind || "")})</option>`)
            .join("")}</select>`
        : "";
    const tools = editable
      ? `<div class="row" style="gap:4px">
          <button type="button" data-run-act="p-up" data-i="${i}" aria-label="Move prompt ${i + 1} up">↑</button>
          <button type="button" data-run-act="p-down" data-i="${i}" aria-label="Move prompt ${i + 1} down">↓</button>
          <button type="button" data-run-act="p-dup" data-i="${i}" aria-label="Duplicate prompt ${i + 1}">Duplicate</button>
          <button type="button" data-run-act="p-del" data-i="${i}" aria-label="Remove prompt ${i + 1}">Remove</button>
        </div>`
      : "";
    return `<li class="run-prompt">
      <div class="row wrap" style="gap:6px"><b class="mono">${i + 1}. ${esc(p.id)}</b>${tools}</div>
      <textarea rows="2" data-run-field="text" data-i="${i}" aria-label="Prompt ${i + 1} text" ${editable ? "" : "readonly"}>${esc(p.text)}</textarea>
      <div class="row wrap" style="gap:4px">${refs || '<span class="sub">No references</span>'}${picker}</div>
    </li>`;
  }

  function renderSetup() {
    const s = current();
    const d = S.draft;
    const editable = Boolean(d && s && !s.builtin);
    const canPick = Boolean(d && pageSample() === d.source.sample_key);
    const sel = S.selected;
    const saved = savedProfiles();
    const act = activeProfile();
    const profRows = [
      act
        ? { key: "active", label: `Current active settings (snapshot) · ${act.name}`, settings: act.settings, ok: true }
        : null,
      ...saved.map((p) => ({
        key: p.profile_id,
        label: `${p.name} v${p.revision}`,
        settings: p.settings,
        ok: p.support ? p.support.activatable !== false : true,
      })),
    ].filter(Boolean);
    const describe = (st) =>
      `${esc(st.model)} · effort ${esc(st.reasoning_effort || "default")} · ${esc(String(st.max_output_tokens))} tok · history ${esc(st.history_mode)}${st.history_mode === "recent" ? ` ${st.recent_exchanges}` : ""} · ≤${st.max_provider_calls_per_ask} calls/≤${st.max_tool_calls_per_ask} tools`;
    const counts = planCounts({
      profiles: sel.length,
      prompts: d ? d.prompts.length : 0,
      repetitions: S.reps,
      mode: S.mode,
    });
    const override = d && S.sampleKey && S.sampleKey !== d.source.sample_key;
    const problems = draftProblems(d);
    return `
      <section class="run-sec" aria-labelledby="run-h-suite">
        <h3 id="run-h-suite">1 · Prompt suite</h3>
        <div class="row wrap" style="gap:6px">
          <label class="sr-only" for="run-suite">Suite</label>
          <select id="run-suite" data-run-act="suite">${S.suites
            .map((x) => `<option value="${esc(x.suite_id)}" ${x.suite_id === S.suiteId ? "selected" : ""}>${esc(x.name)} · r${x.revision}${x.builtin ? " · built-in" : ""}</option>`)
            .join("")}</select>
          <button type="button" data-run-act="export-suite">Export JSON</button>
          <label class="file-btn">Import JSON<input type="file" accept="application/json,.json" data-run-act="import" class="sr-only"></label>
          ${editable ? `<button type="button" class="p" data-run-act="save" ${S.dirty && !problems.length ? "" : "disabled"}>Save as r${(s?.revision || 0) + 1}</button>` : ""}
        </div>
        <div class="row wrap" style="gap:6px;margin-top:6px">
          <label class="sr-only" for="run-copy-name">Name for an editable copy</label>
          <input id="run-copy-name" data-run-field="copy-name" placeholder="Name for an editable copy" value="${esc(S.newSuiteName)}">
          <button type="button" data-run-act="duplicate">Duplicate as editable copy</button>
        </div>
        ${s?.builtin ? '<p class="sub">Built-in suites are read-only. Duplicate one to edit it.</p>' : ""}
        ${s ? `<p class="sub mono">Fingerprint ${esc((s.fingerprint || "").slice(0, 12))} · designed for ${esc(s.source.sample_key)}</p>` : ""}
        ${!canPick && d ? `<p class="sub">References are chosen from the wall loaded in the page. Load ${esc(d.source.sample_key)} in the header to add or rebind references.</p>` : ""}
        <ol class="run-prompts">${d ? d.prompts.map((p, i) => renderPrompt(p, i, editable, canPick)).join("") : ""}</ol>
        ${editable ? '<button type="button" data-run-act="p-add">+ Add prompt</button>' : ""}
        ${problems.length && editable ? `<p class="run-err">${esc(problems.join(" "))}</p>` : ""}
        <details class="run-paste"><summary>New suite from pasted text (one prompt per line)</summary>
          <textarea rows="4" data-run-field="paste" aria-label="Prompts, one per line">${esc(S.pasteText)}</textarea>
          <button type="button" data-run-act="from-paste">Create suite from lines</button>
        </details>
      </section>
      <section class="run-sec" aria-labelledby="run-h-src">
        <h3 id="run-h-src">2 · Wall</h3>
        <div class="row wrap" style="gap:8px">${SAMPLES.map(
          (x) => `<label><input type="radio" name="run-sample" value="${x.key}" data-run-act="sample" ${S.sampleKey === x.key ? "checked" : ""}> ${esc(x.label)}${d && d.source.sample_key === x.key ? " (suite default)" : ""}</label>`,
        ).join("")}</div>
        ${override ? `<label class="run-warn"><input type="checkbox" data-run-act="confirm-override" ${S.confirmOverride ? "checked" : ""}> Use ${esc(S.sampleKey)} instead of the suite's designated ${esc(d.source.sample_key)} (recorded in the plan)</label>` : ""}
      </section>
      <section class="run-sec" aria-labelledby="run-h-prof">
        <h3 id="run-h-prof">3 · Profiles (run in the order listed)</h3>
        <ul class="run-profiles">${profRows
          .map((r) => {
            const pos = sel.indexOf(r.key);
            return `<li><label><input type="checkbox" data-run-act="prof" value="${esc(r.key)}" ${pos >= 0 ? "checked" : ""} ${r.ok ? "" : "disabled"}> ${esc(r.label)}</label>
              <span class="sub mono">${describe(r.settings)}</span>${r.ok ? "" : ' <span class="run-err">needs correction before use</span>'}</li>`;
          })
          .join("") || '<li class="sub">No profiles. Apply or save one in Agent Inspector → Profiles & settings.</li>'}</ul>
        ${sel.length ? `<ol class="run-order">${sel
          .map((k, i) => {
            const r = profRows.find((x) => x.key === k);
            return `<li>${esc(r ? r.label : k)} <button type="button" data-run-act="o-up" data-i="${i}" aria-label="Move profile ${i + 1} earlier">↑</button><button type="button" data-run-act="o-down" data-i="${i}" aria-label="Move profile ${i + 1} later">↓</button></li>`;
          })
          .join("")}</ol>` : ""}
      </section>
      <section class="run-sec" aria-labelledby="run-h-mode">
        <h3 id="run-h-mode">4 · Mode</h3>
        <div class="row wrap" style="gap:10px">
          <label><input type="radio" name="run-mode" value="continuous" data-run-act="mode" ${S.mode === "continuous" ? "checked" : ""}> Continuous (one conversation per profile and repetition)</label>
          <label><input type="radio" name="run-mode" value="independent" data-run-act="mode" ${S.mode === "independent" ? "checked" : ""}> Independent (fresh conversation per prompt)</label>
          <label>Repetitions <input type="number" min="1" max="20" value="${S.reps}" data-run-field="reps" style="width:64px"></label>
        </div>
        <p class="sub">${counts.questions} planned question(s) in ${counts.conversations} fresh conversation(s).</p>
      </section>
      <div class="row wrap" style="gap:8px">
        <button type="button" class="p" data-run-act="review" ${sel.length && d && !S.dirty && !problems.length && (!override || S.confirmOverride) ? "" : "disabled"}>Review plan…</button>
        ${S.dirty ? '<span class="sub">Save the suite before reviewing.</span>' : ""}
      </div>`;
  }

  function renderReview() {
    const p = S.plan;
    const st = (x) => x.settings;
    return `
      <section class="run-sec">
        <h3>Review this exact experiment</h3>
        <p>${esc(p.disclosure)}</p>
        <ul class="run-facts">
          <li><b>Suite:</b> ${esc(p.suite.name)} (${esc(p.suite.suite_id)}) r${p.suite.revision} · <span class="mono">${esc(p.suite.fingerprint.slice(0, 12))}</span></li>
          <li><b>Wall:</b> ${esc(p.source.model_name || p.source.sample_key)} (${esc(p.source.sample_key)}) · digest <span class="mono">${esc(String(p.source.physical_digest || "").slice(0, 12))}</span>${p.source.sample_override ? ` · <b>override</b> of designated ${esc(p.source.suite_designated_sample)}` : ""}</li>
          <li><b>Mode:</b> ${esc(p.mode)} · repetitions ${p.repetitions}</li>
          <li><b>Planned:</b> ${p.counts.questions} questions in ${p.counts.conversations} conversations · ceilings ≤${p.counts.provider_call_ceiling} provider calls, ≤${p.counts.tool_call_ceiling} tool calls (upper bounds, not estimates)</li>
        </ul>
        <table class="run-table"><thead><tr><th>#</th><th>Profile</th><th>Model</th><th>Effort</th><th>Max tokens</th><th>History</th><th>Guards</th></tr></thead><tbody>${p.profiles
          .map((x) => `<tr><td>${x.index}</td><td>${esc(x.name)}${x.ad_hoc ? " (snapshot)" : ` v${x.revision}`}</td><td class="mono">${esc(st(x).model)}</td><td>${esc(st(x).reasoning_effort || "default")}</td><td>${st(x).max_output_tokens}</td><td>${esc(st(x).history_mode)}${st(x).history_mode === "recent" ? ` ${st(x).recent_exchanges}` : ""}</td><td>≤${st(x).max_provider_calls_per_ask} calls · ≤${st(x).max_tool_calls_per_ask} tools · guard ${st(x).repeated_failure_guard}</td></tr>`)
          .join("")}</tbody></table>
        ${p.warnings.length ? `<ul class="run-warn">${p.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}
        <details><summary>Prompts exactly as they will be sent (${p.prompts.length})</summary><ol class="run-preview">${p.prompts
          .map((q, i) => `<li><b class="mono">${esc(q.id)}</b><pre>${esc(q.text)}</pre>${(p.prompt_references[i] || []).length ? `<div class="sub">References: ${p.prompt_references[i].map((r) => esc(r.name)).join(", ")}</div>` : ""}</li>`)
          .join("")}</ol></details>
        <p class="sub mono">Plan ${esc(p.plan_id)} · fingerprint ${esc(p.plan_fingerprint.slice(0, 16))}</p>
        <div class="row wrap" style="gap:8px">
          <button type="button" data-run-act="back">Back</button>
          <button type="button" class="p" data-run-act="start" ${S.busy ? "disabled" : ""}>Start run</button>
        </div>
      </section>`;
  }

  function renderProgress() {
    const r = S.run;
    if (!r) return '<p class="sub">No run.</p>';
    const c = r.current;
    const done = r.state !== "running";
    const pkg = r.package || {};
    const usage = r.usage?.active || {};
    const rows = r.slots
      .map((s) => {
        const prof = r.profiles[s.profile_index - 1];
        return `<tr class="${s.outcome}"><td>${s.index}</td><td>P${s.profile_index} ${esc(prof?.name || "")}</td><td>${s.repetition}</td><td>${esc(s.prompt_id)}</td><td>${esc(outcomeLabel(s.outcome))}</td><td>${esc(s.status || "—")}</td></tr>`;
      })
      .join("");
    return `
      <section class="run-sec" aria-live="polite">
        <h3>Run ${esc(r.run_id)} · ${esc(r.state)}${r.reason ? ` (${esc(r.reason)})` : ""}</h3>
        ${r.message ? `<p>${esc(r.message)}</p>` : ""}
        <p class="sub">${r.counts.completed} completed · ${r.counts.returned_incomplete} returned incomplete · ${r.counts.failed} failed · ${r.counts.interrupted} interrupted · ${r.counts.unattempted} not attempted · of ${r.counts.planned} · ${Math.round((r.wall_ms || 0) / 1000)} s elapsed</p>
        <p class="sub">Reported usage (process-wide): ${usage.provider_calls ?? 0} provider calls · ${usage.prompt_tokens ?? "—"} prompt / ${usage.completion_tokens ?? "—"} completion tokens</p>
        ${c ? `<div class="run-current"><b>Now:</b> slot ${c.slot} · P${c.profile_index} ${esc(c.profile_name)} · <span class="mono">${esc(c.model)}</span> · repetition ${c.repetition} · prompt ${c.prompt_index} ${esc(c.prompt_id)}<pre>${esc(c.prompt_text)}</pre><div class="sub">Execution trace (latest events)</div><ol class="run-events" id="run-events"></ol></div>` : ""}
        <div class="row wrap" style="gap:8px">
          ${done ? "" : `<button type="button" class="stop-btn" data-run-act="stop" ${r.stop_requested ? "disabled" : ""}>${r.stop_requested ? "Stop requested…" : "■ Stop run"}</button>`}
          <button type="button" class="p" data-run-act="download" ${done && pkg.status !== "pending" ? "" : "disabled"}>Download ZIP</button>
          ${done ? '<button type="button" data-run-act="new">New plan</button>' : ""}
          ${done ? `<span class="sub">Package: ${esc(pkg.status)}${(pkg.validation_errors || []).length ? ` · ${pkg.validation_errors.length} limitation(s) listed in manifest.json` : ""}</span>` : ""}
        </div>
        <table class="run-table"><thead><tr><th>Slot</th><th>Profile</th><th>Rep</th><th>Prompt</th><th>Outcome</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table>
      </section>`;
  }

  function renderEvents() {
    const el = body.querySelector("#run-events");
    if (!el) return;
    el.innerHTML = S.events
      .map((e) => `<li><span class="mono">#${String(e.seq).padStart(2, "0")}</span> ${esc(e.type)}</li>`)
      .join("");
  }

  function render() {
    if (!dialog.open) return;
    const msg = S.msg ? `<p class="${S.err ? "run-err" : "run-ok"}" role="status">${esc(S.msg)}</p>` : "";
    const viewHtml = S.view === "review" && S.plan ? renderReview() : S.view === "progress" ? renderProgress() : renderSetup();
    body.innerHTML = `${modeBanner()}${msg}${viewHtml}`;
    renderEvents();
  }

  // ------------------------------------------------------------------ actions
  async function makePlan() {
    S.busy = true;
    const prof = S.selected.map((k) => {
      if (k === "active") {
        return { kind: "active", settings_fingerprint: activeProfile()?.settings_fingerprint };
      }
      const p = savedProfiles().find((x) => x.profile_id === k);
      return { kind: "saved", profile_id: k, revision: p?.revision, settings_fingerprint: p?.settings_fingerprint };
    });
    const { ok, data } = await api("/api/live/runner/plan", {
      suite_id: S.suiteId,
      suite_revision: current()?.revision,
      sample_key: S.sampleKey,
      confirm_sample_override: S.confirmOverride,
      profiles: prof,
      mode: S.mode,
      repetitions: S.reps,
    });
    S.busy = false;
    if (!ok) {
      say(data?.error || "The plan could not be prepared.", true);
      return;
    }
    S.plan = data.plan;
    S.view = "review";
    say("");
  }

  async function startRun() {
    if (!S.plan) return;
    S.busy = true;
    render();
    const { ok, data } = await api("/api/live/runner/start", {
      plan_id: S.plan.plan_id,
      plan_fingerprint: S.plan.plan_fingerprint,
    });
    S.busy = false;
    if (!ok || !data?.run) {
      say(data?.error || "The run could not start.", true);
      S.plan = null;
      S.view = "setup";
      render();
      return;
    }
    S.run = data.run;
    S.plan = null; // a reviewed plan authorizes exactly one run
    S.view = "progress";
    say(data.duplicate_start ? "This plan was already started; showing its run." : "");
    statusPoll.start({ scope: "runner", batchId: data.run.run_id });
    render();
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
      say("Download failed.", true);
      render();
      return;
    }
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `thermalfea-${S.run.run_id}.zip`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  function downloadJson(obj, name) {
    const blob = new Blob([`${JSON.stringify(obj, null, 2)}\n`], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  async function saveDraft(suite, expectedRevision) {
    const { ok, data } = await api("/api/live/runner/suites/save", {
      suite: portableSuite(suite),
      expected_revision: expectedRevision,
    });
    if (!ok) {
      say(data?.error || "Save failed.", true);
      return false;
    }
    say(`Saved ${data.suite.name} r${data.suite.revision}.`);
    await loadSuites(data.suite.suite_id);
    return true;
  }

  const slug = (name) =>
    `${String(name || "suite").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "suite"}-${Date.now().toString(36)}`;

  function editDraft(fn) {
    fn(S.draft);
    S.dirty = true;
    invalidatePlan();
    render();
  }

  body.addEventListener("input", (e) => {
    const f = e.target.getAttribute?.("data-run-field");
    if (!f) return;
    if (f === "text") {
      const i = Number(e.target.dataset.i);
      if (S.draft && S.draft.prompts[i]) {
        S.draft.prompts[i].text = e.target.value;
        S.dirty = true;
        invalidatePlan();
        const save = body.querySelector('[data-run-act="save"]');
        if (save) save.disabled = Boolean(draftProblems(S.draft).length);
        const rev = body.querySelector('[data-run-act="review"]');
        if (rev) rev.disabled = true;
      }
    } else if (f === "paste") S.pasteText = e.target.value;
    else if (f === "copy-name") S.newSuiteName = e.target.value;
    else if (f === "reps") {
      const n = Math.max(1, Math.min(20, Number.parseInt(e.target.value, 10) || 1));
      S.reps = n;
      invalidatePlan();
    }
  });

  body.addEventListener("change", async (e) => {
    const act = e.target.getAttribute?.("data-run-act");
    if (!act) return;
    if (act === "reps") return;
    if (act === "suite") {
      if (S.dirty && !window.confirm("Discard unsaved suite edits?")) {
        e.target.value = S.suiteId;
        return;
      }
      selectSuite(e.target.value);
    } else if (act === "sample") {
      S.sampleKey = e.target.value;
      S.confirmOverride = false;
      invalidatePlan();
    } else if (act === "confirm-override") {
      S.confirmOverride = e.target.checked;
      invalidatePlan();
    } else if (act === "prof") {
      const k = e.target.value;
      S.selected = e.target.checked ? [...S.selected, k] : S.selected.filter((x) => x !== k);
      invalidatePlan();
    } else if (act === "mode") {
      S.mode = e.target.value;
      invalidatePlan();
    } else if (act === "ref-add") {
      const i = Number(e.target.dataset.i);
      const id = e.target.value;
      if (id) editDraft((d) => d.prompts[i].references.push(id));
      return;
    } else if (act === "import") {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const doc = JSON.parse(await file.text());
        const exists = S.suites.find((s) => s.suite_id === doc.suite_id);
        if (exists?.builtin) {
          say("That suite id belongs to a built-in suite. Change suite_id in the file, or duplicate the built-in.", true);
        } else {
          await saveDraft(doc, exists ? exists.revision : null);
        }
      } catch (err) {
        say(`Import failed: ${err.message}`, true);
      }
    }
    render();
  });

  body.addEventListener("click", async (e) => {
    const btn = e.target.closest?.("[data-run-act]");
    if (!btn || btn.tagName === "SELECT" || btn.tagName === "INPUT") return;
    const act = btn.getAttribute("data-run-act");
    const i = Number(btn.dataset.i);
    if (act === "p-up") editDraft((d) => (d.prompts = moveItem(d.prompts, i, -1)));
    else if (act === "p-down") editDraft((d) => (d.prompts = moveItem(d.prompts, i, 1)));
    else if (act === "p-del") editDraft((d) => d.prompts.splice(i, 1));
    else if (act === "p-dup")
      editDraft((d) => d.prompts.splice(i + 1, 0, { ...JSON.parse(JSON.stringify(d.prompts[i])), id: nextPromptId(d.prompts) }));
    else if (act === "p-add")
      editDraft((d) => d.prompts.push({ id: nextPromptId(d.prompts), text: "", references: [] }));
    else if (act === "ref-del") editDraft((d) => d.prompts[i].references.splice(Number(btn.dataset.r), 1));
    else if (act === "o-up" || act === "o-down") {
      S.selected = moveItem(S.selected, i, act === "o-up" ? -1 : 1);
      invalidatePlan();
      render();
    } else if (act === "save") {
      await saveDraft(S.draft, current()?.revision ?? null);
      render();
    } else if (act === "duplicate") {
      const s = current();
      if (!s) return;
      const name = S.newSuiteName.trim() || `${s.name} (copy)`;
      const { ok, data } = await api("/api/live/runner/suites/duplicate", {
        suite_id: s.suite_id,
        new_suite_id: slug(name),
        new_name: name,
      });
      if (ok) {
        S.newSuiteName = "";
        say(`Created editable copy "${data.suite.name}".`);
        await loadSuites(data.suite.suite_id);
      } else say(data?.error || "Duplicate failed.", true);
      render();
    } else if (act === "from-paste") {
      const name = S.newSuiteName.trim() || "Pasted suite";
      const suite = suiteFromLines(S.pasteText, {
        suiteId: slug(name),
        name,
        sampleKey: pageSample() || "wall",
      });
      if (!suite.prompts.length) say("Paste at least one non-empty line.", true);
      else if (await saveDraft(suite, null)) S.pasteText = "";
      render();
    } else if (act === "export-suite") {
      const s = current();
      if (s) downloadJson(portableSuite(s), `${s.suite_id}-r${s.revision}.json`);
    } else if (act === "review") {
      await makePlan();
      render();
    } else if (act === "back") {
      S.view = "setup";
      S.plan = null;
      render();
    } else if (act === "start") await startRun();
    else if (act === "stop") {
      btn.disabled = true;
      const { data } = await api("/api/live/runner/stop", { run_id: S.run.run_id });
      if (data?.run) S.run = data.run;
      render();
    } else if (act === "download") await downloadZip();
    else if (act === "new") {
      S.view = "setup";
      S.run = null;
      S.events = [];
      say("");
      await loadSuites(S.suiteId);
      render();
    }
  });

  button.addEventListener("click", async () => {
    if (!dialog.open) dialog.showModal();
    say("");
    render();
    if (!S.suites.length) await loadSuites();
    if (!S.run && S.view === "setup") await recover(); // page refresh: reattach to a run
    render();
  });
  dialog.querySelector("[data-run-close]")?.addEventListener("click", () => dialog.close());

  return { state: S, render, recover };
}
