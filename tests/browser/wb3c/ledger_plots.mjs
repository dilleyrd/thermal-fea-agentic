// Ledger row C33.6: named plots in the Explorer tree, and plots made from a model file's items.
// Usage: node ledger_plots.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { spawnSync } from "node:child_process";
import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { REPO, ROOT, check, finish, sleep } from "./lib.mjs";
import { MODELS, buildModels, fail, section, solveStudy, start } from "./help_results.mjs";

const J = JSON.stringify;
const python = (name, code, ...args) => {
  writeFileSync(`${MODELS}/${name}.py`, code);
  const r = spawnSync(`${REPO}/.venv/Scripts/python.exe`, [`${MODELS}/${name}.py`, REPO, ...args], { encoding: "utf-8" });
  if (r.status !== 0) throw new Error(`${name}: ${r.stderr}`);
  return JSON.parse(r.stdout);
};
const HEAD = `import json, sys
from dataclasses import asdict
sys.path.insert(0, sys.argv[1] + "/src")
from thermalfea.model.result_items import ContourItem, HistoryItem, PathItem, VectorItem
from thermalfea.study.native_plots import items_from_plots, plots_from_items
`;
const FROM_ITEMS = `${HEAD}print(json.dumps(plots_from_items([
    ContourItem("file contour", time=40.0, range_mode="manual", vmin=350.0, vmax=390.0),
    VectorItem("file arrows", time=20.0, density=10),
    HistoryItem("file history", points=[(0.05, 0.0)]),
    PathItem("file path", points=[(0.0, 0.0025), (0.05, 0.0025)], times=[20.0, 120.0]),
])))
`;
const TO_ITEMS = `${HEAD}items, losses = items_from_plots(json.load(open(sys.argv[2], encoding="utf-8"))["plots"])
print(json.dumps({"items": [[type(i).__name__, asdict(i)] for i in items], "losses": losses}))
`;

function viewsFile(dir) {
  for (const name of readdirSync(dir)) {
    const path = `${dir}/${name}`;
    if (statSync(path).isDirectory()) { const found = viewsFile(path); if (found) return found; } else if (/views.*\.json$/.test(name) && /"plots"/.test(readFileSync(path, "utf-8"))) return path;
  }
  return null;
}

buildModels();
const h = await start();
try {
  await solveStudy(h, "transient", "Cooling slab");
  // the request headers of the page, to save plots the way an import does
  await h.ev(`(()=>{const f=window.fetch; window.fetch=(u,o)=>{ if(o&&o.headers&&String(u).includes('/api/study/')) window.__headers=o.headers; return f(u,o); };})()`);
  const node = (name) => `wbp-node-plot:${name.replace(/ /g, "-")}`;
  const rowNames = () => h.ev(`[...document.querySelectorAll('[data-testid^="wbp-node-plot:"]')].map(e=>e.querySelector('.wbp-name')?.innerText||'')`);
  const menu = async (name, action) => { await h.click(`wbp-menu-plot:${name.replace(/ /g, "-")}`); await h.click(`wbp-act-${action}`); };
  const facts = () => h.txt("wbe-field-facts");
  const shows = (re) => h.wait(`${re}.test(document.querySelector('[data-testid="wbe-field-facts"]')?.innerText||'')`, 20000);

  await h.choose("wbe-step", "step 3");
  await h.click("wbe-views");
  await h.type("wbe-view-name", "late contour");
  await h.click("wbe-view-save");
  await h.wait(`!!document.querySelector('[data-testid="${node("late contour")}"]')`);
  check("C33.6 a saved plot appears under Results in the Explorer", J(await rowNames()) === J(["late contour"]) && /Results/.test(await h.txt("sx-tree")), await rowNames());

  await h.choose("wbe-step", "step 0");
  await h.click("sx-stage-define");
  await h.click(node("late contour"));
  await shows("/t = 80 s/");
  check("C33.6 Show in the tree opens Evaluate on the saved step", /t = 80 s/.test(await facts()), await facts());

  await menu("late contour", "rename");
  await h.type("wbp-rename-input", "eighty", { leave: false });
  await h.key("Enter", 13);
  await h.wait(`!!document.querySelector('[data-testid="${node("eighty")}"]')`);
  await menu("eighty", "duplicate");
  await h.wait(`!!document.querySelector('[data-testid="${node("eighty copy")}"]')`);
  check("C33.6 rename and duplicate from the tree", J(await rowNames()) === J(["eighty", "eighty copy"]), await rowNames());
  await menu("eighty copy", "delete");
  await h.wait(`!document.querySelector('[data-testid="${node("eighty copy")}"]')`);
  check("C33.6 delete from the tree; the panel lists the same plots", J(await rowNames()) === J(["eighty"]) && (await h.wait(`/Named plots \\(1\\)/.test(document.querySelector('[data-testid="sx-evaluate"]')?.innerText||'')`)), await rowNames());

  // what the page really saved converts to an item, with only the run left out
  const real = python("to", TO_ITEMS, viewsFile(ROOT));
  check("C33.6 the page's saved contour converts to a contour item at 80 s", real.items.length === 1 && real.items[0][0] === "ContourItem" && real.items[0][1].time === 80 && real.losses.length === 1 && /run it was made from/.test(real.losses[0]), real);

  // plots as an imported model file gives them: no run, a time and positions
  const made = python("from", FROM_ITEMS);
  const saved = await h.ev(`(async()=>{const b=JSON.parse(window.__got.filter(g=>g[0].endsWith('/result/views')).at(-1)[2]); const out=[];
    for (const view of ${J(made)}) { const r=await fetch('/api/study/result/views',{method:'POST',headers:window.__headers,body:JSON.stringify({study_handle:b.study_handle,lease:b.lease,action:'save',view})}); out.push(r.status); } return out; })()`);
  await h.click("sx-stage-define");
  await h.click("sx-stage-evaluate");
  await h.wait(`!!document.querySelector('[data-testid="${node("file path")}"]')`, 20000);
  check("C33.6 plots made from model items are listed in the tree", J(saved) === J([200, 200, 200, 200]) && (await rowNames()).length === 5, { saved, rows: await rowNames() });

  await h.click(node("file contour"));
  await shows("/t = 40 s/");
  await h.wait(`document.querySelector('[data-testid="wbe-contour-min"]')?.value==='350'`);
  const limits = await h.ev(`[document.querySelector('[data-testid="wbe-contour-min"]')?.value, document.querySelector('[data-testid="wbe-contour-max"]')?.value]`);
  check("C33.6 a file contour opens on the current run at 40 s with its limits", /t = 40 s/.test(await facts()) && J(limits) === J(["350", "390"]), { facts: await facts(), limits });

  await h.click(node("file arrows"));
  await shows("/t = 20 s/");
  await h.wait(`!!document.querySelector('[data-testid="wbe-contour-fill"]')`);
  await sleep(500);
  const arrows = await h.ev(`({fill: document.querySelector('[data-testid="wbe-contour-fill"]').checked, on: document.querySelector('[data-testid="wbe-contour-vectors"]').checked, legend: document.querySelector('[data-testid="sx-canvas"]').innerText})`);
  check("C33.6 a file arrow item shows arrows at 20 s without a colored field", /t = 20 s/.test(await facts()) && arrows.on && !arrows.fill && !/bands/.test(arrows.legend) && /Heat flux/.test(arrows.legend), arrows);
  await h.shot("C33.6-arrows");

  await h.click(node("file history"));
  await h.wait(`/node \\d+ \\(0\\.05, 0\\) m/.test(document.querySelector('[data-testid="sx-evaluate"]')?.innerText||'')`, 20000);
  await h.wait(`!!document.querySelector('[data-testid="sx-lower"] svg')`, 20000);
  check("C33.6 a file history finds the node at its position and plots it", /node \d+ \(0\.05, 0\) m/.test(await h.txt("sx-evaluate")) && (await h.ev(`document.querySelectorAll('[data-testid="sx-lower"] svg').length`)) >= 1, (await h.txt("sx-evaluate")).slice(-500));

  await h.click(node("file path"));
  await h.wait(`/120 s/.test(document.querySelector('[data-testid="sx-lower"]')?.innerText||'')`, 20000);
  const lower = await h.txt("sx-lower");
  check("C33.6 a file path plots its two stored times", /20 s/.test(lower) && /120 s/.test(lower), lower.slice(0, 500));
  await section(h, "paths");
  check("C33.6 the page does not scroll", await h.fits());
  await h.shot("C33.6-tree");
  finish(h);
} catch (e) {
  await fail(h, check, e);
}
