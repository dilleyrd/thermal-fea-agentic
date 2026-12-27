// 3G, the assistant-mediated path: the same study through the offline scripted assistant, real
// reviews, approvals and solver jobs. The person at the page is a test operator and is recorded
// as one. The script's replies and its choice of a remedy show integration and access rules only;
// they are no evidence of a model's judgment.
// Usage: node tests/browser/wb3g/assisted.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { writeFileSync } from "node:fs";
import { BASE, OUT, check, env, finish, serve, sleep, stopServer, tab } from "../wb3c/lib.mjs";
import { CARD, LIMIT_C, OPENING, electronics } from "./help_electronics.mjs";

env.THERMALFEA_OPERATOR = "Test operator";
const J = JSON.stringify;
let server = await serve();
const h = await tab();
const e = electronics(h);
const trace = [], runs = {};
const note = (who, text, more = {}) => trace.push({ n: trace.length + 1, who, text, ...more });
const waitText = (id, re, ms = 20000) => h.wait(`(()=>{const x=document.querySelector(${J(/^[#.[]/.test(id) ? id : `[data-testid="${id}"]`)}); return !!x&&${re}.test(x.innerText)})()`, ms);
const last = async (route) => (await h.replies(route)).at(-1);

async function assistant() {
  if (!(await h.vis("sx-tab-assistant"))) await h.click("sx-stage-define");
  if (!(await h.vis("sx-assistant"))) await h.click("sx-tab-assistant");
}
async function fresh() {
  await assistant();
  if (await h.ev(`!!document.querySelector('#sx-assistant [data-sx-act="fresh-chat"]')`)) await h.click('#sx-assistant [data-sx-act="fresh-chat"]');
  else if (await h.vis("sx-change-grants")) await h.click("sx-change-grants");
  await sleep(300);
}
async function allow(ids) {
  await fresh();
  if (!(await h.ev(`document.querySelector('[data-testid="sx-grants"]')?.open`))) await h.click('[data-testid="sx-grants"] > summary');
  for (const id of ids) if (!(await h.ev(`document.querySelector(${J(`[data-testid="${id}"]`)}).checked`))) await h.click(id);
  await h.click("sx-allow");
  await h.waitId("sx-revoke", 15000);
  note("Test operator", `Allowed: ${await h.txt("sx-access-now")}`);
}
async function ask(q) {
  await assistant();
  // a saved revision ends the earlier conversation; the next question starts a new one
  if (await h.ev(`!document.querySelector('[data-testid="sx-ask"]')||document.querySelector('[data-testid="sx-ask"]').disabled||!!document.querySelector('[data-testid="sx-chat-expired"]')`)) await fresh();
  const n = (await h.replies("/api/live/ask")).length;
  await h.type("sx-ask", q, { leave: false });
  await h.click("sx-send");
  if (!(await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${n}`, 60000))) throw new Error(`no answer: ${q}`);
  await sleep(500);
  const { data } = await last("/api/live/ask");
  note("Test operator", `Asked: ${q}`);
  note("Assistant (scripted)", data.text || data.error, { tools: (data.operations || []).map((o) => `${o.tool}: ${o.outcome}`), proposals: (data.proposals || []).map((p) => p.purpose) });
  return data;
}
/** Exactly what was sent to the scripted provider for the newest question. */
async function outgoing() {
  const asked = JSON.parse((await last("/api/live/ask")).body);
  return J((await h.ev(`(async()=>{const t=(await (await fetch('/api/live/status')).json()).csrf_token; const r=await fetch('/api/live/requests',{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':t},body:JSON.stringify(${J({ conversation_id: asked.conversation_id, request_id: asked.request_id })})}); return r.json()})()`)));
}
async function adopt() {
  await h.ev(`document.querySelectorAll('[data-newest]').forEach(e=>e.removeAttribute('data-newest')); [...document.querySelectorAll('[data-testid="sx-adopt"]')].at(-1)?.setAttribute('data-newest','')`);
  await h.click("[data-newest]");
  await h.waitId("sx-apply", 20000);
  await sleep(300);
}
async function save(rev) {
  await h.waitId("sx-apply", 20000);
  const review = await h.txt("#sx-right");
  await h.click("sx-apply");
  if (!(await waitText("sx-rev", `/Saved Rev${rev}\\b/`))) throw new Error(`Rev${rev} not saved: ${await h.txt("sx-banner")}`);
  note("Test operator", `Approved and saved Rev${rev}`);
  return review;
}
async function solve(rev, label) {
  runs[label] = await e.run(rev);
  note("Test operator", `Started the run of Rev${rev}`);
  note("Solver", `Solved Rev${rev}`, { run: runs[label] });
}
async function name(label, reference) {
  await h.click("sx-stage-evaluate"); await h.waitId("wbe-section-cases", 20000); await sleep(600);
  if (await h.vis("sx-tab-results")) await h.click("sx-tab-results");
  await h.click("wbe-section-cases"); await h.waitId("wbe-case-name", 20000);
  await h.type("wbe-case-name", label);
  if (reference) await h.choose("wbe-case-reference", reference);
  await h.click("wbe-case-add");
  if (!(await h.waitId(`wbe-case-remove-${label}`, 20000))) throw new Error(`${label} not named: ${await h.txt("#sx-eval")}`);
  note("Test operator", `Named the run as the case ${label}${reference ? `, against ${reference}` : ""}`);
  await sleep(500);
}
const verdict = (data) => data.operations.filter((o) => o.tool === "read_results" && o.result?.reading === "part_temperatures").map((o) => o.result);

try {
  await e.start();
  await e.newStudy("Electronics cooling - assisted");
  const key = await h.ev("new URL(location.href).searchParams.get('study')");
  await h.click("sx-start-assistant");
  // ---- the question of the exercise; the assistant asks for what is missing
  const first = await ask(OPENING);
  check("A6 the first answer asks for inputs and proposes nothing", first.proposals.length === 0 && /conductance/.test(first.text), first.text);
  await h.shot("s01-opening");
  const built = await ask(`${CARD} Good contact conductance 4000 W/(m²·K). Coolant coefficient 500 W/(m²·K). Propose this model.`);
  check("A6 one refused proposal, one corrected", built.proposals.length === 1 && !built.error, built);
  await h.shot("s02-proposal");
  if (await h.vis("sx-adopt")) await adopt();
  await h.waitId("sx-review-card", 20000);

  // ---- the operator edits the proposal directly; the proposal keeps its own words
  await h.click("sx-edit");
  await e.celsius();
  await h.click("sx-stage-define");
  if (await h.vis("sx-tab-props")) await h.click("sx-tab-props");
  await e.mesh(0.5, 0.25);
  note("Test operator", "Changed the proposed mesh from 1 mm and 0.5 mm to 0.5 mm and 0.25 mm");
  await h.click("sx-preview");
  await h.waitId("sx-corrections", 20000);
  const fixes = await h.txt("sx-corrections");
  check("A6 the review names the operator's corrections apart", /Global element size/.test(fixes) && /→ 0\.5 mm/.test(await h.txt("sx-changes")) && /→ 0\.25 mm/.test(await h.txt("sx-changes")), [fixes, await h.txt("sx-changes")]);
  check("A1 the review shows the total watts of each component", /Power A: Heat Power · P 18 W\b/.test(await h.txt("sx-changes")) && /Power B: Heat Power · P 9 W\b/.test(await h.txt("sx-changes")), await h.txt("sx-changes"));
  await h.shot("s03-review-corrected");
  await save(1);
  await solve(1, "Nominal");

  // ---- the operator sets the limits and names the case on the page
  await h.click("sx-stage-evaluate"); await h.waitId("wbe-section-cases", 20000); await sleep(600);
  await h.click("wbe-section-cases"); await h.waitId("wbe-limits-keep", 20000); await sleep(400);
  await h.type("wbe-limit-Component A", LIMIT_C); await h.type("wbe-limit-Component B", LIMIT_C);
  await h.type("wbe-limit-basis", "Owner requirement for this study");
  await h.click("wbe-limits-keep");
  await waitText("wbe-options-limits", "/version 1/");
  note("Test operator", "Set 85 °C as the limit of both components");
  await name("Nominal");

  // ---- the degraded contact, through a proposal
  const worse = await ask("The deteriorated contact has 2000 W/(m²·K). Change the contact to 2000 W/(m²·K).");
  check("A6 the proposal waits for a review", worse.proposals.length === 1, worse);
  await adopt(); await save(2); await solve(2, "Degraded"); await name("Degraded", "Nominal");

  // ---- without permission nothing is known; an unshared run is refused by name
  await fresh();
  const blind = await ask("Which component exceeds its limit, and which remedy do you recommend?");
  const degraded = (await e.read("result/part_temperatures", { run_id: runs.Degraded })).parts.find((p) => p.name === "Component A").max;
  check("A6 without permission it asks for access and gives no number", !J(blind).includes(degraded.value.toFixed(2)) && !(await outgoing()).includes("Owner requirement"), blind.text);
  await allow(["sx-grant-plan", `sx-grant-run:${runs.Nominal}`]);
  const refused = await ask(`Read run ${runs.Degraded} for me.`);
  check("A6 an unshared run is refused and not described", refused.operations[0].outcome === "refused" && !(await outgoing()).includes("Degraded") && !J(refused).includes(degraded.value.toFixed(2)), refused.operations);
  await h.shot("s04-unshared-refused");

  // ---- both cases shared: the same numbers as the page, and a remedy before any is disclosed
  await allow(["sx-grant-plan", `sx-grant-run:${runs.Nominal}`, `sx-grant-run:${runs.Degraded}`]);
  const found = await ask("Which component exceeds its limit, and which remedy do you recommend?");
  const seen = verdict(found);
  const page = await e.read("cases", {});
  const own = page.cases.find((c) => c.name === "Degraded").verdict.parts;
  check("A6 the assistant and the page read equal margins", seen.length === 2 && J(seen[1].limits.parts.map((p) => p.margin_K)) === J(own.map((p) => p.margin_K)), [seen[1]?.limits, own]);
  check("A6 the reply names A as the part over its limit", /Component A 90\.\d\d °C, margin −?-?5\.\d\d K, above the limit/.test(found.text), found.text);
  check("A6 the remedy is recommended without a value", /better contact/.test(found.text) && !/3000 W|650 W|Increase cooling|Improve contact/.test(`${found.text}${await outgoing()}`), found.text);
  await h.shot("s05-recommendation");

  // ---- the operator discloses the two remedies; each is one proposal, one review, one run
  await ask("A better interface material reaches 3000. Change the contact to 3000 W/(m²·K).");
  await adopt(); await save(3); await solve(3, "Improve contact"); await name("Improve contact", "Degraded");
  await fresh();
  await ask("Now the other remedy: put the contact to 2000 W/(m²·K) again and change the coolant to 650 W/(m²·K).");
  await adopt();
  const both = await save(4);
  check("A2 the review shows the restored contact and the new coolant against Rev3", /3[\s,]?000 W[\s\S]*2[\s,]?000 W/.test(both) && /500 W[\s\S]*650 W/.test(both) && /Rev3/.test(both), both.slice(0, 1500));
  await solve(4, "Increase cooling"); await name("Increase cooling", "Degraded");
  await h.shot("s06-four-cases");
  await allow(["sx-grant-plan", `sx-grant-run:${runs["Improve contact"]}`, `sx-grant-run:${runs["Increase cooling"]}`]);
  const pair = await ask("Compare the two remedies.");
  check("A6 the reply leaves the decision to the engineer", /your decision/.test(pair.text), pair.text);
  await h.shot("s07-remedies");

  // ---- a human decision, written by the operator
  await h.click("sx-plan-edit-btn");
  await h.type("sx-plan-edit-decision", "Test operator: increase the cooling to 650 W/(m²·K). It leaves the larger margin for Component A at the deteriorated contact. Check the coolant supply first.", { leave: false });
  await h.click("sx-plan-save");
  await waitText("sx-plan-card", "/increase the cooling/");
  note("Test operator", "Wrote the decision");

  // ---- restart; the plan is there, the permission is not
  await h.click("sx-close"); await waitText("sx-banner", "/is closed/");
  await stopServer(server); server = await serve();
  await h.c.send("Page.navigate", { url: `${BASE}/study.html?study=${key}` });
  await h.waitId("sx-tab-assistant", 20000); await h.click("sx-tab-assistant");
  check("A6 the decision survived and no access did", await waitText("sx-plan-card", "/increase the cooling/") && /cannot see this study's data/.test(await h.txt("sx-access-now")), await h.txt("sx-plan-card"));

  // ---- one number traced back
  await h.click("sx-stage-evaluate"); await h.waitId("wbe-section-cases", 20000); await sleep(600);
  await h.click("wbe-section-cases"); await h.waitId("wbe-case-Nominal", 20000);
  await h.click("wbe-case-Nominal"); await sleep(900);
  await h.click("wbe-history"); await h.waitId("sx-hist-count", 15000); await sleep(1200);
  let hist = await h.txt("sx-hist");
  check("A6 the trace runs from the question to the result", /Solved Rev1/.test(hist) && /saved Rev1/.test(hist) && /Asked:/.test(hist), hist.slice(0, 1500));
  await h.shot("s08-trace");
  await h.click("sx-hist-all"); await sleep(800);
  const id = await h.ev(`[...document.querySelectorAll('#sx-inspector [data-testid="sx-ev"]')].find(x=>/Refused propose_changes/.test(x.innerText))?.dataset.eventId||''`);
  await h.click(`#sx-inspector [data-event-id="${id}"] > button`); await sleep(900);
  const raw = await h.ev(`document.querySelector('#sx-inspector [data-event-id="${id}"]').innerText`);
  check("A6 the refused call keeps its original field", /reason_note/.test(raw) && /coarse first look/.test(raw), raw.slice(0, 1200));
  await h.shot("s09-refused-call");
  for (const [format, end] of [["json", "json"], ["markdown", "md"]]) {
    const out = (await e.post("history/export", { format, filter_text: "" })).data;
    writeFileSync(`${OUT}/decision-history.${end}`, out.text);
    check(`A6 the ${format} history holds no path and no lease`, !/AppData|[A-Z]:\\\\|"lease"/.test(out.text));
  }
  writeFileSync(`${OUT}/engineering-summary.md`, (await e.post("cases/export", { format: "markdown" })).data.text);
  writeFileSync(`${OUT}/design-cases.json`, (await e.post("cases/export", { format: "json" })).data.text);
  writeFileSync(`${OUT}/seen.json`, J({ key, runs }, null, 1));
  writeFileSync(`${OUT}/ui-trace.json`, J({ label: "Offline scripted assistant, real application and solver jobs. Test operator, not the owner.", steps: trace }, null, 1));
  check("the page fits the window", await h.fits());
} catch (err) {
  check("the assisted path finished", false, String(err?.stack || err));
  console.log("banner", await h.txt("sx-banner"), (await h.txt("#sx-right")).slice(0, 1200));
  await h.shot("error").catch(() => {});
}
finish(h);
