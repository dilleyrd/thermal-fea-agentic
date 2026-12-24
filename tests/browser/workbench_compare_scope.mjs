// B1 browser regression: a result permission follows the ordered Compare pair (on the 3C page).
//
// Run from the repository root:  node --test tests/browser/workbench_compare_scope.mjs
//
// Starts the real Workbench with the offline scripted assistant, temporary studies and an
// isolated profile folder, solves r1 and r2 locally, then drives headless Chrome over the
// DevTools protocol. No provider call. SKIPPED when Chrome is not found (CHROME_PATH, PYTHON
// override the defaults).
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import test from "node:test";

const ROOT = resolve(import.meta.dirname, "..", "..");
const CHROME = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/usr/bin/google-chrome",
  "/usr/bin/chromium"].find((p) => p && existsSync(p));
const PYTHON = process.env.PYTHON || [join(ROOT, ".venv/Scripts/python.exe"), join(ROOT, ".venv/bin/python")].find(existsSync) || "python";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const freePort = () => new Promise((r) => { const s = createServer().listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => r(port)); }); });
const kill = (p) => { if (process.platform === "win32") spawnSync("taskkill", ["/pid", String(p.pid), "/t", "/f"], { stdio: "ignore" }); else p.kill("SIGKILL"); };
async function until(fn, what, ms = 30000) {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(50)) { try { const v = await fn(); if (v) return v; } catch { /* not yet */ } }
  throw new Error(`timed out: ${what}`);
}

const plate = (k) => ({
  schema: "thermalfea-plate-definition/1", width: { value: 100, unit: "mm" }, height: { value: 40, unit: "mm" }, depth: { value: 10, unit: "mm" },
  material: { name: `k${k}`, k: { value: k, unit: "W/(m K)" } }, mesh_size: { value: 5, unit: "mm" },
  edges: [["left", 400], ["right", 300]].map(([edge, value]) => ({ edge, kind: "fixed_temperature", temperature: { value, unit: "K" } })).concat(["bottom", "top"].map((edge) => ({ edge, kind: "adiabatic" }))),
});

/** r1 (k = 50) and r2 (k = 25), saved and solved through the owner's own routes. */
async function solvedStudy(base) {
  const token = (await (await fetch(`${base}/api/live/status`)).json()).csrf_token;
  const post = async (route, body) => {
    const r = await fetch(base + route, { method: "POST", headers: { "Content-Type": "application/json", "X-ThermalFEA-Token": token, Origin: base }, body: JSON.stringify(body) });
    const d = await r.json();
    assert.ok(r.ok, `${route}: ${JSON.stringify(d).slice(0, 300)}`);
    return d;
  };
  const v = await post("/api/study/create", { title: "Order" }), auth = { study_handle: v.study.handle, lease: v.lease };
  for (const [i, k] of [50, 25].entries()) {
    const definition = plate(k), p = (await post("/api/study/preview", { ...auth, definition, draft_seq: 2 * i + 1 })).preview;
    await post("/api/study/apply", { ...auth, operation_id: `op-browser-r${i + 1}`, proposal_id: p.proposal_id, candidate_hash: p.candidate_hash, expected_revision: i, definition, draft_seq: 2 * i + 2 });
    const plan = (await post("/api/study/run/prepare", auth)).run_plan;
    await post("/api/study/run/submit", { ...auth, plan_id: plan.plan_id, plan_digest: plan.plan_digest });
    await until(async () => (await post("/api/study/run/status", auth)).jobs.job?.phase === "verified", `Rev${i + 1} solved`);
  }
  const runs = (await post("/api/study/results", { study_handle: auth.study_handle })).runs.sort((a, b) => a.revision - b.revision).map((r) => r.run_id);
  await post("/api/study/close", auth);
  return { key: v.study.study_key, runs };
}

async function openPage(port) {
  const list = await until(async () => (await fetch(`http://127.0.0.1:${port}/json/list`)).json(), "Chrome");
  const ws = new WebSocket(list.find((t) => t.type === "page").webSocketDebuggerUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  const wait = new Map(), errors = [];
  let id = 0;
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data);
    if (d.id) { wait.get(d.id)?.(d); wait.delete(d.id); } else if (d.method === "Runtime.exceptionThrown") errors.push(d.params.exceptionDetails.exception?.description);
  };
  const send = (method, params = {}) => new Promise((r) => { id += 1; wait.set(id, r); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async (expression) => { const r = (await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })).result; if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description); return r.result.value; };
  await send("Runtime.enable");
  await send("Page.enable");
  return { ws, send, ev, errors };
}

test("Compare order and result permission stay together in the browser", { skip: CHROME ? false : "Chrome not found", timeout: 120000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), "tfea-b1-")), [port, cdp] = [await freePort(), await freePort()], base = `http://127.0.0.1:${port}`;
  const env = { ...process.env, APPDATA: join(dir, "appdata"), XDG_CONFIG_HOME: join(dir, "appdata"), PYTHONPATH: join(ROOT, "src"), QT_QPA_PLATFORM: "offscreen", MPLBACKEND: "Agg" };
  const server = spawn(PYTHON, ["-m", "thermalfea.study.workbench", "--serve", "--studies", "--live-fixture", "--port", String(port), "--studies-root", join(dir, "studies"), "--no-open"], { cwd: ROOT, env, stdio: "ignore" });
  const chrome = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${cdp}`, `--user-data-dir=${join(dir, "chrome")}`, "--no-first-run", "--window-size=1366,768", "about:blank"], { stdio: "ignore" });
  let page;
  try {
    await until(async () => (await fetch(`${base}/api/live/status`)).ok, "server", 60000);
    const { key, runs: [r1, r2] } = await solvedStudy(base);
    page = await openPage(cdp);
    const { ev } = page, q = (id) => `document.querySelector('[data-testid="${id}"]')`;
    // every request and reply of this page, so real tool payloads are compared
    await page.send("Page.addScriptToEvaluateOnNewDocument", { source: "window.__log=[];window.__drop='';const f=window.fetch.bind(window);window.fetch=(u,o)=>{if(window.__drop&&String(u).endsWith(window.__drop)){window.__drop='';return Promise.reject(new TypeError('injected'));}return f(u,o).then(r=>{r.clone().json().then(d=>window.__log.push([String(u),r.status,d])).catch(()=>{});return r;});}" });
    await page.send("Page.navigate", { url: `${base}/study.html?study=${key}` });
    const click = async (id) => { await until(() => ev(`!!${q(id)} && !${q(id)}.disabled && ${q(id)}.getClientRects().length > 0`), id); await ev(`${q(id)}.click()`); };
    const last = (route) => ev(`(window.__log.filter((x) => x[0].endsWith('${route}')).at(-1) || [])[2]`);
    const count = (route) => ev(`window.__log.filter((x) => x[0].endsWith('${route}')).length`);
    const left = (rows) => rows.find((r) => r.name === "Left condition").delta;
    // the page's own comparison has been read for exactly this ordered pair
    const shown = async (a, b) => until(async () => { const d = await last("/api/study/result/compare"); return d?.baseline?.run_id === a && d.comparison.run_id === b && d.result.loads.length && d; }, "comparison read");
    const pick = async (which, id) => { await until(() => ev(`[...(${q(`wbe-run-${which}`)}?.options || [])].some((o) => o.value === '${id}')`), `${which} ${id}`); await ev(`(() => { const s = ${q(`wbe-run-${which}`)}; s.value = '${id}'; s.dispatchEvent(new Event('change', { bubbles: true })); })()`); };
    const results = async () => { await click("sx-tab-results"); await until(() => ev(`!!${q("wbe-run-baseline")}`), "Compare"); };
    const allow = async (ids) => {
      await click("sx-tab-assistant");
      if (await ev(`!!${q("sx-fresh-chat")}`)) await click("sx-fresh-chat");
      await until(() => ev(`!!${q("sx-grants")}`), "permission panel");
      await ev(`${q("sx-grants")}.open = true`);
      for (const id of ids) await click(`sx-grant-run:${id}`);
      const order = await ev(`${q("sx-shared")}.dataset.order`);
      await click("sx-allow");
      await until(() => ev(`!!${q("sx-scope")}`), "permission");
      return order.split(" ");
    };
    const ask = async () => {
      const n = await count("/api/live/ask");
      await ev(`(() => { const t = document.getElementById('sx-ask'); t.value = 'Compare these two runs.'; t.dispatchEvent(new Event('input', { bubbles: true })); })()`);
      await click("sx-send");
      await until(async () => (await count("/api/live/ask")) > n, "reply");
      return (await last("/api/live/ask")).operations[0].result;
    };
    const ended = (state) => until(() => ev(`${q("sx-chat-expired")}?.dataset.server === '${state}'`), `permission ${state}`);

    await until(() => ev(`document.getElementById('sx-title')?.textContent === 'Order'`), "study open");
    await click("sx-stage-evaluate");
    await results();
    await pick("baseline", r1);
    await pick("comparison", r2);
    await click("wbe-section-compare");
    await click("wbe-compare-loads-Left condition");
    const direct = await shown(r1, r2);
    assert.deepEqual(await allow([r1, r2]), [r1, r2]);
    const first = await ask();
    assert.ok(Math.abs(left(first.result.loads) + 10) < 1e-3 && left(direct.result.loads) === left(first.result.loads));

    await click("sx-stage-define");
    await click("sx-stage-evaluate");
    await results();
    await sleep(800);
    assert.equal(await count("/api/live/revoke"), 0, "reading the same pair again keeps the permission");

    await click("wbe-swap");
    const reversed = await shown(r2, r1);
    await click("sx-tab-assistant");
    await ended("ended");
    assert.equal(await count("/api/live/revoke"), 1);
    assert.equal(await ev(`${q("sx-send")}.disabled`), true);
    assert.deepEqual(await allow([r1, r2]), [r2, r1], "the new baseline is shown first");
    const second = await ask();
    assert.deepEqual([second.baseline.run_id, second.comparison.run_id], [r2, r1]);
    assert.ok(Math.abs(left(second.result.loads) - 10) < 1e-3 && left(reversed.result.loads) === left(second.result.loads));

    // removing r2 ends the permission; a request that fails is not shown as confirmed
    await results();
    await ev(`window.__drop = '/api/live/revoke'`);
    await pick("baseline", "");
    await click("sx-tab-assistant");
    await ended("failed");
    assert.equal(await ev(`!!${q("sx-fresh-chat")}`), false);
    await click("sx-revoke-again");
    await ended("ended");
    assert.deepEqual(page.errors, []);
  } finally {
    page?.ws.close();
    kill(chrome);
    kill(server);
    await sleep(300);
    rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
  }
});
