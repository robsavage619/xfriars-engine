"""Player-page percentile bars: one allow-listed record per 40-man player.

Every number is a stored column copied as is; nothing is computed or rounded here. Percentiles
come from ``statcast_batter_percentile_ranks`` (Baseball Savant already ranks each mark 0 to
100), raw values and their denominators from the Savant leaderboard that holds that stat. A
mark with no stored raw value keeps ``value`` null. The site reads these files and draws the
bars.

The one computed pair is ``cohort_percentile`` and ``cohort_ranked``. Savant does not rank every
mark against the same hitters (max exit velocity and sprint speed take in everyone), so compare
marks, or players, only on the cohort pair. The cohort is the hitters Savant ranks on xwOBA that
season, its qualified hitters. A mark Savant already ranks on exactly that group copies its
percentile; one with a stored raw value is re-ranked within it; any other leaves both null.

Run ``python -m padres_analytics.export.players``.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from padres_analytics.config import PADRES_TEAM_ID, SWING_LENGTH_SEASONS
from padres_analytics.export import ExportError

if TYPE_CHECKING:
    import duckdb

STATCAST_FIRST_YEAR = 2015
SOURCE = "Baseball Savant percentile ranks"
SOURCE_EXPECTED = "Baseball Savant expected statistics"
SOURCE_CONTACT = "Baseball Savant exit velocity and barrels"
SOURCE_SPRINT = "Baseball Savant sprint speed"
COVERAGE_WINDOW = "Statcast, 2015 onward"

Unit = Literal["rate", "count", "percent", "mph", "ft_per_s"]

# source name -> (table, denominator column, what the denominator counts)
TABLES: dict[str, tuple[str, str | None, str | None]] = {
    SOURCE_EXPECTED: ("statcast_batting_expected", "pa", "plate appearances"),
    SOURCE_CONTACT: ("statcast_batter_exitvelo_barrels", "attempts", "batted balls"),
    SOURCE_SPRINT: ("statcast_sprint_speed", "competitive_runs", "competitive runs"),
}
# mark key -> (source, column, unit, has a stored denominator). The at-bats under xBA and
# xSLG are not stored, so those two carry a value and no denominator.
RAW: dict[str, tuple[str, str, Unit, bool]] = {
    "xwoba": (SOURCE_EXPECTED, "est_woba", "rate", True),
    "xba": (SOURCE_EXPECTED, "est_ba", "rate", False),
    "xslg": (SOURCE_EXPECTED, "est_slg", "rate", False),
    "brl": (SOURCE_CONTACT, "barrels", "count", True),
    "brl_percent": (SOURCE_CONTACT, "brl_percent", "percent", True),
    "exit_velocity": (SOURCE_CONTACT, "avg_hit_speed", "mph", True),
    "max_ev": (SOURCE_CONTACT, "max_hit_speed", "mph", True),
    "hard_hit_percent": (SOURCE_CONTACT, "hard_hit_percent", "percent", True),
    "sprint_speed": (SOURCE_SPRINT, "sprint_speed", "ft_per_s", True),
}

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
    """One bar: the stored percentile and, where stored, the raw number behind it."""

    key: str
    label: str
    percentile: int = Field(ge=0, le=100)
    ranked: int = Field(ge=1)
    """How many hitters Savant ranked on this mark that season: the comparison group."""
    value: float | None = None
    unit: Unit | None = None
    denominator: int | None = None
    denominator_label: str | None = None
    cohort_percentile: int | None = Field(default=None, ge=0, le=100)
    cohort_ranked: int | None = Field(default=None, ge=2)
    """The percentile and group size among the season's qualified hitters. Use to compare."""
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


def _raw(
    conn: duckdb.DuckDBPyConnection, pid: int, year: int, ranks_on: date
) -> dict[str, dict[str, Any]]:
    """Raw value and denominator per mark key, only from rows loaded with the ranks.

    A leaderboard whose own fetch failed keeps older rows, so a row loaded more than a day
    from the percentile row is left out rather than paired with it.
    """
    out: dict[str, dict[str, Any]] = {}
    for source, (table, denom_col, denom_label) in TABLES.items():
        keys = [k for k, spec in RAW.items() if spec[0] == source]
        cols = ", ".join([*(RAW[k][1] for k in keys), denom_col or "NULL", "ingested_at"])
        row = conn.execute(
            f"SELECT {cols} FROM {table} WHERE player_id = ? AND year = ?", [pid, year]
        ).fetchone()
        if row is None or row[-1] is None or abs((row[-1].date() - ranks_on).days) > 1:
            continue
        for key, value in zip(keys, row, strict=False):
            if value is None:
                continue
            _, _, unit, has_denom = RAW[key]
            out[key] = {"value": value, "unit": unit, "source": source}
            if has_denom and row[-2] is not None:
                out[key] |= {"denominator": int(row[-2]), "denominator_label": denom_label}
    return out


COHORT_MARK = "xwoba"  # Savant ranks it on qualified hitters only


def _cohorts(conn: duckdb.DuckDBPyConnection, year: int) -> dict[str, dict[int, float] | None]:
    """How each mark can be ranked within the season's qualified hitters.

    A key maps to None when Savant already ranks it on exactly that group, or to the group's
    raw values when it can be re-ranked. A key that can be neither is absent.
    """
    ids = {
        k: {
            int(r[0])
            for r in conn.execute(
                f"SELECT player_id FROM statcast_batter_percentile_ranks"
                f" WHERE year = ? AND {k} IS NOT NULL",
                [year],
            ).fetchall()
        }
        for k in LABELS
    }
    cohort = ids[COHORT_MARK]
    out: dict[str, dict[int, float] | None] = {}
    for key, ranked in ids.items():
        if len(cohort) < 2:
            break
        if ranked == cohort:
            out[key] = None
        elif key in RAW:
            source, column, _, _ = RAW[key]
            rows = conn.execute(
                f"SELECT p.player_id, x.{column} FROM statcast_batter_percentile_ranks p"
                f" JOIN {TABLES[source][0]} x ON x.player_id = p.player_id AND x.year = p.year"
                f" WHERE p.year = ? AND p.{COHORT_MARK} IS NOT NULL AND x.{column} IS NOT NULL"
                " AND abs(date_diff('day', p.ingested_at, x.ingested_at)) <= 1",
                [year],
            ).fetchall()
            if len(rows) == len(cohort):  # a partial group would not be the same comparison
                out[key] = {int(pid): float(v) for pid, v in rows}
    return out


def _rank_within(values: dict[int, float], pid: int, value: float) -> int:
    """Savant's percentile rule: the share of the other hitters below, from 1 to 100.

    It reproduces Savant's stored percentiles on the marks it ranks on qualified hitters.
    """
    others = [v for p, v in values.items() if p != pid]
    return max(1, round(100 * sum(v < value for v in others) / len(others)))


def _cohort_fields(
    groups: dict[str, dict[int, float] | None],
    key: str,
    pid: int,
    percentile: int,
    ranked: int,
    value: float | None,
) -> dict[str, int]:
    if key not in groups:
        return {}
    values = groups[key]
    if values is None:
        return {"cohort_percentile": percentile, "cohort_ranked": ranked}
    if value is None:
        return {}
    return {
        "cohort_percentile": _rank_within(values, pid, value),
        "cohort_ranked": len(values),
    }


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
    cohorts = {year: _cohorts(conn, year) for year in ranked}
    cur = conn.execute(
        f"SELECT player_id, player_name, year, ingested_at, {cols}"
        " FROM statcast_batter_percentile_ranks WHERE year >= ? ORDER BY year",
        [STATCAST_FIRST_YEAR],
    )
    for pid, name, year, ingested, *vals in cur.fetchall():
        raw = _raw(conn, int(pid), int(year), ingested.date())
        marks = [
            Mark(
                key=k,
                label=LABELS[k],
                percentile=_whole(v, f"{name} {year} {k}"),
                ranked=int(ranked[int(year)][k]),
                gloss=GLOSSES.get(k),
                neutral=k in NEUTRAL,
                **{f: x for f, x in raw.get(k, {}).items() if f != "source"},
            )
            for k, v in zip(LABELS, vals, strict=True)
            if v is not None
            # its gloss says longer bar, longer swing, which other seasons reverse
            and (k != "swing_length" or year in SWING_LENGTH_SEASONS)
        ]
        if not marks:
            continue
        marks = [
            m.model_copy(
                update=_cohort_fields(
                    cohorts[int(year)], m.key, int(pid), m.percentile, m.ranked, m.value
                )
            )
            for m in marks
        ]
        marks.sort(key=lambda m: (-m.percentile, m.label))
        if all(m.neutral for m in marks):
            continue
        results = _results(conn, int(pid), int(year))
        used = {str(raw[m.key]["source"]) for m in marks if m.key in raw}
        if results:
            used.add(SOURCE_EXPECTED)
        out[int(pid)] = PlayerBars(
            player_id=int(pid),
            name=str(name),
            season=int(year),
            latest_season=latest,
            sources=[SOURCE, *(t for t in TABLES if t in used)],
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
