# Workbench Investigations (2C.0.3 runner, 2C.0.4 design)

The **Investigations** button in the Workbench header runs a list of questions, one at a time, against one or more AI agents. You then review the replies in the panel and download a ZIP of the records, for your own review or for review with an assistant such as ChatGPT.

It automates sending and collection only. It does not grade, score, rank or compare answers, and it never adds its own questions. Each status describes what happened (answered, clarification requested, failed, stopped), never how good a reply was.

The panel follows four steps: **Configure → Review → Run → Results**. Closing the panel never stops a running investigation.

## 1. Configure

- **Question set.** Two built-in sets are included:
  - **Historical comparison v1:** the seven literal questions from the earlier four-model comparison.
  - **Standard screening v1:** ten questions, including the read-only boundary question E09 and the geometry question E10.

  Use **Preview questions** to read the exact numbered text. Built-in sets never change; **Edit a copy** creates an editable local set. In the editor you can change text, reorder, add and remove questions, and attach references. Text is kept exactly as typed, including indentation and trailing spaces. **Create from lines**, **Import JSON** and **Export JSON** (`thermalfea-prompt-suite/1`) are also available.
- **Engineering model.** Choose the **Reference wall** or the **Asymmetric wall**. Each set records the wall it was written for; choosing the other one is allowed and recorded in the plan. References are object IDs of one wall. If a reference does not exist on the chosen wall, the panel says so and the editor marks it **Unresolved reference · rebind**. Review refuses unresolved references.
- **AI agents.** Each card is a saved Agent Profile: a model ID plus named settings (reasoning effort, output tokens, history, per-question limits). **Current agent settings** uses a snapshot of the settings active in the Study assistant. Tick the agents to include; **Agent order and settings** sets the run order. Two cards may use the same model with different settings. Nothing is preselected, and the run never picks, switches or substitutes a model.
- **Conversation structure.** **Shared conversation** gives one conversation per agent per repeat, and each agent's own history setting still applies. If an agent's history is off, each question starts empty even in a shared conversation, and the panel says so. **Separate conversations** starts every question fresh. **Repeat investigation** (1–20) repeats the whole set in new conversations.
- **Summary.** Total questions = agents × repeats × questions. Conversations = agents × repeats (shared) or one per question (separate). **Execution limits** sums each agent's own per-question limits; these are upper bounds, not estimates.

## Managing the AI agent list

**＋ Add model** accepts an OpenRouter model ID (`provider/model`) or an `https://openrouter.ai/<provider>/<model>` page address, plus an optional display name.

- ThermalFEA reads the ID locally; it never opens the address you paste.
- **Check** shows exactly what will be saved: the model ID, the display name and the settings (new profiles start from ThermalFEA defaults).
- If an identical profile already exists, you can use it or create another. A clashing name gets a suggested alternative.
- A syntax check cannot confirm that a model is available; that is only known when it is first used.

**Search the OpenRouter catalog** loads the public model list only when you click **Load catalog**. That request carries no key, prompts, profiles or engineering data. In offline simulation the catalog is unavailable; paste an ID instead.

**Manage list** lets you edit and remove entries, and restore them:

- **Edit** creates the next revision of the profile and shows what changes; **Save as a copy** keeps the original.
- **Remove** only hides an entry from this list. The saved profile, your OpenRouter account and all past records are kept; **Add existing profile** brings it back.

## 2. Review

Review shows the server's actual plan:
- agent order with each agent's effective settings, repetitions and structure;
- counts and limits, with the exact questions and references under **Questions and references**;
- what is sent and to whom, under **What information is used?**;
- plan ID, fingerprints and source digest under **Technical details**.

**Start simulation** (offline) or **Start investigation** (live) authorizes this plan once. If anything changes after review (for example a profile is edited), Start is refused and you review again.

## 3. Run

You see the question number, the agent and model, the repeat, the current question and its real events.

- **Open Agent Inspector** shows the full read-only execution record of that question. Selecting an earlier event keeps it in place while new events arrive. If a newer question starts, the Inspector says so instead of switching.
- **Stop investigation** stops the current question and prevents the next one. A call already in flight may still finish and be billed upstream.
- If you refresh the page while the server keeps running, reopen Investigations and it reattaches to the run.
- While a run is active, manual questions in the Study assistant are paused with an explanation. Your conversation, draft, references and active profile are not changed.

## 4. Results

Results show counts for answered questions, clarifications, incomplete or failed questions and those not attempted, plus the stop or halt reason. Filter by agent and open any question to see:
- the question, references and reply (with equations typeset), and the **Original text (as received)**;
- ThermalFEA's own calculation evidence, shown separately from the model's interpretation;
- the **Agent Inspector · execution** record and the **Structured record**.

**Previous / Next** step through the questions in plan order. **Execution details** gives the investigation's own totals; unknown costs are never counted as zero. **Download ZIP** returns the validated package. A partial package lists its limitations in `manifest.json`. **New investigation** keeps your choices and needs a fresh review.

## What happens on problems

| Situation | Effect |
|---|---|
| Answer or clarification | Recorded; continues with the next question |
| Refusal or truncated answer | Recorded as **returned incomplete**; continues |
| Provider error, model mismatch, limit exhausted, empty reply, expired snapshot, checkpoint write failure | Investigation **halts** with a reason; the rest are **not attempted** |
| Stop | The current question is **interrupted** (or none if between questions); the rest are **not attempted** |

There are no automatic retries, fallback models or skipped questions.

## What is in the ZIP

The ZIP contains:
- `manifest.json`: the plan, its fingerprints, the simulated/live label, each slot's outcome, file checksums, intent-signal counts and the package status;
- `prompts.json`: the frozen questions;
- `runs/p001/r001/investigation.json` and `.md`: one matching export pair per conversation (separate conversations add a `q001` level);
- `execution-summary.md`: factual coverage, timing, usage and counts.

Each conversation's checkpoint is written as a complete new generation and then published with one atomic pointer, so a failed write never splits a pair. No API key, launch token, private reasoning or manual chat appears in the ZIP.

## Storage and deletion

Run folders are written to `%APPDATA%\ThermalFEA\investigation-runs\` (or `$XDG_CONFIG_HOME/thermalfea/investigation-runs/`), or to the folder given by `--runner-output-root`. The newest 20 run folders are kept. Each conversation's files are inside `.gen/NNNN` under a `.committed` pointer; the ZIP presents them under the public paths.

Saved question sets are in `workbench-suites.json`, and the agent list preference is in `workbench-agent-list.json`, both next to your profiles. Delete any of them to reset.

## Known limits

- **Server restart:** plans and progress live in the server process. Run folders remain on disk after a restart, but the panel cannot reattach to them.
- **References after a restart:** built-in walls are built once per server process, so reference IDs stay valid across page reloads. After a server restart, part references must be rebound. Contacts such as Joint keep their IDs.
- **Simulation:** the offline fixture answers for every agent. Model IDs are shown as "simulated by the offline fixture", and the replies are not live model evidence.
- **Scope:** only the two built-in walls are available, and investigations are strictly sequential.

## Offline exercise (about 5 minutes)

1. Launch the offline fixture:

   ```powershell
   .\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture
   ```

   Open **Investigations**. *Expect:* the **Offline simulation** notice and step 1 **Configure**.
2. **Preview questions** for Historical comparison v1. *Expect:* seven numbered questions.
3. Tick **Current agent settings**. Watch the summary while you switch between shared and separate conversations. *Expect:* 7 questions in 1 or 7 conversations.
4. Click **Review investigation →**. Expand **What information is used?**. *Expect:* "nothing is sent to OpenRouter", and the model marked "simulated by the offline fixture".
5. Click **Start simulation →**. *Expect:* questions 1–7 run in order with real events. Open the Agent Inspector, select an earlier event and see that it stays put.
6. In **Results**, open a question with a calculation. *Expect:* the reply, a separate ThermalFEA calculation card (for example 333.33 W) and Previous / Next.
7. Click **Download ZIP**. *Expect:* `manifest.json`, `prompts.json`, `execution-summary.md` and one investigation pair.

Use the committed offline tests for timing-sensitive stops and for several distinct live-looking profiles; the fixture has a single identity.
