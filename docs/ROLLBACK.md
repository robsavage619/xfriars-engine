# Rollback and restore

What to do when a scheduled write damages the database, and what has been proven. Written from the restore rehearsal of 2026-12-14 on the iMac.

## What a backup holds

`pad lab backup --out DIR` writes one parquet file for each of 59 tables that cannot be refetched or rebuilt: decisions, snapshots, consent, evidence, run records, drafts, predictions, scored sets, hand-reviewed allowlists, standings and team rosters (point-in-time), and every `lab_` table. It also writes `restore.sql` and `manifest.json` (rows, a content fingerprint and a SHA-256 per file). The 2026-12-14 backup was 1,316,316 rows in 98 MB and took 19 seconds.

It does not hold the raw history and feed tables (Statcast, Lahman, Retrosheet, game logs, MiLB, league feeds). Those reload from their public sources. The reload was rehearsed on 2026-12-14; see "Reloading the raw history tables" below.

`ops.py` refuses to back up when a table exists that it has no decision for, and a test fails when `initialize` creates one. That caught 11 tables on the live database that only an ingest creates. Each now has a decision.

## The scheduled backup

`com.savage.padres-lab-backup` runs `pad lab backup-run` at 13:00 local on the iMac. Each run writes a dated directory under `~/lab-backups`, rehearses the restore into a scratch database, stores the result and deletes the scratch files. After a passing run it keeps the newest seven dated directories and deletes the rest. A failing run keeps its directory renamed with `-failed` and prunes nothing. The job's log is `data/lab-backup.log`. If another process holds the database it retries three times, a minute apart, then fails. `pad lab ops` lists `backup_missing` or `backup_stale` when no restore rehearsal has passed in 48 hours.

## Before enabling or changing a scheduled write

```bash
uv run pad lab backup --out ~/lab-backup-$(date +%Y%m%d-%H%M)
```

```bash
uv run pad lab restore-rehearsal ~/lab-backup-YYYYMMDD-HHMM --scratch ~/lab-backup-YYYYMMDD-HHMM.scratch.db
```

The rehearsal checks every file against the manifest, builds an empty database with `initialize`, runs `restore.sql` on it and compares every table's fingerprint. Exit code 0 means pass. It stores the result in `lab_restore_rehearsals`. Delete the scratch database afterward. Do not enable a scheduled write on a backup whose rehearsal failed.

`pad lab ops` prints the operating state and exits 1 when it lists a halt reason: no 40-man snapshot, a snapshot older than 36 hours, a failed `lab/` run, or the research worker's own halt flag.

## Rolling back

1. Stop the scheduled jobs that write to the database. List them with `launchctl list` and unload each one that belongs to this project.
2. Copy the live database file aside with `cp` and keep the copy. This is the way back from a bad restore.
3. Run the newest verified backup's `restore.sql` against the live database. `ops.restore` points it at the directory the backup is in now, so a copy on another disk or machine restores as it is, and it deletes child tables before parents so foreign keys do not block a restore over a populated database:

```bash
uv run python -c "import duckdb, pathlib; from padres_analytics.study import ops; from padres_analytics.config import DUCKDB_PATH; c = duckdb.connect(str(DUCKDB_PATH)); ops.restore(c, pathlib.Path('DIR'))"
```

4. Run `pad lab ops` and check the halt list is empty and the counts match the backup's `manifest.json`.
5. Reload the jobs one at a time.

`restore.sql` touches only the backed-up tables. For each it creates the table when missing, adds any column the live table has gained, deletes the rows and loads the backup's rows. Raw history tables are left as they are. Everything written after the backup to a backed-up table is lost, so take a backup before each risky change, not once.

## What the rehearsal proved and what it did not

Proved: a backup restores into a freshly initialized database with every one of 59 tables matching its row count and content fingerprint, in 33 seconds, and a changed or missing file, a restore that drops rows, or a table with no decision each fail with the table named.

Also proved on 2026-12-14: the scheduled job ran under launchd (`kickstart`), exit code 0, and the run by hand and the launchd run each passed in about 45 seconds.

Rehearsed on a copy of the live database (2026-12-15): steps 2 to 4 restored all 59 backed-up tables with matching fingerprints, and the newest backup is mirrored to the MacBook. Not proved: a restore into the real live file with the jobs stopped, and an off-machine copy anywhere beyond that one laptop. Restoring into a fresh database exposed two differences from the live schema: the live `predictions` table has a `detector` column that `initialize` does not create, and `standings` and `team_rosters` exist only because an ingest created them. The restore now creates missing tables and adds missing columns.

## Reloading the raw history tables

The backup skips every table `ops.is_rebuildable` names: the `lahman_`, `negro_league_`, `retrosheet_` and `statcast_` families plus the MLB feed tables in `_REBUILD`. On 2026-12-14 these were reloaded on the iMac into an empty scratch checkout and a scratch database, with `deploy/reload-rehearsal.sh`. The live database was opened read-only, once, to take row counts for the comparison. The scratch folder and database were deleted afterward.

### What it needs

- About 15 GB of disk for downloads and parsed files, 3.2 GB for the database, and the 8 GB iMac with nothing large running. The Retrosheet events load took 100 minutes while Chrome held about 5 GB and swap was 75% full. After Chrome was closed it finished in about ten minutes. The original 2026-12-11 load, on a quiet machine, took 67 minutes including the parse.
- The loaders in `private/` (`*_pull.py`, `*_load.py`, `register_load.py`, `imac_queue.py`, `statcast_league_backfill.py`, `mlb_history_backfill.py`, `retro_ref_fetch.sh`). They are gitignored, so a git clone does not bring them. Today the iMac and the laptop each hold a copy. A disk loss on the iMac needs the laptop copy.
- `uv` and Chadwick's `cwevent`, both in `~/.local/bin`.
- Network access to `sabr.box.com` (Lahman), `raw.githubusercontent.com` (Chadwick register), `github.com/chadwickbureau/retrosheet` (play-by-play, a 2.4 GB clone), `web.archive.org` (Retrosheet's transaction and game log zips), `statsapi.mlb.com` and `baseballsavant.mlb.com`.
- No other writer on the database being rebuilt.

### What to run, in this order

`deploy/reload-rehearsal.sh [scratch-root]` runs all of it, times each step and counts the result. For a real recovery, restore the backup first and point `PADRES_DB_PATH` at the restored file, because `imac_queue.py` and the league loads read `standings` and `team_rosters`, backed-up tables. The script does this in its `seed_keyed_tables` and `restore_backup` steps. Order matters, and these dependencies broke a pass:

1. `pad ingest history` before the MLB backfill, because the backfill's game batting step reads `player_season_batting`.
2. The MLB backfill before `private/imac_queue.py`, which lists teams from `standings`.
3. `pad ingest transactions --since 2010-01-01` before `private/transactions_load.py`, which checks against the Padres-only `mlb_transactions`.
4. `retro_ref_fetch.sh` falls back to a Wayback copy when retrosheet.org does not answer, and that copy arrives gzip-wrapped. Unwrap it before unzipping. The script does this. The private shell script does not.
5. `pad ingest standings` and `pad ingest roster` before the restore. `ops.restore` creates a table that does not exist with `CREATE TABLE AS`, which drops the primary key, and `ingest_standings` then fails with "no UNIQUE/PRIMARY KEY constraints" on `ON CONFLICT`. Seen on 2026-12-15 after a restore into an empty database; with the two ingests run first the standings step passed. Backups taken from the fix on write the key into `restore.sql`, so the restore keeps it; a backup made before that still creates the table without one, so keep these two ingests ahead of the restore until the older backups are pruned.
6. League player seasons before anything that lists teams or players: `pad ingest league-pitching` reads the 30 team ids from `standings`; `pad ingest league-events` reads qualified hitters from `statcast_batting_expected`, so `pad ingest statcast --season N` comes first (without it the league fill now stops with an error; before 2026-12-16 it reported 0 qualified batters and exited 0).
7. `private/mlb_history_backfill.py N N` (or the season's `pad ingest gamebox`) before `pad ingest lineups` and `pad ingest pitching-lines`, which read `game_box`. That, not the offseason, is why the first pass wrote 0 lineup rows: `game_box` held nothing for 2026. `pad ingest win-probability` reads postseason games from `statcast_pitches`, so it runs after `pad ingest all-events`.

### Measured times

One pass on the iMac, steps run one at a time. Times are wall clock from the script's `timings.tsv`. The retrosheet.org connect timeout cost 150 seconds before the fallback worked. Network and API-rate-limited steps will vary.

| Step | Command | Time | Result |
|---|---|---|---|
| Environment and empty schema | `uv sync --no-dev --frozen`, `initialize` | 1 min 11 s | clean |
| Negro Leagues | `negro_league_pull.py`, `negro_league_load.py` | 51 s | 26,310 stat rows, 384 teams |
| Lahman 2025 | `lahman_pull.py`, `lahman_load.py` | 41 s | 30 tables, all counts equal live |
| Chadwick register | `register_load.py` (pinned commit 836c6e8) | 20 s | 528,405 rows |
| Retrosheet transactions | `retro_ref_fetch.sh`, unzip, `retrosheet_transactions_load.py` | 5 min | 74,298 rows |
| Retrosheet game logs | Wayback zip (sha1 checked), `gamelogs_load.py` | 36 s | 235,607 rows |
| Player seasons, Padres | `pad ingest history` (1969 on) | 6 min 21 s to 10 min | 2,435 batting, 1,267 pitching |
| MLB backfill 2010 to 2025 | `mlb_history_backfill.py` | 49 min | standings, schedule, game box |
| Game batting 2010 to 2025 | the backfill's fourth step, run again after history | 20 min | 33,147 rows |
| All-team transactions | `imac_queue.py`, `pad ingest transactions --since 2010-01-01`, `transactions_load.py` | 5 min | 206,017 league rows |
| Batting stance | `stance_load.py` | 1 min | 2,715 rows |
| League player seasons, batting | `pad ingest league-seasons --start 2010` (2015 start in the first pass: 12.5 min, 13,196 rows) | 18 min | 21,263 rows in the table, equal to live |
| League player seasons, pitching | `pad ingest league-pitching` (2010 on, 30 teams) | 35 min | 14,581 rows, 0 failed; table 15,380, equal to live |
| Leaders, MiLB | `pad ingest leaders`, `milb` | under 1 min | 387 and 168 rows |
| 2026 box scores and game batting | `private/mlb_history_backfill.py 2026 2026` | 67 s | 162 box scores, 1,841 game rows |
| Lineups, pitching lines | `pad ingest lineups --season 2026`, `pad ingest pitching-lines --season 2026` | 5 min 43 s each | 1,458 and 712 rows; `player_game_logs` 2,858, equal to live |
| League windows | `pad ingest league-windows --season 2026` (ends at the last stored game) | 6 s | 330 rows, equal to live |
| Statcast pitches, fetch | `statcast_league_backfill.py` | 24 min | 376 files, 8,565,721 pitches |
| Statcast pitches, load | `statcast_history_load.py` | 2 min | every season within 1% of MLB totals |
| Statcast leaderboards, one season | `pad ingest statcast --season 2025` (2026: 2 min 33 s) | 2.5 to 3.5 min | 673 rows per table in 2025 |
| Roster events | `pad ingest all-events --season 2026` | 2 min 45 s | 15 batters, 13 pitchers (the offseason active roster) |
| Pitch staff, league sample, percentiles | `python -m padres_analytics.ingest.pitch_staff 2026 all` | 9.5 min | 120 sample rows, 280 percentile rows, both equal to live |
| Win probability | `pad ingest win-probability --season 2026` | 13 s | 439 rows, 6 games, equal to live |
| Retrosheet play-by-play | clone (5 min), `events_load.py` | 5 min plus 100 min | 16,540,502 events |

Total, with events at the 67 minutes of the quiet-machine run: about 3.5 hours. Everything above ran in sequence, so some downloads could overlap.

Not timed, estimate only: the Statcast leaderboards for 2015 to 2024. One season took 3.5 minutes, so the other eleven seasons of 2015 to 2026 would take about 40 minutes if each costs the same.

### What matched the live database

Equal to the row: all 30 `lahman_` tables, both `negro_league_` tables, `people_register` (528,405), `retrosheet_game_logs` (235,607), `retrosheet_events` (16,540,502) and its views, `retrosheet_transactions` (74,298), `mlb_transactions_league` (206,017), `batting_stance` (2,715) and `team_franchise_seed` (30). That is 40 of the 75 live tables and views the backup skips.

Differences that have a cause:

- `statcast_all_pitches`: 8,565,721 rebuilt against 8,723,645 live. 2015 to 2023 match year by year. For 2024 to 2026 the live table has 157,924 more pitches, and its first date each year is March 1 where the rebuild starts March 15. That fits spring training pitches the nightly append added, which the weekly regular-season pull does not fetch. I did not check game type, so treat that as the likely cause, not a finding. The same gap shows in `statcast_bat_tracking` (1,150,326 against 1,153,066).
- `game_box` (2,490 against 2,652), `game_schedule` (37,353 against 39,783) and `player_game_batting` (33,147 against 34,988): the backfill stops at 2025 and the live database also holds 2026.
- `mlb_transactions`: 7,570 against 585, because the rehearsal pulled from 2010 and the live table starts later.
- `mlb_leaders` (387 against 398), `milb_batting` (168 against 115) and `league_pitching_constants` (58 against 17) are snapshots of the current season, so they differ by when they are taken.

### What was not rebuilt

Second pass, 2026-12-15, on the iMac in a scratch root, with the backup restored first. It rebuilt what the first pass could not. The row counts above are from that pass. What is left:

- `statcast_league_pitches` (5,573 live rows, two days in April 2022) and `statcast_league_windows` (empty): no command found. Nothing under `src/`, `private/` or the git history writes either table, and nothing reads them. They are leftovers; leave them.
- `statcast_tracked_players` and the per-player Statcast tables, rebuilt without the cutover. `pad ingest league-events --season 2026 --group all` fetched 465 qualified hitters in each group, 0 failed, at 1.5 seconds between players: 25 minutes for `batter_pitches` (744,253 rows) and 25 for `batted_balls` (130,081 rows), 107 minutes with the Statcast leaderboard step before it. The tables then held 744,475 `statcast_batter_pitches`, 130,123 `statcast_batted_balls` and 31,358 `statcast_pitches` rows, and `statcast_tracked_players` 959 rows, against 1,036,499, 130,852, 37,878 and 1,109 live. The gap is the 2024 and 2025 players (next item) and what earlier league fills and the nightly append added. `pad statcast seed` adds nothing on a rebuilt database, because the ingests record who is tracked as they run.
- `pad statcast cutover` did not run. With `PADRES_TRADES_DB_PATH` set it got past the missing `trades.db` and refused on C9: "each per-player Statcast view equals the table it replaces", 32,263 rows failing. I did not look into why. A likely cause is that the scratch `statcast_all_pitches` came from the weekly regular-season files and lacks the spring-training pitches the per-player tables hold, but that is a guess. Before cutover the per-player tables are ordinary tables, so the rebuild is usable without it. C10 also needs the trade evaluator's `trades.db`, a separate project's database.
- 2024 and 2025 tracked rows (3 and 133 live): `pad ingest all-events --season 2025` found no 2025 roster rows in the restored backup and wrote nothing. I found no command that rebuilds them.
- `statcast_all_pitches`: the scratch load used the live checkout's `data/statcast_raw` files, linked in, so its count (8,565,721 against 8,723,645 live) says nothing new about the spring-training gap.
- `live_pitches` (126 rows) is written by `pad live` polling during games. I did not test whether a past game can be replayed into it.
- `game_box`, `game_schedule` and `player_game_batting` were not rebuilt for 2010 to 2025 in the second pass (the first pass did that); the second pass covered 2026 only.

Retrosheet's play-by-play repository is cloned unpinned, and the live clone is at commit `118094bb3fc2ca292c25fccf54e7541762887bf6` (committed 12 Aug 2026). The script now writes the commit it cloned to `<root>/chadwick_commit.txt` and accepts `CHADWICK_COMMIT` to pin it. The clone on 2026-12-15 was at `ee82e50bad713c27df6ca12a81d206de4267e073`, a different commit; the events counts matched live in the first pass. For a real recovery, set `CHADWICK_COMMIT` to the live clone's commit.

A disk loss today is recoverable for every table above except the two orphans, the 2024 and 2025 tracked rows and `live_pitches`, provided the loaders in `private/` are copied from the laptop. The cutover to views is the one step not reproduced.
