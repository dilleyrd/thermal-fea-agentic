# Browser drivers for the 3D design increment

They use the helpers and rules of [wb3c](../wb3c/README.md): a real headless Chrome, real mouse and
keyboard input, the real launcher, a temporary profile and studies folder, no provider.

```
node tests/browser/wb3d/<driver>.mjs <repo> <output folder> <width> <height> <http port> <devtools port>
```

| File | What it does |
|---|---|
| `visual.mjs` | Builds the same models in any checkout and photographs them at the same stage, zoom, theme and revision. Writes `gallery.json`, `numbers.json` and `trace.json`. Run it on the old and the new checkout, then compare |
| `accept.mjs` | Checks A1 to A5 of [docs/3d/acceptance.md](../../../docs/3d/acceptance.md) and saves screenshots |
| `rules.mjs` | Imports models whose rules cannot be entered in the Workbench, reads each rule in Properties and Review, and compares the highlighted entities with coordinates written by hand. Writes `selections.json`. Run it on the old and the new checkout |
| `rule_models.py` | The model files of `rules.mjs`, and the expected members |
| `models.mjs` | The models of both: plate, drilled contact, crowded thin model |

`LEDGER_ONLY=layout,groups` runs some sections of `accept.mjs`. Every section uses its own study.

`numbers.json` must be equal in the old and the new checkout: the redesign changes no result. A
passing check does not show that a picture is legible. Open the screenshots.
