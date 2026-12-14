# Build order

- [ ] 1.1 Schema v35: the two views. Test one row per at-bat from the last pitch, denominators, batting team, daily totals, migration from v34.
- [ ] 2.1 `study/plate_appearances.py` check: games by ID, duplicates, incomplete, ending events. Test the missing-offset-by-extra case and the through date.
- [ ] 2.2 Reconciliation against `player_season_batting`, cut at the official ingest date. Test a matching season and one batter off.
- [ ] 2.3 `pad lab pa-check` with exit codes.
- [ ] 3.1 `run_append` records `games_complete` and `no_duplicates`. Test complete, missing and no-schedule days.
- [ ] 4.1 Run `pa-check` for 2025 and 2026 on the iMac, then each of 2016 to 2024. Record results and revisit `PA_TOLERANCE` in the docs.
- [ ] 5.1 Ruff, pyright, full suite against the 22-test baseline, docs, commit. Mark D6 in the plan as built.
