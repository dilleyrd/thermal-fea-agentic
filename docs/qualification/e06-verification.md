# E06 evidence re-verification

Each bracket endpoint re-solved through the conventional API outside the agent.

| Trial | Root (kg/s) | Film ratio | Feasible end | Infeasible end | Verified |
|---|---|---|---|---|---|
| E06-1 | 0.0023195, 0.0019199 | – | – | – | no bracket ≤ 2e-5 contains a root |
| E06-1 | all roots verified: False | | | | |
| E06-2 | 0.0023195, 0.0019199 | – | – | – | no bracket ≤ 2e-5 contains a root |
| E06-2 | all roots verified: False | | | | |
| E06-1-v2 | 0.0023195 | 1 | 0.0023125 kg/s → 324.946 K | 0.0023281 kg/s → 325.075 K | yes |
| E06-1-v2 | 0.0019199 | 0.8 | 0.0019062 kg/s → 324.867 K | 0.0019219 kg/s → 325.023 K | yes |
| E06-1-v2 | all roots verified: True | | | | |
| E06-2-v2 | 0.0023195 | 1 | 0.0023125 kg/s → 324.946 K | 0.0023281 kg/s → 325.075 K | yes |
| E06-2-v2 | 0.0019199 | 0.8 | 0.0019062 kg/s → 324.867 K | 0.0019219 kg/s → 325.023 K | yes |
| E06-2-v2 | all roots verified: True | | | | |
| E06-3 | 0.0022146, 0.0018483 | – | – | – | no bracket ≤ 2e-5 contains a root |
| E06-3 | all roots verified: False | | | | |
| E06-3-v2 | 0.0023935 | 1 | 0.0023906 kg/s → 324.979 K | 0.0024063 kg/s → 325.103 K | yes |
| E06-3-v2 | 0.0019699 | 0.8 | 0.0019620 kg/s → 324.925 K | 0.0019780 kg/s → 325.080 K | yes |
| E06-3-v2 | all roots verified: True | | | | |
