"""Create a scenario YAML with user-selected settings or runnable defaults."""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import date, timedelta
from math import isfinite
from pathlib import Path
from typing import Any, TypeVar

import yaml

from biaschain.data.config import parse_time_resolution_minutes
from biaschain.data.utils import MINUTES_PER_DAY
from biaschain.scenario import (
    VALID_BACKENDS,
    VALID_DATA_SOURCES,
    VALID_ENROLMENT_DEFAULTS,
    VALID_PRICING_MODES,
    validate_scenario_dict,
)


T = TypeVar("T")
BIAS_SETTINGS = {
    "status_quo": ("status_quo_threshold_aud", 0.25),
    "anchoring": ("anchoring_w", 0.3),
    "loss_aversion": ("loss_aversion_lambda", 2.0),
    "herding": ("herding_h", 0.5),
}


def _prompt(label: str, default: T, parse: Callable[[str], T]) -> T:
    while True:
        answer = input(f"{label} [{default}]: ").strip()
        if not answer:
            return default
        try:
            return parse(answer)
        except ValueError as error:
            print(error, file=sys.stderr)


def _choice(label: str, default: str, options: tuple[str, ...]) -> str:
    def parse(value: str) -> str:
        choice = value.lower()
        if choice not in options:
            raise ValueError(f"Choose one of {', '.join(options)}.")
        return choice

    return _prompt(f"{label} ({'/'.join(options)})", default, parse)


def _yes_no(label: str, *, default: bool) -> bool:
    return _choice(label, "yes" if default else "no", ("yes", "no")) == "yes"


def _finite_float(value: str) -> float:
    number = float(value)
    if not isfinite(number):
        raise ValueError("Enter a finite number.")
    return number


def _time_resolution(value: str) -> str:
    minutes = parse_time_resolution_minutes(value)
    if MINUTES_PER_DAY % minutes:
        raise ValueError("The trading interval must divide a full day evenly.")
    return value


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise ValueError("Enter a non-negative integer.")
    return number


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise ValueError("Enter a positive integer.")
    return number


def _parse_seeds(value: str) -> str:
    for seed in value.split(","):
        _non_negative_int(seed)
    return value


def _choose_biases() -> list[dict[str, Any]]:
    def parse(value: str) -> str:
        selection = value.lower()
        if selection == "none":
            return selection
        names = [name.strip() for name in selection.split(",")]
        for name in names:
            if name not in BIAS_SETTINGS:
                raise ValueError(f"Unknown bias {name!r}.")
        return ",".join(names)

    selection = _prompt(f"Biases (none or comma-separated {', '.join(BIAS_SETTINGS)})", "none", parse)
    if selection == "none":
        return [{"name": "households", "share": 1.0, "biases": {}}]

    biases = {}
    for name in dict.fromkeys(selection.split(",")):
        setting, default = BIAS_SETTINGS[name]
        biases[setting] = _prompt(setting, default, _finite_float)

    share = _prompt("Share of households with these biases (0 to 1)", 1.0, _finite_float)
    population = [{"name": "biased", "share": share, "biases": biases}]
    if share < 1.0:
        population.append({"name": "rational", "share": 1.0 - share, "biases": {}})
    return population


def _customize(scenario: dict[str, Any]) -> None:
    print("Press Enter to keep the value shown in brackets.")
    neighbourhood = scenario["neighbourhood"]
    households = _prompt("Number of households", 10, _positive_int)
    solar = _prompt("Households with solar panels", min(4, households), _positive_int)
    if not 1 <= solar <= households:
        raise ValueError("The number of solar households must be between 1 and the total number of households.")
    start = _prompt("Start date (YYYY-MM-DD)", date.fromisoformat(neighbourhood["start_date"]), date.fromisoformat)
    days = _prompt("Number of days", 1, _positive_int)
    neighbourhood.update(
        start_date=start.isoformat(),
        end_date=(start + timedelta(days=days - 1)).isoformat(),
        n_solar_households=solar,
        n_non_solar_households=households - solar,
    )

    data = scenario["data"]
    data["source"] = _choice("Data source", data["source"], VALID_DATA_SOURCES)
    data["time_resolution"] = _prompt("Trading interval", data["time_resolution"], _time_resolution)
    if data["source"] == "ausgrid":
        csv_path = Path(_prompt("Ausgrid CSV path", "data/data/raw/Solar home 2012-2013.csv", str)).expanduser().resolve()
        if not csv_path.is_file():
            raise FileNotFoundError(f"Ausgrid CSV not found: {csv_path}")
        data["raw_csv_path"] = str(csv_path)
    else:
        data["synthetic_seed"] = _prompt("Synthetic data seed", 123, _non_negative_int)

    market = scenario["market"]
    market["grid_enabled"] = _yes_no("Enable trading with the electricity grid", default=market["grid_enabled"])
    market["feed_in_tariff_aud_per_kwh"] = _prompt(
        "Grid feed-in tariff (AUD/kWh)", market["feed_in_tariff_aud_per_kwh"], _finite_float
    )
    market["retail_price_aud_per_kwh"] = _prompt(
        "Grid retail tariff (AUD/kWh)", market["retail_price_aud_per_kwh"], _finite_float
    )
    market["pricing_mode"] = _choice("Local price rule", market["pricing_mode"], VALID_PRICING_MODES)
    if market["pricing_mode"] == "fixed":
        midpoint = (market["feed_in_tariff_aud_per_kwh"] + market["retail_price_aud_per_kwh"]) / 2
        market["fixed_price_aud_per_kwh"] = _prompt("Fixed local price (AUD/kWh)", midpoint, _finite_float)
    market["default_enrolment"] = _choice("Market enrolment", market["default_enrolment"], VALID_ENROLMENT_DEFAULTS)
    scenario["population"] = _choose_biases()

    execution = scenario["execution"]
    execution["backend"] = _choice("Simulation backend", execution["backend"], VALID_BACKENDS)
    if execution["backend"] == "anvil":
        execution["rpc_url"] = _prompt("Anvil RPC URL", "http://127.0.0.1:8545", str)
    seeds = _prompt("Simulation seeds (comma-separated)", "42", _parse_seeds)
    execution["seeds"] = [int(seed) for seed in seeds.split(",")]
    execution["output_dir"] = _prompt("Results directory", execution["output_dir"], str)
    if _yes_no("Configure advanced market settings and nudges", default=False):
        market["review_period_days"] = _prompt("Enrolment review period (days)", 1, _positive_int)
        market["min_offer_energy_kwh"] = _prompt("Minimum energy per offer (kWh)", 0.001, _finite_float)
        market["initial_credits"] = _prompt("Initial credits per household", 1_000_000_000, _positive_int)
        scenario["nudges"] = {
            "neighbour_comparison_k": _prompt("Neighbour comparison multiplier", 1.0, _finite_float),
            "loss_framing_phi": _prompt("Loss framing intensity (0 to 1)", 0.0, _finite_float),
        }


def write_scenario(path: Path, *, interactive: bool) -> None:
    if path.exists():
        raise FileExistsError(path)

    scenario = {
        "name": path.stem,
        "data": {"source": "synthetic", "time_resolution": "30min"},
        "neighbourhood": {
            "start_date": "2012-12-01",
            "end_date": "2012-12-01",
            "n_solar_households": 4,
            "n_non_solar_households": 6,
        },
        "market": {
            "feed_in_tariff_aud_per_kwh": 0.08,
            "retail_price_aud_per_kwh": 0.30,
            "grid_enabled": True,
            "pricing_mode": "pair_midpoint",
            "default_enrolment": "opt_in",
        },
        "population": [{"name": "households", "share": 1.0, "biases": {}}],
        "execution": {"backend": "python", "seeds": [42], "output_dir": f"outputs/{path.stem}"},
    }
    if interactive:
        _customize(scenario)
    validate_scenario_dict(scenario, config_path=path)

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        yaml.safe_dump(scenario, file, sort_keys=False)
