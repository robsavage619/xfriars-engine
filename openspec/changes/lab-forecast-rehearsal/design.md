# Design for the forecast rehearsal

## Plan, fixed first

Seasons: 2016 to 2025 without 2020 (nine). A season is refused unless `plate_appearances.check` passes for it, which is the charter's full-coverage condition.

Cutoffs for a season are opening day plus 30 days, plus 60, and so on, while the cutoff plus 30 days is on or before the season's last regular-season game date. The same dates apply to every club. `plan` reads game dates only. The plan's SHA-256 goes in the report and the provenance run, so a rerun can prove the windows did not move.

## Cohort, per cutoff

Hitters with at least 100 plate appearances in the season through the cutoff, all clubs. Never filtered on future plate appearances. A hitter is blocked, for every forecast, when more than 5 percent of his denominator plate appearances are batted balls with no Statcast estimate; blocked hitters are counted by stage.

## Three forecasts, same players and dates

Let `n` be the hitter's wOBA denominator through the cutoff and `r = n / (n + 220)`, matching `detect/angles.py`.
- **Actual:** `r * wOBA + (1 - r) * league wOBA`.
- **Expected:** `r * xwOBA + (1 - r) * league xwOBA`, with `n` and the average taken over plate appearances that have an estimate.
- **League mean:** the league wOBA alone.

League means use denominators summed over hitters with at least 50 plate appearances through the cutoff, computed at the cutoff. Per-appearance xwOBA is Statcast's estimate for a batted ball and the plain wOBA value otherwise (strikeouts, walks, hit by pitch). Nothing from the pitch table that looks forward, such as `*_days_until_next_game`, is read: the module reads only `league_plate_appearances`.

## Score future events only

Outcome is wOBA over plate appearances dated cutoff + 1 through cutoff + 30, as the sum of wOBA values over the sum of denominators. A hitter with no denominator in the window is reported as zero opportunity and is not scored, never given a zero rate. Absolute error per forecast, equal weight per scored hitter-window.

## Summary

For the pair (actual minus expected) and (league mean minus expected), where a positive number means expected did better:
- mean paired difference in wOBA points, over all hitter-windows;
- a 95 percent interval from a bootstrap that resamples hitters (2,000 draws, seed 20261214), because a hitter appears in several windows;
- the same difference weighted by outcome plate appearances;
- by season, with the count of seasons where expected won, and by window, to show shared calendar shocks;
- attrition by stage (eligible, blocked, zero opportunity, scored), the outcome plate appearance distribution, and the smallest effect the interval could detect (2.8 times its standard error).

## Leakage rule

`forecasts` and `outcomes` depend only on rows with `game_date <= cutoff` and `cutoff < game_date <= cutoff + 30` respectively. A test adds rows beyond each bound and asserts nothing changes.

## Out of scope

The scouting-list test, the practical threshold, any registration and the prospective confirmation. This report supplies their inputs.
