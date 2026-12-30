"""Order leads by what each one adds: a challenger to strongest-first, off by default.

Set ``PADRES_RANKING=information`` to use it. Same leads, same scores, same claim ids; only
the order differs, and every move has a printed reason. The rules read the claim, never
the player and never a past dismissal:

1. A clause is redundant when dropping it leaves the same list of players.
2. A line is arbitrary when loosening it one round step changes the count claimed.
3. Claims about one subject and one topic are one story; the rest wait beneath the best.
4. Nothing is removed.

Evidence notes are printed beside a lead and do not move it.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import duckdb

from padres_analytics.config import PADRES_TEAM_ID

if TYPE_CHECKING:
    from padres_analytics.detect.leads import Lead

logger = logging.getLogger(__name__)

_MIN_BASELINE_PA = 300  # career PA behind a "his career" comparison before it says much

# What a claim is about, read from its detector and key. First match wins.
_TOPICS: tuple[tuple[str, str], ...] = (
    (r"^(age_ghost|milestone_watch|franchise_war)", "career value"),
    (r"^(career_conjunction|career_chase|milestone_club|pitcher_career)", "career totals"),
    (r"^(new_pitch|pitch_mix_change)", "pitch mix"),
    (r"^(luck|weak_contact_hits|percentile_outcome_gap|scan\|.*gap_woba)", "luck"),
    (r"^(up_year|down_year|scan\|.*career_shift)", "season against his norm"),
    (r"^scan\|.*contrast\|(swing_rate|chase_rate)", "swing decisions"),
    (r"^(mover|approach|contact|statcast_profile|power_cluster|weakness|scan\|.*pctl_)", "profile"),
)
_CLUB = re.compile(r"conj_([a-z]+)_([a-z]+)\|(\d+)")
_LINES = re.compile(r"(\d+)\+ \w+ and (\d+)\+ \w+")
_WINS = re.compile(r"The (\d{4}) Padres' (\d+) wins are the (\d+)\w\w-most in a full season since")


@dataclass
class Ranked:
    """One lead with why it sits where it does."""

    lead: Lead
    story: str
    reasons: list[str] = field(default_factory=list)  # these move it
    evidence: list[str] = field(default_factory=list)  # these do not
    beneath: list[str] = field(default_factory=list)  # other headlines for the same story


def topic(lead: Lead) -> str:
    """The question a claim answers, or its own key when no topic fits."""
    key = lead.claim or lead.kind
    return next((name for pattern, name in _TOPICS if re.search(pattern, key)), key)


def _club_reasons(conn: duckdb.DuckDBPyConnection, lead: Lead) -> list[str]:
    """Drop each half of an 'X+ and Y+' club, then loosen each line one step."""
    from padres_analytics.detect.gems import _THRESHOLDS

    key, lines = _CLUB.search(lead.claim), _LINES.search(lead.headline)
    if not key or not lines or not {key[1], key[2]} <= set(_THRESHOLDS):
        return []
    a, b, line_a, line_b = key[1], key[2], int(lines[1]), int(lines[2])
    rows = conn.execute(
        f"SELECT max(player_name), sum({a}), sum({b}) FROM player_season_batting "
        "WHERE team_id = ? GROUP BY player_id",
        [PADRES_TEAM_ID],
    ).fetchall()

    def club(x: int, y: int) -> set[str]:
        return {str(n) for n, va, vb in rows if (va or 0) >= x and (vb or 0) >= y}

    def looser(col: str, line: int) -> int:
        return max((s for s in _THRESHOLDS[col] if s < line), default=0)

    both = club(line_a, line_b)
    out = []
    for kept, dropped, alone in (
        (f"{line_a}+ {a}", f"{line_b}+ {b}", club(line_a, 0)),
        (f"{line_b}+ {b}", f"{line_a}+ {a}", club(0, line_b)),
    ):
        if alone == both:
            out.append(f"redundant: {kept} alone names the same {len(both)}; {dropped} adds none")
    if out:
        return out
    for x, y in ((looser(a, line_a), line_b), (line_a, looser(b, line_b))):
        joined = sorted(club(x, y) - both)
        if joined:
            out.append(f"arbitrary line: at {x}+ {a} and {y}+ {b} it is also {', '.join(joined)}")
    return out


def _window_reasons(conn: duckdb.DuckDBPyConnection, lead: Lead) -> list[str]:
    """Reach a 'since' ranking back to the club's first season."""
    m = _WINS.search(lead.headline)
    if not m:
        return []
    better = conn.execute(
        'SELECT "yearID", "W" FROM lahman_teams WHERE "franchID" = \'SDP\' AND "G" >= 150 '
        'AND "W" > ? AND "yearID" < 1990 ORDER BY 1',
        [int(m[2])],
    ).fetchall()
    if not better:
        return []
    named = ", ".join(f"{y} ({w})" for y, w in better)
    return [f"arbitrary line: counted from 1969 it also trails {named}"]


def _weak_contact_reasons(conn: duckdb.DuckDBPyConnection, lead: Lead) -> list[str]:
    """Move the weak-contact line .050 each way and recount the peers."""
    from padres_analytics.detect import weak_contact as wc

    if not lead.claim.startswith("weak_contact_hits|"):
        return []
    pid, season = (int(x) for x in lead.claim.split("|")[3:5])
    out = []
    for line in (wc.WEAK_XWOBA - 0.05, wc.WEAK_XWOBA + 0.05):
        band = [wc.PEER_BAND] * 3
        row = conn.execute(wc._SQL, [season, line, line, pid, *band]).fetchone()
        if row and row[5] and row[6] / row[5] > wc._TOP_SHARE:
            out.append(f"arbitrary line: under {line:.3f}, {row[6]} of {row[5]} peers match him")
    return out


def _baseline_note(conn: duckdb.DuckDBPyConnection, lead: Lead) -> list[str]:
    """How much career sits behind a comparison with 'his career'."""
    if lead.kind not in ("up_year", "down_year"):
        return []
    ops = re.search(r": (\d\.\d+) OPS", lead.headline)
    rows = conn.execute(
        "WITH s AS (SELECT player_id, season, sum(pa) AS pa FROM player_season_batting "
        "GROUP BY 1, 2), r AS (SELECT DISTINCT player_id FROM team_rosters "
        "WHERE player_name LIKE '%' || ? || '%') "
        "SELECT max(season), sum(pa) FILTER (WHERE season < "
        "(SELECT max(season) FROM player_season_batting)) FROM s JOIN r USING (player_id) "
        "GROUP BY player_id",
        [lead.subject],
    ).fetchall()
    if not ops or len(rows) != 1:  # two rostered players share the surname: say nothing
        return []
    prior = int(rows[0][1] or 0)
    return [f"thin baseline: his career before this season is {prior} PA"] * (
        prior < _MIN_BASELINE_PA
    )


def examine(conn: duckdb.DuckDBPyConnection, lead: Lead) -> Ranked:
    """Test one claim's own clauses and lines. A test whose table is missing says nothing."""
    out = Ranked(lead, f"{lead.subject}: {topic(lead)}")
    for check, into in (
        (_club_reasons, out.reasons),
        (_window_reasons, out.reasons),
        (_weak_contact_reasons, out.reasons),
        (_baseline_note, out.evidence),
    ):
        try:
            into += check(conn, lead)
        except duckdb.Error as exc:
            logger.warning("information: %s not run on %r: %s", check.__name__, lead.headline, exc)
    return out


def rank(conn: duckdb.DuckDBPyConnection, leads: list[Lead]) -> list[Ranked]:
    """Every lead, reordered: one lead per story first, claims with a flaw after sound ones.

    Within that, each subject still gets a turn before anyone gets a second, strongest
    first, exactly as :func:`padres_analytics.detect.leads.by_subject_turns` does.
    """
    found = sorted(
        (examine(conn, x) for x in leads), key=lambda r: (bool(r.reasons), -r.lead.interest)
    )
    best: dict[str, Ranked] = {}
    turns: dict[str, int] = {}
    keyed = []
    for r in found:
        first = best.setdefault(r.story, r)
        turn = turns.get(r.lead.subject, 0) if first is r else 0
        if first is r:
            turns[r.lead.subject] = turn + 1
        else:
            first.beneath.append(r.lead.headline)
            r.reasons.append(f"same story as: {first.lead.headline}")
        keyed.append((first is not r, turn, first is r and bool(r.reasons), len(keyed), r))
    return [k[-1] for k in sorted(keyed, key=lambda k: k[:-1])]
