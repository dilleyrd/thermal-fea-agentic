# Workbench Investigations — Automated Investigation Runner (2C.0.3)

The **Investigations** button in the Workbench header sends a reviewed list of prompts, one at a time, to one or more Agent Profiles. It then gives you a single ZIP of the records for your own review, or for review with an assistant such as ChatGPT.

It automates sending and collection only. It does not grade, score, rank or compare answers, and it never adds its own questions. Each status describes what happened (completed, failed, stopped), never how good a reply was.

## What happens, step by step

1. **Suite.** Pick a prompt suite. Two built-in suites are included:
   - **Historical comparison v1:** the seven literal prompts from the earlier four-model comparison.
   - **Standard screening v1:** ten prompts, including the read-only boundary question E09 and the geometry question E10.

   Built-ins are read-only. **Duplicate as editable copy** to change one. In a copy you can edit text (line breaks are kept), add, remove, reorder and duplicate prompts, attach references, and **Save** a new revision. **Import JSON** and **Export JSON** use the `thermalfea-prompt-suite/1` format. You can also create a suite by pasting one prompt per line. A suite contains only prompts and optional references; it never holds settings, scripts, file paths or expected answers.
2. **Wall.** Each suite names its designated wall (Reference or Asymmetric). Using the other wall is allowed, but you must tick a confirmation, and the change is recorded in the plan.
3. **Profiles.** Tick one or more saved profiles, and/or **Current active settings (snapshot)**. Use ↑ ↓ to set the order. Each row shows the exact model ID, reasoning effort, token limit, history policy and per-question guards. The run never picks, switches or substitutes a model.
4. **Mode.**
   - **Continuous:** one fresh conversation per profile and repetition. The prompts are sent in order, and each profile's own history policy applies (full, recent or current question only).
   - **Independent:** a fresh conversation for every prompt; nothing carries over.

   Repetitions (1–20) repeat the whole suite in new conversations. History never crosses profiles or repetitions.
5. **Review plan…** shows the exact experiment:
   - a **SIMULATED** or **LIVE** banner;
   - the suite revision and fingerprint, the wall and its physical digest, the ordered profile table, mode and counts;
   - provider-call and tool-call **ceilings** (upper bounds, not estimates), any warnings, and every prompt exactly as it will be sent.

   **Start run** authorizes this plan once. Changing anything afterwards, or editing the suite or a saved profile, makes the review stale; start is then refused, and you review again.
6. **Progress** shows each question's state, the current model, repetition and prompt, process-wide usage, and the latest execution events. **■ Stop run** is idempotent. It stops the current question and prevents the next one; a call already in flight may still finish and be billed upstream. If you refresh the page while the server keeps running, reopen Investigations and it reattaches to the run.
7. **Download ZIP** works after a run completes, stops or halts.

While a run is active, manual questions in the Study assistant are paused, with an explanation. Your own conversation, draft, references and active profile are not changed.

## What is sent (data flow)

For each question, ThermalFEA sends the following to the selected model through the configured gateway, exactly as for a manual question:
- the literal prompt;
- the built-in wall's model summary;
- any references listed for that prompt;
- whatever earlier exchanges the profile's history policy allows.

Nothing else is added: no suite labels, notes, expected answers or follow-ups. When the model asks for clarification, the next prompt is still the next suite prompt, unchanged. In **SIMULATED** mode (`--live-fixture`) the offline fixture answers locally and nothing leaves the computer. These records are not live model evidence.

## What happens on problems

| Situation | Effect |
|---|---|
| Answer or clarification | Recorded; continues with the next prompt |
| Refusal or truncated answer | Recorded as **returned incomplete** (with any evidence); continues |
| Provider error, model-identity mismatch, guard exhausted, empty reply, expired snapshot, export write failure | Run **halts** with a visible reason; remaining prompts are **not attempted** |
| Stop | Current question **interrupted** (or none if between questions); the rest **not attempted** |

There are no automatic retries, fallback models or skipped prompts. To try again, review and start a new plan.

## What is in the ZIP

- `manifest.json`: plan and fingerprints, the simulated/live label, source digest, profile snapshots, mode, consent scope, every planned slot with its outcome and IDs, file checksums, intent-signal counts and the package status. Any limitation (for example a missing checkpoint) is listed in `package.validation_errors`.
- `prompts.json`: the frozen prompts exactly as reviewed.
- `runs/p001/r001/investigation.json` and `.md`: the standard investigation export for each conversation. Independent mode adds a `q001` level. The JSON and Markdown come from one export and match.
- `execution-summary.md`: coverage, per-question outcomes, provider calls, tool attempts, tokens, known spend (unknown costs shown as unavailable, not zero), times and interruption notes.
  - It also gives **intent-signal counts** per profile and overall: how many normally completed replies carried a valid, absent, malformed or conflicting intent marker, and how intent was established. These are factual counts, not a quality measure.

No API key, launch token, private reasoning or manual chat appears in the ZIP.

## Storage and deletion

Run folders are written to `%APPDATA%\ThermalFEA\investigation-runs\` (Windows) or `$XDG_CONFIG_HOME/thermalfea/investigation-runs/`. Use `--runner-output-root PATH` at launch to choose another folder.

The newest 20 run folders are kept; older ones are deleted automatically when a new run starts. Suites are saved in `workbench-suites.json` next to your profiles. Delete either at any time to remove them.

## Known limits

- **Leading and trailing spaces:** each question's outer whitespace is trimmed when sent, as for manual questions. `prompts.json` keeps the exact text.
- **Server restart:** plans and run progress live in the server process. After a restart the run folders remain on disk, but the panel cannot reattach to or download an old run; open its folder directly.
- **References:** these are picked from the wall currently loaded in the page. Object IDs change when the wall is rebuilt (for example after a server restart). A stale reference then fails at review and shows **Unresolved ID · rebind**; remove it and pick the object again.
- **Stop timing:** a Stop pressed at the very instant a question is being dispatched may let that question finish; nothing further is sent.
- **Scope:** only the two built-in walls can be used, and runs are strictly sequential.

## Offline exercise (about 5 minutes)

1. Launch the offline fixture:

   ```powershell
   .\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture
   ```

   Then click **Investigations**.
   *Expect:* a yellow **SIMULATED** banner.
2. Choose **Historical comparison v1**, tick **Current active settings (snapshot)**, keep **Continuous** and 1 repetition, and click **Review plan…**.
   *Expect:* 7 questions in 1 conversation, and ceilings shown as upper bounds.
3. Click **Start run**, then watch progress.
   *Expect:* slots 1–7 complete in order, with the current prompt and its events shown.
4. Click **Download ZIP** and open it.
   *Expect:* `manifest.json`, `prompts.json`, `execution-summary.md` and `runs/p001/r001/investigation.json` + `.md`. The summary says **SIMULATED — not live model evidence**.
5. Question about the agent: in `runs/p001/r001/investigation.md`, which questions show new ThermalFEA evidence, and what basis does each intent carry?
6. Question about the physics: for H02, check the equivalent conductivity yourself with k_eq = L / (R_total · A) = 0.020 / (0.300 × 0.010) ≈ 6.67 W/(m·K). Does the simulated reply say anything about it? (The offline fixture is not a real model, so it may not.)
