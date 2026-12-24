# Browser drivers for 3E

They use the helpers of [wb3c](../wb3c/README.md). No network and no key.

```
node tests/browser/wb3e/connection.mjs <repo> <output folder> <width> <height> <http port> <devtools port>
```

| File | What it does |
|---|---|
| `connection.mjs` | Assistant connection: profile, first send, decline, cost, end of a permission, tool limit, lost reply, budget refusal, return to offline, restart |
| `serve_live_mock.py` | The real server and budget over a scripted provider, which can also ask for too many tools. The page names it "Simulated test provider" |

The control study of 3E is [walkthrough.mjs](../wb3c/walkthrough.mjs): Rev1 to Rev4 with real jobs and the
offline scripted assistant.

## A live evaluation

The 3E evaluation ran on December 24, 2026; see the [acceptance map](../../../docs/3e/acceptance.md). A new
one needs the owner's authorization for purpose, model and amount. Prices and route were read on that
day: check them again.

1. Save the reply of `https://openrouter.ai/api/v1/models/openai/gpt-6-luna/endpoints` to a file. It
   needs no key.
2. Create the budget once, outside Git. The same folder serves every later start. An existing budget
   is never replaced.

   ```powershell
   .\.venv\Scripts\python.exe -m thermalfea.study.workbench_spend create <budget folder> `
     --endpoints <file> --model openai/gpt-6-luna --route openai --limit-usd 10.00
   ```

3. Baseline: a separate checkout of `44a654a` (3D plus the budget, nothing else), its own studies
   folder and `APPDATA`. Apply the profile in the viewer's Agent Inspector.

   ```powershell
   .\.venv\Scripts\python.exe -m thermalfea.study.workbench --serve --studies `
     --live --live-budget <budget folder> --studies-root <new folder>
   ```

4. After the changes: `.\scripts\workbench.ps1 -Live -LiveBudget <budget folder> -StudiesRoot <new folder>`
   from this checkout, with the same inputs and settings.

`python -m thermalfea.study.workbench_spend show <budget folder>` prints the amounts.
