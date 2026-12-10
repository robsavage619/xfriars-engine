from __future__ import annotations

import json
import re
from collections import defaultdict

import pytest

from padres_analytics.config import DUCKDB_PATH, PADRES_TEAM_ID
from padres_analytics.detect.start_card import build_start_facts
from padres_analytics.render.start_card import start_card_html
from padres_analytics.storage.db import connect

from .test_start_card_render import _visible_text


@pytest.mark.skipif(not DUCKDB_PATH.exists(), reason="live padres.db absent")
def test_every_2026_start_builds_and_passes_digit_audit() -> None:
    with connect(read_only=True) as conn:
        starts = conn.execute(
            "SELECT game_pk, player_id FROM player_game_logs "
            "WHERE group_type = 'pitching' AND team_id = ? "
            "AND EXTRACT(YEAR FROM game_date) = 2026 "
            "AND CAST(json_extract(stats_json, '$.gamesStarted') AS INTEGER) = 1 "
            "ORDER BY game_date, game_pk",
            [PADRES_TEAM_ID],
        ).fetchall()
        if not starts:
            pytest.skip("no 2026 Padres starts in live DB")
        failures: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
        for gpk, pid in starts:
            try:
                facts = build_start_facts(conn, gpk, pid)
                blob = json.dumps(facts)
                text = _visible_text(start_card_html(facts))
                missing = [n for n in re.findall(r"\d+(?:\.\d+)?", text) if n not in blob]
                from .test_start_card_render import mark_counts

                html = start_card_html(facts)
                rc = facts["region_counts"]
                got = mark_counts(html)
                if (got["chased"], got["in_zone"]) != (
                    rc["chase_whiffs"],
                    rc["in_zone_whiffs"],
                ) or (got["hollow"] + got["in_zone"] + got["chased"] != len(facts["swings"])):
                    failures["MarkCounts"].append((gpk, pid, f"{got} vs {rc}"))
                if missing:
                    failures["DigitAudit"].append((gpk, pid, f"not in facts: {missing}"))
            except Exception as exc:
                failures[type(exc).__name__].append((gpk, pid, str(exc)))
    report = {k: v for k, v in failures.items()}
    passed = len(starts) - sum(len(v) for v in failures.values())
    assert not failures, f"{passed}/{len(starts)} passed; failures: {report}"


@pytest.mark.skipif(not DUCKDB_PATH.exists(), reason="live padres.db absent")
def test_every_2026_pitch_type_has_a_name() -> None:
    from padres_analytics.render.start_card import _PITCH_NAMES

    with connect(read_only=True) as conn:
        codes = {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT COALESCE(pitch_type, 'UN') FROM statcast_pitches "
                "WHERE EXTRACT(YEAR FROM game_date) = 2026 AND pitcher_id IN ("
                "SELECT DISTINCT player_id FROM player_game_logs WHERE group_type = 'pitching' "
                "AND team_id = ? "
                "AND CAST(json_extract(stats_json, '$.gamesStarted') AS INTEGER) = 1)",
                [PADRES_TEAM_ID],
            ).fetchall()
        }
    assert codes - set(_PITCH_NAMES) == set()
