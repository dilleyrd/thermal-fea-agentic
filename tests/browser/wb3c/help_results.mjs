// Helpers of the results and exports drivers: models with known answers, opening and solving them
// through the page, and capturing the files the page downloads.
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { BASE, OUT, REPO, finish, serve, sleep, tab } from "./lib.mjs";

export const ONLY = (process.argv[8] || "").split(",").filter(Boolean);
export const DOWNLOADS = `${OUT}/downloads`;
export const MODELS = `${OUT}/models`;

/* Two 50 x 40 mm parts, k = 50 W/(m K), 10 mm thick, contact 1000 W/(m^2 K), 400 K and 300 K.
   One part is named like markup. Named boundaries: a joined corner and two ends apart.
   The transient model is V-17 with more stored steps. */
const BUILD = `
import json, sys
from pathlib import Path
from thermalfea import api
from thermalfea.model.model import Model
from thermalfea.model.serialize import from_json
from thermalfea.study import native_ops as ops

out, repo = Path(sys.argv[1]), Path(sys.argv[2])
model = Model(name="Contact <i>pair</i>")
ctx = ops.OpContext(model, api.build, strict=True)
run = lambda *items: ops.apply_operations(ctx, list(items))
mm = lambda v: {"value": v, "unit": "mm"}
for ident, x in (("left", 0), ("right", 50)):
    run({"op": "add_geometry", "kind": "rectangle", "id": ident,
         "fields": {"x": mm(x), "y": mm(0), "width": mm(50), "height": mm(40)}})
run({"op": "add_material", "name": "Solid", "fields": {"k": {"value": 50, "unit": "W/(m K)"}}})
for name, ident in (("Left part", "left"), ("Right part", "right")):
    run({"op": "add_part", "name": name, "target": {"geometry": ident, "dim": 2},
         "material": "Solid", "thickness": mm(10)})
curves = ctx.geometry().entities(1)
def tags(test):
    return [t for t, f in curves.items() if test(*f.center[:2])]
near = lambda a, b: abs(a - b) < 1e-6
for name, part, x, T in (("hot", "Left part", 0, 400), ("cold", "Right part", 100, 300)):
    run({"op": "add_load", "kind": "fixed_temperature", "name": name,
         "target": {"dim": 1, "part": part, "x": x, "unit": "mm"},
         "fields": {"T": {"value": T, "unit": "K"}}})
run({"op": "add_contact", "name": "joint",
     "target": {"dim": 1, "between": ["Left part", "Right part"]},
     "conductance": {"value": 1000, "unit": "W/(m^2 K)"}})
run({"op": "add_selection", "name": "corner", "target": {"dim": 1, "entities":
     tags(lambda x, y: near(x, 0.0) or (near(y, 0.04) and x < 0.05))}})
run({"op": "add_selection", "name": "ends", "target": {"dim": 1, "entities":
     tags(lambda x, y: near(x, 0.0) or near(x, 0.1))}})
run({"op": "set_mesh", "fields": {"global_size": mm(5)}})
model.display_units.length = "mm"
model.regions[0].name = "<b>x"  # an imported file may carry any name
model.bcs[1].name = "<b>x"
api.save(model, out / "contact.tfea")

examples = repo / "src/thermalfea/gui/examples"
data = json.loads((examples / "v17_slab_convection.tfea").read_text("utf-8"))
data["solution"].update(end_time=200.0, output="times",
                        output_times=[20.0, 40.0, 80.0, 120.0, 200.0])
data["name"] = "Cooling slab"
api.save(from_json(data), out / "transient.tfea")
for stem, name in (("v27_stream_constant_wall", "stream"), ("v15_natural_convection", "film")):
    (out / f"{name}.tfea").write_bytes((examples / f"{stem}.tfea").read_bytes())
`;

export function buildModels() {
  mkdirSync(MODELS, { recursive: true });
  writeFileSync(`${MODELS}/build.py`, BUILD);
  const r = spawnSync(`${REPO}/.venv/Scripts/python.exe`, [`${MODELS}/build.py`, MODELS, REPO], { encoding: "utf-8" });
  if (r.status !== 0) throw new Error(`models: ${r.stderr}`);
}

/** Server, browser and download capture. */
export async function start() {
  await serve();
  const h = await tab();
  mkdirSync(DOWNLOADS, { recursive: true });
  const c = h.c;
  await c.send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: DOWNLOADS.replaceAll("/", "\\") })
    .catch(() => c.send("Page.setDownloadBehavior", { behavior: "allow", downloadPath: DOWNLOADS.replaceAll("/", "\\") }));
  await c.send("Browser.grantPermissions", { origin: BASE, permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] }).catch(() => {});
  return h;
}

export async function fail(h, check, e) {
  console.log("ERROR", e.stack?.split("\n").slice(0, 4).join("\n"));
  await h.shot("error");
  console.log("banner:", await h.txt("sx-banner"), "| eval:", (await h.txt("#sx-right")).slice(0, 900));
  console.log("refused:", JSON.stringify(await h.refused()).slice(0, 1500));
  check(`journey: ${e.message}`, false);
  finish(h);
}

/** Open an uploaded model file as a study, approve it and solve it, all by the page's controls. */
export async function solveStudy(h, name, title) {
  const c = h.c;
  await c.send("Page.navigate", { url: `${BASE}/study.html` });
  await sleep(500);
  if (await h.wait(`!!document.querySelector('[data-testid="sx-close"]')?.getClientRects().length`, 1500)) {
    await h.click("sx-close");
    if (await h.wait(`!!document.querySelector('[data-testid="sx-choice-leave"]')?.getClientRects().length`, 800)) await h.click("sx-choice-leave");
  }
  await h.waitId("sx-create", 20000);
  await h.type("sx-new-title", title, { leave: false });
  await h.click("sx-create");
  await h.waitId("sx-start-example");
  await h.click("sx-start-example");
  await h.wait(`!!document.querySelector('[data-testid="wbt-file"]')`);
  const { root } = await c.send("DOM.getDocument");
  const { nodeId } = await c.send("DOM.querySelector", { nodeId: root.nodeId, selector: '[data-testid="wbt-file"]' });
  await c.send("DOM.setFileInputFiles", { nodeId, files: [`${MODELS}/${name}.tfea`.replaceAll("/", "\\")] });
  await h.click("wbt-copy");
  await h.wait(`window.__got.some(g=>g[0].endsWith('/files/new-from')&&g[1]===200)`);
  await sleep(600);
  await h.click("sx-preview");
  await h.waitId("sx-apply", 30000);
  await h.click("sx-apply");
  if (!(await h.wait(`/Saved Rev1/.test(document.querySelector('[data-testid="sx-rev"]')?.innerText||'')`, 20000))) throw new Error("not saved");
  await h.click("sx-stage-solve");
  await h.waitId("sx-run", 30000);
  await h.click("sx-run");
  if (!(await h.wait(`/Rev1 solved/.test(document.querySelector('[data-testid="sx-state"]')?.innerText||'')`, 90000))) throw new Error("not solved");
  await evaluate(h);
}

export async function evaluate(h) {
  await h.click("sx-stage-evaluate");
  if (!(await h.wait(`!!document.querySelector('[data-testid="wbe-field-facts"]')`, 30000))) throw new Error("no results shown");
  await sleep(300);
}

/** The text of the panel and of the tables below the drawing. */
export const lower = (h) => h.ev(`document.querySelector('[data-testid="sx-lower"]')?.innerText||''`);
export const panel = (h) => h.ev(`document.querySelector('[data-testid="sx-evaluate"]')?.innerText||''`);
export const lowerHas = (h, re, ms = 15000) => h.wait(`${re}.test(document.querySelector('[data-testid="sx-lower"]')?.innerText||'')`, ms);
export const panelHas = (h, re, ms = 15000) => h.wait(`${re}.test(document.querySelector('[data-testid="sx-evaluate"]')?.innerText||'')`, ms);
export const section = async (h, id) => { await h.click(`wbe-section-${id}`); await sleep(500); };

/** Rows of a table under the drawing as arrays of cell texts. */
export const table = (h, id) => h.ev(`[...(document.querySelector('[data-testid="wbe-table-${id}"]')?.querySelectorAll('tbody tr')||[])].map(r=>[...r.cells].map(c=>c.textContent))`);

/** Open a disclosure once (its summary has the given test id). */
export async function disclose(h, id) {
  if (!(await h.ev(`!!document.querySelector('[data-testid="${id}"]')?.parentElement.open`))) await h.click(id);
}

let saved = 0;
/** A real click that must produce one new downloaded file; returns {name, path, data}.
    The file is moved aside, so a later download of the same name is seen as new. */
export async function download(h, testid, ms = 40000) {
  const before = new Set(readdirSync(DOWNLOADS));
  await h.click(testid);
  for (let i = 0; i < ms / 100; i += 1) {
    const now = readdirSync(DOWNLOADS).filter((f) => !before.has(f) && !/\.(crdownload|tmp)$/.test(f) && f !== "downloads.htm" && !f.startsWith("."));
    if (now.length) {
      let size = -1;
      while (statSync(`${DOWNLOADS}/${now[0]}`).size !== size) { size = statSync(`${DOWNLOADS}/${now[0]}`).size; await sleep(150); }
      saved += 1;
      mkdirSync(`${OUT}/files/${saved}`, { recursive: true });
      const path = `${OUT}/files/${saved}/${now[0]}`;
      renameSync(`${DOWNLOADS}/${now[0]}`, path);
      return { name: now[0], path, data: readFileSync(path) };
    }
    await sleep(100);
  }
  throw new Error(`no download from ${testid}: ${await panel(h).then((t) => t.slice(-500))}`);
}

export const csvRows = (buf) => buf.toString("utf-8").trim().split(/\r?\n/).map((l) => l.split(","));
export const pngSize = (buf) => (buf.subarray(1, 4).toString() === "PNG" ? [buf.readUInt32BE(16), buf.readUInt32BE(20)] : null);
export const near = (a, b, tol) => Number.isFinite(a) && Math.abs(a - b) <= tol;
export const exists = existsSync;

/* Downloaded files are read by Python's own parsers (XML, zip, PIL), not by the product. */
const READ = `
import base64, io, json, struct, sys, zipfile, zlib
import xml.etree.ElementTree as ET
import numpy as np
from PIL import Image, ImageSequence

def array(node, root):
    kind = {"Float64": "<f8", "Float32": "<f4", "Int64": "<i8", "Int32": "<i4", "UInt8": "u1",
            "UInt32": "<u4", "UInt64": "<u8", "Int8": "i1"}[node.get("type")]
    text = "".join((node.text or "").split())
    if node.get("format") == "ascii":
        return np.array((node.text or "").split(), dtype=float)
    size = 8 if root.get("header_type") == "UInt64" else 4
    code = "<Q" if size == 8 else "<I"
    chars = lambda n: (n + 2) // 3 * 4
    if root.get("compressor"):
        count = struct.unpack(code, base64.b64decode(text[:chars(size)])[:size])[0]
        head = chars(size * (3 + count))
        sizes = struct.unpack(f"<{3 + count}{code[1]}", base64.b64decode(text[:head]))[3:]
        data, at, out = base64.b64decode(text[head:]), 0, b""
        for n in sizes:
            out += zlib.decompress(data[at:at + n])
            at += n
    else:
        out = base64.b64decode(text)[size:]
    return np.frombuffer(out, dtype=kind)

def vtu(data):
    root = ET.fromstring(data)
    piece = root.find("UnstructuredGrid/Piece")
    out = {"points": array(piece.find("Points/DataArray"), root).reshape(-1, 3).tolist(),
           "cells": int(piece.get("NumberOfCells")), "point": {}, "cell": {}}
    for where, key in (("PointData", "point"), ("CellData", "cell")):
        for d in piece.findall(f"{where}/DataArray"):
            a = array(d, root)
            n = int(d.get("NumberOfComponents") or 1)
            out[key][d.get("Name")] = (a.reshape(-1, n) if n > 1 else a).tolist()
    return out

def files(path):
    if path.endswith(".vtu"):
        return {"names": [path], "vtu": [vtu(open(path, "rb").read())]}
    with zipfile.ZipFile(path) as z:
        names = sorted(z.namelist())
        pvd = [n for n in names if n.endswith(".pvd")]
        sets = [dict(d.attrib) for d in ET.fromstring(z.read(pvd[0])).iter("DataSet")] if pvd else []
        return {"names": names, "sets": sets,
                "vtu": [vtu(z.read(n)) for n in names if n.endswith(".vtu")]}

def frames(path):
    im = Image.open(path)
    return [(f.convert("RGB"), f.info.get("duration")) for f in ImageSequence.Iterator(im)]

def content(a):
    ink = np.abs(a - 255).sum(axis=2) > 200  # ignore the speckled background of a converted MP4
    ys, xs = np.nonzero(ink.sum(axis=1) > 8)[0], np.nonzero(ink.sum(axis=0) > 8)[0]
    part = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.uint8)
    return np.asarray(Image.fromarray(part).resize((400, 200)), dtype=float)

def gif(path, stills):
    got = frames(path)
    out = {"count": len(got), "durations": [d for _, d in got], "size": list(got[0][0].size)}
    pix = [np.asarray(f, dtype=float) for f, _ in got]
    # the color bar (bottom strip) is the same in every frame when the range is fixed
    out["bar"] = [float(np.abs(p[int(p.shape[0] * 0.72):] - pix[0][int(p.shape[0] * 0.72):]).mean()) for p in pix]
    if stills:
        ref = [np.asarray(Image.open(s).convert("RGB"), dtype=float) for s in stills]
        out["size_stills"] = [list(Image.open(s).size) for s in stills]
        # MP4 frames keep one figure size while stills follow the model: compare the drawn part
        cut = [content(r) for r in ref]
        out["match"] = [int(np.argmin([np.abs(content(p) - r).mean() for r in cut])) for p in pix]
    return out

def image(path):
    im = Image.open(path).convert("RGB")
    return {"size": list(im.size), "colors": len(set(im.resize((200, 200)).get_flattened_data()))}

kind, path, *rest = sys.argv[1:]
print(json.dumps({"files": files, "gif": lambda p: gif(p, rest), "image": image}[kind](path)))
`;

export function read(kind, path, ...rest) {
  writeFileSync(`${MODELS}/read.py`, READ);
  const r = spawnSync(`${REPO}/.venv/Scripts/python.exe`, [`${MODELS}/read.py`, kind, path, ...rest], { encoding: "utf-8", maxBuffer: 256 * 1024 * 1024 });
  if (r.status !== 0) throw new Error(`read ${kind}: ${r.stderr}`);
  return JSON.parse(r.stdout);
}
