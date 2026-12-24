# Data modeling layer: design for approval

Status: approved December 11, 2026. Steps 1-2 are built and pass on the iMac (620e2c2). Steps 3-5 are built and tested on fixtures on the laptop, not yet run on the real database (no write to `padres.db` has happened since the step 3 reload). Steps 5-6 were revised after four referee BLOCKs and a fifth review: team results are withheld in the data, not by a caption label. Schema v25.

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
| D2 | The team key is Lahman's `(yearID, franchID)`. One small seed table maps MLB API `team_id` and Statcast abbreviations onto it. Retrosheet and Baseball-Reference codes already sit in `lahman_teams`. The one exception is the 1920-1948 Negro League clubs MLB lists and Lahman lacks: they have no `franchID`, so `team_seasons` keys every row on `(season, team_key)`, where `team_key` is Lahman's `teamID` or `'mlb:' || team_id` for those clubs, and their `franch_id` is NULL. |
| D3 | Every history table gets typed DDL in `storage/schemas.py` (v25). The private loaders keep the download and parse steps but switch from `CREATE OR REPLACE TABLE AS` to `INSERT ... BY NAME` into those tables. That insert fails only on an extra column: it rounds a DOUBLE into BIGINT, casts an INTEGER into VARCHAR and fills a missing column with NULL. Section 2 says how each loader catches drift before it inserts. |
| D4 | Agents query conformed views, not raw tables. Each trap below becomes a column or a filter in a view. A test enforces it for `src/`: any module outside `storage/` that names a raw history table (`lahman_*`, `negro_league_*`, `retrosheet_*` other than the views `retrosheet_events_matched` and `retrosheet_events_by_season`; raw `retrosheet_events` is matched by exact name at identifier boundaries) or the conformed `team_seasons` and `games` views fails, unless it's on a short allowlist with a reason. Today that list has three entries: `detect/offseason.py` reads `retrosheet_transactions`, which has no conformed view; `detect/drought.py` and `detect/historical.py` read `games` for the Padres alone, after migration 1. It binds `src/` producers only. Ad hoc SQL, such as the deep-dive skill's queries, can still read `lahman_teams` and `lahman_pitching` directly, and no code reaches that path (DuckDB can't revoke a column). Closing it means telling those skills to read `team_seasons`, which is a process control and Rob's to make. |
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
gets pinned to one register commit. `events_load.py` does not pin the
Retrosheet mirror today: `data/retrosheet_chadwick` was at commit 118094b on
December 12, and nothing records it. The register sits at 836c6e8, so the two
can be out of step. `private/imac_queue.py` pulls an unpinned `master` today. That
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
| `retrosheet_events` | table | `(GAME_ID, EVENT_ID)` | 161 columns: the 160 from cwevent plus `season`. Loaded with the three duplicate games handled as described in Open items. |
| `statcast_all_pitches` | table | `(game_pk, at_bat_number, pitch_number)` | 120 columns (8,565,721 rows today). The DDL keeps the loaded types, BIGINT for IDs and `season`, so v25 needs no cast on reload. |
| `batting_stance` | table | `(player_id, season, bat_side)` | DDL moves from `stance_load.py` unchanged. |
| `batting_stance_daily` | table | `(game_date, player_id, bat_side)` | Savant's stance averages for one day, from `pad ingest savant-days stance`. A doubleheader is one row. A negative `stance_angle` is open. Past days carry hindsight: the swing cutoff behind each average comes from the whole season. No detector or capability reads it yet. |
| `pitcher_body_daily` | table | `(game_date, player_id, pitch_hand)` | Arm angle, shoulder and body position for one day, from `pad ingest savant-days pitcher-body`. `release_ball_z` and `arm_angle` repeat the pitch table; only the sideways body and shoulder columns add information. No reader yet. |
| `lahman_*` (27) | tables | natural keys, e.g. `lahman_people(playerID)`, `lahman_teams(yearID, teamID)`, `lahman_batting(playerID, yearID, stint)` | Column names stay Lahman's so the readme still applies. |
| `statcast_bat_tracking`, `retrosheet_events_by_season` | views | | Move from the loaders into `schemas.py`. |
| Section 1 and 3 views | views | | `xw_*`, conformed views. |

### Catching source drift before the insert

A schema check on the combined read doesn't work for a multi-file load. With
`union_by_name=true`, `DESCRIBE` shows only the merged schema: a file missing a
column comes back as NULL, and a file with a different type is cast to the
merged one. Each loader gets the check that fits how it reads, and this is
settled before step 3:

| Loader | Reads | Check |
|---|---|---|
| `statcast_history_load.py` | many parquet files, `union_by_name` | Read each file's own schema (`parquet_schema()` per file) and compare it with the DDL. A missing column passes only if it's on `schema_allowed_gaps`, a public seed of `(table, column, last_season_missing, reason)`, for example the bat-tracking columns before mid-2023. Any other missing column, any extra column, or any type that differs fails the load. |
| `events_load.py` | one CSV per season, `union_by_name` | Each file's header must equal cwevent's fixed field list for `-f 0-96 -x 0-62`, and the read declares every column type, as the game-log loader does, so there's no type sniffing to drift. A value that doesn't parse fails the load. |
| `gamelogs_load.py` | declared types already | Comparing the DDL with itself proves nothing. The loader's existing guards stay: strict field count, strict parsing, every season present. |
| `lahman_load.py` | one CSV at a time | `DESCRIBE` on the single read against the DDL works here: any missing, extra or differently typed column fails. |
| `stance_load.py` | one CSV per season | Already checks the header against a fixed column list and fails on a mismatch. |

The loaders stay in `private/` (open skeleton, closed brain). Only the DDL and
views are public, and the DDL holds no data.

## 3. Conformed views: where the traps live

| View | Built on | Trap it encodes |
|---|---|---|
| `statcast_pitch_events` | `statcast_all_pitches` + `xw_person` | Adds `is_automatic` (`description IN ('automatic_ball', 'automatic_strike')`), `batter_key`, `pitcher_key`. Keeps every row. |
| `statcast_thrown_pitches` | `statcast_pitch_events WHERE NOT is_automatic` | Automatic balls and strikes (no-pitch IBB from 2017, pitch-clock calls from 2023) aren't thrown pitches. With them excluded, regular-season counts match MLB's `numberOfPitches` exactly for 2016-2026. Pitch counts, rates and "pitches thrown" claims read this view only. |
| `bat_tracking_coverage` | `statcast_bat_tracking` | Per season: first and last tracked date, swings and a `full_season` flag. 2023 is `false` because Savant started tracking mid-season. A change claim needs a `full_season` baseline, so the earliest baseline is 2024. |
| `games` | `retrosheet_game_logs` + `xw_team_season` | `game_type` from `source_file` (a four-digit file is regular season; the others are postseason and All-Star), `home_franch`, `visitor_franch`, the winner from scores, and the forfeit winner from `forfeit_info`. |
| `team_seasons` | `lahman_teams` + `games` + `history_known_disagreements` + `negro_league_teams` | One row per team-season on either list, keyed `(season, team_key)` (D2). Two league flags: `in_retrosheet_major_logs` (`lgID IN ('NA','NL','AL','AA','UA','PL','FL')`) matches the leagues Retrosheet's major-league game logs cover and exists only for the game-log comparison (C7). `mlb_official_major` follows MLB's 2020 definition: NL, AL, AA, UA, PL and FL, plus the Negro Leagues of 1920-1948 (`NNL`, `ECL`, `ANL`, `EWL`, `NSL`, `NN2`, `NAL`), and not the 1871-1875 National Association, which MLB doesn't recognize. Other Lahman leagues (`INT`, `IND` and so on) have both flags false. Then Lahman `W, L` (which leave forfeits out), game-log `gl_w, gl_l`, and `disagreement` (NULL, `forfeit` or `unexplained`). For 1920-1948 the Negro League rows follow both lists: a club MLB lists that Lahman lacks gets an identity-only row (`source = 'mlb_api'`), and a Lahman club MLB doesn't list keeps its row with `mlb_listed = false`, so club counts can follow MLB's 384 and nothing is dropped. A record claim for a flagged season names its source. |
| `retrosheet_events_matched` | new view | The event rows of games that match a regular-season game-log row (a semi-join over `retrosheet_events`, so it carries every event row of a matched game, not a game list), with `league_tag`. Event claims read this view, never raw `retrosheet_events`. `events_load.py` reads every `.EV*` and `.ED*` file (the `.ED*` ones are deduced games), and the Chadwick season folders hold postseason and All-Star files (`.EVE`, such as `1935WS.EVE`, `1990ALCS.EVE`, `2010ALD1.EVE`, `2010AS.EVE`), so those games are in the table. They match a postseason or All-Star game-log row, not a regular-season one, and the view leaves them out. The Federal League's 1914-1915 games (`.EVF` files such as `1914BUF.EVF`) are also in the table; they match four-digit game-log rows and count as regular season, so a matched-view claim across 1914-1915 says "game-log leagues", never "AL/NL". |
| `retrosheet_events_by_season` | existing view, extended | `retrosheet_events` holds games outside the game-log leagues. Measured on the iMac (December 12) against every game-log row, postseason and All-Star included, so the unmatched count under a regular-season-only match, which step 5 recounts, will differ: postseason and All-Star event games are then classed as such, not unmatched, and this count is the upper bound for the unmatched class: 2,170 event games from in the 1920s to 1940s have no game-log row (94 in the 1920s, 1,083 in the 1930s, 993 in the 1940s), and their home codes are Negro League clubs (`KCM`, `PH5`, `CAG`, `BLG`, `NW2`, `HOM`, `BIR`); the 1900s, 1910s, 1950s and 1960s add 9, 10, 8 and 1, which are unexplained: they could be AL/NL or Federal League games that fail the key match (a suspended game, say), so they are not called other-league games until a cause is shown. The view counts `games_with_events` only for event games that match a regular-season game-log row (same season, date, home team and game number, counted as distinct event games, so a doubleheader with events for one game counts once; against `retrosheet_game_logs` rows whose `source_file` is four digits, the rows `games` counts, so a postseason or All-Star event game can't offset a missing regular-season game), adds `other_games_with_events` for every other event game (`other_games_with_events`, the sum of three columns: `postseason_games_with_events`, `allstar_games_with_events` and `unmatched_games_with_events`), and computes `pbp_share = games_with_events / games` and `complete = games_with_events = games` from the matched count, so Negro League games can't hide missing game-log-league games. Each event game also gets a `league_tag`: its home code joins `xw_team_season` (and, for 1920-1948, the C13 club crosswalk) to a `team_seasons` row, and the tag is that row's league, `negro_league` for the seven Negro Leagues, or `unknown` when the code resolves to no club. |

Phrasing rules follow from the columns, and the scope guard will enforce them:

- Play-by-play claims start in 1908, the first season where every logged game
  has events. Before that the record is game logs only, apart from a few games
  in 1900, 1903 and 1905-1907, which are too few to support a claim.
- A team record from a `disagreement` season cites Lahman and says the game logs
  differ.
- "Major league" in a claim means `mlb_official_major`. A claim that leans on
  the game logs, or on Retrosheet's coverage, says so, and its scope is
  `in_retrosheet_major_logs`, which includes the National Association and leaves
  out the Negro Leagues.
- 1920-1948 Negro League team results stay out of every claim. Lahman has W,
  L and G for all 344 of its rows (probe 3), but nothing checks them: C6
  covers only 2010-2025, C7 leaves them out, and no MLB team-record source is
  loaded. A Negro League team-result claim waits for one.
- A league-wide team claim whose window touches 1920-1948 can't be read
  through `team_seasons`: the read fails ("touches" means any overlap, so
  1901-2025 touches and 1949-2025 doesn't). The same question with the
  withheld rows filtered out is a different claim: one worded "game-log leagues" (which includes the National Association, American Association, Union Association, Players' League and Federal League where the window reaches them), one that filters `lg_id` to AL and NL explicitly, or one
  franchise's. Worded "major league", "MLB", "all-time" or "ever" it
  overstates, because MLB counts the 1920-1948 Negro Leagues as major
  league. The engine can't see wording, so that case is a review item and
  not a code control (the hole below). The design's cost: "most wins by any
  team since 1906" gets answered as a game-log-leagues claim (the window includes the Federal League), an explicit AL/NL one or one from 1949, not as
  "major league".
- Earlier versions relied on a caption label and failed review three times:
  it depended on every producer calling one helper, and on a guard that
  sees two strings. This version enforces in the data and tests the outcome.
- The controls, from data to outcome (steps 5 and 6):
  - The withholding view. In `team_seasons`, every column that records a
    result (`G`, `W`, `L`, `Rank`, `DivWin`, `WCWin`, `LgWin`, `WSWin`, `R`,
    `RA`, the batting and pitching totals, `gl_w`, `gl_l`) is written as
    `CASE WHEN withheld THEN error('1920-1948 Negro League team results are
    withheld') ELSE <column> END`. `withheld` is an internal CTE column, not
    part of the view's output, so no query can filter on it. DuckDB
    evaluates the projection only on rows that survive the filters, so a
    query for one team, for 1949 on, or for `lg_id IN ('AL', 'NL')` runs.
    A query whose rows include a withheld one fails: `max(W)` over all
    seasons, a rank over 1901-2025, a Pythagorean record from `R` and `RA`,
    and `SELECT *` too. I checked this against DuckDB on a four-row fixture.
    The capability gate needs no new arguments, so `can_support`, its 12
    call sites in `src/`, `tests/test_coverage.py` and `pad coverage --can`
    stay as they are.
  - The scan engine. The registry is not what keeps it off history tables.
    `scanner.py:1035-1043` builds its metrics from `discover_metrics(conn)`, and
    its comment says the registry "is ignored as a metric source".
    `load_registry` feeds only `.scan`: `cli.py`, `base.py`, `pitching_change.py`,
    `learn/features.py` and `app/chains.py` read nothing else, and no `src/`
    reader of `Registry.metrics` exists. What holds the scan engine to its
    tables is two fixed sources. `discovery.py:148-153` holds the tuples
    `_PERCENTILE_TABLES` and `_EXPECTED_GAPS`. `scanner.run` also calls
    `_scan_aggregates` (`scanner.py:572-605`), which runs `BATTER_AGGS` over
    `statcast_batter_pitches` (`aggregates.py:114-148`) under literal table
    names, so a history table added there trips the D4 test. Nothing tests
    the discovery tuples today. Step 6 adds a test that `discover_metrics` returns metrics from
    those tuples' tables only, so widening discovery to the whole schema fails
    it. The scan engine also skips any metric whose grain isn't
    `player_season` (`scanner.py:189-199`) and applies the Padres focal filter;
    neither is a control on history tables. A registry deny rule would guard
    config nothing reads, so there is none. If a future change makes the scan
    engine read `Registry.metrics`, that change adds the rule and a loader
    check that runs `validate.py`'s fragment check on `derived_expr` and
    `filter_sql`. Today the scanner pastes both into its SQL verbatim
    (`scanner.py:98-109`) and `registry._parse` checks neither: an in-memory
    test with `table=player_season_pitching` and a `derived_expr` holding a
    `SELECT SUM(...) FROM lahman_pitching` subquery returned the planted club
    total as a player's value. A table deny list does not stop a subquery.
  - The hypothesis path. A hypothesis spec goes through `to_metric_spec()` and
    never touches the registry. `validate.py` allowlists any live table,
    raw `lahman_teams` and `lahman_pitching` included. A club sum is blocked
    there today only by the fixed `player_id` default and the
    `select`/`from`/`group` keyword ban. `validate.py` gets a deny list for
    `lahman_*`, `negro_league_*`, `retrosheet_*`, `team_seasons` and `games`.
    `HypothesisSpec` has no `id_col` field (`to_metric_spec()` takes the
    `player_id` default), so no team-column rule is needed. Its fragment check already covers
    `derived_expr` and `filter_sql`, which is why a subquery fails there.
  - The D4 test, extended (the D4 row in the decisions table governs: modules under
    `storage/` are exempt, since `storage/coverage.py` and `storage/history.py`
    name raw tables by design). A `src/` module outside `storage/` that names a raw history table
    (`lahman_*`, `negro_league_*`, `retrosheet_*` except the two events views,
    with raw `retrosheet_events` matched by exact name, at identifier boundaries, since
    `retrosheet_events_by_season` starts with `retrosheet_events`, so a module
    reading the exempt views can't also read the raw table unnoticed) or a conformed team view
    (`team_seasons`, `games`) must be on an allowlist with a
    reason, and an entry that names `negro_league_season_stats` or
    `lahman_pitching` also fails if its SQL literals group by a team column
    (`team_id`, `teamID`, `team_key`). Today the only modules that name
    `lahman_*` or `negro_league_*` are `storage/coverage.py`,
    `storage/schemas.py`, `storage/history.py` and `storage/history_tables.py`, and the one other raw
    reader, `detect/offseason.py`, reads `retrosheet_transactions`. The
    check reads literals only, so SQL assembled from fragments escapes it. It
    matches `team_seasons` as any string literal, since no `src/` literal
    equals it today. It matches `games` only after `FROM` or `JOIN` in a SQL
    string literal, including across newlines in triple-quoted SQL, never as a
    bare word (`games` is a JSON key in `ingest/mlb_api.py` and
    `historical.py`). It also matches a literal first argument of `resolve_table(conn, "...")`
    and a module constant whose value is a bare history-table name. A grep finds
    18 `resolve_table(` uses outside its definition (one inside an f-string) and 7
    `_tbl(conn, ...)` calls through the alias in `detect/statcast.py:35`; only 5
    direct calls pass a literal and the rest pass variables (`metric.table`, `table`, `spec.table`). The test matches the
    `_tbl` alias too, with single or double quotes around the literal
    (`detect/statcast.py:265` uses single quotes inside an f-string), but variable arguments escape; those are covered by the
    discovery-tuple test and `validate.py`'s deny list. A table name built from fragments still escapes. A plain-word match would misfire: `team_seasons` is a Python
    function name in `study/travel.py` and `export/travel.py`, and `games` is an
    alias in `detect/park.py` and a word in 35 modules. Today no `src/` module reads
    either view in SQL, because neither exists yet, so the allowlist starts with
    the one `retrosheet_transactions` entry.
  - The canary, narrowed. A fixture for every detector's inputs isn't
    feasible: the detectors catch exceptions in 58 `except Exception`
    handlers (48 in `detect/*.py`, 10 in `detect/hypothesis/`), and their input
    tables number in the dozens. A detector reaches a history table by naming it
    (the D4 test sees that), through discovery (the fixed tuples and their test)
    or through the hypothesis path (the validator rule). So the canary runs
    only the allowlisted modules, the scan engine through `discover_metrics`
    and the hypothesis validator, over a fixture of history tables. The scan
    engine part exercises discovered metrics; the example registry feeds it
    nothing. The fixture plants club-level values that come out only from a
    team sum: a total, a win percentage, a W-L gap and a Pythagorean record
    built from planted R and RA. The test fails if any appears in a candidate's
    `facts_json`. It can't recognize a rank, which has no signature; a rank
    needs a league-wide read, and the view fails that. The test also wraps
    the connection so any error carrying the withholding message is recorded
    before a detector's handler swallows it. A recorded hit fails the test
    unless the detector is on a short reviewed list that reports the refusal
    visibly. That tells a swallowed refusal from a clean pass.
    `DuckDBPyConnection` is a C extension and can't be subclassed, so the
    wrapper is a proxy object: its `execute()` calls the real one, records any
    withholding error, re-raises it, and returns the proxy itself, so a chained
    `conn.execute(...).fetchall()` stays inside it. The error raises at
    `execute()` for a materialized query (confirmed on DuckDB 1.5.3), but a
    `conn.sql()` relation raises only at fetch, and the proxy doesn't cover
    that. No `detect/` module calls `conn.sql()` today; one that starts to
    would need the proxy extended.
  - The hole that stays. `WHERE lg_id IN ('AL','NL')`, `season >= 1949` and
    a franchise filter all run, and a 1901-2025 ranking built from one of them
    silently leaves the Negro Leagues out. `verify.py:375-390` fires only
    when the framing says "negro league" or "1920-1948", so "most wins since
    1906" is never caught there, and no code sees claim type. Today no
    `src/` reader of team results reaches back before 1949. The review trigger
    is the extended D4 test: a new `src/` module that names `team_seasons` or
    `games` has to join the allowlist with a reason, which forces a look at its
    window and league filter. Reading the filter itself is still a human's job,
    so this stays a process control and the design doesn't call it a code one.
  - The existing 1920-1948 rule in `verify.py` stays as it is, apart from its
    comment, which says the engine holds the AL/NL record only from 2010.
    That's stale, and step 6 fixes it. No label rule gets added.
- Negro League player claims read MLB's official 1920-1948 record in
  `negro_league_*`. C13 lets a claim say which clubs played a major-league
  season; it says nothing about how they did.

## 4. Which source wins

| Question | Winner | Why |
|---|---|---|
| A game's result, 1871-2025 | `games` (Retrosheet) | Complete through 2025 and reconciled to Lahman, apart from 25 known seasons. |
| A game's result, current season | `game_schedule` / `game_box` (MLB API) | The only fresh source. It carries `game_pk` for joining to Statcast. |
| A team's season record | `team_seasons.W/L` (Lahman) | The official totals. Game logs are for derivations such as one-run games and streaks. |
| A pitch, any team, 2015 on | `statcast_thrown_pitches` | League-wide, all columns, count-checked. |
| A pitch in this season's games, for the players the engine tracks | The per-player event tables, until the league table has a daily append | They're fresher. `statcast_pitches` holds Padres pitchers; `statcast_batter_pitches` and `statcast_batted_balls` hold every qualified hitter (100+ PA, league-wide) through `LEAGUE_GROUPS` in `ingest/statcast_events.py`. Every row must match the league table's on the strict columns (check C9). |
| A player's career counting line where the API has no season | Lahman | The API's windows differ by endpoint. Player season hitting for the Padres reaches back to 1969 (`pad ingest history --start 1969`; step 4 confirms the first season in the data). Transactions and the schedule start in 2010. |
| A player's season line that `player_season_*` holds | `player_season_stats` (MLB API) | The live spine. Lahman cross-checks it. |
| Value, "all-time", "first Padre ever" | bWAR | Unchanged. The only source that earns those claims. bWAR's "all-time" includes Negro League seasons in its own coverage, a different population from the game-log-leagues scope of play-by-play and team-result claims, so a claim that mixes the two says which it uses. |
| Transactions | `retrosheet_transactions` up to 2009, `mlb_transactions_league` from 2010 | Unchanged windows. |
| An event inside a game, 1908-2014 | `retrosheet_events_matched` | Every logged game has events from 1908 on. Statcast takes over in 2015. |
| Statcast season aggregates (`statcast_batting_expected`, `statcast_batter_percentile_ranks`, `statcast_batter_exitvelo_barrels`) | main | Both databases have these tables. Main is the fresh ingest. `resolve_table()` (`detect/sql.py`) picks a whole table: main whenever main has any rows, hist only when main is empty. It never falls back season by season, so a season missing from main is missing, and the coverage gate has to catch it. |
| Plate-appearance history (`hist.retrosheet_pa_matchups`, `hist.retrosheet_game_appearances`) | `retrosheet_events_matched` in main | The hist tables are older derivations. A December 10 check (in `private/ideas.md`) found `retrosheet_pa_matchups` covers only 2010-2024 with no batter ID. Appearances and matchups become views over the events. Nothing in `src/` reads the hist copies. |
| Ballparks (`hist.retrosheet_parks`) | hist, until a park claim needs it | It's the only park table and nothing reads it yet. Load it into main when a view first joins `park_id`. |

The 2010 window for the API repeats in three more places. The comment at
`verify.py:375` is fixed in step 6. `tests/test_readme_visuals.py:32-38` pins
`"api": 2010` and asserts that CLAUDE.md holds "2010+"; both describe the
endpoints that start in 2010, so the test changes with the wording, in step 6.
CLAUDE.md's coverage row now reads "2010+ (Padres player seasons from 1969)", edited
with Rob's go-ahead after an iMac check: Padres hitting and pitching start in 1969,
the other 29 teams in 2010, and standings and the schedule in 2010. `docs/data-model.md:12`
still says "2010 to present" and merges into this file later.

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
   Four ingests fill them today, and their union is the population:
   - `ingest_roster_events` (`ingest/statcast_events.py`): every active Padres
     roster batter and pitcher, at any number of PA;
   - `ingest/pitch_staff.py`, for the pitching staff;
   - the single-player ingests in `cli.py`;
   - the qualified-hitter league fill (`LEAGUE_GROUPS`, 100+ PA), which may be
     partial for a season.

   `statcast_pitches` holds a rostered pitcher's whole season, March 1 to
   November 30, including pitches thrown for other clubs. A filter such as
   `qualified_batter_ids(min_pa=100)` would drop Padres hitters under 100 PA,
   who are the account's core subjects, so no rule-based filter reproduces this
   population.

   Decision: a view keeps today's population only through a membership table,
   `statcast_tracked_players(player_id, season, target_table, sources,
   display_name)`, written by those same four ingests at fetch time. Each view joins the league
   table to it, so the ingests stay the one place that decides who is in. Each
   view keeps today's column names and types: `pitcher_id`/`pitcher_name` for
   `statcast_pitches`, `batter_id`/`batter_name` for `statcast_batter_pitches`,
   and `player_id`/`player_name` for `statcast_batted_balls`, with Statcast's
   BIGINT IDs cast to INTEGER. Names come from that table's `display_name`, the
   string the ingest stored (Savant's "Last, First" or the roster's form), and
   not from the register.

   The ingests filter rows before storing them, and each view repeats the
   filter in its WHERE clause: `pitch_type IS NOT NULL` for `statcast_pitches`
   (`ingest_pitches`, `statcast_events.py:188`) and for
   `statcast_batter_pitches` (`ingest_batter_pitches`, line 280), and
   `type = 'X'` (balls in play) for `statcast_batted_balls` (line 90).

   Membership is tracked per table, because the two batter tables fill
   separately: each one-player CLI command writes one table (`cli.py` around
   line 854 for batted balls, 881 for batter pitches), the league fill runs each
   `LEAGUE_GROUPS` entry as its own pass in `sync.py`, and the tables' first
   dates already differ (2024-03-03 and 2024-03-20). The primary key is
   `(player_id, season, target_table)`, so a player-season sits in a view only
   if it's in that table, and can't join twice and double its rows. `sources`
   lists every ingest that wrote that player-season to that table.
   `display_name` is per table too, and each ingest overwrites it when it
   writes, matching today's behavior: every ingest deletes and reinserts by
   (player, season), so the stored name is the last writer's.

   Today's 2024-2026 rows were fetched before this table existed, so a one-time
   seed fills it from each current table on its own: that table's distinct
   `(id, season, name)` rows, with `sources = ['seed']` and no precedence across
   tables. Every view then prints the name its table holds today. C9 runs after
   the seed.

   C9 proves the views before cutover: for every season, the view and the old
   table hold the same row count per key, in both directions, and equal values
   on the strict columns. Counting per key catches a doubled row, which a
   key-set comparison can't see. Cutover waits on C9 and on the league table's
   daily append.

   Strict and revisable columns (December 13). The first real run failed C9 on
   386,819 rows with equal row counts. Two causes, both measured on the iMac:
   DOUBLE columns disagree in the 15th digit after the CSV round trip (plate_z on
   97,468 batter pitches, none beyond 1e-6), and Savant revised 2024 and 2025
   values after the per-player tables fetched them in June 2026. On thirteen
   dates across 2024, 2025 and 2026, every revised row checked matched a fresh
   Savant fetch and none matched the old table. All eight columns below were
   checked this way, estimated_woba on 26 rows and swing_length on 12. So C9 now compares DOUBLEs at 6 decimals, and leaves
   eight `statcast_batter_pitches` columns out of its hash: `pitch_type`, `zone`,
   `sz_top`, `sz_bot`, `delta_run_exp`, `bat_speed`, `swing_length` and
   `estimated_woba` (`C9_REVISABLE` in `storage/history.py`). `pad statcast
   check` reports their differences per column and season. Every other column,
   `type` included, stays strict, and a column added later is strict by default.

   This makes the cutover a data refresh as well as a migration. Detectors and
   exports read the current Savant values: delta_run_exp moves on most 2025
   batter pitches, 289 pitches change pitch class (mostly FC and SL trading
   places, which moves them between the fastball and breaking buckets), and 22
   cross the heart/chase zone line, across 79 player-seasons, none by more than
   13 pitches. Rob accepted this on December 13 ("Yes, re-export after"), on
   condition that every page reading these columns is re-exported after cutover
   and passes the page_numbers audit and the data nerd: duran-case, france-case,
   zone, chase-rate and home, plus the luck and bounce prototypes if they ship. Published `facts_json` stays
   as it was; a recompute after cutover won't match older candidates.

   Early spring and two accepted pitches (December 13). The next C9 run failed on
   39,170 rows, all row-count gaps and almost all spring games from March 1 to 14
   that the old tables hold and the views lack. pybaseball's `statcast()` moves any
   date before March 15 to March 15 for seasons after 2020 and returns nothing,
   so the league table never held those days; the per-player ingests used
   endpoints without that rule. `_fetch_day` now calls pybaseball's per-request
   function, which skips the rule. The step that fills the gap is one run per
   season with both ends given (without `--end` the command runs to yesterday):
   `pad statcast append --start YYYY-03-01 --end YYYY-03-14` for 2024, 2025 and
   2026. The nightly sync doesn't fill early spring during spring: its end date
   is the last completed regular-season game, so March 1 to 14 arrives in the
   first full sync after Opening Day.

   Two regular-season pitches differ apart from spring, and Rob accepted both on
   December 13. C9 skips each only while it shows exactly the rows recorded in
   `C9_ACCEPTED`, and fails if either changes or goes away.
   - Game 777636 (2025-06-05), at bat 53, pitch 8. The old table credits batter
     669127; Savant and the league table credit 669722. Both batted in that at
     bat. The old table has the row and the view doesn't, since 669722 isn't
     tracked.
   - Game 776152 (2025-09-27), at bat 36, pitch 3. The old table holds this pitch
     for no batter; Savant and the league table credit 666023, so the view has
     it and the table doesn't. Batters 553869 and 666023 both appear in that at
     bat.

   Still open, outside this approval. The March 15 rule applied to every season
   the league table was loaded for. `data/statcast_raw` has `.empty` markers for
   March 2015 to 2018, including days after March 15 but before pybaseball's
   listed season start (2018-03-22 to 03-28, for example). C9 can't see seasons
   before 2024, because no per-player table holds them. A season added to
   `statcast_tracked_players` later would read the league table as it is and
   miss those early-spring rows without any check failing.

   Rollback is a rename back plus recreating the indexes the cutover drops. The
   retired tables stop updating at cutover, so a rollback restores stale rows. Any change to the population, such as widening to
   all batters, changes every split and percentile, so it's Rob's call, made on
   its own and never as part of this migration.

## 5. `can_support` after v25

| Capability | Backed by | Window | Blocked when |
|---|---|---|---|
| `GAME_HISTORY` | `games` | 1871-2025 | Any regular season missing, or C7 or C14 fails |
| `ONE_RUN_HISTORY` | `games` (was `hist.game_logs`) | 1969-2025 for the Padres | Migration parity (step 1) fails |
| `TEAM_SEASON_HISTORY` | `team_seasons` (was `lahman_teams`) | 1871-2025; reads that include a 1920-1948 Negro League row fail in the view (section 3) | C6 or C7 fails |
| `NEGRO_LEAGUE_HISTORY` (unchanged) | `negro_league_season_stats` | 1920-1948 | Unchanged. It backs player claims. The table also carries `team_id` and pitcher decisions, so a club sum is possible; the controls in section 3 cover that, not this capability. |
| `NEGRO_LEAGUE_CLUBS` (new) | `team_seasons` identity columns, 1920-1948 Negro League rows | 1920-1948; club identity only, such as which clubs played a season | C13 fails. C13 blocks only this capability, so an unreviewed club crosswalk never blocks a Padres or AL/NL team claim. |
| `STATCAST_HISTORY` | `statcast_thrown_pitches` | 2015-2026 | C8 fails |
| `SWING_PATH_CHANGE` | `bat_tracking_coverage` | Baseline 2024 on | No `full_season` baseline before the subject season |
| `BATTING_STANCE` | `batting_stance` | 2023-2026 | Unchanged |
| `PLAY_BY_PLAY_HISTORY` (shipped in fa811e7) | `retrosheet_events` | 1908-2025. Step 5 adds a view, `retrosheet_events_matched` (event games that match a regular-season game-log row), and step 6 points this capability's table at it, so a claim reads games the game logs cover and the Negro League and unmatched games stay out. A season window can't exclude 1935 Negro League games, so a reader of raw `retrosheet_events` is caught by the D4 test, not by the window | C11 fails |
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
| C2 | Every Retrosheet game-log and event person ID maps | Same rule as C3, under allowlist source `retrosheet`. Rob chose it on December 12 after step 4 found 359 unmapped IDs, so "0 unmapped" could not pass. |
| C3 | Every `lahman_people.playerID` maps (24,270 people: 22,995 with a `bbrefID`, 23,373 with a `retroID`) | Unmapped IDs equal a hand-reviewed allowlist, each entry with a reason; a new one fails. The first run's output is a review list and doesn't become the baseline on its own. |
| C4 | Every bWAR `bref_id` maps | Same rule as C3 |
| C5 | `xw_ambiguous`, including any bWAR `mlb_id` that disagrees with the register | Empty |
| C6 | `main.standings` 2010-2025 joins `team_seasons` one-to-one through `xw_team_season`, with equal W-L | 480 rows, 0 differences |
| C7 | Game-log W-L vs Lahman W-L where `in_retrosheet_major_logs` | The difference set equals `history_known_disagreements` exactly; a stale entry fails too |
| C8 | `statcast_thrown_pitches` regular season vs MLB `numberOfPitches` | Equal for 2016-2026; 2015 within the loader's tolerance |
| C9 | Each per-player view vs the table it replaces, every season | Equal row count per key in both directions; equal values on the strict columns, DOUBLEs at 6 decimals; revisable columns reported per season, not blocking |
| C10 | `hist.game_logs` vs `games`, Padres 1990-2024 | Equal per-season counts and W-L |
| C11 | `retrosheet_events_by_season` | `games_with_events <= games` every season, counting only event games that match a regular-season (four-digit `source_file`) game-log row, and `complete` matches. Postseason, All-Star and unmatched event games are reported in `other_games_with_events` and never count toward `games_with_events`, so one can't offset a missing regular-season game. |
| C12 | `bat_tracking_coverage` | 2023 `full_season = false`; 2024 on `true` |
| C13 | Lahman's 1920-1948 Negro League team-seasons (344) vs `negro_league_teams` (384) | Every club-season on either side maps one-to-one through `negro_league_club_xw(season, mlb_team_id, lahman_team_id, reason)`, a hand-reviewed table. A club-season with no partner (at least 40, since the gap is net) appears there with a NULL partner and a reason. A many-to-one match, or a club-season missing from the table, fails. It covers club identity only; 1920-1948 Negro League team results stay out of every claim before and after it passes (section 3). |
| C14 | `games` | Every game's two teams join `team_seasons` with `in_retrosheet_major_logs = true`, so no Negro League game reaches `gl_w`, `gl_l` or `GAME_HISTORY` unflagged. |
| C15 | `retrosheet_events` | Every event game, `.EV*` and deduced `.ED*` alike, is classed as regular season (matches a four-digit game-log row), postseason or All-Star (matches another game-log row), or unmatched. Every unmatched event game is counted by season and `league_tag`, and every one is explained: its home code resolves to a Negro League or other known club outside the game-log leagues, or it sits on a short reviewed list with a reason. An `unknown` tag fails. This covers the 2,170 games of 1920-1948 and the 28 in the 1900s, 1910s, 1950s and 1960s, whose cause is not shown yet (a suspended or rescheduled game in the AL, NL or, for the 1910s, the Federal League failing the key match is possible). Step 5 builds the check and takes the count from the loaded data. |

C8 needs the MLB API, so it runs at load time in the loader, as it does today, and
`pad coverage` reads the result it recorded in `ingest_runs` rather than calling out.

## 7. Build plan

| Step | Work | Estimate |
|---|---|---|
| 1 | Fetch the register on the iMac at a pinned commit; `people_register` DDL; private loader; measure how many Lahman and Retrosheet IDs it covers | 2 hours |
| 2 | `team_franchise_seed` rows, `xw_team_season`, C6, and `history_reconcile.py` switched to team-by-team | 2 hours |
| 3 | v25 typed DDL for the history tables; the per-loader drift checks in section 2 and the `schema_allowed_gaps` seed; loaders switched to `INSERT ... BY NAME` | 6 hours of code, then a reload on the iMac. I haven't timed the reload: Statcast and events are the long ones. Plan on an evening. |
| 4 | `xw_person`, `xw_unmapped`, `xw_ambiguous`, C1-C5; a person reviews every C3/C4 allowlist entry by hand, with a reason recorded for each | 3 hours, plus review time that depends on the unmapped count |
| 5 | Conformed views (section 3), the events league split and C15 (2 hours), including the `error()` withholding, the `team_key` rows for MLB's extra Negro League clubs and `mlb_listed`; C7, C8, C11, C12, C13 (the `negro_league_club_xw` table, reviewed by hand) and C14; the raw-table test from D4 | 9 hours |
| 6 | The `coverage.py` contract (section 5), `CROSS_SOURCE_PERSON`, `NEGRO_LEAGUE_CLUBS` and the `TEAM_SEASON_HISTORY` move (1 hour); the shared deny list in `validate.py` and the `discover_metrics` table test, with tests (2 hours); the D4 test with its team-column check (2 hours); the canary harness with its proxy connection, history-only fixture and planted values (3 hours); the stale `verify.py` comment and the 2010 window repeats (1 hour) | 9 hours |
| 7 | Migration 1 (`hist.game_logs`), gated on C10 | 3 hours |
| 8 | Migration 2: `statcast_tracked_players`, the four ingests write to it, same-population views, gated on C9 and the daily league append | A day, after that append exists |

Steps 1-7 add up to 34 hours of code, four working days at the low end. On top of that come the reload on the iMac (untimed) and two hand
reviews whose size nobody knows yet: the C3/C4 allowlists and the C13 club
crosswalk, which has at least 40 unmatched club-seasons. If each review fits
in a day, the range is four to six working days. If step 1's coverage count
shows thousands of unmapped IDs, re-estimate then.

Steps 1-2 and 3 don't depend on each other. Everything after step 4 depends on 1-4.

## Open items

Three iMac probes settled the inputs this design depends on. Probe 3
(December 11) found W, L and G filled in for all 344 of Lahman's 1920-1948
Negro League team-seasons, and 384 club-seasons in `negro_league_teams`, so
MLB lists at least 40 more. Seasons differ sharply: 1932 has 20 clubs in MLB's
list against Lahman's 19 (EWL plus NSL), and MLB lists only 7 or 8 clubs
a season for 1934-1936. What's left gets measured during the build:

- Register coverage, measured (step 1, December 11). `people_register` holds
  528,405 people at commit 836c6e8. Of Lahman's 24,270 players, 23,442 map and
  828 don't, which sizes the C3 hand review. Of 20,345 Retrosheet event IDs,
  19,994 map and 351 don't, which is more than expected, since Retrosheet feeds
  the register. Step 4 broke it down (below).
- Measured in step 4 (December 12), on the real database with `hist` attached:
  C1 passes, so every Statcast and batting-stance ID maps. C2 fails on 359
  distinct Retrosheet IDs (75,218 rows), nearly all first seen in the 1920s to
  1950s; only one is an umpire (`hp_umpire_id`, one 1978 game), so C2 needs no
  umpire allowlist. 15 of the 359 appear in `lahman_people.retroID`, so Lahman
  knows them and the register doesn't. C2 took the C3/C4 allowlist rule (Rob, December 12),
  so those 359 are a review list too. C3 fails on the 828 Lahman IDs, all 1872 to 1900, 799 of
  them with neither a `bbrefID` nor a `retroID`. C4 fails on 113 bWAR IDs
  (160 rows, 1872 to 1948). C5 finds no bWAR `mlb_id` that disagrees with the
  register, 4 Lahman players whose `bbrefID` and `retroID` name two different
  people, and 21 people carrying two Lahman `playerID`s. Those 25 are a
  hand-review list. `BAT_LAST_ID` is a 0/1 flag, not a person, so it is not in
  the scan. Reading `xw_ids_seen` once takes about 160 seconds. It scans 24 ID
  columns of 16.5 million event rows, plus Statcast (10 ID columns), game logs
  (32), Lahman and bWAR. `run_checks` rebuilds the view for every check and C5
  reads it twice, so a full check run costs several of those reads. That is a
  full read, not the per-claim lookup, which nobody has timed. A loader-refreshed
  table is not built: `hist.bwar_player_seasons` is written by another repo and
  attached read-only, so no padres loader could notice when it changes and the
  table would go stale unseen. Revisit after step 6 exists: time the real access
  pattern against the view, and if a table is still needed, give it a freshness
  guard that fails visibly when any source changes, `hist` included.
- Decided (December 12, 2026, Rob, confirmed in this session): play-by-play claims cover only the leagues in
  the game logs, worded "game-log leagues" (or "AL/NL" only where the window excludes 1914-1915 and the claim is filtered to those two leagues), never "major league"
  (section 3 keeps that phrase for MLB's official majors, which include the
  Negro Leagues). The 2,170 Negro League event games of 1920-1948 stay in the
  events layer, carry `league_tag = 'negro_league'`, and are excluded from every
  play-by-play claim. The scope guard can't enforce this today:
  `check_scope_upgrade` reads framing and caption strings (`tweets/verify.py:330`,
  rules 373-390), not a league tag, so step 6 has to give it the tag or this
  stays a review item. The C2 reason for most of the 359 unmapped IDs then
  becomes "a player in event games outside the game-log leagues that the register doesn't carry", shown
  by the `league_tag` of the games each ID appears in. That reason is not
  written yet. This play-by-play rule is stricter than the team-claim wording in section 3, which allows an
  explicit AL/NL filter across 1914-1915: matched events include Federal League games, so a play-by-play
  claim that touches 1914-1915 says "game-log leagues" even where a team claim could filter to AL and NL.
- Step 5 as built (December 12): the Statcast views, `games`, `team_seasons` with the
  `error()` withholding, `retrosheet_event_games`, `retrosheet_events_matched`, the
  extended `retrosheet_events_by_season`, `history_known_disagreements` (25 rows, 2
  forfeit), `negro_league_club_xw` (empty until the C13 hand review), checks C7, C11,
  C12, C13, C14, C15 and the D4 test (`tests/test_raw_history_tables.py`). C8 is not a
  check yet: MLB's `numberOfPitches` is summed inside `statcast_history_load.py` at load
  time and stored nowhere a view can read, so C8 stays in the loader until a table
  holds it. `league_tag` on the matched view is the game log's `h_league`; C15 resolves
  an unmatched game's league through `xw_team_season`. Nothing has run on real data yet:
  expect C7, C11, C13 and C15 to fail on first run and become review lists.
- Steps 7 and 8 as built (December 12, schema v26, local commits only, not yet run on the
  real database). Migration 1: C10 compares `hist.game_logs` with `games` for the Padres,
  1990-2024, per season (games, wins, losses). `detect/drought.py` and
  `detect/historical.py` now read `games`, the coverage `ONE_RUN_HISTORY` capability moved to
  the Retrosheet game-log domain, and the test fixtures build `games` rows. The detectors keep
  their 1990 floor, so the published "since 1990" claims don't change; widening to 1969 is an
  editorial call. `historical.py`'s coverage label reads 1990-2025 now because `games` holds
  2025. Nothing drops `hist.game_logs`: it lives in `trades.db`, another project's file.
  Migration 2: `statcast_tracked_players` (primary key player, season, target table); the
  three base ingests record membership when they store rows and clear it on an empty fetch;
  the roster, pitching-staff, single-player and league-fill ingests pass their name as
  `sources`; `seed_tracked` fills it once from each table's own rows. The views
  `statcast_pitches_tracked`, `statcast_batter_pitches_tracked` and
  `statcast_batted_balls_tracked` repeat each ingest's filter and its March 1 to November 30
  window; C9 compares each with its table, rows per key both ways plus the strict columns
  (`ingested_at` is the one column a view cannot reproduce; the revisable columns are
  reported, not compared). Cutover runs only when C9
  and C10 both pass: it renames each table to `<name>_retired`, makes the original name a
  view, and leaves the retired tables for a later hand drop. After cutover the base ingests
  record membership and fetch nothing, since the nightly league append supplies the rows.
  `initialize` skips DDL for a name that is a view. The append (`pad statcast append`)
  replaces one day at a time in a transaction, leaves an empty day alone, re-fetches the last
  three days for Statcast's corrections, and fails loudly on any failed day. Population is
  unchanged.
- Ordering rule for the allowlists. No C2, C3 or C4 allowlist entry is written
  until the per-claim `xw_unmapped` lookup is wired into `can_support`. Today
  nothing reads `xw_unmapped`, and `coverage.audit` and `can_support` never call
  `run_checks`, so an allowlisted ID would open `CROSS_SOURCE_PERSON` with no
  per-person guard.
- Before any C2 reason is written, each of the 359 gets a cause: missing from
  the register, a version gap between the register (836c6e8) and the Retrosheet
  mirror (118094b), or a join defect. The 15 that Lahman's `retroID` knows get a
  byte-for-byte comparison against `people_register.retro_id`, because
  `register_load.py` applies `NULLIF` only, with no trim and no case folding.
  Nothing has yet shown that the register lacks them. First sort (December 12,
  read-only on the iMac): no ID matches the register after trimming and
  lowercasing, and none of the 15 Lahman-known IDs matches byte for byte, so
  trim and case are ruled out. 187 of the 359 have a register sibling with the
  same first five characters and a different suffix (`haywb102` against a
  different Haywood), and 172 have none. 144 first appear in the 1930s and 116
  in the 1940s. Whether a sibling is the same person renumbered or a different
  one needs names from the mirror's reference files, so no cause is final yet. A version gap is ruled out: the register's current head is the
  pin (836c6e8, December 2) and is newer than the mirror (118094b, August 12), and 0 of the
  359 map there. The unmapped IDs also fit the events layer holding Negro League and other
  games outside the game-log leagues (see `retrosheet_events_by_season`), whose players the register may not carry.
- Settled in step 3: `retrosheet_events` had 192 duplicate `(GAME_ID, EVENT_ID)`
  pairs, from three games (1935 PRG193512012, 1943 CI2194308030, 1945
  NY6194505230). Each game is listed twice in Retrosheet's own `.EVR` file for its
  season, and once more in the box-score-only `.EBR` file, which the loader skips.
  The 1943 and 1945 copies are identical (68 and 87 rows), so the loader keeps one
  copy and logs the count. The 1935 copies disagree on 90 of the columns across 37
  rows, so the loader leaves that game out (`EVENTS_EXCLUDED_GAMES`, with the reason)
  until someone decides which copy is right. Any other duplicate key fails the load.
- Whether the loaded game logs include any Negro League games. C14 answers it
  in step 5.
- Register license. The Chadwick register is ODC-BY. Credit it next to Lahman's
  CC BY-SA 3.0 note wherever history-backed numbers are published.
