# Workbench studies: define, mesh, solve and evaluate (3B)

One local plate study across five stages: **Define, Inspect, Review, Solve, Evaluate**. A stage only changes the view. Saving is your decision in Review. Starting a job is a separate decision, **Run RevN** in Solve. After the launcher starts, everything happens in the browser. The rules underneath (one writer, exact review, verified evidence, scoped assistant) are in the [3A and 3A.1 guide](workbench-3a-guide.md). Decisions: AD-34 to AD-41 in [DECISIONS-2C.md](DECISIONS-2C.md).

## Start and resume

From the repository folder, in PowerShell:

```powershell
.\scripts\workbench.ps1
```

This opens **Studies** at `http://127.0.0.1:8765/study.html` with the scripted offline assistant. Nothing leaves the computer. Your studies are in `%APPDATA%\ThermalFEA\workbench-studies`, so running the script again, even after a restart, shows the same studies. Stop the server with Ctrl+C.

| Need | Command |
|---|---|
| A disposable folder (practice, tests, an earlier walkthrough folder) | `.\scripts\workbench.ps1 -StudiesRoot "$env:TEMP\tfea-practice"`. It prints a line beginning `$env:THERMALFEA_STUDIES_ROOT =`. Paste that line in any second window before solving. |
| Another port | `-Port 8790` |
| Inspect an existing file, read-only | `-Model FILE.tfea` or `-Study FOLDER.tfstudy` |

If Windows refuses the script, use `powershell -ExecutionPolicy Bypass -File scripts\workbench.ps1`.

Saved revisions, decisions and jobs survive a restart. Unsaved form values, the assistant session and any consent do not. Reloading the page in the same tab keeps that tab's study, draft and assistant session while the server runs.

**Studies** shows each study's access for *this* tab:

| Access | Action |
|---|---|
| Open in this tab | **Return to study**: nothing changes. |
| Available | **Open**: no job is started. |
| Being edited in another tab | **Transfer editing…** warns first. The other tab can then no longer save, its assistant session ends, and its unsaved changes are not transferred. If editing changes hands while the warning is open, you are asked again. |
| In use by another ThermalFEA process | **Refresh** only. Close it there, or let its solve finish. |

*Check on open* means a completed job is recorded. Its results are verified when you open the study.

## Exercise: Plate mesh exercise (about 15 minutes)

1. **New study**, title *Plate mesh exercise*. In **Assistant**, send: *Create a steady planar plate 100 mm wide, 40 mm high and 10 mm deep. Use one material with isotropic conductivity 50 W/(m·K). Hold the left edge at 400 K and the right at 300 K. Insulate top and bottom. Use 5 mm linear triangles.* ThermalFEA previews the plate in **Review**. **Accept and save** gives Rev1, unsolved.
2. **Inspect → Generate mesh.** Select the right edge: its segments add up to 40 mm, and 40 mm × 10 mm depth is 0.0004 m². Choose **Locate element…** to see the triangle with the smallest angle.
3. Open **Assistant**, choose **Start a new session**, open **Allow more for saved Rev1**, select the mesh and choose **Allow and start session**. Ask: *Generate the mesh for this saved plate and tell me how many triangles it has and which element has the smallest angle.* The mesh is *reused*: the plate did not change.
4. **Solve → Run Rev1**, then **View results**. The contour runs from 400 K to 300 K. Probe (50, 20) mm: 350 K. Left heat is +20 W, right −20 W.
5. In **Define**, change only the conductivity to 25 and save Rev2. It has no mesh and no solution. **Predict first:** does the center temperature change? Does the heat rate?
6. Allow the assistant to generate the mesh and prepare the run. Look at Solve: the run is prepared, and nothing has started. Choose **Run Rev2** yourself.
7. **Evaluate**: both centers are 350 K, and the heat is +10 and −10 W. With fixed end temperatures the temperature line stays the same, and Q = k·A·ΔT/L halves. The contours use one shared scale. Allow the assistant to read both runs, ask it to compare them, and check its numbers against the table: left −10 W, right +10 W. Choose **Swap**. The permission ends. Allow both again (Rev2 is now the baseline) and ask once more: table and assistant both give left +10 W, right −10 W.
8. Change only the mesh target to 2.5 mm, save Rev3 and generate its mesh. It has more, smaller triangles. Leave Rev3 unsolved. This plate's exact solution is linear, so a finer mesh cannot show better accuracy here.
9. Close the study, stop and restart the launcher, and open the study by name. Rev1 and Rev2 still show their own meshes, contours and values. No job starts.

*About the agent:* which steps could it do, and which one always waited for you? *About the physics:* why do two different heat rates belong to identical contours?

## Two kinds of mesh

| | Inspection mesh | Run mesh |
|---|---|---|
| Made by | **Generate mesh**, or the assistant if you allowed it | the job, when you choose Run RevN |
| Of | the current saved revision | the run's own saved case |
| Kept | in the server's memory; dropped by an edit, save, close or restart | in the run's stored results |
| Label | *Inspection mesh · Rev1 · unsolved* | *Run mesh · Rev1 · historical · 1a2b3c4d* |
| Use | look at triangles, shape and edge coverage | drawn with that run's temperatures and heat rates |

A job never uses the inspection mesh; it makes its own. The two usually match, but only the run mesh belongs to the results. The smallest angle and aspect ratio describe shape. They do not show how accurate a solution is.

## Who may do what

| Action | You | Assistant without extra permission | Assistant with your permission |
|---|---|---|---|
| Propose a plate | yes | yes | yes |
| Accept and save | yes | no | no |
| Generate the inspection mesh | yes | no | *mesh* selected |
| Prepare a run, read job status | yes | no | *prepare* selected |
| **Run RevN, cancel** | **yes** | **no** | **no** |
| Read stored results | yes | no | only the one or two runs you selected |
| Repair, transfer editing, change permission | yes | no | no |

Permission covers one saved revision and one session. It ends when you save, transfer, close or end it, change the runs or their order in Compare, or change the model profile. The server checks it again before every request. With a remote model you also see, before anything is sent, the destination, the capabilities and what is and is not shared. Node coordinates, triangles and full fields are never sent.

**Sharing results follows the Compare order.** Before you allow two runs, the panel names the baseline and the comparison with revision and run ID. That order is part of the permission: the assistant's change is comparison minus baseline, with the same sign as the table.

- **Swap**, another run, **None**, or a pair that ThermalFEA chooses after *None* ends a permission to read results. Tick the runs again to share the new pair. Reading the same pair again, or drawing another run, changes nothing. A mesh or prepare permission alone does not depend on Compare.
- You may share one run, or a pair other than the one in the table. The panel then says **Separate selection** and shows what Compare has.
- This page stops using an ended permission at once and then tells the server. *The server confirmed it* appears only after its reply. If there is no reply, choose **Try to end it again**; a new session cannot start before that.
- Earlier answers stay readable with their own order and values. A reply that arrives after the end is marked as belonging to the earlier selection.

## Running a job

- **Solve** lists the saved case, the time limit and the attempts left. Showing this starts nothing. **Run RevN** records your authorization and starts one local worker process.
- A repeated click or a repeated request for the same decision returns the same job. If the reply is lost, **Check run status** asks again without starting a second job.
- The job does not depend on the page. You may reload or close the tab; the server keeps watching and enforces the time limit (10 minutes). While a job runs, editing and closing the study wait. Earlier results stay readable.
- **Cancel job** asks the worker to stop, then ends it. A cancelled, failed or timed-out job leaves the revision unsolved, and you may run it again as a new attempt (12 attempts and 30 minutes of solver time per study).
- *Finished* is not *solved*. A run counts as solved only after its stored results pass verification.
- If the server stops during a job, the job is recorded as interrupted when the study is next opened.
- The command line stays available in Solve under **Run it from the command line instead**. It needs the study closed here.

## Reading results

Choose the displayed run in Evaluate. Its drawing, dimensions, probe and heat rates all come from that run, even when the study has moved on.

- **Temperature** is colored from the stored nodal values, linear inside each triangle. **Shared scale** covers both compared runs; without it the scale is this run's own range.
- **Probe**: click the drawing or enter a point. The value is interpolated in the triangle that contains the point. A point outside the plate has no value.
- **Boundary heat** is the stored reaction of the whole edge, in W, positive into the solid. An insulated edge has a condition, not a measurement.

## What the application decides, and where to see it

- **Automatic preview** happens only when all of these hold: the study is a clean, blank Rev0; the reply is a completed answer with exactly one valid proposal; and you did nothing to the draft since sending. Its place in the edit order is reserved when you press Send, so a later edit of yours always wins, in the browser and on the server. Otherwise the proposal stays beside your work with the reason, **Keep my draft** and **Compare with my draft**.
- **Review** shows values from the validated candidate, not from the assistant's prose. Changes are compared in SI units, so 0.1 m and 100 mm are the same.
- **Agent Inspector** separates *Decisions saved with the study* (who previewed, approved, authorized and solved; survives a restart) from the assistant session (original request, arguments, replies; this server session only). Sessions that end are kept in the page until you close or reload it. Download what you need.
- **Evaluate** reads each run's own case, field and named reactions with the same function as the `read` command, and verifies them again on every visit. A difference is withheld, with the reason, when the center is at another point, an edge's length or heat-flow area differs, or an edge has a fixed temperature in only one case. For heat rates through different areas this is a comparison convention of this plate workflow, not a physical limit: total heat can still be compared in a design trade, so both values stay visible. Insulated edges are conditions, not measured zeros.
- **Read again** gives one verdict to the whole study. The comparison, header, stage strip, History and Solve guidance change together, for every recorded run and not only the two selected. A result that *failed verification* was read and rejected. *Not confirmed* means the read itself did not succeed, so nothing is known until you read again. Reading never changes your draft, review, saved revisions or jobs.
- **Recovery** (*Check save status*, *Reconcile*) stays visible on every stage until it is settled. You cannot leave a study before that.

## Trace of one plate

1. `study.js` `send` reserves a draft sequence (`cleanBlank`, `createDraftTracker`) and posts `/api/live/ask`.
2. `workbench_ask.AskRun` → `workbench_engineering._execute` validates `propose_plate` and records `aprop-…`.
3. `autoPreviewDecision` → `autoPreview` posts `/api/study/adopt` with `auto`.
4. `WritableStudyService.adopt` rechecks order (`_fresh`), scope, consent and `_auto_problem`, then `_preview_locked` builds the geometry and a native proposal.
5. `study_views.reviewHtml` shows it. **Accept and save** → `applySave` → `WritableStudyService.apply` → `_apply_checked` grants the owner approval and commits Rev1.
6. **Generate mesh**: `generateMesh` → `/api/study/mesh` → `NativeOperations.generate_mesh` → `api.build`, `api.mesh` → `workbench_mesh.project`. `study_field.paintSource` draws the arrays from `/api/study/mesh/view`.
7. **Run RevN**: `preparePlan` → `run_prepare`; `runNow` → `run_submit` → `workbench_solve.submit_saved` records the authorization and queues the job (`JobQueue` → `study.worker`). `_start_supervisor` watches it; `watchJob` only reads.
8. `/api/study/field`, `probe` and `boundary` → `workbench_results` read the stored file after verification.
9. An allowed assistant request: `sharedSelection` fixes the order shown → `allowSession` → `/api/study/assistant` with `grants` → `workbench_engineering._scoped_source`; a tool call → `AskRun._execute` rechecks permission → `NativeOperations.assistant_operation` → the same `generate_mesh`, `run_prepare`, `probe` and `boundary`. Every change of the Compare pair goes through `setPair`; a different pair calls `endPermission` → `/api/live/revoke`.
10. `/api/study/results` → `workbench_compare.results` → `measure` → `workbench_verify.read_one` → `compare` → `compareTable`. The same reply carries `facts` (`_solution_facts`), which `withSolutionFacts` puts into the open study.

## Tests

`tests/spec02/test_workbench_3b_operations.py` (native meshes, authorized jobs, faults, stored results), `test_workbench_3b_assistant.py` (permission, consent, refusals, equal numbers) `test_workbench_3b_b1.py` (comparison order and withdrawal) and `test_workbench_3b.mjs` (drawing, picking, scale, permission panel). `tests/browser/workbench_compare_scope.mjs` checks the order in a real browser. The 3A.2 behavior stays covered by `test_workbench_3a2.py` and `test_workbench_3a2.mjs`.

## Known limits

- One rectangular steady plate with constant conductivity and linear triangles. No heat-flux contours, mesh refinement study, CAD or other physics.
- An inspection mesh above 60,000 estimated triangles is refused, and a run mesh above that is not drawn. Neither is coarsened. A run too large to draw can still be solved, probed and compared.
- One job at a time per study.
- Inspection meshes and assistant sessions are lost on restart. Saves, run authorizations, jobs and results are kept.
- Closing a browser tab without **Close study** leaves the study open in the server. Another tab must then transfer editing, or you restart the server.
- The offline assistant is a script with fixed phrases that makes real tool calls. It shows the orchestration and permissions, not how a live model behaves.
