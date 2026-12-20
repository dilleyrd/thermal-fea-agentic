// Object Inspector "Connections" (2C.1): renders the local trace_connections result for the
// selected object. The data comes from the same Python tool the assistant would call
// (POST /api/live/inspect); it is computed locally and nothing is sent to a provider.
import { esc } from "./viewport.js";

export const RELATION_LABELS = {
  assigned_material: "Material",
  assigned_to: "Assigned to part",
  contact: "Contact",
  side: "Contact side",
  shared_boundary: "Shared boundary",
  between: "Between parts",
  adjacent_part: "Adjacent part",
  covered_by_contact: "Covered by contact",
  covers: "Covers shared boundary",
  condition: "Condition",
  applied_to: "Applied to part",
  exterior_segment: "Exterior segment",
  owned_by: "Owned by part",
  targets_segment: "Targets segment",
  selection: "Selection",
  used_by: "Used by",
};

const STATE_LABELS = {
  perfect_continuity: "perfect continuity, no contact",
  explicit_contact: "explicit contact",
  mixed: "contact on part of it",
  uncovered: "no condition (solver default q = 0)",
  active_condition: "active condition",
  explicit_insulation: "explicit insulation",
  symmetry_axis: "symmetry axis",
  suppressed: "suppressed, not applied",
  active: "active",
};

/** Group connections by relation in server order (the server sorts deterministically). */
export function groupConnections(result) {
  const groups = [];
  const byRel = new Map();
  for (const c of result?.connections || []) {
    let g = byRel.get(c.relation);
    if (!g) {
      g = { relation: c.relation, label: RELATION_LABELS[c.relation] || c.relation, items: [] };
      byRel.set(c.relation, g);
      groups.push(g);
    }
    g.items.push(c);
  }
  return groups;
}

export function stateLabel(state) {
  return STATE_LABELS[state] || "";
}

/** 2C.2A: contact sides say whether they were declared or derived from the built geometry. */
export function provenanceLabel(c) {
  if (c.relation !== "side" && c.relation !== "contact") return "";
  const p = String(c.provenance || "");
  if (p.startsWith("declared")) return "declared sides";
  if (p.startsWith("built topology")) return "sides from built geometry (not declared)";
  return "";
}

const DISPOSITION_LABELS = {
  resolved: "connected in the final geometry",
  partially_resolved: "partly connected; rest unresolved",
  confirmed_separation: "still separate after fragmentation",
  indeterminate: "final state undetermined",
};

/**
 * 2C.2A: construction-stage (pre-fragment) coincidences involving one part, with the final
 * disposition. ``stages`` is ``snapshot.inspection.geometry_stages``.
 */
export function constructionStagesHtml(stages, partId, labelOf) {
  const rows = (stages?.candidates || []).filter((c) => (c.part_ids || []).includes(partId));
  if (!rows.length) return "";
  const items = rows
    .map((c) => {
      const others = c.part_ids.filter((p) => p !== partId).map(labelOf).join(", ") || "same part";
      const treat = (c.treatments || []).map((t) => STATE_LABELS[t] || t).join(", ");
      return `<li data-testid="construction-row"><b>${esc(others)}</b> · ${esc(DISPOSITION_LABELS[c.disposition] || c.disposition)}${treat ? ` (${esc(treat)})` : ""}${c.uncertainty ? `<br><span class="sub">${esc(c.uncertainty)} ${esc(c.next_check || "")}</span>` : ""}</li>`;
    })
    .join("");
  return `<div class="conn-group"><small>Construction-stage coincidences</small><ul class="conn-stages">${items}</ul><p class="conn-note">Edges that coincided before fragmentation are candidates, not findings; the final state is shown.</p></div>`;
}

/**
 * HTML for one Connections section. ``entry`` is ``{status, result, error}``;
 * ``locatable`` reports whether an object ID has an Explorer entry (for Locate).
 */
export function connectionsHtml(entry, locatable, extraHtml = "") {
  if (!entry) return "";
  if (entry.status === "loading") {
    return '<div class="insp-conn"><h4>Connections</h4><p class="sub">Tracing connections…</p></div>';
  }
  if (entry.status === "error") {
    return `<div class="insp-conn"><h4>Connections</h4><p class="sub">${esc(entry.error || "Connections are unavailable.")}</p></div>`;
  }
  const res = entry.result || {};
  if (res.outcome && res.outcome !== "ok") {
    return '<div class="insp-conn"><h4>Connections</h4><p class="sub">No typed relationships are recorded for this object.</p></div>';
  }
  const groups = groupConnections(res);
  const rows = groups
    .map(
      (g) => `<div class="conn-group"><small>${esc(g.label)}</small>${g.items
        .map((c) => {
          const st = [stateLabel(c.state), provenanceLabel(c)].filter(Boolean).join(" · ");
          const label = `${esc(c.to_label)}${st ? ` <span class="conn-state">· ${esc(st)}</span>` : ""}`;
          return locatable(c.to_id)
            ? `<button type="button" class="link conn-link" data-locate-id="${esc(c.to_id)}" title="Select and locate ${esc(c.to_label)}">${label}</button>`
            : `<span class="conn-text" title="${esc(c.to_id)}">${label}</span>`;
        })
        .join("")}</div>`,
    )
    .join("");
  const partial = res.complete === false ? '<p class="sub">Partial list (more than 100 connections).</p>' : "";
  return `<div class="insp-conn"><h4>Connections</h4>${rows || '<p class="sub">No connections.</p>'}${partial}${extraHtml}<p class="conn-note">Computed locally from the loaded model (read-only). Nothing was sent. Connections do not state a heat-flow direction.</p></div>`;
}

const num = (v, digits = 6) => (typeof v === "number" && Number.isFinite(v) ? String(Number(v.toPrecision(digits))) : null);
const AREA_BASIS = {
  geometry_axisymmetric_revolution: "full 360° revolution of the r–z boundary",
  geometry_planar_thickness: "length × planar out-of-plane depth",
};
const fnText = (f) => {
  if (!f) return "not stated";
  if (f.representation === "constant") return `${num(f.value)} ${f.unit || ""} (constant input)`;
  if (f.representation === "table") {
    const d = f.domain ? `, points ${num(f.domain.min)}–${num(f.domain.max)} ${f.domain.unit}; beyond: ${f.beyond_domain || "?"}` : "";
    return `tabulated vs ${f.variable} (${f.points} points${d})`;
  }
  if (f.representation === "expression") return `formula of ${(f.depends_on || []).join(", ") || "inputs"} (not evaluated)`;
  return f.representation || "unavailable";
};

/**
 * 2C.2A.2: engineering diagnostics of one object from the same local inspect_object
 * result the assistant would receive (properties only; nothing is sent). Pure.
 */
export function diagnosticsRows(obj) {
  const p = obj?.properties || {};
  const rows = [];
  const add = (k, v) => v != null && v !== "" && rows.push([k, v]);
  if (obj?.kind === "contact") {
    add("Conductance h", fnText(p.conductance));
    add("Contact length", num(p.length_m) && `${num(p.length_m)} m`);
    add("Contact area", num(p.area_m2) && `${num(p.area_m2)} m² (${AREA_BASIS[p.area_basis] || p.area_basis || "basis not recorded"})`);
    add("Resistance", num(p.resistance_K_W) && `${num(p.resistance_K_W)} K/W, derived 1/(h·A) from inputs; not a solved result`);
    add("Sides", p.sides_from && `from ${p.sides_from}`);
  } else if (obj?.kind === "part") {
    add("Section area", num(p.section_area_m2) && `${num(p.section_area_m2)} m² (section area, not a heat-flow area)`);
    add("Thickness", (p.thickness_m || []).length ? `${p.thickness_m.map((t) => num(t)).join(", ")} m` : p.thickness_basis);
  } else if (obj?.kind === "material") {
    add("k", fnText(p.k));
    const rc = p.input_range_check;
    if (rc) {
      add("Input temperatures vs table", rc.result === "unavailable" ? `unavailable: ${rc.reason}` : `${rc.result.replaceAll("_", " ")} (inputs ${num(rc.input_temperature_range_K[0])}–${num(rc.input_temperature_range_K[1])} K; not the solved range)`);
    }
    add("Assigned parts", p.user_count);
  } else if (obj?.kind === "condition") {
    add("State", p.state);
    add("Affected parts", p.affected_part_count);
    add("Covered exterior segments", p.covered_exterior_segment_count);
    add("Note", p.coverage_note);
  } else if (obj?.kind === "exterior_segment") {
    add("Length", num(p.length_m) && `${num(p.length_m)} m`);
    add("Area", num(p.area_m2) && `${num(p.area_m2)} m² (${AREA_BASIS[p.area_basis] || p.area_basis || "basis not recorded"})`);
    add("Coverage", p.coverage);
  }
  return rows;
}

/** HTML for the diagnostics block (``entry`` = {status, result}). */
export function diagnosticsHtml(entry) {
  if (!entry || entry.status !== "ok" || entry.result?.outcome !== "ok") return "";
  const rows = diagnosticsRows(entry.result.object);
  if (!rows.length) return "";
  return `<div class="insp-conn" data-testid="obj-diagnostics"><h4>Engineering details</h4>${rows
    .map(([k, v]) => `<div class="kv"><span>${esc(k)}</span><b>${esc(String(v))}</b></div>`)
    .join("")}<p class="conn-note">Same facts as the inspect_object tool, computed locally from the loaded model. Inputs and geometry only; no solution is loaded.</p></div>`;
}

export function connectionsKey(handle, id) {
  return `${handle || ""}|${id || ""}`;
}
