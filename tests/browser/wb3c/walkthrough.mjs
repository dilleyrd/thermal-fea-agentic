// The owner walkthrough of 3C: two parts, a contact, a drilled and refined part, with the scripted
// offline assistant, real services, real Gmsh meshes and real workers. See README.md for arguments.
import { writeFileSync } from "node:fs";
import { BASE, OUT, check, finish, serve, sleep, stopServer, tab } from "./lib.mjs";

const TWO = "Create two adjoining 50 x 40 mm rectangles, 10 mm deep, each with k = 50 W/(m·K), 400 K at the left, 300 K at the right, insulated top and bottom, and contact conductance 1,000 W/(m²·K). Use a 5 mm global mesh.";
const HOLE = "Cut a hole with radius 5 mm at (43, 20) mm in the left part.";
const FINE = "In the left part use a target of 2 mm and refine toward 0.25 mm near the rim.";
const Q1 = 100 / 7.5; // W: 2.5 K/W in each solid and in the contact, A = 0.0004 m2
const near = (a, b, tol) => Math.abs(a - b) <= tol;

let server = await serve();
const h = await tab();
const { c } = h;
await c.send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: OUT.replaceAll("/", "\\"), eventsEnabled: true });
const trace = []; // who decided, proposed, allowed, computed
const note = (who, what) => trace.push({ who, what });
const reply = async (route) => (await h.replies(route)).at(-1);
const count = async (route) => (await h.replies(route)).length;
const waitText = (id, re, ms = 20000) => h.wait(`(()=>{const e=document.querySelector(${JSON.stringify(id.startsWith("#") ? id : `[data-testid="${id}"]`)}); return !!e&&${re}.test(e.innerText)})()`, ms);

/** The assistant tab: ask, wait for the answer, return its server record. */
async function ask(q) {
  if (!(await h.vis("sx-ask"))) await h.click("sx-tab-assistant");
  const n = await count("/api/live/ask");
  await h.type("sx-ask", q, { leave: false });
  await h.click("sx-send");
  if (!(await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${n}`, 60000))) throw new Error(`no answer: ${q}`);
  await sleep(500);
  const r = (await reply("/api/live/ask"));
  if (r.status !== 200) throw new Error(`ask refused: ${r.data.error}`);
  return r.data;
}
/** The assistant tab with a usable session: an ended one is replaced by the owner's button. */
async function freshSession() {
  if (!(await h.vis("sx-assistant"))) await h.click("sx-tab-assistant");
  if (await h.ev(`!!document.querySelector('#sx-assistant [data-sx-act="fresh-chat"]')`)) await h.click('#sx-assistant [data-sx-act="fresh-chat"]');
  await sleep(300);
}
async function openGrants() {
  if (!(await h.ev(`document.querySelector('[data-testid="sx-grants"]')?.open`))) await h.click('[data-testid="sx-grants"] > summary');
}
async function apply(rev) {
  await h.waitId("sx-apply", 20000);
  await h.click("sx-apply");
  if (!(await waitText("sx-rev", `/Saved Rev${rev}/`))) throw new Error(`Rev${rev} not saved: ${await h.txt("sx-banner")}`);
  note("owner", `approved and saved Rev${rev}`);
}
async function run(rev) {
  await h.click("sx-stage-solve");
  await h.waitId("sx-run", 20000);
  await h.click("sx-run");
  if (!(await waitText("sx-state", `/Rev${rev} solved/`, 90000))) throw new Error(`Rev${rev} not solved: ${await h.txt("#sx-right")}`);
  const id = (await reply("/api/study/run/submit")).data.run_id;
  note("owner", `authorized the run of Rev${rev}`);
  note("worker", `solved Rev${rev} as ${id}`);
  return id;
}
/** Stored numbers of a run, through the page's own authenticated reads. */
const read = async (route, body) => {
  await h.wait("window.__got.some(g=>g[2]&&/study_handle/.test(g[2])&&/lease/.test(g[2]))");
  const got = await h.ev(`(async()=>{const last=window.__got.filter(g=>g[2]&&/study_handle/.test(g[2])&&/lease/.test(g[2])).at(-1); const a=JSON.parse(last[2]); const t=(await (await fetch('/api/live/status')).json()).csrf_token;
    const r=await fetch('/api/study/${route}',{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':t},body:JSON.stringify({study_handle:a.study_handle,lease:a.lease,...${JSON.stringify(body)}})}); return {status:r.status,data:await r.json()}})()`);
  if (got.status !== 200) throw new Error(`${route}: ${got.data.error}`);
  return got.data.result ?? got.data;
};
const heat = async (id) => Object.fromEntries((await read("result/heat_flows", { run_id: id })).flows.map((f) => [f.name, f.value_W]));
const probe = async (id) => (await read("result/probe", { run_id: id, x_m: 0.08, y_m: 0.02, quantities: ["T"] }));
const sides = async (id) => Object.fromEntries((await read("result/contacts", { run_id: id })).contacts[0].sides.map((s) => [s.part_name, s.mean.value]));

try {
  await c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-create", 20000);
  await h.type("sx-new-title", "Drilled joint", { leave: false });
  await h.click("sx-create");
  await h.waitId("sx-start-assistant");
  check("W1 a blank study has no saved model and no solution", /Rev0/.test(await h.txt("sx-rev")) && /No solution/.test(await h.txt("sx-state")));

  // ---- 1: the assistant proposes two parts; nothing is shared and nothing is saved
  await h.click("sx-start-assistant");
  check("UX-02 the status says the assistant cannot see the study", /cannot see this study's data/.test(await h.txt("sx-access-now")), await h.txt("sx-access-now"));
  check("UX-02 the scripted assistant is named as offline", /Offline scripted assistant/.test(await h.txt("sx-scripted")));
  const first = await ask(TWO);
  note("assistant", first.proposals[0].purpose);
  check("W1 the assistant recorded one proposal of typed changes", first.proposals.length === 1 && first.proposals[0].tool === "propose_changes" && first.proposals[0].operations.length === 9, first.proposals[0]?.operations.map((o) => o.op));
  if (await h.vis("sx-adopt")) { await h.shot("w01-proposal"); await h.click("sx-adopt"); }
  await h.waitId("sx-review-card", 20000);
  await sleep(300);
  await h.shot("w02-review-proposed");
  check("W2 the review names the proposed 4 mm mesh", /4 mm/.test(await h.txt("sx-changes")), await h.txt("sx-changes"));
  check("W2 still saved Rev0", /Rev0/.test(await h.txt("sx-rev")));

  // ---- 2: the owner corrects 4 mm to 5 mm, then approves
  await h.click("sx-edit");
  await h.click("wbp-node-mesh:settings");
  await h.waitId("wbp-field-global_size");
  check("W2 the form shows the proposed value", (await h.ev(`document.querySelector('[data-testid="wbp-field-global_size"]').value`)) === "4");
  await h.type("wbp-field-global_size", 5);
  await waitText("sx-draft", "/Unsaved/");
  await sleep(500);
  note("owner", "corrected the mesh size from 4 mm to 5 mm");
  await h.click("sx-preview");
  await h.waitId("sx-corrections", 20000);
  check("W2 the review keeps the proposal apart from the owner's correction", /global/i.test(await h.txt("sx-corrections")) || /mesh/i.test(await h.txt("sx-corrections")), await h.txt("sx-corrections"));
  check("W2 the change now reads 5 mm", /5 mm/.test(await h.txt("sx-changes")) && !/4 mm/.test(await h.txt("sx-changes")), await h.txt("sx-changes"));
  await h.shot("w03-review-corrected");
  await apply(1);
  check("UX-02 saving did not start a solve", /Rev1 unsolved/.test(await h.txt("sx-state")), await h.txt("sx-state"));

  // ---- 3: the owner allows inspection and preparation only
  await h.click("sx-stage-inspect");
  await h.click("sx-tab-assistant");
  check("UX-02 saving ended the earlier session", /ended because Rev1 was saved/.test(await h.txt("#sx-assistant")));
  await freshSession();
  await openGrants();
  await h.click("sx-grant-mesh");
  await h.click("sx-grant-prepare");
  await sleep(200);
  check("UX-02 ticking a box grants nothing", /cannot see this study's data/.test(await h.txt("sx-access-now")) || !(await h.vis("sx-scope")), await h.txt("sx-access-now"));
  await h.click("sx-allow");
  await h.waitId("sx-revoke", 15000);
  note("owner", "allowed inspection mesh and run preparation for Rev1");
  check("UX-02 active access is stated in plain words", /generate the inspection mesh, prepare a run and read job status of saved Rev1/.test(await h.txt("sx-access-now")), await h.txt("sx-access-now"));
  await h.shot("w04-access");
  const meshed = await ask("Generate the mesh and tell me about its elements.");
  const op = meshed.operations[0];
  note("server", `allowed ${op.tool}: ${op.outcome}`);
  check("W2 the assistant got a real inspection mesh", op.tool === "generate_mesh" && op.outcome === "completed" && op.result.mesh.cells > 100 && op.result.mesh.families.T3 === op.result.mesh.cells, op.result?.mesh);
  const prep = await ask("Prepare the run.");
  check("W2 preparing started nothing", prep.operations[0].result.started === false && /Rev1 unsolved/.test(await h.txt("sx-state")) && (await count("/api/study/run/submit")) === 0);
  const no = await ask("What is the temperature at the interface?");
  check("UX-02 results are not readable without permission", !(no.operations || []).some((o) => o.outcome === "completed"), no.operations);
  note("server", "results were not available to the assistant");
  await h.shot("w05-prepared");
  const r1 = await run(1);

  // ---- hand calculation
  const q1 = await heat(r1), s1 = await sides(r1);
  check("W3 13.3333 W enters at the hot side", near(q1["Hot side"], Q1, 1e-8), q1);
  check("W3 the same heat leaves at the cold side", near(q1["Cold side"], -Q1, 1e-8), q1);
  check("W3 interface temperatures are 366.667 and 333.333 K", near(s1["Left part"], 400 - 100 / 3, 1e-6) && near(s1["Right part"], 300 + 100 / 3, 1e-6), s1);
  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-heat", 20000);
  await sleep(800);
  await h.click("wbe-section-heat");
  await sleep(700);
  const seen = (await h.txt("sx-lower")) + (await h.txt("sx-evaluate"));
  check("W3 the page shows the heat rates and both side temperatures", /13\.33/.test(seen) && /366\.6/.test(seen) && /333\.3/.test(seen), seen.slice(0, 500));
  await h.shot("w06-heat");

  // ---- 4: drill the left part; the assistant asks first
  await h.click("sx-stage-define");
  await freshSession();
  const want = await ask(HOLE);
  const req = want.operations.find((o) => o.tool === "request_access");
  check("UX-02 the assistant asks to read the model", !!req && req.result.need.join() === "model", want.operations);
  await h.waitId("sx-allow-once");
  const card = await h.ev(`[...document.querySelectorAll('[data-testid="sx-request"]')].at(-1).innerText`);
  check("UX-02 only the newest request can be answered", (await h.ev(`document.querySelectorAll('[data-testid="sx-allow-once"]').length`)) === 1);
  check("UX-02 the card states scope, destination, end and cost", /Read saved Rev1/.test(card) && /Nowhere: the offline scripted assistant/.test(card) && /Ends/i.test(card) && /Cost/i.test(card) && /nothing granted/.test(card), card);
  await h.shot("w07-request");
  await h.click("sx-allow-once");
  await waitText("sx-access-now", "/for one question only/");
  note("owner", "allowed reading the model once");
  check("UX-02 allow once is stated", /for one question only/.test(await h.txt("sx-access-now")), await h.txt("sx-access-now"));
  check("W5 the page says that the new session does not remember", /does not remember the messages above/.test(await h.txt("sx-new-session")));
  const drilled = await ask(HOLE);
  note("assistant", drilled.proposals[0].purpose);
  const later = await ask("What is in this model?");
  check("UX-02 once ends after the first question", later.operations.some((o) => o.error_code === "allowed_once" || o.outcome === "refused") && !later.operations.some((o) => o.outcome === "completed"), later.operations);
  note("server", "refused a second question under one-time access");
  await h.click("sx-adopt");
  await h.waitId("sx-review-card", 20000);
  await sleep(300);
  const review2 = await h.txt("sx-review-card");
  check("W4 the review reports the boundaries that changed", /hole|cut|rim|boundar|geometry/i.test(review2), review2);
  await h.shot("w08-drilled-review");
  const model = await read("model", { which: "draft" });
  const errors = model.model.issues.filter((i) => i.severity === "error");
  check("W4 loads and contact keep their targets", errors.length === 0, errors);
  const area = await read("model/object", { address: model.model.tree.groups.find((g) => g.address === "group:parts" || /parts/i.test(g.label)).children[0].address });
  writeFileSync(`${OUT}/left-part.json`, JSON.stringify(area, null, 1));
  await apply(2);
  await h.click("sx-stage-inspect");
  await h.click("sx-tab-mesh");
  await h.click("sx-generate-mesh");
  await h.waitId("sx-mesh-stats", 30000);
  await sleep(300);
  const coarse = (await reply("/api/study/mesh")).data.inspection.current.general;
  await h.shot("w09-global-only-mesh");
  const r2 = await run(2);

  // ---- 4b: part target and rim refinement on the same geometry
  await h.click("sx-stage-define");
  await freshSession();
  const fineAsk = await ask(FINE);
  if (fineAsk.operations.some((o) => o.tool === "request_access")) {
    await h.click("sx-allow-request");
    await waitText("sx-access-now", "/read the model of saved Rev2/");
    note("owner", "allowed reading the model within Rev2");
  }
  const fine = fineAsk.proposals.length ? fineAsk : await ask(`Refine: ${FINE}`);
  writeFileSync(`${OUT}/fine.json`, JSON.stringify(fine, null, 1));
  if (!fine.proposals.length) throw new Error(`no refinement proposal: ${fine.text}`);
  note("assistant", fine.proposals[0].purpose);
  await h.click("sx-adopt");
  await h.waitId("sx-apply", 20000);
  await h.shot("w10-refined-review");
  await apply(3);
  await h.click("sx-stage-inspect");
  await h.click("sx-tab-mesh");
  await h.click("sx-generate-mesh");
  await h.waitId("sx-mesh-stats", 30000);
  await sleep(300);
  const local = (await reply("/api/study/mesh")).data.inspection.current.general;
  await h.shot("w11-refined-mesh");
  const part = (g, name) => g.parts.find((p) => p.part === name);
  const rim = local.controlled_boundaries.find((b) => b.rule === "refinement");
  check("UX-04 global-only: both parts near 5 mm", near(part(coarse, "Left part").sides.median_m, 0.005, 0.0013) && near(part(coarse, "Right part").sides.median_m, 0.005, 0.0013), [part(coarse, "Left part").sides, part(coarse, "Right part").sides]);
  check("UX-04 the left part follows 2 mm, the right keeps 5 mm", part(local, "Left part").target_m === 0.002 && part(local, "Left part").sides.median_m < 0.0024 && near(part(local, "Right part").sides.max_m, 0.005, 0.0025), local.parts);
  check("UX-04 the rim is meshed at 0.25 mm", rim && rim.sides.max_m < 0.0003 && near(rim.segments, (2 * Math.PI * 5) / 0.25, 8), rim);
  check("UX-04 the statistics are readable on the page", /Left part/.test(await h.txt("sx-mesh-parts")) && /0\.25 mm/.test(await h.txt("sx-boundaries")), await h.txt("sx-boundaries"));
  const r3 = await run(3);

  // ---- 5: finer rim at unchanged geometry
  await h.click("sx-stage-define");
  await freshSession();
  let finer = await ask("Make the rim finer: 0.125 mm.");
  if (!finer.proposals.length) { await h.click("sx-allow-once"); await waitText("sx-access-now", "/for one question only/"); finer = await ask("Make the rim finer: 0.125 mm."); }
  note("assistant", finer.proposals[0].purpose);
  await h.click("sx-adopt");
  await h.waitId("sx-apply", 20000);
  check("W5 only the refinement changes", /0\.25 mm → 0\.125 mm/.test(await h.txt("sx-changes")) && !/geometry/i.test(await h.txt("sx-changes")), await h.txt("sx-changes"));
  await apply(4);
  const r4 = await run(4);
  const ids = [r1, r2, r3, r4], q = [], t80 = [], apart = [];
  for (const id of ids) {
    const f = await heat(id); q.push(f["Hot side"]);
    const p = await probe(id); t80.push(p.sides[0].values.temperature.value);
    const s = await sides(id); apart.push(s["Left part"] - s["Right part"]);
    check(`W5 heat balance of ${ids.indexOf(id) + 1}`, Math.abs(f["Hot side"] + f["Cold side"]) < 1e-6, f);
  }
  const table5 = { runs: ids, heat_W: q, T_80_20_K: t80.map(Number), difference_of_contact_side_means_K: apart,
    r2_minus_r1_W: q[1] - q[0], r3_minus_r2_W: q[2] - q[1], r4_minus_r3_W: q[3] - q[2],
    notes: ["the side means are area weighted; the local difference varies along the joint", "Rev2 minus Rev1 holds the hole and the coarse polygon that stands for it", "Rev3 minus Rev2 holds a finer hole outline and a smaller left part target", "Rev4 minus Rev3 is the last rim refinement only: a sensitivity, not an error bound"] };
  writeFileSync(`${OUT}/engineering.json`, JSON.stringify(table5, null, 1));
  console.log(JSON.stringify(table5));
  check("W5 the hole lowers the heat rate", q[1] < q[0] - 0.05, q);
  check("W5 further refinement changes less than the first refinement", Math.abs(q[3] - q[2]) < Math.abs(q[2] - q[1]), q);

  // ---- compare two runs, reverse them, and see the permission end
  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-contour", 20000);
  await sleep(800);
  const selects = await h.ev(`[...document.querySelectorAll('#sx-eval select')].slice(0,2).map(s=>s.dataset.testid)`);
  const setRun = async (which, id) => { await h.ev(`(()=>{const s=document.querySelector('[data-testid="${selects[which]}"]'); s.value=${JSON.stringify(id)}; s.dispatchEvent(new Event('change',{bubbles:true}))})()`); await sleep(1200); };
  // 3E: first the geometry change, r1 against r2, in its own permission
  await setRun(0, r1); await setRun(1, r2);
  await h.click("sx-tab-assistant");
  await freshSession();
  await openGrants();
  for (const id of [r1, r2]) await h.click(`sx-grant-run:${id}`);
  await h.click("sx-allow");
  await h.waitId("sx-revoke", 15000);
  note("owner", "allowed reading Rev1 (baseline) and Rev2 (comparison)");
  const drill = (await ask("Compare the two runs at (80, 20) mm.")).operations[0].result;
  check("W5 the assistant compared Rev1 with Rev2 and its difference equals the direct reading", drill.baseline.run_id === r1 && drill.comparison.run_id === r2 && near(drill.result.loads.find((x) => x.name === "Hot side").delta, q[1] - q[0], 1e-9), drill.result?.loads);
  check("W5 the assistant is told that the hole is what differs", drill.input_differences.some((x) => /^Added geometry step/.test(x)), drill.input_differences);
  await h.shot("w11b-compared-hole");
  await h.click("sx-tab-results");
  await sleep(300);
  await h.click("wbe-section-compare");
  await h.waitId("wbe-compare-inputs", 20000);
  const shownInputs = await h.txt("wbe-compare-inputs");
  check("W5 the page lists the same differences", drill.input_differences.every((x) => shownInputs.includes(x)), shownInputs);
  const named = await h.txt("wbe-compare-facts");
  check("W5 the comparison names both runs", /Baseline Rev1 .*comparison Rev2 /.test(named), named);
  await h.shot("w11c-compared-inputs");
  await h.click("wbe-section-contour");
  await sleep(300);
  await setRun(0, r3); await setRun(1, r4);
  await h.click("sx-tab-assistant");
  await freshSession();
  await openGrants();
  for (const id of [r3, r4]) await h.click(`sx-grant-run:${id}`);
  await h.shot("w12-compare-consent");
  await h.click("sx-allow");
  await h.waitId("sx-revoke", 15000);
  note("owner", "allowed reading Rev3 (baseline) and Rev4 (comparison)");
  check("UX-02 the order is stated", new RegExp("Rev3 .*baseline.*Rev4 .*comparison").test(await h.txt("sx-access-now")), await h.txt("sx-access-now"));
  const cmp = await ask("Compare the two runs at (80, 20) mm.");
  const got = cmp.operations[0].result;
  check("W5 the assistant compared exactly those stored runs", got.baseline.run_id === r3 && got.comparison.run_id === r4, [got.baseline, got.comparison]);
  const hot = got.result.loads.find((x) => x.name === "Hot side");
  check("W5 its difference equals the direct reading", near(hot.delta, q[3] - q[2], 1e-9), [hot, q[3] - q[2]]);
  check("W5 its reply shows the baseline value", cmp.text.includes(Number(q[2].toPrecision(6)).toString()), cmp.text);
  await h.shot("w13-compared");
  const rep = await ask("Prepare a report of this run.");
  check("W5 the assistant prepared the report for the owner to download", rep.operations[0].outcome === "prepared");
  await h.click("sx-assistant-export");
  await sleep(2500);
  await h.click("sx-tab-results");
  await sleep(300);
  await setRun(0, r4); await setRun(1, r3);
  await h.click("sx-tab-assistant");
  await waitText("#sx-assistant", "/changed in Compare/");
  check("UX-02 reversing the runs ends the permission", /runs or their order changed in Compare/.test(await h.txt("#sx-assistant")), (await h.txt("#sx-assistant")).slice(-400));
  note("server", "ended the access because the compared order changed");
  await h.shot("w14-expired");

  // ---- trace a change to its request and a number to its source
  await h.click("sx-inspector-btn");
  await sleep(500);
  await h.click("[data-testid=\"sx-insp-more\"] > summary");
  await sleep(700);
  const insp = await h.txt("sx-inspector");
  check("W5 the study's decisions list approvals and runs", (insp.match(/Accepted and saved/gi) || []).length === 4 && (insp.match(/Solve authorized/gi) || []).length === 4 && /owner changed Edit Global element size/i.test(insp), insp.slice(0, 700));
  await h.shot("w15-inspector");
  await h.click("sx-inspector-btn");
  await h.click("sx-tab-results");
  await sleep(300);
  await h.click("wbe-section-heat");
  await h.waitId("wbe-table-heat-flows", 20000);
  await h.click("wbe-run-ids");
  const facts = `${await h.txt("wbe-run-facts-0")}\n${await h.txt("wbe-heat-step")}\n${await h.txt("sx-lower")}\n${await h.ev(`document.querySelector(".wbe-ids")?.innerText||""`)}`;
  check("W5 a shown number names its revision, run, step and sign", /Rev4/.test(facts) && facts.includes(r4) && /step/i.test(facts) && /Hot side/.test(facts) && /Sign convention/.test(facts), facts);

  // ---- the conversations as the Inspector exports them (kept as evidence)
  // the page keeps the export of each session at the moment it ends; the last one is asked for here
  const last = await h.ev(`window.__got.filter(g=>g[0].endsWith('/api/live/authorize')&&g[3].conversation_id).at(-1)[3].conversation_id`);
  const exported = await h.ev(`(async()=>{const t=(await (await fetch('/api/live/status')).json()).csrf_token; await fetch('/api/live/export',{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':t},body:JSON.stringify({conversation_id:${JSON.stringify(last)},format:'json'})}); await new Promise(z=>setTimeout(z,300)); const by={}; for(const g of window.__got) if(g[0].endsWith('/api/live/export')&&g[1]===200&&g[3].export&&JSON.parse(g[2]).format==='json') by[JSON.parse(g[2]).conversation_id]=g[3].export; return Object.values(by)})()`);
  exported.forEach((doc, i) => writeFileSync(`${OUT}/inspector-${i + 1}.json`, JSON.stringify(doc, null, 1)));
  check("UX-02 the record of each assistant session is kept when it ends", exported.length >= 4 && exported.every((d) => d?.questions?.length), [exported.length, exported.map((d) => d?.questions?.length)]);
  const words = JSON.stringify(exported);
  check("UX-02 the exports hold no editing key, handle or local path", !/"(lease|study_handle|csrf_token)"\s*:\s*"/.test(words) && !/[A-Za-z]:\\\\/.test(words) && !words.includes(OUT), words.match(/"(lease|study_handle|csrf_token)".{0,40}|[A-Za-z]:\\\\.{0,40}/)?.[0]);

  // ---- close, restart, reopen: the same history and no new job
  const before = (await read("state", {})).runs.length;
  await h.click("sx-close");
  await h.waitId("sx-create", 20000);
  await stopServer(server);
  server = await serve();
  await c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.wait(`!!document.querySelector('[data-testid^="sx-open-"]')`, 20000);
  await h.click(await h.ev(`document.querySelector('[data-testid^="sx-open-"]').dataset.testid`));
  await waitText("sx-rev", "/Saved Rev4/");
  await waitText("sx-state", "/solved/");
  const after = await read("state", {});
  check("W5 reopening after a restart shows four solved runs and no new job", before === 4 && after.runs.length === 4 && /Rev4 solved/.test(await h.txt("sx-state")), [before, after.runs.length, await h.txt("sx-state")]);
  check("W5 the stored heat rate is unchanged", (await heat(r3))["Hot side"] === q[2]);
  await h.shot("w16-reopened");
  check("the page does not scroll", await h.fits());
  writeFileSync(`${OUT}/authority-trace.json`, JSON.stringify(trace, null, 1));
} catch (e) {
  console.log("ERROR", e.message);
  await h.shot("error");
  console.log("banner:", await h.txt("sx-banner"), "| right:", (await h.txt("#sx-right")).slice(0, 900));
  console.log("refused:", JSON.stringify(await h.refused()).slice(0, 1500));
  check(`walkthrough: ${e.message}`, false);
}
finish(h);
