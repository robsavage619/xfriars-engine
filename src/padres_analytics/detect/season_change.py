"""Did a hitter's season change? One test that already counts the looking.

Splitting a season wherever it looks best, for every hitter, on every measure, every day,
finds a big gap in nearly any season of shuffled games. So the split, the hitters, the
measures and the days are all paid for by ``BARS``, one a measure: looked at every day from
every split, a club-season of games in random order clears any of them about 3% of the time.
On-base has the lowest bar because it is the sum of what a hitter does to get on, and most
of the cost of searching four measures bought little. Walks have the highest: they bunch by
stretch, so ten games of them vary 1.13 times as much as independent trials would.

A hitter's own earlier games are few, and their noise hid most real changes. So what was
known of him before the season counts as extra earlier plate appearances. That alone would
call a man who is better than last year all year "changed", so the gap inside the season
must also stand up by itself (``IN_SEASON_BAR``).

Calibrated on shuffled seasons of 14 MLB clubs (2026) and 150 Triple-A clubs (2011 to 2014
and 2017), in three-game and ten-game blocks so a hot stretch stays together. It assumes a
full season of looks, so one look in May is stricter than that.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date

import duckdb
import numpy as np

BARS = {"on_base": 4.18, "walks": 4.78, "strikeouts": 4.5, "contact": 4.5}
IN_SEASON_BAR = 3.25
MEASURED_TO = 0.25  # this far past its bar the chance of a gap by luck is a guess: print a ceiling
MIN_BEFORE_PA, MIN_RECENT_PA = 100, 150
MIN_BEFORE_BBE, MIN_RECENT_BBE = 70, 100
# Share of a hitter's game-log plate appearances the pitch table must hold to read strikeouts.
MIN_PITCH_COVERAGE = 0.95
# How far true rates spread across hitters, and how far one hitter's moves in a year.
# Measured on Triple-A seasons 2010 to 2014; majors 2022 to 2025 move less.
TALENT = {
    "on_base": (0.0276, 0.0179),
    "walks": (0.0277, 0.0157),
    "strikeouts": (0.0520, 0.0208),
}
MIN_LEAGUE_HITTERS = 300  # fewer rows is one club's file, not a league average
# How far a whole club's on-base moves together during a season: nearly always little,
# rarely a lot. How it compares with last season is measured, never assumed.
CLUB_SPREAD, CLUB_LEAP, CLUB_LEAP_SHARE = 0.010, 0.050, 0.05
ON_BASE_NOISE = 0.222  # variance of one plate appearance
CLUB_GAME_HITTERS = 5  # a traded hitter's log also holds games for another club
MAX_CLUB_GAME_HITTERS = 17  # two clubs send up at least 18; one club's most in 2026 was 13


@dataclass(frozen=True)
class Shift:
    """A hitter's recent stretch against all his earlier games this season, on one measure."""

    measure: str
    before: float
    recent: float
    before_n: int
    recent_n: int
    z: float
    half: float
    """Half-width of the interval that covers every split and day searched."""
    series: list[float]
    recent_games: int
    recent_from: date
    recent_to: date
    known: bool = False
    """Whether what was known of him before the season counted toward the test."""

    @property
    def margin(self) -> float:
        """How far past its own bar the gap is. Bars differ, so compare measures by this."""
        return abs(self.z) - BARS[self.measure]

    @property
    def cleared(self) -> bool:
        """Whether the change is larger than a season of shuffled games usually shows."""
        return self.margin >= 0

    @property
    def p_season(self) -> float:
        """Chance that some hitter on a club shows a gap this large on some day of the season."""
        # Never under the rate of 2,000 shuffled majors club-seasons from the bar to MEASURED_TO,
        # in three-game or ten-game blocks, with or without last season on file.
        return min(1.0, 0.039 * math.exp(-3.0 * self.margin))


def known_before(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int
) -> dict[str, tuple[float, float]]:
    """What a hitter's rates were expected to be before the season, from the season before.

    His own line is pulled toward the league by its size and by how much hitters move in a
    year. A hitter with no line gets the league's rate.

    Returns:
        Per measure, the plate appearances that knowledge is worth and the rate. Empty when
        last season is not on file for the league.
    """
    return _known_for(conn, [player_id], season).get(player_id, {})


def _known_for(
    conn: duckdb.DuckDBPyConnection, ids: list[int], season: int
) -> dict[int, dict[str, tuple[float, float]]]:
    """:func:`known_before` for several hitters in two queries."""
    line = """
        count(DISTINCT player_id), sum(pa), sum(TRY_CAST(obp AS DOUBLE) * pa) / sum(pa),
          sum(bb) / sum(pa), sum(so) / sum(pa)
        FROM player_season_batting
        WHERE season = ? AND pa > 0 AND TRY_CAST(obp AS DOUBLE) IS NOT NULL
          AND bb IS NOT NULL AND so IS NOT NULL
        """
    try:
        league = conn.execute(f"SELECT {line}", [season - 1]).fetchone()
        own = conn.execute(
            f"SELECT player_id, {line} AND list_contains(?, player_id) GROUP BY player_id",
            [season - 1, ids],
        ).fetchall()
    except duckdb.CatalogException:
        return {}
    if league is None or league[0] < MIN_LEAGUE_HITTERS:
        return {}
    his = {r[0]: r[1:] for r in own}
    return {pid: _expected(league, his.get(pid)) for pid in ids}


def _expected(league: tuple, his: tuple | None) -> dict[str, tuple[float, float]]:
    """Worth and rate per measure, from the league's line and his (None when he has none)."""
    out = {}
    for i, (measure, (spread, drift)) in enumerate(TALENT.items(), start=2):
        mean = float(league[i])
        carry = 1 - drift**2 / (2 * spread**2)  # correlation of true rates a year apart
        noise = mean * (1 - mean)
        seen = spread**2 / (spread**2 + noise / float(his[1])) if his else 0.0
        rate = mean + carry * seen * (float(his[i]) - mean) if his else mean
        out[measure] = (rate * (1 - rate) / (spread**2 * (1 - carry**2 * seen)), rate)
    return out


def club_offsets(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, days: list[date]
) -> tuple[tuple[np.ndarray, np.ndarray], float]:
    """How far his teammates' on-base ran from what was expected of them, around each split.

    When a whole lineup moves, or a whole club is better than last season, that is not one
    hitter's change. The club's level over the season so far comes off in full: shrinking it
    left part of a better club for last season to turn into his change. Only the difference
    between the two windows is shrunk, because lineups rarely move together during a season.

    Args:
        conn: Read connection to the store.
        player_id: The hitter, left out of his own club.
        season: Season year.
        days: His game days in order.

    Returns:
        The offset before and after each split of his games, and the variance of the club's
        level. All zeros when he has no teammates.

    Raises:
        ValueError: If the game log holds more than one club.
    """
    none = np.zeros(len(days) - 1)
    # Whoever batted beside him counts, not today's active roster: hitters since cut or hurt
    # shaped the club's level, and a newcomer's games elsewhere did not.
    rows = conn.execute(
        """
        WITH log AS (
          SELECT player_id, game_date, hits + bb + hbp AS reached, ab + bb + hbp AS pa,
            count(DISTINCT player_id) OVER (PARTITION BY game_pk) AS hitters
          FROM player_game_batting
          WHERE season = ? AND game_date <= ? AND ab + bb + hbp > 0)
        SELECT player_id, game_date, sum(reached), sum(pa), max(hitters) FROM log
        WHERE hitters >= ? AND player_id != ? GROUP BY ALL ORDER BY game_date, player_id
        """,
        [season, days[-1], CLUB_GAME_HITTERS, player_id],
    ).fetchall()
    if not rows:
        return (none, none), 0.0
    if (most := max(r[4] for r in rows)) > MAX_CLUB_GAME_HITTERS:
        raise ValueError(
            f"player_game_batting has {most} hitters in one {season} game: more than one club, "
            "so a hitter's teammates cannot be told from his opponents"
        )
    who = [r[0] for r in rows]
    reached, pa = (np.array([float(r[i]) for r in rows]) for i in (2, 3))
    known = _known_for(conn, sorted(set(who)), season)
    mates, at = np.unique(who, return_inverse=True)
    his_pa = np.bincount(at, pa)
    if known:
        worth, expected = np.array([known[int(i)]["on_base"] for i in mates]).T
    else:  # no last season: each teammate against his own season so far, so the level is zero
        worth, expected = np.full(len(mates), np.inf), np.bincount(at, reached) / his_pa
    rate = expected[at]
    played = [r[1] for r in rows]
    through = np.array([bisect_right(played, d) for d in days])
    excess = np.r_[0.0, np.cumsum(reached - pa * rate)][through]
    chances = np.r_[0.0, np.cumsum(pa)][through]
    everyone = chances[-1]
    if not everyone:
        return (none, none), 0.0
    level = excess[-1] / everyone
    doubt = float(
        (his_pa**2 * expected * (1 - expected) / worth).sum() / everyone**2
        + ON_BASE_NOISE / everyone
    )
    early = chances[:-1]
    n0, n1 = np.maximum(early, 1), np.maximum(everyone - early, 1)
    gap = (excess[-1] - excess[:-1]) / n1 - excess[:-1] / n0
    noise = ON_BASE_NOISE * (1 / n0 + 1 / n1)
    small, big = noise + CLUB_SPREAD**2, noise + CLUB_LEAP**2
    odds = CLUB_LEAP_SHARE / (1 - CLUB_LEAP_SHARE) * np.sqrt(small / big)
    odds = odds * np.exp(gap**2 / 2 * (1 / small - 1 / big))
    gap = gap * (CLUB_SPREAD**2 / small + odds * CLUB_LEAP**2 / big) / (1 + odds)
    return (level - gap * n1 / everyone, level + gap * n0 / everyone), doubt


def strongest_split(
    total: np.ndarray,
    n: np.ndarray,
    min_before: int,
    min_recent: int,
    squares: np.ndarray | None,
    known: tuple[float, float] | None = None,
    club: tuple[np.ndarray, np.ndarray] | None = None,
) -> tuple[int, float, float] | None:
    """The split of games into earlier and recent with the largest standardized gap.

    Args:
        total: Per-game sum of the measure, in date order.
        n: Per-game chances (plate appearances or batted balls).
        min_before: Chances needed before the split.
        min_recent: Chances needed after it.
        squares: Per-game sum of squares; None for a yes-or-no outcome.
        known: Chances that what was known before the season is worth, and the rate.
        club: The club's offset before and after each split, taken off his own rates.

    Returns:
        Games before the split, z (recent minus earlier) and the standard error of the gap
        inside the season, or None when no split leaves enough on both sides.
    """
    cx, cn = np.cumsum(total), np.cumsum(n)
    x0, n0 = cx[:-1], cn[:-1]
    x1, n1 = cx[-1] - x0, cn[-1] - n0
    if club is not None:
        x0, x1 = x0 - n0 * club[0], x1 - n1 * club[1]
    ok = np.flatnonzero((n0 >= min_before) & (n1 >= min_recent))
    if not len(ok):
        return None
    mean = cx[-1] / cn[-1]
    var = mean * (1 - mean) if squares is None else squares.sum() / cn[-1] - mean**2
    if var <= 0:
        return None
    se = np.sqrt(var * (1 / n0[ok] + 1 / n1[ok]))
    z = (x1[ok] / n1[ok] - x0[ok] / n0[ok]) / se
    if known is not None:
        worth, rate = known
        a0, b0 = x0[ok] + worth * rate, n0[ok] + worth
        p = (a0 + x1[ok]) / (b0 + n1[ok])
        whole = (x1[ok] / n1[ok] - a0 / b0) / np.sqrt(p * (1 - p) * (1 / b0 + 1 / n1[ok]))
        stands = (np.abs(z) >= IN_SEASON_BAR) & (np.sign(z) == np.sign(whole))
        # A split that fails inside the season keeps a value too small to clear a bar.
        z = np.where(stands, whole, np.clip(z, -IN_SEASON_BAR, IN_SEASON_BAR))
    i = int(np.abs(z).argmax())
    return int(ok[i]) + 1, float(z[i]), float(se[i])


def _shift(
    measure: str,
    rows: list[tuple],
    min_before: int,
    min_recent: int,
    *,
    spread: bool = False,
    known: tuple[float, float] | None = None,
    club: tuple[np.ndarray, np.ndarray] | None = None,
) -> Shift | None:
    """Build a :class:`Shift` from ``(date, sum, chances[, squares])`` game rows."""
    if not rows:
        return None
    x, n = (np.array([float(r[i]) for r in rows]) for i in (1, 2))
    sq = np.array([float(r[3]) for r in rows]) if spread else None
    split = strongest_split(x, n, min_before, min_recent, sq, known, club)
    if split is None:
        return None
    k, z, se = split
    # Trailing 15 games: one game's rate is a coin flip and draws as noise.
    series = [float(x[max(0, i - 14) : i + 1].sum() / n[max(0, i - 14) : i + 1].sum()) for i in range(14, len(x))]  # noqa: E501  # fmt: skip
    return Shift(
        measure=measure,
        before=float(x[:k].sum() / n[:k].sum()),
        recent=float(x[k:].sum() / n[k:].sum()),
        before_n=int(n[:k].sum()),
        recent_n=int(n[k:].sum()),
        z=z,
        half=BARS[measure] * se,
        series=series,
        recent_games=len(x) - k,
        recent_from=rows[k][0],
        recent_to=rows[-1][0],
        known=known is not None,
    )


def plate_shifts(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, as_of: date
) -> list[Shift]:
    """On-base, walk and strikeout shifts in his games through ``as_of``."""
    log = conn.execute(
        """
        SELECT game_date, hits + bb + hbp, ab + bb + hbp, bb FROM player_game_batting
        WHERE player_id = ? AND season = ? AND game_date <= ? AND (ab + bb + hbp) > 0
        ORDER BY game_date, game_pk
        """,
        [player_id, season, as_of],
    ).fetchall()
    pitches = conn.execute(
        """
        WITH p AS (
          SELECT game_pk, game_date, type, description,
            count(*) FILTER (WHERE type = 'S') OVER (PARTITION BY game_pk, at_bat_number) AS s,
            row_number() OVER (
              PARTITION BY game_pk, at_bat_number ORDER BY pitch_number DESC) AS last
          FROM statcast_batter_pitches
          WHERE batter_id = ? AND season = ? AND game_type = 'R' AND game_date <= ?)
        SELECT min(game_date),
          count(*) FILTER (WHERE type = 'S' AND s >= 3 AND
            description NOT IN ('foul', 'hit_into_play')), count(*)
        FROM p WHERE last = 1 GROUP BY game_pk ORDER BY 1, game_pk
        """,
        [player_id, season, as_of],
    ).fetchall()
    if sum(r[2] for r in pitches) < MIN_PITCH_COVERAGE * sum(r[2] for r in log):
        pitches = []  # a hitter's missing games would read as a change
    games = {"on_base": log, "walks": [(r[0], r[3], r[2]) for r in log], "strikeouts": pitches}
    known = known_before(conn, player_id, season)
    club = None
    if log:
        club, doubt = club_offsets(conn, player_id, season, [r[0] for r in log])
        if known:  # not knowing the club's level makes last season say less about him
            worth, rate = known["on_base"]
            known["on_base"] = (worth / (1 + doubt * worth / (rate * (1 - rate))), rate)
    found = [
        _shift(
            m,
            rows,
            MIN_BEFORE_PA,
            MIN_RECENT_PA,
            known=known.get(m),
            club=club if m == "on_base" else None,
        )
        for m, rows in games.items()
    ]
    return [s for s in found if s is not None]


def contact_shift(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, as_of: date
) -> Shift | None:
    """Expected wOBA on contact, from batted balls up to ``as_of``."""
    rows = conn.execute(
        """
        SELECT min(game_date), sum(estimated_woba), count(*), sum(estimated_woba ** 2)
        FROM statcast_batted_balls
        WHERE player_id = ? AND season = ? AND game_type = 'R' AND game_date <= ?
          AND estimated_woba IS NOT NULL
        GROUP BY game_pk ORDER BY 1, game_pk
        """,
        [player_id, season, as_of],
    ).fetchall()
    return _shift("contact", rows, MIN_BEFORE_BBE, MIN_RECENT_BBE, spread=True)
