# Roster snapshots

## Why

The first run against the real database (2026-12-13) showed why no live bullpen packet can name a pitcher. `team_rosters` is replaced in place on every ingest (`DELETE` then insert), so it keeps only the latest snapshot and its `ingested_at` is the day of the last run. A packet for any past date correctly refuses it, and a retrospective packet never reads it. The only path to a packet with real pitchers is a roster captured before the games, and nothing keeps one.

## What Changes

- **Append-only snapshots.** `pad roster snapshot` fetches the 40-man roster and stores it as an immutable snapshot with its capture time and a content hash. Nothing is replaced or backfilled.
- **Freshness check.** `pad roster snapshots` lists snapshots, and `--check --max-age-hours N` exits 1 when the newest is older than N hours, so a silent scheduling failure shows up.
- **Live packets use snapshots.** In live mode the packet reads the newest snapshot captured at or before the cutoff and no older than a stated age. Otherwise the roster is unknown, with the reason named. Retrospective mode is unchanged.
- **Schedule for the iMac.** A launchd definition in the docs, installed by Rob, runs the capture twice a day.
- `team_rosters` and every existing reader are untouched.

## Impact

Schema v31 (two tables), one ingest function, three `pad roster` commands, and one block in `study/bullpen.py`. The first usable live packet exists for any series that starts after the first snapshot plus its freshness window.
