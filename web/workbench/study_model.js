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
  if (uncertain) out.push("The outcome of the last save is unknown; use Check save status first.");
  if (op) out.push(`Waiting for the server (${op}).`);
  if (view.study?.needs_reconcile) out.push("Reconcile the study with the saved file first.");
  if (!pv) out.push("Preview the draft to build a review.");
  if (dirty || stale) out.push("The draft changed after this review; a fresh review is being built.");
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
export function fitTransform(bbox, width, height, margin = 70) {
  const [x0, y0, x1, y1] = bbox;
  const w = Math.max(x1 - x0, 1e-9);
  const h = Math.max(y1 - y0, 1e-9);
  const s = Math.min((width - 2 * margin) / w, (height - 2 * margin) / h);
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
