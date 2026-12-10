from __future__ import annotations

import json

import duckdb
import pytest

from padres_analytics.detect import start_card
from padres_analytics.detect.start_card import build_start_facts

PID = 1


def _conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    c.execute(
        "CREATE TABLE statcast_pitches (pitcher_id INT, pitcher_name VARCHAR, game_pk INT,"
        " at_bat_number INT, pitch_number INT, pitch_type VARCHAR, release_speed DOUBLE,"
        " plate_x DOUBLE, plate_z DOUBLE, sz_top DOUBLE, sz_bot DOUBLE, description VARCHAR)"
    )
    c.execute(
        "CREATE TABLE player_game_logs (game_pk INT, player_id INT, team_id INT,"
        " game_date DATE, group_type VARCHAR, stats_json JSON)"
    )
    c.execute("CREATE TABLE game_box (game_pk INT, game_date DATE)")
    c.execute(
        "CREATE TABLE game_schedule (game_pk INT, home_team_id INT, home_team_abbr VARCHAR,"
        " away_team_abbr VARCHAR, game_type VARCHAR, away_team_id INT)"
    )
    return c


def _game(c, pk: int, date: str, pitches: list[tuple], started: int = 1) -> None:
    c.execute("INSERT INTO game_box VALUES (?, ?)", [pk, date])
    c.execute("INSERT INTO game_schedule VALUES (?, 135, 'SD', 'LAD', 'R', 119)", [pk])
    line = {
        "inningsPitched": "5.0", "hits": 4, "runs": 2, "earnedRuns": 2,
        "baseOnBalls": 1, "strikeOuts": 6, "numberOfPitches": len(pitches),
        "gamesStarted": started, "wins": 1, "losses": 0, "saves": 0,
    }  # fmt: skip
    c.execute(
        "INSERT INTO player_game_logs VALUES (?, ?, 135, ?, 'pitching', ?)",
        [pk, PID, date, json.dumps(line)],
    )
    for i, (pt, mph, x, z, desc) in enumerate(pitches, 1):
        c.execute(
            "INSERT INTO statcast_pitches "
            "VALUES (?, 'Test, Guy', ?, 1, ?, ?, ?, ?, ?, 3.5, 1.5, ?)",
            [PID, pk, i, pt, mph, x, z, desc],
        )


def test_pitch_row_and_baseline_excludes_self_and_later() -> None:
    c = _conn()
    _game(c, 1, "2026-04-01", [("FF", 90.0, 0, 2, "ball")] * 2)
    _game(c, 2, "2026-04-06", [("FF", 94.0, 0, 2, "ball")] * 4)
    _game(c, 3, "2026-04-25", [("FF", 99.0, 0, 2, "ball")])
    pitches = [
        ("FF", 92.0, 0.0, 2.0, "swinging_strike"),
        ("FF", 93.0, 1.5, 2.0, "foul"),
        ("SL", 85.0, 0.1, 6.0, "swinging_strike"),
        ("FF", 92.5, 0.2, 0.5, "foul_tip"),
    ]
    _game(c, 10, "2026-04-20", pitches)
    f = build_start_facts(c, 10, PID)

    ff = f["pitches"][0]
    assert ff == {
        "pitch_type": "FF", "count": 3, "share_pct": 75.0, "avg_mph": 92.5,
        "baseline_mph": 92.7, "baseline_starts": 2, "delta_mph": -0.2,
        "swings": 3, "whiffs": 1,
    }  # fmt: skip
    assert f["baseline_note"] == "Baseline: 2 earlier starts"
    sl = f["pitches"][1]
    assert sl["baseline_mph"] is None and sl["delta_mph"] is None
    assert f["region_counts"] == {
        "in_zone_whiffs": 1, "chase_whiffs": 1, "in_zone_swings": 1, "chase_swings": 3,
    }  # fmt: skip
    assert f["line"]["decision"] == "W" and f["opponent"] == "LAD"
    assert f["opponent_id"] == 119
    assert f["axis"]["z_max"] == 6


def test_first_start_has_no_baseline() -> None:
    c = _conn()
    _game(c, 1, "2026-04-01", [("FF", 90.0, 0, 2, "ball")])
    f = build_start_facts(c, 1, PID)
    assert f["baseline_note"] == "First start of the season: no baseline"
    assert f["pitches"][0]["baseline_mph"] is None
    assert f["short_outing"] is True


def test_pitch_count_mismatch_raises() -> None:
    c = _conn()
    _game(c, 1, "2026-04-01", [("FF", 90.0, 0, 2, "ball")] * 2)
    c.execute("DELETE FROM statcast_pitches WHERE pitch_number = 2")
    with pytest.raises(ValueError, match="mismatch"):
        build_start_facts(c, 1, PID)


def _three_types_game(c, pk: int, date: str, mphs: tuple[float, float, float]) -> None:
    types = ("FF", "SI", "SL")
    _game(c, pk, date, [(t, m, 0, 2, "ball") for t, m in zip(types, mphs, strict=True)])


def test_finding_all_faster_and_not() -> None:
    c = _conn()
    _three_types_game(c, 1, "2026-04-01", (90.0, 90.0, 80.0))
    _three_types_game(c, 2, "2026-04-10", (91.0, 92.0, 81.0))
    f = build_start_facts(c, 2, PID)["finding"]
    assert f["pitches_compared"] == 3 and f["all_faster"] is True
    assert f["fastest_gain_pitch"] == "SI" and f["fastest_gain_mph"] == 2.0

    _three_types_game(c, 3, "2026-04-20", (91.0, 89.0, 82.0))
    f = build_start_facts(c, 3, PID)["finding"]
    assert f["faster_than_baseline"] == 2 and f["all_faster"] is False


def test_no_fastest_gain_when_every_pitch_is_slower() -> None:
    c = _conn()
    _three_types_game(c, 1, "2026-04-01", (90.0, 90.0, 80.0))
    _three_types_game(c, 2, "2026-04-10", (89.0, 89.6, 79.0))
    f = build_start_facts(c, 2, PID)["finding"]
    assert f["faster_than_baseline"] == 0
    assert f["fastest_gain_pitch"] is None and f["fastest_gain_mph"] is None
    assert f["all_slower"] is True and f["all_faster"] is False
    assert f["biggest_change_pitch"] == "FF" and f["biggest_change_mph"] == -1.0


def test_finding_needs_three_pitches_and_first_start_is_empty() -> None:
    c = _conn()
    _game(c, 1, "2026-04-01", [("FF", 90.0, 0, 2, "ball")])
    first = build_start_facts(c, 1, PID)["finding"]
    assert first["pitches_compared"] == 0 and first["fastest_gain_pitch"] is None
    _game(c, 2, "2026-04-10", [("FF", 95.0, 0, 2, "swinging_strike")])
    f = build_start_facts(c, 2, PID)["finding"]
    assert f["pitches_compared"] == 1 and f["all_faster"] is False
    assert f["chases"] == 0 and f["whiffs_on_chases"] == 0


def _swing_game(c, pk: int, date: str, whiffs_in: int, whiffs_chase: int) -> None:
    pitches = [("FF", 92.0, 0.0, 2.5, "swinging_strike")] * whiffs_in
    pitches += [("SL", 85.0, 1.5, 2.5, "swinging_strike")] * whiffs_chase
    pitches += [("FF", 92.0, 0.0, 2.5, "foul")]
    _game(c, pk, date, pitches)


def test_region_baseline_averages_earlier_starts_and_gives_the_gap(monkeypatch) -> None:
    monkeypatch.setattr(start_card, "_region_baseline_supported", lambda *_: True)
    c = _conn()
    _swing_game(c, 1, "2026-04-01", 2, 1)
    _swing_game(c, 2, "2026-04-06", 4, 3)
    _swing_game(c, 3, "2026-04-12", 3, 2)
    _swing_game(c, 4, "2026-04-18", 5, 0)
    base = build_start_facts(c, 4, PID)["region_baseline"]
    assert base["starts"] == 3
    assert base["in_zone_whiffs_avg"] == 3.0 and base["in_zone_whiffs_delta"] == 2.0
    assert base["chase_whiffs_avg"] == 2.0 and base["chase_whiffs_delta"] == -2.0


def test_region_baseline_counts_match_the_cards_own_zone_semantics(monkeypatch) -> None:
    monkeypatch.setattr(start_card, "_region_baseline_supported", lambda *_: True)
    c = _conn()
    for pk, d in ((1, "2026-04-01"), (2, "2026-04-06"), (3, "2026-04-12")):
        _swing_game(c, pk, d, pk, 4 - pk)
    _swing_game(c, 4, "2026-04-18", 1, 1)
    for pk in (1, 2, 3):
        assert (
            start_card._game_region_counts(c, pk, PID)
            == build_start_facts(c, pk, PID)["region_counts"]
        )


def test_region_baseline_none_with_too_few_starts_other_season_or_blocked(monkeypatch) -> None:
    monkeypatch.setattr(start_card, "_region_baseline_supported", lambda *_: True)
    c = _conn()
    _swing_game(c, 1, "2025-09-01", 2, 1)  # last season: not "earlier that season"
    _swing_game(c, 2, "2026-04-06", 4, 3)
    _swing_game(c, 3, "2026-04-12", 3, 2)
    _swing_game(c, 4, "2026-04-18", 5, 0)
    assert build_start_facts(c, 4, PID)["region_baseline"] is None  # only two in 2026
    _swing_game(c, 5, "2026-04-24", 1, 1)
    assert build_start_facts(c, 5, PID)["region_baseline"]["starts"] == 3
    monkeypatch.setattr(start_card, "_region_baseline_supported", lambda *_: False)
    assert build_start_facts(c, 5, PID)["region_baseline"] is None
