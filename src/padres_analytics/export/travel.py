"""The travel story record: who covered the most ground in a season, and whether it costs wins.

Every number comes from ``padres_analytics.study.travel``; nothing here computes a stat.
"""

from __future__ import annotations

import statistics
from pathlib import Path

from padres_analytics.export import _Strict
from padres_analytics.study.oddities import DISCOVERY, HOLDOUT, SD_TEAM_ID
from padres_analytics.study.travel import hop_test, season_correlation, team_seasons

FILENAME = "travel-{season}.json"
CUTOFFS = ((1000, 36), (1500, 36), (1500, 48), (2000, 36), (2000, 48))
ERAS = (("2010-2019", list(DISCOVERY)), ("2021-2026", list(HOLDOUT)))
SOURCE = "https://statsapi.mlb.com/api/v1/schedule"


class TeamMiles(_Strict):
    """One team's season total."""

    team: str
    miles: int


class PadresTravel(_Strict):
    """The Padres' season, with and without legs touching a park outside the US and Canada."""

    rank: int
    miles: int
    abroad_miles: int
    rank_without_abroad: int
    miles_without_abroad: int
    wins: int
    losses: int


class HopCell(_Strict):
    """One cutoff in one era."""

    era: str
    min_miles: int
    max_hours: int
    games: int
    win_rate: float
    gap: float
    ci_low: float
    ci_high: float
    p: float


class SeasonLink(_Strict):
    """Season miles against win rate across team-seasons."""

    team_seasons: int
    correlation: float
    p: float


class TravelStory(_Strict):
    """The page's data."""

    season: int
    eras: list[str]
    leaders: list[TeamMiles]
    teams: int
    median_miles: int
    padres: PadresTravel
    hop_grid: list[HopCell]
    season_link: SeasonLink
    source: str


def build_travel(season: int, n_perm: int = 2000) -> TravelStory:
    """Assemble the record from the travel study."""
    rows = sorted(team_seasons(season), key=lambda r: -r.miles)
    sd = next(r for r in rows if r.team == SD_TEAM_ID)
    without = sorted(rows, key=lambda r: -(r.miles - r.abroad_miles))
    grid = [
        HopCell(era=label, **vars(hop_test(seasons, mi, hrs, n_perm=n_perm)))
        for label, seasons in (*ERAS, ("all", [s for _, ss in ERAS for s in ss]))
        for mi, hrs in CUTOFFS
    ]
    n, corr, p = season_correlation([s for _, ss in ERAS for s in ss], n_perm=n_perm)
    return TravelStory(
        season=season,
        eras=[label for label, _ in ERAS],
        leaders=[TeamMiles(team=r.name, miles=round(r.miles)) for r in rows[:6]],
        teams=len(rows),
        median_miles=round(statistics.median(r.miles for r in rows)),
        padres=PadresTravel(
            rank=rows.index(sd) + 1,
            miles=round(sd.miles),
            abroad_miles=round(sd.abroad_miles),
            rank_without_abroad=without.index(sd) + 1,
            miles_without_abroad=round(sd.miles - sd.abroad_miles),
            wins=sd.wins,
            losses=sd.losses,
        ),
        hop_grid=grid,
        season_link=SeasonLink(team_seasons=n, correlation=corr, p=p),
        source=SOURCE,
    )


def export_travel(season: int, out_dir: Path) -> Path:
    """Write ``<out_dir>/travel-<season>.json``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / FILENAME.format(season=season)
    path.write_text(build_travel(season).model_dump_json(indent=2), encoding="utf-8")
    return path
