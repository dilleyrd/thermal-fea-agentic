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
  }[state] || String(state || "");
}

/** Whether the server's error means another tab now owns editing. */
export function isLeaseConflict(res) {
  return res?.status === 409 && res?.data?.error_code === "lease_superseded";
}
