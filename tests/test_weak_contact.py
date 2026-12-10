"""Tests for the weak-contact hits peer comparison."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.detect import weak_contact
from padres_analytics.detect.weak_contact import WeakContactHitsDetector, peer_comparison

AS_OF = date(2026, 12, 10)
HIT = "single"


def _conn(*, focal_weak_hits: int = 12, peers: int = 30) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute(
        "CREATE TABLE statcast_batted_balls (player_id INT, player_name VARCHAR, season INT, "
        "game_type VARCHAR, game_date DATE, game_pk INT, at_bat_number INT, pitch_number INT, "
        "events VARCHAR, estimated_woba DOUBLE)"
    )
    c.execute("CREATE TABLE player_season_batting (player_id INT, season INT, team_id INT, pa INT)")

    def add(pid: int, name: str, weak_hits: int, bip: int = 300) -> None:
        for i in range(bip):
            month = 4 + i % 6
            weak = i < weak_hits
            c.execute(
                "INSERT INTO statcast_batted_balls VALUES (?,?,2026,'R',?,?,?,1,?,?)",
                [pid, name, date(2026, month, 1 + i % 25), pid, i, HIT if weak else "field_out",
                 0.1 if weak else 0.5],
            )  # fmt: skip

    for pid in range(1, peers + 1):
        add(pid, f"Peer{pid}, Pat", weak_hits=pid % 3)  # 0-2 weak hits each
    add(1000, "France, Ty", focal_weak_hits)
    c.execute("INSERT INTO player_season_batting VALUES (1000, 2026, 135, 500)")
    return c


@pytest.fixture(autouse=True)
def _covered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(weak_contact, "_supported", lambda *_: True)


def test_peer_comparison_counts_peers_with_as_many() -> None:
    r = peer_comparison(_conn(), 1000, 2026)
    assert r is not None
    assert r["weak_hits"] == 12 and r["peers"] == 30 and r["peers_with_as_many_hits"] == 0
    assert r["months"] == 6


def test_unusual_count_is_emitted_with_a_plain_headline() -> None:
    (cand,) = WeakContactHitsDetector().run(_conn(), AS_OF)
    f = cand.facts_json["facts"]
    assert f["weak_hits"] == 12 and f["peers_with_as_many_hits"] == 0
    assert (
        "none of 30 hitters with a similar number of balls in play" in cand.facts_json["headline"]
    )
    assert cand.claim_scope == "since_2015"


def test_ordinary_count_is_not_emitted() -> None:
    assert WeakContactHitsDetector().run(_conn(focal_weak_hits=1), AS_OF) == []


def test_too_few_peers_means_no_claim() -> None:
    assert peer_comparison(_conn(peers=10), 1000, 2026) is None


def test_blocked_by_coverage_returns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(weak_contact, "_supported", lambda *_: False)
    assert WeakContactHitsDetector().run(_conn(), AS_OF) == []
