// Ledger row C41.1 without ffmpeg: a server whose PATH has no ffmpeg (run on its own ports).
// Usage: node ledger_exports_noffmpeg.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { existsSync, readdirSync } from "node:fs";
import { delimiter } from "node:path";
import { check, env, finish, sleep } from "./lib.mjs";
import { DOWNLOADS, buildModels, download, fail, panel, section, solveStudy, start } from "./help_results.mjs";

const key = Object.keys(env).find((k) => k.toUpperCase() === "PATH");
const before = env[key].split(delimiter);
env[key] = before.filter((d) => !existsSync(`${d}/ffmpeg.exe`) && !existsSync(`${d}/ffmpeg`)).join(delimiter);

buildModels();
const h = await start();
try {
  check("C41.1 the server is started without ffmpeg on its PATH", !env[key].split(delimiter).some((d) => existsSync(`${d}/ffmpeg.exe`)), { removed: before.length - env[key].split(delimiter).length });
  await solveStudy(h, "transient", "Cooling slab");
  await section(h, "export");
  await h.waitId("wbe-export-animation");
  await h.choose("wbe-export-animation-format", "MP4");
  await h.wait(`!!document.querySelector('[data-testid="wbe-export-ffmpeg"]')`);
  const note = await h.txt("wbe-export-ffmpeg");
  const off = () => h.ev(`document.querySelector('[data-testid="wbe-export-animation"]').disabled`);
  check("C41.1 without ffmpeg the guidance is shown and the MP4 button is off", /ffmpeg/.test(note) && /PATH/.test(note) && /GIF/.test(note) && (await off()), note);
  check("C41.1 the MP4 frame size is stated", /7\.5 × 5\.5 in \(750 × 550 pixels\)/.test(await h.txt("wbe-export-mp4size")), await h.txt("wbe-export-mp4size"));
  await h.shot("C41.1-no-ffmpeg");

  await h.choose("wbe-export-animation-format", "GIF");
  const gif = await download(h, "wbe-export-animation");
  check("C41.1 GIF still works", gif.name.endsWith(".gif") && gif.data.subarray(0, 6).toString() === "GIF89a" && gif.data.length > 1000, { name: gif.name, bytes: gif.data.length });

  // ask the server for MP4 all the same: the page's own request, with only the format changed
  await h.ev(`(()=>{const f=window.fetch; window.fetch=(u,o)=>{ if(String(u).endsWith('/export/animation')){ window.fetch=f; o={...o,body:o.body.replace('"fmt":"gif"','"fmt":"mp4"')}; } return f(u,o); };})()`);
  await h.click("wbe-export-animation");
  await h.wait(`window.__got.some(g=>g[0].endsWith('/export/animation')&&g[1]>=400)`, 30000);
  await sleep(1500);
  const reply = (await h.replies("/api/study/export/animation")).at(-1);
  check("C41.1 the server refuses MP4 in words and sends no file", reply.status >= 400 && /ffmpeg/.test(reply.data.error) && reply.data.file === undefined, { status: reply.status, error: reply.data.error });
  check("C41.1 nothing half-written is offered", readdirSync(DOWNLOADS).filter((f) => f !== "downloads.htm").length === 0 && /ffmpeg/.test(await panel(h)), readdirSync(DOWNLOADS));
  finish(h);
} catch (e) {
  await fail(h, check, e);
}
