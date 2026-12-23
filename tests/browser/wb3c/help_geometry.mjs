// Geometry ledger helpers: quick setup through the page's own routes, the drawn model as the server
// sent it, and mapping between model millimeters and screen pixels through the page's readout.
import { BASE, check, finish, serve, sleep, tab } from "./lib.mjs";

export const ONLY = process.argv[8] || "";
export { check, sleep };
export const near = (a, b, tol = 1e-6) => Number.isFinite(a) && Math.abs(a - b) <= tol * Math.max(1, Math.abs(b));
export const mm = (v, unit = "mm") => ({ value: v, unit });
export const rect = (id, x, y, width, height, extra = {}) => ({ op: "add_geometry", kind: "rectangle", id, fields: { x: mm(x), y: mm(y), width: mm(width), height: mm(height), ...extra } });
export const circle = (id, x, y, r) => ({ op: "add_geometry", kind: "circle", id, fields: { xc: mm(x), yc: mm(y), radius: mm(r) } });
export const point = (id, x, y) => ({ op: "add_geometry", kind: "point", id, fields: { x: mm(x), y: mm(y) } });

export async function start() {
  await serve();
  const h = await tab();
  const c = h.c;
  const J = JSON.stringify;
  const token = (await (await fetch(`${BASE}/api/live/status`)).json()).csrf_token;
  const post = async (path, body) => {
    const res = await fetch(`${BASE}/api/study/${path}`, { method: "POST", headers: { "Content-Type": "application/json", "X-ThermalFEA-Token": token }, body: J(body) });
    const data = await res.json();
    if (!res.ok) throw new Error(`setup ${path}: ${res.status} ${data.error}`);
    return data;
  };

  const g = {
    ...h,
    post,
    /** The newest model payload the page received. */
    model: () => c.eval(`(()=>{const g=[...window.__got].reverse().find(g=>g[3]&&g[3].model); return g?g[3].model:null})()`),
    waitModel: async (pred, ms = 15000) => { for (let i = 0; i < ms / 100; i += 1) { const m = await g.model(); if (m && pred(m)) return m; await sleep(100); } return g.model(); },
    edits: () => h.replies("/api/study/model/edit"),
    /** Run ``act`` and return the edit reply it causes. */
    async edited(act) {
      const before = (await g.edits()).length;
      await act();
      if (!(await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/study/model/edit')).length>${before}`, 12000))) throw new Error("no edit was sent");
      await sleep(350);
      return (await g.edits()).at(-1);
    },
    /** A new study with these operations in its draft, open in the page. ``ops`` may be batches. */
    async study(title, ops = []) {
      const made = await post("create", { title });
      const auth = { study_handle: made.study.handle, lease: made.lease };
      if (ops.length) await post("model/edit", { ...auth, draft_seq: 1, operations: ops, label: "Setup" });
      await post("close", auth);
      await g.open(made.study.study_key, ops.length > 0);
      return made.study.study_key;
    },
    async open(key, draft = true) {
      await c.send("Page.navigate", { url: `${BASE}/study.html?study=${key}` });
      await sleep(150);
      if (draft) { await h.waitId("sx-recover-continue", 20000); await h.click("sx-recover-continue"); }
      await h.waitId("wbg-view", 20000);
      await h.wait(`window.__got.some(g=>g[3]&&g[3].model)`, 20000);
      await sleep(400);
    },
    async add(group = "geometry", kind = null) {
      await h.click(`wbp-tree-add-${group}`);
      await h.waitId("wbp-create");
      if (kind) await h.choose("wbp-field-kind", kind);
    },
    async create() {
      const reply = await g.edited(() => h.click("wbp-create"));
      if (reply.status !== 200) throw new Error(`create refused: ${reply.data.error}`);
      return reply.data;
    },
    async node(address) {
      await h.click(`wbp-node-${address}`);
      await sleep(350);
    },
    /** Screen position of model (x, y) [mm], from two readings of the pointer readout. */
    async mapping() {
      const box = await c.eval(`(()=>{const r=document.querySelector('[data-testid="wb-stage"]').getBoundingClientRect(); return {l:r.left,t:r.top,w:r.width,h:r.height}})()`);
      const read = async (x, y) => {
        await c.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
        await sleep(120);
        const text = (await h.txt("wb-readout")).replaceAll("−", "-");
        const m = /[xr] (\S+) mm, [yz] (\S+) mm/.exec(text);
        if (!m) throw new Error(`readout: ${text}`);
        return [Number(m[1]), Number(m[2])];
      };
      const a = [box.l + box.w * 0.25, box.t + box.h * 0.75], b = [box.l + box.w * 0.75, box.t + box.h * 0.25];
      const wa = await read(...a), wb = await read(...b);
      const k = [(b[0] - a[0]) / (wb[0] - wa[0]), (b[1] - a[1]) / (wb[1] - wa[1])];
      const to = (x, y) => [a[0] + (x - wa[0]) * k[0], a[1] + (y - wa[1]) * k[1]];
      return { to, read, box, scale: k[0] };
    },
    async clickAt(x, y, modifiers = 0) {
      await c.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, modifiers });
      for (const type of ["mousePressed", "mouseReleased"]) await c.send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1, modifiers });
      await sleep(120);
    },
    async clickWorld(map, x, y) { await g.clickAt(...map.to(x, y)); },
    async drag(from, to, button = "left", modifiers = 0) {
      const send = (type, [x, y], extra) => c.send("Input.dispatchMouseEvent", { type, x, y, modifiers, ...extra });
      await send("mouseMoved", from);
      await send("mousePressed", from, { button, clickCount: 1 });
      for (let i = 1; i <= 5; i += 1) await send("mouseMoved", [from[0] + ((to[0] - from[0]) * i) / 5, from[1] + ((to[1] - from[1]) * i) / 5], { button, buttons: button === "middle" ? 4 : 1 });
      await send("mouseReleased", to, { button, clickCount: 1 });
      await sleep(150);
    },
    /** Screen center of a drawn element. */
    center: (id) => c.eval(`(()=>{const e=document.querySelector(${J(`[data-testid="${id}"]`)}); if(!e) return null; const b=e.getBoundingClientRect(); return [b.left+b.width/2, b.top+b.height/2]})()`),
    async esc() { await h.key("Escape", 27); await sleep(100); },
    async enter() { await h.key("Enter", 13); await sleep(100); },
    async mode(label) { await h.choose("wbg-mode", label); await sleep(250); },
  };
  return g;
}

/** Run the named sections; a failure is recorded under the section's first ledger ID. */
export async function run(g, sections) {
  for (const [name, fn] of sections) {
    if (ONLY && !ONLY.split(",").includes(name)) continue;
    const t0 = Date.now();
    try {
      await fn();
    } catch (e) {
      console.log("ERROR", name, e.message);
      await g.shot(`error-${name}`);
      console.log("banner:", await g.txt("sx-banner"), "| right:", (await g.txt("#sx-right")).slice(0, 500));
      console.log("refused:", JSON.stringify(await g.refused()).slice(0, 1200));
      check(`${name} section stopped: ${e.message}`, false);
    }
    console.log(`-- ${name} ${((Date.now() - t0) / 1000).toFixed(0)} s`);
  }
  finish(g);
}
