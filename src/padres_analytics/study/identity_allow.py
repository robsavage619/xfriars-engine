"""Rule-based allowlist entries for the unmapped IDs in checks C2, C3 and C4."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

import duckdb

logger = logging.getLogger(__name__)

NEGRO_LEAGUES = ("NNL", "NAL", "NN2", "ECL", "NSL", "EWL", "ANL")
MAJOR_LEAGUES = ("NL", "AL", "AA", "UA", "PL", "FL", "NA")
CAVEAT = (
    "The register has no entry for this ID. An entry stops a wrong person's rows being "
    "added to a join; it does not stop undercounting this person."
)
RETRO_SOURCES = "('retrosheet_game_logs', 'retrosheet_events')"


class IdentityError(ValueError):
    """The allowlist would be written over a different reason; nothing was written."""


def _q(conn: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[Any, ...]]:
    return conn.execute(sql).fetchall()


def _lit(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


def _retrosheet(conn: duckdb.DuckDBPyConnection) -> list[dict[str, str]]:
    ids = {
        r[0]: r[1]
        for r in _q(
            conn,
            "SELECT source_id, string_agg(DISTINCT source || ':' || id_column, ' ') "
            f"FROM xw_unmapped WHERE source IN {RETRO_SOURCES} GROUP BY 1",
        )
    }
    cols = [
        r[0]
        for r in _q(
            conn,
            "SELECT DISTINCT id_column FROM xw_unmapped WHERE source = 'retrosheet_events'",
        )
    ]
    conn.execute("CREATE OR REPLACE TEMP TABLE _ia_ids AS SELECT DISTINCT source_id AS id "
                 f"FROM xw_unmapped WHERE source IN {RETRO_SOURCES}")  # fmt: skip
    conn.execute("CREATE OR REPLACE TEMP TABLE _ia_games (id VARCHAR, game_id VARCHAR)")
    for col in cols:
        conn.execute(
            f"INSERT INTO _ia_games SELECT DISTINCT {col}, GAME_ID FROM retrosheet_events "
            "WHERE " + col + " IN (SELECT id FROM _ia_ids)"
        )
    games = {
        r[0]: r[1:]
        for r in _q(
            conn,
            "SELECT g.id, count(DISTINCT g.game_id), min(e.season), max(e.season), "
            "bool_and(e.game_class = 'unmatched') FROM _ia_games g "
            "JOIN retrosheet_event_games e ON e.GAME_ID = g.game_id GROUP BY 1",
        )
    }
    lahman = {r[0]: r[1] for r in _q(
        conn, "SELECT retroID, playerID FROM lahman_people WHERE retroID IS NOT NULL"
    )}  # fmt: skip
    out = []
    for sid, where in sorted(ids.items()):
        g = games.get(sid)
        columns = {w.split(":", 1)[1] for w in where.split()}
        if g and g[3]:
            n, lo, hi = g[0], g[1], g[2]
            rule = "outside_game_logs"
            fact = (
                f"appears only in {n} event game{'s' if n != 1 else ''} that match no game-log "
                f"game, seasons {lo} to {hi}; play-by-play claims cover game-log leagues only "
                "(Rob, 2026-12-12)"
            )
        elif columns and all("umpire" in c for c in columns):
            rule, fact = "umpire_only", "appears only as an umpire ID in game logs"
        elif (
            sid in lahman
            and not g
            and all(w.startswith("retrosheet_game_logs") for w in where.split())
        ):
            rule = "game_log_only_lahman_known"
            fact = f"appears only in game logs, and Lahman lists it as {lahman[sid]}"
        else:
            continue
        out.append({"allow_source": "retrosheet", "source_id": sid, "rule": rule, "fact": fact})
    return out


def _lahman(conn: duckdb.DuckDBPyConnection) -> list[dict[str, str]]:
    rows = _q(
        conn,
        f"""
        SELECT p.playerID, coalesce(trim(p.bbrefID), ''), coalesce(trim(p.retroID), ''),
               j.claim, j.evidence,
               (SELECT string_agg(DISTINCT CAST(lg AS VARCHAR), ' ' ORDER BY CAST(lg AS VARCHAR))
                FROM (SELECT lgID AS lg FROM lahman_batting b WHERE b.playerID = p.playerID
                      UNION ALL SELECT lgID FROM lahman_pitching q WHERE q.playerID = p.playerID)),
               EXISTS (SELECT 1 FROM lahman_batting b WHERE b.playerID = p.playerID
                         AND b.lgID IN {_lit(MAJOR_LEAGUES)}
                       UNION ALL SELECT 1 FROM lahman_pitching q WHERE q.playerID = p.playerID
                         AND q.lgID IN {_lit(MAJOR_LEAGUES)})
        FROM lahman_people p
        LEFT JOIN xw_lahman_rejections j ON j.player_id = p.playerID
        WHERE p.playerID IN (SELECT source_id FROM xw_unmapped WHERE source = 'lahman_people')
        ORDER BY 1
        """,
    )
    out = []
    for pid, bb, rt, claim, evidence, lgs, major in rows:
        if claim:
            rule = "rejected_claim"
            fact = (
                f"Lahman's {claim} claim was rejected as naming someone else's register person "
                f"({evidence}); league IDs on record: {lgs or 'none'}"
            )
        elif not bb and not rt and not major:
            rule = "no_id_no_major_record"
            fact = (
                "has no bbrefID or retroID and no batting or pitching row in "
                f"{', '.join(MAJOR_LEAGUES)}; league IDs on record: {lgs or 'none'}"
            )
        else:
            rule = "id_not_in_register"
            fact = (
                f"Lahman lists bbrefID {bb or 'none'} and retroID {rt or 'none'}, neither of "
                f"which is in the register; league IDs on record: {lgs or 'none'}"
            )
        out.append({"allow_source": "lahman_people", "source_id": pid, "rule": rule, "fact": fact})
    return out


def _bwar(conn: duckdb.DuckDBPyConnection) -> list[dict[str, str]]:
    rows = _q(
        conn,
        f"""
        SELECT bref_id, min(year_id), max(year_id), count(*),
               string_agg(DISTINCT coalesce(CAST(lg_id AS VARCHAR), ''), ' '
                          ORDER BY coalesce(CAST(lg_id AS VARCHAR), '')),
               bool_and(coalesce(CAST(lg_id AS VARCHAR), '') IN {_lit(NEGRO_LEAGUES)})
        FROM hist.bwar_player_seasons
        WHERE bref_id IN (SELECT source_id FROM xw_unmapped WHERE source = 'bwar')
        GROUP BY 1 ORDER BY 1
        """,
    )
    out = []
    for bid, lo, hi, n, lgs, negro in rows:
        span = f"{n} row{'s' if n != 1 else ''}, {lo} to {hi}, league {lgs.strip() or 'blank'}"
        rule = "negro_league_bwar" if negro else "bwar_other"
        fact = f"bWAR has {span}" + (
            "; every row is in a Negro League" if negro else "; not every row is in a Negro League"
        )
        out.append({"allow_source": "bwar", "source_id": bid, "rule": rule, "fact": fact})
    return out


def plan(conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Match every unmapped ID to a rule; report the ones no rule fits.

    Returns:
        ``{"entries": [...], "unmatched": {allow_source: [ids]}, "counts": {rule: n}}``.
    """
    entries = _retrosheet(conn) + _lahman(conn) + _bwar(conn)
    matched = {(e["allow_source"], e["source_id"]) for e in entries}
    wanted = {
        "retrosheet": f"source IN {RETRO_SOURCES}",
        "lahman_people": "source = 'lahman_people'",
        "bwar": "source = 'bwar'",
    }
    unmatched: dict[str, list[str]] = {}
    for key, cond in wanted.items():
        ids = sorted({r[0] for r in _q(conn, f"SELECT source_id FROM xw_unmapped WHERE {cond}")})
        left = [i for i in ids if (key, i) not in matched]
        if left:
            unmatched[key] = left
    counts: dict[str, int] = {}
    for e in entries:
        counts[e["rule"]] = counts.get(e["rule"], 0) + 1
    return {"entries": entries, "unmatched": unmatched, "counts": counts}


def reason(entry: dict[str, str], reviewer: str, now: datetime) -> str:
    """The text stored in ``xw_allowlist.reason`` for one entry."""
    return (
        f"[{entry['rule']}] {entry['fact']}. {CAVEAT} "
        f"Reviewed by {reviewer} on {now.date().isoformat()}."
    )


def _words(text: str) -> list[str]:
    """The reason without its review stamp, as sorted words: the league list had no fixed order."""
    return sorted(re.findall(r"\w+", text.split(" Reviewed by ")[0]))


def write(
    conn: duckdb.DuckDBPyConnection,
    entries: list[dict[str, str]],
    reviewer: str,
    now: datetime | None = None,
) -> dict[str, int]:
    """Insert the entries; skip identical ones, refuse to change an existing reason."""
    if not reviewer.strip():
        raise IdentityError("a reviewer name is required")
    now = now or datetime.now(UTC).replace(tzinfo=None)
    have = {(s, i): r for s, i, r in _q(conn, "SELECT source, source_id, reason FROM xw_allowlist")}
    todo, skipped = [], 0
    for e in entries:
        text = reason(e, reviewer.strip(), now)
        key = (e["allow_source"], e["source_id"])
        if key in have:
            if _words(have[key]) != _words(text):
                raise IdentityError(f"{key[0]} {key[1]} already has a different reason")
            skipped += 1
        else:
            todo.append([key[0], key[1], text, now])
    if not todo:
        return {"written": 0, "skipped": skipped}
    conn.execute("BEGIN")
    try:
        conn.executemany(
            "INSERT INTO xw_allowlist (source, source_id, reason, reviewed_at) VALUES (?, ?, ?, ?)",
            todo,
        )
    except duckdb.Error:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return {"written": len(todo), "skipped": skipped}


def allow_ambiguous(
    conn: duckdb.DuckDBPyConnection,
    entries: list[dict[str, str]],
    reviewer: str,
    *,
    write: bool,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Allowlist reviewed C5 rows so check C5 stops listing them; a dry run rolls back.

    Each entry is ``{kind, source, source_id, reason}`` and must match a current ambiguity.
    """
    from padres_analytics.storage.history import create_views, run_checks

    if not reviewer.strip():
        raise IdentityError("a reviewer name is required")
    create_views(conn, temporary=True)
    live = {
        f"{k}|{s}|{i}" for k, s, i in _q(conn, "SELECT kind, source, source_id FROM xw_ambiguous")
    }
    keys = [f"{e['kind']}|{e['source']}|{e['source_id']}" for e in entries]
    gone = [k for k in keys if k not in live]
    if gone or not all(str(e.get("reason", "")).strip() for e in entries):
        raise IdentityError(f"no current ambiguity, or no reason, for: {gone or 'an entry'}")
    now = now or datetime.now(UTC).replace(tzinfo=None)
    have = dict(_q(conn, "SELECT source_id, reason FROM xw_allowlist WHERE source = 'ambiguous'"))
    todo = []
    for k, e in zip(keys, entries, strict=True):
        text = f"[known] {e['reason'].strip()} Reviewed by {reviewer.strip()} on {now.date()}."
        if k in have:
            if _words(have[k]) != _words(text):
                raise IdentityError(f"{k} already has a different reason")
        else:
            todo.append(["ambiguous", k, text, now])
    before = len(live)
    conn.execute("BEGIN")
    try:
        if todo:
            conn.executemany(
                "INSERT INTO xw_allowlist (source, source_id, reason, reviewed_at) "
                "VALUES (?, ?, ?, ?)",
                todo,
            )
        c5 = run_checks(conn, ("C5",))[0]
    except duckdb.Error:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT" if write else "ROLLBACK")
    return {
        "new": len(todo),
        "ambiguous_rows": before,
        "c5_problems_after": c5.failing,
        "written": write,
    }
