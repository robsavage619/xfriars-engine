"""Unit tests for detect/investing.py — the season-long false-discovery budget."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.detect.candidates import RarityEvidence, StatCandidate
from padres_analytics.detect.investing import (
    GAMMA_DEFAULT,
    WealthAccount,
    load_account,
    record_charges,
    undercharge_ratio,
)

# ── the investing rules ──────────────────────────────────────────────────────


def test_opening_account_starts_at_alpha() -> None:
    acct = WealthAccount.opening(alpha=0.05)
    assert acct.wealth == pytest.approx(0.05)
    assert acct.initial_wealth == pytest.approx(0.05)
    assert acct.solvent


def test_gamma_fixed_cost_is_exactly_w0_over_gamma() -> None:
    """The rule's defining property: a flat, predictable burn rate.

    alpha_j = W0/(W0+gamma) makes alpha_j/(1-alpha_j) collapse to W0/gamma. If
    this drifts, the "one discovery funds gamma tests" contract is broken.
    """
    acct = WealthAccount.opening(alpha=0.05, gamma=200.0)
    charge = acct.charge(p_value=1.0)  # certain acceptance
    assert charge.cost == pytest.approx(0.05 / 200.0)
    assert charge.payout == 0.0
    assert acct.wealth == pytest.approx(0.05 - 0.05 / 200.0)


def test_one_discovery_funds_gamma_tests_including_its_own() -> None:
    """A discovery buys gamma tests total — it pays its own way in, then 199 more."""
    acct = WealthAccount.opening(alpha=0.05, gamma=200.0)
    opening = acct.wealth
    acct.charge(p_value=0.0)  # certain rejection -> full alpha payout
    for _ in range(199):
        acct.charge(p_value=1.0)
    assert acct.wealth == pytest.approx(opening, abs=1e-9)
    # The 201st test is the one the discovery cannot cover.
    acct.charge(p_value=1.0)
    assert acct.wealth < opening


def test_quiet_run_drains_the_account() -> None:
    """A search that discovers nothing eventually cannot afford to look."""
    acct = WealthAccount.opening(alpha=0.05, gamma=50.0)
    for _ in range(60):
        acct.charge(p_value=1.0)
    assert not acct.solvent
    assert acct.next_alpha() == 0.0


def test_insolvent_account_rejects_and_spends_nothing() -> None:
    acct = WealthAccount(wealth=0.0, alpha=0.05, initial_wealth=0.05)
    charge = acct.charge(p_value=0.0)  # would be a certain discovery if funded
    assert not charge.rejected
    assert charge.cost == 0.0
    assert charge.payout == 0.0
    assert acct.wealth == 0.0


def test_best_foot_forward_commits_all_available_wealth() -> None:
    acct = WealthAccount.opening(alpha=0.05, rule="best_foot_forward")
    charge = acct.charge(p_value=1.0)
    assert charge.cost == pytest.approx(0.05)
    assert acct.wealth == pytest.approx(0.0)


def test_strong_claim_is_funded_and_weak_one_is_not() -> None:
    """The verdict is the whole point: p must clear the *invested* level."""
    acct = WealthAccount.opening(alpha=0.05, gamma=200.0)
    alpha_j = acct.next_alpha()
    assert acct.charge(p_value=alpha_j / 2).rejected
    assert not acct.charge(p_value=alpha_j * 2).rejected


def test_summary_reports_the_running_balance() -> None:
    acct = WealthAccount.opening(alpha=0.05, gamma=200.0)
    acct.charge(p_value=0.0)
    acct.charge(p_value=1.0)
    s = acct.summary()
    assert s["tests"] == 2.0
    assert s["discoveries"] == 1.0
    assert s["earned"] == pytest.approx(0.05)


# ── the undercharge report ───────────────────────────────────────────────────


def test_undercharge_ratio_reports_the_uncovered_multiplicity() -> None:
    assert undercharge_ratio(20, 2000) == pytest.approx(100.0)
    assert undercharge_ratio(0, 2000) == 0.0


# ── the ledger ───────────────────────────────────────────────────────────────


def test_load_account_on_empty_ledger_opens_fresh(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    acct = load_account(padres_db, 2026, alpha=0.05)
    assert acct.wealth == pytest.approx(0.05)


def test_wealth_survives_a_round_trip_through_the_ledger(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The budget is a season-long fact, so it must outlive the run that spent it.

    This is the whole reason the ledger exists: BH forgets everything between
    runs, which is exactly the gap alpha-investing closes.
    """
    acct = WealthAccount.opening(alpha=0.05, gamma=200.0)
    rows = []
    for i, p in enumerate([1.0, 1.0, 0.0]):
        charge = acct.charge(p)
        rows.append((f"claim-{i}", "scan_generic", charge, p))
    record_charges(
        padres_db,
        rows,
        season=2026,
        as_of=date(2026, 8, 16),
        source="scan",
        battery_size=1800,
        rule="gamma_fixed",
    )

    reloaded = load_account(padres_db, 2026, alpha=0.05, gamma=200.0)
    assert reloaded.wealth == pytest.approx(acct.wealth)


def test_ledger_is_scoped_per_season(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A new year is a new roster and a new set of questions — budgets don't carry."""
    acct = WealthAccount.opening(alpha=0.05, gamma=50.0)
    rows = [("claim-0", "scan_generic", acct.charge(1.0), 1.0)]
    record_charges(
        padres_db,
        rows,
        season=2025,
        as_of=date(2025, 8, 16),
        source="scan",
        battery_size=100,
        rule="gamma_fixed",
    )
    assert load_account(padres_db, 2026, alpha=0.05).wealth == pytest.approx(0.05)


def test_record_charges_is_idempotent_per_run(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A re-run of the same day must not double-charge the season."""
    acct = WealthAccount.opening(alpha=0.05, gamma=200.0)
    rows = [("claim-0", "scan_generic", acct.charge(1.0), 1.0)]
    for _ in range(2):
        record_charges(
            padres_db,
            rows,
            season=2026,
            as_of=date(2026, 8, 16),
            source="scan",
            battery_size=100,
            rule="gamma_fixed",
        )
    n = padres_db.execute("SELECT COUNT(*) FROM discovery_ledger").fetchone()
    assert n is not None and n[0] == 1


def test_empty_charge_list_writes_nothing(padres_db: duckdb.DuckDBPyConnection) -> None:
    record_charges(
        padres_db,
        [],
        season=2026,
        as_of=date(2026, 8, 16),
        source="scan",
        battery_size=0,
        rule="gamma_fixed",
    )
    n = padres_db.execute("SELECT COUNT(*) FROM discovery_ledger").fetchone()
    assert n is not None and n[0] == 0


def test_gamma_default_is_the_documented_contract() -> None:
    assert WealthAccount.opening().gamma == GAMMA_DEFAULT


# ── scanner wiring ───────────────────────────────────────────────────────────


def _candidate(cid: str, tail: float | None) -> StatCandidate:
    """A minimal candidate carrying (or deliberately lacking) a measurable tail."""
    return StatCandidate(
        candidate_id=cid,
        detector="scan_generic",
        subject="Test Padre",
        as_of=date(2026, 8, 16),
        payload_kind="chart",
        facts_json={"headline": cid, "facts": {"player_name": "Test Padre"}},
        provenance_json=[],
        coverage_window="2015+",
        claim_scope="statcast",
        novelty_score=0.0,
        rarity_evidence=(
            RarityEvidence(kind="none")
            if tail is None
            else RarityEvidence(kind="extremeness", tail_p=tail, search_space=1)
        ),
    )


def test_advisory_mode_charges_the_ledger_but_drops_nothing(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Advisory is the shipping default: it must observe without gating."""
    from padres_analytics.detect.registry import ScanConfig
    from padres_analytics.detect.scanner import GenericScanner

    cands = [_candidate("weak", 0.9), _candidate("strong", 1e-9)]
    kept = GenericScanner._charge_budget(
        padres_db, cands, ScanConfig(investing_mode="advisory"), date(2026, 8, 16), 1800
    )
    assert len(kept) == 2
    n = padres_db.execute("SELECT COUNT(*) FROM discovery_ledger").fetchone()
    assert n is not None and n[0] == 2


def test_strict_mode_refuses_the_claim_the_budget_cannot_fund(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    from padres_analytics.detect.registry import ScanConfig
    from padres_analytics.detect.scanner import GenericScanner

    cands = [_candidate("weak", 0.9), _candidate("strong", 1e-9)]
    kept = GenericScanner._charge_budget(
        padres_db, cands, ScanConfig(investing_mode="strict"), date(2026, 8, 16), 1800
    )
    assert [c.candidate_id for c in kept] == ["strong"]


def test_stakes_only_candidates_survive_strict_mode(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A milestone countdown has no tail to test, so the budget must not kill it.

    Charging an untestable claim would spend wealth on a verdict the budget
    cannot reach, and dropping it would silently delete every countdown card —
    which are among the best the engine produces.
    """
    from padres_analytics.detect.registry import ScanConfig
    from padres_analytics.detect.scanner import GenericScanner

    cands = [_candidate("countdown", None)]
    kept = GenericScanner._charge_budget(
        padres_db, cands, ScanConfig(investing_mode="strict"), date(2026, 8, 16), 1800
    )
    assert [c.candidate_id for c in kept] == ["countdown"]
    n = padres_db.execute("SELECT COUNT(*) FROM discovery_ledger").fetchone()
    assert n is not None and n[0] == 0


def test_off_mode_touches_nothing(padres_db: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.detect.registry import ScanConfig
    from padres_analytics.detect.scanner import GenericScanner

    cands = [_candidate("strong", 1e-9)]
    kept = GenericScanner._charge_budget(
        padres_db, cands, ScanConfig(investing_mode="off"), date(2026, 8, 16), 1800
    )
    assert len(kept) == 1
    n = padres_db.execute("SELECT COUNT(*) FROM discovery_ledger").fetchone()
    assert n is not None and n[0] == 0


def test_budget_carries_across_runs(padres_db: duckdb.DuckDBPyConnection) -> None:
    """The gap BH cannot close: yesterday's searching must cost something today."""
    from padres_analytics.detect.registry import ScanConfig
    from padres_analytics.detect.scanner import GenericScanner

    cfg = ScanConfig(investing_mode="advisory", investing_gamma=50.0)
    for day in range(1, 4):
        GenericScanner._charge_budget(
            padres_db,
            [_candidate(f"d{day}-a", 0.9), _candidate(f"d{day}-b", 0.9)],
            cfg,
            date(2026, 8, day),
            1800,
        )
    row = padres_db.execute(
        "SELECT wealth_after FROM discovery_ledger ORDER BY created_at DESC, charge_id LIMIT 1"
    ).fetchone()
    assert row is not None
    assert row[0] < 0.05
