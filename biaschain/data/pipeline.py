"""Headless pipeline runner for the BiasChain Ausgrid data preparation stages."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from biaschain.data.ausgrid_loader import load_ausgrid_csv
from biaschain.data.cleaning import run_cleaning
from biaschain.data.config import PipelineConfig, load_config
from biaschain.data.neighbourhood import run_neighbourhood
from biaschain.data.offers import run_offers
from biaschain.data.plotting import run_all_plots
from biaschain.data.quality import run_audit
from biaschain.data.surplus import run_surplus
from biaschain.data.utils import setup_logging

logger = logging.getLogger("biaschain.data.pipeline")

STAGES = ("audit", "clean", "neighbourhood", "surplus", "offers", "all")
FIGURE_NAMES = (
    "fig01_solar_capacity_distribution",
    "fig02_sample_household_profiles",
    "fig03_neighbourhood_day",
    "fig04_average_daily_profile",
    "fig05_surplus_heatmap",
    "fig06_daily_energy_balance",
    "fig07_supply_demand_by_time_of_day",
    "fig08_data_quality_summary",
)


def stage_outputs(stage: str, cfg: PipelineConfig) -> list[Path]:
    """Return expected output file paths for a pipeline stage."""
    if stage == "audit":
        return [
            cfg.reports_dir / "data_audit.json",
            cfg.reports_dir / "data_audit.md",
        ]
    if stage == "clean":
        return [
            cfg.processed_dir / "consumption_kwh.parquet",
            cfg.processed_dir / "generation_kwh.parquet",
            cfg.processed_dir / "customer_metadata.parquet",
            cfg.processed_dir / "cleaning_summary.json",
        ]
    if stage == "neighbourhood":
        return [
            cfg.reports_dir / "neighbourhood_manifest.csv",
            cfg.processed_dir / "neighbourhood_consumption_kwh.parquet",
            cfg.processed_dir / "neighbourhood_generation_kwh.parquet",
        ]
    if stage == "surplus":
        figs = [
            cfg.figures_dir / f"{name}.{cfg.outputs.figure_format}"
            for name in FIGURE_NAMES
        ]
        return [
            cfg.processed_dir / "neighbourhood_net_kwh.parquet",
            cfg.processed_dir / "neighbourhood_surplus_kwh.parquet",
            cfg.processed_dir / "neighbourhood_deficit_kwh.parquet",
            *figs,
        ]
    if stage == "offers":
        return [
            cfg.offers_dir / cfg.outputs.offers_json_filename,
            cfg.offers_dir / cfg.outputs.offers_csv_filename,
            cfg.offers_dir / "period_map.csv",
            cfg.offers_dir / "market_params.json",
            cfg.reports_dir / "run_summary.json",
        ]
    raise ValueError(f"Unknown stage: {stage!r}")


def _outputs_exist(paths: list[Path]) -> bool:
    return all(p.is_file() for p in paths)


def execute_pipeline(
    cfg: PipelineConfig,
    *,
    stage: str = "all",
    force: bool = False,
    generate_plots: bool = True,
) -> None:
    """Execute one or all Ausgrid data pipeline stages."""
    if stage not in STAGES:
        raise ValueError(f"Invalid stage {stage!r}. Choose from {STAGES}.")

    selected_stages = ("audit", "clean", "neighbourhood", "surplus", "offers") if stage == "all" else (stage,)

    raw_df = None
    file_info = None
    audit_report = None
    cleaned = None
    nb = None
    surplus_bundle = None

    def _ensure_raw() -> tuple:
        nonlocal raw_df, file_info
        if raw_df is None:
            raw_df, file_info = load_ausgrid_csv(cfg.raw_csv_path)
        return raw_df, file_info

    for st in selected_stages:
        expected = stage_outputs(st, cfg)
        if not force and _outputs_exist(expected):
            logger.info("Skipping stage '%s' (all %d output files already exist; pass --force to rerun).", st, len(expected))
            continue

        logger.info("Running stage '%s'...", st)
        if st == "audit":
            r_df, f_info = _ensure_raw()
            audit_report = run_audit(cfg, raw_df=r_df, file_info=f_info)
        elif st == "clean":
            r_df, _ = _ensure_raw()
            cleaned = run_cleaning(cfg, raw_df=r_df)
        elif st == "neighbourhood":
            nb = run_neighbourhood(cfg, cleaned=cleaned)
        elif st == "surplus":
            surplus_bundle = run_surplus(cfg, nb=nb)
            if generate_plots:
                run_all_plots(
                    cfg,
                    cleaned=cleaned,
                    nb=nb,
                    surplus_bundle=surplus_bundle,
                    audit_report=audit_report,
                )
        elif st == "offers":
            net_df = surplus_bundle["net_kwh"] if surplus_bundle else None
            manifest_df = nb["manifest"] if nb else None
            run_offers(cfg, net_df=net_df, manifest_df=manifest_df)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="BiasChain — Ausgrid data preparation & offer generation pipeline."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("data/configs/config.yaml"),
        help="Path to YAML configuration file (default: data/configs/config.yaml).",
    )
    parser.add_argument(
        "--stage",
        choices=STAGES,
        default="all",
        help="Pipeline stage to execute (default: all).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-run stages even if expected output files already exist.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    args = parse_args(argv)
    try:
        cfg = load_config(args.config)
        execute_pipeline(cfg, stage=args.stage, force=args.force)
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        return 1
    except Exception as exc:
        logger.exception("Pipeline failed: %s", exc)
        return 1
    logger.info("Pipeline completed successfully (stage=%s).", args.stage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
