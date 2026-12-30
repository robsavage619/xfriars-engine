"""Statcast-powered detectors.

Four detectors pulling from Statcast tables and hist.bwar_player_seasons:

  statcast_profile  — Percentile bar chart for notable Padre hitters
  xstats_unlucky    — MLB xwOBA-wOBA gap leaderboard (biggest underperformers)
  sprint_speed      — MLB sprint-speed leaderboard
  barrel_rate       — MLB barrel-rate leaderboard

Table resolution: for each Statcast table, ``_tbl()`` checks main. (padres.db,
populated by ``pad ingest statcast``) first and falls back to hist. (trades.db).
This means detectors automatically use the most current data available.
"""

from __future__ import annotations

import logging
from datetime import date

import duckdb

from padres_analytics.detect.base import explain, register
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    RarityEvidence,
    StatCandidate,
    TablePayload,
    make_candidate_id,
)
from padres_analytics.detect.sql import available_padre_ids as _padre_ids
from padres_analytics.detect.sql import fmt_name as _fmt_name
from padres_analytics.detect.sql import max_year as _max_year
from padres_analytics.detect.sql import ordinal as _ordinal
from padres_analytics.detect.sql import resolve_table as _tbl
from padres_analytics.storage.coverage import default_season

logger = logging.getLogger(__name__)

# Statcast percentile rank columns to include in the player profile card.
# Tuples: (column_name, display_label)
# All columns are "higher = better" percentile ranks (0-100).
_PROFILE_METRICS: list[tuple[str, str]] = [
    ("xwoba", "xwOBA"),
    ("exit_velocity", "Exit Velo"),
    ("brl_percent", "Barrel %"),
    ("hard_hit_percent", "Hard Hit %"),
    ("sprint_speed", "Sprint Speed"),
    ("k_percent", "Strikeout Avoidance"),
]

# The real stat behind each percentile:
# percentile column -> (table, season column, SQL value, number format, unit)
_RAW_VALUES: dict[str, tuple[str, str, str, str, str]] = {
    "xwoba": ("statcast_batting_expected", "year", "MAX(est_woba)", ".3f", ""),
    "exit_velocity": (
        "statcast_batter_exitvelo_barrels",
        "year",
        "MAX(avg_hit_speed)",
        ".1f",
        " mph",
    ),
    "brl_percent": ("statcast_batter_exitvelo_barrels", "year", "MAX(brl_percent)", ".1f", "%"),
    "hard_hit_percent": (
        "statcast_batter_exitvelo_barrels",
        "year",
        "MAX(hard_hit_percent)",
        ".1f",
        "%",
    ),
    "sprint_speed": ("statcast_sprint_speed", "year", "MAX(sprint_speed)", ".1f", " ft/s"),
    # One row per team stint, so sum before dividing.
    "k_percent": (
        "player_season_batting",
        "season",
        "100.0 * SUM(so) / NULLIF(SUM(pa), 0)",
        ".1f",
        "% strikeouts",
    ),
}

# Minimum qualifying thresholds
_MIN_PROFILE_METRICS = 4  # non-null metrics required to emit a profile card
_MIN_PA_XSTATS = 100  # plate appearances for xstats gap
_MIN_COMPETITIVE_RUNS = 10  # sprint speed competitive runs
_MIN_BARREL_ATTEMPTS = 100  # batted ball attempts for barrel rate


def _leaderboard_candidate(
    *,
    conn: duckdb.DuckDBPyConnection,
    as_of: date,
    detector_name: str,
    subject_prefix: str,
    query: str,
    query_params: list,
    padre_ids: set[int],
    id_col_idx: int,
    name_col_idx: int,
    value_col_idx: int,
    table_columns: list[str],
    title: str,
    subtitle: str,
    source: str,
    coverage_window: str,
    claim_scope: str,
    value_fmt: str = "str",
    top_n: int = 10,
) -> StatCandidate | None:
    """Build a leaderboard StatCandidate with the top Padre row highlighted.

    Returns None if no Padre appears in the top ``top_n`` rows.

    Args:
        conn: DB connection with hist attached.
        as_of: Reference date.
        detector_name: Detector name string (for candidate ID).
        subject_prefix: Subject string prefix.
        query: SQL query returning rows ordered best-first. Must return at least
            25 rows to give the Padre a chance to appear.
        query_params: Positional params for the query.
        padre_ids: Set of MLBAM IDs for current Padres.
        id_col_idx: Index into each row tuple for the player_id.
        name_col_idx: Index into each row tuple for the player_name.
        value_col_idx: Index into each row tuple for the primary display value.
        table_columns: Column headers for the TablePayload.
        title: Card title.
        subtitle: Card subtitle.
        source: Data source label.
        coverage_window: Coverage window string.
        claim_scope: Claim scope string.
        value_fmt: One of 'str', 'decimal3', 'decimal1', 'pct1'.
        top_n: Rows to show (default 10).

    Returns:
        StatCandidate or None.
    """
    rows = conn.execute(query, query_params).fetchall()
    if not rows:
        explain(
            "unmeasured", f"{detector_name}: no qualified player in the {query_params[0]} table"
        )
        return None

    def fmt_val(v: str | int | float | None) -> str:
        if value_fmt == "decimal3" and v is not None:
            return f"{float(v):.3f}"
        if value_fmt == "decimal1" and v is not None:
            return f"{float(v):.1f}"
        if value_fmt == "pct1" and v is not None:
            return f"{float(v):.1f}%"
        return str(v)

    # Find the highest-ranked Padre in the result
    padre_rank_pos: int | None = None
    for i, row in enumerate(rows):
        if row[id_col_idx] in padre_ids:
            padre_rank_pos = i
            break

    if padre_rank_pos is None or padre_rank_pos >= top_n:
        best = f"best Padre ranks {padre_rank_pos + 1}" if padre_rank_pos is not None else "none"
        explain(
            "zero", f"{detector_name}: no Padre in the top {top_n} ({best} of {len(rows)} read)"
        )
        return None

    display_rows = list(rows[:top_n])
    padre_idx = padre_rank_pos  # 0-based index in display_rows

    table_rows: list[list[str | int | float]] = [
        [str(i + 1), _fmt_name(str(row[name_col_idx])), fmt_val(row[value_col_idx])]
        for i, row in enumerate(display_rows)
    ]

    padre_row = display_rows[padre_idx]
    padre_name = _fmt_name(str(padre_row[name_col_idx]))
    padre_val = fmt_val(padre_row[value_col_idx])
    padre_rank = padre_idx + 1

    # Build the headline from the Padre's position
    stat_label = table_columns[-1]
    headline = (
        f"{padre_name} ranks #{padre_rank} in MLB {stat_label} ({padre_val}) — {as_of.isoformat()}"
    )

    facts: dict = {
        "padre_name": padre_name,
        "padre_rank": padre_rank,
        "padre_value": padre_val,
        "padre_player_id": padre_row[id_col_idx],
        "total_shown": len(display_rows),
    }

    payload = TablePayload(
        title=title,
        subtitle=subtitle,
        as_of=as_of,
        columns=["#", "Player", table_columns[-1]],
        rows=table_rows,
        highlight_row=padre_idx,
        source=source,
        headline=headline,
        claim_scope=claim_scope,
    )

    # The rank is a true MLB rank — the query orders the whole league best-first
    # and only truncates the tail — but the denominator we can see is the fetched
    # slice, not the league. Scoring against the slice is therefore a floor on the
    # rarity, never an inflation of it.
    evidence = RarityEvidence(kind="rank", qualifying=padre_rank, population=len(rows))

    cid = make_candidate_id(
        detector_name,
        f"{subject_prefix}|{as_of.isoformat()}",
        {**payload.model_dump(mode="json"), **facts},
    )

    return StatCandidate(
        candidate_id=cid,
        detector=detector_name,
        subject=f"{subject_prefix}|{as_of.isoformat()}",
        as_of=as_of,
        category="season",
        payload_kind="table",
        facts_json={**payload.model_dump(mode="json"), **facts},
        provenance_json=[
            {
                "source_table": f"hist.{detector_name.replace('_', '')}",
                "as_of": str(as_of),
            }
        ],
        coverage_window=coverage_window,
        claim_scope=claim_scope,
        novelty_score=0.0,  # overwritten by emit() from rarity_evidence
        rarity_evidence=evidence,
    )


def _raw_values(
    conn: duckdb.DuckDBPyConnection, year: int, player_ids: list[int]
) -> dict[str, dict[int, str]]:
    """Return the display string of each real stat, keyed by metric then player.

    A metric whose source is missing is logged and left out; the card then shows
    the percentile alone rather than a guessed value.
    """
    marks = ",".join("?" * len(player_ids))
    out: dict[str, dict[int, str]] = {}
    for metric, (table, season_col, value_sql, spec, unit) in _RAW_VALUES.items():
        try:
            rows = conn.execute(
                f"SELECT player_id, {value_sql} FROM {_tbl(conn, table)} "
                f"WHERE {season_col} = ? AND player_id IN ({marks}) GROUP BY player_id",
                [year, *player_ids],
            ).fetchall()
        except duckdb.Error as exc:
            logger.warning("statcast_profile: no real value for %s: %s", metric, exc)
            continue
        shown = {pid: format(v, spec) + unit for pid, v in rows if v is not None}
        if metric == "xwoba":
            shown = {pid: text.removeprefix("0") for pid, text in shown.items()}
        if not shown:
            logger.warning("statcast_profile: no real value for %s in %d", metric, year)
        out[metric] = shown
    return out


def _season_pa(conn: duckdb.DuckDBPyConnection, year: int, player_id: int) -> int | None:
    """Plate appearances in the season, summed over team stints; None if unknown."""
    try:
        row = conn.execute(
            f"SELECT SUM(pa) FROM {_tbl(conn, 'player_season_batting')} "
            "WHERE season = ? AND player_id = ?",
            [year, player_id],
        ).fetchone()
    except duckdb.Error as exc:
        logger.warning("statcast_profile: no PA count: %s", exc)
        return None
    return int(row[0]) if row and row[0] else None


def _profile_subtitle(year: int, as_of: date, pa: int | None) -> str:
    """Kicker line: season, how far through it the data runs, and the sample size."""
    parts = [f"{year} Statcast"]
    if as_of.year == year and as_of.month < 10:
        parts.append(f"Through {as_of:%b} {as_of.day}")
    if pa:
        parts.append(f"{pa} PA")
    return " · ".join(parts)


def _profile_takeaway(valid: list[tuple[str, float]]) -> tuple[str, dict[str, int]]:
    """Name the profile's point in one line, using only counts of the percentiles shown.

    Args:
        valid: (metric label, percentile) pairs on the card.

    Returns:
        The takeaway line and the counts it cites, for the digit audit.
    """
    n = len(valid)
    elite = sum(v >= 90 for _, v in valid)
    strong = sum(v >= 75 for _, v in valid)
    below = sum(v < 50 for _, v in valid)
    best_label, best = max(valid, key=lambda item: item[1])
    counts = {
        "tools_shown": n,
        "tools_top_10_pct": elite,
        "tools_top_25_pct": strong,
        "tools_below_middle": below,
    }
    if elite >= 2:
        return f"{elite} of {n} tools in MLB's top 10%", counts
    if strong >= 2:
        return f"{strong} of {n} tools in MLB's top 25%", counts
    if best >= 90:
        return f"{best_label} in MLB's top 10%", counts
    if below * 2 >= n:
        return f"{below} of {n} tools below the league middle", counts
    return f"Best tool: {best_label}, {_ordinal(best)} percentile", counts


# ── statcast_profile ─────────────────────────────────────────────────────────


class StatcastProfileDetector:
    """Emits a Statcast percentile bar chart for each notable Padre hitter.

    Pulls from hist.statcast_batter_percentile_ranks (latest complete season).
    Each Padre with >= _MIN_PROFILE_METRICS non-null metrics gets a candidate.
    The "value" column holds the raw 0-100 percentile; bars scale relative to
    the player's own best tool (not a leaderboard comparison).
    """

    name = "statcast_profile"

    def run(
        self,
        conn: duckdb.DuckDBPyConnection,
        as_of: date,
    ) -> list[StatCandidate]:
        """Run the statcast_profile detector.

        Args:
            conn: Read-only padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            One candidate per qualifying Padre hitter.
        """
        statcast_year = _max_year(conn, "statcast_batter_percentile_ranks")
        if statcast_year is None:
            logger.warning("statcast_profile: no data in hist.statcast_batter_percentile_ranks")
            return []

        # Use bwar season matching the Statcast data (not necessarily current year)
        bwar_year = statcast_year if statcast_year <= as_of.year else as_of.year
        padre_ids = _padre_ids(conn, bwar_year)
        if not padre_ids:
            logger.warning("statcast_profile: no SDP players in bwar year=%d", bwar_year)
            return []

        metric_cols = ", ".join(f"s.{col}" for col, _ in _PROFILE_METRICS)
        placeholders = ",".join("?" * len(padre_ids))

        src = _tbl(conn, "statcast_batter_percentile_ranks")
        rows = conn.execute(
            f"""
            SELECT s.player_id, s.player_name, {metric_cols}
            FROM {src} s
            WHERE s.year = ?
              AND s.player_id IN ({placeholders})
            ORDER BY s.player_name
            """,
            [statcast_year, *sorted(padre_ids)],
        ).fetchall()

        if not rows:
            logger.debug("statcast_profile: no matching rows for year=%d", statcast_year)
            return []

        raw = _raw_values(conn, statcast_year, [r[0] for r in rows])
        column_of = {label: col for col, label in _PROFILE_METRICS}

        candidates: list[StatCandidate] = []
        for row in rows:
            player_id = row[0]
            player_name = _fmt_name(str(row[1]))
            # Metric values start at index 2
            metric_values: list[tuple[str, float | None]] = [
                (label, row[2 + i] if row[2 + i] is not None else None)
                for i, (_, label) in enumerate(_PROFILE_METRICS)
            ]

            valid = [(label, v) for label, v in metric_values if v is not None]
            if len(valid) < _MIN_PROFILE_METRICS:
                continue

            # Highlight the strongest metric
            best_idx = max(range(len(valid)), key=lambda i: valid[i][1])

            # Profile score = average percentile (used for novelty/rarity)
            avg_pctile = sum(v for _, v in valid) / len(valid)
            max_pctile = max(v for _, v in valid)

            # Ordinal summary of top metric
            best_label, best_val = valid[best_idx]
            headline = (
                f"{player_name} is in the {_ordinal(best_val)} percentile in "
                f"{best_label} ({statcast_year} Statcast) "
                f"— avg percentile {avg_pctile:.0f}"
            )

            facts: dict = {
                "padre_player_id": player_id,
                "player_name": player_name,
                "statcast_year": statcast_year,
                "bwar_year": bwar_year,
                "avg_percentile": round(avg_pctile, 1),
                "best_metric": best_label,
                "best_percentile": best_val,
                **{label: v for label, v in valid},
            }
            takeaway, counts = _profile_takeaway(valid)
            facts.update(counts)
            pa = _season_pa(conn, statcast_year, player_id)
            if pa:
                facts["pa"] = pa
            shown = {label: raw.get(column_of[label], {}).get(player_id, "") for label, _ in valid}
            facts.update({f"{label} value": text for label, text in shown.items() if text})

            # Slider-shaped dataset: one 0-100 measure, one row per metric → select_card → "slider"
            dataset = ChartDataset(
                title=player_name.upper(),
                subtitle=_profile_subtitle(statcast_year, as_of, pa),
                as_of=as_of,
                columns=[
                    Column(key="metric", label="Metric", role="dimension"),
                    Column(
                        key="percentile",
                        label="Percentile",
                        role="measure",
                        domain=(0.0, 100.0),
                        higher_is_better=True,
                    ),
                    Column(key="value", label="Value", role="label"),
                ],
                rows=[[label, round(v, 0), shown[label]] for label, v in valid],
                framing=takeaway,
                source=(
                    "Baseball Savant, MLB Stats API"
                    if shown.get(dict(_PROFILE_METRICS)["k_percent"])
                    else "Baseball Savant"
                ),
                headline=headline,
                claim_scope="since_2015",
                card_hint="slider",
                facts=facts,
            )

            # The card's claim is the player's best tool, so that percentile is the
            # tail. Savant publishes rank as a percentile and nothing here exposes
            # the size of the population it was computed over, so the floor is the
            # measure's own resolution (1 point = 1%) rather than a guessed N.
            evidence = RarityEvidence(
                kind="extremeness",
                tail_p=max((100.0 - float(max_pctile)) / 100.0, 0.01),
            )

            cid = make_candidate_id(
                self.name,
                f"SDP|{player_id}|{statcast_year}",
                dataset.model_dump(mode="json"),
            )

            candidates.append(
                StatCandidate(
                    candidate_id=cid,
                    detector=self.name,
                    subject=f"SDP|{player_id}|{statcast_year}",
                    as_of=as_of,
                    category="season",
                    payload_kind="dataset",
                    facts_json=dataset.model_dump(mode="json"),
                    provenance_json=[
                        {
                            "source_table": "statcast_batter_percentile_ranks",
                            "as_of": str(as_of),
                        }
                    ],
                    coverage_window=f"{statcast_year}-{statcast_year}",
                    claim_scope="since_2015",
                    novelty_score=0.0,  # overwritten by emit() from rarity_evidence
                    rarity_evidence=evidence,
                )
            )

        return candidates


# ── xstats_unlucky ────────────────────────────────────────────────────────────


class XStatsUnluckyDetector:
    """MLB leaderboard of hitters most outperformed by their expected stats.

    A large positive gap (xwOBA >> actual wOBA) means the player's quality of
    contact deserves better results — they're running unlucky. The Padre with
    the largest gap gets highlighted.

    Uses hist.statcast_batting_expected, which tracks current-season data.
    """

    name = "xstats_unlucky"

    def run(
        self,
        conn: duckdb.DuckDBPyConnection,
        as_of: date,
    ) -> list[StatCandidate]:
        """Run xstats_unlucky detection.

        Args:
            conn: Read-only padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            Zero or one candidate.
        """
        season = as_of.year
        padre_ids = _padre_ids(conn, season)
        if not padre_ids:
            logger.debug("xstats_unlucky: no SDP players in bwar year=%d", season)
            return []

        src_expected = _tbl(conn, "statcast_batting_expected")
        rows = conn.execute(
            f"""
            SELECT player_id, player_name, pa, woba, est_woba,
                   ROUND(est_woba - woba, 3) AS gap
            FROM {src_expected}
            WHERE year = ?
              AND pa >= ?
            ORDER BY gap DESC
            LIMIT 25
            """,
            [season, _MIN_PA_XSTATS],
        ).fetchall()

        if not rows:
            logger.debug("xstats_unlucky: no data for year=%d", season)
            return []

        # Find the top Padre
        padre_rank_pos: int | None = None
        for i, row in enumerate(rows):
            if row[0] in padre_ids:
                padre_rank_pos = i
                break

        if padre_rank_pos is None or padre_rank_pos >= 10:
            return []

        display = rows[:10]
        padre_idx = padre_rank_pos
        padre_row = display[padre_idx]
        padre_name = _fmt_name(str(padre_row[1]))
        padre_rank = padre_idx + 1
        gap = padre_row[5]
        actual = padre_row[3]
        expected = padre_row[4]

        table_rows: list[list[str | int | float]] = [
            [
                str(i + 1),
                _fmt_name(str(r[1])),
                str(r[2]),
                f"{r[3]:.3f}",
                f"{r[4]:.3f}",
                f"+{r[5]:.3f}" if r[5] >= 0 else f"{r[5]:.3f}",
            ]
            for i, r in enumerate(display)
        ]

        headline = (
            f"{padre_name} ranks #{padre_rank} in MLB for xwOBA gap "
            f"(actual {actual:.3f} vs. expected {expected:.3f} = +{gap:.3f}) "
            f"in {season} — running unlucky, contact quality not showing in results"
        )

        facts: dict = {
            "season": season,
            "padre_name": padre_name,
            "padre_rank": padre_rank,
            "padre_player_id": padre_row[0],
            "padre_woba": actual,
            "padre_xwoba": expected,
            "padre_gap": gap,
        }

        payload = TablePayload(
            title="MOST UNLUCKY HITTERS",
            subtitle=f"xwOBA vs. Actual wOBA Gap · {season} Season · Min {_MIN_PA_XSTATS} PA",
            as_of=as_of,
            columns=["#", "Player", "PA", "wOBA", "xwOBA", "Gap"],
            rows=table_rows,
            highlight_row=padre_idx,
            source="Baseball Savant",
            headline=headline,
            claim_scope="since_2015",
        )

        # Expected-vs-actual: the player against his own contact quality. The size
        # of the gap has no measured tail here, so the countable observation is his
        # position on the fetched gap board — a floor, since the board is truncated.
        evidence = RarityEvidence(kind="contrast", qualifying=padre_rank, population=len(rows))

        cid = make_candidate_id(
            self.name,
            f"SDP|{season}|xstats_gap",
            {**payload.model_dump(mode="json"), **facts},
        )

        return [
            StatCandidate(
                candidate_id=cid,
                detector=self.name,
                subject=f"SDP|{season}|xstats_gap",
                as_of=as_of,
                category="season",
                payload_kind="table",
                facts_json={**payload.model_dump(mode="json"), **facts},
                provenance_json=[
                    {
                        "source_table": "hist.statcast_batting_expected",
                        "sql": (
                            "SELECT player_id, player_name, pa, woba, est_woba, "
                            f"ROUND(est_woba - woba, 3) AS gap "
                            f"FROM hist.statcast_batting_expected "
                            f"WHERE year = {season} AND pa >= {_MIN_PA_XSTATS} "
                            "ORDER BY gap DESC LIMIT 25"
                        ),
                        "as_of": str(as_of),
                    }
                ],
                coverage_window=f"{season}-{season}",
                claim_scope="since_2015",
                novelty_score=0.0,  # overwritten by emit() from rarity_evidence
                rarity_evidence=evidence,
            )
        ]


# ── sprint_speed ──────────────────────────────────────────────────────────────


class SprintSpeedDetector:
    """MLB top-10 sprint speed leaderboard with the fastest Padre highlighted.

    Uses hist.statcast_sprint_speed. Fires only when a Padre ranks in the top 10.
    """

    name = "sprint_speed"

    def run(
        self,
        conn: duckdb.DuckDBPyConnection,
        as_of: date,
    ) -> list[StatCandidate]:
        """Run sprint_speed detection.

        Args:
            conn: Read-only padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            Zero or one candidate.
        """
        speed_year = _max_year(conn, "statcast_sprint_speed")
        if speed_year is None:
            explain("unmeasured", "sprint_speed: no sprint-speed table")
            return []

        if speed_year < default_season(as_of):
            explain("stale", f"sprint_speed: newest season stored is {speed_year}")
            return []

        bwar_year = speed_year if speed_year <= as_of.year else as_of.year
        padre_ids = _padre_ids(conn, bwar_year)

        src_speed = _tbl(conn, "statcast_sprint_speed")
        cand = _leaderboard_candidate(
            conn=conn,
            as_of=as_of,
            detector_name=self.name,
            subject_prefix=f"SDP|sprint_speed|{speed_year}",
            query=f"""
                SELECT player_id, player_name, sprint_speed
                FROM {src_speed}
                WHERE year = ?
                  AND competitive_runs >= ?
                ORDER BY sprint_speed DESC
                LIMIT 25
            """,
            query_params=[speed_year, _MIN_COMPETITIVE_RUNS],
            padre_ids=padre_ids,
            id_col_idx=0,
            name_col_idx=1,
            value_col_idx=2,
            table_columns=["#", "Player", "ft/s"],
            title=f"{speed_year} MLB SPRINT SPEED",
            subtitle=(
                f"Fastest runners in baseball · {speed_year} Season"
                f" · Min {_MIN_COMPETITIVE_RUNS} tracked runs"
            ),
            source="Baseball Savant",
            coverage_window=f"{speed_year}-{speed_year}",
            claim_scope="since_2015",
            value_fmt="decimal1",
        )

        return [cand] if cand else []


# ── barrel_rate ───────────────────────────────────────────────────────────────


class BarrelRateDetector:
    """MLB top-10 barrel-rate leaderboard with the hardest-hitting Padre highlighted.

    Uses hist.statcast_batter_exitvelo_barrels. Fires only when a Padre ranks top 10.
    """

    name = "barrel_rate"

    def run(
        self,
        conn: duckdb.DuckDBPyConnection,
        as_of: date,
    ) -> list[StatCandidate]:
        """Run barrel_rate detection.

        Args:
            conn: Read-only padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            Zero or one candidate.
        """
        barrel_year = _max_year(conn, "statcast_batter_exitvelo_barrels")
        if barrel_year is None:
            explain("unmeasured", "barrel_rate: no barrels table")
            return []

        if barrel_year < default_season(as_of):
            explain("stale", f"barrel_rate: newest season stored is {barrel_year}")
            return []

        bwar_year = barrel_year if barrel_year <= as_of.year else as_of.year
        padre_ids = _padre_ids(conn, bwar_year)

        src_barrels = _tbl(conn, "statcast_batter_exitvelo_barrels")
        cand = _leaderboard_candidate(
            conn=conn,
            as_of=as_of,
            detector_name=self.name,
            subject_prefix=f"SDP|barrel_rate|{barrel_year}",
            query=f"""
                SELECT player_id, player_name, attempts, brl_percent
                FROM {src_barrels}
                WHERE year = ?
                  AND attempts >= ?
                ORDER BY brl_percent DESC
                LIMIT 25
            """,
            query_params=[barrel_year, _MIN_BARREL_ATTEMPTS],
            padre_ids=padre_ids,
            id_col_idx=0,
            name_col_idx=1,
            value_col_idx=3,
            table_columns=["#", "Player", "Brl%"],
            title=f"{barrel_year} MLB BARREL RATE",
            subtitle=(
                f"Hardest hitters by barrel rate · {barrel_year} Season"
                f" · Min {_MIN_BARREL_ATTEMPTS} batted balls"
            ),
            source="Baseball Savant",
            coverage_window=f"{barrel_year}-{barrel_year}",
            claim_scope="since_2015",
            value_fmt="pct1",
        )

        return [cand] if cand else []


# ── power_cluster (scatter) ────────────────────────────────────────────────────

_MIN_BBE_SCATTER = 50  # batted-ball events to qualify for the power cluster


class PowerClusterDetector:
    """League-wide Exit Velo vs Barrel% scatter with Padres highlighted.

    A Baseball-Savant-style "power cluster": every qualified MLB hitter is a
    background dot; the Padres are hot, labeled dots. Emits a ChartDataset with
    spatial_x/spatial_y roles, which the selector routes to the scatter card.
    """

    name = "power_cluster"

    def run(
        self,
        conn: duckdb.DuckDBPyConnection,
        as_of: date,
    ) -> list[StatCandidate]:
        """Build the power-cluster scatter candidate.

        Args:
            conn: Read-only padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            A single-element list (or empty if data is unavailable).
        """
        from padres_analytics.detect.candidates import Mark
        from padres_analytics.detect.sql import padre_ids_roster

        year = _max_year(conn, "statcast_batter_exitvelo_barrels")
        if year is None:
            logger.warning("power_cluster: no statcast_batter_exitvelo_barrels data")
            return []

        src = _tbl(conn, "statcast_batter_exitvelo_barrels")
        rows = conn.execute(
            f"""
            SELECT player_id, player_name, avg_hit_speed, brl_percent
            FROM {src}
            WHERE year = ? AND attempts >= ?
              AND avg_hit_speed IS NOT NULL AND brl_percent IS NOT NULL
            ORDER BY brl_percent DESC
            """,
            [year, _MIN_BBE_SCATTER],
        ).fetchall()
        if len(rows) < 20:
            logger.debug("power_cluster: too few qualified hitters (%d)", len(rows))
            return []

        roster = padre_ids_roster(conn, min(year, as_of.year))
        if not roster:
            roster = _padre_ids(conn, min(year, as_of.year))

        data_rows: list[list[str | int | float | None]] = []
        highlights: list[Mark] = []
        padres: list[tuple[str, float, float]] = []
        for pid, raw_name, ev, brl in rows:
            name = _fmt_name(str(raw_name))
            data_rows.append([name, round(float(ev), 1), round(float(brl), 1)])
            if pid in roster:
                # Label by surname to keep the plot legible
                surname = name.split()[-1] if name.split() else name
                highlights.append(Mark(row_index=len(data_rows) - 1, label=surname, note=None))
                padres.append((name, float(ev), float(brl)))

        if not padres:
            logger.debug("power_cluster: no Padres in qualified set for year=%d", year)
            return []

        # Lead Padre = highest barrel rate (rows are barrel-sorted, Padres preserve order)
        lead_name, lead_ev, lead_brl = max(padres, key=lambda p: p[2])
        league_ev = sum(r[1] for r in data_rows) / len(data_rows)  # type: ignore[misc]
        headline = (
            f"{lead_name} sits in the Padres' power cluster — {lead_brl:.1f}% barrels "
            f"at {lead_ev:.1f} mph exit velo ({year}, vs {league_ev:.1f} MLB avg)"
        )

        dataset = ChartDataset(
            title="THE POWER CLUSTER",
            subtitle=f"{year} · Exit Velo vs Barrel% · Qualified MLB Hitters",
            as_of=as_of,
            columns=[
                Column(key="player", label="Player", role="label"),
                Column(key="exit_velo", label="Exit Velo", role="spatial_x", unit="mph"),
                Column(key="barrel_pct", label="Barrel %", role="spatial_y", unit="%"),
            ],
            rows=data_rows,
            highlight=highlights,
            framing=headline,
            source="Baseball Savant",
            headline=headline,
            claim_scope="since_2015",
            population_label=f"Qualified MLB hitters, {year}",
            n=len(data_rows),
            card_hint="scatter",
            facts={
                "lead_player": lead_name,
                "lead_exit_velo": round(lead_ev, 1),
                "lead_barrel_pct": round(lead_brl, 1),
                "league_avg_exit_velo": round(league_ev, 1),
                "padres_count": len(padres),
                "metric_year": year,
            },
        )

        # Every qualified hitter is plotted and the query is barrel-sorted with no
        # LIMIT, so the lead Padre's row index is his true rank in the full
        # population — a measured tail rather than a scaled barrel rate.
        lead_rank = highlights[0].row_index + 1
        evidence = RarityEvidence(
            kind="extremeness",
            tail_p=lead_rank / len(data_rows),
            population=len(data_rows),
        )
        cid = make_candidate_id(
            self.name, f"SDP|power_cluster|{year}", dataset.model_dump(mode="json")
        )

        return [
            StatCandidate(
                candidate_id=cid,
                detector=self.name,
                subject=f"SDP|power_cluster|{year}",
                as_of=as_of,
                category="season",
                payload_kind="dataset",
                facts_json=dataset.model_dump(mode="json"),
                provenance_json=[
                    {"source_table": "statcast_batter_exitvelo_barrels", "as_of": str(as_of)}
                ],
                coverage_window=f"{year}-{year}",
                claim_scope="since_2015",
                novelty_score=0.0,  # overwritten by emit() from rarity_evidence
                rarity_evidence=evidence,
            )
        ]


# ── Registration ──────────────────────────────────────────────────────────────

register(StatcastProfileDetector())
# XStatsUnluckyDetector retired: the scan engine's "DUE FOR A BREAKOUT" leaderboard
# (registry metric xwoba_gap) now owns the xwOBA-luck story with honest regression
# framing. Keeping the class for reference; no longer registered (avoids duplicate
# Cronenworth cards the fan panel flagged).
register(SprintSpeedDetector())
register(BarrelRateDetector())
register(PowerClusterDetector())
