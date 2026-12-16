"""Stage 5: Rational integer-valued household buy/sell offer generation, validation, and export."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from biaschain.data.config import PipelineConfig
from biaschain.data.neighbourhood import load_neighbourhood_outputs
from biaschain.data.surplus import load_surplus_outputs
from biaschain.data.utils import OFFER_SCHEMA_VERSION, WH_PER_KWH, ensure_dir, read_json, write_json

logger = logging.getLogger(__name__)

OFFER_COLUMNS: list[str] = ["period", "household_id", "side", "quantity_wh", "limit_price"]
VALID_SIDES: frozenset[str] = frozenset({"sell", "buy"})


def _is_strict_integer(value: Any) -> bool:
    """Return True if value is a Python/NumPy integer (explicitly rejecting bool and float)."""
    if isinstance(value, (bool, np.bool_)):
        return False
    return isinstance(value, (int, np.integer))


def validate_offers(
    offers: pd.DataFrame | list[dict[str, Any]] | dict[str, Any],
    *,
    n_periods: int,
    known_household_ids: Iterable[str],
    expected_sell_price: int | None = None,
    expected_buy_price: int | None = None,
) -> None:
    """Validate offer schema, strict integer types, sign rules, period bounds, and IDs.

    Intended to be reused by Student A before ingesting BiasChain offers.
    Accepts a DataFrame, list of offer dicts, or parsed offers.json dict.
    """
    if isinstance(offers, dict):
        if "offers" not in offers or not isinstance(offers["offers"], list):
            raise ValueError("Offers JSON payload must contain an 'offers' list.")
        records = offers["offers"]
        df = pd.DataFrame(records, columns=OFFER_COLUMNS) if records else pd.DataFrame(columns=OFFER_COLUMNS)
    elif isinstance(offers, list):
        records = offers
        df = pd.DataFrame(records, columns=OFFER_COLUMNS) if records else pd.DataFrame(columns=OFFER_COLUMNS)
    elif isinstance(offers, pd.DataFrame):
        df = offers
        records = None
    else:
        raise ValueError(f"Unsupported offers container type: {type(offers).__name__}")

    if list(df.columns) != OFFER_COLUMNS:
        raise ValueError(
            f"Offer columns must be exactly {OFFER_COLUMNS}, got {list(df.columns)}."
        )

    if df.isna().any().any():
        raise ValueError("Offers contain missing/NaN values.")

    if n_periods <= 0:
        raise ValueError(f"n_periods must be positive, got {n_periods}.")

    known_set = {str(h) for h in known_household_ids}
    if not known_set:
        raise ValueError("known_household_ids cannot be empty.")

    if df.empty:
        return

    # Strict integer checks on DataFrame dtypes AND raw records if provided
    for int_col in ("period", "quantity_wh", "limit_price"):
        col_dtype = df[int_col].dtype
        if pd.api.types.is_bool_dtype(col_dtype) or not pd.api.types.is_integer_dtype(col_dtype):
            raise ValueError(
                f"Column {int_col!r} must have integer dtype, got {col_dtype}."
            )
    if records is not None:
        for idx, rec in enumerate(records):
            if set(rec.keys()) != set(OFFER_COLUMNS):
                raise ValueError(f"Offer record {idx} has keys {sorted(rec.keys())}, expected {OFFER_COLUMNS}.")
            for int_col in ("period", "quantity_wh", "limit_price"):
                if not _is_strict_integer(rec[int_col]):
                    raise ValueError(
                        f"Offer record {idx} field {int_col!r} must be an integer, "
                        f"got {rec[int_col]!r} ({type(rec[int_col]).__name__})."
                    )

    # Period bounds
    if (df["period"] < 0).any() or (df["period"] >= n_periods).any():
        bad = df.loc[(df["period"] < 0) | (df["period"] >= n_periods), "period"].head(5).tolist()
        raise ValueError(f"Offer period out of range [0, {n_periods - 1}]: {bad}")

    # Known household IDs
    hh_series = df["household_id"]
    if not all(isinstance(v, str) and v in known_set for v in hh_series):
        unknown = sorted({str(v) for v in hh_series if not isinstance(v, str) or v not in known_set})
        raise ValueError(f"Unknown or non-string household_id(s): {unknown[:5]}")

    # Side validation
    sides = set(df["side"].unique())
    if not sides.issubset(VALID_SIDES):
        raise ValueError(f"Invalid offer side(s): {sorted(sides - VALID_SIDES)}")

    # Sign rules: strictly positive integer Wh and positive limit price
    if (df["quantity_wh"] <= 0).any():
        bad_q = df.loc[df["quantity_wh"] <= 0, "quantity_wh"].head(5).tolist()
        raise ValueError(f"quantity_wh must be strictly positive (> 0), found: {bad_q}")

    if (df["limit_price"] <= 0).any():
        bad_p = df.loc[df["limit_price"] <= 0, "limit_price"].head(5).tolist()
        raise ValueError(f"limit_price must be strictly positive (> 0), found: {bad_p}")

    # Optional price-rule checks
    sell_mask = df["side"] == "sell"
    buy_mask = df["side"] == "buy"
    if expected_sell_price is not None and sell_mask.any():
        bad_sell = df.loc[sell_mask & (df["limit_price"] != expected_sell_price), "limit_price"]
        if not bad_sell.empty:
            raise ValueError(
                f"Sell offers must have limit_price={expected_sell_price}, found {bad_sell.head(5).tolist()}"
            )
    if expected_buy_price is not None and buy_mask.any():
        bad_buy = df.loc[buy_mask & (df["limit_price"] != expected_buy_price), "limit_price"]
        if not bad_buy.empty:
            raise ValueError(
                f"Buy offers must have limit_price={expected_buy_price}, found {bad_buy.head(5).tolist()}"
            )

    # At most one offer per (period, household_id)
    if df.duplicated(subset=["period", "household_id"]).any():
        dups = df.loc[df.duplicated(subset=["period", "household_id"], keep=False)].head(4)
        raise ValueError(f"Duplicate offers for same (period, household_id): {dups.to_dict(orient='records')}")


def build_offers(
    net_df: pd.DataFrame,
    manifest_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> dict[str, Any]:
    """Generate integer-valued rational offers, period map, and market params from net matrix."""
    scale = cfg.trading.integer_price_scale
    fit_int = int(round(cfg.trading.feed_in_tariff_aud_per_kwh * scale))
    retail_int = int(round(cfg.trading.retail_price_aud_per_kwh * scale))
    local_int = int(round(cfg.trading.local_price_aud_per_kwh * scale))

    min_kwh = cfg.trading.min_offer_energy_kwh
    households = sorted(str(h) for h in net_df.columns)
    n_periods = len(net_df)

    period_map_df = pd.DataFrame(
        {
            "period": np.arange(n_periods, dtype=np.int64),
            "slot_start": [ts.strftime("%Y-%m-%d %H:%M:%S") for ts in net_df.index],
        }
    )

    records: list[dict[str, Any]] = []
    values = net_df[households].to_numpy(dtype=np.float64)

    for p_idx in range(n_periods):
        row = values[p_idx]
        for h_idx, hh_id in enumerate(households):
            net_val = float(row[h_idx])
            abs_val = abs(net_val)
            if abs_val < min_kwh:
                continue
            qty_wh = int(round(abs_val * WH_PER_KWH))
            if qty_wh <= 0:
                continue
            if net_val > 0.0:
                side = "sell"
                limit_price = fit_int
            else:
                side = "buy"
                limit_price = retail_int

            records.append(
                {
                    "period": int(p_idx),
                    "household_id": hh_id,
                    "side": side,
                    "quantity_wh": qty_wh,
                    "limit_price": int(limit_price),
                }
            )

    offers_df = (
        pd.DataFrame(records, columns=OFFER_COLUMNS)
        if records
        else pd.DataFrame(columns=OFFER_COLUMNS)
    )
    if not offers_df.empty:
        offers_df["period"] = offers_df["period"].astype("int64")
        offers_df["quantity_wh"] = offers_df["quantity_wh"].astype("int64")
        offers_df["limit_price"] = offers_df["limit_price"].astype("int64")

    known_ids = set(manifest_df["household_id"].astype(str))
    validate_offers(
        offers_df,
        n_periods=n_periods,
        known_household_ids=known_ids,
        expected_sell_price=fit_int,
        expected_buy_price=retail_int,
    )

    offers_json = {
        "schema_version": OFFER_SCHEMA_VERSION,
        "units": {
            "quantity": "Wh",
            "limit_price": f"milli-{cfg.trading.currency}/kWh",
            "integer_price_scale": int(scale),
            "currency": cfg.trading.currency,
        },
        "n_periods": int(n_periods),
        "slot_minutes": int(cfg.slot_minutes),
        "offers": records,
    }
    validate_offers(
        offers_json,
        n_periods=n_periods,
        known_household_ids=known_ids,
        expected_sell_price=fit_int,
        expected_buy_price=retail_int,
    )

    market_params = {
        "currency": cfg.trading.currency,
        "integer_price_scale": int(scale),
        "price_unit": f"milli-{cfg.trading.currency}/kWh",
        "pricing_mechanism": cfg.trading.pricing_mechanism,
        "feed_in_tariff_int": fit_int,
        "retail_price_int": retail_int,
        "local_price_int": local_int,
        "feed_in_tariff_aud_per_kwh": float(cfg.trading.feed_in_tariff_aud_per_kwh),
        "retail_price_aud_per_kwh": float(cfg.trading.retail_price_aud_per_kwh),
        "local_price_aud_per_kwh": float(cfg.trading.local_price_aud_per_kwh),
        "min_offer_energy_kwh": float(min_kwh),
        "random_seed": int(cfg.simulation.random_seed),
        "window": {
            "start_date": cfg.window.start_date.isoformat(),
            "end_date": cfg.window.end_date.isoformat(),
            "n_periods": int(n_periods),
            "slot_minutes": int(cfg.slot_minutes),
        },
    }

    return {
        "offers_df": offers_df,
        "offers_json": offers_json,
        "period_map_df": period_map_df,
        "market_params": market_params,
    }


def export_offers(
    offer_bundle: dict[str, Any],
    manifest_df: pd.DataFrame,
    cfg: PipelineConfig,
    *,
    cleaning_summary: dict[str, Any] | None = None,
    audit_report: dict[str, Any] | None = None,
    is_synthetic: bool | None = None,
) -> dict[str, Path]:
    """Validate and write offers.json, offers.csv, period_map.csv, market_params.json, and run_summary.json."""
    offers_df: pd.DataFrame = offer_bundle["offers_df"]
    offers_json: dict[str, Any] = offer_bundle["offers_json"]
    period_map_df: pd.DataFrame = offer_bundle["period_map_df"]
    market_params: dict[str, Any] = offer_bundle["market_params"]

    n_periods = int(market_params["window"]["n_periods"])
    known_ids = set(manifest_df["household_id"].astype(str))
    fit_int = int(market_params["feed_in_tariff_int"])
    retail_int = int(market_params["retail_price_int"])

    # Mandatory pre-export validation
    validate_offers(
        offers_df,
        n_periods=n_periods,
        known_household_ids=known_ids,
        expected_sell_price=fit_int,
        expected_buy_price=retail_int,
    )
    validate_offers(
        offers_json,
        n_periods=n_periods,
        known_household_ids=known_ids,
        expected_sell_price=fit_int,
        expected_buy_price=retail_int,
    )

    offers_dir = ensure_dir(cfg.offers_dir)
    reports_dir = ensure_dir(cfg.reports_dir)

    csv_path = offers_dir / cfg.outputs.offers_csv_filename
    json_path = offers_dir / cfg.outputs.offers_json_filename
    pmap_path = offers_dir / "period_map.csv"
    mparams_path = offers_dir / "market_params.json"
    summary_path = reports_dir / "run_summary.json"

    offers_df.to_csv(csv_path, index=False, lineterminator="\n")
    write_json(offers_json, json_path)
    period_map_df.to_csv(pmap_path, index=False, lineterminator="\n")
    write_json(market_params, mparams_path)

    # Load cleaning/audit metadata if present for run_summary
    if cleaning_summary is None:
        cs_path = cfg.processed_dir / "cleaning_summary.json"
        if cs_path.is_file():
            cleaning_summary = read_json(cs_path)
    if audit_report is None:
        ar_path = cfg.reports_dir / "data_audit.json"
        if ar_path.is_file():
            audit_report = read_json(ar_path)

    filter_counts = (
        cleaning_summary.get("filter_funnel", {}) if isinstance(cleaning_summary, dict) else {}
    )
    if is_synthetic is None:
        n_raw = None
        if isinstance(audit_report, dict):
            n_raw = audit_report.get("n_customers")
        elif "total_customers_in_file" in filter_counts:
            n_raw = filter_counts["total_customers_in_file"]
        # Real Ausgrid half-hourly dataset has exactly 300 solar homes
        is_synthetic = bool(n_raw is not None and int(n_raw) != 300)

    sell_df = offers_df[offers_df["side"] == "sell"]
    buy_df = offers_df[offers_df["side"] == "buy"]

    run_summary = {
        "config_hash": cfg.config_hash,
        "random_seed": int(cfg.simulation.random_seed),
        "is_synthetic_data": bool(is_synthetic),
        "data_source_label": "synthetic_fixture" if is_synthetic else "real_ausgrid",
        "window": market_params["window"],
        "counts": {
            "customers_per_filter_stage": filter_counts,
            "households_total": int(len(manifest_df)),
            "households_solar": int(manifest_df["has_solar"].sum()),
            "households_non_solar": int((~manifest_df["has_solar"]).sum()),
            "periods": n_periods,
            "offers_total": int(len(offers_df)),
            "offers_sell": int(len(sell_df)),
            "offers_buy": int(len(buy_df)),
        },
        "total_energy_offered_kwh": {
            "sell_kwh": round(float(sell_df["quantity_wh"].sum()) / WH_PER_KWH, 3),
            "buy_kwh": round(float(buy_df["quantity_wh"].sum()) / WH_PER_KWH, 3),
        },
        "pricing": {
            "pricing_mechanism": market_params["pricing_mechanism"],
            "feed_in_tariff_int": fit_int,
            "retail_price_int": retail_int,
            "local_price_int": int(market_params["local_price_int"]),
            "price_unit": market_params["price_unit"],
        },
    }
    write_json(run_summary, summary_path)

    return {
        "offers_csv": csv_path,
        "offers_json": json_path,
        "period_map": pmap_path,
        "market_params": mparams_path,
        "run_summary": summary_path,
    }


def run_offers(
    cfg: PipelineConfig,
    net_df: pd.DataFrame | None = None,
    manifest_df: pd.DataFrame | None = None,
    *,
    is_synthetic: bool | None = None,
) -> dict[str, Any]:
    """Execute Stage 5 (Offer Generation & Export)."""
    if net_df is None:
        net_df = load_surplus_outputs(cfg)["net_kwh"]
    if manifest_df is None:
        manifest_df = load_neighbourhood_outputs(cfg)["manifest"]

    bundle = build_offers(net_df, manifest_df, cfg)
    paths = export_offers(bundle, manifest_df, cfg, is_synthetic=is_synthetic)

    logger.info(
        "Offers exported (%d offers total): %s",
        len(bundle["offers_df"]),
        paths["offers_csv"],
    )
    return {**bundle, "paths": paths}
