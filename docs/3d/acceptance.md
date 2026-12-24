# 3D acceptance map

3D is an interface increment for the two-dimensional Workbench. This page says which test proves
which requirement, and which 3C clauses the redesign touches. The owner decides on acceptance.

Drivers named `wb3d/…` and `wb3c/…` are in [tests/browser](../../tests/browser). They run at
1366 x 768 and 1920 x 1080 with real local workers. The assistant in them is the offline scripted
one: it shows orchestration and permissions, not the quality of a live model.

## Release checks

| ID | Proof |
|---|---|
| A1 | `wb3d/visual.mjs` photographs the same states of the old and the new checkout. `wb3d/accept.mjs`, section `layout`: icons, rows, right-aligned values, long names, keyboard focus, resize, reset, no overflow |
| A2 | `accept.mjs`, sections `drawings` (drilled contact, crowded 120 x 1 mm strip, signs, units, zoom, coincident conditions, selection both ways) and `lost` (missing target, repair by the owner) |
| A3 | `wb3d/rules.mjs` (radius, scope, owner sets, Review). `accept.mjs`, section `definitions`: rule in words against the stored rule, technical details, explicit and empty selections, unfinished text kept. `tests/spec02/test_workbench_3d.py`: rules, partial descriptions, states |
| A4 | `accept.mjs`, sections `results` (100 mm run beside a 75 mm model, probe outside, measurements before and after a display change) and `fields` (nodal and per element, extrema, uniform field, image files). `numbers.json` of `visual.mjs` equal in both checkouts |
| A5 | `accept.mjs`, sections `evidence` and `groups`; `wb3c/ledger_correction.mjs`: shortened and extra histories, recovery, used-up limits, timeout charge, preserved stop, old plan refused, incomplete group refused, portable copy. A preserved stop, an old plan and the portable copy are proved by `tests/spec02/test_workbench_3c_correction.py` |
| A6 | `wb3c/walkthrough.mjs` (owner scenario), `ledger_plate.mjs` (plate benchmark, comparison order and access), `runner_zip.mjs`, `ledger_files.mjs` (imports leave the source unchanged), the full Python and Node suites |

A passing check does not show that a picture is legible. The screenshots were opened and read as well.

## Affected 3C clauses

The meaning of each check is unchanged. The last column names the selector or text that changed.

| Requirement | 3C rows | 3C driver | 3D check | Change in the 3C check |
|---|---|---|---|---|
| UI-01 Explorer | C01.1, C02.3, C03.2, UX-01 | `ledger_physics`, `ledger_geometry_2` | `layout` | A node is also found by its stored name, because "all" is shown as "All surfaces" |
| UI-01 Drawing | C05.4, C06 to C06.4, C38.3 | `ledger_geometry_3` | `drawings` | Picture check, see below |
| UI-03, UI-04 Properties | C01.2 to C01.7, C13 to C13.8, C14, C24 to C27, N09 | `ledger_physics`, `ledger_geometry_2` | `definitions`, `lost` | C01.7 looks for "Error:" and an SVG mark, not the character ✖ |
| UI-02 Results | C23.1, C33 to C33.7, C38.3, C40 | `ledger_mesh`, `ledger_results`, `ledger_exports`, `ledger_clauses` | `results`, `fields` | Banded is a choice of two, not a checkbox. The title reads "… · r1 · Historical" |
| UI-05, UI-06 Symbols | C06.2, C06.3, C25.7, C27 | `ledger_geometry_3` | `layout`, `drawings` | None |
| Stored steps (R1) | C36, C31.1 | `ledger_correction` | `evidence` | None |
| Limits (R2) | C32.2 | `ledger_correction` | `evidence` | Durations read "30 min 1,800 s" |
| Load groups (R3) | C26 | `ledger_correction` | `groups` | None |

**Picture check of C38.3.** The area check is a smoke check only: at least 0.1 of the pixels differ
from the first pixel (0.2 for a contour). The older floors were 0.2 and 0.25. The area depends on
fit, margins and legend; lighter fills alone do not lower it. The feature checks are in
`wb3c/help_pictures.mjs`. At places taken from the model they look for both part interiors, all five
boundaries, the hot and the cold edge, the condition labels and the part texts. In the contour they
check both ends of the color scale and T = 400 K − 1 K/mm · x read back through that scale. Two
controls paint out the hot edge or the field in the saved picture and keep the margins and legend.
The feature checks fail on them, while the area check still passes. `pictures.json` holds the
measured fractions and sizes.

The ledger keeps 218 PASS and 9 EXCLUDED, and 8 of the PASS rows state a difference from the desktop.

## Correction after the review of `cd2bdb0`

| Item | Reproduced at `cd2bdb0` | Correction | Proof |
|---|---|---|---|
| D1 radius | In the page: an inner wall at R = 10 mm read "at distance from the origin = 10 mm", marked complete | `native_words.rule_words` uses R in an axisymmetric model | `wb3d/rules.mjs`, section `radius`; `test_workbench_3d_correction.py` |
| D2 scope | In the page: two nested rules, one per part, had the same sentence, marked complete | Nested parts, features and differing tolerances are named; a partial sentence says so. Review shows the same words | `rules.mjs`, section `scope`; the same test file; `test_workbench_3d_correction.mjs` |
| D3 owners | In the page: a file whose rule has `owners` alone opened as a study without a model; each model request was refused with an internal error (`KeyError: 'owner'`) | `recipes.py` reads the singular form only when the plural one is absent; an empty set is refused with a reason | `rules.mjs`, section `owners`; the same test file |

Import does not normalize the plural form, so D3 can be reached with a file. The Workbench itself
writes only single owners. Two places that follow the owners of a rule had the same gap: the order of
resolution for one owner given as text, and the check whether a change of a part needs a new mesh
(`invalidation.py`). Both are repaired.

One older 3D test used a part name that two parts shared. The resolver refuses such a rule, so its
sentence is now marked partial. The test has one part of that name and checks that the rule resolves.

## Faults found and repaired at the shared source

Both were present at `99f45fa`.

**Order of runs.** `workbench_compare.results()` listed runs in the order of their random identifiers. The page takes
the last one as the newest. After a second solve, Evaluate could therefore open the older run. The
label named the shown run correctly. The list is now ordered by revision and finish time.
Test: `test_runs_are_listed_oldest_first_whatever_their_identifiers`.

**Element types after a start.** `core/registry.py` said that the built-in element types were loaded
before their import had finished. A second request in that moment was refused with "unknown element
type 'Q4'". The mark is now set after the import. No element or number changed. Test:
`tests/unit/test_registry_threads.py`.
