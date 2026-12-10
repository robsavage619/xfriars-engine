"""Facts for one game's win-probability stairstep, read from ``game_win_probability``.

Everything is a stored feed value or a lookup over stored rows (a side pick, a last half-inning,
the two biggest earlier drops); nothing is estimated here. The feed's own numbers are a modeled
estimate, and the card that prints them says so.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import duckdb

_COLS = (
    "at_bat_index, inning, half_inning, event, away_score, home_score, away_wp, home_wp, "
    "home_wpa, leverage_index, padres_side, game_date, game_type"
)


def win_probability_facts(conn: duckdb.DuckDBPyConnection, game_pk: int) -> dict[str, Any]:
    """Facts for a Padres-perspective stairstep of a finished game, last half-inning split out.

    Args:
        conn: Connection with ``game_win_probability`` ingested.
        game_pk: MLB game id.

    Returns:
        A JSON-safe facts dict: per-plate-appearance win probability, leverage and events;
        the last half-inning's start; the final swing; the two biggest earlier drops; scores.

    Raises:
        ValueError: The game has no stored rows, or a gap in ``at_bat_index``.
    """
    rows = conn.execute(
        f"SELECT {_COLS} FROM game_win_probability WHERE game_pk = ? ORDER BY at_bat_index",
        [game_pk],
    ).fetchall()
    if not rows:
        raise ValueError(f"no win probability stored for game {game_pk}")
    if [r[0] for r in rows] != list(range(len(rows))):
        raise ValueError(f"game {game_pk} has a gap in at_bat_index")
    away = rows[0][10] == "away"
    wp = [round(r[6] if away else r[7], 1) for r in rows]
    delta = [round(-r[8] if away else r[8], 1) for r in rows]
    lev = [round(r[9], 2) if r[9] is not None else None for r in rows]
    last = rows[-1]
    cut = next(i for i, r in enumerate(rows) if (r[1], r[2]) == (last[1], last[2]))
    pad, opp = (last[4], last[5]) if away else (last[5], last[4])
    lead = rows[cut - 1]
    lead_pad, lead_opp = (lead[4], lead[5]) if away else (lead[5], lead[4])
    earlier = sorted(range(cut), key=lambda i: delta[i])[:2]
    return {
        "game": {"game_pk": game_pk, "date": str(last[11]), "type": last[12]},
        "n": len(rows),
        "axis": [0, 50, 100],
        "cut": cut,
        "last_inning": last[1],
        "last_half": last[2],
        "wp": wp,
        "lev": lev,
        "lev_text": [f"{v:.2f}" if v is not None else "" for v in lev],
        "events": [r[3] for r in rows],
        "first": wp[0],
        "bottom9_start": wp[cut],
        "end": wp[-1],
        "final_swing": abs(delta[-1]),
        "final_event": last[3].lower(),
        "earlier": {
            str(i): {"event": rows[i][3].lower().replace("field ", ""), "points": abs(delta[i])}
            for i in earlier
            if delta[i] < 0
        },
        "lead_score": f"{lead_pad}-{lead_opp}",
        "final_score": f"{max(pad, opp)}-{min(pad, opp)}",
        "result": "lost" if pad < opp else "won",
        "prev_wp": wp[cut - 1],
        "before_final": wp[-2],
    }
