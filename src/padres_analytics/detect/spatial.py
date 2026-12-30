"""Build spatial visual datasets (spray, …) from stored event-level Statcast.

Reads ``statcast_batted_balls`` and applies the canonical coordinate transform
and the rigor harness (n / coverage / handedness / park / caveat) the card face
requires. Keeps the transform in one place so every spatial card agrees.
"""

from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING

from padres_analytics.detect.candidates import (
    SpatialDataset,
    SpatialPoint,
    StatCandidate,
    make_candidate_id,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    import duckdb

# Statcast Gameday pixel → field-feet, home plate at origin, +y toward center.
_HC_X0 = 125.42
_HC_Y0 = 198.27
_HC_SCALE = 2.5

# Spray sample-size floor (below this, label as illustrative, not predictive).
_SPRAY_FLOOR = 50

_EXTRA_BASE = {"double", "triple"}


def _kind(events: str | None) -> str:
    """Map a Statcast ``events`` outcome to a spray fill class."""
    if events == "home_run":
        return "home_run"
    if events in _EXTRA_BASE:
        return events  # "double" / "triple" → gold (XBH)
    if events == "single":
        return "single"
    return "out"


def _through(conn: duckdb.DuckDBPyConnection, table: str, season: int) -> date:
    """The last regular-season game date stored in a Statcast table, else today."""
    row = conn.execute(
        f"SELECT MAX(game_date) FROM {table} WHERE season = ? AND game_type = 'R'", [season]
    ).fetchone()
    return row[0] if row and row[0] else date.today()


def _display_name(raw: str | None, fallback: str) -> str:
    """Turn Statcast's ``"Last, First"`` into ``"First Last"``."""
    if not raw:
        return fallback
    if ", " in raw:
        last, first = raw.split(", ", 1)
        return f"{first} {last}"
    return raw


def build_spray(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    season: int,
    *,
    vs_hand: str | None = None,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a spray-chart ``SpatialDataset`` for one hitter from stored events.

    Args:
        conn: Read connection to padres.db.
        player_id: MLBAM batter id.
        season: Season year.
        vs_hand: Filter to pitcher handedness ``"R"``/``"L"``; ``None`` = all.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="spray"), or ``None`` when no
        plottable batted balls exist (missing hit coordinates included).
    """
    # Regular season only — "2024 season" must not silently include spring training
    # (game_type 'S') or postseason ('F'/'D'/'L'/'W'), which would inflate the totals.
    sql = """
        SELECT player_name, events, stand, hc_x, hc_y
        FROM statcast_batted_balls
        WHERE player_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ?
          AND hc_x IS NOT NULL AND hc_y IS NOT NULL
    """
    params: list[object] = [player_id, season, as_of or date.max]
    if vs_hand in ("R", "L"):
        sql += " AND p_throws = ?"
        params.append(vs_hand)

    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    # A switch hitter's pull side flips with the side he bats from, so each ball is judged by
    # its own; the tinted half of the field is the side he bats from most.
    stands = [r[2] for r in rows]
    main = max(("R", "L"), key=stands.count)
    switch = len(set(stands)) > 1
    points: list[SpatialPoint] = []
    pull = 0
    for _name, events, stand, hc_x, hc_y in rows:
        x = (hc_x - _HC_X0) * _HC_SCALE
        y = (_HC_Y0 - hc_y) * _HC_SCALE
        points.append(SpatialPoint(x=round(x, 1), y=round(y, 1), kind=_kind(events)))
        # Pull side: RH batter pulls to left field (x<0); LH pulls to right (x>0).
        if (stand == "R" and x < 0) or (stand == "L" and x > 0):
            pull += 1

    n = len(points)
    pull_rate = pull / n if n else 0.0
    hand = {"R": "vs RHP", "L": "vs LHP"}.get(vs_hand or "", "vs all pitchers")
    note = (
        "Pulled: left of the dashed line batting righty, right of it batting lefty"
        if switch
        else "Dashed line splits the field in half; gold is his pull side"
    )
    if n < _SPRAY_FLOOR:
        note = f"Small sample ({n} batted balls), illustrative, not predictive · {note}"

    name = _display_name(name_raw, str(player_id))
    return SpatialDataset(
        card="spray",
        title=name,
        subtitle=f"Batted-ball spray · {season}",
        as_of=as_of or _through(conn, "statcast_batted_balls", season),
        points=points,
        n=n,
        coverage=f"{season} season",
        handedness=hand,
        park="All parks",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} spray ({n} BBE)",
        claim_scope=f"{season} season",
        player_id=player_id,
        hero={
            "value": f"{pull_rate:.0%}",
            "label": "Hit to his pull half",
            "context": f"{'left' if main == 'R' else 'right'} field",
            "switch": switch,  # no single field to name or point at
            "side": "left" if main == "R" else "right",
        },
    )


# League-average xwOBA on contact (xwOBACON), the neutral midpoint for hot/cold
# shading and the rolling reference line. ~.370 in the modern game.
_LEAGUE_XWOBACON = 0.370
_ROLL_WINDOW = 50  # batted balls in the rolling-xwOBA window

_FASTBALL = {"FF", "FA", "FT", "SI", "FC"}
_BREAKING = {"SL", "ST", "SV", "CU", "KC", "CS", "SC", "Sla", "KN"}
_OFFSPEED = {"CH", "FS", "FO", "EP"}


def _pitch_family(pt: str | None) -> str:
    if pt in _FASTBALL:
        return "fastball"
    if pt in _BREAKING:
        return "breaking"
    if pt in _OFFSPEED:
        return "offspeed"
    return "other"


def build_arsenal(
    conn: duckdb.DuckDBPyConnection,
    pitcher_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a pitch-movement (arsenal) ``SpatialDataset`` for one pitcher.

    Each point is one pitch: ``x`` = horizontal break, ``y`` = induced vertical
    break, both in INCHES (``pfx`` is feet → x12). Plotted from the catcher's POV
    for a single pitcher — no LHP/RHP mirroring, which would only matter when
    overlaying pitchers of opposite hands. Points carry their ``pitch_type`` (label)
    and ``release_speed`` (value) so the template can label clusters in-situ.

    Args:
        conn: Read connection to padres.db.
        pitcher_id: MLBAM pitcher id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="movement"), or ``None`` when the
        pitcher has no regular-season pitches with movement data.
    """
    rows = conn.execute(
        """
        SELECT pitcher_name, pitch_type, pfx_x, pfx_z, release_speed
        FROM statcast_pitches
        WHERE pitcher_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ?
          AND pfx_x IS NOT NULL AND pfx_z IS NOT NULL AND pitch_type IS NOT NULL
        """,
        [pitcher_id, season, as_of or date.max],
    ).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    points: list[SpatialPoint] = []
    counts: dict[str, int] = {}
    fb_velo: list[float] = []
    for _name, pt, pfx_x, pfx_z, velo in rows:
        points.append(
            SpatialPoint(
                x=round(pfx_x * 12.0, 1),  # feet → inches
                y=round(pfx_z * 12.0, 1),
                kind=_pitch_family(pt),
                label=pt,
                value=round(velo, 1) if velo is not None else None,
            )
        )
        counts[pt] = counts.get(pt, 0) + 1
        if _pitch_family(pt) == "fastball" and velo is not None:
            fb_velo.append(velo)

    n = len(points)
    primary = max(counts, key=lambda k: counts[k])
    primary_pct = counts[primary] / n
    n_types = len([pt for pt, c in counts.items() if c / n >= 0.02])  # ignore <2% noise
    avg_fb = sum(fb_velo) / len(fb_velo) if fb_velo else None

    if avg_fb is not None:
        hero = {
            "value": f"{avg_fb:.0f}",
            "label": "Avg Fastball (mph)",
            "context": f"{n_types} pitches · {primary} {primary_pct:.0%}",
        }
    else:
        hero = {
            "value": str(n_types),
            "label": "Pitch Types",
            "context": f"{primary} {primary_pct:.0%} primary",
        }

    note = "Horizontal & induced vertical break (in) · catcher's POV"
    if n < 200:
        note = f"Small sample ({n} pitches) — illustrative · {note}"

    name = _display_name(name_raw, str(pitcher_id))
    return SpatialDataset(
        card="movement",
        title=name,
        subtitle=f"Pitch arsenal · {season}",
        as_of=as_of or _through(conn, "statcast_pitches", season),
        points=points,
        hero=hero,
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        pov="Catcher's POV",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} arsenal ({n} pitches)",
        claim_scope=f"{season} season",
        player_id=pitcher_id,
    )


_ZONE_X = (-0.83, 0.83)  # rulebook zone half-width (ft)
_ZONE_Z = (1.5, 3.5)  # league-average zone vertical bounds (ft)
_CELL_FLOOR = 5  # batted balls per cell below which a cell is suppressed


def _cell(plate_x: float, plate_z: float) -> tuple[int, int] | None:
    """Map a pitch location to a 3x3 zone cell (col, row), catcher's POV.

    Statcast ``plate_x`` is already from the catcher's view (negative is the
    catcher's left), so columns run low→high. Returns None outside the zone.
    """
    if not (_ZONE_X[0] <= plate_x <= _ZONE_X[1] and _ZONE_Z[0] <= plate_z <= _ZONE_Z[1]):
        return None
    span_x = (_ZONE_X[1] - _ZONE_X[0]) / 3
    span_z = (_ZONE_Z[1] - _ZONE_Z[0]) / 3
    col = min(2, int((plate_x - _ZONE_X[0]) / span_x))
    row = min(2, int((_ZONE_Z[1] - plate_z) / span_z))  # row 0 = top (high z)
    return col, row


_SURFACE_X = (-1.45, 1.45)  # ft covered by the smoothed surface
_SURFACE_Z = (1.14, 3.72)
_SURFACE_SIZE = (58, 54)  # columns, rows (square 0.05 ft cells)
_BANDWIDTH = 0.28  # ft, gaussian kernel
_EDGE_FADE = 0.3  # ft over which the surface fades out at its border
_PRIOR_BALLS = 3.0  # league-average balls mixed into every point
_CIRCLE_AT = 0.420  # a cell must be this far above league to earn the circle


def _xwoba_surface(
    balls: list[tuple[float, float, float]],
) -> tuple[list[float | None], list[float]]:
    """Kernel-smoothed xwOBACON on a grid, shrunk toward league average.

    Args:
        balls: ``(plate_x, plate_z, xwoba)`` per ball in play.

    Returns:
        ``(values, alpha)``, row-major from the bottom row up. A value is
        ``None`` where weighted support is under :data:`_CELL_FLOOR` balls;
        alpha fades in from there to full at twice that.
    """
    cols, rows = _SURFACE_SIZE
    dx = (_SURFACE_X[1] - _SURFACE_X[0]) / cols
    dz = (_SURFACE_Z[1] - _SURFACE_Z[0]) / rows
    out: list[float | None] = []
    alpha: list[float] = []
    for r in range(rows):
        z = _SURFACE_Z[0] + (r + 0.5) * dz
        for c in range(cols):
            x = _SURFACE_X[0] + (c + 0.5) * dx
            weight = total = 0.0
            for px, pz, value in balls:
                k = math.exp(-((px - x) ** 2 + (pz - z) ** 2) / (2 * _BANDWIDTH**2))
                weight += k
                total += k * value
            edge = min(x - _SURFACE_X[0], _SURFACE_X[1] - x, z - _SURFACE_Z[0], _SURFACE_Z[1] - z)
            fade = min(1.0, max(0.0, weight / _CELL_FLOOR - 1)) * min(1.0, edge / _EDGE_FADE)
            alpha.append(round(fade, 2))
            if weight < _CELL_FLOOR:
                out.append(None)
                continue
            shrunk = (total + _PRIOR_BALLS * _LEAGUE_XWOBACON) / (weight + _PRIOR_BALLS)
            out.append(round(shrunk, 4))
    return out, alpha


def _rate(value: float) -> str:
    """Format a rate stat the way baseball prints it: ``.371``."""
    return f"{value:.3f}".removeprefix("0")


def _zone_name(col: int, row: int, stand: str | None) -> str:
    """Plain name for a catcher's-view cell, e.g. ``middle-in``."""
    height = ("up", "middle", "down")[row]
    if stand is None:
        side = ("catcher's left", "middle", "catcher's right")[col]
    else:
        # A right-handed batter stands on the catcher's left.
        sides = ("in", "middle", "away") if stand == "R" else ("away", "middle", "in")
        side = sides[col]
    if side == "middle":
        return "middle-middle" if row == 1 else f"{height}-middle"
    return f"{height}-{side}"


def _zone_hero(
    best: SpatialPoint | None,
    points: list[SpatialPoint],
    stand: str | None,
    overall: float,
) -> dict[str, str]:
    """Lead with the standout zone when there is one, else the overall rate."""
    baseline = f"MLB average {_rate(_LEAGUE_XWOBACON)}"
    if best is None or best.value is None:
        return {"value": _rate(overall), "label": "xwOBA / Contact", "context": baseline}
    low = min((p for p in points if p.value is not None), key=lambda p: p.value or 0.0)
    first = f"{best.label} balls in play"
    if low is not best and low.value is not None:
        name = _zone_name(int(low.x), int(low.y), stand)
        first += f" · coldest {_rate(low.value)} {name}"
    return {
        "value": _rate(best.value),
        "label": f"{_zone_name(int(best.x), int(best.y), stand)} xwOBA on contact",
        # two lines on the card; the template keeps the break
        "context": f"{first}\nAll contact {_rate(overall)} · {baseline}",
    }


def build_hot_cold(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a hot/cold zone ``SpatialDataset`` — xwOBA on contact by zone cell.

    Shades a 3x3 in-zone grid by mean ``estimated_woba_using_speedangle`` of balls
    in play whose pitch was located in that cell, from the catcher's POV. Cells with
    fewer than :data:`_CELL_FLOOR` batted balls are suppressed (value ``None``) — the
    honesty mechanism that keeps a 1-ball cell from screaming red.

    Args:
        conn: Read connection to padres.db.
        player_id: MLBAM batter id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="hotcold") with one point per filled
        cell, or ``None`` when no in-zone contact with location + xwOBA exists.
    """
    rows = conn.execute(
        """
        SELECT player_name, plate_x, plate_z, estimated_woba, stand
        FROM statcast_batted_balls
        WHERE player_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ?
          AND plate_x IS NOT NULL AND plate_z IS NOT NULL AND estimated_woba IS NOT NULL
        """,
        [player_id, season, as_of or date.max],
    ).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    cells: dict[tuple[int, int], list[float]] = {}
    overall: list[float] = []
    for _name, px, pz, xwoba, _stand in rows:
        overall.append(xwoba)
        cell = _cell(px, pz)
        if cell is not None:
            cells.setdefault(cell, []).append(xwoba)

    if not cells:
        return None

    points: list[SpatialPoint] = []
    for (col, row), vals in cells.items():
        n_cell = len(vals)
        mean = sum(vals) / n_cell
        points.append(
            SpatialPoint(
                x=float(col),
                y=float(row),
                value=round(mean, 3) if n_cell >= _CELL_FLOOR else None,
                label=str(n_cell),
            )
        )

    n = len(overall)
    overall_xwoba = sum(overall) / n
    note = (
        "xwOBA: expected value of a batted ball, from exit speed and angle · "
        "the grid counts pitches in the zone only"
    )
    if any(p.value is None for p in points):
        note += f" · blank cells have under {_CELL_FLOOR} batted balls"
    if n < 150:
        note = f"Small sample ({n} BBE) — illustrative · {note}"

    stands = {row[4] for row in rows}
    best = max(
        (p for p in points if p.value is not None and p.value >= _CIRCLE_AT),
        key=lambda p: p.value or 0.0,
        default=None,
    )
    values, alpha = _xwoba_surface([(r[1], r[2], r[3]) for r in rows])
    stand = stands.pop() if len(stands) == 1 else None
    surface = {
        "x": _SURFACE_X,
        "z": _SURFACE_Z,
        "cols": _SURFACE_SIZE[0],
        "rows": _SURFACE_SIZE[1],
        "values": values,
        "alpha": alpha,
        "balls": [(round(r[1], 2), round(r[2], 2)) for r in rows],
        "league": _LEAGUE_XWOBACON,
        # None for switch hitters: "inside" flips with the batter's side.
        "stand": stand,
        "circle": (best.x, best.y) if best else None,
    }

    name = _display_name(name_raw, str(player_id))
    return SpatialDataset(
        card="hotcold",
        surface=surface,
        title=name,
        subtitle=f"Hot & cold zones · {season}",
        as_of=as_of or _through(conn, "statcast_batted_balls", season),
        points=points,
        hero=_zone_hero(best, points, stand, overall_xwoba),
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        pov="Catcher's POV",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} hot/cold zones ({n} BBE)",
        claim_scope=f"{season} season",
        player_id=player_id,
    )


_SWING_DESC = frozenset(
    {
        "swinging_strike",
        "swinging_strike_blocked",
        "foul",
        "foul_tip",
        "hit_into_play",
        "foul_bunt",
        "missed_bunt",
        "bunt_foul_tip",
    }
)
# Attack regions by Chebyshev distance from zone center (1.0 = rulebook edge) —
# gives nested square rings (heart → shadow → chase → waste), matching Savant.
_REGION_BOUNDS = (("heart", 0.67), ("shadow", 1.33), ("chase", 2.0))
_REGION_ORDER = ("heart", "shadow", "chase", "waste")


def _attack_region(
    plate_x: float, plate_z: float, sz_top: float | None, sz_bot: float | None
) -> str:
    """Classify a pitch into a Savant-style attack region from its plate location."""
    zc = (sz_top + sz_bot) / 2 if sz_top and sz_bot else 2.5
    zhh = (sz_top - sz_bot) / 2 if sz_top and sz_bot and sz_top > sz_bot else 1.0
    r = max(abs(plate_x) / 0.83, abs(plate_z - zc) / zhh)
    for name, bound in _REGION_BOUNDS:
        if r <= bound:
            return name
    return "waste"


_FAST_SWING_MPH = 75.0  # Statcast's "fast swing" threshold


def build_bat_speed(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a bat-tracking (swing-speed) ``SpatialDataset`` for one hitter.

    A distribution of swing speeds (bat tracking, from July 14, 2023), binned at 2 mph. Hero =
    average bat speed; context carries fast-swing rate (>= 75 mph) and swing length.
    Only 2023 is a partial season.

    Args:
        conn: Read connection to padres.db.
        player_id: MLBAM batter id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="batspeed"), or ``None`` when the
        hitter has no tracked swings.
    """
    # Competitive swings only — exclude checked swings / bunts (bat_speed < 50),
    # matching Savant's bat-speed methodology (and avoiding a clamped-bin spike).
    rows = conn.execute(
        """
        SELECT batter_name, bat_speed, swing_length
        FROM statcast_batter_pitches
        WHERE batter_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ? AND bat_speed >= 50
        """,
        [player_id, season, as_of or date.max],
    ).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    speeds = [r[1] for r in rows]
    lengths = [r[2] for r in rows if r[2] is not None]
    n = len(speeds)
    avg_speed = sum(speeds) / n
    fast = sum(1 for s in speeds if s >= _FAST_SWING_MPH) / n
    avg_len = sum(lengths) / len(lengths) if lengths else None

    # 2 mph bins from 50 to 90, value = swings in the bin.
    lo, hi, step = 50, 90, 2
    bins: dict[int, int] = {}
    for s in speeds:
        b = max(lo, min(hi - step, int((s - lo) // step) * step + lo))
        bins[b] = bins.get(b, 0) + 1
    points = [
        SpatialPoint(x=float(b + step / 2), y=0.0, value=float(c)) for b, c in sorted(bins.items())
    ]

    note = "Competitive swings (50+ mph) · fast = 75+ mph"
    if season == 2023:
        note += " · bat tracking began July 14, 2023"
    if n < 100:
        note = f"Small sample ({n} swings) — illustrative · {note}"

    ctx = f"{fast:.0%} fast swings"
    if avg_len is not None:
        ctx += f" · {avg_len:.1f} ft swing"
    name = _display_name(name_raw, str(player_id))
    return SpatialDataset(
        card="batspeed",
        title=name,
        subtitle=f"Bat speed · {season}",
        as_of=as_of or _through(conn, "statcast_batter_pitches", season),
        points=points,
        hero={"value": f"{avg_speed:.1f}", "label": "Avg Bat Speed (mph)", "context": ctx},
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} bat speed ({avg_speed:.1f} mph, {n} swings)",
        claim_scope=f"{season} season",
        player_id=player_id,
    )


def build_swing_take(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a swing/take run-value ``SpatialDataset`` for one hitter.

    Buckets every faced pitch into an attack region (heart/shadow/chase/waste) and
    sums ``delta_run_exp`` (batter-perspective run value) per region. The hero is
    the hitter's total run value for the season. Attack regions are reconstructed
    from plate location (Chebyshev distance from the rulebook zone), labeled as
    such on the card.

    Args:
        conn: Read connection to padres.db.
        player_id: MLBAM batter id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="swingtake") with one point per
        region, or ``None`` when no faced pitches with run value exist.
    """
    rows = conn.execute(
        """
        SELECT batter_name, plate_x, plate_z, sz_top, sz_bot, description, delta_run_exp
        FROM statcast_batter_pitches
        WHERE batter_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ?
          AND plate_x IS NOT NULL AND plate_z IS NOT NULL AND delta_run_exp IS NOT NULL
        """,
        [player_id, season, as_of or date.max],
    ).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    agg: dict[str, dict[str, float]] = {
        r: {"rv": 0.0, "n": 0.0, "swing_n": 0.0} for r in _REGION_ORDER
    }
    total_rv = 0.0
    swings = 0
    for _name, px, pz, st, sb, desc, dre in rows:
        region = _attack_region(px, pz, st, sb)
        a = agg[region]
        a["rv"] += dre
        a["n"] += 1
        total_rv += dre
        if desc in _SWING_DESC:
            a["swing_n"] += 1
            swings += 1

    n = len(rows)
    points: list[SpatialPoint] = []
    for idx, region in enumerate(_REGION_ORDER):
        a = agg[region]
        swing_pct = a["swing_n"] / a["n"] if a["n"] else 0.0
        points.append(
            SpatialPoint(
                x=float(idx),
                y=0.0,
                kind=region,
                value=round(a["rv"], 1),
                label=f"{int(a['n'])}|{swing_pct:.2f}",
            )
        )

    swing_rate = swings / n if n else 0.0
    name = _display_name(name_raw, str(player_id))
    return SpatialDataset(
        card="swingtake",
        title=name,
        subtitle=f"Swing / take run value · {season}",
        as_of=as_of or _through(conn, "statcast_batter_pitches", season),
        points=points,
        hero={
            "value": f"{total_rv:+.0f}",
            "label": "Run Value",
            "context": f"{n} pitches · {swing_rate:.0%} swing",
        },
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        pov="Catcher's POV",
        note="Run value by attack region (reconstructed from location) · + favors hitter",
        source="Baseball Savant",
        headline=f"{name} {season} swing/take run value ({total_rv:+.0f})",
        claim_scope=f"{season} season",
        player_id=player_id,
    )


def build_rolling(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a rolling-xwOBA ``SpatialDataset`` for one hitter (Savant-style form).

    A line of the trailing-``_ROLL_WINDOW``-BBE mean of ``estimated_woba``, in
    chronological order — the "is he heating up or cooling off" curve. Each point
    is ``x`` = batted-ball index, ``y`` = rolling xwOBA on contact.

    Args:
        conn: Read connection to padres.db.
        player_id: MLBAM batter id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="rolling"), or ``None`` when too few
        batted balls exist to trace a trend.
    """
    rows = conn.execute(
        """
        SELECT player_name, estimated_woba
        FROM statcast_batted_balls
        WHERE player_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ? AND estimated_woba IS NOT NULL
        ORDER BY game_date, at_bat_number, pitch_number
        """,
        [player_id, season, as_of or date.max],
    ).fetchall()
    if len(rows) < 20:
        return None

    name_raw = rows[0][0]
    vals = [r[1] for r in rows]
    n = len(vals)
    window = min(_ROLL_WINDOW, max(10, n // 4))

    points: list[SpatialPoint] = []
    for i in range(window, n + 1):
        mean = sum(vals[i - window : i]) / window
        points.append(SpatialPoint(x=float(i), y=round(mean, 3)))

    season_x = sum(vals) / n
    note = f"{window}-BBE rolling xwOBA on contact · MLB avg ~{_rate(_LEAGUE_XWOBACON)}"
    if n < 100:
        note = f"Small sample ({n} BBE) — illustrative · {note}"

    name = _display_name(name_raw, str(player_id))
    return SpatialDataset(
        card="rolling",
        title=name,
        subtitle=f"Rolling xwOBACON · {season}",
        as_of=as_of or _through(conn, "statcast_batted_balls", season),
        points=points,
        hero={
            "value": _rate(season_x),
            "label": "xwOBA / Contact",
            "context": f"{n} BBE · {window}-BBE window",
        },
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} rolling xwOBACON ({n} BBE)",
        claim_scope=f"{season} season",
        player_id=player_id,
    )


def build_release(
    conn: duckdb.DuckDBPyConnection,
    pitcher_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a release-point ``SpatialDataset`` for one pitcher (Savant-style).

    Each point is one pitch: ``x`` = horizontal release, ``y`` = release height,
    both in feet, plotted from the catcher's POV (the template flips x). A tight
    cluster = a repeatable arm slot; spread by pitch type can signal tipping.

    Args:
        conn: Read connection to padres.db.
        pitcher_id: MLBAM pitcher id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="release"), or ``None`` when the
        pitcher has no regular-season pitches with release data.
    """
    rows = conn.execute(
        """
        SELECT pitcher_name, pitch_type, release_pos_x, release_pos_z, release_speed
        FROM statcast_pitches
        WHERE pitcher_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ?
          AND release_pos_x IS NOT NULL AND release_pos_z IS NOT NULL
          AND pitch_type IS NOT NULL
        """,
        [pitcher_id, season, as_of or date.max],
    ).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    points: list[SpatialPoint] = []
    heights: list[float] = []
    counts: dict[str, int] = {}
    for _name, pt, rx, rz, velo in rows:
        points.append(
            SpatialPoint(
                x=round(rx, 3),
                y=round(rz, 3),
                kind=_pitch_family(pt),
                label=pt,
                value=round(velo, 1) if velo is not None else None,
            )
        )
        heights.append(rz)
        counts[pt] = counts.get(pt, 0) + 1

    n = len(points)
    avg_h = sum(heights) / n
    n_types = len([pt for pt, c in counts.items() if c / n >= 0.02])

    note = "Where the ball leaves the hand · catcher's POV · tight cluster = repeatable slot"
    if n < 200:
        note = f"Small sample ({n} pitches) — illustrative · {note}"

    name = _display_name(name_raw, str(pitcher_id))
    return SpatialDataset(
        card="release",
        title=name,
        subtitle=f"Release point · {season}",
        as_of=as_of or _through(conn, "statcast_pitches", season),
        points=points,
        hero={
            "value": f"{avg_h:.1f}",
            "label": "Release Height (ft)",
            "context": f"{n} pitches · {n_types} types",
        },
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        pov="Catcher's POV",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} release point ({n} pitches)",
        claim_scope=f"{season} season",
        player_id=pitcher_id,
    )


def build_zone(
    conn: duckdb.DuckDBPyConnection,
    pitcher_id: int,
    season: int,
    *,
    pitch_type: str | None = None,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a pitch-location density ``SpatialDataset`` for one pitcher.

    Points are ``x=plate_x`` (already the **catcher's POV**, plotted as is),
    ``y=plate_z``, both in feet. The hero is
    the in-zone rate against the league-average strike zone (a pitcher's aggregate
    card crosses many batters, so a fixed reference zone is correct here).

    Args:
        conn: Read connection to padres.db.
        pitcher_id: MLBAM pitcher id.
        season: Season year.
        pitch_type: Restrict to one pitch type (e.g. "SL"); ``None`` = all.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="zone"), or ``None`` when the pitcher
        has no regular-season pitches with location data.
    """
    sql = """
        SELECT pitcher_name, plate_x, plate_z
        FROM statcast_pitches
        WHERE pitcher_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ?
          AND plate_x IS NOT NULL AND plate_z IS NOT NULL
    """
    params: list[object] = [pitcher_id, season, as_of or date.max]
    if pitch_type:
        sql += " AND pitch_type = ?"
        params.append(pitch_type)

    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    points: list[SpatialPoint] = []
    in_zone = 0
    for _name, px, pz in rows:
        points.append(SpatialPoint(x=round(px, 3), y=round(pz, 3)))
        if abs(px) <= 0.83 and 1.5 <= pz <= 3.5:
            in_zone += 1

    n = len(points)
    zone_pct = in_zone / n if n else 0.0
    label = pitch_type or "All pitches"
    note = "Location density · catcher's POV · strike zone = league avg"
    if n < 100:
        note = f"Small sample ({n} pitches) — illustrative · {note}"

    name = _display_name(name_raw, str(pitcher_id))
    return SpatialDataset(
        card="zone",
        title=name,
        subtitle=f"{label} location · {season}",
        as_of=as_of or _through(conn, "statcast_pitches", season),
        points=points,
        hero={"value": f"{zone_pct:.0%}", "label": "In Zone", "context": f"{label} · {n} pitches"},
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        pov="Catcher's POV",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} {label} location ({n} pitches)",
        claim_scope=f"{season} season",
        player_id=pitcher_id,
    )


def build_launch(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a launch-angle / exit-velo ``SpatialDataset`` for one hitter.

    Each point is ``x=launch_angle`` (deg), ``y=launch_speed`` (mph). Barrels are
    Statcast's own classification (``launch_speed_angle == 6``) — not an eyeballed
    EV/LA wedge — so the barrel rate is authoritative. The template draws only the
    fixed reference lines (sweet-spot band 8-32 deg, hard-hit 95 mph).

    Args:
        conn: Read connection to padres.db.
        player_id: MLBAM batter id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="launch"), or ``None`` when the hitter
        has no batted balls with both launch angle and exit velocity.
    """
    rows = conn.execute(
        """
        SELECT player_name, launch_angle, launch_speed, launch_speed_angle, events
        FROM statcast_batted_balls
        WHERE player_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ?
          AND launch_angle IS NOT NULL AND launch_speed IS NOT NULL
        """,
        [player_id, season, as_of or date.max],
    ).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    points: list[SpatialPoint] = []
    barrels = 0
    hard = 0
    for _name, la, ev, lsa, _events in rows:
        if lsa == 6:
            barrels += 1
            kind = "barrel"
        elif ev >= 95:
            kind = "hard_hit"
        else:
            kind = "soft"
        if ev >= 95:
            hard += 1  # hard-hit% includes barrels
        points.append(SpatialPoint(x=round(la, 1), y=round(ev, 1), kind=kind))

    n = len(points)
    brl_pct = barrels / n if n else 0.0
    hh_pct = hard / n if n else 0.0

    note = "Barrel = Statcast classification · sweet spot 8-32° · hard-hit 95+ mph"
    if n < 40:
        note = f"Small sample ({n} batted balls), illustrative, not predictive · {note}"

    name = _display_name(name_raw, str(player_id))
    return SpatialDataset(
        card="launch",
        title=name,
        subtitle=f"Launch angle / exit velo · {season}",
        as_of=as_of or _through(conn, "statcast_batted_balls", season),
        points=points,
        hero={
            "value": f"{brl_pct:.1%}",
            "label": "Barrel Rate",
            "context": f"{barrels} barrels · {hh_pct:.0%} hard-hit",
        },
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} launch profile ({n} BBE)",
        claim_scope=f"{season} season",
        player_id=player_id,
    )


def build_hr_spray(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Assemble a home-run spray ``SpatialDataset`` — landing spots + true distance.

    Distance is Statcast's ``hit_distance_sc`` (a trajectory model), never derived
    from the landing coordinates. The longest HR is labeled on the card.

    Args:
        conn: Read connection to padres.db.
        player_id: MLBAM batter id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        A validated ``SpatialDataset`` (card="hr"), or ``None`` when the hitter
        has no plottable regular-season home runs.
    """
    rows = conn.execute(
        """
        SELECT player_name, hc_x, hc_y, hit_distance_sc
        FROM statcast_batted_balls
        WHERE player_id = ? AND season = ? AND game_type = 'R'
          AND game_date <= ?
          AND events = 'home_run'
        """,
        [player_id, season, as_of or date.max],
    ).fetchall()
    if not rows:
        return None

    name_raw = rows[0][0]
    longest = max((r[3] for r in rows if r[3] is not None), default=None)
    dists = [r[3] for r in rows if r[3] is not None]
    avg_dist = sum(dists) / len(dists) if dists else None

    points: list[SpatialPoint] = []
    for _name, hc_x, hc_y, dist in rows:
        if hc_x is None or hc_y is None:
            continue
        x = round((hc_x - _HC_X0) * _HC_SCALE, 1)
        y = round((_HC_Y0 - hc_y) * _HC_SCALE, 1)
        label = f"{dist:.0f} ft" if (dist is not None and dist == longest) else None
        points.append(SpatialPoint(x=x, y=y, kind="home_run", value=dist, label=label))
    if not points:
        return None

    n = len(rows)  # every homer counts; one with no landing spot is counted, not drawn
    note = "Landing direction · distance = Statcast hit_distance_sc (true carry)"
    if n > len(points):
        note += f" · {n - len(points)} without a landing spot not drawn"
    name = _display_name(name_raw, str(player_id))
    ctx = ""
    if longest is not None:
        ctx = f"Longest {longest:.0f} ft"
        if avg_dist is not None:
            ctx += f" · avg {avg_dist:.0f} ft"
    return SpatialDataset(
        card="hr",
        title=name,
        subtitle=f"Home-run spray · {season}",
        as_of=as_of or _through(conn, "statcast_batted_balls", season),
        points=points,
        hero={"value": str(n), "label": "Home Runs", "context": ctx},
        n=n,
        coverage=f"{season} season",
        handedness="All",
        park="All parks",
        note=note,
        source="Baseball Savant",
        headline=f"{name} {season} home runs ({n})",
        claim_scope=f"{season} season",
        player_id=player_id,
    )


# ── Registry: card name → builder, so the pipeline can pick a visual by name ────

SPATIAL_BUILDERS: dict[str, Callable[..., SpatialDataset | None]] = {
    "spray": build_spray,
    "hr": build_hr_spray,
    "launch": build_launch,
    "movement": build_arsenal,
    "zone": build_zone,
    "hotcold": build_hot_cold,
    "release": build_release,
    "rolling": build_rolling,
    "swingtake": build_swing_take,
    "batspeed": build_bat_speed,
}

# Which source table each card draws from — for structural provenance.
_CARD_SOURCE = {
    "spray": "statcast_batted_balls",
    "hr": "statcast_batted_balls",
    "launch": "statcast_batted_balls",
    "hotcold": "statcast_batted_balls",
    "rolling": "statcast_batted_balls",
    "movement": "statcast_pitches",
    "zone": "statcast_pitches",
    "release": "statcast_pitches",
    "swingtake": "statcast_batter_pitches",
    "batspeed": "statcast_batter_pitches",
}


def build_spatial(
    conn: duckdb.DuckDBPyConnection,
    card: str,
    player_id: int,
    season: int,
    *,
    as_of: date | None = None,
) -> SpatialDataset | None:
    """Dispatch to the builder registered for ``card`` (the pipeline entry point).

    Args:
        conn: Read connection to padres.db.
        card: A key in :data:`SPATIAL_BUILDERS`.
        player_id: MLBAM id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.

    Returns:
        The built ``SpatialDataset``, or ``None`` when the data is insufficient.

    Raises:
        KeyError: If ``card`` is not a registered spatial card.
    """
    if card not in SPATIAL_BUILDERS:
        raise KeyError(f"Unknown spatial card {card!r}. Known: {sorted(SPATIAL_BUILDERS)}")
    return SPATIAL_BUILDERS[card](conn, player_id, season, as_of=as_of)


def emit_spatial_candidate(
    conn: duckdb.DuckDBPyConnection,
    card: str,
    player_id: int,
    season: int,
    *,
    as_of: date | None = None,
    novelty_score: float = 1.0,
) -> StatCandidate | None:
    """Build a spatial card and wrap it as a ``StatCandidate`` for the draft pipeline.

    The candidate carries the full ``SpatialDataset`` dump as ``facts_json`` (so the
    draft renderer and digit-audit can use it) plus structural provenance (the source
    table + as_of), which is what Path B verification checks for spatial payloads.

    Args:
        conn: Read connection to padres.db.
        card: A registered spatial card name.
        player_id: MLBAM id.
        season: Season year.
        as_of: Card date; later games are left out. Defaults to the last stored game.
        novelty_score: Score for the emit threshold (explicit requests default high).

    Returns:
        A ``StatCandidate`` (payload_kind="spatial"), or ``None`` when the card has
        insufficient data to build.
    """
    dataset = build_spatial(conn, card, player_id, season, as_of=as_of)
    if dataset is None:
        return None

    facts = dataset.model_dump(mode="json")
    subject = f"{dataset.title}|{card}"
    provenance = [
        {
            "source_table": _CARD_SOURCE.get(card, "statcast"),
            "as_of": str(dataset.as_of),
            "metric": card,
            "player_id": player_id,
            "season": season,
        }
    ]
    return StatCandidate(
        candidate_id=make_candidate_id(f"spatial.{card}", subject, facts),
        detector=f"spatial.{card}",
        subject=subject,
        as_of=dataset.as_of,
        category="season",
        payload_kind="spatial",
        facts_json=facts,
        provenance_json=provenance,
        coverage_window=dataset.coverage,
        claim_scope=dataset.claim_scope,
        novelty_score=novelty_score,
    )
