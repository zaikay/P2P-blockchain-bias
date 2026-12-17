"""Command-line entry point for creating, validating, and running BiasChain scenarios."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from datetime import date, timedelta
from importlib.metadata import PackageNotFoundError, version
from math import isfinite
from pathlib import Path

import yaml

from biaschain.data.utils import setup_logging
from biaschain.scenario import (
    VALID_BACKENDS,
    VALID_DATA_SOURCES,
    load_scenario,
    resolve_ausgrid_csv,
    validate_scenario_dict,
)


DEFAULT_SCENARIO_PATH = Path("scenario.yaml")
BIAS_SETTINGS = {
    "status_quo": ("status_quo_threshold_aud", "0.25"),
    "anchoring": ("anchoring_w", "0.3"),
    "loss_aversion": ("loss_aversion_lambda", "2.0"),
    "herding": ("herding_h", "0.5"),
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="biaschain",
        description="BiasChain — Blockchain P2P solar energy trading testbed with cognitive biases and nudges.",
    )
    try:
        package_version = version("biaschain")
    except PackageNotFoundError:
        package_version = "unknown (package metadata unavailable)"
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {package_version}",
        help="Show the installed BiasChain version.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init", help="Create a ready-to-run YAML scenario.")
    init_parser.add_argument(
        "path",
        type=Path,
        nargs="?",
        default=DEFAULT_SCENARIO_PATH,
        help="Path to the new YAML file (default: scenario.yaml).",
    )
    init_parser.add_argument("--interactive", action="store_true", help="Prompt for scenario settings.")

    validate_parser = sub.add_parser("validate", help="Check a YAML scenario and its required data file.")
    validate_parser.add_argument(
        "scenario",
        type=Path,
        nargs="?",
        default=DEFAULT_SCENARIO_PATH,
        help="Path to a BiasChain YAML scenario file (default: scenario.yaml).",
    )

    run_parser = sub.add_parser("run", help="Run a YAML scenario (single run or bias-nudge sweep).")
    run_parser.add_argument(
        "scenario",
        type=Path,
        nargs="?",
        default=DEFAULT_SCENARIO_PATH,
        help="Path to a BiasChain YAML scenario file (default: scenario.yaml).",
    )
    run_parser.add_argument(
        "--backend",
        choices=("anvil", "python"),
        default=None,
        help="Override execution backend in the scenario YAML.",
    )
    run_parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Override output directory in the scenario YAML.",
    )
    run_parser.add_argument(
        "--no-plots",
        action="store_true",
        help="Skip generating figures even if enabled in the scenario YAML.",
    )
    return parser.parse_args(argv)


def _prompt(label: str, default: str) -> str:
    return input(f"{label} [{default}]: ").strip() or default


def _init_scenario(path: Path, *, interactive: bool) -> None:
    if path.exists():
        raise FileExistsError(path)

    households = 10
    solar_households = 4
    days = 1
    data = {"source": "synthetic", "time_resolution": "30min"}
    backend = "python"
    biases: dict[str, float] = {}

    if interactive:
        households = int(_prompt("Number of households", str(households)))
        solar_households = int(_prompt("Households with solar panels", str(min(solar_households, households))))
        days = int(_prompt("Number of days", str(days)))
        source = _prompt(f"Data source ({'/'.join(VALID_DATA_SOURCES)})", data["source"]).lower()
        data["source"] = source
        if source == "ausgrid":
            csv_path = Path(_prompt("Ausgrid CSV path", "data/data/raw/Solar home 2012-2013.csv"))
            csv_path = csv_path.expanduser().resolve()
            if not csv_path.is_file():
                raise FileNotFoundError(f"Ausgrid CSV not found: {csv_path}")
            data["raw_csv_path"] = str(csv_path)

        backend = _prompt(f"Simulation backend ({'/'.join(VALID_BACKENDS)})", backend).lower()
        selection = _prompt(f"Biases to enable (comma-separated: {', '.join(BIAS_SETTINGS)})", "none")
        if selection.lower() != "none":
            for name in selection.lower().split(","):
                bias = name.strip()
                if bias not in BIAS_SETTINGS:
                    raise ValueError(f"Unknown bias: {bias!r}.")
                setting, default = BIAS_SETTINGS[bias]
                value = float(_prompt(setting, default))
                if not isfinite(value):
                    raise ValueError(f"{setting} must be a finite number.")
                biases[setting] = value

    if days < 1:
        raise ValueError("Number of days must be at least 1.")
    if not 1 <= solar_households <= households:
        raise ValueError("The number of solar households must be between 1 and the total number of households.")

    start_date = date(2012, 12, 1)
    scenario = {
        "name": path.stem,
        "data": data,
        "neighbourhood": {
            "start_date": start_date.isoformat(),
            "end_date": (start_date + timedelta(days=days - 1)).isoformat(),
            "n_solar_households": solar_households,
            "n_non_solar_households": households - solar_households,
        },
        "market": {
            "feed_in_tariff_aud_per_kwh": 0.08,
            "retail_price_aud_per_kwh": 0.30,
        },
        "population": [{"name": "households", "share": 1.0, "biases": biases}],
        "execution": {"backend": backend, "seeds": [42], "output_dir": f"outputs/{path.stem}"},
    }
    validate_scenario_dict(scenario, config_path=path)

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        yaml.safe_dump(scenario, file, sort_keys=False)


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    args = parse_args(argv)

    if args.command == "init":
        try:
            _init_scenario(args.path, interactive=args.interactive)
        except FileExistsError:
            print(f"Scenario path already exists: {args.path}", file=sys.stderr)
            return 1
        except (EOFError, KeyboardInterrupt):
            print("\nScenario creation cancelled.", file=sys.stderr)
            return 1
        except (OSError, ValueError, OverflowError) as error:
            print(f"Cannot create scenario: {error}", file=sys.stderr)
            return 1
        print(f"Scenario created at {args.path}")
        run_command = "biaschain run"
        if args.path != DEFAULT_SCENARIO_PATH:
            run_command += f" {shlex.quote(str(args.path))}"
        print(f"Run it with {run_command}")
        return 0

    try:
        scenario = load_scenario(args.scenario)
    except FileNotFoundError as error:
        print(error, file=sys.stderr)
        if args.scenario == DEFAULT_SCENARIO_PATH:
            print("Run biaschain init to create scenario.yaml.", file=sys.stderr)
        return 1
    except KeyError as error:
        print(f"Missing required setting {error} in {args.scenario}.", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, yaml.YAMLError) as error:
        print(f"Invalid scenario {args.scenario}\n{error}", file=sys.stderr)
        return 1

    if args.command == "validate":
        try:
            if scenario.data.source == "ausgrid":
                resolve_ausgrid_csv(scenario)
        except OSError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"Valid scenario file {args.scenario}")
        return 0

    from biaschain.experiments.runner import run_scenario

    summary = run_scenario(
        scenario,
        backend_override=args.backend,
        output_dir_override=args.output_dir,
        generate_plots_override=(False if args.no_plots else None),
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
