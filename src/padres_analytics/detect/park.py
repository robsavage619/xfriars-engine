"""Park factors — neutralising the ballpark before comparing across teams.

A league percentile ranks a Padre against hitters who bat in other parks. Petco
is not a neutral one, so an unadjusted percentile is tilted in a *known
direction*: it makes Padres hitters look worse and Padres pitchers look better
than they are. No digit audit can catch that, because every number involved is
individually correct — the comparison is what's biased.

The factor is the classic run-environment ratio: runs per game scored *and*
allowed in a team's home park, divided by the same for that team's road games.
Coors sits near 1.37 and Marlins Park near 0.83, which is the same offensive
line being worth roughly 64% more runs at one extreme than the other
(``park-factor-adjustment``, ``winston-2022-ch10-park-factors``).

Two disciplines the naive version gets wrong:

* **Shrinkage.** A half-season of home games is ~40 games, and run scoring is
  noisy enough that an unshrunk factor is mostly sampling error. Factors are
  pulled toward 1.0 by their own reliability, the same empirical-Bayes move the
  scan engine already applies to rates.
* **Halving.** A player bats roughly half his games at home, so a full park
  factor over-corrects by about double. The applied factor is
  ``1 + (pf - 1) / 2`` — the same construction OPS+ uses.

Read-only: nothing here mutates the database.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

# Home games behind a factor at which the observation carries as much weight as
# the "park is neutral" prior. A full season is 81; at 40 games a factor is
# shrunk halfway to 1.0. Chosen to match the engine's existing reliability(n, k)
# form rather than invented separately.
PARK_RELIABILITY_GAMES = 40

# Below this many home games a park has no usable factor at all. Reporting 1.000
# would be indistinguishable from a measured-neutral park, which is the sort of
# silent equivalence this module exists to avoid.
MIN_HOME_GAMES = 20

# Shown on the card face by any path that publishes a league-comparative rate
# *without* neutralising it. Deliberately not keyed on whether park data exists:
# ingesting game_schedule makes adjustment possible, not actual, and a caveat
# that disappeared the moment the data landed would understate the claim exactly
# when it looked most trustworthy.
PARK_CAVEAT = "not park-adjusted"

# Prefix for a detector's own quantified park disclosure. Distinct from
# PARK_CAVEAT ("not park-adjusted") by construction — a caller checking "does
# this angle already carry its own park story" can test
# ``caveat.startswith(PARK_SHARE_PREFIX)`` without a false match against the
# generic negative caveat.
#
# Deliberately a disclosure, not a silent correction: a "luck" verdict like
# team_luck/pitcher_luck prints its raw gap in the SAME sentence as the raw
# component numbers it was computed from ("X ERA hides a Y FIP - Z runs of
# luck"). Quietly recomputing Z from a park-adjusted X while still printing raw
# X and Y would make the sentence's own arithmetic not add up to a reader doing
# the subtraction by hand — worse for trust than the number it fixes. Stating
# "of these Z runs, ~W is park" alongside the unchanged verdict is honest,
# additive, and never contradicts what's already on the card.
PARK_SHARE_PREFIX = "of that,"


# Below this fraction of the raw claim, the park's share isn't worth a sentence.
# A *fraction* of the claim, not an absolute cutoff, because "points of wOBA"
# and "runs of ERA" sit on unrelated scales: a realistic Petco effect on a
# season ERA is on the order of 0.15-0.2 runs, which would never clear a fixed
# 0.5-run bar, while 0.5 points of wOBA is a large share of a team_luck story
# that only needs 8 to fire at all. A share of the claim itself is the number
# that means the same thing in both units.
_MIN_PARK_SHARE_FRACTION = 0.08


def park_share_caveat(raw_pts: float, park_pts: float, unit: str, factor: ParkFactor) -> str | None:
    """Disclose how much of a raw luck gap is actually just the home park.

    Args:
        raw_pts: The gap as displayed on the card (points of wOBA, or runs).
        park_pts: The portion of that gap attributable to the park, same units.
        unit: Unit label for the numbers (e.g. "pts", "runs").
        factor: The park factor the share was computed from.

    Returns:
        The caveat, or None when the park's share is too small a fraction of
        the claim to be worth a sentence — a caveat that fires on rounding
        noise teaches the reader to ignore every caveat.
    """
    if raw_pts == 0 or abs(park_pts / raw_pts) < _MIN_PARK_SHARE_FRACTION:
        return None
    return (
        f"{PARK_SHARE_PREFIX} ~{abs(park_pts):.2g} of {abs(raw_pts):.2g} {unit} is "
        f"{factor.venue_name or 'the home park'} ({factor.applied:.3f}x), not luck"
    )


@dataclass(frozen=True)
class ParkFactor:
    """One team's home run-environment, with the evidence kept attached."""

    team_id: int
    venue_name: str
    home_games: int
    road_games: int
    home_rpg: float
    road_rpg: float
    raw: float
    """Unshrunk home/road ratio — sampling error and all."""
    factor: float
    """The shrunk factor. This is the one to report."""

    @property
    def reliability(self) -> float:
        """Weight the observation earned against the neutral prior."""
        return self.home_games / (self.home_games + PARK_RELIABILITY_GAMES)

    @property
    def applied(self) -> float:
        """The factor as it should divide a full-season rate.

        Halved, because a player bats about half his games at home. Dividing a
        season line by the full factor would correct for a park he only saw
        half the time.
        """
        return 1.0 + (self.factor - 1.0) / 2.0


def compute_park_factors(conn: duckdb.DuckDBPyConnection, season: int) -> dict[int, ParkFactor]:
    """Measure each team's home run environment against its own road games.

    Using the team's *own* road games as the denominator is what makes this a
    park measurement rather than a team-quality one: a good offence inflates
    both halves of the ratio and cancels out.

    Args:
        conn: Open DuckDB connection.
        season: Season to measure.

    Returns:
        ``team_id -> ParkFactor`` for every park with enough home games. Empty
        when ``game_schedule`` holds no scored games for the season — the caller
        must treat that as "cannot adjust", never as "no adjustment needed".
    """
    try:
        rows = conn.execute(
            """
            WITH played AS (
                SELECT home_team_id, away_team_id, venue_name,
                       home_score + away_score AS runs
                FROM game_schedule
                WHERE season = ? AND home_score IS NOT NULL AND away_score IS NOT NULL
            ),
            home AS (
                SELECT home_team_id AS team_id,
                       ANY_VALUE(venue_name) AS venue_name,
                       COUNT(*) AS games, AVG(runs) AS rpg
                FROM played GROUP BY home_team_id
            ),
            road AS (
                SELECT away_team_id AS team_id, COUNT(*) AS games, AVG(runs) AS rpg
                FROM played GROUP BY away_team_id
            )
            SELECT h.team_id, h.venue_name, h.games, r.games, h.rpg, r.rpg
            FROM home h JOIN road r USING (team_id)
            """,
            [season],
        ).fetchall()
    except Exception as exc:
        logger.warning("park: cannot compute factors: %s", exc)
        return {}

    factors: dict[int, ParkFactor] = {}
    for team_id, venue, home_games, road_games, home_rpg, road_rpg in rows:
        if home_games < MIN_HOME_GAMES or not road_rpg:
            continue
        raw = float(home_rpg) / float(road_rpg)
        # Shrink toward a neutral park by how much evidence there is.
        weight = home_games / (home_games + PARK_RELIABILITY_GAMES)
        factor = 1.0 + (raw - 1.0) * weight
        factors[int(team_id)] = ParkFactor(
            team_id=int(team_id),
            venue_name=str(venue or ""),
            home_games=int(home_games),
            road_games=int(road_games),
            home_rpg=round(float(home_rpg), 3),
            road_rpg=round(float(road_rpg), 3),
            raw=round(raw, 4),
            factor=round(factor, 4),
        )

    logger.info(
        "park: %d factor(s) for season %d (min %d home games)",
        len(factors),
        season,
        MIN_HOME_GAMES,
    )
    return factors


def neutralize(rate: float, factor: ParkFactor | None, *, higher_is_better: bool = True) -> float:
    """Restate a rate as it would read in a neutral park.

    Args:
        rate: The observed season rate.
        factor: The hitter's home park factor, or None to leave the rate alone.
        higher_is_better: True for offensive rates (divide by the factor — a
            hitter's park inflates them), False for run-prevention rates like
            ERA, where a hitter-friendly park *raises* the number and the same
            division still corrects it.

    Returns:
        The park-neutral rate, or the input unchanged when no factor applies.
    """
    if factor is None or factor.applied <= 0:
        return rate
    # Both directions divide: a park that adds runs inflates a hitter's rate and
    # a pitcher's ERA alike, so the correction is the same operation. The flag
    # exists so callers state which they meant rather than assuming.
    _ = higher_is_better
    return rate / factor.applied


def player_park_factors(conn: duckdb.DuckDBPyConnection, season: int) -> dict[int, ParkFactor]:
    """Map every player in the league to his home park's factor.

    Adjusting only the Padre in a comparison would trade one bias for another —
    his rate would be neutral and the field he is ranked against would not. This
    maps the whole population so both sides move.

    Args:
        conn: Open DuckDB connection.
        season: Season to measure.

    Returns:
        ``player_id -> ParkFactor``; a player with rows for more than one club in the
        season is left out (no single home park), so the caller counts him as unmapped.
        Empty when factors or the team mapping are
        unavailable; a caller seeing empty must not adjust at all rather than
        adjust some players and not others.
    """
    factors = compute_park_factors(conn, season)
    if not factors:
        return {}
    try:
        rows = conn.execute(
            "SELECT player_id, MIN(team_id), COUNT(DISTINCT team_id) "
            "FROM player_season_batting WHERE season = ? AND team_id IS NOT NULL "
            "GROUP BY player_id",
            [season],
        ).fetchall()
    except Exception as exc:
        logger.warning("park: no team mapping for season %d: %s", season, exc)
        return {}

    out: dict[int, ParkFactor] = {}
    traded = 0
    for player_id, team_id, clubs in rows:
        if clubs > 1:  # no single home park; leaving him raw is counted by the caller
            traded += 1
            continue
        pf = factors.get(int(team_id))
        if pf is not None:
            out[int(player_id)] = pf
    logger.info(
        "park: mapped %d player(s) to a home park for %d; %d traded player(s) left unmapped",
        len(out),
        season,
        traded,
    )
    return out


def neutralize_leaderboard(
    rows: list[tuple[int, str, float]],
    by_player: dict[int, ParkFactor],
) -> tuple[list[tuple[int, str, float]], int]:
    """Restate a whole leaderboard in neutral-park terms.

    Applied before the ranking lenses run, so the percentile a card publishes is
    computed over park-neutral values rather than being corrected afterwards —
    correcting a rank after the fact is not the same operation and does not
    produce the same answer.

    Players with no mapped park are left at their raw value and counted, so the
    caller can decide whether the coverage is good enough to claim adjustment.

    Args:
        rows: ``(player_id, player_name, value)`` leaderboard rows.
        by_player: Output of :func:`player_park_factors`.

    Returns:
        ``(adjusted_rows, n_unmapped)``.
    """
    if not by_player:
        return rows, len(rows)
    adjusted: list[tuple[int, str, float]] = []
    unmapped = 0
    for player_id, name, value in rows:
        pf = by_player.get(player_id)
        if pf is None:
            unmapped += 1
            adjusted.append((player_id, name, value))
            continue
        adjusted.append((player_id, name, neutralize(value, pf)))
    return adjusted, unmapped
