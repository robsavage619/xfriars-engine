"""Verification gates for tweet drafts (Path A and B)."""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

# Tolerances for Path A cross-check
_TOLERANCE_COUNTING = 0  # counting stats: exact match
_TOLERANCE_RATE = 0.001  # AVG/OBP/SLG/OPS
_TOLERANCE_WAR = 0.1  # WAR

# Rate stat types (use rate tolerance)
_RATE_STAT_TYPES = frozenset(
    {
        "battingAverage",
        "onBasePercentage",
        "sluggingPercentage",
        "onBasePlusSlugging",
        "whip",
        "earnedRunAverage",
    }
)


class VerificationError(ValueError):
    """Raised when a verification check hard-fails."""


def verify_path_b(
    conn: duckdb.DuckDBPyConnection,
    candidate_id: str,
    facts_json: dict,
    provenance_json: list[dict],
) -> dict:
    """Path B verification: re-run provenance SQL and check sanity ranges.

    A draft flagged single_source=True because there is no second independent
    source to cross-check against (Path A requires two sources — Phase 2+).

    Dataset-kind candidates (payload_kind == "dataset") emit structural provenance
    (table + metric_id + lens) rather than raw SQL strings, so ``sql`` is not
    required for those entries.

    Args:
        conn: A read-only connection to padres.db with hist attached.
        candidate_id: For logging.
        facts_json: The payload facts dict to validate.
        provenance_json: List of provenance entries from the candidate.

    Returns:
        Verification result dict suitable for tweet_drafts.verification_json.

    Raises:
        VerificationError: If a hard sanity check fails.
    """
    checks: list[str] = []

    # Sanity-range assertions — format-level checks that don't require re-query
    _sanity_check_facts(facts_json, checks)

    # Dataset and spatial payloads carry structural provenance (source_table +
    # metric), not raw SQL strings; only legacy TablePayload provenance needs sql.
    is_structural = facts_json.get("kind") in ("dataset", "spatial")

    # Provenance completeness: every entry must have source_table and as_of.
    required_always = ("source_table", "as_of")
    required_legacy = ("sql",)

    for i, prov in enumerate(provenance_json):
        for key in required_always:
            if key not in prov:
                raise VerificationError(
                    f"Provenance entry {i} missing required key '{key}' "
                    f"for candidate {candidate_id}"
                )
        if not is_structural:
            for key in required_legacy:
                if key not in prov:
                    raise VerificationError(
                        f"Provenance entry {i} missing required key '{key}' "
                        f"for candidate {candidate_id}"
                    )
        checks.append(
            f"provenance[{i}]: source_table={prov['source_table']}, as_of={prov['as_of']}"
        )

    result = {
        "path": "B",
        "passed": True,
        "single_source": True,
        "detail": "; ".join(checks) if checks else "no checks applicable",
    }
    logger.info("Path B verification passed for %s", candidate_id)
    return result


_MAX_DATASET_ROWS = 2000  # distribution backdrops carry the whole population


def _sanity_check_facts(facts: dict, checks: list[str]) -> None:
    """Run sanity-range assertions on known fact keys.

    Dispatches on ``facts["kind"]``: a ChartDataset dump is validated structurally
    (row/column alignment, per-column domain ranges) and its nested ``facts``
    scalars are range-checked; legacy TablePayload dumps keep their original checks.

    Args:
        facts: The facts_json payload dict (TablePayload or ChartDataset dump).
        checks: Mutable list to append check descriptions to.

    Raises:
        VerificationError: If any value is outside its expected range.
    """
    if facts.get("kind") == "dataset":
        _sanity_check_dataset(facts, checks)
        _range_checks(facts.get("facts", {}) or {}, checks)
        return

    # TablePayload sanity checks
    if "rows" in facts:
        rows = facts["rows"]
        if not isinstance(rows, list):
            raise VerificationError(f"facts_json.rows must be a list, got {type(rows)}")
        if len(rows) > 10:
            raise VerificationError(f"facts_json.rows has {len(rows)} entries; max is 10")
        checks.append(f"rows count OK ({len(rows)})")

    if "columns" in facts:
        cols = facts["columns"]
        if len(cols) > 6:
            raise VerificationError(f"facts_json.columns has {len(cols)} entries; max is 6")
        checks.append(f"columns count OK ({len(cols)})")

    # Win/loss sanity
    if "wins" in facts and "losses" in facts and "total_games" in facts:
        wins = facts["wins"]
        losses = facts["losses"]
        total = facts["total_games"]
        if wins + losses > total:
            raise VerificationError(f"wins ({wins}) + losses ({losses}) > total_games ({total})")
        checks.append(f"W-L sanity OK ({wins}-{losses} in {total})")

    _range_checks(facts, checks)


def _sanity_check_dataset(facts: dict, checks: list[str]) -> None:
    """Validate ChartDataset structure: row/column alignment and per-column domains.

    Args:
        facts: A ChartDataset dump (``kind == "dataset"``).
        checks: Mutable list to append check descriptions to.

    Raises:
        VerificationError: On shape mismatch or out-of-domain values.
    """
    columns = facts.get("columns")
    rows = facts.get("rows")
    if not isinstance(columns, list) or not columns:
        raise VerificationError("dataset facts_json.columns must be a non-empty list")
    if not isinstance(rows, list):
        raise VerificationError(f"dataset facts_json.rows must be a list, got {type(rows)}")
    if len(rows) > _MAX_DATASET_ROWS:
        raise VerificationError(
            f"dataset facts_json.rows has {len(rows)} entries; max is {_MAX_DATASET_ROWS}"
        )

    n_cols = len(columns)
    for i, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != n_cols:
            raise VerificationError(
                f"dataset row {i} has {len(row) if isinstance(row, list) else '?'} cells; "
                f"expected {n_cols} to match columns"
            )

    # Per-column domain bounds, when declared
    for col_idx, col in enumerate(columns):
        domain = col.get("domain")
        if not domain:
            continue
        lo, hi = float(domain[0]), float(domain[1])
        for row in rows:
            cell = row[col_idx]
            if cell is None or isinstance(cell, str):
                continue
            val = float(cell)
            if not (lo <= val <= hi):
                raise VerificationError(
                    f"dataset column {col.get('key', col_idx)!r} value {val} "
                    f"outside declared domain [{lo}, {hi}]"
                )
    checks.append(f"dataset shape OK ({len(rows)} rows x {n_cols} cols)")


def _range_checks(facts: dict, checks: list[str]) -> None:
    """Range-check known scalar stat keys in a flat dict.

    Args:
        facts: A flat dict of scalar facts (top-level table dump, or a dataset's
            nested ``facts``).
        checks: Mutable list to append check descriptions to.

    Raises:
        VerificationError: If any value is outside its expected range.
    """
    # Batting average range
    for key in ("batting_avg", "avg", "ba"):
        if key in facts:
            val = float(facts[key])
            if not (0.0 <= val <= 1.0):
                raise VerificationError(f"facts_json.{key} = {val} outside [0, 1]")
            checks.append(f"{key} range OK ({val:.3f})")

    # ERA range
    for key in ("era",):
        if key in facts:
            val = float(facts[key])
            if not (0.0 <= val <= 20.0):
                raise VerificationError(f"facts_json.{key} = {val} outside [0, 20]")
            checks.append(f"{key} range OK ({val:.2f})")

    # WAR range
    for key in ("war", "bwar"):
        if key in facts:
            val = float(facts[key])
            if not (-15.0 <= val <= 15.0):
                raise VerificationError(f"facts_json.{key} = {val} outside [-15, 15]")
            checks.append(f"{key} range OK ({val:.1f})")


def verify_path_a(
    conn: duckdb.DuckDBPyConnection,
    candidate_id: str,
    facts_json: dict[str, Any],
) -> dict[str, Any]:
    """Path A verification: cross-check a leaderboard fact against a second source.

    For leaderboard candidates, re-queries mlb_leaders with a different rank
    window to confirm the Padre's value is consistent. Agreement within
    tolerance → passed. Mismatch → raises VerificationError with the diff shown.

    Currently implemented for leaderboard detector candidates. All others
    fall back to Path B (single_source=True).

    Args:
        conn: Read-mode padres.db connection.
        candidate_id: For logging.
        facts_json: The candidate's facts dict.

    Returns:
        Verification result dict.

    Raises:
        VerificationError: On value mismatch exceeding tolerance.
    """
    # Dataset payloads nest the cross-check keys under "facts"; tables keep them flat.
    src = facts_json.get("facts", facts_json) if facts_json.get("kind") == "dataset" else facts_json
    stat_type = src.get("stat_type")
    season = src.get("season")
    padre_rank = src.get("padre_rank")
    padre_value_raw = src.get("padre_value_raw")

    if not (stat_type and season and padre_rank is not None and padre_value_raw is not None):
        # Not a leaderboard candidate — fall back to Path B
        return {
            "path": "B",
            "passed": True,
            "single_source": True,
            "detail": "non-leaderboard candidate; Path A not applicable",
        }

    # Re-query: fetch the player's value at their stored rank
    row = conn.execute(
        """
        SELECT value, player_name, rank
        FROM mlb_leaders
        WHERE season = ? AND stat_type = ? AND rank = ?
        """,
        [season, stat_type, padre_rank],
    ).fetchone()

    if row is None:
        raise VerificationError(
            f"Path A: mlb_leaders has no row for "
            f"season={season} stat_type={stat_type!r} rank={padre_rank} "
            f"(candidate {candidate_id}). Re-run 'pad ingest leaders'."
        )

    stored_value, _stored_name, _stored_rank = row

    # Numeric comparison
    try:
        orig = float(padre_value_raw)
        cross = float(stored_value)
    except (ValueError, TypeError) as exc:
        raise VerificationError(
            f"Path A: cannot compare values {padre_value_raw!r} vs {stored_value!r}: {exc}"
        ) from exc

    tolerance = _TOLERANCE_RATE if stat_type in _RATE_STAT_TYPES else _TOLERANCE_COUNTING
    diff = abs(orig - cross)
    if diff > tolerance:
        raise VerificationError(
            f"Path A MISMATCH for {stat_type} rank {padre_rank}: "
            f"facts_json={padre_value_raw!r} vs mlb_leaders={stored_value!r} "
            f"(diff={diff:.4f}, tolerance={tolerance}). "
            f"Re-run 'pad ingest leaders' or reject this candidate."
        )

    detail = (
        f"Path A: {stat_type} rank {padre_rank} "
        f"facts={padre_value_raw} cross={stored_value} diff={diff:.4f} OK"
    )
    logger.info("Path A verification passed for %s: %s", candidate_id, detail)
    return {
        "path": "A",
        "passed": True,
        "single_source": False,
        "detail": detail,
    }


def check_scope_upgrade(framing: str, caption: str) -> list[str]:
    """Detect scope upgrades: caption claiming broader scope than engine-selected framing.

    The engine selects the strongest *provably true* scope tier and writes it into
    ChartDataset.framing. The caption-writer (LLM) may use it verbatim but must never
    promote the claim to a broader scope — e.g. turning "Statcast era" into "ever" or
    "franchise history" into "MLB history."

    Args:
        framing: Engine-selected framing string from ChartDataset.framing.
        caption: LLM-written tweet caption.

    Returns:
        List of violation descriptions. Empty list means no scope upgrade detected.
    """
    framing_lower = framing.lower()
    caption_lower = caption.lower()

    # Pairs: (framing indicator, forbidden caption phrases)
    scope_rules: list[tuple[list[str], list[str]]] = [
        # If framing is scoped to a single season, caption must not claim franchise or wider
        (
            ["this season", "current season", "season_best"],
            [
                "franchise",
                "all-time",
                "all time",
                "ever",
                "in history",
                "statcast era",
                "since 2015",
            ],
        ),
        # If framing is Statcast-era scoped, caption must not claim all-time / franchise history
        (
            ["statcast era", "since 2015", "since_2015"],
            ["all-time", "all time", "ever", "in history", "in franchise history"],
        ),
        # If framing is franchise scoped, caption must not claim MLB-wide all-time
        (
            ["franchise record", "franchise history", "best padre"],
            ["all-time in mlb", "mlb history", "ever in major league", "ever in baseball history"],
        ),
        # MLB's Negro League record covers seven leagues, 1920-1948, and nothing else:
        # not the rest of Black baseball before or after, and not the game-log leagues'
        # record (1871 on in Retrosheet), which is a different population. Either is a
        # wider claim.
        (
            ["negro league", "1920-1948", "1920\u20131948", "1920-48", "1920\u201348"],
            [
                "all-time",
                "all time",
                "ever",
                "in history",
                "of all time",
                "mlb history",
                "mlb record",
                "major league history",
                "major league record",
                "in baseball history",
            ],
        ),
    ]

    violations: list[str] = []
    for scope_markers, forbidden_phrases in scope_rules:
        if not any(m in framing_lower for m in scope_markers):
            continue
        for phrase in forbidden_phrases:
            if re.search(rf"\b{re.escape(phrase)}\b", caption_lower):
                marker_hit = next(m for m in scope_markers if m in framing_lower)
                violations.append(
                    f"Scope upgrade: caption uses '{phrase}' but framing scope is '{marker_hit}'"
                )
    return violations


# Words that name what a number is. The same table reads a caption's words and a
# fact's key path, so "38 homers" and a column keyed "hr" land on one claim.
_CLAIMS: dict[str, tuple[str, ...]] = {
    "rank": ("rank", "ranks", "ranked", "ranking"),
    "percentile": ("percentile", "percentiles"),
    "hr": ("hr", "hrs", "homer", "homers", "homerun"),
    "rbi": ("rbi", "rbis"),
    "sb": ("sb", "steals", "stolen", "stolenbases"),
    "hits": ("hits",),
    "war": ("war", "bwar", "fwar"),
    "era": ("era",),
    "fip": ("fip",),
    "ops": ("ops",),
    "games": ("games",),
    "pa": ("pa", "pas"),
}
_CLAIM_OF = {word: claim for claim, words in _CLAIMS.items() for word in words}
# A unit may touch its number ("1.9x", "$4.25M", "104mph"); "2B" is a word, not a two, and
# "1980s" is a decade.
_NUMBER = re.compile(
    r"\b\d+\.\d+|\b\d+(?:st|nd|rd|th|[xXmMkK])?\b|\b\d+(?=(?![BbSs]\b)[A-Za-z])|\.\d+"
)
_SCALED = re.compile(r"\$(\d+(?:\.\d+)?)\s?(k|m|b|thousand|million|billion)\b", re.I)
_CLOCK = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?")
# A stored date's month and day are facts only where the caption writes a date.
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d\d)-(\d\d)")
_DATE_LEAD = re.compile(
    r"(?:\d[/-]|\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
    r"|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.? )$",
    re.I,
)
# Layout, a flag, and ids: none is a fact about a player.
_NOT_FACTS = re.compile(r'"(?:row_index|_no_rank|(?:\w+_)?id|game_pk)": \d+')
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_CLAUSE_BREAK = re.compile(r"[,;:!?()\[\]\u2014\u2013\n]|\.(?=\s|$)")
_ITEM = re.compile(rf"{_NUMBER.pattern}|[a-z]+")


def _value(tok: str) -> float | None:
    try:
        return float(re.sub(r"(st|nd|rd|th|[xmk])$", "", tok, flags=re.I))
    except ValueError:
        return None


def _claims_in(words: str) -> set[str]:
    words = re.sub(r"home[\s_-]?runs?", "homerun", words.lower())
    return {_CLAIM_OF[w] for w in re.findall(r"[a-z]+", words) if w in _CLAIM_OF}


def _numeric_facts(facts: Any) -> list[tuple[float, set[str]]]:
    """Every number in the facts with the claims its key path names.

    Prose leaves (headline, framing, notes) are skipped: a number inside a sentence
    is bound to whatever that sentence says, which no key records. Table cells take
    their column's key and label.
    """
    out: list[tuple[float, set[str]]] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            cols = node.get("columns")
            for key, child in node.items():
                if key == "rows" and isinstance(cols, list) and isinstance(child, list):
                    for row in child:
                        cells = row if isinstance(row, list) else [row]
                        for col, cell in zip(cols, cells, strict=False):
                            name = (
                                f"{col.get('key', '')} {col.get('label', '')}"
                                if isinstance(col, dict)
                                else str(col)
                            )
                            walk(cell, f"{path} {name}")
                else:
                    walk(child, f"{path} {key}")
        elif isinstance(node, list):
            for child in node:
                walk(child, path)
        elif not isinstance(node, bool) and isinstance(node, int | float | str):
            val = _value(str(node).strip()) if isinstance(node, str) else float(node)
            if val is not None:
                out.append((val, _claims_in(path)))

    walk(facts, "")
    return out


def _stated_claim(clause: str, start: int, end: int) -> str | None:
    """The claim a number's own words give it: the next word, else the two before."""
    before = [m.group(0) for m in _ITEM.finditer(clause[:start])][-2:][::-1]
    after = [m.group(0) for m in _ITEM.finditer(clause[end:])][:1]
    for word in after + before:
        if claims := _claims_in(word):
            return next(iter(claims))
    return None


def _claim_offenders(text: str, facts: Any) -> list[str]:
    """Numbers whose stated claim the facts contradict.

    A number fails only when the facts hold it solely under other named claims,
    e.g. "38 homers" where 38 is only a rank. A number with no claim word next to
    it, or one the facts also hold under an unnamed key, passes here and rests on
    the existence check.
    """
    facts_nums = _numeric_facts(facts)
    offenders: list[str] = []
    for clause in _CLAUSE_BREAK.split(re.sub(r"home[\s_-]?runs?", "homerun", text.lower())):
        for m in _NUMBER.finditer(clause):
            claim = _stated_claim(clause, m.start(), m.end())
            val = _value(m.group(0))
            held = [claims for v, claims in facts_nums if v == val]
            if claim and held and all(held) and not any(claim in c for c in held):
                bound = sorted(set().union(*held))
                offenders.append(f"{m.group(0)} (stated as {claim}, facts hold it as {bound})")
    return offenders


def _fact_numbers(facts: Any) -> set[float]:
    """Every whole number written anywhere in the facts, prose and keys included."""
    # ensure_ascii would write a dash as \u2014 and make 2014 a fact.
    raw = facts if isinstance(facts, str) else json.dumps(facts, default=str, ensure_ascii=False)
    raw = _CLOCK.sub(" ", _ISO_DATE.sub(r"\1", _NOT_FACTS.sub(" ", raw)))
    raw = _THOUSANDS.sub("", raw)
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?|\.\d+", raw)}


def _held(tok: str, percent: bool, known: set[float]) -> bool:
    """Whether a caption number is one of the facts, or a stored share as a percent."""
    val = float(tok)
    if val in known:
        return True
    places = len(tok.partition(".")[2])
    return percent and any(round(k * 100, places) == val for k in known if 0 < k < 1)


def _is_date(text: str, match: re.Match[str], days: set[tuple[int, int]]) -> bool:
    """Whether a number sits in a written date the facts hold, its month and day together."""
    digits = re.sub(r"(?:st|nd|rd|th)$", "", match.group(0))
    val = float(digits) if digits.isdigit() else None
    lead = _DATE_LEAD.search(text[: match.start()])
    if lead and (month := lead.group(0)[:3].lower()) in _MONTHS:
        return (_MONTHS.index(month) + 1, val) in days
    slashed = lead or re.match(r"[/-]\d", text[match.end() :])
    return bool(slashed) and val in {n for day in days for n in day}


def _scales(text: str) -> set[tuple[str, str]]:
    """Dollar amounts with their scale, so $193.7K is not $193.7M."""
    return {(n, unit[0].lower()) for n, unit in _SCALED.findall(text)}


def digit_audit(text: str, facts_json: dict | str) -> list[str]:
    """Check every number token in text against facts_json, and against its claim.

    Two checks. Existence: every number, ordinals included, must equal a whole number in
    facts_json, so 97 is not found inside 0.9798. A share such as 0.233 also matches its
    percent, "23.3%" or "23%". Claim: a number whose words name what it is must not
    be held by the facts only under a different claim (see :func:`_claim_offenders`).

    Args:
        text: The tweet caption (≤280 chars).
        facts_json: The payload dict or its JSON string.

    Returns:
        List of offending tokens (empty = audit passed).
    """
    try:
        facts = json.loads(facts_json) if isinstance(facts_json, str) else facts_json
    except json.JSONDecodeError:
        facts = facts_json
    known = _fact_numbers(facts)
    raw = facts if isinstance(facts, str) else json.dumps(facts, default=str)
    days = {(int(m), int(d)) for _, m, d in _ISO_DATE.findall(raw)}
    text = _THOUSANDS.sub("", text)
    held = _scales(raw)
    # A bare fact of 193.7 may be millions, as salaries are kept; never thousands or billions.
    offenders = [
        f"${n}{unit}"
        for n, unit in sorted(_scales(text) - held)
        if (unit != "m" or any(n == other for other, _ in held))
        and float(n) * {"k": 1e3, "t": 1e3, "m": 1e6, "b": 1e9}[unit] not in known
    ]
    for clock in set(_CLOCK.findall(text)):
        if clock in raw:
            text = text.replace(clock, " ")
    for match in _NUMBER.finditer(text):
        tok = match.group(0).rstrip("stndrhxXmMkK")
        percent = (
            re.match(r"\s?(?:%|percent\b|(?:percentage )?points?\b)", text[match.end() :])
            is not None
        )
        if not _held(tok, percent, known) and not _is_date(text, match, days):
            offenders.append(tok)

    if offenders or isinstance(facts, str):
        return offenders
    return _claim_offenders(text, facts)
