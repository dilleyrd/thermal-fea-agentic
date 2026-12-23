// Minimal Chrome DevTools Protocol client (Node 24 built-in WebSocket + fetch). Scratch only.
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";

const CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe";

export async function launch({ port = 9333, profileDir, width = 1366, height = 768 }) {
  mkdirSync(profileDir, { recursive: true });
  const proc = spawn(CHROME, [
    "--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profileDir}`,
    "--no-first-run", "--no-default-browser-check", "--disable-extensions",
    `--window-size=${width},${height}`, "about:blank",
  ], { stdio: "ignore" });
  let ver;
  for (let i = 0; i < 50; i++) {
    try { ver = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); break; }
    catch { await sleep(200); }
  }
  if (!ver) throw new Error("chrome did not start");
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const page = targets.find((t) => t.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  let id = 0;
  const pending = new Map();
  const listeners = [];
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && pending.has(msg.id)) {
      const { res, rej } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
    } else if (msg.method) listeners.forEach((f) => f(msg));
  };
  const send = (method, params = {}) => new Promise((res, rej) => {
    const mid = ++id;
    pending.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method, params }));
  });
  const c = {
    proc, send, on: (f) => listeners.push(f),
    async setViewport(w, h) {
      await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
    },
    async eval(expr) {
      const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(`eval: ${r.exceptionDetails.exception?.description || r.exceptionDetails.text}`);
      return r.result.value;
    },
    async click(x, y) {
      for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
        await send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
      }
    },
    async clickSel(sel) {
      const r = await c.eval(`(()=>{const e=document.querySelector(${JSON.stringify(sel)}); if(!e) return null; const b0=e.getBoundingClientRect(); if(b0.top<0||b0.bottom>innerHeight) e.scrollIntoView({block:'nearest'}); const b=e.getBoundingClientRect(); return {x:b.left+b.width/2,y:b.top+b.height/2}})()`);
      if (!r) throw new Error(`no element ${sel}`);
      await new Promise((ok) => setTimeout(ok, 250));
      await c.click(r.x, r.y);
      return r;
    },
    async key(key) {
      const codes = { ArrowUp: 38, ArrowDown: 40, Home: 36, End: 35, Tab: 9, Escape: 27 };
      const base = { key, code: key, windowsVirtualKeyCode: codes[key] || 0 };
      await send("Input.dispatchKeyEvent", { type: "rawKeyDown", ...base });
      await send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
    },
    async wheel(x, y, dy) {
      await send("Input.dispatchMouseEvent", { type: "mouseWheel", x, y, deltaX: 0, deltaY: dy });
    },
    async shot(path) {
      const r = await send("Page.captureScreenshot", { format: "png" });
      writeFileSync(path, Buffer.from(r.data, "base64"));
    },
    async close() { try { await send("Browser.close"); } catch { /* ignore */ } proc.kill(); },
  };
  return c;
}

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export const frames = (c, n = 2) => c.eval(`new Promise(r=>{let k=${n};const f=()=>--k?requestAnimationFrame(f):r(1);requestAnimationFrame(f)})`);
