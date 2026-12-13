# Design for the calibration table

## Data and coverage

Source: `retrosheet_events` (gate window 1908 to 2025) and `retrosheet_game_logs` for dates, parks and game order. Coverage is phrased as the gate's window. Players are Retrosheet IDs, and no crosswalk to MLB IDs exists. The builder assigns each Retrosheet ID a stable integer by sorted order and writes `ids.json`, so the simulator's integer pitcher IDs stay opaque and honest.

## Frozen protocol (written to the manifest before anything is scored)

- `fit_seasons` default 2010 to 2019 and 2021 to 2022. `test_seasons` default 2023 to 2025. 2020 is excluded (60 games). The builder refuses overlapping sets.
- `series`: N held-out series (default 600) chosen by SHA-256 of `seed/series_id`, lowest hashes first. `seed` is a required flag, recorded.
- `prior_outs` k (default 150) and `slots` (default 4) are fixed constants written before the table exists. They are not tuned on test scores.
- A later parameter change makes a new directory. Every scoring attempt is reported.

## Unit and definitions

- A series is consecutive games of one team at one park against one opponent, from `retrosheet_game_logs` ordered by date. The unit is a fielding team's bullpen in that series, so each series yields two units. Series of 2 to 4 games are kept.
- Starter: the fielding team's pitcher with `PIT_START_FL` true in that game. Bullpen events: the fielding team's events with any other pitcher.
- Bullpen outs for a game: sum of `EVENT_OUTS_CT`. Bullpen runs: sum of `EVENT_RUNS_CT` on bullpen events, credited to the pitcher on the mound (`PIT_ID`), not the charged pitcher. This matches a rate per out while a pitcher pitches. Walk-off innings end with fewer outs, so the rate there is slightly high. Documented, not corrected.
- `actual_runs` is the series total of bullpen runs. `outs_by_game` is the per game bullpen outs.

## Model fit (fit seasons only, deterministic)

- League reliever rate L: fit bullpen runs per out.
- Per pitcher i with outs O_i and runs R_i in the fit seasons: `rate = (R_i + k*L) / (O_i + k)` and `rate_sd = 1 / sqrt(max(1, R_i + k*L))`. A pitcher with no fit history gets L with the widest sd.
- Fatigue: runs per out by consecutive days pitched before the game (0, 1, 2, 3 or more) relative to the rested bucket, pooled, with cell counts written to the manifest. Cells under 500 outs fall back to 1.0 and are listed.
- Slots: ranks 1 to `slots` by a pitcher's outs within the series. Weight is the integer share of bullpen outs at that rank in the fit seasons (rounded to sum 100). Leverage is that rank's runs per out relative to the overall rate. Scenarios: `base` only, multipliers 1. `max_outs` 12 for every pitcher, `game_shock_sd` from the fit seasons' game level dispersion, `demand` the fit seasons' game level bullpen outs (integers), and `provenance` naming seasons, k, slots and the source tables.

## Table rows (test seasons only)

Per held-out series: date, a minimal packet file, `assignment` (slot to pitcher by series outs rank, with every other bullpen pitcher of the series as ordered fallbacks), `outs_by_game`, `actual_runs`. Packet contents: `as_of` set to the series start 00:00Z, `schedule` of the series games, `pitchers`, and `workload` giving each pitcher's `consecutive_days` computed only from events before the series start date. Nothing on or after the start date reaches the model or a packet. Availability is empty because history cannot say who was available, and the table says so.

`minimum_series` 400, `draws` default 1000, `league_rate` = L, `bootstrap` seed and 2000 resamples are written to the table.

## Calibrate changes

A series whose simulation cannot allocate its outs is excluded and counted with its reason (`UNALLOCATED`), and the result carries `excluded`. If excluded is over 5 percent of series, status is `insufficient`. `--ledger FILE` appends one JSON line per run with model and table SHA-256, status, interval, series, excluded and the time. Output never unlocks live use, as before.

## Boundaries

The result speaks about the run model under realized usage in 2023 to 2025 across all teams. It says nothing about the Padres in particular, 2026 conditions, availability, injuries, or whether another assignment would have been better. Passing removes the `exploratory` label from diagnostics and nothing more. Leak checks are tested: fit rows never include a test date, and a packet never includes an event on or after its series start.
