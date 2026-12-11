"""Travel: straight-line miles between the ballparks of each team's back-to-back games.

A leg is the move from one game's park to the next game's park, so it counts trips between
regular-season games only: not the flight into the first game of a season, and not routing
home on off days. The fatigue test asks whether a road team's first game at a new park goes
worse after a long hop, comparing it only with other road teams' first games in that park
and season, so park and era cannot fake an effect.

Data: MLB Stats API schedule for every team (2010+), one cached file per season.
"""

from __future__ import annotations

import functools
import logging
import math
import random
import statistics as st
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise

from padres_analytics.study.oddities import CACHE, VENUE_FALLBACK, fetch_json

logger = logging.getLogger(__name__)

LEAGUE_URL = (
    "https://statsapi.mlb.com/api/v1/schedule?sportId=1&season={season}"
    "&gameType=R&hydrate=venue(location)"
)
HOME_COUNTRIES = {"USA", "Canada"}
# Fallback venues the feed leaves without a country: Monterrey, Mexico City, Sydney.
ABROAD_FALLBACK = {2701, 5340, 4589}
EARTH_MILES = 3958.8


@dataclass(frozen=True)
class Appearance:
    """One team's side of one completed game."""

    team: int
    name: str
    start: datetime
    lat: float
    lon: float
    venue: str
    abroad: bool
    home: bool
    win: float | None  # None for a tie


@dataclass(frozen=True)
class Leg:
    """The move between a team's consecutive games."""

    team: int
    season: int
    miles: float
    hours: float
    abroad: bool
    arrive: Appearance


def miles_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return EARTH_MILES * 2 * math.asin(math.sqrt(h))


@functools.cache
def appearances(season: int) -> tuple[Appearance, ...]:
    """Every team's completed games in a season, each gamePk once (resumed games repeat)."""
    data = fetch_json(LEAGUE_URL.format(season=season), CACHE / f"league_{season}.json")
    seen: set[int] = set()
    out: list[Appearance] = []
    for block in data.get("dates", []):
        for g in block["games"]:
            if g.get("status", {}).get("codedGameState") != "F" or g["gamePk"] in seen:
                continue
            seen.add(g["gamePk"])
            venue = g["venue"]
            loc = venue.get("location", {})
            if "defaultCoordinates" in loc:
                lat = loc["defaultCoordinates"]["latitude"]
                lon = loc["defaultCoordinates"]["longitude"]
                abroad = loc.get("country") not in HOME_COUNTRIES
            else:
                lat, lon, _ = VENUE_FALLBACK[venue["id"]]
                abroad = venue["id"] in ABROAD_FALLBACK
            start = datetime.fromisoformat(g["gameDate"].replace("Z", "+00:00"))
            home, away = g["teams"]["home"], g["teams"]["away"]
            tie = "isWinner" not in home
            for side in (home, away):
                out.append(
                    Appearance(
                        team=side["team"]["id"],
                        name=side["team"]["name"],
                        start=start,
                        lat=lat,
                        lon=lon,
                        venue=venue["name"],
                        abroad=abroad,
                        home=side is home,
                        win=None if tie else float(side["isWinner"]),
                    )
                )
    return tuple(out)


@functools.cache
def legs(season: int) -> tuple[Leg, ...]:
    """Every team's moves between consecutive games, same-park moves included at zero miles."""
    by_team: dict[int, list[Appearance]] = defaultdict(list)
    for a in appearances(season):
        by_team[a.team].append(a)
    out: list[Leg] = []
    for team, apps in by_team.items():
        apps.sort(key=lambda a: a.start)
        for prev, cur in pairwise(apps):
            out.append(
                Leg(
                    team=team,
                    season=season,
                    miles=miles_between(prev.lat, prev.lon, cur.lat, cur.lon),
                    hours=(cur.start - prev.start).total_seconds() / 3600,
                    abroad=prev.abroad or cur.abroad,
                    arrive=cur,
                )
            )
    return tuple(out)


@dataclass(frozen=True)
class TeamSeason:
    """One team's season of travel and results."""

    team: int
    name: str
    season: int
    miles: float
    abroad_miles: float
    wins: int
    losses: int


def team_seasons(season: int) -> list[TeamSeason]:
    """Miles, miles on legs touching a park outside the US and Canada, and record, per team."""
    apps = appearances(season)
    miles: dict[int, float] = defaultdict(float)
    abroad: dict[int, float] = defaultdict(float)
    for leg in legs(season):
        miles[leg.team] += leg.miles
        if leg.abroad:
            abroad[leg.team] += leg.miles
    names = {a.team: a.name for a in apps}
    return [
        TeamSeason(
            team=t,
            name=names[t],
            season=season,
            miles=miles[t],
            abroad_miles=abroad[t],
            wins=sum(1 for a in apps if a.team == t and a.win == 1.0),
            losses=sum(1 for a in apps if a.team == t and a.win == 0.0),
        )
        for t in names
    ]


@dataclass(frozen=True)
class HopTest:
    """Road teams' first game at a new park after a long hop, vs the rest of that park-season."""

    min_miles: int
    max_hours: int
    games: int
    win_rate: float
    gap: float
    ci_low: float
    ci_high: float
    p: float


def hop_test(
    seasons: list[int], min_miles: int, max_hours: int, n_perm: int = 2000, seed: int = 9
) -> HopTest:
    """Win-rate gap after a hop, with a same-park-season permutation p and an approximate 95% range.

    Raises:
        ValueError: When fewer than 20 games qualify.
    """
    recs = [
        leg
        for s in seasons
        for leg in legs(s)
        if leg.miles >= 1 and not leg.arrive.home and leg.arrive.win is not None
    ]
    labels = [r.miles >= min_miles and r.hours <= max_hours for r in recs]
    wins = [r.arrive.win or 0.0 for r in recs]
    n = sum(labels)
    if n < 20:
        raise ValueError(f"only {n} games at {min_miles} mi within {max_hours} h")

    def gap(lab: list[bool]) -> float:
        a = [w for w, x in zip(wins, lab, strict=True) if x]
        b = [w for w, x in zip(wins, lab, strict=True) if not x]
        return st.mean(a) - st.mean(b)

    strata: dict[tuple[int, str], list[int]] = defaultdict(list)
    for i, r in enumerate(recs):
        strata[(r.season, r.arrive.venue)].append(i)
    observed = gap(labels)
    rng = random.Random(seed)
    shuffled = list(labels)
    hits = 0
    for _ in range(n_perm):
        for idx in strata.values():
            vals = [labels[i] for i in idx]
            rng.shuffle(vals)
            for i, v in zip(idx, vals, strict=True):
                shuffled[i] = v
        hits += abs(gap(shuffled)) >= abs(observed) - 1e-12
    hop_rate = st.mean(w for w, x in zip(wins, labels, strict=True) if x)
    rest_rate = st.mean(w for w, x in zip(wins, labels, strict=True) if not x)
    se = math.sqrt(hop_rate * (1 - hop_rate) / n + rest_rate * (1 - rest_rate) / (len(recs) - n))
    return HopTest(
        min_miles=min_miles,
        max_hours=max_hours,
        games=n,
        win_rate=hop_rate,
        gap=observed,
        ci_low=observed - 1.96 * se,
        ci_high=observed + 1.96 * se,
        p=(hits + 1) / (n_perm + 1),
    )


def season_correlation(
    seasons: list[int], n_perm: int = 5000, seed: int = 9
) -> tuple[int, float, float]:
    """Team-seasons, season-centered correlation of miles and win rate, and a permutation p."""
    xs: list[float] = []
    ys: list[float] = []
    for s in seasons:
        rows = team_seasons(s)
        mm = st.mean(r.miles for r in rows)
        mw = st.mean(r.wins / (r.wins + r.losses) for r in rows)
        xs += [r.miles - mm for r in rows]
        ys += [r.wins / (r.wins + r.losses) - mw for r in rows]
    r0 = st.correlation(xs, ys)
    rng = random.Random(seed)
    hits = sum(abs(st.correlation(rng.sample(xs, len(xs)), ys)) >= abs(r0) for _ in range(n_perm))
    return len(xs), r0, (hits + 1) / (n_perm + 1)
