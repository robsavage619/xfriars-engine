"""Metric registry: load TOML -> MetricSpec / PopulationSpec / ScanConfig."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

_PRIVATE_METRICS = Path(__file__).resolve().parents[3] / "private" / "metrics.toml"
_EXAMPLE_METRICS = Path(__file__).resolve().parents[3] / "examples" / "metrics.example.toml"


class PopulationSpec(BaseModel):
    """How to fetch the comparison universe for a metric."""

    table: str
    id_col: str = "player_id"
    name_col: str = "player_name"
    value_col: str
    year_col: str = "year"
    filter_sql: str = ""
    scope: Literal["mlb", "nl", "al", "franchise"] = "mlb"


class MetricSpec(BaseModel):
    """One scannable metric from the registry."""

    id: str
    label: str
    table: str
    grain: Literal["player_season", "player_game", "team_season"] = "player_season"
    value_col: str
    derived_expr: str | None = None
    id_col: str = "player_id"
    name_col: str = "player_name"
    year_col: str = "year"
    filter_sql: str = ""
    metric_type: Literal["rate", "counting", "differential", "ordinal"] = "rate"
    direction: Literal["higher", "lower"] = "higher"
    value_format: str = ".1f"
    unit: str = ""
    park_adjusted: bool = False
    """Neutralise this metric's leaderboard for ballpark before ranking.

    Set it on run-environment-sensitive rates (wOBA, ISO, ERA) and leave it off
    for anything a ballpark cannot move — sprint speed, bat speed, chase rate.
    Applying a run-based factor to those would manufacture a bias rather than
    remove one.

    The flag shipped inert: it was declared here and in the example registry and
    read by nothing, so a registry author who set it got no adjustment and no
    warning. It is now honoured in ``scanner.lenses_over_rows``.
    """
    era_indexed: bool = False
    """Normalise this metric against its own season's league average before ranking.

    **Not implemented.** Declared here since the registry was written and read by
    nothing, so a metric that set it got raw cross-era values and no warning. The
    scan runs one season at a time, so it has had no effect to have; it matters
    the moment a leaderboard spans eras (a 1984 rate against a 2026 one).

    :func:`load_registry` refuses a registry that sets it rather than accepting a
    flag it will ignore — see [[gordon-2023-standardized-peak-war]] and
    [[alter-2022-flaws-in-jaws]] for what honouring it would need to do.
    """
    stabilization_n: int = 200
    distribution: Literal["empirical", "normal_ok"] = "empirical"
    reference_is_survivor_set: bool = False
    population: str
    coverage: str = "mlb_all"
    lenses: list[str] = Field(default_factory=lambda: ["rank"])
    milestones: list[float] = Field(default_factory=list)

    @property
    def is_percentile(self) -> bool:
        """True when the value is a Savant percentile rank, not the stat itself."""
        return self.table.endswith("_percentile_ranks")

    @property
    def display_label(self) -> str:
        """Label for anything printed beside the value."""
        return f"{self.label} percentile" if self.is_percentile else self.label


class ScanConfig(BaseModel):
    """Top-level scan behaviour knobs."""

    top_k: int = 12
    subject_filter: str = "padres"
    fdr_alpha: float = 0.05
    fdr_mode: Literal["off", "advisory", "strict"] = "advisory"
    """How Benjamini-Hochberg correction acts on the daily battery.

    ``advisory`` logs how many hits BH would have dropped without dropping them;
    ``strict`` actually drops non-survivors. Note that ``1 - rarity`` is a
    p-value *proxy* over an ECDF, not a calibrated p-value — the rarity floor and
    BH together form a two-layer noise gate, not a significance test.
    """
    investing_mode: Literal["off", "advisory", "strict"] = "advisory"
    """How the season-long alpha-investing budget acts on emitted claims.

    ``fdr_mode`` above corrects *one run*. This corrects the exploration
    programme — the same detectors re-run daily, plus every hypothesis and deep
    dive — which is the family that actually produces posts. BH cannot be
    stretched over it: it needs the whole hypothesis set up front, and its
    verdicts flip when tests are added, which would mean retracting a posted
    card because the engine kept scanning.

    ``advisory`` logs what the budget would have refused; ``strict`` refuses it.
    Starts advisory on purpose — the wealth burn rate against a real season is
    unmeasured, and a budget tuned on guesses is a kill switch.
    """
    investing_alpha: float = 0.05
    """Target marginal FDR, and the wealth a discovery earns back."""
    investing_gamma: float = 200.0
    """Tests one discovery funds. Sets the per-test cost at W(0)/gamma."""
    min_observation_n: int = 30
    min_rarity: float = 0.85
    """Rarity floor for surfacing a hit. The daily battery is ranked effect sizes,
    not independent significance tests, so a floor + BH correction (fdr_mode) +
    the Studio human kill-switch guard against noise."""
    exploration_slots: int = 2
    """Slots per run reserved for the best candidates by *raw* novelty, ignoring
    learned priors. Without this, ranking by what was approved before converges
    on a house style and the feed quietly narrows — the engine stops being
    surprised by anything. Deterministic epsilon-greedy; set 0 to disable."""
    star_ids: list[int] = Field(default_factory=list)
    """Marquee player MLBAM IDs — a non-elite mark still earns a standalone card.
    Editorial judgment, so it belongs in private/metrics.toml (the closed brain);
    the scanner falls back to a built-in list when this is empty."""


class Registry(BaseModel):
    """Parsed metric registry."""

    metrics: list[MetricSpec]
    populations: dict[str, PopulationSpec]
    scan: ScanConfig = Field(default_factory=ScanConfig)


def _reject_unimplemented(metrics: list[MetricSpec]) -> None:
    """Refuse a registry that declares behaviour the engine does not perform.

    ``park_adjusted`` shipped inert for months: declared in the model and the
    example registry, honoured nowhere, so an author who set it believed an
    adjustment was happening that never was. Silence is the failure mode — a
    config flag that does nothing is indistinguishable from one that works.

    Anything still unimplemented therefore raises at load rather than being
    quietly dropped. Implement the flag or delete it from the registry; there is
    no third state where it sits there meaning nothing.

    Args:
        metrics: Parsed metric specs.

    Raises:
        ValueError: If any metric declares an unimplemented behaviour.
    """
    offenders = [m.id for m in metrics if m.era_indexed]
    if offenders:
        raise ValueError(
            f"era_indexed is declared by {', '.join(offenders)} but the engine does not "
            f"implement era normalisation. Remove the flag or implement it — a config "
            f"option that silently does nothing is worse than one that is absent."
        )


def load_registry() -> Registry:
    """Load the metric registry from private/ with fallback to examples/.

    Returns:
        Validated Registry.

    Raises:
        FileNotFoundError: If neither private nor example TOML exists.
    """
    import tomllib

    for path in (_PRIVATE_METRICS, _EXAMPLE_METRICS):
        if path.exists():
            if path == _EXAMPLE_METRICS:
                logger.warning(
                    "private/metrics.toml not found; using example registry. "
                    "Copy examples/metrics.example.toml to private/metrics.toml."
                )
            with path.open("rb") as fh:
                raw = tomllib.load(fh)
            return _parse(raw)

    raise FileNotFoundError(
        f"No metric registry found. Expected {_PRIVATE_METRICS} or {_EXAMPLE_METRICS}."
    )


def _parse(raw: dict) -> Registry:
    metrics = [MetricSpec.model_validate(m) for m in raw.get("metric", [])]
    _reject_unimplemented(metrics)
    populations = {
        k: PopulationSpec.model_validate(v) for k, v in raw.get("population", {}).items()
    }
    scan_raw = raw.get("scan", {})
    scan = ScanConfig.model_validate(scan_raw) if scan_raw else ScanConfig()
    return Registry(metrics=metrics, populations=populations, scan=scan)
