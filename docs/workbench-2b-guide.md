# ThermalFEA Workbench 2B — Owner Guide ("Ask the wall")

Increment 2B adds an optional, strictly **read-only** `Live · OpenRouter` conversation mode for the two built-in sample walls (**Reference wall** and **Asymmetric wall**). **Guided demo** remains the default and works completely offline without credentials. Imported `.tfea` and `.tfstudy` files remain strictly read-only inspection views.

---

## 1. PowerShell launch instructions

Run from the repository root using the project virtual environment (`.venv\Scripts\python.exe`).

### A. Default offline Guided demo (no AI, no network)

```powershell
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve
```

### B. Offline live-path test fixture (no API key, no network)

Exercises the real browser UI, localhost HTTP security checks, OpenRouter wire JSON adapter, Python turn loop, both read-only tools (`inspect_wall`, `compare_joint`), and Evidence/Activity views using an isolated local stand-in transport:

```powershell
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve --live-fixture
```

The header badge, mode tab, and consent card clearly label this mode **`Offline test fixture · simulated OpenRouter`**.

### C. Live OpenRouter mode (only when you explicitly authorize a live session)

Set the required environment variables (and optional output-token / reasoning controls) in the current PowerShell session before starting the server:

```powershell
$env:OPENROUTER_API_KEY = "sk-or-v1-..."
$env:THERMALFEA_OPENROUTER_MODEL = "anthropic/claude-opus-5.5"   # or your chosen tool-capable model ID
$env:THERMALFEA_OPENROUTER_MAX_USD = "1.00"                      # positive USD ceiling for this server
# Optional inference & per-question loop tuning:
# $env:THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS = "4096"             # integer in [256, 32768] (default 4096)
# $env:THERMALFEA_OPENROUTER_REASONING_EFFORT = "medium"            # none | minimal | low | medium | high | xhigh
# $env:THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK = "6"       # integer in [1, 12] (default 3)
# $env:THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK = "8"           # integer in [1, 16] (default 4)
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --sample wall --serve
```

Live mode stays disabled and makes **zero** outbound requests (not even a key check) until you switch to **`Live · OpenRouter`** and click **`Authorize live session`**.

---

## 2. Settings and safe credential handling

| Environment variable | Required? | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | Yes | Dedicated OpenRouter inference key read in Python only; never sent to the browser, logs, errors, or Git. |
| `THERMALFEA_OPENROUTER_MODEL` | Yes | Single owner-selected OpenRouter model ID for the session (restart the server to change it). |
| `THERMALFEA_OPENROUTER_MAX_USD` | Yes | Positive USD ceiling enforced by the local server and compared against the key's cap. |
| `THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS` | Optional | Positive integer in **`256..32768`** (default **`4096`**). Reasoning models bill internal reasoning tokens out of `max_tokens`, so higher limits prevent mid-explanation truncation (`finish_reason="length"`). |
| `THERMALFEA_OPENROUTER_REASONING_EFFORT` | Optional | Unified OpenRouter `reasoning.effort` level (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`). When unset, ThermalFEA omits `reasoning` from requests so the model uses its provider default. |
| `THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK` | Optional | Positive integer in **`1..12`** (default **`3`**). Maximum model invocations per engineer question. Use **`6`** (with **`8`** tool attempts) when experimenting with multi-step recovery or comparisons. |
| `THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK` | Optional | Positive integer in **`1..16`** (default **`4`**). Maximum read-only tool attempts per engineer question (failed attempts count; skipped over-limit calls are recorded as `skipped` without executing). |

**Presentation, observability, and execution transparency (2B.2):**

- **Readable Markdown:** Live assistant replies render a safe, allowlisted Markdown subset (headings, paragraphs, bold/italic, inline code, ordered/unordered lists, and horizontally scrollable engineering pipe tables). Raw HTML, scripts, event attributes, active links (`<a>`), remote images (`<img>`), and UI action hooks are never emitted.
- **Calculation basis labels:** ThermalFEA evidence cards and the Evidence panel always display the **literal executed case** (for example, `ThermalFEA · Joint trial only · h = 500 W/(m²·K) · Both slabs 10 mm`) and label the interface temperature jump explicitly as **Joint temperature drop**. When the assistant supplies a display-only `basis_note` explaining why it ran an equivalent joint trial (such as matching `R_total = 0.40 K/W` for a doubled slab), that note is visually attributed to the assistant and never replaces ThermalFEA's literal geometry or `50.00 K` joint drop.
- **Grouped per-question Activity:** Clicking **Activity ↗** (or **Activity ↗** on a single exchange's compact summary strip) groups work by **question → model call → tool attempts**. Each tool attempt expands to show sanitized submitted arguments, omitted defaults, unsupported keys, SI result lines (or exact validator error), optional bounded JSON preview (≤ 2 KiB), and a direct **Show calculation ↗** link. Rejected calls stay visible after later success and are linked to the first later valid call to the same tool within the same question (or marked **Unresolved** when none follows).
- **Per-question metrics & timing:** Each exchange strip and Activity group reports model calls and tool attempts against configured limits, full-precision summed tokens and USD cost (`≈` when summed across calls; `Unknown` / partial coverage when metadata is absent—never coerced to `0`), **provider time** (sum of provider call durations), **tool time**, and **question elapsed time**, separately from **Current conversation** and **Cumulative server total** spending. Non-reasoning completion tokens are labeled **Non-reasoning** (never "visible text") because they may include tool-call arguments.
- **Input context breakdown:** Every provider invocation includes a collapsed **Input context** disclosure allocating reported input tokens across 9 categories (`System instructions`, `Tool definitions`, `Engineering context`, `Attached object`, `Conversation history`, `Current question`, `Current assistant and tool calls`, `Current tool results`, and `Other / overhead`) using **largest-remainder** integer allocation proportional to serialized UTF-8 byte size (or bytes + shares when input tokens are unavailable). Safe bounded previews are shown for user/model/tool components, while hidden system instructions, credentials, and private reasoning/signatures are never exposed (opaque continuation fields are counted only in aggregate under `Other / overhead`). A cumulative question breakdown notes explicitly that repeated context counts on each call and is **not** context-window occupancy or unique tokens.
- **Truncation diagnostics:** If a response ends with `finish_reason="length"`, ThermalFEA preserves any completed engineering calculations, does not auto-retry, and displays the configured limit and reported token/reasoning usage so you can adjust `THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS` or `THERMALFEA_OPENROUTER_REASONING_EFFORT`.

**Safe key practices:**

- Use a **dedicated OpenRouter account or workspace with no configured BYOK provider credentials**, and create a **dedicated, standard, non-resetting, dollar-capped** OpenRouter key specifically for this workbench (no provisioning key, no monthly/daily resetting cap).
- Set the key's OpenRouter USD limit at or below `THERMALFEA_OPENROUTER_MAX_USD`. On authorization, ThermalFEA queries `GET https://openrouter.ai/api/v1/key` and refuses unbounded, resetting, expired, exhausted, provisioning, or over-cap keys, as well as keys that report `include_byok_in_limit: true` or positive `byok_usage*`.
- **Important BYOK limit of key metadata:** `GET /api/v1/key` does **not** conclusively prove that no BYOK provider credentials exist on your OpenRouter account or workspace. A brand-new key on a workspace with configured BYOK credentials still reports `byok_usage: 0`, and when `include_byok_in_limit` is `false` (the default), BYOK spend bypasses the key's OpenRouter credit cap. Ensuring no BYOK credentials are configured on the account/workspace is therefore an owner precondition rather than something ThermalFEA can verify via API.
- Never commit keys to the repository, paste them into browser inputs, or include them in screenshots.

---

## 3. Consent scope and actual limits

**What may leave the machine after you click Authorize:**

- Your typed messages and up to 6 recent complete exchanges in the active live conversation.
- Explicitly attached object engineering properties (only when you click **+ Attach** or **Ask about this** before **Send ↑**; ordinary viewport/explorer clicks stay local).
- Authoritative SI outputs returned by the two read-only tools (`inspect_wall` and `compare_joint`).

**What never leaves the machine:**

- Raw `.tfea` or `.tfstudy` files, full snapshot dumps, local filesystem paths, unrelated study metadata, or your API key.

**Residual billing and operational limits:**

- ThermalFEA tracks provider-reported `usage.cost` across turns, resets, and sample switches in the running server process, and checks remaining allowance before each provider call (default 3 provider calls and 4 tool attempts per question; configurable up to 12 and 16 via environment variables).
- Because OpenRouter reports cost *after* each completion and an in-flight request stopped via **■ Stop** or a timeout may still complete upstream, the server cannot guarantee an exact last-request dollar cutoff from prior usage alone. Your **non-resetting OpenRouter key cap** is the hard external backstop across restarts.
- If a response omits `usage.cost`, times out, or is stopped mid-call, ThermalFEA marks reported spend as **Unknown** (never `$0.00`) and blocks further live calls until you check your OpenRouter dashboard and click **Acknowledge & reconcile** in **Live settings & spending**.
- No model writes, proposals, approvals, or finite-element solves are exposed in live mode.

---

## 4. How to disable live mode

- **During a session:** Click **Revoke consent** inside **Live settings & spending**, click **↺ Start over**, or switch the assistant tab back to **Guided demo** (which revokes server consent and restores a clean offline demo).
- **At launch:** Remove `OPENROUTER_API_KEY` (`Remove-Item Env:OPENROUTER_API_KEY` in PowerShell) and omit `--live-fixture`. Guided demo and read-only file inspection continue working normally.

---

## 5. Five-minute wall exercise (offline fixture or live)

Start with `--sample wall --serve --live-fixture` (or your own live environment variables):

1. **Authorize & inspect baseline table:** On **Reference wall**, switch to **Live · Fixture** (or **Live · OpenRouter**), check the model, spending cap, and per-question limits (`3` model calls / `4` tool attempts by default) on the consent card, and click **Authorize**. Ask: `Explain the baseline heat transfer in a short table.` Confirm the Markdown table renders cleanly (`333.33 W`, `33.33 K` joint drop, `0.300 K/W`), the ThermalFEA card says **`Baseline only`**, and the Object Inspector for `Joint` stays unchanged at `1,000 W/(m²·K)`.
2. **Doubled `HotSlab` (agent-derived estimate):** Ask: `What happens if I double HotSlab thickness from 10 mm to 20 mm?` Confirm the assistant distinguishes the **agent-derived** thicker-slab result (`R_total = 0.400 K/W`, `Q = 250.00 W`, **Joint temperature drop = `25.00 K`**) from what ThermalFEA's tools can execute directly.
3. **Verify 250 W via equivalent joint trial & inspect recovery:** Ask: `Can you verify that 250 W result with ThermalFEA's tool, even though the tool only changes joint conductance?` Confirm:
   - The Markdown comparison table clearly distinguishes **Source wall** (`333.33 W`, `33.33 K`), **Double HotSlab (agent-derived)** (`250.00 W`, `25.00 K`), and **Equivalent `h = 500` tool trial** (`250.00 W`, `50.00 K`).
   - ThermalFEA's Evidence card and bottom Evidence panel explicitly report **`ThermalFEA · Joint trial only · h = 500 W/(m²·K) · Both slabs 10 mm`**, `Q = 250.00 W`, **`Joint temperature drop = 50.00 K`**, and attribute the assistant's applicability note separately.
   - The compact summary strip shows **`3/3 model calls · 4/4 tool attempts · 1 rejected · … provider time · ≈ $0.0058`** (with no spurious limit warning).
4. **Inspect grouped Activity & recovery details:** Click **Activity ↗** on that exchange. Confirm questions are grouped chronologically with Q3 expanded, **Current conversation** is distinct from **Cumulative server total**, attempt `#2` (`compare_joint` with `joint_id="r6"`) remains visible as **`rejected`** with **`Followed by valid call #3`**, and expanding **Arguments & result** reveals submitted/omitted arguments, SI result lines, and a direct **Show calculation ↗** link.
5. **Inspect Input context growth:** Inside Q3 in **Activity ↗**, expand **Input context** on **Model call #1**, **Model call #2**, and **Model call #3**. Confirm reported input tokens grow (`1,488 → 2,305 → 3,352`), the 9 categories sum exactly to reported input tokens, `Current tool results` grows after tools return, and `System instructions` and `Other / overhead` show **Omitted** with zero hidden prompt or reasoning text exposed.
6. **Temperature units & Asymmetric wall assumption:** Switch the header unit to **°C** and click **Show calculation ↗** on an earlier exchange (confirm historical evidence converts absolute temperatures while keeping `Q` and `Joint temperature drop` in K unchanged). Switch the sample selector to **Asymmetric wall**, reauthorize, and ask: `How much heat crosses this wall, and what assumption matters?` Confirm `53.33 W`, `22.22 K` joint drop, and the unassigned top edge (`implicit q = 0`) clearly distinguished from explicit bottom insulation.

---

## 6. Recommended code reading order (Send → provider → tool → evidence → Activity)

1. [`web/workbench/app.js`](../web/workbench/app.js): `handleLiveAuthorize()`, `handleLiveSend()` (captures `attachedId` at Send time and sends `POST /api/live/ask` with `X-ThermalFEA-Token`), `handleLiveStop()`, and `handleRightClick()` (`open-question-activity` and `data-calc-id` historical modal lookup).
2. [`src/thermalfea/study/workbench.py`](../src/thermalfea/study/workbench.py): `create_workbench_server()` — same-origin/Host/token/JSON/16 KB guards on `/api/live/*` and `SnapshotCache` handle binding on `/api/snapshot`.
3. [`src/thermalfea/study/workbench_live.py`](../src/thermalfea/study/workbench_live.py): `LiveWorkbenchController.authorize()`, `ask()`, `stop()`, and `make_offline_fixture_transport()` — server-held single conversation, spending/unknown-charge checks before every call, configurable provider/tool limits, and cancellation.
4. [`src/thermalfea/study/openrouter_adapter.py`](../src/thermalfea/study/openrouter_adapter.py): `load_openrouter_config()`, `check_key_limits()` (`GET /api/v1/key`), and `chat_completion()` (`POST /api/v1/chat/completions`) behind the injectable `HttpTransport`.
5. [`src/thermalfea/study/workbench_analytical.py`](../src/thermalfea/study/workbench_analytical.py): `extract_wall_model()`, `compute_1d_conduction()`, `build_evidence_record()` (`executedCase`, `assistantBasisNote`), and `run_read_only_tool()` (`inspect_wall`, `compare_joint` strict allowlist and SI calculations).
6. [`src/thermalfea/study/workbench_trace.py`](../src/thermalfea/study/workbench_trace.py): `allocate_largest_remainders()`, `estimate_input_context()`, `build_sanitized_tool_attempt()`, `link_rejections_and_recoveries()`, and `summarize_question_trace()` — zero-network B3/B4/B6/B7 diagnostics and redaction.
7. [`web/workbench/markdown.js`](../web/workbench/markdown.js): `renderSafeMarkdown()` — strictly allowlisted, HTML-escaped Markdown renderer for headings, lists, code, and engineering tables.
8. [`web/workbench/panels.js`](../web/workbench/panels.js): `renderLiveStudyPane()`, `buildLiveCalcCardHtml()`, `renderReadout()`, `buildMethodModalContent()`, and `buildActivityModalContent()` — application-owned evidence rendering, per-question summaries, grouped Activity, and Input context disclosures.
