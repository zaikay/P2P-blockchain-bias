"""Stage 4a: Household net energy, surplus, and deficit calculation."""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

from biaschain.data.config import PipelineConfig
from biaschain.data.neighbourhood import load_neighbourhood_outputs
from biaschain.data.utils import ensure_dir

logger = logging.getLogger(__name__)


def compute_surplus_deficit(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Compute net = generation - consumption, surplus = max(net, 0), deficit = max(-net, 0)."""
    if not consumption_df.index.equals(generation_df.index):
        raise ValueError("Consumption and generation indices do not match.")
    if list(consumption_df.columns) != list(generation_df.columns):
        raise ValueError("Consumption and generation household columns do not match.")

    net_df = (generation_df - consumption_df).astype("float64")
    surplus_df = net_df.clip(lower=0.0)
    deficit_df = (-net_df).clip(lower=0.0)

    net_df.index.name = "slot_start"
    surplus_df.index.name = "slot_start"
    deficit_df.index.name = "slot_start"
    return net_df, surplus_df, deficit_df


def save_surplus_outputs(
    net_df: pd.DataFrame,
    surplus_df: pd.DataFrame,
    deficit_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> None:
    """Persist net, surplus, and deficit matrices to cfg.processed_dir."""
    pdir = ensure_dir(cfg.processed_dir)
    net_df.to_parquet(pdir / "neighbourhood_net_kwh.parquet")
    surplus_df.to_parquet(pdir / "neighbourhood_surplus_kwh.parquet")
    deficit_df.to_parquet(pdir / "neighbourhood_deficit_kwh.parquet")


def load_surplus_outputs(cfg: PipelineConfig) -> dict[str, pd.DataFrame]:
    """Load net, surplus, and deficit matrices from cfg.processed_dir."""
    pdir = cfg.processed_dir
    return {
        "net_kwh": pd.read_parquet(pdir / "neighbourhood_net_kwh.parquet"),
        "surplus_kwh": pd.read_parquet(pdir / "neighbourhood_surplus_kwh.parquet"),
        "deficit_kwh": pd.read_parquet(pdir / "neighbourhood_deficit_kwh.parquet"),
    }


def run_surplus(
    cfg: PipelineConfig,
    nb: dict[str, Any] | None = None,
) -> dict[str, pd.DataFrame]:
    """Execute Stage 4a (Surplus/Deficit Computation) and persist parquet files."""
    if nb is None:
        nb = load_neighbourhood_outputs(cfg)

    net_df, surplus_df, deficit_df = compute_surplus_deficit(
        nb["consumption_kwh"], nb["generation_kwh"]
    )
    save_surplus_outputs(net_df, surplus_df, deficit_df, cfg)

    logger.info(
        "Surplus/deficit computed over %d periods x %d households: total surplus=%.2f kWh, total deficit=%.2f kWh.",
        len(net_df),
        net_df.shape[1],
        float(surplus_df.values.sum()),
        float(deficit_df.values.sum()),
    )
    return {
        "net_kwh": net_df,
        "surplus_kwh": surplus_df,
        "deficit_kwh": deficit_df,
    }
