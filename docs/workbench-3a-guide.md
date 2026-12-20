# Workbench 3A: create, review and save a local study

3A adds one narrow exception to the Workbench's read-only operation. A **new** local study created by the browser editor can be defined, reviewed, saved and reopened. A separate offline command solves a selected saved revision once and reads the stored results back. Imported models and studies stay read-only (the existing **Inspect** route). The assistant can only *propose*.

Decisions: AD-23 to AD-26 in [DECISIONS-2C.md](DECISIONS-2C.md). Browser job controls, mesh and contour display and assistant access to results are deferred to 3B.

## Launch (Windows, offline)

```powershell
$env:APPDATA="$env:TEMP\tfea-3a\appdata"; $env:XDG_CONFIG_HOME=$env:APPDATA
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="Agg"; $env:OMP_NUM_THREADS="1"
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture --studies-root "$env:TEMP\tfea-3a\studies"
```

Open `http://127.0.0.1:8765/study.html`, or use **New study ↗** in the Workbench header. The console prints the study folder. Without `--studies-root` the folder is `%APPDATA%\ThermalFEA\workbench-studies`. `--live-fixture` makes the assistant the **offline scripted fixture**: it supplies one scripted `propose_plate` call (the walkthrough's values) and composes its reply from the real tool result. It never approves, saves or reports numbers.

## Owner walkthrough (plate exercise)

1. **Studies → New study**, title *Plate exercise*. The header shows **Saved r0 · Blank study · Writable local study**. The viewport says the study is blank, and nothing is built.
2. **Assistant** tab: paste the walkthrough request and press **Send**. The reply lists the proposed values, and a card reads *Proposal aprop-… · not applied*. **Original response (as received)** shows the reply including its intent marker.
3. **Review proposal**. The viewport shows **Proposed model · not saved on base r0**: the actual built edges, 100 mm and 40 mm dimensions, the depth line, the material label and the edge labels (*Left · 400 K*, *Right · 300 K*, *Top/Bottom · Insulated*). Click an edge, in the viewport or in the Model explorer. The **Object inspector** shows its resolved curve, owner, length, x/y extent and heat-flow area (length × depth, for example 0.0004 m² on the left side), and the matching row in **Define** is highlighted. Every value is labelled *assistant proposal*.
4. In **Define**, change Width to **120**. The review is marked out of date and **Apply and save** is disabled until the refreshed review arrives. The right edge then moves to x = 120 mm, and the field reads *owner correction (assistant proposed 100 mm)*.
5. **Agent Inspector** shows:
   - the study record: key, saved revision, open review and candidate hash;
   - the tool catalog and the server-enforced powers (`proposal_only`);
   - the original arguments of each call (width 100 mm);
   - the proposal with its owner decisions (*adopted_for_review → previewed → previewed (owner corrected width)*);
   - the request records, plus **Download export (JSON/Markdown)**.

   The baseline is still r0. Press **Discard**: the blank study returns.
6. Send the request again, **Review proposal** at 100 mm, then **Apply and save** once. The banner reads *Saved revision r1 … review prop-…, approval appr-…, journal entry 1. No analysis was started.*
7. **Close study** releases the writer lock. The banner repeats the study key. Then run the verification command (below) for r1.
8. **Studies → Reopen**. The study shows r1, **Solved revision**, all four edges and *target 5 mm*. In **Define**, change only k to **25**. The review lists exactly one change, *Material Plate material: Conductivity (along axis) 50 W/(m K) → 25 W/(m K)*, and notes that saving makes the r1 run historical. **Apply and save** gives r2. The history table shows *r1 … historical* and *r2 unsolved*, and the header shows *Analyst-confirmed, unsolved*.
9. **Close study**, solve r2, then read both runs back. Reopen: r1 is historical and r2 is current and solved. No third job exists.

Who supplied what: the assistant supplied the proposal (`aprop-…`, question and attempt in the export). The owner corrected width to 120 mm and then restored 100 mm. That correction was never saved, because the review it belonged to was superseded and only the last review was applied. The owner's **Apply and save** authorized r1: the approval has channel `workbench` and is bound to the exact candidate hash.

## Verification commands

Run these from the repository, after **Close study**:

```powershell
$root="$env:TEMP\tfea-3a\studies"; $key="study-xxxxxxxx"   # key from the editor
.\.venv\Scripts\python.exe -m thermalfea.study.workbench_verify solve --root $root --key $key --revision 1 --authorize
.\.venv\Scripts\python.exe -m thermalfea.study.workbench_verify solve --root $root --key $key --revision 2 --authorize
.\.venv\Scripts\python.exe -m thermalfea.study.workbench_verify read  --root $root --key $key
```

`solve` behaves as follows:
- It reads back the persisted definition of that exact saved revision.
- It refuses while the editor holds the writer lock.
- It records the analyst confirmation and an explicit authorization (channel `cli`, revision, physical basis, operation ID).
- It rechecks the revision and basis at submission.
- It runs one job through `JobQueue` → `study.worker`.
- It never repeats a complete run for the same revision and basis.
- Without `--authorize` it only prints the plan.

`read` never takes the writer lock and never meshes or solves. For each run it checks:
- the job's `results_run_id` against the file's `Results.run_id`;
- the file status `complete` and the converged last step;
- that the case hash equals the revision's model hash;
- that the basis matches the case;
- nonempty mesh and field alignment.

It then reports mesh counts, `post.path.value_at` at the plate centre, both `boundary_heat` reactions (stored reaction, whole load, positive into the solid) and the stored energy balance.

## Measured versus predicted (browser-saved study, two real jobs)

| Case | Mesh | T at (50, 20) mm | Left reaction | Right reaction | Imbalance |
|---|---|---:|---:|---:|---:|
| r1, k = 50 W/(m·K), predicted | — | 350 K | +20 W | −20 W | 0 |
| r1 measured | 230 nodes, 402 triangles | 350.000 K | +20.000 W | −20.000 W | 9.4e-13 W |
| r2, k = 25 W/(m·K), predicted | — | 350 K | +10 W | −10 W | 0 |
| r2 measured | 230 nodes, 402 triangles | 350.000 K | +10.000 W | −10.000 W | 4.7e-13 W |

The midpoint is the same in both cases. The halved reactions show that the conductivity change reached the solution. They also confirm the depth: A = 0.040 × 0.010 m² gives the 20 W scale. This linear case is reproduced exactly by linear triangles and says nothing about mesh convergence in general.

## Writes and identities (§1 native check)

| Operation | Baseline change or write | Returned ID | Saved artifact |
|---|---|---|---|
| New study | Manifest, blank snapshot, origin marker, writer lock | `study-…` | `study.json`, `models/<sha>.tfea`, `writer.lock` |
| Preview | Proposal + candidate snapshot; baseline unchanged; superseded reviews marked | `prop-…`, candidate hash | `proposals[]`, `models/<sha>.tfea` |
| Discard | Proposal → rejected; baseline unchanged | — | history entry |
| Apply and save | One ledger operation: approval (channel `workbench`), commit, journal, revision | `appr-…`, journal seq, `r1` | `approvals[]`, `journal[]`, `revisions[]`, `operations[op-…]` |
| Verification solve | Status `confirmed`, authorization event, run | `run-…`, file `Results.run_id` | `runs/<run_id>/case.tfea`, `case.tfea.h5`, `status.json` |
| Read | none | — | — |

Missing UI capability: none for 3A. Browser solve, mesh and contour views are 3B.

## Failed save (A4)

Reproduced at the starting commit. `StudyRecord.update()` saved outside its restore block, so a failed manifest replacement left the in-memory manifest ahead of disk, and `StudySession.apply()` left the in-memory store at r1. Both are repaired natively:
- `update()` restores on a failed save;
- `apply()` rolls the `HeadlessStore` back, and a store that cannot roll back sets `needs_reload`.

The editor then reloads the durable study. It marks the review stale, invalidates the attempt's approval (`invalidated: save_failed`), removes the unfinished operation and records `workbench_apply_failed`.

Tested outcome: disk and session agree on r0, with the same baseline hash and an empty journal. The failed review cannot be applied, and a fresh review and retry give r1 with one journal entry. If the cleanup itself cannot be written, every write is refused (`reconcile_required`) until **Reconcile** succeeds.

## What changed for the model

| Item | Value |
|---|---|
| Source kind | `engineering` (new; walls and imports unchanged) |
| Instructions | `workbench-engineering-system/3a`, rules 1–6 + intent rule. Model guidance only. |
| Tool | `propose_plate` (`propose_plate/1`, catalog `workbench-engineering-tools/1`, `additionalProperties: false`) |
| Request header | Study key and saved revision only; no model values, title or path |
| Server enforcement | Catalog allowlist (any other name is denied and recorded); typed validation; adopting a proposal needs the editing lease and a server-side lookup in that conversation; Apply binds lease, revision, base digest, proposal and candidate hash; approval only from the `workbench` route |
| Wall and import requests | Unchanged (parity golden passes) |

Records added: `ToolResult.proposal`, per-question `proposals` and `proposal_ids`, the `proposal_recorded` event, an export `proposals` section with owner decisions, validator 6d and a Markdown proposals table. Tool arguments are shown where the schema declares their nested structure. Earlier tools declare none, so their records are unchanged.

## Trace of one proposal (reading order)

1. `web/workbench/study.js` `send()` → `/api/study/assistant` (`WritableStudyService.assistant_source`) → `LiveWorkbenchController.engineering_handle` → `workbench_engineering.make_engineering_source`.
2. `/api/live/ask` → `AskRun._dispatch_one` → `propose_plate` `_execute` → `plate_definition.validate_definition` → `AskRun._record_proposal` (`aprop-…`).
3. `adopt()` → `WritableStudyService.adopt` → `proposal_record` → `_preview_locked`. This calls `plate_definition.build_plate_model` (`build.create_from_dimensions`, `selector_recipe`, `add_curve_selection`, `make_bc`), `carry_identity` for revisions, then `api.build`/`api.validate`/`edge_report` under the build and Gmsh locks, then `StudySession.propose` (consequential).
4. `applySave()` → `WritableStudyService.apply` → `StudySession.ledger` → `_apply_checked` → `authority.grant_approval(channel="workbench")` → `StudySession.apply` → `_record_applied`.
5. `workbench_verify.solve` → `JobQueue.submit` → `study.worker.run_job`. Then `workbench_verify.read` → `api.Results`, `post.path.value_at` and `api.measure(boundary_heat)`.

## Tests

- `tests/spec02/test_workbench_3a_study.py`: validation, A1–A4, the k revision, foreign studies.
- `test_workbench_3a_numerical.py`: A5, two real jobs.
- `test_workbench_3a_assistant.py`: assistant correction and owner edit, denials, the fixture matching direct entry.
- `test_workbench_3a.mjs`: editor helpers.

The browser pass used a scratch CDP driver against the launch above.

## Known limits

- One rectangle, one material, fixed-temperature or insulated edges, planar steady conduction only.
- Run state comes from the study record. In 3A the browser never starts or monitors a job.
- One server process owns the writer lock. A tab that loses its lease must take over; a crashed server leaves a lock that the next open reclaims (dead process).
- The assistant receives no model values. A revision proposed by the assistant restates every field.
- The writable-studies folder is listed by the server, so studies created elsewhere in that folder are ignored.
- The verification command solves only the current saved revision. An older revision keeps its original run.
- Real OpenRouter behavior with `propose_plate` is unverified (offline fixture and recording transports only).
