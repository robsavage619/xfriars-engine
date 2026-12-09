# Tasks

## 1. Backfill

- [ ] 1.1 Backfill July 19 to season end for every table sync covers
- [ ] 1.2 Check the stored record is 91-71 and the fourteen hitter lines match the API full season

## 2. Sync

- [ ] 2.1 Add pitching, schedule, pitch events and league cohorts to `run_sync`
- [ ] 2.2 Report failed and skipped steps and exit non-zero on any
- [ ] 2.3 Test: one sync leaves every table at the same latest date

## 3. Freshness

- [ ] 3.1 Replace the season-year STALE branch with date-based STALE per domain, with an offseason rule
- [ ] 3.2 Make `pad discover` error on stale data
- [ ] 3.3 Audit the 28 `date.today()` defaults and anchor each to the data or to the freshness check
- [ ] 3.4 Default season to the latest season with data in `cli.py`
- [ ] 3.5 Test: `pad coverage` reports STALE on a months-old database; `pad sync` and `pad discover` work on January 1
