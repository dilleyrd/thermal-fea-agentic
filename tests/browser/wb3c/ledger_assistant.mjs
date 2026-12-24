// UX-02, N09, N10 and the authority rules under faults: declined, once, revoked, late reply, lost
// save reply, failed write, takeover, a second process, and direct against assisted editing.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { BASE, CDP, OUT, PORT, REPO, ROOT, check, env, finish, serve, sleep, tab } from "./lib.mjs";

const TWO = "Create two adjoining 50 x 40 mm rectangles, 10 mm deep, each with k = 50 W/(m·K), 400 K at the left, 300 K at the right, insulated top and bottom, and contact conductance 1,000 W/(m²·K). Use a 5 mm global mesh.";
const HOLE = "Cut a hole with radius 5 mm at (43, 20) mm in the left part.";
const J = JSON.stringify;

await serve();
const a = await tab();
const tabs = [a];

const reply = async (h, route) => (await h.replies(route)).at(-1);
const waitText = (h, id, re, ms = 20000) => h.wait(`(()=>{const e=document.querySelector(${J(id.startsWith("#") ? id : `[data-testid="${id}"]`)}); return !!e&&${re}.test(e.innerText)})()`, ms);
async function ask(h, q) {
  if (!(await h.vis("sx-tab-assistant"))) await h.click("sx-stage-define");
  if (!(await h.vis("sx-ask"))) await h.click("sx-tab-assistant");
  const n = (await h.replies("/api/live/ask")).length;
  await h.type("sx-ask", q, { leave: false });
  await h.click("sx-send");
  if (!(await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${n}`, 60000))) throw new Error(`no answer: ${q}`);
  await sleep(500);
  return reply(h, "/api/live/ask");
}
async function fresh(h) {
  await h.click("sx-stage-define");
  if (!(await h.vis("sx-assistant"))) await h.click("sx-tab-assistant");
  if (await h.ev(`!!document.querySelector('#sx-assistant [data-sx-act="fresh-chat"]')`)) await h.click('#sx-assistant [data-sx-act="fresh-chat"]');
  await h.wait(`!document.querySelector('#sx-assistant [data-sx-act="fresh-chat"]')`, 30000);
  await sleep(300);
}
async function create(h, title) {
  // the page offers Studies by itself when no study is open; after that the button does
  if (!(await h.waitId("sx-create", 2500))) await h.click("sx-studies");
  await h.waitId("sx-create", 20000);
  await h.type("sx-new-title", title, { leave: false });
  await h.click("sx-create");
  await h.wait(`document.getElementById('sx-title')?.textContent===${J(title)}`, 20000);
  return h.ev(`new URL(location.href).searchParams.get('study')`);
}
/** Any study route with this tab's own lease. */
const post = (h, route, body) => h.ev(`(async()=>{const l=window.__got.filter(g=>g[1]===200&&g[3]&&g[3].lease&&g[3].study).at(-1)[3]; const b={study_handle:l.study.handle,lease:l.lease}; const t=(await (await fetch('/api/live/status')).json()).csrf_token;
  const r=await fetch('/api/study/${route}',{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':t},body:JSON.stringify({study_handle:b.study_handle,lease:b.lease,...${J(body)}})}); return {status:r.status,data:await r.json()}})()`);
/** The study on disk: what really happened, whatever the page says. */
const stored = (key) => {
  for (const d of readdirSync(ROOT)) {
    const f = `${ROOT}/${d}/study.json`;
    if (!existsSync(f)) continue;
    const j = JSON.parse(readFileSync(f, "utf8"));
    if (j.study_id === key) return { file: f, rev: Math.max(0, ...j.revisions.map((r) => r.revision)), approvals: j.approvals.length, journal: j.journal.length, jobs: Object.keys(j.runs).length };
  }
  return null;
};
const facts = (key) => { const { file, ...rest } = stored(key); return rest; };
const same = (x, y) => J(x) === J(y);
const saved = (h, n) => waitText(h, "sx-rev", `/Saved Rev${n}/`);
async function adopt(h) {
  if (!(await h.vis("sx-adopt"))) await h.click("sx-tab-assistant");
  await h.ev(`document.querySelectorAll('[data-newest]').forEach(e=>e.removeAttribute('data-newest')); [...document.querySelectorAll('[data-testid="sx-adopt"]')].at(-1)?.setAttribute('data-newest','')`);
  await h.click("[data-newest]"); // earlier proposals may still be offered above
  await h.waitId("sx-apply", 20000);
  await sleep(200);
}

async function discard() {
  await a.click("sx-discard");
  await a.click("sx-choice-discard");
  await waitText(a, "sx-draft", "/No unsaved/");
  await sleep(200);
}

try {
  await a.c.send("Page.navigate", { url: `${BASE}/study.html` });
  const key = await create(a, "Authority");
  const first = await ask(a, TWO);
  const operations = first.data.proposals[0].operations;
  check("C24 a proposal changes nothing by itself", facts(key).rev === 0 && facts(key).approvals === 0 && /No unsaved/.test(await a.txt("sx-draft")), [facts(key), await a.txt("sx-draft")]);
  await adopt(a);
  check("the adopted proposal is one undo step", (await reply(a, "/api/study/adopt")).data.native.undo.length === 1);
  await a.click("sx-apply");
  check("Rev1 saved by the owner", await saved(a, 1), await a.txt("sx-banner"));

  // ---- decline: nothing is granted and the page says so
  await fresh(a);
  await ask(a, HOLE);
  await a.click("sx-decline");
  await sleep(300);
  check("UX-02 decline is recorded and grants nothing", /declined/i.test(await a.txt("#sx-assistant")) && !(await a.vis("sx-allow-once")), await a.txt("sx-access-now"));
  await a.shot("a1-declined");
  const after = await ask(a, "What is in this model?");
  check("UX-02 after a decline the model stays unread", !(after.data.operations || []).some((o) => o.tool === "read_model" && o.outcome === "completed"), after.data.operations);

  // ---- allow within the revision, read, then revoke
  await fresh(a);
  await ask(a, HOLE);
  await a.click("sx-allow-request");
  check("UX-02 access within the revision is stated", await waitText(a, "sx-access-now", "/read the model of saved Rev1/"), await a.txt("sx-access-now"));
  const look = await ask(a, "What is in this model?");
  const again = await ask(a, "What is in this model?");
  check("UX-02 this access lasts for more than one question", [look, again].every((r) => r.data.operations?.[0]?.outcome === "completed"), again.data.operations);

  // ---- N09: a boundary selected by its position; N10: a library material copied by name
  const select = await ask(a, `scripted operations: ${J([{ op: "add_selection", name: "Top edges", target: { dim: 1, status: "exterior", y: [40, 40], unit: "mm" } }])}`);
  check("N09 the proposal names the boundaries it found", select.data.proposals?.[0]?.geometry_ok === true && !select.data.proposals[0].issues.some((i) => i.severity === "error"), select.data.proposals?.[0]?.issues);
  await adopt(a);
  const chosen = await a.ev(`[...document.querySelectorAll('.wbp-row')].map(r=>r.innerText.replace(/\\n/g,' ')).find(t=>t.includes('Top edges'))`);
  check("N09 two boundaries at y = 40 mm are selected", /2 boundaries/.test(chosen), chosen);
  await discard();
  const none = await ask(a, `scripted operations: ${J([{ op: "add_selection", name: "Nowhere", target: { dim: 1, x: [500, 600], unit: "mm" } }])}`);
  check("N09 an empty match is refused, not saved empty", !none.data.proposals?.length && /nothing in the geometry matches/.test(none.data.text), none.data.text);
  const copper = await ask(a, `scripted operations: ${J([{ op: "edit_part", part: "Left part", fields: { material: "Copper (pure)" } }])}`);
  check("N10 the proposal copies the library material", copper.data.proposals?.length === 1 && /library/i.test(J(copper.data.proposals[0])), J(copper.data).slice(0, 700));
  await adopt(a);
  const part = await post(a, "model/object", { address: "material:Copper (pure)" });
  check("N10 the material is in the model with its library values", part.status === 200 && /builtin/.test(J(part.data.source)), part.data.source);
  await a.shot("a2-library-proposal");
  await discard();
  await a.click("sx-stage-define");
  await a.click("sx-tab-assistant");

  // ---- a reply that arrives after its permission ended
  await a.hold("/api/live/ask");
  await a.type("sx-ask", "What is in this model?", { leave: false });
  await a.click("sx-send");
  await a.held();
  await a.click("sx-revoke");
  await sleep(500);
  await a.release();
  await sleep(700);
  check("UX-02 a late reply is marked and offers nothing to adopt", (await a.vis("sx-late")) && !(await a.vis("sx-adopt")), (await a.txt("#sx-assistant")).slice(-600));
  check("UX-02 access has ended", /no access|not read|ended|nothing granted/i.test(await a.txt("#sx-assistant")), await a.txt("sx-access-now"));
  await a.shot("a3-late");
  check("authority: none of this changed the study", same(facts(key), { rev: 1, approvals: 1, journal: 1, jobs: 0 }), facts(key));

  // ---- unfinished text stays with its object across a selection change and an assistant turn
  await a.click("sx-stage-define");
  await a.click('.wbp-row[data-id="material:Solid"]');
  await a.waitId("wbp-field-k");
  await a.type("wbp-field-k", "5e", { leave: false });
  await a.click('.wbp-row[data-id="material:Solid"] ~ .wbp-row, .wbp-row[data-id^="part:"]');
  await sleep(300);
  await a.click("sx-stage-define");
  if (!(await a.vis("sx-assistant"))) await a.click("sx-tab-assistant");
  await a.hold("/api/live/export"); // the old session's record is still being kept
  await a.click('#sx-assistant [data-sx-act="fresh-chat"]');
  await a.held();
  await a.type("sx-ask", "Typed early", { leave: false });
  await a.release();
  await fresh(a);
  check("UX-02 a question typed while a new session starts is kept and can be sent", (await a.ev(`document.getElementById("sx-ask").value`)) === "Typed early" && (await a.ev(`!document.querySelector('[data-testid="sx-send"]').disabled`)), await a.ev(`document.getElementById("sx-ask").value`));
  await ask(a, "What can you do?");
  await a.click('.wbp-row[data-id="material:Solid"]');
  if (!(await a.vis("wbp-field-k"))) await a.click("sx-tab-properties");
  await a.waitId("wbp-field-k");
  const kept = await a.ev(`document.querySelector('[data-testid="wbp-field-k"]').value`);
  check("UX-01 unfinished text is still there after another selection and an assistant turn", kept === "5e", kept);
  const held = (await a.replies("/api/study/model/edit")).at(-1).data.model;
  const row = held.issues.filter((i) => i.address === "material:Solid");
  check("UX-01 the unfinished value is an error of its object, not a number in the model", row.some((i) => i.severity === "error" && /onductivity.*5e/.test(i.message)) && !JSON.stringify(held.tree).includes("5e "), row);
  await a.type("wbp-field-k", "50");
  await sleep(300);

  // ---- a review that arrives late does not replace a newer edit
  await a.click("sx-stage-define");
  const material = '.wbp-row[data-id="material:Solid"]';
  await a.click(material);
  await a.waitId("wbp-field-k");
  await a.type("wbp-field-k", "60");
  await waitText(a, "sx-draft", "/Unsaved/");
  await a.hold("/api/study/model/review");
  await a.click("sx-stage-review"); // Review builds the review of the draft
  await a.held();
  await a.click("sx-undo");
  await a.release();
  await sleep(900);
  check("a delayed review is not offered for a draft that changed", !(await a.vis("sx-apply")) && /No unsaved/.test(await a.txt("sx-draft")), [await a.txt("sx-draft"), await a.txt("#sx-right")]);

  // ---- the reply to a save is lost
  const change = async (k) => {
    await a.click("sx-stage-define");
    await a.click(material);
    await a.waitId("wbp-field-k");
    await a.type("wbp-field-k", String(k));
    await waitText(a, "sx-draft", "/Unsaved/");
    await a.click("sx-stage-review");
    await a.waitId("sx-apply", 20000);
  };
  await change(60);
  await a.hold("/api/study/apply", "lost");
  await a.click("sx-apply");
  check("lost reply: the page says the outcome is unknown", await a.waitId("sx-save-status", 20000), await a.txt("sx-banner"));
  if (await a.ev(`!!document.querySelector('[data-testid="sx-banner"] button[data-sx-act="dismiss"], #sx-banner-close')`)) await a.click('[data-testid="sx-banner"] button[data-sx-act="dismiss"], #sx-banner-close');
  await sleep(300);
  check("lost reply: Check save status survives the banner", await a.vis("sx-save-status"));
  await a.shot("a4-unknown-save");
  await a.click("sx-save-status");
  check("lost reply: one save, confirmed as Rev2", (await saved(a, 2)) && same(facts(key), { rev: 2, approvals: 2, journal: 2, jobs: 0 }), facts(key));

  // ---- the disk refuses the write
  await change(70);
  const file = stored(key).file.replaceAll("/", "\\");
  spawnSync("attrib", ["+R", file]);
  await a.click("sx-apply");
  await waitText(a, "sx-banner", "/could not be saved/");
  const failed = await a.txt("sx-banner");
  await a.shot("a5-failed-write");
  check("failed write: nothing is reported as saved", /Saved Rev2/.test(await a.txt("sx-rev")) && facts(key).rev === 2 && failed.length > 10, [failed, facts(key)]);
  spawnSync("attrib", ["-R", file]);
  check("failed write: the page asks to reconcile first", await a.vis("sx-reconcile"));
  await a.click("sx-reconcile");
  check("failed write: the draft is offered again", await a.waitId("sx-recover-continue", 20000), await a.txt("#sx-right"));
  await a.click("sx-recover-continue");
  await waitText(a, "sx-draft", "/Unsaved/");
  await a.click("sx-stage-review");
  await a.click("sx-apply");
  check("failed write: the draft was kept and saves once afterwards", (await saved(a, 3)) && facts(key).rev === 3 && facts(key).journal === 3, [await a.txt("sx-banner"), facts(key)]);

  // ---- another tab takes the study over
  await change(80);
  const b = await tab({ name: "chrome-b", port: CDP + 5 });
  tabs.push(b);
  await b.c.send("Page.navigate", { url: `${BASE}/study.html` });
  await b.click(`sx-open-${key}`);
  await b.waitId("sx-choice-transfer", 20000);
  const warning = await b.ev(`document.getElementById('sx-confirm').innerText`);
  check("takeover: the consequence is stated first", /Authority/.test(warning) && /save|unsaved/i.test(warning), warning);
  await b.shot("a6-takeover");
  await b.click("sx-choice-transfer");
  check("takeover: the second tab holds the study", await saved(b, 3), await b.txt("sx-banner"));
  await a.click("sx-apply");
  check("takeover: the first tab can no longer save", (await a.waitId("sx-lease-lost", 20000)) && facts(key).rev === 3, [await a.txt("sx-banner"), facts(key)]);
  await a.shot("a7-lost-lease");
  check("takeover: the way back is offered", await a.vis("sx-retake"));

  // ---- a second Workbench process on the same folder
  const other = PORT + 5;
  const p = spawn(`${REPO}/.venv/Scripts/python.exe`, ["-m", "thermalfea.study.workbench", "--help"], { env });
  let help = "";
  p.stdout.on("data", (d) => { help += d; });
  await new Promise((r) => p.on("exit", r));
  writeFileSync(`${OUT}/workbench-help.txt`, help);
  const second = spawn("powershell", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", `${REPO}/scripts/workbench.ps1`, "-StudiesRoot", ROOT, "-Port", String(other), "-NoOpen"], { env, stdio: "ignore" });
  try {
    for (let i = 0; i < 300; i += 1) { if (await fetch(`http://127.0.0.1:${other}/api/live/status`).then((r) => r.ok, () => false)) break; await sleep(100); }
    const token = (await (await fetch(`http://127.0.0.1:${other}/api/live/status`)).json()).csrf_token;
    const send = async (route, body) => { const r = await fetch(`http://127.0.0.1:${other}/api/study/${route}`, { method: "POST", headers: { "Content-Type": "application/json", "X-ThermalFEA-Token": token }, body: J(body) }); return { status: r.status, data: await r.json() }; };
    await a.c.send("Page.navigate", { url: `http://127.0.0.1:${other}/study.html` });
    await a.waitId("sx-create", 20000);
    const row = await a.ev(`document.querySelector('[data-testid="sx-study-${key}"]').innerText`);
    check("second process: the list says another program holds the study", /another|other/i.test(row), row);
    await a.shot("a8-second-process");
    const refused = await send("reopen", { study_key: key, take_over: true });
    check("second process: opening is refused and nothing changes", refused.status === 409 && refused.data.error_code === "study_locked" && facts(key).rev === 3, refused.data);
  } finally {
    spawnSync("taskkill", ["/pid", String(second.pid), "/t", "/f"], { stdio: "ignore" });
  }

  // ---- the same operations entered directly give the same model and the same heat
  const direct = await create(b, "Direct");
  const done = await post(b, "model/edit", { draft_seq: 1000, label: "Two parts", operations });
  check("equivalence: the direct route accepts the same operations", done.status === 200, done.data.error);
  await b.c.send("Page.reload");
  await waitText(b, "sx-draft", "/Unsaved/");
  await b.click("sx-stage-review");
  await b.waitId("sx-apply", 20000);
  await b.click("sx-apply");
  await saved(b, 1);
  const strip = (m) => m.tree.groups.flatMap((g) => g.children.map((x) => [g.label, x.label, x.summary]));
  const mine = strip((await post(b, "model", { which: "saved" })).data.model);
  const assisted = await create(b, "Assisted");
  await fresh(b);
  await ask(b, TWO);
  await adopt(b);
  await b.click("sx-apply");
  await saved(b, 1);
  const theirs = strip((await post(b, "model", { which: "saved" })).data.model);
  check("equivalence: direct and assisted editing give the same objects and values", same(mine, theirs) && mine.length > 8, { mine, theirs });
  writeFileSync(`${OUT}/equivalence.json`, J({ operations, mine, theirs, direct, assisted }));
  check("the page does not scroll", await b.fits());
} catch (e) {
  console.log("ERROR", e.message, "\nbanner:", await a.txt("sx-banner"), "\nright:", (await a.txt("#sx-right")).slice(0, 900));
  for (const [i, t] of tabs.entries()) { await t.shot(`error-${i}`); console.log(`refused ${i}:`, J(await t.refused()).slice(0, 900)); }
  check(`ledger_assistant: ${e.message}`, false);
}
finish(a);
