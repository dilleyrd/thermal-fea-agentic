// 3F correction (C1 to C3 of the independent review) on the page: a reading that only one run has,
// results that stop being valid while they are shared, and boundary sets with equal totals. The
// studies are solved by real local jobs (correction_studies.py) and imported here. The assistant is
// the offline script. Results are damaged only in this run's own studies folder.
// Usage: STUDIES=<folder> node correction.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { existsSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { BASE, OUT, ROOT, check, env, finish, serve, sleep, stopServer, tab } from "../wb3c/lib.mjs";
import { openNewDialog, post, upload, waitText } from "../wb3c/help_files.mjs";

env.THERMALFEA_OPERATOR = "Test operator";
const J = JSON.stringify;
let server = await serve();
const h = await tab();
const seen = {};
const newest = (title) => readdirSync(ROOT).map((d) => `${ROOT}/${d}`).filter((d) => existsSync(`${d}/study.json`) && doc(d).title === title).sort((a, b) => statSync(`${b}/study.json`).ctimeMs - statSync(`${a}/study.json`).ctimeMs)[0];
const doc = (dir) => JSON.parse(readFileSync(`${dir}/study.json`, "utf8"));
const count = (dir) => { const d = doc(dir); return [d.revisions.length, d.approvals.length, Object.keys(d.runs).length].join(); };
const setRun = async (which, id) => { await h.ev(`(()=>{const s=document.querySelectorAll('#sx-eval select')[${which}]; s.value=${J(id)}; s.dispatchEvent(new Event('change',{bubbles:true}))})()`); await sleep(1000); };

/** Import one solved study and compare its two runs; returns its folder and run ids. */
async function open(name) {
  await h.c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-create", 20000);
  await openNewDialog(h);
  await upload(h, `${process.env.STUDIES}/${name}.zip`);
  await waitText(h, "wbt-summary", "/./", 8000);
  await h.ev(`[...document.querySelectorAll('#sx-tool button')].find(x=>/editable copy/i.test(x.innerText)&&!x.disabled)?.setAttribute('data-import','')`);
  await h.click("[data-import]");
  // the page may still show the study of the part before: wait for this one
  const title = `Correction ${name}`;
  await h.wait(`[...document.querySelectorAll('header *')].some(e=>e.children.length===0&&e.textContent.trim()===${J(title)})`, 60000).catch(() => {});
  if (!(await waitText(h, "sx-rev", "/Rev2/", 60000))) throw new Error(`not opened: ${await h.txt("#sx-tool")}`);
  await sleep(500);
  const dir = newest(title), runs = Object.values(doc(dir).runs).sort((a, b) => a.revision - b.revision).map((r) => r.run_id);
  return { dir, runs, key: doc(dir).study_id };
}
async function compare(ids) {
  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-compare", 30000);
  await sleep(600);
  // Evaluate chooses a pair of its own when it has read the runs: choose until ours holds
  const now = () => h.ev(`[...document.querySelectorAll('#sx-eval select')].slice(0,2).map(s=>s.value).join()`);
  for (let i = 0; i < 5 && (await now()) !== ids.join(); i += 1) { await setRun(0, ids[0]); await setRun(1, ids[1]); }
  if ((await now()) !== ids.join()) throw new Error(`the pair was not chosen: ${await now()}`);
  await h.click("wbe-section-compare");
  await h.waitId("wbe-compare-convention", 20000);
  await sleep(300);
}
/** The Compare row of one load as the page writes it. */
const row = (label) => h.ev(`[...document.querySelectorAll('[data-testid="wbe-table-compare"] tr')].map(r=>[...r.cells].map(c=>c.innerText.trim())).find(r=>r[0]===${J(`Heat ${label}`)})||[]`);
async function keep(label) {
  await h.ev(`document.querySelectorAll('[data-chosen]').forEach(e=>e.removeAttribute('data-chosen')); [...document.querySelectorAll('[data-testid="wbe-keep"] button')].find(b=>b.innerText.trim()===${J(label)})?.setAttribute('data-chosen','')`);
  const n = (await h.replies("/api/study/plan")).length;
  await h.click("[data-chosen]");
  await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/plan')).length>${n}`, 15000);
  await sleep(500);
  return (await h.replies("/api/study/plan")).at(-1);
}
const card = async () => { await h.click("sx-tab-assistant"); await sleep(400); return h.txt("sx-plan-card"); };
const kept = (dir) => { try { return JSON.parse(readFileSync(`${dir}/plan.json`, "utf8")).observations; } catch { return []; } };

const wanted = (process.env.ONLY || "c3,names,c2,c1").split(",");
async function part(name, run) {
  if (!wanted.includes(name)) return;
  try { await run(); } catch (err) {
    await h.shot(`${name}-error`).catch(() => {});
    check(`${name}: the steps can be finished`, false, String(err?.message || err).slice(0, 600));
  }
}

await part("c3", async () => {
  const s = await open("segments");
  await compare(s.runs);
  const forth = await row("Heater");
  check("C3 both readings stay, and no difference is given for other segments", /W/.test(forth[1]) && /W/.test(forth[2]) && /^not given: it covers other boundary segments/.test(forth[3]) && !/ %$/.test(forth[4]), forth);
  check("C3 the unchanged load still has its difference", / W$/.test((await row("Sink"))[3]), await row("Sink"));
  await h.ev(`document.querySelector('[data-testid="wbe-keep"]').scrollIntoView({block:'center'})`);
  await h.shot("k01-segments");
  await keep("Heater");
  await compare([...s.runs].reverse());
  const back = await row("Heater");
  check("C3 the other order gives the same answer", back[1] === forth[2] && back[2] === forth[1] && back[3] === forth[3], back);
  const text = await card();
  check("C3 the kept reading withholds the difference too", /Heater [\d.]+ W → [\d.]+ W; no difference \(it covers other boundary segments/.test(text), text);
  await h.shot("k02-segments-kept");
  seen.c3 = { forth, back, kept: kept(s.dir).map((o) => o.values) };
});

await part("names", async () => {
  const s = await open("names");
  await compare(s.runs);
  const buttons = await h.ev(`[...document.querySelectorAll('[data-testid="wbe-keep"] button')].map(b=>b.innerText.trim())`);
  const cold = buttons.find((b) => /Hot side$/.test(b));
  const res = await keep(cold);
  const text = res.data.plan?.observations.map((o) => o.text).join(" | ") || res.data.error;
  check("C3 a name that passed to another load keeps the chosen row", res.status === 200 && /Hot side/.test(text) && /−13\.3333 W → −13\.3333 W/.test(text), { buttons, clicked: cold, text });
  await h.shot("k03-reused-name");
  seen.names = { buttons, clicked: cold, text };
});

await part("c2", async () => {
  const s = await open("joint");
  await compare(s.runs);
  await keep("Hot side");
  await h.click("sx-tab-assistant");
  const file = (() => { const walk = (d) => readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(`${d}/${e.name}`) : [`${d}/${e.name}`])); return walk(`${s.dir}/runs/${s.runs[1]}`).find((f) => f.endsWith(".h5")); })();
  const good = readFileSync(file);
  const allow = async () => {
    if (await h.vis("sx-revoke")) { await h.click("sx-revoke"); await sleep(500); }
    if (await h.ev(`!!document.querySelector('#sx-assistant [data-sx-act="fresh-chat"]')`)) { await h.click('#sx-assistant [data-sx-act="fresh-chat"]'); await sleep(400); }
    if (!(await h.ev(`document.querySelector('[data-testid="sx-grants"]')?.open`))) await h.click('[data-testid="sx-grants"] > summary');
    for (const id of ["sx-grant-plan", ...s.runs.map((r) => `sx-grant-run:${r}`)]) if (!(await h.ev(`document.querySelector(${J(`[data-testid="${id}"]`)}).checked`))) await h.click(id);
    await h.click("sx-allow");
    await h.waitId("sx-revoke", 15000);
  };
  const ask = async () => {
    const n = (await h.replies("/api/live/ask")).length;
    await h.type("sx-ask", "What did the hole change?", { leave: false });
    await h.click("sx-send");
    await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${n}`, 30000);
    await sleep(900);
    const r = (await h.replies("/api/live/ask")).at(-1), body = JSON.parse(r.body);
    const sent = J((await post(h, "../live/requests", { conversation_id: body.conversation_id, request_id: body.request_id })).data);
    return { status: r.status, code: r.data.error_code, error: r.data.error, number: /Kept reading[^"]*13\.3333 W → 13\.0362 W/.test(sent) };
  };
  for (const refresh of [false, true]) {
    const how = refresh ? "after a refresh" : "without a refresh";
    await allow();
    const first = await ask();
    check(`C2 a verified and shared reading is sent (${how})`, first.status === 200 && first.number, first);
    writeFileSync(file, good.subarray(0, good.length >> 1));
    try {
      if (refresh) {
        await h.click("sx-stage-define"); await h.click("sx-stage-evaluate"); await sleep(1500);
        await h.click("sx-tab-assistant"); await sleep(400);
        const ended = await h.txt("sx-chat-expired");
        check("C2 a refreshed page shows that the permission ended, and why", /stored results of Rev2 no longer pass verification/.test(ended), ended);
        const note = await h.txt("sx-plan-card");
        check("C2 after a refresh the reading has its warning too", /13\.0362 W/.test(note) && /Rev2 no longer pass verification\. Do not rely on this reading/.test(note), note);
        seen.c2_refresh = ended;
        if (!ended) seen.c2_after_refresh = await ask();
      } else {
        const next = await ask();
        check("C2 the next question sends nothing", next.status === 403 && !next.number, next);
        const ended = await h.txt("sx-chat-expired"), note = await h.txt("sx-plan-card");
        check("C2 the page gives the reason", /stored results of Rev2 no longer pass verification/.test(ended), ended);
        check("C2 the reading stays with its warning", /13\.0362 W/.test(note) && /Rev2 no longer pass verification\. Do not rely on this reading/.test(note), note);
        seen.c2 = { first, next, ended };
      }
      await h.shot(refresh ? "k05-invalid-after-refresh" : "k04-invalid-next-question");
    } finally { writeFileSync(file, good); }
    await h.c.send("Page.navigate", { url: `${BASE}/study.html?study=${s.key}` });
    await h.waitId("sx-tab-assistant", 20000);
    await sleep(800);
    if (await h.vis("sx-choice-take")) await h.click("sx-choice-take");
    await h.click("sx-tab-assistant");
    await sleep(500);
  }
  await allow();
  const again = await ask();
  check("C2 with the original file a new permission works", again.status === 200 && again.number, again);
  await h.shot("k06-restored");
});

await part("c1", async () => {
  const s = await open("vent"), before = count(s.dir);
  await compare(s.runs);
  const vent = await row("Vent");
  check("C1 Compare shows the absent side and its reason", /—|not/.test(vent[1]) && /−?43\.6/.test(vent[2].replace("-", "−")) && /^not given: the baseline has no heat flow/.test(vent[3]), vent);
  await h.ev(`document.querySelector('[data-testid="wbe-keep"]').scrollIntoView({block:'center'})`);
  const one = await keep("Vent");
  await h.shot("k07-one-sided-keep");
  check("C1 Keep answers without a failure", one.status === 200 && /Kept in the plan/.test(await h.txt("sx-banner")), [one.status, await h.txt("sx-banner")]);
  if (one.status === 200) { await compare([...s.runs].reverse()); await keep("Vent"); }
  seen.c1 = { row: vent, status: one.status, stored: kept(s.dir).map((o) => o.values) };
  check("C1 no revision, approval or job came from it", count(s.dir) === before, [before, count(s.dir)]);
  await stopServer(server);
  server = await serve();
  await h.c.send("Page.navigate", { url: `${BASE}/study.html?study=${s.key}` });
  const opened = await waitText(h, "sx-rev", "/Rev2/", 15000);
  check("C1 the study opens again after a restart", opened, await h.ev("document.body.innerText.slice(0,400)"));
  await sleep(500);
  if (!opened) { await h.shot("k08-after-restart"); return; }
  const text = await card();
  check("C1 both orders read as unavailable, with the reading that exists", /Vent not available → −43\.6286 W; no difference/.test(text) && /Vent −43\.6286 W → not available; no difference/.test(text), text);
  await h.shot("k08-after-restart");
  for (let i = 0; i < 2; i += 1) { await h.click('#sx-plan-card [data-sx-act="plan-remove"], [data-testid="sx-plan-card"] [data-sx-act="plan-remove"]'); await sleep(700); }
  check("C1 the entries can be removed", kept(s.dir).length === 0 && !/Vent/.test(await h.txt("sx-plan-card")), await h.txt("sx-plan-card"));
});
writeFileSync(`${OUT}/correction.json`, J(seen, null, 1));
await finish(h);
