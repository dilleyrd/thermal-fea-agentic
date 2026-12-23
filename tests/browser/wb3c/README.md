# Browser drivers for the 3C ledger

These scripts prove the rows of `docs/3c/coverage.csv` in a real headless Chrome with real mouse
and keyboard input. They start the real launcher with a temporary profile and studies folder. They
never contact a provider and never touch the owner's studies.

## Run

```
node tests/browser/wb3c/<driver>.mjs <repo> <output folder> <width> <height> <http port> <devtools port>
```

Use a new output folder for each run: `lib.mjs` empties it first. Run each driver at 1366x768 and
1920x1080. Different ports allow two or three drivers at the same time.

## Drivers

| File | Rows |
|---|---|
| `drive.mjs` | owner journey by direct controls |
| `ledger_geometry.mjs` | C02 to C06, C09 to C13 |
| `ledger_physics.mjs` | C01, C07, C14 to C18, C24 to C29 |
| `ledger_mesh_run.mjs` | C19 to C23, C30 to C32 |
| `ledger_results.mjs` | C33 to C41, N02 to N08 |
| `ledger_files.mjs` | C08, C12, catalog examples, portable copies, N01 |
| `ledger_assistant.mjs` | UX-02, N09, N10, authority and faults |

## Rules for a driver

- Every check starts with its ledger ID: `check("C09.7 polygon with a removed vertex", ok, info)`.
- Do what the "Minimum browser exercise" column says, through visible controls. A setup step may use
  the page's own `fetch` for speed, but never the step that the row is about.
- A check compares a value with a known answer, or a visible state with the expected text. "The
  control exists" is not a check.
- Numbers come from an independent formula written in the driver.
- A failed check stays in the output. Do not weaken a check to make it pass. If the product is
  wrong, fix it when the file is yours, otherwise report it with the exact request and reply.
- Keep a driver under about two minutes at one size. Split it when it grows.
- Save a screenshot at each state an engineer would judge, named with the ledger ID.
- Nothing may leave the computer, and the page may not log errors. `finish()` checks both.

## Parallel work: who edits what

| Domain | Driver | Web files it may change |
|---|---|---|
| geometry | `ledger_geometry.mjs` | `wb_canvas.js`, `wb_page.js`, `wb_layout.js`, `wb_tree.js`, `wb.css` |
| physics | `ledger_physics.mjs` | `wb_props.js`, `wb_props.css`, `wb_tools.js`, `wb_tools.css` |
| mesh and runs | `ledger_mesh_run.mjs` | `wb_review.js`, `study_views.js`, `study_model.js` |
| results | `ledger_results.mjs` | `wb_eval.js`, `wb_eval.css`, `wb_chart.js` |
| files | `ledger_files.mjs` | `wb_files.js` |

- `study.js`, `study.html`, `study.css` and `lib.mjs` are shared. Make small exact edits only, and
  read the lines again just before each edit. Never rewrite or reformat them.
- `src/` belongs to the primary agent. Report a server defect with the route, body and reply.
- Never commit, stash, reset or check out files. Other agents work in the same folder.
- Write per-domain helpers in your own driver, or in a new file `help_<domain>.mjs`.
- Ports: geometry 8820/9420 and 8821/9421, physics 8830/9430 and 8831/9431, mesh and runs 8840/9440
  and 8841/9441, results 8850/9450 and 8851/9451, files 8860/9460 and 8861/9461.
