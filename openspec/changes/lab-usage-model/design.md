# Design for the usage-conditional model

## Claim and its limits

Conditional on the pitchers who actually threw each out of a series, do decayed, shrunk per-pitcher run rates predict series bullpen runs better than the league rate on the same outs, with dispersion handled equally? It does not say whether a different choice of pitchers would have done better, and it says nothing about who was available.

## Data

`retrosheet_events` and `retrosheet_game_logs`, gate window 1908 to 2025, through the existing `load_lines` and `find_units` (series of 2 to 4 games, one unit per fielding team, starter excluded, runs credited to the pitcher on the mound). Unit input: for each game, each bullpen pitcher's outs. Retrosheet IDs, no crosswalk.

## Rolling origin protocol (frozen in the manifest)

- Test seasons 2015 to 2019. For test season T the fit seasons are T-8 to T-1 (2020 skipped, so 2021 fits on 2013 to 2019 plus 2020 excluded; the window slides over it). The shock season is T-1: rates for the shock fit use T-8 to T-2.
- 2023 to 2025 is not the primary test. It was scored once under attempt 1 and its seasons were validation in the diagnosis. It runs as a labeled second look (`confirmation`) after the primary verdict is written, and the report says so.
- 2018 to 2019 were validation seasons in the diagnosis of a different model. This is disclosed in the manifest as `prior_exposure`.
- N series per test season (default 400, 2000 total) by SHA-256 of `seed/series_id`, lowest first. `seed` required and recorded. Draws default 1000.
- Constants fixed before any score and never tuned on test: decay half-life 2 seasons, prior outs k 150 (decayed outs), fatigue buckets 0, 1, 2, 3 or more consecutive days with cells under 500 outs falling back to 1.0.

## Arms

All arms predict series runs as a sum over games of Poisson(mean) with mean `sum over pitchers (rate_i * outs_ig * f) * shock_g`, shock lognormal with mean 1.

- `league`: rate_i = L for everyone, f = 1.
- `pitcher`: rate_i = `(R_i + k*L) / (O_i + k)` over decayed fit-season runs and outs, f = 1. No leverage term, because attempt 1 showed it biased the mean.
- `pitcher_fatigue`: as `pitcher`, f = the fatigue multiplier for the pitcher's consecutive days before that game.
- `placebo`: the `pitcher` rates permuted among the series' pitchers by a seeded shuffle (same multiset, wrong people).

Each arm's shock sd is fit by method of moments on residuals of that arm's own predictions on the shock season, with rates fit before the shock season. In-sample residuals are never used.

## Verdict

Per series the score is CRPS. For each of `pitcher` and `pitcher_fatigue` against `league`, the paired mean difference (negative is better) and a 95 percent bootstrap interval (seed recorded, 2000 resamples).

- `meaningful_gain`: 2 percent of the league arm's mean CRPS, written to the manifest before scoring.
- `detectable`: 2.8 times the bootstrap standard error of the paired difference, the smallest true gain detected with 80 percent power at 5 percent. Reported with every verdict.
- Labels: `improved` (upper bound below 0), `worse` (lower bound above 0), `no_detectable_effect` (interval spans 0 and `detectable` is at most `meaningful_gain`), `inconclusive` (interval spans 0 and `detectable` exceeds `meaningful_gain`). A result is `improved` only if `pitcher` also beats `placebo` with its interval below 0. Otherwise the label is `placebo_not_beaten`.
- Reported per test season too, so a pooled result that one era drives is visible. No claim is made from a single season.

## Boundaries and logging

Each scoring run appends one JSON line to the same ledger family (`kind: usage_model`, manifest SHA-256, labels, intervals, `detectable`). A parameter change is a new manifest and a new line. The 2023 to 2025 confirmation is one scoring run and appears as a second look in its ledger line. Leak checks are tested: nothing on or after a series start date feeds rates, fatigue or shock for that series; outcomes of test seasons never change a fit.
