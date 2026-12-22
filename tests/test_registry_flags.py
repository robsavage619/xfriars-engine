"""The registry's declared properties are honored, or refused — never ignored."""

from __future__ import annotations

from collections import Counter

import pytest

from padres_analytics.detect.lenses import (
    extremeness_lens,
    percentile_elite_lens,
    population_phrase,
    rank_lens,
)
from padres_analytics.detect.registry import MetricSpec, _reject_unimplemented
from padres_analytics.detect.scanner import lenses_over_rows


def _spec(**kw) -> MetricSpec:
    base = dict(
        id="barrel_rate",
        label="Barrel %",
        table="statcast_batter_exitvelo_barrels",
        value_col="brl_percent",
        population="qualified",
    )
    return MetricSpec.model_validate({**base, **kw})


# ── reference_is_survivor_set ────────────────────────────────────────────────


def test_population_phrase_names_the_survivor_set() -> None:
    assert population_phrase(142, survivor_set=True) == "142 qualified MLB players"
    assert population_phrase(142, survivor_set=False) == "MLB"


def test_population_phrase_survives_an_unknown_count() -> None:
    assert population_phrase(0, survivor_set=True) == "qualified MLB players"


def test_rank_claim_stops_saying_mlb_when_the_field_is_filtered() -> None:
    """`attempts >= 100` excludes the players who lost playing time being bad.

    Calling that group "MLB" overstates the claim in a knowable direction.
    """
    lr = rank_lens(
        focal_rank=3,
        population_size=142,
        player_name="Machado",
        focal_value=18.2,
        metric_label="Barrel %",
        value_format=".1f",
        unit="%",
        claim_scope="since_2015",
        survivor_set=True,
    )
    assert lr is not None
    assert "142 qualified MLB players" in lr.framing
    assert "#3 in MLB" not in lr.framing


def test_rank_claim_keeps_saying_mlb_on_a_full_population() -> None:
    lr = rank_lens(
        focal_rank=3,
        population_size=142,
        player_name="Machado",
        focal_value=18.2,
        metric_label="Barrel %",
        value_format=".1f",
        unit="%",
        claim_scope="since_2015",
        survivor_set=False,
    )
    assert lr is not None
    assert "#3 in MLB" in lr.framing


def test_extremeness_claim_names_the_filtered_field() -> None:
    pop = [float(i) for i in range(200)]
    lr = extremeness_lens(
        focal_value=199.0,
        population_values=pop,
        metric_label="Barrel %",
        player_name="Machado",
        higher_is_better=True,
        value_format=".1f",
        unit="%",
        claim_scope="since_2015",
        stabilization_n=1,
        survivor_set=True,
    )
    assert lr is not None
    assert "qualified MLB players" in lr.framing
    assert "% of MLB " not in lr.framing


def test_percentile_claim_names_savants_qualified_pool() -> None:
    lr = percentile_elite_lens(
        percentile=96.0,
        metric_label="Chase %",
        player_name="Machado",
        claim_scope="since_2015",
        survivor_set=True,
    )
    assert lr is not None
    assert "qualified MLB players" in lr.framing


def test_percentile_claim_unfiltered_still_says_mlb() -> None:
    lr = percentile_elite_lens(
        percentile=96.0,
        metric_label="Chase %",
        player_name="Machado",
        claim_scope="since_2015",
        survivor_set=False,
    )
    assert lr is not None
    assert "top 4% in MLB" in lr.framing


# ── grain ────────────────────────────────────────────────────────────────────


def test_a_non_player_metric_is_refused_not_misread() -> None:
    """The scanner reads every id as a player id and filters on the roster.

    A team_season metric would have team ids matched against player ids: it
    vanishes silently at best, and collides with a real player id at worst.
    """
    rows = [(135, "Padres", 5.0), (119, "Dodgers", 4.0)]
    hits = lenses_over_rows(_spec(grain="team_season"), rows, "src", 2026, {135}, min_n=1)
    assert hits == []


def test_a_player_season_metric_still_runs() -> None:
    # Rows arrive best-first, so the focal Padre leads the board at rank 1.
    rows = [(i, f"P{i}", float(60 - i)) for i in range(60)]
    hits = lenses_over_rows(
        _spec(grain="player_season", lenses=["rank"]), rows, "src", 2026, {0}, min_n=1
    )
    assert hits


# ── era_indexed ──────────────────────────────────────────────────────────────


def test_an_unimplemented_flag_is_refused_at_load() -> None:
    """park_adjusted shipped inert for months. Silence is the failure mode."""
    with pytest.raises(ValueError, match="era_indexed"):
        _reject_unimplemented([_spec(era_indexed=True)])


def test_a_registry_that_leaves_it_off_loads_fine() -> None:
    _reject_unimplemented([_spec(era_indexed=False)])


def test_the_shipped_registry_declares_nothing_it_cannot_do() -> None:
    from padres_analytics.detect.registry import load_registry

    assert load_registry().metrics  # raises if any flag is inert


def test_a_lens_that_finds_nothing_is_still_a_test_that_was_run() -> None:
    """Counting only the lenses that fired let noise through the correction (A3-02)."""
    rows = [(i, f"P{i}", 1.0 - i / 100) for i in range(100)]
    tests: Counter[str] = Counter()
    middling = set(range(45, 55))
    spec = _spec(lenses=["extremeness", "rank"])
    assert lenses_over_rows(spec, rows, "src", 2026, middling, min_n=1, tests=tests) == []
    assert tests.total() == 20
