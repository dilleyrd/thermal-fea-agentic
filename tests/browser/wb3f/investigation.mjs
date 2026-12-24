// 3F: one drilled joint from a blank study to a traced heat rate, over the offline scripted
// assistant and real solver jobs. The plan stays over saves, permission does not. The person at
// the page is a test operator and is recorded as one. The script shows integration and access
// rules only; it is no evidence of a model's reasoning.
// Usage: node investigation.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { BASE, OUT, ROOT, check, env, finish, serve, sleep, stopServer, tab } from "../wb3c/lib.mjs";

env.THERMALFEA_OPERATOR = "Test operator";
const J = JSON.stringify;
const ASK = "Investigate how the hole affects heat transfer through the assembly. Is the existing mesh sufficient for evaluating total heat transfer? Recommend a refinement strategy, explain why, and help me check it. Ask before saving changes or starting a solve.";
const TWO = "Create two adjoining 50 x 40 mm rectangles, 10 mm deep, each with k = 50 W/(m·K), 400 K at the left, 300 K at the right, insulated top and bottom, and contact conductance 1,000 W/(m²·K). Use a 5 mm global mesh.";
const HOLE = "Cut a hole with radius 5 mm at (43, 20) mm in the left part.";
let server = await serve();
const h = await tab();
const trace = [];
const step = (who, text, more = {}) => { trace.push({ n: trace.length + 1, who, text, ...more }); };
const op = (text, more) => step("Test operator", text, more);
const count = async (route) => (await h.replies(route)).length;
const reply = async (route) => (await h.replies(route)).at(-1);
const waitText = (id, re, ms = 20000) => h.wait(`(()=>{const e=document.querySelector(${J(/^[#.[]/.test(id) ? id : `[data-testid="${id}"]`)}); return !!e&&${re}.test(e.innerText)})()`, ms);
const near = (a, b, tol) => Math.abs(a - b) <= tol;

/** A study route with this tab's own lease. */
const post = (route, body) => h.ev(`(async()=>{const last=window.__got.filter(g=>g[2]&&/study_handle/.test(g[2])&&/lease/.test(g[2])).at(-1); const a=JSON.parse(last[2]); const t=(await (await fetch('/api/live/status')).json()).csrf_token;
  const r=await fetch('${route}',{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':t},body:JSON.stringify({study_handle:a.study_handle,lease:a.lease,...${J(body)}})}); return {status:r.status,data:await r.json()}})()`);
const read = async (route, body) => { const r = await post(`/api/study/${route}`, body); if (r.status !== 200) throw new Error(`${route}: ${r.data.error}`); return r.data.result ?? r.data; };
const stored = (key) => {
  for (const d of readdirSync(ROOT)) {
    const f = `${ROOT}/${d}/study.json`;
    if (!existsSync(f)) continue;
    const j = JSON.parse(readFileSync(f, "utf8"));
    if (j.study_id === key) return { dir: `${ROOT}/${d}`, facts: { rev: Math.max(0, ...j.revisions.map((r) => r.revision)), approvals: j.approvals.length, jobs: Object.keys(j.runs).length, proposals: Object.keys(j.proposals || {}).length } };
  }
  return null;
};
/** Exactly what was sent to the (scripted) provider for the newest question. */
async function outgoing() {
  const asked = JSON.parse((await reply("/api/live/ask")).body);
  const doc = (await post("/api/live/requests", { conversation_id: asked.conversation_id, request_id: asked.request_id })).data;
  return J(doc);
}
async function assistantTab(stage = "sx-stage-define") {
  if (!(await h.vis("sx-tab-assistant"))) await h.click(stage);
  if (!(await h.vis("sx-assistant"))) await h.click("sx-tab-assistant");
}
async function fresh() {
  await assistantTab();
  if (await h.ev(`!!document.querySelector('#sx-assistant [data-sx-act="fresh-chat"]')`)) await h.click('#sx-assistant [data-sx-act="fresh-chat"]');
  else if (await h.vis("sx-change-grants")) await h.click("sx-change-grants");
  await sleep(300);
}
async function ask(q) {
  await assistantTab();
  const n = await count("/api/live/ask");
  await h.type("sx-ask", q, { leave: false });
  await h.click("sx-send");
  if (!(await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${n}`, 60000))) throw new Error(`no answer: ${q}`);
  await sleep(500);
  const r = await reply("/api/live/ask");
  op(`Asked: ${q}`);
  step("Assistant (scripted)", r.data.text || r.data.error, { tools: (r.data.operations || []).map((o) => `${o.tool}: ${o.outcome}`), proposals: (r.data.proposals || []).map((p) => p.purpose) });
  return r.data;
}
async function tick(ids) {
  if (!(await h.ev(`document.querySelector('[data-testid="sx-grants"]')?.open`))) await h.click('[data-testid="sx-grants"] > summary');
  for (const id of ids) if (!(await h.ev(`document.querySelector(${J(`[data-testid="${id}"]`)}).checked`))) await h.click(id);
}
async function allow(ids) {
  await tick(ids);
  await h.click("sx-allow");
  await h.waitId("sx-revoke", 15000);
  op(`Allowed: ${await h.txt("sx-access-now")}`);
}
async function adopt() {
  await h.ev(`document.querySelectorAll('[data-newest]').forEach(e=>e.removeAttribute('data-newest')); [...document.querySelectorAll('[data-testid="sx-adopt"]')].at(-1)?.setAttribute('data-newest','')`);
  await h.click("[data-newest]");
  await h.waitId("sx-apply", 20000);
  await sleep(300);
}
async function save(n) {
  await h.waitId("sx-apply", 20000);
  await h.click("sx-apply");
  if (!(await waitText("sx-rev", `/Saved Rev${n}/`))) throw new Error(`Rev${n} not saved: ${await h.txt("sx-banner")}`);
  op(`Approved and saved Rev${n}`);
}
async function solve(n) {
  await h.click("sx-stage-solve");
  await h.waitId("sx-run", 20000);
  const label = await h.txt("sx-run");
  await h.click("sx-run");
  if (!(await waitText("sx-state", `/Rev${n} solved/`, 90000))) throw new Error(`Rev${n} not solved: ${await h.txt("#sx-right")}`);
  const id = (await reply("/api/study/run/submit")).data.run_id;
  op(`Authorized the run of Rev${n}`);
  step("Solver", `Solved Rev${n}`, { run: id });
  return { id, label };
}
const planText = () => h.txt("sx-plan-card");
const chips = async () => `${await h.txt("sx-draft")} | ${await h.txt("sx-rev")} | ${await h.txt("sx-state")}`;

try {
  await h.c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-create", 20000);
  await h.type("sx-new-title", "Drilled joint investigation", { leave: false });
  await h.click("sx-create");
  await h.waitId("sx-start-assistant");
  const key = await h.ev("new URL(location.href).searchParams.get('study')");
  op("Created the study");
  check("A1 a blank study is Rev0, never saved or solved", /Rev0 · Blank study/.test(await h.txt("sx-rev")) && !/Saved|solved/.test(await chips()), await chips());
  check("A1 Rev0 is explained on the page", /before its first saved model/.test(await h.ev("document.getElementById('sx-rev').title")));
  await h.shot("f01-rev0");

  // ---- the objective, written by the operator; it changes nothing else
  await h.click("sx-start-assistant");
  check("A2 an empty plan says so", /No objective|Write what you want/.test(await planText()), await planText());
  const none = stored(key).facts;
  await h.click("sx-plan-edit-btn");
  await h.type("sx-plan-edit-question", "How does a drilled hole near the joint change the heat through the assembly?", { leave: false });
  await h.type("sx-plan-edit-criterion", "The heat rate should change by less than 0.5 % between two meshes.", { leave: false });
  await h.type("sx-plan-edit-assumptions", "Steady state. Rim radius r0 = 5 mm, insulated.", { leave: false });
  await h.shot("f02-objective-edit");
  await h.click("sx-plan-save");
  check("A2 the objective is shown with its author and revision", await waitText("sx-plan-question", "/drilled hole near the joint[\\s\\S]*engineer · Rev0/"), await planText());
  check("A2 writing the plan saves no revision, approval or run", J(stored(key).facts) === J(none), [none, stored(key).facts]);
  op("Wrote the objective, an acceptance criterion and the assumptions");

  // ---- Rev1 without a hole, Rev2 with the coarse hole
  const two = await ask(TWO);
  check("the unshared objective was not sent", !/drilled hole near the joint/.test(await outgoing()));
  check("one proposal of typed changes", two.proposals.length === 1);
  if (await h.vis("sx-adopt")) await adopt();
  await h.waitId("sx-review-card", 20000);
  check("A1 the unsaved draft is named on Rev0", /Rev0/.test(await chips()) && /Unsaved|unsaved/.test(await chips()), await chips());
  await h.shot("f03-rev0-draft");
  await h.click("sx-edit");
  await h.click("wbp-node-mesh:settings");
  await h.type("wbp-field-global_size", 5);
  await waitText("sx-draft", "/Unsaved/");
  await sleep(400);
  op("Changed the proposed global mesh size from 4 mm to 5 mm");
  await h.click("sx-preview");
  await h.waitId("sx-corrections", 20000);
  await save(1);
  check("A2 the save message points at the plan and shares nothing", /Saved Rev1\.\s*Your plan is here\. Choose what to share for the next request\./.test(await h.txt("sx-banner")), await h.txt("sx-banner"));
  await h.shot("f04-saved-plan-here");
  await h.click("sx-plan-share");
  await sleep(400);
  check("A2 the choices are open and nothing is ticked", (await h.ev(`document.querySelector('[data-testid="sx-grants"]').open`)) && (await h.ev(`document.querySelectorAll('[data-testid="sx-grants"] input:checked').length`)) === 0 && /cannot see this study's data/.test(await h.txt("sx-access-now")));
  check("A2 the objective is still there", /drilled hole near the joint/.test(await planText()));
  const r1 = await solve(1);
  check("A1 the Run button names the revision", /Rev1/.test(r1.label), r1.label);
  await h.click("sx-stage-define");
  await assistantTab();
  await fresh();
  await tick(["sx-grant-model"]);
  await h.click("sx-allow");
  await h.waitId("sx-revoke", 15000);
  await ask(HOLE);
  await adopt();
  await save(2);

  // ---- the radius notation: Rev2 beside r0, and a practice draft that is undone
  await h.click("sx-stage-define");
  await h.click("sx-tab-props");
  const circle = await h.ev(`[...document.querySelectorAll('.wbp-row')].map(r=>[r.dataset.id,r.innerText]).find(r=>/^geometry:/.test(r[0])&&/circle|R ?5|⌀|hole/i.test(r[1]))?.[0]||''`);
  const hole = circle || "geometry:hole";
  await h.ev(`document.querySelector('.wbp-row[data-id="${hole}"]')?.scrollIntoView({block:'nearest'})`);
  await h.click(`.wbp-row[data-id="${hole}"]`);
  await h.waitId("wbp-field-radius");
  check("A1 Rev2 and the radius r0 stand side by side", /Rev2/.test(await chips()) && /r0 = 5 mm/.test(await h.ev("document.getElementById('sx-plan').textContent")) && (await h.ev(`document.querySelector('[data-testid="wbp-field-radius"]').value`)) === "5");
  await h.type("wbp-field-radius", 6);
  await waitText("sx-draft", "/Unsaved/");
  await sleep(400);
  await h.click("sx-preview");
  await h.waitId("sx-apply", 20000);
  const practice = await h.txt("#sx-right");
  check("A1 the practice draft names the quantity, the base revision and the values", /5 mm → 6 mm/.test(practice) && /Rev2/.test(practice), practice.slice(0, 900));
  await h.shot("f05-radius-practice");
  op("Practice draft: radius 5 mm to 6 mm, reviewed and then discarded");
  await h.click("sx-discard");
  await h.click("sx-choice-discard");
  await waitText("sx-draft", "/No unsaved/");
  check("the practice draft is gone and Rev2 is unchanged", stored(key).facts.rev === 2 && /Rev2/.test(await h.txt("sx-rev")));
  const r2 = await solve(2);

  // ---- the question of the exercise; first what the request would carry
  await h.click("sx-stage-define");
  await fresh();
  await h.click("sx-plan-context");
  await h.waitId("sx-context", 15000);
  check("A3 without a choice nothing of the plan is sent", /Nothing of the plan is sent/.test(await h.txt("sx-context-plan")) && /study plan is not shared/.test(await h.txt("sx-context-withheld")), await h.txt("sx-context"));
  await h.shot("f06-context-nothing");
  await tick(["sx-grant-plan", "sx-grant-model", "sx-grant-mesh", "sx-grant-prepare", `sx-grant-run:${r1.id}`, `sx-grant-run:${r2.id}`]);
  check("A3 the preview follows the ticked choices", await waitText("sx-context", "/Rev1 \\(baseline\\) → Rev2 \\(comparison\\)/"), await h.txt("sx-context"));
  const shown = await h.txt("sx-context-plan");
  await h.shot("f07-context-chosen");
  await allow([]);
  const inv = await ask(ASK);
  const sent = await outgoing();
  check("A3 the preview is what was sent", shown.split("\n").filter(Boolean).every((l) => sent.includes(J(l).slice(1, -1))), shown);
  check("A3 no path, lease or handle was sent", !/AppData|studies\\\\|study_handle|"lease"/.test(sent));
  check("A4 one refused mesh request and its corrected retry", inv.proposals.length === 1 && inv.operations.length >= 3 && /refused/.test(inv.text), inv);
  await h.shot("f08-investigation");
  check("A2 the suggestion waits and is attributed", /The assistant suggests for the plan/.test(await h.txt("sx-plan-suggestion")) && /does the hole affect/.test(await h.txt("sx-plan-suggestion")) && /drilled hole near the joint/.test(await h.txt("sx-plan-question")));
  await h.click("sx-plan-use-question"); // the operator keeps their own question
  await h.click("sx-plan-use");
  check("A2 used entries stay marked, the operator's question stays", await waitText("sx-plan-next_step", "/suggested by the assistant · Rev2/") && /engineer · Rev0/.test(await h.txt("sx-plan-question")), await planText());
  check("A2 the reading comes from the stored results", /Rev1 → Rev2: heat rate at Hot side/.test(await h.txt("sx-plan-reading")), await h.txt("sx-plan-card"));
  op("Used the suggested plan except the question");
  await h.shot("f09-plan-used");

  // ---- the proposal in Review, an edit by the operator, then the approval
  await adopt();
  await h.click("sx-edit");
  await sleep(300);
  const rule = await h.ev(`[...document.querySelectorAll('.wbp-row')].map(r=>r.dataset.id).find(i=>/^meshrule:refinement/.test(i))`);
  await h.click(`.wbp-row[data-id="${rule}"]`);
  await h.waitId("wbp-field-size_min");
  await h.type("wbp-field-size_min", 0.8);
  await sleep(500);
  op("Changed the proposed rim size from 1 mm to 0.8 mm");
  await h.click("sx-preview");
  await h.waitId("sx-corrections", 20000);
  check("the review keeps the proposal apart from the operator's edit", /0\.8/.test(await h.txt("#sx-right")), await h.txt("#sx-right"));
  await h.shot("f10-review-corrected");
  await save(3);
  await h.click("sx-plan-share");
  await sleep(400);
  const aged = await planText();
  check("A2 the plan is still here and asks for a check", /drilled hole near the joint/.test(aged) && /Written at Rev2\. Check it again/.test(aged), aged);
  check("A3 access ended with the save", /cannot see this study's data/.test(await h.txt("sx-access-now")));
  await h.shot("f11-after-save");

  // ---- close, restart the server, reopen: the plan is there, the permission is not
  await h.click("sx-close");
  await waitText("sx-banner", "/is closed/");
  await stopServer(server);
  server = await serve();
  op("Closed the study and restarted the server");
  await h.c.send("Page.navigate", { url: `${BASE}/study.html?study=${key}` });
  await h.waitId("sx-tab-assistant", 20000);
  await h.click("sx-tab-assistant");
  check("A2 the plan survived the restart", await waitText("sx-plan-card", "/drilled hole near the joint/") && /Rev1 → Rev2/.test(await planText()), await planText());
  const cold = await ask("What was the heat rate at the hot side of the earlier runs?");
  const coldSent = await outgoing();
  const q12 = await read("result/heat_flows", { run_id: r2.id });
  const hot2 = q12.flows.find((f) => f.name === "Hot side").value_W;
  check("A3 an unauthorized question cannot recover an earlier result", !coldSent.includes(hot2.toPrecision(6)) && !J(cold).includes(hot2.toPrecision(6)) && !/drilled hole near the joint/.test(coldSent), cold.text);
  await h.shot("f12-reopened-unauthorized");

  // ---- only the supporting work that is needed now, then the operator's Run
  await fresh();
  await allow(["sx-grant-plan", "sx-grant-mesh", "sx-grant-prepare"]);
  const mesh = await ask("Generate the mesh and tell me about its elements.");
  check("A3 supporting work runs within the permission, without another prompt", mesh.operations[0]?.outcome === "completed", mesh.operations);
  const jobs = stored(key).facts.jobs;
  const prep = await ask("Prepare the run.");
  check("A3 preparing starts nothing", prep.operations[0]?.result?.started === false && stored(key).facts.jobs === jobs, prep.operations);
  await h.shot("f13-prepared");
  const r3 = await solve(3);

  // ---- compare; the assistant and the page read the same numbers
  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-compare", 20000);
  await sleep(800);
  const selects = await h.ev(`[...document.querySelectorAll('#sx-eval select')].slice(0,2).map(s=>s.dataset.testid)`);
  const setRun = async (which, id) => { await h.ev(`(()=>{const s=document.querySelector('[data-testid="${selects[which]}"]'); s.value=${J(id)}; s.dispatchEvent(new Event('change',{bubbles:true}))})()`); await sleep(1000); };
  await setRun(0, r2.id); await setRun(1, r3.id);
  await h.click("wbe-section-compare");
  await h.waitId("wbe-compare-convention", 20000);
  const table = await h.txt("wbe-table-compare");
  check("A5 the page names the order and the sign", /Rev2 → Rev3/.test(await h.txt("wbe-compare-title")) && /Change = Rev3 minus Rev2/.test(await h.txt("wbe-compare-convention")), await h.txt("wbe-compare-convention"));
  await h.shot("f14-compare");
  const direct = await read("result/compare", { run_ids: [r2.id, r3.id], loads: ["Hot side", "Cold side"] });
  const hot = direct.loads[0];
  await h.click('[data-testid="wbe-keep"] [data-load="Hot side"]');
  check("A2 a reading is kept from Compare", await waitText("sx-banner", "/Kept in the plan: heat rate at Hot side/"), await h.txt("sx-banner"));
  await h.click("sx-tab-assistant");
  await fresh();
  await allow(["sx-grant-plan", `sx-grant-run:${r2.id}`, `sx-grant-run:${r3.id}`]);
  const after = await ask("What did the refinement change, and what should I do next?");
  const got = after.operations.find((o) => o.tool === "compare_results").result;
  check("A5 the assistant's comparison equals the direct one", got.result.loads.find((x) => x.name === "Hot side").delta === hot.delta && got.baseline.run_id === r2.id, [got.result.loads, hot]);
  check("the reply qualifies what one refinement shows", /does not prove/.test(after.text), after.text);
  await h.shot("f15-after-refinement");
  await h.click("sx-plan-use");
  await waitText("sx-plan-next_step", "/Halve the rim size/");

  // ---- stop: a held reply arrives after the operator ended the access
  await h.hold("/api/live/ask");
  await h.type("sx-ask", "What did the refinement change, and what should I do next?", { leave: false });
  await h.click("sx-send");
  await h.held();
  check("a control to stop is shown while the assistant works", /may be billed/.test(await h.txt("sx-working")), await h.txt("sx-working"));
  await h.shot("f16-stop");
  await h.click("sx-stop-assistant");
  await waitText("sx-chat-expired", "/you stopped the assistant/");
  await h.release();
  await sleep(700);
  check("A3 the late reply is marked and offers nothing", (await h.vis("sx-late")) && !(await h.vis("sx-adopt")), await h.txt("#sx-assistant"));
  op("Stopped the assistant while a reply was on its way");

  // ---- trace the heat rate back to the request in the Inspector
  await h.click("sx-tab-results");
  await sleep(600);
  await h.click("wbe-section-compare");
  await h.waitId("wbe-history", 20000);
  await h.click("wbe-history");
  await h.waitId("sx-hist-count", 15000);
  await h.wait(`document.querySelectorAll('#sx-inspector [data-testid="sx-ev"]').length>4`, 15000);
  await sleep(300);
  const seen = await h.txt("sx-hist");
  check("A4 the history shows the result and what led to it", /Showing: the result of Rev3/.test(seen) && /Solved Rev3/.test(seen) && /Approved the review and saved Rev3/.test(seen) && /Asked: Investigate how the hole/.test(seen), seen.slice(0, 1500));
  check("A4 decisions are the test operator's, not an engineer's", /Test operator/.test(seen) && !/^Engineer$/m.test(seen.split("Object")[1] || seen), seen.slice(0, 600));
  await h.shot("f17-history");
  const go = async (re) => { const id = await h.ev(`[...document.querySelectorAll('#sx-inspector [data-testid="sx-ev"]')].find(e=>${re}.test(e.querySelector(".sx-ev-title").innerText))?.dataset.eventId||''`); if (!id) throw new Error(`no entry ${re}`); await h.click(`#sx-inspector [data-event-id="${id}"] > button`); await h.wait(`/Comes from|Led to|identifiers/.test(document.querySelector('#sx-inspector [data-event-id="${id}"]')?.innerText||'')&&!/Reading…/.test(document.querySelector('#sx-inspector [data-event-id="${id}"]').innerText)`, 10000); return h.ev(`document.querySelector('#sx-inspector [data-event-id="${id}"]').innerText`); };
  if (!/Refused propose_changes/.test(seen)) { await h.click("sx-hist-all"); await sleep(800); }
  const refused = await go("/Refused propose_changes/");
  check("A4 the refused call shows the offending field and its original argument", /reason_note/.test(refused) && /coarse polygon at the rim/.test(refused) && /Exactly as received/.test(refused), refused.slice(0, 1200));
  await h.shot("f18-refused-call");
  const good = await go("/Checked and recorded the proposal: Refine/");
  check("A4 the correction names its conversions and its sources", /assistant proposed/.test(good) && /In SI units/i.test(good) && /0\.001/.test(good), good.slice(0, 1500));
  await h.ev(`document.querySelector('#sx-inspector [data-testid="sx-hist-values"]')?.scrollIntoView({block:'center'})`);
  await h.shot("f19-corrected-call");
  await h.ev(`document.querySelector('#sx-inspector .scroll').scrollTop=0`);
  await h.click("sx-hist-all");
  await sleep(800);
  await h.choose("sx-hist-revision", "Rev3");
  await sleep(800);
  check("the revision filter keeps only its entries", /entries/.test(await h.txt("sx-hist-count")) && !/Solved Rev2/.test(await h.txt("sx-hist")), await h.txt("sx-hist-count"));
  await h.click("sx-hist-all");
  await sleep(800);
  await h.choose("sx-hist-object", "Hot side (load)");
  await sleep(800);
  check("the object filter finds the load", /Hot side/.test(await h.txt("sx-hist")), await h.txt("sx-hist-count"));
  await h.click("sx-hist-all");
  await sleep(600);
  for (const format of ["json", "markdown"]) {
    const out = (await post("/api/study/history/export", { format, filter_text: "" })).data;
    writeFileSync(`${OUT}/decision-history.${format === "json" ? "json" : "md"}`, out.text);
    check(`A4 the ${format} export holds no path and no lease`, !/AppData|[A-Z]:\\\\|"lease"/.test(out.text) && out.entries > 30, out.entries);
  }
  await h.click("sx-inspector-btn");

  // ---- the selected object and another study
  await h.click("sx-stage-define");
  await h.click("sx-tab-props");
  await h.click(`.wbp-row[data-id="${rule}"]`);
  await h.waitId("sx-selection-history");
  await h.click("sx-selection-history");
  await h.wait(`document.querySelectorAll('#sx-inspector [data-testid="sx-ev"]').length>0`, 15000);
  await sleep(500);
  const about = await h.txt("sx-hist");
  check("A4 a selected object leads to its proposal and approval", /Checked and recorded the proposal/.test(about) && /saved Rev3/.test(about), about.slice(-900));
  await h.shot("f20-object-history");
  await h.click("sx-inspector-btn");
  const facts = stored(key).facts;
  check("the study holds exactly the approved work", facts.rev === 3 && facts.approvals === 3 && facts.jobs === 3, facts);
  await h.click("sx-studies");
  await h.waitId("sx-create", 20000);
  await h.type("sx-new-title", "Another study", { leave: false });
  await h.click("sx-create");
  await h.wait(`document.getElementById('sx-title').textContent==='Another study'`, 20000);
  await h.waitId("sx-start-assistant");
  await h.click("sx-start-assistant");
  check("A2 another study has its own empty plan", /Write what you want/.test(await planText()) && !/drilled/.test(await planText()), await planText());
  check("the page fits the window", await h.fits());

  const numbers = { runs: { Rev1: r1.id, Rev2: r2.id, Rev3: r3.id }, table, direct: direct.loads, assistant: got.result.loads };
  writeFileSync(`${OUT}/comparison.json`, J(numbers, null, 1));
  writeFileSync(`${OUT}/ui-trace.json`, JSON.stringify({ label: "Offline scripted assistant, real application and solver jobs. Test operator, not the owner.", steps: trace }, null, 1));
  writeFileSync(`${OUT}/request-authorized.json`, sent);
  writeFileSync(`${OUT}/request-unauthorized.json`, coldSent);
  check("the refinement changed the heat rate less than the hole did", Math.abs(hot.delta) < Math.abs(hot2 - 40 / 3) && near(hot.delta, hot.comparison - hot.baseline, 1e-9), hot);
} catch (err) {
  check("the walkthrough finished", false, String(err?.stack || err));
  await h.shot("error").catch(() => {});
}
finish(h);
