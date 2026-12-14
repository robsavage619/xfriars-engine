# Within-bullpen slope, game state controlled

## Why

The within-bullpen test (`lab-usage-within`) found a positive slope in all four windows with team and series context removed. The one caveat that decides what it means is selection: managers bring weaker relievers into blowouts and stronger ones into close late innings, so a pitcher's predicted quality can correlate with the state he enters in, and runs per out depend on that state. This change controls for the state each reliever entered in and reports how much of the slope survives.

## What Changes

- **Entry state per appearance** read from the first event of each reliever in each game: fielding team's lead, inning, outs and whether runners were on.
- **State benchmark**: the league reliever run rate per out in each entry state, fit on the seasons before the test season only. The outcome is each appearance's actual run rate per out minus the benchmark for the state he entered in.
- **Appearance-level slope** with a fixed effect per team-series, a bootstrap over series, and two versions on the same appearances: raw (state ignored) and state controlled. The report states how much of the raw slope the control removes.
- **Windows** as before: 2005 to 2009 primary, 2010 to 2014, 2015 to 2019 and 2023 to 2025 second looks, all already scored on the game-level slope.
- Read only on the database, no model call, no change to any earlier module.

## Impact

One new loader in `study/calibration_table.py` (the allowlisted reader), one run function and a fourth `--attribution state` choice in `study/usage_model.py`. The state control is observable game state only. It cannot see injuries, fatigue, platoon matchups or a manager's private read, and it says so on every result.
