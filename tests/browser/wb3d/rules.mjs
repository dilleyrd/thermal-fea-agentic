// Selection rules in words, in a real browser: each imported rule is opened, its sentence is read
// and its highlighted boundaries are compared with coordinates written by hand (rule_models.py).
// Run on the old and the new checkout; selections.json holds what was said and what was matched.
// Usage: node tests/browser/wb3d/rules.mjs REPO OUT WIDTH HEIGHT HTTP_PORT CDP_PORT
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { OUT, REPO, check, env, serve, sleep, tab } from "../wb3c/lib.mjs";
import { replyCount, upload, waitStudy } from "../wb3c/help_files.mjs";
import { physics, sections } from "../wb3c/help_physics.mjs";

const J = JSON.stringify, MODELS = `${OUT}/models`;
const made = spawnSync(`${REPO}/.venv/Scripts/python.exe`, [fileURLToPath(new URL("rule_models.py", import.meta.url)), MODELS], { env: { ...env, PYTHONPATH: `${REPO}/src` }, encoding: "utf8" });
if (made.status) throw new Error(made.stderr);
const MEMBERS = JSON.parse(readFileSync(`${MODELS}/members.json`, "utf8"));
const sha = (stem) => createHash("sha256").update(readFileSync(`${MODELS}/${stem}.tfea`)).digest("hex");
const flat = (s) => s.replace(/\s+/g, " ").trim();
const record = {};

env.PYTHONPATH = `${REPO}/src`; // the server of an older checkout runs that checkout
await serve();
const p = physics(await tab());
await p.start();
const state = async () => { const r = await p.post("state"); return r.data; };
/** What a presentation step must never change: revisions, runs, jobs and approvals. */
const authority = async () => { const s = await state(); return J({ revision: s.study.saved_revision, runs: s.runs, jobs: s.jobs ?? null, history: s.history ?? null, dirty: s.native?.dirty, version: s.native?.version }); };

async function openModel(stem) {
  if (await p.vis("sx-tool-close")) await p.click("sx-tool-close");
  if (!(await p.vis("sx-files-new"))) await p.click("sx-studies");
  await p.click("sx-files-new");
  await sleep(300);
  if (await p.vis("sx-choice-leave")) await p.click("sx-choice-leave");
  await p.waitId("wbt-file");
  const n = await replyCount(p, "files/upload");
  await upload(p, `${MODELS}/${stem}.tfea`);
  await p.wait(`window.__got.filter(g=>g[0].endsWith('files/upload')).length>${n}`, 30000);
  await sleep(400);
  const k = await replyCount(p, "files/new-from");
  await p.click("wbt-copy");
  await waitStudy(p, k, "files/new-from");
  await p.wait(`document.querySelectorAll('[data-testid^="wb-entity-1-"]').length>0`, 20000);
  await sleep(500);
}

/** Open a selection in the Explorer: its words, its count, its highlighted entities as boxes in mm. */
async function inspect(stem, name, shot) {
  const where = await p.addressOf("selection", name), model = await p.model();
  await p.node(where);
  const definition = flat(await p.txt("wbp-definition")), count = await p.txt("wbp-member-count");
  await p.click("wbp-members-highlight");
  await sleep(300);
  const lit = await p.ev(`[...document.querySelectorAll('.wb-svg .sel[data-testid^="wb-entity-"]')].map(e=>e.dataset.testid.split('-').slice(2).map(Number))`);
  const mm = (v) => Math.round(v * 1e9) / 1e6 + 0, box = ([dim, tag]) => {
    if (dim === 0) { const e = model.drawing.points.find((x) => x.tag === tag); return [e.x, e.y, e.x, e.y].map(mm); }
    const pts = model.drawing.curves.find((x) => x.tag === tag).points, xs = pts.map((q) => q[0]), ys = pts.map((q) => q[1]);
    return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)].map(mm);
  };
  const said = (await p.object(where)).selection, stored = (await p.field(where, "recipe")), boxes = lit.map(box).sort((a, b) => J(a) < J(b) ? -1 : 1);
  await p.shot(shot || `${stem}-${name.replaceAll(" ", "-")}`);
  record[shot ? `${stem} / ${name} (${shot})` : `${stem} / ${name}`] = { defined_by: said.defined_by, rule: said.rule, complete: said.complete, tolerance: said.tolerance?.text ?? null, stored: stored.value ?? stored.si, count, highlighted_mm: boxes };
  const want = MEMBERS[stem][name].slice().sort((a, b) => J(a) < J(b) ? -1 : 1);
  check(`${stem}: ${name}: the highlighted entities are the ones written by hand`, J(boxes) === J(want) && count.startsWith(`${want.length} `), { boxes, want, count });
  check(`${stem}: ${name}: no identifier, key or bracketed number in the normal view`, !/[0-9a-f]{12}|null|"owner|fingerprint/.test(await p.ev(`(()=>{const c=document.querySelector('[data-testid="wbp-definition"]').cloneNode(true); c.querySelectorAll('details').forEach(d=>d.remove()); return c.innerText})()`)));
  return { definition, said };
}

async function radius() {
  const file = sha("annulus");
  await openModel("annulus");
  const before = await authority();
  const wall = await inspect("annulus", "Inner wall");
  check("D1 axisymmetric: the inner wall is at R = 10 mm, not at a distance from the origin", wall.definition.includes("Exterior boundary at R = 10 mm") && !/origin/.test(wall.definition) && wall.said.complete, wall.definition);
  const ends = await inspect("annulus", "Ends by center");
  check("D1 axisymmetric: the center mode says that the center is meant", ends.definition.includes("Boundary with its center at R = 15 mm"), ends.definition);
  check("D1 reading rules changes no revision, run, approval or draft", (await authority()) === before);
  check("D1 the imported file is unchanged", sha("annulus") === file);
  const stored = J(record["annulus / Inner wall"].stored);
  await p.seed([{ op: "set_units", units: { length: "m" } }], "Meters");
  const metres = await inspect("annulus", "Inner wall", "annulus-Inner-wall-in-m");
  check("D1 in meters the same rule reads R = 0.01 m; the stored rule is unchanged", metres.definition.includes("Exterior boundary at R = 0.01 m") && J(record["annulus / Inner wall (annulus-Inner-wall-in-m)"].stored) === stored, metres.definition);
  await openModel("planar");
  const corner = await inspect("planar", "Near corner");
  check("D1 planar: radius stays the distance from the origin; the corner (6, 8) mm is 10 mm away", corner.definition.includes("Points at distance from the origin = 10 mm"), corner.definition);
  const edges = await inspect("planar", "Lower left edges");
  check("D1 planar: the center mode names the distance from the origin", /center distance from the origin ≤ 24 mm/.test(edges.definition), edges.definition);
}

async function scope() {
  await openModel("adjoining");
  const before = await authority();
  const a = await inspect("adjoining", "Bottom of A"), b = await inspect("adjoining", "Bottom of B");
  check("D2 two rules on the same elevation read differently and name their part", a.said.rule !== b.said.rule && /Left part/.test(a.definition) && !/Right part/.test(a.definition) && /Right part/.test(b.definition) && !/Left part/.test(b.definition), [a.said.rule, b.said.rule]);
  const f = await inspect("adjoining", "Bottom by feature");
  check("D2 nested features and their own tolerances are said", ["left_part_plate", "right_part_plate", "0.001 mm", "0.1 mm"].every((t) => f.definition.includes(t)) && f.said.complete, f.definition);
  const u = await inspect("adjoining", "Union of both");
  check("D2 a combination of named selections names them", /“Bottom of A”/.test(u.definition) && /“Bottom of B”/.test(u.definition), u.definition);
  const t = await inspect("adjoining", "Turned axes");
  check("D2 a rule told in part says so and offers the whole rule", !t.said.complete && /description is partial/.test(await p.txt("wbp-rule-incomplete")) && !/"frame"/.test(await p.txt("wbp-rule-incomplete")), await p.txt("wbp-rule-incomplete"));
  await p.click('[data-testid="wbp-rule-incomplete"] summary');
  check("D2 the whole rule is one click away", /"frame"/.test(await p.txt("wbp-rule-incomplete")), await p.txt("wbp-rule-incomplete"));
  await p.shot("adjoining-whole-rule");
  check("D2 reading rules changes no revision, run, approval or draft", (await authority()) === before);

  // the owner's review of the imported change, then of a redefined rule
  await p.click("sx-preview");
  await p.waitId("sx-review-card", 30000);
  if (await p.ev(`document.querySelector('[data-testid="sx-review-selections"]')?.open===false`)) await p.click('[data-testid="sx-review-selections"] > summary');
  const seen = flat(await p.txt("sx-review-selections"));
  record["adjoining / review"] = { text: seen };
  check("D2 the review says both rules in the words of the Selection pane", seen.includes(a.said.rule) && seen.includes(b.said.rule), seen);
  check("D2 the review marks the partial description", /This sentence is partial/.test(seen));
  await p.shot("adjoining-review");
  await p.click("sx-apply");
  if (!(await p.wait(`/Saved Rev1/.test(document.querySelector('[data-testid="sx-rev"]').innerText)`, 30000))) throw new Error("not saved");
  await p.click("sx-stage-define");
  const model = await p.model(), low = { status: "exterior", y: [0, 0], unit: "mm" };
  const saved = JSON.parse(await authority());
  await p.seed([{ op: "edit_selection", selection: "Bottom of A", target: { part: "Right part", ...low } }], "Redefine Bottom of A");
  await p.click("sx-preview");
  await p.waitId("sx-review-card", 30000);
  const again = flat(await p.txt("sx-review-selections"));
  record["adjoining / review of the redefined rule"] = { text: again };
  check("D2 a redefined rule shows the old scope beside the new one", /was .*of part Left part/.test(again) && /Geometric rule on Right part · Exterior boundary at Y = 0 mm/.test(again), again);
  await p.shot("adjoining-review-redefined");
  const listed = await p.ev(`[...document.querySelectorAll('[data-testid="sx-changes"] li')].map((x)=>x.innerText)`);
  record["adjoining / changes of the redefined rule"] = listed;
  check("3E the second review lists the redefinition and the one rule whose members changed, nothing else", J(listed) === J(["Selection Bottom of A redefined", "Selection Union of both: rule unchanged, members changed"]), listed);
  const open = JSON.parse(await authority());
  check("D2 opening the review saved no revision and started no run", open.revision === saved.revision && J(open.runs) === J(saved.runs) && !!model, [saved.revision, open.revision]);
}

async function owners() {
  const file = sha("owner_set");
  await openModel("owner_set");
  const both = await inspect("owner_set", "Bottom of both"), a = await inspect("owner_set", "Bottom of A"), b = await inspect("owner_set", "Bottom of B");
  check("D3 a rule that names two owners matches the union of the two single owners", /Geometric rule on Left part or Right part/.test(both.definition) && J(record["owner_set / Bottom of both"].highlighted_mm) === J([...record["owner_set / Bottom of A"].highlighted_mm, ...record["owner_set / Bottom of B"].highlighted_mm]) && a.said.rule !== b.said.rule, both.definition);
  check("D3 the imported file is unchanged", sha("owner_set") === file);
}

process.on("exit", () => writeFileSync(`${OUT}/selections.json`, JSON.stringify(record, null, 1)));
await sections(p, [["radius", ["D1"], radius], ["scope", ["D2"], scope], ["owners", ["D3"], owners]]);
