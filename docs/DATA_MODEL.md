# Data modeling layer: design for approval

Status: proposed, not built (December 11, 2026). Schema v25.

The raw history is loaded and reconciled on the iMac. What's missing is the layer
that joins it safely: shared keys, typed tables and views that encode the traps,
so an agent's cross-source comparison is a SQL join the engine has already
checked. Claude computes no stats here: the layer decides which rows join and
which rows count, and SQL does the rest.

[data-model.md](data-model.md) describes the engine tables and coverage windows.
This file covers the history layer and the joins. Once it ships, the two should
merge into one file.

## Decisions at a glance

| # | Decision |
|---|---|
| D1 | The person key is the Chadwick register's `key_person`. Every source ID maps to it through one view, and an ID that doesn't map is listed in `xw_unmapped` instead of falling out of an inner join. |
| D2 | The team key is Lahman's `(yearID, franchID)`. One small seed table maps MLB API `team_id` and Statcast abbreviations onto it. Retrosheet and Baseball-Reference codes already sit in `lahman_teams`. |
| D3 | Every history table gets typed DDL in `storage/schemas.py` (v25). The private loaders keep the download and parse steps but switch from `CREATE OR REPLACE TABLE AS` to `INSERT ... BY NAME` into those tables. `INSERT ... BY NAME` alone fails only on an extra column: it rounds a DOUBLE into BIGINT, casts an INTEGER into VARCHAR and fills a missing column with NULL. So each loader first compares the source's detected column names and types (`DESCRIBE` on the read) with the DDL and aborts on any missing, extra or differently typed column. |
| D4 | Agents query conformed views, not raw tables. Each trap below becomes a column or a filter in a view. |
| D5 | One source wins per question (table below). `hist.game_logs` and the three per-player Statcast event tables (`statcast_pitches`, `statcast_batter_pitches`, `statcast_batted_balls`) get retired through parity checks, never by a quiet switch. |
| D6 | Join proofs run as SQL checks inside `pad coverage` on the iMac, and a failed check blocks the capability it backs through `can_support`. |

## 1. Keys and crosswalks

### People

`hist.chadwick_register` in trades.db can't be the person key. It holds
129,012 rows, every one with a distinct `mlb_player_id`, so it is only the part
of Chadwick that has MLBAM IDs, and it has no `key_person`. A 19th-century
player with a Retrosheet and Baseball-Reference ID but no MLBAM ID isn't in it,
so building on it would push those pre-modern people into `xw_unmapped`. v25
loads the full register from the raw `people-*.csv` files instead, keyed on
Chadwick's own `key_person`. Those files have to be fetched on the iMac into
`data/chadwick_register/`; no probe has confirmed they're there yet. The fetch
gets pinned to one register commit, the way `events_load.py` pins the
Retrosheet mirror. `private/imac_queue.py` pulls an unpinned `master` today. That
also ends padres.db's dependence on the sibling project for keys. Nothing in
`src/` reads the register today. Lahman carries no MLBAM ID (`lahman_people` has
only `playerID`, `bbrefID` and `retroID`), so every Lahman-to-Statcast join
goes through the register.

| Source | ID column(s) | Joins to the register on |
|---|---|---|
| Statcast (`statcast_all_pitches`, the per-player event tables, `batting_stance`) | `batter`, `pitcher`, `fielder_2`..`fielder_9`, `batter_id`, `pitcher_id`, `player_id` | `key_mlbam` |
| MLB API (`player_*`, `standings` rosters, `negro_league_season_stats`) | `player_id` | `key_mlbam` |
| Retrosheet game logs | `*_id` columns (starters, managers, umpires, lineups) | `key_retro` |
| Retrosheet events | `BAT_ID`, `PIT_ID`, `RESP_*`, fielder IDs | `key_retro` |
| Retrosheet transactions | `player` (an ID or, when there isn't one, a name) | `key_retro` |
| Lahman | `playerID` | `lahman_people.bbrefID` to `key_bbref`, falling back to `lahman_people.retroID` to `key_retro` |
| bWAR (`hist.bwar_player_seasons`, a view) | `bref_id`, with `mlb_id` as a cross-check | `key_bbref`; where `mlb_id` is set it must equal the register's `key_mlbam` (C5) |

Objects:

- `people_register` (table): `person_key` (PK), `mlbam_id BIGINT`, `retro_id`,
  `bbref_id`, `fangraphs_id`, name fields, `mlb_played_first/last`. `mlbam_id` is
  BIGINT because the Statcast ID columns (`batter`, `pitcher`, `fielder_2`) load
  as BIGINT, and a join across types would hide a cast in every query.
- `xw_person` (view): one row per `(source, source_id)` with `person_key`, built
  as a LEFT JOIN, so an unmapped ID keeps a NULL key and is never filtered out.
- `xw_unmapped` (view): `source, id_column, source_id, rows, first_season,
  last_season` for every ID seen in the data that has no `person_key`. This view is
  the fail-visibly surface. A detector that joins across sources reads it before
  making a claim about a person on the list.
- `xw_ambiguous` (view): any source ID that maps to two people, and any person
  with two IDs in one system. It must be empty.

Retrosheet transaction rows whose `player` is a name rather than an ID
(Retrosheet had no ID for that player) land in `xw_unmapped` with
`id_column = 'player_name'`. They are expected and counted.

### Teams

`lahman_teams` already carries `teamID`, `teamIDretro`, `teamIDBR` and `franchID`
for every season, so Retrosheet and Baseball-Reference codes need no new data.
The gap is MLB API `team_id` ("Padres" = 135) and Statcast's abbreviations
("SD"), which Lahman doesn't carry.

- `team_franchise_seed` (table, checked into the public repo as DDL plus 30
  INSERT rows): `franch_id, mlb_team_id, statcast_abbr`, one row per current
  franchise. Statcast uses one set of 30 codes (`SD`, `AZ`, `ATH`, `CWS`, `WSH`
  and so on) for every season from 2015 to 2026, so the seed needs no eras. Older
  relocations and renames already live in `lahman_teams`.
- `xw_team_season` (view): `season, franch_id, lahman_team_id, retro_code,
  bref_code, lg_id, mlb_team_id, statcast_abbr`, one row per Lahman team-season
  joined to the seed by `franch_id`.

This closes the reconcile gap. `history_reconcile.py` currently compares MLB
standings to Lahman by sorted W-L records because it had no team join. With
`xw_team_season` it compares team by team.

`standings` exists twice. `main.standings` (MLB API: `team_id`, `team_abbr`,
short names like "Blue Jays") is the one C6 checks. `hist.standings` has
different columns, including `bref_code`. `resolve_table()` picks main when it
has rows, and the crosswalk joins on main's `team_id` only.

## 2. Schema v25 DDL

The column lists come from the source layouts the loaders already pin
(`glfields.txt` in `gamelogs_load.py`, cwevent `-f 0-96 -x 0-62`, Lahman's
readme, Savant's CSV header), held as column tuples in
`storage/schemas.py` so the long tables don't run to hundreds of lines by hand.

| Object | Kind | Key | Notes |
|---|---|---|---|
| `people_register` | table | `person_key` | Chadwick Bureau register (ODC-BY). |
| `team_franchise_seed` | table | `franch_id` | Public seed rows. |
| `history_known_disagreements` | table | `(season, team_retro)` | The 25 team-seasons from `history_reconcile.py`, each with a `reason` (`forfeit` or `unexplained`). Moving them out of `private/` makes the trap queryable. |
| `retrosheet_game_logs` | table | `(game_date, h_team, game_number, source_file)` | 161 fields plus `game_date, season, source_file, source`. The key has 0 duplicates in today's load, and a duplicate fails a future one. |
| `retrosheet_events` | table | `(GAME_ID, EVENT_ID)` | 161 columns: the 160 from cwevent plus `season`. |
| `statcast_all_pitches` | table | `(game_pk, at_bat_number, pitch_number)` | 120 columns (8,565,721 rows today). The DDL keeps the loaded types, BIGINT for IDs and `season`, so v25 needs no cast on reload. |
| `batting_stance` | table | `(player_id, season, bat_side)` | DDL moves from `stance_load.py` unchanged. |
| `lahman_*` (27) | tables | natural keys, e.g. `lahman_people(playerID)`, `lahman_teams(yearID, teamID)`, `lahman_batting(playerID, yearID, stint)` | Column names stay Lahman's so the readme still applies. |
| `statcast_bat_tracking`, `retrosheet_events_by_season` | views | | Move from the loaders into `schemas.py`. |
| Section 1 and 3 views | views | | `xw_*`, conformed views. |

The loaders stay in `private/` (open skeleton, closed brain). Only the DDL and
views are public, and the DDL holds no data.

## 3. Conformed views: where the traps live

| View | Built on | Trap it encodes |
|---|---|---|
| `statcast_pitch_events` | `statcast_all_pitches` + `xw_person` | Adds `is_automatic` (`description IN ('automatic_ball', 'automatic_strike')`), `batter_key`, `pitcher_key`. Keeps every row. |
| `statcast_thrown_pitches` | `statcast_pitch_events WHERE NOT is_automatic` | Automatic balls and strikes (no-pitch IBB from 2017, pitch-clock calls from 2023) aren't thrown pitches. With them excluded, regular-season counts match MLB's `numberOfPitches` exactly for 2016-2026. Pitch counts, rates and "pitches thrown" claims read this view only. |
| `bat_tracking_coverage` | `statcast_bat_tracking` | Per season: first and last tracked date, swings and a `full_season` flag. 2023 is `false` because Savant started tracking mid-season. A change claim needs a `full_season` baseline, so the earliest baseline is 2024. |
| `games` | `retrosheet_game_logs` + `xw_team_season` | `game_type` from `source_file` (a four-digit file is regular season; the others are postseason and All-Star), `home_franch`, `visitor_franch`, the winner from scores, and the forfeit winner from `forfeit_info`. |
| `team_seasons` | `lahman_teams` + `games` + `history_known_disagreements` | two league flags. `in_retrosheet_major_logs` (`lgID IN ('NA','NL','AL','AA','UA','PL','FL')`) matches the leagues Retrosheet's major-league game logs cover and exists only for the game-log comparison (C7). `mlb_official_major` follows MLB's 2020 definition: NL, AL, AA, UA, PL and FL, plus the Negro Leagues of 1920-1948 (`NNL`, `ECL`, `ANL`, `EWL`, `NSL`, `NN2`, `NAL`), and not the 1871-1875 National Association, which MLB doesn't recognize. Other Lahman leagues (`INT`, `IND` and so on) have both flags false, Lahman `W, L` (which leave forfeits out), game-log `gl_w, gl_l`, and `disagreement` (NULL, `forfeit` or `unexplained`). A record claim for a flagged season names its source. |
| `retrosheet_events_by_season` | existing view, extended | Adds `pbp_share = games_with_events / games` and `complete = games_with_events = games`. |

Phrasing rules follow from the columns, and the scope guard will enforce them:

- Play-by-play claims start in 1908, the first season where every logged game
  has events. Before that the record is game logs only, apart from a few games
  in 1900, 1903 and 1905-1907, which are too few to support a claim.
- A team record from a `disagreement` season cites Lahman and says the game logs
  differ.
- "Major league" in a claim means `mlb_official_major`. A claim that leans on
  the game logs, or on Retrosheet's coverage, says so, and its scope is
  `in_retrosheet_major_logs`, which includes the National Association and leaves
  out the Negro Leagues. A Negro League player claim reads MLB's official
  1920-1948 record in `negro_league_*`.

## 4. Which source wins

| Question | Winner | Why |
|---|---|---|
| A game's result, 1871-2025 | `games` (Retrosheet) | Complete through 2025 and reconciled to Lahman, apart from 25 known seasons. |
| A game's result, current season | `game_schedule` / `game_box` (MLB API) | The only fresh source. It carries `game_pk` for joining to Statcast. |
| A team's season record | `team_seasons.W/L` (Lahman) | The official totals. Game logs are for derivations such as one-run games and streaks. |
| A pitch, any team, 2015 on | `statcast_thrown_pitches` | League-wide, all columns, count-checked. |
| A pitch in this season's games, for the players the engine tracks | The per-player event tables, until the league table has a daily append | They're fresher. `statcast_pitches` holds Padres pitchers; `statcast_batter_pitches` and `statcast_batted_balls` hold every qualified hitter (100+ PA, league-wide) through `LEAGUE_GROUPS` in `ingest/statcast_events.py`. Every row must equal the league table's (check C9). |
| A player's career counting line before 2010 | Lahman | MLB API coverage starts in 2010. |
| A player's 2010+ season line | `player_season_stats` (MLB API) | The live spine. Lahman cross-checks it. |
| Value, "all-time", "first Padre ever" | bWAR | Unchanged. The only source that earns those claims. |
| Transactions | `retrosheet_transactions` up to 2009, `mlb_transactions_league` from 2010 | Unchanged windows. |
| An event inside a game, 1908-2014 | `retrosheet_events` | Every logged game has events from 1908 on. Statcast takes over in 2015. |
| Statcast season aggregates (`statcast_batting_expected`, `statcast_batter_percentile_ranks`, `statcast_batter_exitvelo_barrels`) | main | Both databases have these tables. Main is the fresh ingest. `resolve_table()` (`detect/sql.py`) picks a whole table: main whenever main has any rows, hist only when main is empty. It never falls back season by season, so a season missing from main is missing, and the coverage gate has to catch it. |
| Plate-appearance history (`hist.retrosheet_pa_matchups`, `hist.retrosheet_game_appearances`) | `retrosheet_events` in main | The hist tables are older derivations. A December 10 check (in `private/ideas.md`) found `retrosheet_pa_matchups` covers only 2010-2024 with no batter ID. Appearances and matchups become views over the events. Nothing in `src/` reads the hist copies. |
| Ballparks (`hist.retrosheet_parks`) | hist, until a park claim needs it | It's the only park table and nothing reads it yet. Load it into main when a view first joins `park_id`. |

### Migration (sketch, not done here)

1. `hist.game_logs` to `games`. Its readers today are `detect/historical.py`,
   `detect/drought.py`, the `cli.py` health check (line 143),
   `private/hist_status.py` and the `coverage.py` DomainSpec behind
   `ONE_RUN_HISTORY`. `detect/offseason.py` names it only in a comment and reads
   `hist.standings`. Tests depend on it too: `tests/test_drought.py` builds a
   `hist.game_logs` table and `tests/conftest.py` builds a `game_logs` fixture. First, a parity check: Padres games 1990-2024 in both,
   with equal per-season counts and W-L. `hist.game_logs` (1990-2024, 80,798 rows)
   uses Baseball-Reference codes (`SDP`), which match through `bref_code` in
   `xw_team_season`. Then repoint the readers, the DomainSpec and the test fixtures in one commit.
   `ONE_RUN_HISTORY`'s window widens from 1990 to 1969. Remove the hist reads
   last. If parity fails, stop and name the games.
2. Per-player Statcast event tables to views over the league table. 21 modules
   read `statcast_pitches`, `statcast_batter_pitches` or `statcast_batted_balls`.
   These tables are not Padres-only: the batter tables hold every qualified
   hitter league-wide, and that population sits behind every split and
   percentile the engine ranks. First, C9 checks every row in all three tables
   (not just Padres rows) against `statcast_all_pitches`, on the columns
   detectors read. Then, once the league table gets a daily append, each table
   becomes a view of the same name that keeps today's shape and population: it
   filters to the same rows (Padres pitchers; qualified hitters by the same
   `qualified_batter_ids(min_pa=100)` rule; balls in play for
   `statcast_batted_balls`), renames and casts `batter BIGINT` to
   `batter_id INTEGER`, and adds `batter_name` from the register. None of the
   21 modules changes. Widening a population to all batters changes every split
   and percentile, so it's a separate decision for Rob, made explicitly and
   never as a side effect of this step. This step waits on the daily append,
   which doesn't exist yet.

## 5. `can_support` after v25

| Capability | Backed by | Window | Blocked when |
|---|---|---|---|
| `GAME_HISTORY` | `games` | 1871-2025 | Any regular season missing, or C7 fails |
| `ONE_RUN_HISTORY` | `games` (was `hist.game_logs`) | 1969-2025 for the Padres | Migration parity (step 1) fails |
| `TEAM_SEASON_HISTORY` | `team_seasons` | 1871-2025 | C6 or C7 fails |
| `STATCAST_HISTORY` | `statcast_thrown_pitches` | 2015-2026 | C8 fails |
| `SWING_PATH_CHANGE` | `bat_tracking_coverage` | Baseline 2024 on | No `full_season` baseline before the subject season |
| `BATTING_STANCE` | `batting_stance` | 2023-2026 | Unchanged |
| `PLAY_BY_PLAY_HISTORY` (shipped in fa811e7) | `retrosheet_events` | 1908-2025 | C11 fails |
| `CROSS_SOURCE_PERSON` (new) | `xw_person` | n/a | C1-C5 fail, or the claim's person is in `xw_unmapped` |

Any claim whose SQL joins two sources on a person also needs `CROSS_SOURCE_PERSON`.
That covers a Retrosheet line next to a Statcast line, or Lahman next to bWAR.

## 6. Checks that prove each join

Each check is a SQL query that returns failing rows, so an empty result is a
pass. They run in `pad coverage` on the iMac. Tests on the laptop cover the view
logic against small fixtures, because the laptop holds no data.

| # | Check | Pass |
|---|---|---|
| C1 | Every Statcast `batter`, `pitcher`, `fielder_2`..`9` and `batting_stance.player_id` maps to a person | 0 unmapped |
| C2 | Every Retrosheet game-log and event person ID maps | 0 unmapped (umpires may need an allowlist; measure first) |
| C3 | Every `lahman_people.playerID` maps (24,270 people: 22,995 with a `bbrefID`, 23,373 with a `retroID`) | Unmapped IDs equal a hand-reviewed allowlist, each entry with a reason; a new one fails. The first run's output is a review list and doesn't become the baseline on its own. |
| C4 | Every bWAR `bref_id` maps | Same rule as C3 |
| C5 | `xw_ambiguous`, including any bWAR `mlb_id` that disagrees with the register | Empty |
| C6 | `main.standings` 2010-2025 joins `team_seasons` one-to-one through `xw_team_season`, with equal W-L | 480 rows, 0 differences |
| C7 | Game-log W-L vs Lahman W-L where `in_retrosheet_major_logs` | The difference set equals `history_known_disagreements` exactly; a stale entry fails too |
| C8 | `statcast_thrown_pitches` regular season vs MLB `numberOfPitches` | Equal for 2016-2026; 2015 within the loader's tolerance |
| C9 | Every row of `statcast_pitches`, `statcast_batter_pitches` and `statcast_batted_balls` vs `statcast_all_pitches` | Every key present, values equal on the columns detectors read |
| C10 | `hist.game_logs` vs `games`, Padres 1990-2024 | Equal per-season counts and W-L |
| C11 | `retrosheet_events_by_season` | `games_with_events <= games` every season, and `complete` matches |
| C12 | `bat_tracking_coverage` | 2023 `full_season = false`; 2024 on `true` |

C8 needs the MLB API, so it runs at load time in the loader, as it does today, and
`pad coverage` reads the result it recorded in `ingest_runs` rather than calling out.

## 7. Build plan

| Step | Work | Estimate |
|---|---|---|
| 1 | Fetch the register on the iMac at a pinned commit; `people_register` DDL; private loader; measure how many Lahman and Retrosheet IDs it covers | 2 hours |
| 2 | `team_franchise_seed` rows, `xw_team_season`, C6, and `history_reconcile.py` switched to team-by-team | 2 hours |
| 3 | v25 typed DDL for the history tables; loaders switched to `INSERT ... BY NAME` | 4 hours of code, then a reload on the iMac. I haven't timed the reload: Statcast and events are the long ones. Plan on an evening. |
| 4 | `xw_person`, `xw_unmapped`, `xw_ambiguous`, C1-C5; a person reviews every C3/C4 allowlist entry by hand, with a reason recorded for each | 3 hours, plus review time that depends on the unmapped count |
| 5 | Conformed views (section 3) and C7, C8, C11, C12 | 3 hours |
| 6 | `coverage.py` contract update (section 5), new capabilities and tests | 2 hours |
| 7 | Migration 1 (`hist.game_logs`), gated on C10 | 3 hours |
| 8 | Migration 2 (per-player Statcast tables to same-population views), gated on C9 and the daily league append | Half a day, after that append exists |

That's about three working days through step 7. Steps 1-2 and 3 don't depend on
each other. Everything after step 4 depends on 1-4.

## Open before approval

Two iMac probes settled the inputs this design depends on. What's left gets
measured during the build, not before approval:

- Whether `data/chadwick_register/` exists on the iMac, and which register
  commit to pin (step 1).
- How many Lahman and Retrosheet IDs the full register covers (step 1). That
  count sizes the hand review for C3 and C4.
- Whether C2 needs an umpire allowlist (step 4).
- Register license. The Chadwick register is ODC-BY. Credit it next to Lahman's
  CC BY-SA 3.0 note wherever history-backed numbers are published.
