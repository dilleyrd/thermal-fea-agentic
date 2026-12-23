/**
 * File workflows of the browser Workbench (3C): new study, examples, imports and exports.
 *
 * Uploaded names, summaries and warnings are untrusted text and are escaped. The browser only
 * reads the chosen file and draws outlines; the server validates and parses everything.
 */

import { button, esc, input, messages, mount, num, select } from "./wb_tools.js";

const MIB = 1024 * 1024;
/** Largest upload the page sends [bytes]; smaller limits per kind follow the server. */
export const UPLOAD_LIMIT = 64 * MIB;
const KIND_LIMITS = { tfea: 10 * MIB, step: 50 * MIB, stp: 50 * MIB, brep: 50 * MIB, dxf: 50 * MIB };
export const GEOMETRY_TYPES = [".step", ".stp", ".brep", ".dxf"];
export const STUDY_TYPES = [".tfea", ".tfea.h5", ".zip", ...GEOMETRY_TYPES];
export const SCALES = [["mm", 0.001], ["m", 1], ["in", 0.0254]];

/** Why a file cannot be uploaded, or "" when it can. */
export function uploadProblem(file, types = STUDY_TYPES) {
  const name = String(file.name || "").toLowerCase();
  if (!types.some((t) => name.endsWith(t))) return `Choose a file of type ${types.join(", ")}.`;
  const limit = Math.min(UPLOAD_LIMIT, KIND_LIMITS[name.split(".").pop()] ?? UPLOAD_LIMIT);
  if (file.size > limit) return `The file is ${num(file.size / MIB)} MB; the limit for this upload is ${limit / MIB} MB (no upload may exceed 64 MB).`;
  return "";
}

export function toBase64(bytes) {
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

/** The upload reply in one shape (``{asset: {...}}`` or the service's ``asset_id`` form). */
export function assetOf(data, fileName = "") {
  const a = data?.asset ?? data ?? {};
  const name = a.name || fileName;
  const ext = String(name).toLowerCase().split(".").pop();
  return {
    id: a.id ?? a.asset_id,
    name,
    format: a.format || a.kind || ext,
    geometry: GEOMETRY_TYPES.includes(`.${ext}`),
    sha256: a.sha256 || "",
    summary: a.summary || {},
    warnings: a.warnings || [],
    missing: a.unresolved?.length ? a.unresolved : a.summary?.dependencies || [],
  };
}

async function upload(ui, file, types) {
  const problem = uploadProblem(file, types);
  if (problem) { ui.fail(problem); return null; }
  let data_base64;
  try { data_base64 = toBase64(new Uint8Array(await file.arrayBuffer())); } catch (err) { ui.fail(`Could not read the file: ${err?.message || err}`); return null; }
  const data = await ui.call("files/upload", { name: file.name, data_base64 });
  return data ? assetOf(data, file.name) : null;
}

const describe = (item) => (item && typeof item === "object"
  ? [item.label, item.file, item.name, item.object, item.field, item.message].filter(Boolean).join(" · ") || JSON.stringify(item)
  : String(item));

const fileControl = (types, label) => `<label class="wbt-drop" data-testid="wbt-drop"><span>${esc(label)} (drop it here or choose; 64 MB at most)</span>
  <input type="file" data-f="file" accept="${types.join(",")}" data-testid="wbt-file"></label>`;

export function assetSummary(asset) {
  const s = asset.summary;
  const rows = [["File", asset.name], ["Format", asset.format], ["SHA-256 of the source", asset.sha256 || "not reported"],
    ...["title", "analysis", "schema_version"].filter((k) => s[k]).map((k) => [k.replace("_", " "), s[k]]),
    ...Object.entries(s.counts || {}).map(([k, v]) => [k, v])];
  return `<table class="wbt-table" data-testid="wbt-summary"><tbody>${rows.map(([k, v]) => `<tr><th scope="row">${esc(k[0].toUpperCase() + k.slice(1))}</th><td>${esc(v)}</td></tr>`).join("")}</tbody></table>
    ${asset.warnings.length ? `<h4>Warnings</h4>${messages(asset.warnings)}` : ""}
    ${asset.missing.length ? `<h4>Missing dependencies</h4>${messages(asset.missing.map(describe))}` : ""}`;
}

/** The stored results of an uploaded file, in words. */
export function resultRows(info) {
  if (!info) return [];
  const names = (list) => (list || []).map((x) => x.label || x.name || x.key || x).filter((x) => typeof x === "string").join(", ");
  const last = info.steps?.at?.(-1);
  return [
    ["Run status", info.status],
    ["Solution", [info.analysis, info.kind].filter(Boolean).join(", ")],
    ["Mesh", `${info.n_nodes} nodes, ${info.n_elements} elements`],
    ["Stored steps", info.n_steps],
    ["Last stored time [s]", info.kind === "transient" && last ? num(last.time_s) : ""],
    ["Quantities", names(info.quantities)],
    ["Parts", names(info.parts)],
    ["Streams", names(info.streams)],
    ["Contacts", names(info.contacts)],
  ].filter(([, v]) => v !== "" && v !== undefined && v !== null);
}

/** Read-only summary of an inspected upload: model tree labels and result facts. */
export function inspectionHtml({ model, results }) {
  const groups = (model?.tree?.groups || []).map((g) => `<li><b>${esc(g.label)}</b> (${esc(g.summary)})${g.children?.length ? `<ul>${g.children.map((c) => `<li>${esc(c.label)}: ${esc(c.summary)}</li>`).join("")}</ul>` : ""}</li>`).join("");
  const rows = resultRows(results).map(([k, v]) => `<tr><th scope="row">${esc(k)}</th><td>${esc(v)}</td></tr>`).join("");
  return `<section data-testid="wbt-inspection"><h3>Read-only inspection: ${esc(model?.name || "upload")}</h3>
    <p class="wbt-note">Nothing was created or changed; the source file is unchanged.</p>
    ${results ? `<h4>Stored results</h4><table class="wbt-table" data-testid="wbt-results"><tbody>${rows}</tbody></table>` : "<p>No stored results.</p>"}
    ${model ? `<p>Analysis: ${esc(model.analysis || "–")}</p>` : ""}<ul>${groups}</ul></section>`;
}

/* ------------------------------------------------------------------ new study */

export function filterExamples(list, search) {
  const q = String(search ?? "").trim().toLowerCase();
  return (list || []).filter((e) => !q || `${e.id} ${e.title} ${e.description}`.toLowerCase().includes(q));
}

export function newView(state) {
  const { f, asset } = state;
  const start = [["blank-planar", "Blank planar"], ["blank-axisymmetric", "Blank axisymmetric"], ["plate", "Rectangular plate"]]
    .map(([id, label]) => button("start", label, { id: `new-${id}`, arg: id })).join("");
  const examples = filterExamples(state.examples, f.search).map((e) => `<li><span><b>${esc(e.title)}</b><small>Verification ${esc(e.id)} · ${esc(e.description)}</small></span>
    ${button("example", "Open a copy", { id: `example-${e.id}`, arg: e.id })}</li>`).join("");
  const offer = asset ? `${assetSummary(asset)}
    <p class="wbt-note">The source file is unchanged by either choice.</p>
    ${asset.geometry ? '<p class="wbt-note">A CAD file holds geometry only, so there is nothing to inspect read-only.</p>' : button("inspect", "Inspect read-only")}
    ${button("copy", "Open an editable copy", { primary: true })}` : "";
  return `<section><h3>Start</h3>${input("title", f.title || "", "Title (optional)")}<div class="wbt-actions">${start}</div></section>
    <section><h3>Import a file</h3>${fileControl(STUDY_TYPES, ".tfea, .tfea.h5, portable .zip, STEP, BREP or DXF")}${offer}${state.inspection ? inspectionHtml(state.inspection) : ""}</section>
    <section><h3>Verification examples</h3>${input("search", f.search || "", "Search examples", { type: "search" })}
      <ul class="wbt-list wbt-scroll">${examples || "<li>No example matches.</li>"}</ul></section>`;
}

/** Body of ``files/new-from``. */
export function newFrom(source, { id, title, analysis } = {}) {
  const body = { source };
  if (id) body.id = id;
  if (String(title ?? "").trim()) body.title = String(title).trim();
  if (analysis) body.analysis = analysis;
  return body;
}

export async function openNew(host, ctx) {
  const state = { examples: [], asset: null, inspection: null, seq: 0 };
  let ui;
  const take = async (file) => {
    const seq = (state.seq += 1);
    state.asset = null;
    state.inspection = null;
    const asset = await upload(ui, file, STUDY_TYPES);
    if (!asset || seq !== state.seq) return;
    state.asset = asset;
    ui.render();
  };
  const open = async (body) => {
    const view = await ui.call("files/new-from", body);
    if (!view) return;
    await ctx.openStudy(view);
    ctx.close();
  };
  ui = mount(host, ctx, {
    title: "New or open a study", testid: "wbt-new", state, view: newView, drop: take,
    onField(key, value) { if (key === "file") take(value); else if (key === "search") ui.render(); },
    actions: {
      start(id) {
        open(id === "plate" ? newFrom("plate", { title: state.f.title })
          : newFrom("blank", { title: state.f.title, analysis: id === "blank-planar" ? "planar" : "axisymmetric" }));
      },
      example(id) { open(newFrom("example", { id, title: state.f.title })); },
      copy() { if (state.asset) open(newFrom("asset", { id: state.asset.id, title: state.f.title })); },
      async inspect() {
        const asset = state.asset;
        const data = await ui.call("files/inspect", { asset: asset.id });
        if (!data || asset !== state.asset) return;
        state.inspection = data;
        ui.render();
      },
    },
  });
  const data = await ui.call("files/examples");
  state.examples = data?.examples || [];
  ui.render();
  return ui;
}

/* ------------------------------------------------------------------ CAD import */

/** Outline drawing of preview curves (lists of [x, y] in m), "" when there are none. */
export function outlineSvg(curves) {
  const lines = (curves || []).map((c) => (Array.isArray(c) ? c : c?.points || [])).filter((c) => c.length > 1);
  if (!lines.length) return "";
  const all = lines.flat();
  const xs = all.map((p) => Number(p[0])), ys = all.map((p) => Number(p[1]));
  const x0 = Math.min(...xs), y0 = Math.min(...ys);
  const span = Math.max(Math.max(...xs) - x0, Math.max(...ys) - y0) || 1;
  const y1 = Math.max(...ys);
  const path = lines.map((c) => `<polyline points="${c.map((p) => `${(((p[0] - x0) / span) * 280 + 10).toFixed(1)},${(((y1 - p[1]) / span) * 280 + 10).toFixed(1)}`).join(" ")}"/>`).join("");
  return `<svg class="wbt-outline" viewBox="0 0 300 300" role="img" aria-label="Outline of the imported geometry" data-testid="wbt-outline">${path}</svg>`;
}

export function previewHtml(p, scale) {
  if (!p) return "";
  const box = p.bbox_m;
  const mm = (v) => num(v * 1000);
  const counts = p.counts || {};
  return `<section data-testid="wbt-geometry-preview"><h3>Preview at ${esc(num(scale))} m per file unit</h3>
    ${p.error ? `<p class="wbt-warn" role="alert">${esc(p.error)}</p>` : ""}
    <table class="wbt-table"><tbody>
      <tr><th scope="row">Surfaces</th><td>${esc(counts.surfaces ?? "–")}</td></tr>
      <tr><th scope="row">Curves</th><td>${esc(counts.curves ?? "–")}</td></tr>
      <tr><th scope="row">Points</th><td>${esc(counts.points ?? "–")}</td></tr>
      <tr><th scope="row">Width × height</th><td data-testid="wbt-extents">${box ? `${esc(mm(box[2] - box[0]))} × ${esc(mm(box[3] - box[1]))} mm` : "–"}</td></tr>
      <tr><th scope="row">x range, y range</th><td>${box ? `${esc(mm(box[0]))} to ${esc(mm(box[2]))} mm, ${esc(mm(box[1]))} to ${esc(mm(box[3]))} mm` : "–"}</td></tr>
      <tr><th scope="row">Declared unit</th><td>${esc(p.declared_unit || "none")}</td></tr>
      <tr><th scope="row">In the z = 0 plane</th><td>${p.plane_ok === null || p.plane_ok === undefined ? "unknown" : p.plane_ok ? "yes" : "no"}</td></tr>
    </tbody></table>
    ${p.dropped?.length ? `<h4>Dropped entities</h4>${messages(p.dropped.map(describe))}` : ""}
    ${p.warnings?.length ? `<h4>Warnings and dropped entities</h4>${messages(p.warnings)}` : ""}
    ${outlineSvg(p.curves)}</section>`;
}

export function geometryView(state) {
  const { asset, preview } = state;
  const scaled = Number(state.f.scale) > 0 && preview && Number(state.f.scale) === preview.scale;
  return `${fileControl(GEOMETRY_TYPES, "STEP, BREP or DXF file")}
    ${asset ? `${assetSummary(asset)}
      <div class="wbt-actions">${SCALES.map(([unit, s]) => button("scale", `1 file unit = 1 ${unit}`, { id: `scale-${unit}`, arg: String(s) })).join("")}</div>
      ${/\.(step|stp)$/i.test(asset.name) ? '<p class="wbt-note">STEP lengths are converted to millimeters when read, so keep 1 file unit = 1 mm unless the file is wrong.</p>' : ""}
      ${input("scale", state.f.scale || "", "Scale (meters per file unit)")}
      ${button("preview", "Update preview")}
      ${previewHtml(preview, preview?.scale)}
      <p class="wbt-note">The source file is unchanged; a copy is added to the working draft.</p>
      ${button("import", "Import into the model", { primary: true, disabled: !(scaled && preview.ok) })}` : ""}`;
}

export async function openImportGeometry(host, ctx) {
  const state = { asset: null, preview: null, seq: 0 };
  let ui;
  const preview = async () => {
    const scale = Number(state.f.scale);
    if (!(scale > 0)) { ui.fail("The scale must be a positive number."); return; }
    const seq = (state.seq += 1);
    state.preview = null;
    const data = await ui.call("files/geometry-preview", { asset: state.asset.id, scale });
    if (!data || seq !== state.seq) return;
    state.preview = { ...data, scale };
    ui.render();
  };
  const take = async (file) => {
    const seq = (state.seq += 1);
    state.asset = null;
    state.preview = null;
    const asset = await upload(ui, file, GEOMETRY_TYPES);
    if (!asset || seq !== state.seq) return;
    state.asset = asset;
    const declared = SCALES.find(([unit]) => unit === asset.summary.unit_hints?.declared);
    // the importer reads STEP in millimeters, whatever unit the file declares
    state.f.scale = String(/\.(step|stp)$/i.test(asset.name) ? 0.001 : declared ? declared[1] : 0.001);
    await preview();
  };
  ui = mount(host, ctx, {
    title: "Import CAD geometry", testid: "wbt-cad", state, view: geometryView, drop: take,
    onField(key, value) {
      if (key === "file") take(value);
      else if (key === "scale") ui.render();
    },
    actions: {
      scale(value) { state.f.scale = value; preview(); },
      preview,
      async import() {
        if (!state.preview?.ok || Number(state.f.scale) !== state.preview.scale) return;
        const op = { op: "import_geometry", asset: state.asset.id, scale: state.preview.scale };
        if (await ui.edit([op], `Import ${state.asset.name}`)) ctx.close();
      },
    },
  });
  return ui;
}

/* ------------------------------------------------------------------ model summary */

/** Counts of the draft as the server lists them (what ``thermalfea info`` prints). */
export function summaryRows(model) {
  const groups = Object.fromEntries((model?.tree?.groups || []).map((g) => [g.key, g]));
  const count = (key) => groups[key]?.children?.length ?? 0;
  const d = model?.drawing || {};
  return [
    ["Analysis", [model?.analysis, groups.analysis?.summary].filter(Boolean).join(", ")],
    ["Geometry", [["surfaces", "surface"], ["curves", "curve"], ["points", "point"]].map(([key, one]) => { const n = d[key]?.length ?? 0; return `${n} ${n === 1 ? one : key}`; }).join(", ")],
    ["Parts", count("parts")],
    ["Materials", count("materials")],
    ["Loads and boundary conditions", count("loads")],
    ["Contacts", count("contacts")],
    ["Streams", groups.flow?.summary || "none"],
  ];
}

/** Mesh size and shape facts of one ``model/mesh`` reply. */
export function meshRows(mesh) {
  if (!mesh) return [];
  const q = mesh.quality || {};
  const fixed = (v, digits) => (v === null || v === undefined ? "–" : Number(v).toFixed(digits));
  return [
    ["Nodes", mesh.nodes],
    ["Elements", `${mesh.cells} (${Object.entries(mesh.families || {}).map(([k, v]) => `${v} ${k}`).join(", ")})`],
    ["Smallest angle [degrees]", fixed(q.min_angle_deg, 1)],
    ["Largest aspect ratio", fixed(q.max_aspect_ratio, 2)],
  ];
}

const rowsTable = (rows, id) => `<table class="wbt-table" data-testid="${id}"><tbody>${rows.map(([k, v]) => `<tr><th scope="row">${esc(k)}</th><td>${esc(v)}</td></tr>`).join("")}</tbody></table>`;

export function summaryView(state) {
  const { model, mesh } = state;
  if (!model) return "<p>The model is still being read.</p>";
  return `<p class="wbt-note">The working draft of this study. Reading it saves and solves nothing.</p>
    ${model.build && !model.build.ok ? `<p class="wbt-warn" role="alert">The geometry cannot be built: ${esc(model.build.error)}</p>` : ""}
    <h3>${esc(model.name)}</h3>${rowsTable(summaryRows(model), "wbt-counts")}
    <h3>Mesh</h3>${mesh ? rowsTable(meshRows(mesh), "wbt-mesh") : `<p data-testid="wbt-mesh-none">${esc(state.meshText)}</p>`}`;
}

export async function openSummary(host, ctx) {
  const state = { model: ctx.model(), mesh: null, meshText: "Meshing the draft…" };
  const ui = mount(host, ctx, { title: "Model summary", testid: "wbt-model-summary", state, view: summaryView });
  ui.render();
  if (!state.model?.drawing?.surfaces?.length) state.meshText = "There are no surfaces to mesh.";
  else {
    const data = await ui.call("model/mesh");
    state.mesh = data?.mesh || null;
    if (!state.mesh) state.meshText = "No mesh: see the message above.";
  }
  ui.render();
  return ui;
}

/* ------------------------------------------------------------------ missing files */

/** The first file the model cannot find: ``{address, file}`` of one server model, or null. */
export function missingFile(model) {
  const row = (model?.issues || []).find((i) => i.missing_file && i.address);
  return row ? { address: row.address, file: row.missing_file } : null;
}

export function relinkView(state) {
  return `<p class="wbt-note">${esc(state.file)} was not sent with the model. Choose it from your computer; the study keeps its own copy.</p>
    ${fileControl(state.types, `The ${state.types.join(" or ")} file`)}`;
}

export async function openRelink(host, ctx, address) {
  const file = missingFile(ctx.model())?.file || "The file";
  const ext = file.toLowerCase().split(".").pop();
  const types = address === "initial:settings" ? [".h5"] : ext === "stp" || ext === "step" ? [".step", ".stp"] : [`.${ext}`];
  const state = { file, types };
  let ui;
  const take = async (chosen) => {
    const asset = await upload(ui, chosen, types);
    if (!asset) return;
    const reply = await ctx.relink(address, asset.id);
    if (!reply?.ok) return ui.fail(reply?.error || reply?.data?.error || "The file was refused.");
    ctx.notify(`${asset.name}: added to the working draft. Review and save to keep it.`);
    ctx.close();
  };
  ui = mount(host, ctx, { title: "Choose the missing file", testid: "wbt-relink", state, view: relinkView, drop: take, onField(key, value) { if (key === "file") take(value); } });
  ui.render();
  return ui;
}

/* ------------------------------------------------------------------ export */

export const EXPORTS = [
  ["model", "Native model (.tfea)", "The complete model. The list below says what the original ThermalFEA reader cannot represent. Load groups are names kept with the study: their loads are in this file, the groups only in a portable study."],
  ["model_schema1", "Schema-1 compatible model", "A file for the original application, if nothing physical would be lost; otherwise it is refused with reasons."],
  ["portable", "Portable study archive (.zip)", "The study with revisions, load groups, assets and, if chosen, results. No locks, grants or paths."],
];

export function exportView(state) {
  const cards = EXPORTS.map(([kind, title, text]) => {
    const got = state.built[kind];
    return `<section class="wbt-card"><h3>${esc(title)}</h3><p class="wbt-note">${esc(text)}</p>
      ${kind === "portable" ? `<label class="wbt-check"><input type="checkbox" data-f="results" data-testid="wbt-include-results"${state.f.results ? " checked" : ""}> Include results</label>` : ""}
      ${button("build", "Prepare file", { id: `build-${kind}`, arg: kind })}
      ${got?.error ? `<p class="wbt-warn" role="alert" data-testid="wbt-refused-${kind}">${esc(got.error)}</p>` : ""}
      ${got?.file ? `<div data-testid="wbt-built-${kind}"><p>${esc(got.file.name)} · ${esc(got.file.bytes)} bytes · SHA-256 ${esc(got.file.sha256)}</p>
        ${got.notes.length ? `<h4>${kind === "model" ? "Not represented by the original reader" : "Left out or to check"}</h4>${messages(got.notes.map(describe))}` : "<p>Nothing was reported as left out.</p>"}
        ${button("download", "Download", { id: `download-${kind}`, arg: kind, primary: true })}</div>` : ""}</section>`;
  }).join("");
  return `<p class="wbt-note">Exports use the working draft and the saved study as the server holds them. Preparing a file starts no job.</p>${cards}`;
}

export async function openExport(host, ctx) {
  const state = { built: {}, seq: 0 };
  const ui = mount(host, ctx, {
    title: "Export", testid: "wbt-export", state, view: exportView,
    onField(key) { if (key === "results") { state.seq += 1; delete state.built.portable; ui.render(); } },
    actions: {
      async build(kind) {
        delete state.built[kind];
        const seq = (state.seq += 1);
        const data = await ui.call(`export/${kind}`, kind === "portable" ? { include_results: Boolean(state.f.results) } : {});
        if (seq !== state.seq) { ui.render(); return; }
        if (data) state.built[kind] = { file: data.file, notes: data.notes || [] };
        else if (ui.alive()) { state.built[kind] = { error: state.error }; state.error = ""; }
        ui.render();
      },
      download(kind) {
        const file = state.built[kind]?.file;
        if (file) ctx.download(file);
      },
    },
  });
  return ui;
}
