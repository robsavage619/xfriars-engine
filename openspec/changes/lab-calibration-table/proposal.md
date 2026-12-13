# Calibration table

## Why

`pad study calibrate` scores the series simulator against a no-pitcher-information benchmark, but nothing builds the held-out table it needs, so every simulator output stays exploratory. A first look at the iMac database (2026-12-13) settled where the history can come from. Per-pitcher MLB game logs exist only for 2026 (712 lines, 162 games), too thin to fit a model and score it on later series. `retrosheet_events` is play by play for 1908 to 2025 with the pitcher, outs and runs on every event, so a bullpen history for any team and series can be rebuilt from it.

## What Changes

- **`pad study calibration-table`** reads `retrosheet_events` and `retrosheet_game_logs` (read only) and writes a frozen directory: a model fit only on the fit seasons, a held-out table of past series from the test seasons, one minimal packet per series, and a manifest of every parameter and file hash.
- **`pad study calibrate`** gains an exclusion count (a series the simulator cannot allocate is reported, never dropped silently) and an optional append-only ledger line per scoring attempt.
- The claim being tested is stated in the table: conditional on the bullpen usage that actually happened, do per-pitcher rates, fatigue and slot leverage predict series bullpen runs better than the league rate times the same outs? It does not test whether a different choice would have done better.
- No database writes, no model call, no change to the simulator's model schema.

## Impact

One new module (`study/calibration_table.py`), small edits to `study/calibrate.py` and the CLI, no schema change. Runs on the iMac, where the data is. A `failed` result is a valid and useful outcome: it means the simulator should stay exploratory.
