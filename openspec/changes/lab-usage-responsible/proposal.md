# Usage model, responsible-pitcher attribution

## Why

The usage-conditional model (`lab-usage-model`) charged every run to the pitcher on the mound. The referee's review of its null named three gaps: that attribution penalizes relievers who enter with runners on, that the real-rate edge over shuffled rates alongside a loss to the league rate points to too little shrinkage, and that the 2 percent CRPS threshold was never tied to what a real reassignment changes. This change closes those gaps in one new pre-registered attempt, on seasons never scored, and reports the answer in runs per decision.

## What Changes

- **Responsible-pitcher runs**: rates use runs charged to the pitcher responsible for each runner (`RESP_PIT_ID` for the batter, `RUN1/2/3_RESP_PIT_ID` for runners, scored when the destination is 4 to 6). Targets stay the same: runs scored while the bullpen is on the mound, so scores are comparable with attempt 1.
- **Stronger prior**: k = 600 decayed outs as the primary, fixed before scoring. A mound-attribution arm at the same k isolates attribution from shrinkage.
- **Decision-sized measure**: a calibration slope (do predicted rate differences show up in actual runs, one for one?) turned into runs per three-out reassignment between a 90th and a 10th percentile reliever, compared with a threshold fixed before scoring.
- **Fresh primary window**: 2010 to 2014, never scored by any model here. 2015 to 2019 and 2023 to 2025 are reported as second looks.
- Read only on the database, no model call, no change to the simulator or calibrate.

## Impact

Extends `study/usage_model.py` and one loader in `study/calibration_table.py` (the allowlisted reader of raw history). Same CLI verb with a new `--attribution` choice and a new manifest name. A result of no decision-sized information, or an inconclusive one, ends the run-history line cleanly.
