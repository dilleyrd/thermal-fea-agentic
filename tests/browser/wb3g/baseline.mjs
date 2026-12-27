// What the page could already do before 3G: the nominal electronics study from a blank page by the
// ordinary controls, and then a search for the peak of one component.
// Usage: node tests/browser/wb3g/baseline.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { writeFileSync } from "node:fs";
import { OUT, check, finish, serve, sleep, tab } from "../wb3c/lib.mjs";
import { electronics } from "./help_electronics.mjs";

await serve();
const h = await tab();
const e = electronics(h);
const seen = {};
try {
  await e.start();
  await e.newStudy("Electronics cooling baseline");
  check("a blank study is Rev0", /Rev0/.test(await h.txt("sx-rev")));
  await e.geometry(); await h.shot("b01-geometry");
  await e.materials(); await e.parts(); await e.powers(); await e.cooling(500); await e.contact(4000);
  await e.mesh(0.5, 0.25);
  await h.shot("b02-model");
  const m = await e.model();
  writeFileSync(`${OUT}/model.json`, JSON.stringify(m, null, 1));
  check("no open issue", m.issues.filter((i) => i.severity === "error").length === 0, m.issues);
  seen.review = await e.save(1);
  await h.click("sx-stage-inspect");
  await h.click("sx-tab-mesh");
  await h.click("sx-generate-mesh");
  await h.waitId("sx-mesh-stats", 40000);
  await sleep(400);
  seen.mesh = await h.txt("#sx-right");
  await h.shot("b03-mesh");
  const id = await e.run(1);
  await h.click("sx-stage-evaluate");
  await h.waitId("wbe-section-contour", 20000);
  await sleep(1500);
  for (const s of await h.ev(`[...document.querySelectorAll('[data-testid^="wbe-section-"]')].map(e=>e.dataset.testid)`)) {
    await h.click(s); await sleep(700);
    seen[s] = `${await h.txt("#sx-evaluate")}\n--\n${await h.txt("#sx-lower")}\n--\n${await h.txt("#sx-right")}`;
    await h.shot(`b10-${s.slice(12)}`);
  }
  writeFileSync(`${OUT}/seen.json`, JSON.stringify(seen, null, 1));
  const all = Object.values(seen).join("\n");
  check("the page names the peak of Component A", /Component A[^\n]*\b(80|353)\.\d/.test(all));
  check("the page names the peak of Component B", /Component B[^\n]*\b(65|66|339)\.\d/.test(all));
  check("the page has a place for an 85 °C limit", /limit|criterion|margin/i.test(all));
  check("heat closes at 27 W", Math.abs((await e.read("result/heat_flows", { run_id: id })).flows.reduce((s, f) => s + f.value_W, 0)) < 1e-6);
} catch (err) {
  check("the baseline finished", false, String(err?.stack || err));
  console.log("banner", await h.txt("sx-banner"), (await h.txt("#sx-right")).slice(0, 900));
  await h.shot("error").catch(() => {});
}
finish(h);
