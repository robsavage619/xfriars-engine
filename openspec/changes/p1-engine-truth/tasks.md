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
- [ ] 3.3 Audit the `date.today()` defaults and anchor each to the data or to the freshness check (`build_funk_story` done; the spatial builders and the sites listed in design.md remain)
- [x] 3.4 Default season to the season in progress, or the last finished one until opening day (`default_season`)
- [x] 3.5 Test: STALE on a database that stopped syncing, and the season default on January 1 (`tests/test_coverage.py`)
