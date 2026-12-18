"""History-layer views and the join-proof checks (docs/DATA_MODEL.md).

Views are created in dependency order. One whose base tables are missing is
skipped and named, never half-built. Readers on a read-only connection create
them as TEMP views; a writer creates them persistently. Each check is a query
that returns failing rows, so an empty result passes; a check whose inputs are
missing is ``not_run``, which never counts as a pass.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import duckdb

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class View:
    """A named view and the tables or views it reads."""

    name: str
    needs: tuple[str, ...]
    sql: str | Callable[[set[str]], str]


@dataclass(frozen=True)
class Check:
    """A join proof: ``sql`` returns failing rows; empty means pass."""

    name: str
    needs: tuple[str, ...]
    passes: str
    sql: str | Callable[[], str]


@dataclass
class CheckResult:
    """Outcome of one check, with up to ``SAMPLE`` failing rows."""

    name: str
    status: Literal["pass", "fail", "not_run"]
    failing: int = 0
    sample: list[tuple[object, ...]] = field(default_factory=list)
    detail: str = ""


SAMPLE = 20


def _scan(
    source: str, table: str, columns: tuple[str, ...], kind: str, season: str = "season"
) -> str:
    """One SELECT per ID column: each distinct ID, how often it appears, which seasons."""
    return "\nUNION ALL\n".join(
        f"SELECT '{source}' AS source, '{c}' AS id_column, '{kind}' AS key_kind, "
        f'CAST("{c}" AS VARCHAR) AS source_id, count(*) AS rows, '
        f"min({season}) AS first_season, max({season}) AS last_season, "
        f"CAST(NULL AS VARCHAR) AS person_key FROM {table} "
        f'WHERE "{c}" IS NOT NULL AND CAST("{c}" AS VARCHAR) <> \'\' GROUP BY 4'
        for c in columns
    )


_STATCAST_IDS = ("batter", "pitcher", *(f"fielder_{n}" for n in range(2, 10)))
_GAMELOG_IDS = (
    "hp_umpire_id", "1b_umpire_id", "2b_umpire_id", "3b_umpire_id", "lf_umpire_id",
    "rf_umpire_id", "v_manager_id", "h_manager_id", "winning_pitcher_id",
    "losing_pitcher_id", "saving_pitcher_id", "game_winning_rbi_id",
    "v_starting_pitcher_id", "h_starting_pitcher_id",
    *(f"{side}_bat{n}_id" for side in ("v", "h") for n in range(1, 10)),
)  # fmt: skip
_EVENT_IDS = (
    "BAT_ID", "RESP_BAT_ID", "PIT_ID", "RESP_PIT_ID",
    *(f"POS{n}_FLD_ID" for n in range(2, 10)),
    "BASE1_RUN_ID", "BASE2_RUN_ID", "BASE3_RUN_ID",
    "RUN1_RESP_PIT_ID", "RUN2_RESP_PIT_ID", "RUN3_RESP_PIT_ID",
    "REMOVED_FOR_PR_RUN1_ID", "REMOVED_FOR_PR_RUN2_ID", "REMOVED_FOR_PR_RUN3_ID",
    "REMOVED_FOR_PH_BAT_ID", "BAT_ON_DECK_ID", "BAT_IN_HOLD_ID",
)  # fmt: skip


def _lahman_ids_sql(present: set[str]) -> str:
    rejected = "xw_lahman_rejections" in present
    join = "LEFT JOIN xw_lahman_rejections j ON j.player_id = p.playerID" if rejected else ""
    k_bbref = (
        "CASE WHEN j.claim IN ('bbref', 'both') THEN NULL ELSE r1.person_key END"
        if rejected
        else "r1.person_key"
    )
    k_retro = (
        "CASE WHEN j.claim IN ('retro', 'both') THEN NULL ELSE r2.person_key END"
        if rejected
        else "r2.person_key"
    )
    return f"""
WITH cand AS (
    SELECT p.playerID, p.debut, p."finalGame" AS final_game,
           {k_bbref} AS k_bbref, {k_retro} AS k_retro
    FROM lahman_people p
    LEFT JOIN people_register r1 ON r1.bbref_id = p.bbrefID
    LEFT JOIN people_register r2 ON r2.retro_id = p.retroID
    {join}
), pairs AS (
    SELECT playerID, debut, final_game, k_bbref AS person_key FROM cand WHERE k_bbref IS NOT NULL
    UNION
    SELECT playerID, debut, final_game, k_retro FROM cand
    WHERE k_bbref IS NULL AND k_retro IS NOT NULL
    UNION
    SELECT playerID, debut, final_game, NULL FROM cand WHERE k_bbref IS NULL AND k_retro IS NULL
)
SELECT 'lahman_people' AS source, 'playerID' AS id_column, 'lahman' AS key_kind,
       playerID AS source_id, 1 AS rows, year(debut) AS first_season,
       year(final_game) AS last_season, person_key
FROM pairs
"""


_BWAR_IDS = """
SELECT 'bwar' AS source, 'bref_id' AS id_column, 'bbref' AS key_kind,
       CAST(bref_id AS VARCHAR) AS source_id, count(*) AS rows,
       min(year_id) AS first_season, max(year_id) AS last_season,
       CAST(NULL AS VARCHAR) AS person_key
FROM hist.bwar_player_seasons WHERE bref_id IS NOT NULL GROUP BY 4
"""

# (needs, sql) per source; a source whose tables are missing is left out of xw_ids_seen
# and named in the skipped list, so a partial database never looks complete.
_ID_SOURCES: tuple[tuple[tuple[str, ...], str | Callable[[set[str]], str]], ...] = (
    (("statcast_all_pitches",), _scan("statcast", "statcast_all_pitches", _STATCAST_IDS, "mlbam")),
    (("batting_stance",), _scan("batting_stance", "batting_stance", ("player_id",), "mlbam")),
    (
        ("retrosheet_game_logs",),
        _scan("retrosheet_game_logs", "retrosheet_game_logs", _GAMELOG_IDS, "retro"),
    ),
    (("retrosheet_events",), _scan("retrosheet_events", "retrosheet_events", _EVENT_IDS, "retro")),
    (("lahman_people", "people_register"), _lahman_ids_sql),
    (("hist.bwar_player_seasons",), _BWAR_IDS),
)


def _ids_seen_sql(present: set[str]) -> str:
    parts = [
        f"SELECT * FROM ({sql(present) if callable(sql) else sql})"
        for needs, sql in _ID_SOURCES
        if all(n in present for n in needs)
    ]
    seen = "\nUNION ALL\n".join(parts)
    return f"""
    WITH seen AS ({seen})
    SELECT s.source, s.id_column, s.source_id, s.rows, s.first_season, s.last_season,
           coalesce(s.person_key, m.person_key) AS person_key
    FROM seen s
    LEFT JOIN xw_register_ids m ON m.key_kind = s.key_kind AND m.key_value = s.source_id
    """


_BWAR_MLB = """
UNION ALL
SELECT 'bwar_mlb_id_disagrees', 'bwar', b.bref_id,
       format('bWAR mlb_id {} vs register {}', b.mlb_id, r.mlbam_id)
FROM (SELECT DISTINCT bref_id, mlb_id FROM hist.bwar_player_seasons WHERE mlb_id IS NOT NULL) b
JOIN people_register r ON r.bbref_id = b.bref_id
WHERE r.mlbam_id IS NOT NULL AND r.mlbam_id <> b.mlb_id
"""


def _ambiguous_sql(present: set[str]) -> str:
    extra = _BWAR_MLB if "hist.bwar_player_seasons" in present else ""
    skip = (
        "AND p.playerID NOT IN (SELECT player_id FROM xw_lahman_rejections)"
        if "xw_lahman_rejections" in present
        else ""
    )
    return f"""
    SELECT 'source_id_maps_to_many_people' AS kind, source, source_id,
           count(DISTINCT person_key)::VARCHAR AS detail
    FROM xw_ids_seen WHERE person_key IS NOT NULL
    GROUP BY source, source_id HAVING count(DISTINCT person_key) > 1
    UNION ALL
    SELECT 'person_has_many_ids_in_source', source, person_key,
           count(DISTINCT source_id)::VARCHAR
    FROM xw_ids_seen WHERE person_key IS NOT NULL AND source IN ('lahman_people', 'bwar')
    GROUP BY source, person_key HAVING count(DISTINCT source_id) > 1
    UNION ALL
    SELECT 'register_id_shared', key_kind, key_value, count(*)::VARCHAR
    FROM xw_register_ids GROUP BY key_kind, key_value HAVING count(*) > 1
    UNION ALL
    SELECT 'lahman_bbref_retro_disagree', 'lahman_people', p.playerID,
           'bbref -> ' || r1.person_key || ', retro -> ' || r2.person_key
    FROM lahman_people p
    JOIN people_register r1 ON r1.bbref_id = p.bbrefID
    JOIN people_register r2 ON r2.retro_id = p.retroID
    WHERE r1.person_key <> r2.person_key
    {skip}
    {extra}
    """


_NEGRO_LEAGUES = "('NNL', 'ECL', 'ANL', 'EWL', 'NSL', 'NN2', 'NAL')"
_MAJOR_LOGS = "('NA', 'NL', 'AL', 'AA', 'UA', 'PL', 'FL')"
# Every column of team_seasons that records a result. Each is withheld for a 1920-1948 Negro
# League row: the read fails instead of returning a number nobody has checked.
_RESULT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("G", "BIGINT"), ("Ghome", "BIGINT"), ("W", "BIGINT"), ("L", "BIGINT"),
    ("Rank", "BIGINT"), ("DivWin", "VARCHAR"), ("WCWin", "VARCHAR"), ("LgWin", "VARCHAR"),
    ("WSWin", "VARCHAR"), ("R", "BIGINT"), ("AB", "BIGINT"), ("H", "BIGINT"),
    ('"2B"', "BIGINT"), ('"3B"', "BIGINT"), ("HR", "BIGINT"), ("BB", "BIGINT"),
    ("SO", "BIGINT"), ("SB", "BIGINT"), ("CS", "BIGINT"), ("HBP", "BIGINT"),
    ("SF", "BIGINT"), ("RA", "BIGINT"), ("ER", "BIGINT"), ("ERA", "DOUBLE"),
    ("CG", "BIGINT"), ("SHO", "BIGINT"), ("SV", "BIGINT"), ("IPouts", "BIGINT"),
    ("HA", "BIGINT"), ("HRA", "BIGINT"), ("BBA", "BIGINT"), ("SOA", "BIGINT"),
    ("E", "BIGINT"), ("DP", "BIGINT"), ("FP", "DOUBLE"),
)  # fmt: skip
_WITHHELD_MESSAGE = "1920-1948 Negro League team results are withheld"


def _team_seasons_sql(_present: set[str]) -> str:
    lahman = ", ".join(f"t.{c} AS {c}" for c, _ in _RESULT_COLUMNS)
    nulls = ", ".join(f"CAST(NULL AS {ty}) AS {c}" for c, ty in _RESULT_COLUMNS)
    guarded = ", ".join(
        f"CASE WHEN withheld THEN error('{_WITHHELD_MESSAGE}') ELSE {c} END AS {c}"
        for c, _ in _RESULT_COLUMNS
    )
    return f"""
    WITH glg AS (
        SELECT season, team, count(*) FILTER (WHERE (forfeit_info IS NULL AND rf > ra)
                                               OR forfeit_info = side) AS gl_w,
               count(*) FILTER (WHERE (forfeit_info IS NULL AND rf < ra)
                                 OR (forfeit_info IN ('V', 'H') AND forfeit_info <> side)) AS gl_l
        FROM (
            SELECT season, v_team AS team, v_score AS rf, h_score AS ra, forfeit_info, 'V' AS side
            FROM retrosheet_game_logs WHERE regexp_full_match(source_file, '[0-9]{{4}}')
            UNION ALL
            SELECT season, h_team, h_score, v_score, forfeit_info, 'H'
            FROM retrosheet_game_logs WHERE regexp_full_match(source_file, '[0-9]{{4}}')
        ) GROUP BY season, team
    ), base AS (
        SELECT t.yearID AS season, t.teamID AS team_key, t.franchID AS franch_id,
               t.teamID AS lahman_team_id, t.teamIDretro AS retro_code, t.lgID AS lg_id,
               t.name AS name, 'lahman' AS source, x.mlb_team_id AS mlb_team_id,
               CASE WHEN t.lgID IN {_NEGRO_LEAGUES}
                    THEN x.mlb_team_id IS NOT NULL END AS mlb_listed,
               t.lgID IN {_MAJOR_LOGS} AS in_retrosheet_major_logs,
               (t.lgID IN ('NL', 'AL', 'AA', 'UA', 'PL', 'FL')
                OR (t.lgID IN {_NEGRO_LEAGUES} AND t.yearID BETWEEN 1920 AND 1948))
                   AS mlb_official_major,
               (t.lgID IN {_NEGRO_LEAGUES} AND t.yearID BETWEEN 1920 AND 1948) AS withheld,
               {lahman}, g.gl_w AS gl_w, g.gl_l AS gl_l, d.reason AS disagreement
        FROM lahman_teams t
        LEFT JOIN negro_league_club_xw x ON x.season = t.yearID AND x.lahman_team_id = t.teamID
        LEFT JOIN glg g ON g.season = t.yearID AND g.team = t.teamIDretro
        LEFT JOIN history_known_disagreements d
               ON d.season = t.yearID AND d.team_retro = t.teamIDretro
        UNION ALL
        SELECT n.season, 'mlb:' || n.team_id, CAST(NULL AS VARCHAR), CAST(NULL AS VARCHAR),
               CAST(NULL AS VARCHAR), CAST(n.league_name AS VARCHAR), n.name, 'mlb_api',
               n.team_id, true, false, true, true, {nulls},
               CAST(NULL AS BIGINT), CAST(NULL AS BIGINT), CAST(NULL AS VARCHAR)
        FROM negro_league_teams n
        JOIN negro_league_club_xw x ON x.season = n.season AND x.mlb_team_id = n.team_id
        WHERE x.lahman_team_id IS NULL
    )
    SELECT season, team_key, franch_id, lahman_team_id, retro_code, lg_id, name, source,
           mlb_team_id, mlb_listed, in_retrosheet_major_logs, mlb_official_major, {guarded},
           CASE WHEN withheld THEN error('{_WITHHELD_MESSAGE}') ELSE gl_w END AS gl_w,
           CASE WHEN withheld THEN error('{_WITHHELD_MESSAGE}') ELSE gl_l END AS gl_l,
           disagreement
    FROM base
    """


_GAMES_SQL = """
SELECT g.game_date, g.season, g.game_number, g.source_file,
       CASE WHEN regexp_full_match(g.source_file, '[0-9]{4}') THEN 'regular_season'
            WHEN lower(g.source_file) = 'as' THEN 'all_star' ELSE 'postseason' END AS game_type,
       g.v_team AS visitor_retro, g.h_team AS home_retro,
       v.franch_id AS visitor_franch, h.franch_id AS home_franch,
       g.v_score, g.h_score,
       CASE WHEN g.forfeit_info = 'V' THEN g.v_team WHEN g.forfeit_info = 'H' THEN g.h_team
            WHEN g.v_score > g.h_score THEN g.v_team
            WHEN g.h_score > g.v_score THEN g.h_team END AS winner_retro
FROM retrosheet_game_logs g
LEFT JOIN (SELECT season, retro_code, min(franch_id) AS franch_id FROM xw_team_season
           GROUP BY ALL) v ON v.season = g.season AND v.retro_code = g.v_team
LEFT JOIN (SELECT season, retro_code, min(franch_id) AS franch_id FROM xw_team_season
           GROUP BY ALL) h ON h.season = g.season AND h.retro_code = g.h_team
"""


# Migration 2: per-player Statcast views over the league table, keeping today's population
# through statcast_tracked_players. Each repeats the filter its ingest applies before storing
# rows, and the date window the ingests fetch (March 1 to November 30 of the tracked season).
_IN_SEASON = (
    "CAST(a.game_date AS DATE) BETWEEN make_date(t.season, 3, 1) AND make_date(t.season, 11, 30)"
)


def _tracked_view(target: str, who: str, select: str, where: str) -> View:
    """One same-population view; ``who`` is the league-table ID column the target keys on."""
    return View(
        f"{target}_tracked",
        ("statcast_all_pitches", "statcast_tracked_players"),
        f"""
        SELECT {select}
        FROM statcast_all_pitches a
        JOIN statcast_tracked_players t
          ON t.target_table = '{target}' AND t.player_id = a.{who}
         AND t.season = year(CAST(a.game_date AS DATE))
        WHERE {where} AND {_IN_SEASON}
        """,
    )


_KEY = (
    "CAST(a.game_pk AS INTEGER) AS game_pk, CAST(a.at_bat_number AS INTEGER) AS at_bat_number, "
    "CAST(a.pitch_number AS INTEGER) AS pitch_number"
)
TRACKED_VIEWS: tuple[View, ...] = (
    _tracked_view(
        "statcast_pitches",
        "pitcher",
        "CAST(a.pitcher AS INTEGER) AS pitcher_id, t.display_name AS pitcher_name, t.season, "
        f"a.game_type, CAST(a.game_date AS DATE) AS game_date, {_KEY}, a.pitch_type, "
        "a.release_speed, a.pfx_x, a.pfx_z, a.plate_x, a.plate_z, a.sz_top, a.sz_bot, "
        "a.release_pos_x, a.release_pos_z, a.description, a.stand, a.p_throws, "
        "CAST(NULL AS TIMESTAMP) AS ingested_at",
        "a.pitch_type IS NOT NULL",
    ),
    _tracked_view(
        "statcast_batter_pitches",
        "batter",
        "CAST(a.batter AS INTEGER) AS batter_id, t.display_name AS batter_name, t.season, "
        f"a.game_type, CAST(a.game_date AS DATE) AS game_date, {_KEY}, a.pitch_type, "
        "a.plate_x, a.plate_z, a.sz_top, a.sz_bot, CAST(a.zone AS INTEGER) AS zone, "
        "a.description, a.type, a.delta_run_exp, a.bat_speed, a.swing_length, "
        "a.estimated_woba_using_speedangle AS estimated_woba, a.stand, a.p_throws, "
        "CAST(NULL AS TIMESTAMP) AS ingested_at",
        "a.pitch_type IS NOT NULL",
    ),
    _tracked_view(
        "statcast_batted_balls",
        "batter",
        "CAST(a.batter AS INTEGER) AS player_id, t.display_name AS player_name, t.season, "
        f"a.game_type, CAST(a.game_date AS DATE) AS game_date, {_KEY}, a.events, a.bb_type, "
        "a.description, a.stand, a.p_throws, a.hc_x, a.hc_y, a.plate_x, a.plate_z, "
        "a.launch_speed, CAST(a.launch_angle AS DOUBLE) AS launch_angle, "
        "CAST(a.launch_speed_angle AS INTEGER) AS launch_speed_angle, "
        "CAST(a.hit_distance_sc AS DOUBLE) AS hit_distance_sc, "
        "a.estimated_woba_using_speedangle AS estimated_woba, "
        "CAST(NULL AS TIMESTAMP) AS ingested_at",
        "a.type = 'X'",
    ),
)

# target -> (id column, columns C9 compares; ingested_at is the one the view cannot reproduce)
_C9_TARGETS: dict[str, tuple[str, tuple[str, ...]]] = {
    "statcast_pitches": (
        "pitcher_id",
        ("pitcher_name", "season", "game_type", "game_date", "pitch_type", "release_speed",
         "pfx_x", "pfx_z", "plate_x", "plate_z", "sz_top", "sz_bot", "release_pos_x",
         "release_pos_z", "description", "stand", "p_throws"),
    ),
    "statcast_batter_pitches": (
        "batter_id",
        ("batter_name", "season", "game_type", "game_date", "pitch_type", "plate_x", "plate_z",
         "sz_top", "sz_bot", "zone", "description", "type", "delta_run_exp", "bat_speed",
         "swing_length", "estimated_woba", "stand", "p_throws"),
    ),
    "statcast_batted_balls": (
        "player_id",
        ("player_name", "season", "game_type", "game_date", "events", "bb_type", "description",
         "stand", "p_throws", "hc_x", "hc_y", "plate_x", "plate_z", "launch_speed",
         "launch_angle", "launch_speed_angle", "hit_distance_sc", "estimated_woba"),
    ),
}  # fmt: skip


# Columns Savant revises after the fact. C9 leaves them out of its hash and c9_revisions reports
# them per season instead: fresh Savant matched the view on every differing row sampled
# (December 13), and Rob accepted the refresh on condition that case, zone and chase are
# re-exported.
# Every other column stays strict. A column added to _C9_TARGETS later is strict by default.
C9_REVISABLE: dict[str, tuple[str, ...]] = {
    "statcast_batter_pitches": (
        "pitch_type", "zone", "sz_top", "sz_bot", "delta_run_exp", "bat_speed", "swing_length",
        "estimated_woba",
    ),
}  # fmt: skip

# DOUBLE columns compare at 6 decimals: the per-player and league fetches round-trip the same
# value through CSV and disagree in the 15th digit (plate_z on 97,468 rows, none beyond 1e-6).
_C9_DOUBLES = frozenset({
    "release_speed", "pfx_x", "pfx_z", "plate_x", "plate_z", "sz_top", "sz_bot", "release_pos_x",
    "release_pos_z", "delta_run_exp", "bat_speed", "swing_length", "estimated_woba", "hc_x", "hc_y",
    "launch_speed", "launch_angle", "hit_distance_sc",
})  # fmt: skip


# The two discrepancies C9 accepts, by Rob on December 13 (docs/DATA_MODEL.md, Migration 2).
# 777636: the old table credits 669127, Savant and the league table credit 669722 (untracked).
# 776152: the old table holds the pitch for no batter, Savant and the league table credit 666023.
# C9 skips a key only while it shows exactly these rows on each side, and fails otherwise.
# (target, player, game_pk, at_bat_number, pitch_number, table rows, view rows)
C9_ACCEPTED: tuple[tuple[str, int, int, int, int, int, int], ...] = (
    ("statcast_batter_pitches", 669127, 777636, 53, 8, 1, 0),
    ("statcast_batter_pitches", 666023, 776152, 36, 3, 0, 1),
)


def _c9_strict(table: str, cols: tuple[str, ...]) -> list[str]:
    skip = C9_REVISABLE.get(table, ())
    return [f"round({c}, 6)" if c in _C9_DOUBLES else c for c in cols if c not in skip]


def _c9_side(src: str, who: str, cols: list[str]) -> str:
    hashed = ", ".join(cols)
    return (
        f"SELECT {who} AS id, game_pk, at_bat_number, pitch_number, count(*) AS n, "
        f"min(hash({hashed})) AS h FROM {src} GROUP BY ALL"
    )


def _c9_skip(table: str) -> str:
    keys = ("id", "game_pk", "at_bat_number", "pitch_number")
    out = ""
    for t, *row in C9_ACCEPTED:
        if t != table:
            continue
        match = " AND ".join(
            f"coalesce(o.{k}, v.{k}) = {x}" for k, x in zip(keys, row[:4], strict=True)
        )
        out += f" AND NOT ({match} AND coalesce(o.n, 0) = {row[4]} AND coalesce(v.n, 0) = {row[5]})"
    return out


def _c9_accepted_still_there() -> str:
    """A failure row for each accepted discrepancy that no longer looks the way it was accepted."""
    parts = []
    for table, pid, pk, ab, pn, t_rows, v_rows in C9_ACCEPTED:
        who = _C9_TARGETS[table][0]
        at = f"{who} = {pid} AND game_pk = {pk} AND at_bat_number = {ab} AND pitch_number = {pn}"
        parts.append(
            f"SELECT '{table}', {pid}, {pk}, (SELECT count(*) FROM {table} WHERE {at}), "
            f"(SELECT count(*) FROM {table}_tracked WHERE {at}), 'accepted exception changed' "
            f"WHERE (SELECT count(*) FROM {table} WHERE {at}) <> {t_rows} "
            f"OR (SELECT count(*) FROM {table}_tracked WHERE {at}) <> {v_rows}"
        )
    return "\nUNION ALL\n".join(parts)


def _c9_sql() -> str:
    parts = []
    for table, (who, cols) in _C9_TARGETS.items():
        strict = _c9_strict(table, cols)
        old = _c9_side(table, who, strict)
        new = _c9_side(f"{table}_tracked", who, strict)
        parts.append(
            f"SELECT '{table}' AS target, coalesce(o.id, v.id) AS player_id, "
            f"coalesce(o.game_pk, v.game_pk) AS game_pk, o.n AS table_rows, v.n AS view_rows, "
            f"CASE WHEN o.n IS DISTINCT FROM v.n THEN 'row count' ELSE 'values differ' END AS why "
            f"FROM ({old}) o FULL JOIN ({new}) v "
            f"ON o.id = v.id AND o.game_pk = v.game_pk AND o.at_bat_number = v.at_bat_number "
            f"AND o.pitch_number = v.pitch_number "
            f"WHERE (o.n IS DISTINCT FROM v.n OR o.h IS DISTINCT FROM v.h){_c9_skip(table)}"
        )
    if C9_ACCEPTED:
        parts.append(_c9_accepted_still_there())
    return "\nUNION ALL\n".join(parts) + "\nORDER BY 1, 2, 3"


def c9_revisions(conn: duckdb.DuckDBPyConnection) -> list[tuple[object, ...]]:
    """Rows where a revisable column differs between table and view, per column and season.

    Returns:
        ``(table, column, season, differing_rows, joined_rows)`` for every nonzero count.
    """
    out: list[tuple[object, ...]] = []
    for table, cols in C9_REVISABLE.items():
        who = _C9_TARGETS[table][0]
        keys = (who, "game_pk", "at_bat_number", "pitch_number")
        on = " AND ".join(f"o.{k} = v.{k}" for k in keys)
        for c in cols:
            e = f"round({{x}}.{c}, 6)" if c in _C9_DOUBLES else f"{{x}}.{c}"
            diff = f"{e.format(x='o')} IS DISTINCT FROM {e.format(x='v')}"
            for season, n, total in conn.execute(
                f"SELECT o.season, sum(CASE WHEN {diff} THEN 1 ELSE 0 END), count(*) "
                f"FROM {table} o JOIN {table}_tracked v ON {on} GROUP BY 1 ORDER BY 1"
            ).fetchall():
                if n:
                    out.append((table, c, season, n, total))
    return out


VIEWS: tuple[View, ...] = (
    View(
        "xw_team_season",
        ("lahman_teams", "team_franchise_seed"),
        """
        SELECT t.yearID AS season, t.franchID AS franch_id, t.teamID AS lahman_team_id,
               t.teamIDretro AS retro_code, t.teamIDBR AS bref_code, t.lgID AS lg_id,
               s.mlb_team_id, s.statcast_abbr
        FROM lahman_teams t
        LEFT JOIN team_franchise_seed s ON s.franch_id = t.franchID
        """,
    ),
    View(
        "xw_register_ids",
        ("people_register",),
        """
        SELECT 'mlbam' AS key_kind, CAST(mlbam_id AS VARCHAR) AS key_value, person_key
        FROM people_register WHERE mlbam_id IS NOT NULL
        UNION ALL
        SELECT 'retro', retro_id, person_key FROM people_register WHERE retro_id IS NOT NULL
        UNION ALL
        SELECT 'bbref', bbref_id, person_key FROM people_register WHERE bbref_id IS NOT NULL
        """,
    ),
    View(
        "xw_ids_seen",
        ("xw_register_ids",),
        _ids_seen_sql,
    ),
    View(
        "xw_person",
        ("xw_ids_seen",),
        "SELECT DISTINCT source, source_id, person_key FROM xw_ids_seen",
    ),
    View(
        "xw_unmapped",
        ("xw_ids_seen",),
        """
        SELECT source, id_column, source_id, rows, first_season, last_season
        FROM xw_ids_seen WHERE person_key IS NULL
        """,
    ),
    View("xw_ambiguous", ("xw_ids_seen", "lahman_people"), _ambiguous_sql),
    View("games", ("retrosheet_game_logs", "xw_team_season"), _GAMES_SQL),
    View(
        "team_seasons",
        (
            "lahman_teams",
            "retrosheet_game_logs",
            "negro_league_teams",
            "negro_league_club_xw",
            "history_known_disagreements",
        ),
        _team_seasons_sql,
    ),
    View(
        "statcast_pitch_events",
        ("statcast_all_pitches", "xw_register_ids"),
        """
        SELECT p.*,
               p.description IN ('automatic_ball', 'automatic_strike') AS is_automatic,
               b.person_key AS batter_key, t.person_key AS pitcher_key
        FROM statcast_all_pitches p
        LEFT JOIN (SELECT key_value, min(person_key) AS person_key FROM xw_register_ids
                   WHERE key_kind = 'mlbam' GROUP BY 1) b
               ON b.key_value = CAST(p.batter AS VARCHAR)
        LEFT JOIN (SELECT key_value, min(person_key) AS person_key FROM xw_register_ids
                   WHERE key_kind = 'mlbam' GROUP BY 1) t
               ON t.key_value = CAST(p.pitcher AS VARCHAR)
        """,
    ),
    View(
        "statcast_thrown_pitches",
        ("statcast_pitch_events",),
        "SELECT * FROM statcast_pitch_events WHERE NOT is_automatic",
    ),
    View(
        "bat_tracking_coverage",
        ("statcast_all_pitches",),
        """
        WITH d AS (
            SELECT CAST(game_date AS DATE) AS gd, bat_speed FROM statcast_all_pitches
            WHERE game_type = 'R'
        ), s AS (
            SELECT year(gd) AS season, min(gd) AS first_game, max(gd) AS last_game,
                   min(gd) FILTER (WHERE bat_speed IS NOT NULL) AS first_tracked,
                   max(gd) FILTER (WHERE bat_speed IS NOT NULL) AS last_tracked,
                   count(*) FILTER (WHERE bat_speed IS NOT NULL) AS swings
            FROM d GROUP BY 1
        )
        SELECT season, first_tracked, last_tracked, swings,
               coalesce(first_tracked <= first_game + INTERVAL 7 DAY
                        AND last_tracked >= last_game - INTERVAL 7 DAY, false) AS full_season
        FROM s ORDER BY season
        """,
    ),
)

# The unmapped IDs of one source must equal the reviewed allowlist: a new one fails, and so
# does an entry that now maps (a stale entry hides nothing but is no longer true).
_ALLOWLIST_SQL = """
SELECT 'not allowlisted' AS problem, u.source_id, u.rows, u.first_season, u.last_season
FROM (SELECT DISTINCT source_id, sum(rows) AS rows, min(first_season) AS first_season,
             max(last_season) AS last_season
      FROM xw_unmapped WHERE source IN ({sources}) GROUP BY source_id) u
LEFT JOIN xw_allowlist a ON a.source = '{source}' AND a.source_id = u.source_id
WHERE a.source_id IS NULL
UNION ALL
SELECT 'stale allowlist entry', a.source_id, NULL, NULL, NULL
FROM xw_allowlist a
WHERE a.source = '{source}'
  AND a.source_id NOT IN (SELECT source_id FROM xw_unmapped WHERE source IN ({sources}))
ORDER BY 1, 2
"""

VIEWS = VIEWS + TRACKED_VIEWS

CHECKS: tuple[Check, ...] = (
    Check(
        "C1",
        ("xw_unmapped",),
        "every Statcast and batting-stance player ID maps to a person",
        """
        SELECT source, id_column, source_id, rows, first_season, last_season
        FROM xw_unmapped WHERE source IN ('statcast', 'batting_stance')
        ORDER BY rows DESC, source_id
        """,
    ),
    Check(
        "C2",
        ("xw_unmapped", "xw_allowlist"),
        "Retrosheet IDs with no person equal the hand-reviewed allowlist (source 'retrosheet')",
        _ALLOWLIST_SQL.format(
            source="retrosheet", sources="'retrosheet_game_logs', 'retrosheet_events'"
        ),
    ),
    Check(
        "C3",
        ("xw_unmapped", "xw_allowlist"),
        "Lahman IDs with no person equal the hand-reviewed allowlist",
        _ALLOWLIST_SQL.format(source="lahman_people", sources="'lahman_people'"),
    ),
    Check(
        "C4",
        ("xw_unmapped", "xw_allowlist", "hist.bwar_player_seasons"),
        "bWAR IDs with no person equal the hand-reviewed allowlist",
        _ALLOWLIST_SQL.format(source="bwar", sources="'bwar'"),
    ),
    Check(
        "C5",
        ("xw_ambiguous", "xw_allowlist"),
        "no ID maps to two people, no person has two IDs in one source, bWAR agrees with register,"
        " apart from rows reviewed and allowlisted under source 'ambiguous'",
        """
        SELECT x.kind, x.source, x.source_id, x.detail
        FROM xw_ambiguous x
        LEFT JOIN xw_allowlist a ON a.source = 'ambiguous'
             AND a.source_id = x.kind || '|' || x.source || '|' || x.source_id
        WHERE a.source_id IS NULL
        UNION ALL
        SELECT 'stale allowlist entry', 'ambiguous', a.source_id, NULL
        FROM xw_allowlist a
        WHERE a.source = 'ambiguous' AND a.source_id NOT IN (
            SELECT kind || '|' || source || '|' || source_id FROM xw_ambiguous)
        ORDER BY 1, 2, 3
        """,
    ),
    Check(
        "C6",
        ("standings", "lahman_teams", "xw_team_season"),
        "MLB standings 2010-2025 match Lahman team by team: 480 rows, 0 differences",
        """
        WITH m AS (
            SELECT season, team_id, wins, losses FROM main.standings
            WHERE season BETWEEN 2010 AND 2025
        ), l AS (
            SELECT x.season, x.mlb_team_id AS team_id, t.W, t.L, x.lahman_team_id
            FROM xw_team_season x
            JOIN lahman_teams t ON t.yearID = x.season AND t.teamID = x.lahman_team_id
            WHERE x.season BETWEEN 2010 AND 2025
        ), seasons AS (SELECT range AS season FROM range(2010, 2026))
        SELECT coalesce(m.season, l.season) AS season,
               coalesce(m.team_id, l.team_id) AS team_id,
               CASE WHEN m.team_id IS NULL THEN 'Lahman ' || l.lahman_team_id
                        || ' has no standings row (unseeded franchise?)'
                    WHEN l.season IS NULL THEN 'standings team has no Lahman row'
                    ELSE format('W-L {}-{} vs Lahman {}-{}', m.wins, m.losses, l.W, l.L)
               END AS problem
        FROM m FULL JOIN l ON m.season = l.season AND m.team_id = l.team_id
        WHERE m.wins IS DISTINCT FROM l.W OR m.losses IS DISTINCT FROM l.L
        UNION ALL
        SELECT season, team_id, 'maps to ' || count(*) || ' Lahman teams'
        FROM l WHERE team_id IS NOT NULL GROUP BY ALL HAVING count(*) > 1
        UNION ALL
        SELECT s.season, NULL, format('{} standings rows, {} Lahman rows (want 30 each)',
               (SELECT count(*) FROM m WHERE m.season = s.season),
               (SELECT count(*) FROM l WHERE l.season = s.season))
        FROM seasons s
        WHERE (SELECT count(*) FROM m WHERE m.season = s.season) <> 30
           OR (SELECT count(*) FROM l WHERE l.season = s.season) <> 30
        ORDER BY 1, 2
        """,
    ),
    Check(
        "C7",
        ("team_seasons",),
        "game-log W-L equals Lahman W-L where the logs cover the league; the difference set "
        "equals history_known_disagreements",
        """
        WITH diff AS (
            SELECT season, retro_code AS team_retro FROM team_seasons
            WHERE in_retrosheet_major_logs AND (coalesce(gl_w, 0) <> W OR coalesce(gl_l, 0) <> L)
        )
        SELECT 'unlisted difference' AS problem, d.season, d.team_retro
        FROM diff d LEFT JOIN history_known_disagreements k
               ON k.season = d.season AND k.team_retro = d.team_retro
        WHERE k.season IS NULL
        UNION ALL
        SELECT 'stale known disagreement', k.season, k.team_retro
        FROM history_known_disagreements k LEFT JOIN diff d
               ON k.season = d.season AND k.team_retro = d.team_retro
        WHERE d.season IS NULL
        ORDER BY 1, 2, 3
        """,
    ),
    Check(
        "C13",
        ("negro_league_club_xw", "lahman_teams", "negro_league_teams"),
        "every 1920-1948 Negro League club-season on either list maps one-to-one through "
        "negro_league_club_xw",
        f"""
        SELECT 'Lahman club-season missing from the crosswalk' AS problem, t.yearID AS season,
               t.teamID AS club
        FROM lahman_teams t
        WHERE t.lgID IN {_NEGRO_LEAGUES} AND t.yearID BETWEEN 1920 AND 1948
          AND NOT EXISTS (SELECT 1 FROM negro_league_club_xw x
                          WHERE x.season = t.yearID AND x.lahman_team_id = t.teamID)
        UNION ALL
        SELECT 'MLB club-season missing from the crosswalk', n.season, CAST(n.team_id AS VARCHAR)
        FROM negro_league_teams n
        WHERE NOT EXISTS (SELECT 1 FROM negro_league_club_xw x
                          WHERE x.season = n.season AND x.mlb_team_id = n.team_id)
        UNION ALL
        SELECT 'Lahman club mapped more than once', season, lahman_team_id
        FROM negro_league_club_xw WHERE lahman_team_id IS NOT NULL
        GROUP BY season, lahman_team_id HAVING count(*) > 1
        UNION ALL
        SELECT 'MLB club mapped more than once', season, CAST(mlb_team_id AS VARCHAR)
        FROM negro_league_club_xw WHERE mlb_team_id IS NOT NULL
        GROUP BY season, mlb_team_id HAVING count(*) > 1
        ORDER BY 1, 2, 3
        """,
    ),
    Check(
        "C14",
        ("games", "team_seasons"),
        "every non-All-Star game's two teams are team-seasons the game logs cover",
        """
        SELECT g.season, g.game_date, g.home_retro, g.visitor_retro
        FROM games g
        WHERE g.game_type <> 'all_star'
          AND (NOT EXISTS (SELECT 1 FROM team_seasons t WHERE t.season = g.season
                          AND t.retro_code = g.home_retro AND t.in_retrosheet_major_logs)
           OR NOT EXISTS (SELECT 1 FROM team_seasons t WHERE t.season = g.season
                          AND t.retro_code = g.visitor_retro AND t.in_retrosheet_major_logs))
        ORDER BY 1, 2
        """,
    ),
    Check(
        "C9",
        tuple(f"{t}{suffix}" for t in _C9_TARGETS for suffix in ("", "_tracked")),
        "each per-player Statcast view equals the table it replaces: rows per key, both ways, "
        "and the values detectors read",
        _c9_sql,
    ),
    Check(
        "C10",
        ("games", "hist.game_logs"),
        "hist.game_logs and games agree for the Padres 1990-2024: per-season games, wins, losses",
        """
        WITH old AS (
            SELECT season, count(*) AS n,
                   sum(CASE WHEN (home_team_bref = 'SDP' AND home_score > visitor_score)
                              OR (visitor_team_bref = 'SDP' AND visitor_score > home_score)
                            THEN 1 ELSE 0 END) AS w,
                   sum(CASE WHEN (home_team_bref = 'SDP' AND home_score < visitor_score)
                              OR (visitor_team_bref = 'SDP' AND visitor_score < home_score)
                            THEN 1 ELSE 0 END) AS l
            FROM hist.game_logs
            WHERE (home_team_bref = 'SDP' OR visitor_team_bref = 'SDP')
              AND season BETWEEN 1990 AND 2024
            GROUP BY season
        ), new AS (
            SELECT season, count(*) AS n,
                   sum(CASE WHEN winner_retro = 'SDN' THEN 1 ELSE 0 END) AS w,
                   sum(CASE WHEN winner_retro IS NOT NULL AND winner_retro <> 'SDN'
                            THEN 1 ELSE 0 END) AS l
            FROM games
            WHERE game_type = 'regular_season' AND (home_retro = 'SDN' OR visitor_retro = 'SDN')
              AND season BETWEEN 1990 AND 2024
            GROUP BY season
        )
        SELECT coalesce(o.season, n.season) AS season, o.n, n.n, o.w, n.w, o.l, n.l
        FROM old o FULL JOIN new n ON n.season = o.season
        WHERE o.n IS DISTINCT FROM n.n OR o.w IS DISTINCT FROM n.w OR o.l IS DISTINCT FROM n.l
        ORDER BY 1
        """,
    ),
    Check(
        "C11",
        ("retrosheet_events_by_season",),
        "no season has more regular-season event games than game-log games; 1908-2025 is complete",
        """
        SELECT season, games, games_with_events,
               CASE WHEN games_with_events > games THEN 'more event games than game-log games'
                    ELSE 'a logged game has no events' END AS problem
        FROM retrosheet_events_by_season
        WHERE games_with_events > games OR (season >= 1908 AND NOT complete)
        ORDER BY season
        """,
    ),
    Check(
        "C12",
        ("bat_tracking_coverage",),
        "2023 is a partial bat-tracking season; 2024 on is full",
        """
        SELECT season, full_season, 'expected ' || (season >= 2024) AS problem
        FROM bat_tracking_coverage
        WHERE season >= 2023 AND full_season <> (season >= 2024)
        ORDER BY season
        """,
    ),
    Check(
        "C15",
        ("retrosheet_event_games", "xw_team_season", "xw_allowlist"),
        "every unmatched event game resolves to a club or sits on the reviewed list (source "
        "'events_unmatched')",
        """
        SELECT g.season, g.GAME_ID, g.home, coalesce(t.lg_id, 'unknown') AS league_tag
        FROM retrosheet_event_games g
        LEFT JOIN (SELECT season, retro_code, min(lg_id) AS lg_id FROM xw_team_season
                   GROUP BY ALL) t ON t.season = g.season AND t.retro_code = g.home
        LEFT JOIN xw_allowlist a ON a.source = 'events_unmatched' AND a.source_id = g.GAME_ID
        WHERE g.game_class = 'unmatched' AND t.lg_id IS NULL AND a.source_id IS NULL
        ORDER BY g.season, g.GAME_ID
        """,
    ),
)


def _present(conn: duckdb.DuckDBPyConnection) -> set[str]:
    rows = conn.execute(
        "SELECT table_catalog, table_name FROM information_schema.tables "
        "WHERE table_schema = 'main' AND table_catalog IN (current_database(), 'temp', 'hist')"
    ).fetchall()
    return {f"hist.{n}" if cat == "hist" else n for cat, n in rows}


def create_views(conn: duckdb.DuckDBPyConnection, *, temporary: bool) -> list[str]:
    """Create every history view whose inputs exist.

    Args:
        conn: A DuckDB connection; read-only connections need ``temporary=True``.
        temporary: Create TEMP views (read-only readers) instead of persistent ones.

    Returns:
        Names of the views skipped because an input is missing, and of ID sources
        left out of ``xw_ids_seen``.
    """
    present = _present(conn)
    kind = "TEMP VIEW" if temporary else "VIEW"
    skipped: list[str] = []
    for view in VIEWS:
        missing = [n for n in view.needs if n not in present]
        if missing:
            logger.warning("view %s skipped: missing %s", view.name, missing)
            skipped.append(view.name)
            continue
        sql = view.sql(present) if callable(view.sql) else view.sql
        conn.execute(f"CREATE OR REPLACE {kind} {view.name} AS {sql}")
        present.add(view.name)
        if view.name == "xw_ids_seen":
            for needs, _ in _ID_SOURCES:
                absent = [n for n in needs if n not in present]
                if absent:
                    logger.warning("xw_ids_seen is missing a source: %s", absent)
                    skipped.append(f"xw_ids_seen without {absent[0]}")
    return skipped


def run_checks(
    conn: duckdb.DuckDBPyConnection, names: tuple[str, ...] | None = None
) -> list[CheckResult]:
    """Run the named checks (all by default) against views already created.

    Args:
        conn: A connection on which ``create_views`` has run.
        names: Check names such as ``("C6",)``; ``None`` runs every check.

    Returns:
        One result per check, in ``CHECKS`` order.
    """
    present = _present(conn)
    results: list[CheckResult] = []
    for check in CHECKS:
        if names is not None and check.name not in names:
            continue
        missing = [n for n in check.needs if n not in present]
        if missing:
            results.append(CheckResult(check.name, "not_run", detail=f"missing {missing}"))
            continue
        rows = conn.execute(check.sql() if callable(check.sql) else check.sql).fetchall()
        status: Literal["pass", "fail"] = "fail" if rows else "pass"
        results.append(CheckResult(check.name, status, len(rows), rows[:SAMPLE], check.passes))
    return results


def unmapped_summary(conn: duckdb.DuckDBPyConnection) -> list[tuple[object, ...]]:
    """Per source and ID column: distinct unmapped IDs, rows they cover, season span.

    This is the hand-review list for the C3/C4 allowlists; it never becomes a baseline
    on its own.
    """
    return conn.execute(
        "SELECT source, id_column, count(*) AS ids, sum(rows) AS rows, "
        "min(first_season), max(last_season) FROM xw_unmapped GROUP BY 1, 2 ORDER BY 1, 2"
    ).fetchall()
