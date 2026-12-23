# 3C architecture and module contracts

The native `Model` (`thermalfea.model.model`) is the only model. The plate definition of 3A/3B
stays as a template and as the legacy `/api/study/preview` route.

## Flow

```
Properties / canvas / assistant proposal
   -> typed operations  (study/native_ops.py: registry, unit parsing, native validators)
   -> working draft     (study/native_draft.py: model JSON, undo/redo, unresolved inputs, draft.json)
   -> review            (session.propose on the saved base; workbench_study preview/apply)
   -> saved revision    (journal, approval; may be incomplete)
   -> inspection mesh / run plan / worker (unchanged authority; general model)
   -> verified run -> study/native_results.py (read), native_exports.py (files)
```

## Rules for every module

- Pure Python services in `src/thermalfea/study/`. No Qt import. No HTTP in the service modules:
  functions take a `Model`, `BuiltGeometry`, `Results` or paths and return JSON-ready dicts.
- SI and K inside. Each JSON number either has an SI key suffix (`_m`, `_K`, `_W`) or sits beside
  a `unit`. Display conversion is done on the server with `core.units` (`from_si`, `UnitSettings`).
- Errors are `ModelError` with a plain message that names the object and the remedy.
- Never truncate silently: bounded transfers carry `"simplified": true` with the reason and totals.
- Browser modules (`web/workbench/wb_*.js`) are ES modules with no dependency and no build step.
  They export functions that receive a DOM element plus callbacks. No numerics beyond drawing
  transforms. All text goes through an escaper. `data-testid` on every control.

## Object addresses

`"<kind>:<key>"`. Kinds and keys: `geometry:<op id>`, `selection:<name>`, `part:<region uid>`,
`material:<name>`, `load:<bc uid>`, `contact:<uid>`, `stream:<uid>`, `node:<id>`, `branch:<id>`,
`mesh:settings`, `analysis:settings`, `initial:settings`, `model:settings`.
Mesh rules are `meshrule:<table>:<selection>` with table `part_sizes`, `curve_sizes`, `point_sizes`,
`curve_divisions`, `structured` and `meshrule:refinement:<index>`.

## Quantities in operation arguments

- number field: `{"value": 5, "unit": "mm"}`; a bare number is refused for a dimensional quantity
  unless the caller names its unit; text `"5 mm"` is accepted.
- function field: as above, or `{"expression": "300 + 5*t", "unit": "K"}` (result unit), or
  `{"table": {"variable": "T", "x": [..], "y": [..], "x_unit": "K", "unit": "W/(m·K)"}}`.
- `null` clears an optional field. For a required field it makes the object unresolved: the draft
  records `address/field`, review shows it, and Solve is blocked until it is set.

## Drawing data (`native_view.drawing`)

```
{"bbox_m": [x0,y0,x1,y1], "axisymmetric": bool,
 "points":   [{"tag", "x", "y", "ops": [ids]}],
 "curves":   [{"tag", "points": [[x,y],..], "length_m", "surfaces": [tags], "exterior": bool, "ops"}],
 "surfaces": [{"tag", "loops": [[[x,y],..],..], "center_m", "area_m2", "part": address|null, "ops"}],
 "entities": {address: {"dim": 0|1|2, "tags": [..]}},
 "symbols":  [{"object": address, "kind", "dim", "tags", "label", "active"}]}
```

## Result field data (`native_results.field`)

```
{"run_id","step","time_s","quantity","unit","label","min","max","min_at":[x,y],"max_at":[x,y],
 "nodes": [[x,y],..] (m), "triangles": [[a,b,c],..], "values": [per node or per corner],
 "values_at": "node"|"corner", "edges": [[a,b,..],..] element outlines, "triangle_part": [index],
 "parts": [{"address","name"}], "simplified": false}
```

Quadratic elements are subdivided for drawing with native shape functions. Contact interfaces keep
their duplicate nodes, so both side temperatures survive.

## HTTP contract (all `POST /api/study/...`, JSON)

Every body carries `study_handle` and `lease`; draft writes also carry `draft_seq` (the page adds
all three, panels never see them). Panels call `ctx.api(path, body)`, which resolves to
`{ok, status, data}`; on `ok:false`, `data.error` is the message to show. Paths are relative to
`/api/study/`.

| Path | Body | Reply |
|---|---|---|
| `model` | `{which: "draft"\|"saved"}` | `{model}` |
| `model/object` | `{address, which}` | `native_view.properties` dict |
| `model/entity` | `{dim, tag, which}` | `native_view.entity_facts` dict |
| `model/edit` | `{operations: [{op, ...}], label}` | `{results: [{op, address, label}], notes, model}`; a refused batch is 422 with `{error, operation_index, op}` and changes nothing |
| `model/undo`, `model/redo` | `{}` | `{model}` |
| `model/review` | `{}` | study view with `preview` |
| `model/restore` | `{revision}` | `{model}` (draft becomes that revision's content) |
| `model/recover` | `{choice: "continue"\|"discard"}` | `{model}` |
| `catalog` | `{}` | `{operations: native_ops.catalog()}` |
| `tools/materials`, `tools/fluids`, `tools/correlations`, `tools/units` | `{}` | `native_tools` dicts |
| `tools/htc` | `{spec}` | `{result, load}` (`load` = `as_load`) |
| `tools/convert` | `{value, quantity, from, to, difference}` | `native_tools.convert` |
| `tools/library-save` | `{material: address}` | saves the material in the user library |
| `result/<fn>` | `{run_id, step, ...}`; fn = info, field, mesh, vectors, probe, nodal_probe, path, history, heat_flows, contacts, energy, films, streams, stream_curves, network, compare (`run_ids: [baseline, comparison]`) | `{result, eligible, facts}`; `eligible:false` has `reasons` |
| `result/views` | `{action: "list"\|"save"\|"delete"\|"rename", view: {name, kind, settings}}` | `{views}` named plots, kept outside the physical model |
| `export/<kind>` | kind = nodal_csv, vtu, contour_image, chart_image, chart_csv, report_html, animation, model, model_schema1, portable, ffmpeg | `{file: {name, media_type, bytes, sha256, data_base64}, trace, notes}` |
| `files/upload` | `{name, data_base64}` | `{asset: {id, name, format, summary, warnings, unresolved}}` |
| `files/geometry-preview` | `{asset, scale}` | `native_files.geometry_preview` |
| `files/examples` | `{}` | `{examples}` (no study needed) |
| `files/new-from` | `{source: "example"\|"asset"\|"blank"\|"plate", id, title, analysis}` | opens a new writable study with the content as draft (no study needed for example/blank) |
| `files/inspect` | `{asset}` | read-only `{model, results}` of an upload |

`model` = `{which, name, analysis, units, revision, base_revision, dirty, tree, drawing, issues,
coverage, undo: [labels], redo: [labels], unresolved: [{key, address, field, label, message, text}],
build: {ok, error, feature}, recovery: null|{saved_at, base_revision, steps}, mesh_plan}`.

### Added routes and fields

| Path | Body | Reply |
|---|---|---|
| `model/mesh` | `{}` | inspection mesh of the *draft*, in memory: `{mesh: native_mesh.inspect(...)}`; never a saved inspection mesh |
| `model/relink` | `{address, asset}` | `{model}`; connects an uploaded file to an object that lost its external file |
| `result/<fn>` with `asset` instead of `run_id` | uploaded results | same readings, `eligible:false`-style facts say "uploaded file, not verified by this study" |
| `run/prepare` with `continue_from: run_id` | | `run_plan.continuation` = `{run_id, revision, from_time_s, end_time_s, stored_steps, changes, problem}` |
| `files/new-from` `source:"study"` | `{id: study_key, title}` | an independent copy (Save As) |
| `files/new-from` `source:"plate"` | `{title}` | a new study whose draft is the 3B plate template |
| `variants` | `{action:"list"}`, `{action:"create", name, from:"saved"\|"draft"}`, `{action:"open", name}` | named alternatives; `open` brings one into the draft as one undoable step. It is reviewed and saved before it is solved |
| `result/checks` | `{run_id}` | findings of the native run checks and, where a textbook reference applies, expected and computed values |
| `result/changes` | `{run_id}` | `{revision, current, changes: [text], more}`: what differs between the model a run solved and the current draft; display units never count |
| `result/<reading>` with `partial: true` | a cancelled run | the stored steps, `eligible: false` and a `source.note` that this is no finished solution. Exports and the assistant refuse such a run |
| `result/summary` | `{run_id, step}` | the native text summary |
| `result/vectors` | also `density` (1 to 200 arrows across) | |
| `export/vector_image`, `export/vtu` with `name` | | arrow picture; ParaView files under a chosen name |
| `tools/function` | a typed value, table or expression with its quantity | checked entry and samples for its preview plot |
| `tools/library-remove` | `{name}` | removes a solid from the user library; models keep their copies |
| `run/limits` | `{limits: {solve_attempts, wall_time_s, job_wall_time_s}, seen: {same keys}}` | `{allowance, job, active, attempts}`; owner only, finite ranges, 409 `limits_changed` when `seen` is old. Consumption and stops are kept, the prepared run is dropped, nothing starts |
| `model/load-groups` | `{action: "create"\|"change"\|"delete", name, new_name?, loads: [addresses]}` | `{model}`; names existing loads. No draft step, no physics |
| `messages` | `{after}` | native messages of this study's requests and the stored log of its runs |

Further fields. The drawing has `construction`: points and lines that bound no surface yet
(`object`, `kind`, `points`, `length_m`). `study/list` has `last_opened` and is sorted by it.
`jobs.job.solver` is the worker's last report (`step`, `time_s`, `dt_s`, `iterations`, `residual_W`,
`converged`, `trace`); it is sampled, so a stopped run may have stored a little more. A model issue
has `missing_file` when a drawing did not come along with an upload; `model/relink` connects it.
Contour levels go from 1 to 256.

`export/chart_csv` and `export/chart_image` take either the shown `series`, or `reading` (`path` or
`history`) with `spec` and `step`; then the server reads the series from the stored run. The
assistant may use only the second form. `read_model` also returns `uploaded_files`
(`[{asset, name}]`), and `read_results` has the reading `summary`.

Two files stand beside the model: `views.json` (named plots, display units, load groups; checked on import) and
`assets/names.json` (asset ID to the owner's file name). Both travel in a portable copy.

`allowance` (in job replies and the run plan) = `{solve_attempts, wall_time_s, job_wall_time_s: {limit, used, left,
default}, highest, stopped}`. `model.load_groups` = `[{name, loads: [{address, label, active}]}]`. The
operation `edit_loads {loads, active | remove, group}` changes several loads in one step.

A run is `verified` only if the check `steps_aligned` passes: `solver/step_data.py` compares the
stored length of every per-step dataset with the stored times. Readings, charts, exports, the
assistant, the CLI and continuation all use that verdict or the same function.

`run_plan.ready:false` lists `problems: [{code, message, address?}]`. `study view.native` =
`{dirty, undo, redo, problem, recovery}`. `study view.preview.kind` is `"plate"` or `"model"`.

## Assistant contract (3C)

`assistant` body `grants`: `{model, mesh, prepare: bool, results: [run ids, baseline first], once: bool}`.
Without grants the assistant has no study data. It can propose, look up library data, convert units
and calculate a film coefficient. `once:true` limits every grant to the first question that uses it.

A proposal record (in `/api/live/requests` and the reply's `proposals`) has `tool: "propose_plate"`
(field `definition`) or `tool: "propose_changes"` with:

```
{proposal_id, purpose, operations: [{op, ...}], results: [{op, label, address}], changes: [text],
 notes: [text], issues: [{severity, message, address}], assumptions: [text],
 checked: bool, base: {revision, draft_key}}
```

`adopt {conversation_id, proposal_id, draft_seq, expected_review?, auto?, on_newer_draft?}` applies
the operations to the native draft as ONE undoable step (actor `assistant`) and opens the review.
Reply: the study view. `409 draft_changed` when the draft changed after the proposal was made; the
owner may repeat with `on_newer_draft:true`. A refused operation changes nothing (422 with
`operation_index`).

`request_access` is a tool without effect: its operation record has
`{tool:"request_access", outcome:"requested", result:{need: ["model"|"mesh"|"prepare"|"results"], runs, reason}}`.
The page shows it as a question with Allow once, Allow within r*N*, and Decline. `show_in_workbench`
records `{outcome:"shown", result:{address}|{run_id, quantity, step}|{stage}}`; the page follows it
unless the owner has moved on. `prepare_export` records `{outcome:"prepared", result:{kind, body,
summary}}`; the owner downloads it with one button.
