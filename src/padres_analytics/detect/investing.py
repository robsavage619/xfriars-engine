"""Alpha-investing: a season-long false-discovery budget for the search itself.

``lenses.bh_surviving_indices`` corrects one scan run. That is the wrong family.
The family that actually produces posted claims is the whole exploration
programme — the same detectors re-run every day, every LLM-proposed MetricSpec
from ``pad hypothesize``, every ad-hoc deep dive. Benjamini-Hochberg cannot be
stretched over that, for two reasons:

  * **It is not incremental.** BH needs the complete set of hypotheses before it
    can decide which to reject, and the engine's set is never complete.
  * **Its verdicts are not stable.** Adding tomorrow's tests can revoke today's
    survivor. A posted card cannot be retracted because the engine kept scanning.

Alpha-investing (Foster & Stine) fixes both. A season starts with an alpha-wealth
budget; each test *spends* from it, and each discovery *earns some back*. Wealth
is a running scalar, so nothing needs to be known up front and no past verdict
ever changes. What it controls is marginal FDR, ``E(V)/E(R) <= alpha``, rather
than FDR itself — a weaker guarantee than BH's, bought in exchange for working
at all in a streaming setting.

**What this charges, and what it does not.** The budget is spent per *claim that
reached the publication pipeline* — a candidate over the rarity floor — not per
ECDF comparison in the battery. Charging every comparison is the statistically
pure choice and it exhausts a season's wealth on the first morning: the engine
runs thousands of comparisons against a handful of real findings, which is
itself the honest finding, but it makes the gate a kill switch rather than a
budget. So every ledger row also records the battery it came from, and
:func:`undercharge_ratio` reports the gap. The gap is the part of the
multiplicity this budget does not cover, and it is meant to be looked at, not
forgotten. Default mode is ``advisory`` for exactly that reason.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

InvestingRule = Literal["gamma_fixed", "best_foot_forward"]

# Tests a single discovery funds under the default gamma-fixed rule, counting
# the discovery's own charge. The per-test cost is W0/GAMMA_DEFAULT and a
# discovery pays back the full alpha, so with W0 = alpha one confirmed find
# covers itself plus GAMMA_DEFAULT - 1 quiet tests. 200 is set against the
# engine's own shape: a daily run that clears the floor on ~20-40 claims needs
# about a week of looking to be worth one discovery, which is roughly the rate
# the Board actually approves at. It is a starting estimate, not a measurement —
# which is why investing_mode ships as advisory.
GAMMA_DEFAULT = 200.0


@dataclass(frozen=True)
class Charge:
    """One test's effect on the budget, kept with the reasoning attached."""

    alpha_j: float
    """Level this test was actually conducted at."""
    cost: float
    """Wealth deducted: ``alpha_j / (1 - alpha_j)``, always paid."""
    payout: float
    """Wealth earned back — the full alpha on a discovery, else 0.0."""
    rejected: bool
    """True when the null was rejected, i.e. this counts as a discovery."""
    wealth_before: float
    wealth_after: float

    @property
    def net(self) -> float:
        """Wealth change: positive only when the test found something."""
        return self.payout - self.cost


@dataclass
class WealthAccount:
    """A season's alpha-wealth, spent test by test.

    Not thread-safe and deliberately mutable: the whole construct is a running
    balance, and freezing it would mean rebuilding the ledger on every charge.

    Args:
        wealth: Current available alpha-wealth.
        alpha: Target marginal-FDR level, and the payout for a discovery.
        rule: Investing policy. ``gamma_fixed`` spends a constant fraction of the
            *initial* wealth per test, which keeps a long quiet stretch from
            bankrupting the account. ``best_foot_forward`` commits all available
            wealth to each test — appropriate only when the search is ordered so
            that true discoveries arrive early, which is the assumption Slice
            Finder makes and the engine's rarity ordering roughly satisfies.
        gamma: Tests one discovery funds under ``gamma_fixed``.
        initial_wealth: W(0). Retained because ``gamma_fixed`` is defined against
            it, not against the current balance.
    """

    wealth: float
    alpha: float = 0.05
    rule: InvestingRule = "gamma_fixed"
    gamma: float = GAMMA_DEFAULT
    initial_wealth: float = 0.05
    charges: list[Charge] = field(default_factory=list)

    @classmethod
    def opening(
        cls,
        *,
        alpha: float = 0.05,
        rule: InvestingRule = "gamma_fixed",
        gamma: float = GAMMA_DEFAULT,
    ) -> WealthAccount:
        """A fresh season account, opened at W(0) = alpha."""
        return cls(wealth=alpha, alpha=alpha, rule=rule, gamma=gamma, initial_wealth=alpha)

    @property
    def solvent(self) -> bool:
        """False once the budget is spent — no further test may be conducted."""
        return self.wealth > 0.0

    def next_alpha(self) -> float:
        """The level the next test would be conducted at.

        Returns:
            The investing rule's alpha_j, or 0.0 when the account is insolvent.
        """
        if not self.solvent:
            return 0.0
        if self.rule == "best_foot_forward":
            # Commit everything: alpha_j / (1 - alpha_j) == wealth.
            return self.wealth / (1.0 + self.wealth)
        # gamma-fixed: a constant fraction of the *initial* wealth, which makes
        # the per-test cost exactly W(0)/gamma and the burn rate predictable.
        return self.initial_wealth / (self.initial_wealth + self.gamma)

    def charge(self, p_value: float) -> Charge:
        """Conduct one test against the budget and record what it cost.

        Args:
            p_value: The test's p-value, or the engine's ``1 - rarity`` proxy.

        Returns:
            The :class:`Charge`, whose ``rejected`` flag is the verdict. An
            insolvent account rejects nothing and spends nothing.
        """
        before = self.wealth
        alpha_j = self.next_alpha()
        if alpha_j <= 0.0:
            charge = Charge(0.0, 0.0, 0.0, False, before, before)
            self.charges.append(charge)
            return charge

        cost = alpha_j / (1.0 - alpha_j)
        rejected = p_value <= alpha_j
        payout = self.alpha if rejected else 0.0

        self.wealth = before - cost + payout
        charge = Charge(alpha_j, cost, payout, rejected, before, self.wealth)
        self.charges.append(charge)
        return charge

    @property
    def discoveries(self) -> int:
        """Tests this account funded, i.e. the rejections it paid out on."""
        return sum(1 for c in self.charges if c.rejected)

    def summary(self) -> dict[str, float]:
        """Season-to-date accounting, for logging and the ledger."""
        return {
            "wealth": round(self.wealth, 6),
            "initial_wealth": round(self.initial_wealth, 6),
            "tests": float(len(self.charges)),
            "discoveries": float(self.discoveries),
            "spent": round(sum(c.cost for c in self.charges), 6),
            "earned": round(sum(c.payout for c in self.charges), 6),
        }


def undercharge_ratio(tests_charged: int, battery_size: int) -> float:
    """How much of the day's multiplicity the budget did not pay for.

    The budget charges claims that reached the publication pipeline; the battery
    is every comparison that could have produced one. A ratio of 40 means the
    engine looked 40 times for every look it paid for. This number is not a
    failure to fix by charging less — it is the scope limit of the guarantee,
    and it belongs in the log next to the wealth so the two are never read apart.

    Args:
        tests_charged: Claims actually charged against the budget.
        battery_size: Total comparisons the run performed.

    Returns:
        Comparisons per charged test; 0.0 when nothing was charged.
    """
    if tests_charged <= 0:
        return 0.0
    return battery_size / tests_charged


def load_account(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    *,
    alpha: float = 0.05,
    rule: InvestingRule = "gamma_fixed",
    gamma: float = GAMMA_DEFAULT,
) -> WealthAccount:
    """Rebuild a season's account from its ledger.

    Wealth is replayed from the recorded costs and payouts rather than read from
    a stored balance, so the number can never drift from the history that
    justifies it. A season with no rows opens fresh.

    Args:
        conn: Open DuckDB connection.
        season: Season the budget belongs to. Budgets do not carry over — a new
            year is a new roster, a new population and a new set of questions.
        alpha: Target marginal-FDR level.
        rule: Investing policy.
        gamma: Tests one discovery funds under ``gamma_fixed``.

    Returns:
        An account positioned at the season's current wealth.
    """
    account = WealthAccount.opening(alpha=alpha, rule=rule, gamma=gamma)
    row = conn.execute(
        "SELECT COALESCE(SUM(cost), 0.0), COALESCE(SUM(payout), 0.0), COUNT(*) "
        "FROM discovery_ledger WHERE season = ?",
        [season],
    ).fetchone()
    if not row or not row[2]:
        return account
    spent, earned, _ = row
    account.wealth = account.initial_wealth - float(spent) + float(earned)
    return account


def record_charges(
    conn: duckdb.DuckDBPyConnection,
    charges: list[tuple[str, str, Charge, float]],
    *,
    season: int,
    as_of: date,
    source: str,
    battery_size: int,
    rule: InvestingRule,
) -> None:
    """Append charges to the ledger in the order they were made.

    Args:
        conn: Open write-mode DuckDB connection.
        charges: ``(claim_key, family, charge, p_value)`` tuples, in charge order.
        season: Season the budget belongs to.
        as_of: Run date.
        source: Which path spent the wealth — ``scan``, ``hypothesize``, ``study``.
        battery_size: Comparisons the run performed, recorded so the uncharged
            multiplicity stays visible per row.
        rule: Investing policy in force, so a ledger read years later can tell
            why a charge was the size it was.
    """
    if not charges:
        return
    rows = []
    for i, (claim_key, family, charge, p_value) in enumerate(charges):
        digest = hashlib.sha256(f"{season}|{as_of}|{source}|{claim_key}|{i}".encode()).hexdigest()[
            :16
        ]
        rows.append(
            (
                digest,
                season,
                as_of,
                source,
                claim_key,
                family,
                p_value,
                charge.alpha_j,
                charge.cost,
                charge.payout,
                charge.rejected,
                charge.wealth_after,
                battery_size,
                rule,
            )
        )
    conn.executemany(
        "INSERT OR REPLACE INTO discovery_ledger (charge_id, season, as_of, source, "
        "claim_key, family, p_value, alpha_j, cost, payout, rejected, wealth_after, "
        "battery_size, rule) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
