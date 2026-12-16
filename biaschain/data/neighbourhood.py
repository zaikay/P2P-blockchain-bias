"""Stage 3: Deterministic 50-household neighbourhood construction."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

from biaschain.data.cleaning import load_cleaned_outputs
from biaschain.data.config import PipelineConfig
from biaschain.data.utils import ensure_dir

logger = logging.getLogger(__name__)

MANIFEST_COLUMNS: list[str] = [
    "household_id",
    "ausgrid_customer",
    "has_solar",
    "generator_capacity_kwp",
    "postcode",
    "has_controlled_load",
]


def format_household_id(prefix: str, index_1based: int, zero_pad: int) -> str:
    """Format household ID like SOL-001 or NSL-030."""
    return f"{prefix}-{index_1based:0{zero_pad}d}"


def build_neighbourhood(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    customer_metadata: pd.DataFrame,
    cfg: PipelineConfig,
) -> dict[str, Any]:
    """Select n_solar + n_non_solar eligible customers deterministically and assign IDs."""
    eligible_customers = sorted(int(c) for c in consumption_df.columns)
    if set(eligible_customers) != set(int(c) for c in generation_df.columns):
        raise ValueError("Consumption and generation matrices must have identical customer columns.")

    n_solar = cfg.simulation.n_solar_households
    n_non_solar = cfg.simulation.n_non_solar_households
    n_total = n_solar + n_non_solar

    if len(eligible_customers) < n_total:
        raise ValueError(
            f"Not enough eligible customers ({len(eligible_customers)}) to sample "
            f"{n_solar} solar + {n_non_solar} non-solar = {n_total} households."
        )

    rng = np.random.default_rng(cfg.simulation.random_seed)
    eligible_arr = np.array(eligible_customers, dtype=np.int64)
    chosen = rng.choice(eligible_arr, size=n_total, replace=False)

    solar_indices = set(int(i) for i in rng.choice(n_total, size=n_solar, replace=False))
    solar_customers = sorted(int(chosen[i]) for i in range(n_total) if i in solar_indices)
    non_solar_customers = sorted(int(chosen[i]) for i in range(n_total) if i not in solar_indices)

    meta_lookup = customer_metadata.set_index("customer")

    records: list[dict[str, Any]] = []
    id_to_customer: dict[str, int] = {}
    solar_ids: list[str] = []
    non_solar_ids: list[str] = []

    for idx, cid in enumerate(solar_customers, start=1):
        hh_id = format_household_id(
            cfg.households.solar_id_prefix, idx, cfg.households.id_zero_pad
        )
        row_meta = meta_lookup.loc[cid]
        records.append(
            {
                "household_id": hh_id,
                "ausgrid_customer": cid,
                "has_solar": True,
                "generator_capacity_kwp": float(row_meta["generator_capacity_kwp"]),
                "postcode": str(row_meta["postcode"]),
                "has_controlled_load": bool(row_meta["has_controlled_load"]),
            }
        )
        id_to_customer[hh_id] = cid
        solar_ids.append(hh_id)

    for idx, cid in enumerate(non_solar_customers, start=1):
        hh_id = format_household_id(
            cfg.households.non_solar_id_prefix, idx, cfg.households.id_zero_pad
        )
        row_meta = meta_lookup.loc[cid]
        records.append(
            {
                "household_id": hh_id,
                "ausgrid_customer": cid,
                "has_solar": False,
                "generator_capacity_kwp": 0.0,
                "postcode": str(row_meta["postcode"]),
                "has_controlled_load": bool(row_meta["has_controlled_load"]),
            }
        )
        id_to_customer[hh_id] = cid
        non_solar_ids.append(hh_id)

    manifest_df = pd.DataFrame(records, columns=MANIFEST_COLUMNS)
    ordered_ids = [*solar_ids, *non_solar_ids]

    nb_consumption = pd.DataFrame(
        {hh_id: consumption_df[id_to_customer[hh_id]] for hh_id in ordered_ids},
        index=consumption_df.index,
    )
    nb_generation = pd.DataFrame(
        {
            hh_id: (
                generation_df[id_to_customer[hh_id]]
                if hh_id in solar_ids
                else pd.Series(0.0, index=generation_df.index, dtype="float64")
            )
            for hh_id in ordered_ids
        },
        index=generation_df.index,
    )

    nb_consumption.index.name = "slot_start"
    nb_generation.index.name = "slot_start"

    return {
        "manifest": manifest_df,
        "consumption_kwh": nb_consumption,
        "generation_kwh": nb_generation,
    }


def save_neighbourhood_outputs(nb: dict[str, Any], cfg: PipelineConfig) -> None:
    """Persist neighbourhood manifest CSV and energy matrices to disk."""
    reports_dir = ensure_dir(cfg.reports_dir)
    pdir = ensure_dir(cfg.processed_dir)
    nb["manifest"].to_csv(reports_dir / "neighbourhood_manifest.csv", index=False)
    nb["consumption_kwh"].to_parquet(pdir / "neighbourhood_consumption_kwh.parquet")
    nb["generation_kwh"].to_parquet(pdir / "neighbourhood_generation_kwh.parquet")


def load_neighbourhood_outputs(cfg: PipelineConfig) -> dict[str, Any]:
    """Load neighbourhood manifest and energy matrices from disk."""
    manifest = pd.read_csv(
        cfg.reports_dir / "neighbourhood_manifest.csv",
        dtype={"postcode": str},
    )
    consumption = pd.read_parquet(cfg.processed_dir / "neighbourhood_consumption_kwh.parquet")
    generation = pd.read_parquet(cfg.processed_dir / "neighbourhood_generation_kwh.parquet")
    return {
        "manifest": manifest,
        "consumption_kwh": consumption,
        "generation_kwh": generation,
    }


def run_neighbourhood(
    cfg: PipelineConfig,
    cleaned: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute Stage 3 (Neighbourhood Construction) and persist outputs."""
    if cleaned is None:
        cleaned = load_cleaned_outputs(cfg)

    nb = build_neighbourhood(
        cleaned["consumption_kwh"],
        cleaned["generation_kwh"],
        cleaned["customer_metadata"],
        cfg,
    )
    save_neighbourhood_outputs(nb, cfg)

    n_solar = int(nb["manifest"]["has_solar"].sum())
    n_non_solar = int((~nb["manifest"]["has_solar"]).sum())
    logger.info(
        "Neighbourhood built (seed=%d): %d solar + %d non-solar = %d households.",
        cfg.simulation.random_seed,
        n_solar,
        n_non_solar,
        len(nb["manifest"]),
    )
    return nb
