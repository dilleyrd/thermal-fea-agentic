// Ledger C08.1-C08.5, C08.7, C12, N01: files, copies, imports, exports, recent studies, restart.
// Usage: node tests/browser/wb3c/ledger_files.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT [new,open,...]
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { BASE, OUT, REPO, ROOT, check, env, finish, serve, sleep, stopServer, tab } from "./lib.mjs";
import * as f from "./help_files.mjs";

const FIX = `${OUT}/fixtures`;
mkdirSync(FIX, { recursive: true });
const EXAMPLES = `${REPO}/src/thermalfea/gui/examples`;
const example = (name) => JSON.parse(readFileSync(`${EXAMPLES}/${name}.tfea`, "utf8"));
const sha = (path) => createHash("sha256").update(readFileSync(path)).digest("hex");
const put = (name, data) => { const p = `${FIX}/${name}`; writeFileSync(p, typeof data === "string" ? data : JSON.stringify(data)); return p; };
const near = (a, b, tol = 1e-9) => Math.abs(a - b) <= tol * Math.max(1, Math.abs(b));

let server = await serve();
const h = await tab();
const c = h.c;
const J = JSON.stringify;
const only = (process.argv[8] || "").split(",").filter(Boolean);
const tree = () => h.txt("sx-tree");
const closeTool = async () => { if (await h.ev(`document.getElementById('sx-tool').open`)) await h.click("sx-tool-close"); };
const list = async () => (await (await fetch(`${BASE}/api/study/list`, { method: "POST", headers: { "Content-Type": "application/json", "X-ThermalFEA-Token": (await (await fetch(`${BASE}/api/live/status`)).json()).csrf_token }, body: "{}" })).json()).studies;
const drawn = (dim) => h.ev(`document.querySelectorAll('[data-testid^="wb-entity-${dim}-"]').length`);
const fields = () => h.ev(`Object.fromEntries([...document.querySelectorAll('[data-testid^="wbp-field-"]')].filter(e=>e.getClientRects().length).map(e=>[e.dataset.testid.slice(10), e.tagName==='SELECT'?e.selectedOptions[0]?.text:e.value]))`);
async function node(id) { await h.click("sx-stage-define"); await h.click(`wbp-node-${id}`); await sleep(400); }

async function home() {
  await c.send("Page.navigate", { url: `${BASE}/study.html` });
  await h.waitId("sx-studies", 20000);
  await sleep(700);
}
async function studiesDialog() {
  if (!(await h.ev(`document.getElementById('sx-dialog').open`))) await h.click("sx-studies");
  await h.waitId("sx-files-new");
}
/** Leave the unsaved-work question, if it is shown. */
async function leave(choice = "leave") {
  await sleep(250);
  if (await h.vis(`sx-choice-${choice}`)) { await h.click(`sx-choice-${choice}`); return true; }
  return false;
}
async function newDialog() { await studiesDialog(); await h.click("sx-files-new"); await leave(); await h.waitId("wbt-file"); }
async function blank(kind, title) {
  await newDialog();
  if (title) await h.type("wbt-title", title, { leave: false });
  const n = await f.replyCount(h, "files/new-from");
  await h.click(`wbt-new-blank-${kind}`);
  return f.waitStudy(h, n);
}
async function openExampleStudy(id) {
  await newDialog();
  const n = await f.replyCount(h, "files/new-from");
  await h.click(`wbt-example-${id}`);
  return f.waitStudy(h, n);
}
/** Upload through the file input and wait for the server's answer (or the page's refusal). */
async function give(path) {
  const n = await f.replyCount(h, "files/upload");
  const before = await h.txt("wbt-error");
  await f.upload(h, path);
  await h.wait(`window.__got.filter(g=>g[0].endsWith('files/upload')).length>${n} || (document.querySelector('[data-testid="wbt-error"]')?.innerText||'')!==${J(before)}`, 30000);
  await sleep(500);
  return (await f.replyCount(h, "files/upload")) > n ? f.lastReply(h, "files/upload") : null;
}
async function openCopy(route = "files/new-from") {
  const n = await f.replyCount(h, route);
  await h.click("wbt-copy");
  return f.waitStudy(h, n, route);
}
async function openListed(key) {
  await studiesDialog();
  await h.click(`sx-open-${key}`);
  await leave();
  await h.wait(`!document.getElementById('sx-dialog').open && !!document.querySelector('[data-testid="wbp-node-mesh:settings"]')`, 20000);
  await sleep(400);
}
const currentKey = () => h.ev(`(()=>{for(let i=window.__got.length-1;i>=0;i--){const k=window.__got[i][3]?.study?.study_key; if(window.__got[i][1]<300&&k) return k;} return ''})()`);
async function exportFile(kind, name, { results = false } = {}) {
  await studiesDialog();
  await h.click("sx-files-export");
  await h.waitId(`wbt-build-${kind}`);
  if (results) await h.click("wbt-include-results");
  await h.click(`wbt-build-${kind}`);
  await h.waitId(`wbt-download-${kind}`, 30000);
  const said = await h.txt(`wbt-built-${kind}`);
  const got = await f.download(h, `wbt-download-${kind}`, name);
  await closeTool();
  return { ...got, said };
}
/** The physics of a model file, without identities, for comparing two files. */
const physics = (m) => ({
  analysis: m.analysis, geometry: m.geometry.map(({ id, ...g }) => g),
  materials: Object.fromEntries(Object.entries(m.materials).map(([k, v]) => [k, [v.k, v.rho, v.cp]])),
  regions: m.regions.map((r) => [r.selection, r.material, r.thickness]),
  bcs: m.bcs.map((b) => [b.type, b.selection, b.T ?? b.q ?? b.h ?? b.Q, b.T_inf]),
  contacts: (m.contacts || []).map((x) => [x.selection, x.conductance ?? x.resistance]),
  mesh: [m.mesh_settings.element_shape, m.mesh_settings.order, m.mesh_settings.global_size, m.mesh_settings.curve_divisions],
});
const stable = (v) => JSON.stringify(v, (_, x) => (x && typeof x === "object" && !Array.isArray(x) ? Object.fromEntries(Object.entries(x).sort()) : x));
const sameModel = (a, b) => stable(physics(a)) === stable(physics(b));
const unsaved = async () => /Unsaved/.test(await h.txt("sx-draft"));
const runsOf = async (key) => (await list()).find((s) => s.study_key === key)?.runs;

/** STEP with a hole, BREP without, and a solid that leaves the plane (project gmsh). */
function makeCad() {
    f.py(["-c", `
import sys, gmsh
out = sys.argv[1]
gmsh.initialize(); gmsh.option.setNumber('General.Terminal', 0)
def make(name, hole, box=False):
    gmsh.clear(); occ = gmsh.model.occ
    if box:
        occ.addBox(0, 0, 0, 10, 10, 10)
    else:
        r = occ.addRectangle(0, 0, 0, 100, 50)
        if hole:
            d = occ.addDisk(30, 25, 0, 10, 10); occ.cut([(2, r)], [(2, d)])
    occ.synchronize(); gmsh.write(out + '/' + name)
make('plate.step', True); make('plate.brep', False); make('solid.step', False, True)
gmsh.finalize()
`, FIX]);
}

const sections = {
  async new() {
    for (const kind of ["planar", "axisymmetric"]) {
      await blank(kind);
      check(`C08.1 a new ${kind} study has no geometry, part, material or load`, (await drawn(2)) === 0 && /Unsaved|No unsaved|^$/.test(await h.txt("sx-draft")) && !/V-\d/.test(await tree()), await tree());
      await node("mesh:settings");
      const mesh = await fields();
      const size = Object.entries(mesh).find(([k]) => /size/.test(k));
      check(`C08.1 new ${kind}: default mesh size is 0.01 m (shown as 10 mm)`, /^10( mm)?$/.test(size?.[1] || "") || /^0\.01( m)?$/.test(size?.[1] || ""), mesh);
      await node("initial:settings");
      const initial = await fields();
      check(`C08.1 new ${kind}: default initial temperature is 293.15 K`, Object.values(initial).some((v) => /^293\.15( K)?$|^20( °C)?$/.test(v)), initial);
      await h.shot(`C08.1-${kind}`);
    }
    const model = await f.read(h, "model", { which: "draft" });
    check("C08.1 the new model records its analysis as axisymmetric", model.model.analysis === "axisymmetric", model.model.analysis);
  },

  async open() {
    const legacy = put("legacy contact 'q' & é.tfea", readFileSync(`${EXAMPLES}/v35_thermal_contact.tfea`, "utf8"));
    const before = sha(legacy);
    await newDialog();
    const reply = await give(legacy);
    const summary = await h.txt("wbt-summary");
    check("C08.2 a schema 1 file is read and its version shown", reply?.status === 200 && /schema version\s+1/i.test(summary) && /contacts\s+1/i.test(summary), summary);
    await h.click("wbt-inspect");
    await h.waitId("wbt-inspection");
    const seen = await h.txt("wbt-inspection");
    check("C08.2 read-only inspection lists the contact and creates nothing", /Contacts/.test(seen) && /Nothing was created/.test(seen), seen.slice(0, 500));
    await h.shot("C08.2-inspect");
    const studies = (await list()).length;
    await openCopy();
    const exported = JSON.parse((await exportFile("model", "legacy-migrated.tfea")).bytes);
    check("C08.2 the copy is migrated to schema 2 and marks the old contact as legacy", exported.schema_version === 2 && exported.contacts[0]?.legacy === true && sameModel(exported, example("v35_thermal_contact")), [exported.schema_version, exported.contacts]);
    check("C08.2 the source file bytes are unchanged", sha(legacy) === before);
    check("C08.2 opening a copy makes exactly one study", (await list()).length === studies + 1);
    const good = readFileSync(`${EXAMPLES}/v01_slab.tfea`, "utf8");
    const bad = [
      ["truncated.tfea", good.slice(0, 700), /not a readable ThermalFEA model/],
      ["notjson.tfea", "hello, this is not a model", /content is not what its extension says/],
      ["future.tfea", JSON.stringify({ ...example("v01_slab"), schema_version: 99 }), /schema version 99.*newer version/],
      ["empty.tfea", "{}", /schema_version/],
      ["report.pdf", "%PDF-1.4", /Choose a file of type \.tfea/],
      ["fake.step", "not a step file", /content is not what its extension says/],
      ["fake.zip", "PK nope", /content is not what its extension says/],
    ];
    const count = (await list()).length;
    await newDialog();
    for (const [name, data, reason] of bad) {
      await give(put(name, data));
      const said = await h.txt("wbt-error");
      check(`C08.2 ${name} is refused with a readable reason`, reason.test(said) && !/Traceback|[A-Z]:\\/.test(said) && !(await h.vis("wbt-copy")), said);
      if (name === "truncated.tfea") await h.shot("C08.2-corrupt");
    }
    check("C08.2 refused files create no study", (await list()).length === count);
    await closeTool();
  },

  async save() {
    await openExampleStudy("V-01");
    await node("load:" + (await h.ev(`[...document.querySelectorAll('[data-testid^="wbp-node-load:"]')][0].dataset.testid.split('load:')[1]`)));
    await h.type("wbp-field-T", 450);
    await h.wait(`/Unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent)`);
    await f.save(h);
    check("C08.3 Save keeps the edit as revision Rev1", /Saved Rev1/.test(await h.txt("sx-rev")) && !(await unsaved()), await h.txt("sx-rev"));
    const first = await currentKey();
    const out = await exportFile("model", "saved-as.tfea");
    const model = JSON.parse(out.bytes);
    check("C08.3 Save As downloads a .tfea in SI with the edited 450 K", out.name.endsWith(".tfea") && model.bcs[0].T.value === 450 && model.geometry[0].width === 0.1, [out.name, model.bcs[0].T]);
    await newDialog();
    await give(out.path);
    await openCopy();
    const again = JSON.parse((await exportFile("model", "saved-as-again.tfea")).bytes);
    check("C08.3 the downloaded file reopens with the same physics", sameModel(again, model), physics(again));
    await openListed(first);
    await studiesDialog();
    const n = await f.replyCount(h, "files/new-from");
    await h.click("sx-files-copy");
    await h.wait(`window.__got.filter(g=>g[0].endsWith('files/new-from')).length>${n}`, 30000);
    await sleep(800);
    const second = await currentKey();
    const title = await h.txt("sx-title");
    check("C08.3 Save a copy opens a second study of its own", second !== first && /copy$/.test(title), title);
    await f.save(h);
    const copy = JSON.parse((await exportFile("model", "copy.tfea")).bytes);
    check("C08.3 the copy holds the saved values", sameModel(copy, model));
    await openListed(first);
    check("C08.3 the original stays at its saved revision", /Saved Rev1/.test(await h.txt("sx-rev")) && !(await unsaved()), await h.txt("sx-rev"));
  },

  async unsaved() {
    await blank("planar", "Keep me");
    await h.click("sx-start-geometry");
    await h.waitId("wbp-field-width");
    for (const [k, v] of [["x", 0], ["y", 0], ["width", 40], ["height", 20]]) await h.type(`wbp-field-${k}`, v);
    await h.click("wbp-create");
    await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===1`);
    const key = await currentKey();
    await studiesDialog();
    await h.click("sx-files-new");
    await h.waitId("sx-choice-stay");
    const asked = await h.txt("sx-confirm");
    check("C08.4 opening another study asks what to do with the unsaved work", /Unsaved work/.test(asked) && (await h.vis("sx-choice-leave")) && (await h.vis("sx-choice-discard")), asked);
    await h.shot("C08.4-ask");
    await h.click("sx-choice-stay");
    check("C08.4 Keep working stays with the draft", (await h.txt("sx-title")) === "Keep me" && (await unsaved()) && (await drawn(2)) === 1);
    if (await h.ev(`document.getElementById('sx-dialog').open`)) await h.click("#sx-dialog-close");

    await studiesDialog();
    await h.click("sx-files-new");
    await h.click("sx-choice-discard");
    await h.waitId("wbt-file");
    await closeTool();
    await h.click("wbp-undo");
    await sleep(700);
    check("C08.4 closing the file chooser keeps the study open and editable, nothing discarded", /Editing here/.test(await h.txt("sx-access")) && (await drawn(2)) === 0 && !/Error|refused|no longer/i.test(await h.txt("sx-banner")), [await h.txt("sx-banner"), await drawn(2)]);
    await h.click("wbp-redo");
    await sleep(700);

    await openExampleStudy("V-02"); // newDialog chooses "keep the draft"
    await studiesDialog();
    await h.click(`sx-open-${key}`);
    await leave("leave");
    check("C08.4 a kept draft is offered again", await h.waitId("sx-recover-continue", 20000), await h.txt("sx-banner"));
    await h.click("sx-recover-continue");
    await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===1`);
    check("C08.4 continuing brings back the rectangle", (await drawn(2)) === 1 && (await unsaved()));

    await studiesDialog();
    await h.click("sx-files-new");
    await h.click("sx-choice-discard");
    await h.waitId("wbt-file");
    const n = await f.replyCount(h, "files/new-from");
    await h.click("wbt-example-V-02");
    await f.waitStudy(h, n);
    await openListed(key);
    check("C08.4 a discarded draft is not offered again", !(await h.vis("sx-recover-continue")) && (await drawn(2)) === 0, await h.txt("sx-banner"));

    await h.click("sx-start-geometry");
    await h.waitId("wbp-field-width");
    for (const [k, v] of [["x", 0], ["y", 0], ["width", 10], ["height", 10]]) await h.type(`wbp-field-${k}`, v);
    await h.click("wbp-create");
    await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===1`);
    await h.click("sx-close");
    await h.waitId("sx-choice-stay");
    check("C08.4 Close study also asks about the unsaved work", /Unsaved work/.test(await h.txt("sx-confirm")), await h.txt("sx-confirm"));
    await h.click("sx-choice-stay");
    check("C08.4 and Keep working leaves the study open with its rectangle", (await currentKey()) === key && (await drawn(2)) === 1 && (await h.vis("sx-close")));
  },

  async recent() {
    await home();
    await blank("planar", "Alpha study");
    const a = await currentKey();
    await f.post(h, "model/undo");
    await blank("planar", "Beta study");
    const order = async () => { await studiesDialog(); return h.ev(`[...document.querySelectorAll('[data-testid^="sx-study-study-"]')].map(r=>r.querySelector('b').textContent)`); };
    const made = await order();
    check("C08.5 the newest study is listed first", made[0] === "Beta study", made.slice(0, 4));
    await h.click("#sx-dialog-close");
    await sleep(1100);
    await openListed(a);
    const used = await order();
    check("C08.5 a study opened from the list moves to the top (order by last use)", used[0] === "Alpha study", used.slice(0, 4));
    await h.shot("C08.5-list");
    const titles = await h.txt("sx-study-list");
    check("C08.5 the list shows titles, never folders or paths", !/[A-Z]:\\|\/studies\//.test(titles), titles.slice(0, 200));
    await h.click("sx-clear-recent");
    await h.wait(`!document.querySelector('[data-testid="sx-last-opened"]')`);
    const cleared = await h.ev(`[...document.querySelectorAll('[data-testid^="sx-study-study-"]')].map(r=>r.querySelector('b').textContent)`);
    check("C08.5 Clear forgets when studies were opened and removes no study", cleared.length === used.length && !(await h.vis("sx-last-opened")) && !(await h.vis("sx-clear-recent")), cleared);
    await h.click("#sx-dialog-close");
  },

  async results() {
    await openExampleStudy("V-01");
    await f.save(h);
    await f.solve(h);
    const run = await f.evaluate(h);
    const [t] = await f.probe(h, run, 0.03, 0.005);
    check("C08.7 solved: T(0.03 m) = 370 K", near(t.value, 370), t);
    const key = await currentKey();
    await h.click("sx-close");
    await h.waitId("sx-files-new");
    await openListed(key);
    check("C08.7 a reopened solved study shows its results as current", /Rev1 solved/.test(await h.txt("sx-state")), await h.txt("sx-state"));
    await f.evaluate(h);
    check("C08.7 and evaluates the same run without a new job", (await runsOf(key)) === 1 && /Rev1/.test(await h.txt("wbe-run-facts-0")), await runsOf(key));
    await node("load:" + (await h.ev(`document.querySelector('[data-testid^="wbp-node-load:"]').dataset.testid.split('load:')[1]`)));
    await h.type("wbp-field-T", 500);
    await h.wait(`/Unsaved/.test(document.querySelector('[data-testid="sx-draft"]').textContent)`);
    await f.save(h);
    const state = await h.txt("sx-state");
    check("C08.7 after an edit and save, the old results are not shown as Rev2's", !/Rev2 solved/.test(state), state);
    await h.click("sx-stage-evaluate");
    await sleep(2500);
    const page = await h.ev(`document.getElementById('sx-right').innerText`);
    check("C08.7 Evaluate names the earlier revision of the old results", /Rev1/.test(page) && /earlier|previous|not .*current|out of date|older/i.test(page), page.slice(0, 600));
    await h.shot("C08.7-stale");
  },

  async external() {
    // results made outside the Workbench, with their model inside
    const model = put("outside.tfea", readFileSync(`${EXAMPLES}/v01_slab.tfea`, "utf8"));
    f.py(["-m", "thermalfea.cli", "solve", model, "-o", `${FIX}/outside.tfea.h5`]);
    const before = sha(`${FIX}/outside.tfea.h5`);
    const studies = (await list()).length;
    await newDialog();
    const reply = await give(`${FIX}/outside.tfea.h5`);
    const summary = await h.txt("wbt-summary");
    check("C08.7 an external results file is read with its model", reply?.status === 200 && /nodes\s+22/i.test(summary) && /steps\s+1/i.test(summary), summary);
    await h.click("wbt-inspect");
    await h.waitId("wbt-inspection");
    const seen = await h.txt("wbt-inspection");
    check("C08.7 read-only inspection states the stored results (22 nodes, complete)", /V-01 slab/.test(seen) && /complete/.test(seen) && /22/.test(seen) && !/[{}]|"/.test(seen), seen);
    await h.shot("C08.7-external");
    check("C08.7 inspection creates no study and leaves the file unchanged", (await list()).length === studies && sha(`${FIX}/outside.tfea.h5`) === before);
    await openCopy();
    check("C08.7 an editable copy takes the model, not the unverified results", !/solved/.test(await h.txt("sx-state")) && (await runsOf(await currentKey())) === 0 && (await drawn(2)) === 1, await h.txt("sx-state"));
  },

  async cad() {
    makeCad();
    f.py(["-c", `
import sys, ezdxf
doc = ezdxf.new('R2010'); doc.units = 4; msp = doc.modelspace()
msp.add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
msp.add_circle((30, 25), 10)
msp.add_text('note', height=3).set_placement((5, 5))
doc.saveas(sys.argv[1])
`, `${FIX}/plate.dxf`]);
    // an outline an older program wrote badly: refused, naming the file the owner chose
    put("broken.dxf", "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n2\n10\n0\n20\n0\n0\nENDSEC\n0\nEOF\n");
    await blank("planar", "Broken outline");
    await h.click("sx-start-import");
    await h.click("sx-choice-cad");
    await h.waitId("wbt-file");
    await give(`${FIX}/broken.dxf`);
    const broken = await h.txt("wbt-error");
    check("C12.2 a damaged DXF is refused, naming the chosen file and no server file", /broken\.dxf/.test(broken) && !/tmp\w+\.dxf|Traceback|[A-Z]:\\/.test(broken), broken);
    await closeTool();
    const area = 100 * 50 - Math.PI * 100;

    async function cadDialog(title) {
      await blank("planar", title);
      await h.click("sx-start-import");
      await h.click("sx-choice-cad");
      await h.waitId("wbt-file");
    }
    async function preview(file) {
      const before = await f.replyCount(h, "files/geometry-preview");
      await give(`${FIX}/${file}`);
      await h.wait(`window.__got.filter(g=>g[0].endsWith('files/geometry-preview')).length>${before}`, 30000);
      await sleep(400);
    }
    async function imported(id, file, holes) {
      const n = await f.replyCount(h, "model/edit");
      await h.click("wbt-import");
      await h.wait(`window.__got.filter(g=>g[0].endsWith('model/edit')).length>${n} && !document.getElementById('sx-tool').open`, 30000);
      await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===1`, 20000);
      const edit = (await f.replyCount(h, "model/edit")) > n ? await f.lastReply(h, "model/edit") : null;
      check(`${id} ${file}: the import is accepted into the draft`, edit?.status === 200, edit ? edit.data.error : ["no edit request", await h.txt("sx-tool"), await h.txt("sx-banner")]);
      const d = (await f.read(h, "model")).model.drawing;
      const size = [d.bbox_m[2] - d.bbox_m[0], d.bbox_m[3] - d.bbox_m[1]];
      const want = holes ? area / 1e6 : 0.005;
      check(`${id} ${file}: imported as 0.1 m by 0.05 m`, near(size[0], 0.1, 1e-4) && near(size[1], 0.05, 1e-4), size);
      check(`${id} ${file}: surface area ${want.toFixed(6)} m² (${holes ? "one hole" : "no hole"})`, near(d.surfaces[0].area_m2, want, 2e-3) && d.surfaces[0].loops.length === 1 + holes, [d.surfaces[0].area_m2, d.surfaces[0].loops.length]);
    }
    const saved = [];
    for (const [id, file, holes] of [["C12.1", "plate.step", 1], ["C12.1", "plate.brep", 0], ["C12.2", "plate.dxf", 1]]) {
      await cadDialog(`Import ${file.split(".")[1]}`);
      const before = sha(`${FIX}/${file}`);
      await preview(file);
      const scale = await h.ev(`document.querySelector('[data-testid="wbt-scale"]').value`);
      const extents = await h.txt("wbt-extents");
      check(`${id} ${file}: at scale ${scale} the preview reads 100 × 50 mm`, scale === "0.001" && /^100 × 50 mm$/.test(extents.trim()), [scale, extents]);
      if (file === "plate.dxf") {
        const said = await h.txt("wbt-geometry-preview");
        check("C12.2 the unsupported TEXT entity is reported as ignored", /TEXT/.test(said) && /ignor|unsupported|drop/i.test(said), said);
        const all = await h.txt("sx-tool");
        check("C12.2 the DXF warnings name no server file", !/tmp\w+\.dxf/.test(all), all.match(/.*tmp\w+\.dxf.*/)?.[0]);
      }
      await h.shot(`${id}-${file.split(".")[1]}-preview`);
      await imported(id, file, holes);
      check(`${id} ${file}: the source file is unchanged`, sha(`${FIX}/${file}`) === before);
      await f.save(h);
      saved.push([id, file, await currentKey(), (await f.read(h, "model")).model.drawing.surfaces[0].area_m2]);
      await h.shot(`${id}-${file.split(".")[1]}-imported`);
    }
    // a changed scale needs a new preview before it can be imported
    await cadDialog("Scale check");
    await preview("plate.brep");
    await h.click("wbt-scale-m");
    await h.wait(`/100000 × 50000 mm/.test(document.querySelector('[data-testid="wbt-extents"]')?.innerText||'')`);
    check("C12.1 one file unit = 1 m previews 100000 × 50000 mm", /100000 × 50000 mm/.test(await h.txt("wbt-extents")), await h.txt("wbt-extents"));
    await h.type("wbt-scale", "-2");
    await h.click("wbt-preview");
    check("C12.1 a negative scale is refused and cannot be imported", /positive/.test(await h.txt("wbt-error")) && (await h.ev(`document.querySelector('[data-testid="wbt-import"].wbt-btn, button[data-act="import"]').disabled`)), await h.txt("wbt-error"));
    await give(`${FIX}/solid.step`);
    await sleep(1500);
    const solid = await h.txt("sx-tool");
    check("C12.1 a solid that leaves the z = 0 plane is refused with the reason", /z = 0/.test(solid) && !(await h.ev(`!!document.querySelector('button[data-act="import"]:not([disabled])')`)), solid.slice(0, 500));
    await h.shot("C12.1-refused-solid");
    await closeTool();
    check("C12.1 refused imports leave the model empty", (await drawn(2)) === 0);
    sections.saved = saved;
  },

  async restart() {
    await openExampleStudy("V-01");
    await f.save(h);
    await f.solve(h);
    const run = await f.evaluate(h);
    const t0 = (await f.probe(h, run, 0.03, 0.005))[0].value;
    const key = await currentKey();
    const title = await h.txt("sx-title");

    const zip = await exportFile("portable", "with-results.zip", { results: true });
    const zipSha = sha(zip.path);
    const names = f.py(["-I", "-c", "import sys,zipfile;print('\\n'.join(zipfile.ZipFile(sys.argv[1]).namelist()))", zip.path]);
    check("C08.3 the portable archive carries the solved results", /\.h5/.test(names), names);
    const scrub = f.py(["-I", "-c", "import sys,zipfile;z=zipfile.ZipFile(sys.argv[1]);print(sum(z.read(n).count(sys.argv[2].encode())+z.read(n).count(b'\"lease\"') for n in z.namelist() if n.endswith('.json')))", zip.path, OUT]);
    check("C08.3 the archive holds no local path or editing lease", scrub.trim() === "0", scrub);
    await newDialog();
    await give(zip.path);
    await openCopy();
    const other = await currentKey();
    check("C08.3 the imported archive is its own study, still solved", other !== key && /Rev1 solved/.test(await h.txt("sx-state")), await h.txt("sx-state"));
    const again = await f.evaluate(h);
    const t1 = (await f.probe(h, again, 0.03, 0.005))[0].value;
    check("C08.3 its results give the same 370 K without a new job", near(t1, 370) && t1 === t0 && (await runsOf(other)) === (await runsOf(key)), [t0, t1, await runsOf(other)]);
    check("C08.3 the source archive is unchanged", sha(zip.path) === zipSha);
    await h.shot("C08.3-portable");

    await openListed(key);
    const v1 = await exportFile("model_schema1", "schema1.tfea");
    const one = JSON.parse(v1.bytes);
    check("C08.3 the schema 1 export says version 1 and holds no internal identities", one.schema_version === 1 && !/"uid"/.test(v1.bytes.toString()), [one.schema_version, v1.said]);
    check("C08.3 the schema 1 export has the same physics as the source example", sameModel(one, example("v01_slab")), physics(one));
    f.py(["-m", "thermalfea.cli", "info", v1.path]);
    await newDialog();
    await give(v1.path);
    await openCopy();
    const back = JSON.parse((await exportFile("model", "schema1-back.tfea")).bytes);
    check("C08.3 the schema 1 file re-imports with the same physics", sameModel(back, one));

    await openListed(key);
    for (const s of sections.saved || []) s.push(await runsOf(s[2]));
    const runs = await runsOf(key);
    const counted = (await list()).length;
    await stopServer(server);
    server = await serve();
    await home();
    await h.wait(`!!document.querySelector('[data-testid="sx-title"]')`);
    await sleep(800);
    check("C08.5 every study is still listed after a restart", (await list()).length === counted, [counted, (await list()).length]);
    if ((await h.txt("sx-title")) !== title || !/Editing here/.test(await h.txt("sx-access"))) await openListed(key);
    else if (await h.ev(`document.getElementById('sx-dialog').open`)) await h.click("#sx-dialog-close");
    await openListed(key);
    check("C08.5 the study reopens from the list after a restart", (await h.txt("sx-title")) === title && /Saved Rev1/.test(await h.txt("sx-rev")), [await h.txt("sx-title"), await h.txt("sx-rev")]);
    check("C08.7 after the restart Rev1 is still solved, with no new job", /Rev1 solved/.test(await h.txt("sx-state")) && (await runsOf(key)) === runs, [await h.txt("sx-state"), runs]);
    const after = await f.evaluate(h);
    check("C08.7 and its stored temperature is read again", after === run && (await f.probe(h, after, 0.03, 0.005))[0].value === t0, [run, after]);
    for (const [id, file, k, a] of sections.saved || []) {
      await openListed(k);
      const d = (await f.read(h, "model")).model.drawing;
      check(`${id} ${file}: reopened offline after the restart with the same geometry`, d.surfaces.length === 1 && near(d.surfaces[0].area_m2, a, 1e-12), d.surfaces[0]?.area_m2);
    }
  },

  async names() {
    await home();
    await studiesDialog();
    const count = (await list()).length;
    await h.type("sx-new-title", `<img src=x onerror="window.__xss=1"> & "q"`, { leave: false });
    await h.click("sx-create");
    await sleep(900);
    const said = `${await h.txt("sx-banner")}`;
    check("C08.3 a title with markup characters is refused with the allowed characters", /letters, digits/i.test(said) && (await list()).length === count, said);
    if (await h.ev(`document.getElementById('sx-dialog').open`)) await h.click("#sx-dialog-close");
    const evil = example("v01_slab");
    evil.name = `<img src=x onerror="window.__xss=1"> & "slab"`;
    evil.bcs[0].name = `<b>hot</b> & 'a'`;
    await newDialog();
    await give(put("a&b 'quoted' é.tfea", evil));
    const summary = await h.txt("wbt-summary");
    check("C08.2 a file name with quotes and accents is shown as written", summary.includes("a&b 'quoted' é.tfea") && summary.includes(evil.name), summary);
    await h.click("wbt-inspect");
    await h.waitId("wbt-inspection");
    check("C08.2 markup in names is shown as text in the inspection", (await h.txt("wbt-inspection")).includes(evil.bcs[0].name) && !(await h.ev(`!!window.__xss || !!document.querySelector('#sx-tool img')`)));
    await openCopy();
    const title = await h.txt("sx-title");
    check("C08.3 the copy gets a safe title and keeps the object names as text", !/[<>"&]/.test(title) && (await tree()).includes(evil.bcs[0].name) && !(await h.ev(`!!window.__xss || !!document.querySelector('#sx-tree img, #sx-tree b')`)), [title, (await tree()).slice(0, 400)]);
    await h.shot("C08.3-names");
  },

  async summary() {
    for (const id of ["V-35", "V-27"]) {
      await openExampleStudy(id);
      const out = await exportFile("model", `info-${id}.tfea`);
      const cli = f.py(["-m", "thermalfea.cli", "info", out.path]);
      const n = (re) => +(cli.match(re)?.[1] ?? NaN);
      await h.click("sx-menu");
      await h.click("sx-tool-summary");
      await h.waitId("wbt-mesh", 30000);
      const counts = await h.txt("wbt-counts");
      const mesh = await h.txt("wbt-mesh");
      const geo = cli.match(/(\d+) surfaces, (\d+) curves, (\d+) points/);
      const listed = counts.match(/(\d+) surfaces?, (\d+) curves?, (\d+) points?/);
      check(`N01 ${id}: geometry counts equal those of thermalfea info (${geo?.[0]})`, !!geo && !!listed && [1, 2, 3].every((i) => listed[i] === geo[i]), [counts, cli]);
      for (const [label, value] of [["Materials", n(/Materials: (\d+)/)], ["Parts", n(/Regions: (\d+)/)], ["Loads and boundary conditions", n(/Loads\/BCs: (\d+)/)], ["Contacts", n(/Contacts: (\d+)/)]]) {
        check(`N01 ${id}: ${label} ${value}`, new RegExp(`${label}\\s+${value}(\\n|$)`).test(counts), counts);
      }
      check(`N01 ${id}: streams ${n(/Streams: +(\d+)/)}`, new RegExp(`Streams\\s+${n(/Streams: +(\d+)/)} stream`).test(counts), counts);
      const nodes = n(/(\d+) nodes/), cells = n(/(\d+) elements/), angle = n(/minimum angle ([\d.]+)/), aspect = n(/aspect ratio ([\d.]+)/);
      check(`N01 ${id}: ${nodes} nodes and ${cells} elements`, new RegExp(`Nodes\\s+${nodes}\\n`).test(mesh) && new RegExp(`Elements\\s+${cells} \\(`).test(mesh), mesh);
      check(`N01 ${id}: smallest angle ${angle}° and aspect ratio ${aspect}`, mesh.includes(angle.toFixed(1)) && mesh.includes(aspect.toFixed(2)), mesh);
      await h.shot(`N01-${id}`);
      check(`N01 ${id}: the page does not scroll with the summary open`, await h.fits());
      await closeTool();
    }
    await blank("planar");
    await h.click("sx-menu");
    await h.click("sx-tool-summary");
    await h.waitId("wbt-mesh-none");
    check("N01 a blank study says there is nothing to mesh", /no surfaces/.test(await h.txt("wbt-mesh-none")) && /0 surfaces, 0 curves, 0 points/.test(await h.txt("wbt-counts")), await h.txt("wbt-model-summary"));
    await closeTool();
  },

  async keys() {
    await home();
    await blank("planar", "Keys");
    await h.click("sx-start-geometry");
    await h.waitId("wbp-field-width");
    for (const [k, v] of [["x", 0], ["y", 0], ["width", 40], ["height", 20]]) await h.type(`wbp-field-${k}`, v);
    await h.click("wbp-create");
    await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===1`);
    const key = await currentKey();
    const reviewing = async () => (await h.waitId("sx-review-card", 20000)) && !(await h.ev(`document.getElementById('sx-dialog').open||document.getElementById('sx-tool').open||document.getElementById('sx-confirm').open`));
    for (const [from, act] of [["opening another study", async () => { await studiesDialog(); await h.click("sx-files-new"); }], ["Close study", () => h.click("sx-close")]]) {
      await h.click("sx-stage-define");
      await act();
      await h.waitId("sx-choice-save");
      await h.shot("C08.4-save-choice");
      await h.click("sx-choice-save");
      check(`C08.4 Save… from ${from} opens Review of this draft`, (await reviewing()) && (await currentKey()) === key, await h.txt("sx-banner"));
      check(`C08.4 Save… from ${from} approves nothing`, /Rev0/.test(await h.txt("sx-rev")) && (await unsaved()), await h.txt("sx-rev"));
    }
    await h.click("sx-apply");
    await f.waitText(h, "sx-rev", "/Saved Rev1/");

    await h.ev(`window.__keys=[]; window.addEventListener('keydown',e=>{ if(e.ctrlKey) window.__keys.push([e.key,e.defaultPrevented]) })`);
    const ctrl = async (k, code) => { await h.key(k, code, 2); await sleep(700); };
    await h.click("sx-stage-define");
    await ctrl("s", 83);
    check("C08.3 Ctrl+S with nothing changed says there is nothing to save", /Nothing to save/.test(await h.txt("sx-banner")) && /Saved Rev1/.test(await h.txt("sx-rev")), await h.txt("sx-banner"));
    await node("geometry:" + (await h.ev(`document.querySelector('[data-testid^="wbp-node-geometry:"]').dataset.testid.split('geometry:')[1]`)));
    await h.type("wbp-field-width", 60, { leave: false });
    await ctrl("s", 83);
    check("C08.3 Ctrl+S with a value still in its field sends it and opens Review", (await h.waitId("sx-review-card", 20000)) && /Saved Rev1/.test(await h.txt("sx-rev")) && /60/.test(await h.txt("sx-review-card")), await h.txt("sx-review-card"));
    await h.shot("C08.3-ctrl-s");
    await ctrl("o", 79);
    check("C08.2 Ctrl+O opens the Studies dialog", await h.ev(`document.getElementById('sx-dialog').open && !!document.querySelector('[data-testid="sx-study-list"]')`));
    const keys = await h.ev(`window.__keys.filter(k=>k[0]==='s'||k[0]==='o')`);
    check("C08.3 the browser's own save and open dialogs are prevented", keys.length === 3 && keys.every((k) => k[1] === true), keys);
    await h.click("#sx-dialog-close");
  },

  async menus() {
    await openExampleStudy("V-01");
    const open = () => h.ev(`[...document.querySelectorAll('details.sx-menu[open], details.wbg-menu[open], .wbp-menu')].map(e=>e.id||e.className)`);
    const show = {
      Tools: () => h.click("sx-menu"),
      View: () => h.click("wbg-view"),
      "tree row": () => h.click('[data-testid^="wbp-menu-geometry:"]'),
    };
    for (const [name, act] of Object.entries(show)) {
      await act();
      const shown = (await open()).length === 1;
      await h.key("Escape", 27);
      await sleep(200);
      check(`C08.4 the ${name} menu closes on Escape`, shown && (await open()).length === 0, [shown, await open()]);
      await act();
      await h.click("sx-title");
      await sleep(200);
      check(`C08.4 the ${name} menu closes on a click outside`, (await open()).length === 0, await open());
      await act();
      await h.key("o", 79, 2); // Ctrl+O: to the Studies dialog with the menu still open
      await sleep(600);
      await h.click("sx-files-new");
      await leave();
      await h.waitId("wbt-file");
      const n = await f.replyCount(h, "files/new-from");
      await h.click("wbt-example-V-02");
      await f.waitStudy(h, n);
      check(`C08.4 the ${name} menu is closed after switching study`, (await open()).length === 0 && /V-02/.test(await h.txt("sx-title")), [await open(), await h.txt("sx-title")]);
    }
  },

  async arcs() {
    f.py(["-c", `
import sys, ezdxf
doc = ezdxf.new('R2010'); doc.units = 4; msp = doc.modelspace()
msp.add_line((0, 0), (100, 0)); msp.add_line((100, 0), (100, 50))
msp.add_open_spline([(100, 50), (75, 80), (25, 80), (0, 50)], degree=3)
msp.add_arc((0, 25), 25, 90, 270)
doc.saveas(sys.argv[1])
`, `${FIX}/curved.dxf`]);
    // rectangle 100 x 50, a half disc of radius 25 on the left and the area under the Bezier top
    const x = (t) => 100 * (1 - t) ** 3 + 225 * (1 - t) ** 2 * t + 75 * (1 - t) * t ** 2;
    const g = (t) => -90 * t * (1 - t) * (x(t + 1e-6) - x(t - 1e-6)) / 2e-6;
    let bump = 0;
    for (let i = 0, n = 2000; i <= n; i += 1) bump += (i === 0 || i === n ? 1 : i % 2 ? 4 : 2) * g(i / n) / (3 * n);
    const area = (5000 + Math.PI * 625 / 2 + bump) / 1e6;
    await blank("planar", "Curved outline");
    await h.click("sx-start-import");
    await h.click("sx-choice-cad");
    const before = await f.replyCount(h, "files/geometry-preview");
    await give(`${FIX}/curved.dxf`);
    await h.wait(`window.__got.filter(g=>g[0].endsWith('files/geometry-preview')).length>${before}`, 30000);
    await sleep(500);
    const extents = (await h.txt("wbt-extents")).trim();
    check("C12.2 ARC and SPLINE outline previews as 125 × 72.5 mm", extents === "125 × 72.5 mm", extents);
    await h.shot("C12.2-arc-spline-preview");
    await h.click("wbt-import");
    await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===1 && !document.getElementById('sx-tool').open`, 30000);
    const d = (await f.read(h, "model")).model.drawing;
    check(`C12.2 ARC and SPLINE outline encloses ${area.toFixed(7)} m²`, near(d.surfaces[0].area_m2, area, 1e-5) && d.curves.length === 5, [d.surfaces[0]?.area_m2, area, d.curves.length]);
    await h.shot("C12.2-arc-spline");
  },

  async relink() {
    makeCad();
    await blank("planar", "With a CAD file");
    await h.click("sx-start-import");
    await h.click("sx-choice-cad");
    const before = await f.replyCount(h, "files/geometry-preview");
    await give(`${FIX}/plate.step`);
    await h.wait(`window.__got.filter(g=>g[0].endsWith('files/geometry-preview')).length>${before}`, 30000);
    await sleep(500);
    await h.click("wbt-import");
    await h.wait(`document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===1 && !document.getElementById('sx-tool').open`, 30000);
    const area = (await f.read(h, "model")).model.drawing.surfaces[0].area_m2;
    const out = await exportFile("model", "with-cad.tfea");
    await newDialog();
    await give(out.path);
    await openCopy();
    check("C12.1 a model without its CAD file names the missing file", await h.waitId("sx-missing-file") && /missing: plate\.step\./.test(await h.txt("sx-missing-file")) && !/unresolved:/.test(await h.ev(`document.body.innerText`)) && (await drawn(2)) === 0, await h.txt("sx-recovery"));
    await h.shot("C12.1-missing-file");
    await h.click("sx-relink");
    await give(`${FIX}/plate.brep`);
    check("C12.1 a file of another type is refused for it", /Choose a file of type \.step, \.stp/.test(await h.txt("wbt-error")), await h.txt("wbt-error"));
    const n = await f.replyCount(h, "model/relink");
    await give(`${FIX}/plate.step`);
    await h.wait(`window.__got.filter(g=>g[0].endsWith('model/relink')).length>${n} && !document.getElementById('sx-tool').open && document.querySelectorAll('[data-testid^="wb-entity-2-"]').length===1`, 30000);
    const d = (await f.read(h, "model")).model.drawing;
    check("C12.1 choosing the file again restores the same geometry", d.surfaces.length === 1 && near(d.surfaces[0].area_m2, area, 1e-12) && !(await h.vis("sx-missing-file")), [d.surfaces[0]?.area_m2, area, await h.txt("sx-recovery")]);
    await f.save(h);
    check("C12.1 the relinked model saves", /Saved Rev1/.test(await h.txt("sx-rev")), await h.txt("sx-rev"));
    await h.shot("C12.1-relinked");
  },

  async input() {
    await home();
    await newDialog();
    for (const [name, mib, limit] of [["big.tfea", 11, 10], ["big.zip", 65, 64]]) {
      writeFileSync(`${FIX}/${name}`, Buffer.alloc(mib * 1024 * 1024, 32));
      const n = await f.replyCount(h, "files/upload");
      await give(`${FIX}/${name}`);
      const said = await h.txt("wbt-error");
      check(`C08.2 a ${mib} MB ${name} is refused with the ${limit} MB limit, nothing sent`, new RegExp(`${mib} MB; the limit for this upload is ${limit} MB`).test(said) && (await f.replyCount(h, "files/upload")) === n, said);
    }
    const dropped = put("dropped.tfea", readFileSync(`${EXAMPLES}/v01_slab.tfea`, "utf8"));
    const at = await h.ev(`(()=>{const e=document.querySelector('[data-testid="wbt-drop"]'); e.scrollIntoView({block:'center'}); const b=e.getBoundingClientRect(); return {x:b.left+b.width*0.8,y:b.top+b.height/2}})()`);
    const n = await f.replyCount(h, "files/upload");
    for (const type of ["dragEnter", "dragOver", "drop"]) await c.send("Input.dispatchDragEvent", { type, ...at, data: { items: [], files: [dropped.replaceAll("/", "\\")], dragOperationsMask: 1 } });
    await h.wait(`window.__got.filter(g=>g[0].endsWith('files/upload')).length>${n}`, 20000);
    await sleep(500);
    const summary = await h.txt("wbt-summary");
    check("C08.2 a file dropped on the upload area is read", /dropped\.tfea/.test(summary) && /V-01 slab/.test(summary), summary);
    await closeTool();

    await newDialog();
    const made = await f.replyCount(h, "files/new-from");
    await h.click("wbt-new-plate");
    await f.waitStudy(h, made);
    await h.shot("C08.6-plate");
    await f.save(h);
    await f.solve(h);
    const run = await f.evaluate(h);
    const m = JSON.parse((await exportFile("model", "plate.tfea")).bytes);
    check("C08.6 the rectangular plate is 100 × 40 × 10 mm, k 50, 400 and 300 K, 5 mm mesh", near(m.geometry[0].width, 0.1) && near(m.geometry[0].height, 0.04) && near(m.regions[0].thickness, 0.01) && Object.values(m.materials)[0].k.value === 50 && stable(m.bcs.filter((b) => b.T).map((b) => b.T.value).sort()) === "[300,400]" && near(m.mesh_settings.global_size, 0.005), [m.geometry[0], m.regions[0].thickness, m.mesh_settings.global_size]);
    const [t] = await f.probe(h, run, 0.05, 0.02);
    check("C08.6 the plate's center is 350 K", near(t.value, 350, 1e-9), t);
    const flows = (await f.read(h, "result/heat_flows", { run_id: run })).flows.map((q) => q.value_W).sort((a, b) => a - b);
    check("C08.6 the plate carries 20 W (k A ΔT / L)", flows.length >= 2 && near(flows[0], -20, 1e-9) && near(flows.at(-1), 20, 1e-9) && flows.slice(1, -1).every((q) => Math.abs(q) < 1e-9), flows);
  },

  async missing() {
    // ezdxf taken away from a restarted server: a stand-in that fails to import shadows it
    mkdirSync(`${OUT}/no-ezdxf/ezdxf`, { recursive: true });
    writeFileSync(`${OUT}/no-ezdxf/ezdxf/__init__.py`, "raise ImportError('not installed')\n");
    await stopServer(server);
    env.PYTHONPATH = `${OUT}/no-ezdxf`.replaceAll("/", "\\");
    server = await serve();
    await home();
    await blank("planar", "No DXF reader");
    await h.click("sx-start-import");
    await h.click("sx-choice-cad");
    put("small.dxf", "0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n5\n0\nENDSEC\n0\nEOF\n");
    await give(`${FIX}/small.dxf`);
    await sleep(1500);
    const said = await h.txt("sx-tool");
    check("C12.2 without ezdxf the DXF is refused and the missing package is named", /ezdxf/.test(said) && !/Traceback/.test(said) && !(await h.ev(`!!document.querySelector('button[data-act="import"]:not([disabled])')`)), said.slice(0, 600));
    await h.shot("C12.2-no-ezdxf");
    await closeTool();
    delete env.PYTHONPATH;
  },
};

try {
  await home();
  await f.allowDownloads(h);
  for (const [name, run] of Object.entries(sections)) {
    if (typeof run !== "function" || (only.length && !only.includes(name))) continue;
    try {
      await run();
    } catch (e) {
      await h.shot(`error-${name}`);
      check(`${{ new: "C08.1", open: "C08.2", save: "C08.3", unsaved: "C08.4", recent: "C08.5", results: "C08.7", external: "C08.7", cad: "C12", restart: "C08.3", names: "C08.3", summary: "N01", missing: "C12.2", keys: "C08.4", arcs: "C12.2", relink: "C12.1", input: "C08.2", menus: "C08.4" }[name]} ${name} journey: ${e.message}`, false, { banner: await h.txt("sx-banner"), tool: (await h.txt("sx-tool")).slice(0, 300), refused: (await h.refused()).slice(-2) });
      await home();
    }
  }
} catch (e) {
  check(`C08 journey: ${e.message}`, false);
}
finish(h);
