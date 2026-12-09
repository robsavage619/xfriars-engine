# Tasks

## 1. Backfill

- [x] 1.1 Backfill July 19 to season end for every table sync covers (game box 162 games through 2026-09-27, Statcast through 2026-10-28)
- [x] 1.2 Check the stored record is 91-71 and the hitter lines match the API full season (91-71; 26 of 26 stored hitters match on AB, H, HR, RBI, BB and SO, checked 2026-12-09)

## 2. Sync

- [x] 2.1 Add pitching, schedule, pitch events and league cohorts to `run_sync` (cf197b2)
- [x] 2.2 Report failed steps and exit non-zero on any (`tests/test_sync_exit.py`; sync has no skip path)
- [x] 2.3 Check: after a sync, every table reaches the season's last game or later (`pad coverage` on the live database; no offline test, since it needs the network)

## 3. Freshness

- [x] 3.1 Replace the season-year STALE branch with date-based STALE per domain, with an offseason rule (`expected_through`, cf197b2)
- [x] 3.2 Make `pad discover` error on stale data (`_require_fresh`)
- [x] 3.3 Audit the `date.today()` defaults and anchor each to the data or to the freshness check (audited 2026-12-09, 32 sites in 19 files. Fixed: `build_funk_story` and the ten spatial builders, whose cards print `as_of` and now stamp the table's last regular-season game (`_through`, `tests/test_spatial.py`). Left on purpose: wall-clock uses in `ingest/` (transactions through today, roster, sync), `storage/coverage.py` (the freshness check itself), `live_moments.py` and `live_card.py` (live feed), and `detect/base.py` (the alpha-investing season). Callers that already pass `_la_today()` or an explicit date: `daily`, `discover`, `scout`, `learn`, `predict`. Open, low risk: `app/prompts.py` and `app/results.py` date the hypothesis context pack today, and `date.today()` is machine-local while the CLI uses `_la_today()`)
- [x] 3.4 Default season to the season in progress, or the last finished one until opening day (`default_season`)
- [x] 3.5 Test: STALE on a database that stopped syncing, and the season default on January 1 (`tests/test_coverage.py`)
