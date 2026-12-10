"""Player-page percentile bars: one allow-listed record per 40-man player.

Every number is a column of ``statcast_batter_percentile_ranks`` copied as stored (Baseball
Savant already ranks each mark 0 to 100); nothing is computed or rounded here. The site
reads these files and draws the bars. Run ``python -m padres_analytics.export.players``.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.export import ExportError

if TYPE_CHECKING:
    import duckdb

STATCAST_FIRST_YEAR = 2015
SOURCE = "Baseball Savant percentile ranks"
COVERAGE_WINDOW = "Statcast, 2015 onward"

LABELS: dict[str, str] = {
    "xwoba": "xwOBA",
    "xba": "xBA",
    "xslg": "xSLG",
    "xiso": "xISO",
    "xobp": "xOBP",
    "brl": "Barrels",
    "brl_percent": "Barrel %",
    "exit_velocity": "Avg exit velocity",
    "max_ev": "Max exit velocity",
    "hard_hit_percent": "Hard-hit %",
    "k_percent": "K %",
    "bb_percent": "BB %",
    "whiff_percent": "Whiff %",
    "chase_percent": "Chase %",
    "arm_strength": "Arm strength",
    "sprint_speed": "Sprint speed",
    "oaa": "Outs above average",
    "bat_speed": "Bat speed",
    "squared_up_rate": "Squared-up %",
    "swing_length": "Swing length",
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Mark(_Strict):
    """One bar: a label and the stored percentile on the 0 to 100 axis."""

    key: str
    label: str
    percentile: int = Field(ge=0, le=100)


class PlayerBars(_Strict):
    """The allow-list for a player page's bars."""

    player_id: int
    name: str
    kind: Literal["player_percentiles"] = "player_percentiles"
    season: int = Field(ge=STATCAST_FIRST_YEAR)
    sources: list[str] = Field(min_length=1)
    coverage_window: str
    through: date
    marks: list[Mark] = Field(min_length=1)


def _whole(value: float, where: str) -> int:
    if value != int(value):
        raise ExportError(f"{where}: stored percentile {value!r} is not a whole number")
    return int(value)


def _roster(conn: duckdb.DuckDBPyConnection) -> tuple[int, list[tuple[int, str]]]:
    row = conn.execute(
        "SELECT MAX(season) FROM team_rosters WHERE team_id = ? AND roster_type = '40Man'",
        [PADRES_TEAM_ID],
    ).fetchone()
    if row is None or row[0] is None:
        raise ExportError("no 40-man roster in team_rosters")
    season = int(row[0])
    players = conn.execute(
        "SELECT player_id, player_name FROM team_rosters"
        " WHERE team_id = ? AND season = ? AND roster_type = '40Man'"
        " AND position_code <> 'P' ORDER BY player_name",
        [PADRES_TEAM_ID, season],
    ).fetchall()
    return season, [(int(p), str(n)) for p, n in players]


def _bars(conn: duckdb.DuckDBPyConnection) -> dict[int, PlayerBars]:
    """Each player's bars from his latest ranked season that has any mark."""
    cols = ", ".join(LABELS)
    out: dict[int, PlayerBars] = {}
    cur = conn.execute(
        f"SELECT player_id, player_name, year, ingested_at, {cols}"
        " FROM statcast_batter_percentile_ranks WHERE year >= ? ORDER BY year",
        [STATCAST_FIRST_YEAR],
    )
    for pid, name, year, ingested, *vals in cur.fetchall():
        marks = [
            Mark(key=k, label=LABELS[k], percentile=_whole(v, f"{name} {year} {k}"))
            for k, v in zip(LABELS, vals, strict=True)
            if v is not None
        ]
        if not marks:
            continue
        marks.sort(key=lambda m: (-m.percentile, m.label))
        out[int(pid)] = PlayerBars(
            player_id=int(pid),
            name=str(name),
            season=int(year),
            sources=[SOURCE],
            coverage_window=COVERAGE_WINDOW,
            through=ingested.date(),
            marks=marks,
        )
    return out


def export_players(conn: duckdb.DuckDBPyConnection, out_dir: Path) -> dict[str, list[str]]:
    """Write ``<out_dir>/<player_id>.json`` for each 40-man position player with percentile marks.

    Pitchers are out of scope: the table ranks batters, and a pitcher's old batting rows
    would read as his profile.

    Returns:
        ``{"written", "stale", "no_data", "missing_bars"}`` lists of player names.
        ``stale`` are written, but from a season before the latest ranked one.
        ``no_data`` has no rows in the table at all (pitchers, mostly).
        ``missing_bars`` has rows but no non-null mark, so there is nothing to draw.

    Raises:
        ExportError: No ranks table data, or a stored value that is not a whole percentile.
    """
    row = conn.execute("SELECT MAX(year) FROM statcast_batter_percentile_ranks").fetchone()
    if row is None or row[0] is None:
        raise ExportError("statcast_batter_percentile_ranks is empty")
    latest = int(row[0])
    _, roster = _roster(conn)
    bars = _bars(conn)
    has_row = {
        int(r[0])
        for r in conn.execute(
            "SELECT player_id FROM statcast_batter_percentile_ranks WHERE year >= ?",
            [STATCAST_FIRST_YEAR],
        ).fetchall()
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, list[str]] = {"written": [], "stale": [], "no_data": [], "missing_bars": []}
    for pid, name in roster:
        if pid in bars:
            (out_dir / f"{pid}.json").write_text(
                bars[pid].model_dump_json(indent=2), encoding="utf-8"
            )
            result["written"].append(name)
            if bars[pid].season != latest:
                result["stale"].append(f"{name} ({bars[pid].season})")
        elif pid in has_row:
            result["missing_bars"].append(name)
        else:
            result["no_data"].append(name)
    return result


def check_players_dir(directory: Path) -> int:
    """Validate every player record against the allow-list; returns how many passed."""
    files = sorted(directory.glob("*.json"))
    for f in files:
        try:
            PlayerBars.model_validate_json(f.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ExportError(f"{f.name}: {exc}") from exc
    return len(files)


if __name__ == "__main__":
    from padres_analytics.storage.db import connect

    if len(sys.argv) not in (2, 3):
        sys.exit("usage: python -m padres_analytics.export.players <dir> [db_path]")
    target = Path(sys.argv[1])
    db = Path(sys.argv[2]) if len(sys.argv) == 3 else None
    with connect(db, read_only=True) as c:
        res = export_players(c, target)
    n = check_players_dir(target)
    print(f"{len(res['written'])} 40-man players with bars ({n} files pass the allow-list)")
    print(f"older season only ({len(res['stale'])}): {', '.join(res['stale']) or 'none'}")
    print(f"no rows at all ({len(res['no_data'])}): {', '.join(res['no_data'])}")
    print(
        f"row but no bars ({len(res['missing_bars'])}): {', '.join(res['missing_bars']) or 'none'}"
    )
