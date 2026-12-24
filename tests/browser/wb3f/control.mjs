// 3F control: a stored four-revision study of the drilled joint is imported from its portable
// archive and read back. No job is started. The archive is a parameter: pass the live study of 3E
// or the study that ../wb3c/walkthrough.mjs exports.
// Usage: CONTROL_ZIP=<archive> node control.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { BASE, OUT, ROOT, check, env, finish, serve, sleep, tab } from "../wb3c/lib.mjs";
import { openNewDialog, post, read, upload, waitText } from "../wb3c/help_files.mjs";

env.THERMALFEA_OPERATOR = "Test operator";
const ZIP = process.env.CONTROL_ZIP;
if (!ZIP || !existsSync(ZIP)) { console.error("CONTROL_ZIP must name a portable study archive"); process.exit(2); }
// stored values of the 3E live study (W); another mesher version may give other last digits
const WANT = [13.33333333, 13.0361749, 12.94678018, 12.94637549];
const near = (a, b, tol) => Math.abs(a - b) <= tol;
await serve();
const h = await tab();
const setRun = async (which, id) => { await h.ev(`(()=>{const s=document.querySelectorAll('#sx-eval select')[${which}]; s.value=${JSON.stringify(id)}; s.dispatchEvent(new Event('change',{bubbles:true}))})()`); await sleep(1200); };

try {
  await h.c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-create", 20000);
  await openNewDialog(h);
  await upload(h, ZIP);
  await waitText(h, "wbt-summary", "/./", 8000);
  await h.shot("c01-import");
  const button = await h.ev(`(()=>{const b=[...document.querySelectorAll('#sx-tool button')].find(x=>/editable copy|Open a copy|Open as|Import/i.test(x.innerText)&&!x.disabled); if(!b) return ''; b.setAttribute('data-import',''); return b.innerText})()`);
  check("the archive offers an editable copy", !!button, await h.txt("#sx-tool"));
  await h.click("[data-import]");
  if (!(await waitText(h, "sx-rev", "/Rev4/", 60000))) throw new Error(`not opened: ${await h.txt("#sx-tool")}`);
  await sleep(600);

  const dir = readdirSync(ROOT).filter((d) => existsSync(`${ROOT}/${d}/study.json`))[0];
  const doc = () => JSON.parse(readFileSync(`${ROOT}/${dir}/study.json`, "utf8"));
  const runs = Object.values(doc().runs).sort((a, b) => a.revision - b.revision);
  const ids = runs.map((r) => r.run_id);
  check("four runs, one for each saved revision", runs.map((r) => r.revision).join() === "1,2,3,4", runs.map((r) => [r.run_id, r.revision]));

  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-compare", 30000);
  // the two prescribed temperatures, under whatever name this study gave them
  const all = (await read(h, "result/compare", { run_ids: [ids[0], ids[3]] })).loads.filter((x) => Math.abs(x.baseline) > 1);
  const HOT = all.find((x) => x.baseline > 0)?.name, COLD = all.find((x) => x.baseline < 0)?.name;
  check("one hot and one cold side", all.length === 2 && HOT && COLD, all);
  const rates = [];
  for (let i = 0; i < 4; i += 1) {
    const hr = (await read(h, "result/compare", { run_ids: [ids[i], ids[i === 3 ? 2 : 3]], loads: [HOT, COLD] })).loads;
    const hot = hr.find((x) => x.name === HOT), cold = hr.find((x) => x.name === COLD);
    rates.push({ revision: `Rev${i + 1}`, run_id: ids[i], hot_W: hot.baseline, cold_W: cold.baseline });
  }
  for (const [i, r] of rates.entries()) {
    check(`${r.revision}: heat enters at the hot side and leaves at the cold side`, r.hot_W > 0 && near(r.hot_W + r.cold_W, 0, 1e-8), r);
    check(`${r.revision}: the stored heat rate is the reference value`, near(r.hot_W, WANT[i], process.env.CONTROL_TOLERANCE_W ? +process.env.CONTROL_TOLERANCE_W : 1e-8), [r.hot_W, WANT[i]]);
  }

  const sides = Object.fromEntries((await read(h, "result/contacts", { run_id: ids[0] })).contacts[0].sides.map((s) => [s.part_name, s.mean.value])), [hi, lo] = Object.values(sides).sort((x, y) => y - x);
  check("Rev1: the joint faces are at 366.667 K and 333.333 K, as R = 7.5 K/W gives", near(hi, 400 - 100 / 3, 1e-6) && near(lo, 300 + 100 / 3, 1e-6), sides);

  await setRun(0, ids[2]); await setRun(1, ids[3]);
  await h.click("wbe-section-compare");
  await h.waitId("wbe-compare-convention", 20000);
  await sleep(500);
  const listed = await h.ev(`[...document.querySelector('#sx-eval select').options].map(o=>o.textContent).filter(t=>/^Rev/.test(t)).map(t=>t.split(" ")[0]).join()`);
  check("the run list is in order of revision", listed === "Rev1,Rev2,Rev3,Rev4", listed);
  const page = `${await h.txt("wbe-compare-title")} ${await h.txt("wbe-compare-convention")}`;
  await h.shot("c02-compare-rev3-rev4");
  const whole = (await post(h, "result/compare", { run_ids: [ids[2], ids[3]], loads: [HOT, COLD] })).data;
  const forth = whole.result, inputs = whole.input_differences;
  const back = await read(h, "result/compare", { run_ids: [ids[3], ids[2]], loads: [HOT, COLD] });
  const a = forth.loads[0], b = back.loads[0];
  check("the page compares Rev3 → Rev4 and states the sign", /Rev3 → Rev4/.test(page) && /Change = Rev4 minus Rev3/.test(page), page.slice(0, 900));
  check("Rev3 → Rev4 is about -0.000404684 W, -0.003126 %", near(a.delta, -0.000404684, 2e-9) && near(100 * a.delta / a.baseline, -0.003126, 1e-6), a);
  check("the difference is comparison minus baseline at full precision", a.delta === a.comparison - a.baseline, a);
  check("the other order reverses the sign", b.delta === -a.delta, [a.delta, b.delta]);
  check("exactly one control setting differs", inputs?.length === 1 && /0\.25/.test(inputs[0]) && /0\.125/.test(inputs[0]), inputs);
  check("no job was started", Object.keys(doc().runs).length === 4 && Object.keys(doc().runs).sort().join() === [...ids].sort().join());
  writeFileSync(`${OUT}/control.json`, JSON.stringify({ rates, joint_faces_rev1_K: sides, rev3_to_rev4: forth, input_differences: inputs, rev4_to_rev3: back }, null, 1));

  await h.click("sx-inspector-btn");
  await h.waitId("sx-hist", 20000);
  await sleep(800);
  const hist = await h.txt("sx-hist");
  check("an imported study says that it has no original messages", /no assistant log/.test(hist), hist.slice(0, 700));
  await h.shot("c03-history-of-the-import");
} catch (err) {
  await h.shot("error").catch(() => {});
  check("the control finished", false, String(err?.stack || err));
}
await finish(h);
