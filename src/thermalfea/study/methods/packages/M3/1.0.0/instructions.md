# M3 · Counterflow cooler and threshold study (v1.0.0)

**Reference.** Start from the `oil_cooler` template and the constant films. Check the
nominal case with `check_reference` (`counterflow_entu`). It computes the capacity rates,
the cylindrical film and wall resistances, UA, NTU and the counterflow effectiveness from the
inputs only, and handles the equal-capacity limit. Correlation runs need regime, property
range and diameter-ratio applicability checks.

**Threshold search** (e.g. oil outlet ≤ 325 K):

1. Evaluate both endpoints, the baseline and interior samples, and record the residuals
   (observed − limit) with units.
2. Detect sign changes, invalid or failed intervals and contrary trends. Never interpolate
   across a failed sample.
3. Refine each relevant crossing within the attempt budget, using solved points only.
4. Report the largest demonstrated feasible point and the adjacent infeasible point, the
   monotonicity assumption and the sampled coverage.
5. If every sample passes, or every sample fails, report the observed domain and the
   unresolved bounds. Report several feasible intervals separately.
6. Qualify any threshold within numerical uncertainty. Treat film uncertainty (for example
   0.8 × h_oil) as a separate scenario.

**Limitation.** The streams are quasi-steady 1-D models with no transport delay and no fluid
storage. Questions about the arrival time of a fluid temperature front are outside the
formulation, and a smaller time step cannot supply the missing physics (see M4).
