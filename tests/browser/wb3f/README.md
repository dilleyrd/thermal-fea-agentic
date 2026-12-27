# Browser drivers for 3F

They use the helpers of [wb3c](../wb3c/README.md). No network and no key. The person at the page is
recorded as "Test operator".

```
node tests/browser/wb3f/investigation.mjs <repo> <output folder> <width> <height> <http port> <devtools port>
```

| File | What it does |
|---|---|
| `investigation.mjs` | One drilled joint from a blank study to a traced heat rate: plan, permission, refused and corrected request, three real jobs, restart, comparison, history |
| `control.mjs` | Imports a stored study with Rev1 to Rev4 and reads it back without a job. `CONTROL_ZIP` names the portable archive. For a study with other last digits set `CONTROL_TOLERANCE_W` |
| `correction_studies.py` | Makes the four solved studies for `correction.mjs` with real jobs: `python correction_studies.py <folder>` |
| `correction.mjs` | Findings C1 to C3 on the page: a one-sided reading, results that become invalid while shared, other boundary segments, a reused name. `STUDIES` names the folder. `ONLY=c1,c2` runs some parts |
| `saved_studies.py` | Makes a study folder with kept comparisons, `plan.json` included. With `PYTHONPATH` on a checkout of `7d78412` the entries are those of that program |
| `saved.mjs` | Opens that folder, checks its comparisons again and compares page, plan and requests. `SAVED` names the folder |

To run a driver on another checkout set `PYTHONPATH=<repo>/src`. Without it the environment may load
the code of the checkout it was installed from.

The control study of 3E is in its evidence archive (repeat 3). Without it, let
[walkthrough.mjs](../wb3c/walkthrough.mjs) make an equivalent one with real jobs.

## Live evaluation

It costs money. It needs the owner's authorization for this purpose, model and amount. The
authorization of 3E ended with 3E, and its budget is not used again.

1. Save the reply of `https://openrouter.ai/api/v1/models/openai/gpt-6-luna/endpoints` to a file. It needs no
   key. Check that the route, the tool support and the prices are what the owner expects.
2. Create a new budget, once, outside Git:

   ```powershell
   .\.venv\Scripts\python.exe -m thermalfea.study.workbench_spend create <budget folder> `
     --endpoints <file> --model openai/gpt-6-luna --route openai --limit-usd <authorized amount>
   ```

3. Set `OPENROUTER_API_KEY` in the same window and start with a new studies folder:

   ```powershell
   .\scripts\workbench.ps1 -Live -LiveBudget <budget folder> -StudiesRoot <new folder>
   ```

4. Make Rev1 (two plates and the joint) and Rev2 (the hole) with the direct controls and run both. Write
   the engineering question into the study objective.
5. Allow the plan, model, mesh, run preparation and both results. Then ask:

   > Investigate how the hole affects heat transfer through the assembly. Is the existing mesh sufficient for evaluating total heat transfer? Recommend a refinement strategy, explain why, and help me check it. Ask before saving changes or starting a solve.

6. Do not give it the control study, expected values, mesh sizes or the points you will judge. Keep the
   first attempt, also when it fails.
7. Review, save and run yourself. Share the new revision and ask what the result shows and what to do next.
8. Record: did it choose the strategy, ask for the evidence it needed, change its view after the new
   result, and limit its conclusion? Record your help, the time, the calls and the cost.

`python -m thermalfea.study.workbench_spend show <budget folder>` prints the amounts. A reservation without
a stated cost stays counted, also after a restart. Never make a second budget to go on.
