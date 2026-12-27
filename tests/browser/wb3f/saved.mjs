// Kept comparisons of 7d78412 on the page: opened with their plan.json, checked again, shared.
// The assistant is the offline script. The folder in SAVED (saved_studies.py) is only copied.
// Usage: SAVED=<folder> node saved.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { cpSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { BASE, OUT, ROOT, check, env, finish, serve, sleep, stopServer, tab } from "../wb3c/lib.mjs";
import { post, waitText } from "../wb3c/help_files.mjs";

env.THERMALFEA_OPERATOR = "Test operator";
const J = JSON.stringify;
const name = readdirSync(process.env.SAVED).find((d) => d.endsWith(".tfstudy"));
cpSync(`${process.env.SAVED}/${name}`, `${ROOT}/${name}`, { recursive: true });
const plan = () => JSON.parse(readFileSync(`${ROOT}/${name}/plan.json`, "utf8"));
const study = () => JSON.parse(readFileSync(`${ROOT}/${name}/study.json`, "utf8"));
const count = () => { const d = study(); return [d.revisions.length, d.approvals.length, Object.keys(d.runs).length].join(); };
// the page writes 6 significant digits; the numbers are those of this folder, not of this file
const num = (v) => `${Number(v.toPrecision(6))}`.replace("-", "−");
const original = plan(), of = (load) => original.observations.find((o) => o.load.name === load);
const change = (load) => `change ${num(of(load).values.difference)} W`;
const pair = (load) => `${load} ${num(of(load).values.baseline)} W → ${num(of(load).values.comparison)} W`;
const ids = of("Heater").runs.map((r) => r.run_id), before = count();

let server = await serve();
const h = await tab();
const seen = { original: original.observations.map((o) => [o.load.name, o.values]) };
async function open() {
  await h.c.send("Page.navigate", { url: `${BASE}/study.html?study=${study().study_id}` });
  await waitText(h, "sx-rev", "/Rev2/", 30000);
  await sleep(800);
  if (await h.vis("sx-choice-take")) await h.click("sx-choice-take");
  await h.click("sx-tab-assistant");
  await sleep(500);
}
const card = () => h.txt("sx-plan-card");
async function share() {
  if (await h.vis("sx-revoke")) { await h.click("sx-revoke"); await sleep(500); }
  if (await h.ev(`!!document.querySelector('#sx-assistant [data-sx-act="fresh-chat"]')`)) { await h.click('#sx-assistant [data-sx-act="fresh-chat"]'); await sleep(400); }
  if (!(await h.ev(`document.querySelector('[data-testid="sx-grants"]')?.open`))) await h.click('[data-testid="sx-grants"] > summary');
  for (const id of ["sx-grant-plan", ...ids.map((r) => `sx-grant-run:${r}`)]) if (!(await h.ev(`document.querySelector(${J(`[data-testid="${id}"]`)}).checked`))) await h.click(id);
  await h.click("sx-allow");
  await h.waitId("sx-revoke", 15000);
  const n = (await h.replies("/api/live/ask")).length;
  await h.type("sx-ask", "What did the change of the heater do?", { leave: false });
  await h.click("sx-send");
  await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${n}`, 30000);
  await sleep(900);
  const body = JSON.parse((await h.replies("/api/live/ask")).at(-1).body);
  const sent = J((await post(h, "../live/requests", { conversation_id: body.conversation_id, request_id: body.request_id })).data);
  return [...new Set(sent.match(/Kept reading \(from ThermalFEA\): [^\\"]*/g) || [])];
}
/** Open in Evaluate from the entry, then Keep the same row again under Compare. */
async function again(load) {
  await h.click("sx-tab-assistant");
  await h.ev(`document.querySelectorAll('[data-go]').forEach(e=>e.removeAttribute('data-go')); [...document.querySelectorAll('[data-testid="sx-plan-reading"]')].find(e=>e.innerText.includes(${J(`at ${load} `)}))?.querySelector('[data-sx-act="plan-reading"]').setAttribute('data-go','')`);
  await h.click("[data-go]");
  await h.waitId("wbe-section-compare", 30000);
  await sleep(1500);
  await h.click("wbe-section-compare");
  await h.waitId("wbe-compare-convention", 20000);
  await sleep(500);
  const cells = await h.ev(`[...document.querySelectorAll('[data-testid="wbe-table-compare"] tr')].map(r=>[...r.cells].map(c=>c.innerText.trim())).find(r=>r[0]===${J(`Heat ${load}`)})||[]`);
  await h.ev(`document.querySelectorAll('[data-chosen]').forEach(e=>e.removeAttribute('data-chosen')); [...document.querySelectorAll('[data-testid="wbe-keep"] button')].find(b=>b.innerText.trim()===${J(load)})?.setAttribute('data-chosen','')`);
  const n = (await h.replies("/api/study/plan")).length;
  await h.click("[data-chosen]");
  await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/plan')).length>${n}`, 15000);
  await sleep(500);
  await h.click("sx-tab-assistant");
  return cells;
}

try {
  await open();
  const first = await card();
  check("both readings of each pair stay, without the old change", [pair("Heater"), pair("Sink")].every((x) => first.includes(x)) && !first.includes(", change ") && /no difference \(calculated under earlier comparison rules/.test(first), first);
  check("the card says how to check them", /made under earlier rules.*Open in Evaluate and keep the load again under Compare/.test(first), first);
  check("opening the study did not rewrite its plan", J(plan()) === J(original));
  await h.shot("s01-reopened");
  seen.first = first;
  seen.sent_before_check = await share();
  check("no unchecked comparison is sent", seen.sent_before_check.length === 0, seen.sent_before_check);
  await h.shot("s02-shared-unchecked");

  const heater = await again("Heater");
  check("Evaluate and the plan give the same answer for the heater", /^not given: it covers other boundary segments/.test(heater[3]) && (await card()).includes(`${pair("Heater")}; no difference (it covers other boundary segments`), [heater, await card()]);
  const sink = await again("Sink");
  const text = await card();
  check("the valid comparison has its change again", / W$/.test(sink[3]) && text.includes(`${pair("Sink")}, ${change("Sink")}`) && !/made under earlier rules/.test(text), [sink, text]);
  check("two entries, no copy", plan().observations.length === 2, plan().observations.map((o) => o.load.name));
  await h.shot("s03-checked");
  const stored = J(plan());
  await again("Sink");
  check("keeping it a second time changes nothing", J(plan()) === stored);
  check("the original entries stay in the history of the plan", J(plan().history.slice(0, original.history.length)) === J(original.history));
  check("no revision, approval or job came from it", count() === before, [before, count()]);
  seen.sent_after_check = await share();
  check("the request has the checked change and not the unsupported one", seen.sent_after_check.some((x) => x.includes(change("Sink"))) && seen.sent_after_check.some((x) => /Heater .*other boundary segments/.test(x)) && !J(seen.sent_after_check).includes(`${pair("Heater")}, change`), seen.sent_after_check);

  await stopServer(server);
  server = await serve();
  await open();
  const after = await card();
  check("the same after a restart", after.includes(`${pair("Sink")}, ${change("Sink")}`) && /Heater .*other boundary segments/.test(after) && !/made under earlier rules/.test(after), after);
  await h.shot("s04-after-restart");
} catch (err) {
  await h.shot("saved-error").catch(() => {});
  check("the steps can be finished", false, String(err?.message || err).slice(0, 600));
}
writeFileSync(`${OUT}/saved.json`, J(seen, null, 1));
await finish(h);
