"""Unified Version 1 YAML scenario schema and strict validation for BiasChain."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from biaschain.data.config import parse_min_offer_energy_kwh, parse_time_resolution_minutes, validate_window_dst
from biaschain.data.utils import sha256_bytes
from biaschain.resources import find_installed_asset

VALID_DATA_SOURCES = ("ausgrid", "synthetic")
VALID_PRICING_MODES = ("pair_midpoint", "fixed")
VALID_ENROLMENT_DEFAULTS = ("opt_in", "opt_out")
VALID_BACKENDS = ("anvil", "python")


@dataclass(frozen=True)
class DataSourceConfig:
    source: str  # "ausgrid" | "synthetic"
    raw_csv_path: str
    ausgrid_year: str
    time_resolution: str
    slot_minutes: int
    na_row_policy: str
    include_controlled_load: bool
    synthetic_customers: int
    synthetic_seed: int


@dataclass(frozen=True)
class NeighbourhoodConfig:
    start_date: date
    end_date: date
    n_solar_households: int
    n_non_solar_households: int
    solar_id_prefix: str
    non_solar_id_prefix: str
    id_zero_pad: int

    @property
    def n_total(self) -> int:
        return self.n_solar_households + self.n_non_solar_households


@dataclass(frozen=True)
class MarketRulesConfig:
    feed_in_tariff_aud_per_kwh: float
    retail_price_aud_per_kwh: float
    pricing_mode: str
    fixed_price_aud_per_kwh: float
    default_enrolment: str
    review_period_days: int
    initial_local_price_aud_per_kwh: float
    expected_local_price_aud_per_kwh: float | None
    min_offer_energy_kwh: float
    currency: str
    integer_price_scale: int
    initial_credits: int
    grid_enabled: bool


@dataclass(frozen=True)
class BiasDials:
    status_quo_threshold_aud: float = 0.0
    herding_h: float = 0.0
    anchoring_w: float = 0.0
    anchoring_seller_anchor_aud_per_kwh: float | None = None
    anchoring_buyer_anchor_aud_per_kwh: float | None = None
    loss_aversion_lambda: float = 1.0


@dataclass(frozen=True)
class PopulationCohort:
    name: str
    share: float
    biases: BiasDials = field(default_factory=BiasDials)


@dataclass(frozen=True)
class NudgesConfig:
    neighbour_comparison_k: float = 1.0
    loss_framing_phi: float = 0.0


@dataclass(frozen=True)
class SweepConfig:
    parameter: str
    values: list[Any]
    nudge_parameter: str | None = None
    nudge_off_value: Any = None
    nudge_on_value: Any = None
    title: str = ""
    xlabel: str = ""


@dataclass(frozen=True)
class ExecutionConfig:
    backend: str  # "anvil" | "python"
    rpc_url: str
    seeds: list[int]
    output_dir: str
    generate_plots: bool
    verify_conservation: bool


@dataclass(frozen=True)
class ScenarioConfig:
    name: str
    description: str
    config_path: Path
    config_hash: str
    data: DataSourceConfig
    neighbourhood: NeighbourhoodConfig
    market: MarketRulesConfig
    population: list[PopulationCohort]
    nudges: NudgesConfig
    execution: ExecutionConfig
    sweep: SweepConfig | None = None


def _parse_date(val: Any, label: str) -> date:
    if isinstance(val, date):
        return val
    if not isinstance(val, str):
        raise ValueError(f"{label} must be YYYY-MM-DD, got {val!r}")
    return date.fromisoformat(val.strip())


def _parse_bias_dials(raw: dict[str, Any], retail: float, fit: float) -> BiasDials:
    t_val = float(raw.get("status_quo_threshold_aud", 0.0))
    h_val = float(raw.get("herding_h", 0.0))
    w_val = float(raw.get("anchoring_w", 0.0))
    lam_val = float(raw.get("loss_aversion_lambda", 1.0))

    if t_val < 0.0:
        raise ValueError(f"status_quo_threshold_aud must be >= 0, got {t_val}")
    if not (0.0 <= h_val <= 1.0):
        raise ValueError(f"herding_h must be in [0, 1], got {h_val}")
    if not (0.0 <= w_val <= 1.0):
        raise ValueError(f"anchoring_w must be in [0, 1], got {w_val}")
    if lam_val < 1.0:
        raise ValueError(f"loss_aversion_lambda must be >= 1, got {lam_val}")

    seller_anchor = raw.get("anchoring_seller_anchor_aud_per_kwh", retail)
    buyer_anchor = raw.get("anchoring_buyer_anchor_aud_per_kwh", fit)
    seller_anchor_f = float(seller_anchor) if seller_anchor is not None else retail
    buyer_anchor_f = float(buyer_anchor) if buyer_anchor is not None else fit
    if seller_anchor_f <= 0 or buyer_anchor_f <= 0:
        raise ValueError("Anchoring reference prices must be strictly positive.")

    return BiasDials(
        status_quo_threshold_aud=t_val,
        herding_h=h_val,
        anchoring_w=w_val,
        anchoring_seller_anchor_aud_per_kwh=seller_anchor_f,
        anchoring_buyer_anchor_aud_per_kwh=buyer_anchor_f,
        loss_aversion_lambda=lam_val,
    )


def validate_scenario_dict(raw: dict[str, Any], *, config_path: Path) -> ScenarioConfig:
    """Validate a raw YAML scenario dictionary into a typed ScenarioConfig."""
    if not isinstance(raw, dict):
        raise ValueError("Scenario root must be a YAML mapping.")

    canonical_bytes = json.dumps(raw, sort_keys=True, default=str).encode("utf-8")
    cfg_hash = sha256_bytes(canonical_bytes)

    name = str(raw.get("name", config_path.stem)).strip()
    description = str(raw.get("description", "")).strip()

    data_raw = raw.get("data") or {}
    source = str(data_raw.get("source", "ausgrid")).strip()
    if source not in VALID_DATA_SOURCES:
        raise ValueError(f"data.source must be one of {VALID_DATA_SOURCES}, got {source!r}")
    time_res = str(data_raw.get("time_resolution", "30min")).strip()
    slot_minutes = parse_time_resolution_minutes(time_res)
    data_cfg = DataSourceConfig(
        source=source,
        raw_csv_path=str(data_raw.get("raw_csv_path", "data/data/raw/Solar home 2012-2013.csv")).strip(),
        ausgrid_year=str(data_raw.get("ausgrid_year", "2012-2013")).strip(),
        time_resolution=time_res,
        slot_minutes=slot_minutes,
        na_row_policy=str(data_raw.get("na_row_policy", "exclude_customer")).strip(),
        include_controlled_load=bool(data_raw.get("include_controlled_load", True)),
        synthetic_customers=int(data_raw.get("synthetic_customers", 65)),
        synthetic_seed=int(data_raw.get("synthetic_seed", 123)),
    )

    nb_raw = raw.get("neighbourhood") or {}
    start_d = _parse_date(nb_raw["start_date"], "neighbourhood.start_date")
    end_d = _parse_date(nb_raw["end_date"], "neighbourhood.end_date")
    validate_window_dst(start_d, end_d)
    n_solar = int(nb_raw["n_solar_households"])
    n_non_solar = int(nb_raw["n_non_solar_households"])
    if n_solar < 1 or n_non_solar < 0 or (n_solar + n_non_solar) < 2:
        raise ValueError("Neighbourhood must contain at least 2 households, including at least 1 with solar panels.")
    nb_cfg = NeighbourhoodConfig(
        start_date=start_d,
        end_date=end_d,
        n_solar_households=n_solar,
        n_non_solar_households=n_non_solar,
        solar_id_prefix=str(nb_raw.get("solar_id_prefix", "SOL")).strip(),
        non_solar_id_prefix=str(nb_raw.get("non_solar_id_prefix", "NSL")).strip(),
        id_zero_pad=int(nb_raw.get("id_zero_pad", 3)),
    )

    mkt_raw = raw.get("market") or {}
    fit = float(mkt_raw["feed_in_tariff_aud_per_kwh"])
    retail = float(mkt_raw["retail_price_aud_per_kwh"])
    if fit <= 0 or retail <= 0 or fit >= retail:
        raise ValueError(f"Require 0 < feed_in_tariff ({fit}) < retail_price ({retail}).")
    pricing_mode = str(mkt_raw.get("pricing_mode", "pair_midpoint")).strip()
    if pricing_mode not in VALID_PRICING_MODES:
        raise ValueError(f"market.pricing_mode must be one of {VALID_PRICING_MODES}, got {pricing_mode!r}")
    fixed_price = float(mkt_raw.get("fixed_price_aud_per_kwh", (fit + retail) / 2.0))
    if not (fit < fixed_price <= retail):
        raise ValueError(f"market.fixed_price_aud_per_kwh ({fixed_price}) must lie in (fit, retail].")
    default_enrolment = str(mkt_raw.get("default_enrolment", "opt_in")).strip()
    if default_enrolment not in VALID_ENROLMENT_DEFAULTS:
        raise ValueError(f"market.default_enrolment must be one of {VALID_ENROLMENT_DEFAULTS}, got {default_enrolment!r}")
    review_days = int(mkt_raw.get("review_period_days", 1))
    if review_days <= 0:
        raise ValueError(f"market.review_period_days must be >= 1, got {review_days}")
    init_local = float(mkt_raw.get("initial_local_price_aud_per_kwh", (fit + retail) / 2.0))
    if init_local <= 0:
        raise ValueError("market.initial_local_price_aud_per_kwh must be > 0.")
    exp_local_raw = mkt_raw.get("expected_local_price_aud_per_kwh")
    exp_local = float(exp_local_raw) if exp_local_raw is not None else None
    if exp_local is not None and exp_local <= 0:
        raise ValueError("market.expected_local_price_aud_per_kwh must be > 0.")

    mkt_cfg = MarketRulesConfig(
        feed_in_tariff_aud_per_kwh=fit,
        retail_price_aud_per_kwh=retail,
        pricing_mode=pricing_mode,
        fixed_price_aud_per_kwh=fixed_price,
        default_enrolment=default_enrolment,
        review_period_days=review_days,
        initial_local_price_aud_per_kwh=init_local,
        expected_local_price_aud_per_kwh=exp_local,
        min_offer_energy_kwh=parse_min_offer_energy_kwh(mkt_raw.get("min_offer_energy_kwh", 0.001)),
        currency=str(mkt_raw.get("currency", "AUD")).strip(),
        integer_price_scale=int(mkt_raw.get("integer_price_scale", 1000)),
        initial_credits=int(mkt_raw.get("initial_credits", 1_000_000_000)),
        grid_enabled=bool(mkt_raw.get("grid_enabled", True)),
    )

    pop_raw = raw.get("population")
    if not pop_raw:
        cohorts = [PopulationCohort(name="rational", share=1.0, biases=_parse_bias_dials({}, retail, fit))]
    else:
        cohorts = []
        for idx, item in enumerate(pop_raw):
            cname = str(item.get("name", f"cohort_{idx + 1}")).strip()
            share = float(item["share"])
            if share < 0.0 or share > 1.0:
                raise ValueError(f"Cohort {cname!r} share must be in [0, 1], got {share}")
            biases = _parse_bias_dials(item.get("biases") or {}, retail, fit)
            cohorts.append(PopulationCohort(name=cname, share=share, biases=biases))
        total_share = sum(c.share for c in cohorts)
        if abs(total_share - 1.0) > 1e-6:
            raise ValueError(f"Population cohort shares must sum to 1.0, got {total_share}")

    nudges_raw = raw.get("nudges") or {}
    k_val = float(nudges_raw.get("neighbour_comparison_k", 1.0))
    phi_val = float(nudges_raw.get("loss_framing_phi", 0.0))
    if k_val < 1.0:
        raise ValueError(f"nudges.neighbour_comparison_k must be >= 1, got {k_val}")
    if not (0.0 <= phi_val <= 1.0):
        raise ValueError(f"nudges.loss_framing_phi must be in [0, 1], got {phi_val}")
    nudges_cfg = NudgesConfig(neighbour_comparison_k=k_val, loss_framing_phi=phi_val)

    exec_raw = raw.get("execution") or {}
    backend = str(exec_raw.get("backend", "anvil")).strip()
    if backend not in VALID_BACKENDS:
        raise ValueError(f"execution.backend must be one of {VALID_BACKENDS}, got {backend!r}")
    seeds_raw = exec_raw.get("seeds", [42])
    seeds = [int(s) for s in seeds_raw]
    if not seeds:
        raise ValueError("execution.seeds must contain at least one seed.")
    exec_cfg = ExecutionConfig(
        backend=backend,
        rpc_url=str(exec_raw.get("rpc_url", "http://127.0.0.1:8545")).strip(),
        seeds=seeds,
        output_dir=str(exec_raw.get("output_dir", f"outputs/{name}")).strip(),
        generate_plots=bool(exec_raw.get("generate_plots", True)),
        verify_conservation=bool(exec_raw.get("verify_conservation", True)),
    )

    sweep_raw = raw.get("sweep")
    sweep_cfg: SweepConfig | None = None
    if isinstance(sweep_raw, dict) and sweep_raw.get("parameter"):
        sweep_cfg = SweepConfig(
            parameter=str(sweep_raw["parameter"]).strip(),
            values=list(sweep_raw["values"]),
            nudge_parameter=str(sweep_raw["nudge_parameter"]).strip() if sweep_raw.get("nudge_parameter") else None,
            nudge_off_value=sweep_raw.get("nudge_off_value"),
            nudge_on_value=sweep_raw.get("nudge_on_value"),
            title=str(sweep_raw.get("title", "")).strip(),
            xlabel=str(sweep_raw.get("xlabel", "")).strip(),
        )

    return ScenarioConfig(
        name=name,
        description=description,
        config_path=config_path.resolve(),
        config_hash=cfg_hash,
        data=data_cfg,
        neighbourhood=nb_cfg,
        market=mkt_cfg,
        population=cohorts,
        nudges=nudges_cfg,
        execution=exec_cfg,
        sweep=sweep_cfg,
    )


def load_scenario(path: Path | str) -> ScenarioConfig:
    """Load and validate a Version 1 YAML scenario file."""
    requested_path = Path(path)
    cfg_path = requested_path.resolve()
    if not cfg_path.exists() and requested_path.parent == Path("configs"):
        cfg_path = find_installed_asset("configs", requested_path.name) or cfg_path
    if not cfg_path.is_file():
        raise FileNotFoundError(f"Scenario YAML not found: {cfg_path}")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return validate_scenario_dict(raw, config_path=cfg_path)


def resolve_ausgrid_csv(scenario: ScenarioConfig) -> Path:
    """Find the CSV referenced by an Ausgrid scenario."""
    path = Path(scenario.data.raw_csv_path)
    if not path.is_absolute():
        project_path = (scenario.config_path.parent.parent / path).resolve()
        if project_path.is_file():
            return project_path
        path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Ausgrid CSV not found at {path}. Check data.raw_csv_path.")
    return path
