"""Phase 3 tests: crossjoin + milestones detectors."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

# ── helpers ───────────────────────────────────────────────────────────────────


def _build_hist(hist: duckdb.DuckDBPyConnection) -> None:
    """Create and populate the hist tables needed for phase 3 detectors."""

    hist.execute("""
        CREATE TABLE spotrac_player_contracts (
            season     INTEGER NOT NULL,
            team_bref  VARCHAR NOT NULL,
            player_id  INTEGER,
            cap_hit    DOUBLE NOT NULL
        )
    """)

    # 5 teams; SDP = $200M with 47.1 WAR => $4.25M/WAR
    hist.executemany(
        "INSERT INTO spotrac_player_contracts VALUES (?, ?, ?, ?)",
        [
            (2025, "SDP", 1, 200_000_000.0),
            (2025, "NYM", 2, 320_000_000.0),
            (2025, "LAD", 3, 315_000_000.0),
            (2025, "MIA", 4, 80_000_000.0),
            (2025, "TBR", 5, 90_000_000.0),
        ],
    )

    hist.execute("""
        CREATE TABLE bwar_player_seasons (
            mlb_id      INTEGER NOT NULL,
            name_common VARCHAR NOT NULL,
            year_id     INTEGER NOT NULL,
            team_id     VARCHAR NOT NULL,
            war         DOUBLE NOT NULL
        )
    """)

    # WAR for the payroll teams (positive only)
    hist.executemany(
        "INSERT INTO bwar_player_seasons VALUES (?, ?, ?, ?, ?)",
        [
            # SDP 2025: 47.1 WAR total
            (1001, "Player A", 2025, "SDP", 5.0),
            (1002, "Player B", 2025, "SDP", 4.0),
            (1003, "Player C", 2025, "SDP", 38.1),
            # NYM 2025: very little WAR
            (2001, "NYM Player", 2025, "NYM", 48.4),
            # LAD 2025
            (3001, "LAD Player", 2025, "LAD", 51.0),
            # MIA 2025: efficient
            (4001, "MIA Player", 2025, "MIA", 70.0),
            # TBR 2025: efficient
            (5001, "TBR Player", 2025, "TBR", 50.0),
            # Franchise WAR for milestones — SDP all-time
            (592518, "Manny Machado", 2019, "SDP", 6.0),
            (592518, "Manny Machado", 2020, "SDP", 1.0),
            (592518, "Manny Machado", 2021, "SDP", 5.0),
            (592518, "Manny Machado", 2022, "SDP", 6.0),
            (592518, "Manny Machado", 2023, "SDP", 5.5),
            (592518, "Manny Machado", 2024, "SDP", 2.5),
            (592518, "Manny Machado", 2026, "SDP", 1.0),
            (665487, "Fernando Tatis Jr.", 2019, "SDP", 7.0),
            (665487, "Fernando Tatis Jr.", 2021, "SDP", 6.0),
            (665487, "Fernando Tatis Jr.", 2023, "SDP", 5.0),
            (665487, "Fernando Tatis Jr.", 2024, "SDP", 4.0),
            (665487, "Fernando Tatis Jr.", 2026, "SDP", 1.0),
            # Older franchise legends (not active 2026)
            (100001, "Tony Gwynn", 1982, "SDP", 69.2),
            (100002, "Dave Winfield", 1977, "SDP", 32.0),
        ],
    )

    hist.execute("ALTER TABLE bwar_player_seasons ADD COLUMN war_rep DOUBLE DEFAULT 1.0")

    hist.execute("""
        CREATE TABLE trade_movements (
            player_id    INTEGER NOT NULL,
            date         DATE NOT NULL,
            from_team_id INTEGER,
            to_team_id   INTEGER
        )
    """)

    # Preller era: acquired one good player, surrendered one
    hist.executemany(
        "INSERT INTO trade_movements VALUES (?, ?, ?, ?)",
        [
            (592518, "2019-02-19", None, 135),  # Machado acquired
            (1001, "2015-06-15", 135, 109),  # surrendered under Preller
        ],
    )

    hist.execute("""
        CREATE TABLE team_regime_assignments (
            bref_code VARCHAR NOT NULL,
            season    INTEGER NOT NULL,
            gm        VARCHAR NOT NULL
        )
    """)

    for yr in range(2014, 2027):
        hist.execute(
            "INSERT INTO team_regime_assignments VALUES (?, ?, ?)",
            ["SDP", yr, "A.J. Preller"],
        )


@pytest.fixture()
def hist_conn(
    padres_db: duckdb.DuckDBPyConnection,
    tmp_path,
) -> duckdb.DuckDBPyConnection:
    """padres.db with a minimal hist database for phase 3 detectors."""
    hist_path = tmp_path / "hist3.db"
    hist = duckdb.connect(str(hist_path))
    _build_hist(hist)
    hist.close()
    padres_db.execute(f"ATTACH '{hist_path}' AS hist (READ_ONLY)")
    return padres_db


# ── DollarPerWarDetector ──────────────────────────────────────────────────────


def test_dollar_per_war_emits_sdp(hist_conn: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.detect.crossjoin import DollarPerWarDetector

    det = DollarPerWarDetector()
    # as_of 2026 → season 2025
    candidates = det.run(hist_conn, date(2026, 6, 9))

    assert len(candidates) == 1
    c = candidates[0]
    assert c.detector == "dollar_per_war"
    assert c.payload_kind == "dataset"
    f = c.facts_json["facts"]
    assert f["season"] == 2025
    assert f["sd_eff_rank"] >= 1
    assert f["sd_payroll_m"] == pytest.approx(200.0, abs=1.0)
    assert f["sd_war"] == pytest.approx(47.1, abs=0.5)
    assert c.subject is not None and "SDP" in c.subject
    assert c.novelty_score > 0.5


def test_dollar_per_war_no_data_returns_empty(
    padres_db: duckdb.DuckDBPyConnection, tmp_path
) -> None:
    from padres_analytics.detect.crossjoin import DollarPerWarDetector

    hist_path = tmp_path / "empty_hist.db"
    hist = duckdb.connect(str(hist_path))
    hist.execute("""
        CREATE TABLE spotrac_player_contracts
        (season INT, team_bref VARCHAR, player_id INT, cap_hit DOUBLE)
    """)
    hist.execute("""
        CREATE TABLE bwar_player_seasons
        (mlb_id INT, name_common VARCHAR, year_id INT, team_id VARCHAR, war DOUBLE)
    """)
    hist.close()
    padres_db.execute(f"ATTACH '{hist_path}' AS hist (READ_ONLY)")

    det = DollarPerWarDetector()
    result = det.run(padres_db, date(2026, 6, 9))
    assert result == []


def test_dollar_per_war_counts_the_athletics_under_both_codes(
    padres_db: duckdb.DuckDBPyConnection, tmp_path
) -> None:
    from padres_analytics.detect.crossjoin import DollarPerWarDetector

    hist_path = tmp_path / "hist.db"
    hist = duckdb.connect(str(hist_path))
    hist.execute(
        "CREATE TABLE spotrac_player_contracts"
        " (season INT, team_bref VARCHAR, player_id INT, cap_hit DOUBLE)"
    )
    hist.execute(
        "CREATE TABLE bwar_player_seasons"
        " (mlb_id INT, name_common VARCHAR, year_id INT, team_id VARCHAR, war DOUBLE)"
    )
    for i, (pay_code, war_code) in enumerate([("SDP", "SDP"), ("OAK", "ATH"), ("NYY", "NYY")]):
        hist.execute(
            "INSERT INTO spotrac_player_contracts VALUES (2025, ?, ?, ?)", [pay_code, i, 1e8]
        )
        hist.execute(
            "INSERT INTO bwar_player_seasons VALUES (?, 'x', 2025, ?, ?)", [i, war_code, 20.0 + i]
        )
    hist.close()
    padres_db.execute(f"ATTACH '{hist_path}' AS hist (READ_ONLY)")

    [cand] = DollarPerWarDetector().run(padres_db, date(2026, 6, 9))
    assert cand.facts_json["facts"]["sd_total_teams"] == 3
    assert "OAK" in [r[0] for r in cand.facts_json["rows"]]


# ── TradeWarDetector ──────────────────────────────────────────────────────────


def test_trade_war_emits_gm_era(hist_conn: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.detect.crossjoin import TradeWarDetector

    det = TradeWarDetector()
    candidates = det.run(hist_conn, date(2026, 6, 9))

    assert len(candidates) == 1
    c = candidates[0]
    assert c.detector == "trade_war_balance"
    assert c.subject == "SDP|trade_war_balance"
    assert c.payload_kind == "dataset"
    # GM eras are the bar rows: [label, net_war]; current GM is highlighted.
    rows = c.facts_json["rows"]
    assert len(rows) >= 1
    assert any("A.J. Preller" in str(r[0]) for r in rows)
    assert isinstance(rows[0][1], float)
    assert c.facts_json["facts"]["current_gm"] == "A.J. Preller"


def test_trade_war_candidate_id_stable(hist_conn: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.detect.crossjoin import TradeWarDetector

    det = TradeWarDetector()
    c1 = det.run(hist_conn, date(2026, 6, 9))[0]
    c2 = det.run(hist_conn, date(2026, 6, 9))[0]
    assert c1.candidate_id == c2.candidate_id


def _trade_card(padres_db, tmp_path, seasons: list[tuple], trades: list[tuple], as_of: date):
    """The trade card over made-up WAR rows (player, year, club, war, war_rep) and trades."""
    from padres_analytics.detect.crossjoin import TradeWarDetector

    path = tmp_path / "trades3.db"
    hist = duckdb.connect(str(path))
    hist.execute(
        "CREATE TABLE bwar_player_seasons (mlb_id INT, year_id INT, team_id TEXT, war DOUBLE,"
        " war_rep DOUBLE)"
    )
    hist.executemany("INSERT INTO bwar_player_seasons VALUES (?, ?, ?, ?, ?)", seasons)
    hist.execute(
        "CREATE TABLE trade_movements (player_id INT, date DATE, from_team_id INT, to_team_id INT)"
    )
    hist.executemany("INSERT INTO trade_movements VALUES (?, ?, ?, ?)", trades)
    hist.execute(
        "CREATE TABLE team_regime_assignments AS"
        " SELECT 'SDP' AS bref_code, y AS season, 'A GM' AS gm FROM range(2010, 2030) t(y)"
    )
    hist.close()
    padres_db.execute(f"ATTACH '{path}' AS hist (READ_ONLY)")
    return TradeWarDetector().run(padres_db, as_of)


@pytest.mark.parametrize(("rep", "play"), [(4.0, 0.0), (0.0, 4.0)])
def test_trade_war_says_whether_the_gap_is_playing_time_or_play(
    padres_db: duckdb.DuckDBPyConnection, tmp_path, rep: float, play: float
) -> None:
    """Both players return +4 net WAR: one was given the job, one was good."""
    seasons = [(1, 2016, "SDP", 5.0, 1.0 + rep), (2, 2016, "NYM", 1.0, 1.0)]
    trades = [(1, "2015-07-31", 121, 135), (2, "2015-07-31", 135, 121)]
    [card] = _trade_card(padres_db, tmp_path, seasons, trades, date(2026, 6, 9))
    facts = card.facts_json["facts"]
    assert facts["current_net_war"] == 4.0
    assert facts["current_net_from_playing_time"] == rep
    assert facts["current_net_from_play"] == play
    assert f"{rep:+.1f} from playing time" in card.facts_json["headline"]


@pytest.mark.parametrize("as_of", [date(2026, 6, 9), date(2028, 6, 9)])
def test_trade_war_leaves_out_unfinished_and_sealed_trades(
    padres_db: duckdb.DuckDBPyConnection, tmp_path, as_of: date
) -> None:
    """A 2022 trade has a full window by 2028 but stays sealed; a 2020 one counts in both."""
    seasons = [(1, 2020, "SDP", 2.0, 1.0), (2, 2022, "NYM", 9.0, 2.0)]
    trades = [(1, "2020-02-01", 121, 135), (2, "2022-07-31", 135, 121)]
    [card] = _trade_card(padres_db, tmp_path, seasons, trades, as_of)
    assert card.facts_json["facts"]["current_net_war"] == 2.0
    assert card.facts_json["facts"]["last_trade_season"] == 2021


def test_trade_war_without_the_playing_time_part_makes_no_card(
    padres_db: duckdb.DuckDBPyConnection, tmp_path
) -> None:
    seasons = [(1, 2016, "SDP", 5.0, None)]
    trades = [(1, "2015-07-31", 121, 135)]
    assert _trade_card(padres_db, tmp_path, seasons, trades, date(2026, 6, 9)) == []


# ── FranchiseWarRankDetector ──────────────────────────────────────────────────


def test_franchise_war_emits_active_padres(hist_conn: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.detect.milestones import FranchiseWarRankDetector

    det = FranchiseWarRankDetector()
    candidates = det.run(hist_conn, date(2026, 6, 9))

    # One collapsed leaderboard card; both active Padres highlighted on it
    assert len(candidates) == 1
    active = candidates[0].facts_json["facts"]["active_leaders"]
    assert "Manny Machado" in active  # active 2026, franchise top N
    assert "Fernando Tatis Jr." in active


def test_franchise_war_does_not_emit_inactive(hist_conn: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.detect.milestones import FranchiseWarRankDetector

    det = FranchiseWarRankDetector()
    c = det.run(hist_conn, date(2026, 6, 9))[0]

    # Gwynn is the all-time leader (appears in the leaderboard rows) but is NOT
    # active in 2026, so he is not highlighted as a current-Padre leader.
    players = [r[0] for r in c.facts_json["rows"]]
    assert "Tony Gwynn" in players
    assert "Tony Gwynn" not in c.facts_json["facts"]["active_leaders"]


def test_franchise_war_re_emit_gate(hist_conn: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.detect.base import emit
    from padres_analytics.detect.milestones import FranchiseWarRankDetector

    det = FranchiseWarRankDetector()
    first_run = det.run(hist_conn, date(2026, 6, 1))
    emit(hist_conn, first_run)

    # Same as_of within 30 days — re_emit gate should fire
    second_run = det.run(hist_conn, date(2026, 6, 9))
    assert second_run == []


def test_franchise_war_facts_contain_headline(hist_conn: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.detect.milestones import FranchiseWarRankDetector

    det = FranchiseWarRankDetector()
    candidates = det.run(hist_conn, date(2026, 6, 9))
    for c in candidates:
        assert "headline" in c.facts_json
        headline = c.facts_json["headline"]
        assert "all-time" in headline.lower()
        assert "WAR" in headline


# ── ordinal helper ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "n,expected",
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
        (22, "22nd"),
        (23, "23rd"),
        (29, "29th"),
    ],
)
def test_ordinal(n: int, expected: str) -> None:
    from padres_analytics.detect.crossjoin import _ordinal

    assert _ordinal(n) == expected
