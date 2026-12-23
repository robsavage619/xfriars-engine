"""Tests for the story-discovery engine + audited infographic renderer."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np

from padres_analytics.detect.angles import (
    REGRESSION_PA_PRIOR,
    Stat,
    StoryAngle,
    audit_angle,
    confidence_tier,
    discover,
    lead_gloss,
    regress,
    reliability,
)
from padres_analytics.detect.season_change import BARS, strongest_split
from padres_analytics.render.story_infographic import audit_rendered, compose

if TYPE_CHECKING:
    import duckdb

_NOW = datetime(2026, 6, 20, 0, 0, 0)


def _aux(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS team_rosters (player_id INTEGER, player_name VARCHAR)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_game_batting (player_id INTEGER, player_name VARCHAR, "
        "season INTEGER, game_date DATE, game_pk INTEGER, ab INTEGER, hits INTEGER, bb INTEGER, "
        "hbp INTEGER, source VARCHAR, ingested_at TIMESTAMP)"
    )


def _expected(
    c: duckdb.DuckDBPyConnection, pid: int, name: str, pa: int, w: float, x: float
) -> None:
    c.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, bip, ba, est_ba, "
        "slg, est_slg, woba, est_woba, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [pid, name, 2026, pa, pa - 30, 0.25, 0.25, 0.40, 0.40, w, x, _NOW],
    )


def _ev(c: duckdb.DuckDBPyConnection, pid: int, name: str, att: int, ev: float) -> None:
    c.execute(
        "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, attempts, "
        "avg_hit_speed, max_hit_speed, barrels, brl_percent, ingested_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [pid, name, 2026, att, ev, ev + 15, 12, 9.0, _NOW],
    )


def _pct(c: duckdb.DuckDBPyConnection, pid: int, name: str, **vals: float) -> None:
    cols = ["player_id", "player_name", "year", *vals.keys(), "ingested_at"]
    c.execute(
        f"INSERT INTO statcast_batter_percentile_ranks ({','.join(cols)}) "
        f"VALUES ({','.join('?' * len(cols))})",
        [pid, name, 2026, *vals.values(), _NOW],
    )


def _seed(conn: duckdb.DuckDBPyConnection) -> None:
    _aux(conn)
    for i in range(6):
        _expected(conn, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    # Padres: an unlucky core + a free-swinger + an elite-barrel bat.
    pad = [
        (1, "Machado, Manny", 296, 0.270, 0.330),  # big individual under-performer
        (2, "Bogaerts, Xander", 250, 0.285, 0.318),
        (3, "Merrill, Jackson", 150, 0.300, 0.312),
    ]
    for pid, name, pa, w, x in pad:
        conn.execute("INSERT INTO team_rosters VALUES (?, ?)", [pid, name])
        _expected(conn, pid, name, pa, w, x)
        _ev(conn, pid, name, 150, 90.0)
        for gd, (ab, h) in zip(("2026-06-15", "2026-06-17"), ((10, 1), (12, 5)), strict=True):
            conn.execute(
                "INSERT INTO player_game_batting (player_id, player_name, season, game_date, "
                "game_pk, ab, hits, bb, hbp, source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [pid, name, 2026, gd, 1, ab, h, 0, 0, "t", _NOW],
            )
    _pct(
        conn,
        1,
        "Machado, Manny",
        xwoba=70,
        hard_hit_percent=80,
        brl_percent=75,
        chase_percent=45,
        k_percent=44,
    )
    _pct(
        conn,
        2,
        "Bogaerts, Xander",
        xwoba=55,
        hard_hit_percent=30,
        brl_percent=40,
        chase_percent=8,
        k_percent=68,
    )  # 8th pct chase -> approach outlier
    _pct(
        conn,
        3,
        "Merrill, Jackson",
        xwoba=60,
        hard_hit_percent=92,
        brl_percent=95,
        chase_percent=40,
        k_percent=32,
    )  # 95th pct barrels -> power outlier


def test_reliability_and_regression() -> None:
    """The 220-PA prior weights observation and prior equally at the break-even."""
    assert reliability(REGRESSION_PA_PRIOR) == 0.5
    assert regress(0.400, REGRESSION_PA_PRIOR, 0.320) == (0.400 + 0.320) / 2
    assert confidence_tier(0.92) == "high"
    assert confidence_tier(0.50) == "moderate"
    assert confidence_tier(0.20) == "low"


def test_discover_surfaces_ranked_angles(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Multiple lenses fire, are ranked by interest, and carry direction + confidence."""
    _seed(padres_db)
    angles = discover(padres_db, 2026, as_of=date(2026, 6, 20))
    keys = {a.key for a in angles}
    assert "team_luck" in keys
    assert "player_luck" in keys  # Machado under-performing
    assert "approach_outlier" in keys  # Bogaerts 8th-pct chase
    assert "power_outlier" in keys  # Merrill 95th-pct barrels
    # sorted by interest descending
    assert [a.interest for a in angles] == sorted((a.interest for a in angles), reverse=True)
    # direction-aware: the under-performer is "owed up"
    pl = next(a for a in angles if a.key == "player_luck")
    assert pl.direction == "up"
    assert pl.title == "BETTER THAN THE LINE"


def test_approach_outlier_uses_the_swing_decision_prior_not_wobas(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Chase rate is a swing-decision stat and stabilizes far faster than wOBA.

    Scoring its reliability off the 220-PA wOBA prior understated confidence in
    every approach card. This pins the fix to the actual value rather than a
    loose "it went up" inequality — Bogaerts sits at 250 PA in _seed().
    """
    from padres_analytics.detect.angles import _APPROACH_PA_PRIOR, reliability

    _seed(padres_db)
    angles = discover(padres_db, 2026, as_of=date(2026, 6, 20))
    ao = next(a for a in angles if a.key == "approach_outlier")
    assert ao.reliability == reliability(250, k=_APPROACH_PA_PRIOR)
    assert ao.reliability != reliability(250)  # != the stale wOBA-prior value
    assert _APPROACH_PA_PRIOR < REGRESSION_PA_PRIOR
    assert "luck" not in ao.headline and "Pitchers" not in ao.thesis


def test_no_story_below_threshold(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A lineup performing at its expected level yields no luck story."""
    _aux(padres_db)
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    # Padres hitting exactly their expected line — nothing owed.
    for pid in (1, 2, 3):
        padres_db.execute("INSERT INTO team_rosters VALUES (?, ?)", [pid, f"P, {pid}"])
        _expected(padres_db, pid, f"P, {pid}", 300, 0.321, 0.321)
    angles = discover(padres_db, 2026, as_of=date(2026, 6, 20))
    assert not any(a.key in ("team_luck", "player_luck") for a in angles)


def test_cards_never_print_high_confidence(padres_db: duckdb.DuckDBPyConnection) -> None:
    """The label grades sample size, and a reader takes it as odds the claim is true."""
    _seed(padres_db)
    angle = discover(padres_db, 2026, as_of=date(2026, 6, 20))[0]
    assert "CONFIDENCE" not in compose(replace(angle, confidence="high"))
    assert "CONFIDENCE: LOW" in compose(replace(angle, confidence="low"))


def test_render_audit_passes_for_real_angle(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Every shown stat and headline number lands on the rendered card."""
    _seed(padres_db)
    angles = discover(padres_db, 2026, as_of=date(2026, 6, 20))
    for a in angles:
        assert not audit_angle(a), f"{a.key} self-audit: {audit_angle(a)}"
        svg = compose(a)
        assert svg.startswith("<svg") and svg.endswith("</svg>")
        problems = audit_rendered(a, svg)
        assert not problems, f"{a.key} render audit: {problems}"


def test_audit_catches_unbacked_headline_number(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A headline number not backed by any stat is flagged (the credibility guard)."""
    _seed(padres_db)
    angle = next(
        a for a in discover(padres_db, 2026, as_of=date(2026, 6, 20)) if a.key == "team_luck"
    )
    tampered = type(angle)(**{**angle.__dict__, "headline": "The bats are 999 points unlucky"})
    assert any("999" in v for v in audit_angle(tampered))


def test_render_audit_catches_dropped_stat(padres_db: duckdb.DuckDBPyConnection) -> None:
    """If a shown stat never reaches the SVG, the render audit flags it."""
    _seed(padres_db)
    angle = next(
        a for a in discover(padres_db, 2026, as_of=date(2026, 6, 20)) if a.key == "team_luck"
    )
    broken = type(angle)(**{**angle.__dict__, "panels": []})  # nothing drawn
    assert audit_rendered(broken, compose(broken))


def test_injured_players_are_not_featured(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A player on the IL (status != Active) is never surfaced as a current story."""
    padres_db.execute("DROP TABLE IF EXISTS team_rosters")
    padres_db.execute(
        "CREATE TABLE team_rosters (player_id INTEGER, player_name VARCHAR, status VARCHAR)"
    )
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    # An active star and an injured 95th-pct barrel bat.
    padres_db.execute("INSERT INTO team_rosters VALUES (1, 'Active Star', 'Active')")
    padres_db.execute("INSERT INTO team_rosters VALUES (2, 'Hurt Slugger', 'Injured 60-Day')")
    _expected(padres_db, 1, "Star, Active", 300, 0.300, 0.330)
    _expected(padres_db, 2, "Slugger, Hurt", 300, 0.300, 0.340)
    _ev(padres_db, 2, "Slugger, Hurt", 200, 92.0)
    _pct(padres_db, 2, "Slugger, Hurt", brl_percent=99, hard_hit_percent=99)

    subjects = {a.subject for a in discover(padres_db, 2026, as_of=date(2026, 6, 20))}
    assert not any("Hurt" in s or "Slugger" in s for s in subjects)


def _season(
    conn: duckdb.DuckDBPyConnection,
    pid: int,
    name: str,
    hits: list[int],
    *,
    walks: list[int] | None = None,
    start: date = date(2026, 4, 1),
) -> None:
    """One game a day from ``start``: four at-bats, plus any walks."""
    rows = [
        (pid, name, 2026, start + timedelta(days=i), 7000 + i, 4, h, w, 0, "t", _NOW)
        for i, (h, w) in enumerate(zip(hits, walks or [0] * len(hits), strict=True))
    ]
    conn.executemany(
        "INSERT INTO player_game_batting (player_id, player_name, season, game_date, "
        "game_pk, ab, hits, bb, hbp, source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )


def _change_store(conn: duckdb.DuckDBPyConnection) -> None:
    _aux(conn)
    for i in range(6):
        _expected(conn, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    conn.execute("INSERT INTO team_rosters VALUES (1, 'Tatis Jr., Fernando')")
    conn.execute("INSERT INTO team_rosters VALUES (2, 'Steady, Sam')")


_COLD, _HOT = [1, 1, 1, 0], [2, 2, 2, 1]  # .188 and .438 over four-game cycles


def test_change_names_the_hitter_whose_rate_moved(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Sixty cold games then forty-eight hot ones: right hitter, right sign, licensed (A1-1)."""
    _change_store(padres_db)
    _season(padres_db, 1, "Tatis Jr., Fernando", _COLD * 15 + _HOT * 12)
    _season(padres_db, 2, "Steady, Sam", [1, 2, 0, 1] * 27)
    chg = next(a for a in discover(padres_db, 2026, as_of=date(2026, 7, 18)) if a.key == "change")
    assert (chg.subject, chg.direction, chg.title) == ("Fernando Tatis Jr.", "up", "ON-BASE UP")
    assert chg.supports == ["change"]
    stats = {s.key: s.value for s in chg.stats}
    assert stats["chg_games"] == 48 and stats["chg_delta"] == 250
    assert "not proof he changed" in chg.thesis and "confidence" not in " ".join(
        s.label for s in chg.stats
    )
    assert any("not checked" in c for c in chg.caveats)  # no schedule on file
    assert chg.tail is not None and chg.tail <= 0.05
    assert not audit_angle(chg)


def test_change_reads_walks_and_keeps_them_apart_from_on_base(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Walks rise while hits fall as much: on-base barely moves and the walk rate is named."""
    _change_store(padres_db)
    hits, walks = [2, 1, 1, 2] * 15 + [1, 0, 1, 1] * 14, [0] * 60 + [1, 1, 0, 1] * 14
    _season(padres_db, 1, "Tatis Jr., Fernando", hits, walks=walks)
    chg = next(a for a in discover(padres_db, 2026, as_of=date(2026, 7, 26)) if a.key == "change")
    assert chg.title == "WALKS UP" and "walk rate is up 15.8 percentage points" in chg.headline
    assert not audit_angle(chg)


def test_change_stays_quiet_on_noise_thin_samples_and_old_stretches(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A 15-game burst, once 'high confidence', is what chance does somewhere on a roster."""
    _change_store(padres_db)
    _season(padres_db, 2, "Steady, Sam", [1, 2, 0, 1] * 15 + [0, 1, 0, 1] * 4 + [2, 2, 2, 1] * 4)
    assert not any(a.key == "change" for a in discover(padres_db, 2026, as_of=date(2026, 6, 23)))
    _season(padres_db, 1, "Tatis Jr., Fernando", _COLD * 15 + _HOT * 12)  # last game July 17
    late = discover(padres_db, 2026, as_of=date(2026, 8, 5))
    assert not any(a.key == "change" for a in late)


def test_discover_on_a_past_date_reads_no_later_game(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Asked about June 15, the answer is the one a store cut at June 15 gives (A5-16, A3-11)."""
    _change_store(padres_db)
    _expected(padres_db, 1, "Tatis Jr., Fernando", 400, 0.260, 0.350)  # season totals, undated
    _season(padres_db, 1, "Tatis Jr., Fernando", _HOT * 10 + _COLD * 20)
    asked = date(2026, 6, 15)
    whole = discover(padres_db, 2026, as_of=asked)
    assert not any(a.key == "player_luck" for a in whole)  # totals hold games after June 15
    assert any(a.key == "player_luck" for a in discover(padres_db, 2026, as_of=date(2026, 8, 1)))
    padres_db.execute("DELETE FROM player_game_batting WHERE game_date > ?", [asked])
    totals = ("player_luck", "team_luck")
    cut = [a for a in discover(padres_db, 2026, as_of=asked) if a.key not in totals]
    assert [(a.key, a.stats, a.caveats) for a in whole] == [
        (a.key, a.stats, a.caveats) for a in cut
    ]
    assert whole and all(s.value <= 76 for a in whole for s in a.stats if s.key == "chg_games")


def _last_season(conn: duckdb.DuckDBPyConnection, obp: float, *, league: int = 320) -> None:
    """Hitter 1's 2025 line at ``obp`` beside a league of .320 hitters."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INTEGER, season INTEGER, "
        "team_id INTEGER, pa INTEGER, ab INTEGER, bb INTEGER, so INTEGER, obp VARCHAR, "
        "slg VARCHAR)"
    )
    conn.execute(
        "INSERT INTO player_season_batting SELECT 1000 + i, 2025, 135, 400, 360, 34, 88, '.320', "
        "'.400' FROM range(?) t(i)",
        [league],
    )
    conn.execute(
        "INSERT INTO player_season_batting VALUES (1, 2025, 135, 600, 540, 51, 132, ?, '.400')",
        [f"{obp:.3f}"],
    )


def test_last_season_makes_a_change_visible_sooner(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A .250 hitter turns .469 for 40 games: too few games to tell from his season alone (A1-1)."""
    _change_store(padres_db)
    _season(padres_db, 1, "Tatis Jr., Fernando", [1, 1, 1, 1] * 9 + [2, 2, 2, 1, 2, 2, 2, 2] * 5)
    _season(padres_db, 2, "Steady, Sam", [1, 2, 0, 1] * 19)
    asked = date(2026, 6, 15)
    assert not [a for a in discover(padres_db, 2026, as_of=asked) if a.key == "change"]
    _last_season(padres_db, 0.260)
    chg = next(a for a in discover(padres_db, 2026, as_of=asked) if a.key == "change")
    assert (chg.subject_id, chg.direction, chg.title) == (1, "up", "ON-BASE UP")
    assert any("well up on last season is named by mistake more often" in c for c in chg.caveats)
    assert not audit_angle(chg)


def test_better_than_last_season_all_year_is_not_a_change(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The gap inside the season must stand by itself, whatever last season says."""
    _change_store(padres_db)
    _season(padres_db, 1, "Tatis Jr., Fernando", [2, 1, 2, 2, 1, 2, 2, 2] * 16)
    _last_season(padres_db, 0.250)
    assert not [a for a in discover(padres_db, 2026, as_of=date(2026, 8, 8)) if a.key == "change"]


def test_past_the_measured_range_the_chance_is_a_ceiling(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Nobody measured how often luck makes a gap that large, so no exact figure is printed."""
    _change_store(padres_db)
    _season(padres_db, 1, "Tatis Jr., Fernando", [1, 0, 1, 1] * 15 + [3, 2, 3, 2] * 15)
    chg = next(a for a in discover(padres_db, 2026, as_of=date(2026, 7, 29)) if a.key == "change")
    assert any("a gap this large under 2% of the time" in c for c in chg.caveats)


def test_a_one_club_file_is_not_a_league(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Some seasons hold only the Padres; their average must not stand in for the league's."""
    from padres_analytics.detect.season_change import known_before

    _aux(padres_db)
    _last_season(padres_db, 0.400, league=40)
    assert known_before(padres_db, 1, 2026) == {}
    padres_db.execute("DELETE FROM player_season_batting")
    _last_season(padres_db, 0.400)
    worth, rate = known_before(padres_db, 1, 2026)["on_base"]
    rookie_worth, rookie_rate = known_before(padres_db, 77, 2026)["on_base"]
    assert 0.320 < rate < 0.400 and worth > rookie_worth > 200
    assert abs(rookie_rate - 0.320) < 0.001


def test_the_season_bar_already_pays_for_the_search() -> None:
    """Shuffled club-seasons looked at through the year rarely clear it; the old rule nearly always
    did (936 of 1,000)."""
    rng = np.random.default_rng(4)
    fired = 0
    for _ in range(30):
        club = [rng.binomial(4, p, 150) for p in rng.normal(0.32, 0.03, 11)]
        pa = np.full(150, 4.0)
        fired += any(
            (hit := strongest_split(x[:n].astype(float), pa[:n], 100, 150, None)) is not None
            and abs(hit[1]) >= BARS["on_base"]
            for x in club
            for n in range(65, 151, 3)
        )
    assert fired <= 3


def _pitching(
    conn: duckdb.DuckDBPyConnection,
    pid: int,
    name: str,
    *,
    ip: str,
    era: str,
    so: int,
    bb: int,
    hr: int,
    hbp: int,
    tbf: int,
) -> None:
    """Insert a pitcher-season row (creating the ingest-made table on first use)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_pitching (player_id INTEGER, "
        "player_name VARCHAR, season INTEGER, team_id INTEGER, so INTEGER, bb INTEGER, "
        "hr INTEGER, hbp INTEGER, tbf INTEGER, ip VARCHAR, era VARCHAR)"
    )
    conn.execute(
        "INSERT INTO player_season_pitching (player_id, player_name, season, team_id, so, bb, "
        "hr, hbp, tbf, ip, era) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [pid, name, 2026, 135, so, bb, hr, hbp, tbf, ip, era],
    )


def _fip_const(conn: duckdb.DuckDBPyConnection, const: float = 3.10) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS league_pitching_constants (season INTEGER, fip_const DOUBLE, "
        "lg_era DOUBLE, lg_ip DOUBLE)"
    )
    conn.execute(
        "INSERT INTO league_pitching_constants (season, fip_const, lg_era, lg_ip) VALUES (?,?,?,?)",
        [2026, const, 4.20, 20000.0],
    )


def test_pitcher_luck_surfaces_the_widest_era_fip_gap(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """An ace ERA hiding bad peripherals beats a smaller gap, with direction + audit."""
    _aux(padres_db)
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    _fip_const(padres_db)
    padres_db.execute("INSERT INTO team_rosters VALUES (10, 'Lucky, Lou')")
    padres_db.execute("INSERT INTO team_rosters VALUES (11, 'Solid, Sid')")
    # Lou: shiny 1.50 ERA but weak peripherals -> high FIP -> big lucky gap.
    _pitching(
        padres_db, 10, "Lucky, Lou", ip="40.0", era="1.50", so=25, bb=22, hr=6, hbp=3, tbf=170
    )
    # Sid: 3.20 ERA matching a ~3.2 FIP -> negligible gap.
    _pitching(
        padres_db, 11, "Solid, Sid", ip="40.0", era="3.20", so=40, bb=12, hr=4, hbp=2, tbf=165
    )

    angles = discover(padres_db, 2026, as_of=date(2026, 6, 25))
    pit = next((a for a in angles if a.key == "pitcher_luck"), None)
    assert pit is not None
    assert "Lou" in pit.subject  # the wider gap wins
    assert pit.direction == "down"  # ERA outrunning FIP = lucky
    assert pit.title == "OUTRUNNING THE ARM"
    assert not audit_angle(pit)


def test_pitcher_luck_needs_innings_and_a_constant(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Below the IP floor, or with no league constant, no pitcher story fires."""
    _aux(padres_db)
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    padres_db.execute("INSERT INTO team_rosters VALUES (10, 'Tiny, Tim')")
    # A huge gap but only 10 IP — below the 30 IP floor.
    _pitching(padres_db, 10, "Tiny, Tim", ip="10.0", era="9.00", so=4, bb=10, hr=4, hbp=2, tbf=70)
    # No league_pitching_constants row yet -> detector must no-op, not crash.
    assert not any(
        a.key == "pitcher_luck" for a in discover(padres_db, 2026, as_of=date(2026, 6, 25))
    )
    _fip_const(padres_db)  # now a constant exists, but IP still too low
    assert not any(
        a.key == "pitcher_luck" for a in discover(padres_db, 2026, as_of=date(2026, 6, 25))
    )


_LC_START = date(2026, 3, 30)
_PRIOR = ("2026-05-01", "2026-05-25")
_RECENT = ("2026-05-26", "2026-06-19")


def _league_window(
    conn: duckdb.DuckDBPyConnection, pid: int, window: str, ab: int, hits: int
) -> None:
    """Insert one league-cohort window row (creating the ingest table on first use)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS league_window_batting (season INTEGER, window_label VARCHAR, "
        "start_date DATE, end_date DATE, player_id INTEGER, player_name VARCHAR, ab INTEGER, "
        "hits INTEGER, bb INTEGER, hbp INTEGER, pa INTEGER)"
    )
    start, end = _PRIOR if window == "prior" else _RECENT
    conn.execute(
        "INSERT INTO league_window_batting (season, window_label, start_date, end_date, player_id, "
        "player_name, ab, hits, bb, hbp, pa) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [2026, window, start, end, pid, f"Lg {pid}", ab, hits, 0, 0, ab],
    )


def _subject_games(
    conn: duckdb.DuckDBPyConnection, pid: int, window: str, ab: int, hits: int
) -> None:
    """Insert the subject's games inside a window's date bounds (one game per row)."""
    start, _ = _PRIOR if window == "prior" else _RECENT
    day = int(start[-2:])
    month = start[5:7]
    conn.execute(
        "INSERT INTO player_game_batting (player_id, player_name, season, game_date, game_pk, ab, "
        "hits, bb, hbp, source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [pid, "Subject, Sam", 2026, f"2026-{month}-{day:02d}", 1, ab, hits, 0, 0, "t", _NOW],
    )


def test_league_control_isolates_a_player_from_league_drift(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A Padre collapsing while the league holds steady surfaces, controlled and audited."""
    _aux(padres_db)
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    # Non-Padres cohort: ~flat league with a little spread (prior ~.300, recent ~.305).
    for i in range(30):
        _league_window(padres_db, 1000 + i, "prior", 100, 30)
        _league_window(padres_db, 1000 + i, "recent", 100, 28 + (i % 9))  # mean ~.32, real spread
    # The Padre: hot through May 25, then cold, by enough to clear the season-wide bar.
    padres_db.execute("INSERT INTO team_rosters VALUES (1, 'Subject, Sam')")
    _season(padres_db, 1, "Subject, Sam", _HOT * 14 + _COLD * 12, start=_LC_START)

    angles = discover(padres_db, 2026, as_of=date(2026, 7, 11))
    lc = next((a for a in angles if a.key == "league_control"), None)
    assert lc is not None
    assert "Sam" in lc.subject
    assert lc.direction == "down"
    assert not audit_angle(lc)
    # the controlled (residual) change is reported, distinct from the raw change
    assert any(s.key == "lc_residual" for s in lc.stats)
    assert "it's him" not in lc.thesis and "not checked" in lc.thesis


def test_league_control_ignores_a_window_gap_that_chance_produces(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """120 points between two fixed windows used to read as "it's him" (A5-02)."""
    _aux(padres_db)
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    for i in range(30):
        _league_window(padres_db, 1000 + i, "prior", 100, 30)
        _league_window(padres_db, 1000 + i, "recent", 100, 28 + (i % 9))
    padres_db.execute("INSERT INTO team_rosters VALUES (1, 'Subject, Sam')")
    _season(
        padres_db, 1, "Subject, Sam", [1, 2, 1, 1] * 14 + [1, 1, 0, 1] * 7, start=date(2026, 3, 30)
    )
    found = discover(padres_db, 2026, as_of=date(2026, 6, 25))
    assert not any(a.key == "league_control" for a in found)


def test_league_control_noops_without_cohort(padres_db: duckdb.DuckDBPyConnection) -> None:
    """With no league_window_batting cohort, the detector must no-op, not crash."""
    _aux(padres_db)
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    padres_db.execute("INSERT INTO team_rosters VALUES (1, 'Subject, Sam')")
    for _ in range(6):
        _subject_games(padres_db, 1, "prior", 10, 5)
        _subject_games(padres_db, 1, "recent", 10, 2)
    assert not any(
        a.key == "league_control" for a in discover(padres_db, 2026, as_of=date(2026, 6, 25))
    )


def _bbe(conn: duckdb.DuckDBPyConnection, pid: int, name: str, woba_seq: list[float]) -> None:
    """Batted balls in order, two a game from April 1 (xwOBA on contact)."""
    for i, w in enumerate(woba_seq):
        conn.execute(
            "INSERT INTO statcast_batted_balls (player_id, player_name, season, game_type, "
            "game_date, game_pk, at_bat_number, pitch_number, estimated_woba) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            [pid, name, 2026, "R", date(2026, 4, 1) + timedelta(days=i // 2), i // 2, i, 1, w],
        )


def test_contact_change_fires_on_a_real_quality_shift(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Weak contact turning loud surfaces, licensed as a change and nothing more."""
    _aux(padres_db)
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    padres_db.execute("INSERT INTO team_rosters VALUES (1, 'Tatis Jr., Fernando')")
    _bbe(padres_db, 1, "Tatis Jr., Fernando", [0.05, 0.45] * 50 + [0.25, 0.75] * 60)

    angles = discover(padres_db, 2026, as_of=date(2026, 7, 20))
    cc = next((a for a in angles if a.key == "contact_change"), None)
    assert cc is not None
    assert cc.direction == "up" and cc.supports == ["change"]
    assert cc.title == "BETTER CONTACT"
    assert not audit_angle(cc)


def test_contact_change_rejects_flat_and_thin_samples(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Steady contact, and too few batted balls, both yield no contact-change story."""
    _aux(padres_db)
    for i in range(6):
        _expected(padres_db, 900 + i, f"League, G{i}", 300, 0.320, 0.322)
    padres_db.execute("INSERT INTO team_rosters VALUES (1, 'Flat, Fred')")
    padres_db.execute("INSERT INTO team_rosters VALUES (2, 'Thin, Theo')")
    _bbe(padres_db, 1, "Flat, Fred", [0.25, 0.35] * 50)  # 100 BBE, no shift
    _bbe(padres_db, 2, "Thin, Theo", [0.10, 0.60] * 20)  # 40 BBE total — below 2 windows

    assert not any(
        a.key == "contact_change" for a in discover(padres_db, 2026, as_of=date(2026, 6, 25))
    )


def test_lead_gloss_translates_the_headline_stat() -> None:
    """A card's lead jargon stat gets a plain-language gloss; ungloss-able -> None."""
    angle = StoryAngle(
        key="pitcher_luck",
        subject="Wandy Peralta",
        title="OUTRUNNING THE ARM",
        headline="Peralta's 1.96 ERA outruns a 4.49 FIP.",
        thesis="t",
        direction="down",
        effect=2.5,
        reliability=0.4,
        interest=1.0,
        confidence="low",
        as_of=date(2026, 6, 20),
        subject_id=10,
        stats=[
            Stat("pit_era", 1.96, "count", "ERA", 100),
            Stat("pit_fip", 4.49, "count", "FIP", 100),
        ],
    )
    gloss = lead_gloss(angle)
    assert gloss is not None and gloss.startswith("ERA is")  # first glossable stat wins
    # the gloss lands on the card (wrapped across lines, so check a one-line fragment)
    assert "earned runs a pitcher allows" in compose(angle)

    bare = type(angle)(**{**angle.__dict__, "stats": [Stat("x", 1, "count", "x", 0)]})
    assert lead_gloss(bare) is None


def test_approach_and_power_and_league_control_cards_get_a_gloss(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """These three families had no entry in _STAT_GLOSS_SLUG at all.

    lead_gloss() returning None isn't cosmetic — caption.first_reply() is gated
    entirely on it, so a missing entry means no first-reply tweet (the
    methodology link + accessibility gloss) for that whole detector family.
    """
    _seed(padres_db)
    angles = discover(padres_db, 2026, as_of=date(2026, 6, 20))
    ao = next(a for a in angles if a.key == "approach_outlier")
    po = next(a for a in angles if a.key == "power_outlier")
    ao_gloss, po_gloss = lead_gloss(ao), lead_gloss(po)
    assert ao_gloss is not None and "chase" in ao_gloss.lower()
    assert po_gloss is not None and "barrel" in po_gloss.lower()

    league_control_angle = StoryAngle(
        key="league_control",
        subject="Gavin Sheets",
        title="NOT THE LEAGUE — HIM",
        headline="h",
        thesis="t",
        direction="up",
        effect=1.0,
        reliability=0.9,
        interest=1.0,
        confidence="high",
        as_of=date(2026, 6, 20),
        stats=[Stat("lc_residual", 40, "pts", "points net of league drift", 60)],
    )
    gloss = lead_gloss(league_control_angle)
    assert gloss is not None and "on-base" in gloss.lower()


def _stale_season(conn: duckdb.DuckDBPyConnection, year: int = 2024) -> None:
    """Prior-season rows that disagree with the current season as loudly as possible."""
    rows = [(1, "Machado, Manny", 0.420, 0.300), (2, "Bogaerts, Xander", 0.200, 0.380)]
    rows += [(900 + i, f"League, G{i}", 0.250, 0.400) for i in range(6)]
    for pid, name, w, x in rows:
        conn.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, bip, ba, "
            "est_ba, slg, est_slg, woba, est_woba, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [pid, name, year, 600, 500, 0.25, 0.25, 0.40, 0.40, w, x, _NOW],
        )
        conn.execute(
            "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, "
            "attempts, avg_hit_speed, max_hit_speed, barrels, brl_percent, ingested_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            [pid, name, year, 400, 99.0, 115.0, 40, 20.0, _NOW],
        )


def test_prior_seasons_cannot_change_this_seasons_stories(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The Statcast tables hold every season; a story must read only its own."""
    _seed(padres_db)

    def snapshot() -> list[tuple]:
        return [
            (a.key, a.subject, a.headline, a.interest, [(s.key, s.value) for s in a.stats])
            for a in discover(padres_db, 2026, as_of=date(2026, 6, 20))
        ]

    before = snapshot()
    assert before
    _stale_season(padres_db)
    assert snapshot() == before


def test_every_statcast_season_query_names_the_year() -> None:
    """A query on a season-keyed table with no year filter pools every season."""
    import re
    from pathlib import Path

    import padres_analytics.detect as detect

    tables = (
        "statcast_batting_expected|statcast_batter_exitvelo_barrels"
        "|statcast_batter_percentile_ranks|statcast_sprint_speed"
    )
    unscoped: list[str] = []
    for path in sorted(Path(detect.__file__).parent.rglob("*.py")):
        src = path.read_text()
        for m in re.finditer(rf"(?:FROM|JOIN)\s+({tables})\b", src):
            end = src.find(").fetch", m.start())
            if "year" not in src[m.start() : end if end != -1 else m.start() + 600]:
                unscoped.append(f"{path.name}:{src.count(chr(10), 0, m.start()) + 1}")
    assert not unscoped, f"season-keyed queries with no year filter: {unscoped}"
