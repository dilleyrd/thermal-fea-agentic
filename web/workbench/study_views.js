/**
 * HTML builders of the five-stage Workbench (3A.2). Pure: state in, markup out, no DOM.
 *
 * Every engineering value comes from a server view: the validated candidate, the saved
 * revision or a stored readback. Titles, names and replies are escaped.
 */

import {
  EDGES, EDGE_LABEL, STAGES, activeJob, sharedSelection, eligibleRuns, fieldText, formatMeasure, jobText, listSolutionText, plateSummary, runStatusLabel, seconds, shortRun,
  shownRuns, sourceLabel, studyAccess, unconfirmedCurrent,
} from "./study_model.js";
import { kelvin } from "./study_field.js";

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
      <td>${s.saved_revision ? `r${esc(s.saved_revision)}` : "r0 · blank"}</td><td>${esc(listSolutionText(s))}</td>
      <td>${esc(whenText(s.time))}<small>${esc(s.time_basis)}</small></td>
      <td>${esc(a.text)}${s.access === "other_process" ? "<small>Close it there, or let the solve finish, then refresh.</small>" : ""}${s.access === "current_tab" && unsaved ? "<small>has unsaved work</small>" : ""}</td>
      <td>${btn(a.act === "refresh" ? "studies" : "open-study", esc(a.action), { cls: a.act === "transfer" || a.act === "refresh" ? "" : "p", id: `sx-open-${esc(s.study_key)}`, attrs: `data-key="${esc(s.study_key)}" data-how="${a.act}"` })}
      <details><summary>Details</summary><small>Key ${mono(s.study_key)}<br>${esc(s.runs)} recorded job(s)</small></details></td></tr>`;
  }).join("");
  const src = (sources || []).map((x) => `<li><a href="${esc(x.href)}" target="_blank" rel="noopener">View ${esc(x.label)} · read-only ↗</a></li>`).join("");
  return `<section class="sx-dialog-sec"><h3>New study</h3>
      <div class="row"><label for="sx-new-title">Title</label><input id="sx-new-title" type="text" value="Plate exercise" maxlength="60" data-testid="sx-new-title">${btn("create", "New study", { cls: "p", id: "sx-create" })}</div>
      <small class="sub">Letters, digits, spaces and _ - . ( ). Creates a blank local study; nothing is built or solved.</small></section>
    <section class="sx-dialog-sec"><h3>Recent studies</h3>
      ${rows ? `<table class="sx-table sx-studies" data-testid="sx-study-list"><thead><tr><th>Study</th><th>Saved</th><th>Solution</th><th>Date</th><th>Access</th><th>Action</th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="sub">No local studies yet.</p>'}
      <small class="sub">Stored in the folder “${esc(folder)}” chosen at launch.</small></section>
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
    return `<div class="sx-card" data-testid="sx-review-empty">${saved ? `<h3 data-testid="sx-saved">Saved r${esc(lastApply.revision)}</h3><p>You accepted this plate. No analysis was started.</p>
      <details><summary>View execution details</summary>${kv("Review", `<span class="sx-mono" data-testid="sx-saved-review">${esc(lastApply.proposal_id)}</span>`)}${kv("Owner approval", `<span class="sx-mono" data-testid="sx-saved-approval">${esc(lastApply.approval_id)}</span>`)}${kv("Journal entry", `<span data-testid="sx-saved-journal">${esc(lastApply.journal_seq)}</span>`)}${lastApply.replayed ? kv("Outcome", "recorded save returned; not saved twice") : ""}</details>`
      : `<h3>Nothing to review</h3><p>${updating ? "The plate is being checked." : issues.length ? "The draft is not complete yet:" : view.study.saved_revision ? `The draft matches saved r${esc(view.study.saved_revision)}. Change a value in Define to prepare a new revision.` : "Enter the plate in Define, directly or with the assistant."}</p>`}
      ${issues.length ? list(issues) : ""}</div>`;
  }
  const rev = pv.base_revision;
  const bad = (pv.issues || []).length;
  const head = updating ? "Updating the review" : pv.unchanged ? `Matches saved r${rev}` : pv.blocking ? "Plate needs attention" : "Plate ready for review";
  const ch = (pv.definition_changes || []).map((c) => `<tr><td>${esc(c.label)}</td><td>${esc(fieldValue(c.field, c.old))}</td><td>→</td><td><b>${esc(fieldValue(c.field, c.new))}</b></td></tr>`).join("");
  const hist = (pv.invalidates || []).map((r) => `r${r.revision}`);
  const details = `<details data-testid="sx-exec-details"><summary>View execution details</summary>
      ${kv("Native review", `<span class="sx-mono" data-testid="sx-proposal-id">${esc(pv.proposal_id)}</span>`)}${kv("Candidate", mono(pv.candidate_hash))}${pv.origin?.proposal_id ? kv("Assistant proposal", mono(pv.origin.proposal_id)) : ""}
      <div class="sx-caps">Native model changes</div><ul class="sx-changes" data-testid="sx-native-changes">${(pv.changes || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
      <div class="sx-caps">Assumptions</div><ul class="sx-changes">${(pv.assumptions || []).map((a) => `<li>${esc(a.subject)}: ${esc(typeof a.value === "number" ? +a.value.toPrecision(6) : a.value)}${a.unit ? ` ${esc(a.unit)}` : ""}</li>`).join("")}</ul></details>`;
  return `<div class="sx-card review${updating ? " outdated" : ""}" data-testid="sx-review-card">
    <h3 data-testid="sx-review-status">${esc(head)}</h3><p class="sub">Unsaved · Based on r${esc(rev)}</p>
    ${ch ? `<div class="sx-caps">Change from r${esc(rev)}</div><table class="sx-table sx-diff" data-testid="sx-changes"><tbody>${ch}</tbody></table>` : ""}
    ${ch ? '<div class="sx-caps">Whole plate</div>' : ""}<ul class="sx-plain sx-summary" data-testid="sx-summary">${plateSummary(pv.definition).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
    <p class="sub" data-testid="sx-source">${esc(sourceText(pv))}.</p>
    ${bad ? list(pv.issues) : '<p class="sub" data-testid="sx-validated">Checked by ThermalFEA: complete values, and each edge resolved once on the built geometry.</p>'}
    ${hist.length ? `<p class="sx-note" data-testid="sx-impact">Saving makes ${esc([...new Set(hist)].join(", "))} historical. Its stored results stay available, and the new revision starts unsolved.${(pv.definition_changes || []).some((c) => c.field === "mesh_size") ? " The inspection mesh is dropped; generate a new one after saving if you want to look at it." : ""}</p>` : ""}
    ${blockers.length && !pv.unchanged ? `<p class="sub" data-testid="sx-apply-why">Cannot save yet: ${esc(blockers.join(" "))}</p>` : ""}
    ${details}</div>`;
}

/** Geometry, properties and findings of what is drawn (draft or saved). */
export function inspectHtml({ model, view, selected, mesh }) { // ``mesh``: the Mesh panel state
  if (!model) return '<div class="sx-card"><h3>Nothing built yet</h3><p>Define a plate first. Its built geometry appears here for inspection.</p><p data-testid="sx-mesh-why">A mesh is generated for a saved plate only. Save a revision first.</p></div>';
  const area = (e) => (e.physical_area_m2 != null ? `${+e.physical_area_m2.toPrecision(6)} m²` : "—");
  const rows = (model.edges || []).map((e) => `<tr data-sx-sel="edge:${esc(e.edge)}" class="${selected === `edge:${e.edge}` ? "sel" : ""}" tabindex="0"><td>${esc(EDGE_LABEL[e.edge])}</td><td>${esc(fieldText(model.def, `edges.${e.edge}`))}</td><td>${+(e.length_m * 1000).toPrecision(6)} mm</td><td>${area(e)}</td><td>${e.ok ? "Resolved" : '<b class="sx-bad">Problem</b>'}</td></tr>`).join("");
  const finds = model.kind === "proposed" ? view.preview?.issues || [] : view.saved?.check?.issues || [];
  return `${meshCard({ ...mesh, view, model, selected })}<div class="sx-card" data-testid="sx-inspect-card"><h3>${model.kind === "proposed" ? `Unsaved plate, based on r${esc(view.preview.base_revision)}` : `Saved r${esc(view.study.saved_revision)}`}</h3>
    <ul class="sx-plain sx-summary">${plateSummary(model.def).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
    <div class="sx-caps">Edges on the built geometry</div>
    <table class="sx-table" data-testid="sx-edge-table"><thead><tr><th>Edge</th><th>Condition</th><th>Length</th><th>Heat-flow area</th><th>Check</th></tr></thead><tbody>${rows}</tbody></table>
    <small class="sub">Heat-flow area is edge length × depth.</small>
    <div class="sx-caps">Findings</div>${finds.length ? `<ul class="sx-issues">${finds.map((i) => `<li class="${esc(i.severity)}">${esc(i.message)}</li>`).join("")}</ul>` : "<p>No findings.</p>"}
    </div>`;
}

const len = (m) => (m == null ? "—" : `${+(m * 1000).toPrecision(5)} mm`);
const area = (a) => (a == null ? "—" : `${+a.toPrecision(6)} m²`);
const METRIC = "Shape describes the triangles. It does not show how accurate a solution is.";

/** Measured facts of one mesh, whichever source it came from. */
export function meshFacts(m, selected) {
  return `${kv("Triangles", esc(m.triangles.toLocaleString("en-US")))}${kv("Nodes", esc(m.nodes.toLocaleString("en-US")))}${kv("Target size (setting)", len(m.target_size_m))}
    ${kv("Shortest to longest side (measured)", `${len(m.shortest_side_m)} to ${len(m.longest_side_m)}`)}
    ${kv("Smallest angle", `${m.min_angle_deg.toFixed(2)}° in element ${esc(m.lowest_angle_element)}`)}${kv("Largest aspect ratio", m.max_aspect_ratio.toFixed(3))}${kv("Invalid triangles", esc(m.invalid_triangles))}
    <div class="row sx-meshacts">${btn("worst", `Locate element ${esc(m.lowest_angle_element)}`, { id: "sx-worst" })}</div>
    <div class="sx-caps">Boundary segments</div><table class="sx-table" data-testid="sx-boundaries"><thead><tr><th>Edge</th><th>Segments</th><th>Total length</th><th>Heat-flow area</th></tr></thead><tbody>${m.boundaries.map((b) => `<tr data-sx-sel="edge:${esc(b.edge)}" tabindex="0" class="${selected === `edge:${b.edge}` ? "sel" : ""}"><td>${esc(b.label)}</td><td>${esc(b.segments)}</td><td>${len(b.length_m)}</td><td>${area(b.heat_flow_area_m2)}</td></tr>`).join("")}</tbody></table>
    <details data-testid="sx-mesh-details"><summary>Definitions and identity</summary><p class="sub">Aspect ratio is longest side over shortest side; 1 is equilateral. ${METRIC}</p>${kv("Mesh ID", mono(m.mesh_id))}${kv("Element type", esc(m.element_type))}${kv("Total area", area(m.area_m2))}${kv("Exterior segments / nodes", `${esc(m.exterior_segments)} / ${esc(m.exterior_nodes)}`)}<p class="sub">Element numbers are native IDs from 0. Node numbers are rows of the native node array from 0. ${esc(m.association)}.</p></details>`;
}

/** Inspect: the inspection mesh of the saved plate, its action and why it may have to wait. */
export function meshCard({ view, model, busy, error, dirty, selected, arrays, hold }) {
  const i = view.inspection || {}, cur = i.current, rev = view.study.saved_revision;
  const draft = dirty || view.preview || !rev || hold;
  if (draft) {
    return `<div class="sx-card" data-testid="sx-mesh-card"><h3>Mesh</h3>${kv("Target size (draft)", esc(fieldText(model?.def, "mesh_size")))}${kv("Elements", "linear triangles")}
      <p data-testid="sx-mesh-why">${hold ? esc(hold) : "A mesh is generated for a saved plate only."} ${hold ? "" : view.preview ? "Accept and save this plate, or discard it, first." : dirty ? "Your edits are being checked." : "Save a revision first."}</p>
      ${view.preview && !hold ? `<div class="row">${btn("stage-review", "Go to review", { cls: "p", id: "sx-mesh-review" })}</div>` : ""}</div>`;
  }
  const wait = busy || !!i.busy;
  const job = activeJob(view);
  return `<div class="sx-card" data-testid="sx-mesh-card"><h3>${cur ? esc(sourceLabel({ kind: "inspection", revision: cur.revision }, view)) : `Mesh of saved r${esc(rev)}`}</h3>
    ${cur ? "" : `${kv("Target size (setting)", esc(fieldText(view.saved?.definition, "mesh_size")))}${kv("Elements", "linear triangles")}`}
    ${error ? `<p class="sx-note" role="alert" data-testid="sx-mesh-error">${esc(error)}</p>` : ""}
    ${wait ? '<p role="status" data-testid="sx-mesh-busy">Generating the mesh…</p>' : cur ? `${arrays ? "" : '<p role="status">Loading the drawing…</p>'}${meshFacts(cur.summary, selected)}
      <small class="sub" data-testid="sx-mesh-origin">Generated ${cur.initiator?.kind === "assistant" ? "at the assistant's request" : "by you"} in ${seconds(cur.elapsed_s)}. Kept in memory until you edit, save or close. A run builds its own mesh.</small>`
    : `${i.dropped ? `<p class="sub" data-testid="sx-mesh-dropped">The mesh of r${esc(i.dropped.revision)} was dropped: ${esc(i.dropped.reason)}.</p>` : ""}<p class="sub">Look at the triangles before solving. Nothing is saved, and solving does not need it.</p>`}
    ${cur ? "" : `<div class="row">${btn("mesh", `Generate mesh`, { cls: "p", id: "sx-generate-mesh", attrs: wait ? "disabled" : "" })}</div>`}
    ${job ? '<small class="sub">A job is running. Inspection does not affect it.</small>' : ""}</div>`;
}

export function runsTable(view) {
  const rows = shownRuns(view).map((x) => {
    const l = runStatusLabel(x);
    return `<tr data-testid="sx-run-${esc(x.run_id)}"><td>${x.revision != null ? `r${esc(x.revision)}` : "—"}</td><td>${mono(x.run_id)}</td><td><span class="sx-tag ${l.tone}">${esc(l.text)}</span>${l.problems.length ? `<small class="sx-issue">${esc(l.problems.join("; "))}</small>` : ""}</td></tr>`;
  }).join("");
  return rows ? `<table class="sx-table" data-testid="sx-runs"><thead><tr><th>Revision</th><th>Job</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="sub">No recorded jobs.</p>';
}

const inputs = (p) => `${kv("Size", `${len(p.width_m)} × ${len(p.height_m)}, depth ${len(p.depth_m)}`)}${kv("Material", `${esc(p.material)}, k = ${esc(+p.k_W_mK.toPrecision(7))} W/(m·K)`)}
    ${p.edges.map((e) => kv(`${e.label} edge`, e.kind === "adiabatic" ? "Insulated" : kelvin(e.temperature_K))).join("")}${kv("Mesh", `linear triangles, target ${len(p.mesh_target_m)}`)}${kv("Analysis", esc(p.analysis))}${kv("Runs on", esc(p.execution))}`;

/** One recorded job in words; ``link`` says whether this page still hears from the server. */
export function jobCard(job, link) {
  const t = jobText(job);
  return `<div class="sx-card sx-job ${t.tone}" data-testid="sx-job" data-phase="${esc(job.phase)}"><h3>r${esc(job.revision)} · ${esc(t.text)}</h3>
    ${kv("Job", mono(job.run_id))}${kv(job.final ? "Time used" : "Time so far", `${seconds(job.elapsed_s)}${job.wall_time_s ? ` of ${seconds(job.wall_time_s)} allowed` : ""}`)}${job.channel ? kv("Authorized by you", job.channel === "workbench" ? "in this Workbench" : "on the command line") : ""}
    ${job.reason ? `<p data-testid="sx-job-reason">${esc(job.reason)}</p>` : ""}
    ${job.final ? "" : `<p class="sub">You can look at meshes and earlier results meanwhile. Editing waits for the job. Closing or reloading this page does not stop it.</p>`}
    ${link === "lost" ? '<p class="sx-note" role="alert" data-testid="sx-job-lost">The server is not answering. The job is not affected by this page; its state will update when the connection returns.</p>' : ""}</div>`;
}

/** Solve: the exact job to authorize, its progress, and the command line as an alternative. */
export function solveHtml({ view, handoff, unsaved, copied, refreshed, run = {} }) {
  const x = view ? view.external_solve : handoff?.external_solve;
  if (!x) return '<div class="sx-card"><h3>No study open</h3><p>Open a study to see its saved revision and jobs.</p></div>';
  if (unconfirmedCurrent(view)) return `<div class="sx-card" data-testid="sx-solve-card"><h3>Solution status not confirmed</h3>
      <p>r${esc(x.revision)} has a recorded job, but its stored results could not be read just now. Read again in Evaluate before deciding whether a solve is needed.</p></div>
    <div class="sx-card"><div class="sx-caps">Known jobs</div>${runsTable(view)}</div>`;
  const command = commandHtml({ view, handoff, x, copied, refreshed });
  if (!view) return command;
  const job = view.jobs?.job, live = activeJob(view), plan = view.run_plan, rev = view.study.saved_revision;
  let main;
  if (live || (job && job.phase === "verified" && view.study.model_state === "solved")) main = `${unsaved && !live ? `<p class="sx-note" data-testid="sx-solve-blocked">Your unsaved work is not part of saved r${esc(rev)}. Save it first: only a saved revision can be solved.</p>` : ""}${jobCard(job, run.link)}`;
  else if (!x.eligible && x.reason) main = `<div class="sx-card" data-testid="sx-solve-card"><h3>${view.study.model_state === "solved" ? `r${esc(rev)} is solved` : "No solve available"}</h3><p data-testid="sx-solve-reason">${esc(x.reason)}</p></div>`;
  else {
    const before = job ? `<p class="sub" data-testid="sx-attempts">Earlier attempt ${esc(shortRun(job.run_id))}: ${esc(jobText(job).text.toLowerCase())}${job.reason ? ` (${esc(job.reason)})` : ""}. Running again starts a new job.</p>` : "";
    main = `<div class="sx-card" data-testid="sx-solve-card"><h3>Run saved r${esc(rev)}</h3><p><b class="sx-elide" title="${esc(view.study.title)}">${esc(view.study.title)}</b></p>
      ${unsaved ? '<p class="sx-note" data-testid="sx-solve-blocked">You have unsaved work. Save or discard it first: only a saved revision can be solved.</p>'
    : run.error ? `<p class="sx-note" role="alert" data-testid="sx-run-error">${esc(run.error)}</p>`
    : !plan ? '<p role="status">Checking the saved plate…</p>'
    : `<div data-testid="sx-plan">${inputs(plan.settings)}</div>
      ${plan.problems.length ? `<ul class="sx-issues" data-testid="sx-plan-problems">${plan.problems.map((q) => `<li class="error">${esc(q.message)} ${q.stage === "define" ? btn("stage-define", "Go to Define", { cls: "link" }) : ""}</li>`).join("")}</ul>` : `<p data-testid="sx-plan-ready"><b>Ready.</b> Nothing has started. Run r${esc(rev)} authorizes one job on this computer, limited to ${seconds(plan.wall_time_s)}. ${esc(plan.attempts_left)} attempt(s) remain in this study.</p>`}
      <p class="sub">The job meshes the saved plate itself. An inspection mesh is not used.</p>
      ${plan.prepared_by?.kind === "assistant" ? '<p class="sub" data-testid="sx-plan-by">Prepared at the assistant’s request. Only you can start it.</p>' : ""}`}${before}
      ${plan && !unsaved ? `<details><summary>Identity</summary>${kv("Saved model", mono(plan.model_hash))}${kv("Physical basis", mono(plan.basis_physical))}${kv("Plan", mono(plan.plan_id))}${kv("Operation", mono(plan.operation_id))}</details>` : ""}</div>`;
  }
  return `${main}<div class="sx-card"><div class="sx-caps">Known jobs</div>${runsTable(view)}</div>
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
  return `<div class="${view ? "" : "sx-card"}" ${view ? "" : 'data-testid="sx-solve-card"'}>${view ? "" : `<h3>Solve from the command line</h3><p><b class="sx-elide" title="${esc(title)}">${esc(title)}</b> · saved r${esc(x.revision)}</p>${x.reason ? `<p data-testid="sx-solve-reason">${esc(x.reason)}</p>` : ""}`}
      ${steps}${cmd}${refreshed ? `<p role="status" data-testid="sx-refreshed">${esc(refreshed)}</p>` : ""}</div>`;
}

const pt = (p) => (p ? `(${p.map((v) => +(v * 1000).toPrecision(6)).join(", ")}) mm` : "");

/** Run selectors, attribution, exclusions and the trace of each stored value. */
export function evaluateHtml({ results, busy, error, picks, show = {}, selected }) {
  if (busy && !results) return '<div class="sx-card" role="status">Reading stored results…</div>';
  if (error) return `<div class="sx-card" data-testid="sx-eval-error"><h3>Stored results could not be read</h3><p>${esc(error)}</p><p>The solution status of this study is not confirmed until a read succeeds. Nothing was changed.</p>${btn("refresh-results", "Read again")}</div>`;
  if (!results) return '<div class="sx-card"><h3>No study open</h3></div>';
  const ok = results.runs.filter((r) => r.eligible);
  const out = results.runs.filter((r) => !r.eligible);
  const excluded = out.length ? `<div class="sx-card" data-testid="sx-excluded"><div class="sx-caps">Not available for comparison</div><ul class="sx-plain">${out.map((r) => `<li><b>${r.revision != null ? `r${esc(r.revision)}` : "No revision"}</b> ${mono(r.run_id)} · ${esc(r.binding)} · recorded ${esc(r.lifecycle)}<small class="sx-issue">${esc(r.reasons.join("; "))}</small></li>`).join("")}</ul></div>` : "";
  if (!ok.length) return `<div class="sx-card" data-testid="sx-eval-empty"><h3>No measurements yet</h3><p>${results.saved_revision ? "No run of this study has verified stored results. Solve a saved revision first." : "Save a plate, then solve it."}</p>${btn("stage-solve", "Go to Solve", { cls: "p" })}</div>${excluded}`;
  const sel = (side, label) => `<label class="sx-pick"><span>${label}</span><select data-sx-pick="${side}" data-testid="sx-pick-${side}"><option value="">None</option>${results.runs.map((r) => `<option value="${esc(r.run_id)}"${picks[side] === r.run_id ? " selected" : ""}${r.eligible || picks[side] === r.run_id ? "" : " disabled"}>r${esc(r.revision ?? "?")} · ${r.current ? "current" : esc(r.binding)} · ${esc(r.run_id)}${r.eligible ? "" : " · unavailable"}</option>`).join("")}</select></label>`;
  const trace = [["Baseline", results.baseline], ["Comparison", results.comparison]].filter(([, r]) => r?.eligible).map(([name, r]) => `<details data-testid="sx-trace-${name.toLowerCase()}"><summary>${name}: r${esc(r.revision)} sources</summary>
      ${kv("Study", mono(r.identity.study_key))}${kv("Saved revision", `r${esc(r.identity.revision)} · ${esc(r.binding)}`)}${kv("Job", mono(r.identity.job_run_id))}${kv("Job results ID", mono(r.identity.job_results_run_id))}${kv("File run ID", mono(r.identity.file_run_id))}${kv("Evidence", esc(r.identity.evidence))}
      ${kv("Temperature", `plate center ${pt(r.probe.point_m)}, ${esc(r.probe.method)}`)}
      ${r.reactions.map((q) => kv(q.source, `${esc(q.method)}, ${esc(q.aggregation)}, ${esc(q.sign)}${q.boundary ? `; ${+(q.boundary.length_m * 1000).toPrecision(6)} mm, ${+q.boundary.area_m2.toPrecision(6)} m²` : ""}`)).join("")}
      ${r.insulated.length ? kv("Insulated (condition, not measured)", esc(r.insulated.join(", "))) : ""}</details>`).join("");
  const problem = ["baseline", "comparison"].filter((s) => results[s] && !results[s].eligible).map((s) => `<p class="sx-note" data-testid="sx-unusable-${s}"><b>${s === "baseline" ? "Baseline" : "Comparison"} ${results[s].revision != null ? `r${esc(results[s].revision)}` : ""} is not usable.</b> ${esc((results[s].reasons || []).join("; "))}. No other run was used in its place.</p>`).join("");
  return `${showCard({ results, show, selected })}<div class="sx-card" data-testid="sx-eval-card"><h3>Compare</h3>${sel("baseline", "Baseline")}${sel("comparison", "Comparison")}
      <div class="row">${btn("swap", "Swap", { id: "sx-swap" })}${btn("refresh-results", "Read again")}<span class="sub" role="status">${busy ? "Reading stored results…" : ""}</span></div>
      ${problem}${results.attribution ? `<p data-testid="sx-attribution">${esc(results.attribution)}</p>` : ok.length === 1 ? '<p class="sub">One verified run is available. A comparison needs two.</p>' : ""}
      <small class="sub">Change is comparison minus baseline, computed before rounding. Heat is positive into the solid and covers the whole named edge.</small></div>
    <div class="sx-card"><div class="sx-caps">Where each value comes from</div>${trace}</div>${excluded}`;
}

/** The displayed run: what is drawn, a probe and the heat rate of one edge. */
function showCard({ results, show, selected }) {
  const d = show.data, src = d?.source;
  const opts = results.runs.map((r) => `<option value="${esc(r.run_id)}"${show.run === r.run_id ? " selected" : ""}${r.eligible || show.run === r.run_id ? "" : " disabled"}>r${esc(r.revision ?? "?")} · ${r.current ? "current" : esc(r.binding)} · ${esc(shortRun(r.run_id))}${r.eligible ? "" : " · unavailable"}</option>`).join("");
  const seg = (id, text) => `<button type="button" data-sx-act="show-${id}" data-testid="sx-show-${id}" aria-pressed="${show.mode === id}" class="${show.mode === id ? "sel" : ""}">${text}</button>`;
  const state = show.busy ? '<p role="status">Reading the stored field…</p>' : show.error ? `<p class="sx-note" role="alert" data-testid="sx-show-error">${esc(show.error)}</p>`
    : d?.display_problem ? `<p class="sx-note" data-testid="sx-show-problem">${esc(d.display_problem)}</p>` : "";
  const P = show.probe || {}, H = show.heat || {};
  const edge = selected?.startsWith("edge:") ? selected.slice(5) : "";
  const reading = P.busy ? "Reading…" : P.error ? `<span class="sx-issue" role="alert" data-testid="sx-probe-error">${esc(P.error)}</span>`
    : P.result ? `<b data-testid="sx-probe-value" data-k="${esc(P.result.T_K)}">${kelvin(P.result.T_K)}</b> at (${esc(+(P.result.x_m * 1000).toPrecision(7))}, ${esc(+(P.result.y_m * 1000).toPrecision(7))}) mm in r${esc(P.result.source.revision)}<small class="sub">Interpolated inside the triangle that contains the point.</small>` : '<span class="sub">Click the temperature drawing, or enter a point.</span>';
  const heat = H.busy ? "Reading…" : H.error ? `<span class="sx-issue" role="alert">${esc(H.error)}</span>` : !H.result ? '<span class="sub">Choose an edge here or in the drawing.</span>'
    : !H.result.measured ? `<span data-testid="sx-heat-insulated"><b>${esc(H.result.label)} edge.</b> ${esc(H.result.note)}</span>`
    : `<b data-testid="sx-heat-value" data-w="${esc(H.result.heat_W)}">${formatMeasure(H.result.heat_W, { unit: "W", group: "measured" })}</b> through the whole ${esc(H.result.label.toLowerCase())} edge of r${esc(H.result.source.revision)}
      <small class="sub">${H.result.heat_W >= 0 ? "Heat enters the plate here." : "Heat leaves the plate here."} Positive is into the solid. Edge ${len(H.result.length_m)} × depth = ${area(H.result.heat_flow_area_m2)}. Method: ${esc(String(H.result.method).replaceAll("_", " "))}.</small>
      <small class="sub">Energy imbalance of the run: ${formatMeasure(H.result.imbalance_W, { unit: "W", group: "check" })}.</small>`;
  return `<div class="sx-card" data-testid="sx-show-card"><h3>Displayed run</h3>
    <label class="sx-pick"><span>Run</span><select data-sx-show data-testid="sx-show-run">${opts}</select></label>
    <div class="sx-seg" role="group" aria-label="What to draw">${seg("temperature", "Temperature")}${seg("mesh", "Run mesh")}</div>${state}
    ${src && !show.busy ? `<p class="sub">${esc(kelvin(d.temperature.min_K))} to ${esc(kelvin(d.temperature.max_K))} over ${esc(d.temperature.nodes)} nodes, linear inside each triangle.</p>
    <div class="sx-caps">Probe temperature</div><div class="row sx-probe"><label>x <input data-sx-probe="x" data-testid="sx-probe-x" inputmode="decimal" value="${esc(P.x ?? "")}" aria-label="x coordinate"></label><label>y <input data-sx-probe="y" data-testid="sx-probe-y" inputmode="decimal" value="${esc(P.y ?? "")}" aria-label="y coordinate"></label><select data-sx-probe="unit" aria-label="Coordinate unit">${["mm", "m", "in"].map((u) => `<option${(P.unit || "mm") === u ? " selected" : ""}>${u}</option>`).join("")}</select>${btn("probe", "Probe", { id: "sx-probe" })}</div>
    <p class="sx-reading" role="status" data-testid="sx-probe-reading">${reading}</p>
    <div class="sx-caps">Boundary heat</div><div class="sx-seg" role="group" aria-label="Edge">${EDGES.map((e) => `<button type="button" data-sx-sel="edge:${e}" data-testid="sx-heat-${e}" aria-pressed="${edge === e}" class="${edge === e ? "sel" : ""}">${EDGE_LABEL[e]}</button>`).join("")}</div>
    <p class="sx-reading" role="status" data-testid="sx-heat-reading">${heat}</p>
    ${d.mesh ? `<details data-testid="sx-run-mesh"><summary>Mesh of this run: ${esc(d.mesh.triangles.toLocaleString("en-US"))} triangles</summary>${meshFacts(d.mesh, selected)}</details>` : ""}
    <details><summary>Source identity</summary>${kv("Run", mono(src.run_id))}${kv("Job results ID", mono(src.job_results_run_id))}${kv("File run ID", mono(src.file_run_id))}${kv("Saved case", mono(src.case_hash))}</details>` : ""}</div>`;
}

export function compareTable({ results, busy, error, selected }) {
  if (error) return '<p class="sub sx-pad">No measurements are shown until a read succeeds.</p>';
  if (!results || !results.rows.length) return busy ? "" : '<p class="sub sx-pad">Choose a verified run to read its measurements.</p>';
  const head = (r) => (r?.eligible ? `r${esc(r.revision)} <small>${r.current ? "current" : "historical"}</small>` : "—");
  const body = [["measured", "Stored measurements"], ["check", "Energy check"], ["input", "Inputs"], ["mesh", "Actual mesh"]].map(([g, title]) => {
    const rows = results.rows.filter((r) => r.group === g);
    return `<tr class="sx-rowgroup"><th colspan="4">${title}</th></tr>${rows.map((r) => {
      const where = r.id === "T_center" ? `<small>${esc([...new Set([pt(r.baseline_point_m), pt(r.comparison_point_m)].filter(Boolean))].join(" and "))}</small>` : "";
      const s = r.edge ? `edge:${r.edge}` : null;
      return `<tr data-testid="sx-row-${esc(r.id)}" ${s ? `data-sx-sel="${s}" tabindex="0"` : ""} class="${s && selected === s ? "sel" : ""}"><td>${esc(r.label)}${where}</td><td title="${esc(r.baseline ?? "")}">${formatMeasure(r.baseline, r)}</td><td title="${esc(r.comparison ?? "")}">${formatMeasure(r.comparison, r)}</td><td title="${esc(r.delta ?? "")}">${r.withheld ? `<span class="sx-withheld">not compared<small>${esc(r.withheld)}</small></span>` : r.delta == null ? "—" : `<b>${formatMeasure(r.delta, r, { signed: true })}</b>`}</td></tr>`;
    }).join("")}`;
  }).join("");
  return `<table class="sx-table sx-compare" data-testid="sx-compare"><thead><tr><th>Quantity</th><th>Baseline ${head(results.baseline)}</th><th>Comparison ${head(results.comparison)}</th><th>Change</th></tr></thead><tbody>${body}</tbody></table>`;
}

const EVENT = { review_built: "Plate previewed", approved: "Accepted and saved", run_authorized: "Solve authorized", job_complete: "Job recorded complete", job_failed: "Job failed", job_queued: "Job queued", job_running: "Job running", job_cancelled: "Job cancelled", job_timeout: "Job stopped at the time limit", job_interrupted: "Job interrupted" };
/** The study's own decision record; it survives closing, reopening and a restart. */
export function timelineHtml(rows) {
  const li = (rows || []).map((t) => `<li><b>${esc(EVENT[t.event] || t.event)}</b>${t.revision != null ? ` · r${esc(t.revision)}` : ""} · ${esc(t.actor)}${t.prepared_by === "assistant" ? " (prepared at the assistant's request)" : ""} <small>${esc(t.source)}${[t.assistant_proposal, t.review, t.approval, t.operation, t.run].filter(Boolean).map((i) => ` · ${mono(i)}`).join("")}${t.owner_corrections?.length ? ` · owner changed ${esc(t.owner_corrections.join(", "))}` : ""}${t.time ? ` · ${esc(whenText(t.time))}` : ""}</small></li>`).join("");
  return li ? `<ol class="sx-plain sx-timeline" data-testid="sx-timeline">${li}</ol>` : '<p class="sub">No saved decisions yet.</p>';
}

// ------------------------------------------------------------------ assistant permission (3B)
const named = (id, runs) => { const r = (runs || []).find((x) => x.run_id === id); return `r${esc(r?.revision ?? "?")} · ${mono(id)}`; };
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
  return `<div class="sx-note" data-testid="sx-chat-expired" data-server="${esc(server || "")}">This assistant session ended because ${esc(reason)}.${was} <span role="status" data-testid="sx-end-state">${state}</span> Earlier messages stay readable. <div class="row">${btn("export-json", "Download evidence", { cls: "link" })}${failed ? btn("revoke", "Try to end it again", { cls: "p", id: "sx-revoke-again" }) : btn("fresh-chat", "Start a new session", { cls: "p", id: "sx-fresh-chat", attrs: server === "pending" ? "disabled" : "" })}</div></div>`;
}

/** What the owner may allow for this session. Nothing is preselected; sending is separate. */
export function grantHtml({ view, want, picks, chat, clean, busy }) {
  const g = chat?.grants, runs = eligibleRuns(view), saved = view.study.saved_revision;
  const names = g ? [g.mesh && "generate the inspection mesh", g.prepare && "prepare a run and read job status", g.results?.length && `read the results of ${g.results.map((id) => { const r = (view.runs || []).find((x) => x.run_id === id); return r ? `r${r.revision}` : "a run"; }).join(" and ")}`].filter(Boolean) : [];
  if (g && chat.conv && !chat.expired) return `<div class="sx-card" data-testid="sx-scope"><b>Allowed for saved r${esc(chat.revision)}</b>
    <p>The assistant may ${esc(names.join("; "))}, or propose a plate. It cannot start or cancel a job, save, approve or repair.</p>
    ${g.results?.length ? sharedHtml({ ...sharedSelection(g.results, picks, view.runs), order: g.results }, picks, view.runs) : ""}
    <div class="row">${btn("change-grants", "Change permission", { id: "sx-change-grants", attrs: busy ? "disabled" : "" })}${btn("revoke", "End permission", { id: "sx-revoke", attrs: busy ? "disabled" : "" })}</div></div>`;
  if (!saved || (chat?.expired && chat.conv)) return "";
  const box = (k, label, on, off, why = "") => `<label class="sx-check"><input type="checkbox" data-sx-grant="${esc(k)}" data-testid="sx-grant-${esc(k)}" ${on ? "checked" : ""} ${off ? "disabled" : ""}> <span>${label}${off && why ? ` <small class="sub">${esc(why)}</small>` : ""}</span></label>`;
  const any = want.mesh || want.prepare || want.runs.length;
  return `<details class="sx-card" data-testid="sx-grants"${any ? " open" : ""}><summary>Allow more for saved r${esc(saved)}</summary>
    ${box("mesh", "Generate the inspection mesh and read its counts and element shape", want.mesh, !clean, "Save or discard your changes first.")}
    ${box("prepare", "Prepare a run for your decision and read job status", want.prepare, !clean, "Save or discard your changes first.")}
    ${runs.length ? `<p class="sub">Read stored temperatures and heat rates of up to two runs:</p>${runs.map((r) => box(`run:${r.run_id}`, `r${esc(r.revision)} · <span class="sx-mono">${esc(shortRun(r.run_id))}</span>`, want.runs.includes(r.run_id), !want.runs.includes(r.run_id) && want.runs.length >= 2)).join("")}${want.runs.length ? sharedHtml(sharedSelection(want.runs, picks, view.runs), picks, view.runs) : ""}` : '<p class="sub">Results can be shared once a run is verified.</p>'}
    <p class="sub">Only what you select is used. The permission ends when you save, transfer or close the study, end it, change the runs or their order in Compare, or change the model profile. Starting a job always stays with you.</p>
    <div class="row">${btn("allow", chat?.conv ? "Allow and start a new session" : "Allow and start session", { cls: "p", id: "sx-allow", attrs: any && !busy ? "" : "disabled" })}</div></details>`;
}

/** One ThermalFEA operation the assistant asked for: what was done, by whom, where to look. */
export function operationCard(op, { late = false } = {}) {
  const r = op.result || {}, card = (html) => `<div class="sx-prop-card" data-testid="sx-op-card" data-tool="${esc(op.tool)}" data-outcome="${esc(op.outcome)}">${html}</div>`;
  if (op.outcome === "refused") return card(`<b>ThermalFEA refused this request.</b> ${esc(op.error)}`);
  const rev = `r${esc(op.study_revision)}`;
  if (op.tool === "generate_mesh") return card(`<b>Inspection mesh of ${rev} ${op.outcome === "reused" ? "reused" : "generated"} by ThermalFEA</b> · ${esc(r.mesh?.triangles)} triangles · not a solution ${btn("stage-inspect", "Open mesh", { cls: "link" })}`);
  if (op.tool === "prepare_solve") return card(`<b>${r.status === "prepared" ? `Run of ${rev} prepared` : esc(r.message)}</b>${r.status === "prepared" ? " · not started, your decision" : ""} ${btn("stage-solve", "Open Solve", { cls: "link" })}`);
  if (op.tool === "read_job_status") return card(`Job status read from the study record ${btn("stage-solve", "Open Solve", { cls: "link" })}`);
  if (op.tool === "show_result_view") return card(`<b>r${esc(r.source?.revision)} ${esc(r.view)}</b> ${late ? "" : btn("show-view", "Show it", { cls: "link", id: "sx-op-card-show", attrs: `data-run="${esc(r.source?.run_id)}" data-view="${esc(r.view)}"` })}`);
  const from = op.tool === "compare_runs" ? (r.baseline ? `r${esc(r.baseline.revision)} (baseline) and r${esc(r.comparison?.revision)} (comparison)` : `r${esc(r.comparison?.revision)}`) : `r${esc(r.source?.revision)}`;
  return card(`Read by ThermalFEA from the stored results of ${from} ${btn("stage-evaluate", "Open Evaluate", { cls: "link" })}`);
}
