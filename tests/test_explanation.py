"""The turnaround record names a cause it can identify and withholds one it cannot."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import turnaround
from padres_analytics.export.explanation import Explanation
from padres_analytics.storage.schemas import initialize
from tests.worlds import SEASON, build_world

# Pitcher ids for a season without them. Every club's soft arms allow more to everybody; the
# hitters who gained met only those arms after the date, when ``met_soft`` is set.
_ARMS = """INSERT INTO statcast_all_pitches (game_pk, at_bat_number, pitch_number, game_date,
    season, game_type, batter, pitcher, events)
  SELECT p.game_pk, p.at_bat_number, 9, CAST(p.game_date AS VARCHAR), p.season, 'R', p.batter_id,
    10 * CASE WHEN p.batter_id // 1000 = if(g.home_team_id = 135, 1, g.home_team_id - 198)
      THEN g.away_team_id ELSE g.home_team_id END + CASE
      WHEN p.batter_id < 2000 THEN (? AND p.batter_id < 1006 AND p.game_date > ?)::INT
      ELSE (hash(p.game_pk, p.at_bat_number) % 1000 < 200 * CASE WHEN p.type = 'X'
        THEN greatest(0, 1 + .75 * (p.estimated_woba - .365)) ELSE 1 END)::INT END,
    'field_out'
  FROM statcast_batter_pitches p JOIN game_schedule g USING (game_pk)
  WHERE p.estimated_woba IS NOT NULL"""


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, reps in (("SEARCH_REPS", 19), ("REPS", 50), ("BREAK_REPS", 10)):
        monkeypatch.setattr(turnaround, name, reps)


def _explain(
    tmp_path: Path, kind: str, seed: int = 3, *, edit: str = "", arms: bool | None = None,
    bat_speed: bool = False,
) -> Explanation:  # fmt: skip
    conn = duckdb.connect()
    initialize(conn)
    truth = build_world(conn, kind, seed, bat_speed=bat_speed)
    if arms is not None:
        conn.execute(_ARMS, [arms, truth.last_before])
    if edit:
        conn.execute(edit)
    return turnaround.export_turnaround(conn, SEASON, truth.last_before, tmp_path).explanation


def _held(e: Explanation) -> set[str]:
    return {a.mechanism for a in e.accounts if a.status == "supported"}


@pytest.mark.parametrize(
    ("kind", "cause"),
    [("new_hitters", "who_batted"), ("opponent", "opponent"), ("park", "park"),
     ("results", "results_over_expected"), ("sequencing", "sequencing"),
     ("definition", "definition")],
)  # fmt: skip
def test_a_cause_the_store_can_see_is_named(tmp_path: Path, kind: str, cause: str) -> None:
    e = _explain(tmp_path, kind)
    assert cause in _held(e) and "hitter_rate" not in _held(e)
    assert e.sums_to == pytest.approx(e.headline.value, abs=0.01)


def test_better_hitting_and_softer_pitching_are_not_told_apart_without_pitcher_ids(
    tmp_path: Path,
) -> None:
    for kind in ("twin_skill", "twin_soft_pitching"):
        e = _explain(tmp_path, kind)
        assert e.verdict == "cannot_distinguish"
        assert e.cannot_separate[0].mechanisms == ["hitter_rate", "opponent"]
        assert ("statcast_all_pitches", "pitcher") in {(s.table, s.column) for s in e.would_settle}
        assert not e.players


@pytest.mark.parametrize(("met_soft", "cause"), [(False, "hitter_rate"), (True, "opponent")])
def test_pitcher_ids_settle_it_either_way(tmp_path: Path, met_soft: bool, cause: str) -> None:
    e = _explain(tmp_path, "twin_skill", seed=1, arms=met_soft)
    assert _held(e) & {"hitter_rate", "opponent"} == {cause}
    assert not e.cannot_separate and not e.would_settle


def test_harder_swings_settle_it_upward_and_flat_ones_settle_nothing(tmp_path: Path) -> None:
    assert "hitter_rate" in _held(_explain(tmp_path, "skill", bat_speed=True))
    flat = _explain(tmp_path, "twin_soft_pitching", bat_speed=True)
    assert flat.verdict == "cannot_distinguish" and "opponent" not in _held(flat)


def test_a_hitter_who_changed_is_named_when_the_club_total_hides_him(tmp_path: Path) -> None:
    e = _explain(tmp_path, "opposed")
    assert [(m.player_id, m.direction) for m in e.players] == [(1000, "up")]
    assert e.verdict == "mixed"


def test_one_hitter_sent_against_soft_clubs_is_not_called_better(tmp_path: Path) -> None:
    e = _explain(tmp_path, "exposed_hitter")
    assert not e.players and "hitter_rate" not in _held(e)
    assert any("Hitter 1000" in n and "not his own change" in n for n in e.notes)


def test_a_level_season_has_nothing_to_explain(tmp_path: Path) -> None:
    e = _explain(tmp_path, "null")
    assert e.verdict == "no_change_found" and not _held(e)


@pytest.mark.parametrize(
    ("edit", "blind"),
    [("UPDATE game_schedule SET venue_id = NULL", "park"),
     ("UPDATE statcast_batted_balls SET launch_speed = NULL", "definition")],
)  # fmt: skip
def test_a_missing_input_is_said_and_does_not_stop_the_record(
    tmp_path: Path, edit: str, blind: str
) -> None:
    e = _explain(tmp_path, "null", edit=edit)
    account = next(a for a in e.accounts if a.mechanism == blind)
    assert account.status == "cannot_tell"
    assert "not" in account.basis.split(";")[-1]
