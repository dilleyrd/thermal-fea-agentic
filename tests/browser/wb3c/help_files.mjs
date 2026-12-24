// Helpers of the two file ledger drivers: page reads, save/solve by the visible controls, uploads
// through the real file input and downloads through the page's buttons.
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync } from "node:fs";
import { OUT, REPO, env, sleep } from "./lib.mjs";

const J = JSON.stringify;
export const DOWN = `${OUT}/downloads`;

/** Run the project's own Python; returns its standard output. */
export function py(args, extra = {}) {
  const r = spawnSync(`${REPO}/.venv/Scripts/python.exe`, args, { cwd: REPO, env: { ...env, PYTHONPATH: "", ...extra }, encoding: "utf8" });
  if (r.status !== 0) throw new Error(`python ${args.join(" ").slice(0, 80)}: ${r.stderr || r.stdout}`);
  return r.stdout;
}

/** Wait for the page's last reply of one route that satisfies ``count``. */
export const replyCount = (h, route) => h.ev(`window.__got.filter(g=>g[0].endsWith(${J(route)})).length`);
export const lastReply = async (h, route) => (await h.replies(route)).at(-1);

/** The open study's handle and lease, as the page last received them. */
export const session = (h) => h.ev(`(()=>{for(let i=window.__got.length-1;i>=0;i--){const d=window.__got[i][3]; if(window.__got[i][1]<300&&d&&d.lease&&d.study?.handle) return {study_handle:d.study.handle,lease:d.lease};} return null})()`);

/** A read with the page's own token and study (never the step a check is about). */
export async function post(h, route, body = {}) {
  const who = await session(h);
  return h.ev(`fetch('/api/live/status').then(r=>r.json()).then(s=>fetch(${J(`/api/study/${route}`)},{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':s.csrf_token},body:${J(J({ ...who, ...body }))}})).then(async r=>({status:r.status,data:await r.json()}))`);
}
export async function read(h, route, body = {}) {
  const r = await post(h, route, body);
  if (r.status !== 200) throw new Error(`${route} ${r.status}: ${r.data.error}`);
  return r.data.result ?? r.data;
}

export const text = (h, sel) => h.ev(`document.querySelector(${J(sel)})?.innerText || ""`);
export const waitText = (h, id, re, ms = 20000) => h.wait(`(()=>{const e=document.querySelector('[data-testid="${id}"]'); return !!e&&${re}.test(e.innerText)})()`, ms);

/** Studies -> New from an example or file. */
export async function openNewDialog(h) {
  if (!(await h.ev(`document.getElementById("sx-dialog").open`))) await h.click("sx-studies");
  await h.click("sx-files-new");
  await h.waitId("wbt-file");
}
export async function waitStudy(h, before, route = "files/new-from", ms = 30000) {
  if (!(await h.wait(`window.__got.filter(g=>g[0].endsWith(${J(route)})).length>${before}`, ms))) throw new Error(`no reply from ${route}`);
  const r = await lastReply(h, route);
  if (r.status !== 200) throw new Error(`${route} refused: ${r.data.error}`);
  await h.wait(`!document.getElementById('sx-tool').open && !!document.querySelector('[data-testid="wbp-node-mesh:settings"]')`, ms);
  await sleep(200);
  return r.data;
}
export async function openExample(h, id) {
  await openNewDialog(h);
  const before = await replyCount(h, "files/new-from");
  await h.click(`wbt-example-${id}`);
  return waitStudy(h, before);
}

/** Review and approve the draft by the page's buttons; returns the revision label. */
export async function save(h, rev = "[1-9]") {
  await h.click("sx-preview");
  await h.waitId("sx-apply", 30000);
  await h.click("sx-apply");
  if (!(await waitText(h, "sx-rev", `/Saved Rev${rev}/`, 30000))) throw new Error(`not saved: ${await h.txt("sx-banner")}`);
  await h.wait(`/No unsaved|^$/.test(document.querySelector('[data-testid="sx-draft"]').textContent) || !document.querySelector('[data-testid="sx-apply"]')`, 10000);
}

export async function solve(h, ms = 90000, rev = "") {
  await h.click("sx-stage-solve");
  await h.waitId("sx-run", 30000);
  await h.click("sx-run");
  if (!(await waitText(h, "sx-state", `/${rev ? `Rev${rev}` : ""} solved/`, ms))) throw new Error(`not solved: ${await h.txt("sx-solve")}`);
}

/** Open Evaluate and wait for a verified reading; returns the run id the page shows. */
export async function evaluate(h) {
  const before = await replyCount(h, "/api/study/results");
  await h.click("sx-stage-evaluate");
  await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/results')).length>${before}`, 30000);
  await h.waitId("wbe-run-facts-0", 30000);
  const r = await lastReply(h, "/api/study/results");
  return r.data.runs.filter((x) => x.eligible).at(-1)?.run_id;
}

export async function probe(h, run_id, x, y, step) {
  const r = await read(h, "result/probe", { run_id, x_m: x, y_m: y, ...(step === undefined ? {} : { step }) });
  return r.sides.map((s) => s.values.temperature);
}

/** Put files into the visible upload input, as choosing them in the file dialog does. */
export async function upload(h, path) {
  await h.waitId("wbt-file");
  await h.c.send("DOM.enable");
  const { root } = await h.c.send("DOM.getDocument", { depth: -1 });
  const { nodeId } = await h.c.send("DOM.querySelector", { nodeId: root.nodeId, selector: '[data-testid="wbt-file"]' });
  await h.c.send("DOM.setFileInputFiles", { nodeId, files: [path.replaceAll("/", "\\")] });
}

export async function allowDownloads(h) {
  mkdirSync(DOWN, { recursive: true });
  await h.c.send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: DOWN.replaceAll("/", "\\") });
}

/** Press a download button and wait for the new file in the downloads folder. */
export async function download(h, id, name, ms = 15000) {
  const before = new Set(readdirSync(DOWN));
  await h.click(id);
  for (let i = 0; i < ms / 100; i += 1) {
    const made = readdirSync(DOWN).find((f) => !before.has(f) && !/\.(crdownload|tmp)$|^downloads\.htm$/.test(f));
    if (made && existsSync(`${DOWN}/${made}`)) {
      await sleep(150);
      const path = `${DOWN}/${name || made}`;
      if (name) { const { renameSync } = await import("node:fs"); renameSync(`${DOWN}/${made}`, path); }
      return { path, name: made, bytes: readFileSync(path) };
    }
    await sleep(100);
  }
  throw new Error(`no download from ${id}`);
}
