# M2 · Verify a thermal solution (v1.0.0)

- Use the solver's native convergence flags (`verify_run`).
- For steady cases, generation plus signed external heat must equal zero. For transient
  cases, net heat input must equal the change in stored energy. The criterion is
  |imbalance| ≤ 1e-6 × throughput, with an absolute floor of 1e-9 W near zero throughput.
  Internal contact transfers cancel globally.
- Check stream energy against m·cp·ΔT (constant properties) or the enthalpy change.
- Assess the heat paths, expected bounds and the requested quantity independently, using
  `check_reference` where a reference applies.
- To claim a demonstrated spatial trend, use at least three systematically refined levels,
  and record the element counts. For a time-accuracy claim, refine time independently of
  space. Compare the same quantity, location and time at each level.
- The sequence verdict requires monotone, contracting differences, and both the last
  difference and the extrapolated remainder must be within the agreed tolerance. Oscillation,
  stagnation or a moving peak gives an unresolved verdict, reported with its data.
- Keep solver convergence, mesh sensitivity, analytical agreement and empirical validation
  as separate findings. A converged solve is never an engineering acceptance.
