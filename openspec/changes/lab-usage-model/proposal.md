# Usage-conditional pitcher model

## Why

Attempt 1 of the series simulator failed against a Poisson benchmark, and the diagnosis (docs/evaluation.md) showed two things: the slot allocation throws away who actually threw each out, and the benchmark was weak. The question "do per-pitcher rates carry information about bullpen runs?" was therefore never asked cleanly. This change asks it with the simplest model that can answer it, and fixes in advance what result would count as an answer in either direction.

## What Changes

- **`pad study usage-calibrate`** reads `retrosheet_events` (read only), fits a per-pitcher rate model on seasons before each test season (rolling origin), and scores each held-out series bullpen with the pitcher outs that actually happened.
- Four arms scored on the same series with the same CRPS code: league rate (benchmark), decayed and shrunk pitcher rates (challenger), the challenger with fatigue added, and a placebo that permutes pitcher rates among the series pitchers.
- Every arm fits its own game shock on a held-out fit season, so no arm inherits spread another arm already explains.
- The protocol, the meaningful-gain threshold and the power statement are written to a manifest before any scoring. The verdict has five labels, including `no_detectable_effect` and `inconclusive`, so a null is stated with the size of effect it rules out.
- No database writes, no model call, no change to the simulator.

## Impact

One new module (`study/usage_model.py`), one CLI verb, reuse of the loaders in `study/calibration_table.py`. Runs on the iMac. Does not touch `series.py` or `calibrate.py`: this is a different question (usage given) and a different model, so it stays beside them. Nothing here promotes the simulator; it only says whether pitcher rates are worth building on.
