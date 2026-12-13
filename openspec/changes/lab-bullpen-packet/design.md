# Design for an as-of bullpen packet

## Command

`pad study bullpen-packet --team ID --as-of TS --games PK[,PK...] --vintage live|retrospective --out PATH`. TS is UTC ISO 8601 ending in Z. Read-only connection. The wall clock never enters the builder or the packet; as-of is an argument. Output is written atomically and byte-identical for identical database content and arguments. An existing different file at PATH is never overwritten.

## Vintage rule

- `live`: include a stored row only if its `ingested_at` is at or before as-of. Only this mode can establish what was knowable then.
- `retrospective`: include rows by event date only. The packet is labeled `vintage: retrospective, unvalidated`. A present-day download of a past season supports exploration, not a claim about what was known.
Either way a row whose event date is on or after the as-of date is excluded. The mode is part of the packet and its hash.

## Packet version 1 (sorted-key compact JSON, UTF-8, ASCII escapes, no NaN, integers for outs and pitches)

| Field | Contract |
|---|---|
| version, team_id, as_of, vintage | Integer 1, integer team ID, timestamp, mode. |
| schedule | The games passed in, in order, copied from `game_schedule` as of the vintage: game_pk, date, opponent ID, venue, status. Games are fixed at as-of. Unknown or non-regular-season game rejects. A scheduled-then-changed game is detected by the verifier, never silently updated. |
| pitchers | One entry per pitcher on the team's pitching staff as of the vintage, sorted by player ID. Source is a dated roster row with observed date at or before as-of. No qualifying roster rows yields `roster: unknown`, an empty list and `complete: false`. The builder never fills the staff from game logs. |
| workload | Per pitcher from `player_game_logs` pitching rows dated before the as-of date: outs recorded and pitches thrown on each of the prior 7 calendar days (0 only when the team played and the pitcher did not; `null` when the team did not play or the row set for that date is incomplete), consecutive days pitched ending the day before, and appearances in the prior 7 days. Each game counted once by (game_pk, player_id). Innings are carried as outs. |
| availability | Per pitcher: `confirmed_available`, `confirmed_unavailable` or `unknown`, plus source ID, observed time and reason. `confirmed_unavailable` requires a dated injured-list or roster-status record at or before as-of and no later contradicting record at or before as-of. Everything else is `unknown`. Absence from games, rest days or workload never produces any state. `confirmed_available` requires an explicit dated source; none exists today, so it is never emitted until one is added. |
| missingness | Counts and ID lists of pitchers with unknown availability, null workload days, roster unknown and rows ingested after as-of in live mode, counted per source. Rows dated on or after the as-of date are ignored without a count, because a count would reveal the future. A failed join or exclusion is a reported count, never a silently smaller list. |
| proofs | Entries supplied through `--proofs`, copied as id and status. The builder does not run checks. See Sources found. |
| sources | For each table read: name, row count used, row count excluded, maximum `ingested_at` seen and the schema version. |
| complete | True only if roster is known, no schedule game is missing, and every supplied proof passes. Otherwise false. A packet with complete false can be registered as evidence, and the replay then blocks or defers on it. |
| sha256 | Not in the file. The file's hash is the hash of its bytes. |

## Verifier

`pad study bullpen-packet --verify PATH` rebuilds the packet from the database with the packet's own arguments and compares bytes, then checks the schedule against the current `game_schedule`. Exit 0 identical and schedule unchanged. Exit 3 not identical: print `CHANGED/field` lines, no judgment of which is right. Exit 4 schedule drift: print `SCHEDULE_CHANGED/game_pk`. Verification is for live use before a decision. A drifted packet does not alter any stored decision. The producer makes a new revision.

## Sources found (task 1.1, verified against the code)

- `game_schedule(game_pk, game_date, game_type, status, home_team_id, away_team_id, venue_id, ingested_at)`. Series games and the off-day test come from here.
- `player_game_logs(game_pk, player_id, team_id, game_date, group_type, stats_json, ingested_at)`, primary key (game_pk, player_id, group_type), so storage cannot hold duplicate lines. Pitching lines are `group_type = 'pitching'` with `numberOfPitches` and `inningsPitched` (a string like "1.2", converted to outs as 3 per whole inning plus the digit). The builder still counts a (game_pk, player_id) once.
- `team_rosters(team_id, season, roster_type, player_id, status, ingested_at)`. It is a single snapshot: each ingest deletes and rewrites the team's rows. No archive exists. The roster is therefore `known` only if the snapshot's `max(ingested_at)` is at or before as-of in `live` mode and its season equals the as-of season. A snapshot ingested after as-of is `unknown`, and the retrospective mode has no roster source at all, so it is always `roster: unknown`. Pitchers are 40Man rows whose `position_code` (the API abbreviation) is P or TWP.
- `mlb_transactions(transaction_id, team_id, transaction_date, type_code, type_desc, description, player_ids, ingested_at)`. `INSERT OR REPLACE` resets ingested_at on a re-fetch, so live vintage filtering of transactions uses `transaction_date` at or before the as-of date plus `ingested_at` at or before as-of, and a row re-fetched after as-of is excluded and counted. Status is classified from `description` text only: a match on "placed ... on the ... injured list" is a placement, "activated ... from the ... injured list" an activation, and anything else is ignored. Unmatched text never yields a state.
- Join-proof results are not stored anywhere (`pad coverage --checks` computes them on demand and takes minutes). The builder therefore cannot read "latest stored status". It takes an optional `--proofs PATH` JSON mapping check ID to pass, fail or not_run, supplied by the operator from a run on the same data. Missing means not_run. Required checks for this packet: none from the history set (C1 to C15 cover Statcast and Retrosheet joins, not these tables), so the packet's proofs list holds the operator-supplied entries as given and `complete` ignores unlisted checks. The coverage `audit` freshness status depends on the wall clock and is excluded.

## Boundaries

No eligibility or roster feasibility rules, no equal-outs check and no matchup assumptions. The packet states facts and gaps. Roster moves, transaction ownership and an injury episode model are later changes. Do not infer private medical findings or coaching intent.
