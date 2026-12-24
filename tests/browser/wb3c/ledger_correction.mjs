// 3C correction in a real browser: stored steps that disagree (R1), the owner's solve limits (R2)
// and load groups (R3, ledger row C26). Damage is written to disposable run files only.
// Usage: node tests/browser/wb3c/ledger_correction.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { spawnSync } from "node:child_process";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { OUT, REPO, ROOT, check, env, serve, sleep, tab } from "./lib.mjs";
import { BASE_MODEL, EDGES, PARTS, Q, physics, rel, sections } from "./help_physics.mjs";

const J = JSON.stringify;
await serve();
const p = physics(await tab());
await p.start();
const read = async (route, body) => (await p.post(route, body)).data;
const state = () => read("state", {});
const thick = { rho: Q(8000, "kg/m^3"), cp: Q(500, "J/(kg K)") };
const HOT = { op: "add_load", kind: "fixed_temperature", name: "Hot side", target: "West", fields: { T: Q(400, "K") } };
const COLD = { op: "add_load", kind: "fixed_temperature", name: "Cold side", target: "East", fields: { T: Q(300, "K") } };
const transient = (end, dt) => [{ op: "edit_material", material: "Solid", fields: thick },
  { op: "set_analysis", fields: { kind: "transient", end_time: Q(end, "s"), auto_timestep: false, initial_dt: Q(dt, "s") } }, { op: "set_initial", kind: "uniform", value: Q(300, "K") }];
const files = () => readdirSync(ROOT, { recursive: true }).map(String).filter((f) => f.endsWith("case.tfea.h5")).map((f) => `${ROOT}/${f.replaceAll("\\", "/")}`);
const fileOf = (rid) => files().find((f) => f.includes(rid));
/** Change one stored dataset of a disposable run file with h5py. */
function damage(file, code) {
  const r = spawnSync(`${REPO}/.venv/Scripts/python.exe`, ["-c", `import h5py,sys\nwith h5py.File(sys.argv[1],'r+') as f:\n ${code}`, file], { env, encoding: "utf8" });
  if (r.status !== 0) throw new Error(r.stderr);
}
const evidence = async (rid) => (await state()).runs.find((r) => r.run_id === rid);

/* ---------------------------------------------------------------- R1 */
async function histories() {
  await p.newStudy("Histories");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, HOT, COLD, ...transient(5, 1)]);
  await p.solve(1);
  const rid = (await state()).runs[0].run_id, file = fileOf(rid), good = readFileSync(file);
  let e = await p.section("heat", "history");
  check("R1 intact: the energy chart holds six steps for six times", /Rev1 solved/.test(await p.txt("sx-state")) && (await evidence(rid)).evidence === "verified" && e.data.times.length === 6 && e.data.series.every((x) => x.values.length === 6), e.text.slice(0, 300));
  await p.shot("R1-1-intact");
  const cases = [["steps/energy", "d=f['steps/energy']; d.resize((5,d.shape[1]))", /steps\/energy holds 5 step\(s\), 6 expected/],
    ["steps/time", "d=f['steps/time']; v=d[-1]; d.resize((5,)); d[-1]=v", /steps\/time holds 5 step\(s\), 6 expected/],
    ["reactions/0", "d=f['reactions/0']; d.resize((5,))", /reactions\/0 \(.*\) holds 5 step\(s\), 6 expected/]];
  for (const [name, code, said] of cases) {
    damage(file, code);
    const run = await evidence(rid);
    check(`R1 ${name} one row short is refused, naming dataset and counts`, run.evidence === "invalid" && said.test(J(run.evidence_problems)), run.evidence_problems);
    await p.reload();
    await p.click("sx-stage-evaluate");
    await p.wait(`!!document.querySelector('[data-testid="sx-excluded"]')`, 15000);
    const page = await p.ev(`document.querySelector('[data-testid="sx-excluded"]')?.textContent||''`), chart = await p.ev(`document.querySelectorAll('#sx-evaluate svg path, #sx-lower svg path').length`);
    check(`R1 ${name}: Evaluate says why and draws no chart`, said.test(page) && chart === 0, { page: page.slice(0, 500), chart });
    if (name === "steps/energy") { if (await p.vis("sx-excluded")) await p.click('[data-testid="sx-excluded"] > summary'); await p.shot("R1-2-refused"); }
    await p.click("sx-stage-solve");
    await sleep(700);
    const jobs = (await p.replies("/api/study/run/submit")).length;
    check(`R1 ${name}: nothing is repaired or solved again by itself`, !/solves this revision/.test(await p.txt("sx-solve")) && !(await p.ev(`!!document.querySelector('[data-testid="sx-run"]:not([disabled])')`)) && (await state()).runs.length === 1 && jobs >= 0, (await p.txt("sx-solve")).slice(0, 400));
    writeFileSync(file, good);
  }
  await p.reload();
  await p.click("sx-stage-evaluate");
  await p.waitId("wbe-section-heat", 20000);
  e = await p.section("heat", "history");
  check("R1 with the original bytes back the run is verified again", (await evidence(rid)).evidence === "verified" && /Rev1 solved/.test(await p.txt("sx-state")), await p.txt("sx-state"));
  await p.shot("R1-3-restored");
}

/* ---------------------------------------------------------------- R2 */
const card = () => p.txt("sx-limits");
const cell = async (key) => (await p.ev(`[...document.querySelectorAll('[data-testid="sx-limit-${key}"] td')].map(e=>e.innerText)`));
async function setLimits(values, save = true) {
  await p.click("sx-limits-edit");
  for (const [k, v] of Object.entries(values)) await p.type(`sx-limit-in-${k}`, v, { leave: false });
  if (save) { await p.click("sx-limits-save"); await sleep(700); }
}
const ended = (n) => p.wait(`(()=>{const l=window.__got.filter(g=>g[3]&&g[3].jobs&&g[3].jobs.job); const j=l.at(-1)?.[3].jobs; return !!j&&j.job.final&&!j.active&&j.attempts.length===${n}})()`, 90000);
const budget = () => readdirSync(ROOT, { recursive: true }).map(String).filter((f) => f.endsWith("study.json")).map((f) => JSON.parse(readFileSync(`${ROOT}/${f}`, "utf8").replace(/\bNaN\b/g, "null"))).find((d) => d.title === "Limits");

async function limits() {
  await p.newStudy("Limits");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, HOT, COLD, { op: "set_mesh", fields: { global_size: Q(2, "mm") } }, ...transient(500, 0.5)]);
  await p.click("sx-preview");
  await p.click("sx-apply");
  await p.wait(`/Saved Rev1/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`);
  await p.click("sx-stage-solve");
  await p.waitId("sx-run", 30000);
  check("R2 Solve shows limit, used and left for attempts, study time and one job", J(await cell("solve_attempts")) === J(["12", "0", "12"]) && /^30 min\s+1,800 s/.test((await cell("wall_time_s"))[2]) && /^10 min\s+600 s/.test((await cell("job_wall_time_s"))[0]), await card());
  await p.shot("R2-1-limits");
  await setLimits({ solve_attempts: "0" });
  check("R2 a limit out of range is refused under the form and keeps what was typed", /Solve attempts: enter a number from 1 to 1,000/.test(await p.txt("sx-limit-error")) && (await p.value("sx-limit-in-solve_attempts")) === "0", await card());
  await p.click("sx-limits-cancel");
  await setLimits({ solve_attempts: "1", job_wall_time_s: "1.5" });
  await p.wait(`/limited to 1\\.5 s/.test(document.querySelector('[data-testid="sx-plan-ready"]')?.innerText||'')`);
  check("R2 the run is described again under the new limits and nothing started", /limited to 1\.5 s\. 1 attempt/.test(await p.txt("sx-plan-ready")) && (await state()).runs.length === 0, await p.txt("sx-solve"));
  await p.click("sx-run");
  await ended(1);
  await sleep(700);
  const job = (await state()).jobs.job;
  check("R2 the job stopped at its limit and says so", job.phase === "timeout" && /1\.5 s exceeded/.test(job.reason), job);
  const used = budget().budget.used;
  check("R2 the stopped job's time and attempt count as used", used.solve_attempts === 1 && used.wall_time_s >= 1.5, used);
  check("R2 an exhausted study says what is used up and Run is disabled", /used all 1 solve attempts/.test(await p.txt("sx-solve")) && !(await p.ev(`!!document.querySelector('[data-testid="sx-run"]:not([disabled])')`)), await p.txt("sx-solve"));
  await p.shot("R2-2-exhausted");
  await sleep(1200);
  check("R2 it stays blocked: no job by itself", (await state()).runs.length === 1);
  await p.click("sx-limits-open"); // the way out stands beside the reason
  await p.type("sx-limit-in-solve_attempts", "4", { leave: false });
  await p.type("sx-limit-in-job_wall_time_s", "120", { leave: false });
  await p.shot("R2-3-form");
  await p.click("sx-limits-save");
  await p.waitId("sx-run", 15000);
  check("R2 after the owner set higher limits the page offers a run; the used time is kept", /limited to 2 min \(120 s\)\. 3 attempts remain/.test(await p.txt("sx-plan-ready")) && (await state()).runs.length === 1 && budget().budget.used.solve_attempts === 1, await p.txt("sx-solve"));
  await p.ev(`(()=>{const b=document.querySelector('[data-testid="sx-run"]'); b.click(); b.click(); return 1})()`); // two quick presses
  await ended(2);
  await p.wait(`/Rev1 solved/.test(document.querySelector('[data-testid="sx-state"]').innerText)`, 30000);
  check("R2 the newly authorized job started once and is verified", (await state()).runs.length === 2 && /Rev1 solved/.test(await p.txt("sx-state")), (await state()).runs.map((r) => r.lifecycle));
  await p.shot("R2-4-solved");
  const events = budget().history.filter((h) => h.kind === "budget_limits");
  check("R2 old and new values are recorded with their channel", events.length === 2 && events[1].previous.solve_attempts === 1 && events[1].limits.solve_attempts === 4 && events.every((e) => e.channel === "workbench"), events);
  const line = (await state()).timeline.filter((x) => x.event === "limits_changed").map((x) => x.limits);
  check("R2 the study history lists both changes", line.length === 2, line);
  // another tab's change: the form was opened under earlier limits
  await p.click("sx-limits-edit");
  const a = (await state()).jobs.allowance, seen = Object.fromEntries(["solve_attempts", "wall_time_s", "job_wall_time_s"].map((k) => [k, a[k].limit]));
  await p.post("run/limits", { limits: { ...seen, solve_attempts: 6 }, seen });
  await p.type("sx-limit-in-solve_attempts", "9", { leave: false });
  await p.click("sx-limits-save");
  await sleep(600);
  check("R2 limits changed elsewhere are not overwritten unseen", /changed since they were shown/.test(await p.txt("sx-limit-error")) && (await state()).jobs.allowance.solve_attempts.limit === 6, await card());
  await p.click("sx-limits-cancel");
}

/* ---------------------------------------------------------------- R3 */
const FLUX = (name, y) => ({ op: "add_load", kind: "heat_flux", name, target: { dim: 1, status: "exterior", y: [y, y], unit: "mm" }, fields: { q: Q(2000, "W/m^2") } });
const heats = async (rid) => Object.fromEntries((await read("result/heat_flows", { run_id: rid })).result.flows.map((f) => [f.name, f.value_W]));
const last = async () => (await state()).runs.sort((a, b) => a.revision - b.revision).at(-1).run_id;
async function openLoads() { await p.click("sx-stage-define"); await p.click('[data-testid="wbp-node-loads"] > .wbp-row .wbp-tbody'); await p.waitId("wbp-loadgroups"); }

async function groups() {
  await p.newStudy("Load groups");
  await p.seed([...BASE_MODEL, ...EDGES, ...PARTS, HOT, COLD, FLUX("Top flux", 20), FLUX("Bottom flux", 0)]);
  const top = await p.addressOf("load", "Top flux"), bottom = await p.addressOf("load", "Bottom flux");
  await p.solve(1);
  const r1 = await last(), on = await heats(r1);
  // q A = 2000 * 0.1 * 0.01 = 2 W each; the wall alone carries k A dT / L = 50 * 2e-4 * 100 / 0.1 = 10 W
  check("C26 before: both fluxes bring 2 W each", rel(on["Top flux"], 2) && rel(on["Bottom flux"], 2), on);
  await openLoads();
  await p.click("wbp-group-new");
  await p.type("wbp-group-name", "Side heating", { leave: false });
  const id = (a) => `wbp-group-pick-${a.replace(/[^A-Za-z0-9_.:-]+/g, "-")}`;
  await p.click(id(top));
  await p.click(id(bottom));
  await p.shot("C26-group-form");
  await p.click("wbp-group-save");
  await p.waitId("wbp-loadgroup-0");
  check("C26 two loads are grouped under a name with their state", /Side heating\s+2 loads, all active/.test(await p.txt("wbp-loadgroup-0")) && /Top flux/.test(await p.txt("wbp-loadgroup-0")), await p.txt("wbp-loadgroup-0"));
  check("C26 naming a group changes no physics: Rev1 stays solved, no draft", /Rev1 solved/.test(await p.txt("sx-state")) && /No unsaved/.test(await p.txt("sx-draft")), [await p.txt("sx-state"), await p.txt("sx-draft")]);
  await p.shot("C26-group");
  let n = await p.edits();
  await p.click("wbp-group-off-0");
  await p.edited(n);
  check("C26 Suppress all is one draft step on both loads", /all suppressed/.test(await p.txt("wbp-loadgroup-0")) && /Suppress load group Side heating/.test(await p.html("#sx-undo")), [await p.txt("wbp-loadgroup-0"), await p.html("#sx-undo")]);
  await p.click("sx-preview");
  await p.waitId("sx-apply", 20000);
  const review = await p.txt("sx-review"), direct = (await p.replies("/api/study/model/review")).at(-1).data.preview;
  check("C26 the review lists both loads and nothing else", /Top flux/.test(review) && /Bottom flux/.test(review) && !/Hot side/.test(review), review.slice(0, 600));
  await p.shot("C26-group-review");
  await p.solve(2);
  const off = await heats(await last());
  check("C26 the solved model feels it: 10 W in, 10 W out, no flux", rel(off["Hot side"], 10) && rel(off["Cold side"], -10) && !off["Top flux"] && !off["Bottom flux"], off);
  // the same change through the assistant, from the same starting model
  await p.post("model/restore", { revision: 1 });
  await p.reload();
  await p.click("sx-stage-define");
  await p.click("sx-preview");
  await p.waitId("sx-apply", 20000);
  await p.click("sx-apply");
  await p.wait(`/Saved Rev3/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`);
  await p.click("sx-stage-define");
  await p.click("sx-tab-assistant");
  const ask = async (text) => {
    if (!(await p.vis("sx-ask"))) await p.click("sx-tab-assistant");
    const m = (await p.replies("/api/live/ask")).length;
    await p.type("sx-ask", text, { leave: false });
    await p.click("sx-send");
    await p.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${m}`, 60000);
    await sleep(500);
    return (await p.replies("/api/live/ask")).at(-1).data;
  };
  await ask("What is in this model?");
  if (await p.vis("sx-allow-request")) await p.click("sx-allow-request");
  await sleep(500);
  const wrong = await ask(`scripted operations: ${J([{ op: "edit_loads", loads: [top], group: "Side heating", active: false }])}`);
  check("C26 a proposal naming only part of the group is refused", !(wrong.proposals || []).length, wrong.proposals);
  const res = await ask(`scripted operations: ${J([{ op: "edit_loads", loads: [top, bottom], group: "Side heating", active: false }])}`);
  check("C26 the assistant's proposal changes nothing before the owner adopts it", res.proposals?.length === 1 && /No unsaved/.test(await p.txt("sx-draft")), res.proposals);
  await p.shot("C26-group-proposal");
  await p.ev(`[...document.querySelectorAll('[data-testid="sx-adopt"]')].at(-1)?.setAttribute('data-newest','')`);
  await p.click("[data-newest]");
  await p.waitId("sx-apply", 20000);
  const assisted = (await p.replies("/api/study/adopt")).at(-1).data.preview;
  check("C26 direct and assistant changes give the same model and the same review", assisted.candidate_physical === direct.candidate_physical && J(assisted.changes) === J(direct.changes), { assisted: assisted.changes, direct: direct.changes });
  await p.click("sx-apply");
  await p.wait(`/Saved Rev4/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`);
  await p.click("sx-stage-solve");
  await p.click("sx-run");
  await p.wait(`/Rev4 solved/.test(document.querySelector('[data-testid="sx-state"]').innerText)`, 60000);
  const helped = await heats(await last());
  check("C26 and the same solved heat", rel(helped["Hot side"], off["Hot side"], 1e-9) && !helped["Top flux"], helped);
  await openLoads();
  n = await p.edits();
  await p.click("wbp-group-on-0");
  await p.edited(n);
  check("C26 Activate all brings both back", /all active/.test(await p.txt("wbp-loadgroup-0")), await p.txt("wbp-loadgroup-0"));
  n = await p.edits();
  await p.click("wbp-group-remove-0");
  await p.edited(n);
  check("C26 Remove loads removes the members and keeps the name", /no load of this model/.test(await p.txt("wbp-loadgroup-0")) && !(await p.addressOf("load", "Top flux")), await p.txt("wbp-loadgroup-0"));
  await p.click("wbp-undo");
  await sleep(700);
  check("C26 one Undo brings back both loads in their group", /2 loads/.test(await p.txt("wbp-loadgroup-0")), await p.txt("wbp-loadgroup-0"));
  await p.click("wbp-group-edit-0");
  await p.type("wbp-group-name", "Top only", { leave: false });
  await p.click(id(bottom));
  await p.click("wbp-group-save");
  await sleep(500);
  check("C26 a group can be renamed and its members changed", /Top only\s+1 load/.test(await p.txt("wbp-loadgroup-0")) && !/Bottom flux/.test(await p.txt("wbp-loadgroup-0")), await p.txt("wbp-loadgroup-0"));
  await p.reload();
  await openLoads();
  check("C26 the group survives a reload", /Top only/.test(await p.txt("wbp-loadgroup-0")));
  await p.click("wbp-group-drop-0");
  await sleep(500);
  check("C26 Ungroup removes the name and no load", !(await p.vis("wbp-loadgroup-0")) && !!(await p.addressOf("load", "Top flux")), await p.txt("wbp-loadgroups"));
  check("nothing overflows the window", await p.fits());
}

await sections(p, [["histories", ["R1"], histories], ["limits", ["R2"], limits], ["groups", ["C26"], groups]]);
