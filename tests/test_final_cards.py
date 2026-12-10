from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from padres_analytics import final_cards
from padres_analytics.board import facts_card_id, set_card_status
from padres_analytics.caption import tell_audit
from padres_analytics.detect.game_card import build_game_facts
from padres_analytics.detect.start_card import build_start_facts
from padres_analytics.final_cards import (
    GAME,
    START,
    audit_caption,
    game_caption,
    queue_final_cards,
    refresh_final_cards,
    start_caption,
)

if TYPE_CHECKING:
    import duckdb

PK = 1
SP = 10


def _seed(c: duckdb.DuckDBPyConnection, *, pitches: int = 4, lines: bool = True) -> None:
    c.execute("CREATE TABLE IF NOT EXISTS standings (team_id INT, team_name VARCHAR, season INT)")
    c.execute("INSERT INTO standings VALUES (119, 'Dodgers', 2026)")
    c.execute(
        "INSERT INTO game_box (game_pk, game_date, home_team_id, away_team_id, home_score,"
        " away_score, innings, winning_pitcher_id, losing_pitcher_id) VALUES"
        f" ({PK}, '2026-04-01', 135, 119, 5, 3, 9, {SP}, 50)"
    )
    c.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, home_team_id,"
        " away_team_id, home_team_abbr, away_team_abbr, venue_name) VALUES"
        f" ({PK}, 2026, '2026-04-01', 'R', 135, 119, 'SD', 'LAD', 'Petco Park')"
    )
    if not lines:
        return
    line = {"inningsPitched": "6.0", "hits": 4, "runs": 3, "earnedRuns": 3, "baseOnBalls": 1,
            "strikeOuts": 7, "numberOfPitches": 4, "gamesStarted": 1, "wins": 1}  # fmt: skip
    c.execute(
        "INSERT INTO player_game_logs (game_pk, player_id, team_id, game_date, group_type,"
        " stats_json) VALUES (?, ?, 135, '2026-04-01', 'pitching', ?)",
        [PK, SP, json.dumps(line)],
    )
    c.execute(
        "INSERT INTO player_game_logs (game_pk, player_id, team_id, game_date, group_type,"
        " stats_json) VALUES (?, 50, 119, '2026-04-01', 'pitcher_name', ?)",
        [PK, json.dumps({"name": "Bob Dodger", "order": 0, "started": True})],
    )
    for i in range(1, pitches + 1):
        c.execute(
            "INSERT INTO statcast_pitches (pitcher_id, pitcher_name, season, game_pk,"
            " at_bat_number, pitch_number, pitch_type, release_speed, plate_x, plate_z,"
            " sz_top, sz_bot, description) VALUES"
            " (?, 'Padre, Al', 2026, ?, 1, ?, 'FF', 94.0, 0.0, 2.5, 3.5, 1.5, 'swinging_strike')",
            [SP, PK, i],
        )


class _FakeRender:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Path]] = []

    def __call__(self, kind: str, facts: dict[str, Any], out: Path) -> Path:
        self.calls.append((kind, out))
        return out


def test_queues_both_cards_once_and_never_clobbers(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db)
    render = _FakeRender()
    r = queue_final_cards(padres_db, render_fn=render, out_dir=tmp_path)
    assert r.ok and len(r.queued) == 2 and r.already == 0
    assert sorted(k for k, _ in render.calls) == [GAME, START]
    rows = padres_db.execute(
        "SELECT kind, status, facts_hash, caption FROM board_cards ORDER BY kind"
    ).fetchall()
    assert [(k, s) for k, s, _, _ in rows] == [(GAME, "new"), (START, "new")]
    assert all(h and len(h) == 64 for _, _, h, _ in rows)
    game_cap, start_cap = (cap for *_, cap in rows)
    assert game_cap == (
        "Al Padre got the win as the Padres beat the Dodgers 5-3 at Petco Park. "
        "San Diego is 1-0 after game 1."
    )
    assert start_cap == (
        "Al Padre vs LAD: 6.0 innings, 4 hits, 3 runs (3 earned), 1 walk and 7 strikeouts "
        "on 4 pitches. He got the win."
    )

    set_card_status(padres_db, facts_card_id(GAME, PK, None), "dismissed")
    again = queue_final_cards(padres_db, render_fn=_FakeRender(), out_dir=tmp_path)
    assert again.ok and again.queued == [] and again.already == 0
    status = padres_db.execute(
        "SELECT status FROM board_cards WHERE card_id = ?", [facts_card_id(GAME, PK, None)]
    ).fetchone()
    assert status == ("dismissed",)


def test_digit_audit_mismatch_aborts_that_card_only(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(padres_db)
    monkeypatch.setattr(final_cards, "game_card_html", lambda facts: "<p>Padres 999 runs</p>")
    r = queue_final_cards(padres_db, render_fn=_FakeRender(), out_dir=tmp_path)
    assert not r.ok
    assert [(f.kind, f.game_pk) for f in r.failures] == [(GAME, PK)]
    assert "digit audit: 999" in r.failures[0].reason
    assert r.queued == [f"{START} {PK} pitcher {SP}"]


def test_scope_upgrade_on_card_aborts(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(padres_db)
    monkeypatch.setattr(final_cards, "game_card_html", lambda facts: "<p>best ever</p>")
    r = queue_final_cards(padres_db, render_fn=_FakeRender(), out_dir=tmp_path)
    assert [f.kind for f in r.failures] == [GAME]
    assert "Scope upgrade" in r.failures[0].reason


def test_facts_error_is_a_failure_not_a_skip(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, pitches=3)  # boxscore says 4 pitches
    r = queue_final_cards(padres_db, render_fn=_FakeRender(), out_dir=tmp_path)
    assert [(f.kind, f.pitcher_id) for f in r.failures] == [(START, SP)]
    assert "pitch count mismatch" in r.failures[0].reason
    assert r.queued == [f"{GAME} {PK}"]


def test_no_render_audits_and_queues_nothing(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db)
    render = _FakeRender()
    r = queue_final_cards(padres_db, render=False, render_fn=render, out_dir=tmp_path)
    assert r.ok and len(r.audited) == 2 and r.queued == [] and render.calls == []
    assert padres_db.execute("SELECT count(*) FROM board_cards").fetchone() == (0,)


def test_missing_lines_triggers_ingest_and_fails_visibly(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from padres_analytics.ingest import pitching_lines

    _seed(padres_db, lines=False)
    seasons: list[int] = []
    monkeypatch.setattr(
        pitching_lines, "ingest_pitching_lines", lambda conn, season: seasons.append(season)
    )
    r = queue_final_cards(padres_db, render_fn=_FakeRender(), out_dir=tmp_path)
    assert seasons == [2026]
    assert sorted(f.kind for f in r.failures) == [GAME, START]
    assert all("no Padres pitching lines" in f.reason for f in r.failures)


def test_since_date_filters_games(padres_db: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    from datetime import date

    _seed(padres_db)
    r = queue_final_cards(padres_db, date(2026, 4, 2), render_fn=_FakeRender(), out_dir=tmp_path)
    assert r.ok and r.queued == [] and r.already == 0


_VOICE_BANNED = ("let's dive in", "buckle up", "here's why", "did you know", "simply put",
                 "bottom line", "at the end of the day", "historic", "remarkable",
                 "incredible", "stunning", "it's not just")  # fmt: skip


def test_captions_pass_every_audit_and_carry_no_tells(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _seed(padres_db)
    game = build_game_facts(padres_db, PK)
    start = build_start_facts(padres_db, PK, SP)
    for cap, facts in ((game_caption(game), game), (start_caption(start), start)):
        assert audit_caption(cap, facts) == []
        assert tell_audit(cap) == []
        assert not any(b in cap.lower() for b in _VOICE_BANNED)


def test_caption_digit_not_in_facts_is_rejected(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(padres_db)
    facts = build_game_facts(padres_db, PK)
    assert any("digit audit: 77" in p for p in audit_caption("Padres won 77-3.", facts))

    monkeypatch.setattr(final_cards, "start_caption", lambda facts: "He threw 777 pitches.")
    r = queue_final_cards(padres_db, render_fn=_FakeRender(), out_dir=tmp_path)
    assert [f.kind for f in r.failures] == [START]
    assert "caption digit audit: 777" in r.failures[0].reason
    assert padres_db.execute(
        "SELECT count(*) FROM board_cards WHERE kind = ?", [START]
    ).fetchone() == (0,)


def test_start_caption_finding_only_when_all_faster(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _seed(padres_db)
    facts = build_start_facts(padres_db, PK, SP)
    assert not facts["finding"]["all_faster"]
    assert "faster" not in start_caption(facts)
    facts["finding"]["all_faster"] = True
    assert start_caption(facts).endswith(
        "on 4 pitches, with every pitch faster than his earlier starts. He got the win."
    )


def test_board_refuses_a_card_without_caption(padres_db: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.board import add_facts_card

    with pytest.raises(ValueError, match="no caption"):
        add_facts_card(padres_db, GAME, PK, None, {}, "/x.png", "  ")


def test_refresh_redraws_in_place_and_respects_reviewed_cards(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db)
    queue_final_cards(padres_db, render_fn=_FakeRender(), out_dir=tmp_path)
    gid, sid = facts_card_id(GAME, PK, None), facts_card_id(START, PK, SP)
    padres_db.execute("UPDATE board_cards SET facts_hash = 'stale'")
    set_card_status(padres_db, gid, "dismissed")

    render = _FakeRender()
    r = refresh_final_cards(padres_db, render_fn=render)
    assert r.ok and r.queued == [f"{START} {PK} pitcher {SP}"] and r.already == 1
    assert [k for k, _ in render.calls] == [START]
    row = padres_db.execute(
        "SELECT facts_hash, status FROM board_cards WHERE card_id = ?", [sid]
    ).fetchone()
    assert row is not None
    new_hash, status = row
    assert len(new_hash) == 64 and status == "new"
    assert padres_db.execute(
        "SELECT facts_hash FROM board_cards WHERE card_id = ?", [gid]
    ).fetchone() == ("stale",)
