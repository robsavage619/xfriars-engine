"""Crossjoin detectors — SD efficiency and trade return, sourced from hist tables."""

from __future__ import annotations

import logging
from datetime import date
from typing import TYPE_CHECKING

from padres_analytics.detect.base import register
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    Mark,
    StatCandidate,
    make_candidate_id,
)

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

_SD_BREF = "SDP"
_SD_TEAM_ID = 135
_TRADE_WINDOW = 5  # the trade season and the four after it
# Results of trades from 2022 on are sealed (Trade Lab docs/EXPERIMENT_PROTOCOL.md). Only Rob
# opens them, so this does not move with the calendar.
_LAST_OPEN_TRADE = 2021

# Only emit $/WAR if SD's last complete season has data
_DOLLAR_PER_WAR_SQL = """
WITH payroll AS (
    SELECT team_bref,
           ROUND(SUM(cap_hit) / 1e6, 1) AS pay_m
    FROM hist.spotrac_player_contracts
    WHERE season = ?
    GROUP BY team_bref
),
pos_war AS (
    -- bWAR codes a franchise by its name that year; Spotrac keeps one code (A's, Marlins).
    SELECT CASE team_id WHEN 'ATH' THEN 'OAK' WHEN 'FLA' THEN 'MIA' ELSE team_id END AS team_id,
           ROUND(SUM(GREATEST(war, 0)), 1) AS war
    FROM hist.bwar_player_seasons
    WHERE year_id = ?
    GROUP BY 1
)
SELECT
    p.team_bref                                                             AS team,
    p.pay_m,
    COALESCE(w.war, 0)                                                      AS war,
    ROUND(p.pay_m / NULLIF(COALESCE(w.war, 0), 0), 2)                      AS m_per_war,
    RANK() OVER (
        ORDER BY p.pay_m / NULLIF(COALESCE(w.war, 0), 0) ASC
    )                                                                        AS eff_rank
FROM payroll p
LEFT JOIN pos_war w ON p.team_bref = w.team_id
WHERE COALESCE(w.war, 0) > 0
ORDER BY m_per_war ASC
"""

_TRADE_WAR_SQL = """
WITH trade_legs AS (
    SELECT
        tm.player_id,
        EXTRACT(YEAR FROM tm.date)::INT AS trade_yr,
        CASE
            WHEN tm.to_team_id   = ? THEN 'acquired'
            WHEN tm.from_team_id = ? THEN 'surrendered'
        END AS direction
    FROM hist.trade_movements tm
    WHERE (tm.to_team_id = ? OR tm.from_team_id = ?)
      AND EXTRACT(YEAR FROM tm.date) BETWEEN 2010 AND ?
),
eligible_players AS (
    SELECT DISTINCT mlb_id FROM hist.bwar_player_seasons
),
war_window AS (
    SELECT
        tl.player_id,
        tl.trade_yr,
        tl.direction,
        COALESCE(SUM(b.war), 0) AS war_5yr,
        -- What a replacement player earns in the same playing time. The rest is how he played.
        COALESCE(SUM(b.war_rep), 0) AS rep_5yr,
        COUNT(b.war) - COUNT(b.war_rep) AS unsplit
    FROM trade_legs tl
    INNER JOIN eligible_players ep ON tl.player_id = ep.mlb_id
    LEFT JOIN hist.bwar_player_seasons b
        ON tl.player_id = b.mlb_id
        AND b.year_id BETWEEN tl.trade_yr AND tl.trade_yr + 4
        AND (b.team_id = 'SDP') = (tl.direction = 'acquired')
    GROUP BY tl.player_id, tl.trade_yr, tl.direction
)
SELECT
    ra.gm,
    -- Rounded twice: a float sum on a .x5 edge otherwise prints a different digit each run.
    MIN(ra.season)                                                              AS era_start,
    MAX(ra.season)                                                              AS era_end,
    ROUND(ROUND(SUM(
        CASE WHEN ww.direction = 'acquired'    THEN ww.war_5yr ELSE 0 END), 6), 1) AS acq_5yr,
    ROUND(ROUND(SUM(
        CASE WHEN ww.direction = 'surrendered' THEN ww.war_5yr ELSE 0 END), 6), 1) AS sur_5yr,
    ROUND(ROUND(SUM(CASE
                  WHEN ww.direction = 'acquired'    THEN  ww.war_5yr
                  WHEN ww.direction = 'surrendered' THEN -ww.war_5yr
                  ELSE 0
              END), 6), 1)                                                           AS net_5yr,
    ROUND(ROUND(SUM(
        CASE WHEN ww.direction = 'acquired' THEN ww.rep_5yr ELSE -ww.rep_5yr END), 6), 1)
                                                                                AS net_rep_5yr,
    SUM(ww.unsplit)                                                             AS unsplit
FROM war_window ww
JOIN hist.team_regime_assignments ra
     ON ra.bref_code = 'SDP' AND ra.season = ww.trade_yr
GROUP BY ra.gm
ORDER BY era_start
"""


class DollarPerWarDetector:
    """SD payroll efficiency vs MLB, using most recent complete season."""

    name = "dollar_per_war"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Detect SD's $/WAR rank among MLB teams (least-efficient bottom 10 shown).

        Args:
            conn: Read-mode padres.db with hist attached.
            as_of: Reference date.

        Returns:
            One StatCandidate if SD data is available, else empty list.
        """
        season = as_of.year - 1  # use last complete season

        rows = conn.execute(_DOLLAR_PER_WAR_SQL, [season, season]).fetchall()
        if not rows:
            logger.warning("dollar_per_war: no payroll data for season=%d", season)
            return []

        total_teams = len(rows)

        sd_row_raw = next((r for r in rows if r[0] == _SD_BREF), None)
        if sd_row_raw is None:
            logger.warning("dollar_per_war: SDP not found in season=%d payroll data", season)
            return []

        sd_eff_rank = sd_row_raw[4]

        # Every team: the price fan plots each at (WAR, payroll), so its $/WAR is a slope.
        data_rows: list[list[str | int | float | None]] = [
            [r[0], float(r[2]), float(r[1]), round(float(r[3]), 2)] for r in rows
        ]
        sd_idx = next(i for i, r in enumerate(rows) if r[0] == _SD_BREF)
        highlight = [Mark(row_index=sd_idx, label="Padres")]

        headline = (
            f"In {season}, the Padres spent ${sd_row_raw[3]}M per WAR — "
            f"{_ordinal(int(sd_eff_rank))} of {total_teams} MLB teams "
            f"(${sd_row_raw[1]}M payroll, {sd_row_raw[2]} WAR)"
        )

        dataset = ChartDataset(
            title=f"{season} Padres paid more per WAR than {int(sd_eff_rank) - 1} teams",
            subtitle=(
                f"${sd_row_raw[3]}M of payroll per WAR, {_ordinal(int(sd_eff_rank))} of "
                f"{total_teams} (1st is the cheapest). Each line's slope is a price: "
                f"the steeper, the pricier the WAR."
            ),
            as_of=as_of,
            columns=[
                Column(key="team", label="Team", role="dimension"),
                Column(key="war", label="WAR", role="spatial_x"),
                Column(key="payroll_m", label="Payroll", role="spatial_y", unit="$M"),
                Column(
                    key="m_per_war",
                    label="$/WAR",
                    role="measure",
                    unit="M",
                    format=".2f",
                    higher_is_better=False,
                ),
            ],
            rows=data_rows,
            highlight=highlight,
            framing=headline,
            source="Payroll: Spotrac · WAR: Baseball Reference, positive player WAR summed",
            headline=headline,
            claim_scope="since_2015",
            population_label=f"{season} payroll",
            card_hint="pricefan",
            facts={
                "season": season,
                "sd_eff_rank": int(sd_eff_rank),
                "sd_total_teams": total_teams,
                "sd_payroll_m": float(sd_row_raw[1]),
                "sd_war": float(sd_row_raw[2]),
                "sd_m_per_war": float(sd_row_raw[3]),
                "sd_teams_cheaper": int(sd_eff_rank) - 1,
            },
        )

        prov = [
            {
                "source_table": "spotrac_player_contracts",
                "as_of": str(as_of),
            }
        ]

        cid = make_candidate_id(
            self.name, f"SDP|{season}|payroll_efficiency", dataset.model_dump(mode="json")
        )

        rarity = max(0.0, 1.0 - (int(sd_eff_rank) - 1) / total_teams)
        novelty = round(0.55 + 0.30 * rarity, 3)

        return [
            StatCandidate(
                candidate_id=cid,
                detector=self.name,
                subject=f"SDP|{season}|payroll_efficiency",
                as_of=as_of,
                category="historical",
                payload_kind="dataset",
                facts_json=dataset.model_dump(mode="json"),
                provenance_json=prov,
                coverage_window=f"{season}-{season}",
                claim_scope="since_2015",
                novelty_score=novelty,
            )
        ]


class TradeWarDetector:
    """Net WAR returned from trades for each SD GM era (5-year window)."""

    name = "trade_war_balance"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit SD GM-era trade WAR balance from hist tables.

        Args:
            conn: Read-mode padres.db with hist attached.
            as_of: Reference date.

        Returns:
            One StatCandidate summarizing all GM eras, or empty list.
        """
        # A trade counts once its whole window is played: a recent one has had less playing time.
        last_trade = min(as_of.year - _TRADE_WINDOW, _LAST_OPEN_TRADE)
        rows = conn.execute(_TRADE_WAR_SQL, [_SD_TEAM_ID] * 4 + [last_trade]).fetchall()

        if not rows:
            logger.warning("trade_war_balance: no trade data found")
            return []
        if any(r[7] for r in rows):
            logger.warning("trade_war_balance: WAR without its playing-time part, no card")
            return []

        # Highlight the most recent GM era (last row after ORDER BY era_start)
        highlight_idx = len(rows) - 1
        current_gm_row = rows[highlight_idx]
        current_gm = current_gm_row[0]
        current_net = float(current_gm_row[5])
        from_time = float(current_gm_row[6])
        from_play = round(current_net - from_time, 1) + 0.0  # no -0.0

        # Bar rows: [GM (era), net WAR]. Current GM highlighted.
        data_rows: list[list[str | int | float | None]] = [
            [f"{r[0]} ({r[1]}-{r[2]})", round(float(r[5]), 1)] for r in rows
        ]
        highlight = [Mark(row_index=highlight_idx, label=current_gm)]

        headline = (
            f"SD trade returns by GM era (5-year WAR window, trades through {last_trade}): "
            f"{current_gm} sits at {current_net:+.1f} net WAR since {current_gm_row[1]}, "
            f"{from_time:+.1f} from playing time and {from_play:+.1f} from how well they played"
        )

        dataset = ChartDataset(
            title="TRADES BY GM ERA",
            subtitle=(
                f"Net WAR · 5-year window · trades through {last_trade} · "
                "acquired minus surrendered"
            ),
            as_of=as_of,
            columns=[
                Column(key="gm", label="GM", role="dimension"),
                Column(
                    key="net_war",
                    label="Net WAR",
                    role="measure",
                    format="+.1f",
                    higher_is_better=True,
                ),
            ],
            rows=data_rows,
            highlight=highlight,
            framing=headline,
            source="Baseball Reference / trade-movements",
            headline=headline,
            claim_scope="since_2010",
            population_label=f"SD GM eras, trades 2010-{last_trade}",
            card_hint="bar",
            facts={
                "current_gm": current_gm,
                "current_net_war": current_net,
                "current_net_from_playing_time": from_time,
                "current_net_from_play": from_play,
                "last_trade_season": last_trade,
                "n_eras": len(rows),
                "_no_rank": True,  # GM eras are chronological, not a ranking
            },
        )

        prov = [
            {
                "source_table": "trade_movements",
                "as_of": str(as_of),
            }
        ]

        cid = make_candidate_id(self.name, "SDP|trade_war_balance", dataset.model_dump(mode="json"))

        return [
            StatCandidate(
                candidate_id=cid,
                detector=self.name,
                subject="SDP|trade_war_balance",
                as_of=as_of,
                category="historical",
                payload_kind="dataset",
                facts_json=dataset.model_dump(mode="json"),
                provenance_json=prov,
                coverage_window=f"2010-{last_trade}",
                claim_scope="since_2010",
                novelty_score=0.72,
            )
        ]


def _ordinal(n: int) -> str:
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


register(DollarPerWarDetector())
register(TradeWarDetector())
