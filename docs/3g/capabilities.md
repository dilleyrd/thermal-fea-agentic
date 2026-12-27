# 3G capability map

What the electronics study needs, what the unmodified program at `ae9180c` already did, and what was
added. "Before" was tested in the browser and through the production routes on unmodified code
([baseline.mjs](../../tests/browser/wb3g/baseline.mjs)), not read from the source.

| Operation | Direct control | Assistant | Native service | Before | Gap and change | Proof |
|---|---|---|---|---|---|---|
| Objective, assumptions | Study objective card | Suggests; the engineer decides | `investigation` plan | Worked | None | `direct.mjs`, `assisted.mjs` |
| Rectangles, materials, parts, depth | Define | `propose_changes` | `native_ops` | Worked | None | A1 checks of both drivers |
| Total heat of a component [W] | Load **Heat Power** | `propose_changes` | `BodyPowerBC` through `native_ops` | Worked | Review named an added load without its value. It now shows the value | "review shows the total watts" |
| Bond between parts | Shared edge, no contact | Same | Conforming mesh | Worked | None | Shared nodes in `test_each_part_is_read…` |
| Contact conductance | Contacts | `propose_changes` | Native contact | Worked | None | Mean jump recomputed |
| Convection on the underside | Load **Convection** | `propose_changes` | Native convection | Worked | None | Mean wall recomputed |
| Target of an object | Tree | `read_model` | Selection resolver | **Wrong label** | "Missing target" stood at every part, load and contact when all targets were picked by hand. Fixed | `test_targets_picked_by_hand…` |
| Mesh sizes and rules | Mesh | `propose_changes` | Native mesh | Worked | None | `wbe-cases-mesh` checks |
| Inspection mesh | Inspect, **Generate mesh** | `generate_mesh` with permission | Native mesh | Worked | None | "the inspection mesh is not a solution" |
| Review and save | Review | **Owner only** | Study session | Worked | None | Both drivers |
| Start or stop a run | Solve | **Owner only**; may prepare | Local worker | Worked | None | Both drivers |
| Global highest temperature | Contour | `read_results` | `Results` | Worked | Not a component answer | Baseline |
| **Peak of one part, with place** | None | None | `measurements.measure` with `side` | **No caller in the Workbench** | `native_results.part_temperatures` calls it; page, assistant and Compare use that | `test_each_part_is_read…`, `readback_electronics.py` |
| **Limit of a part and margin** | None | None | `measurements.evaluate_criteria` | Used by the desktop and by MCP clients, not by the Workbench | Limits in the study plan, judged by that function | `test_the_exact_limit…` |
| **Setting a limit** | Evaluate, **Cases** | **Owner only** | Study plan | None | New | `test_changed_limits…` |
| **Named cases against a reference** | Evaluate, **Cases** | **Owner only**; reads permitted ones | Study plan, run identity | Two runs at a time, no names | Links from a name to a verified run | `test_four_cases…` |
| Compare two runs | Compare | `compare_results` | `workbench_compare` | Worked, without part peaks | Rows "Peak of …" | `test_comparing…` |
| **One color scale for several runs** | Contour range | None | `field` range | By typing both ends | Range "common to the design cases" | `direct.mjs` A5 |
| Heat balance, contact, films | Heat and energy | `read_results` | `native_results` | Worked | Repeated in the case summary | Recomputed |
| Mesh sensitivity | Compare | `compare_results` | `mesh_only` on the solved models | By hand | Named mesh check with "unresolved" where the verdict could change | `test_a_refined_mesh…` |
| **Engineering summary** | Cases, **Summary** | None | `design_cases.render_summary` | HTML report of one run | New Markdown and JSON from stored results | Same before and after a restart |
| Portable study | Files | Prepares; the owner downloads | `native_files` | Worked; leaves the private plan here | Separate **Case file** for limits and names | `test_the_case_file_moves…` |
| Trace of a result | Agent Inspector, **Decision history** | None | `decision_history` | Worked | New entries for limits, cases and verdicts | Both drivers |

## How `measure` and `evaluate_criteria` were reached before

At `ae9180c`:

- `evaluate_criteria` had two callers: the desktop's engineering tools (`gui/engineering_tools.py`) and the
  study tool for MCP clients (`study/tools.py`). No Workbench page route and no tool of the study
  assistant led to it.
- `measure` had the same two callers. The Workbench used it as well, but only for the two sides of a contact
  (`native_results.contacts`) and for two textbook references (`methods/refcheck.py`).

`measure` could already restrict a nodal extreme to one part with `side`. So the calculation existed, and
only the way to it from the page and from the assistant was missing.

## Not supported, and not needed here

- A limit on a transient run. It is refused with its reason: the last step does not show the highest temperature in time.
- A limit on another quantity than temperature, or on a place inside a part.
- Limits or cases suggested by the assistant.
- More than 24 cases.
