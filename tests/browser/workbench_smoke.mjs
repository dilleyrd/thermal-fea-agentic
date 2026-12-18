// Offline browser smoke test for the Workbench (WB-31, 2C.0.3).
//
// Run from the repository root:  node --test tests/browser/workbench_smoke.mjs
//
// Starts tests/browser/serve_fixture.py (offline fixture, temporary data, free port) and a
// headless Chrome driven over the DevTools protocol using only Node built-ins (fetch,
// WebSocket). Synthetic traces and replies are injected from this file; nothing test-only is
// served from web/workbench. If Chrome is not found the test is reported as SKIPPED (set
// CHROME_PATH to point at a Chrome/Chromium/Edge binary). Python defaults to the repo .venv;
// override with PYTHON.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import test from "node:test";

const ROOT = resolve(import.meta.dirname, "..", "..");

function findChrome() {
  if (process.env.CHROME_PATH !== undefined) {
    return existsSync(process.env.CHROME_PATH) ? process.env.CHROME_PATH : null;
  }
  const candidates = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ].filter(Boolean);
  return candidates.find((p) => existsSync(p)) || null;
}

function findPython() {
  if (process.env.PYTHON) return process.env.PYTHON;
  const win = join(ROOT, ".venv", "Scripts", "python.exe");
  const nix = join(ROOT, ".venv", "bin", "python");
  return existsSync(win) ? win : existsSync(nix) ? nix : "python";
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function startServer(dir, delay) {
  const proc = spawn(findPython(), [join(ROOT, "tests", "browser", "serve_fixture.py"), dir,
    String(delay)], { cwd: ROOT, stdio: ["ignore", "pipe", "pipe"] });
  return new Promise((res, rej) => {
    let out = "";
    const timer = setTimeout(() => rej(new Error(`server did not start: ${out}`)), 60000);
    proc.stdout.on("data", (b) => {
      out += b;
      const m = /READY (\S+)/.exec(out);
      if (m) {
        clearTimeout(timer);
        res({ proc, url: m[1] });
      }
    });
    proc.stderr.on("data", (b) => {
      out += b;
    });
    proc.on("exit", (code) => rej(new Error(`server exited ${code}: ${out}`)));
  });
}

async function launchChrome(chrome, profileDir) {
  const port = 9400 + Math.floor(Math.random() * 400);
  const proc = spawn(chrome, ["--headless=new", `--remote-debugging-port=${port}`,
    `--user-data-dir=${profileDir}`, "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--window-size=1366,768", "about:blank"], { stdio: "ignore" });
  let list;
  for (let i = 0; i < 100 && !list; i += 1) {
    try {
      list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    } catch {
      await sleep(150);
    }
  }
  if (!list) throw new Error("Chrome DevTools endpoint did not start");
  const ws = new WebSocket(list.find((t) => t.type === "page").webSocketDebuggerUrl);
  await new Promise((r, j) => {
    ws.onopen = r;
    ws.onerror = j;
  });
  let id = 0;
  const pending = new Map();
  const errors = [];
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && pending.has(msg.id)) {
      const { res, rej } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) rej(new Error(JSON.stringify(msg.error)));
      else res(msg.result);
    } else if (msg.method === "Runtime.exceptionThrown") {
      errors.push(msg.params.exceptionDetails.exception?.description || "exception");
    }
  };
  const send = (method, params = {}) =>
    new Promise((res, rej) => {
      id += 1;
      pending.set(id, { res, rej });
      ws.send(JSON.stringify({ id, method, params }));
    });
  const evaluate = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true,
      returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description);
    return r.result.value;
  };
  const click = async (x, y) => {
    for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
      await send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
    }
  };
  const wheel = (x, y, dy) => send("Input.dispatchMouseEvent", { type: "mouseWheel", x, y,
    deltaX: 0, deltaY: dy });
  return { proc, send, evaluate, click, wheel, errors, close: () => {
    try {
      ws.close();
    } catch {
      /* ignore */
    }
    proc.kill();
  } };
}

// Synthetic, schema-shaped trace (16 events) used only for navigation measurements.
const TRACE_JS = `(id, n, status) => ({
  request_id: id, question: "Synthetic " + id, status,
  termination: status === "running" ? null : "stop", events: Array.from({ length: n },
  (_, i) => ({ seq: i + 1, type: i === n - 1 && status !== "running" ? "question_completed"
  : "provider_started", request_id: id, elapsed_ms: (i + 1) * 10,
  ts_utc: "2026-12-18T00:00:00Z", payload: { summary: "event " + (i + 1) } })),
  invocations: [], counts: {}, limits: {}, summary: {} })`;

test("Workbench browser smoke (navigation, follow, math, runner progress)", async (t) => {
  const chrome = findChrome();
  if (!chrome) {
    t.skip("SKIPPED: Chrome/Chromium not found (set CHROME_PATH). Browser proof missing.");
    return;
  }
  const dir = mkdtempSync(join(tmpdir(), "tfea-smoke-"));
  const { proc: server, url } = await startServer(join(dir, "data"), 0.35);
  const b = await launchChrome(chrome, join(dir, "chrome"));
  try {
    await b.send("Page.enable");
    await b.send("Runtime.enable");
    await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768,
      deviceScaleFactor: 1, mobile: false });
    await b.send("Page.navigate", { url });
    for (let i = 0; i < 100; i += 1) {
      if (await b.evaluate("!!document.querySelector('#tree [data-id], #tree li, #tree button')")) break;
      await sleep(100);
    }
    await b.evaluate("import('/state.js').then((m) => { window.__s = m.store; return 1; })");
    await b.evaluate(`window.__mk = ${TRACE_JS}`);
    const settle = async () => {
      await sleep(280);
      await b.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))");
    };
    const M = (seq) => b.evaluate(`(() => { const l = document.querySelector('.insp-ev-list');
      const r = l.querySelector('[data-insp-event-seq="${seq}"]');
      const on = l.querySelector('.insp-ev-btn.on');
      return { st: l.scrollTop, top: r ? r.getBoundingClientRect().top : null,
        sel: on ? +on.dataset.inspEventSeq : null,
        follow: document.querySelector('[data-exec-follow]')?.textContent.trim() }; })()`);
    const center = (sel) => b.evaluate(`(() => { const e = document.querySelector(${JSON.stringify(sel)});
      if (!e) throw new Error("missing " + ${JSON.stringify(sel)});
      const r0 = e.getBoundingClientRect();
      if (r0.top < 0 || r0.bottom > innerHeight) e.scrollIntoView({ block: "nearest" });
      const r = e.getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`);

    // 1. Completed overflowing trace: #10 -> visible #11 keeps row and scroll offset.
    await b.evaluate(`(() => { const s = window.__s; const c = s.getState();
      s.setState({ assistantMode: "live", liveSession: { ...c.liveSession, authorized: true,
        conversationId: "conv-smoke", busy: false, traces: [window.__mk("rq-done", 16, "answer_ready")],
        messages: [{ who: "user", text: "Resistance?" }, { who: "assistant", status: "answer_ready",
          text: "Series resistance:\\n\\n\\\\[R=\\\\frac{L}{kA}\\\\]", calculations: [] }] },
        inspector: { ...c.inspector, mode: "dock", tab: "Execution", selectedRequestId: "rq-done" },
        feedVersion: (c.feedVersion || 0) + 1 }); return 1; })()`);
    await settle();
    await b.evaluate(`(() => { const l = document.querySelector('.insp-ev-list');
      l.scrollTop = l.querySelector('[data-insp-event-seq="8"]').offsetTop; return 1; })()`);
    await settle();
    let p = await center('.insp-ev-list [data-insp-event-seq="10"]');
    await b.click(p.x, p.y);
    await settle();
    const before = await M(11);
    p = await center('.insp-ev-list [data-insp-event-seq="11"]');
    await b.click(p.x, p.y);
    await settle();
    const after = await M(11);
    assert.equal(after.sel, 11);
    assert.ok(Math.abs(after.top - before.top) <= 1, `row moved ${before.top} -> ${after.top}`);
    assert.ok(Math.abs(after.st - before.st) <= 1, `scroll moved ${before.st} -> ${after.st}`);

    // 2. Running trace: Follow latest pauses on backward scroll; appends keep the view.
    await b.evaluate(`(() => { const s = window.__s; const c = s.getState();
      s.setState({ liveSession: { ...c.liveSession, busy: true,
        traces: [...c.liveSession.traces, window.__mk("rq-run", 16, "running")] },
        inspector: { ...c.inspector, selectedRequestId: "rq-run" } }); return 1; })()`);
    await settle();
    assert.equal((await M()).follow, "Following latest");
    const append = (n) => b.evaluate(`(() => { const s = window.__s; const c = s.getState();
      s.setState({ liveSession: { ...c.liveSession, traces: c.liveSession.traces.map((t) =>
        t.request_id === "rq-run" ? window.__mk("rq-run", t.events.length + ${n}, "running") : t) } });
      return 1; })()`);
    await append(1);
    await settle();
    assert.equal((await M()).sel, 17);
    p = await center(".insp-ev-list");
    await b.wheel(p.x, p.y, -300);
    await settle();
    const paused = await M();
    assert.ok(paused.follow.startsWith("Follow latest") && paused.follow !== "Following latest");
    await append(2);
    await settle();
    const held = await M();
    assert.equal(held.sel, 17);
    assert.ok(Math.abs(held.st - paused.st) <= 1, "paused view moved on append");
    assert.match(held.follow, /2 newer/);
    p = await center("[data-exec-follow]");
    await b.click(p.x, p.y);
    await settle();
    assert.equal((await M()).sel, 19);

    // 3. A representative equation is typeset in the conversation pane.
    await b.evaluate(`(() => { const s = window.__s; const c = s.getState();
      s.setState({ inspector: { ...c.inspector, mode: "closed" },
        liveSession: { ...c.liveSession, busy: false, traces: [] },
        feedVersion: (c.feedVersion || 0) + 1 }); return 1; })()`);
    let typeset = false;
    for (let i = 0; i < 40 && !typeset; i += 1) {
      typeset = await b.evaluate("!!document.querySelector('#chat-feed .katex-display')");
      if (!typeset) await sleep(100);
    }
    assert.ok(typeset, "equation was not typeset");

    // 4. Runner progress across successive questions (offline fixture, held calls).
    await b.evaluate(`(async () => { const s = window.__s; const tok = s.getState().liveStatus.csrf_token;
      const post = (p, body) => fetch(p, { method: "POST", headers: { "Content-Type":
        "application/json", "X-ThermalFEA-Token": tok }, body: JSON.stringify(body) }).then((r) => r.json());
      await post("/api/live/runner/suites/save", { suite: { schema: "thermalfea-prompt-suite/1",
        suite_id: "smoke", name: "Smoke", source: { kind: "sample", sample_key: "wall" },
        prompts: [{ id: "S1", text: "What is the heat rate?", references: [] },
                  { id: "S2", text: "What is the joint drop?", references: [] },
                  { id: "S3", text: "Explain the wall.", references: [] }] } });
      return 1; })()`);
    p = await center("#runner-btn");
    await b.click(p.x, p.y);
    await sleep(800);
    await b.evaluate(`(() => { const sel = document.querySelector('#inv-suite'); sel.value = 'smoke';
      sel.dispatchEvent(new Event('change', { bubbles: true })); return 1; })()`);
    await sleep(200);
    await b.evaluate(`(() => { document.querySelector('[data-act="agent"][value="active"]').click();
      return 1; })()`);
    await sleep(200);
    p = await center('[data-act="review"]');
    await b.click(p.x, p.y);
    await sleep(700);
    const reviewText = await b.evaluate("document.querySelector('#runner-body').innerText");
    assert.match(reviewText, /Offline simulation/);
    assert.match(reviewText, /simulated by the offline fixture/);
    p = await center('[data-act="start"]');
    await b.click(p.x, p.y);
    const seen = new Set();
    let final = null;
    for (let i = 0; i < 150; i += 1) {
      const v = await b.evaluate(`(() => { const t = document.querySelector('#runner-body').innerText;
        const m = /Question (\\d+) of 3/.exec(t); return { q: m ? +m[1] : null,
        done: /Investigation complete/.test(t),
        dl: !document.querySelector('[data-act="download"]')?.disabled }; })()`);
      if (v.q) seen.add(v.q);
      if (v.done && v.dl) {
        final = v;
        break;
      }
      await sleep(80);
    }
    assert.ok(final, "runner did not complete");
    assert.ok(seen.size >= 2, `expected progress across questions, saw ${[...seen]}`);
    assert.deepEqual(b.errors, []);
  } finally {
    b.close();
    server.kill();
    await sleep(300);
    rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
});
