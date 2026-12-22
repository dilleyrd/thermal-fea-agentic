# Workbench studies: define, review, solve and compare (3A.2)

One local plate study across five stages: **Define, Inspect, Review, Solve, Evaluate**. A stage only changes the view. Saving is your decision in Review. Solving is your separate authorization in PowerShell. The rules underneath (one writer, exact review, verified evidence, scoped assistant) are described in the [3A and 3A.1 guide](workbench-3a-guide.md). Decisions: AD-34 to AD-37 in [DECISIONS-2C.md](DECISIONS-2C.md).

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
| In use by another ThermalFEA process | **Refresh** only. Close it there, or let the solve finish. |

*Check on open* means a completed job is recorded. Its results are verified when you open the study.

## Exercise: which change halves the heat? (about 10 minutes)

1. **New study**, title *Plate exercise*. In **Assistant**, send: *Create a steady planar plate 100 mm wide, 40 mm high and 10 mm deep. Use one material with isotropic conductivity 50 W/(m·K). Hold the left edge at 400 K and the right at 300 K. Insulate top and bottom. Use 5 mm linear triangles.*
2. The plate opens in **Review** as *Unsaved · Based on r0*. ThermalFEA previewed it automatically. Nothing is saved. Select the right edge: 300 K, 40 mm, 0.0004 m² (length × depth).
3. **Edit** the width to 120, look at the right edge, then restore 100 and choose **Preview and review**. **Accept and save**: r1, unsolved.
4. **Solve**: choose **Close for external solve**, copy the command, and run it in a second PowerShell window in the repository folder. `--authorize` is your permission for that one job. Then open the study again.
5. In **Define**, change only the conductivity to 25. Review shows one change, 50 → 25 W/(m·K). Save r2 and solve it the same way.
6. **Predict first:** does the center temperature change? Does the heat rate?
7. **Evaluate** compares r1 and r2. Both centers are 350 K, because the fixed ends set the same straight temperature line. The left heat falls from +20 to +10 W and the right from −20 to −10 W, because Q = k·A·ΔT/L with A = 0.04 × 0.01 m². **Swap** reverses every sign.
8. Restore 50, save r3 and restart the server. r3 is unsolved, although its physics equals r1's: only r1 was authorized and solved.

*About the agent:* which step did ThermalFEA take by itself, and why was it allowed only once? *About the physics:* which measurement tells r1 and r2 apart?

## What the application decides, and where to see it

- **Automatic preview** happens only when all of these hold: the study is a clean, blank r0; the reply is a completed answer with exactly one valid proposal; and you did nothing to the draft since sending. Its place in the edit order is reserved when you press Send, so a later edit of yours always wins, in the browser and on the server. Otherwise the proposal stays beside your work with the reason, **Keep my draft** and **Compare with my draft**.
- **Review** shows values from the validated candidate, not from the assistant's prose. Changes are compared in SI units, so 0.1 m and 100 mm are the same.
- **Agent Inspector** separates *Decisions saved with the study* (who previewed, approved, authorized and solved; survives a restart) from the assistant session (original request, arguments, replies; this server session only). Sessions that end are kept in the page until you close or reload it. Download what you need.
- **Evaluate** reads each run's own case, field and named reactions with the same function as the `read` command, and verifies them again on every visit. A difference is withheld, with the reason, when the center is at another point, an edge's length or heat-flow area differs, or an edge has a fixed temperature in only one case. For heat rates through different areas this is a comparison convention of this plate workflow, not a physical limit: total heat can still be compared in a design trade, so both values stay visible. Insulated edges are conditions, not measured zeros. The drawing beside the table is the saved geometry, not a run's mesh or field.
- **Read again** gives one verdict to the whole study. The comparison, header, stage strip, History and Solve guidance change together, for every recorded run and not only the two selected. A result that *failed verification* was read and rejected. *Not confirmed* means the read itself did not succeed, so nothing is known until you read again. Reading never changes your draft, review, saved revisions or jobs.
- **Recovery** (*Check save status*, *Reconcile*) stays visible on every stage until it is settled. You cannot leave a study before that.

## Trace of one plate request

1. `study.js` `send` reserves a draft sequence (`cleanBlank`, `createDraftTracker`) and posts `/api/live/ask`.
2. `workbench_ask.AskRun` → `workbench_engineering._execute` validates `propose_plate` and records `aprop-…`.
3. `autoPreviewDecision` → `autoPreview` posts `/api/study/adopt` with `auto`.
4. `WritableStudyService.adopt` rechecks order (`_fresh`), scope, consent and `_auto_problem`, then `_preview_locked` builds the geometry and a native proposal.
5. `study_views.reviewHtml` shows it. **Accept and save** → `applySave` → `WritableStudyService.apply` → `_apply_checked` grants the owner approval and commits r1.
6. `_external_solve` composes the command. `workbench_verify.solve` authorizes and runs the job (`JobQueue` → `study.worker`).
7. `/api/study/results` → `workbench_compare.results` → `measure` → `workbench_verify.read_one` → `compare` → `compareTable`. The same reply carries `facts` (`_solution_facts`), which `withSolutionFacts` puts into the open study.

## Tests

`tests/spec02/test_workbench_3a2.py` (ownership, transfer, automatic preview, handoff text, comparison on three real jobs, damaged and incompatible sources, one verdict for every surface) and `test_workbench_3a2.mjs` (stage, draft, preview and display rules).

## Known limits

- One rectangular steady plate with constant conductivity. Solving stays outside the browser. There is no job monitoring, mesh or contour display, or interactive probe, and the assistant cannot read results. These are 3B.
- Closing a browser tab without **Close study** leaves the study open in the server. Another tab must then transfer editing, or you restart the server.
- The comparison reads the plate center and whole-edge heat rates only.
- The offline assistant is a script that always proposes the same plate. This shows the orchestration, not how a live model behaves.
