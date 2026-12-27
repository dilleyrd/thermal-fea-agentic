/**
 * Pure HTML of the study page for native models (3C): the review of a draft, the Inspect mesh
 * panel, Selection details, history, the recovery banner and the four starts of a blank study.
 * State in, markup out, no DOM. Every value comes from a server reply and is escaped.
 */

import { activeJob, revisionStatus, seconds, sourceLabel } from "./study_model.js";
import { btn, esc, icon, kv, mono, reviewHtml, whenText } from "./study_views.js";
import { typeInfo } from "./wb_symbols.js";
import { groupState, plainIssue } from "./wb_tree.js";
import { REV0_NOTE, revName } from "./rev.js";

const goto = (address, text = "Open") => btn("goto", esc(text), { cls: "link", attrs: `data-address="${esc(address)}"` });
const num = (v, digits = 6) => (typeof v === "number" && Number.isFinite(v) ? String(+v.toPrecision(digits)) : "—");
export const lengthText = (m) => (typeof m === "number" && Number.isFinite(m) ? `${num(m * 1000, 5)} mm` : "—");
const actorText = (a) => (a === "assistant" ? "assistant" : "you");

const issueItems = (list) => (list || []).map((i) => `<li class="${esc(i.severity)}" title="${esc(i.message)}">${esc(plainIssue(i.message))}${i.remedy ? ` <small class="sub">${esc(i.remedy)}</small>` : ""} ${i.address ? goto(i.address) : ""}</li>`).join("");

const MEMBER = { 0: ["point", "points"], 1: ["boundary", "boundaries"], 2: ["surface", "surfaces"] };
const CHANGE = { lost: "no longer found", removed: "removed", resized: "resized" };

function referenceRow(r) {
  const size = (x) => (x?.count ? `${x.count} ${MEMBER[x.dim][x.count === 1 ? 0 : 1]}${x.measure == null ? "" : x.dim === 2 ? `, ${num(x.measure * 1e6)} mm²` : `, ${lengthText(x.measure)}`}` : "none");
  const users = (r.used_by || []).map((u) => (typeof u === "string" ? u : u.label || u.address)).filter(Boolean);
  const bad = ["lost", "removed"].includes(r.change);
  const name = r.selection === "all" ? "All surfaces" : r.selection;
  return `<li class="${bad ? "error" : "sx-minor"}"><b>${esc(name)}</b> ${CHANGE[r.change] || esc(r.change)}: ${esc(size(r.before))} → ${esc(size(r.after))}${users.length ? `<small class="sub">${r.change === "lost" ? "Not applied until repaired" : "Used by"}: ${esc(users.join(", "))}</small>` : ""} ${goto(`selection:${r.selection}`, r.change === "lost" ? "Repair the selection" : "Check")}</li>`;
}

/** Targets that need a decision stay open; those that only follow the geometry are counted. */
function referencesHtml(refs) {
  const bad = refs.filter((r) => r.change !== "resized"), moved = refs.filter((r) => r.change === "resized");
  return `<div data-testid="sx-review-references">${bad.length ? `<ul class="sx-issues">${bad.map(referenceRow).join("")}</ul>` : ""}${moved.length ? `<details${bad.length ? "" : " open"}><summary>${moved.length} target${moved.length === 1 ? "" : "s"} resized with the geometry, still found</summary><ul class="sx-issues">${moved.map(referenceRow).join("")}</ul></details>` : ""}</div>`;
}

const definedText = (s) => [s.defined_by, s.rule, s.tolerance ? `matching tolerance ${s.tolerance.text}` : ""].filter(Boolean).join(" · ");

/** New and changed selections in the words of the Selection pane, old rule beside the new one. */
function selectionsHtml(rows) {
  const item = (r) => `<li><b>${esc(r.selection)}</b>: ${!r.before ? "" : definedText(r.before) === definedText(r.after) ? '<small class="sub">The rule reads the same; its members follow the model.</small>' : `<small class="sub">was ${esc(definedText(r.before))}</small>`}<span data-testid="sx-rule-after">${esc(definedText(r.after))}</span>${r.matches ? `<small class="sub">Matches ${esc(r.matches)}</small>` : ""}${r.after.complete === false ? '<small class="sub">This sentence is partial. Check shows the complete rule.</small>' : ""} ${goto(r.address, "Check")}</li>`;
  return `<details data-testid="sx-review-selections"${rows.length > 4 ? "" : " open"}><summary>What ${rows.length === 1 ? "1 new or changed selection selects" : `${rows.length} new or changed selections select`}</summary><ul class="sx-issues">${rows.map(item).join("")}</ul></details>`;
}

/** The review of a native draft against the saved revision. */
export function modelReviewHtml({ view, updating, blockers }) {
  const pv = view.preview;
  const rev = pv.base_revision;
  const head = updating ? "Updating the review" : pv.unchanged && !pv.blocking ? "Only open entries or names changed" : pv.blocking ? "This draft cannot be saved yet" : "Ready for your review";
  const changes = pv.changes || [];
  const steps = pv.steps || [];
  const open = pv.unresolved || [];
  const refs = pv.references || [];
  const hist = [...new Set((pv.invalidates || []).map((r) => `${revName(r.revision)}`))];
  const fixes = pv.origin?.owner_corrections || [];
  return `<div class="sx-card review${updating ? " outdated" : ""}" data-testid="sx-review-card">
    <h3 data-testid="sx-review-status">${esc(head)}</h3><p class="sub">Unsaved · Based on ${revName(rev)}</p>
    ${pv.blocking_reason ? `<p class="sx-note" role="alert">${esc(pv.blocking_reason)}</p>` : ""}
    <p data-testid="sx-solve-ready">${pv.solve_ready ? "<b>Ready to solve</b> after saving." : `<b>${esc(pv.open_items ?? open.length)} open item(s).</b> ${pv.blocking ? "" : "You may save an incomplete revision; it cannot be solved until these are settled."}`}</p>
    <div class="sx-caps">Changes${rev ? ` from ${revName(rev)}` : ""}</div>
    ${changes.length ? `<ul class="sx-changes" data-testid="sx-changes">${changes.map((c) => `<li>${esc(c)}${pv.added?.[c] ? `: ${esc(pv.added[c])}` : ""}</li>`).join("")}</ul>` : '<p class="sub" data-testid="sx-changes">No change of the physical model.</p>'}
    ${(pv.selections || []).length ? selectionsHtml(pv.selections) : ""}
    ${open.length ? `<div class="sx-caps">Still to enter</div><ul class="sx-issues" data-testid="sx-review-open">${open.map((u) => `<li class="error">${esc(u.label)}: ${esc(u.message)} ${u.address ? goto(u.address) : ""}</li>`).join("")}</ul>` : ""}
    ${refs.length ? `<div class="sx-caps">Targets that changed</div>${referencesHtml(refs)}` : ""}
    <div class="sx-caps">Checks</div>${(pv.issues || []).length ? `<ul class="sx-issues" data-testid="sx-review-issues">${issueItems(pv.issues)}</ul>` : '<p class="sub" data-testid="sx-validated">No errors or warnings.</p>'}
    ${steps.length ? `<details data-testid="sx-review-steps"><summary>${steps.length} step(s)${steps.some((s) => s.actor === "assistant") ? ", including the assistant's" : ", all yours"}</summary><ol class="sx-steps">${steps.map((s) => `<li>${esc(s.label)} <small class="sub">by ${actorText(s.actor)}</small></li>`).join("")}</ol></details>` : ""}
    ${fixes.length ? `<p class="sub" data-testid="sx-corrections">Your corrections after the assistant: ${esc(fixes.join("; "))}.</p>` : ""}
    <p class="${hist.length ? "sx-note" : "sub"}" data-testid="sx-impact">${hist.length ? `Saving makes ${esc(hist.join(", "))} historical. Its stored results stay available; the new revision starts unsolved.` : "No earlier result of the current revision is affected."}</p>
    ${blockers.length ? `<p class="sub" data-testid="sx-apply-why">Cannot save yet: ${esc(blockers.join(" "))}</p>` : ""}
    <details data-testid="sx-exec-details"><summary>View execution details</summary>${kv("Native review", `<span class="sx-mono" data-testid="sx-proposal-id">${esc(pv.proposal_id)}</span>`)}${kv("Candidate", mono(pv.candidate_hash))}${pv.origin?.proposal_id ? kv("Assistant proposal", mono(pv.origin.proposal_id)) : ""}</details></div>`;
}

/** The Review stage: a model review, a plate review, or why there is nothing to review. */
export function reviewPanelHtml({ view, updating, blockers, issues, lastApply }) {
  const pv = view.preview;
  if (pv?.kind === "model") return modelReviewHtml({ view, updating, blockers });
  if (pv) return reviewHtml({ view, updating, blockers, issues, lastApply });
  const rev = view.study.saved_revision;
  const list = issues.length ? `<ul class="sx-issues" data-testid="sx-review-issues">${issueItems(issues)}</ul>` : "";
  if (lastApply && lastApply.revision === rev && !view.native?.dirty) {
    return `<div class="sx-card" data-testid="sx-review-empty"><h3 data-testid="sx-saved">Saved ${revName(rev)}</h3><p>You approved this revision. No analysis was started.</p>
      <details><summary>View execution details</summary>${kv("Review", `<span class="sx-mono" data-testid="sx-saved-review">${esc(lastApply.proposal_id)}</span>`)}${kv("Owner approval", `<span class="sx-mono" data-testid="sx-saved-approval">${esc(lastApply.approval_id)}</span>`)}${kv("Journal entry", `<span data-testid="sx-saved-journal">${esc(lastApply.journal_seq)}</span>`)}${lastApply.replayed ? kv("Outcome", "recorded save returned; not saved twice") : ""}</details></div>`;
  }
  return `<div class="sx-card" data-testid="sx-review-empty"><h3>${view.native?.dirty ? "Changes not reviewed yet" : "Nothing to review"}</h3><p>${updating ? "The draft is being checked." : view.native?.dirty ? "Choose Review changes to see the draft against the saved revision." : rev ? `The draft matches saved ${revName(rev)}.` : "The study is blank. Create the model in Define."}</p>${view.native?.dirty && !updating && !view.study.needs_reconcile ? btn("preview", "Review changes", { cls: "p", id: "sx-preview" }) : ""}${list}</div>`;
}

/* ------------------------------------------------------------------ Inspect: mesh */

const FAMILY = { T3: "linear triangles", T6: "quadratic triangles", Q4: "linear quadrilaterals", Q8: "quadratic quadrilaterals" };
const familyText = (f) => Object.entries(f || {}).map(([k, n]) => `${n.toLocaleString("en-US")} ${FAMILY[k] || k} (${k})`).join(", ") || "—";
const spread = (s) => (s ? `${lengthText(s.min_m)} / ${lengthText(s.median_m)} / ${lengthText(s.max_m)}` : "—");
const RULE = { curve_sizes: "Curve size", curve_divisions: "Curve divisions", refinement: "Refinement", point_sizes: "Point size", part_sizes: "Part target", structured: "Mapped mesh", global: "Global size" };
const MEASURES = [["min_angle_deg", "Smallest angle", "min_angle_deg", "°"], ["aspect_ratio", "Largest aspect ratio", "max_aspect_ratio", ""], ["jacobian_ratio", "Smallest Jacobian ratio", "min_jacobian_ratio", ""]];

/** Settings, effective and overridden rules of the mesh plan of one model. */
export function meshPlanHtml(plan) {
  if (!plan) return '<p class="sub">No mesh plan: there is no geometry to mesh yet.</p>';
  const s = plan.settings || {};
  const rows = (plan.rules || []).map((r) => `<tr class="${r.status === "effective" ? "" : "sx-bad-row"}"><td>${esc(RULE[r.kind] || r.kind)}<small>${esc(r.label)}</small></td><td>${esc(r.text)}</td><td>${esc(r.status)}${r.reason ? `<small>${esc(r.reason)}</small>` : ""}</td><td>${r.address ? goto(r.address, "Edit") : ""}</td></tr>`).join("");
  return `${kv("Global size", esc(s.global_text ?? lengthText(s.global_size_m)))}${kv("Shape and order", `${esc(s.shape ?? "—")}, order ${esc(s.order ?? "—")} (${esc((s.families || []).join(", "))})`)}${kv("Algorithm", `${esc(s.algorithm_label ?? s.algorithm ?? "—")}, ${esc(s.smoothing ?? 0)} smoothing pass(es)`)}${plan.estimate ? kv("Estimated cells", esc(Math.round(plan.estimate.cells).toLocaleString("en-US"))) : ""}
    ${rows ? `<table class="sx-table" data-testid="sx-mesh-rules"><thead><tr><th>Rule</th><th>Size</th><th>Status</th><th></th></tr></thead><tbody>${rows}</tbody></table>` : ""}
    ${(plan.problems || []).length ? `<ul class="sx-issues">${plan.problems.map((p) => `<li class="warning">${esc(typeof p === "string" ? p : p.message)}</li>`).join("")}</ul>` : ""}
    <div class="row sx-meshacts">${goto("mesh:settings", "Edit mesh settings and rules")}</div>`;
}

/** Cell counts of equal width over the values (cells without a value are not counted). */
export function histogram(values, bins = 10) {
  const xs = (values || []).filter((v) => typeof v === "number" && Number.isFinite(v));
  if (!xs.length) return null;
  const lo = xs.reduce((a, b) => Math.min(a, b)), hi = xs.reduce((a, b) => Math.max(a, b));
  const flat = !(hi - lo > 1e-9 * Math.max(1, Math.abs(hi)));
  const counts = new Array(flat ? 1 : bins).fill(0);
  for (const v of xs) counts[flat ? 0 : Math.min(bins - 1, Math.floor(((v - lo) / (hi - lo)) * bins))] += 1;
  return { lo, hi, counts, total: xs.length };
}

const COLORS = [["", "none"], ...MEASURES.map(([k, label]) => [k, label])];

/** The per-cell quality of a mesh drawing as a canvas field (one color per cell), or null. */
export function qualityField(drawn, measure) {
  const q = drawn?.quality?.[measure], h = histogram(q);
  if (!h) return null;
  const [, label, , unit] = MEASURES.find(([k]) => k === measure);
  return { nodes: drawn.nodes, triangles: drawn.triangles, edges: drawn.outlines, values_at: "corner",
    values: drawn.triangle_element.map((e) => [q[e], q[e], q[e]]), min: h.lo, max: h.hi, label, unit };
}

/** Choice of a quality measure: its histogram here and its color on the cells of the drawing. */
function qualityHtml(drawn, measure) {
  if (!drawn?.quality) return "";
  const pick = `<label class="sx-continue">Color cells by <select data-sx-quality data-testid="sx-quality-color">${COLORS.map(([v, t]) => `<option value="${v}"${v === measure ? " selected" : ""}>${esc(t)}</option>`).join("")}</select></label>`;
  const shown = measure || "min_angle_deg", h = histogram(drawn.quality[shown]);
  if (!h) return pick;
  const [, label, , unit] = MEASURES.find(([k]) => k === shown);
  const most = Math.max(...h.counts), w = (h.hi - h.lo) / h.counts.length;
  const bars = h.counts.map((n, i) => `<li data-count="${n}"><span>${num(h.lo + i * w, 3)}${unit} to ${num(i === h.counts.length - 1 ? h.hi : h.lo + (i + 1) * w, 3)}${unit}</span><i style="width:${Math.round((60 * n) / most)}%"></i><b>${n.toLocaleString("en-US")}</b></li>`).join("");
  return `${pick}<div class="sx-caps">Cells by ${esc(label.toLowerCase())}</div><ul class="sx-histogram" data-testid="sx-histogram">${bars}</ul>`;
}

/** Measured facts of one mesh (``native_mesh.inspect`` without its arrays). */
export function meshStatsHtml(g, drawn = null, measure = "") {
  if (!g) return "";
  const q = g.quality || {};
  const worst = MEASURES.filter(([k]) => g.worst?.[k]).map(([k, label, q_, unit]) => `<tr><td>${label}</td><td>${num(q[q_], 4)}${unit}</td><td>${btn("worst", `Locate element ${esc(g.worst[k].element)}`, { cls: "link", id: `sx-worst-${k}`, attrs: `data-measure="${k}"` })}</td></tr>`).join("");
  const parts = (g.parts || []).map((p) => `<tr><td>${p.address ? goto(p.address, p.part) : esc(p.part)}</td><td>${esc(familyText(p.cells))}</td><td>${lengthText(p.target_m)}</td><td>${spread(p.sides)}</td></tr>`).join("");
  const edges = (g.controlled_boundaries || []).map((b) => `<tr><td>${esc(b.selection)}<small>${esc(RULE[b.rule] || b.rule)}</small></td><td>${b.requested_m == null ? "count" : lengthText(b.requested_m)}</td><td>${esc(b.segments)}</td><td>${spread(b.sides)}</td></tr>`).join("");
  return `<div data-testid="sx-mesh-stats">${kv("Cells", esc(familyText(g.families)))}${kv("Nodes", esc(g.nodes?.toLocaleString("en-US")))}${kv("Invalid cells", esc(g.invalid_cells ?? 0))}${kv("Side length min / median / max", spread(g.sides))}
    <div class="sx-caps">Shape of the cells</div><table class="sx-table" data-testid="sx-mesh-quality"><tbody>${worst}</tbody></table>
    <div class="sx-caps">Per part: target and side min / median / max</div><table class="sx-table" data-testid="sx-mesh-parts"><tbody>${parts}</tbody></table>
    ${edges ? `<div class="sx-caps">Controlled boundaries: requested, segments, realized</div><table class="sx-table" data-testid="sx-boundaries"><tbody>${edges}</tbody></table>` : ""}
    ${qualityHtml(drawn, measure)}
    <p class="sub">${esc(g.note || "Shape measures describe the cells. They do not establish solution accuracy.")}</p></div>`;
}

/**
 * Inspect: the saved inspection mesh and the draft preview mesh, clearly apart from a run's.
 * ``saved`` {busy, error, data, hold}; ``preview`` {busy, error, data}; ``quality`` the measure
 * that colors the cells; ``cleared`` the operation whose saved mesh the owner cleared.
 */
export function meshPanelHtml({ view, plan, saved, preview, quality = "", cleared = null }) {
  const rev = view.study.saved_revision;
  const cur = view.inspection?.current?.operation_id === cleared ? null : view.inspection?.current;
  const dirty = !!view.native?.dirty || !!view.preview;
  const why = saved.hold || (dirty ? "The draft has unsaved changes. Save or discard them to mesh the saved revision." : !rev ? "Nothing is saved yet." : "");
  const savedCard = `<div class="sx-card" data-testid="sx-mesh-card"><h3>${cur && !why ? esc(sourceLabel({ kind: "inspection", revision: cur.revision }, view)) : `Inspection mesh of saved ${revName(rev)}`}</h3>
    ${why ? `<p class="sub" data-testid="sx-mesh-why">${esc(why)}</p>`
    : `${saved.error ? `<p class="sx-note" role="alert" data-testid="sx-mesh-error">${esc(saved.error)}</p>` : ""}
    ${saved.busy || view.inspection?.busy ? '<p role="status" data-testid="sx-mesh-busy">Generating the mesh…</p>' : cur ? `${saved.data ? meshStatsHtml(saved.data.general, saved.data.drawn, quality) : '<p role="status">Loading the drawing…</p>'}<small class="sub" data-testid="sx-mesh-origin">Generated ${cur.initiator?.kind === "assistant" ? "at the assistant's request" : "by you"} in ${seconds(cur.elapsed_s)}. Kept in memory until you edit, save or close. A run builds its own mesh.</small><div class="row">${btn("clear-mesh", "Clear mesh", { id: "sx-clear-mesh" })}</div>`
      : `${view.inspection?.dropped ? `<p class="sub" data-testid="sx-mesh-dropped">The mesh of ${revName(view.inspection.dropped.revision)} was dropped: ${esc(view.inspection.dropped.reason)}.</p>` : ""}<p class="sub">Look at the cells before solving. Nothing is saved, and solving does not need it.</p>
      <div class="row">${btn("mesh", "Generate mesh", { cls: "p", id: "sx-generate-mesh" })}</div>`}`}
    ${activeJob(view) ? '<small class="sub">A job is running. Inspection does not affect it.</small>' : ""}</div>`;
  const draftCard = dirty || preview.data ? `<div class="sx-card" data-testid="sx-draft-mesh-card"><h3>Draft preview mesh</h3>
    <p class="sub">Of the unsaved draft, in memory only. A run never uses it.</p>
    ${preview.error ? `<p class="sx-note" role="alert">${esc(preview.error)}</p>` : ""}
    ${preview.busy ? '<p role="status">Generating the preview…</p>' : `<div class="row">${btn("draft-mesh", preview.data ? "Preview again" : "Preview mesh of draft", { id: "sx-draft-mesh" })}${preview.data ? btn("clear-preview", "Clear preview", { id: "sx-clear-preview" }) : ""}</div>`}
    ${preview.data ? meshStatsHtml(preview.data.general, preview.data.drawn, quality) : ""}</div>` : "";
  return `${dirty ? draftCard + savedCard : savedCard + draftCard}<div class="sx-card" data-testid="sx-mesh-plan"><h3>Mesh settings${dirty ? " of the draft" : ""}</h3>${meshPlanHtml(plan)}</div>
    <p class="sub">The mesh that a run used is shown in Evaluate, under Mesh.</p>`;
}

/* ------------------------------------------------------------------ Explorer side */

const STATE = { error: "has errors", warning: "has warnings", unresolved: "incomplete", suppressed: "suppressed" };

export function findNode(model, address) {
  const walk = (n) => (n.address === address || `group:${n.key}` === address ? n : (n.children || []).reduce((hit, c) => hit || walk(c), null));
  return (model?.tree?.groups || []).reduce((hit, g) => hit || walk(g), null);
}

/** The geometry kernel widens each box by 0.1 µm; an end that close to a whole micrometer shows it. */
export function extentText(lo, hi) {
  const tidy = (v) => { const near = Math.round(v * 1e6) / 1e6; return Math.abs(v - near) < 1.5e-7 ? near : v; };
  const [a, b] = [tidy(lo), tidy(hi)];
  return a === b ? `at ${lengthText(a)}` : `${lengthText(a)} to ${lengthText(b)}`;
}

function entityHtml(e, addresses) {
  const where = e.bbox_m ? kv("Extent x", extentText(e.bbox_m[0], e.bbox_m[2])) + kv("Extent y", extentText(e.bbox_m[1], e.bbox_m[3])) : "";
  const list = (xs) => (xs?.length ? esc(xs.map((x) => (typeof x === "string" ? x.replace(/^selection:/, "") : x.label || x.name)).join(", ")) : "none");
  return `<div data-testid="sx-entity"><h4>${esc(e.title)}</h4>${e.length_m != null ? kv("Length", lengthText(e.length_m)) : ""}${e.area_m2 != null ? kv("Area", `${num(e.area_m2 * 1e6)} mm²`) : ""}${e.exterior == null ? "" : kv("Position", e.exterior ? "outer boundary" : "interior or interface")}${where}${kv("Parts", list(e.parts))}${kv("Selections", list(e.selections))}${kv("Loads and contacts", list(e.loads))}
    ${addresses?.length ? `<div class="sx-goto">${addresses.map((a) => goto(a, a.replace(/^[a-z]+:/, "").replace(/^/, `${a.split(":")[0]} `))).join(" ")}</div>` : ""}</div>`;
}

/** The objects of the Explorer that act on one selection. */
export function usersOf(model, address) {
  const out = [], walk = (n) => { if (n.target?.address === address && n.address !== address) out.push(n); (n.children || []).forEach(walk); };
  (model?.tree?.groups || []).forEach(walk);
  return out;
}

/** Selection details below the Explorer. */
export function selectionHtml({ view, model, selected, entity }) {
  if (!view) return "";
  if (entity?.facts) {
    const links = (entity.addresses || []).map((a) => [a, findNode(model, a)]).map(([a, n]) => `<li>${icon(typeInfo(n?.type).icon)}${btn("goto", `${esc(n?.alias || n?.label || a.split(":")[1])}${n?.value ? ` · ${esc(n.value)}` : ""}`, { cls: "link", attrs: `data-address="${esc(a)}" title="${esc(typeInfo(n?.type).word)}"` })}</li>`).join("");
    return `${entityHtml(entity.facts, [])}${links ? `<ul class="sx-plain sx-here" data-testid="sx-here">${links}</ul>` : ""}`;
  }
  if (typeof selected === "string" && selected.startsWith("rev:")) {
    const r = view.revisions.find((x) => `rev:${x.revision}` === selected);
    if (!r) return "";
    const runs = (view.runs || []).filter((x) => x.revision === r.revision);
    return `<h4>${revName(r.revision)}</h4>${kv("Status", esc(revisionStatus(view, r)))}${kv("Saved", esc(whenText(r.time)))}${kv("Journal entry", esc(r.journal_seq))}${runs.map((x) => kv("Job", mono(x.run_id))).join("")}
      <div class="row sx-meshacts">${btn("restore", "Restore as new draft", { id: "sx-restore", attrs: `data-revision="${esc(r.revision)}"` })}${btn("history-open", "Decision history", { cls: "link", id: "sx-rev-history", attrs: `data-revision="${esc(r.revision)}"` })}</div><small class="sub">Nothing is saved until you review and approve the restored draft.</small>`;
  }
  if (Array.isArray(selected)) return `<h4>${selected.length} objects selected</h4><p class="sub">Common values are edited in Properties.</p>`;
  const group = typeof selected === "string" && selected.startsWith("loadgroup:") && (model?.load_groups || []).find((g) => g.name === selected.slice(10));
  if (group) {
    return `<h4>${icon("folder")}${esc(group.name)}</h4><p class="sx-sel-type">Load group: a name for existing loads. It holds no boundary and changes no physics.</p>${kv("Members", esc(group.loads.map((x) => `${x.label}${x.active ? "" : " (suppressed)"}`).join(", ") || "none"))}${kv("State", esc(groupState(group)))}${details(selected)}`;
  }
  const node = selected && findNode(model, selected);
  if (!node) return '<p class="sub">Select an item in the Explorer or in the drawing.</p>';
  const issues = (model.issues || []).filter((i) => i.address === selected);
  if (!node.address) return `<h4>${esc(node.label)}</h4>${kv("Contains", esc(node.summary || "nothing yet"))}`;
  const info = typeInfo(node.type), lost = node.target?.ok === false, on = node.target?.label;
  const users = node.address.startsWith("selection:") ? usersOf(model, node.address).map((n) => goto(n.address, `${n.alias || n.label}${n.value ? ` · ${n.value}` : ""}`)).join("<br>") : "";
  return `<h4>${icon(info.icon)}${esc(node.alias || node.label)}</h4>
    <p class="sx-sel-type">${esc(info.word)}${on ? ` on ${node.target.address && !lost ? goto(node.target.address, on) : `“${esc(on)}”`}` : ""}</p>
    ${lost ? `<p class="sx-note" data-testid="sx-missing-target"><b>Missing target.</b> ${esc(node.target.why || "The boundary is not found")}. ${node.stored ? `The entered ${esc(node.stored)} is kept, but not applied.` : "It is not applied."} ${goto(node.address, "Repair in Properties")}</p>`
    : node.value ? kv(node.address.startsWith("selection:") ? "Current matches" : "Value", esc(node.value)) : ""}
    ${users ? kv("Used by", users) : ""}${node.alias ? kv("Identifier", mono(node.label)) : ""}${STATE[node.state] && !lost ? kv("State", esc(STATE[node.state])) : ""}${lost ? "" : issues.map((i) => `<p class="sx-issue">${esc(plainIssue(i.message))}</p>`).join("")}${lost ? "" : details(node.address)}${historyLink(node.address, node.label)}`;
}
const historyLink = (address, label) => `<div class="sx-goto">${btn("history-open", "Decision history", { cls: "link", id: "sx-selection-history", attrs: `data-address="${esc(address)}" data-label="${esc(label)}"` })}</div>`;
const details = (address) => `<div class="sx-goto">${btn("goto", "All settings in Properties", { cls: "link", id: "sx-selection-details", attrs: `data-address="${esc(address)}"` })}</div>`;

/** Saved revisions, newest first, below the model tree. */
export function historyHtml({ view, selected, shut, variants = null }) {
  if (!view?.revisions?.length) return "";
  const items = [...view.revisions].reverse().map((r) => `<button type="button" class="sx-node${selected === `rev:${r.revision}` ? " sel" : ""}" data-sx-sel="rev:${esc(r.revision)}" data-testid="sx-node-rev-${esc(r.revision)}">${icon("hist")}<span class="sx-node-label">${revName(r.revision)}</span><small>${esc(revisionStatus(view, r))}</small></button>`).join("");
  return `<div class="sx-group"><button type="button" data-sx-group="history" aria-expanded="${!shut}" data-testid="sx-group-history">${icon(shut ? "right" : "down")} History</button>${shut ? "" : items}</div>${variants ? variantsHtml(view, variants) : ""}`;
}

/** Named alternatives: keep the saved revision or the draft under a name, open one again. */
export function variantsHtml(view, { list = [], name = "", error = null, busy = false, shut = false, readOnly = false }) {
  const head = `<button type="button" data-sx-group="variants" aria-expanded="${!shut}" data-testid="sx-group-variants">${icon(shut ? "right" : "down")} Variants${list.length ? ` (${list.length})` : ""}</button>`;
  if (shut) return `<div class="sx-group">${head}</div>`;
  const off = busy || readOnly;
  const rows = list.map((v, i) => `<li data-testid="sx-variant-${i}"><b>${esc(v.name)}</b><small>${v.source_revision ? `from ${revName(v.source_revision)}` : "from the draft"} · ${v.changes?.length ? esc(v.changes.join("; ")) : "same as the saved revision"}</small>${btn("variant-open", "Open in draft", { id: `sx-variant-open-${i}`, attrs: `data-name="${esc(v.name)}"${off ? " disabled" : ""}` })}</li>`).join("");
  return `<div class="sx-group">${head}<div class="sx-variants" data-testid="sx-variants">
    <input type="text" data-sx-variant-name data-testid="sx-variant-name" aria-label="Name of the new variant" placeholder="Variant name" maxlength="60" value="${esc(name)}">
    <div class="row">${btn("variant-saved", "Keep saved", { id: "sx-variant-saved", attrs: off || !view.study.saved_revision ? "disabled" : "" })}${btn("variant-draft", "Keep draft", { id: "sx-variant-draft", attrs: off ? "disabled" : "" })}</div>
    ${error ? `<p class="sx-note" role="alert" data-testid="sx-variant-error">${esc(error)}</p>` : ""}
    ${rows ? `<ul>${rows}</ul>` : '<p class="sub">No variant yet.</p>'}</div></div>`;
}

/* ------------------------------------------------------------------ banners and starts */

export function recoveryHtml(rec, busy) {
  if (!rec) return "";
  const steps = rec.steps?.length ?? 0;
  const off = busy ? "disabled" : "";
  return `<b>Unfinished work from an earlier session.</b> ${rec.readable === false ? "It cannot be read." : `Stored ${esc(whenText(rec.saved_at))}: ${steps} step(s) on ${revName(rec.base_revision)}.`}
    <span class="sx-banner-actions">${rec.readable === false ? "" : btn("recover-continue", "Continue this work", { cls: "p", id: "sx-recover-continue", attrs: off })}${btn("recover-discard", "Discard it", { id: "sx-recover-discard", attrs: off })}</span>`;
}

/** Define of a blank study: the four ways to start. */
export function startsHtml(disabled) {
  const off = disabled ? "disabled" : "";
  const start = (act, title, text) => `<button type="button" class="sx-start" data-sx-act="${act}" data-testid="sx-${act}" ${off}><b>${title}</b><small>${text}</small></button>`;
  return `<div class="sx-card" data-testid="sx-starts"><h3>Start this study</h3><p class="sub">The model is blank. Nothing is assumed.</p><p class="sub" data-testid="sx-rev0-note">${esc(REV0_NOTE)} Your first save makes Rev1.</p><div class="sx-starts">
    ${start("start-geometry", "Create geometry", "Rectangles, circles, polygons and more, by numbers or in the drawing.")}
    ${start("start-example", "Open an example", "A verification case, as a new study.")}
    ${start("start-import", "Import a file", "CAD into this study, or a .tfea or portable study as a new one.")}
    ${start("start-assistant", "Ask the assistant", "Describe the problem in words and review the proposal.")}</div></div>`;
}
