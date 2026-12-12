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
SOURCE_EXPECTED = "Baseball Savant expected statistics"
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
    "bb_percent": "Walk rate (BB %)",
    "whiff_percent": "Whiff %",
    "chase_percent": "Chase %",
    "arm_strength": "Arm strength",
    "sprint_speed": "Sprint speed",
    "oaa": "Outs above average",
    "bat_speed": "Bat speed",
    "squared_up_rate": "Squared-up %",
    "swing_length": "Swing length",
}


GLOSSES: dict[str, str] = {
    "brl": "A barrel is a ball hit hard and at the ideal angle, the kind that usually goes for "
    "extra bases. This counts them.",
    "brl_percent": "The share of batted balls that were barrels.",
    "hard_hit_percent": "The share of batted balls hit very hard.",
    "xwoba": "What the contact should have been worth, judged by how hard and at what angle "
    "the ball was hit, with no credit for lucky bounces or where fielders stood.",
    "xba": "The batting average the contact should have earned, from exit speed and launch angle.",
    "xslg": "The slugging the contact should have earned, from exit speed and launch angle.",
    "xiso": "The extra-base power the contact should have earned: slugging with the singles "
    "taken out.",
    "xobp": "How often a hitter should reach base, given the quality of contact and the walks.",
    "oaa": "The outs a fielder saves compared with an average fielder at the same position.",
    "k_percent": "Ranked so a longer bar means fewer strikeouts.",
    "chase_percent": "Ranked so a longer bar means fewer swings at pitches outside the zone.",
    "whiff_percent": "Ranked so a longer bar means fewer swings that miss.",
    "squared_up_rate": "How often a swing meets the ball as solidly as that swing speed allows.",
    "swing_length": "How far the bat travels before it meets the ball. A longer bar is a longer "
    "swing, which is not good or bad on its own.",
}
NEUTRAL = frozenset({"swing_length"})


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Mark(_Strict):
    """One bar: a label and the stored percentile on the 0 to 100 axis."""

    key: str
    label: str
    percentile: int = Field(ge=0, le=100)
    ranked: int = Field(ge=1)
    """How many hitters Savant ranked on this mark that season: the comparison group."""
    gloss: str | None = None
    neutral: bool = False


class Results(_Strict):
    """Stored results next to what the contact should have earned, for the same season."""

    pa: int
    ba: float | None
    est_ba: float | None
    woba: float | None
    est_woba: float | None
    padres_pa: int


class PlayerBars(_Strict):
    """The allow-list for a player page's bars."""

    player_id: int
    name: str
    kind: Literal["player_percentiles"] = "player_percentiles"
    season: int = Field(ge=STATCAST_FIRST_YEAR)
    latest_season: int = Field(ge=STATCAST_FIRST_YEAR)
    sources: list[str] = Field(min_length=1)
    coverage_window: str
    through: date
    finding: str = Field(min_length=1)
    results: Results | None = None
    marks: list[Mark] = Field(min_length=1)


def ordinal(n: int) -> str:
    """Return ``n`` with its English ordinal suffix."""
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def finding(marks: list[Mark]) -> str:
    """Name the best and weakest mark from the stored percentiles, nothing else.

    Marks with no better direction (``neutral``) never count as best or weakest.
    """
    ranked = [m for m in marks if not m.neutral]
    best, worst = ranked[0], ranked[-1]
    text = f"{best.label} is the high mark, in the {ordinal(best.percentile)} percentile."
    if worst is best:
        return text
    text += f" {worst.label} is the low, in the {ordinal(worst.percentile)}."
    return text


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


def _results(conn: duckdb.DuckDBPyConnection, pid: int, year: int) -> Results | None:
    row = conn.execute(
        "SELECT pa, ba, est_ba, woba, est_woba FROM statcast_batting_expected"
        " WHERE player_id = ? AND year = ?",
        [pid, year],
    ).fetchone()
    if row is None or row[0] is None:
        return None
    with_club = conn.execute(
        "SELECT COALESCE(SUM(pa), 0) FROM player_season_batting"
        " WHERE player_id = ? AND season = ? AND team_id = ?",
        [pid, year, PADRES_TEAM_ID],
    ).fetchone()
    return Results(
        pa=int(row[0]),
        ba=row[1],
        est_ba=row[2],
        woba=row[3],
        est_woba=row[4],
        padres_pa=int(with_club[0]) if with_club else 0,
    )


def _bars(conn: duckdb.DuckDBPyConnection, latest: int) -> dict[int, PlayerBars]:
    """Each player's bars from his latest ranked season that has any mark."""
    cols = ", ".join(LABELS)
    out: dict[int, PlayerBars] = {}
    counts = ", ".join(f"COUNT({k})" for k in LABELS)
    ranked = {
        int(year): dict(zip(LABELS, ns, strict=True))
        for year, *ns in conn.execute(
            f"SELECT year, {counts} FROM statcast_batter_percentile_ranks"
            " WHERE year >= ? GROUP BY year",
            [STATCAST_FIRST_YEAR],
        ).fetchall()
    }
    cur = conn.execute(
        f"SELECT player_id, player_name, year, ingested_at, {cols}"
        " FROM statcast_batter_percentile_ranks WHERE year >= ? ORDER BY year",
        [STATCAST_FIRST_YEAR],
    )
    for pid, name, year, ingested, *vals in cur.fetchall():
        marks = [
            Mark(
                key=k,
                label=LABELS[k],
                percentile=_whole(v, f"{name} {year} {k}"),
                ranked=int(ranked[int(year)][k]),
                gloss=GLOSSES.get(k),
                neutral=k in NEUTRAL,
            )
            for k, v in zip(LABELS, vals, strict=True)
            if v is not None
        ]
        if not marks:
            continue
        marks.sort(key=lambda m: (-m.percentile, m.label))
        if all(m.neutral for m in marks):
            continue
        results = _results(conn, int(pid), int(year))
        out[int(pid)] = PlayerBars(
            player_id=int(pid),
            name=str(name),
            season=int(year),
            latest_season=latest,
            sources=[SOURCE, *([SOURCE_EXPECTED] if results else [])],
            coverage_window=COVERAGE_WINDOW,
            through=ingested.date(),
            finding=finding(marks),
            results=results,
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
    bars = _bars(conn, latest)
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
            rec = bars[pid].model_copy(update={"name": name})
            (out_dir / f"{pid}.json").write_text(rec.model_dump_json(indent=2), encoding="utf-8")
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
