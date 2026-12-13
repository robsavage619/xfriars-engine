# Design for roster snapshots

## Storage (schema v31)

- `roster_snapshots(snapshot_id PRIMARY KEY, team_id, season, roster_type, captured_at TIMESTAMP, source, player_count, sha256)`.
- `roster_snapshot_players(snapshot_id, player_id, player_name, position_code, position_name, status, jersey_number, PRIMARY KEY (snapshot_id, player_id))`.

`snapshot_id` is a UUID. `sha256` is the SHA-256 of the sorted player rows as canonical JSON, so two snapshots with the same roster share a hash but not an ID. Nothing in either table is ever updated or deleted by the engine.

## Capture

Reuses the existing roster fetch (`MlbStatsClient.roster`, today's live roster). Rules, in order, writing nothing on refusal:
1. An empty answer is refused with `EMPTY_ROSTER` (matching the existing never-wipe rule).
2. A duplicate `player_id` in one answer is refused.
3. `captured_at` is the database clock read after the fetch returns, in UTC. It is never a caller argument, and there is no `--as-of` or `--season` override. A snapshot of the past cannot be created, only a snapshot of now.
4. Both inserts run in one transaction.

Each capture is a new snapshot even if the content hash is unchanged. The capture time is what proves freshness.

`pad roster snapshot [--type 40Man]` prints the ID, time, count and hash and exits 0, or exits 2 with the refusal reason. It does not write `team_rosters`.

## Freshness check

`pad roster snapshots [--limit N]` lists newest first: ID, captured_at, count, hash, status counts. `--check --max-age-hours N` prints the newest age and exits 1 when no snapshot exists or the newest is older than N hours. It writes nothing.

## Packet change

In live mode `load_inputs` replaces the `team_rosters` read:
- Select the newest snapshot with `captured_at <= cutoff`.
- Accept it only if its age at the cutoff is at most `max_age_hours` (default 36, recorded in the packet).
- Accepted: the roster list is built from its players, and `sources` records `roster_snapshot_id`, `roster_sha256`, `roster_captured_at` and `roster_max_age_hours`.
- Rejected: roster is unknown, and `missingness.excluded.roster_snapshots` records `{"reason": "no_snapshot"}` or `{"reason": "stale_snapshot", "age_hours": ...}`.

Retrospective mode never reads snapshots. Because snapshots are immutable and `captured_at` is the real capture time, a later capture cannot change which snapshot an earlier cutoff selects, so `--verify` stays stable. A test proves it.

The player `status` text (for example "Injured 15-Day") is stored in the snapshot as evidence. This change does not turn it into availability. How the packet treats it stays as it is today, and any change is its own contract.

## Schedule

The iMac gets a launchd job running `uv run --frozen pad roster snapshot` at 10:00 and 16:00 local time, with output appended to a log under `data/`. Two captures a day put one within 36 hours of any cutoff even after a missed run. The agent never installs it. The docs carry the definition and the commands to load it. Game schedule rows also need an `ingested_at` before the cutoff for a live packet, and that stays the job of the existing schedule ingest. The packet already refuses if it is missing.

## Boundaries

No backfill, no import of existing `team_rosters` rows (their timestamps are December ingest times and would not prove anything earlier), no change to availability inference, no change to `pad daily`. Whether `pad daily` should call the freshness check is left to Rob.
