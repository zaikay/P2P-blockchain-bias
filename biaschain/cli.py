"""Command-line entry point for BiasChain (`biaschain run <scenario>.yaml`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from biaschain.data.utils import setup_logging
from biaschain.scenario import load_scenario


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="biaschain",
        description="BiasChain — Blockchain P2P solar energy trading testbed with cognitive biases and nudges.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="Run a YAML scenario (single run or bias-nudge sweep).")
    run_parser.add_argument("scenario", type=Path, help="Path to a BiasChain YAML scenario file.")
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

    if args.command == "run":
        from biaschain.experiments.runner import run_scenario

        scenario = load_scenario(args.scenario)
        summary = run_scenario(
            scenario,
            backend_override=args.backend,
            output_dir_override=args.output_dir,
            generate_plots_override=(False if args.no_plots else None),
        )
        print(json.dumps(summary, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
