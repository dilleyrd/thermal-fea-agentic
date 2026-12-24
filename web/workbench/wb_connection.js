/**
 * The assistant's connection on the study page (3E): which mode is active, which model answers,
 * what may be sent, what it cost, and the way back to offline. Profiles, consent and revocation
 * are the server's existing services; this page only shows them and passes on the owner's choice.
 */

import { btn, esc, kv, mono } from "./study_views.js";
import { revName } from "./rev.js";

const usd = (v, digits = 4) => `$${Number(v || 0).toFixed(digits)}`;

/** Facts of a live status reply, in one place: "offline", "off" (no profile) or "live". */
export function connection(status) {
  const cfg = status?.config || {}, spending = status?.spending || {};
  const offline = cfg.execution_path?.key === "offline_fixture";
  const profile = status?.active_profile || null;
  const state = !status ? "unknown" : offline ? "offline" : cfg.key_present && profile ? "live" : "off";
  return { state, model: profile?.settings?.model || "", profile, profiles: status?.profiles_state?.profiles || [],
    key: !!cfg.key_present, mode: cfg.execution_path?.key === "live_openrouter" ? "Live" : cfg.execution_path?.label || "Unknown transport", spending, budget: spending.budget || null };
}

/** The header button: short text and a full title. */
export function modeText(status) {
  const c = connection(status);
  if (c.state === "unknown") return { text: "Assistant unavailable", title: "The server did not state the assistant's mode." };
  if (c.state === "offline") return { text: "Offline", title: "The assistant is a local scripted fixture. Nothing leaves this computer." };
  if (c.state === "off") return { text: "Assistant off", title: c.key ? "No model profile is active. Nothing can be sent." : "No provider key is configured. Nothing can be sent." };
  return { text: `${c.mode} · ${c.model.split("/").pop()}`, title: `Requests go to ${c.model} through OpenRouter after your consent.` };
}

/** Cost in one sentence: the enforced budget when there is one, else what the provider reported. */
export function costText(status) {
  const { spending: s, budget: b } = connection(status);
  const calls = b ? b.calls : s.provider_calls || 0;
  const reported = `${usd(b ? b.settled_usd : s.reported_usd_decimal)} reported for ${calls} call${calls === 1 ? "" : "s"}`;
  if (!b) return `${reported}. No spending limit is enforced here.`;
  const held = Number(b.reserved_usd) > 0 ? `, ${usd(b.reserved_usd)} held for ${b.unresolved_calls} unresolved` : "";
  return `${reported}${held}. ${usd(b.remaining_usd)} of the enforced ${usd(b.limit_usd, 2)} is free.${b.stopped ? ` Paid calls are stopped: ${b.stopped}.` : ""}`;
}

/** The line above the conversation. Offline keeps its own sentence. */
export function connectionLine(status) {
  const c = connection(status);
  if (c.state === "live") return `<p class="sub sx-pad0" data-testid="sx-live">${c.mode === "Live" ? "Live assistant" : esc(c.mode)}: <span class="sx-mono">${esc(c.model)}</span>. ${esc(costText(status))} ${btn("connection", "Connection", { cls: "link" })}</p>`;
  if (c.state === "off") return `<p class="sx-note" data-testid="sx-live-off">${c.key ? "The live assistant is off. Choose a model profile to use it." : "No provider key is configured for this server, so the assistant cannot answer."} ${btn("connection", "Connection", { cls: "link" })}</p>`;
  return "";
}

/** The dialog. ``scope`` is what this page's conversation may send now. */
export function connectionHtml({ status, chat, powers, busy = false }) {
  const c = connection(status);
  if (c.state === "offline" || c.state === "unknown") {
    return `<div class="sx-dialog-sec" data-testid="sx-connection" data-state="${c.state}"><p>${esc(modeText(status).title)}</p>
      <p class="sub">To use a live model, stop this server and start it with <span class="sx-mono">scripts\\workbench.ps1 -Live</span>. It needs OPENROUTER_API_KEY in that PowerShell window.</p></div>`;
  }
  const off = busy ? "disabled" : "";
  const consent = chat?.conv ? (chat.expired ? "ended" : `given for saved ${revName(chat.revision)}`) : "not given; you are asked before the first message is sent";
  const s = c.profile?.settings;
  const now = `${kv("Mode", c.state === "live" ? esc(c.mode) : "Off")}${s ? kv("Model", mono(s.model)) + kv("Profile", `${esc(c.profile.name)} (revision ${esc(c.profile.revision)})`)
    + kv("Limits per question", `${esc(s.max_provider_calls_per_ask)} model calls, ${esc(s.max_tool_calls_per_ask)} tool calls, ${esc(s.max_output_tokens)} output tokens, reasoning ${esc(s.reasoning_effort || "provider default")}`) : ""}
    ${c.budget ? kv("Pinned route", `${mono(c.budget.route)}, no fallback model or provider`) : ""}${kv("Consent", esc(consent))}${kv("May send", esc(chat?.conv && !chat.expired ? powers : "nothing"))}
    ${kv("Permission ends", "when you save, transfer or close the study, change the profile, or stop sharing")}${kv("Cost", `<span data-testid="sx-cost">${esc(costText(status))}</span>`)}`;
  const rows = c.profiles.map((p) => `<li class="row"><span class="grow">${esc(p.name)} · <span class="sx-mono">${esc(p.settings?.model)}</span></span>${c.profile?.profile_id === p.profile_id && c.profile?.revision === p.revision ? "<b>in use</b>" : btn("conn-apply", "Use", { attrs: `data-pid="${esc(p.profile_id)}" data-rev="${esc(p.revision)}" data-fp="${esc(p.settings_fingerprint)}" ${off}` })}</li>`).join("");
  const efforts = ["", "none", "low", "medium", "high", "xhigh"].map((e) => `<option value="${e}">${e || "provider default"}</option>`).join("");
  return `<div class="sx-dialog-sec" data-testid="sx-connection" data-state="${c.state}">${now}
    <div class="row sx-actions">${chat?.conv && !chat.expired ? btn("conn-stop", "Stop sharing", { id: "sx-conn-stop", attrs: off }) : ""}${c.state === "live" ? btn("conn-offline", "Return to offline", { id: "sx-conn-offline", attrs: off }) : ""}</div>
    ${c.key ? `<div class="sx-caps">Saved profiles</div><ul class="sx-plain" data-testid="sx-profiles">${rows || "<li>None yet.</li>"}</ul>
    <details data-testid="sx-new-profile"${rows ? "" : " open"}><summary>New profile</summary><form class="sx-conn-form">
      <label>Name <input id="sx-conn-name" data-testid="sx-conn-name" value="${esc(c.budget ? c.budget.model.split("/").pop() : "")}"></label>
      <label>Model <input id="sx-conn-model" data-testid="sx-conn-model" class="sx-mono" placeholder="vendor/model" value="${esc(c.budget?.model || "")}"></label>
      <label>Reasoning <select id="sx-conn-effort" data-testid="sx-conn-effort">${efforts}</select></label>
      <label>Output tokens <input id="sx-conn-out" data-testid="sx-conn-out" inputmode="numeric" value="8192"></label>
      <p class="sub">Other settings start with the defaults. Change them in the <a href="/" target="_blank" rel="noopener">viewer's Agent Inspector</a>.</p>
      ${btn("conn-create", "Save and use", { cls: "p", id: "sx-conn-create", attrs: off })}</form></details>` : ""}
    <p class="sx-note" role="alert" data-testid="sx-conn-error" hidden></p></div>`;
}

export function createConnection({ S, api, $, render, assistant, powers }) {
  let busy = false;

  /** Read the server's mode, profile and cost again. The page never assumes them. */
  async function refresh() {
    const st = await fetch("/api/live/status", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (st) { S.status = st; S.token = st.csrf_token || S.token; }
    render();
    draw();
  }
  function draw() {
    const el = $("sx-dialog-body");
    if ($("sx-dialog").open && el.querySelector('[data-testid="sx-connection"]')) el.innerHTML = connectionHtml({ status: S.status, chat: S.chat, powers: powers(), busy });
  }
  async function open() {
    await refresh();
    $("sx-dialog-title").textContent = "Assistant connection";
    $("sx-dialog-body").innerHTML = connectionHtml({ status: S.status, chat: S.chat, powers: powers(), busy });
    if (!$("sx-dialog").open) $("sx-dialog").showModal();
  }
  function fail(res) {
    const el = $("sx-dialog-body").querySelector('[data-testid="sx-conn-error"]');
    if (el) { el.hidden = false; el.textContent = res.data?.error || "The server did not answer. Nothing was changed."; }
  }
  const apply = (p) => api("/api/live/profiles/apply", { profile_id: p.profile_id, expected_profile_revision: p.revision, expected_settings_fingerprint: p.settings_fingerprint, expected_active_version: S.status?.active_profile_version });

  /** One owner action at a time; the reply is shown, then the server is read again. */
  async function act(kind, data) {
    if (kind === "connection") return open();
    if (busy) return undefined;
    busy = true;
    let res;
    try {
      if (kind === "conn-stop") { const done = await assistant.endPermission(); res = { ok: done, data: { error: "The server did not confirm. Try again; this page sends nothing." } }; }
      if (kind === "conn-offline") {
        res = await api("/api/live/offline", {});
        if (res.ok) assistant.expire("you returned to offline");
      }
      if (kind === "conn-apply") res = await apply({ profile_id: data.pid, revision: Number(data.rev), settings_fingerprint: data.fp });
      if (kind === "conn-create") {
        const base = S.status?.env_seed_defaults || {};
        res = await api("/api/live/profiles/save", { name: $("sx-conn-name").value.trim(), settings: { ...base, model: $("sx-conn-model").value.trim(), reasoning_effort: $("sx-conn-effort").value || null, max_output_tokens: Number($("sx-conn-out").value) } });
        if (res.ok) res = await apply(res.data.profile);
      }
      if (["conn-apply", "conn-create"].includes(kind) && res.ok) assistant.expire("the model profile changed");
    } finally { busy = false; }
    if (!res?.ok) return fail(res || {});
    return refresh();
  }
  return { act, refresh };
}
