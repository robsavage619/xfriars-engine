# Design for league transactions and all-club rosters

## Why a new store

`mlb_transactions_league` is a partial record and has no writer here (see the proposal), so it is neither extended nor trusted as complete. This archive is built from the Trade Lab, which is a superset of it for every year checked.

`mlb_transactions` is keyed on `transaction_id` and written with `INSERT OR REPLACE`. A correction overwrites the earlier text and no row records when the lab first saw anything. The research charter needs both: a replay must know what was observable on a date, and a corrected description must not rewrite history. The old table stays as it is for its current readers.

## Storage (schema v33)

`transaction_legs`:
- `transaction_id INTEGER`, `leg_index INTEGER`, `payload_sha256 VARCHAR`: the key, with `leg_index` the leg's rank within its transaction ordered by (player_id nulls last, from_team_id, to_team_id, description), so it does not depend on feed order.
- `txn_date DATE`, `effective_date DATE`, `resolution_date DATE`, `type_code`, `type_desc`, `description`, `from_team_id`, `to_team_id`, `player_id`, `player_name`.
- `first_observed_at TIMESTAMP`, `observed_via VARCHAR` (`trade_lab` or `stats_api`), `lag_days INTEGER` (first observation date minus `COALESCE(effective_date, txn_date)`).

`payload_sha256` covers the fields above that come from the feed, as canonical JSON. A corrected leg arrives with a new hash and becomes a new row, and the old row stays. Nothing is updated or deleted.

`transaction_loads(load_id PRIMARY KEY, kind, start_date, end_date, fetched_at, row_count, new_count, changed_count, status, source)`. `kind` is `import` or `api`. A window that returns nothing still gets a row, so a quiet week is distinguishable from a week never fetched.

## Backfill

`pad lab import-transactions --db PATH` opens the Trade Lab database read-only and reads `transactions` where `source = 'mlb-stats-api'` and `date >= '2010-01-01'`. The Trade Lab's Retrosheet rows (to 2009-12-23) stay out, because Retrosheet transactions are already a separate table here. `first_observed_at` is the source row's `ingested_at`, and `observed_via` is `trade_lab`. These rows were fetched long after the events, so most carry a large `lag_days`: they establish what happened, not what was known at the time. One `transaction_loads` row covers the span imported. Counts must match the source count exactly, with rejected rows (no transaction ID) counted by reason and never dropped quietly. Re-importing the same rows adds none.

## Forward load

`pad lab load-transactions --start DATE --end DATE` calls the league-wide transactions endpoint in windows of at most 31 days and stores each leg with `first_observed_at` from the database clock and `observed_via = 'stats_api'`. Rules:
1. `end` may not be after today and `start` may not be before 2010-01-01.
2. A leg whose key already exists is not rewritten. A leg with a changed hash is added as a new row and counted in `changed_count`.
3. A failed window records `status = 'failed'` and the run exits nonzero after trying the remaining windows.
4. The same window run twice adds nothing the second time.

Live loading keeps `lag_days` small. A load run daily is what turns a present-day download into an archived vintage, which is the only thing that can later support "known on that date."

## Readers

- `dated_by(date)`: legs with `COALESCE(effective_date, txn_date) <= date`, newest version per leg. Each row carries `lag_days`, so a caller sees how late the lab learned of it.
- `known_by(date)`: legs with `first_observed_at <= date`, newest version observed by then. Backfilled rows are almost all absent for past dates, and the report says so.

Neither has a default date. A past date returns what qualifies and nothing else.

## Checks

1. **Sides of a trade.** For each transaction with type `TR`, list those where no leg names a from-club or no leg names a to-club. Reported, not failed, because the feed omits clubs for some old rows.
2. **Window coverage.** `transaction_loads` windows are tiled from 2010-01-01 to the newest loaded end. Gaps are printed as dates, never filled by assumption.
3. **Base cross-check.** Every `transaction_id` in `mlb_transactions_league` dated 2010 to 2025 must appear in `transaction_legs`, and so must every ID in `mlb_transactions` inside a loaded window. Misses are listed and fail the check. The reverse is reported, not failed: counts by type and year of legs the base does not hold, since the base is a known subset. Both come from the same feed through different queries, so this catches loading faults and not feed errors.
5. **Live vintage depth.** The number of distinct dates on which legs were first observed within 3 days of their effective date, and the first and last such date. A decision replay can only use dates inside this span, so the report prints it every time. Backfilled history does not count toward it.
4. **Club-season counts.** Per club and season, the number of distinct transactions. A club-season with zero is listed as missing, not as zero.

`pad lab transactions-check` prints all five and exits 1 when check 2 or check 3 finds anything. It writes nothing.

## All-club rosters

`pad roster snapshot-all [--type 40Man] [--type active]` reads the 30 club IDs from the teams endpoint (`sportId=1`), then calls the existing `capture` once per club and type. Every existing rule still holds: the timestamp is the database clock after the fetch, there is no date override, an empty or duplicate-player answer is refused. One club failing does not stop the others. The command prints each snapshot ID and the clubs that failed, and exits 2 if any club or type is missing. Missing clubs stay missing.

Injured-list and minors status come through the player `status` the feed already supplies and `roster_snapshot_players.status` already stores. Classifying those into absence episodes is step D4 and is not done here. In the offseason the status will read Active for everyone, so the first in-season capture is what proves the codes arrive; the task list says to check it then.

`pad roster snapshots --check-all --max-age-hours N` lists the newest snapshot age for each club and type and exits 1 if any is missing or older than the limit. It extends the existing `--check`, which keeps its Padres-only behavior.

## Not here

No scheduling. No change to `ingest_transactions`, the daily sync or the bullpen packet. No past-dated roster snapshot: the feed can answer for a past date, but a snapshot taken today of a past date would pass for something the lab observed then. No absence classification, minor-league data or rights holder resolution.
