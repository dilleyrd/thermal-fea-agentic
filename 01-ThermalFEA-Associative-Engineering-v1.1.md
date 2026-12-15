# ThermalFEA 01 | Associative engineering foundation

**Functional specification 1.1 · Independent desktop and Python release · Owner review required at completion**

Target [dilleyrd/thermal-fea-agentic](https://github.com/dilleyrd/thermal-fea-agentic/tree/4481d198245f3a71bfb699f45eb390b0cc214752) · Reviewed baseline `4481d198245f3a71bfb699f45eb390b0cc214752` · 15 December 2026

**Revision 1.1 · Research review.** Adds F25–F26 and T11–T12. The analyst can compare the intended assignment with the actual compiled case and determine what evidence supports a result. Existing requirements and the independent release boundary still apply.

## 1. Mandate for the coding agent

Implement this specification alone in the target repository. Deliver an application that a thermal analyst can operate entirely through the conventional desktop and a documented Python interface. The analyst must be able to change a design dimension, inspect which physical boundaries and assignments changed, regenerate the analysis, and reproduce a reported quantity after remeshing. The same behavior must be available offline in a deterministic script.

**Stop at the acceptance review in §9.** This work excludes LLMs, MCP servers, prompts, chat, agent runtimes, agent-specific permissions, skill loaders, and scaffolding for those components. No second specification is needed to implement, test, or use this release. Completion confers no authority to begin another effort.

Read repository instructions at the working revision, compare the baseline with the current branch, and preserve unrelated changes. Reuse working behavior. Choose implementation sequence, modules, classes, and delegation independently. The IDs below specify outcomes and tests. If a requested behavior conflicts with existing numerical semantics, explain the discrepancy and resolve it with the owner before changing those semantics. Record the tested revision, environment and any baseline failures.

**Scope.** Preserve planar and axisymmetric steady and transient analysis, current elements, conformal contact, streams, networks, existing material and load forms, GUI, CLI, exports and restart behavior. Use domain and boundary terminology that accommodates future 3D. Production 3D, arbitrary CAD feature recognition, assembly occurrence management, gap physics, nonmatching contact, enclosure radiation, phase change, general CAD constraints, optimization and external PLM are outside this release.

## 2. What the analyst should understand

Consider a copper tube. Its geometric history creates a section. A part calls that section the tube. A material assignment gives it copper properties. A boundary rule identifies the outer wall. An engineering attribute records that the wall sees cooling water. A selected configuration supplies the water conditions. A result request measures heat transfer for that same wall. The user can inspect every link and change the water conditions without redrawing the tube.

| Concept | Meaning and lifetime |
|---|---|
| Geometry operation | A saved construction or import step. One operation can affect many entities and several operations can contribute to one entity. |
| Body or domain | A geometric region in the current build. In 2D it is a surface. A body reference may be backed by a selection. A second geometry kernel or duplicate body database is unnecessary. |
| Part | A durable engineering identity grouping one or more domains. One part can have several analysis regions. A draft part may be empty. |
| Analysis region | A material/property assignment over a set of domains. A mesh partition need not represent a new physical component. |
| Boundary and side | A domain boundary and its owning side. A shared curve can border two domains. Side matters for normals, temperature jumps and signs. |
| Attribute | A typed engineering classification attached to an owner or a reproducible geometric target. Geometric measurements are computed facts. Configuration values carry the operating conditions. |
| Selection recipe | A saved declarative query. Its resolved members belong to a particular build. A user can ask why each member matched. |
| Interaction | A deliberate physical treatment of a supported interface. Candidate interfaces are derived from topology. |
| Template, configuration, run | A reusable definition, a particular set of overrides, and a recorded execution of one resolved case. |

### Baseline constraints

All paths below are relative to the target repository. Recheck them at implementation time.

| Existing source | Behavior to reuse and limitation to address |
|---|---|
| `model/model.py`, `model/geometry_ops.py`, `geometry/builder.py` under `src/thermalfea/` | The GUI part currently corresponds to a named `RegionAssignment`. History operations have IDs. `BuiltGeometry` already exposes operation ownership, fingerprints, curve-to-surface and point-to-curve adjacency. Ownership alone cannot identify physical parts after a Boolean. |
| `src/thermalfea/model/selections.py`, `api.py` | The resolver uses center and measure and chooses the minimum distance/tag tuple among matches. Explicit selections, rename/delete references, build refresh and the special all-surfaces selection already exist. A tie-break can hide ambiguity. |
| `model/bcs.py`, `model/validate.py`, `core/contact_split.py`, `solver/compile.py` under `src/thermalfea/` | A contact references a shared curve selection. The compiler opens the conformal mesh at this interface. `Adiabatic` already exists. Extend existing validation and retain solver conventions. |
| `gui/document.py`, `model/compare.py`, `model/migrations.py`, `solver/results_writer.py`, `post/results.py` | Reuse snapshot edits, invalidation, readable model differences, migration chain, embedded model JSON, hash and result access. A complete file hash and a decision about whether physics changed serve distinct purposes. |
| `examples/oil_cooler/oil_cooler.py`, `examples/pump_closure/closure_model.py` | Existing Python helpers select walls by radius and joint segments by location. Generalize the repeated operations. Keep independent example calculations as regression references. |

## 3. Engineering requirements

Each numbered row is mandatory. Its last column gives the Siemens precedent and the reason for the ThermalFEA decision. **D** means a documented counterpart, **A** a scoped adaptation, and **L** a local engineering control. Source keys are in §10. These labels assess functional correspondence. Siemens materials establish product practices and examples, with no formal conformance test for this application.

### 3.1 Identity, topology and geometry inspection

| ID | Required observable behavior | Siemens basis and critical decision |
|---|---|---|
| F01 | Create, name, rename, inspect and remove flat parts independently of material assignment. Group multiple domains under one part and assign different materials to separate regions. List users before deleting a referenced item. Require explicit reassignment or cancellation. Preserve editable drafts. | A · S1, S2. FE component reuse supports identity. A full product structure would add unnecessary scope. |
| F02 | Preserve durable references for saved parts, selections, interactions, assignments, parameters and result requests across reload and rename. Separate labels from identity. A duplicate gets fresh identity and remapped internal references. A configuration preserves base identities. Treat generated geometry tags and mesh indices as build-local. | A · S1, S2. Replayable tagging motivates continuity. Identifier format is local. |
| F03 | Expose structured domains, boundaries, vertices, operation contributors, owner sides, adjacency, bounds, centroid, geometry type where known, measures and supported orientation queries. Return unknown or unsupported explicitly. Distinguish shared topology from coincident disconnected shapes. Include current build identity. | A · S2, S4. Use existing kernel information. Geometry cannot establish physical intent. |
| F04 | Return geometric length/area separately from physical area/volume, with units and measures per owner side. Use actual planar thickness or axisymmetric weighting. Include zero-area axis boundaries in inspection. Reject a nonzero total load distributed over zero area. Flag incompatible planar side thicknesses at an interface unless the existing formulation defines a valid common measure. | L · S2 motivates reuse across representations. Physical measures are ThermalFEA numerical obligations. |
| F05 | Rebuild from history and report unchanged, changed, split, merged, ambiguous and missing targets wherever evidence permits. Use provenance, ownership, geometry and adjacency. Report ambiguity if correspondence cannot be justified. Never select by lowest tag alone or silently collapse two expected members. Preserve the original definition for recovery. | A · S1, S3. Persistent tagging helps restore intent. Arbitrary topology changes cannot guarantee identity. |

### 3.2 Attributes and selection recipes

| ID | Required observable behavior | Siemens basis and critical decision |
|---|---|---|
| F06 | Create, edit, inspect and remove typed attributes on parts, domains and boundary targets. Support text, Boolean, enumerated values and unit-bearing numeric values. Record source, scope and review status. Distinguish measured geometry, analyst classification and case inputs. Preserve unknown legacy classifications as unknown. | D/A · S1, S3. CAD attributes drive automation. Provenance and type policy are local. |
| F07 | Support explicit selections, attribute predicates, owner, dimension, adjacency, external/shared status, coordinate or radius intervals and geometric type where available. Support named parameter references, union, intersection and difference. Evaluate in a declared coordinate frame with documented SI tolerances. Reject dimensional mismatch, unresolved references and cycles with the dependency path. | D/A · S1, S3. Boolean recipes have a direct counterpart. The predicate subset covers the target studies. |
| F08 | Preview resolved members on the geometry before accepting. Show target names, sides, match reasons, quantities, counts, total measure, old/new differences and downstream users. Allow an analyst to correct an attribute, adjust the rule, or add named inclusions/exclusions. Save the correction as part of the definition. | D/A · S3, S4. Preview is documented. Expected-area checks address silent selection drift. |
| F09 | Allow optional expectations for nonemptiness, owner set, member count or range, connectedness, physical measure and tolerance. Require nonempty active targets. Resolve rules anew after relevant changes. Accept a split automatically only when the rule still determines the whole set and all expectations hold. Incompatible merged attributes, uncertain explicit matches and violated required expectations block affected operations with a repair path. | L · S3. A successful lookup alone does not establish adequate coverage. |
| F10 | Use one resolver for region assignments, mesh controls, supported loads, streams, contact and result requests. Resolve to actual mesh entities for the current case. Deduplicate set operations. Preserve ordered path and stream direction separately from unordered membership. Check inlet end, continuity and path ordering after a split. | D/A · S1, S3. Siemens uses recipes across modeling and postprocessing. Flow orientation is a project-specific extension. |

**Resolution semantics.** Manual assignments bind to an explicit selection or rule. Compute geometric facts first. Evaluate authored attribute targets and dependent selections in dependency order. Reject circular dependencies, including rules that depend on the attributes they themselves assign. Propagate a classification to descendants only through a valid authored rule or demonstrable lineage. Conflicting values on the same effective target require resolution. A correction made in the desktop must survive a subsequent headless rebuild.

For the cooler, an example rule selects exterior curves owned by the tube whose complete radial extent is within tolerance of the outer radius. A centroid-only test can accidentally include a curve that crosses the radius. Verify the union spans the required axial interval with no holes or duplicate coverage. The expected physical area is π times outside diameter times length. This rule is specific to that template.

### 3.3 Interactions, loads and model audit

| ID | Required observable behavior | Siemens basis and critical decision |
|---|---|---|
| F11 | Derive an inventory of shared boundaries with both region/part owners, member curves, physical measures, classification and effective treatment. Separate same-part partitions from cross-part candidates. Show the current continuity assumption and explicit conductance contacts. Keep disconnected or unsupported candidates distinct. No automatic thermal link from proximity. | A · S3, S4. Contact discovery and attribute-based naming support this inventory. Persistent records for every possible pair are unnecessary. |
| F12 | Define and review contact using named sides and shared geometry. Store or derive a reproducible reporting direction independent of region numbering. Compile supported finite conductance through existing contact splitting. Validate exactly two adjacent domains per participating curve, intended side pair, positive finite conductance and no duplicate interaction. Group several curves when consistent. Reject unsupported gap, insulated split or nonmatching interactions explicitly. | A · S4, S5. Siemens coupling regions provide a useful analogy. The existing conformal solver bounds the feature. |
| F13 | Bind existing material, film, fixed temperature, prescribed flux, total heat, body generation, ambient radiation, stream and insulation definitions through selections. Show effective units, values/functions, sources and targets. Preserve the distinction between W, W/m² and W/m³. Apply total power once across its intended union as specified by the load, with mesh-integrated confirmation. | A · S1, S4. Automated loading is demonstrated. The power invariant is local. |
| F14 | Provide a per-part and global audit of region coverage, exterior boundary use, explicit insulation, implicit zero flux, symmetry, interfaces, overlapping assignments, stream ownership and unanchored steady components. Report conflicting constraints separately from legitimate additive loads. Compute union areas once and list every contributor. Retain implicit natural conditions in old models. | L · S4. QA is documented. Explicit coverage accounting prevents a plausible solution hiding an omission. |
| F15 | Return stable issue codes, severity, subject references, observed/expected values with units, stage and correction guidance. Reuse current validation. Distinguish incomplete drafts, invalid executable cases and warnings requiring review. Offer a strict template policy that blocks unclassified positive-area exteriors and unreviewed cross-part continuity. Record exceptions with reasons against the affected revision. | A/L · S4. The specific severities and review policy belong to this application. |

An internal shared boundary with continuity remains thermally connected. An exterior unloaded surface has the solver's natural zero-flux treatment. Do not infer that a shared boundary is insulated from the absence of a contact record. If a load combination is unsupported, show the reason before execution. When a mesh-dependent check cannot run yet, report it as pending.

### 3.4 Parameters, configurations and templates

| ID | Required observable behavior | Siemens basis and critical decision |
|---|---|---|
| F16 | Define named independent quantities with units, defaults, ranges and descriptions. Evaluate derived quantities using documented, restricted arithmetic with π and integer powers. Bind them to numeric geometry inputs, recipe bounds, material references through case choices, contact conductance, stream geometry and operating conditions, loads and mesh controls. Check dimensional consistency, absolute versus differential temperature, cycles, invalid domains and nonfinite values before mutating a case. | A · S1, S6. Parameter studies justify bounded expressions. General scripting inside saved models is unnecessary. |
| F17 | Create, clone, compare and activate named configurations over one base model. Support overrides of parameters, load activation, solution/mesh settings and requested outputs. Show inheritance and effective inputs. An invalid override must leave the base and sibling configurations intact. Materialize a self-contained solvable case, recording any external input dependencies. | A · S2, S6. Separate design from operating conditions without imposing commercial file structures. |
| F18 | Save a working model as a reusable versioned analysis template. Include required inputs, units, constraints, attribute vocabulary, selections, assignments, expected outputs and checks. Instantiate into an independent editable case. Report missing bindings and incompatible versions. Never silently update existing instances when the template changes. | D/A · S3 slide 63. Capturing a working analysis reduces duplicate setup. Version pinning is a local choice. |
| F19 | Supply a documented script that instantiates a template, varies dimensions and load inputs, rebuilds, audits, meshes, solves and exports one row per case, including failures. Give each case a separate output location and a readable record of effective inputs. No geometry-specific branching in the general resolver. | A · S6. A conventional repeatable workflow is the release proof. |

## 4. Editing, persistence and results

| ID | Required observable behavior | Siemens basis and critical decision |
|---|---|---|
| F20 | Provide equivalent desktop and public headless operations for creation, inspection, rule preview, edits, case resolution, validation, solving and results. Share semantics with existing API and CLI callers. Keep Qt out of headless services. A grouped edit provides a preview, validation, one undo step, cancellation and a revision check before commit. A failed build must restore or rebuild the previous valid working state, including the active Gmsh session when needed. | L · S3 and S4 motivate repeatable operations. A local snapshot is sufficient. Distributed transactions are out of scope. |
| F21 | Distinguish geometry, mesh, compiled problem, solution and display changes. Invalidate all affected downstream objects. Only reuse artifacts whose dependencies still match. Preserve original results for historical viewing with revision labels. A late worker result cannot overwrite a newer active state. | A · S2, S3 slides 77–79. Remeshing can invalidate subsets and screenshots. |
| F22 | Provide repeatable result requests for selected minimum/maximum nodal temperature with location, physical area-weighted wall temperature, existing boundary heat rates, directional contact heat, stream outlets/duty and energy balance. Include case, run, quantity, selection, side, step/time, sign convention, units, aggregation and method. Reevaluate requests on each run's own mesh. Distinguish an entire load's heat rate from integration over a subset. Reject unsupported subsets explicitly. | D/A · S3 slides 54, 88–89. A selection can drive both preprocessing and extraction. |
| F23 | Save a run record referencing the resolved model, original template/configuration revisions, solver and mesher versions, externally consumed input hashes, mesh summary, status, issues, result path and model hash. Reuse HDF5 metadata where available. Preserve partial outputs as partial. A historic query must never use today's geometry for yesterday's field. | A · S3, S7. A lightweight manifest gives traceability without a separate enterprise data service. |
| F24 | Support existing schema-1 files, scripts, examples, legacy results, paths, restarts and display units. Use the migration chain for changed schemas. Retain the current ability to find references on selection rename/delete. Save atomically, leave imported files intact until explicit save, and give clear errors for future schemas. | L · S2 motivates continuity. Compatibility is a project obligation. |

### Execution evidence

| ID | Required observable behavior | Siemens basis and critical decision |
|---|---|---|
| F25 | Inspect effective assignments after selection resolution and again after mesh mapping and compilation. Compare them with declared expectations. Show requested and observed owner, side, geometry and active mesh support, material or law, physical extent, load basis and direction where relevant. Expose differences in the desktop and Python. Block a strict case on a mismatched or unavailable mandatory fact. Capture the observed record with the run. | A/L · S3–S4, R1. Geometry-to-FE conversion has product precedent. Independent readback addresses valid-looking assignments applied to the wrong target. |
| F26 | Save reusable measurement definitions and executable criteria with a template or case. Bind quantity, method, owner/selection, side, units, time or aggregation, comparison operator, tolerance and reference basis. Evaluate against the exact run and return observed value, signed margin where meaningful, evidence and status. Support multiple simultaneous criteria. Keep optional findings separate. | A/L · S3, S6, R2–R3. Reusable postprocessing supports this approach. A small deterministic evaluator is sufficient. |

**Readback boundary.** Obtain observed facts from the instantiated mesh sets, compiled terms, constraints or equivalent public diagnostic views. Echoing the input object provides no independent evidence. For a prescribed power, check integrated watts. For a convection law, check active area, environment and coefficient definition before solve, then report actual heat after solve. For a stream, check inlet location and ordered direction. For a contact, verify the intended adjacent pair and split degrees of freedom where separation is required. Compare physical support even when member counts or total areas agree. Report unsupported diagnostics explicitly. Preserve legacy behavior for cases without mandatory checks.

**Criteria semantics.** Compare in compatible units before rounding. For an upper limit, margin is limit minus observed value. For a lower limit, reverse the subtraction. Preserve strict versus inclusive operators. An exact reference comparison must specify an absolute tolerance near zero. Mark each required criterion passed, failed, indeterminate or unavailable. Only all required passes support an overall pass. A known failure stays visible alongside missing evidence. An empty required set is unevaluated. Preserve prior verdicts when the analyst revises a criterion. Allow reevaluation against stored results if sufficient evidence exists. Separate numerical verification from measured validation, record whether a reference is analytical, published, measured, calibrated or a regression, and flag shared input or code dependencies. A regression against an earlier solve cannot establish agreement with physical measurements.

### Required change behavior

| Edit | Minimum action and observable result |
|---|---|
| Rename a part | References stay attached. Refresh labels. No new solution solely for a label change. |
| Change display K to °C | Convert presentation only. Preserve the solution and run identity. |
| Change a contact coefficient | Keep the original base mesh when compatible. Recompile and solve. Reevaluate dependent outputs. |
| Add or remove contact | Recompute contact splitting, DOFs and all dependent results. A post-split mesh is never a substitute for the original mesh. |
| Change part membership or a wall attribute | Recompute affected selections and uses. Remesh if a mesh control changes membership. Recompile when physical assignments change. |
| Change a diameter | Rebuild, resolve attributes and rules, recompute dependent stream data, remesh and solve. Show the physical area difference. |
| Change an output request | Recompute from available stored fields. If required steps or fields were never stored, explain the need for another run. |

Preserve the complete serialized model hash for provenance. Use dependency classification or a separate effective-input signature for reuse. The two functions cannot be conflated. A conservative rebuild is permitted when dependencies are uncertain. Never report a stale result as current.

## 5. User-facing contract

Provide a discoverable desktop path to create and inspect a part, assign classifications, create or combine rules, preview highlights, review interfaces and uncovered boundaries, edit parameters and configurations, save a template, run and compare results. Show selections in the tree and viewport. Selecting an issue locates its subject. A user can see current, stale, draft and unresolved states without reading a log. Use existing tools and dialogs wherever practical.

Document a Python equivalent for each of those operations. Return inspectable typed values or JSON-compatible records. For example, a resolved selection must convey at least this information. Field spelling and storage are implementation choices.

```json
{
  "selection": "outer-wall",
  "revision": "case-07",
  "build": "build-11",
  "state": "resolved",
  "owners": ["tube"],
  "member_count": 2,
  "physical_area": {"value": 0.07979645, "unit": "m^2"},
  "change": "split",
  "checks": [{"code": "full-axial-span", "passed": true}],
  "uses": ["water-stream", "wall-temperature"]
}
```

Provide a way to fetch the actual member references, match reasons and mesh mapping. The identifier examples are illustrative. Include commands for installing the supported environment, running the example from a clean checkout, opening the generated case, and rerunning tests. Keep ordinary `thermalfea info` and `thermalfea solve` usable on materialized cases.

## 6. Compatibility and numerical policy

For each legacy region, derive a logical part using the prior display name and preserve the original region and selection. Keep disjoint members grouped when originally assigned together. Preserve explicit names even when multiple labels coincide, and disambiguate by identity. Do not invent material provenance, insulation, inferred classifications or approval. A genuinely ambiguous historical target must open for repair with its original reference retained. Older results without full identity metadata remain viewable with the association marked unknown where necessary.

Use current SI internal conventions. Physical planar area is the integral of thickness along a boundary. Physical planar volume is the integral of thickness over the domain. Axisymmetric boundary area is ∫2πr ds and volume is ∫2πr dA, with x = r and y = z. For contact, report both owner-side directions explicitly. Positive boundary heat into the solid follows existing conventions. A positive transfer A to B is heat leaving A and entering B. Internal transfers cancel in the full-system balance. Mesh and geometry measures must identify their respective basis.

Keep numerical benchmarks independent of the new selection implementation. Test the existing solver before changing it. Never relax a tolerance to accommodate a discrepancy without documented justification and owner review.

## 7. Acceptance suite

These are executable acceptance scenarios. Preserve existing regression cases. New cases must exercise normal application paths and check intermediate assignments as well as final numbers. Tests may be grouped differently if coverage remains traceable.

| Test | Setup and required evidence | Covers |
|---|---|---|
| T01 | Open a schema-1 cooler and closure plus an old HDF5 result. Save copies, reload twice, compare assignments, IDs, results and display names. Exercise existing Python and CLI entry points and restart tests. Unknown future schema fails cleanly. | F01, F02, F20, F23, F24 |
| T02 | Create a two-region part, an unassigned part and a physical neighbor. Rename, reorder and duplicate. Check ownership, side adjacency, reference integrity, incomplete-draft diagnostics and deletion impact. Test coincident disconnected geometry and a same-part partition. | F01–F05, F11 |
| T03 | Use a 0.2 m × 0.1 m rectangle of thickness 0.01 m. Volume is 0.0002 m³. The 0.2 m edge area is 0.002 m². Split it into two equal segments. Distribute 50 W once, obtaining 25,000 W/m². Double thickness and verify 12,500 W/m². A prescribed 25,000 W/m² instead gives 100 W after doubling. Add a temperature reference on the opposite edge. Verify integrated power within 1e−8 relative. | F04, F07, F10, F13 |
| T04 | Rebuild the cooler with a split wall and altered tag order. Check exact axial coverage, owners, radius, direction, measure and both stream targets. Test contradictory merge, missing wall, equally plausible fingerprints, empty set, cyclic rule and an extra end face. Every invalid active case blocks with a specific issue. Repair, save and reload. | F05–F10, F15 |
| T05 | Run the cooler study in §8. Change a dimension and flow independently. Show effective inputs, case isolation, failed-case retention, mesh/rebuild behavior, template round-trip, outlet temperatures and a geometry-selected mean after remeshing. | F06–F10, F16–F19, F21–F23 |
| T06 | Run the two-slab benchmark and the closure in §8. Swap region enumeration and refine the interface. Reject conductance ≤ 0, contact on an exterior, duplicate definitions and wrong owner pairs. Remove contact and verify shared continuity. | F03, F11–F15, F21, F22 |
| T07 | Remove an explicit exterior condition from a copy of the closure. Ordinary mode reports implicit zero flux. Strict mode blocks that unresolved surface. Restore explicit insulation. Test overlapping permitted loads, conflicting temperatures and an isolated steady component. Trace every issue to highlighted geometry and affected area. | F08, F13–F15, F20 |
| T08 | Preview and cancel an edit, undo/redo a grouped change, submit a stale edit after a manual change, fail a geometry rebuild and complete an older solve late. Verify the prior or newer valid state as appropriate. Check every row in the change table, including zero solves for display conversion. | F20, F21, F23 |
| T09 | Run a transient case. Extract two distinct stored times by selection. Check unit conversion, extrema location, weighted mean, missing step, unavailable subset, canceled run and historic result after remeshing. Compare GUI and Python outputs in SI. | F10, F20–F24 |
| T10 | Try a reversed length bound, °C as a temperature difference without designation, dimensionally invalid expression, parameter cycle, negative bore, and a missing template input. Verify actionable errors and unchanged siblings. Round-trip one legitimate alternative configuration. | F15–F19, F24 |
| T11 | On a rectangle with a fixed-temperature bottom and insulated top, compare equal-length left and right heater locations. Specify the left side independently by owner and minimum x. In a negative fixture deliberately bind the heater to the right. A diagnostic solve of the faulty copy can conserve energy and return the same peak value by symmetry. The readback must identify the wrong physical support and block the strict case. Separately swap the mapped facet set after correct geometric selection in a test fixture. This second fault must also be caught. | F04, F10, F13–F15, F25 |
| T12 | Define outlet temperature and minimum duty criteria on one cooler run. Arrange one pass and one failure using limits on opposite sides of the observed values. Verify margins, inclusive equality, rounding just above a limit, missing evidence and an empty criteria set. Change only the limits and reevaluate with zero solves. Reject a substituted run, wrong side or missing time. Repeat the analytical slab after exchanging hot and cold sides and expressing lengths in other units. Confirm heat direction and mapped location as well as magnitudes. | F22–F26 |

## 8. Reference studies and numerical criteria

**Cooler.** Reuse `examples/oil_cooler/oil_cooler.py` and `tests/verification/test_oil_cooler.py`. The nominal outside diameter is 0.0127 m, wall thickness 0.0012446 m, shell bore 0.020 m and length 2 m. Use the fixture's copper, fluid properties, counterflow directions, inlet temperatures 350/290 K and oil/water mass flows 0.002/0.003 kg/s. Model the copper only. Check the inner diameter as outside diameter minus twice the thickness. Check circular oil area, annular flow area, both hydraulic diameters and annulus diameter ratio. Distinguish the full annulus wetted perimeter used for hydraulics from the heated tube circumference used for thermal exchange.

At nominal geometry with 50 axial divisions and the fixture's constant film coefficients, require each outlet within 0.01 K of the independent effectiveness–NTU prediction, each duty within 0.05% and opposite stream duty magnitudes within 1e−8 relative. Keep the existing correlation and startup tests separate. Repeat at 14 mm outside diameter, fixed thickness, and with a separate flow override. Check geometry-based wall areas πDL to 1e−6 relative for these straight walls. Use a deliberately segmented variant with equivalent axial resolution for the split test. Compare to an independently constructed equivalent case within 0.01 K and 0.05% duty. Include an impossible diameter and show that other runs complete. Do not apply nominal benchmark values to changed physics.

**Contact.** Preserve `tests/verification/test_v35_thermal_contact.py`. For a self-contained additional check, use two 10 mm slabs, k = 10 W/(m·K) each, area 0.01 m², outer temperatures 400 and 300 K, insulated edges and conductance 1,000 W/(m²·K). The series resistance is 0.3 K/W. Expect 333.333333 W from hot to cold and a 33.333333 K jump. With perfect continuity expect 500 W and zero jump. Use the unrounded formulas, 1e−6 relative on nonzero reference values, 1e−6 K absolute on zero jump, and 1e−8 relative global imbalance. Derive the two side balances independently of a simple sign reversal.

**Closure.** Use `examples/pump_closure/closure_model.py` and `tests/verification/test_pump_closure.py`. Preserve separate seal land and main seat selections. Check the main seat against the casing and inner flange regions. Compare nominal and reduced seat factors using existing checks and independently constructed legacy cases. Require the expected direction of change in seat heat, coverage and energy closure. Owner adjacency alone cannot distinguish two joint segments. The example is a regression and consistency study, with no claim of experimental validation.

## 9. Independent release and owner review

Deliver code, migration tests and fixtures, a short illustrated or reproducible desktop walkthrough, the headless example, documentation of saved definitions and a requirement-to-test results table. Include actual commands, commit, failures and skipped tests. Run the existing unit, verification and GUI suites with required dependencies, including pinned Gmsh, plus appropriate packaging checks. Report any platform limitations. Give baseline and changed numerical values with tolerances. Passing unit tests alone is insufficient.

The owner should be able to complete the following review without reading implementation code.

1. Follow one tube boundary from its construction through its attribute, recipe, stream, mesh and result.
2. Change the tube diameter and explain why the wetted area, hydraulic diameter and result changed. Split the wall and show why membership remains correct.
3. Remove or misclassify a boundary, inspect the issue, repair it and reproduce the same result from Python.
4. Inspect both sides of a closure contact and distinguish perfect continuity, an explicit resistance and an uncovered exterior.
5. Reopen the original baseline and demonstrate exactly which configuration produced each reported number.

Release status is ready for review only when F01–F26 and T01–T12 have evidence, with residual deviations explicitly listed. Record the accepted revision and package/API versions when the owner accepts. End this effort there.

## 10. Reference register

Source keys refer to product practices. All requirements are defined above so the implementer can work without the presentations. Use independently written code and examples from this repository.

- **S1** · [Siemens Mechanical Simulation 2512](https://blogs.sw.siemens.com/simcenter/whats-new-in-simcenter-mechanical-simulation-2512/) and *Simcenter 3D Engineering Desktop 2612*, slides 17–19, 70–72. Persistent tags, Boolean recipes, attribute selection and preview.
- **S2** · [Simcenter 3D Engineering Desktop overview](https://blogs.sw.siemens.com/wp-content/uploads/sites/6/2024/12/Siemens-SW-Simcenter-3D-Engineering-Desktop-SG-77916-D28.pdf), pp. 2–3. Associativity and component reuse.
- **S3** · *Simcenter 3D Engineering Desktop 2612*, slides 34, 54, 63, 77–79, 88–89. Naming, templates, remesh handling and result selection. Slide 79 describes a target with limited capture behavior.
- **S4** · *AI Powered Engineering — Engineering Agents*, slides 29, 35–36, 38, 47. Workflow examples include prototypes. Contact recognition and QA illustrate tasks, without prescribing the ThermalFEA schema.
- **S5** · [Maya HTT Thermal Model Exchanger](https://help.mayahtt.com/tmx/v2/topics/exporting_contactors.html). Secondary product-specific evidence for primary/secondary regions in Simcenter 3D Space Systems Thermal.
- **S6** · [Siemens Mechanical Simulation 2406](https://blogs.sw.siemens.com/simcenter/whats-new-in-simcenter-mechanical-simulation-2406/) and *Engineering AI*, slide 27. Repeated design evaluation.
- **S7** · *Engineering Intelligence*, slides 17–21. Traceability analogy. Foundry capabilities on slide 21 are identified as in development.

### Additional design evidence for revision 1.1

- **R1** · [COMSOL MCP Verifier](https://github.com/yushi-zhou/COMSOL-MCP-verifier). Independent open-source implementation illustrating model inspection, bound measurements and stale-result checks. It is separate from the vendor. Only the deterministic inspection concept applies here.
- **R2** · [SimScale and Nominal, heat exchanger design and test demonstration](https://www.simscale.com/press/simscale-nominal-agentic-design/), November 2026. Multiple requirements expose trade-offs. This release needs ordinary criteria and stored evidence only.
- **R3** · [GeoFEM-Bench](https://arxiv.org/abs/2612.09252) and [exact restatements of structural optimization benchmarks](https://arxiv.org/abs/2612.08264), December 2026 preprints. Different reference types and equivalent redefinitions motivate tests. Neither establishes performance for ThermalFEA.
