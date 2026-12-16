"""Robust loader for Ausgrid Solar Home Electricity Data CSVs.

Handles the title line, 53- vs 54-field headers/rows without column shifting,
preserves 'NA' in Row Quality, validates date strings, and computes slot start
timestamps.
"""

from __future__ import annotations

import csv
import logging
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from biaschain.data.utils import NATIVE_SLOT_MINUTES, SLOT_LABELS, SLOTS_PER_DAY

logger = logging.getLogger(__name__)

META_COLUMNS: tuple[str, ...] = (
    "customer",
    "generator_capacity_kwp",
    "postcode",
    "category",
    "date",
)
RAW_COLUMNS: list[str] = [*META_COLUMNS, *SLOT_LABELS, "row_quality"]
EXPECTED_CATEGORIES: frozenset[str] = frozenset({"GC", "CL", "GG"})
DATE_FORMATS: tuple[str, ...] = ("%d-%b-%y", "%d/%m/%Y")


def inspect_csv_structure(csv_path: Path) -> dict[str, Any]:
    """Inspect title line, header line, and field-count distribution of an Ausgrid CSV."""
    if not csv_path.is_file():
        raise FileNotFoundError(
            f"Raw Ausgrid CSV not found at {csv_path}. "
            "Please download the Ausgrid 'Solar home electricity data' CSVs and place them "
            "in data/raw/ as described in README.md ('Data Download')."
        )

    field_counts: Counter[int] = Counter()
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        try:
            first_row = next(reader)
        except StopIteration as exc:
            raise ValueError(f"Ausgrid CSV is empty: {csv_path}") from exc

        first_cell = first_row[0].strip() if first_row else ""
        has_title_line = not first_cell.startswith("Customer")

        if has_title_line:
            try:
                header_row = next(reader)
            except StopIteration as exc:
                raise ValueError(f"Ausgrid CSV has title line but no header: {csv_path}") from exc
            skip_rows = 2
        else:
            header_row = first_row
            skip_rows = 1

        header_field_count = len(header_row)
        total_data_rows = 0
        for row in reader:
            if not row:
                continue
            field_counts[len(row)] += 1
            total_data_rows += 1

    return {
        "csv_path": str(csv_path),
        "has_title_line": has_title_line,
        "skip_rows": skip_rows,
        "header_field_count": header_field_count,
        "total_data_rows": total_data_rows,
        "field_count_distribution": {str(k): int(v) for k, v in sorted(field_counts.items())},
    }


def parse_ausgrid_dates(date_series: pd.Series) -> pd.Series:
    """Parse Ausgrid date strings ('1-Jul-10' or '1/07/2012') and assert 100% parse."""
    cleaned = date_series.astype(str).str.strip()
    if cleaned.eq("").any():
        raise ValueError("Found empty date strings in Ausgrid CSV.")

    for fmt in DATE_FORMATS:
        parsed = pd.to_datetime(cleaned, format=fmt, errors="coerce")
        if parsed.notna().all():
            return parsed

    # Identify failing examples for diagnostics
    best_parsed = pd.to_datetime(cleaned, format=DATE_FORMATS[0], errors="coerce")
    bad_mask = best_parsed.isna()
    samples = cleaned[bad_mask].head(5).tolist()
    raise ValueError(
        f"Failed to parse 100% of dates using formats {DATE_FORMATS}. "
        f"Sample unparseable values: {samples}"
    )


def slot_start_timestamps(dates: pd.Series) -> pd.DatetimeIndex:
    """Return all native 30-min slot start timestamps for unique sorted dates.

    Slot k (0..47) starts at `date + 30*k minutes`. Thus column '0:30' covers
    00:00-00:30 (start 00:00) and column '0:00' covers 23:30-24:00 (start 23:30)
    on the SAME date row.
    """
    unique_dates = pd.DatetimeIndex(pd.to_datetime(dates).dt.normalize().unique()).sort_values()
    offsets = pd.to_timedelta(np.arange(SLOTS_PER_DAY) * NATIVE_SLOT_MINUTES, unit="m")
    # Cartesian sum: each date followed by 48 half-hour slot starts
    stamps = (unique_dates.values[:, None] + offsets.values[None, :]).reshape(-1)
    return pd.DatetimeIndex(stamps)


def load_ausgrid_csv(csv_path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load an Ausgrid half-hourly CSV with explicit 54-column alignment.

    Returns (dataframe, file_info). Asserts 100% of dates parse and all 48 slot
    columns are numeric.
    """
    file_info = inspect_csv_structure(csv_path)
    skip_rows = int(file_info["skip_rows"])

    logger.info(
        "Loading Ausgrid CSV %s (has_title_line=%s, skiprows=%d, rows=%d)",
        csv_path.name,
        file_info["has_title_line"],
        skip_rows,
        file_info["total_data_rows"],
    )

    df = pd.read_csv(
        csv_path,
        header=None,
        names=RAW_COLUMNS,
        skiprows=skip_rows,
        index_col=False,
        keep_default_na=False,
        dtype={
            "postcode": str,
            "category": str,
            "date": str,
            "row_quality": str,
        },
    )

    # Normalize string metadata columns
    df["postcode"] = df["postcode"].str.strip()
    df["category"] = df["category"].str.strip()
    df["row_quality"] = df["row_quality"].str.strip()

    # Numeric metadata columns
    df["customer"] = pd.to_numeric(df["customer"], errors="raise").astype("int64")
    df["generator_capacity_kwp"] = pd.to_numeric(
        df["generator_capacity_kwp"], errors="raise"
    ).astype("float64")

    # Validate categories
    observed_cats = set(df["category"].unique())
    unexpected_cats = observed_cats - EXPECTED_CATEGORIES
    if unexpected_cats:
        raise ValueError(f"Unexpected Consumption Category values: {sorted(unexpected_cats)}")

    # Parse dates strictly
    df["date"] = parse_ausgrid_dates(df["date"])
    assert df["date"].notna().all(), "100% of dates must parse without NaT."

    # Convert all 48 slot columns to float64; fail loudly if any non-empty non-numeric value exists
    slot_cols = list(SLOT_LABELS)
    for col in slot_cols:
        raw_col = df[col]
        if raw_col.dtype == object:
            stripped = raw_col.str.strip()
            # Treat empty string / explicit NaN / NA in numeric slot cell as NaN, reject garbage
            na_mask = stripped.isin(["", "NA", "NaN", "nan", "NULL"])
            numeric_col = pd.to_numeric(stripped.where(~na_mask, np.nan), errors="coerce")
            bad_non_empty = (~na_mask) & numeric_col.isna()
            if bad_non_empty.any():
                sample = stripped[bad_non_empty].head(5).tolist()
                raise ValueError(
                    f"Non-numeric value(s) in slot column {col!r}: {sample}"
                )
            df[col] = numeric_col.astype("float64")
        else:
            df[col] = pd.to_numeric(raw_col, errors="raise").astype("float64")

        if not np.issubdtype(df[col].dtype, np.number):
            raise AssertionError(f"Slot column {col!r} is not numeric dtype: {df[col].dtype}")

    return df, file_info
