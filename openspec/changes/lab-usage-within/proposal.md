# Within-bullpen information test

## Why

The responsible-attribution run (`lab-usage-responsible`) ended `inconclusive` in all three windows. The slope of actual on predicted runs was strongly positive (3.5 to 4.6), yet the real rates never beat a placebo that shuffles rates among the pitchers of the same team's bullpen. The likely reason is that the slope picks up team and park context, which the within-team shuffle keeps. That reading is untested, and the league-wide decision gap in that run overstated what swapping outs inside one bullpen can change. The question a bullpen decision actually asks is about who pitches within a given bullpen.

## What Changes

- **Within-series slope**: a game-level regression of actual run rate on predicted rate deviation, with a fixed effect for each team-series so team, park and opponent context drop out. Standard errors come from a bootstrap over series.
- **Within-bullpen decision gap**: runs saved by moving three outs between a 10th and a 90th percentile reliever measured among pitchers who share a bullpen in the same series, not league-wide.
- **Ceiling stated before scoring**: even perfectly calibrated rates (slope 1) can only save the within-bullpen gap per swap. That number is reported first, so a threshold above it is visible as unreachable.
- **Fresh primary window** 2005 to 2009, never scored. 2010 to 2014, 2015 to 2019 and 2023 to 2025 are second looks.
- No model call, no database write, no change to any earlier module's behavior.

## Impact

Adds `run_within` and helpers to `study/usage_model.py` and a third `--attribution within` choice. Reuses the responsible-run fits unchanged. Result vocabulary stays honest about selection: relievers are used by game state, so a positive slope is an association, not proof that assigning a better reliever would save runs.
