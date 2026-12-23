"""Unit tests for detect/conjunction.py and the P3 scope / conjunction layer."""

from __future__ import annotations

from typing import Literal

import duckdb
import pytest

from padres_analytics.detect.conjunction import (
    ScopeResult,
    count_players_meeting_all,
    evaluate_franchise_scope,
    find_conjunctions,
    link_marks,
    mark_percentiles,
)
from padres_analytics.detect.lenses import LensResult, milestone_proximity_lens
from padres_analytics.detect.registry import MetricSpec
from padres_analytics.tweets.verify import check_scope_upgrade

# ── Helpers ───────────────────────────────────────────────────────────────────


def _make_metric(
    table: str = "statcast_batter_exitvelo_barrels",
    value_col: str = "brl_percent",
    filter_sql: str = "attempts >= 10",
    direction: Literal["higher", "lower"] = "higher",
    milestones: list[float] | None = None,
) -> MetricSpec:
    return MetricSpec(
        id="barrel_rate",
        label="Barrel %",
        table=table,
        value_col=value_col,
        filter_sql=filter_sql,
        direction=direction,
        value_format=".1f",
        unit="%",
        population="p",
        coverage="since_2015",
        milestones=milestones or [],
    )


def _conn_with_tables() -> duckdb.DuckDBPyConnection:
    """In-memory DuckDB with synthetic Statcast + bwar tables."""
    conn = duckdb.connect()
    conn.execute("""
        CREATE TABLE statcast_batter_exitvelo_barrels (
            player_id INTEGER, player_name TEXT, year INTEGER,
            attempts INTEGER, brl_percent DOUBLE
        )
    """)
    conn.execute("""
        CREATE SCHEMA hist;
        CREATE TABLE hist.bwar_player_seasons (
            mlb_id INTEGER, year_id INTEGER, team_id TEXT
        )
    """)
    return conn


def _seed_sdp(conn: duckdb.DuckDBPyConnection, rows: list[tuple]) -> None:
    """Insert (player_id, player_name, year, brl_percent) + bwar SDP entry."""
    for pid, pname, yr, brl in rows:
        conn.execute(
            "INSERT INTO statcast_batter_exitvelo_barrels VALUES (?, ?, ?, 200, ?)",
            [pid, pname, yr, brl],
        )
        conn.execute(
            "INSERT INTO hist.bwar_player_seasons VALUES (?, ?, 'SDP')",
            [pid, yr],
        )


# ── evaluate_franchise_scope ──────────────────────────────────────────────────


def test_scope_franchise_record_no_prior_data() -> None:
    conn = _conn_with_tables()
    # Current player only — no prior SDP seasons
    _seed_sdp(conn, [(1001, "Fernando Tatis Jr.", 2024, 22.5)])

    metric = _make_metric()
    result = evaluate_franchise_scope(conn, metric, 1001, "Fernando Tatis Jr.", 22.5, 2024, "base")
    assert isinstance(result, ScopeResult)
    # No prior player → franchise record
    assert result.tier == "franchise_record"
    assert "Tatis Jr." in result.framing
    assert "22.5" in result.framing


def test_scope_franchise_record_beats_prior() -> None:
    conn = _conn_with_tables()
    # Tatis (2024) beats previous best by Hosmer (2019)
    _seed_sdp(
        conn,
        [
            (9999, "Eric Hosmer", 2019, 14.0),
            (1001, "Fernando Tatis Jr.", 2024, 22.5),
        ],
    )

    metric = _make_metric()
    result = evaluate_franchise_scope(conn, metric, 1001, "Fernando Tatis Jr.", 22.5, 2024, "base")
    assert result.tier == "franchise_record"
    assert "of any Padre" in result.framing
    assert "in the since" not in result.framing  # regression: grammar leak


def test_scope_first_since() -> None:
    conn = _conn_with_tables()
    # Tatis (2024) at 22.5, but Gonzalez (2010) had 24.0 — not a record
    _seed_sdp(
        conn,
        [
            (9888, "Adrian Gonzalez", 2010, 24.0),
            (1001, "Fernando Tatis Jr.", 2024, 22.5),
        ],
    )

    metric = _make_metric()
    result = evaluate_franchise_scope(conn, metric, 1001, "Fernando Tatis Jr.", 22.5, 2024, "base")
    assert result.tier == "first_since"
    assert "Gonzalez" in result.framing
    assert "2010" in result.framing


def test_scope_graceful_fallback_on_error() -> None:
    """When bwar table is missing, returns season_best without raising."""
    conn = duckdb.connect()
    # No tables at all — should not raise
    metric = _make_metric()
    result = evaluate_franchise_scope(conn, metric, 1001, "Player", 18.0, 2024, "base fallback")
    assert result.tier == "season_best"
    assert result.framing == "base fallback"


# ── find_conjunctions ─────────────────────────────────────────────────────────


def _make_hit(
    player_id: int, player_name: str, metric_id: str, rarity: float, value: float = 100.0
):
    """A hit on a 100-player leaderboard where the others hold the values 1 to 99."""
    from padres_analytics.detect.registry import MetricSpec
    from padres_analytics.detect.scanner import _Hit

    metric = MetricSpec(
        id=metric_id,
        label=metric_id.replace("_", " ").title(),
        table="t",
        value_col="v",
        population="p",
        coverage="since_2015",
    )
    lr = LensResult(
        rarity=rarity, framing=f"{player_name} lens", claim_scope="since_2015", lens="rank"
    )
    return _Hit(
        lens_result=lr,
        metric=metric,
        player_id=player_id,
        player_name=player_name,
        focal_value=value,
        rank=1,
        population_size=100,
        leaderboard=[(player_id, player_name, value)]
        + [(i, f"P{i}", float(i)) for i in range(1, 100)],
        resolved_table="t",
        metric_year=2024,
    )


def test_find_conjunctions_two_metrics_same_player() -> None:
    hits = [
        _make_hit(1001, "Tatis Jr.", "barrel_rate", 0.90),
        _make_hit(1001, "Tatis Jr.", "sprint_speed", 0.85),
    ]
    groups = find_conjunctions(hits)
    assert len(groups) == 1
    g = groups[0]
    assert g.player_id == 1001
    assert len(g.metric_ids) == 2
    assert g.combined_rarity == pytest.approx((0.90 * 0.85) ** 0.5, rel=1e-3)


def test_find_conjunctions_different_players_not_grouped() -> None:
    hits = [
        _make_hit(1001, "Tatis Jr.", "barrel_rate", 0.90),
        _make_hit(2002, "Machado", "sprint_speed", 0.85),
    ]
    groups = find_conjunctions(hits)
    assert groups == []


def test_find_conjunctions_single_metric_not_grouped() -> None:
    hits = [
        _make_hit(1001, "Tatis Jr.", "barrel_rate", 0.90),
        _make_hit(1001, "Tatis Jr.", "barrel_rate", 0.88),  # same metric, different lens
    ]
    groups = find_conjunctions(hits)
    assert groups == []


def test_find_conjunctions_sorted_by_combined_rarity() -> None:
    hits = [
        _make_hit(1001, "Player A", "barrel_rate", 0.95),
        _make_hit(1001, "Player A", "sprint_speed", 0.90),
        _make_hit(2002, "Player B", "barrel_rate", 0.82),
        _make_hit(2002, "Player B", "sprint_speed", 0.80),
    ]
    groups = find_conjunctions(hits)
    assert len(groups) == 2
    assert groups[0].player_id == 1001  # higher combined rarity first


def test_a_mark_outside_the_printed_cut_never_joins_a_card() -> None:
    """The lenses fire from the top 20%; the card says top 10% (A5-07)."""
    inside = _make_hit(1001, "A", "barrel_rate", 0.97)
    near = _make_hit(1001, "A", "sprint_speed", 0.89, value=88.5)
    assert find_conjunctions([inside, near]) == []
    edge = _make_hit(1001, "A", "sprint_speed", 0.91, value=91.5)
    (group,) = find_conjunctions([inside, edge])
    qualifying, population = count_players_meeting_all(group.hits) or (0, 0)
    assert population == 100
    assert qualifying == 10  # he and the players holding 91 to 99, who beat 90 on both boards
    assert mark_percentiles(edge)[1001] >= 90


# ── milestone_proximity_lens ──────────────────────────────────────────────────


def test_milestone_proximity_fires_within_threshold() -> None:
    lr = milestone_proximity_lens(
        focal_value=18.5,
        milestone=20.0,
        metric_label="Barrel %",
        player_name="Tatis Jr.",
        value_format=".1f",
        unit="%",
        claim_scope="since_2015",
    )
    assert lr is not None
    assert lr.lens == "milestone_proximity"
    assert "18.5" in lr.framing
    assert "20.0" in lr.framing
    assert 0.80 <= lr.rarity <= 0.95


def test_milestone_proximity_suppressed_beyond_threshold() -> None:
    lr = milestone_proximity_lens(
        focal_value=10.0,  # 50% away from 20.0 — way outside 10%
        milestone=20.0,
        metric_label="Barrel %",
        player_name="Player",
        value_format=".1f",
        unit="%",
        claim_scope="since_2015",
    )
    assert lr is None


def test_milestone_proximity_suppressed_past_milestone() -> None:
    lr = milestone_proximity_lens(
        focal_value=22.0,  # already past 20.0
        milestone=20.0,
        metric_label="Barrel %",
        player_name="Player",
        value_format=".1f",
        unit="%",
        claim_scope="since_2015",
    )
    assert lr is None


# ── check_scope_upgrade ───────────────────────────────────────────────────────


def test_scope_upgrade_statcast_to_alltime_flagged() -> None:
    violations = check_scope_upgrade(
        framing="Fernando Tatis Jr. is the best Padre in the Statcast era in Barrel %",
        caption="Tatis has the best barrel rate ever in Padres history",
    )
    assert len(violations) > 0
    assert any("ever" in v.lower() or "all-time" in v.lower() for v in violations)


def test_scope_upgrade_no_violation() -> None:
    violations = check_scope_upgrade(
        framing="Fernando Tatis Jr. is the best Padre in the Statcast era in Barrel %",
        caption="Tatis leads the Padres in barrel rate this season — top of the Statcast era",
    )
    assert violations == []


def test_scope_upgrade_season_to_statcast_era_flagged() -> None:
    violations = check_scope_upgrade(
        framing="Player A leads MLB this season",
        caption="Nobody has done this in the Statcast era",
    )
    assert len(violations) > 0


def test_scope_upgrade_empty_framing_no_violations() -> None:
    violations = check_scope_upgrade(framing="", caption="Best ever in franchise history")
    assert violations == []


@pytest.mark.parametrize(
    "contradicting_row",
    [
        (1001, "Fernando Tatis Jr.", 2023, 23.0),  # his own earlier season
        (2002, "Manny Machado", 2024, 23.0),  # a teammate this season
    ],
    ids=["own_earlier_season", "teammate_this_season"],
)
@pytest.mark.parametrize("older_peak", [24.0, 10.0], ids=["first_since", "record"])
def test_scope_makes_no_claim_another_padre_season_disproves(
    contradicting_row: tuple, older_peak: float
) -> None:
    conn = _conn_with_tables()
    _seed_sdp(
        conn,
        [
            (9888, "Adrian Gonzalez", 2017, older_peak),
            contradicting_row,
            (1001, "Fernando Tatis Jr.", 2024, 22.5),
        ],
    )

    result = evaluate_franchise_scope(
        conn, _make_metric(), 1001, "Fernando Tatis Jr.", 22.5, 2024, "base"
    )
    assert (result.tier, result.framing) == ("season_best", "base")


def test_scope_first_since_respects_lower_is_better() -> None:
    conn = _conn_with_tables()
    # 2023 was worse (higher); the last season at least this low was 2017.
    _seed_sdp(
        conn,
        [
            (9888, "Adrian Gonzalez", 2017, 4.0),
            (2002, "Manny Machado", 2023, 20.0),
            (1001, "Fernando Tatis Jr.", 2024, 5.0),
        ],
    )

    result = evaluate_franchise_scope(
        conn,
        _make_metric(direction="lower"),
        1001,
        "Fernando Tatis Jr.",
        5.0,
        2024,
        "base",
    )
    assert (result.tier, result.prior_year) == ("first_since", 2017)


def test_scope_upgrade_matches_whole_words_only() -> None:
    assert check_scope_upgrade("this season", "every swing, never a walk") == []
    assert check_scope_upgrade("this season", "best ever") != []


def test_scope_upgrade_negro_league_record_to_mlb_history_flagged() -> None:
    framing = "Josh Gibson's .466 in 1943 is the highest average in MLB's Negro League record"
    for caption in (
        "Josh Gibson hit .466 in 1943, the best season in MLB history",
        "Gibson's .466 is the highest average ever",
        "Nobody has topped Gibson's .466, the major league record",
    ):
        assert check_scope_upgrade(framing, caption), caption


def test_scope_upgrade_negro_league_record_within_its_window_passes() -> None:
    violations = check_scope_upgrade(
        framing="Josh Gibson's .466 in 1943 is the highest average in MLB's Negro League record",
        caption=(
            "Josh Gibson hit .466 for the 1943 Homestead Grays, "
            "the best mark in the Negro Leagues, 1920-48"
        ),
    )
    assert violations == []


def _marks(third_of_subject: float, *, shared_cause: bool) -> tuple[list, list]:
    """Player 0 tops bat speed and exit velocity; xISO follows the same hidden skill or nothing."""
    from random import Random
    from types import SimpleNamespace

    rng = Random(7)

    def board(metric_id: str, own: float, skill: list[float]) -> SimpleNamespace:
        noise = [rng.gauss(0, 1) for _ in skill]
        values = [
            0.85 * s + 0.53 * e if shared_cause else e for s, e in zip(skill, noise, strict=True)
        ]
        rows = [(i, f"P{i}", own if i == 0 else v) for i, v in enumerate(values)]
        metric = _make_metric().model_copy(update={"id": metric_id, "label": metric_id})
        return SimpleNamespace(metric=metric, leaderboard=rows, player_id=0, metric_year=2026)

    skill = [rng.gauss(0, 1) for _ in range(300)]
    hits = [board("bat_speed", 3.0, skill), board("exit_velocity", 3.0, skill)]
    return hits, [board("xiso", third_of_subject, skill), board("sprint_speed", 0.0, skill)]


def test_a_third_mark_tells_a_shared_cause_from_two_lucky_marks() -> None:
    hits, boards = _marks(2.0, shared_cause=True)
    link = link_marks(hits, boards)
    assert link is not None and link.kind == "linked_third_agrees" and link.third_id == "xiso"
    assert "plausible but not verified" in link.sentence()
    hits, boards = _marks(-0.2, shared_cause=True)
    link = link_marks(hits, boards)
    assert link is not None and link.kind == "linked_third_disagrees"
    hits, boards = _marks(3.0, shared_cause=False)
    link = link_marks(hits, boards)
    assert link is not None and link.kind == "separate" and link.third_id is None


def test_the_player_cannot_influence_which_third_mark_is_asked() -> None:
    asked = set()
    for own in (-3.0, 0.0, 3.0):
        link = link_marks(*_marks(own, shared_cause=True))
        assert link is not None
        asked.add((link.third_id, link.third_expected))
    assert len(asked) == 1


def test_marks_are_read_as_one_skill_only_with_a_third_measure_of_it() -> None:
    hits, boards = _marks(2.0, shared_cause=True)
    agrees, two_only = link_marks(hits, boards), link_marks(hits, [])
    on_the_card = link_marks([*hits, boards[0]], [])
    disagrees = link_marks(*_marks(-0.2, shared_cause=True))
    assert agrees is not None and two_only is not None
    assert on_the_card is not None and disagrees is not None
    assert agrees.together_tail == on_the_card.together_tail == 2 / 300
    assert (two_only.kind, two_only.together_tail) == ("linked", None)
    assert (disagrees.kind, disagrees.together_tail) == ("linked_third_disagrees", None)


def test_picking_his_best_marks_from_many_linked_measures_is_counted() -> None:
    hits, boards = _marks(2.0, shared_cause=True)
    both, on_the_card = link_marks(hits, boards), link_marks([*hits, boards[0]], [])
    assert both is not None and on_the_card is not None
    assert on_the_card.ways_to_pick == 1  # all three of the skill's measures made the card
    assert both.ways_to_pick == 6  # two of the four measures that go together, sprint speed too
