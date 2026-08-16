"""The engagement loop — let the account learn what resonates.

The engine grades itself on being *right* (predictions) and gates itself on being
*defensible* (audits). This is the third loop: learning what *lands*. Recorded post
metrics are tagged with the story's angle key, and turn into a bounded ranking
multiplier — angle types the audience has rewarded rise, ones it has ignored fade.
It only speaks once it has a real sample; below that it returns a neutral 1.0 so a
cold start never distorts the board.

**Two loops, not one.** This module used to pool likes, reposts, bookmarks and
follows into a single decayed score. Binet & Field's core finding is that
short-term activation and long-term brand building have different mechanisms,
metrics, audiences and time horizons, and that collapsing them optimizes the
first at the expense of the second. A like-weighted score decayed on a 45-day
half-life measures the *existing* audience reacting faster — the loyalty loop —
and will quietly select against the cards that reach people who don't follow yet.
Sharp puts penetration, mental availability and category reach above loyalty for
exactly that reason.

So the history is scored twice, on different clocks:

* **activation** — likes, reposts, bookmarks, 45-day half-life. Who already
  follows us, reacting now.
* **reach** — impressions and attributed follows, 365-day half-life. New people
  arriving. Brand effects compound, so decaying them on a six-week clock would
  erase the signal before it registers.

Ranking runs on **reach**, deliberately. Activation is reported alongside and
never blended in: when the two disagree, that disagreement is information about
what the account is trading away, and averaging it produces a number that
describes neither.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal

import duckdb

if TYPE_CHECKING:
    from padres_analytics.detect.angles import StoryAngle

# Activation weights: the existing audience's reactions, ordered by effort.
_W_LIKE = 1.0
_W_REPOST = 2.0
_W_BOOKMARK = 1.5

# Reach weights. A follow is the strongest available evidence that a post found
# someone new, and impressions are the crude penetration proxy underneath it. The
# gap is wide because one is an outcome and the other is an opportunity.
_W_FOLLOW = 60.0
_W_IMPRESSION = 0.01

_MIN_POSTS = 3  # below this many posts for an angle, there's no signal yet
_FLOOR, _CEIL = 0.7, 1.4  # the multiplier is bounded so a hot/cold streak can't dominate

# Activation evidence half-life. What landed in April shouldn't steer July's feed
# as strongly as last week did — the account's audience and voice both move.
_HALF_LIFE_DAYS = 45.0

# Reach half-life. Brand building works on a horizon where a six-week decay is
# indistinguishable from deleting the data, so this is long enough to be nearly
# flat within a season and still forget across years.
_REACH_HALF_LIFE_DAYS = 365.0


def _ensure_columns(conn: duckdb.DuckDBPyConnection) -> None:
    """Create post_metrics (if absent) and tag rows with the story they measured."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS post_metrics (
            posted_tweet_id VARCHAR, captured_at TIMESTAMP, impressions INTEGER, likes INTEGER,
            reposts INTEGER, replies INTEGER, bookmarks INTEGER, follows_attributed INTEGER,
            PRIMARY KEY (posted_tweet_id, captured_at)
        )
        """
    )
    for col in ("angle_key VARCHAR", "subject VARCHAR"):
        conn.execute(f"ALTER TABLE post_metrics ADD COLUMN IF NOT EXISTS {col}")


def record_metrics(
    conn: duckdb.DuckDBPyConnection,
    posted_tweet_id: str,
    *,
    angle_key: str,
    subject: str,
    impressions: int = 0,
    likes: int = 0,
    reposts: int = 0,
    replies: int = 0,
    bookmarks: int = 0,
    follows: int = 0,
) -> None:
    """Record one snapshot of a posted tweet's metrics, tagged with its angle."""
    _ensure_columns(conn)
    conn.execute(
        """
        INSERT INTO post_metrics (
            posted_tweet_id, captured_at, impressions, likes, reposts, replies,
            bookmarks, follows_attributed, angle_key, subject
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT DO NOTHING
        """,
        [
            posted_tweet_id,
            datetime.now(),
            impressions,
            likes,
            reposts,
            replies,
            bookmarks,
            follows,
            angle_key,
            subject,
        ],
    )


_ACTIVATION_SQL = (
    f"COALESCE(likes,0)*{_W_LIKE} + COALESCE(reposts,0)*{_W_REPOST} "
    f"+ COALESCE(bookmarks,0)*{_W_BOOKMARK}"
)
_REACH_SQL = f"COALESCE(follows_attributed,0)*{_W_FOLLOW} + COALESCE(impressions,0)*{_W_IMPRESSION}"


@dataclass(frozen=True)
class EngagementPriors:
    """Both loops' verdicts on one angle, kept apart on purpose.

    Args:
        activation: Multiplier from the existing audience's reactions.
        reach: Multiplier from new people arriving.
        ranking: The multiplier callers should actually rank on.
        basis: Which loop produced ``ranking`` — ``reach`` normally,
            ``activation`` when no reach has been measured yet, ``neutral``
            when neither has a sample.
    """

    activation: float
    reach: float
    ranking: float
    basis: Literal["reach", "activation", "neutral"]

    @property
    def diverging(self) -> bool:
        """True when the two loops disagree about direction.

        Worth surfacing rather than smoothing: an angle that the existing
        audience loves and that brings nobody new is the exact trade Binet &
        Field warn about, and it is invisible in any single blended number.
        """
        return (self.activation - 1.0) * (self.reach - 1.0) < 0


def _scores_by_angle(
    conn: duckdb.DuckDBPyConnection, score_sql: str, half_life: float
) -> dict[str, list[float]]:
    """The newest metric snapshot per tweet, scored and recency-weighted, by angle key.

    Args:
        conn: Open DuckDB connection.
        score_sql: The weighted-score expression for one of the two loops.
        half_life: Decay half-life in days for that loop's evidence.

    Returns:
        Angle key -> that angle's per-post scores.
    """
    try:
        rows = conn.execute(
            f"""
            WITH latest AS (
                SELECT angle_key,
                       ({score_sql}) * POWER(
                           0.5,
                           DATE_DIFF('day', captured_at, CURRENT_TIMESTAMP) / {half_life}
                       ) AS score,
                       ROW_NUMBER() OVER (PARTITION BY posted_tweet_id ORDER BY captured_at DESC) rn
                FROM post_metrics WHERE angle_key IS NOT NULL
            )
            SELECT angle_key, score FROM latest WHERE rn = 1
            """
        ).fetchall()
    except duckdb.Error:
        return {}
    out: dict[str, list[float]] = {}
    for key, score in rows:
        out.setdefault(key, []).append(float(score))
    return out


def _relative_multiplier(scores: dict[str, list[float]], key: str) -> float:
    """This angle's mean score against every angle's mean, bounded.

    Returns 1.0 (neutral) below ``_MIN_POSTS`` measured posts, or when the whole
    corpus scored zero — a loop with no signal must abstain rather than invent one.
    """
    mine = scores.get(key, [])
    if len(mine) < _MIN_POSTS:
        return 1.0
    all_scores = [s for vals in scores.values() for s in vals]
    overall = sum(all_scores) / len(all_scores)
    if overall <= 0:
        return 1.0
    ratio = (sum(mine) / len(mine)) / overall
    return max(_FLOOR, min(_CEIL, ratio))


def engagement_priors(conn: duckdb.DuckDBPyConnection, angle: StoryAngle) -> EngagementPriors:
    """Score one angle on both loops and say which one ranking used.

    Reach leads. It falls back to activation only when reach has produced no
    signal at all — an account small enough that follows and impressions are
    still flat has nothing to learn from them, and ranking on a constant 1.0
    would silently switch the learning loop off. The fallback is recorded in
    ``basis`` rather than hidden, because "we are ranking on the loyalty loop
    today" is a fact about the account worth being able to read.
    """
    activation_scores = _scores_by_angle(conn, _ACTIVATION_SQL, _HALF_LIFE_DAYS)
    reach_scores = _scores_by_angle(conn, _REACH_SQL, _REACH_HALF_LIFE_DAYS)

    activation = _relative_multiplier(activation_scores, angle.key)
    reach = _relative_multiplier(reach_scores, angle.key)

    reach_measured = any(s > 0 for vals in reach_scores.values() for s in vals)
    if reach_measured:
        return EngagementPriors(activation, reach, reach, "reach")
    if activation != 1.0:
        return EngagementPriors(activation, reach, activation, "activation")
    return EngagementPriors(activation, reach, 1.0, "neutral")


def engagement_prior(conn: duckdb.DuckDBPyConnection, angle: StoryAngle) -> float:
    """The bounded ranking multiplier for this angle.

    Thin wrapper over :func:`engagement_priors` for callers that only need the
    number. Prefer the full result when the basis or a divergence matters.
    """
    return engagement_priors(conn, angle).ranking
