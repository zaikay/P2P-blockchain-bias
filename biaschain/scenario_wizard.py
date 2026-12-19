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
    "status_quo": ("status_quo_threshold_aud", "Status quo threshold (AUD)", 1.50, 0.0, None),
    "anchoring": ("anchoring_w", "Anchoring weight (0 to 1)", 0.3, 0.0, 1.0),
    "loss_aversion": ("loss_aversion_lambda", "Loss aversion multiplier (at least 1)", 2.0, 1.0, None),
    "herding": ("herding_h", "Herding weight (0 to 1)", 0.5, 0.0, 1.0),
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


def _parse_bias_names(value: str) -> str:
    names = dict.fromkeys(name.strip() for name in value.lower().split(","))
    for name in names:
        if name not in BIAS_SETTINGS:
            raise ValueError(f"Unknown bias {name!r}.")
    return ",".join(names)


def _prompt_bias(name: str) -> tuple[str, float]:
    setting, label, default, minimum, maximum = BIAS_SETTINGS[name]

    def parse(value: str) -> float:
        number = _finite_float(value)
        if number < minimum or (maximum is not None and number > maximum):
            bounds = f"between {minimum:g} and {maximum:g}" if maximum is not None else f"at least {minimum:g}"
            raise ValueError(f"Enter a value {bounds}.")
        return number

    return setting, _prompt(label, default, parse)


def _choose_population(households: int) -> list[dict[str, Any]]:
    def parse_count(value: str) -> int:
        count = _positive_int(value)
        if count > households:
            raise ValueError(f"Choose at most {households} groups for this neighbourhood.")
        return count

    count = _prompt("Number of household groups", 1, parse_count)
    profiles = ("rational", *BIAS_SETTINGS, "custom")
    print("Choose a profile for each group. Rational households decide based on price. Custom combines biases.")
    population = []
    names: set[str] = set()
    remaining = 100.0

    def parse_name(value: str) -> str:
        if value in names:
            raise ValueError(f"The group name {value!r} is already in use.")
        return value

    def parse_percentage(value: str) -> float:
        percentage = _finite_float(value)
        if not 0 < percentage < remaining:
            raise ValueError(f"Enter a percentage greater than 0 and below {remaining:g}.")
        return percentage

    for group_number in range(1, count + 1):
        default_name = "households" if count == 1 else f"group_{group_number}"
        while default_name in names:
            default_name += "_"
        name = _prompt(f"Group {group_number} name", default_name, parse_name)
        names.add(name)

        if group_number == count:
            percentage = remaining
            print(f"Group {group_number} receives the remaining {percentage:g}% of households.")
        else:
            equal_share = remaining / (count - group_number + 1)
            rounded_share = round(equal_share, 2)
            default_share = rounded_share if 0 < rounded_share < remaining else equal_share
            percentage = _prompt(f"Group {group_number} share (%)", default_share, parse_percentage)
            remaining -= percentage

        profile = _choice(f"Group {group_number} profile", "rational", profiles)
        selected_biases = () if profile == "rational" else (profile,)
        if profile == "custom":
            selection = _prompt(
                f"Group {group_number} biases (comma-separated {', '.join(BIAS_SETTINGS)})",
                "status_quo",
                _parse_bias_names,
            )
            selected_biases = tuple(selection.split(","))
        biases = dict(_prompt_bias(bias) for bias in selected_biases)
        population.append({"name": name, "share": percentage / 100, "biases": biases})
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
    scenario["population"] = _choose_population(households)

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
