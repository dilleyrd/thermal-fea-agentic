// The 3B plate journey in 3C: direct editing. A 100 x 40 x 10 mm plate at
// 400 / 300 K, solved for k = 50 and k = 25, then r1 restored as a new unsolved revision.
// Between them: the assistant's reading access to a pair, to one run of it, and to none.
import { BASE, check, finish, serve, sleep, tab } from "./lib.mjs";
import { probe, read, replyCount, save, solve, waitStudy, waitText } from "./help_files.mjs";
import { section, table } from "./help_results.mjs";

const near = (a, b, tol) => Math.abs(a - b) <= tol;
await serve();
const h = await tab();
try {
  await h.c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-create", 20000);
  await h.click("sx-files-new");
  await h.waitId("wbt-file");
  const before = await replyCount(h, "files/new-from");
  await h.click("wbt-new-plate");
  await waitStudy(h, before);
  const cells = [];
  const solved = async (rev, k) => {
    await save(h, rev);
    check(`Rev${rev} is saved and unsolved until the owner runs it`, new RegExp(`Rev${rev} unsolved`).test(await h.txt("sx-state")), await h.txt("sx-state"));
    await h.click("sx-stage-inspect");
    await h.click("sx-tab-mesh");
    await h.click("sx-generate-mesh");
    await h.waitId("sx-mesh-stats", 30000);
    cells.push((await h.replies("/api/study/mesh")).at(-1).data.inspection.current.general.cells);
    await solve(h, 90000, rev);
    await h.click("sx-stage-evaluate");
    await h.waitId("wbe-section-probes", 20000);
    await sleep(600);
    await section(h, "probes");
    for (const x of [25, 50, 75]) {
      const n = (await table(h, "probes")).length;
      await h.type("wbe-probe-x", x);
      await h.type("wbe-probe-y", 20);
      await h.click("wbe-probe-add");
      await h.wait(`document.querySelectorAll('[data-testid="wbe-table-probes"] tbody tr').length>${n}`);
    }
    await h.shot(`plate-r${rev}`);
    const run = (await h.replies("/api/study/run/submit")).at(-1).data.run_id;
    for (const [x, T] of [[0.025, 375], [0.05, 350], [0.075, 325]]) {
      const [v] = await probe(h, run, x, 0.02);
      check(`k = ${k}: ${T} K at x = ${x * 1000} mm`, near(v.value, T, 1e-6) && v.unit === "K", v);
    }
    const flows = (await read(h, "result/heat_flows", { run_id: run })).flows.map((f) => f.value_W);
    const Q = (k * 0.04 * 0.01 * 100) / 0.1;
    check(`k = ${k}: +${Q} W enters at one side and -${Q} W at the other`, flows.some((q) => near(q, Q, 1e-8)) && flows.some((q) => near(q, -Q, 1e-8)), flows);
    return run;
  };
  const r1 = await solved(1, 50);
  await h.click("sx-stage-define");
  await h.click('.wbp-row[data-id^="material:"]');
  await h.waitId("wbp-field-k");
  await h.type("wbp-field-k", 25);
  await waitText(h, "sx-draft", "/Unsaved/");
  await sleep(400);
  const r2 = await solved(2, 25);
  check("the same mesh is generated for both conductivities", cells[0] === cells[1] && cells[0] > 0, cells);
  // ---- access to named runs: a pair, a subset, a cleared comparison
  const J = JSON.stringify;
  const selects = await h.ev(`[...document.querySelectorAll('#sx-eval select')].slice(0,2).map(s=>s.dataset.testid)`);
  const setRun = async (k, id) => { await h.click("sx-tab-results"); await h.ev(`(()=>{const s=document.querySelector('[data-testid="${selects[k]}"]'); s.value=${J(id)}; s.dispatchEvent(new Event('change',{bubbles:true}))})()`); await sleep(900); };
  const allow = async (ids) => {
    await h.click("sx-tab-assistant");
    await sleep(200);
    if (await h.ev(`!!document.querySelector('#sx-assistant [data-sx-act="fresh-chat"]')`)) await h.click('#sx-assistant [data-sx-act="fresh-chat"]');
    await sleep(300);
    if (!(await h.ev(`document.querySelector('[data-testid="sx-grants"]')?.open`))) await h.click('[data-testid="sx-grants"] > summary');
    for (const id of ids) if (!(await h.ev(`document.querySelector('[data-testid="sx-grant-run:${id}"]').checked`))) await h.click(`sx-grant-run:${id}`);
    await h.click("sx-allow");
    await h.waitId("sx-revoke", 15000);
  };
  const ask = async (q) => {
    const n = await replyCount(h, "/api/live/ask");
    await h.type("sx-ask", q, { leave: false });
    await h.click("sx-send");
    await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${n}`, 60000);
    await sleep(400);
    return (await h.replies("/api/live/ask")).at(-1).data;
  };
  const used = (a) => (a.operations || []).filter((o) => o.outcome === "completed");
  await setRun(0, r1); await setRun(1, r2);
  await allow([r1, r2]);
  const pair = await ask("Compare the two runs at (50, 20) mm.");
  check("UX-02 with both runs allowed the assistant compares Rev1 with Rev2", used(pair).some((o) => o.result.baseline?.run_id === r1 && o.result.comparison?.run_id === r2), pair.operations);
  await setRun(1, "");
  await h.click("sx-tab-assistant");
  await waitText(h, "sx-assistant", "/changed in Compare/", 8000);
  check("UX-02 clearing the comparison ends the access", !(await h.vis("sx-revoke")) && /changed in Compare/.test(await h.txt("#sx-assistant")), (await h.txt("#sx-assistant")).slice(-300));
  await h.shot("access-cleared");
  await allow([r2]);
  check("UX-02 access to a subset names that run only", /Rev2/.test(await h.txt("sx-access-now")) && !/Rev1/.test(await h.txt("sx-access-now")), await h.txt("sx-access-now"));
  const part = await ask("Compare the two runs at (50, 20) mm.");
  check("UX-02 a subset does not open the other run", !used(part).some((o) => J(o.result).includes(r1)), part.operations);
  await h.shot("access-subset");
  await h.click("sx-revoke");
  await sleep(300);

  await h.click("sx-stage-define");
  if (!(await h.vis("sx-node-rev-1"))) await h.click("sx-group-history");
  await h.click("sx-node-rev-1");
  await h.click("sx-restore");
  await waitText(h, "sx-draft", "/Unsaved/");
  check("restoring makes a draft and saves nothing", /Saved Rev2/.test(await h.txt("sx-rev")), await h.txt("sx-rev"));
  await save(h, 3);
  check("Rev3 is unsolved: it did not adopt the result of Rev1", /Rev3 unsolved/.test(await h.txt("sx-state")), await h.txt("sx-state"));
  const now = await read(h, "model", { which: "draft" });
  const original = await read(h, "model/object", { address: now.model.tree.groups.flatMap((g) => g.children).find((n) => /^material:/.test(n.address)).address });
  check("Rev3 has the original conductivity", /50/.test(JSON.stringify(original)) && !/\b25\b/.test(JSON.stringify(original.fields ?? original)), original);
  const runs = (await read(h, "results")).runs;
  check("there are only two jobs", runs.length === 2 && r1 !== r2 && (await replyCount(h, "/api/study/run/submit")) === 2, runs.map((r) => r.run_id));
  check("the page does not scroll", await h.fits());
  await h.shot("plate-r3");
} catch (e) {
  check(`the journey finished (${e.message})`, false, await h.txt("#sx-right"));
  await h.shot("stopped");
}
finish(h);
