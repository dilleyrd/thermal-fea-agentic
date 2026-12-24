// Helpers of the physics and flow ledger drivers: studies, seeded models, and the solve journey.
import { BASE, check, finish, sleep } from "./lib.mjs";

const J = JSON.stringify;
export const rel = (got, want, tol = 1e-4) => Number.isFinite(got) && Math.abs(got - want) <= tol * Math.max(1e-12, Math.abs(want));
export const Q = (value, unit) => ({ value, unit });
export const q = (id) => `[data-testid="${id}"]`;

export function physics(h) {
  const c = h.c;
  const p = {
    ...h,
    /** Open the page with a header spy, so a seeded model can use the page's own identity. */
    async start() {
      await c.send("Page.addScriptToEvaluateOnNewDocument", { source: `(()=>{ const f=window.fetch; window.fetch=(u,o)=>{ if(o?.headers?.['X-ThermalFEA-Token']) window.__token=o.headers['X-ThermalFEA-Token']; return f(u,o); }; })()` });
      await c.send("Page.navigate", { url: `${BASE}/study.html` });
      await h.waitId("sx-create", 20000);
    },
    async newStudy(title) {
      if (await h.vis("sx-tool")) await h.click("sx-tool-close");
      if (await h.vis("sx-close")) {
        await h.click("sx-close");
        if (await h.wait(`!!document.querySelector('[data-testid="sx-choice-leave"]')&&document.querySelector('[data-testid="sx-confirm"]').open`, 700)) await h.click("sx-choice-leave");
      }
      await h.waitId("sx-create", 20000);
      await h.type("sx-new-title", title, { leave: false });
      await h.click("sx-create");
      await h.waitId("sx-start-geometry", 20000);
      await sleep(250);
    },
    /** Post a study route as the page would (setup only, never the step a row is about). */
    async post(route, body = {}) {
      return c.eval(`(async()=>{ const seen=window.__got.map(g=>{try{return JSON.parse(g[2])}catch{return null}}).filter(b=>b&&b.lease).at(-1);
        const seqs=window.__got.map(g=>g[3]?.study?.draft_seq||0).concat(window.__got.map(g=>{try{return JSON.parse(g[2]).draft_seq||0}catch{return 0}}));
        const r=await fetch(${J(`/api/study/${route}`)},{method:'POST',headers:{'Content-Type':'application/json','X-ThermalFEA-Token':window.__token},body:JSON.stringify({study_handle:seen.study_handle,lease:seen.lease,draft_seq:Math.max(0,...seqs)+1,...${J(body)}})});
        return {ok:r.ok,status:r.status,data:await r.json()}; })()`);
    },
    async seed(operations, label = "Set up") {
      const r = await p.post("model/edit", { operations, label });
      if (!r.ok) throw new Error(`seed refused: ${r.data.error} (operation ${r.data.operation_index} ${r.data.op})`);
      await p.reload();
      return r.data;
    },
    async reload() {
      // a busy machine can drop one local request (ERR_NO_BUFFER_SPACE): load the page again
      for (let attempt = 0; attempt < 3; attempt += 1) {
        await c.send("Page.reload");
        await sleep(200);
        if (await h.wait(`document.readyState==='complete' && !!document.querySelector('[data-testid^="wbp-node-"]') && window.__got?.some(g=>g[0].endsWith('/api/study/model'))`, 10000)) break;
        console.log("page did not load fully; loading again");
        await sleep(1500);
      }
      await sleep(500);
    },
    /** The draft model as the server holds it. */
    model: async () => (await p.post("model", { which: "draft" })).data.model,
    object: async (address) => (await p.post("model/object", { address, which: "draft" })).data,
    field: async (address, name) => (await p.object(address)).fields.find((f) => f.name === name),
    async addressOf(kind, label) {
      const walk = (n) => (n.address?.startsWith(`${kind}:`) && n.label === label ? n.address : (n.children || []).map(walk).find(Boolean));
      return (await p.model()).tree.groups.map(walk).find(Boolean);
    },
    /** Open an object by clicking it in the tree. */
    async node(address) {
      if (!(await h.vis("wbp-node-materials")) && !(await h.vis(`wbp-node-${address}`))) await h.click("sx-stage-define");
      const id = `wbp-node-${address.replace(/[^A-Za-z0-9_.:-]+/g, "-")}`;
      if (!(await h.vis(id))) {
        const group = { part: "parts", material: "materials", load: "loads", contact: "contacts", stream: "streams", node: "nodes", branch: "branches", selection: "selections", geometry: "geometry" }[address.split(":")[0]];
        for (const g of ["flow", group]) if (await h.ev(`document.querySelector('[data-testid="wbp-node-${g}"]')?.getAttribute('aria-expanded')==='false'`)) await h.click(`wbp-twist-${g}`);
      }
      const before = (await h.replies("/api/study/model/object")).length;
      await h.click(`[data-testid="${id}"] > .wbp-row .wbp-tbody`);
      await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/model/object')).length>${before}`, 3000);
      await sleep(200);
    },
    edits: async () => (await h.replies("/api/study/model/edit")).length,
    /** Wait for the next edit reply after ``before`` and return it. */
    async edited(before, ms = 8000) {
      await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/model/edit')).length>${before}`, ms);
      await sleep(350);
      const all = await h.replies("/api/study/model/edit");
      return all.length > before ? all.at(-1) : null;
    },
    /** Type a value into a field of the open panel and return the edit reply it caused. */
    async set(id, v) {
      const before = await p.edits();
      await h.type(id, v);
      return p.edited(before);
    },
    async pickOption(id, label) {
      const before = await p.edits();
      await h.choose(id, label);
      return p.edited(before, 4000);
    },
    async create() {
      const before = await p.edits();
      await h.click("wbp-create");
      const last = await p.edited(before);
      if (!last) return { status: 0, data: { error: await h.txt("wbp-panel-error") } };
      return last;
    },
    /** Paste text into a field as the clipboard would deliver it. */
    paste: (id, text) => c.eval(`(()=>{const e=document.querySelector(${J(q(id))}); e.focus(); const d=new DataTransfer(); d.setData('text',${J(text)}); e.dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true}))})()`),
    value: (id) => c.eval(`document.querySelector(${J(id.startsWith("[") ? id : q(id))})?.value ?? null`),
    html: (selector) => c.eval(`document.querySelector(${J(selector)})?.innerText ?? ""`),
    /** Review, Approve and save, Run, Evaluate by the page's buttons. */
    async solve(rev = 1) {
      await h.click("sx-stage-define");
      await h.click("sx-preview");
      await h.waitId("sx-review-card", 30000);
      if (!(await h.waitId("sx-apply", 30000))) throw new Error(`review cannot be approved: ${await h.txt("sx-review")}`);
      await h.click("sx-apply");
      if (!(await h.wait(`/Saved Rev${rev}/.test(document.querySelector('[data-testid="sx-rev"]')?.innerText||'')`, 30000))) throw new Error(`not saved: ${await h.txt("sx-banner")}`);
      await h.click("sx-stage-solve");
      if (!(await h.waitId("sx-run", 30000))) throw new Error(`cannot run: ${await h.txt("sx-solve")}`);
      await h.click("sx-run");
      if (!(await h.wait(`/Rev${rev} solved/.test(document.querySelector('[data-testid="sx-state"]')?.innerText||'')`, 90000))) throw new Error(`not solved: ${await h.txt("sx-solve")}`);
      await h.click("sx-stage-evaluate");
      await h.wait(`window.__got.some(g=>g[0].includes('/api/study/result/'))`, 30000);
      await sleep(900);
      if (rev > 1) {
        // Evaluate keeps the run chosen before: choose the run of this revision
        const list = await c.eval(`[...document.querySelector('[data-testid="wbe-run-baseline"]').options].map(o=>o.text)`);
        await h.choose("wbe-run-baseline", list.find((o) => o.startsWith(`Rev${rev} `)));
        await sleep(1200);
      }
    },
    /** Open an Evaluate section by its button and return the reply(ies) it read plus its text. */
    async section(name, route, ms = 15000) {
      const before = (await h.replies(`/api/study/result/${route}`)).length;
      await h.click(`wbe-section-${name}`);
      await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/result/${route}')).length>${before}`, before ? 2500 : ms);
      await sleep(600);
      const reply = (await h.replies(`/api/study/result/${route}`)).at(-1);
      const text = `${await h.txt("sx-evaluate")}\n${await h.txt("sx-lower")}`;
      return { data: reply?.data?.result, reply: reply?.data, text };
    },
  };
  return p;
}

/** Run the named blocks (all, or those in LEDGER_ONLY), each surviving the failure of another. */
export async function sections(p, list) {
  const only = (process.env.LEDGER_ONLY || "").split(",").filter(Boolean);
  for (const [name, ids, fn] of list) {
    if (only.length && !only.includes(name)) continue;
    const began = Date.now();
    try { await fn(); } catch (e) {
      console.log("ERROR in", name, e.message);
      await p.shot(`error-${name}`);
      console.log("banner:", await p.txt("sx-banner"), "| right:", (await p.html("#sx-right")).slice(0, 600));
      console.log("refused:", JSON.stringify(await p.refused()).slice(0, 900));
      for (const id of ids) check(`${id} section ${name} did not finish: ${e.message.slice(0, 200)}`, false);
      await p.ev("window.__got.length=window.__got.length");
    }
    console.log(`-- ${name} ${((Date.now() - began) / 1000).toFixed(0)} s`);
  }
  finish(p);
}

/** Two touching 50 x 20 mm rectangles with one material, their edges by name, and their parts. */
export const BASE_MODEL = [
  { op: "add_geometry", kind: "rectangle", id: "left", fields: { x: Q(0, "mm"), y: Q(0, "mm"), width: Q(50, "mm"), height: Q(20, "mm") } },
  { op: "add_geometry", kind: "rectangle", id: "right", fields: { x: Q(50, "mm"), y: Q(0, "mm"), width: Q(50, "mm"), height: Q(20, "mm") } },
  { op: "add_material", name: "Solid", fields: { k: Q(50, "W/(m K)") } },
];
export const EDGES = [["West", 0], ["Joint", 50], ["East", 100]].map(([name, x]) => ({ op: "add_selection", name, target: { dim: 1, x: [x, x], unit: "mm" } }));
export const PARTS = [
  { op: "add_part", name: "Left", target: { geometry: ["left"] }, material: "Solid", thickness: Q(10, "mm") },
  { op: "add_part", name: "Right", target: { geometry: ["right"] }, material: "Solid", thickness: Q(10, "mm") },
];
