/**
 * Pure helpers for the 3A study editor (no DOM). Unit-tested with Node.
 *
 * The browser never converts units or decides validity: it sends the entered values and
 * units, and the server (thermalfea.study.plate_definition) validates and converts them.
 * These helpers only shape the form, label origins, group issues and guard late replies.
 */

export const EDGES = ["left", "right", "bottom", "top"];
export const EDGE_LABEL = { left: "Left", right: "Right", bottom: "Bottom", top: "Top" };
export const UNITS = {
  length: ["mm", "m", "in"],
  temperature: ["K", "degC", "degF"],
  conductivity: ["W/(m K)", "W/(mm K)", "BTU/(h ft degF)"],
};
export const UNIT_TEXT = { degC: "°C", degF: "°F", "W/(m K)": "W/(m·K)", "W/(mm K)": "W/(mm·K)",
  "BTU/(h ft degF)": "BTU/(h·ft·°F)" };

/** An empty definition with the default display units (nothing is assumed). */
export function blankDefinition() {
  return {
    schema: "thermalfea-plate-definition/1",
    width: { value: null, unit: "mm" }, height: { value: null, unit: "mm" },
    depth: { value: null, unit: "mm" },
    material: { name: "", k: { value: null, unit: "W/(m K)" } },
    edges: EDGES.map((edge) => ({ edge, kind: "" })),
    mesh_size: { value: null, unit: "mm" },
  };
}

/** Parse a text field to a number; blank stays null; anything else becomes the raw text. */
export function parseNumber(text) {
  const t = String(text ?? "").trim();
  if (t === "") return null;
  const v = Number(t);
  return Number.isFinite(v) ? v : t;
}

/**
 * The definition sent to the server from the form state. Missing values are omitted so the
 * server reports them as missing (never filled in by the browser).
 */
export function definitionForServer(form) {
  const qty = (q) => (q && q.value !== null && q.value !== "" ? { value: q.value, unit: q.unit } : undefined);
  const out = { schema: "thermalfea-plate-definition/1" };
  for (const key of ["width", "height", "depth", "mesh_size"]) {
    const q = qty(form[key]);
    if (q) out[key] = q;
  }
  const mat = {};
  if (form.material?.name) mat.name = form.material.name;
  const k = qty(form.material?.k);
  if (k) mat.k = k;
  if (Object.keys(mat).length) out.material = mat;
  out.edges = (form.edges || [])
    .filter((e) => e.kind)
    .map((e) => {
      const item = { edge: e.edge, kind: e.kind };
      if (e.kind === "fixed_temperature") {
        const t = qty(e.temperature);
        if (t) item.temperature = t;
      }
      return item;
    });
  return out;
}

/** A form state from a definition (server copy); missing pieces become blank inputs. */
export function formFromDefinition(def) {
  const base = blankDefinition();
  if (!def) return base;
  const q = (x, unit) => (x && typeof x === "object" ? { value: x.value ?? null, unit: x.unit || unit } : { value: null, unit });
  const byEdge = Object.fromEntries((def.edges || []).map((e) => [e.edge, e]));
  return {
    ...base,
    width: q(def.width, "mm"), height: q(def.height, "mm"), depth: q(def.depth, "mm"),
    mesh_size: q(def.mesh_size, "mm"),
    material: { name: def.material?.name || "", k: q(def.material?.k, "W/(m K)") },
    edges: EDGES.map((edge) => {
      const e = byEdge[edge];
      if (!e) return { edge, kind: "" };
      return e.kind === "fixed_temperature"
        ? { edge, kind: e.kind, temperature: q(e.temperature, "K") }
        : { edge, kind: e.kind };
    }),
  };
}

/** Issues grouped by form field key (``edges[2].edge`` and ``edges.left.kind`` → edges.*). */
export function issuesByField(issues) {
  const out = {};
  for (const i of issues || []) {
    let f = i.field || "general";
    const m = /^edges\.(left|right|bottom|top)/.exec(f);
    if (m) f = `edges.${m[1]}`;
    else if (/^edges\[\d+\]/.test(f) || f === "edges") f = "edges";
    (out[f] ||= []).push(i);
  }
  return out;
}

/** Plain-language label of who supplied a value (server-computed origin record). */
export function originLabel(o) {
  if (!o) return "";
  switch (o.source) {
    case "assistant": return "assistant proposal";
    case "owner_correction": return "owner correction";
    case "owner": return "entered by owner";
    case "saved": return `saved r${o.revision}`;
    case "missing": return "missing";
    default: return String(o.source || "");
  }
}

export function formatQty(q) {
  if (!q || q.value === null || q.value === undefined || q.value === "") return "—";
  return `${q.value} ${UNIT_TEXT[q.unit] || q.unit}`;
}

/** Plain-language edge condition, e.g. "400 K" or "Insulated". */
export function edgeConditionText(e) {
  if (!e || !e.kind) return "not set";
  if (e.kind === "adiabatic") return "Insulated";
  return e.temperature ? formatQty(e.temperature) : "fixed temperature (no value)";
}

/**
 * Generation guard for asynchronous replies: a reply is applied only if it belongs to the
 * latest request of that kind for the same study and lease (late responses are ignored).
 */
export function createReplyGuard() {
  let gen = 0;
  return {
    next(context) {
      gen += 1;
      return { gen, context };
    },
    current(ticket, context) {
      return ticket.gen === gen && ticket.context === context;
    },
    /** Whether this is the latest request, whatever happened to its context meanwhile. */
    newest(ticket) { return ticket.gen === gen; },
  };
}

/**
 * 3A.1 R1: draft generation tracker. Every edit or editing-context change (discard, adopt,
 * save, close, reopen, takeover) advances the generation immediately, so a reply that was
 * requested for an older draft is ignored even if no newer request has been sent yet
 * (inside the debounce interval). ``seq`` is sent as ``draft_seq`` so the server also
 * refuses an older request that arrives after a newer one.
 *
 * 3A.1 correction (C1/C3): EVERY request whose reply changes the shown study, draft or
 * review takes a ticket (preview, adoption, Discard, Apply, reopen, create, close), so one
 * sequence orders them all: ``accept`` (same draft generation and context, newest ticket)
 * for draft operations, ``latest`` (newest ticket, any context) for study switches.
 */
export function createDraftTracker() {
  let gen = 0;
  let seq = 0;
  return {
    get gen() { return gen; },
    get seq() { return seq; },
    edit() { gen += 1; return gen; },
    ticket(context) { seq += 1; return { gen, seq, context }; },
    accept(ticket, context) { return ticket.gen === gen && ticket.seq === seq && ticket.context === context; },
    latest(ticket) { return ticket.seq === seq; },
    /** Continue above the server's sequence after this tab resumes its own lease (3A.2). */
    floor(n) { if (Number.isInteger(n) && n > seq) seq = n; },
  };
}

/**
 * 3A.1 correction (C3): the outcome of an Apply whose response was lost is unknown. The
 * draft stays locked until a status check (the SAME operation, identifier and payload) settles
 * it; it is never silently replaced by a newer edit, approved again or rebased.
 */
export function createApplyTracker(randomId) {
  let pending = null;
  return {
    get pending() { return pending; },
    get uncertain() { return !!pending?.lost; },
    /** A new Apply of the reviewed proposal (refused while an earlier outcome is unknown). */
    begin({ proposalId, definition, body, gen, seq }) {
      if (pending?.lost) return null;
      pending = { opId: `op-${randomId()}`, proposalId, definition, gen, seq, lost: false };
      pending.body = { ...body, proposal_id: proposalId, definition, operation_id: pending.opId, draft_seq: seq };
      return pending;
    },
    /** The exact original request, for "Check save status" (never a new Apply). */
    retryBody() { return pending?.lost ? pending.body : null; },
    lost() { if (pending) pending.lost = true; },
    settle() { const p = pending; pending = null; return p; },
    /** 3A.2: an unresolved save stays recoverable when this tab reloads its own study. */
    restore(p) { if (p?.opId && p.body) pending = { ...p, lost: true }; },
  };
}

/**
 * Why Apply is unavailable (empty list: the shown review may be applied). The review must
 * be current, valid and exactly the displayed draft, with nothing pending.
 */
export function applyBlockers({ view, dirty, stale, busy, applying, uncertain = false, op = null }) {
  const out = [];
  const pv = view?.preview;
  if (!view) return ["No study is open."];
  if (uncertain) out.push("The outcome of the last save is unknown. Check save status first.");
  if (op) out.push(`Waiting for the server (${op}).`);
  if (view.study?.needs_reconcile) out.push("Reconcile the study with the saved file first.");
  if (!pv) out.push("Prepare a plate in Define first.");
  if (dirty || stale) out.push("The draft changed after this review; a fresh one is being built.");
  if (busy) out.push("A review is being built.");
  if (applying) out.push("A save is in progress.");
  if (pv && pv.blocking) out.push(pv.unchanged ? "The draft matches the saved revision." : "Fix the highlighted problems first.");
  return out;
}

/**
 * 3A.1 R5: edge styles from the server's validated Kelvin values (never raw entries), so
 * 100 °C is hotter than 300 K. Equal temperatures share one neutral style; insulation is
 * distinct; an unresolved value is shown as unresolved.
 */
export function edgeTemperatureStyles(edges) {
  const kelvin = (e) => (typeof e.temperature_K === "number" && Number.isFinite(e.temperature_K) ? e.temperature_K : null);
  const ts = (edges || []).filter((e) => e.kind === "fixed_temperature").map(kelvin).filter((t) => t !== null);
  const tmax = Math.max(...ts);
  const tmin = Math.min(...ts);
  const out = {};
  for (const e of edges || []) {
    const t = kelvin(e);
    if (e.kind === "adiabatic") out[e.edge] = "ins";
    else if (e.kind !== "fixed_temperature" || t === null) out[e.edge] = "unresolved";
    else if (tmax === tmin) out[e.edge] = "equal";
    else if (t === tmax) out[e.edge] = "hot";
    else if (t === tmin) out[e.edge] = "cold";
    else out[e.edge] = "fix";
  }
  return out;
}

/** Shorten a label for the viewport; the full text stays available in a tooltip. */
export function truncate(text, max) {
  const s = String(text ?? "");
  return s.length <= max ? s : `${s.slice(0, Math.max(1, max - 1))}…`;
}

/** Compact edge condition for the viewport ("400 K", "100 °C", "Insulated", "T missing"). */
export function shortCondition(e) {
  if (!e || !e.kind) return "not set";
  if (e.kind === "adiabatic") return "Insulated";
  return e.temperature && e.temperature.value !== null && e.temperature.value !== "" ? formatQty(e.temperature) : "T missing";
}

/** Viewport transform: metres → SVG pixels (y up), fitted with margins, true scale. */
export function fitTransform(bbox, width, height, margin = 70, marginY = margin) {
  const [x0, y0, x1, y1] = bbox;
  const w = Math.max(x1 - x0, 1e-9);
  const h = Math.max(y1 - y0, 1e-9);
  const s = Math.min((width - 2 * margin) / w, (height - 2 * marginY) / h);
  const ox = (width - s * w) / 2 - s * x0;
  const oy = (height + s * h) / 2 + s * y0;
  return { s, px: (x) => ox + s * x, py: (y) => oy - s * y };
}

/** Bounding box [x0, y0, x1, y1] of the resolved edge polylines (metres). */
export function edgesBBox(edges) {
  const pts = (edges || []).flatMap((e) => (e.points_m || []).flat());
  if (!pts.length) return null;
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/** State summary line for the header, from the server's study view. */
export function modelStateLabel(state) {
  return {
    blank: "Blank study",
    saved_draft: "Saved draft (not confirmed)",
    analyst_confirmed: "Analyst-confirmed, unsolved",
    solved: "Solved revision",
    evidence_invalid: "Result evidence failed · not solved",
  }[state] || String(state || "");
}

const BINDING_TEXT = {
  current: "current revision", historical: "historical", conflict: "identity conflict",
  unbound: "unbound (no revision recorded)", variant: "variant (not the baseline)",
};
const EVIDENCE_TEXT = {
  verified: "verified results", invalid: "results failed verification",
  unavailable: "results unavailable", pending: "verification pending",
  not_applicable: "",
};

/**
 * 3A.1 C4: one run's history label. Binding, lifecycle and evidence stay distinct; only a
 * current run with verified results is "solves this revision". ``tone`` picks the style.
 */
export function runStatusLabel(run) {
  const binding = BINDING_TEXT[run?.binding] || String(run?.binding || "unknown");
  const life = String(run?.lifecycle || run?.state || "unknown");
  const ev = EVIDENCE_TEXT[run?.evidence] ?? String(run?.evidence || "");
  const solves = run?.binding === "current" && run?.evidence === "verified" && life === "complete";
  const bad = ["conflict", "unbound"].includes(run?.binding) || ["invalid", "unavailable"].includes(run?.evidence);
  return {
    text: [binding, life, ev].filter(Boolean).join(" · ") + (solves ? " · solves this revision" : ""),
    tone: bad ? "bad" : solves ? "saved" : "hist",
    problems: run?.evidence_problems || [],
  };
}

/** Runs not listed under a saved baseline revision (unbound, conflicting or variant). */
export function unlistedRuns(runs, revisions) {
  const revs = new Set((revisions || []).map((r) => r.revision));
  return (runs || []).filter((x) => x.binding === "unbound" || x.binding === "conflict"
    || x.binding === "variant" || !revs.has(x.revision));
}

/** Whether the server's error means another tab now owns editing. */
export function isLeaseConflict(res) {
  return res?.status === 409 && res?.data?.error_code === "lease_superseded";
}

// ---------------------------------------------------------------- 3A.2: five-stage Workbench
export const STAGES = [["define", "Define"], ["inspect", "Inspect"], ["review", "Review"], ["solve", "Solve"], ["evaluate", "Evaluate"]];

/** Runs whose stored measurements may be read (bound to a revision and verified). */
export const eligibleRuns = (view) => (view?.runs || []).filter((r) => r.solution_available);

/** Whether leaving would give up owner work, including a draft that is not complete yet. */
export function hasUnsaved({ view, dirty, busy }) {
  return !!view && (!!dirty || !!busy || !!view.preview || (view.draft?.source !== "saved" && view.draft?.definition != null));
}

/** The parts of a study view that say which runs and revisions are solved (one reading). */
const factsOf = (v) => ({ reading: v.reading, runs: v.runs, revisions: v.revisions, external_solve: v.external_solve, jobs: v.jobs, model_state: v.study.model_state });

/**
 * R1: put one accepted stored-results reading into the open study. Only solution facts
 * change; the draft, review, sequence, scope, lease and selection are kept. ``problem``:
 * ``older`` (a newer reading is already shown) or ``revision`` (another saved revision).
 */
export function withSolutionFacts(view, facts) {
  if (!facts || facts.saved_revision !== view.study.saved_revision) return { view, problem: "revision" };
  if (facts.reading < (view.reading || 0)) return { view, problem: "older" };
  const { reading, runs, revisions, external_solve, model_state } = facts;
  const jobs = facts.jobs || view.jobs;
  return { view: { ...view, reading, runs, revisions, external_solve, jobs, unconfirmed: false, study: { ...view.study, model_state } }, problem: null };
}

/** A view reply that carries an older reading of the same study and revision keeps the newer one. */
export function keepNewerReading(prev, next) {
  if (!prev || prev.study?.handle !== next.study?.handle || prev.study?.saved_revision !== next.study?.saved_revision || !(prev.reading > next.reading)) return next;
  const { model_state, ...rest } = factsOf(prev);
  return { ...next, ...rest, unconfirmed: prev.unconfirmed, study: { ...next.study, model_state } };
}

const complete = (r) => (r.lifecycle || r.state) === "complete";
/** The current revision has a recorded result whose status could not be read just now. */
export const unconfirmedCurrent = (view) => !!view?.unconfirmed && (view.runs || []).some((r) => r.binding === "current" && complete(r));
/** Runs as shown: after a failed read, recorded results await verification again. */
export const shownRuns = (view) => (view?.runs || []).map((r) => (view.unconfirmed && complete(r) && r.evidence === "verified" ? { ...r, evidence: "pending" } : r));

/** The queued or running job of this study, from the recorded state (3B). */
export const activeJob = (view) => (view?.jobs?.active ? view.jobs.job : null);

const PHASE = {
  queued: ["Waiting to start", "work"], active: ["Running", "work"], cancelling: ["Stopping", "work"],
  verifying: ["Calculation finished, verifying the stored results", "work"], verified: ["Solved, results verified", "ok"],
  unusable: ["Finished, but its stored results failed verification", "bad"], failed: ["Failed", "bad"], cancelled: ["Cancelled", "none"],
  timeout: ["Stopped at the time limit", "bad"], interrupted: ["Interrupted", "bad"],
};
const STEP = { load: "reading the saved plate", build: "building the plate", mesh: "meshing", solve: "solving" };
/** Words for a recorded job phase. No percentage is ever invented. */
export function jobText(job) {
  const [text, tone] = PHASE[job?.phase] || [String(job?.phase || "Unknown"), "none"];
  const step = job?.phase === "active" && job.stage ? STEP[job.stage] || String(job.stage) : "";
  return { text: step ? `${text}: ${step}` : text, tone };
}
export const seconds = (s) => (typeof s === "number" && Number.isFinite(s) ? (s < 1 ? `${s.toFixed(2)} s` : s < 10 ? `${s.toFixed(1)} s` : `${Math.round(s)} s`) : "—");

/** "Inspection mesh · r1 · unsolved" or "Run mesh · r1 · historical · 1a2b3c4d". */
export function sourceLabel(src, view, what) {
  if (!src) return "";
  if (src.kind === "inspection") {
    const open = view?.study?.saved_revision === src.revision && !["solved", "evidence_invalid"].includes(view.study.model_state) && !unconfirmedCurrent(view);
    return `Inspection mesh · r${src.revision}${open ? " · unsolved" : ""}`;
  }
  return `${what || "Run mesh"} · r${src.revision} · ${src.current ? "current" : "historical"} · ${shortRun(src.run_id)}`;
}
export const shortRun = (id) => String(id || "").replace(/^run-/, "").slice(0, 8);

/** One revision's line in the Explorer: revision binding kept separate from its results. */
export function revisionStatus(view, r) {
  const runs = (view.runs || []).filter((x) => x.revision === r.revision);
  const live = activeJob(view);
  const sol = live && live.revision === r.revision ? "job running" : view.unconfirmed && runs.some(complete) ? "not confirmed" : runs.some((x) => x.solution_available) ? "verified results"
    : runs.length ? "unusable results" : "unsolved";
  return `${r.revision === view.study.saved_revision ? "current" : "historical"} · ${sol}`;
}

/** Draft status, independent of the saved revision and of any solution. */
export function draftStatus({ view, dirty, busy, uncertain }) {
  if (!view) return { text: "", tone: "none" };
  if (uncertain) return { text: "Save outcome unknown", tone: "warn" };
  if (dirty || busy) return { text: "Unsaved edits", tone: "warn" };
  if (view.preview) return view.preview.blocking && !view.preview.unchanged
    ? { text: "Unsaved · needs attention", tone: "warn" } : { text: "Unsaved · ready for review", tone: "prop" };
  if (hasUnsaved({ view })) return { text: "Unsaved draft", tone: "warn" };
  return { text: "No unsaved changes", tone: "none" };
}

/** Solution status of the CURRENT saved revision only. */
export function solutionStatus(view) {
  const s = view?.study?.model_state;
  if (!view || s === "blank") return { text: "No solution", tone: "none" };
  const job = activeJob(view);
  if (job && job.revision === view.study.saved_revision) return { text: `r${job.revision} ${job.phase === "queued" ? "queued" : job.phase === "verifying" ? "verifying" : job.phase === "cancelling" ? "stopping" : "running"}`, tone: "prop" };
  if (unconfirmedCurrent(view)) return { text: `r${view.study.saved_revision} status not confirmed`, tone: "warn" };
  if (s === "solved") return { text: `r${view.study.saved_revision} solved`, tone: "ok" };
  if (s === "evidence_invalid") return { text: `r${view.study.saved_revision} results failed verification`, tone: "bad" };
  return { text: `r${view.study.saved_revision} unsolved`, tone: "warn" };
}

/** Readiness and a short next action or blocking reason for each stage (never an authority). */
export function stageInfo({ view, dirty, busy, uncertain, handoff }) {
  const rev = view?.study?.saved_revision ?? 0;
  const pv = view?.preview;
  const n = eligibleRuns(view).length;
  if (!view) {
    return { define: { note: "Open a study" }, inspect: { note: "Open a study" }, review: { note: "Open a study" },
      solve: handoff ? { note: `r${handoff.external_solve?.revision}: run the command`, attention: true } : { note: "Open a study" }, evaluate: { note: "Open a study" } };
  }
  const st = view.study.model_state;
  return {
    define: { note: dirty || pv ? "Draft in progress" : rev ? `r${rev} saved` : "Enter the plate", ready: true },
    inspect: pv ? { note: "Unsaved plate", ready: true } : rev ? { note: `Saved r${rev}`, ready: true } : { note: "Nothing built yet" },
    review: uncertain ? { note: "Check save status", attention: true, ready: true }
      : dirty || busy ? { note: "Updating", ready: true }
        : pv ? { note: pv.blocking ? "Needs attention" : "Your decision", attention: true, ready: true } : { note: "Nothing to review" },
    solve: !rev ? { note: "Save a revision first" } : activeJob(view) ? { note: solutionStatus(view).text, attention: true, ready: true } : unconfirmedCurrent(view) ? { note: "Status not confirmed", attention: true, ready: true } : st === "solved" ? { note: `r${rev} solved`, ready: true }
      : st === "evidence_invalid" ? { note: "Results failed", attention: true, ready: true } : { note: `r${rev} unsolved`, attention: true, ready: true },
    evaluate: view.unconfirmed ? { note: "Read again", attention: true, ready: true } : n ? { note: n === 1 ? "1 verified run" : `${n} verified runs`, ready: true } : { note: "No verified run" },
  };
}

/** §4: only a clean blank r0 study may receive an automatic preview. */
export function cleanBlank({ view, dirty, busy }) {
  return !!view && view.study?.saved_revision === 0 && !view.preview && !dirty && !busy && view.draft?.definition == null;
}

/**
 * Whether a completed reply's proposal is previewed automatically. ``ticket`` was reserved at
 * send (null when the study was not a clean blank r0 then); ``fresh`` says no owner action,
 * study change or lease change happened since. The server rechecks all of this.
 */
export function autoPreviewDecision({ ticket, fresh, status, proposals }) {
  const n = (proposals || []).length;
  if (!n) return { auto: false, reason: null };
  if (n > 1) return { auto: false, reason: "The reply contains more than one proposal. Choose one to preview." };
  if (status !== "answer_ready") return { auto: false, reason: "The assistant asked a question, so nothing was previewed." };
  if (!ticket) return { auto: false, reason: "This study already has your work or a saved revision, so nothing was replaced." };
  if (!fresh) return { auto: false, reason: "You changed the draft after sending the request. Your draft was kept." };
  return { auto: true, reason: null };
}

const DEF_FIELDS = [["width", "Width"], ["height", "Height"], ["depth", "Depth"], ["material.name", "Material"],
  ["material.k", "Conductivity"], ["edges.left", "Left edge"], ["edges.right", "Right edge"],
  ["edges.bottom", "Bottom edge"], ["edges.top", "Top edge"], ["mesh_size", "Mesh target"]];

/** Text of one definition field as entered, with its unit. */
export function fieldText(def, key) {
  if (key === "material.name") return def?.material?.name || "—";
  if (key === "material.k") return formatQty(def?.material?.k);
  if (key.startsWith("edges.")) return edgeConditionText((def?.edges || []).find((e) => e.edge === key.slice(6)));
  return formatQty(def?.[key]);
}

/** Entered values that differ between the owner's draft and a proposal (display only). */
export function proposalDifferences(draft, proposal) {
  return DEF_FIELDS.map(([key, label]) => ({ key, label, draft: fieldText(draft, key), proposal: fieldText(proposal, key) }))
    .filter((r) => r.draft !== r.proposal);
}

/** The four summary lines of a plate, from the validated candidate's entered values. */
export function plateSummary(def) {
  if (!def) return [];
  const w = def.width, h = def.height;
  const size = w?.unit === h?.unit ? `${w?.value} × ${h?.value} ${UNIT_TEXT[w?.unit] || w?.unit}` : `${formatQty(w)} × ${formatQty(h)}`;
  const edges = EDGES.map((e) => [EDGE_LABEL[e], edgeConditionText((def.edges || []).find((x) => x.edge === e))]);
  const ins = edges.filter(([, t]) => t === "Insulated").map(([l]) => l);
  const insText = ins.length === 4 ? "All edges insulated" : ins.length ? `${ins.map((l, i) => (i ? l.toLowerCase() : l)).join(" and ")} insulated` : "";
  return [`${size} · Depth ${formatQty(def.depth)}`, `${def.material?.name || "—"} · k = ${formatQty(def.material?.k)}`,
    [...edges.filter(([, t]) => t !== "Insulated").map(([l, t]) => `${l} ${t}`), insText].filter(Boolean).join(" · "),
    `Linear triangles · Target ${formatQty(def.mesh_size)}`];
}

/** One study's access and contextual action in the Studies list. */
export function studyAccess(s) {
  return {
    current_tab: { text: "Open in this tab", action: "Return to study", act: "return" },
    available: { text: "Available", action: "Open", act: "open" },
    other_tab: { text: "Being edited in another tab", action: "Transfer editing…", act: "transfer" },
    other_process: { text: "In use by another ThermalFEA process", action: "Refresh", act: "refresh" },
  }[s?.access] || { text: "Unknown", action: "Refresh", act: "refresh" };
}

/** Metadata-only solution text: a recorded run is never called solved from the list. */
export function listSolutionText(s) {
  return { blank: "Blank", unsolved: "Unsolved", check_on_open: "Check on open", running: "Job running" }[s?.solution] || "Unknown";
}

/** Display one stored value; rounding happens here only, never before a difference. */
export function formatMeasure(value, row, { signed = false } = {}) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  let v = value, unit = row?.unit || "", text;
  if (unit === "m") { v *= 1000; unit = "mm"; }
  if (row?.group === "check") text = v === 0 ? "0" : v.toExponential(2);
  else if (row?.group === "measured") text = (Math.abs(v) < 5e-4 ? 0 : v).toFixed(3);
  else text = String(+v.toPrecision(7));
  text = text.replaceAll("-", "−");
  const plus = (signed || (row?.unit === "W" && row?.group === "measured")) && !text.startsWith("−") && Number(text) !== 0;
  return `${plus ? "+" : ""}${text}${unit ? ` ${unit}` : ""}`;
}

/** The ordered Compare pair as one comparable value. */
export const pairKey = (p) => `${p?.baseline || ""}|${p?.comparison || ""}`;

/**
 * B1: how one or two shared runs relate to the Compare pair. `order` is baseline first and is
 * exactly what the permission carries; `relation` is "compare" (same runs and order as the
 * table), "unset" (nothing chosen in Compare yet) or "separate" (a selection of its own).
 */
export function sharedSelection(ids, picks, runs) {
  const at = (id) => (runs || []).findIndex((r) => r.run_id === id), rev = (id) => (runs || [])[at(id)]?.revision ?? 0;
  const pair = [picks?.baseline, picks?.comparison].filter(Boolean);
  const inPair = pair.length === ids.length && pair.every((id) => ids.includes(id));
  return { order: inPair ? pair : [...ids].sort((a, b) => rev(a) - rev(b) || at(a) - at(b)), relation: inPair ? "compare" : pair.length ? "separate" : "unset" };
}
