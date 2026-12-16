"""Stage 1: Data audit, quality metrics, and official Ausgrid benchmark validation."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from biaschain.data.ausgrid_loader import load_ausgrid_csv
from biaschain.data.config import PipelineConfig
from biaschain.data.utils import NATIVE_SLOT_MINUTES, SLOT_LABELS, ensure_dir, write_json

logger = logging.getLogger(__name__)

# Official Ausgrid 2012-2013 benchmark summary statistics (whole-year, 300 customers;
# Ratnam et al. 2017 / Ausgrid Solar Home Electricity Data notes).
OFFICIAL_2012_2013_BENCHMARKS: dict[str, float] = {
    "annual_consumption_mean_kwh": 6387.0,
    "annual_consumption_median_kwh": 5862.0,
    "annual_gg_mean_kwh": 2181.0,
    "annual_gg_median_kwh": 1814.0,
    "generator_capacity_mean_kwp": 1.68,
    "generator_capacity_median_kwp": 1.50,
}
BENCHMARK_FLAG_THRESHOLD_PCT: float = 5.0


def _pct_diff(computed: float, official: float) -> float:
    if official == 0:
        return 0.0
    return ((computed - official) / official) * 100.0


def _series_distribution(s: pd.Series) -> dict[str, float]:
    return {
        "count": int(s.count()),
        "min": float(s.min()),
        "q25": float(s.quantile(0.25)),
        "median": float(s.median()),
        "mean": float(s.mean()),
        "q75": float(s.quantile(0.75)),
        "max": float(s.max()),
        "std": float(s.std(ddof=1)) if len(s) > 1 else 0.0,
    }


def compute_peak_gg_hour_by_month(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Compute the half-hour slot with maximum mean GG for each calendar month."""
    gg = df[df["category"] == "GG"].copy()
    if gg.empty:
        return []

    gg["year_month"] = gg["date"].dt.strftime("%Y-%m")
    slot_cols = list(SLOT_LABELS)
    grouped = gg.groupby("year_month", sort=True)[slot_cols].mean()

    records: list[dict[str, Any]] = []
    for ym, row in grouped.iterrows():
        best_col = str(row.idxmax())
        slot_idx = slot_cols.index(best_col)
        start_minutes = slot_idx * NATIVE_SLOT_MINUTES
        start_hh = start_minutes // 60
        start_mm = start_minutes % 60
        records.append(
            {
                "year_month": str(ym),
                "peak_slot_start": f"{start_hh:02d}:{start_mm:02d}",
                "peak_slot_end_label": best_col,
                "peak_hour_decimal": round(start_minutes / 60.0, 2),
                "mean_gg_kwh": round(float(row[best_col]), 4),
            }
        )
    return records


def compute_official_validation(
    df: pd.DataFrame,
    row_totals: pd.Series,
    customer_cap: pd.Series,
) -> list[dict[str, Any]]:
    """Compare computed annual per-customer metrics (GC-only and GC+CL) to Ausgrid benchmarks."""
    all_customers = pd.Index(sorted(df["customer"].unique()), name="customer")

    tmp = pd.DataFrame(
        {
            "customer": df["customer"].values,
            "category": df["category"].values,
            "row_kwh": row_totals.values,
        }
    )
    by_cust_cat = tmp.groupby(["customer", "category"])["row_kwh"].sum().unstack(fill_value=0.0)
    by_cust_cat = by_cust_cat.reindex(all_customers, fill_value=0.0)

    gc_annual = by_cust_cat["GC"] if "GC" in by_cust_cat else pd.Series(0.0, index=all_customers)
    cl_annual = by_cust_cat["CL"] if "CL" in by_cust_cat else pd.Series(0.0, index=all_customers)
    gc_cl_annual = gc_annual + cl_annual
    gg_annual = by_cust_cat["GG"] if "GG" in by_cust_cat else pd.Series(0.0, index=all_customers)

    comparisons = [
        ("Annual consumption mean (kWh) — GC only", float(gc_annual.mean()), OFFICIAL_2012_2013_BENCHMARKS["annual_consumption_mean_kwh"]),
        ("Annual consumption median (kWh) — GC only", float(gc_annual.median()), OFFICIAL_2012_2013_BENCHMARKS["annual_consumption_median_kwh"]),
        ("Annual consumption mean (kWh) — GC + CL", float(gc_cl_annual.mean()), OFFICIAL_2012_2013_BENCHMARKS["annual_consumption_mean_kwh"]),
        ("Annual consumption median (kWh) — GC + CL", float(gc_cl_annual.median()), OFFICIAL_2012_2013_BENCHMARKS["annual_consumption_median_kwh"]),
        ("Annual gross generation mean (kWh) — GG", float(gg_annual.mean()), OFFICIAL_2012_2013_BENCHMARKS["annual_gg_mean_kwh"]),
        ("Annual gross generation median (kWh) — GG", float(gg_annual.median()), OFFICIAL_2012_2013_BENCHMARKS["annual_gg_median_kwh"]),
        ("Generator capacity mean (kWp)", float(customer_cap.mean()), OFFICIAL_2012_2013_BENCHMARKS["generator_capacity_mean_kwp"]),
        ("Generator capacity median (kWp)", float(customer_cap.median()), OFFICIAL_2012_2013_BENCHMARKS["generator_capacity_median_kwp"]),
    ]

    rows: list[dict[str, Any]] = []
    for label, computed, official in comparisons:
        pct = _pct_diff(computed, official)
        flagged = abs(pct) > BENCHMARK_FLAG_THRESHOLD_PCT
        if flagged:
            logger.warning(
                "Benchmark check flagged (>%.1f%%): %s computed=%.3f vs official=%.3f (%.2f%%)",
                BENCHMARK_FLAG_THRESHOLD_PCT,
                label,
                computed,
                official,
                pct,
            )
        rows.append(
            {
                "metric": label,
                "computed": round(computed, 4),
                "official_2012_2013": official,
                "pct_diff": round(pct, 2),
                "flagged_gt_5pct": flagged,
            }
        )
    return rows


def audit_ausgrid_data(
    df: pd.DataFrame,
    file_info: dict[str, Any],
    cfg: PipelineConfig,
) -> dict[str, Any]:
    """Run full data quality audit on a loaded Ausgrid dataframe."""
    slot_cols = list(SLOT_LABELS)
    slot_vals = df[slot_cols]
    row_totals = slot_vals.sum(axis=1)

    n_customers = int(df["customer"].nunique())
    cl_customers = sorted(int(c) for c in df.loc[df["category"] == "CL", "customer"].unique())

    na_mask = df["row_quality"] == "NA"
    na_rows_df = df.loc[na_mask]
    na_affected_customers = sorted(int(c) for c in na_rows_df["customer"].unique())
    na_by_cat = {str(k): int(v) for k, v in na_rows_df["category"].value_counts().items()}

    # One generator capacity per customer (verify consistency across rows)
    cap_nunique_per_cust = df.groupby("customer")["generator_capacity_kwp"].nunique()
    inconsistent_cap_customers = sorted(
        int(c) for c in cap_nunique_per_cust[cap_nunique_per_cust > 1].index
    )
    customer_cap = df.groupby("customer")["generator_capacity_kwp"].first()

    # Negative and NaN counts per category
    nan_by_cat: dict[str, int] = {}
    neg_by_cat: dict[str, int] = {}
    for cat, grp in df.groupby("category"):
        vals = grp[slot_cols]
        nan_by_cat[str(cat)] = int(vals.isna().sum().sum())
        neg_by_cat[str(cat)] = int((vals < 0).sum().sum())

    # Plausibility checks (flag, do not drop)
    cons_df = df[df["category"].isin(["GC", "CL"])]
    cons_vals = cons_df[slot_cols]
    cons_below_min = cons_vals < cfg.energy.min_plausible_consumption_kwh
    cons_above_max = cons_vals > cfg.energy.max_plausible_consumption_kwh
    cons_below_min_count = int(cons_below_min.sum().sum())
    cons_above_max_count = int(cons_above_max.sum().sum())
    cons_above_max_customers = sorted(
        int(c) for c in cons_df.loc[cons_above_max.any(axis=1), "customer"].unique()
    )

    gg_df = df[df["category"] == "GG"]
    gg_vals = gg_df[slot_cols]
    solar_above_max = gg_vals > cfg.energy.max_plausible_solar_kwh
    solar_above_max_count = int(solar_above_max.sum().sum())
    solar_above_max_customers = sorted(
        int(c) for c in gg_df.loc[solar_above_max.any(axis=1), "customer"].unique()
    )

    validation_table = compute_official_validation(df, row_totals, customer_cap)
    peak_gg_by_month = compute_peak_gg_hour_by_month(df)

    date_min = df["date"].min()
    date_max = df["date"].max()

    audit_report: dict[str, Any] = {
        "source_file": file_info["csv_path"],
        "selected_year": cfg.simulation.selected_year,
        "has_title_line": file_info["has_title_line"],
        "header_field_count": file_info["header_field_count"],
        "field_count_distribution": file_info["field_count_distribution"],
        "row_count": int(len(df)),
        "n_customers": n_customers,
        "date_min": date_min.strftime("%Y-%m-%d"),
        "date_max": date_max.strftime("%Y-%m-%d"),
        "n_unique_dates": int(df["date"].nunique()),
        "rows_per_category": {str(k): int(v) for k, v in df["category"].value_counts().items()},
        "n_customers_with_cl": len(cl_customers),
        "na_quality_rows": int(na_mask.sum()),
        "na_quality_rows_by_category": na_by_cat,
        "na_quality_customers_count": len(na_affected_customers),
        "na_quality_customers": na_affected_customers,
        "generator_capacity_kwp_distribution": _series_distribution(customer_cap),
        "inconsistent_capacity_customers": inconsistent_cap_customers,
        "nan_count_total": int(sum(nan_by_cat.values())),
        "nan_count_by_category": nan_by_cat,
        "negative_count_total": int(sum(neg_by_cat.values())),
        "negative_count_by_category": neg_by_cat,
        "plausibility_flags": {
            "min_plausible_consumption_kwh": cfg.energy.min_plausible_consumption_kwh,
            "max_plausible_consumption_kwh": cfg.energy.max_plausible_consumption_kwh,
            "max_plausible_solar_kwh": cfg.energy.max_plausible_solar_kwh,
            "consumption_below_min_slots": cons_below_min_count,
            "consumption_above_max_slots": cons_above_max_count,
            "consumption_above_max_customers": cons_above_max_customers,
            "solar_above_max_slots": solar_above_max_count,
            "solar_above_max_customers": solar_above_max_customers,
        },
        "official_validation": validation_table,
        "peak_gg_hour_by_month": peak_gg_by_month,
    }
    return audit_report


def format_audit_markdown(audit: dict[str, Any], cfg: PipelineConfig) -> str:
    """Render the data audit dictionary as a readable Markdown report."""
    lines: list[str] = [
        "# Ausgrid Solar Home Data Audit Report",
        "",
        f"- **Source file:** `{Path(audit['source_file']).name}`",
        f"- **Selected year:** `{audit['selected_year']}`",
        f"- **Date range:** `{audit['date_min']}` to `{audit['date_max']}` ({audit['n_unique_dates']} unique dates)",
        f"- **Total data rows:** `{audit['row_count']:,}`",
        f"- **Unique customers:** `{audit['n_customers']}`",
        f"- **Customers with Controlled Load (CL):** `{audit['n_customers_with_cl']}`",
        f"- **Title line detected:** `{audit['has_title_line']}` (header fields: `{audit['header_field_count']}`)",
        f"- **Raw field-count distribution:** `{audit['field_count_distribution']}`",
        "",
        "## Rows by Category",
        "",
        "| Category | Row Count |",
        "| --- | ---: |",
    ]
    for cat, count in sorted(audit["rows_per_category"].items()):
        lines.append(f"| {cat} | {count:,} |")

    lines.extend(
        [
            "",
            "## Row Quality (`NA`) & Numeric Integrity",
            "",
            f"- **`Row Quality == 'NA'` rows:** `{audit['na_quality_rows']:,}` across `{audit['na_quality_customers_count']}` customer(s)",
            f"- **By category:** `{audit['na_quality_rows_by_category']}`",
            f"- **Total NaN slot values:** `{audit['nan_count_total']}` (`{audit['nan_count_by_category']}`)",
            f"- **Total negative slot values:** `{audit['negative_count_total']}` (`{audit['negative_count_by_category']}`)",
            "",
            "## Plausibility Flags (Flagged, Not Dropped)",
            "",
        ]
    )
    pf = audit["plausibility_flags"]
    lines.extend(
        [
            f"- Consumption `< {pf['min_plausible_consumption_kwh']} kWh/slot`: `{pf['consumption_below_min_slots']}` slots",
            f"- Consumption `> {pf['max_plausible_consumption_kwh']} kWh/slot`: `{pf['consumption_above_max_slots']}` slots ({len(pf['consumption_above_max_customers'])} customers)",
            f"- Solar GG `> {pf['max_plausible_solar_kwh']} kWh/slot`: `{pf['solar_above_max_slots']}` slots ({len(pf['solar_above_max_customers'])} customers)",
            "",
            "## Generator Capacity Distribution (kWp)",
            "",
            "| Statistic | Value |",
            "| --- | ---: |",
        ]
    )
    for k, v in audit["generator_capacity_kwp_distribution"].items():
        val_str = f"{v}" if isinstance(v, int) else f"{v:.4f}"
        lines.append(f"| {k} | {val_str} |")

    lines.extend(
        [
            "",
            "## Validation Against Official 2012-2013 Ausgrid Statistics",
            "",
            "| Metric | Computed | Official (2012-13) | Diff (%) | Flagged (>5%) |",
            "| --- | ---: | ---: | ---: | :---: |",
        ]
    )
    for row in audit["official_validation"]:
        flag = "YES" if row["flagged_gt_5pct"] else "no"
        lines.append(
            f"| {row['metric']} | {row['computed']:.2f} | {row['official_2012_2013']:.2f} | "
            f"{row['pct_diff']:+.2f}% | {flag} |"
        )

    lines.extend(
        [
            "",
            "## Peak Mean Gross Generation (GG) Slot by Month (DST Eyeball Check)",
            "",
            "| Month | Peak Slot Start | Ausgrid End Label | Mean GG (kWh/slot) |",
            "| --- | :---: | :---: | ---: |",
        ]
    )
    for rec in audit["peak_gg_hour_by_month"]:
        lines.append(
            f"| {rec['year_month']} | {rec['peak_slot_start']} | {rec['peak_slot_end_label']} | {rec['mean_gg_kwh']:.4f} |"
        )

    lines.append("")
    return "\n".join(lines)


def run_audit(
    cfg: PipelineConfig,
    raw_df: pd.DataFrame | None = None,
    file_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute Stage 1 (Audit) and write outputs/reports/data_audit.json and .md."""
    if raw_df is None or file_info is None:
        raw_df, file_info = load_ausgrid_csv(cfg.raw_csv_path)

    audit = audit_ausgrid_data(raw_df, file_info, cfg)
    reports_dir = ensure_dir(cfg.reports_dir)
    write_json(audit, reports_dir / "data_audit.json")
    (reports_dir / "data_audit.md").write_text(
        format_audit_markdown(audit, cfg), encoding="utf-8"
    )
    logger.info(
        "Audit complete: %d rows, %d customers, %d NA rows. Reports written to %s",
        audit["row_count"],
        audit["n_customers"],
        audit["na_quality_rows"],
        reports_dir,
    )
    return audit
