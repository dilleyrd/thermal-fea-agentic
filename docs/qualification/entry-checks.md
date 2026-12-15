# Specification 02 · entry checks (§1)

Run on 2026-12-15 by the primary agent on branch `spec02-agentic` at `38bd994`.
The source and tests there are byte-identical to the authorized foundation `f4fc756`
(`git diff f4fc756 --stat -- src tests examples` is empty).

## Environment

Windows 11 build 26300, Python 3.13.2 (`.venv`), Gmsh 4.15.2, NumPy 2.5.4, SciPy 1.18.1,
PySide6 6.12.0, h5py 3.16.0, pytest 9.2.0, pytest-qt 4.5.0, Ruff 0.17.5.
`anthropic` 2.21.0 was installed afterward for the optional `[agent]` extra. The base suite
does not import it.

## Foundation regression (T01–T12, CR-01–CR-07, all prior tests)

```text
QT_QPA_PLATFORM=offscreen MPLBACKEND=Agg OMP_NUM_THREADS=1
ruff check .                      -> All checks passed!
python -m pytest -p no:faulthandler -q
                                  -> 3125 passed in 171.17s
```

T01–T12 and CR-01–CR-07 are covered by the tests mapped in
[../archive/spec01-requirements-traceability.md](../archive/spec01-requirements-traceability.md).
The primary verified this mapping (survey `S02-01`). Examples:

- `tests/verification/test_spec01_acceptance.py` (T01, T05–T08)
- `tests/unit/test_m5_audit_and_readback.py` (T06, T07, T11)
- `tests/unit/test_m6_*` (T09, T12)
- `tests/unit/test_cr_code_review.py` (CR-01–04, CR-06, CR-07)
- `tests/gui/test_m7_desktop_workflows.py` (CR-05)

All passed in the run above. The 100,000-node transient performance gate took 13.2 s against a
60 s budget.

## Entry contract through the accepted interface

`tests/spec02/test_entry_contract.py` uses `thermalfea.api` only. Result: **5 passed**.

| Row | Demonstration | Result |
|---|---|---|
| F01–F10 | The cooler water wall is identified by owner, exterior and radius, not by tag. After an axial split it resolves to 2 members. `preview_selection` reports owner "Copper Tube", physical area π·D_o·L = 0.0797965 m² (rel 1e-9) and passing expectation checks. | pass |
| F11–F15 | `interface_inventory` gives treatment `contact` with a finite joint and `continuity` without one. The side area is 0.01 m². Removing the insulation makes `coverage_audit` report uncovered exteriors and an implicit zero-flux area of 0.004 m². | pass |
| F16–F19 | An independent cooler case is instantiated from a saved template at D_o = 14 mm. D_h,ann goes from 7.3 to 6.0 mm and the outer area from 0.07979645 to 0.08796459 m². No generated source is edited, and the instances have distinct identities. | pass |
| F25–F26 | A wrong equal-area heater, bound to the right edge of a symmetric block, is blocked before the solve by compiled readback. A two-criterion evaluation is independent of any agent: q_contact = 1000/3 W passes and T_max ≤ 390 K fails, so the overall verdict is `failed`. | pass |
| F20–F24 | A preview is created and cancelled with no effect. After a manual revision the stale preview is rejected. A variant with h_c = 100 is solved and queried on its own mesh: q = 83.333 W, matching the series formula. The baseline reopens unchanged. | pass |

## Gaps and deviations

- No foundation capability is missing for the Specification 02 entry contract.
- `docs/CONTINUE.md` at `38bd994` refers to `docs/spec01-owner-acceptance-guide.html`, which
  is not in the repository. This is a documentation gap only.
- The Windows frozen build in `dist/` was last built at `ed387be`. It is rebuilt during S6.
