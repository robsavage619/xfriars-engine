"""The chase export refuses what it cannot prove and checks its own arithmetic."""

from __future__ import annotations

import duckdb
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.chase import Rate, Totals, _verdict_line, _z, build_story


def _team_table(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting"
        " (player_id INTEGER, season INTEGER, team_id INTEGER)"
    )


def test_refuses_with_no_padres_games(padres_db: duckdb.DuckDBPyConnection) -> None:
    _team_table(padres_db)
    with pytest.raises(ExportError, match="cannot prove the Padres filter"):
        build_story(padres_db, 2026)


def test_refuses_when_leadoff_is_on_the_wrong_side(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _team_table(padres_db)
    padres_db.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, home_team_id,"
        " away_team_id) VALUES (1, 2026, '2026-04-01', 'R', 135, 137)"
    )
    # Leadoff batter 7 is a Padres hitter, yet Padres are the home team.
    padres_db.execute(
        "INSERT INTO player_season_batting (player_id, season, team_id) VALUES (7, 2026, 135)"
    )
    padres_db.execute(
        "INSERT INTO statcast_batter_pitches (batter_id, season, game_type, game_date, game_pk,"
        " at_bat_number, pitch_number) VALUES (7, 2026, 'R', '2026-04-01', 1, 1, 1)"
    )
    with pytest.raises(ExportError, match="wrong side"):
        build_story(padres_db, 2026)


def test_rate_must_match_counts() -> None:
    assert Rate(outside=200, swings=60, rate=30.0).rate == 30.0
    with pytest.raises(ValueError, match="rate must equal"):
        Rate(outside=200, swings=60, rate=31.0)


def test_z_sign_follows_direction() -> None:
    assert (
        _z(Rate(outside=1000, swings=350, rate=35.0), Rate(outside=1000, swings=300, rate=30.0))
        < -1.96
    )


def test_verdict_line_follows_the_noise_verdict_and_uses_only_the_totals() -> None:
    tot = Totals(
        before=Rate(outside=1000, swings=320, rate=32.0),
        after=Rate(outside=1000, swings=307, rate=30.7),
    )
    assert _verdict_line(tot, "June 24", "same") == (
        "Padres hitters swung at 30.7% of pitches outside the zone after June 24, "
        "about as often as before (32.0%)."
    )
    assert _verdict_line(tot, "June 24", "less").endswith("down from 32.0% before.")
    assert _verdict_line(tot, "June 24", "more").endswith("up from 32.0% before.")


class _FakeStory:
    season = 2026

    def model_dump(self, mode: str = "json") -> dict[str, object]:
        return {"totals": {"before": {"rate": 32.0}, "after": {"rate": 30.7}}}


def test_card_file_may_sit_under_og() -> None:
    from padres_analytics.export import Card

    assert Card(file="og/chase-2026.png", alt="x").file == "og/chase-2026.png"
    with pytest.raises(ValueError):
        Card(file="../chase-2026.png", alt="x")


def test_card_alt_goes_through_the_digit_audit() -> None:
    from padres_analytics.export.chase import _gate_alt

    _gate_alt(_FakeStory(), "Chase rate 32.0% before, 30.7% after.")  # type: ignore[arg-type]
    with pytest.raises(ExportError, match="digit audit"):
        _gate_alt(_FakeStory(), "Chase rate fell to 28.1% after.")  # type: ignore[arg-type]


def _card_story() -> object:
    from datetime import date
    from types import SimpleNamespace

    ns = SimpleNamespace

    def rate(swings: int, outside: int) -> SimpleNamespace:
        return ns(swings=swings, outside=outside, rate=round(100 * swings / outside, 1))

    return ns(
        season=2026,
        metric="chase rate",
        headline=ns(startLabel="June 24"),
        through=date(2026, 9, 27),
        title="Padres hitters chased about as often after June 24",
        totals=ns(before=rate(1911, 5972), after=rate(2000, 6513)),
        league=ns(before=ns(rate=30.0), after=ns(rate=30.7)),
        weekly=ns(firstHalf=[30.0, 31.0, 32.0], secondHalf=[29.0, 30.5, 31.5]),
        noise=ns(z=-1.55, verdict="same"),
        gloss="Chase rate is how often a hitter swings at a pitch outside the zone.",
        window=ns(source="Baseball Savant (Statcast)"),
    )


def test_card_labels_the_league_line_and_drops_the_equals_claim() -> None:
    from padres_analytics.render.chase_card import audit, compose

    story = _card_story()
    svg = compose(story)  # type: ignore[arg-type]
    assert audit(story, svg) == []  # type: ignore[arg-type]
    assert "league 30.7%" in svg and "Padres 30.7%" in svg
    assert "= league" not in svg
    assert "Two-proportion test, z \N{MINUS SIGN}1.55" in svg
    assert "32.0 · 28.8" not in svg
