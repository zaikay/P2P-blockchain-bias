"""Stage 2: Window filtering, NA-row policy, wide reshaping, and resolution aggregation."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from biaschain.data.ausgrid_loader import load_ausgrid_csv
from biaschain.data.config import PipelineConfig
from biaschain.data.utils import NATIVE_SLOT_MINUTES, SLOT_LABELS, SLOTS_PER_DAY, ensure_dir, write_json

logger = logging.getLogger(__name__)


def build_native_window_index(start_date: date, end_date: date) -> pd.DatetimeIndex:
    """Return complete 30-min slot-start DatetimeIndex covering [start_date, end_date] inclusive."""
    days = pd.date_range(start=start_date, end=end_date, freq="D")
    offsets = pd.to_timedelta(np.arange(SLOTS_PER_DAY) * NATIVE_SLOT_MINUTES, unit="m")
    stamps = (days.values[:, None] + offsets.values[None, :]).reshape(-1)
    return pd.DatetimeIndex(stamps, name="slot_start")


def _pivot_category_wide(
    cat_df: pd.DataFrame,
    native_index: pd.DatetimeIndex,
    customers: list[int],
) -> pd.DataFrame:
    """Reshape one category dataframe into (slot_start x customer) wide matrix."""
    slot_cols = list(SLOT_LABELS)
    if cat_df.empty:
        return pd.DataFrame(np.nan, index=native_index, columns=customers, dtype="float64")

    dups = cat_df.duplicated(subset=["customer", "date"], keep=False)
    if dups.any():
        sample = cat_df.loc[dups, ["customer", "date", "category"]].head(5).to_dict(orient="records")
        raise ValueError(f"Duplicate (customer, date, category) rows detected: {sample}")

    # Stack 48 slot columns into (date, slot_idx) -> timestamp = date + 30*slot_idx min
    work = cat_df[["customer", "date", *slot_cols]].copy()
    long = work.melt(
        id_vars=["customer", "date"],
        value_vars=slot_cols,
        var_name="slot_label",
        value_name="kwh",
    )
    label_to_offset = {
        lbl: pd.Timedelta(minutes=idx * NATIVE_SLOT_MINUTES)
        for idx, lbl in enumerate(slot_cols)
    }
    long["slot_start"] = long["date"] + long["slot_label"].map(label_to_offset)
    wide = long.pivot(index="slot_start", columns="customer", values="kwh")
    wide = wide.reindex(index=native_index, columns=customers)
    wide.index.name = "slot_start"
    return wide.astype("float64")


def aggregate_resolution(wide_df: pd.DataFrame, slot_minutes: int) -> pd.DataFrame:
    """Aggregate native 30-min kWh matrix to a coarser integer multiple of 30 min by summing."""
    if slot_minutes == NATIVE_SLOT_MINUTES:
        return wide_df

    factor = slot_minutes // NATIVE_SLOT_MINUTES
    if slot_minutes < NATIVE_SLOT_MINUTES or slot_minutes % NATIVE_SLOT_MINUTES != 0:
        raise ValueError(f"Unsupported slot_minutes={slot_minutes}; must be multiple of 30.")
    if len(wide_df) % factor != 0:
        raise ValueError(
            f"Cannot evenly group {len(wide_df)} native 30-min slots into {slot_minutes}-min buckets "
            f"(factor={factor})."
        )

    # Group consecutive `factor` rows so every bucket sums exact native slots without calendar drift
    group_ids = np.arange(len(wide_df)) // factor
    first_stamps = wide_df.index[::factor]
    agg = wide_df.groupby(group_ids).sum(min_count=factor)
    agg.index = pd.DatetimeIndex(first_stamps, name="slot_start")
    return agg


def clean_and_window(
    raw_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> dict[str, Any]:
    """Filter raw data to window, apply NA policy and completeness filters, and build wide matrices."""
    start_ts = pd.Timestamp(cfg.window.start_date)
    end_ts = pd.Timestamp(cfg.window.end_date)
    native_index = build_native_window_index(cfg.window.start_date, cfg.window.end_date)

    all_customers = sorted(int(c) for c in raw_df["customer"].unique())
    customers_with_cl_anywhere = set(
        int(c) for c in raw_df.loc[raw_df["category"] == "CL", "customer"].unique()
    )

    win_df = raw_df[(raw_df["date"] >= start_ts) & (raw_df["date"] <= end_ts)].copy()
    if win_df.empty:
        raise ValueError(
            f"No rows found in window [{cfg.window.start_date}, {cfg.window.end_date}] "
            f"(dataset spans {raw_df['date'].min().date()} to {raw_df['date'].max().date()})."
        )

    customers_in_window = sorted(int(c) for c in win_df["customer"].unique())

    # Identify customers with Row Quality = NA inside the window
    na_customers_in_window = sorted(
        int(c) for c in win_df.loc[win_df["row_quality"] == "NA", "customer"].unique()
    )
    na_set = set(na_customers_in_window)

    if cfg.data.na_row_policy == "exclude_customer":
        after_na_customers = [c for c in customers_in_window if c not in na_set]
    else:  # keep_and_flag
        after_na_customers = list(customers_in_window)

    win_filtered = win_df[win_df["customer"].isin(after_na_customers)]

    gc_wide = _pivot_category_wide(
        win_filtered[win_filtered["category"] == "GC"], native_index, after_na_customers
    )
    gg_wide = _pivot_category_wide(
        win_filtered[win_filtered["category"] == "GG"], native_index, after_na_customers
    )

    if cfg.energy.include_controlled_load:
        cl_customers = [c for c in after_na_customers if c in customers_with_cl_anywhere]
        cl_wide_partial = _pivot_category_wide(
            win_filtered[win_filtered["category"] == "CL"], native_index, cl_customers
        )
        # Customers with no CL rows have CL treated as 0.0; customers with CL rows must be complete
        cl_wide = pd.DataFrame(0.0, index=native_index, columns=after_na_customers, dtype="float64")
        if cl_customers:
            cl_wide[cl_customers] = cl_wide_partial[cl_customers]
        consumption_native = gc_wide + cl_wide
    else:
        consumption_native = gc_wide

    # Keep customers with zero NaNs across all native slots in consumption and generation
    valid_cons = consumption_native.notna().all(axis=0)
    valid_gg = gg_wide.notna().all(axis=0)
    complete_mask = valid_cons & valid_gg
    complete_customers = [int(c) for c in after_na_customers if bool(complete_mask[c])]

    # Keep customers with non-zero GG sum in the window
    gg_sums = gg_wide[complete_customers].sum(axis=0)
    eligible_customers = [int(c) for c in complete_customers if float(gg_sums[c]) > 0.0]

    consumption_native = consumption_native[eligible_customers]
    generation_native = gg_wide[eligible_customers]

    # Flag plausibility bounds (flag only, do not drop)
    cons_below_min = int((consumption_native < cfg.energy.min_plausible_consumption_kwh).sum().sum())
    cons_above_max = int((consumption_native > cfg.energy.max_plausible_consumption_kwh).sum().sum())
    solar_above_max = int((generation_native > cfg.energy.max_plausible_solar_kwh).sum().sum())

    # Aggregate time resolution if coarser than 30 min
    consumption_wide = aggregate_resolution(consumption_native, cfg.slot_minutes)
    generation_wide = aggregate_resolution(generation_native, cfg.slot_minutes)

    # Build customer metadata table across all customers in file
    meta_base = (
        raw_df.groupby("customer", as_index=False)
        .agg(
            generator_capacity_kwp=("generator_capacity_kwp", "first"),
            postcode=("postcode", "first"),
        )
        .sort_values("customer")
    )
    eligible_set = set(eligible_customers)
    meta_base["has_controlled_load"] = meta_base["customer"].isin(customers_with_cl_anywhere)
    meta_base["has_na_in_window"] = meta_base["customer"].isin(na_set)
    meta_base["eligible"] = meta_base["customer"].isin(eligible_set)
    meta_base = meta_base.reset_index(drop=True)

    summary: dict[str, Any] = {
        "window_start": cfg.window.start_date.isoformat(),
        "window_end": cfg.window.end_date.isoformat(),
        "n_days": int((cfg.window.end_date - cfg.window.start_date).days + 1),
        "native_slots": int(len(native_index)),
        "output_periods": int(len(consumption_wide)),
        "slot_minutes": int(cfg.slot_minutes),
        "include_controlled_load": bool(cfg.energy.include_controlled_load),
        "na_row_policy": cfg.data.na_row_policy,
        "filter_funnel": {
            "total_customers_in_file": len(all_customers),
            "customers_in_window": len(customers_in_window),
            "customers_with_na_in_window": len(na_customers_in_window),
            "after_na_policy": len(after_na_customers),
            "after_no_nan_completeness": len(complete_customers),
            "after_nonzero_gg": len(eligible_customers),
        },
        "na_customers_in_window": na_customers_in_window,
        "plausibility_flags_in_window": {
            "consumption_below_min_slots": cons_below_min,
            "consumption_above_max_slots": cons_above_max,
            "solar_above_max_slots": solar_above_max,
        },
    }

    return {
        "consumption_kwh": consumption_wide,
        "generation_kwh": generation_wide,
        "customer_metadata": meta_base,
        "summary": summary,
    }


def _cols_to_str(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [str(c) for c in out.columns]
    return out


def _cols_to_int(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [int(c) for c in out.columns]
    return out


def save_cleaned_outputs(cleaned: dict[str, Any], cfg: PipelineConfig) -> Path:
    """Save cleaned wide matrices and summary to cfg.processed_dir."""
    pdir = ensure_dir(cfg.processed_dir)
    _cols_to_str(cleaned["consumption_kwh"]).to_parquet(pdir / "consumption_kwh.parquet")
    _cols_to_str(cleaned["generation_kwh"]).to_parquet(pdir / "generation_kwh.parquet")
    cleaned["customer_metadata"].to_parquet(pdir / "customer_metadata.parquet", index=False)
    write_json(cleaned["summary"], pdir / "cleaning_summary.json")
    return pdir


def load_cleaned_outputs(cfg: PipelineConfig) -> dict[str, Any]:
    """Load cleaned matrices and metadata from cfg.processed_dir."""
    pdir = cfg.processed_dir
    consumption = _cols_to_int(pd.read_parquet(pdir / "consumption_kwh.parquet"))
    generation = _cols_to_int(pd.read_parquet(pdir / "generation_kwh.parquet"))
    metadata = pd.read_parquet(pdir / "customer_metadata.parquet")
    summary = pd.read_json(pdir / "cleaning_summary.json", typ="series").to_dict()
    return {
        "consumption_kwh": consumption,
        "generation_kwh": generation,
        "customer_metadata": metadata,
        "summary": summary,
    }


def run_cleaning(
    cfg: PipelineConfig,
    raw_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Execute Stage 2 (Clean + Window) and persist parquet artifacts."""
    if raw_df is None:
        raw_df, _ = load_ausgrid_csv(cfg.raw_csv_path)

    cleaned = clean_and_window(raw_df, cfg)
    save_cleaned_outputs(cleaned, cfg)

    funnel = cleaned["summary"]["filter_funnel"]
    logger.info(
        "Cleaning complete: %d/%d customers eligible (%d periods @ %d min).",
        funnel["after_nonzero_gg"],
        funnel["total_customers_in_file"],
        cleaned["summary"]["output_periods"],
        cleaned["summary"]["slot_minutes"],
    )
    return cleaned
