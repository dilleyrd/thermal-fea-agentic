// Shared driver helpers: real launcher, real headless Chrome over DevTools, real mouse and keys.
// Usage: node drive.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { spawn, spawnSync } from "node:child_process";
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { launch, sleep } from "./cdp.mjs";

export const [REPO, OUT, Ws, Hs, HP, CP] = process.argv.slice(2);
export const W = +Ws, H = +Hs, PORT = +HP, CDP = +CP;
export const ROOT = `${OUT}/studies`, BASE = `http://127.0.0.1:${PORT}`;
rmSync(OUT, { recursive: true, force: true });
mkdirSync(OUT, { recursive: true });
export const results = [];
const started = Date.now();
export const check = (name, ok, info) => { results.push({ name, pass: !!ok, info }); console.log(`${ok ? "PASS" : "FAIL"} ${name}`, ok || info === undefined ? "" : JSON.stringify(info).slice(0, 900)); };
// the owner's real profile store and settings are never touched
export const env = { ...process.env, APPDATA: `${OUT}/appdata`, XDG_CONFIG_HOME: `${OUT}/appdata`, QT_QPA_PLATFORM: "offscreen", MPLBACKEND: "Agg", OMP_NUM_THREADS: "1" };
delete env.THERMALFEA_STUDIES_ROOT;

const procs = [];
process.on("exit", () => { for (const p of procs) spawnSync("taskkill", ["/pid", String(p.pid), "/t", "/f"], { stdio: "ignore" }); });

const answers = () => fetch(`${BASE}/api/live/status`).then((r) => r.ok, () => false);

/** Stop a server started here with its whole process tree, and prove that it is gone. */
export async function stopServer(p) {
  spawnSync("taskkill", ["/pid", String(p.pid), "/t", "/f"], { stdio: "ignore" }); // never kill the wrapper first: that orphans the server
  for (let i = 0; i < 100; i += 1) { if (!(await answers())) return; await sleep(100); }
  throw new Error(`the server on port ${PORT} did not stop`);
}

/** Start the real launcher, or another command that serves the same page. */
export async function serve(command = null) {
  if (await answers()) throw new Error(`port ${PORT} is already served: this run would test another process`);
  const [exe, ...args] = command || ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", `${REPO}/scripts/workbench.ps1`, "-StudiesRoot", ROOT, "-Port", String(PORT), "-NoOpen"];
  const p = spawn(exe, args, { env, stdio: ["ignore", "pipe", "pipe"] });
  p.log = "";
  p.stdout.on("data", (d) => { p.log += d; });
  p.stderr.on("data", (d) => { p.log += d; });
  procs.push(p);
  for (let i = 0; i < 300; i += 1) {
    try { if ((await fetch(`${BASE}/api/live/status`)).ok) return p; } catch { /* starting */ }
    await sleep(100);
  }
  throw new Error(`server did not start: ${p.log}`);
}

/** One browser with one page. A second call needs its own name and DevTools port. */
export async function tab({ name = "chrome", port = CDP } = {}) {
  const c = await launch({ profileDir: `${OUT}/${name}`, port, width: W, height: H });
  procs.push(c.proc);
  c.errs = []; c.reqs = []; c.failed = []; const urlOf = {};
  c.on((m) => {
    if (m.method === "Runtime.exceptionThrown") c.errs.push(m.params.exceptionDetails.exception?.description);
    if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") c.errs.push(m.params.args.map((a) => a.value || a.description).join(" "));
    if (m.method === "Network.requestWillBeSent") { c.reqs.push(m.params.request.url); urlOf[m.params.requestId] = m.params.request.url; }
    if (m.method === "Network.loadingFailed") c.failed.push(`${m.params.errorText} ${urlOf[m.params.requestId]}`);
    if (m.method === "Page.javascriptDialogOpening") c.send("Page.handleJavaScriptDialog", { accept: true }).catch(() => {});
  });
  await c.send("Network.enable"); await c.send("Page.enable"); await c.send("Runtime.enable");
  // Windows sometimes drops one local connection of a busy computer; a page that lost a script that
  // way never started, so it is loaded again and the log says so. No other fault is retried.
  const send = c.send.bind(c), dropped = () => c.failed.filter((x) => /ERR_NO_BUFFER_SPACE .*\.(js|mjs|css|html)/.test(x)).length;
  c.send = async (method, params) => {
    if (method !== "Page.navigate" && method !== "Page.reload") return send(method, params);
    let reply;
    for (let attempt = 0; attempt < 3; attempt += 1) {
      const before = dropped();
      reply = await send(method, params);
      await sleep(100);
      for (let i = 0; i < 100 && await c.eval("document.readyState!=='complete'").catch(() => true); i += 1) await sleep(50);
      if (dropped() === before) break;
      console.log("NOTE this computer dropped a local connection (ERR_NO_BUFFER_SPACE); the page is loaded again");
    }
    return reply;
  };
  await c.setViewport(W, H);
  // keep every study reply so a failure can name the exact request and reply
  await c.send("Page.addScriptToEvaluateOnNewDocument", { source: `(()=>{ const f=window.fetch.bind(window); window.__got=[]; window.__rules=[]; window.__q=[];
    const g=async(u,o)=>{ const i=window.__rules.findIndex(r=>String(u).endsWith(r.route)); if(i<0) return f(u,o); const [r]=window.__rules.splice(i,1); const a=await f(u,o); if(r.mode==='lost') throw new TypeError('Failed to fetch (reply lost by the test)'); await new Promise(z=>window.__q.push(z)); return a; };
    window.fetch=(u,o)=>g(u,o).then(r=>{ if(/\\/api\\/(study|live)\\//.test(String(u))) r.clone().json().then(d=>window.__got.push([String(u),r.status,o&&o.body,d])).catch(()=>{}); return r; }); })()` });
  const T = (id) => (/^[[#.]/.test(id) ? id : `[data-testid="${id}"]`);
  const J = JSON.stringify;
  const h = {
    c,
    ev: (e) => c.eval(e),
    txt: (id) => c.eval(`(()=>{const e=document.querySelector(${J(T(id))}); return e&&e.getClientRects().length?e.innerText:""})()`),
    vis: (id) => c.eval(`(()=>{const e=document.querySelector(${J(T(id))}); return !!e&&e.getClientRects().length>0})()`),
    wait: async (expr, ms = 15000) => { for (let i = 0; i < ms / 50; i += 1) { if (await c.eval(expr)) return true; await sleep(50); } return false; },
    waitId: (id, ms = 10000) => h.wait(`(()=>{const e=document.querySelector(${J(T(id))}); return !!e&&e.getClientRects().length>0&&!e.disabled})()`, ms),
    /** A real mouse click: the control must be enabled, on screen and not covered. */
    async click(id) {
      if (!(await h.waitId(id))) throw new Error(`not clickable: ${id}`);
      const r = await c.eval(`(()=>{const e=document.querySelector(${J(T(id))}); e.scrollIntoView({block:'nearest'}); const b=e.getBoundingClientRect();
        for(const [fx,fy] of [[.5,.5],[.5,.25],[.25,.5],[.75,.5],[.1,.5]]){ const x=b.left+b.width*fx,y=b.top+b.height*fy; const t=document.elementFromPoint(x,y); if(t&&(t===e||e.contains(t))) return {x,y}; } return null})()`);
      if (!r) throw new Error(`covered or off screen: ${id}`);
      await c.click(r.x, r.y);
      await sleep(60);
    },
    /** Click a drawn entity (a boundary is a thin line: click the middle of its path). */
    async clickEntity(dim, tag) {
      const sel = J(`[data-testid="wb-entity-${dim}-${tag}"]`);
      const r = await c.eval(`(()=>{const e=document.querySelector(${sel}); if(!e) return null; if(e.getTotalLength&&${dim}===1){const p=e.getPointAtLength(e.getTotalLength()*0.37), m=e.getScreenCTM(), q=new DOMPoint(p.x,p.y).matrixTransform(m); return {x:q.x,y:q.y}} const b=e.getBoundingClientRect(); return {x:b.left+b.width*0.3,y:b.top+b.height*0.25}})()`);
      if (!r) throw new Error(`no entity ${dim}-${tag}`);
      await c.click(r.x, r.y);
      await sleep(80);
    },
    /** Replace the text of a field and leave it the way a person does (Tab). */
    async type(id, v, { leave = true } = {}) {
      await h.click(id);
      await c.eval(`document.activeElement.select?.()`);
      await c.send("Input.insertText", { text: String(v) });
      if (leave) await h.key("Tab", 9);
      await sleep(40);
    },
    async key(key, code, modifiers = 0, text) {
      const base = { key, code: text ? `Key${key.toUpperCase()}` : key, windowsVirtualKeyCode: code, modifiers };
      await c.send("Input.dispatchKeyEvent", { type: "rawKeyDown", ...base });
      await c.send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
    },
    /** Choose a select option by its visible text. */
    async choose(id, label) {
      if (!(await h.waitId(id))) throw new Error(`no select: ${id}`);
      const ok = await c.eval(`(()=>{const s=document.querySelector(${J(T(id))}); const o=[...s.options].find(o=>o.text===${J(label)}||o.text.startsWith(${J(label)})); if(!o) return [...s.options].map(o=>o.text); s.scrollIntoView({block:'nearest'}); s.focus(); s.value=o.value; s.dispatchEvent(new Event('change',{bubbles:true})); return true})()`);
      if (ok !== true) throw new Error(`no option ${label} in ${id}: ${J(ok)}`);
      await sleep(80);
    },
    replies: (route) => c.eval(`window.__got.filter(g=>g[0].endsWith(${J(route)})).map(g=>({status:g[1],body:g[2],data:g[3]}))`),
    /** The next reply of a route is held until release() ("reply") or never arrives ("lost"). */
    hold: (route, mode = "reply") => c.eval(`window.__rules.push({route:${J(route)},mode:${J(mode)}});1`),
    held: () => h.wait("window.__q.length>0", 30000),
    release: () => c.eval("(()=>{const z=window.__q.shift(); if(z) z(); return !!z})()"),
    refused: () => c.eval(`window.__got.filter(g=>g[1]>=400).map(g=>({route:g[0],status:g[1],body:String(g[2]).replace(/"(lease|study_handle)":"[^"]*",?/g,''),error:g[3].error,code:g[3].error_code}))`),
    /** A picture; the shell itself (page, workspace, columns) must never have scrolled. */
    async shot(name) {
      const moved = await c.eval(`[document.documentElement,document.body,...['sx-ws','sx-left','sx-center','sx-right'].map(i=>document.getElementById(i))].filter(e=>e&&(e.scrollTop||e.scrollLeft)).map(e=>e.id||e.tagName)`);
      if (moved.length) check(`the workspace stays in place at ${name}`, false, moved);
      return c.shot(`${OUT}/${name}-${W}.png`);
    },
    fits: () => c.eval(`document.documentElement.scrollWidth<=innerWidth && document.documentElement.scrollHeight<=innerHeight+1`),
  };
  return h;
}

export function finish(t) {
  const urls = t.c.reqs.filter((u) => !/^(http:\/\/127\.0\.0\.1|data:|blob:|about:|chrome)/.test(u));
  check("no request left this computer", urls.length === 0, urls.slice(0, 3));
  if (t.c.failed.length) console.log("failed requests:", t.c.failed.slice(0, 6), "\nserver log:", procs[0].log.slice(-2500));
  check("no page errors", t.c.errs.length === 0, t.c.errs.slice(0, 5));
  writeFileSync(`${OUT}/trace.json`, JSON.stringify({ size: `${W}x${H}`, seconds: (Date.now() - started) / 1000, results }, null, 1));
  const bad = results.filter((r) => !r.pass).length;
  console.log(`${results.length - bad} passed, ${bad} failed, ${((Date.now() - started) / 1000).toFixed(0)} s`);
  process.exit(bad ? 1 : 0);
}

export { sleep };
