# Subagent Delegation Log

Brief record of tasks delegated to subagents. Full historical details prior to this format
are preserved in git history (`ccd55d9`). Use subagents selectively for isolated tasks when
economical; the primary agent reviews all work directly.

| Task | Model | Outcome | Lesson Learned |
|---|---|---|---|
| `S01-01` Desktop source survey (read-only) | GPT-6 Luna | Accepted with minor fixes | Require repo-relative paths and check adjacent test modules for counterexamples. |
| `S01-02` Fixture & schema survey (read-only) | GPT-6 Luna | Accepted with minor fixes | Explicitly assign binary/HDF5 metadata checks instead of relying on text search alone. |
| `S01-06` `model/cases.py` + unit tests | Gemini Flash | Accepted with minor fix | Strong on well-specified modules; primary review caught dict-form `span` recursion. |
| `S01-07` `post/measurements.py` + unit tests | Gemini Flash | Accepted | Contract-first module + headless tests work cleanly with zero rework. |
| `S01-08` `gui/engineering_tools.py` + GUI tests | Gemini Flash | Accepted with minor fixes | Providing an exact layout/reference widget yields clean Qt code; primary owns app wiring. |
| `S01-09` CR-05 desktop authoring dialogs + tests | Gemini Flash | Accepted | Bounded Qt dialog additions against clear specs pass on the first try. |
| `S02-01` Spec 02 fixture & API survey (read-only) | Claude Sonnet 5.5 | Accepted | Numbered checklists with `path:line` work well for read-only surveys. |
| `S02-02` `gui/study_views.py` StudyDock + tests | Claude Sonnet 5.5 | Accepted with minor fixes | Define boolean semantics and list ordering explicitly in GUI state contracts; verify reported test counts. |
| `S02-03` Independent ε-NTU numerical reference | Claude Sonnet 5.5 | Accepted | Independent first-principles checks with a sealed reading list catch shared mistakes cheaply. |
| `S02-04` Blind evaluator, round 1 | Claude Sonnet 5.5 | Accepted | Keeping evaluator separate from implementer surfaced real harness and protocol defects. |
| `S02-05` Owner walkthrough HTML (`walkthrough.html`) | Claude Sonnet 5.5 | Accepted | Asking docs agents to verify UI labels against source doubles as a usability audit. |
| `S02-06` Blind evaluator, round 2 | Claude Sonnet 5.5 | Accepted | Separate evaluation again surfaced subtle approval-timing and elicitation defects. |
| `S02-07` Blind evaluator, round 3 | Claude Sonnet 5.5 | Accepted | Give evaluators a single scripted command rather than hand-composed launch steps. |
| `S02-08` Independent semantic adjudication (set 3) | Claude Sonnet 5.5 | Accepted | Works reliably when given an explicit rubric; number scanning is a review prompt, not a score. |
| `S02-09` Polygon and circle shapes (`study/build.py`) | Claude Sonnet 5.5 | Accepted | Validated geometry helpers with locked contracts delegate cleanly. |
| `S02-10` Deterministic plotting (`study/plots.py`) | Claude Sonnet 5.5 | Accepted | Isolated pure modules delegate cleanly; primary should still own integration wiring. |
| `S02-11` CR-08–CR-10 deterministic regression tests | Gemini Flash | Accepted | Locking exact authority/tool contracts before delegating tests produced 15/15 passing tests cleanly. |
| `S02-12` Workbench Increment 1 frontend (`web/workbench/*`) | Gemini Flash | Accepted with 1 minor polish | Locking `workbench-snapshot/1` with real exported JSON samples yielded zero-dependency ES modules (`node --check` clean); primary lowered material label width threshold from 72 to 58 px for narrow asymmetric slabs. |
| `S02-13` Workbench Increment 1 backend & HTTP tests (`tests/spec02/test_workbench_export.py`) | Gemini Flash | Accepted | Independent tests immediately caught two real backend bugs in `workbench.py` (stale selections reporting `0.0 m²` instead of `unavailable`, and OCC `1e-7 m` bbox padding in part dimensions); primary fixed both and verified 34/34 passing tests. |
| `S02-14` Workbench Increment 1.1 frontend (`web/workbench/*`, UX-01–UX-12, toggle loop fix) | Gemini Flash | Accepted with minor polish | Fixed `<details open>` toggle render loop, WB-03/04 UI, and all 12 UX refinements; live Chrome inspection verified 0 console errors and full interactivity, and primary applied 5 small CSS/copy polishes. |
| `S02-15` Workbench Increment 1.1 backend regression tests (`tests/spec02/test_workbench_export.py`, WB-01–WB-04) | Gemini Flash | Accepted | Added 5 deterministic regression tests covering nonmutating study reads with spies, workflow/verdict/timeout honesty, suppressed BC priority, starting sample isolation, and calculated resistance/objectives; 10/10 passed, `ruff` clean. |
| `WB2A-01` Offline 2A prototype browser review (`ThermalFEA-Workbench-2A.html`) | Browser subagent (inherited) | Accepted | Verified prototype interactive flows and caught key divergences from BRIEF.md (prototype mutates revision/coverage and replaces Temperature mode, which Increment 2A explicitly forbids). |
| `WB2A-02` Live Increment 2A browser verification (`:8781` samples & `:8782` `.tfea`, `1366×768` / `1920×1080` / `1024×600`) | Browser subagent (inherited) | Accepted; primary fixed 3 visual findings | Exercised full 5-minute walkthrough with 0 console errors; primary inspection of captured screenshots caught `[hidden]` overridden by `.pill`, dual active stepper tabs on asymmetric coverage, and analytical readout appearing on imported `.tfea`, all fixed and re-verified. |
| `WB2A-03` Live WB-09 & WB-10 browser verification (`:8785`, `1366×768`) | Browser subagent (inherited) | Accepted | Verified all 6 historical `Show calculation` link, unit-conversion (`°C`), transition-notice, and asymmetric zero-flux assumption checks live in Chrome with 0 console errors. |
| `WB2B-01` Offline `--live-fixture` browser verification (`:8786`, `1366×768` & `1920×1080`) | Browser subagent (inherited) | Accepted; primary applied 3 UI polishes | Exercised all 6 owner-exercise steps end-to-end with 0 console errors and 22/22 HTTP 200; primary inspected all 4 screenshots and fixed sample-aware starter prompts, non-wrapping unit spans, duplicate `%`, and bubble-anchored scroll. |
| `WB2B2-01` Offline `--live-fixture` 2B.2 browser verification (`:8787`, `1366×768` & `1920×1080`) | Browser subagent (inherited) | Timed out waiting for URL approval (no screenshots captured) | Chrome navigation approval prompt on `127.0.0.1:8787` timed out after 60 s; primary stopped the fixture server, added a localhost HTTP round-trip test for `/markdown.js` + 2B.2 trace payload, and reported live browser layout as unverified. |
