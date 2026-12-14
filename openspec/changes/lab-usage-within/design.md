# Design

## Claim and limits

Within one team's bullpen over one series, do the games on which shrunk responsible-rate differences favor a pitcher show lower actual run rates? It describes association under realized usage. Managers choose relievers by game state (blowouts get the weaker arms), so even a positive slope may reflect role selection, not skill, and a null may hide a skill effect swamped by noise. Neither is a counterfactual.

## Quantities (all from the existing responsible-run fits, rates in mound-run units)

- Unit: one team's bullpen in one series, as in earlier attempts. Per game g with outs `o_g > 0`: pitchers i with outs `o_ig`.
- `rbar` = outs-weighted mean rate over the whole series for that unit: `sum_ig o_ig * rate_i / sum_g o_g`.
- Predicted deviation `x_g` = `sum_i o_ig * (rate_i - rbar) / o_g`. Actual deviation `y_g` = `runs_g / o_g - rbar`. Weight `o_g`.
- Fixed effect: within each unit, subtract the weighted mean of x and y across its games. Units with fewer than two games with outs are skipped and counted.
- `b` = weighted least squares slope of demeaned y on demeaned x. Interval: 95 percent bootstrap over units, 2000 resamples, seeded.
- `D_within` = `3 * (q90 - q10)` of the pitcher level deviations `rate_i - rbar`, pooled over all pitcher-unit pairs in the test series and weighted by outs. Reported per test season and pooled.

## Ceiling and rule (fixed before scoring)

- Ceiling: `D_within`, reported at the top of the output. If `D_within` is below `decision_threshold` (0.05 runs per three-out swap), the output says so in plain words: no calibration of these rates can reach the threshold.
- `association_detected`: slope interval lower bound above 0.
- `none_detected_bounded`: lower bound at or below 0 and `b_high * D_within` below the threshold.
- `inconclusive`: otherwise.
- `reconcile` applies as before: the primary label stands only if each second look has the same slope direction.

## Arms and fits

Only `resp_k600` (decayed half-life 2 seasons, prior 600 outs), unchanged from the responsible run. No other arms and no CRPS: that comparison already exists and found no gain over the placebo. Rate fits use seasons before the test season, as before.

## Protocol

Primary test 2005 to 2009 (fit on the 8 seasons before each), 400 series per season, seed and name in the manifest. Second looks 2010 to 2014, 2015 to 2019 and 2023 to 2025, flagged `second_look`. `prior_exposure` lists 2010 to 2014, 2015 to 2019 and 2023 to 2025 as scored by earlier attempts on other statistics. A change of k, half-life, threshold or window is a new name and a new ledger line.

## Validation by synthetic worlds

- Context only: rates differ across teams but not within a team's bullpen. Within-series slope near 0, between-series slope positive.
- Real pitcher differences: rates differ within bullpens and actual runs follow them. Slope near 1.
- Adding a constant to every rate of one unit's pitchers leaves the within-series slope unchanged.
