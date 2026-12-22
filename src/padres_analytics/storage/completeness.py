"""How much of a season a table really holds, against a count from a different source.

A row count cannot tell a full season from one row of it. Each table here is measured
against an independent count of the same people, plate appearances or games: Savant's season
plate appearances against MLB Stats API's, the standings against the schedule, the pitch table
against the hitters Savant lists. A finished season also has a public floor (30 clubs, 162
games), so two feeds that are short together cannot vouch for each other.

Read-only. :func:`measure_season` is the entry point; ``storage.coverage`` calls it for every
contracted domain.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from functools import cached_property

import duckdb

from padres_analytics.config import PADRES_TEAM_ID

logger = logging.getLogger(__name__)

COMPLETE = 0.98  # share of the independent count a complete season holds
OVER = 1.02  # above this the table holds more than was played: duplicated rows
PERSON = 0.90  # share of his own official total below which a person counts as missing
REGULAR_PA = 100  # league event tables are loaded for hitters with this many plate appearances
SHOWN = 8  # missing names quoted in a reason; the full list stays on the measure

_CLUBS = ((1998, 30), (1993, 28), (1977, 26), (1969, 24), (1962, 20), (1961, 18), (1901, 16))
# Fewest games any club played in the seasons cut short by war, strikes or the pandemic.
_SHORT = {1918: 122, 1919: 136, 1972: 153, 1981: 102, 1994: 111, 1995: 143, 2020: 58}
_MIN_PA = 36  # plate appearances a club gets in a game; the lowest league average is near 37


@dataclass(frozen=True)
class Measure:
    """One unit counted in the table and in a different source.

    Args:
        unit: What is counted, for example ``plate appearances``.
        observed: Count in the table.
        expected: Count from ``basis``.
        basis: Where the expected count comes from.
        missing: Every person, game or club that is short, named where the source allows it.
        gates: Whether a shortfall in this unit makes the season partial.
        exact: The expected count is a total, not a minimum, so holding clearly more than it
            means duplicated rows.
        dated: The source says which day each missing unit belongs to, so feed lag is already
            taken out and no further shortfall is allowed for it.
    """

    unit: str
    observed: int
    expected: int
    basis: str
    missing: tuple[str, ...] = ()
    gates: bool = True
    exact: bool = False
    dated: bool = False

    @property
    def share(self) -> float:
        """Observed as a share of expected."""
        return self.observed / self.expected if self.expected else 0.0

    def __str__(self) -> str:
        """Counts and share, with the source when short and the first few missing names."""
        text = f"{self.observed:,} of {self.expected:,} {self.unit} ({self.share:.1%})"
        if self.gates and self.share < COMPLETE:
            text += f" by {self.basis}"
        if self.missing:
            more = len(self.missing) - SHOWN
            text += f", missing {', '.join(self.missing[:SHOWN])}"
            text += f" and {more:,} more" if more > 0 else ""
        return text


@dataclass(frozen=True)
class SeasonCoverage:
    """What one table holds of one season for one cohort.

    ``status`` is ``COMPLETE``, ``PARTIAL``, ``EMPTY`` or ``UNMEASURED``. ``UNMEASURED`` means no
    independent count exists in this store: it is not a pass.
    """

    table: str
    season: int
    cohort: str
    status: str
    measures: tuple[Measure, ...] = ()

    @property
    def ok(self) -> bool:
        """True only when the season was measured and is whole."""
        return self.status == "COMPLETE"

    @property
    def missing(self) -> tuple[str, ...]:
        """Everything named as missing, across units."""
        return tuple(m for x in self.measures for m in x.missing)

    def __str__(self) -> str:
        """One line fit for a coverage reason."""
        counts = "; ".join(str(m) for m in self.measures) or "no independent count in this store"
        return f"{self.season} {self.cohort}: {counts}"


@dataclass
class _Person:
    name: str
    pa: int = 0
    bip: int = 0
    ab: int = 0
    savant_pa: int = 0
    mlb_pa: int = 0
    padre: bool = False


def _rows(conn: duckdb.DuckDBPyConnection, sql: str, args: list[object]) -> list[tuple]:
    """Rows, or none when the store has no such table or column."""
    try:
        return conn.execute(sql, args).fetchall()
    except (duckdb.CatalogException, duckdb.BinderException) as exc:
        logger.debug("completeness: %s", exc)
        return []


class Official:
    """The independent counts for one season. Reads each source once."""

    def __init__(
        self,
        conn: duckdb.DuckDBPyConnection,
        season: int,
        finished: bool = True,
        late_from: date | None = None,
    ) -> None:
        """Bind to a season.

        Args:
            conn: Read connection to padres.db.
            season: Season to count.
            finished: Turn on the public league floor.
            late_from: While the season is being played, the first day whose games may not have
                arrived yet. A game missing from an earlier day is a hole, not a late feed.
        """
        self.conn, self.season, self.finished, self.late_from = conn, season, finished, late_from

    @property
    def clubs(self) -> int:
        """Clubs in MLB that season, 0 before 1901."""
        return next((n for first, n in _CLUBS if self.season >= first), 0)

    @property
    def scheduled(self) -> int:
        """Games every club must have played in a finished season."""
        if not self.finished or not self.clubs:
            return 0
        return _SHORT.get(self.season, 160 if self.season >= 1962 else 137)

    @cached_property
    def standings(self) -> dict[int, tuple[int, int]]:
        """Club to wins and losses."""
        rows = _rows(
            self.conn,
            "SELECT DISTINCT team_id, wins, losses FROM standings WHERE season = ?",
            [self.season],
        )
        return {int(t): (int(w or 0), int(x or 0)) for t, w, x in rows}

    @cached_property
    def schedule(self) -> dict[int, tuple[date, int, int]]:
        """Finished regular-season games: id to date, home and away club."""
        rows = _rows(
            self.conn,
            "SELECT game_pk, game_date, home_team_id, away_team_id FROM game_schedule "
            "WHERE season = ? AND game_type = 'R' AND home_score IS NOT NULL",
            [self.season],
        )
        return {int(g): (d, int(h or 0), int(a or 0)) for g, d, h, a in rows}

    def games(self, *, skip: str = "") -> tuple[int, str]:
        """League games played: the largest count any source other than ``skip`` gives."""
        counts = [
            (self.clubs * self.scheduled // 2, "league size"),
            (len(self.schedule), "schedule"),
            (sum(w + x for w, x in self.standings.values()) // 2, "standings"),
        ]
        return max((c for c in counts if c[1] != skip), key=lambda c: c[0])

    def team_games(self, team_id: int, *, skip: str = "") -> tuple[int, str]:
        """One club's games played, by the same rule."""
        counts = [
            (self.scheduled, "league size"),
            (sum(team_id in g[1:] for g in self.schedule.values()), "schedule"),
            (sum(self.standings.get(team_id, (0, 0))), "standings"),
        ]
        return max((c for c in counts if c[1] != skip), key=lambda c: c[0])

    @cached_property
    def hitters(self) -> dict[int, _Person]:
        """Every hitter either season source lists, with the larger of the two totals."""
        out: dict[int, _Person] = {}
        for pid, name, pa, bip in _rows(
            self.conn,
            "SELECT player_id, any_value(player_name), max(pa), max(bip) "
            "FROM statcast_batting_expected WHERE year = ? GROUP BY 1",
            [self.season],
        ):
            out[int(pid)] = _Person(str(name or pid), int(pa or 0), int(bip or 0), 0, int(pa or 0))
        for pid, name, pa, ab, so, padre in _rows(
            self.conn,
            "SELECT player_id, any_value(player_name), sum(pa), sum(ab), sum(so), "
            "bool_or(team_id = ?) FROM (SELECT DISTINCT player_id, player_name, team_id, pa, ab, "
            "so FROM player_season_batting WHERE season = ?) GROUP BY 1",
            [PADRES_TEAM_ID, self.season],
        ):
            p = out.setdefault(int(pid), _Person(str(name or pid)))
            p.mlb_pa, p.ab, p.padre = int(pa or 0), int(ab or 0), bool(padre)
            p.pa = max(p.pa, p.mlb_pa)
            p.bip = max(p.bip, p.ab - int(so or 0))
        return out

    @cached_property
    def padres_pitchers(self) -> dict[int, _Person]:
        """Padres pitchers and every batter they faced that season, for any club."""
        rows = _rows(
            self.conn,
            "SELECT player_id, any_value(player_name), sum(tbf) FROM (SELECT DISTINCT player_id, "
            "player_name, team_id, tbf FROM player_season_pitching WHERE season = ?) "
            "GROUP BY 1 HAVING bool_or(team_id = ?)",
            [self.season, PADRES_TEAM_ID],
        )
        return {int(p): _Person(str(n or p), int(t or 0), padre=True) for p, n, t in rows}


# Table to: unit, SQL giving (person, count) for a season, and the official attribute.
_BY_PERSON = {
    "statcast_batter_pitches": (
        "plate appearances",
        "SELECT batter_id, count(DISTINCT (game_pk, at_bat_number)) FROM statcast_batter_pitches "
        "WHERE season = ? AND game_type = 'R' GROUP BY 1",
        "pa",
    ),
    "statcast_batted_balls": (
        "balls in play",
        "SELECT player_id, count(*) FROM statcast_batted_balls "
        "WHERE season = ? AND game_type = 'R' GROUP BY 1",
        "bip",
    ),
    "player_season_batting": (
        "plate appearances",
        "SELECT player_id, sum(pa) FROM player_season_batting WHERE season = ? GROUP BY 1",
        "savant_pa",
    ),
    "statcast_batting_expected": (
        "plate appearances",
        "SELECT player_id, sum(pa) FROM statcast_batting_expected WHERE year = ? GROUP BY 1",
        "mlb_pa",
    ),
    "player_game_batting": (
        "at-bats",
        "SELECT player_id, sum(ab) FROM player_game_batting WHERE season = ? GROUP BY 1",
        "ab",
    ),
    "statcast_pitches": (
        "batters faced",
        "SELECT pitcher_id, count(DISTINCT (game_pk, at_bat_number)) FROM statcast_pitches "
        "WHERE season = ? AND game_type = 'R' GROUP BY 1",
        "pa",
    ),
}
_BASIS = {
    "savant_pa": "Savant season totals",
    "mlb_pa": "MLB Stats API season totals",
    "pa": "official season totals",
    "bip": "official season totals",
    "ab": "MLB Stats API season totals",
}
# Loaded only for hitters with REGULAR_PA or more, so that is the league cohort they answer for.
_REGULARS_ONLY = frozenset(
    {
        "statcast_batter_pitches",
        "statcast_batted_balls",
        "statcast_batter_percentile_ranks",
        "batting_stance",
    }
)
_PADRES_ONLY = frozenset({"player_game_batting", "statcast_pitches"})
_LISTED = {"statcast_batter_percentile_ranks": "year", "batting_stance": "season"}
_EVENTS = {
    "statcast_batter_pitches": "season = ? AND game_type = 'R'",
    "statcast_batted_balls": "season = ? AND game_type = 'R'",
}

# Fewest rows a game can leave in a full historical load, for tables no person table covers.
ROWS_PER_GAME = {
    "retrosheet_game_logs": (1, "games"),
    "retrosheet_events": (66, "plate appearances"),
    "statcast_all_pitches": (270, "pitches"),
}


def _people(
    held: dict[int, int], people: dict[int, _Person], attr: str, unit: str
) -> tuple[Measure, Measure]:
    """Units and people held for a cohort, naming each person who is short."""
    want = {pid: getattr(p, attr) for pid, p in people.items() if getattr(p, attr)}
    short = sorted(
        (pid for pid, n in want.items() if held.get(pid, 0) < PERSON * n), key=lambda p: -want[p]
    )
    names = tuple(f"{people[p].name} ({held.get(p, 0):,} of {want[p]:,})" for p in short)
    basis = _BASIS[attr]
    return (
        Measure(unit, sum(held.get(p, 0) for p in want), sum(want.values()), basis, exact=True),
        Measure("people", len(want) - len(short), len(want), basis, names, gates=False),
    )


def _floor(units: Measure, least: int, basis: str, total: int) -> Measure:
    """Measure against games played when the other source is itself short of them.

    ``total`` counts everyone the table holds, because a short source cannot say who belongs.
    """
    return units if units.expected >= least else Measure(units.unit, total, least, basis)


def _missing_games(
    have: set[int], want: dict[int, tuple[date, int, int]], late_from: date | None
) -> Measure:
    due = {g for g, v in want.items() if g in have or late_from is None or v[0] < late_from}
    gone = sorted((want[g][0], g) for g in due - have)
    return Measure(
        "games",
        len(due) - len(gone),
        len(due),
        "schedule",
        tuple(f"{d} game {g}" for d, g in gone),
        dated=late_from is not None,
    )


def _measures(
    conn: duckdb.DuckDBPyConnection, table: str, off: Official, cohort: str, ids: set[int] | None
) -> list[Measure]:
    season = off.season
    padres = cohort == "Padres"
    if table in _BY_PERSON:
        unit, sql, attr = _BY_PERSON[table]
        held = {int(p): int(n or 0) for p, n in _rows(conn, sql, [season]) if p is not None}
        pool = off.padres_pitchers if table == "statcast_pitches" else off.hitters
        if ids is not None:
            pool = {p: pool.get(p, _Person(str(p))) for p in ids}
        elif padres:
            pool = {p: x for p, x in pool.items() if x.padre}
        elif table in _REGULARS_ONLY:
            pool = {p: x for p, x in pool.items() if x.pa >= REGULAR_PA}
        units, people = _people(held, pool, attr, unit)
        out = [units, people]
        if ids is None and unit in ("plate appearances", "batters faced"):
            games, basis = off.team_games(PADRES_TEAM_ID) if padres else off.games()
            sides = games if padres else games * 2
            share = 0.9 if table in _REGULARS_ONLY else 1.0  # regulars take about 95% of them
            floor = round(sides * _MIN_PA * share)
            total = sum(held.get(p, 0) for p in pool) if padres else sum(held.values())
            by_games = _floor(units, floor, f"{games:,} games ({basis}) at {_MIN_PA} a side", total)
            if by_games is not units:  # the source of names is short, so its names prove nothing
                out = [by_games]
        if ids is None and not padres and table == "player_season_batting":
            clubs = _rows(
                conn,
                "SELECT count(DISTINCT team_id) FROM player_season_batting WHERE season = ?",
                [season],
            )
            out.append(Measure("clubs", int(clubs[0][0]), off.clubs, "league size"))
        if ids is None and off.schedule and (table in _EVENTS or table in _PADRES_ONLY):
            where = _EVENTS.get(table, "season = ?")
            got = _rows(conn, f"SELECT DISTINCT game_pk FROM {table} WHERE {where}", [season])
            own = padres or table in _PADRES_ONLY
            want = {g: v for g, v in off.schedule.items() if not own or PADRES_TEAM_ID in v[1:]}
            out.append(_missing_games({int(g[0]) for g in got}, want, off.late_from))
        return out
    if table in _LISTED:
        got = _rows(
            conn, f"SELECT DISTINCT player_id FROM {table} WHERE {_LISTED[table]} = ?", [season]
        )
        have = {int(r[0]): 1 for r in got}
        pool = {
            p: _Person(x.name, 1)
            for p, x in off.hitters.items()
            if (p in ids if ids is not None else x.pa >= REGULAR_PA and (x.padre or not padres))
        }
        _, people = _people(have, pool, "pa", "people")
        return [
            Measure(
                f"hitters with {REGULAR_PA}+ PA" if ids is None else "people",
                people.observed,
                people.expected,
                people.basis,
                people.missing,
            )
        ]
    if table == "player_season_pitching":
        rows = _rows(
            conn,
            "SELECT count(DISTINCT team_id), sum(tbf), sum(tbf) FILTER (WHERE team_id = ?) "
            "FROM player_season_pitching WHERE season = ?",
            [PADRES_TEAM_ID, season],
        )
        clubs, tbf, own = rows[0] if rows else (0, 0, 0)
        games, basis = off.team_games(PADRES_TEAM_ID) if padres else off.games()
        floor = games * _MIN_PA * (1 if padres else 2)
        seen = int((own if padres else tbf) or 0)
        batted = 0 if padres else sum(p.pa for p in off.hitters.values())
        faced = Measure("batters faced", seen, batted, "league plate appearances", exact=True)
        out = [_floor(faced, floor, f"{games:,} games ({basis}) at {_MIN_PA} a side", seen)]
        return out if padres else [*out, Measure("clubs", int(clubs), off.clubs, "league size")]
    if table == "standings":
        clubs = Measure(
            "clubs",
            len(off.standings),
            off.clubs,
            "league size",
            tuple(f"team {t}" for t in sorted(_current_clubs(off) - off.standings.keys())),
        )
        wins = sum(w for w, _ in off.standings.values())
        losses = sum(x for _, x in off.standings.values())
        games, basis = off.games(skip="standings")
        return [
            clubs,
            Measure("losses for the wins listed", losses, wins, "every win is a loss"),
            Measure("games", (wins + losses) // 2, games, basis),
        ]
    if table == "game_box":
        got = _rows(conn, "SELECT game_pk FROM game_box WHERE year(game_date) = ?", [season])
        want = {g: v for g, v in off.schedule.items() if PADRES_TEAM_ID in v[1:]}
        games, basis = off.team_games(PADRES_TEAM_ID)
        out = [Measure("Padres games", len({g[0] for g in got}), games, basis)]
        return (
            [*out, _missing_games({int(g[0]) for g in got}, want, off.late_from)] if want else out
        )
    if table == "game_schedule":
        games, basis = off.games(skip="schedule")
        return [Measure("finished games", len(off.schedule), games, basis)]
    return []


def _current_clubs(off: Official) -> set[int]:
    from padres_analytics.ingest.league_transactions import CLUB_IDS

    return set(CLUB_IDS) if off.clubs == len(CLUB_IDS) else set()


def judge(measures: Iterable[Measure], need: float = COMPLETE) -> str:
    """Status for a set of measures.

    Every gating unit must be at least ``need`` complete, or :data:`COMPLETE` when it is dated.
    """
    gating = [m for m in measures if m.gates and m.expected]
    if not gating:
        return "UNMEASURED"
    if all(m.observed == 0 for m in gating):
        return "EMPTY"
    whole = all(
        m.share >= (COMPLETE if m.dated else need) and not (m.exact and m.share > OVER)
        for m in gating
    )
    return "COMPLETE" if whole else "PARTIAL"


def measure_season(
    conn: duckdb.DuckDBPyConnection,
    table: str,
    season: int,
    *,
    cohort: str = "league",
    player_ids: Iterable[int] | None = None,
    finished: bool = True,
    need: float = COMPLETE,
    official: Official | None = None,
) -> SeasonCoverage:
    """Measure one table's season for the cohort a claim is about.

    Args:
        conn: Read connection to padres.db.
        table: Table to measure.
        season: Season to measure.
        cohort: ``league`` (the hitters the table is meant to hold) or ``Padres`` (everyone who
            played for the club that season, over his whole season).
        player_ids: Exactly these people instead. A claim about one hitter against his peers
            should measure him here and the league as well.
        finished: False while the season is being played, which drops the full-season floor.
        need: Share of the independent count that passes.
        official: Independent counts to reuse across tables.

    Returns:
        Observed and expected counts, with every missing person or game the sources can name.
    """
    if cohort not in ("league", "Padres"):
        raise ValueError(f"cohort must be 'league' or 'Padres', got {cohort!r}")
    ids = {int(p) for p in player_ids} if player_ids is not None else None
    if table in _PADRES_ONLY and ids is None:
        cohort = "Padres"
    off = official or Official(conn, season, finished)
    measures = tuple(_measures(conn, table, off, cohort, ids))
    label = f"{len(ids)} named" if ids is not None else cohort
    return SeasonCoverage(table, season, label, judge(measures, need), measures)
