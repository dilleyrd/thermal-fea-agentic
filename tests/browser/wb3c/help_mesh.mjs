// Mesh-and-run driver helpers: study files written by the native operations (setup only), the
// page's own import dialog to open them, and the everyday steps of the two drivers.
import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { OUT, REPO, check, env, sleep } from "./lib.mjs";

const PY = `
import json, sys
from thermalfea import api
from thermalfea.model.model import Model
from thermalfea.study.native_ops import OpContext, apply_operations
from thermalfea.model.identity import ensure_ids
spec = json.load(open(sys.argv[1], encoding="utf-8"))
m = Model(name=spec["name"])
ctx = OpContext(m, api.build, strict=spec["strict"], unresolved={})
apply_operations(ctx, spec["ops"])
ensure_ids(m)
api.save(m, sys.argv[2])
`;

/** Write a .tfea from typed operations with the project's own Python (setup, not the row). */
export function modelFile(name, ops, { strict = true } = {}) {
  const spec = `${OUT}/${name}.json`, out = `${OUT}/${name}.tfea`, py = `${OUT}/make.py`;
  writeFileSync(spec, JSON.stringify({ name, ops, strict }));
  writeFileSync(py, PY);
  const r = spawnSync(`${REPO}/.venv/Scripts/python.exe`, [py, spec, out], { env: { ...env, PYTHONPATH: `${REPO}/src` }, encoding: "utf8" });
  if (r.status !== 0) throw new Error(`model file ${name}: ${r.stderr.slice(-1500)}`);
  return out;
}

const mm = (v) => ({ value: v, unit: "mm" });
export const rect = (id, x, y, width, height) => ({ op: "add_geometry", kind: "rectangle", id, fields: { x: mm(x), y: mm(y), width: mm(width), height: mm(height) } });
const UNIT = { k: "W/(m K)", k2: "W/(m K)", rho: "kg/m^3", cp: "J/(kg K)" };
export const material = (name, fields = { k: 50 }) => ({ op: "add_material", name, fields: Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, typeof v === "number" ? { value: v, unit: UNIT[k] } : v])) });
export const K = (v) => ({ value: v, unit: "K" });
export const at = (part, x, y) => ({ geometry: part, dim: 1, ...(x === undefined ? {} : { x: [x, x] }), ...(y === undefined ? {} : { y: [y, y] }), unit: "mm" });

export function tools(h) {
  const c = h.c;
  const t = {};
  t.h = h;
  t.waitText = (id, re, ms = 15000) => h.wait(`(()=>{const e=document.querySelector(${JSON.stringify(/^[[#.]/.test(id) ? id : `[data-testid="${id}"]`)}); return !!e&&${re}.test(e.innerText)})()`, ms);
  t.files = async (selector, path) => {
    const { root } = await c.send("DOM.getDocument", {});
    const { nodeId } = await c.send("DOM.querySelector", { nodeId: root.nodeId, selector });
    await c.send("DOM.setFileInputFiles", { nodeId, files: [path.replaceAll("/", "\\")] });
  };
  /** Open a study file as a new study through the page's import dialog. */
  t.importStudy = async (path, { save = true } = {}) => {
    if (await h.vis("sx-close")) {
      await h.click("sx-close");
      await sleep(250);
      if (await h.vis("sx-choice-leave")) await h.click("sx-choice-leave");
      await h.waitId("sx-create");
    }
    if (!(await h.vis("sx-create"))) await h.click("sx-studies");
    await h.type("sx-new-title", "Setup", { leave: false });
    await h.click("sx-create");
    await h.waitId("sx-start-import");
    await h.click("sx-start-import");
    await h.click("sx-choice-file");
    await h.waitId("wbt-new");
    await t.files('[data-testid="wbt-file"]', path);
    await h.click("wbt-copy");
    await h.wait(`!document.getElementById('sx-tool').open && !!document.querySelector('[data-testid^="wb-entity-2-"]')`, 20000);
    await sleep(300);
    if (save) { await t.save("setup"); await h.click("sx-stage-define"); }
  };
  t.edits = async () => (await h.replies("/api/study/model/edit")).length;
  /** Wait for the reply of the edit that an action sends; returns it. */
  t.edit = async (action) => {
    const before = await t.edits();
    await action();
    await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/model/edit')).length>${before}`, 10000);
    await sleep(200);
    return (await h.replies("/api/study/model/edit"))[before];
  };
  t.node = async (address) => {
    await h.click(`[data-testid="wbp-node-${address}"] > .wbp-row`);
    await sleep(250);
  };
  t.model = async () => (await h.ev(`(()=>{const l=window.__got.filter(g=>g[3]&&g[3].model&&g[3].model.mesh_plan!==undefined); return l.length?l.at(-1)[3].model:null})()`));
  t.save = async (tag = "save") => {
    await h.click("sx-preview");
    await h.waitId("sx-apply", 20000);
    await h.click("sx-apply");
    const ok = await t.waitText("sx-rev", "/Saved Rev\\d/");
    await h.wait(`/No unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent)`);
    if (!ok) check(`${tag} saved`, false, await h.txt("sx-banner"));
    return ok;
  };
  /** Solve stage, Run, and wait for the job to end; returns the job view. */
  t.run = async (ms = 60000) => {
    const last = `(()=>{const l=window.__got.filter(g=>g[3]&&g[3].jobs&&g[3].jobs.job); return l.length?l.at(-1)[3].jobs.job:null})()`;
    await h.click("sx-stage-solve");
    await h.waitId("sx-run", 30000);
    const before = (await h.ev(last))?.run_id || "";
    await h.click("sx-run");
    // the job of THIS click: an earlier finished job is still the newest reply for a moment
    await h.wait(`(()=>{const j=${last}; return !!j&&j.run_id!==${JSON.stringify(before)}&&j.final})()`, ms);
    await sleep(300);
    return h.ev(last);
  };
  /** Draft preview mesh or saved inspection mesh; returns the server's measured facts. */
  t.mesh = async ({ draft }) => {
    await h.click("sx-stage-inspect");
    if (await h.vis("sx-tab-mesh")) await h.click("sx-tab-mesh");
    const route = draft ? "/api/study/model/mesh" : "/api/study/mesh/view";
    const before = (await h.replies(route)).length;
    await h.click(draft ? "sx-draft-mesh" : "sx-generate-mesh");
    await h.wait(`window.__got.filter(g=>g[0].endsWith(${JSON.stringify(route)})).length>${before}`, 40000);
    await sleep(400);
    const got = (await h.replies(route))[before];
    if (got.status !== 200) return { error: got.data.error };
    return draft ? { ...got.data.mesh, arrays: got.data.arrays } : { ...got.data.general, arrays: got.data.drawn };
  };
  return t;
}
