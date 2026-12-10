"""Tests for the offseason lenses: season review, acquisitions, franchise history."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.detect import offseason
from padres_analytics.detect.offseason import (
    FranchiseHistoryDetector,
    OffseasonAcquisitionsDetector,
    SeasonReviewDetector,
    scope_for,
)

AS_OF = date(2026, 12, 10)
# Padres wins by season; 2020 is a 60-game year and must never be compared.
_WINS = {
    2010: 90,
    2011: 71,
    2012: 76,
    2013: 76,
    2014: 77,
    2015: 74,
    2016: 68,
    2017: 71,
    2018: 66,
    2019: 70,
    2021: 79,
    2022: 89,
    2023: 82,
    2024: 93,
    2025: 90,
}


def _conn(*, final: tuple[int, int] = (91, 71)) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE SCHEMA hist")
    c.execute(
        "CREATE TABLE hist.standings (team_id INT, bref_code VARCHAR, season INT, "
        "wins INT, losses INT)"
    )
    for y, w in _WINS.items():
        c.execute("INSERT INTO hist.standings VALUES (135,'SDP',?,?,?)", [y, w, 162 - w])
    c.execute("INSERT INTO hist.standings VALUES (135,'SDP',2020,37,23)")
    c.execute(
        "CREATE TABLE standings (team_id INT, season INT, wins INT, losses INT, "
        "win_pct DOUBLE, division_id INT)"
    )
    c.execute(
        "INSERT INTO standings VALUES (135, 2026, ?, ?, ?, 203)", [*final, final[0] / sum(final)]
    )
    for i in range(29):  # 29 other clubs, three better than the Padres
        w = 100 - i * 2
        c.execute(
            "INSERT INTO standings VALUES (?, 2026, ?, ?, ?, ?)",
            [200 + i, w, 162 - w, w / 162, 203 if i == 0 else 999],
        )
    c.execute(
        "CREATE TABLE player_season_batting (player_name VARCHAR, season INT, team_id INT, "
        "hr INT, pa INT)"
    )
    c.execute("INSERT INTO player_season_batting VALUES ('Manny Machado', 2026, 135, 30, 677)")
    c.execute("INSERT INTO player_season_batting VALUES ('Jackson Merrill', 2026, 135, 26, 664)")
    return c


def test_season_review_ranks_and_names_best_since(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(offseason, "_supported", lambda *_: True)
    (cand,) = SeasonReviewDetector().run(_conn(), AS_OF)
    f = cand.facts_json
    assert f["facts"]["mlb_rank"] == 6  # 100, 98, 96, 94 and 92 wins are ahead
    assert f["facts"]["best_since"] == 2024
    assert "91-71" in f["headline"] and "Manny Machado led them with 30 HR" in f["headline"]
    assert "9 games behind the division winner" in f["headline"]  # 100-62 vs 91-71
    assert cand.claim_scope == "since_2010"
    assert cand.rarity_evidence is not None and cand.rarity_evidence.kind == "rank"


def test_season_review_drops_the_leader_when_coverage_blocks_it() -> None:
    (cand,) = SeasonReviewDetector().run(_conn(), AS_OF)  # fixture has no audited batting domain
    assert "led them" not in cand.facts_json["headline"]
    assert "hr_leader" not in cand.facts_json["facts"]


def test_season_review_silent_while_season_unfinished() -> None:
    assert SeasonReviewDetector().run(_conn(final=(38, 36)), AS_OF) == []


def test_season_review_never_compares_to_shortened_2020() -> None:
    (cand,) = SeasonReviewDetector().run(_conn(), AS_OF)
    assert "2020" not in {r[0] for r in cand.facts_json["rows"]}


def test_no_candidate_reads_as_live() -> None:
    cands = [
        *SeasonReviewDetector().run(_conn(), AS_OF),
        *FranchiseHistoryDetector().run(_conn(), AS_OF),
    ]
    for c in cands:
        assert not any(w in c.facts_json["headline"].lower() for w in ("streak", "stretch", "live"))


def test_franchise_history_rank_and_window() -> None:
    (cand,) = FranchiseHistoryDetector().run(_conn(), AS_OF)
    f = cand.facts_json["facts"]
    assert f["franchise_rank"] == 2  # only 2024's 93 is higher
    assert f["window_start"] == 1990 and cand.claim_scope == "since_1990"
    assert "since 1990" in cand.facts_json["headline"]
    assert "the club high is 98 in 1998" not in cand.facts_json["headline"]  # fixture has no 1998
    assert "in franchise history" not in cand.facts_json["headline"]
    assert "2020" not in {r[0] for r in cand.facts_json["rows"]}


def test_scope_for_refuses_claim_older_than_source() -> None:
    assert scope_for("statcast", 2015) == "since_2015"
    with pytest.raises(ValueError):
        scope_for("statcast", 2010)
    with pytest.raises(ValueError):
        scope_for("standings", 1969)


def _tx_conn() -> duckdb.DuckDBPyConnection:
    c = _conn()
    c.execute(
        "CREATE TABLE mlb_transactions (transaction_id INT, team_id INT, transaction_date DATE, "
        "type_code VARCHAR, description VARCHAR, player_ids INT[], player_names VARCHAR[])"
    )
    cur = [
        (1, "2026-12-01", "SFA", "San Diego Padres signed free agent RHP Shane Bieber."),
        (2, "2026-11-20", "SFA", "San Diego Padres signed free agent RF Seiya Suzuki."),
        (
            3,
            "2026-11-25",
            "SFA",
            "San Diego Padres signed free agent CF TJ Friedl to a minor league contract.",
        ),
        (
            4,
            "2026-12-01",
            "TR",
            "Boston Red Sox traded LF Jarren Duran to San Diego Padres for RHP Ryan Lynch.",
        ),
        (
            5,
            "2026-11-15",
            "TR",
            "San Diego Padres traded RHP Someone to Pittsburgh Pirates for cash.",
        ),
        (
            6,
            "2026-08-03",
            "TR",
            "Detroit Tigers traded RHP Casey Mize to San Diego Padres for LHP X.",
        ),
    ]
    people = {1: (669456, "Shane Bieber"), 2: (673548, "Seiya Suzuki"), 4: (680776, "Jarren Duran")}
    for i, d, t, desc in cur:
        pid, pname = people.get(i, (900 + i, f"Player {i}"))
        c.execute(
            "INSERT INTO mlb_transactions VALUES (?,135,?,?,?,?,?)",
            [i, d, t, desc, [pid], [pname]],
        )
    c.execute("CREATE TABLE hist.bwar_player_seasons (mlb_id INT, year_id INT, war DOUBLE)")
    # Suzuki 5.1 outranks Bieber 0.6; Duran has no 2026 row, so he is unrated and last.
    c.execute("INSERT INTO hist.bwar_player_seasons VALUES (673548,2026,5.1),(669456,2026,0.6)")
    c.execute(
        "CREATE TABLE hist.transactions (transaction_id INT, to_team_id INT, date DATE, "
        "type_code VARCHAR, description VARCHAR)"
    )
    n = 100
    for y, adds in {2022: 4, 2023: 2, 2024: 1, 2025: 5}.items():
        for _ in range(adds):
            n += 1
            c.execute(
                "INSERT INTO hist.transactions VALUES "
                "(?,135,?,'SFA','San Diego Padres signed free agent RHP A B.')",
                [n, f"{y}-11-20"],
            )
    return c


def test_acquisitions_count_only_major_league_adds_since_nov_1() -> None:
    (cand,) = OffseasonAcquisitionsDetector().run(_tx_conn(), AS_OF)
    f = cand.facts_json["facts"]
    assert (f["additions"], f["signings"], f["trades"]) == (
        3,
        2,
        1,
    )  # minors, outgoing, Aug excluded
    assert f["winter_rank"] == 3  # 4 and 5 are more
    assert "Shane Bieber" in cand.facts_json["headline"]
    assert "Jarren Duran" in cand.facts_json["headline"]  # trades are named too
    head = cand.facts_json["headline"]
    assert head.index("Seiya Suzuki") < head.index("Shane Bieber") < head.index("Jarren Duran")
    assert f["names_without_bwar"] == 1
    assert "RHP" not in cand.facts_json["headline"]


def test_acquisitions_silent_before_the_offseason() -> None:
    assert OffseasonAcquisitionsDetector().run(_tx_conn(), date(2026, 10, 20)) == []


def test_dodgers_gap_reports_the_wild_card_cushion(monkeypatch: pytest.MonkeyPatch) -> None:
    from padres_analytics.detect.offseason import DodgersGapDetector

    c = _conn()
    c.execute("DELETE FROM standings WHERE team_id <> 135")
    # NL West: Dodgers 100-62 win it. Padres 91-71 are the top wild card; the
    # Cubs, Phillies, and D-backs follow, and the D-backs (86-76) are the first out.
    teams = [
        (119, "Dodgers", 203, 100, 62), (109, "D-backs", 203, 86, 76),
        (144, "Braves", 204, 94, 68), (143, "Phillies", 204, 88, 74),
        (158, "Brewers", 205, 103, 59), (112, "Cubs", 205, 89, 73),
        (999, "Marlins", 204, 80, 82),
    ]  # fmt: skip
    for tid, _name, div, w, ls in teams:
        c.execute(
            "INSERT INTO standings VALUES (?, 2026, ?, ?, ?, ?)", [tid, w, ls, w / (w + ls), div]
        )
    c.execute("UPDATE standings SET division_id = 203 WHERE team_id = 135")
    c.execute("ALTER TABLE standings ADD COLUMN team_name VARCHAR")
    for tid, name, *_ in teams:
        c.execute("UPDATE standings SET team_name = ? WHERE team_id = ?", [name, tid])
    monkeypatch.setattr(offseason, "_racers_supported", lambda *_: True)
    assert DodgersGapDetector().run(c, date(2026, 12, 10))  # supported
    monkeypatch.setattr(offseason, "_racers_supported", lambda *_: False)
    assert DodgersGapDetector().run(c, AS_OF) == []
    monkeypatch.setattr(offseason, "_racers_supported", lambda *_: True)
    (cand,) = DodgersGapDetector().run(c, AS_OF)
    f = cand.facts_json["facts"]
    assert f["games_behind_lad"] == 9 and f["wild_card_rank"] == 1
    assert f["games_clear_of_first_out"] == 5  # D-backs 86-76 are the first team out
    assert "took the top wild-card spot, 5 games clear" in cand.facts_json["headline"]
    assert "behind the Dodgers" in cand.facts_json["headline"]
