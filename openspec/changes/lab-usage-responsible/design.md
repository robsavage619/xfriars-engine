# Design

## Claim and limits

Conditional on realized usage, do shrunk responsible-run rates predict series bullpen runs, and how large is the implied effect of reassigning three outs between a strong and a weak reliever? It does not test other information sources, leverage or availability.

## Attribution

- Mound runs (attempt 1): `EVENT_RUNS_CT` credited to `PIT_ID`.
- Responsible runs: per event, the batter's run (`BAT_DEST_ID` from 4 to 6) goes to `RESP_PIT_ID`, and each runner's run (`RUNn_DEST_ID` from 4 to 6) goes to `RUNn_RESP_PIT_ID`. Aggregated per game and pitcher.
- Sanity gate before any score: for every loaded season, total responsible runs equal total `EVENT_RUNS_CT` within 0.1 percent, or the run aborts. This catches a wrong destination code or a column that means something else.
- Relative quality: for pitcher i, `q_i = shrunk responsible rate / league responsible rate`. Predicted mean runs for a game is `L_mound * sum(q_i * outs_i)`, where `L_mound` is the league mound rate. The target stays mound runs, so a starter's inherited runner scoring on the bullpen's watch is in the target but not in any reliever's rate. Using the ratio keeps the levels comparable.
- Shrinkage: `q_i = (R_i + k*Lr) / (O_i + k) / Lr` with decayed sums, half-life 2 seasons, prior k.

## Arms

All as in `lab-usage-model` (own shock fit on the prior season, same series and draws, same CRPS), plus:

- `resp_k600` (primary), its `placebo` (permuted q among the series' pitchers), `mound_k600`, and the `league` arm. `resp_k150` is reported as a reference to compare against attempt 1 on the new window. Only `resp_k600` sets the label; the others are reported with the multiplicity named, not used for a claim.
- Fatigue is dropped: it added nothing in either window.

## Decision-sized measure (fixed before scoring)

- Per series unit: `x` = predicted mean runs of `resp_k600` minus the `league` arm's, before shock. `y` = actual series bullpen runs minus the `league` arm's mean.
- `b` = least squares slope of `y` on `x` with an intercept. b = 1 means the predicted differences show up one for one, b = 0 means they do not. Bootstrap interval over units, 2000 resamples, seeded.
- `D` = runs saved by moving three outs from a 10th percentile reliever to a 90th percentile reliever, using the test season's fit `q_i` among relievers with at least 150 weighted outs: `3 * L_mound * (q_p90 - q_p10)`.
- Estimated effect `b * D` with its interval (the slope interval scaled by D).
- `decision_threshold` = 0.05 runs per three-out reassignment (about half a percent of a win at 10 runs per win), written to the manifest before scoring. Rob can change it before scoring; after scoring it cannot.

## Labels

- `information_detected`: slope interval lower bound above 0 and `resp_k600` beats `placebo` with the interval below 0 on CRPS.
- `no_decision_sized_information`: slope interval includes 0 or lies above and the upper bound of `b * D` is below `decision_threshold`.
- `inconclusive`: otherwise.
- A label needs the primary window and the same direction in each second look. Windows that disagree are reported as `inconclusive`.

## Protocol

Primary test 2010 to 2014 fit on the 8 seasons before each (2002 to 2013), per season 400 series, seed and name fixed in the manifest. Second looks 2015 to 2019 and 2023 to 2025, flagged `second_look`. `prior_exposure` lists them as scored by `usage-model` v1. Ledger as before: one line per run, changed manifest under an existing name refused. A change of k, half-life or threshold is a new name.
