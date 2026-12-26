"""Shared test fixtures."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.history import create_views
from padres_analytics.storage.schemas import initialize


@pytest.fixture()
def padres_db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    """In-process DuckDB with full padres.db schema initialized.

    Yields an open write-mode connection; caller must not close it.
    """
    db_path = tmp_path / "padres.db"
    conn = duckdb.connect(str(db_path))
    initialize(conn)
    return conn


@pytest.fixture()
def padres_db_with_hist(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> duckdb.DuckDBPyConnection:
    """padres.db connection with a fixture hist (trades.db) attached.

    The fixture hist includes:
    - games: a few Padres games on known calendar dates, in padres.db's own game logs
    - transactions: a small set of notable Padres transactions
    """
    hist_path = tmp_path / "hist.db"
    hist = duckdb.connect(str(hist_path))
    create_views(padres_db, temporary=False)

    # Padres games on Jun 9 live in the game-log layer padres.db now owns, not in hist.
    # (retro code, Baseball-Reference code) per club; the `games` view joins through them.
    for retro, bref in (("SDN", "SDP"), ("MIL", "MIL"), ("LAN", "LAD"), ("NYN", "NYM"),
                        ("SLN", "STL"), ("COL", "COL")):  # fmt: skip
        for year in (2015, 2019, 2021, 2022, 2023):
            padres_db.execute(
                "INSERT INTO lahman_teams (yearID, lgID, teamID, franchID, teamIDretro, "
                "teamIDBR, name, G, W, L, R) VALUES (?, 'NL', ?, ?, ?, ?, ?, 162, 81, 81, 100)",
                [year, bref, bref, retro, bref, bref],
            )
    # fmt: off
    for day, visitor, home, vs, hs in [
        ("2023-06-09", "MIL", "SDN", 3, 5), ("2022-06-09", "SDN", "LAN", 2, 7),
        ("2021-06-09", "NYN", "SDN", 4, 6), ("2019-06-09", "SDN", "SLN", 7, 3),
        ("2015-06-09", "SDN", "COL", 9, 2),
    ]:
        padres_db.execute(
            "INSERT INTO retrosheet_game_logs (game_date, season, source_file, game_number, "
            "v_team, h_team, v_score, h_score) VALUES (?, ?, ?, '0', ?, ?, ?, ?)",
            [day, int(day[:4]), day[:4], visitor, home, vs, hs],
        )
    # fmt: on

    hist.execute("""
        CREATE TABLE transactions (
            transaction_id BIGINT NOT NULL,
            leg_index      INTEGER NOT NULL,
            date           DATE,
            effective_date DATE,
            resolution_date DATE,
            type_code      VARCHAR NOT NULL,
            type_desc      VARCHAR,
            description    VARCHAR,
            from_team_id   INTEGER,
            from_team_name VARCHAR,
            to_team_id     INTEGER,
            to_team_name   VARCHAR,
            player_id      INTEGER,
            player_name    VARCHAR,
            season         INTEGER,
            source         VARCHAR NOT NULL,
            ingested_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (transaction_id, leg_index)
        )
    """)

    _tx_sql = """
        INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """
    _cordero_desc = "San Diego Padres traded OF Franchy Cordero to Kansas City Royals."
    _upton_desc = "San Diego Padres designated Justin Upton for assignment."
    # A notable trade on Jun 9 (fixture)
    hist.executemany(
        _tx_sql,
        [
            (
                1001,
                1,
                "2018-06-09",
                "2018-06-09",
                None,
                "TR",
                "Trade",
                _cordero_desc,
                135,
                "San Diego Padres",
                118,
                "Kansas City Royals",
                660261,
                "Franchy Cordero",
                2018,
                "mlb",
                None,
            ),
            (
                1002,
                1,
                "2015-06-09",
                "2015-06-09",
                None,
                "DES",
                "Designated for Assignment",
                _upton_desc,
                135,
                "San Diego Padres",
                None,
                None,
                455931,
                "Justin Upton",
                2015,
                "mlb",
                None,
            ),
        ],
    )

    # Two multi-player trades on Jul 19, one row per player. 25 rows, so a row
    # cap would also lose the second deal.
    for tx_id, tx_date, players in ((2001, "2018-07-19", 22), (2002, "2014-07-19", 3)):
        hist.executemany(
            _tx_sql,
            [
                (tx_id, leg, tx_date, tx_date, None, "TR", "Trade",
                 f"San Diego Padres traded players in deal {tx_id}.",
                 135, "San Diego Padres", 114, "Cleveland Guardians",
                 tx_id * 100 + leg, f"Player {tx_id}-{leg}", int(tx_date[:4]),
                 "mlb", None)
                for leg in range(players)
            ],
        )  # fmt: skip

    hist.close()

    # Attach to padres_db as hist
    padres_db.execute(f"ATTACH '{hist_path}' AS hist (READ_ONLY)")
    return padres_db


@pytest.fixture(autouse=True)
def _review_gate_open(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Existing flow tests approve and post synthetic cards; the gate has its own tests."""
    if request.node.get_closest_marker("review_gate"):
        return
    monkeypatch.setattr("padres_analytics.render.review_receipt.require_ship", lambda png: None)


def clear_card(conn: duckdb.DuckDBPyConnection, card_id: str) -> None:
    """Record a full passing panel on a Board card's current content."""
    from padres_analytics.review.gate import adjudicate
    from padres_analytics.review.models import LENSES, ReviewVerdict
    from padres_analytics.review.packet import packet_for
    from padres_analytics.review.store import record

    verdicts = [
        ReviewVerdict(lens=x, verdict="PASS", evidence="checked against the packet", confidence=0.9)
        for x in LENSES
    ]
    record(conn, "card", card_id, adjudicate(packet_for(conn, "card", card_id), verdicts))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "review_gate: run with the real design-review gate")


def missing_browser(report: str) -> bool:
    """Whether a failure report says Playwright's browser binary is not installed."""
    return "Executable doesn't exist" in report and "playwright" in report


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    """Split failures into missing-browser and everything else; outcomes are unchanged."""
    reports = [r for key in ("failed", "error") for r in terminalreporter.stats.get(key, [])]
    missing = sum(missing_browser(r.longreprtext) for r in reports)
    if missing:
        terminalreporter.write_sep("=", "browser not installed")
        terminalreporter.write_line(
            f"{missing} of {len(reports)} failures stopped at a missing Chromium, "
            f"so their checks never ran; {len(reports) - missing} other failures. "
            "Fix: uv run playwright install chromium"
        )
