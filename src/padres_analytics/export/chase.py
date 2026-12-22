"""Chase-rate story export for the public site.

Every count comes from SQL over ``statcast_batter_pitches``. The table has no team
column, so a Padres hitter is proven per game: a batter's team in a Padres game is
Padres if the MLB season-by-team table holds a Padres row for him and no row for the
opponent, and the opponent in the reverse case. Batter-games that are ambiguous are
excluded and counted. The export refuses if the structural checks in
:func:`prove_padres_filter` fail.

The split date is 13 weeks from opening day in a 26-week schedule. The season had been
seen by the time it was chosen, and ``splitReason`` says so; the turnaround page prints the
same sentence.

A verdict is "less" or "more" only when the change clears chance on its own and net of the
league, and "same" only when both ranges sit inside a stated margin. Anything else is
"unclear": failing to find a change is not finding there was none.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.detect.aggregates import _SWING
from padres_analytics.export import Card, ExportError, Gloss, Proof
from padres_analytics.tweets.verify import check_scope_upgrade, digit_audit

if TYPE_CHECKING:
    import duckdb

_HALF_WEEKS = 13
_ZONE_X = 0.83  # rulebook half-width in feet, as detect/spatial.py
_LAB = "_chase_lab"
_Z95 = 1.96
_MIN_GAMES = 10  # a side; with 2, one level season in 5 looks changed
_MARGIN = 1.0  # points: one extra swing per hundred pitches off the plate is no change
_REGIONS = {
    "up": ("High", "above"),
    "down": ("Low", "below"),
    "left": ("Leftside", "to the left of"),
    "right": ("Rightside", "to the right of"),
}
_REGION_CASE = f"""CASE
  WHEN plate_z - sz_top >= GREATEST(
    sz_bot - plate_z, -plate_x - {_ZONE_X}, plate_x - {_ZONE_X}) THEN 'up'
  WHEN sz_bot - plate_z >= GREATEST(-plate_x - {_ZONE_X}, plate_x - {_ZONE_X}) THEN 'down'
  WHEN -plate_x >= plate_x THEN 'left' ELSE 'right' END"""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Rate(_Strict):
    """Swings over outside-zone pitches."""

    outside: int
    swings: int
    rate: float

    @model_validator(mode="after")
    def _rate_matches(self) -> Rate:
        if self.outside <= 0 or abs(100 * self.swings / self.outside - self.rate) >= 0.05:
            raise ValueError("rate must equal swings over outside pitches")
        return self


class Region(_Strict):
    """One side of the zone, before and since the split."""

    key: str
    label: str
    before: Rate
    after: Rate


class Totals(_Strict):
    """Before and since rates."""

    before: Rate
    after: Rate


class Headline(_Strict):
    """The two headline rates; key names are fixed by the site schema."""

    splitStart: float  # noqa: N815 - name fixed by the site schema
    final: float
    startLabel: str  # noqa: N815


class Annotations(_Strict):
    """Allow-listed words for the hand-drawn notes."""

    highlight: str
    startNote: str  # noqa: N815
    scopeStruck: str  # noqa: N815
    scopeNote: str  # noqa: N815


class Window(_Strict):
    """Data source and the first season it covers."""

    source: str
    since: int


class Weekly(_Strict):
    """Weekly rates and the pitch counts behind them."""

    firstHalf: list[float]  # noqa: N815
    secondHalf: list[float]  # noqa: N815
    firstHalfPitches: list[int]  # noqa: N815
    secondHalfPitches: list[int]  # noqa: N815
    leagueFirstHalf: list[float]  # noqa: N815
    leagueSecondHalf: list[float]  # noqa: N815
    weekStarts: list[str]  # noqa: N815


class Titles(_Strict):
    """Chart titles."""

    weekly: str
    zone: str


Verdict = Literal["less", "more", "same", "unclear"]


class Noise(_Strict):
    """The change in points with its 95% range, alone and net of the league.

    Pitches in one game share a pitcher and an umpire, so games are the unit.
    """

    change: float
    lo: float
    hi: float
    netChange: float  # noqa: N815
    netLo: float  # noqa: N815
    netHi: float  # noqa: N815
    margin: float
    verdict: Verdict

    @model_validator(mode="after")
    def _verdict_follows(self) -> Noise:
        if self.verdict != _judge((self.lo, self.hi), (self.netLo, self.netHi), self.margin):
            raise ValueError("the verdict must follow from the ranges")
        return self


def _judge(own: tuple[float, float], net: tuple[float, float], margin: float) -> Verdict:
    """What two 95% ranges allow to be said."""
    if own[1] < 0 and net[1] < 0:
        return "less"
    if own[0] > 0 and net[0] > 0:
        return "more"
    if max(map(abs, (*own, *net))) <= margin:
        return "same"
    return "unclear"


class FilterProof(_Strict):
    """What the Padres filter proof measured."""

    method: str
    games: int
    leadoff_side_matches: int
    ambiguous_batter_games: int
    excluded_pitch_share_pct: float
    half_innings_per_game: float
    one_at_bat_half_innings: int


class Depths(_Strict):
    """The three depths the story page stacks: verdict, gloss and proof."""

    verdict: str = Field(min_length=1)
    gloss: Gloss
    proof: Proof


class WhoBatted(_Strict):
    """The change in points, split by who batted. The three parts add up to the change."""

    same: float
    sameLo: float  # noqa: N815
    sameHi: float  # noqa: N815
    playing: float
    turnover: float
    says: str


class ChaseStory(_Strict):
    """Superset of the site's ``Story`` schema; the extra fields feed teaching blocks."""

    kind: Literal["chase"] = "chase"
    sample: Literal[False] = False
    season: int
    titles: Titles
    startDate: date  # noqa: N815
    through: date
    totals: Totals
    note: str
    title: str
    metric: str
    unit: str
    headline: Headline
    annotations: Annotations
    card: Card | None = None
    window: Window
    weekly: Weekly
    regions: list[Region]
    splitReason: str  # noqa: N815
    gloss: str
    league: Totals
    noise: Noise
    whoBatted: WhoBatted  # noqa: N815
    filter: FilterProof
    depths: Depths

    @field_validator("weekly")
    @classmethod
    def _thirteen(cls, w: Weekly) -> Weekly:
        for name in ("firstHalf", "secondHalf", "firstHalfPitches", "secondHalfPitches"):
            if len(getattr(w, name)) != _HALF_WEEKS:
                raise ValueError(f"weekly.{name} must have {_HALF_WEEKS} weeks")
        return w

    @model_validator(mode="after")
    def _sums(self) -> ChaseStory:
        for k in ("before", "after"):
            for f in ("outside", "swings"):
                if sum(getattr(getattr(r, k), f) for r in self.regions) != getattr(
                    getattr(self.totals, k), f
                ):
                    raise ValueError(f"regions must sum to the {k} totals")
        if (self.totals.before.rate, self.totals.after.rate) != (
            self.headline.splitStart,
            self.headline.final,
        ):
            raise ValueError("totals must match the headline rates")
        return self


def _build_labels(conn: duckdb.DuckDBPyConnection, season: int) -> None:
    conn.execute(f"DROP TABLE IF EXISTS {_LAB}")
    conn.execute(
        f"""CREATE TEMP TABLE {_LAB} AS
        WITH pg AS (
          SELECT game_pk, (away_team_id = ?) AS pad_away,
                 CASE WHEN home_team_id = ? THEN away_team_id ELSE home_team_id END AS opp
          FROM game_schedule
          WHERE season = ? AND game_type = 'R' AND ? IN (home_team_id, away_team_id))
        SELECT b.game_pk, b.batter_id, any_value(pg.pad_away) AS pad_away,
          CASE WHEN COALESCE(bool_or(p.team_id = ?), false)
                    AND NOT COALESCE(bool_or(p.team_id = pg.opp), false) THEN 'P'
               WHEN COALESCE(bool_or(p.team_id = pg.opp), false)
                    AND NOT COALESCE(bool_or(p.team_id = ?), false) THEN 'O'
               ELSE 'X' END AS side
        FROM (SELECT DISTINCT game_pk, batter_id FROM statcast_batter_pitches
              WHERE season = ? AND game_type = 'R') b
        JOIN pg USING (game_pk)
        LEFT JOIN player_season_batting p ON p.player_id = b.batter_id
             AND p.season = ? AND p.team_id IN (?, pg.opp)
        GROUP BY 1, 2""",
        [PADRES_TEAM_ID] * 2
        + [season, PADRES_TEAM_ID, PADRES_TEAM_ID, PADRES_TEAM_ID]
        + [season, season, PADRES_TEAM_ID],
    )


def prove_padres_filter(conn: duckdb.DuckDBPyConnection, season: int) -> FilterProof:
    """Prove the Padres batter filter from structure, or refuse.

    Raises:
        ExportError: Naming the first failed check.
    """
    _build_labels(conn, season)
    games = conn.execute(
        "SELECT count(*) FROM game_schedule WHERE season = ? AND game_type = 'R' AND ? IN"
        " (home_team_id, away_team_id)",
        [season, PADRES_TEAM_ID],
    ).fetchone()
    with_pitches = conn.execute(f"SELECT count(DISTINCT game_pk) FROM {_LAB}").fetchone()
    assert games and with_pitches
    if games[0] == 0 or games[0] != with_pitches[0]:
        raise ExportError(
            f"cannot prove the Padres filter: {games[0]} scheduled Padres games but pitches "
            f"for {with_pitches[0]}"
        )
    ab = (
        "SELECT b.game_pk, b.at_bat_number, any_value(b.batter_id) AS batter_id"
        " FROM statcast_batter_pitches b"
        f" WHERE b.season = {season} AND b.game_type = 'R'"
        f" AND b.game_pk IN (SELECT game_pk FROM {_LAB}) GROUP BY 1, 2"
    )
    lead = conn.execute(
        f"""WITH a AS ({ab}), f AS (SELECT game_pk, min_by(batter_id, at_bat_number) AS b
                                    FROM a GROUP BY 1)
        SELECT count(*) FILTER (WHERE (l.side = 'P') = l.pad_away),
               count(*) FILTER (WHERE (l.side = 'P') <> l.pad_away AND l.side <> 'X')
        FROM f JOIN {_LAB} l ON l.game_pk = f.game_pk AND l.batter_id = f.b""",
    ).fetchone()
    assert lead
    ok, bad = lead
    if bad or ok == 0:
        raise ExportError(
            f"cannot prove the Padres filter: {bad} games open with a batter on the wrong "
            "side of the home/away order"
        )
    amb = conn.execute(f"SELECT count(*) FROM {_LAB} WHERE side = 'X'").fetchone()
    share = conn.execute(
        f"""SELECT 100.0 * count(*) FILTER (WHERE l.side = 'X') / count(*)
        FROM statcast_batter_pitches b JOIN {_LAB} l USING (game_pk, batter_id)
        WHERE b.season = ? AND b.game_type = 'R'""",
        [season],
    ).fetchone()
    runs = conn.execute(
        f"""WITH a AS ({ab}),
        t AS (SELECT a.game_pk, a.at_bat_number, l.side FROM a
              JOIN {_LAB} l USING (game_pk, batter_id) WHERE l.side <> 'X'),
        t2 AS (SELECT *, lag(side) OVER (PARTITION BY game_pk ORDER BY at_bat_number) AS prev
               FROM t),
        r AS (SELECT game_pk, sum((prev IS NULL OR prev <> side)::int)
                OVER (PARTITION BY game_pk ORDER BY at_bat_number) AS run FROM t2),
        x AS (SELECT game_pk, run, count(*) AS len FROM r GROUP BY 1, 2)
        SELECT 1.0 * count(*) / count(DISTINCT game_pk), count(*) FILTER (WHERE len = 1) FROM x""",
    ).fetchone()
    assert amb and share and runs
    per_game, singles = float(runs[0]), int(runs[1])
    if share[0] > 1.0:
        raise ExportError(f"cannot prove the Padres filter: {share[0]:.1f}% of pitches ambiguous")
    if not 16.0 <= per_game <= 19.0:
        raise ExportError(
            f"cannot prove the Padres filter: {per_game:.1f} half-innings per game, "
            "expected 17 or 18"
        )
    return FilterProof(
        method=(
            "Padres rows in the MLB season-by-team table, checked against each game's "
            "home/away order and half-inning runs"
        ),
        games=int(games[0]),
        leadoff_side_matches=int(ok),
        ambiguous_batter_games=int(amb[0]),
        excluded_pitch_share_pct=round(float(share[0]), 2),
        half_innings_per_game=round(per_game, 1),
        one_at_bat_half_innings=singles,
    )


def _counts(
    conn: duckdb.DuckDBPyConnection, season: int, opener: date, *, padres: bool, group: str
) -> list[tuple[Any, ...]]:
    join = f"JOIN {_LAB} l USING (game_pk, batter_id)" if padres else ""
    where = "AND l.side = 'P'" if padres else ""
    sql = f"""
      WITH p AS (
        SELECT b.game_date, b.game_pk, b.batter_id, {_REGION_CASE} AS region,
               ({_SWING})::int AS swung,
               LEAST({2 * _HALF_WEEKS - 1}, date_diff('day', ?::date, game_date) // 7) AS week,
               CASE WHEN game_date < ?::date + {7 * _HALF_WEEKS} THEN 'before' ELSE 'after' END
                 AS period
        FROM statcast_batter_pitches b {join}
        WHERE b.season = ? AND b.game_type = 'R' AND zone > 9 {where}
          AND plate_x IS NOT NULL AND plate_z IS NOT NULL
          AND sz_top IS NOT NULL AND sz_bot IS NOT NULL)
      SELECT {group}, count(*), sum(swung) FROM p GROUP BY {group} ORDER BY {group}"""
    return conn.execute(sql, [opener, opener, season]).fetchall()


def _who_batted(rows: list[tuple[Any, ...]], change: float) -> WhoBatted:
    """Split the chase change into same hitters, their playing time, and turnover.

    Args:
        rows: One (period, game, batter, outside, swings) row per batter-game.
        change: The published change in points, which the parts must add up to.
    """
    games = {g: i for i, g in enumerate(sorted({r[1] for r in rows}))}
    bats = {b: i for i, b in enumerate(sorted({r[2] for r in rows}))}
    cube = np.zeros((len(games), len(bats), 2))
    late = np.zeros(len(games), dtype=bool)
    for period, game, bat, outside, swings in rows:
        cube[games[game], bats[bat]] = outside, swings
        late[games[game]] = period == "after"

    def parts(weight: np.ndarray) -> tuple[float, float, float]:
        t = [np.tensordot(weight * side, cube, axes=1) for side in (~late, late)]
        n = [x[:, 0].sum() for x in t]
        total = [x[:, 1].sum() / k for x, k in zip(t, n, strict=True)]
        both = (t[0][:, 0] > 0) & (t[1][:, 0] > 0)
        share = [x[both, 0] / k for x, k in zip(t, n, strict=True)]
        rate = [x[both, 1] / x[both, 0] for x in t]
        same = float(((share[0] + share[1]) / 2 * (rate[1] - rate[0])).sum())
        level = (rate[0] + rate[1]) / 2 - sum(total) / 2
        playing = float(((share[1] - share[0]) * level).sum())
        return 100 * same, 100 * playing, 100 * float(total[1] - total[0]) - 100 * (same + playing)

    rng = np.random.default_rng(20261222)
    draws = []
    for _ in range(1000):
        weight = np.zeros(len(games))
        for side in (np.flatnonzero(~late), np.flatnonzero(late)):
            weight += np.bincount(rng.choice(side, len(side)), minlength=len(games))
        draws.append(parts(weight)[0])
    same, playing, _ = parts(np.ones(len(games)))
    same, playing = round(same, 1) + 0.0, round(playing, 1) + 0.0
    lo, hi = (round(float(x), 1) for x in np.percentile(draws, [2.5, 97.5]))
    chance = " could be chance" if lo <= 0 <= hi else " clears chance on its own"
    way = "down" if same < 0 else "up"
    says = (
        f"Hitters who batted in both stretches moved the rate {way} {abs(same)} points, which"
        f"{chance} (95% range {lo:+.1f} to {hi:+.1f}). The rest of the {change:+.1f} came from "
        "who batted and how often."
    )
    return WhoBatted(
        same=same,
        sameLo=lo,
        sameHi=hi,
        playing=playing,
        turnover=round(change - same - playing, 1) + 0.0,
        says=says,
    )


def _rate(outside: int, swings: int) -> Rate:
    return Rate(outside=outside, swings=swings, rate=round(100 * swings / outside, 1))


def _series(rows: list[tuple[Any, ...]]) -> tuple[list[float], list[int]]:
    by = {int(r[0]): (int(r[1]), int(r[2])) for r in rows}
    missing = [w for w in range(2 * _HALF_WEEKS) if w not in by]
    if missing:
        raise ExportError(f"weeks {missing} have no pitches outside the zone")
    return [round(100 * by[w][1] / by[w][0], 1) for w in by], [by[w][0] for w in by]


def _change(games: list[tuple[str, int, int]]) -> tuple[float, float]:
    """After minus before in points, and its variance with games as the unit.

    Args:
        games: One (period, outside, swings) row per game.
    """
    rate: dict[str, float] = {}
    var = 0.0
    for period in ("before", "after"):
        rows = [(o, s) for p, o, s in games if p == period]
        outside = sum(o for o, _ in rows)
        if len(rows) < _MIN_GAMES or not outside:
            raise ExportError(f"too few games {period} the split to size the noise")
        r = rate[period] = sum(s for _, s in rows) / outside
        var += sum((s - r * o) ** 2 for o, s in rows) / outside**2 * len(rows) / (len(rows) - 1)
    return 100 * (rate["after"] - rate["before"]), 100**2 * var


def _noise(padres: list[tuple[str, int, int]], league: list[tuple[str, int, int]]) -> Noise:
    own, own_var = _change(padres)
    lg, lg_var = _change(league)
    net, half = own - lg, _Z95 * math.sqrt(own_var)
    # ponytail: the Padres are one of the league's 30 clubs, so adding the variances errs wide.
    net_half = _Z95 * math.sqrt(own_var + lg_var)
    ranges = [round(v, 1) for v in (own - half, own + half, net - net_half, net + net_half)]
    return Noise(
        change=round(own, 1),
        lo=ranges[0],
        hi=ranges[1],
        netChange=round(net, 1),
        netLo=ranges[2],
        netHi=ranges[3],
        margin=_MARGIN,
        verdict=_judge((ranges[0], ranges[1]), (ranges[2], ranges[3]), _MARGIN),
    )


def _day(d: date) -> str:
    return f"{d:%B} {d.day}"


def build_story(conn: duckdb.DuckDBPyConnection, season: int) -> ChaseStory:
    """Compute the chase story for a season from SQL counts.

    Raises:
        ExportError: If the Padres filter cannot be proven or a week is empty.
    """
    try:
        proof = prove_padres_filter(conn, season)
        opener_row = conn.execute(
            "SELECT min(game_date), max(game_date) FROM statcast_batter_pitches"
            " WHERE season = ? AND game_type = 'R'",
            [season],
        ).fetchone()
        assert opener_row
        opener, last = opener_row
        sched = conn.execute(
            "SELECT min(game_date) FROM game_schedule WHERE season = ? AND game_type = 'R'",
            [season],
        ).fetchone()
        if not sched or sched[0] != opener:
            raise ExportError("pitch table and schedule disagree on opening day")
        split = opener + timedelta(days=7 * _HALF_WEEKS)
        if last < split + timedelta(days=7 * _HALF_WEEKS - 1):
            raise ExportError(f"season {season} has fewer than {2 * _HALF_WEEKS} weeks of data")

        def totals(padres: bool) -> tuple[Totals, dict[str, tuple[Rate, Rate]]]:
            rows = _counts(conn, season, opener, padres=padres, group="period, region")
            cell = {(r[0], r[1]): (int(r[2]), int(r[3])) for r in rows}
            regs = {k: (_rate(*cell[("before", k)]), _rate(*cell[("after", k)])) for k in _REGIONS}
            tot = {
                p: _rate(
                    sum(cell[(p, k)][0] for k in _REGIONS), sum(cell[(p, k)][1] for k in _REGIONS)
                )
                for p in ("before", "after")
            }
            return Totals(before=tot["before"], after=tot["after"]), regs

        pad_tot, pad_regs = totals(True)
        lg_tot, _ = totals(False)
        pad_rate, pad_n = _series(_counts(conn, season, opener, padres=True, group="week"))
        lg_rate, _n = _series(_counts(conn, season, opener, padres=False, group="week"))

        def by_game(padres: bool) -> list[tuple[str, int, int]]:
            rows = _counts(conn, season, opener, padres=padres, group="period, game_pk")
            return [(str(r[0]), int(r[2]), int(r[3])) for r in rows]

        noise = _noise(by_game(True), by_game(False))
        by_bat = _counts(conn, season, opener, padres=True, group="period, game_pk, batter_id")
        who = _who_batted(by_bat, noise.change)
    finally:
        conn.execute(f"DROP TABLE IF EXISTS {_LAB}")

    verdict = noise.verdict
    label = _day(split)
    regions = [
        Region(key=k, label=_REGIONS[k][0], before=b, after=a) for k, (b, a) in pad_regs.items()
    ]
    big = max(pad_regs, key=lambda k: abs(pad_regs[k][1].rate - pad_regs[k][0].rate))
    title, weekly_title, highlight = {
        "less": (
            f"Padres hitters chased less since {label}",
            f"Hitters swung at a smaller share of pitches outside the zone since {label}",
            "chased less",
        ),
        "more": (
            f"Padres hitters chased more since {label}",
            f"Hitters swung at a larger share of pitches outside the zone since {label}",
            "chased more",
        ),
        "same": (
            f"Padres hitters chased about as often since {label}",
            f"Hitters swung at about the same share of pitches outside the zone since {label}",
            "about as often",
        ),
        "unclear": (
            f"We can't tell if the Padres chased {'less' if noise.change < 0 else 'more'} "
            f"since {label}",
            f"Weekly swings at pitches outside the zone, before and since {label}",
            "can't tell",
        ),
    }[verdict]
    story = ChaseStory(
        season=season,
        titles=Titles(
            weekly=weekly_title,
            zone=f"The biggest gap is {_REGIONS[big][1]} the zone, and we haven't tested it",
        ),
        startDate=split,
        through=last,
        totals=pad_tot,
        note=(
            f"League-wide, the rate went from {lg_tot.before.rate} to {lg_tot.after.rate} "
            "over the same dates."
        ),
        title=title,
        metric="Chase rate",
        unit="%",
        headline=Headline(
            splitStart=pad_tot.before.rate, final=pad_tot.after.rate, startLabel=label
        ),
        annotations=Annotations(
            highlight=highlight,
            startNote=f"the rate before {label}",
            scopeStruck="ever",
            scopeNote="nothing before 2015 is claimed",
        ),
        window=Window(source="Baseball Savant (Statcast)", since=2015),
        weekly=Weekly(
            firstHalf=pad_rate[:_HALF_WEEKS],
            secondHalf=pad_rate[_HALF_WEEKS:],
            firstHalfPitches=pad_n[:_HALF_WEEKS],
            secondHalfPitches=pad_n[_HALF_WEEKS:],
            leagueFirstHalf=lg_rate[:_HALF_WEEKS],
            leagueSecondHalf=lg_rate[_HALF_WEEKS:],
            weekStarts=[str(opener + timedelta(days=7 * w)) for w in range(2 * _HALF_WEEKS)],
        ),
        regions=regions,
        splitReason=(
            f"{label} is {_HALF_WEEKS} weeks into a {2 * _HALF_WEEKS}-week schedule. "
            "We chose that rule after seeing the 2026 season."
        ),
        gloss=_CHASE_GLOSS,
        league=lg_tot,
        noise=noise,
        whoBatted=who,
        filter=proof,
        depths=Depths(
            verdict=_verdict_line(pad_tot, label, verdict, noise.netLo > 0 or noise.netHi < 0),
            gloss=Gloss(text=_CHASE_GLOSS),
            proof=Proof(
                control=(
                    f"League-wide, the rate went from {lg_tot.before.rate}% to "
                    f"{lg_tot.after.rate}% over the same dates."
                ),
                source="Baseball Savant (Statcast), 2015 onward",
                query=proof.method,
            ),
        ),
    )
    _gate(story)
    return story


_CHASE_GLOSS = (
    "Chase rate is how often a hitter swings at a pitch outside the strike zone. "
    "Lower means more discipline."
)


def _verdict_line(tot: Totals, label: str, verdict: str, net_clears: bool = False) -> str:
    """The verdict in words. ``net_clears``: the range net of the league excludes zero."""
    now, before = tot.after.rate, tot.before.rate
    if verdict == "unclear":
        return (
            f"Padres hitters swung at {now}% of pitches outside the zone since {label}, against "
            f"{before}% before. That gap could be chance, so we can't tell if they changed."
            + (
                " Measured against the league's own change, the drop just clears chance. We need"
                " both tests to agree, and we picked the date after seeing the season."
                if net_clears
                else ""
            )
        )
    tail = {
        "same": f"about as often as before ({before}%)",
        "less": f"down from {before}% before",
        "more": f"up from {before}% before",
    }[verdict]
    return f"Padres hitters swung at {now}% of pitches outside the zone since {label}, {tail}."


def _gate_alt(story: ChaseStory, alt: str) -> None:
    facts = story.model_dump(mode="json")
    if bad := digit_audit(alt, facts):
        raise ExportError(f"digit audit failed on {bad} in {alt!r}")
    if violations := check_scope_upgrade(f"this season {story.season}", alt):
        raise ExportError("; ".join(violations))


def _gate(story: ChaseStory) -> None:
    facts = story.model_dump(mode="json")
    framing = f"this season {story.season}"
    texts = [
        story.title,
        story.titles.weekly,
        story.titles.zone,
        story.note,
        story.gloss,
        story.splitReason,
        story.whoBatted.says,
        story.depths.verdict,
        story.depths.gloss.text,
        story.depths.proof.control or "",
        story.annotations.highlight,
        story.annotations.startNote,
        story.annotations.scopeNote,
    ]
    for text in texts:
        if bad := digit_audit(text, facts):
            raise ExportError(f"digit audit failed on {bad} in {text!r}")
        if violations := check_scope_upgrade(framing, text):
            raise ExportError("; ".join(violations))


def export_chase(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    out_dir: Path,
    *,
    render_fn: Callable[[ChaseStory, Path], Path] | None = None,
) -> Path:
    """Write ``chase-<season>.json`` and its share card ``og/chase-<season>.png``.

    The card alt text passes the digit audit and scope guard first, and the render
    audits its numbers and layout before it writes a PNG. Only then does the record
    carry ``card.file`` and ``card.alt``.

    Raises:
        ExportError: The filter proof or any gate failed, or the card did not render.
    """
    from padres_analytics.render.chase_card import alt_text, render_chase_card

    story = build_story(conn, season)
    alt = alt_text(story)
    _gate_alt(story, alt)
    rel = f"og/chase-{season}.png"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        (render_fn or render_chase_card)(story, out_dir / rel)
    except (ValueError, RuntimeError) as exc:
        raise ExportError(f"chase card refused: {exc}") from exc
    story = story.model_copy(update={"card": Card(file=rel, alt=alt)})
    path = out_dir / f"chase-{season}.json"
    path.write_text(story.model_dump_json(indent=1, exclude_none=True), encoding="utf-8")
    return path
