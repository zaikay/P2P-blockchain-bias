"""Command-line entry point for creating, validating, and running BiasChain scenarios."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import yaml

from biaschain.data.utils import setup_logging
from biaschain.scenario import load_scenario, resolve_ausgrid_csv
from biaschain.scenario_wizard import write_scenario


DEFAULT_SCENARIO_PATH = Path("scenario.yaml")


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
    init_mode = init_parser.add_mutually_exclusive_group()
    init_mode.add_argument("--interactive", action="store_true", help="Prompt for scenario settings (default).")
    init_mode.add_argument(
        "--defaults", dest="interactive", action="store_false", help="Use the defaults without prompting."
    )
    init_parser.set_defaults(interactive=True)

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


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    args = parse_args(argv)

    if args.command == "init":
        try:
            write_scenario(args.path, interactive=args.interactive)
        except FileExistsError:
            print(f"Scenario path already exists: {args.path}. Choose a different path.", file=sys.stderr)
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
