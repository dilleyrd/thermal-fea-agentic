// The Investigation Runner after 3C: the built-in suite with the offline fixture, and its ZIP.
import { existsSync, readdirSync, statSync } from "node:fs";
import { BASE, OUT, check, finish, serve, sleep, tab } from "./lib.mjs";

await serve();
const h = await tab();
const { c } = h;
const act = (a) => h.ev(`(()=>{const b=document.querySelector('#runner-body [data-act="${a}"]:not([disabled])'); if(!b) return false; b.click(); return true})()`);
try {
  const folder = OUT.replaceAll("/", "\\");
  await c.send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: folder });
  await c.send("Page.navigate", { url: `${BASE}/?sample=wall` });
  await h.wait("!!document.getElementById('runner-btn')");
  await sleep(1500);
  await h.click("#runner-btn");
  check("Runner opens on the wall sample with the offline fixture", await h.wait("!!document.getElementById('inv-suite')"));
  await h.ev(`(()=>{const i=document.querySelector('#runner-body input[data-act="agent"]:not([disabled])'); if(i&&!i.checked) i.click(); return 1})()`);
  await sleep(600);
  check("Runner shows a review before it starts", await act("review") && await h.wait(`!!document.querySelector('#runner-body [data-act="start"]')`));
  await act("start");
  check("Runner completes and its records are ready", await h.wait(`document.querySelector('[data-testid="runner-package"]')?.dataset.package==='complete'`, 240000));
  await act("download");
  const zip = () => readdirSync(OUT).find((f) => f.endsWith(".zip"));
  for (let i = 0; i < 100 && !zip(); i += 1) await sleep(200);
  check("Runner ZIP is downloaded", !!zip() && existsSync(`${OUT}/${zip()}`) && statSync(`${OUT}/${zip()}`).size > 1000, zip());
  await h.shot("runner-results");
} catch (e) {
  await h.shot("error");
  check(`Runner: ${e.message}`, false);
}
finish(h);
