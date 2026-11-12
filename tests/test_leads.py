"""Tests for the leads scout."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from padres_analytics.detect.interest import score_signal
from padres_analytics.detect.leads import digest, scout

if TYPE_CHECKING:
    import duckdb

_NOW = datetime(2026, 6, 20)


def _setup(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS team_rosters "
        "(player_id INTEGER, player_name VARCHAR, status VARCHAR)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INTEGER, season INTEGER, "
        "pa INTEGER, ops VARCHAR, ingested_at TIMESTAMP)"
    )
    # active down-year star + injured star (must be excluded)
    conn.execute("INSERT INTO team_rosters VALUES (1, 'Star, Down', 'Active')")
    conn.execute("INSERT INTO team_rosters VALUES (2, 'Hurt, Guy', 'Injured 60-Day')")
    for pid, nm, w, x in [(1, "Down, Star", 0.270, 0.330), (2, "Hurt, Guy", 0.300, 0.360)]:
        conn.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, bip, ba, "
            "est_ba, slg, est_slg, woba, est_woba, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [pid, nm, 2026, 300, 270, 0.25, 0.25, 0.4, 0.4, w, x, _NOW],
        )
    for s, ops in [(2024, ".820"), (2025, ".810"), (2026, ".600")]:
        conn.execute("INSERT INTO player_season_batting VALUES (1, ?, 300, ?, ?)", [s, ops, _NOW])


def test_scout_surfaces_active_player_leads(padres_db) -> None:
    _setup(padres_db)
    leads = scout(padres_db, 2026, as_of=date(2026, 6, 20))
    subjects = {x.subject for x in leads}
    assert "Down" in subjects  # the active down-year star
    assert "Guy" not in subjects  # injured -> never a lead
    kinds = {x.kind for x in leads}
    assert "down_year" in kinds and "luck" in kinds
    # ranked by interest descending
    assert [x.interest for x in leads] == sorted((x.interest for x in leads), reverse=True)


def test_digest_renders_markdown(padres_db) -> None:
    _setup(padres_db)
    md = digest(scout(padres_db, 2026, as_of=date(2026, 6, 20)), date(2026, 6, 20))
    assert md.startswith("# xFriars leads")
    assert "Why is Down" in md or "luck story on Down" in md


def test_empty_when_no_roster(padres_db) -> None:
    assert scout(padres_db, 2026, as_of=date(2026, 6, 20)) == []


def _pct_and_barrels(
    conn, pid: int, name: str, *, chase: float | None, brl: float, attempts: int | None
) -> None:
    conn.execute(
        "INSERT INTO statcast_batter_percentile_ranks (player_id, player_name, year, "
        "chase_percent, brl_percent, ingested_at) VALUES (?,?,?,?,?,?)",
        [pid, name, 2026, chase, brl, _NOW],
    )
    if attempts is not None:
        conn.execute(
            "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, "
            "attempts, avg_hit_speed, max_hit_speed, barrels, brl_percent, ingested_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            [pid, name, 2026, attempts, 92.0, 108.0, 20, brl, _NOW],
        )


def test_approach_and_contact_leads_use_their_own_priors(padres_db) -> None:
    """chase and barrel used to share one reliability(pa) call at the wOBA
    default — the same defect just fixed in detect_approach_outlier, still
    live here, plus barrel weighted by PA instead of batted-ball events.
    """
    from padres_analytics.detect.angles import (
        _APPROACH_PA_PRIOR,
        _POWER_ATTEMPTS_PRIOR,
        reliability,
    )

    _setup(padres_db)
    # Extreme chase (8th pct) and extreme barrel (92nd pct) on a player with
    # both PA (300, from _setup) and a real batted-ball-event count (90).
    _pct_and_barrels(padres_db, 1, "Down, Star", chase=8.0, brl=92.0, attempts=90)

    leads = scout(padres_db, 2026, as_of=date(2026, 6, 20))
    approach = next(x for x in leads if x.kind == "approach")
    contact = next(x for x in leads if x.kind == "contact")

    # The percentile is shrunk toward the median by reliability(n, k) before it
    # is scored, so re-derive the score with the correct per-metric prior.
    def expected(lead, dist: float, rel: float) -> float:
        return score_signal(
            lead.kind, lead.headline, tail_p=(50 - dist * rel) / 100, search_space=1
        ).score

    dist_chase = abs(50 - 8.0)
    dist_brl = abs(50 - 92.0)
    assert approach.interest == expected(
        approach, dist_chase, reliability(300, k=_APPROACH_PA_PRIOR)
    )
    assert contact.interest == expected(contact, dist_brl, reliability(90, k=_POWER_ATTEMPTS_PRIOR))
    # And explicitly not the stale wOBA-prior values.
    assert approach.interest != expected(approach, dist_chase, reliability(300))
    assert contact.interest != expected(
        contact, dist_brl, reliability(300, k=_POWER_ATTEMPTS_PRIOR)
    )  # was weighted by PA, not bbe


def test_contact_lead_falls_back_to_pa_when_barrels_table_has_no_row(padres_db) -> None:
    """A percentile row with no matching exitvelo_barrels row must not vanish."""
    from padres_analytics.detect.angles import _POWER_ATTEMPTS_PRIOR, reliability

    _setup(padres_db)
    _pct_and_barrels(padres_db, 1, "Down, Star", chase=None, brl=92.0, attempts=None)

    leads = scout(padres_db, 2026, as_of=date(2026, 6, 20))
    contact = next(x for x in leads if x.kind == "contact")
    assert (
        contact.interest
        == score_signal(
            contact.kind,
            contact.headline,
            tail_p=(50 - abs(50 - 92.0) * reliability(300, k=_POWER_ATTEMPTS_PRIOR)) / 100,
            search_space=1,
        ).score
    )


def test_prior_seasons_cannot_change_this_seasons_leads(padres_db) -> None:
    """One lead per player per kind, read from the season asked for."""
    _setup(padres_db)

    def snapshot() -> list[tuple]:
        return [(x.kind, x.subject, x.headline) for x in scout(padres_db, 2026)]

    before = snapshot()
    assert before
    padres_db.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, bip, ba, "
        "est_ba, slg, est_slg, woba, est_woba, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [1, "Down, Star", 2024, 600, 500, 0.25, 0.25, 0.4, 0.4, 0.420, 0.300, _NOW],
    )
    assert snapshot() == before
