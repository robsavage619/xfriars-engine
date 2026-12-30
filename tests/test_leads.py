"""Tests for the leads scout."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import TYPE_CHECKING

from padres_analytics.detect.interest import score_signal
from padres_analytics.detect.leads import SCOUT_KINDS, _flags, digest, scout

if TYPE_CHECKING:
    import duckdb

_NOW = datetime(2026, 6, 20)


def _put(
    conn: duckdb.DuckDBPyConnection,
    pid: int,
    season: int,
    pa: int,
    ops: str,
    *,
    ab: int | None = None,
    obp: str | None = None,
    slg: str | None = None,
) -> None:
    half = f"{float(ops) / 2:.3f}"
    conn.execute(
        "INSERT INTO player_season_batting VALUES (?,?,?,?,?,?,?,?)",
        [pid, season, pa, ops, pa if ab is None else ab, obp or half, slg or half, _NOW],
    )


def _setup(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS team_rosters "
        "(player_id INTEGER, player_name VARCHAR, status VARCHAR)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INTEGER, season INTEGER, "
        "pa INTEGER, ops VARCHAR, ab INTEGER, obp VARCHAR, slg VARCHAR, ingested_at TIMESTAMP)"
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
        _put(conn, 1, s, 300, ops)


def test_scout_surfaces_active_player_leads(padres_db) -> None:
    _setup(padres_db)
    leads = scout(padres_db, 2026, as_of=date(2026, 6, 20))
    subjects = {x.subject for x in leads}
    assert "Down" in subjects  # the active down-year star
    assert "Guy" not in subjects  # injured -> never a lead
    # His down year and his luck gap are two claims, each readable and dismissable.
    down = [x for x in leads if x.subject == "Down"]
    assert len(down) == 2
    text = " ".join(x.headline for x in down)
    assert "pts wOBA vs expected" in text and "below his" in text
    # ranked by interest descending (one subject here, so turns do not reorder)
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

    leads = _flags(padres_db, 2026)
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

    leads = _flags(padres_db, 2026)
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


def _history(conn, pid: int, name: str, by_year: dict[int, tuple[float, float]]) -> None:
    """Insert (whiff, sprint speed) percentiles for one player, one row per season."""
    for year, (whiff, sprint) in by_year.items():
        conn.execute(
            "INSERT INTO statcast_batter_percentile_ranks (player_id, player_name, year, "
            "whiff_percent, sprint_speed, ingested_at) VALUES (?,?,?,?,?,?)",
            [pid, name, year, whiff, sprint, _NOW],
        )


def test_mover_lead_is_about_change_not_standing(padres_db) -> None:
    """Elite and unchanged is not a lead; ordinary and transformed is."""
    _setup(padres_db)
    # League history: 40 hitters who drift a few points a year, to size "normal".
    for i in range(40):
        a, b, c = 30 + i, 30 + i + (i % 5) - 2, 30 + i + (i % 3) - 1
        _history(padres_db, 500 + i, f"League, P{i}", {2023: (a, a), 2024: (b, b), 2025: (c, c)})
    # The Padre: whiff rate collapses from his norm; sprint speed elite as ever.
    _history(padres_db, 1, "Down, Star", {2024: (80, 96), 2025: (82, 97), 2026: (40, 96)})

    flags = _flags(padres_db, 2026)
    # Every kind the scout emits must be one the Board files under the scout lane.
    assert {x.kind for x in flags} <= SCOUT_KINDS
    movers = [x for x in flags if x.kind == "mover"]
    assert len(movers) == 1
    assert "whiff rate percentile 81 to 40" in movers[0].headline
    assert "sprint speed" not in movers[0].headline
    assert 0.0 < movers[0].interest <= 1.0


def test_a_percentile_that_runs_backwards_is_not_a_player_who_changed(padres_db) -> None:
    """Savant turned swing length's percentile around in 2026; no hitter's swing had."""
    _setup(padres_db)
    for i in range(40):
        a, b = 10 + 2 * i, 10 + 2 * i + (i % 5) - 2
        _history(padres_db, 500 + i, f"League, P{i}", {2023: (a, a), 2024: (b, b), 2025: (a, a)})
        padres_db.execute(
            "INSERT INTO statcast_batter_percentile_ranks (player_id, player_name, year, "
            "whiff_percent, sprint_speed, ingested_at) VALUES (?,?,2026,?,?,?)",
            [500 + i, f"League, P{i}", 100 - a, a, _NOW],
        )
    _history(padres_db, 1, "Same, Guy", {2024: (15, 50), 2025: (15, 50), 2026: (85, 50)})

    assert [x for x in _flags(padres_db, 2026) if x.kind == "mover"] == []


def test_chase_is_not_compared_across_the_2026_zone(padres_db) -> None:
    """The strike zone itself changed in 2026, so a new chase percentile is not his doing."""
    _setup(padres_db)
    for i in range(40):
        for year, x in ((2023, 30 + i), (2024, 30 + i + i % 5 - 2), (2025, 30 + i)):
            padres_db.execute(
                "INSERT INTO statcast_batter_percentile_ranks (player_id, player_name, year, "
                "chase_percent, ingested_at) VALUES (?,?,?,?,?)",
                [500 + i, f"League, P{i}", year, x, _NOW],
            )
    for year, x in ((2024, 80), (2025, 80), (2026, 40)):
        padres_db.execute(
            "INSERT INTO statcast_batter_percentile_ranks (player_id, player_name, year, "
            "chase_percent, ingested_at) VALUES (1,'Down, Star',?,?,?)",
            [year, x, _NOW],
        )

    assert [x for x in _flags(padres_db, 2026) if x.kind == "mover"] == []


def _candidate(
    conn,
    cid: str,
    subject: str,
    facts: dict,
    *,
    score: float = 0.9,
    status: str = "new",
    day: int = 1,
    headline: str = "",
) -> None:
    conn.execute(
        "INSERT INTO stat_candidates (candidate_id, detector, subject, as_of, payload_kind, "
        "facts_json, provenance_json, coverage_window, claim_scope, novelty_score, status, "
        "ingested_at) VALUES (?, 'd', ?, ?, 'dataset', ?, '[]', 'w', 's', ?, ?, ?)",
        [
            cid,
            subject,
            date(2026, 6, day),
            json.dumps({"headline": headline or cid, "title": subject, "facts": facts}),
            score,
            status,
            datetime(2026, 6, day),
        ],
    )


def test_scout_reads_open_current_season_candidates(padres_db) -> None:
    _setup(padres_db)
    star = {"padre_player_id": 1, "metric_year": 2026}
    _candidate(padres_db, "old", "claim", star, day=1)
    _candidate(padres_db, "current", "claim", star, day=2, score=0.99, headline="Star has 213")
    _candidate(padres_db, "team", "SDP|race", {"season": 2026}, score=0.5)
    # A moved-back figure revives the older row; the newer one is superseded.
    _candidate(padres_db, "revived", "back", {}, day=1, score=0.4)
    _candidate(padres_db, "undone", "back", {}, day=2, status="superseded")
    # None of these may surface.
    _candidate(padres_db, "was-open", "gone", {}, day=1)
    _candidate(padres_db, "turned-down", "gone", {}, day=2, status="rejected")
    _candidate(padres_db, "replaced", "x", {}, status="superseded")
    _candidate(padres_db, "last-year", "y", {"season": 2025})
    _candidate(padres_db, "injured-id", "z", {"player_id": 2})
    _candidate(padres_db, "injured-key", "SDP|career_hr|000002|2026", {})
    _candidate(padres_db, "injured-name", "w", {"lead_player": "Hurt, Guy"})
    _candidate(padres_db, "departed", "v", {"player_name": "Gone Player"})

    leads = scout(padres_db, 2026, as_of=date(2026, 6, 2))

    top = leads[0]
    assert (top.subject, top.kind, top.headline, top.interest) == (
        "Down",
        "engine",
        "Star has 213",
        0.99,
    )
    assert "candidate current" in top.explore
    # the scout's own flag is its own claim, not text hidden inside this one
    assert any(x.subject == "Down" and "pts wOBA vs expected" in x.headline for x in leads[1:])
    assert "Also" not in top.explore
    assert [x.headline for x in leads if x.kind == "engine"] == ["Star has 213", "team", "revived"]
    assert {x.kind for x in leads} <= SCOUT_KINDS


def test_scout_drops_claims_older_than_the_data(padres_db) -> None:
    _setup(padres_db)
    _candidate(padres_db, "stale", "SDP|race", {"season": 2026}, day=1)

    leads = scout(padres_db, 2026, as_of=date(2026, 6, 20))

    assert not [x for x in leads if x.kind == "engine"]


def test_a_replay_never_reads_a_claim_dated_after_it(padres_db) -> None:
    _setup(padres_db)
    _candidate(padres_db, "then", "SDP|race", {"season": 2026}, day=5)
    _candidate(padres_db, "later", "SDP|race", {"season": 2026}, day=20)

    leads = scout(padres_db, 2026, as_of=date(2026, 6, 6))

    assert [x.headline for x in leads if x.kind == "engine"] == ["then"]


def test_a_traded_players_current_ops_is_his_whole_season(padres_db) -> None:
    from padres_analytics.detect.leads import _ops_career

    _setup(padres_db)
    # 2026 split across two clubs: 100 PA at .600 and 300 PA at .800 -> .750 over the season
    padres_db.execute("DELETE FROM player_season_batting WHERE season = 2026")
    for pa, ops in ((100, ".600"), (300, ".800")):
        _put(padres_db, 1, 2026, pa, ops)
    cur, career = _ops_career(padres_db, 1, 2026) or (0.0, 0.0)
    assert round(cur, 3) == 0.750 and round(career, 3) == 0.815


def test_a_traded_player_counts_once_in_the_league_ops_spread(padres_db) -> None:
    from padres_analytics.detect.leads import _league_spreads

    _setup(padres_db)
    padres_db.execute("DELETE FROM player_season_batting")
    for pid, rows in {
        10: ((2025, 400, ".800"), (2026, 400, ".900")),  # +.100 vs career
        11: ((2025, 400, ".700"), (2026, 300, ".700"), (2026, 300, ".800")),  # +.050, two stints
    }.items():
        for season, pa, ops in rows:
            _put(padres_db, pid, season, pa, ops)
    _, spread = _league_spreads(padres_db, 2026)
    assert round(spread, 4) == 0.025  # pstdev of [.100, .050], not of three rows


def test_a_traded_players_slg_is_weighted_by_at_bats_not_plate_appearances(padres_db) -> None:
    from padres_analytics.detect.leads import _ops_career

    _setup(padres_db)
    padres_db.execute("DELETE FROM player_season_batting WHERE season = 2026")
    # OBP over 700 PA is .3429 and SLG over 600 AB is .4583: .801, where weighting the
    # stints' OPS by PA alone gives .807
    _put(padres_db, 1, 2026, 600, ".850", ab=500, obp=".350", slg=".500")
    _put(padres_db, 1, 2026, 100, ".550", ab=100, obp=".300", slg=".250")
    cur, _ = _ops_career(padres_db, 1, 2026) or (0.0, 0.0)
    assert round(cur, 3) == 0.801
