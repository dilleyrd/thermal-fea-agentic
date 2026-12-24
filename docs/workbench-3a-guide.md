# Workbench 3A: create, review and save a local study

> A record of 3A as it was. It writes revisions as r0, r1; the page now shows Rev0, Rev1.

> **Using the Workbench now?** Start with the [studies guide (3A.2)](workbench-studies-guide.md). It has the current launcher, stages and exercise. This page explains the underlying rules and keeps the 3A and 3A.1 history. Its button names and click paths describe the earlier editor.

3A adds one narrow exception to the Workbench's read-only operation. A **new** local study created by the browser editor can be defined, reviewed, saved and reopened. A separate offline command solves a selected saved revision once and reads the stored results back. Imported models and studies stay read-only (the existing **Inspect** route). The assistant can only *propose*.

Decisions: AD-23 to AD-26 in [DECISIONS-2C.md](DECISIONS-2C.md), with the 3A.1 integrity rules in AD-27 to AD-30 and [the 3A.1 section](#3a1-trust-the-reviewed-plate) below. Browser job controls, mesh and contour display and assistant access to results are deferred to 3B.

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
4. In **Define**, change Width to **120**. The review is marked out of date at once (*Previous review · out of date*) and **Apply and save** is disabled until the refreshed review arrives; a reply for the older draft is ignored even if it arrives before the next request. The right edge then moves to x = 120 mm, and the field reads *owner correction (assistant proposed 100 mm)*.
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
- 3A.1: `test_workbench_3a1_integrity.py` (C1–C4 service checks, two-process writer race, run identity fixtures), `test_workbench_3a1_assistant_scope.py` (C5 consent, scope, late reply; recording fake only) and `test_workbench_3a1.mjs` (draft tracker, Apply blockers, kelvin ordering).

The browser pass used a scratch CDP driver against the launch above.

## Known limits

- One rectangle, one material, fixed-temperature or insulated edges, planar steady conduction only.
- Run state comes from the study record. In 3A the browser never starts or monitors a job.
- One process owns the writer lock (an operating-system lock, 3A.1). A tab that loses its lease must take over; a crashed owner's lock is released by the operating system.
- The assistant receives no model values. A revision proposed by the assistant restates every field.
- The writable-studies folder is listed by the server, so studies created elsewhere in that folder are ignored.
- The verification command solves only the current saved revision. An older revision keeps its original run.
- Real OpenRouter behavior with `propose_plate` is unverified (offline fixture and recording transports only).

## 3A.1: trust the reviewed plate

3A.1 closes the integrity gaps found in 3A by static review. Each was reproduced first on `4417199` (two processes both won the writer lock in 20 of 20 trials; a stale tab discarded the new tab's review; restored r3 showed **Solved** through r1's run; an r0 proposal was adopted at r1; a 100 mm reply released after an edit to 120 mm re-enabled Apply).

| Requirement | Behavior now | Where |
|---|---|---|
| R1 fresh review | Every edit or context change (discard, adopt, save, close, reopen, takeover) advances a draft generation, so an older reply (success or error) is ignored. Each preview carries `draft_seq`; the server refuses an older sequence (`stale_draft`, nothing written). Apply is disabled while dirty, building, saving, invalid, superseded or reconciling, with the reason shown. Apply sends the displayed definition; the server refuses a mismatch (`candidate_mismatch`). Edits made during a save are kept as a new draft. | `study_model.createDraftTracker`, `applyBlockers`; `WritableStudyService.preview`, `_apply_checked` |
| R2 one writer | `WriterLock`: an OS byte-range lock on `writer.lock` (msvcrt on Windows, flock elsewhere), exclusive across processes and handles and released by the OS when the owner dies. The editor and the verification command claim it **before** `open_study`, so a loser never reconnects jobs or writes. Every mutating route rechecks handle and lease inside the study's lock; a takeover between lookup and mutation is refused (`lease_superseded`). `read` and imports never claim it. | `record.WriterLock`; `_open_path`, `_held`; `workbench_verify.solve` |
| R3 run ↔ revision | `JobQueue.submit(revision=…)` writes the revision into the first durable run record, before dispatch. One rule, `run_identity.classify_run`, is used by the editor (status, history, invalidation preview), `workbench_verify` (`read`, repeat and stale solve) and the read-only projection of editor studies: current only if revision, saved model hash and physical basis all match the current baseline; otherwise historical, `unbound` (no revision), `variant` or `conflict`. Lifecycle is separate; only a complete run with stored results solves a revision. | `run_identity.py`, `jobs.py`, `workbench_verify.py`, `workbench.py` |
| R4 assistant scope | `/api/study/assistant` creates a server-held scope (study, saved revision, lease). It is checked at authorize, at admission and before every provider call, and expires on save, takeover or close. A remote destination requires an explicit owner decision on a disclosure (destination, model and profile, study key, saved revision, proposal-only powers, tool, data sent and not sent, cost); the offline fixture needs none. Adoption rechecks the proposal's revision and scope (`proposal_stale`, recorded as `refused_stale`). Expired conversations stay readable and exportable until **Start a fresh conversation**. | `assistant_source`, `scope_problem`, `adopt`; `LiveWorkbenchController.authorize`, `_engineering_problem_locked` |
| R5 legible boundaries | Hot and cold come from the server's validated kelvin values (`temperature_K`), so 100 °C is hotter than 300 K; equal temperatures share a neutral style; missing values are *unresolved*; an outdated review is dimmed and labelled. Edge labels use two short lines with the full text, kelvin value and *hotter/colder* in a tooltip; a long material label is truncated with a tooltip. | `edgeTemperatureStyles`, `renderViewport` |

Why physics is not enough: restoring k = 50 at r3 produced a saved model **byte-identical** to r1 (same content hash `af1d4313…` in the evidence run). Only the revision bound into r1's first run record keeps r3 unsolved.

### What changed for the model (3A.1)

- Requests: unchanged for walls and imports. The engineering header still names only the study key and saved revision; the scope ID, lease, handles, paths and title are never sent. A fresh conversation starts with no earlier history.
- Instructions and tool: unchanged (`workbench-engineering-system/3a`, `propose_plate/1`).
- Enforcement (new, server side, not model guidance): scope validity before every provider call; remote consent bound to study, revision, model and destination; stale proposals refused at adoption. A continuation after a scope expires is not sent.
- Records: proposals carry `scope_id`; the export `authority.engineering_scope` shows the consent decision, destination, revision and `valid_now`; the decision `refused_stale` is valid in exports.

### Verification commands (3A.1 behavior)

- `solve` claims the writer first (a loser changes nothing), returns `already_solved` for a revision with a complete bound run whose results are verified, `evidence_invalid` (exit code 1, no job, no repair) when that run's stored results fail verification, `in_progress` for a queued or running one, and refuses any revision that is not the current saved baseline. No authorization means no job.
- `read` reports `binding` (current, historical, unbound, conflict, variant), `lifecycle`, `evidence`, `verified`, `revision_bound` and the per-revision list, plus whether the current saved revision is solved (verified results only; see the corrective pass below).

### Owner exercise

The package's *Which plate did I solve?* walkthrough: save r1 from the reviewed fixture proposal, solve r1, save r2 with k = 25 and solve it, then restore k = 50 as r3. Expect **three saved revisions, two jobs**; r1 and r2 historical; r3 *Analyst-confirmed, unsolved*.

## 3A.1 corrective pass (independent review, C4, C1/C3, C5)

An independent review of `3bcf131` found three gaps. Each was reproduced on `3bcf131` before the fix with disposable data (Python scripts, an HTTP fixture server and a real headless-browser race driver).

| Finding (reproduced on `3bcf131`) | Behavior now | Where |
|---|---|---|
| **C4.** Unreadable, empty, substituted (another run's) or unconverged results still made the current revision **Solved**: the editor said `solved`, `read` said solved, and repeat `solve` returned `already_solved`. The classifier only checked that the file existed. | Evidence is a third axis, separate from binding and lifecycle. `run_identity.check_evidence` reads only the HDF5 header, dataset shapes and the last convergence flag. It requires a readable file, matching and nonempty job and file run IDs, a complete status, a converged last step, a nonempty mesh with an aligned temperature field, a reaction for every fixed-temperature condition, and the run folder's `case.tfea` matching the recorded case hash and physical basis. It never loads a field array, and results are cached by file stat. Only **verified** evidence can solve a revision; binding is kept when evidence fails. The editor shows *Result evidence failed · not solved*. `read` combines the shared check with every readback check. Repeat `solve` returns `evidence_invalid` with the reason, starts no job and repairs nothing. Without a study record, a view says *recorded complete, verification pending*. History shows binding, lifecycle and evidence for every run, and lists unbound, conflicting and variant runs in their own row. The CLI prints *matches* or *DIFFERS* instead of an equality. | `run_identity.py`, `workbench_verify.py`, `_runs`/`_view`, `workbench._study_state`/`_derive_workflow`, `renderHistory`, `runStatusLabel` |
| **C1/C3.** A late adoption reply replaced a later 120 mm edit. A held Discard for study A replaced study B. Retrying a lost Apply inside the debounce saved 100 mm and showed it over the typed 120 mm. An old assistant reply or error appeared in a fresh conversation. A preview delayed *before* it reached the server became the active review after Discard or adoption. A stale Discard ID cleared a newer review. | One per-lease sequence orders preview, adoption, Discard and Apply on the server (`_fresh`/`_advance`, `stale_draft`). A request created before a newer one already arrived writes nothing. A Discard naming a review that is no longer current is refused (`stale_discard`) and the newer review is kept. Browser writes over HTTP must carry `draft_seq`, and Apply must carry the displayed `definition` (`draft_seq_required`, `definition_required`). In-process serial callers may omit them, which is the documented compatibility path. In the browser, every view-changing reply takes a ticket from one tracker, so older replies are ignored. While an adoption or Discard is pending, the define pane is disabled and shows *editing is paused until the server answers*. A lost Apply response makes the outcome **unknown**. Editing and Apply stay locked until **Check save status** re-sends the identical operation (same ID, review, definition and sequence). The ledger then returns the recorded save, or makes this one reviewed save once. Edits typed while the save was still in flight are kept as an unreviewed draft on the new revision. A chat reply is bound to its own conversation object. | `WritableStudyService.preview`/`adopt`/`discard`/`apply`; `study_model.createDraftTracker`, `createApplyTracker`; `study.js` `beginOp`, `settleApply`, `saveStatus`, `send` |
| **C5.** After authorizing with profile A, switching to profile B with the *same model ID* kept the grant: both an already active grant and a stale disclosure submitted after the switch worked. Going A → another model → A revived it. With a proposal recorded at r0, changing the model without clearing the conversation blocked sending, but adoption still succeeded. | Consent is bound to the server's active profile identity: profile ID, profile revision and activation number, plus model, destination, study key and saved revision. The disclosure lists these as `consent_fields`. The server recomputes them at authorization and before every provider call, so any new activation expires the grant, even with the same model or a return to A. Adoption calls `proposal_authority`, the same live check as dispatch (conversation, scope, consent). A failed check is refused as `proposal_stale` and recorded as `refused_stale`, with no candidate and no provider attempt. Revoking a study-assistant conversation keeps its record readable but marks the consent revoked (`engineering_consent_revoked`). Profile transitions in the export state the consent outcome. The offline fixture still needs no consent. | `workbench_live.py` `CONSENT_FIELDS`, `_engineering_problem_locked`, `proposal_authority`, `apply_profile`, `revoke`; `adopt`; consent dialog |

**Presentation.** In the expired-chat banner only, the explanation now has the full row and its two actions wrap underneath.

### What changed for the model (corrective pass)

- Requests, instructions and the tool catalog are unchanged (`workbench-engineering-system/3a`, `propose_plate/1`, proposal-only). Wall and import behavior is unchanged.
- Enforcement is server-side and is not model guidance. Consent is bound to the profile activation, adoption rechecks live authorization, and a solution needs verified evidence.
- Records:
  - `engineering_scope` in exports now carries `profile_id`, `profile_revision` and `activation`.
  - Settings transitions carry an `engineering_consent` outcome.
  - A refused adoption is recorded as `refused_stale`, with the original arguments preserved.

### Trace of one corrupted result (reading order)

1. The owner runs `python -m thermalfea.study.workbench_verify read --root FOLDER --key KEY`.
2. `workbench_verify.read` calls `read_run`, which opens the HDF5 file and catches the error if it cannot be read.
3. `run_identity.classify_run` then calls `check_evidence` → `_header_checks`. A cached result is reused when the file stat is unchanged.
4. In `read`, the run counts as verified only if the evidence is `verified` and every readback check passes.
5. `saved_revision_solved` is then false, and `_fmt` prints *NOT solved … failed verification* along with the problem.
6. The editor's `_runs` → `_view` (`model_state: evidence_invalid`) → `renderHistory` → `runStatusLabel` show the same verdict.

### Owner exercise (corrective pass)

1. Complete the walkthrough up to r2 solved.
2. Close the study. In a **copy** of the `.tfstudy` folder, replace `runs/<r2 run>/case.tfea.h5` with the r1 run's file.
3. Run `read --study COPY`.
4. Run `solve --study COPY --revision 2 --authorize`.
5. Reopen the copy's parent folder in the editor with `--studies-root`.

**Expected:**
- `read` reports *saved revision r2 (NOT solved …)* and *file run id … DIFFERS from job results run id …*. The r2 run stays *current / complete / results FAILED verification*, and r1 stays *historical / complete / verified results*.
- `solve` returns `evidence_invalid` with exit code 1, and the copy still has two jobs.
- The editor header reads *Result evidence failed · not solved*.

The original study is unchanged.

### Second review (two focused checks)

Both findings were reproduced on `1f40caa` first.

| Finding | Behavior now | Where |
|---|---|---|
| **C4.** One altered byte inside the compressed `steps/fields/T` chunk left the header valid (run ID, status, convergence, shape, case). The native field read failed, yet the shared check said *verified*, the editor *Solved* and repeat `solve` `already_solved`. Only the `read` summary said not solved. | The header checks are preliminary. Before *verified*, `_read_required` decodes, through the normal results reader, the mesh, the final temperature row (finite and aligned) and the final heat flow of every named fixed-temperature condition. It does this once per result and case file identity; the outcome is cached, so a refresh does not read the field again. A decode failure gives *invalid* with the reason *the stored mesh, temperature field or reactions could not be decoded*. Binding and recorded completion are kept, repeat `solve` returns `evidence_invalid` with no job, and another intact current run stays eligible. After the original bytes are restored, the run is verified again. | `run_identity.check_evidence`, `_read_required` |
| **C3.** After a lost Apply response, dismissing the notice removed **Check save status**. The form stayed locked and Apply stayed blocked, and the only recovery path was gone. | The recovery action belongs to the pending operation. While the outcome is unknown, **Check save status** stays in the editing notice of the define pane and in the review panel, independent of banners. It re-sends the identical operation. | `study.js` `saveStatusButton`, `renderDefine`, `renderReview` |

### Known limits (corrective pass)

- The evidence check proves that a result is the right file, is complete and converged, and that its mesh, final temperature and named reactions can be read. It does not re-derive field values, and it reads only the final step of a transient run. `read` reports values; their engineering meaning is the owner's judgment.
- A revision whose recorded run failed verification cannot be re-solved from the CLI. `solve` deliberately refuses (no silent repair). Save a new revision to solve again. A sanctioned re-run is a 3B decision.
- The interlock pauses editing while an adoption or Discard is pending. Switching studies stays possible, and the late reply is ignored.
- A Discard of an outdated review is refused when the server already holds a newer one; press Discard again on the current review.
