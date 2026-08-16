"""Tests for the engagement loop — learning what resonates."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from padres_analytics.detect.angles import StoryAngle
from padres_analytics.engagement import engagement_prior, record_metrics

if TYPE_CHECKING:
    import duckdb


def _angle(key: str) -> StoryAngle:
    return StoryAngle(
        key=key,
        subject="x",
        title="t",
        headline="h",
        thesis="t",
        direction="up",
        effect=1.0,
        reliability=0.5,
        interest=1.0,
        confidence="moderate",
        as_of=date(2026, 6, 20),
    )


def test_cold_start_is_neutral(padres_db: duckdb.DuckDBPyConnection) -> None:
    """With no recorded metrics (column may not even exist), the prior is neutral."""
    assert engagement_prior(padres_db, _angle("pitcher_luck")) == 1.0


def test_thin_sample_stays_neutral(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Below the minimum post count, an angle gets no boost or penalty."""
    record_metrics(padres_db, "t1", angle_key="change", subject="x", likes=99, follows=9)
    assert engagement_prior(padres_db, _angle("change")) == 1.0  # only 1 post


def test_audience_winners_rise_and_flops_fade(padres_db: duckdb.DuckDBPyConnection) -> None:
    """An angle the audience rewards is boosted; one it ignores is damped — bounded."""
    for i in range(4):
        record_metrics(
            padres_db, f"p{i}", angle_key="pitcher_luck", subject="x", likes=80, follows=5
        )
        record_metrics(padres_db, f"c{i}", angle_key="change", subject="x", likes=2, follows=0)

    hot = engagement_prior(padres_db, _angle("pitcher_luck"))
    cold = engagement_prior(padres_db, _angle("change"))
    assert hot > 1.0 and cold < 1.0
    assert cold >= 0.7 and hot <= 1.4  # clamped both ways


def test_latest_snapshot_wins(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Re-recording a tweet's metrics uses the newest snapshot, not a sum."""
    for i in range(3):
        record_metrics(padres_db, f"p{i}", angle_key="pitcher_luck", subject="x", likes=10)
        record_metrics(padres_db, f"q{i}", angle_key="player_luck", subject="x", likes=10)
    # player_luck posts mature to a much bigger number on a later capture
    for i in range(3):
        record_metrics(padres_db, f"q{i}", angle_key="player_luck", subject="x", likes=200)
    assert engagement_prior(padres_db, _angle("player_luck")) > 1.0


# ── the two loops ────────────────────────────────────────────────────────────


def test_ranking_runs_on_reach_not_on_likes(padres_db: duckdb.DuckDBPyConnection) -> None:
    """The whole point of the split: the crowd-pleaser must not outrank the recruiter.

    'pleaser' wins on likes and brings nobody; 'recruiter' is quieter and brings
    followers. Under the old pooled score the pleaser won on volume alone.
    """
    from padres_analytics.engagement import engagement_priors

    for i in range(4):
        record_metrics(padres_db, f"a{i}", angle_key="pleaser", subject="x", likes=400, follows=0)
        record_metrics(padres_db, f"b{i}", angle_key="recruiter", subject="x", likes=5, follows=12)

    pleaser = engagement_priors(padres_db, _angle("pleaser"))
    recruiter = engagement_priors(padres_db, _angle("recruiter"))

    assert pleaser.activation > recruiter.activation  # loved by the existing audience
    assert recruiter.reach > pleaser.reach  # but it is the one growing us
    assert recruiter.ranking > pleaser.ranking
    assert recruiter.basis == "reach"


def test_divergence_is_detectable(padres_db: duckdb.DuckDBPyConnection) -> None:
    """When the loops disagree, that is the trade being made — it must be readable."""
    from padres_analytics.engagement import engagement_priors

    for i in range(4):
        record_metrics(padres_db, f"a{i}", angle_key="pleaser", subject="x", likes=400, follows=0)
        record_metrics(padres_db, f"b{i}", angle_key="recruiter", subject="x", likes=5, follows=12)

    assert engagement_priors(padres_db, _angle("pleaser")).diverging


def test_falls_back_to_activation_when_no_reach_is_measured(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A small account with flat follows must not silently switch learning off."""
    from padres_analytics.engagement import engagement_priors

    for i in range(4):
        record_metrics(padres_db, f"a{i}", angle_key="hot", subject="x", likes=90, follows=0)
        record_metrics(padres_db, f"b{i}", angle_key="cold", subject="x", likes=1, follows=0)

    hot = engagement_priors(padres_db, _angle("hot"))
    assert hot.basis == "activation"
    assert hot.ranking > 1.0


def test_cold_start_reports_neutral_basis(padres_db: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.engagement import engagement_priors

    priors = engagement_priors(padres_db, _angle("pitcher_luck"))
    assert priors.basis == "neutral"
    assert priors.ranking == 1.0


def test_impressions_count_toward_reach(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Penetration is the Sharp-side proxy — a post seen widely reached widely."""
    from padres_analytics.engagement import engagement_priors

    for i in range(4):
        record_metrics(
            padres_db, f"a{i}", angle_key="wide", subject="x", likes=5, impressions=50000
        )
        record_metrics(
            padres_db, f"b{i}", angle_key="narrow", subject="x", likes=5, impressions=100
        )

    assert engagement_priors(padres_db, _angle("wide")).ranking > 1.0
    assert engagement_priors(padres_db, _angle("narrow")).ranking < 1.0
