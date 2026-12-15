# Specification 01 implementation plan

**FROZEN 14 December 2026 · M0–M8 + CR-01–CR-07 complete (awaiting §9 owner acceptance).**
All approved milestones M1–M8 and code-review closeout fixes (`b464734` → `ed387be` → `f4fc756`)
are implemented, verified (`3,125 passed, 0 failed, 0 skipped`, `ruff` clean, guide in sync),
and frozen for independent owner acceptance testing via
[docs/spec01-owner-acceptance-guide.html](docs/spec01-owner-acceptance-guide.html). Full
traceability, desktop documentation, subagent logs, and new-agent pickup contracts live in
[docs/requirements-traceability.md](docs/requirements-traceability.md),
[docs/associative-engineering-guide.md](docs/associative-engineering-guide.md),
[docs/subagent-log.md](docs/subagent-log.md), and [docs/CONTINUE.md](docs/CONTINUE.md).
The governing [v1.1 specification](01-ThermalFEA-Associative-Engineering-v1.1.md) is preserved
in the repository. Baseline commit before Spec 01: `4481d198245f3a71bfb699f45eb390b0cc214752`.

Deliver an offline desktop and Python application. Preserve the CLI, planar and
axisymmetric steady and transient analyses, all four elements, current materials, loads,
conformal contact, streams, networks, restarts and exports. Exclude Specification 02,
production 3D, new interface physics and the other exclusions in §1. The older
`docs/AGENTIC_DESIGN.md` roadmap does not govern this work.

## Owner decisions · 14 December 2026

1. **Unequal thickness at a planar interface (F04, F12, F24).** With the §8 slabs at
   0.1 m in-plane height, equal 0.1 m thickness and 1,000 W/(m²·K), the baseline returns
   333.333333 W in either construction order. Doubling only the cold-side thickness
   gives 400 W with the hot domain first and 500 W with the cold domain first.
   The compiler uses the lower surface tag's parent thickness for both sides of the
   contact integral. The respective contact resistances are 0.1 and 0.05 K/W. Both
   solutions conserve energy. Neither tag order establishes a physical contact area.

   Show both areas, flag unequal thickness even for continuity,
   preserve the existing continuous weak form and block new or strict finite-contact
   solves without a common measure. For migrated contacts, preserve ordinary-mode
   reproducibility with a prominent warning showing the actual parent, area and
   order dependence. Carry this legacy status through save/reload until the interface
   is redefined. Do not infer overlap, choose the smaller thickness or change assembly.
2. **Coincident geometry (F03, F11, T02).** The builder always fragments all surfaces.
   A baseline probe with two identical rectangles produced one domain owned by both
   operations. Final topology alone cannot explain whether disconnected inputs were
   intentional. Preserve the conformal default. Expose pre-fragment entities and changes
   in the inspection path, test coincident but topologically distinct sides there, then
   explicitly report unexpected merges after fragmentation. Use independent connectivity
   fixtures as additional checks. Never infer a link from distance. Block incompatible
   ownership or an instruction to keep a merged pair separate, with the original inputs
   available for repair. This interpretation covers inspection and diagnosis. Retaining
   coincident disconnected bodies through meshing would require a distinct meshing
   policy.
3. **Conflicting temperatures (F14–15, T07).** Validation already rejects two fixed
   temperatures on one curve. At shared nodes the compiled problem gives the later
   constraint precedence and warns on differing values. Preserve existing checks and
   ordinary precedence for intersecting edges. Identify the actual conflicting DOFs,
   time, contributors and winner. Block unresolved conflicts under strict policy.
   Preserve additive fluxes and films. Do not change the constraint algorithm.

## Existing architecture and intended changes

Paths below are relative to `src/thermalfea/`. Keep one serializable model, one CAD
kernel and one solver. Separate authored definitions, the resolved case for one build
and immutable evidence from one run. This limits migration and lets a draft survive a
failed build. It costs an explicit resolution step and a stored mapping per run.

### Model, references and files

- `model/model.py` currently displays each region as a part. Introduce flat parts with
  independent domain selections. A region keeps its material, orientation, thickness and
  target, with a reference to its part. Check ownership, containment, uncovered domains
  and overlap before execution. Permit empty drafts. Do not duplicate the geometry.
- Extend the dataclasses and `model/serialize.py` with a versioned schema 2. Use durable
  IDs scoped to a document, including for assignments, interactions, streams, parameters
  and requests. Use deterministic IDs for migration from the original document and
  record kind and position, independent of path. Persist once assigned. On duplication
  allocate new IDs and remap internal links in two passes. Preserve external links and
  report any that cannot be satisfied. Configuration overlays retain base IDs.
- Keep existing constructor order, selection-name calls and the reserved `all` behavior.
  Normalize script-created objects at API boundaries. Use one reference traversal
  extending `model/selections.selection_refs` for users, rename, duplication, deletion
  and reassignment. Resolve legacy names only when unique. Generate compatible lookup
  keys for materialization from ID references. Never maintain two independently editable
  sources for a binding.
- Add a pure 1→2 migration in `model/migrations.py`. Keep each region, original selection,
  disjoint grouping and exact prior `part_name`, including duplicate labels. Keep
  uncertain fingerprints for repair and unknown classifications unknown. No invented
  reviews, material sources or insulation. Read old files without writing, reject newer
  versions, save to a sibling temporary file and atomically replace on success. Test
  relative import and restart paths, Save As, failed replacement and legacy scripts.
  Update version assertions alongside explicit frozen schema-1 fixtures and future-version
  rejection tests. Keep HDF5 versioning independent of the model schema.

### Geometry, selection and measures

- Extend `geometry/builder.py` and `BuiltGeometry` with a read-only topology snapshot.
  Capture Boolean maps, contributors, adjacency and owner-side orientation while the
  Gmsh session is valid. Record build identity separately from the process-local serial.
  Return type, bounds, centroid, measures and supported normal/tangent queries, including
  explicit unknowns. Never use display polylines to prove coverage.
- Today `BuildContext.reidentify` can take the first matching signature, and
  `selections.resolve` minimizes distance then tag independently per fingerprint.
  Retain candidate evidence before either tie-break. Require justified one-to-one matches
  for explicit members, using lineage, geometry and neighbors. Report change, split,
  merge, ambiguity or loss against the last accepted build. Never overwrite the authored
  target on failure. A rule may accept a split only after proving complete coverage
  and every required expectation. Report conflicting classifications on a merge.
- Use a small typed expression tree and dependency traversal in `model/`. Resolve
  effective parameters first, then geometric facts, part membership, attribute targets
  and recipes in dependency order. Show the full cycle path, including self-assigned
  attributes. Track source, scope and review separately from measured facts and case
  values. Support the predicates, set algebra, named corrections and expectations in
  F06–09. Scope tolerances by physical dimension and frame. Account for kernel bounds
  padding with exact straight-edge extents, test scale sensitivity and return unknown
  when a required extent cannot be certified.
- One resolution record feeds preview, validation, meshing, compilation and requests.
  Include old/new members, reasons, owners, sides, counts, measures, users and repair
  options. Map to elements, facets and nodes on that case. Deduplicate sets. Keep path
  and inlet order separate and verify continuity, coverage and direction against
  `flow/stream.py`. Preserve script calls without `built` on compatible legacy meshes.
  Never let that shortcut certify an unresolved mandatory fact.
- Compute geometry measures per owner. In planar models integrate thickness over
  boundary length or domain area. For a full revolution use kernel measure times
  2π times the corresponding radial centroid, the first-moment identity for x = r.
  Separately integrate FE support with `physics/batches.py` and `kernel.gfactor`.
  Label both bases and units. Report a zero-area axis, reject invalid total loads,
  and keep unassigned thickness unknown. Check physical expectations after region
  resolution to avoid a circular dependency on thickness.

### Audit, physical treatment and independent readback

- Extend `model/validate.Issue` with stage, stable subject IDs, units, observed and
  expected values, severity and correction. Report incomplete drafts, pending mesh
  checks, warnings and execution errors distinctly. Strict templates require classified
  positive-area exteriors and reviewed cross-part continuity. Scope justified exceptions
  to the affected revision. A review cannot turn a missing mandatory fact into a pass.
- Build the interface inventory from actual adjacency. Distinguish partitions, cross-part
  continuity, supported two-owner contacts and unsupported candidates. Validate owner
  pairs per member, duplicate coverage, positive finite conductance including time/space
  evaluations, and unsupported treatments. Track explicit insulation, symmetry, natural
  zero flux, stream ownership, additive contributors and conflicts by part and globally.
  Count union support once. Extend the global temperature-reference check to connected
  thermal components, confirming effective anchors after compilation.
- Preserve `solver/compile.py`, registered factories, `DofMap`, vectorized quadrature,
  Newton iteration, transient integration, stream coupling and the network provider.
  Always split from the unsplit base mesh. Map the actual parent and partner on each
  contact facet to named A and B. Accumulate directional transfers per oriented facet
  group before summing, since one sign applied to a mixed aggregate can be wrong.
  Retain legacy raw heat results. Heat into a solid is positive. A positive A→B transfer
  leaves A and enters B, so it cancels globally. Check separate outer reactions and
  each body balance independently.
- **F25 needs three independent observations.** Compare declared expectations to
  resolved geometry, mapped mesh support and actual compiled data. Read effective
  regions, material properties, facet connectivity, physical coordinates, constraints,
  active terms, stream cell order/inlet and split DOFs through narrow read-only
  diagnostic views. Compare support to an independent owner/location predicate even
  when areas match. Integrate W from the active load, distinguish W/m² and W/m³,
  inspect film law and environment before solving and report actual heat afterward.
  Record unavailable diagnostics explicitly. Block strict mismatches before execution.
  Test both wrong selection and corrupted facet mapping. Energy closure alone cannot
  detect those faults.

### Editing, configurations and results

- Expose typed operations through `api.py` with Qt-free services. Adapt
  `gui/document.py` snapshots for grouped preview, validation, cancel and one undo
  step with a revision check. Keep value edits and Update/Revert for target changes
  per C1. Revise C9/C13 and `model/vocabulary.py` to distinguish a part from its
  domains and analysis regions. Reuse tree addresses, forms, issue navigation and
  `SceneView` highlights. Show draft, unresolved, stale and historical states.
- `GmshSession.fresh_model` clears the previous kernel model. Serialize kernel work.
  Keep preview builds isolated when needed. On failure or cancellation that displaced
  the current build, replay the last valid inputs, rebind the new serial and confirm
  mappings before reuse. If replay fails, preserve the draft and mark products stale.
  Verify recovery by meshing again. Check document, revision and job identity on
  completion and before publishing any output. Use unique working paths so even a
  discarded worker cannot overwrite an active file.
- Move dependency classification out of Qt, retain the canonical complete model hash
  for provenance and compare effective inputs per stage for reuse. Rebuild conservatively
  on uncertain dependencies. Exercise every §4 row with call counts.

| Edit | Earliest required work |
|---|---|
| Part label or K/°C display | Refresh presentation. Retain run and solution. |
| Conductance only | Recompile and solve with compatible base mesh. |
| Contact added or removed | Recompute split topology and DOFs from base mesh, then solve. |
| Part membership or attribute | Resolve affected uses, remesh for changed mesh controls, recompile for changed physics. |
| Diameter | Rebuild and show area difference, refresh paths and hydraulics, remesh and solve. |
| Request or limit | Reevaluate stored evidence. Identify any missing field or time that requires a new run. |

- Reuse `core/units.py` conversions with a restricted dimension checker for arithmetic,
  π and integer powers. Distinguish absolute and differential temperatures. Check ranges,
  finite values, domains, cycles and typed bindings on a copy. Keep saved parameter
  arithmetic separate from existing spatial and time functions. A configuration overlays
  inputs, material choices, activation, settings and outputs. Compare effective values,
  materialize a standalone case and package or identify external dependencies. Pin
  template version and input contract. Instantiate an independent editable copy.
- Preserve `Results`, HDF5 mesh, fields, reactions, streams and term data. Use a versioned
  per-run manifest with resolved case, configuration/template revisions, input hashes,
  package/mesher versions, issues, status, observed assignments, mapping and artifact
  hashes. Store large mappings as arrays. Archive earlier results before replacement.
  Preserve existing restart compatibility and append semantics while retaining prior
  snapshots and step ranges when loads change. Keep partial results partial and allow
  older HDF5 files to open with unknown associations.
- Keep saved displays separate from engineering requests. Evaluate extrema with location,
  weighted means by facet integration, supported rates, streams, contact and energy from
  the run's own mesh and recorded sides. State method, sign, units, time and aggregation.
  Reject unsupported subsets and substituted evidence. Evaluate versioned criteria before
  rounding. Preserve individual outcomes, signed margins and prior verdicts. Distinguish
  analytical, published, measured, calibrated and regression references and shared inputs.
  For upper bounds report limit minus observed, reversing the difference for lower
  bounds. Keep strict and inclusive comparisons distinct, require an absolute tolerance
  near zero and evaluate compatible units. Report passed, failed, indeterminate or
  unavailable per criterion. Keep failures visible alongside gaps, separate optional
  findings and require a nonempty set of required passes for overall success. An empty
  required set remains unevaluated.

### 3D readiness

V-37 exercises a test-registered tetrahedron through the kernel, including facet integration.
The geometry builder, structured mesh, edge keys, path tools, picking and vocabulary remain
2D-specific. Keep those limitations explicit. Define domain and boundary roles by dimension,
side by incidence with a domain, geometric quantities by dimension and physical measures by
analysis type. Keep coordinates and connectivity variable length and normals local to a side.
Retain V-37 and add dimension-independent topology tests. A production 3D importer, mesher,
contact path and renderer would need their own verification.

## Milestones and handoffs

Each milestone delivers a headless test first, then the corresponding desktop operation
where applicable. [C] is primary engineering, [B] bounded implementation or test work
against reviewed contracts and [A] mechanical documentation or fixtures. These are
routing recommendations. Consult the [activity log](docs/subagent-log.md) before
delegating. The primary integrates shared files, verifies each contribution and runs
the complete check at milestone boundaries.

```mermaid
flowchart LR
  M0[Assessment and approval] --> M1[Identity and edits]
  M1 -->|IDs and snapshots| M2[Topology and measures]
  M1 -->|typed targets| M3[Parameters and cases]
  M2 -->|build facts| M4[Recipes and mappings]
  M3 -->|effective inputs| M4
  M4 -->|resolved case| M5[Audit and readback]
  M5 -->|observed support| M6[Runs and criteria]
  M6 -->|evidence contract| M7[Templates and studies]
  M7 --> M8[Release review]
```

| Stage | Work and handoff | Demonstration required to exit |
|---|---|---|
| M0 | [C] Review baseline and decisions. [B] Desktop and fixture surveys. | Owner approves plan and engineering policies. |
| M1 | [C] Freeze schema fixtures, ID/reference rules, migration, atomic save, revision and invalidation contracts in model/API. [B] Part tree and grouped edit tests. | Open legacy models twice, create and duplicate a multi-region part, preserve drafts and undo. T01/T02/T08 foundations. |
| M2 | [C] Builder lineage, owner-side measures, recovery and ambiguity. [B] Topology inspection and overlay tests. | Inspect shared, disconnected and zero-area sides, report split/merge and remesh after failure. T02–04/T08. |
| M3 | [C] Dimensions, bindings and configuration materialization in model services. [B] Editor and isolation tests. | Compare overrides, reject invalid inputs without mutation. T05/T10 foundations. |
| M4 | [C] Attribute and recipe resolution, expectations and mesh/path mapping. [B] Selection editor, preview and correction persistence. | Split and repair cooler, verify full support and ordered streams, distribute total power once. T03–05. |
| M5 | [C] Validation, contact signs, compiled observations and strict checks. [B] Interface, issue and comparison views. | Audit closure, demonstrate independent slab balances, catch both symmetric heater faults. T06/T07/T11. |
| M6 | [C] Run storage, worker publication, restart history, requests and verdicts. [B] Results UI and parity tests. | Inspect a past run after remesh, query transient steps, change criteria with zero solves. T01/T08/T09/T12. |
| M7 | [C] Template contract and reference comparisons. [B] Template UI, isolated batch script and failure rows. [A] Walkthrough. | Reproduce cooler and closure from desktop and Python, including negative cases, CLI and exports. Complete T01–T12. |
| M8 | [C] Independent review, regression, performance, package and evidence review. [A] Verify published instructions. | Deliver §9 review package, residual gaps and version record. Stop for owner acceptance. |

M2 and M3 may proceed concurrently after M1 freezes their interfaces. Keep geometry
and parameter edits in separate modules. Queue shared serializer, API and GUI shell
changes with the primary. Avoid a general CAD constraint system, database, second
solver or new runtime dependency. Escalate any change in physical interpretation,
compatibility, scope or significant dependency before implementing it.

## Verification discipline

Follow [theory](docs/theory.md) and [existing tolerances](docs/verification.md). Run the
full suite with the pinned Gmsh, preserve independent legacy builders and keep held
physics out of scope. Track actual observed values and skips separately from plans.
Add fault injection for stale builds, wrong support, failed saves and incomplete runs.
Profile selection resolution, preview and mapping on increasing entity counts, avoid
per-element Python loops, compare with baseline on the same machine and retain the
100,000-node performance gate. At release rebuild the frozen package from the tested
revision, run its smoke tests, validate guide synchronization and repeat the documented
workflows from a clean checkout. Update all four continuity documents at each handoff.
