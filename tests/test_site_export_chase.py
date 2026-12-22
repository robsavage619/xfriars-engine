"""The chase export refuses what it cannot prove and checks its own arithmetic."""

from __future__ import annotations

import duckdb
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.chase import (
    Rate,
    Totals,
    _change,
    _judge,
    _noise,
    _verdict_line,
    build_story,
)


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


def _games(before: list[int], after: list[int], outside: int = 40) -> list[tuple[str, int, int]]:
    return [("before", outside, s) for s in before] + [("after", outside, s) for s in after]


def test_change_follows_direction_and_counts_games_not_pitches() -> None:
    steady, _ = _change(_games([14] * 80, [12] * 80))
    assert round(steady, 1) == -5.0
    _, tight = _change(_games([11, 13] * 40, [11, 13] * 40))
    _, loose = _change(_games([4, 20] * 40, [4, 20] * 40))  # same totals, lumpier games
    assert loose > 10 * tight


@pytest.mark.parametrize(
    ("own", "net", "verdict"),
    [
        ((-4.0, -1.0), (-4.5, -0.5), "less"),
        ((1.0, 4.0), (0.5, 4.5), "more"),
        ((-0.6, 0.5), (-0.9, 0.8), "same"),
        ((-3.1, 0.5), (-3.8, -0.1), "unclear"),  # June 24, 2026
        ((-4.0, -1.0), (-2.0, 1.5), "unclear"),  # the whole league moved with them
        ((-0.6, 0.5), (-1.4, 0.8), "unclear"),
        ((-9.0, 9.0), (-9.0, 9.0), "unclear"),
    ],
)
def test_only_a_tight_range_may_say_same(
    own: tuple[float, float], net: tuple[float, float], verdict: str
) -> None:
    assert _judge(own, net, 1.0) == verdict


def test_a_few_games_cannot_be_called() -> None:
    with pytest.raises(ExportError, match="too few games after"):
        _change(_games([12] * 80, [10, 10]))


def test_noise_finds_a_real_drop_and_a_real_standstill() -> None:
    """The unclear verdict must not swallow the findings it sits between."""
    league = _games([11, 13] * 1200, [11, 13] * 1200)
    assert _noise(_games([14, 16] * 40, [10, 12] * 40), league).verdict == "less"
    assert _noise(_games([11, 13] * 200, [11, 13] * 200), league).verdict == "same"
    assert _noise(_games([4, 21] * 40, [4, 20] * 40), league).verdict == "unclear"


def test_verdict_line_follows_the_noise_verdict_and_uses_only_the_totals() -> None:
    tot = Totals(
        before=Rate(outside=1000, swings=320, rate=32.0),
        after=Rate(outside=1000, swings=307, rate=30.7),
    )
    assert _verdict_line(tot, "June 24", "same") == (
        "Padres hitters swung at 30.7% of pitches outside the zone since June 24, "
        "about as often as before (32.0%)."
    )
    unclear = _verdict_line(tot, "June 24", "unclear")
    assert "against the league" in _verdict_line(tot, "June 24", "unclear", net_clears=True)
    assert "can't tell" in unclear and "as often" not in unclear and "down" not in unclear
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
        title="Padres hitters chased about as often since June 24",
        totals=ns(before=rate(1911, 5972), after=rate(2000, 6513)),
        league=ns(before=ns(rate=30.0), after=ns(rate=30.7)),
        weekly=ns(
            firstHalf=[30.0, 31.0, 32.0], secondHalf=[29.0, 30.5, 31.5], weekStarts=["2026-09-16"]
        ),
        noise=ns(lo=-3.1, hi=0.5, margin=1.0, verdict="unclear"),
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
    assert "Change, 95% range: \N{MINUS SIGN}3.1 to +0.5 points" in svg
    assert "The last covers 12 days." in svg
    assert "TOO CLOSE TO CALL" in svg and "NO REAL DIFFERENCE" not in svg
    assert "32.0 · 28.8" not in svg


def test_a_drop_from_turnover_is_not_given_to_the_hitters_who_stayed() -> None:
    """A1-7: the 2026 drop was 1.3 points and the hitters in both stretches moved 0.2."""
    from padres_analytics.export.chase import _who_batted

    def rows(early: dict[int, int], late: dict[int, int]) -> list[tuple]:
        """Swings on 20 pitches a game for each hitter, 40 games a side."""
        return [
            (period, f"{period}{g}", bat, 20, swings + (g % 3 - 1 if g < 39 else 0))
            for period, bats in (("before", early), ("after", late))
            for g in range(40)
            for bat, swings in bats.items()
        ]

    left = _who_batted(rows({1: 6, 2: 6, 3: 10}, {1: 6, 2: 6, 4: 5}), -8.3)
    assert left.same == 0.0 and left.turnover == pytest.approx(-8.3, abs=0.2)
    assert "could be chance" in left.says

    learned = _who_batted(rows({1: 8, 2: 8}, {1: 5, 2: 5}), -15.0)
    assert learned.same == -15.0 and learned.turnover == 0.0
    assert "clears chance" in learned.says and "down 15.0 points" in learned.says
