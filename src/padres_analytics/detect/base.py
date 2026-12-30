"""Detector protocol, registry, and emit() helper."""

from __future__ import annotations

import json
import logging
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from padres_analytics.detect.candidates import StatCandidate
from padres_analytics.detect.scoring import min_novelty_threshold
from padres_analytics.ingest.runs import record_run

if TYPE_CHECKING:
    import duckdb

    from padres_analytics.detect.investing import Charge, WealthAccount

logger = logging.getLogger(__name__)

_REGISTRY: dict[str, Detector] = {}

# Why the detector now running found nothing; None outside a standing run.
explanations: ContextVar[list[tuple[str, str]] | None] = ContextVar("explanations", default=None)


def explain(status: str, reason: str) -> None:
    """Say why a detector is returning nothing, for the run record.

    Args:
        status: ``zero`` (looked, nothing cleared the bar), ``stale``, ``unsupported``,
            ``unmeasured`` or ``queue_empty``. Only ``zero`` is a finding about baseball.
        reason: What was missing, or the nearest miss.
    """
    logger.info("%s: %s", status, reason)
    if (said := explanations.get()) is not None:
        said.append((status, reason))


# Scopes that assert something about San Diego specifically. A claim at one of
# these scopes about a player who was never a Padre is not merely wrong, it is
# structurally impossible, so it raises rather than warns.
_FRANCHISE_SCOPES = ("franchise", "since_1969")


class SubjectNotAPadreError(ValueError):
    """A franchise-scoped candidate names a player with no San Diego season."""


def _check_subject(
    candidate: StatCandidate,
    franchise_ids: set[int],
    franchise_names: set[str] | None = None,
) -> None:
    """Reject a franchise-scoped claim whose subject never played for San Diego.

    Guards the class of bug that let ``career_chase`` emit "Aaron Judge is the
    Padres' all-time home run leader (302 HR)" — a leaderboard query missing its
    team filter. The detector-side SQL is fixed, but the gate is what stops the
    next unscoped query from reaching the board.

    Checks the id when facts carry one and falls back to the name when they do
    not: ``career_chase`` writes only ``player_name``, so an id-only gate would
    miss the very claim that motivated this check.

    Args:
        candidate: The candidate about to be written.
        franchise_ids: Every player id with a Padres season. An empty set means
            the source tables are missing, in which case the check is skipped —
            it must not fail every candidate when it simply cannot verify.
        franchise_names: Names of the same players, for id-less facts.

    Raises:
        SubjectNotAPadreError: If the subject is identifiable and not a Padre.
    """
    if not franchise_ids:
        return
    if not any(s in candidate.claim_scope for s in _FRANCHISE_SCOPES):
        return

    facts = candidate.facts_json.get("facts") or {}
    subject_id = facts.get("padre_player_id") or facts.get("player_id")
    subject_name = facts.get("player_name") or facts.get("lead_player")

    if subject_id is not None:
        if int(subject_id) in franchise_ids:
            return
    elif subject_name and franchise_names is not None:
        if subject_name in franchise_names:
            return
    else:
        return  # nothing identifiable to check

    raise SubjectNotAPadreError(
        f"{candidate.detector}: claim scoped '{candidate.claim_scope}' names "
        f"{subject_name or f'player_id={subject_id}'}, who has no San Diego season. "
        f"The detector's query is almost certainly missing a team filter."
    )


@runtime_checkable
class Detector(Protocol):
    """Protocol every detector must satisfy."""

    name: str

    def run(
        self,
        conn: duckdb.DuckDBPyConnection,
        as_of: date,
    ) -> list[StatCandidate]:
        """Run the detector and return zero or more candidates.

        Args:
            conn: A read-only connection to padres.db with hist attached.
            as_of: The reference date for "today" (always America/Los_Angeles).

        Returns:
            List of StatCandidate objects. Empty list is valid (no news).
        """
        ...


def register(detector: Detector) -> Detector:
    """Register a detector instance in the global registry.

    Args:
        detector: A Detector-protocol-compliant instance.

    Returns:
        The same detector (allows use as a decorator on instances).
    """
    _REGISTRY[detector.name] = detector
    logger.debug("Registered detector: %s", detector.name)
    return detector


def get_detector(name: str) -> Detector:
    """Retrieve a registered detector by name.

    Args:
        name: Detector name.

    Returns:
        The detector instance.

    Raises:
        KeyError: If no detector with this name is registered.
    """
    if name not in _REGISTRY:
        raise KeyError(f"No detector named '{name}'. Registered: {sorted(_REGISTRY)}")
    return _REGISTRY[name]


def all_detectors() -> list[str]:
    """Return sorted list of all registered detector names."""
    return sorted(_REGISTRY)


@dataclass
class _Budget:
    """The season's alpha-wealth account plus the config that governs it."""

    account: WealthAccount
    mode: str
    opening: float
    season: int


def _open_budget(
    conn: duckdb.DuckDBPyConnection, status: dict[str, str] | None = None
) -> _Budget | None:
    """Load the season's alpha-wealth, or None when the budget is off/unavailable.

    A missing ledger or an unreadable registry must not take a detector run down
    with it. It is logged and, through ``status``, handed to the caller to put in
    the run record: a budget that did not charge a run must show on that run.

    Args:
        conn: A write-mode connection to padres.db.
        status: Filled with ``budget`` set to ``off``, ``ok`` or ``unavailable``
            and, when unavailable, ``reason``.
    """
    status = status if status is not None else {}
    try:
        from padres_analytics.detect.investing import load_account
        from padres_analytics.detect.registry import load_registry

        cfg = load_registry().scan
        if cfg.investing_mode == "off":
            status["budget"] = "off"
            return None
        season = date.today().year
        account = load_account(
            conn,
            season,
            alpha=cfg.investing_alpha,
            gamma=cfg.investing_gamma,
        )
        status["budget"] = "ok"
        return _Budget(account, cfg.investing_mode, account.wealth, season)
    except Exception as exc:
        logger.warning("emit: alpha-investing budget unavailable, claims not charged: %s", exc)
        status["budget"] = "unavailable"
        status["reason"] = f"{type(exc).__name__}: {exc}"
        return None


def _fund(
    budget: _Budget,
    candidate: StatCandidate,
    charges: list[tuple[str, str, Charge, float]],
) -> bool:
    """Charge one claim against the budget; return whether it may be written.

    Only a claim that ran a test is charged. A place in a list orders the Board; it is not
    a p-value, so charging it would count noise as discoveries. A milestone countdown has
    no tail at all. Neither is refused: both are true as printed.
    """
    from padres_analytics.detect.interest import claim_key

    evidence = candidate.rarity_evidence
    tail = evidence.tail() if evidence is not None else None
    if evidence is None or tail is None or not evidence.tested:
        return True

    charge = budget.account.charge(float(tail))
    key = "|".join(str(part) for part in claim_key(candidate.detector, candidate.facts_json))
    charges.append((key, candidate.detector, charge, float(tail)))
    return charge.rejected or budget.mode == "advisory"


def _settle(
    conn: duckdb.DuckDBPyConnection,
    budget: _Budget,
    charges: list[tuple[str, str, Charge, float]],
    battery_size: int | None,
) -> None:
    """Write the run's charges to the ledger and say what the season now holds."""
    from padres_analytics.detect.investing import record_charges, undercharge_ratio

    if not charges:
        return
    try:
        record_charges(
            conn,
            charges,
            season=budget.season,
            as_of=date.today(),
            source="emit",
            battery_size=battery_size or 0,
            rule=budget.account.rule,
        )
    except Exception as exc:
        logger.warning("emit: alpha-investing ledger write failed: %s", exc)

    refused = sum(1 for _, _, c, _ in charges if not c.rejected)
    logger.info(
        "emit: alpha-investing mode=%s season=%d wealth %.5f -> %.5f | "
        "charged=%d funded=%d refused=%d | battery=%s uncharged %.0fx per charged claim",
        budget.mode,
        budget.season,
        budget.opening,
        budget.account.wealth,
        len(charges),
        len(charges) - refused,
        refused,
        battery_size if battery_size is not None else "unknown",
        undercharge_ratio(len(charges), battery_size or 0),
    )
    if not budget.account.solvent:
        logger.warning(
            "emit: season %d alpha-wealth is exhausted — the exploration program has "
            "spent its false-discovery budget. Further claims are unfunded.",
            budget.season,
        )


def _supersede(
    conn: duckdb.DuckDBPyConnection, candidate: StatCandidate, batch_ids: set[str]
) -> None:
    """Retire older ``new`` cards making the same claim with different figures.

    The claim key is ``(detector, subject)``; ``candidate_id`` hashes the figures,
    so 206 HR and 213 HR get different ids. Spatial subjects carry no season, so
    those also match on ``coverage_window``. A replay of an earlier date never retires
    a later claim.

    A card with any draft is left as it is: DuckDB refuses to update an indexed
    column on a row another table references, and a shipped card must not change.
    """
    rows = conn.execute(
        """
        SELECT candidate_id FROM stat_candidates
        WHERE detector = ? AND subject = ? AND status = 'new' AND as_of <= ?
          AND (payload_kind != 'spatial' OR coverage_window = ?)
        """,
        [candidate.detector, candidate.subject, candidate.as_of, candidate.coverage_window],
    ).fetchall()
    stale = [r[0] for r in rows if r[0] not in batch_ids]
    if not stale:
        return

    drafted = {r[0] for r in conn.execute("SELECT candidate_id FROM tweet_drafts").fetchall()}
    for old_id in stale:
        if old_id in drafted:
            logger.warning(
                "emit: %s has a draft, left beside newer %s", old_id, candidate.candidate_id
            )
            continue
        conn.execute(
            "UPDATE stat_candidates SET status = 'superseded' WHERE candidate_id = ?",
            [old_id],
        )
        logger.info("Superseded candidate %s with %s", old_id, candidate.candidate_id)


def _retire_batch_twins(conn: duckdb.DuckDBPyConnection, candidates: list[StatCandidate]) -> None:
    """Keep one card per claim when a single batch holds several figures for it.

    :func:`_supersede` spares every id in the batch, so two figures for one claim
    emitted together would both stay on the Board. The higher-scoring one is
    kept, the later one on a tie; a card with a draft is left as it is.
    """
    groups: dict[tuple[str, str | None, str | None], list[StatCandidate]] = {}
    for c in candidates:
        window = c.coverage_window if c.payload_kind == "spatial" else None
        groups.setdefault((c.detector, c.subject, window), []).append(c)

    drafted: set[str] | None = None
    for twins in groups.values():
        keep = max(reversed(twins), key=lambda c: c.novelty_score)
        for other in twins:
            if other.candidate_id == keep.candidate_id:
                continue
            if drafted is None:
                drafted = {
                    r[0] for r in conn.execute("SELECT candidate_id FROM tweet_drafts").fetchall()
                }
            if other.candidate_id in drafted:
                continue
            conn.execute(
                "UPDATE stat_candidates SET status = 'superseded' "
                "WHERE candidate_id = ? AND status = 'new'",
                [other.candidate_id],
            )
            logger.info(
                "Superseded %s with %s in the same batch", other.candidate_id, keep.candidate_id
            )


def outdated_by(conn: duckdb.DuckDBPyConnection, candidate_id: str) -> str | None:
    """Why this candidate's figures can no longer be used, or None if they can.

    Drafted rows cannot be marked superseded (see :func:`_supersede`), so a newer
    row for the same claim counts as well as the status.
    """
    # ponytail: rows within a minute are one batch, which keeps both; a batch id
    # column would say so exactly.
    row = conn.execute(
        """
        SELECT o.status, n.candidate_id
        FROM stat_candidates o
        LEFT JOIN stat_candidates n
          ON n.detector = o.detector AND n.subject = o.subject
         AND n.status != 'superseded'
         AND n.ingested_at > o.ingested_at + INTERVAL 1 MINUTE
         AND (o.payload_kind != 'spatial' OR n.coverage_window = o.coverage_window)
        WHERE o.candidate_id = ?
        ORDER BY n.ingested_at DESC
        LIMIT 1
        """,
        [candidate_id],
    ).fetchone()
    if row is None:
        return None
    status, newer = row
    if newer:
        return f"Candidate {candidate_id} has newer figures in {newer}."
    return f"Candidate {candidate_id} was superseded." if status == "superseded" else None


def emit(
    conn: duckdb.DuckDBPyConnection,
    candidates: list[StatCandidate],
    *,
    battery_size: int | None = None,
    detector: str | None = None,
    gates: dict[str, int] | None = None,
    outcome: dict[str, str] | None = None,
) -> int:
    """Write candidates to stat_candidates, skipping below-threshold and duplicates.

    An emitted claim supersedes older unshipped cards for the same detector and
    subject (see :func:`_supersede`).

    Scores every candidate through :func:`~padres_analytics.detect.interest.score_candidate`
    and stores that as the ranking value, overwriting whatever the detector
    self-reported. There is one scorer, not two: the detector-supplied
    ``novelty_score`` was a weighted average of one live input and three
    hardcoded constants, and its constant floor sat above the emission
    threshold, so nothing was ever filtered for being dull.

    This is also where the season's alpha-investing budget is charged, because
    this is the one funnel every detector passes through. Charging it inside the
    scanner covered the scan path and quietly exempted ``hypothesize``, ``study``
    and every legacy detector — a budget with an unadvertised hole is the exact
    failure that ruled Benjamini-Hochberg out in the first place. Here, a new
    discovery path cannot be added without paying.

    Only *new* claims are charged. A duplicate is the same claim restated, not a
    fresh hypothesis test, and charging it would bill the search twice for one
    question. A restatement includes the same figures under a new ``candidate_id``
    because a presentation field changed (see :func:`_restated_by`).

    Every call writes one ``ingest_runs`` row, ``detect/<detector>``, with the count
    at each gate and whether the budget was available. A failure leaves the row
    incomplete.

    Args:
        conn: A write-mode connection to padres.db.
        candidates: Candidates returned by a detector.
        battery_size: Comparisons the calling run performed, when it knows. Used
            only to record how much of the multiplicity the budget did not pay
            for; paths that cannot count their own battery record 0 rather than
            guessing.
        detector: Name for the run record when ``candidates`` is empty or mixed.
            An empty run is still a run: a detector that found nothing is the
            figure a yield audit needs.
        gates: Survivor counts the caller measured before emit (hits, rarity
            floor, FDR, dedup), kept in the run record beside emit's own.
        outcome: The detector's status and reason, so an empty run says why.

    Returns:
        Number of new rows inserted.
    """
    names = Counter(c.detector for c in candidates)
    label = detector or (next(iter(names)) if len(names) == 1 else "mixed" if names else "emit")
    as_ofs = [c.as_of for c in candidates]
    if not _run_table_exists(conn):
        logger.error(
            "emit: no run record for detect/%s, the ingest_runs table is missing; "
            "the claims are still written",
            label,
        )
        return _write_candidates(conn, candidates, battery_size, {"budget_status": {}})
    with record_run(conn, f"detect/{label}") as run:
        stats: dict[str, Any] = {"budget_status": {}}
        inserted = _write_candidates(conn, candidates, battery_size, stats)
        status = stats.pop("budget_status")
        run["rows_written"] = inserted
        run["coverage_through"] = max(as_ofs) if as_ofs else None
        run["counts"] = {
            "received": len(candidates),
            "detectors": dict(sorted(names.items())),
            "battery_size": battery_size,
            "budget": status.get("budget", "not_opened"),
            **({"gates": gates} if gates else {}),
            **({"outcome": outcome} if outcome else {}),
            **stats,
            "inserted": inserted,
        }
        unavailable = status.get("budget") == "unavailable"
        run["checks"] = {
            "budget_available": {
                "ok": not unavailable,
                "detail": status.get("reason", status.get("budget", "not_opened")),
            }
        }
    return inserted


def _run_table_exists(conn: duckdb.DuckDBPyConnection) -> bool:
    """Whether ingest_runs can take a run record. The record is telemetry, not the claim."""
    row = conn.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = 'ingest_runs'"
    ).fetchone()
    return bool(row and row[0])


def _restated_by(conn: duckdb.DuckDBPyConnection, candidate: StatCandidate) -> str | None:
    """Id of a live card that already says this claim with these figures, if any.

    ``candidate_id`` hashes the whole facts dict, so a changed card hint or source
    label made one claim two ids and put both on the Board. Same claim key and the
    same headline and figures is the same claim restated, whatever the wrapping.
    Superseded rows are not live, so a figure that moved back is left to the
    revival path.
    """
    mine = (candidate.facts_json.get("headline"), candidate.facts_json.get("facts"))
    rows = conn.execute(
        """
        SELECT candidate_id, facts_json FROM stat_candidates
        WHERE detector = ? AND subject = ? AND candidate_id != ? AND status != 'superseded'
          AND (payload_kind != 'spatial' OR coverage_window = ?)
        ORDER BY ingested_at, candidate_id
        """,
        [candidate.detector, candidate.subject, candidate.candidate_id, candidate.coverage_window],
    ).fetchall()
    for cid, raw in rows:
        theirs = json.loads(raw) if isinstance(raw, str) else (raw or {})
        if (theirs.get("headline"), theirs.get("facts")) == mine:
            return str(cid)
    return None


def _write_candidates(
    conn: duckdb.DuckDBPyConnection,
    candidates: list[StatCandidate],
    battery_size: int | None,
    stats: dict[str, Any],
) -> int:
    """Score, dedupe, charge and insert; ``stats`` receives what happened at each gate."""
    from padres_analytics.detect.interest import score_candidate
    from padres_analytics.detect.sql import franchise_player_ids, franchise_player_names

    threshold = min_novelty_threshold()
    franchise_ids = franchise_player_ids(conn)
    franchise_names = franchise_player_names(conn)
    stats.update(
        suppressed_dull=0,
        duplicate_id=0,
        duplicate_claim=0,
        tested=0,
        ranked_only=0,
        charged=0,
        budget_refused=0,
        unscored=0,
    )
    budget = _open_budget(conn, stats["budget_status"])
    inserted = 0
    batch_ids = {c.candidate_id for c in candidates}
    unscored: list[str] = []
    charges: list[tuple[str, str, Charge, float]] = []

    for c in candidates:
        _check_subject(c, franchise_ids, franchise_names)

        interest = score_candidate(c.detector, c.facts_json, evidence=c.rarity_evidence)
        if c.rarity_evidence is None:
            unscored.append(c.detector)
        c.novelty_score = interest.score
        c.novelty_components = dict(interest.components)
        tested = c.rarity_evidence is not None and c.rarity_evidence.tested
        c.novelty_components["tested"] = float(tested)
        stats["tested" if tested else "ranked_only"] += 1

        # Only filter on a verdict that was actually reached. An unscored
        # candidate is one nothing could be read from, and dropping it would
        # silently delete claims for being unrecognised rather than dull.
        if interest.scored and interest.score < threshold:
            logger.info(
                "Suppressed %s (%s): interest %.2f < %.2f — %s",
                c.candidate_id,
                c.detector,
                interest.score,
                threshold,
                "; ".join(interest.flags) or "no reason recorded",
            )
            # Dull now still means the old figures are stale.
            stats["suppressed_dull"] += 1
            _supersede(conn, c, batch_ids)
            continue

        existing = conn.execute(
            "SELECT candidate_id FROM stat_candidates WHERE candidate_id = ?",
            [c.candidate_id],
        ).fetchone()

        if existing:
            # A figure that moved back (a stat correction) revives its old row.
            conn.execute(
                """
                UPDATE stat_candidates SET status = 'new'
                WHERE candidate_id = ? AND status = 'superseded'
                  AND candidate_id NOT IN (SELECT candidate_id FROM tweet_drafts)
                """,
                [c.candidate_id],
            )
            _supersede(conn, c, batch_ids)
            stats["duplicate_id"] += 1
            logger.debug("Duplicate candidate %s — skipping", c.candidate_id)
            continue

        twin = _restated_by(conn, c)
        if twin is not None:
            _supersede(conn, c, batch_ids | {twin})
            stats["duplicate_claim"] += 1
            logger.info("Candidate %s restates %s — skipping", c.candidate_id, twin)
            continue

        if budget is not None and not _fund(budget, c, charges):
            _supersede(conn, c, batch_ids)
            continue

        conn.execute(
            """
            INSERT INTO stat_candidates (
                candidate_id, detector, subject, as_of, category,
                payload_kind, facts_json, provenance_json,
                coverage_window, claim_scope, novelty_score, novelty_components
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                c.candidate_id,
                c.detector,
                c.subject,
                c.as_of,
                c.category,
                c.payload_kind,
                json.dumps(c.facts_json),
                json.dumps(c.provenance_json),
                c.coverage_window,
                c.claim_scope,
                c.novelty_score,
                json.dumps(c.novelty_components) if c.novelty_components else None,
            ],
        )
        _supersede(conn, c, batch_ids)
        inserted += 1
        logger.info("Emitted candidate %s (%s)", c.candidate_id, c.detector)

    _retire_batch_twins(conn, candidates)

    if budget is not None:
        _settle(conn, budget, charges, battery_size)
        stats["charged"] = len(charges)
        stats["budget_refused"] = sum(1 for _, _, c, _ in charges if not c.rejected)
        stats["budget_mode"] = budget.mode
        stats["wealth_before"] = budget.opening
        stats["wealth_after"] = budget.account.wealth

    stats["unscored"] = len(unscored)
    if unscored:
        # Loud on purpose. A detector with no evidence is scored on stakes and
        # tension alone, and its surprise term is *absent* rather than measured —
        # a zero there means "not scored", not "not surprising". This warning is
        # the temporary allowance while detectors are converted; it should reach
        # zero, at which point the allowance becomes a hard error.
        counts = Counter(unscored)
        logger.warning(
            "%d candidate(s) supplied no RarityEvidence and were scored on stakes/tension only: %s",
            len(unscored),
            ", ".join(f"{name} x{n}" for name, n in sorted(counts.items())),
        )

    return inserted
