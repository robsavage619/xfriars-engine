"""D4: modules outside storage/ read conformed views, never raw history tables."""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "padres_analytics"

# Raw tables by prefix. The two events views are the conformed readers of retrosheet_events.
_RAW = re.compile(r"\b(lahman_\w+|negro_league_\w+|retrosheet_\w+)\b")
_EXEMPT_VIEWS = {
    "retrosheet_events_matched",
    "retrosheet_events_by_season",
    "retrosheet_event_games",
}
_FROM_GAMES = re.compile(r"\b(?:FROM|JOIN)\s+games\b", re.IGNORECASE)
_TBL_GAMES = re.compile(r"\b(?:resolve_table|_tbl)\(\s*\w+\s*,\s*[\"']games[\"']")
_TEAM_SEASONS = re.compile(
    r"[\"']team_seasons[\"']|\b(?:FROM|JOIN)\s+team_seasons\b", re.IGNORECASE
)

# module path (relative to src/padres_analytics) -> why it may read a raw table.
ALLOWLIST: dict[str, str] = {
    "ingest/milb_statcast.py": "its own file's schedule table, not the history table in padres.db",
    "detect/offseason.py": "reads retrosheet_transactions, which has no conformed view",
    "detect/drought.py": "Padres one-run records from games; one club, no team sums",
    "detect/historical.py": "Padres results on a calendar date from games; one club, no team sums",
    "detect/information.py": (
        "Padres full-season win totals from lahman_teams; the conformed views carry no wins"
    ),
    "study/plate_appearances.py": (
        "league season totals from lahman_batting, summed over every stint; the conformed "
        "views carry no batting lines"
    ),
    "study/calibration_table.py": (
        "bullpen outs and runs per pitcher and game from retrosheet_events; the conformed "
        "views list games only and carry no pitcher columns"
    ),
    "study/identity_allow.py": (
        "classifies the IDs the register cannot map from retrosheet_events, lahman_people, "
        "lahman_batting and lahman_pitching; the review needs each source's own rows"
    ),
    "export/archive.py": (
        "reads the division race from lahman_teams and award rows through lahman_people; the "
        "conformed views carry no division rank and no awards"
    ),
    "study/identity_reject.py": (
        "checks that a rejected claim names an ID Lahman holds, in lahman_people; the person "
        "keys are conformed but the claim being rejected is the raw record's own field"
    ),
}


def _offenders() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        if rel.startswith("storage/"):
            continue
        text = path.read_text(encoding="utf-8")
        hits = {m for m in _RAW.findall(text) if m not in _EXEMPT_VIEWS}
        if _FROM_GAMES.search(text) or _TBL_GAMES.search(text):
            hits.add("games")
        if _TEAM_SEASONS.search(text):
            hits.add("team_seasons")
        if hits:
            found[rel] = hits
    return found


def test_only_allowlisted_modules_name_a_raw_history_table() -> None:
    unexpected = {m: t for m, t in _offenders().items() if m not in ALLOWLIST}
    assert not unexpected, f"add a conformed view or an allowlist reason: {unexpected}"


def test_every_allowlist_entry_still_names_a_raw_table() -> None:
    offenders = _offenders()
    stale = [m for m in ALLOWLIST if m not in offenders]
    assert not stale, f"stale allowlist entries: {stale}"


def test_a_planted_reader_is_caught(tmp_path: Path) -> None:
    sample = 'conn.execute("SELECT * FROM retrosheet_events")'
    assert "retrosheet_events" in {m for m in _RAW.findall(sample) if m not in _EXEMPT_VIEWS}
    views = 'conn.execute("SELECT * FROM retrosheet_events_matched")'
    assert not {m for m in _RAW.findall(views) if m not in _EXEMPT_VIEWS}
    assert _FROM_GAMES.search("SELECT 1 FROM games g")
    assert _TBL_GAMES.search("_tbl(conn, 'games')")
    assert not _FROM_GAMES.search('{"games": []}')
