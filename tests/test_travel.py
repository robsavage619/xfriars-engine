from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from padres_analytics.study import travel


def _game(pk: int, when: str, venue: int, lat: float, lon: float, home: int, away: int) -> dict:
    return {
        "gamePk": pk,
        "gameDate": when,
        "status": {"codedGameState": "F"},
        "venue": {
            "id": venue,
            "name": f"park {venue}",
            "location": {
                "country": "USA",
                "defaultCoordinates": {"latitude": lat, "longitude": lon},
            },
        },
        "teams": {
            "home": {"team": {"id": home, "name": f"t{home}"}, "isWinner": True},
            "away": {"team": {"id": away, "name": f"t{away}"}, "isWinner": False},
        },
    }


@pytest.fixture
def season(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    games = [
        _game(1, "2024-04-01T02:00:00Z", 10, 32.7, -117.2, 1, 2),
        _game(1, "2024-04-01T02:00:00Z", 10, 32.7, -117.2, 1, 2),  # resumed game repeats
        _game(2, "2024-04-02T23:00:00Z", 20, 40.8, -73.9, 3, 1),
    ]
    (tmp_path / "league_1999.json").write_text(json.dumps({"dates": [{"games": games}]}))
    monkeypatch.setattr(travel, "CACHE", tmp_path)
    travel.appearances.cache_clear()
    travel.legs.cache_clear()
    yield 1999
    travel.appearances.cache_clear()
    travel.legs.cache_clear()


def test_miles_between_san_diego_and_new_york() -> None:
    assert 2420 < travel.miles_between(32.7, -117.2, 40.8, -73.9) < 2450


def test_a_repeated_game_counts_once_and_makes_no_phantom_leg(season: int) -> None:
    assert len(travel.appearances(season)) == 4
    [leg] = [x for x in travel.legs(season) if x.team == 1]
    assert 2420 < leg.miles < 2450
    assert leg.hours == pytest.approx(45.0)
    assert not leg.arrive.home


def test_team_seasons_record_and_miles(season: int) -> None:
    t1 = next(r for r in travel.team_seasons(season) if r.team == 1)
    assert (t1.wins, t1.losses) == (1, 1)
    assert t1.abroad_miles == 0
