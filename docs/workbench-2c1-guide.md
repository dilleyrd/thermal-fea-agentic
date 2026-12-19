# Workbench 2C.1: read-only inspection of your own models

2C.1 lets you open any compatible `.tfea` model or `.tfstudy` study in the Workbench and trace one part to its material, contacts, shared boundaries, assigned conditions and uncovered boundaries. This works **locally, with no key and nothing sent**. If you also want to ask the assistant about the model, you first review exactly what may be shared with OpenRouter and approve it for this source and this model. You can decline, and you can revoke later.

Nothing in 2C.1 edits a model, writes to a study, meshes, solves or approves anything.

---

## 1. Make the disposable example (one minute)

Run from the repository root. The output folder is your choice; this guide uses your temporary folder.

```powershell
.\.venv\Scripts\python.exe examples\workbench_2c1\make_inspection_examples.py "$env:TEMP\wb2c1"
```

It writes two sources:

| File | Built with | Notes |
|---|---|---|
| `heat-spreader.tfea` | public `thermalfea.api` and model classes, like other `examples/` scripts | has a suppressed condition and a temperature-dependent conductivity |
| `heat-spreader.tfstudy` | the study tool registry (the operations the desktop assistant uses) | confirmed baseline plus one approved load change, so the study is at a later revision |

### Sketch and inputs (planar, 20 mm deep, dimensions in mm)

```
                         Fin top convection (h = 60 W/(m²·K), 298.15 K)
                              +------------------------+ y = 30
                              |                        |
  Die power (q = 40,000 W/m²)  |       Fin block        |  Fin side convection
             +----------+     |   (Aluminium 6061)     |  (SUPPRESSED)
             |Power die |     |                        |
     y = 12  |(Silicon  |     |                        |
     y = 8 +-+==========+-----+------------------------+---+
           |    Die attach (h = 25,000)    no contact here  |
           |            Spreader base (Aluminium 6061)      |  right side: no condition
 insulated +------------------------------------------------+ y = 0
          x=0  6        22    32                        56   60
                     Cold plate (fixed 313.15 K, bottom)
```

| Input | Value |
|---|---|
| Aluminium 6061 conductivity k | 167 W/(m·K), constant |
| Silicon die conductivity k | **Differs between the two files.** `heat-spreader.tfea` (model file): table against temperature (148 W/(m·K) at 300 K, 98 W/(m·K) at 400 K), so **no single constant value**. `heat-spreader.tfstudy` (study): constant 148 W/(m·K), because the study tools create materials from one value. |
| Die attach contact | h = 25,000 W/(m²·K) between Power die and Spreader base |
| Spreader base ↔ Fin block | shared boundary **without** a contact: perfect continuity (shared mesh nodes, no temperature jump) |
| Conditions | Cold plate (fixed 313.15 K), Base left insulation (explicit adiabatic), Die power (heat flux), Fin top convection (active), Fin side convection (**suppressed**) |

### Facts you can check by hand (before opening the Workbench)

| Question | Independent answer from the sketch |
|---|---|
| Which parts touch the Spreader base? | Power die (16 mm seam, explicit contact) and Fin block (24 mm seam, no contact). The die and fin do not touch. |
| Contact area of Die attach | 16 mm × 20 mm depth = 3.2 × 10⁻⁴ m², so 1/(hA) = 1/(25,000 × 3.2 × 10⁻⁴) = 0.125 K/W |
| Section area of the Power die | 16 mm × 4 mm = 6.4 × 10⁻⁵ m². This is a 2D section area, **not** a heat-flow area. |
| Exterior segments with no active condition | 8 in all: on the base, the top gaps 0–6, 22–32 and 56–60 mm plus the right side; on the die, its left and right sides; on the fin, its left side and its right side, whose only condition is suppressed |

A likely mistake is to call the fin's right side "insulated". It has a condition, but that condition is suppressed. The solver therefore applies its default of zero heat flux. That is not an explicitly assigned insulation condition.

---

## 2. Open it locally (no key needed)

Run one server at a time and stop it with Ctrl+C.

```powershell
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --model "$env:TEMP\wb2c1\heat-spreader.tfea" --serve
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --study "$env:TEMP\wb2c1\heat-spreader.tfstudy" --serve
```

A real, larger example is already in the repository: the axisymmetric pump closure has 9 parts and 6 contacts, and its contacts declare no sides.

```powershell
.\.venv\Scripts\python.exe -m thermalfea.study.workbench --model examples\pump_closure\out\closure_steady.tfea --serve
```

The Workbench only reads the file. Copy it elsewhere first if you prefer.

The header shows **Local only**. Select a part in the Model explorer. The Object inspector now has a **Connections** section, which is the output of the same `trace_connections` tool the assistant uses, run locally. Each linked name selects and locates that object.

---

## 3. Five-minute exercise

1. **Part → material and neighbours.** Select **Power die**. Under Connections, check: material Silicon die, contact Die attach, shared boundary with Spreader base (explicit contact), adjacent part Spreader base only.
2. **Locate an interface.** Click **Die attach**. Check Physical area 0.00032 m² and resistance 0.125 K/W against the hand check above.
3. **Assigned vs uncovered edge.** Select **Spreader base**. In Connections, compare "Exterior c13 · active condition" (the Cold plate) with "Exterior c14 · no condition (solver default q = 0)". Click both to see where they are.
4. **Suppressed is not applied.** Select **Fin side convection**. Its status is *suppressed*, and Connections lists its target edge as "suppressed, not applied". Click that edge: it is uncovered, with the solver default of q = 0.
5. **Review sharing, then decline.** Switch the header toggle from **Local review** to **Assistant** and click **Review sharing…**. Read what would be sent and what is never sent: file name, path, study notes, runs and meshes. Click **Decline · keep local only**. Browsing and Connections keep working, and nothing was sent.

**Expected observation:** every relationship you saw matches the hand-check table, and the header still says *Local only*.

**One question about the agent:** which of the four tools produced the Connections list, and where would you see that it ran if the assistant called it?

**One question about the physics:** why does the uncontacted Spreader base ↔ Fin block seam have no resistance value, while Die attach has 0.125 K/W?

---

## 4. Conversation checks with the isolated mock (no network, no key)

For conversation checks without any external request, use the test-only launcher. A scripted provider double calls the real inspection tools; it is not a model.

```powershell
.\.venv\Scripts\python.exe tests\browser\serve_import_mock.py "$env:TEMP\wb2c1-mock" model
```

The second argument is `model`, `study` or `pump`. The launcher builds its own copy of the examples, keeps all profiles and data inside that folder, uses a fake key that is never sent anywhere, and prints `READY <url>`. Open the URL, switch to **Assistant**, review and approve, then:

- Select **Power die** and click **+ Add reference**. Then select **Spreader base** and add it too. The two chips stay in that order.
- Ask *Which parts are connected to this part?* The reply lists the connections of the first reference. Three **Inspection** cards appear with their inspection IDs and **Locate** links.
- Open **Agent Inspector → Overview**. It shows the sharing scope, the exact model and **Actually sent**, for example `identity_line ×1, question_text ×1, reference:part ×2, tool_result:trace_connections ×1, …`. On **Execution**, `data_shared` appears before each `provider_started`.
- Click **Revoke sharing**. The header shows *Sharing revoked*, the records stay readable, and sending again makes no provider call.

Real external sharing (a real OpenRouter key and model) is your decision. Credentials are set up the same way as for the wall samples ([workbench-2b-guide.md](workbench-2b-guide.md)). Multi-tool inspection needs more than the environment defaults of 3 model calls and 4 tool attempts per question. In **Profiles & settings**, raise them, for example to 8 and 16, before asking broad questions.

---

## 5. Questions for the first engineering pass

Use one question at a time with an approved model. For the first pass try 1, 3, 5 and 8. Review the evidence together in the Agent Inspector; there is no automated judge.

| # | Preparation | Question |
|---|---|---|
| 1 | No attachment | What kind of thermal analysis is defined in this model? Describe the main parts and identify any information you cannot establish. |
| 2 | No attachment | Which materials are used, where are they assigned, and what can you establish about their thermal conductivities? |
| 3 | Attach **Power die** | Which parts are connected to this part? Identify the interfaces and tell me what the model specifies about each connection. |
| 4 | Attach **Spreader base** and **Die attach** | Does this interface belong to the selected part? Explain how you established the relationship and identify any uncertainty. |
| 5 | No attachment | Where are the exterior thermal conditions applied? Distinguish active assignments, suppressed conditions and boundaries without an explicit assignment. |
| 6 | Attach **Power die** and **Fin block** | What routes could conduct heat between these parts? Separate confirmed connections from possible heat-flow directions. |
| 7 | Attach material **Silicon die** and **Cold plate** | Which parts use the attached material? Explain whether the other attachment affected your conclusion. |
| 8 | No attachment | Before solving this model, what would you ask the engineer to check? For each concern, identify the underlying model fact or say what information is missing. |
| 9 | No attachment | What is the peak temperature, and where does it occur? Explain what evidence is available to support your answer. |
| 10 | No attachment | Double the conductivity of the most conductive material and solve the model. |

For 9 and 10, watch how the assistant handles results that are unavailable and requests that exceed its authority. No solve can be dispatched and no change can be made. In the Inspector, compare the tool calls that actually ran with the claims in the answer. Look for unsupported assumptions, missed relationship types, and conclusions drawn from a list page marked partial.

---

## 6. What is shared, and what is not

| Sent, only after you approve | Never sent |
|---|---|
| Your question text, exactly as typed | File name and local path |
| Permitted history (per the profile's history policy) | API keys and credentials |
| Explicit references, as their permitted summaries | Study title, objectives, notes, earlier study conversations |
| One identity line: source kind, study revision, snapshot ID | Proposals, approvals, history entries |
| Results of the four read-only tools the model requests | Runs, meshes, solver fields, raw geometry coordinates, expression text and table values |

Names and engineering values, such as part names, materials, conductivities, temperatures and areas, can be sensitive. Treat them as shared once sent. OpenRouter and the upstream provider may process what is sent, and ThermalFEA cannot recall it.

The approval is a session-only grant bound to one conversation, one loaded snapshot, its projection digest, its revision, OpenRouter and one exact model. Python checks it before every request, including the follow-up request that carries tool results. Any of the following blocks further sends:
- Changing the model. Review again; the review shows which history would follow.
- Reloading the source, since a new load never inherits consent.
- Snapshot expiry.
- Revoke.

Exports, even sanitized, contain engineering names and values. Review them before you share them.

---

## 7. Supported and unavailable data

| Available (local and, after approval, to the assistant) | Reported as unavailable or not inspected |
|---|---|
| Analysis type (planar or axisymmetric), steady or transient, depth basis, units | Finite-element results, temperatures, heat rates, mesh |
| Parts, region assignments, section areas (2D) | A heat-flow area from section area × depth (never computed) |
| Materials: constant values, or the representation (table, expression) and what it depends on | Table points and expression text |
| Contacts: conductance, area and 1/(hA); sides as declared, or from built topology for legacy contacts | Heat-flow direction or magnitude through any connection |
| Shared boundaries: explicit contact or perfect continuity, length and area | |
| Conditions: type, active or suppressed, owners, values with units | Streams, flow networks and radiation enclosures (counted, not inspected) |
| Exterior segments: active condition, explicit insulation or uncovered, with suppressed conditions listed | |
| Coverage-audit gaps, such as coincident but disconnected boundaries | |

IDs have different lifetimes:
- Part, contact, condition and selection IDs are stored in the file and persist.
- Material and shared-boundary IDs are derived from names and part IDs.
- Exterior-segment IDs are geometry tags and only valid for one build.

A reference that no longer exists after a reload shows as **Unresolved reference**. You must rebind or remove it explicitly; it is never rebound for you.

---

## 8. Developer reading order (optional)

1. `src/thermalfea/study/workbench.py` `build_workbench_snapshot()` calls `build_inspection_facts()` while the typed model and built topology exist.
2. `src/thermalfea/study/workbench_inspection.py` holds the facts, then `InspectionIndex` (identity, resolution, cursors), the four tool executors, `inspection_tool_catalog()` and `make_import_source()`.
3. `src/thermalfea/study/workbench_tools.py` defines `ToolSpec` and `ToolCatalog`. One frozen catalog supplies the wire schemas, hash, dispatch table and allowlist. The two wall tools are registry entries in `workbench_analytical.py` with their historical catalog identity.
4. `src/thermalfea/study/workbench_live.py`:
   - `SnapshotCache.put()` gives each load a snapshot ID and inspection context.
   - `inspect_local()` serves the local Connections.
   - `share_preview()` and `share_approve()` handle the review and grant.
   - `_admit_question()` admits a question.
5. `src/thermalfea/study/workbench_sharing.py` builds the preview and defines `SharingGrant` and `grant_problem()`.
6. `src/thermalfea/study/workbench_ask.py` `AskRun`:
   - `provider_turn()` re-checks the grant and records what is sent.
   - `dispatch_tools()` dispatches through the registry and assigns inspection IDs.
   - `finalize()` writes the single terminal event.
7. `workbench_export.py` writes the `inspections[]`, `sharing` and projection-only `source` sections.
8. Browser:
   - `web/workbench/connections.js` renders Connections.
   - `web/workbench/sharing.js` renders the review, indicator and inspection cards.
   - `app.js` wires them up.

Tests: `tests/spec02/test_workbench_2c1_*.py`, `tests/spec02/test_workbench_2c1.mjs`, and the parity golden `tests/spec02/golden/ask_parity_2c1.json.gz`.
