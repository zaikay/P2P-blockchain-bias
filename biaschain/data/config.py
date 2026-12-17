"""Configuration loading and strict validation for BiasChain Student B."""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite
from pathlib import Path
from typing import Any

import yaml

from biaschain.data.utils import NATIVE_SLOT_MINUTES, find_project_root, sha256_bytes

logger = logging.getLogger(__name__)

VALID_NA_POLICIES = ("exclude_customer", "keep_and_flag")
VALID_PRICING_MECHANISMS = ("midpoint", "fixed", "feed_in_tariff_equivalent")
_RESOLUTION_PATTERN = re.compile(r"^\s*(\d+)\s*min\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class SimulationConfig:
    random_seed: int
    n_solar_households: int
    n_non_solar_households: int
    time_resolution: str
    selected_year: str
    slot_minutes: int


@dataclass(frozen=True)
class WindowConfig:
    start_date: date
    end_date: date


@dataclass(frozen=True)
class DataConfig:
    raw_dir: str
    processed_dir: str
    ausgrid_filename: str
    na_row_policy: str


@dataclass(frozen=True)
class HouseholdsConfig:
    solar_id_prefix: str
    non_solar_id_prefix: str
    id_zero_pad: int


@dataclass(frozen=True)
class EnergyConfig:
    unit: str
    include_controlled_load: bool
    min_plausible_consumption_kwh: float
    max_plausible_consumption_kwh: float
    max_plausible_solar_kwh: float


@dataclass(frozen=True)
class TradingConfig:
    pricing_mechanism: str
    feed_in_tariff_aud_per_kwh: float
    retail_price_aud_per_kwh: float
    fixed_price_aud_per_kwh: float
    local_price_aud_per_kwh: float
    min_offer_energy_kwh: float
    currency: str
    integer_price_scale: int


@dataclass(frozen=True)
class OutputsConfig:
    figures_dir: str
    offers_dir: str
    reports_dir: str
    processed_dir: str
    figure_dpi: int
    figure_format: str
    offers_json_filename: str
    offers_csv_filename: str


@dataclass(frozen=True)
class VisualizationConfig:
    style: str
    figsize_wide: tuple[float, float]
    figsize_square: tuple[float, float]
    figsize_tall: tuple[float, float]
    solar_color: str
    consumption_color: str
    surplus_color: str
    deficit_color: str
    net_color: str


@dataclass(frozen=True)
class PipelineConfig:
    """Validated master configuration with resolved workspace paths."""

    project_root: Path
    config_path: Path
    config_hash: str
    simulation: SimulationConfig
    window: WindowConfig
    data: DataConfig
    households: HouseholdsConfig
    energy: EnergyConfig
    trading: TradingConfig
    outputs: OutputsConfig
    visualization: VisualizationConfig

    def resolve_path(self, path_str: str | Path) -> Path:
        p = Path(path_str)
        return p if p.is_absolute() else (self.project_root / p).resolve()

    @property
    def raw_dir(self) -> Path:
        return self.resolve_path(self.data.raw_dir)

    @property
    def raw_csv_path(self) -> Path:
        return self.raw_dir / self.data.ausgrid_filename

    @property
    def processed_dir(self) -> Path:
        return self.resolve_path(self.data.processed_dir)

    @property
    def figures_dir(self) -> Path:
        return self.resolve_path(self.outputs.figures_dir)

    @property
    def offers_dir(self) -> Path:
        return self.resolve_path(self.outputs.offers_dir)

    @property
    def reports_dir(self) -> Path:
        return self.resolve_path(self.outputs.reports_dir)

    @property
    def slot_minutes(self) -> int:
        return self.simulation.slot_minutes


def parse_time_resolution_minutes(resolution: str) -> int:
    """Parse time_resolution (e.g. '30min', '60min') and forbid upsampling (<30min or non-multiples)."""
    if not isinstance(resolution, str):
        raise ValueError(f"simulation.time_resolution must be a string, got {type(resolution).__name__}")
    match = _RESOLUTION_PATTERN.match(resolution)
    if not match:
        raise ValueError(
            f"Unsupported simulation.time_resolution={resolution!r}. "
            f"Expected '<N>min' where N is a positive integer multiple of {NATIVE_SLOT_MINUTES}."
        )
    minutes = int(match.group(1))
    if minutes < NATIVE_SLOT_MINUTES or minutes % NATIVE_SLOT_MINUTES != 0:
        raise ValueError(
            f"Invalid simulation.time_resolution={resolution!r} ({minutes} min). "
            f"Ausgrid native resolution is {NATIVE_SLOT_MINUTES} min; upsampling or non-multiple "
            f"resolutions are forbidden."
        )
    return minutes


def _first_sunday_of_month(year: int, month: int) -> date:
    """Return the first Sunday of the given year and month."""
    first = date(year, month, 1)
    # Python weekday(): Monday=0 .. Sunday=6
    offset = (6 - first.weekday()) % 7
    return first + timedelta(days=offset)


def nsw_dst_changeover_dates(year: int) -> tuple[date, date]:
    """Return (DST end date in April, DST start date in October) for NSW, Australia."""
    # NSW Daylight Saving Time (since 2008): ends first Sunday of April, starts first Sunday of October.
    return _first_sunday_of_month(year, 4), _first_sunday_of_month(year, 10)


def validate_window_dst(start_date: date, end_date: date) -> None:
    """Validate start_date <= end_date and ensure no NSW DST changeover falls inside [start, end]."""
    if start_date > end_date:
        raise ValueError(f"window.start_date ({start_date}) must be <= window.end_date ({end_date}).")

    conflicts: list[date] = []
    for yr in range(start_date.year, end_date.year + 1):
        for dst_date in nsw_dst_changeover_dates(yr):
            if start_date <= dst_date <= end_date:
                conflicts.append(dst_date)

    if conflicts:
        conflict_str = ", ".join(d.isoformat() for d in conflicts)
        raise ValueError(
            f"Window [{start_date.isoformat()}, {end_date.isoformat()}] contains NSW daylight-saving "
            f"changeover date(s): {conflict_str}. Choose a window avoiding the first Sunday of April "
            f"and first Sunday of October."
        )


def parse_min_offer_energy_kwh(raw: Any) -> float:
    value = float(raw)
    if not isfinite(value) or value <= 0:
        raise ValueError(f"min_offer_energy_kwh must be a finite positive number, got {value}.")
    return value


def compute_local_price(
    mechanism: str,
    feed_in: float,
    retail: float,
    fixed_price: float,
) -> float:
    """Compute and validate local trading price against feed-in and retail bounds."""
    if mechanism not in VALID_PRICING_MECHANISMS:
        raise ValueError(
            f"Invalid trading.pricing_mechanism={mechanism!r}. Must be one of {VALID_PRICING_MECHANISMS}."
        )
    if feed_in < 0 or retail <= 0:
        raise ValueError(
            f"Tariffs must be non-negative (feed_in={feed_in}, retail={retail} > 0)."
        )
    if feed_in >= retail:
        raise ValueError(
            f"Require feed_in_tariff ({feed_in}) < retail_price ({retail})."
        )

    if mechanism == "midpoint":
        local_price = (feed_in + retail) / 2.0
    elif mechanism == "fixed":
        local_price = float(fixed_price)
    else:  # feed_in_tariff_equivalent
        local_price = float(feed_in)

    if mechanism == "feed_in_tariff_equivalent":
        if not (feed_in <= local_price <= retail):
            raise ValueError(
                f"Invalid local price {local_price} for mechanism {mechanism!r}: "
                f"must satisfy feed_in ({feed_in}) <= local_price <= retail ({retail})."
            )
    else:
        if not (feed_in < local_price <= retail):
            raise ValueError(
                f"Invalid local price {local_price} for mechanism {mechanism!r}: "
                f"must satisfy feed_in ({feed_in}) < local_price <= retail ({retail})."
            )
    return float(local_price)


def _require_section(raw: dict[str, Any], name: str) -> dict[str, Any]:
    if name not in raw or not isinstance(raw[name], dict):
        raise ValueError(f"Missing or invalid config section: {name!r}")
    return raw[name]


def _parse_iso_date(value: Any, field_name: str) -> date:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be an ISO date string YYYY-MM-DD, got {value!r}")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid ISO date for {field_name}: {value!r}") from exc


def validate_config_dict(
    raw: dict[str, Any],
    *,
    project_root: Path,
    config_path: Path,
) -> PipelineConfig:
    """Validate a raw YAML dictionary and return a typed PipelineConfig."""
    if not isinstance(raw, dict):
        raise ValueError("Configuration root must be a YAML mapping.")

    canonical_bytes = json.dumps(raw, sort_keys=True, default=str).encode("utf-8")
    cfg_hash = sha256_bytes(canonical_bytes)

    sim_raw = _require_section(raw, "simulation")
    win_raw = _require_section(raw, "window")
    data_raw = _require_section(raw, "data")
    hh_raw = _require_section(raw, "households")
    energy_raw = _require_section(raw, "energy")
    trading_raw = _require_section(raw, "trading")
    out_raw = _require_section(raw, "outputs")
    vis_raw = _require_section(raw, "visualization")

    # Simulation
    slot_minutes = parse_time_resolution_minutes(sim_raw["time_resolution"])
    n_solar = int(sim_raw["n_solar_households"])
    n_non_solar = int(sim_raw["n_non_solar_households"])
    if n_solar <= 0 or n_non_solar < 0 or (n_solar + n_non_solar) <= 0:
        raise ValueError(
            f"Invalid household counts: n_solar={n_solar}, n_non_solar={n_non_solar}."
        )
    simulation = SimulationConfig(
        random_seed=int(sim_raw["random_seed"]),
        n_solar_households=n_solar,
        n_non_solar_households=n_non_solar,
        time_resolution=str(sim_raw["time_resolution"]).strip(),
        selected_year=str(sim_raw["selected_year"]).strip(),
        slot_minutes=slot_minutes,
    )

    # Window
    start_date = _parse_iso_date(win_raw["start_date"], "window.start_date")
    end_date = _parse_iso_date(win_raw["end_date"], "window.end_date")
    validate_window_dst(start_date, end_date)
    window = WindowConfig(start_date=start_date, end_date=end_date)

    # Data
    na_policy = str(data_raw["na_row_policy"]).strip()
    if na_policy not in VALID_NA_POLICIES:
        raise ValueError(
            f"Invalid data.na_row_policy={na_policy!r}. Must be one of {VALID_NA_POLICIES}."
        )
    data_processed_dir = str(data_raw["processed_dir"]).strip()
    data = DataConfig(
        raw_dir=str(data_raw["raw_dir"]).strip(),
        processed_dir=data_processed_dir,
        ausgrid_filename=str(data_raw["ausgrid_filename"]).strip(),
        na_row_policy=na_policy,
    )

    # Outputs (check processed_dir alias)
    outputs_processed_dir = str(out_raw.get("processed_dir", data_processed_dir)).strip()
    if Path(outputs_processed_dir).as_posix() != Path(data_processed_dir).as_posix():
        logger.warning(
            "outputs.processed_dir (%s) differs from data.processed_dir (%s); "
            "using canonical data.processed_dir.",
            outputs_processed_dir,
            data_processed_dir,
        )
        outputs_processed_dir = data_processed_dir

    dpi = int(out_raw["figure_dpi"])
    if dpi <= 0:
        raise ValueError(f"outputs.figure_dpi must be positive, got {dpi}")

    outputs = OutputsConfig(
        figures_dir=str(out_raw["figures_dir"]).strip(),
        offers_dir=str(out_raw["offers_dir"]).strip(),
        reports_dir=str(out_raw["reports_dir"]).strip(),
        processed_dir=outputs_processed_dir,
        figure_dpi=dpi,
        figure_format=str(out_raw["figure_format"]).strip().lstrip("."),
        offers_json_filename=str(out_raw["offers_json_filename"]).strip(),
        offers_csv_filename=str(out_raw["offers_csv_filename"]).strip(),
    )

    # Households
    solar_prefix = str(hh_raw["solar_id_prefix"]).strip()
    non_solar_prefix = str(hh_raw["non_solar_id_prefix"]).strip()
    id_zero_pad = int(hh_raw["id_zero_pad"])
    if not solar_prefix or not non_solar_prefix or solar_prefix == non_solar_prefix:
        raise ValueError("Household ID prefixes must be non-empty and distinct.")
    if id_zero_pad < 1:
        raise ValueError(f"households.id_zero_pad must be >= 1, got {id_zero_pad}")
    households = HouseholdsConfig(
        solar_id_prefix=solar_prefix,
        non_solar_id_prefix=non_solar_prefix,
        id_zero_pad=id_zero_pad,
    )

    # Energy
    min_cons = float(energy_raw["min_plausible_consumption_kwh"])
    max_cons = float(energy_raw["max_plausible_consumption_kwh"])
    max_solar = float(energy_raw["max_plausible_solar_kwh"])
    if min_cons < 0 or max_cons <= min_cons or max_solar <= 0:
        raise ValueError("Invalid plausibility thresholds in energy configuration.")
    energy = EnergyConfig(
        unit=str(energy_raw["unit"]).strip(),
        include_controlled_load=bool(energy_raw["include_controlled_load"]),
        min_plausible_consumption_kwh=min_cons,
        max_plausible_consumption_kwh=max_cons,
        max_plausible_solar_kwh=max_solar,
    )

    # Trading
    mechanism = str(trading_raw["pricing_mechanism"]).strip()
    feed_in = float(trading_raw["feed_in_tariff_aud_per_kwh"])
    retail = float(trading_raw["retail_price_aud_per_kwh"])
    fixed_price = float(trading_raw["fixed_price_aud_per_kwh"])
    local_price = compute_local_price(mechanism, feed_in, retail, fixed_price)
    min_offer_kwh = parse_min_offer_energy_kwh(trading_raw["min_offer_energy_kwh"])
    price_scale = int(trading_raw["integer_price_scale"])
    if price_scale <= 0:
        raise ValueError(f"trading.integer_price_scale must be > 0, got {price_scale}")
    trading = TradingConfig(
        pricing_mechanism=mechanism,
        feed_in_tariff_aud_per_kwh=feed_in,
        retail_price_aud_per_kwh=retail,
        fixed_price_aud_per_kwh=fixed_price,
        local_price_aud_per_kwh=local_price,
        min_offer_energy_kwh=min_offer_kwh,
        currency=str(trading_raw["currency"]).strip(),
        integer_price_scale=price_scale,
    )

    # Visualization
    def _pair(val: Any, name: str) -> tuple[float, float]:
        if not isinstance(val, (list, tuple)) or len(val) != 2:
            raise ValueError(f"visualization.{name} must be a 2-element [width, height] list.")
        return (float(val[0]), float(val[1]))

    visualization = VisualizationConfig(
        style=str(vis_raw["style"]).strip(),
        figsize_wide=_pair(vis_raw["figsize_wide"], "figsize_wide"),
        figsize_square=_pair(vis_raw["figsize_square"], "figsize_square"),
        figsize_tall=_pair(vis_raw["figsize_tall"], "figsize_tall"),
        solar_color=str(vis_raw["solar_color"]).strip(),
        consumption_color=str(vis_raw["consumption_color"]).strip(),
        surplus_color=str(vis_raw["surplus_color"]).strip(),
        deficit_color=str(vis_raw["deficit_color"]).strip(),
        net_color=str(vis_raw["net_color"]).strip(),
    )

    return PipelineConfig(
        project_root=project_root.resolve(),
        config_path=config_path.resolve(),
        config_hash=cfg_hash,
        simulation=simulation,
        window=window,
        data=data,
        households=households,
        energy=energy,
        trading=trading,
        outputs=outputs,
        visualization=visualization,
    )


def load_config(
    config_path: Path | str | None = None,
    project_root: Path | str | None = None,
) -> PipelineConfig:
    """Load YAML config from disk, validate every section, and return PipelineConfig."""
    if config_path is None:
        env_cfg = os.environ.get("BIASCHAIN_CONFIG")
        if env_cfg:
            cfg_file = Path(env_cfg).resolve()
        else:
            root = Path(project_root).resolve() if project_root else find_project_root()
            cfg_file = root / "configs" / "config.yaml"
    else:
        cfg_file = Path(config_path).resolve()

    if not cfg_file.is_file():
        raise FileNotFoundError(f"Configuration file not found: {cfg_file}")

    if project_root is None:
        if cfg_file.parent.name == "configs":
            root_path = cfg_file.parent.parent.resolve()
        else:
            root_path = find_project_root(cfg_file.parent)
    else:
        root_path = Path(project_root).resolve()

    raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    return validate_config_dict(raw, project_root=root_path, config_path=cfg_file)
