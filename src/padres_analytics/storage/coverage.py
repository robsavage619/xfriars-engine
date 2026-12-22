"""Data-coverage preflight — the engine's understanding of the stats it holds.

The detectors, scout, and story engine all run SQL over whatever happens to be
in ``padres.db``. Season *aggregates* can look complete while the *granular*
tables that a trend/approach/swing claim actually needs are stale, single-player,
or absent. That mismatch silently produces plausible-but-unsupported analysis,
which is an accuracy failure. Row counts cannot see it either: one row of a season
is a season. So every domain is measured against a count from a different source
(``storage.completeness``), for the league and for the Padres.

This module makes coverage an explicit precondition. A :class:`DomainSpec`
contract declares, per stat domain, the table, its granularity, whether it must
include the current season, whether a *prior-season baseline at the same
granularity* is required, a minimum player count, and the analytical
capabilities the domain underpins. :func:`audit` inspects the live database and
reports actual coverage and status; :func:`can_support` is the gate a caller
gates a claim on before promising it.

Read-only: nothing here mutates the database.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import duckdb

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.storage.completeness import (
    COMPLETE,
    ROWS_PER_GAME,
    Measure,
    Official,
    SeasonCoverage,
    judge,
    measure_season,
)

if TYPE_CHECKING:
    from padres_analytics.detect.angles import StoryAngle

# Days a table may trail before it counts as stale. Longer than the All-Star break.
STALE_AFTER = timedelta(days=5)


class StaleDataError(RuntimeError):
    """The stored data is too old to support a present-tense story."""


def default_season(today: date) -> int:
    """The season a command means when none is given: last year until late March."""
    return today.year if (today.month, today.day) >= (3, 20) else today.year - 1


def data_through(conn: duckdb.DuckDBPyConnection, season: int) -> date | None:
    """The last game date stored for a season, for stamping cards with what they know."""
    try:
        row = conn.execute(
            "SELECT MAX(game_date) FROM game_box WHERE year(game_date) = ?", [season]
        ).fetchone()
    except duckdb.Error:
        return None
    return row[0] if row else None


# Analytical capabilities a claim can require. The gate is keyed on these.
CAREER_BASELINE = "career-baseline"  # multi-season aggregate comparison
SEASON_LUCK = "season-luck"  # wOBA vs xwOBA, season aggregate
APPROACH_STATE = "approach-state"  # current chase/whiff/K/BB level (no delta)
SWING_PATH_STATE = "swing-path-state"  # current bat-speed/length/squared-up level
GAME_TREND = "game-trend"  # game-by-game counting trend
CONTACT_TREND = "contact-trend"  # within-season EV/xwOBA-on-contact trend
APPROACH_TREND = "approach-trend"  # pitch-level chase/whiff trend (decision change)
SWING_PATH_CHANGE = "swing-path-change"  # bat-tracking delta vs a prior baseline
PARK_NEUTRAL = "park-neutral"  # rate comparison adjusted for ballpark run environment
TEAM_RESULTS = "team-results"  # record and run ledger from stored games
PITCHER_ZONE_BASELINE = "pitcher-zone-baseline"  # a start's in-zone/chase swings vs his season
STANDINGS_RACE = "standings-race"  # division gap and wild-card position from team standings
FRANCHISE_WAR_BY_AGE = "franchise-war-by-age"  # Padres-only bWAR through an age, club history
ONE_RUN_HISTORY = "one-run-history"  # one-run records from the games view (Padres 1969 on)
PITCHING_LUCK = "pitching-luck"  # ERA vs FIP, season aggregate
NEGRO_LEAGUE_HISTORY = "negro-league-history"  # MLB's official 1920-1948 Negro League record
LEAGUE_TRANSACTIONS = "league-transactions"  # every club's moves, 2010-2025
HISTORICAL_TRANSACTIONS = "historical-transactions"  # Retrosheet's recorded moves, 1880-2009
GAME_HISTORY = "game-history"  # every MLB game's result and box line, 1871-2025 (Retrosheet)
STATCAST_HISTORY = "statcast-history"  # every league pitch, all Statcast columns, 2015 on
BATTING_STANCE = "batting-stance"  # Savant stance and intercept point by hitter-season, 2023 on
TEAM_SEASON_HISTORY = "team-season-history"  # every club's season record, 1871-2025 (Lahman)
PLAY_BY_PLAY_HISTORY = "play-by-play-history"  # every plate appearance, 1908-2025 (Retrosheet)
CROSS_SOURCE_PERSON = "cross-source-person"  # a claim that joins two sources on a person
NEGRO_LEAGUE_CLUBS = "negro-league-clubs"  # which clubs played a 1920-1948 Negro League season

# What each story lens (detect.angles) must have before its claim can be made.
LENS_NEEDS: dict[str, tuple[str, ...]] = {
    "team_luck": (SEASON_LUCK,),
    "manager_case": (SEASON_LUCK, TEAM_RESULTS),
    "manager_history": (TEAM_RESULTS,),
    "player_luck": (SEASON_LUCK,),
    "approach_outlier": (APPROACH_STATE,),
    "power_outlier": (SWING_PATH_STATE,),
    "change": (GAME_TREND,),
    "contact_change": (CONTACT_TREND,),
    "pitcher_luck": (PITCHING_LUCK,),
    "league_control": (GAME_TREND,),
}

# What each composed story card (detect.story) reads before it can be drawn.
STORY_NEEDS: dict[str, tuple[str, ...]] = {
    "funk": (APPROACH_STATE, SWING_PATH_STATE),  # percentile ranks
}


@dataclass(frozen=True)
class DomainSpec:
    """Contract for one stat domain — what it should hold and what it underpins.

    Args:
        domain: Human-readable domain name.
        table: Backing table in padres.db.
        granularity: One of ``season-agg`` | ``game`` | ``batted-ball`` | ``pitch``
            | ``event``.
        needs_current: A useful domain must include the current season.
        needs_baseline: Change/trend claims need a prior season at this granularity.
        min_players: Below this many distinct players the domain is PARTIAL.
        supports: Capabilities this domain underpins when its status is OK.
        window: First and last season a closed historical record must hold in
            full; any season missing from it makes the domain PARTIAL.
        min_teams: Every season must hold at least this many distinct
            team_id values, else the domain is PARTIAL.
        checks: Join-proof check names (storage.history) that must pass, when the audit
            is given check results; otherwise they are not consulted.
    """

    domain: str
    table: str
    granularity: str
    needs_current: bool
    needs_baseline: bool
    min_players: int
    supports: tuple[str, ...]
    window: tuple[int, int] | None = None
    min_teams: int = 0
    checks: tuple[str, ...] = ()


# The contract. Order is roughly aggregate → granular.
CONTRACT: tuple[DomainSpec, ...] = (
    DomainSpec(
        "Season batting (career)",
        "player_season_batting",
        "season-agg",
        needs_current=True,
        needs_baseline=False,
        min_players=20,
        supports=(CAREER_BASELINE,),
    ),
    DomainSpec(
        "Expected (luck)",
        "statcast_batting_expected",
        "season-agg",
        needs_current=True,
        needs_baseline=False,
        min_players=100,
        supports=(SEASON_LUCK,),
    ),
    DomainSpec(
        "Percentile ranks",
        "statcast_batter_percentile_ranks",
        "season-agg",
        needs_current=True,
        needs_baseline=True,
        min_players=100,
        supports=(APPROACH_STATE, SWING_PATH_STATE),
    ),
    DomainSpec(
        "Team results",
        "game_box",
        "game",
        needs_current=True,
        needs_baseline=False,
        min_players=0,
        supports=(TEAM_RESULTS,),
    ),
    DomainSpec(
        "Franchise bWAR",
        "hist.bwar_player_seasons",
        "season-agg",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(FRANCHISE_WAR_BY_AGE,),
    ),
    DomainSpec(
        "Standings",
        "standings",
        "season-agg",
        needs_current=True,
        needs_baseline=False,
        min_players=0,
        supports=(STANDINGS_RACE,),
    ),
    DomainSpec(
        "Season pitching",
        "player_season_pitching",
        "season-agg",
        needs_current=True,
        needs_baseline=False,
        min_players=10,
        supports=(PITCHING_LUCK,),
    ),
    DomainSpec(
        "Pitch-level (pitcher)",
        "statcast_pitches",
        "pitch",
        needs_current=True,
        needs_baseline=False,
        min_players=10,
        supports=(PITCHER_ZONE_BASELINE,),
    ),
    DomainSpec(
        "Game batting",
        "player_game_batting",
        "game",
        needs_current=True,
        needs_baseline=False,
        min_players=10,
        supports=(GAME_TREND,),
    ),
    DomainSpec(
        "Batted balls",
        "statcast_batted_balls",
        "batted-ball",
        needs_current=True,
        needs_baseline=False,
        min_players=20,
        supports=(CONTACT_TREND,),
    ),
    DomainSpec(
        # Venue is the only thing that makes a rate park-adjustable, and it lives
        # here. The table has had a schema and no writer since it was created, so
        # this domain reports EMPTY and every cross-team rate the engine
        # publishes is unadjusted for park. That is a real, directional bias —
        # Petco suppresses offence — and the point of contracting it is that the
        # engine states the bias instead of quietly carrying it.
        "Game venue (park factors)",
        "game_schedule",
        "game",
        needs_current=True,
        needs_baseline=False,
        min_players=0,
        supports=(PARK_NEUTRAL,),
    ),
    DomainSpec(
        "Pitch-level (batter)",
        "statcast_batter_pitches",
        "pitch",
        needs_current=True,
        needs_baseline=False,
        min_players=20,
        supports=(APPROACH_TREND,),
    ),
    DomainSpec(
        # A closed record: MLB recognizes 1920-1948 and nothing outside it, so the
        # gate is completeness across the window, not freshness. 2,373 players
        # in the full load; a load that drops a league or a season falls short.
        "Negro Leagues (MLB official)",
        "negro_league_season_stats",
        "season-agg",
        needs_current=False,
        needs_baseline=False,
        min_players=2000,
        supports=(NEGRO_LEAGUE_HISTORY,),
        window=(1920, 1948),
    ),
    DomainSpec(
        # A closed backfill of every club's moves, keyed on (transaction, team)
        # so a trade appears under both clubs. A season-team pull that failed
        # leaves a season short of 30 clubs, which the per-season team check
        # catches; the season count alone would not.
        "Transactions (all clubs)",
        "mlb_transactions_league",
        "event",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(LEAGUE_TRANSACTIONS,),
        window=(2010, 2025),
        min_teams=30,
    ),
    DomainSpec(
        # A closed record: Retrosheet stopped keeping the file in 2022, and MLB
        # Stats API takes over in 2010, so the load holds 1880-2009 and the gate
        # is that every season in it is present.
        "Transactions (Retrosheet history)",
        "retrosheet_transactions",
        "event",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(HISTORICAL_TRANSACTIONS,),
        window=(1880, 2009),
    ),
    # Closed historical loads below. Each window names the last season loaded;
    # move it when a new season is backfilled, or the gate will not see it.
    DomainSpec(
        "Game logs (Retrosheet, every game)",
        "retrosheet_game_logs",
        "game",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(GAME_HISTORY, ONE_RUN_HISTORY),
        window=(1871, 2025),
        checks=("C7", "C10", "C14"),
    ),
    DomainSpec(
        "Statcast pitches (league, all columns)",
        "statcast_all_pitches",
        "pitch",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(STATCAST_HISTORY,),
        window=(2015, 2026),
    ),
    DomainSpec(
        # Savant began tracking bat path mid-2023, so 2023 is a half season.
        "Bat tracking (league)",
        "statcast_bat_tracking",
        "pitch",
        needs_current=False,
        needs_baseline=True,
        min_players=0,
        supports=(SWING_PATH_CHANGE,),
        window=(2023, 2026),
        checks=("C12",),
    ),
    DomainSpec(
        # Every hitter Savant lists, 600-714 a season; qualified flags the regulars.
        "Batting stance (Savant)",
        "batting_stance",
        "season-agg",
        needs_current=False,
        needs_baseline=False,
        min_players=500,
        supports=(BATTING_STANCE,),
        window=(2023, 2026),
    ),
    DomainSpec(
        "Team seasons (Lahman)",
        "lahman_teams",
        "season-agg",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(TEAM_SEASON_HISTORY,),
        window=(1871, 2025),
        checks=("C6", "C7"),
    ),
    DomainSpec(
        # Retrosheet has play-by-play for every logged game from 1908; before that only a
        # few games a season, so the window starts at 1908 and earlier years stay game logs.
        "Play-by-play (Retrosheet events)",
        "retrosheet_events",
        "event",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(PLAY_BY_PLAY_HISTORY,),
        window=(1908, 2025),
        checks=("C11",),
    ),
    DomainSpec(
        # The register stands in for xw_person: counting the crosswalk view reads every
        # source's ID columns (minutes), so the audit counts the table underneath it.
        "Person register (cross-source joins)",
        "people_register",
        "season-agg",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(CROSS_SOURCE_PERSON,),
        checks=("C1", "C2", "C3", "C4", "C5"),
    ),
    DomainSpec(
        # Club identity only; the table stays empty until the C13 hand review fills it.
        "Negro League club crosswalk",
        "negro_league_club_xw",
        "season-agg",
        needs_current=False,
        needs_baseline=False,
        min_players=0,
        supports=(NEGRO_LEAGUE_CLUBS,),
        window=(1920, 1948),
        checks=("C13",),
    ),
)

# Capabilities that additionally require a prior-season baseline to be honest: the season
# before must be whole too, not merely present. Contact trend is measured inside one season
# (weak_contact against peers, contact_change between two windows), so it needs no baseline.
_CHANGE_CAPS: frozenset[str] = frozenset({SWING_PATH_CHANGE, APPROACH_TREND})


@dataclass(frozen=True)
class CoverageReport:
    """Audited coverage for one domain."""

    domain: str
    table: str
    granularity: str
    rows: int
    seasons: tuple[int, ...]
    latest_date: date | None
    n_players: int
    status: str  # OK | STALE | PARTIAL | EMPTY | MISSING
    supports: tuple[str, ...]  # capabilities currently backed (status OK only)
    blocks: tuple[str, ...]  # declared capabilities NOT currently backed
    reason: str
    measured: tuple[SeasonCoverage, ...] = ()  # observed against expected, with what is missing


def _columns(conn: duckdb.DuckDBPyConnection, table: str) -> list[str]:
    try:
        return [r[1] for r in conn.execute(f"PRAGMA table_info('{table}')").fetchall()]
    except duckdb.Error:
        return []


def _count(conn: duckdb.DuckDBPyConnection, sql: str) -> int:
    """Run a single-value COUNT query, returning 0 when the row is absent."""
    row = conn.execute(sql).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _current_season(conn: duckdb.DuckDBPyConnection) -> int:
    """Newest season present anywhere, falling back to the calendar year."""
    best = 0
    for table, col in (
        ("player_game_batting", "season"),
        ("standings", "season"),
        ("player_season_batting", "season"),
        ("statcast_batting_expected", "year"),
    ):
        try:
            row = conn.execute(f"SELECT MAX({col}) FROM {table}").fetchone()
            if row and row[0]:
                best = max(best, int(row[0]))
        except duckdb.Error:
            continue
    return best or date.today().year


def expected_through(conn: duckdb.DuckDBPyConnection, season: int, today: date) -> date:
    """The date current data should reach.

    Today while the season runs. Once every game of the season is stored, its
    final game, so a finished season does not read as stale all winter.
    """
    try:
        played = conn.execute(
            "SELECT wins + losses FROM standings WHERE season = ? AND team_id = ?",
            [season, PADRES_TEAM_ID],
        ).fetchone()
        stored = conn.execute(
            "SELECT COUNT(*), MAX(game_date) FROM game_box WHERE year(game_date) = ?",
            [season],
        ).fetchone()
    except duckdb.Error:
        return today
    # 160, not 162: a canceled game must not leave a finished season stale.
    if played and stored and played[0] >= 160 and stored[0] >= played[0]:
        return stored[1]
    return today


def _as_of(conn: duckdb.DuckDBPyConnection, table: str, cols: list[str]) -> date | None:
    """How far a table reaches: its last game, else when it was last pulled."""
    for col in ("game_date", "ingested_at", "fetched_at"):
        if col in cols:
            row = conn.execute(f"SELECT MAX({col}) FROM {table}").fetchone()
            value = row[0] if row else None
            return value.date() if isinstance(value, datetime) else value
    return None


def _inspect(
    conn: duckdb.DuckDBPyConnection,
    spec: DomainSpec,
    current: int,
    expected: date,
    checks: dict[str, str] | None = None,
    playing: tuple[float, date] | None = None,
) -> CoverageReport:
    cols = _columns(conn, spec.table)
    if not cols:
        return CoverageReport(
            spec.domain,
            spec.table,
            spec.granularity,
            0,
            (),
            None,
            0,
            "MISSING",
            (),
            spec.supports,
            "table absent",
        )

    rows = _count(conn, f"SELECT COUNT(*) FROM {spec.table}")
    season_col = next(
        (
            expr
            for col, expr in (
                ("season", "season"),
                ("year", "year"),
                ("yearID", "yearID"),
                ("transaction_date", "year(transaction_date)"),
            )
            if col in cols
        ),
        None,
    )
    per_season: dict[int, int] = {}
    if season_col:
        per_season = {
            int(s): int(n)
            for s, n in conn.execute(
                f"SELECT {season_col}, COUNT(*) FROM {spec.table} "
                f"WHERE {season_col} IS NOT NULL GROUP BY 1 ORDER BY 1"
            ).fetchall()
        }
    seasons = tuple(per_season)
    latest: date | None = None
    if "game_date" in cols:
        row = conn.execute(f"SELECT MAX(game_date) FROM {spec.table}").fetchone()
        latest = row[0] if row else None

    # Player key varies by table: season tables use player_id, event tables use
    # batter_id/pitcher_id, and some only carry player_name.
    id_col = next(
        (c for c in ("player_id", "batter_id", "pitcher_id", "player_name") if c in cols),
        None,
    )
    n_players = _count(conn, f"SELECT COUNT(DISTINCT {id_col}) FROM {spec.table}") if id_col else 0

    status, reason = _classify(spec, current, rows, seasons, n_players)
    if status == "OK" and spec.min_teams and season_col:
        short = conn.execute(
            f"SELECT {season_col} AS s, COUNT(DISTINCT team_id) FROM {spec.table} "
            f"GROUP BY 1 HAVING COUNT(DISTINCT team_id) < ? ORDER BY 1",
            [spec.min_teams],
        ).fetchall()
        if short:
            status = "PARTIAL"
            reason = f"fewer than {spec.min_teams} teams in " + ", ".join(
                f"{s} ({n})" for s, n in short
            )
    as_of = _as_of(conn, spec.table, cols)
    if status != "EMPTY" and spec.needs_current and as_of and expected - as_of > STALE_AFTER:
        status, reason = "STALE", f"data through {as_of}, expected {expected}"
    if status == "OK" and checks is not None and spec.checks:
        failing = [
            f"{c} {checks.get(c, 'not_run')}" for c in spec.checks if checks.get(c) != "pass"
        ]
        if failing:
            status, reason = "PARTIAL", "join proofs not passing: " + ", ".join(failing)
    measured = _measure(conn, spec, current, seasons, per_season, playing) if rows else ()
    short = [m for m in measured if m.status in ("PARTIAL", "EMPTY") and m.season == current]
    if spec.window:
        short = [m for m in measured if m.status == "PARTIAL"]
    if status == "OK" and short:
        status, reason = "PARTIAL", "; ".join(str(m) for m in short[:3])
        if len(short) > 3:
            reason += f"; and {len(short) - 3} more seasons"
    elif status == "OK":
        whole = [m for m in measured if m.ok and (m.season == current or spec.window)]
        reason += "; " + (str(whole[-1]) if whole else "completeness not measured")
    base = [m for m in measured if m.season == current - 1]
    has_baseline = bool(spec.window and len(seasons) >= 2) or bool(base and all(m.ok for m in base))
    if status == "OK" and not has_baseline and any(c in _CHANGE_CAPS for c in spec.supports):
        reason = "baseline season not whole: " + (
            "; ".join(str(m) for m in base if not m.ok) or f"{current - 1} not held"
        )
    backed: list[str] = []
    blocked: list[str] = []
    for cap in spec.supports:
        # A capability is blocked if the domain isn't OK, or it's a "change" read
        # with no prior-season baseline. A state read (needs_baseline) is still
        # backed — the missing-baseline caveat is carried in _classify's reason.
        if status != "OK" or (cap in _CHANGE_CAPS and not has_baseline):
            blocked.append(cap)
        else:
            backed.append(cap)
    return CoverageReport(
        spec.domain,
        spec.table,
        spec.granularity,
        rows,
        seasons,
        latest,
        n_players,
        status,
        tuple(backed),
        tuple(blocked),
        reason,
        measured,
    )


def _measure(
    conn: duckdb.DuckDBPyConnection,
    spec: DomainSpec,
    current: int,
    seasons: tuple[int, ...],
    per_season: dict[int, int],
    playing: tuple[float, date] | None,
) -> tuple[SeasonCoverage, ...]:
    """Independent completeness for the seasons this domain's claims rest on.

    A closed record is measured in every season of its window. Any other domain is measured in
    the season being judged, plus the one before when a change claim compares against it.
    ``playing`` holds, while the judged season is under way, the share that passes and the first
    day whose games may still be on their way.
    """

    def clock(season: int) -> tuple[Official, float]:
        live = playing if season == current else None
        if live is None:
            return Official(conn, season), COMPLETE
        return Official(conn, season, finished=False, late_from=live[1]), live[0]

    if spec.table in ROWS_PER_GAME:
        least, unit = ROWS_PER_GAME[spec.table]
        out = []
        for season in seasons:
            off, need = clock(season)
            games, basis = off.games()
            m = (Measure(unit, per_season[season], games * least, f"{games:,} games ({basis})"),)
            out.append(SeasonCoverage(spec.table, season, "league", judge(m, need), m))
        return tuple(out)
    if spec.table == "lahman_teams":
        return tuple(_club_seasons(conn, s, per_season[s]) for s in seasons)
    if spec.table == "hist.bwar_player_seasons":
        return _franchise_seasons(conn, current)
    if spec.window:
        wanted = seasons if spec.table == "batting_stance" else ()
    else:
        wanted = [current]
        if any(c in _CHANGE_CAPS for c in spec.supports) and current - 1 in seasons:
            wanted.append(current - 1)
    out = []
    for season in wanted:
        off, need = clock(season)
        for cohort in ("league", "Padres"):
            got = measure_season(conn, spec.table, season, cohort=cohort, official=off, need=need)
            if got.cohort == cohort and got.measures:
                out.append(got)
    return tuple(out)


def _playing(season: int, expected: date, today: date) -> bool:
    """Whether the season's games are still being played on the audit's date."""
    return expected == today and date(season, 1, 1) <= today < date(season, 10, 1)


def _need(conn: duckdb.DuckDBPyConnection, season: int, today: date) -> float:
    """The share that passes mid-season for a total with no dates in it.

    It allows for the feed lag. Where missing games can be dated, ``completeness`` allows only
    for the late ones instead.
    """
    first = conn.execute(
        "SELECT MIN(game_date) FROM game_schedule WHERE season = ? AND game_type = 'R'", [season]
    ).fetchone()
    days = (today - (first[0] if first and first[0] else date(season, 3, 25))).days
    return COMPLETE * max(0.0, 1 - STALE_AFTER.days / max(days, 1))


def _club_seasons(conn: duckdb.DuckDBPyConnection, season: int, held: int) -> SeasonCoverage:
    """One row a club: at least the clubs MLB fielded, more in years with a second major league."""
    clubs = Official(conn, season).clubs
    m = (Measure("clubs", held, clubs, "league size"),)
    return SeasonCoverage("lahman_teams", season, "league", judge(m), m)


def _franchise_seasons(conn: duckdb.DuckDBPyConnection, current: int) -> tuple[SeasonCoverage, ...]:
    """Every Padres season from 1969 to the newest the file holds, with a full club behind each."""
    try:
        rows = conn.execute(
            "SELECT year_id, COALESCE(SUM(pa), 0) FROM hist.bwar_player_seasons "
            "WHERE team_id = 'SDP' GROUP BY 1"
        ).fetchall()
    except duckdb.Error:
        return ()
    held = {int(y): int(pa) for y, pa in rows}
    span = range(1969, max(held, default=1968) + 1)
    # A club cannot play a season on fewer than 33 plate appearances a game.
    short = [y for y in span if held.get(y, 0) < Official(conn, y).scheduled * 33]
    m = Measure(
        "Padres seasons", len(span) - len(short), len(span), "every season since 1969",
        tuple(f"{y} ({held.get(y, 0):,} PA)" for y in short),
    )  # fmt: skip
    status = "PARTIAL" if short else judge([m])
    return (SeasonCoverage("hist.bwar_player_seasons", current, "Padres", status, (m,)),)


def _classify(
    spec: DomainSpec,
    current: int,
    rows: int,
    seasons: tuple[int, ...],
    n_players: int,
) -> tuple[str, str]:
    if rows == 0:
        return "EMPTY", "no rows"
    if spec.needs_current and seasons and current not in seasons:
        return "STALE", f"newest season {seasons[-1]}, current is {current}"
    if spec.window:
        first, last = spec.window
        gaps = sorted(set(range(first, last + 1)) - set(seasons))
        if gaps:
            return "PARTIAL", f"missing {len(gaps)} of {first}-{last}: {gaps}"
        if seasons[0] < first or seasons[-1] > last:
            return "PARTIAL", f"holds {seasons[0]}-{seasons[-1]}, outside the {first}-{last} record"
    if n_players and n_players < spec.min_players:
        return "PARTIAL", f"{n_players} players (< {spec.min_players} expected)"
    if spec.needs_baseline and len(seasons) < 2:
        return "OK", "current-season state only — no prior-year baseline for deltas"
    return "OK", "current and adequately populated"


def audit(
    conn: duckdb.DuckDBPyConnection,
    today: date | None = None,
    checks: dict[str, str] | None = None,
    season: int | None = None,
) -> list[CoverageReport]:
    """Inspect every contracted domain against the live database.

    Args:
        conn: Connection to padres.db.
        today: Override for the staleness clock.
        checks: Join-proof results by check name (``pass``, ``fail`` or ``not_run``). Given,
            a domain whose required check is not ``pass`` is PARTIAL and backs nothing; left
            ``None``, the checks are not consulted and callers behave as before.
        season: The season the claim is about. Defaults to the newest one stored.
    """
    current = season or _current_season(conn)
    today = today or date.today()
    expected = expected_through(conn, current, today)
    playing = None
    if _playing(current, expected, today):
        playing = _need(conn, current, today), today - STALE_AFTER
    return [_inspect(conn, spec, current, expected, checks, playing) for spec in CONTRACT]


def require_fresh(conn: duckdb.DuckDBPyConnection, season: int, today: date) -> None:
    """Refuse present-tense work on stale data.

    Past seasons pass: a look back is not a present-tense claim.

    Raises:
        StaleDataError: If the season has no data or a contracted domain is stale.
    """
    if season < default_season(today):
        return
    if season > _current_season(conn):
        raise StaleDataError(f"No data for {season}. Run `pad sync`.")
    stale = [f"{r.table} ({r.reason})" for r in audit(conn, today) if r.status == "STALE"]
    if stale:
        raise StaleDataError(f"Data is stale. Run `pad sync`. {'; '.join(stale)}")


def can_support(reports: list[CoverageReport], capability: str) -> tuple[bool, str]:
    """Gate a claim on coverage.

    Args:
        reports: Output of :func:`audit`.
        capability: One of the module-level capability constants.

    Returns:
        ``(True, reason)`` if some domain currently backs the capability,
        otherwise ``(False, reason)`` naming why it is unsupported. Either way the reason
        gives observed against expected where an independent count exists.
    """
    for r in reports:
        if capability in r.supports:
            return True, f"{r.domain} ({r.table}): {r.reason}"
    for r in reports:
        if capability in r.blocks:
            return False, f"{r.domain} blocked: {r.reason}"
    return False, "no domain in the contract underpins this capability"


def unsupported(
    conn: duckdb.DuckDBPyConnection, needs: tuple[str, ...], season: int, today: date
) -> list[str]:
    """One note per capability in ``needs`` the data cannot support; empty means go."""
    reports = audit(conn, date.min if season < default_season(today) else today, season=season)
    notes = []
    for cap in needs:
        ok, why = can_support(reports, cap)
        if not ok:
            notes.append(f"Coverage: {cap} unsupported ({why}).")
    return notes


def gate_lenses(
    conn: duckdb.DuckDBPyConnection, angles: list[StoryAngle], season: int, today: date
) -> tuple[list[StoryAngle], list[str]]:
    """Drop angles whose lens the data cannot support, and say which lenses.

    Every unsupported lens is reported, whether or not it produced an angle: an
    empty table makes a detector return nothing, which reads like a quiet day.

    Returns:
        The supported angles and one note per unsupported capability.
    """
    # A past season is a look back, so date staleness does not apply to it.
    reports = audit(conn, date.min if season < default_season(today) else today, season=season)
    notes: list[str] = []
    refused: set[str] = set()
    for cap in sorted({c for caps in LENS_NEEDS.values() for c in caps}):
        ok, why = can_support(reports, cap)
        if ok:
            continue
        lenses = [key for key, caps in LENS_NEEDS.items() if cap in caps]
        refused.update(lenses)
        notes.append(f"Coverage: {cap} unsupported ({why}). Refused: {', '.join(lenses)}.")
    return [a for a in angles if a.key not in refused], notes
