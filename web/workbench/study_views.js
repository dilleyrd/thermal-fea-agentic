/**
 * HTML builders of the five-stage Workbench (3A.2). Pure: state in, markup out, no DOM.
 *
 * Every engineering value comes from a server view: the validated candidate, the saved
 * revision or a stored readback. Titles, names and replies are escaped.
 */

import {
  STAGES, activeJob, sharedSelection, eligibleRuns, fieldText, jobText, kelvin, duration, exactSeconds, listSolutionText, longTime, plainEvidence, plateSummary, runStatusLabel, seconds, shortRun,
  shownRuns, studyAccess, unconfirmedCurrent,
} from "./study_model.js";
import { chartSvg } from "./wb_chart.js";
import { revName } from "./rev.js";

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const icon = (id) => `<svg class="sx-ico" viewBox="0 0 24 24" aria-hidden="true"><use href="#tfea-${id}"/></svg>`;
export const mono = (s) => `<span class="sx-mono">${esc(s)}</span>`;
export const kv = (k, v) => `<div class="sx-kv"><span>${esc(k)}</span><b>${v}</b></div>`;
const btn = (act, text, { cls = "", attrs = "", id = "" } = {}) => `<button type="button" class="${cls}" data-sx-act="${act}"${id ? ` data-testid="${id}"` : ""} ${attrs}>${text}</button>`;
export { btn };

export function whenText(t) {
  if (!t) return "";
  return new Date(t * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function stageNav(info, current) {
  return STAGES.map(([id, label], i) => {
    const s = info[id] || {};
    return `<button type="button" class="sx-stage${id === current ? " sel" : ""}${s.attention ? " attention" : ""}${s.ready ? "" : " idle"}" data-sx-stage="${id}" data-testid="sx-stage-${id}" ${id === current ? 'aria-current="step"' : ""}><b>${i + 1} ${label}</b><small>${esc(s.note || "")}</small></button>`;
  }).join("");
}

/** Studies: new, local studies (newest first) and a separate read-only area. */
export function studiesHtml({ studies, sources, folder, currentKey, unsaved }) {
  const dup = {};
  for (const s of studies) dup[s.title] = (dup[s.title] || 0) + 1;
  const rows = studies.map((s) => {
    const a = studyAccess(s);
    return `<tr data-testid="sx-study-${esc(s.study_key)}" class="${s.study_key === currentKey ? "sel" : ""}">
      <td><b class="sx-elide" title="${esc(s.title)}">${esc(s.title)}</b>${dup[s.title] > 1 ? `<small>${mono(s.study_key)}</small>` : ""}</td>
      <td>${s.saved_revision ? revName(s.saved_revision) : "Rev0 · Blank study"}</td><td>${esc(listSolutionText(s))}</td>
      <td>${esc(whenText(s.time))}<small>${esc(s.time_basis)}</small>${s.last_opened ? `<small data-testid="sx-last-opened">Last opened ${esc(whenText(s.last_opened))}</small>` : ""}</td>
      <td>${esc(a.text)}${s.access === "other_process" ? "<small>Close it there, or let the solve finish, then refresh.</small>" : ""}${s.access === "current_tab" && unsaved ? "<small>has unsaved work</small>" : ""}</td>
      <td>${btn(a.act === "refresh" ? "studies" : "open-study", esc(a.action), { cls: a.act === "transfer" || a.act === "refresh" ? "" : "p", id: `sx-open-${esc(s.study_key)}`, attrs: `data-key="${esc(s.study_key)}" data-how="${a.act}"` })}
      <details><summary>Details</summary><small>Key ${mono(s.study_key)}<br>${esc(s.runs)} recorded job(s)</small></details></td></tr>`;
  }).join("");
  const src = (sources || []).map((x) => `<li><a href="${esc(x.href)}" target="_blank" rel="noopener">View ${esc(x.label)} · read-only ↗</a></li>`).join("");
  return `<section class="sx-dialog-sec"><h3>New study</h3>
      <div class="row"><label for="sx-new-title">Title</label><input id="sx-new-title" type="text" value="Plate exercise" maxlength="60" data-testid="sx-new-title">${btn("create", "New study", { cls: "p", id: "sx-create" })}</div>
      <small class="sub">Letters, digits, spaces and _ - . ( ). Creates a blank local study; nothing is built or solved.</small></section>
    ${currentKey !== undefined ? `<section class="sx-dialog-sec"><h3>Files and examples</h3><div class="row">${btn("files-new", "New from an example or file", { id: "sx-files-new" })}${currentKey ? `${btn("files-cad", "Import CAD into this study", { id: "sx-files-cad" })}${btn("files-export", "Export", { id: "sx-files-export" })}${btn("files-copy", "Save a copy", { id: "sx-files-copy" })}` : ""}</div></section>` : ""}
    <section class="sx-dialog-sec"><h3>Recent studies</h3>
      ${rows ? `<table class="sx-table sx-studies" data-testid="sx-study-list"><thead><tr><th>Study</th><th>Saved</th><th>Solution</th><th>Date</th><th>Access</th><th>Action</th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="sub">No local studies yet.</p>'}
      <small class="sub">Stored in the folder “${esc(folder)}” chosen at launch.</small>
      ${studies.some((s) => s.last_opened) ? `<div class="row">${btn("clear-recent", "Clear last opened", { id: "sx-clear-recent" })}<small class="sub">Forgets when you opened each study, in this browser. No study is removed.</small></div>` : ""}</section>
    <section class="sx-dialog-sec" data-testid="sx-readonly"><h3>Examples and read-only inspection</h3>
      ${src ? `<ul class="sx-plain">${src}</ul>` : ""}
      <small class="sub">To inspect another file, launch with ${mono("scripts\\workbench.ps1 -Model FILE.tfea")} or ${mono("-Study FOLDER.tfstudy")}. It opens read-only and never becomes an editable study.</small></section>`;
}

/** Where the current values came from, naming the actor (application or owner). */
export function sourceText(pv) {
  const o = pv.origin || {};
  if (!o.proposal_id) return "Entered by you";
  const fixes = Object.entries(pv.origins || {}).filter(([, x]) => x.source === "owner_correction");
  const how = o.built_by !== "application" ? o.adoption === "automatic" ? "then updated by you" : "previewed at your request" : "previewed automatically by ThermalFEA";
  return `Proposed by the assistant, ${how}${fixes.length ? `. You changed ${fixes.map(([k, x]) => `${CHANGE_LABEL[k] || k} (proposed ${fieldValue(k, x.assistant_value)})`).join(", ")}` : ""}`;
}
const CHANGE_LABEL = { width: "width", height: "height", depth: "depth", "material.name": "material", "material.k": "conductivity",
  "edges.left": "left edge", "edges.right": "right edge", "edges.bottom": "bottom edge", "edges.top": "top edge", mesh_size: "mesh target" };
/** Text of one field value given on its own (not inside a definition). */
export function fieldValue(key, value) {
  if (key === "material.name") return String(value ?? "—");
  if (key === "material.k") return fieldText({ material: { k: value } }, key);
  if (key.startsWith("edges.")) return fieldText({ edges: [{ ...value, edge: key.slice(6) }] }, key);
  return fieldText({ [key]: value }, key);
}

/** The one review surface for direct entry and assistant proposals. */
export function reviewHtml({ view, updating, blockers, issues, lastApply }) {
  const pv = view.preview;
  const list = (xs) => `<ul class="sx-issues" data-testid="sx-review-issues">${xs.map((i) => `<li class="${esc(i.severity)}">${esc(i.message)}</li>`).join("")}</ul>`;
  if (!pv) {
    const saved = lastApply && lastApply.revision === view.study.saved_revision;
    return `<div class="sx-card" data-testid="sx-review-empty">${saved ? `<h3 data-testid="sx-saved">Saved ${revName(lastApply.revision)}</h3><p>You accepted this plate. No analysis was started.</p>
      <details><summary>View execution details</summary>${kv("Review", `<span class="sx-mono" data-testid="sx-saved-review">${esc(lastApply.proposal_id)}</span>`)}${kv("Owner approval", `<span class="sx-mono" data-testid="sx-saved-approval">${esc(lastApply.approval_id)}</span>`)}${kv("Journal entry", `<span data-testid="sx-saved-journal">${esc(lastApply.journal_seq)}</span>`)}${lastApply.replayed ? kv("Outcome", "recorded save returned; not saved twice") : ""}</details>`
      : `<h3>Nothing to review</h3><p>${updating ? "The plate is being checked." : issues.length ? "The draft is not complete yet:" : view.study.saved_revision ? `The draft matches saved ${revName(view.study.saved_revision)}. Change a value in Define to prepare a new revision.` : "Enter the plate in Define, directly or with the assistant."}</p>`}
      ${issues.length ? list(issues) : ""}</div>`;
  }
  const rev = pv.base_revision;
  const bad = (pv.issues || []).length;
  const head = updating ? "Updating the review" : pv.unchanged ? `Matches saved ${revName(rev)}` : pv.blocking ? "Plate needs attention" : "Plate ready for review";
  const ch = (pv.definition_changes || []).map((c) => `<tr><td>${esc(c.label)}</td><td>${esc(fieldValue(c.field, c.old))}</td><td>→</td><td><b>${esc(fieldValue(c.field, c.new))}</b></td></tr>`).join("");
  const hist = (pv.invalidates || []).map((r) => `${revName(r.revision)}`);
  const details = `<details data-testid="sx-exec-details"><summary>View execution details</summary>
      ${kv("Native review", `<span class="sx-mono" data-testid="sx-proposal-id">${esc(pv.proposal_id)}</span>`)}${kv("Candidate", mono(pv.candidate_hash))}${pv.origin?.proposal_id ? kv("Assistant proposal", mono(pv.origin.proposal_id)) : ""}
      <div class="sx-caps">Native model changes</div><ul class="sx-changes" data-testid="sx-native-changes">${(pv.changes || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
      <div class="sx-caps">Assumptions</div><ul class="sx-changes">${(pv.assumptions || []).map((a) => `<li>${esc(a.subject)}: ${esc(typeof a.value === "number" ? +a.value.toPrecision(6) : a.value)}${a.unit ? ` ${esc(a.unit)}` : ""}</li>`).join("")}</ul></details>`;
  return `<div class="sx-card review${updating ? " outdated" : ""}" data-testid="sx-review-card">
    <h3 data-testid="sx-review-status">${esc(head)}</h3><p class="sub">Unsaved · Based on ${revName(rev)}</p>
    ${ch ? `<div class="sx-caps">Change from ${revName(rev)}</div><table class="sx-table sx-diff" data-testid="sx-changes"><tbody>${ch}</tbody></table>` : ""}
    ${ch ? '<div class="sx-caps">Whole plate</div>' : ""}<ul class="sx-plain sx-summary" data-testid="sx-summary">${plateSummary(pv.definition).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
    <p class="sub" data-testid="sx-source">${esc(sourceText(pv))}.</p>
    ${bad ? list(pv.issues) : '<p class="sub" data-testid="sx-validated">Checked by ThermalFEA: complete values, and each edge resolved once on the built geometry.</p>'}
    ${hist.length ? `<p class="sx-note" data-testid="sx-impact">Saving makes ${esc([...new Set(hist)].join(", "))} historical. Its stored results stay available, and the new revision starts unsolved.${(pv.definition_changes || []).some((c) => c.field === "mesh_size") ? " The inspection mesh is dropped; generate a new one after saving if you want to look at it." : ""}</p>` : ""}
    ${blockers.length && !pv.unchanged ? `<p class="sub" data-testid="sx-apply-why">Cannot save yet: ${esc(blockers.join(" "))}</p>` : ""}
    ${details}</div>`;
}

/** Why stored results cannot be used, in plain words; the reported text and dataset stay in the details. */
export function evidenceHtml(problems) {
  const raw = (problems || []).filter(Boolean).map(String);
  if (!raw.length) return "";
  const plain = [...new Set(raw.map(plainEvidence))];
  return `<small class="sx-issue">${plain.map(esc).join("<br>")}</small>${plain.join() === raw.join() ? "" : `<details class="sx-raw"><summary>Technical details</summary><small>${raw.map(esc).join("<br>")}</small></details>`}`;
}

export function runsTable(view) {
  const rows = shownRuns(view).map((x) => {
    const l = runStatusLabel(x);
    const stored = x.state === "cancelled" ? ` ${btn("stored-steps", "Stored steps", { cls: "link", id: `sx-stored-${x.run_id}`, attrs: `data-run="${esc(x.run_id)}"` })}` : "";
    return `<tr data-testid="sx-run-${esc(x.run_id)}"><td>${x.revision != null ? revName(x.revision) : "—"}</td><td>${mono(x.run_id)}${stored}</td><td><span class="sx-tag ${l.tone}">${esc(l.text)}</span>${evidenceHtml(l.problems)}</td></tr>`;
  }).join("");
  return rows ? `<table class="sx-table" data-testid="sx-runs"><thead><tr><th>Revision</th><th>Job</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="sub">No recorded jobs.</p>';
}

const len = (m) => (m == null ? "—" : `${+(m * 1000).toPrecision(5)} mm`);
const plateInputs = (p) => `${kv("Size", `${len(p.width_m)} × ${len(p.height_m)}, depth ${len(p.depth_m)}`)}${kv("Material", `${esc(p.material)}, k = ${esc(+p.k_W_mK.toPrecision(7))} W/(m·K)`)}
    ${p.edges.map((e) => kv(`${e.label} edge`, e.kind === "adiabatic" ? "Insulated" : kelvin(e.temperature_K))).join("")}${kv("Mesh", `linear triangles, target ${len(p.mesh_target_m)}`)}${kv("Analysis", esc(p.analysis))}${kv("Runs on", esc(p.execution))}`;

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? String(+v.toPrecision(7)) : "—");
const SOLUTION = [["end_time", "End time", " s"], ["dt", "Time step", " s"], ["time_step", "Time step", " s"], ["method", "Time method", ""], ["tolerance", "Tolerance", ""], ["max_iterations", "Iterations allowed", ""]];

/** The saved inputs of any model, as the server lists them. */
function generalInputs(p) {
  const rows = (title, xs) => (xs.length ? `<div class="sx-caps">${title}</div><ul class="sx-plain">${xs.map((x) => `<li>${x}</li>`).join("")}</ul>` : "");
  const mesh = p.mesh, sol = p.solution || {};
  return `${kv("Analysis", esc(p.analysis))}${SOLUTION.filter(([k]) => sol.kind === "transient" || !["end_time", "dt", "time_step", "method"].includes(k)).filter(([k]) => sol[k] !== undefined && sol[k] !== null).map(([k, label, unit]) => kv(label, `${esc(typeof sol[k] === "number" ? num(sol[k]) : sol[k])}${unit}`)).join("")}${p.initial ? kv("Initial state", esc(String(p.initial).replaceAll("_", " "))) : ""}
    ${rows("Parts", (p.parts || []).map((x) => `${esc(x.name)}: ${esc(x.material || "no material")}${x.thickness_m ? `, ${num(x.thickness_m * 1000)} mm deep` : ""}`))}
    ${rows("Loads and boundary conditions", (p.loads || []).map((x) => `${esc(x.name)}: ${esc(x.text)}${x.active === false ? " (suppressed)" : ""}`))}
    ${rows("Contacts", (p.contacts || []).map((x) => `${esc(x.name)}: ${esc(x.text)}`))}
    ${rows("Flow", [...(p.streams || []).map((x) => `Stream ${esc(x)}`), ...(p.network ? [`Network: ${esc(p.network.nodes)} node(s), ${esc(p.network.branches)} branch(es)`] : [])])}
    ${mesh ? `<div class="sx-caps">Mesh of the job</div>${kv("Global size", esc(mesh.settings?.global_text ?? `${num((mesh.settings?.global_size_m ?? NaN) * 1000)} mm`))}${mesh.estimate ? kv("Estimated cells", esc(Math.round(mesh.estimate).toLocaleString("en-US"))) : ""}${(mesh.rules || []).length ? `<ul class="sx-plain">${mesh.rules.map((r) => `<li>${esc(r.label)}: ${esc(r.text)}${r.status === "effective" ? "" : ` <span class="sx-bad">${esc(r.status)}${r.reason ? `: ${esc(r.reason)}` : ""}</span>`}</li>`).join("")}</ul>` : ""}` : ""}
    ${kv("Runs on", esc(p.execution))}`;
}
const inputs = (p) => (p.edges ? plateInputs(p) : generalInputs(p));

/** Continuing a transient run: what it starts from. The source file is only read. */
function continuationHtml(view, plan, from) {
  const c = plan.continuation;
  // a finished run continues from its end; a cancelled one from its last stored step
  const runs = (view.runs || []).filter((r) => r.solution_available || r.state === "cancelled");
  if (!c && !(runs.length && /transient/.test(plan.settings?.analysis || ""))) return "";
  const pick = `<label class="sx-continue">Start from <select data-sx-continue data-testid="sx-continue"><option value="">the initial state of the model</option>${runs.map((r) => `<option value="${esc(r.run_id)}"${r.run_id === from ? " selected" : ""}>the ${r.state === "cancelled" ? "last stored step of cancelled" : "end of"} ${revName(r.revision)} · ${esc(shortRun(r.run_id))}</option>`).join("")}</select></label>`;
  if (!c) return pick;
  return `${pick}<div data-testid="sx-continuation">${kv("Continues", `${revName(c.revision)} · ${mono(c.run_id)}`)}${kv("From time", `${num(c.from_time_s)} s to ${num(c.end_time_s)} s`)}${c.stored_steps != null ? kv("Stored steps of the source", esc(c.stored_steps)) : ""}
    ${(c.changes || []).length ? `<div class="sx-caps">Changes since that run</div><ul class="sx-plain">${groupedChanges(c.changes.map((x) => (typeof x === "string" ? x : x.text || x.label))).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : '<p class="sub">No physical change since that run.</p>'}
    <p class="sub">The source run and its result file are not modified.</p></div>`;
}

/** The share of the simulated time already computed, as the worker reports it (0 to 1). */
function progressHtml(p) {
  if (typeof p !== "number" || !(p > 0 && p < 1)) return "";
  const percent = p < 0.01 ? "less than 1" : Math.floor(p * 100);
  return `<div class="sx-kv"><span>Simulated time</span><b data-testid="sx-progress">${percent}% of the end time</b></div><progress class="sx-progress" max="1" value="${p.toFixed(3)}" aria-label="Simulated time computed"></progress>`;
}

const sig = (v, digits = 4) => (typeof v === "number" && Number.isFinite(v) ? String(+v.toPrecision(digits)) : "—");

/** What the worker last reported, and the residual of every step on a logarithmic axis. */
export function solverHtml(s, ended = false) {
  if (!s) return "";
  const trace = s.trace || [];
  const residual = trace.map((r) => (typeof r[4] === "number" && r[4] > 0 ? Math.log10(r[4]) : null));
  const chart = residual.some((v) => v !== null)
    ? `<div class="sx-caps">Residual [W] by step, logarithmic (power of ten)</div><div class="sx-residual" data-testid="sx-residual">${chartSvg({ x_label: "step", y_label: "log10 W", series: [{ label: "residual", x: trace.map((r) => r[0]), y: residual }] }, 320, 150).svg}</div>` : "";
  // the report is sampled while the worker runs, so a stopped run may have gone a little further
  const caption = ended ? '<div class="sx-caps">Last progress report before the run stopped</div>' : "";
  return `<div data-testid="sx-solver">${caption}${kv("Step", esc(s.step ?? "—"))}${kv("Time", `${sig(s.time_s, 6)} s`)}${kv("Time step", `${sig(s.dt_s)} s`)}${kv("Iterations of this step", `${esc(s.iterations ?? "—")}${s.converged === false ? " (not converged)" : ""}`)}${kv("Residual", `${sig(s.residual_W)} W`)}${chart}</div>`;
}

/**
 * The stored steps of a cancelled run: ``stored`` {run_id, busy, error, note, steps, step,
 * field, flows}. The server's note that this is no finished solution is always shown.
 */
export function storedHtml(stored) {
  if (!stored) return "";
  const { note, steps = [], step, field, flows, busy, error } = stored;
  const options = steps.map((s) => `<option value="${esc(s.index)}"${s.index === step ? " selected" : ""}>step ${esc(s.index)} · t = ${sig(s.time_s, 6)} s</option>`).join("");
  const rows = steps.map((s) => `<tr${s.index === step ? ' class="sel"' : ""}><td>${esc(s.index)}</td><td>${sig(s.time_s, 6)}</td><td>${sig(s.dt_s)}</td><td>${esc(s.iterations)}</td></tr>`).join("");
  return `<div class="sx-card" data-testid="sx-stored"><h3>Stored steps of the cancelled run</h3>
    ${note ? `<p class="sx-note" data-testid="sx-stored-note">${esc(note)}</p>` : ""}
    ${error ? `<p class="sx-note" role="alert" data-testid="sx-stored-error">${esc(error)}</p>` : ""}
    ${busy ? '<p role="status">Reading the stored steps…</p>' : ""}
    ${options ? `<label class="sx-continue">Step <select data-sx-stored-step data-testid="sx-stored-step">${options}</select></label>` : ""}
    ${field ? `<div data-testid="sx-stored-field">${kv("Stored steps", esc(steps.length))}${kv("Shown time", `${sig(field.time_s, 6)} s`)}${kv("Lowest temperature", `${sig(field.min, 7)} ${esc(field.unit)}`)}${kv("Highest temperature", `${sig(field.max, 7)} ${esc(field.unit)}`)}</div>` : ""}
    ${flows?.flows?.length ? `<div class="sx-caps">Heat entering at this step</div><table class="sx-table" data-testid="sx-stored-heat"><tbody>${flows.flows.map((f) => `<tr><td>${esc(f.name)}</td><td>${sig(f.value, 6)} ${esc(f.unit || flows.unit)}</td></tr>`).join("")}</tbody></table>` : ""}
    ${rows ? `<details><summary>All stored times</summary><div class="sx-times"><table class="sx-table" data-testid="sx-stored-times"><thead><tr><th>Step</th><th>Time [s]</th><th>Step size [s]</th><th>Iterations</th></tr></thead><tbody>${rows}</tbody></table></div></details>` : ""}</div>`;
}

/** One line for the selections of a change list; every other line stays as it is. */
export function groupedChanges(changes) {
  const redefined = [], moved = [], out = [];
  for (const text of changes || []) {
    const hit = /^Selection (.+?)( redefined|: rule unchanged, members changed)$/.exec(text);
    if (hit) (hit[2] === " redefined" ? redefined : moved).push(hit[1]);
    else out.push(text);
  }
  const line = (names, what) => names.length && out.push(`${names.length === 1 ? "Selection" : `${names.length} selections`} ${what}: ${names.join(", ")}`);
  line(redefined, "with another definition");
  line(moved, "with the same rule and other members");
  return out;
}

/** The model changes since the shown runs were solved (nothing for a current one). */
export function outdatedHtml(list) {
  return (list || []).filter((c) => c && !c.current && c.changes?.length).map((c) => `<div class="sx-card" data-testid="sx-outdated"><h3>The model has changed since this run${c.revision != null ? ` of ${revName(c.revision)}` : ""} was solved</h3>
    <ul class="sx-plain">${groupedChanges(c.changes).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>${c.more ? `<p class="sub">And ${esc(c.more)} more.</p>` : ""}<p class="sub">The numbers below belong to the earlier model.</p></div>`).join("");
}

/** One recorded job in words; ``link`` says whether this page still hears from the server. */
export function jobCard(job, link) {
  const t = jobText(job);
  return `<div class="sx-card sx-job ${t.tone}" data-testid="sx-job" data-phase="${esc(job.phase)}"><h3>${revName(job.revision)} · ${esc(t.text)}</h3>
    ${kv("Job", mono(job.run_id))}${kv(job.final ? "Time used" : "Time so far", `${seconds(job.elapsed_s)}${job.wall_time_s ? ` of ${seconds(job.wall_time_s)} allowed` : ""}`)}${job.channel ? kv("Authorized by you", job.channel === "workbench" ? "in this Workbench" : "on the command line") : ""}
    ${job.final ? "" : [job.stage && kv("Stage", esc(job.stage)), progressHtml(job.progress)].filter(Boolean).join("")}
    ${job.final && job.steps != null && job.time_s ? kv("Stored steps", `${esc(job.steps)}, up to ${num(job.time_s)} s`) : ""}
    ${solverHtml(job.solver, job.final && job.phase !== "verified")}
    ${job.reason ? `<p data-testid="sx-job-reason">${esc(job.reason)}</p>` : ""}
    ${job.phase === "cancelled" ? `<div class="row">${btn("stored-steps", "View stored steps", { id: "sx-stored-steps", attrs: `data-run="${esc(job.run_id)}"` })}</div>` : ""}
    ${job.final ? "" : `<p class="sub">You can look at meshes and earlier results meanwhile. Editing waits for the job. Closing or reloading this page does not stop it.</p>`}
    ${link === "lost" ? '<p class="sx-note" role="alert" data-testid="sx-job-lost">The server is not answering. The job is not affected by this page; its state will update when the connection returns.</p>' : ""}</div>`;
}

/** Solve: the exact job to authorize, its progress, and the command line as an alternative. */
export function solveHtml({ view, handoff, unsaved, copied, refreshed, run = {}, stored = null, readOnly = null }) {
  const x = view ? view.external_solve : handoff?.external_solve;
  if (!x) return '<div class="sx-card"><h3>No study open</h3><p>Open a study to see its saved revision and jobs.</p></div>';
  if (unconfirmedCurrent(view)) return `<div class="sx-card" data-testid="sx-solve-card"><h3>Solution status not confirmed</h3>
      <p>${revName(x.revision)} has a recorded job, but its stored results could not be read just now. Read again in Evaluate before deciding whether a solve is needed.</p></div>
    <div class="sx-card"><div class="sx-caps">Known jobs</div>${runsTable(view)}</div>`;
  const command = commandHtml({ view, handoff, x, copied, refreshed });
  if (!view) return command;
  const job = view.jobs?.job, live = activeJob(view), plan = view.run_plan, rev = view.study.saved_revision;
  let main;
  if (live || (job && job.phase === "verified" && view.study.model_state === "solved")) main = `${unsaved && !live ? `<p class="sx-note" data-testid="sx-solve-blocked">Your unsaved work is not part of saved ${revName(rev)}. Save it first: only a saved revision can be solved.</p>` : ""}${jobCard(job, run.link)}`;
  else if (!x.eligible && x.reason) main = `<div class="sx-card" data-testid="sx-solve-card"><h3>${view.study.model_state === "solved" ? `${revName(rev)} is solved` : "No solve available"}</h3><p data-testid="sx-solve-reason">${esc(x.reason)}</p></div>`;
  else {
    const before = job ? `<p class="sub" data-testid="sx-attempts">Earlier attempt ${esc(shortRun(job.run_id))}: ${esc(jobText(job).text.toLowerCase())}${job.reason ? ` (${esc(job.reason)})` : ""}. Running again starts a new job.</p>` : "";
    main = `<div class="sx-card" data-testid="sx-solve-card"><h3>Run saved ${revName(rev)}</h3><p><b class="sx-elide" title="${esc(view.study.title)}">${esc(view.study.title)}</b></p>
      ${unsaved ? '<p class="sx-note" data-testid="sx-solve-blocked">You have unsaved work. Save or discard it first: only a saved revision can be solved.</p>'
    : run.error ? `<p class="sx-note" role="alert" data-testid="sx-run-error">${esc(run.error)}</p>`
    : !plan ? '<p role="status">Checking the saved model…</p>'
    : `${continuationHtml(view, plan, run.from)}<div data-testid="sx-plan">${inputs(plan.settings)}</div>
      ${(plan.warnings || []).length ? `<ul class="sx-issues" data-testid="sx-plan-warnings">${plan.warnings.map((q) => `<li class="warning">${esc(q.message)}</li>`).join("")}</ul>` : ""}
      ${plan.problems.length ? `<ul class="sx-issues" data-testid="sx-plan-problems">${plan.problems.map((q) => `<li class="error">${esc(q.message)} ${q.address ? btn("goto", "Go to it", { cls: "link", attrs: `data-address="${esc(q.address)}"` }) : q.stage === "define" ? btn("stage-define", "Go to Define", { cls: "link" }) : q.code === "budget_exhausted" && !run.limits?.edit ? btn("limits-edit", "Change limits", { cls: "link", id: "sx-limits-open" }) : ""}</li>`).join("")}</ul>` : `<p data-testid="sx-plan-ready"><b>Ready.</b> Nothing has started. Run ${revName(rev)} authorizes one job on this computer, limited to ${longTime(plan.wall_time_s)}. ${esc(plan.attempts_left)} attempt${plan.attempts_left === 1 ? " remains" : "s remain"} in this study.</p>`}
      <p class="sub">The job meshes the saved model itself. An inspection mesh is not used.</p>
      ${plan.prepared_by?.kind === "assistant" ? '<p class="sub" data-testid="sx-plan-by">Prepared at the assistant’s request. Only you can start it.</p>' : ""}`}${before}
      ${plan && !unsaved ? `<details><summary>Identity</summary>${kv("Saved model", mono(plan.model_hash))}${kv("Physical basis", mono(plan.basis_physical))}${kv("Plan", mono(plan.plan_id))}${kv("Operation", mono(plan.operation_id))}</details>` : ""}</div>`;
  }
  // an attempt that ended without a solution keeps its record on screen, above the next run
  if (job?.final && job.phase !== "verified" && !live) main = `${jobCard(job, run.link)}${main}`;
  const off = live ? "A job is active. Wait for it or cancel it first." : readOnly || "";
  const limits = limitsHtml({ allowance: view.jobs?.allowance, ...(run.limits || {}), off });
  return `${storedHtml(stored)}${main}${limits}<div class="sx-card"><div class="sx-caps">Known jobs</div>${runsTable(view)}</div>
    ${x.command && !live ? `<details class="sx-cli" data-testid="sx-cli"><summary>Run it from the command line instead</summary>${command}<div class="row">${btn("close-solve", "Close study for the command line", { id: "sx-close-solve", attrs: unsaved ? "disabled" : "" })}</div></details>` : ""}`;
}

/** The independent command. Text only: the page never runs it. */
function commandHtml({ view, handoff, x, copied, refreshed }) {
  const title = view ? view.study.title : handoff.title;
  const cmd = x.command ? `<div class="sx-caps">Command</div>
      ${x.needs_root ? `<p>This server uses its own studies folder. In the new window, first paste the line starting with ${mono(`$env:${x.root_variable} =`)} that the launcher printed.</p>` : ""}
      <pre class="sx-command" tabindex="0" data-testid="sx-command">${esc(x.command)}</pre>
      <div class="row">${btn("copy-command", "Copy command", { id: "sx-copy" })}<span role="status" class="sub" data-testid="sx-copied">${esc(copied || "")}</span></div>` : "";
  const steps = x.command ? `<ol class="sx-steps"><li>${view ? "Close the study here, so the command may write its result." : "<b>Study closed.</b> The command may now write its result."}</li>
      <li>Open PowerShell in the ThermalFEA folder and run the command. ${mono("--authorize")} is your authorization for this one job.</li><li>Reopen the study here.</li></ol>` : "";
  return `<div class="${view ? "" : "sx-card"}" ${view ? "" : 'data-testid="sx-solve-card"'}>${view ? "" : `<h3>Solve from the command line</h3><p><b class="sx-elide" title="${esc(title)}">${esc(title)}</b> · saved ${revName(x.revision)}</p>${x.reason ? `<p data-testid="sx-solve-reason">${esc(x.reason)}</p>` : ""}`}
      ${steps}${cmd}${refreshed ? `<p role="status" data-testid="sx-refreshed">${esc(refreshed)}</p>` : ""}</div>`;
}

/** The three limits the owner sets, in the order shown. Seconds, as the run states them. */
export const LIMITS = [["solve_attempts", "Solve attempts", ""], ["wall_time_s", "Study solve time", "s"], ["job_wall_time_s", "Time per job (cap)", "s"]];
const amount = (v, unit) => (v == null ? "—" : unit ? `${duration(v)}${exactSeconds(v) ? `<small>${exactSeconds(v)}</small>` : ""}` : Number(v).toLocaleString("en-US"));

/** How long the next job may run, and which limit decides it. */
export function nextJobText(a) {
  const left = Math.max(0, a.wall_time_s.left), cap = a.job_wall_time_s.limit;
  if (a.solve_attempts.left <= 0) return `No attempt is left: all ${a.solve_attempts.limit} are used. Raise the number of attempts to run again.`;
  if (left <= 0) return "No solve time is left in this study. Raise the study solve time to run again.";
  return `The next job may run for up to ${longTime(Math.min(left, cap))}: ${left < cap ? "the study time that remains" : "the cap for one job"}.`;
}

/**
 * How much local solving this study still allows, and the owner's form to change it. Editing a
 * limit starts nothing, gives back nothing that was used and never lifts a stop.
 */
export function limitsHtml({ allowance: a, edit = null, busy = false, error = null, off = "" }) {
  if (!a) return "";
  const rows = LIMITS.map(([key, label, unit]) => {
    const x = a[key], spent = key !== "job_wall_time_s";
    return `<tr data-testid="sx-limit-${key}"><th scope="row">${label}</th><td>${amount(x.limit, unit)}</td><td>${spent ? amount(x.used, unit) : "—"}</td><td${spent && x.left <= 0 ? ' class="sx-bad"' : ""}>${spent ? (x.left <= 0 ? "none" : amount(x.left, unit)) : "—"}</td></tr>`;
  }).join("");
  const form = edit ? `<div class="sx-limitform" data-testid="sx-limit-form">${LIMITS.map(([key, label, unit]) => `<label>${label}${unit ? ` [${unit}]` : ""}<input type="text" inputmode="decimal" data-sx-limit="${key}" data-testid="sx-limit-in-${key}" value="${esc(edit[key])}"${busy ? " disabled" : ""}><small>1 to ${a.highest[key].toLocaleString("en-US")}${unit ? ` s (${duration(a.highest[key])})` : ""}, preset ${a[key].default.toLocaleString("en-US")}${unit ? ` s (${duration(a[key].default)})` : ""}</small></label>`).join("")}
      ${error ? `<p class="sx-note" role="alert" data-testid="sx-limit-error">${esc(error)}</p>` : ""}
      <p class="sub">What was used stays used. Nothing starts until you choose Run.</p>
      <div class="row">${btn("limits-save", busy ? "Setting…" : "Set limits", { cls: "p", id: "sx-limits-save", attrs: busy || off ? "disabled" : "" })}${btn("limits-cancel", "Cancel", { id: "sx-limits-cancel", attrs: busy ? "disabled" : "" })}</div></div>`
    : `<div class="row">${btn("limits-edit", "Change limits", { id: "sx-limits-edit", attrs: off ? `disabled title="${esc(off)}"` : "" })}</div>`;
  const stop = a.stopped ? `<p class="sx-note" data-testid="sx-limit-stop">New jobs are stopped for this study: ${esc(a.stopped.reason)}. Changing a limit does not lift the stop.</p>` : "";
  return `<div class="sx-card" data-testid="sx-limits"><h3>Limits of local solving</h3>${stop}<table class="sx-limittable"><thead><tr><th></th><th>Limit</th><th>Used</th><th>Remaining</th></tr></thead><tbody>${rows}</tbody></table>${a.stopped ? "" : `<p class="sub" data-testid="sx-limit-next">${esc(nextJobText(a))}</p>`}${form}</div>`;
}

const LIMIT_TEXT = Object.fromEntries(LIMITS.map(([k, label, unit]) => [k, [label.toLowerCase(), unit]]));
const limitChange = ({ limit, from, to }) => {
  const [label, unit] = LIMIT_TEXT[limit] || [limit, ""], say = (v) => (v == null ? "preset" : unit ? longTime(Number(v)) : String(v));
  return ` · ${esc(label)} ${esc(say(from))} → ${esc(say(to))}`;
};
const EVENT = { limits_changed: "Solve limits changed", review_built: "Plate previewed", model_reviewed: "Changes reviewed", approved: "Accepted and saved", run_authorized: "Solve authorized", job_complete: "Job recorded complete", job_failed: "Job failed", job_queued: "Job queued", job_running: "Job running", job_cancelled: "Job cancelled", job_timeout: "Job stopped at the time limit", job_interrupted: "Job interrupted" };

export function timelineHtml(rows) {
  const li = (rows || []).map((t) => `<li><b>${esc(EVENT[t.event] || t.event)}</b>${t.revision != null ? ` · ${revName(t.revision)}` : ""} · ${esc(t.actor)}${t.prepared_by === "assistant" ? " (prepared at the assistant's request)" : ""} <small>${esc(t.source)}${[t.assistant_proposal, t.review, t.approval, t.operation, t.run].filter(Boolean).map((i) => ` · ${mono(i)}`).join("")}${t.owner_corrections?.length ? ` · owner changed ${esc(t.owner_corrections.join(", "))}` : ""}${(t.limits || []).map((l) => limitChange(l)).join("")}${t.limits?.length ? " · use so far kept" : ""}${t.time ? ` · ${esc(whenText(t.time))}` : ""}</small></li>`).join("");
  return li ? `<ol class="sx-plain sx-timeline" data-testid="sx-timeline">${li}</ol>` : '<p class="sub">No saved decisions yet.</p>';
}

// ------------------------------------------------------------------ assistant permission (3B)
const named = (id, runs) => { const r = (runs || []).find((x) => x.run_id === id); return `${revName(r?.revision)} · ${mono(id)}`; };
const pairText = (picks, runs) => { const [a, b] = [picks?.baseline, picks?.comparison]; return a && b ? `${named(a, runs)} (baseline) and ${named(b, runs)} (comparison)` : a || b ? `only ${named(a || b, runs)}` : "no run"; };

/** B1: which shared run is the baseline, and whether that is what the Compare table shows. */
function sharedHtml({ order, relation }, picks, runs) {
  const two = order.length === 2;
  const rows = two ? `${kv("Baseline", named(order[0], runs))}${kv("Comparison", named(order[1], runs))}` : kv("Run", named(order[0], runs));
  const note = relation === "separate" ? `<b>Separate selection.</b> The Compare table shows ${pairText(picks, runs)}.${two ? " The assistant's change is still comparison minus baseline as listed here." : " Only the run listed here is shared, for its own measurements."}`
    : two ? `${relation === "compare" ? "Same runs and order as the Compare table." : "Compare will use this pair, older revision first."} Change is comparison minus baseline.` : "This run's own measurements, without a comparison.";
  return `<div data-testid="sx-shared" data-order="${esc(order.join(" "))}" data-relation="${relation}">${rows}<p class="sub">${note}</p></div>`;
}

/** An ended session: why, what it covered, and whether the server has confirmed the end. */
export function expiredHtml(chat, runs) {
  const { reason, server } = chat.expired, ids = chat.grants?.results || [];
  const was = ids.length === 2 ? ` It covered ${pairText({ baseline: ids[0], comparison: ids[1] }, runs)}.` : ids.length ? ` It covered ${named(ids[0], runs)}.` : "";
  const failed = server === "failed", state = server === "pending" ? "Ending it on the server…" : failed ? "<b>The server has not confirmed the end of this permission.</b> This page no longer uses it." : server === "ended" ? "The server confirmed it." : "";
  return `<div class="sx-note" data-testid="sx-chat-expired" data-server="${esc(server || "")}">This assistant session ended because ${esc(reason)}.${was} <span role="status" data-testid="sx-end-state">${state}</span> Earlier messages stay readable until you start a new session. The assistant will not remember them: repeat what it needs. <div class="row">${btn("export-json", "Download evidence", { cls: "link" })}${failed ? btn("revoke", "Try to end it again", { cls: "p", id: "sx-revoke-again" }) : btn("fresh-chat", "Start a new session", { cls: "p", id: "sx-fresh-chat", attrs: server === "pending" ? "disabled" : "" })}</div></div>`;
}

/** What the owner may allow for this session. Nothing is preselected; sending is separate. */
export function grantHtml({ view, want, picks, chat, clean, busy, open = false }) {
  const g = chat?.grants, runs = eligibleRuns(view), saved = view.study.saved_revision;
  const names = g ? [g.plan && "read the study plan", g.model && "read the model", g.mesh && "generate the inspection mesh", g.prepare && "prepare a run and read job status", g.results?.length && `read the results of ${g.results.map((id) => { const r = (view.runs || []).find((x) => x.run_id === id); return r ? revName(r.revision) : "a run"; }).join(" and ")}`].filter(Boolean) : [];
  if (g && chat.conv && !chat.expired) return `<div class="sx-card" data-testid="sx-scope"><b>Allowed for ${chat.revision ? "saved " : ""}${revName(chat.revision)}</b>
    <p>The assistant may ${esc(names.join("; "))}, or propose changes. It cannot start or cancel a job, save, approve or repair.</p>
    ${g.results?.length ? sharedHtml({ ...sharedSelection(g.results, picks, view.runs), order: g.results }, picks, view.runs) : ""}
    <div class="row">${btn("change-grants", "Change permission", { id: "sx-change-grants", attrs: busy ? "disabled" : "" })}${btn("revoke", "Revoke", { id: "sx-revoke" })}</div></div>`;
  const planned = !!view.plan && !view.plan.empty;
  if ((!saved && !planned) || (chat?.expired && chat.conv)) return "";
  const box = (k, label, on, off, why = "") => `<label class="sx-check"><input type="checkbox" data-sx-grant="${esc(k)}" data-testid="sx-grant-${esc(k)}" ${on ? "checked" : ""} ${off ? "disabled" : ""}> <span>${label}${off && why ? ` <small class="sub">${esc(why)}</small>` : ""}</span></label>`;
  const any = want.plan || want.model || want.mesh || want.prepare || want.runs.length;
  return `<details class="sx-card" data-testid="sx-grants"${any || open ? " open" : ""}><summary>Share study data (${saved ? "saved " : ""}${revName(saved)})</summary>
    ${planned ? box("plan", "Send the study plan: objective, next step and the kept readings of shared runs", want.plan, false) : ""}
    ${saved ? `    ${box("model", "Read the saved model: geometry, materials, loads and mesh settings", want.model, !clean, "Save or discard your changes first.")}
    ${box("mesh", "Generate the inspection mesh and read its counts and element shape", want.mesh, !clean, "Save or discard your changes first.")}
    ${box("prepare", "Prepare a run for your decision and read job status", want.prepare, !clean, "Save or discard your changes first.")}
    ${runs.length ? `<p class="sub">Read stored temperatures and heat rates of up to two runs:</p>${runs.map((r) => box(`run:${r.run_id}`, `${revName(r.revision)} · <span class="sx-mono">${esc(shortRun(r.run_id))}</span>`, want.runs.includes(r.run_id), !want.runs.includes(r.run_id) && want.runs.length >= 2)).join("")}${want.runs.length ? sharedHtml(sharedSelection(want.runs, picks, view.runs), picks, view.runs) : ""}` : '<p class="sub">Results can be shared once a run is verified.</p>'}` : ""}
    ${any ? '<p class="sx-note" data-testid="sx-scope-pending"><b>Selected, not shared yet.</b> It becomes active when you choose Allow.</p>' : ""}
    <p class="sub">Only what you select is used. The permission ends when you save, transfer or close the study, end it, change the runs or their order in Compare, or change the model profile. Starting a job always stays with you.</p>
    <div class="row">${btn("allow", chat?.conv ? "Allow and start a new session" : "Allow and start session", { cls: "p", id: "sx-allow", attrs: any && !busy ? "" : "disabled" })}</div></details>`;
}

/** One ThermalFEA operation the assistant asked for: what was done, by whom, where to look. */
export function operationCard(op, { late = false } = {}) {
  const r = op.result || {}, card = (html) => `<div class="sx-prop-card" data-testid="sx-op-card" data-tool="${esc(op.tool)}" data-outcome="${esc(op.outcome)}">${html}</div>`;
  if (op.outcome === "refused") return card(`<b>ThermalFEA refused this request.</b> ${esc(op.error)}`);
  const rev = revName(op.study_revision);
  if (op.tool === "request_access" && op.outcome === "already_allowed") return card("The assistant asked for access that you had already allowed. ThermalFEA told it so.");
  if (op.tool === "suggest_plan") return card("The assistant suggested entries for the study plan. They wait above for your decision.");
  if (op.tool === "generate_mesh") return card(`<b>Inspection mesh of ${rev} ${op.outcome === "reused" ? "reused" : "generated"} by ThermalFEA</b> · ${esc((r.mesh?.cells ?? r.mesh?.triangles ?? 0).toLocaleString("en-US"))} cells · not a solution ${btn("stage-inspect", "Open mesh", { cls: "link" })}`);
  if (op.tool === "prepare_solve") return card(`<b>${r.status === "prepared" ? `Run of ${rev} prepared` : esc(r.message)}</b>${r.status === "prepared" ? " · not started, your decision" : ""} ${btn("stage-solve", "Open Solve", { cls: "link" })}`);
  if (op.tool === "read_job_status") return card(`Job status read from the study record ${btn("stage-solve", "Open Solve", { cls: "link" })}`);
  if (op.tool === "show_result_view") return card(`<b>${revName(r.source?.revision)} ${esc(r.view)}</b> ${late ? "" : btn("show-view", "Show it", { cls: "link", id: "sx-op-card-show", attrs: `data-run="${esc(r.source?.run_id)}" data-view="${esc(r.view)}"` })}`);
  if (!["compare_runs", "probe_result", "read_results", "compare_results"].includes(op.tool)) return card("ThermalFEA answered a question about the study for the assistant.");
  const from = op.tool.startsWith("compare_") ? (r.baseline ? `${revName(r.baseline.revision)} (baseline) and ${revName(r.comparison?.revision)} (comparison)` : revName(r.comparison?.revision)) : revName(r.source?.revision);
  return card(`Read by ThermalFEA from the stored results of ${from} ${btn("stage-evaluate", "Open Evaluate", { cls: "link" })}`);
}
