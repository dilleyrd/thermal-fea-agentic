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
