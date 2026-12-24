// The assistant's connection on the study page, over a scripted provider (serve_live_mock.py):
// off by default, profile, first send and its consent, decline, cost, permission end, refused
// calls, return to offline, and a restart that keeps the budget. No network, no real key.
// Usage: node connection.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { readFileSync, writeFileSync } from "node:fs";
import { BASE, OUT, PORT, REPO, check, finish, serve, sleep, stopServer, tab } from "../wb3c/lib.mjs";

const J = JSON.stringify;
const command = [`${REPO}/.venv/Scripts/python.exe`, `${REPO}/tests/browser/wb3e/serve_live_mock.py`, `${OUT}/mock`, String(PORT), "0.25"];
const TWO = "Create two adjoining 50 x 40 mm rectangles, 10 mm deep, each with k = 50 W/(m·K), 400 K at the left, 300 K at the right, insulated top and bottom, and contact conductance 1,000 W/(m²·K). Use a 5 mm global mesh.";
let server = await serve(command);
const h = await tab();
const count = async (route) => (await h.replies(route)).length;
const waitText = (id, re, ms = 20000) => h.wait(`(()=>{const e=document.querySelector(${J(id.startsWith("#") ? id : `[data-testid="${id}"]`)}); return !!e&&${re}.test(e.innerText)})()`, ms);
const ledger = () => readFileSync(`${OUT}/mock/budget/ledger.jsonl`, "utf8").trim().split("\n").map((l) => JSON.parse(l));
const kinds = (k) => ledger().filter((r) => r.kind === k).length;
async function send(q) {
  if (!(await h.vis("sx-ask"))) await h.click("sx-tab-assistant");
  await h.type("sx-ask", q, { leave: false });
  await h.click("sx-send");
}
async function ask(q, consent = false) {
  const n = await count("/api/live/ask");
  await send(q);
  if (consent) { await h.waitId("sx-consent", 20000); await h.click('[data-consent="yes"]'); }
  if (!(await h.wait(`window.__got.filter(g=>g[0].endsWith('/api/live/ask')).length>${n}`, 30000))) throw new Error(`no answer: ${q}`);
  await sleep(500);
  return (await h.replies("/api/live/ask")).at(-1);
}
const dialog = async () => { if (!(await h.vis("sx-connection"))) await h.click("sx-mode"); await h.waitId("sx-connection"); await sleep(200); return h.txt("sx-connection"); };
const close = async () => { await h.key("Escape", 27); await sleep(200); };

try {
  await h.c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-create", 20000);
  await h.type("sx-new-title", "Connection", { leave: false });
  await h.click("sx-create");
  await h.waitId("sx-start-assistant");
  await h.click("sx-start-assistant");
  await sleep(300);
  check("K1 the connection button is visible at this size", await h.vis("sx-mode"));
  check("K1 a live start sends nothing by itself", kinds("reserve") === 0 && (await count("/api/live/ask")) === 0);
  await h.shot("k1-start");
  let text = await dialog();
  await h.shot("k2-dialog");
  check("K2 the dialog names the mode, consent and enforced budget", /Consent/i.test(text) && /not given/.test(text) && /enforced \$0\.25/.test(text), text);

  // ---- a question that was not sent keeps its words when another profile is chosen
  await close();
  await send("Written before the profile");
  await h.waitId("sx-consent", 20000);
  await h.click("sx-consent-cancel");
  await sleep(500);
  await dialog();

  // ---- a profile through the form
  if (!(await h.vis("sx-conn-name"))) await h.click('[data-testid="sx-new-profile"] > summary');
  await h.type("sx-conn-name", "Evaluation");
  await h.choose("sx-conn-effort", "medium");
  await h.click("sx-conn-create");
  check("K2 the saved profile is in use", await waitText("sx-profiles", "/Evaluation[\\s\\S]*in use/"), await h.txt("sx-connection"));
  text = await h.txt("sx-connection");
  check("K2 model, limits and pinned route are stated", /openai\/gpt-6-luna/.test(text) && /8192 output tokens, reasoning medium/.test(text) && /no fallback/.test(text), text);
  await h.shot("k3-profile");
  await close();
  check("K2 the unsent words are still in the composer, unsent", (await h.ev("document.querySelector('[data-testid=\"sx-ask\"]').value")) === "Written before the profile" && (await count("/api/live/ask")) === 0);
  check("K2 the header names a test provider, never live", /^Simulated test provider · gpt-6-luna$/.test(await h.txt("sx-mode")), await h.txt("sx-mode"));

  // ---- first send: consent, declined, then given
  await send("What can you do here?");
  await h.waitId("sx-consent", 20000);
  await h.shot("k4-consent");
  text = await h.txt("sx-consent");
  check("K3 the first send asks and names model, destination, scope and cost", /gpt-6-luna/.test(text) && /OpenRouter/.test(text) && /cost|billed/i.test(text), text);
  await h.click("sx-consent-cancel");
  await sleep(500);
  check("K3 declined: nothing was sent", kinds("reserve") === 0 && (await count("/api/live/ask")) === 0);
  check("K3 the unsent words are back in the composer, not in the conversation", (await h.ev("document.querySelector('[data-testid=\"sx-ask\"]').value")) === "What can you do here?" && !/What can you do/.test(await h.txt("sx-chat")));
  await h.shot("k5-declined");
  const first = await ask(TWO, true);
  check("K3 after consent the question is answered with a proposal", first.status === 200 && first.data.proposals.length === 1, first.data.error);
  check("K4 every provider call was reserved, then settled", kinds("reserve") === 2 && kinds("settle") === 2, ledger().slice(1));
  check("K4 the page shows the reported cost", /\$0\.0008 reported for 2 calls/.test(await h.txt("sx-live")), await h.txt("sx-live"));
  await h.shot("k6-answered");

  // ---- the owner saves: the permission ends and the next question needs a new one
  await h.click("sx-adopt");
  await h.waitId("sx-apply", 20000);
  await h.click("sx-apply");
  check("K5 Rev1 is saved by the owner", await waitText("sx-rev", "/Saved Rev1/"));
  await h.click("sx-stage-define");
  if (!(await h.vis("sx-assistant"))) await h.click("sx-tab-assistant");
  check("K5 the save ended the permission", await waitText("#sx-assistant", "/ended because Rev1 was saved/"), (await h.txt("#sx-assistant")).slice(-400));
  text = await dialog();
  check("K5 the page says that a new session does not remember", /will not remember them/.test(await h.txt("sx-chat-expired")));
  check("K5 the dialog says consent has ended", /ended/.test(text), text);
  await h.shot("k7-expired");
  await close();
  await h.click('#sx-assistant [data-sx-act="fresh-chat"]');
  await sleep(300);

  const many = await ask("simulate many tool calls", true);
  check("K5 the page states that ThermalFEA's limit ended the question", /limit of the model profile: .*limit \(50\) reached/.test(await h.txt("sx-limit")), [many.status, many.data.error, await h.txt("sx-limit")]);
  await h.shot("k7c-tool-limit");

  // ---- a lost reply stays reserved in full; the next call no longer fits
  const lost = await ask("simulate lost reply");
  check("K6 a lost reply is reported and its bound stays held", kinds("hold") === 1 && /held for 1 unresolved/.test(await h.txt("sx-live")), [lost.status, lost.data.error, await h.txt("sx-live")]);
  await h.shot("k8-lost");
  await ask("simulate lost reply");
  await ask("simulate lost reply");
  const sent = kinds("reserve");
  const over = await ask("What can you do here?");
  check("K6 a call that does not fit is refused before sending", kinds("reserve") === sent && ledger().at(-1).code === "spend_limit_reached", [over.status, over.data, ledger().at(-1)]);
  text = await h.txt("#sx-assistant");
  check("K6 the page gives the reason", /evaluation budget is free/.test(text), text.slice(-500));
  await h.shot("k9-over-budget");

  // ---- back to offline
  await dialog();
  await h.click("sx-conn-offline");
  check("K7 the assistant is off", await h.wait(`document.querySelector('[data-testid="sx-mode"]').textContent==='Assistant off'`), await h.txt("sx-mode"));
  await h.shot("k10-off-dialog");
  await close();
  check("K7 the page says why it ended and offers nothing to send with", /returned to offline/.test(await h.txt("#sx-assistant")) && (await h.vis("sx-live-off")), (await h.txt("#sx-assistant")).slice(-400));
  await h.shot("k11-off");
  check("K7 the study is untouched", /Saved Rev1/.test(await h.txt("sx-rev")));

  // ---- a restart continues the same budget
  const before = ledger().length;
  await h.click("sx-close");
  await h.waitId("sx-create", 20000);
  await stopServer(server);
  server = await serve(command);
  await h.c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-create", 20000);
  const again = await (await fetch(`${BASE}/api/live/status`)).json();
  check("K8 after a restart the held amounts still count", again.spending.budget.unresolved_calls === 3 && ledger().length === before, again.spending.budget);
  check("K8 the ledger holds no key and no question", !/sk-or|simulate|rectangles/.test(readFileSync(`${OUT}/mock/budget/ledger.jsonl`, "utf8")));
  check("the page does not scroll", await h.fits());
  writeFileSync(`${OUT}/ledger.json`, J(ledger(), null, 1));
} catch (e) {
  console.log("ERROR", e.message);
  await h.shot("error");
  console.log("banner:", await h.txt("sx-banner"), "| right:", (await h.txt("#sx-right")).slice(0, 900));
  console.log("refused:", J(await h.refused()).slice(0, 1200));
  check(`connection: ${e.message}`, false);
}
finish(h);
