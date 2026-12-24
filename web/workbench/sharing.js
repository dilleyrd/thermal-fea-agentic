// 2C.1 sharing review for imported models and studies (pure HTML builders; no state).
// The server decides what is eligible and enforces the grant; this only presents it.
import { isDemoEligible } from "./assistant_demo.js";
import { esc } from "./viewport.js";
import { revName } from "./rev.js";

/** True for an imported .tfea/.tfstudy snapshot that carries an inspection index. */
export function isImportSource(snapshot) {
  const kind = snapshot?.meta?.source?.kind;
  return Boolean(snapshot?.inspection) && (kind === "tfea" || kind === "tfstudy");
}

/** Sources that can hold a live conversation: built-in walls, or imports after review. */
export function isLiveSource(snapshot) {
  return isDemoEligible(snapshot) || isImportSource(snapshot);
}

/** Compact source and sharing state, visible even when the Agent Inspector is closed. */
export function sharingState(liveStatus, liveSession) {
  const sh = liveStatus?.sharing || null;
  const mine = sh && liveSession?.conversationId && sh.conversation_id === liveSession.conversationId;
  if (!mine) return { state: "local", label: "Local only", detail: "Nothing is sent." };
  if (sh.revoked) return { state: "revoked", label: "Sharing revoked", detail: "Nothing more is sent." };
  const active = liveStatus?.active_profile?.settings?.model || null;
  if (active && active !== sh.model) {
    return { state: "renew", label: "Review needed", detail: `Approved for ${sh.model}; active model is ${active}.` };
  }
  return { state: "shared", label: `Sharing with ${sh.model}`, detail: `OpenRouter · scope ${sh.scope_id} v${sh.scope_version}` };
}

export function sharingPillHtml(st) {
  const cls = st.state === "shared" ? "pill-live" : st.state === "local" ? "pill-local" : "pill-warn";
  return `<span class="pill ${cls}" title="${esc(st.detail)}">${esc(st.label)}</span>`;
}

function exampleRecord(rec) {
  const props = rec?.properties || {};
  const rows = Object.entries(props)
    .slice(0, 8)
    .map(([k, v]) => {
      const val =
        v && typeof v === "object"
          ? v.representation === "constant"
            ? `${v.value} ${v.unit || ""}`
            : v.representation
              ? `${v.representation} (no constant value)`
              : JSON.stringify(v).slice(0, 80)
          : String(v);
      return `<div class="kv"><span>${esc(k)}</span><b>${esc(val)}</b></div>`;
    })
    .join("");
  return `<div class="share-example"><small>Example: ${esc(rec?.label || "")}</small>${rows}</div>`;
}

/** Body of the review dialog for one preview from POST /api/live/share/preview. */
export function buildShareReviewHtml(p) {
  const src = p.source || {};
  const dest = p.destination || {};
  const cats = p.eligible?.categories || [];
  const renewal = p.renewal;
  const canApprove = Boolean(dest.model && p.credentials_ready);
  const catHtml = cats
    .map(
      (c) => `<details class="share-cat"><summary><b>${esc(c.title)}</b> · ${Number(c.count)} · e.g. ${esc((c.examples || []).join(", "))}</summary>
        <p class="sub">Fields: ${esc((c.fields || []).join(", "))}</p>${exampleRecord(c.example_record)}</details>`,
    )
    .join("");
  const renewHtml = renewal
    ? `<div class="share-block warn"><h4>Model change</h4><p>Approved before for <span class="mono">${esc(renewal.previous_model)}</span>. Approving shares this conversation's permitted history with <span class="mono">${esc(dest.model)}</span>: ${Number(renewal.history_that_would_follow?.included_count || 0)} earlier exchange(s) would follow (${esc(renewal.history_that_would_follow?.history_mode || "")} history). Use Clear conversation first if they should not.</p></div>`
    : "";
  return `<div class="share-review">
    <div class="share-block"><h4>Source</h4>
      <div class="kv"><span>Loaded here</span><b>${esc(src.local_label || "Imported source")}</b></div>
      <p class="sub">${esc(src.local_label_note || "")}</p>
      <div class="kv"><span>Kind</span><b>${esc(src.kind || "")}</b></div>
      <div class="kv"><span>Revision</span><b>${src.revision != null ? revName(Number(src.revision)) : esc(src.revision_note || "none")}</b></div>
      <div class="kv"><span>Snapshot</span><b class="mono">${esc(src.snapshot_id || "")}</b></div>
    </div>
    <div class="share-block"><h4>Destination</h4>
      <div class="kv"><span>Gateway</span><b>OpenRouter</b></div>
      <div class="kv"><span>Exact model</span><b class="mono">${esc(dest.model || "None selected")}</b></div>
      <p class="sub">${esc(p.destination_note || "")}</p>
    </div>
    ${renewHtml}
    <div class="share-block"><h4>Sent with each question in this conversation</h4>
      <ul>${(p.transmitted_per_send || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul>
      ${
        p.context_disclosure
          ? `<p data-testid="context-summary"><b>Context policy:</b> ${esc(p.context_disclosure.summary)}</p>
             <details class="share-cat"><summary>What this policy sends now and later</summary><ul>${(p.context_disclosure.details || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul></details>
             ${(p.context_disclosure.issues || []).map((i) => `<p class="form-error">${esc(i.reason)}</p>`).join("")}`
          : ""
      }
    </div>
    <div class="share-block"><h4>Eligible for the model's tool calls (scope ${esc(p.scope?.id || "")} v${Number(p.scope?.version || 0)})</h4>
      <p class="sub">Eligible is not the same as sent: only what the questions and tool calls use is transmitted, and the Agent Inspector records it.</p>
      ${catHtml}
    </div>
    <div class="share-block"><h4>Never sent</h4><ul>${(p.excluded || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul></div>
    <p class="share-note">${esc(p.sensitivity_note || "")}</p>
    <p class="sub">${esc(p.local_alternative || "")}</p>
    ${!dest.model ? '<p class="form-error">Select a model in Agent Inspector → Profiles &amp; settings first.</p>' : ""}
    ${dest.model && !p.credentials_ready ? '<p class="form-error">OpenRouter credentials are not configured on this computer.</p>' : ""}
    <div class="buttons share-actions">
      <button type="button" class="p" data-share-act="approve" ${canApprove ? "" : "disabled"}>${renewal ? "Approve for this model" : "Approve and start"}</button>
      <button type="button" data-share-act="decline">Decline · keep local only</button>
    </div>
  </div>`;
}

/** Start card shown in the assistant pane for an import before any approval. */
export function buildImportStartCardHtml({ label, revision, model, state, error }) {
  return `<div class="decision-card">
    <div class="kicker">${esc(state.label)} · read-only inspection</div>
    <h3>Ask about this model</h3>
    <p class="card-copy">Loaded: <b>${esc(label || "imported source")}</b> (${revision != null ? revName(Number(revision)) : "no study revision"})<br>
    Model: <span class="mono">${esc(model || "Not selected — choose in Agent Inspector")}</span></p>
    <p class="card-copy">Browsing, Connections and Locate work locally without sending anything. To ask questions, review exactly what may be shared with OpenRouter for this source and approve it. Nothing is sent before you approve.</p>
    ${error ? `<div class="form-error" role="alert">${esc(error)}</div>` : ""}
    <div class="buttons">
      <button type="button" class="p" data-live-action="authorize">Review sharing…</button>
      <button type="button" data-action="open-inspector-profiles">Profiles &amp; settings…</button>
    </div>
  </div>`;
}

/** Example prompts for an import that use a real part name from the loaded model. */
export function importExamples(snapshot) {
  const parts = (snapshot?.objects || []).filter((o) => o.group === "Parts");
  const part = parts[0]?.name || "the first part";
  return [
    "What kind of thermal analysis is defined in this model? Describe the main parts and what you cannot establish.",
    `Which parts are connected to ${part}? Identify the interfaces and what the model specifies about each.`,
    "Which boundaries have no explicit condition? Distinguish active, suppressed and unassigned.",
    "What material is assigned here, and what is known about its conductivity?",
  ];
}

/** Inspection evidence cards for one assistant reply (read-only facts, not calculations). */
export function buildInspectionCardsHtml(inspections, locatable, selected = []) {
  const chosen = new Set(selected);
  if (!Array.isArray(inspections) || !inspections.length) return "";
  const cards = inspections
    .map((ins) => {
      const ids = (ins.matched_ids || []).slice(0, 8);
      const links = ids
        .map((id) =>
          locatable(id)
            ? `<button type="button" class="link" data-locate-id="${esc(id)}">Locate ${esc(locatable(id))}</button>`
            : "",
        )
        .join("");
      return `<div class="insp-card"><div class="row wrap"><span class="pill pill-local">Inspection</span><b class="mono">${esc(ins.inspection_id)}</b><span class="sub">${esc(ins.tool)}${ins.complete === false ? " · partial page" : ""}</span></div>
        <div class="sub">Snapshot ${esc(ins.source?.snapshot_id || "")} · ${esc(ins.units || "")} · ${Number((ins.matched_ids || []).length)} object(s)</div>
        ${links ? `<div class="row wrap">${links}</div>` : ""}
        <div class="row wrap"><button type="button" class="link" data-live-action="toggle-evidence" data-inspection-id="${esc(ins.inspection_id)}" data-include="${chosen.has(ins.inspection_id) ? "false" : "true"}" aria-pressed="${chosen.has(ins.inspection_id)}">${chosen.has(ins.inspection_id) ? "✓ Included in later questions (remove)" : "Include in later questions"}</button></div>
        ${(ins.limitations || []).length ? `<div class="sub">${esc(ins.limitations.join(" "))}</div>` : ""}</div>`;
    })
    .join("");
  return `${cards}<div class="calc-basis-note">Inclusion applies only when the profile's Previous tool information is Selected results, under approved sharing. Inspection records are model facts read by ThermalFEA tools. They are not calculations or solver results; the reply text around them is the assistant's interpretation.</div>`;
}
