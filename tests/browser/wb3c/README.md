# Browser drivers for the 3C ledger

These scripts prove the rows of `docs/3c/coverage.csv` in a real headless Chrome with real mouse
and keyboard input. They start the real launcher with a temporary profile and studies folder. They
never contact a provider and never touch the owner's studies.

## Run

```
node tests/browser/wb3c/<driver>.mjs <repo> <output folder> <width> <height> <http port> <devtools port>
```

Use a new output folder and a new log name for each run, also for a rerun after a failure:
`lib.mjs` empties the folder first, and an overwritten log is lost evidence. Run each driver at 1366x768 and
1920x1080. Different ports allow two or three drivers at the same time.

## Drivers

| File | Rows |
|---|---|
| `walkthrough.mjs` | owner walkthrough W1 to W5, UX-02, UX-04 |
| `drive.mjs` | short owner journey by direct controls |
| `ledger_plate.mjs` | plate template: two jobs, comparison, access to runs (3B regression) |
| `ledger_assistant.mjs` | UX-01, UX-02, N09, N10, authority and faults |
| `ledger_geometry.mjs`, `_2`, `_3`, `_4` | C02 to C06, C09 to C13, UX-03 |
| `ledger_physics.mjs`, `ledger_library.mjs`, `ledger_solve.mjs` | C01, C07, C14 to C18, C24 to C27, with solved numbers |
| `ledger_flow.mjs` | C25, C28, C29 |
| `ledger_mesh.mjs`, `ledger_run.mjs` | C19 to C23, C30 to C32, UX-04 |
| `ledger_results.mjs`, `ledger_plots.mjs`, `ledger_exports.mjs` | C33 to C41, N02 to N08 |
| `ledger_exports_noffmpeg.mjs` | C40, C41 on a computer without FFmpeg |
| `ledger_files.mjs`, `ledger_examples.mjs` | C08, C12, catalog examples, portable copies, N01 |
| `ledger_correction.mjs` | correction pass: damaged histories (R1), owner limits (R2), load groups (R3, C26). `LEDGER_ONLY=histories`, `limits` or `groups` runs one part |
| `ledger_clauses.mjs` | clauses that no earlier check exercised: C18.1, C24.2, C27.1, C29, C30.5, C31.1, C33, C36.6, C37.1 |
| `runner_zip.mjs` | Investigation Runner regression, with its ZIP |

`readback.py` recomputes heat rates from the saved arrays of a study or portable copy, without the
solver. `help_*.mjs` and `lib.mjs` are shared helpers. `coverage.py` reads the logs of all drivers and writes
the tests, evidence and verdicts of `docs/3c/coverage.csv`. A row passes only when checks that name
its ID pass at both sizes, none fails, and its "Clause review" is filled in.

`coverage.py` matches ID labels only. It cannot see that a clause has no check. After changing a
driver or a requirement, read the requirement against the check names and update "Clause review":
`GAP ...` keeps a row OPEN, `DIFFERS ...` states a deliberate difference from the original.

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
