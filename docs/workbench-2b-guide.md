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
# Optional inference tuning (defaults: 4096 max output tokens; provider default reasoning):
# $env:THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS = "4096"          # integer in [256, 32768]
# $env:THERMALFEA_OPENROUTER_REASONING_EFFORT = "medium"         # none | minimal | low | medium | high | xhigh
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

**Observability and truncation diagnostics:**

- The effective `Max output tokens` and `Reasoning effort` settings are shown in **Live settings & spending** and on the consent card.
- **Activity ↗** records per-provider-call model ID, input tokens, completion tokens vs. max output tokens (with utilization %), reasoning and non-reasoning completion tokens when reported by OpenRouter (`usage.completion_tokens_details.reasoning_tokens`), elapsed time, reported cost, and finish reason—without ever exposing or persisting actual reasoning content. Unavailable counts are shown as `Unavailable`, never `0`.
- If a response ends with `finish_reason="length"`, ThermalFEA preserves any completed engineering calculations, does not auto-retry, and displays the configured limit and reported token/reasoning usage so you can adjust `THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS` or `THERMALFEA_OPENROUTER_REASONING_EFFORT`.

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

- ThermalFEA tracks provider-reported `usage.cost` across turns, resets, and sample switches in the running server process, and checks remaining allowance before each provider call (at most 3 provider calls and 4 tool calls per question).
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

1. **Inspect geometry:** On **Reference wall**, select `ColdSlab` (10 × 100 mm, 100 mm deep), then select `Joint` (physical area `0.010 m²`, distinct from the `0.001 m²` slab section area).
2. **Authorize & inspect:** Switch to **Live · Fixture** (or **Live · OpenRouter**), review the model, spending cap, and remote-data scope, and click **Authorize**. Attach `Joint` and ask: `What connects these parts?` Confirm `HotSlab ↔ ColdSlab` at `1,000 W/(m²·K)` and inspect `inspect_wall` in **Activity ↗**.
3. **Hypothetical comparison:** Ask: `Would increasing the joint conductance from 1,000 to 2,000 W/(m²·K) reduce heat loss through this wall?` Confirm the target is `2,000`, heat rate increases **+20.0%** (`333.33 W → 400.00 W`), joint drop falls to `20.00 K`, and the Object Inspector for `Joint` still reports `1,000 W/(m²·K)`.
4. **Follow-up & historical immutability:** Ask: `What about 1,500 instead?` Confirm the active Evidence panel shows `375.00 W` (`+12.5%`, `25.00 K`). Switch the header temperature unit to **°C**, then click **Show calculation ↗** on the *earlier* `400.00 W` message: confirm it still shows `400.00 W`, joint interface temperatures `86.85 °C → 66.85 °C`, and `20.00 K` drop.
5. **Clarification & read-only boundary:** Ask `Improve the joint.` (prompts for the design goal with zero fabricated evidence). Then ask `Apply it and run the solver.` (explains the read-only limitation; no proposal, revision change, or solve occurs).
6. **Asymmetric wall assumption:** Switch the header sample selector to **Asymmetric wall**. Notice consent and prior chat clear cleanly. Reauthorize and ask: `How much heat crosses this wall, and what assumption matters?` Confirm `53.33 W` and `22.22 K` joint drop, with the unassigned top edge (`2` segments, implicit `q = 0`) clearly distinguished from explicit bottom insulation.

---

## 6. Recommended code reading order (Send → provider → tool → evidence)

1. [`web/workbench/app.js`](../web/workbench/app.js): `handleLiveAuthorize()`, `handleLiveSend()` (captures `attachedId` at Send time and sends `POST /api/live/ask` with `X-ThermalFEA-Token`), `handleLiveStop()`, and `handleRightClick()` (`data-calc-id` historical modal lookup).
2. [`src/thermalfea/study/workbench.py`](../src/thermalfea/study/workbench.py): `create_workbench_server()` — same-origin/Host/token/JSON/16 KB guards on `/api/live/*` and `SnapshotCache` handle binding on `/api/snapshot`.
3. [`src/thermalfea/study/workbench_live.py`](../src/thermalfea/study/workbench_live.py): `LiveWorkbenchController.authorize()`, `ask()`, `stop()`, and `make_offline_fixture_transport()` — server-held single conversation, spending/unknown-charge checks before every call, 3-turn / 4-tool loop, and cancellation.
4. [`src/thermalfea/study/openrouter_adapter.py`](../src/thermalfea/study/openrouter_adapter.py): `check_key_limits()` (`GET /api/v1/key`) and `chat_completion()` (`POST /api/v1/chat/completions`) behind the injectable `HttpTransport`.
5. [`src/thermalfea/study/workbench_analytical.py`](../src/thermalfea/study/workbench_analytical.py): `extract_wall_model()`, `compute_1d_conduction()`, `build_evidence_record()`, and `run_read_only_tool()` (`inspect_wall`, `compare_joint` strict allowlist and SI calculations).
6. [`web/workbench/panels.js`](../web/workbench/panels.js): `renderLiveStudyPane()`, `buildLiveCalcCardHtml()`, `renderReadout()`, `buildMethodModalContent()`, and `buildActivityModalContent()` — application-owned evidence rendering, plain-text model output escaping, and immutable `data-calc-id` history.
