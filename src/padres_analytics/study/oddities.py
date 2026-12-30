"""Oddity scan: Padres results split by what surrounds a game, with an honest noise test.

The question is the Harden-and-the-strip-clubs kind: does anything outside the
box score (the moon, the flight in, the heat, the clock back home) line up with
how the Padres play? Most such splits are noise, so every one goes through three
gates before it is a lead:

1. A permutation test that shuffles the condition within each season, so the
   gap is compared with what random game sets of the same size produce.
2. Benjamini-Hochberg across every condition and outcome tested in the run, since
   testing many splits makes some look strong by luck.
3. A replication check on seasons the discovery run never saw.

A split that fails is still useful: "no, it is noise" is a story when fans
believe it.

Data: MLB Stats API schedule (2010+), one call per season, cached under
``data/context/``. Run with ``uv run python -m padres_analytics.study.oddities``.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import random
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

SD_TEAM_ID = 135
NL_WEST = {109, 115, 119, 137}
DODGERS = 119
CACHE = Path("data/context")
URL = (
    "https://statsapi.mlb.com/api/v1/schedule?sportId=1&teamId={team}&season={season}"
    "&gameType=R&hydrate=weather,venue(location,timezone)"
)
DISCOVERY = range(2010, 2020)
HOLDOUT = range(2021, 2027)
SYNODIC_DAYS = 29.530588853
NEW_MOON_REF = datetime(2000, 1, 6, 18, 14, tzinfo=UTC)
SD_TZ = ZoneInfo("America/Los_Angeles")

# Venues the MLB feed ships without coordinates: venue id -> (lat, lon, elevation in feet).
# Without these 45 games were dropped, every Padres game in Mexico among them.
VENUE_FALLBACK: dict[int, tuple[float, float, int]] = {
    16: (33.7348, -84.3898, 1086),  # Turner Field, Atlanta, 2010 to 2016
    20: (25.9580, -80.2389, 7),  # Sun Life Stadium, Miami Gardens, 2010 and 2011
    4589: (-33.8917, 151.2247, 40),  # Sydney Cricket Ground, 2014 (not a Padres game)
    5010: (35.1390, -79.0060, 250),  # Fort Bragg Field, 2016 (not a Padres game)
    2701: (25.7185, -100.3158, 1770),  # Estadio de Beisbol Monterrey; elevation is the city's
    5340: (19.4039, -99.0855, 7350),  # Estadio Alfredo Harp Helu, Mexico City
}


@dataclass
class Game:
    """One completed Padres regular-season game with its surroundings."""

    pk: int
    season: int
    start: datetime
    home: bool
    opponent: int
    day: bool
    temp: int | None
    wind: str
    condition: str
    lat: float
    lon: float
    tz: str
    elevation: int
    runs_for: int
    runs_against: int
    series_game: int
    games_in_series: int
    doubleheader: bool
    rest_days: int | None = None
    miles: float | None = None
    tz_shift: int | None = None
    prev_night: bool | None = None
    next_venue_differs: bool | None = None

    @property
    def win(self) -> float:
        """1.0 for a win, 0.0 for a loss."""
        return 1.0 if self.runs_for > self.runs_against else 0.0


def fetch_json(url: str, path: Path) -> dict:
    """Return JSON from ``path``, fetching ``url`` into it first when absent.

    Raises:
        RuntimeError: When four reads in a row come back truncated.
    """
    if path.exists():
        return json.loads(path.read_text())
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                data = json.loads(r.read())
            break
        except (http.client.IncompleteRead, json.JSONDecodeError) as exc:
            logger.warning("%s: truncated response (attempt %d): %s", path.name, attempt + 1, exc)
    else:
        raise RuntimeError(f"could not read {url} after 4 tries")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data


def fetch_season(season: int) -> dict:
    """Return the Padres season schedule JSON, from the cache when present."""
    return fetch_json(
        URL.format(team=SD_TEAM_ID, season=season), CACHE / f"schedule_{SD_TEAM_ID}_{season}.json"
    )


def parse_games(data: dict, season: int) -> list[Game]:
    """Turn one season's schedule into completed Padres games, skipping any it cannot read."""
    games: list[Game] = []
    skipped = 0
    for date_block in data.get("dates", []):
        for g in date_block["games"]:
            if g.get("status", {}).get("codedGameState") != "F":
                continue
            if g.get("resumedFrom"):  # the same game again, on the day it was finished
                continue
            try:
                home = g["teams"]["home"]["team"]["id"] == SD_TEAM_ID
                us, them = ("home", "away") if home else ("away", "home")
                loc = g["venue"].get("location", {})
                if "defaultCoordinates" in loc:
                    c = loc["defaultCoordinates"]
                    lat, lon = c["latitude"], c["longitude"]
                    elevation = int(loc.get("elevation", 0))
                else:
                    lat, lon, elevation = VENUE_FALLBACK[g["venue"]["id"]]
                weather = g.get("weather", {})
                temp = weather.get("temp")
                games.append(
                    Game(
                        pk=g["gamePk"],
                        season=season,
                        start=datetime.fromisoformat(g["gameDate"].replace("Z", "+00:00")),
                        home=home,
                        opponent=g["teams"][them]["team"]["id"],
                        day=g.get("dayNight") == "day",
                        temp=int(temp) if temp and str(temp).isdigit() else None,
                        wind=weather.get("wind", ""),
                        condition=weather.get("condition", ""),
                        lat=lat,
                        lon=lon,
                        tz=g["venue"]["timeZone"]["id"],
                        elevation=elevation,
                        runs_for=g["teams"][us]["score"],
                        runs_against=g["teams"][them]["score"],
                        series_game=g.get("seriesGameNumber", 0),
                        games_in_series=g.get("gamesInSeries", 0),
                        doubleheader=g.get("doubleHeader", "N") != "N",
                    )
                )
            except (KeyError, TypeError, ValueError):
                skipped += 1
    if skipped:
        logger.warning("%d: skipped %d completed games with missing fields", season, skipped)
    return games


def miles_between(a: Game, b: Game) -> float:
    """Great-circle miles between two venues."""
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def local_day(game: Game) -> date:
    """The calendar day at the ballpark. A night game out west starts on the next UTC day."""
    return game.start.astimezone(ZoneInfo(game.tz)).date()


def utc_offset_hours(game: Game) -> int:
    """Venue UTC offset at first pitch, in whole hours."""
    off = game.start.astimezone(ZoneInfo(game.tz)).utcoffset() or timedelta()
    return int(off.total_seconds() // 3600)


def link_games(games: list[Game]) -> list[Game]:
    """Fill in what depends on the game before and after (rest, travel, clocks)."""
    games.sort(key=lambda g: g.start)
    for prev, cur in pairwise(games):
        if prev.season != cur.season:
            continue
        cur.rest_days = (local_day(cur) - local_day(prev)).days - 1
        cur.miles = miles_between(prev, cur)
        cur.tz_shift = utc_offset_hours(cur) - utc_offset_hours(prev)
        cur.prev_night = not prev.day
        prev.next_venue_differs = cur.miles > 1
    return games


def moon_age(when: datetime) -> float:
    """Days since the last new moon (0 to 29.5), from a fixed reference new moon."""
    return ((when - NEW_MOON_REF).total_seconds() / 86400) % SYNODIC_DAYS


def sd_hour(game: Game) -> int:
    """First pitch on a San Diego clock."""
    return game.start.astimezone(SD_TZ).hour


def wind_dir(game: Game) -> str:
    """'out', 'in' or '' from the wind string ('12 mph, Out To CF')."""
    w = game.wind.lower()
    return "out" if " out " in f" {w} " else "in" if " in " in f" {w} " else ""


Condition = tuple[str, Callable[[Game], bool | None]]

# Each returns True, False, or None when the game cannot be classed (left out of that test).
CONDITIONS: list[Condition] = [
    ("Full moon (within 2 days)", lambda g: abs(moon_age(g.start) - SYNODIC_DAYS / 2) <= 2),
    (
        "New moon (within 2 days)",
        lambda g: min(moon_age(g.start), SYNODIC_DAYS - moon_age(g.start)) <= 2,
    ),
    (
        "Day game after a night game",
        lambda g: None if g.prev_night is None or g.rest_days != 0 else g.day and g.prev_night,
    ),
    (
        "First game after flying 1,500+ miles",
        lambda g: None if g.miles is None else g.miles >= 1500,
    ),
    ("Body clock moved 2+ hours east", lambda g: None if g.tz_shift is None else g.tz_shift >= 2),
    ("Road game before 11 a.m. San Diego time", lambda g: None if g.home else sd_hour(g) < 11),
    (
        "Getaway game (last of series, then travel)",
        lambda g: (
            None
            if g.next_venue_differs is None
            else g.series_game == g.games_in_series and g.next_venue_differs
        ),
    ),
    ("Game 1 of a series", lambda g: g.series_game == 1),
    ("After 2+ days off", lambda g: None if g.rest_days is None else g.rest_days >= 2),
    ("90 degrees or hotter", lambda g: None if g.temp is None else g.temp >= 90),
    ("60 degrees or colder", lambda g: None if g.temp is None else g.temp <= 60),
    ("Wind blowing out", lambda g: None if not wind_dir(g) else wind_dir(g) == "out"),
    ("Under a roof or dome", lambda g: g.condition in {"Roof Closed", "Dome"}),
    ("Mile-high (Coors Field, Mexico City)", lambda g: g.elevation >= 5000),
    ("Doubleheader", lambda g: g.doubleheader),
    ("Sunday", lambda g: g.start.astimezone(ZoneInfo(g.tz)).weekday() == 6),
    (
        "Friday night at Petco",
        lambda g: None if not g.home else (not g.day) and g.start.astimezone(SD_TZ).weekday() == 4,
    ),
    (
        "May and June night games at Petco (marine layer)",
        lambda g: None if not (g.home and not g.day) else g.start.month in (5, 6),
    ),
    ("Against the Dodgers", lambda g: g.opponent == DODGERS),
    ("Against the NL West", lambda g: g.opponent in NL_WEST),
]

OUTCOMES: dict[str, Callable[[Game], float]] = {
    "win rate": lambda g: g.win,
    "runs scored": lambda g: float(g.runs_for),
    "runs allowed": lambda g: float(g.runs_against),
    "runs by both teams": lambda g: float(g.runs_for + g.runs_against),
}


def by_season(g: Game) -> tuple[object, ...]:
    """Stratum for the main test: shuffle only within a season."""
    return (g.season,)


def by_season_and_park(g: Game) -> tuple[object, ...]:
    """Stratum for the park check: shuffle only among games in the same park and season."""
    return (g.season, round(g.lat, 2), round(g.lon, 2))


@dataclass
class Result:
    """One condition-by-outcome test."""

    condition: str
    outcome: str
    n_in: int
    n_out: int
    mean_in: float
    mean_out: float
    p: float
    q: float = 1.0
    holdout_n: int = 0
    holdout_gap: float | None = None
    holdout_p: float | None = None
    park_p: float | None = None

    @property
    def gap(self) -> float:
        """Mean with the condition minus mean without."""
        return self.mean_in - self.mean_out


def permutation_p(
    labels: list[bool],
    values: list[float],
    strata: list[tuple[object, ...]],
    rng: random.Random,
    n_perm: int,
) -> float:
    """Two-sided p for the in-minus-out gap, shuffling labels within each stratum."""

    def gap(lab: list[bool]) -> float:
        a = [v for v, x in zip(values, lab, strict=True) if x]
        b = [v for v, x in zip(values, lab, strict=True) if not x]
        return sum(a) / len(a) - sum(b) / len(b)

    observed = abs(gap(labels))
    groups: dict[tuple[object, ...], list[int]] = {}
    for i, s in enumerate(strata):
        groups.setdefault(s, []).append(i)
    hits = 0
    shuffled = list(labels)
    for _ in range(n_perm):
        for idx in groups.values():
            vals = [labels[i] for i in idx]
            rng.shuffle(vals)
            for i, v in zip(idx, vals, strict=True):
                shuffled[i] = v
        if abs(gap(shuffled)) >= observed - 1e-12:
            hits += 1
    return (hits + 1) / (n_perm + 1)


def bh(ps: list[float]) -> list[float]:
    """Benjamini-Hochberg q-values, in input order."""
    m = len(ps)
    order = sorted(range(m), key=lambda i: ps[i])
    q = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, ps[i] * m / rank)
        q[i] = running
    return q


def split_test(
    games: list[Game],
    name: str,
    pred: Callable[[Game], bool | None],
    outcome: str,
    rng: random.Random,
    n_perm: int,
    min_n: int = 25,
    stratum: Callable[[Game], tuple[object, ...]] = by_season,
) -> tuple[int, int, float, float, float] | None:
    """Gap and permutation p for one condition and outcome, or None when too few games."""
    rows = [(r, g) for g in games if (r := pred(g)) is not None]
    labels = [bool(r) for r, _ in rows]
    n_in = sum(labels)
    if n_in < min_n or len(labels) - n_in < min_n:
        return None
    vals = [OUTCOMES[outcome](g) for _, g in rows]
    strata = [stratum(g) for _, g in rows]
    mean_in = sum(v for v, x in zip(vals, labels, strict=True) if x) / n_in
    mean_out = sum(v for v, x in zip(vals, labels, strict=True) if not x) / (len(labels) - n_in)
    p = permutation_p(labels, vals, strata, rng, n_perm)
    return n_in, len(labels) - n_in, mean_in, mean_out, p


def scan(games: list[Game], n_perm: int = 2000, seed: int = 7) -> list[Result]:
    """Run every condition against every outcome; BH across all of them; check the holdout."""
    rng = random.Random(seed)
    first_day = {s: min(g.start for g in games if g.season == s) for s in {g.season for g in games}}
    conds: list[Condition] = [
        *CONDITIONS,
        ("Opening week (first 7 days)", lambda g: (g.start - first_day[g.season]).days < 7),
    ]
    disc = [g for g in games if g.season in DISCOVERY]
    hold = [g for g in games if g.season in HOLDOUT]
    results: list[Result] = []
    for outcome in OUTCOMES:
        for name, pred in conds:
            t = split_test(disc, name, pred, outcome, rng, n_perm)
            if t is None:
                logger.info("too few games: %s", name)
                continue
            results.append(Result(name, outcome, *t))
    for r, q in zip(results, bh([r.p for r in results]), strict=True):
        r.q = q
        pred = dict(conds)[r.condition]
        h = split_test(hold, r.condition, pred, r.outcome, rng, n_perm, min_n=10)
        if h:
            r.holdout_n, r.holdout_gap, r.holdout_p = h[0], h[2] - h[3], h[4]
        if r.q <= 0.2:
            pk = split_test(
                [*disc, *hold],
                r.condition,
                pred,
                r.outcome,
                rng,
                n_perm,
                stratum=by_season_and_park,
            )
            r.park_p = pk[4] if pk else None
    return results


def verdict(r: Result) -> str:
    """Plain-words call on one result."""
    if r.q > 0.2:
        return "noise"
    if r.holdout_gap is None:
        return "no holdout"
    same_sign = (r.holdout_gap > 0) == (r.gap > 0)
    if same_sign and (r.holdout_p or 1) < 0.1:
        return "held up" if (r.park_p or 1) < 0.1 else "held up, but it is the parks"
    return "faded" if same_sign else "flipped"


def report(results: list[Result]) -> str:
    """Markdown table, strongest discovery evidence first."""
    lines = [
        "| Condition | Outcome | Games with | Gap (2010-19) | p | q "
        "| Holdout gap (2021-26) | Holdout p | Same-park p | Call |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in sorted(results, key=lambda r: r.p):
        fmt = ".3f" if r.outcome == "win rate" else ".2f"
        hg = "" if r.holdout_gap is None else f"{r.holdout_gap:+{fmt}} ({r.holdout_n})"
        hp = "" if r.holdout_p is None else f"{r.holdout_p:.3f}"
        pp = "" if r.park_p is None else f"{r.park_p:.3f}"
        lines.append(
            f"| {r.condition} | {r.outcome} | {r.n_in} | {r.gap:+{fmt}} | {r.p:.3f} | {r.q:.2f} "
            f"| {hg} | {hp} | {pp} | {verdict(r)} |"
        )
    return "\n".join(lines)


def main() -> None:
    """Fetch, link, scan and print the report."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    games: list[Game] = []
    for season in [*DISCOVERY, *HOLDOUT]:
        games.extend(parse_games(fetch_season(season), season))
    link_games(games)
    logger.info("%d completed Padres games, %d seasons", len(games), len({g.season for g in games}))
    print(report(scan(games)))


if __name__ == "__main__":
    main()
