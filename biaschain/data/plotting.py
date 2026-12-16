"""Stage 4b: Publication-quality visualizations for neighbourhood solar energy profiles."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from biaschain.data.cleaning import load_cleaned_outputs
from biaschain.data.config import PipelineConfig
from biaschain.data.neighbourhood import load_neighbourhood_outputs
from biaschain.data.surplus import load_surplus_outputs
from biaschain.data.utils import ensure_dir, read_json

logger = logging.getLogger(__name__)


def apply_plot_style(style_name: str) -> None:
    """Apply configured matplotlib style with graceful fallback to default."""
    try:
        plt.style.use(style_name)
    except (OSError, ValueError) as exc:
        logger.warning("Matplotlib style %r unavailable (%s); falling back to 'default'.", style_name, exc)
        plt.style.use("default")


def _save_fig(fig: plt.Figure, name: str, cfg: PipelineConfig) -> Path:
    fig_dir = ensure_dir(cfg.figures_dir)
    out_path = fig_dir / f"{name}.{cfg.outputs.figure_format}"
    fig.savefig(out_path, dpi=cfg.outputs.figure_dpi, bbox_inches="tight")
    plt.close(fig)
    return out_path


def _time_of_day_labels(index: pd.DatetimeIndex) -> tuple[np.ndarray, list[str]]:
    """Return sorted unique time-of-day minutes and formatted HH:MM labels."""
    minutes = index.hour * 60 + index.minute
    unique_mins = np.sort(np.unique(minutes))
    labels = [f"{m // 60:02d}:{m % 60:02d}" for m in unique_mins]
    return unique_mins, labels


def plot_fig01_solar_capacity_distribution(
    customer_metadata: pd.DataFrame,
    manifest_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> Path:
    """Plot generator capacity (kWp) distribution of full pool vs selected solar households."""
    vis = cfg.visualization
    fig, ax = plt.subplots(figsize=vis.figsize_wide)

    all_caps = customer_metadata["generator_capacity_kwp"].astype(float)
    sel_caps = manifest_df.loc[manifest_df["has_solar"], "generator_capacity_kwp"].astype(float)

    bins = np.linspace(0.0, max(float(all_caps.max()), 1.0) * 1.05, 25)
    ax.hist(
        all_caps,
        bins=bins,
        density=True,
        alpha=0.45,
        color=vis.net_color,
        edgecolor="white",
        label=f"All Ausgrid customers (n={len(all_caps)})",
    )
    ax.hist(
        sel_caps,
        bins=bins,
        density=True,
        alpha=0.65,
        color=vis.solar_color,
        edgecolor="white",
        label=f"Selected solar households (n={len(sel_caps)})",
    )
    ax.axvline(all_caps.mean(), color=vis.net_color, linestyle="--", linewidth=1.8, label=f"Pool mean: {all_caps.mean():.2f} kWp")
    ax.axvline(sel_caps.mean(), color=vis.deficit_color, linestyle="-.", linewidth=1.8, label=f"Selected solar mean: {sel_caps.mean():.2f} kWp")

    ax.set_title("Solar System Capacity Distribution: Full Pool vs Selected Neighbourhood")
    ax.set_xlabel("Generator Capacity (kWp)")
    ax.set_ylabel("Probability Density")
    ax.legend()
    fig.tight_layout()
    return _save_fig(fig, "fig01_solar_capacity_distribution", cfg)


def plot_fig02_sample_household_profiles(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    net_df: pd.DataFrame,
    manifest_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> Path:
    """Plot 4 solar + 2 non-solar sample households over the first 3 days of the window."""
    vis = cfg.visualization
    solar_ids = manifest_df.loc[manifest_df["has_solar"], "household_id"].tolist()[:4]
    non_solar_ids = manifest_df.loc[~manifest_df["has_solar"], "household_id"].tolist()[:2]
    chosen_ids = solar_ids + non_solar_ids

    start_ts = consumption_df.index.min()
    end_ts = start_ts + pd.Timedelta(days=3)
    mask = consumption_df.index < end_ts

    n_panels = len(chosen_ids)
    n_cols = 2
    n_rows = int(np.ceil(n_panels / n_cols))
    fig, axes = plt.subplots(n_rows, n_cols, figsize=vis.figsize_tall, sharex=True, sharey=True)
    axes_flat = np.atleast_1d(axes).ravel()

    t_idx = consumption_df.index[mask]
    for ax, hh_id in zip(axes_flat, chosen_ids):
        cons = consumption_df.loc[mask, hh_id]
        gen = generation_df.loc[mask, hh_id]
        net = net_df.loc[mask, hh_id]

        ax.plot(t_idx, cons, color=vis.consumption_color, linewidth=1.3, label="Consumption")
        ax.plot(t_idx, gen, color=vis.solar_color, linewidth=1.3, label="Solar GG")
        ax.plot(t_idx, net, color=vis.net_color, linewidth=1.0, linestyle="--", alpha=0.85, label="Net (GG - Load)")
        ax.axhline(0.0, color="gray", linewidth=0.7, alpha=0.6)
        ax.set_title(f"Household {hh_id}")
        ax.set_ylabel(f"Energy ({cfg.energy.unit}/{cfg.slot_minutes}min)")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d-%b\n%H:%M"))

    for idx in range(len(chosen_ids), len(axes_flat)):
        axes_flat[idx].axis("off")

    handles, labels = axes_flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 0.98))
    fig.suptitle("Sample Household Energy Profiles (First 3 Days of Window)", y=1.02, fontsize=13)
    fig.tight_layout()
    return _save_fig(fig, "fig02_sample_household_profiles", cfg)


def plot_fig03_neighbourhood_day(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    surplus_df: pd.DataFrame,
    deficit_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> Path:
    """First neighbourhood plot: sunniest day total solar vs consumption with surplus/deficit."""
    vis = cfg.visualization
    daily_solar = generation_df.sum(axis=1).groupby(generation_df.index.date).sum()
    sunny_day = daily_solar.idxmax()

    day_mask = generation_df.index.date == sunny_day
    t_idx = generation_df.index[day_mask]
    tot_solar = generation_df.loc[day_mask].sum(axis=1)
    tot_cons = consumption_df.loc[day_mask].sum(axis=1)
    tot_surplus = surplus_df.loc[day_mask].sum(axis=1)
    tot_deficit = deficit_df.loc[day_mask].sum(axis=1)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=vis.figsize_tall, sharex=True, gridspec_kw={"height_ratios": [1.2, 1.0]})

    ax1.plot(t_idx, tot_solar, color=vis.solar_color, linewidth=2.2, label="Total Solar Generation")
    ax1.plot(t_idx, tot_cons, color=vis.consumption_color, linewidth=2.2, label="Total Consumption")
    ax1.fill_between(
        t_idx,
        tot_cons,
        tot_solar,
        where=(tot_solar >= tot_cons),
        color=vis.surplus_color,
        alpha=0.35,
        interpolate=True,
        label="Aggregate Net Excess",
    )
    ax1.fill_between(
        t_idx,
        tot_cons,
        tot_solar,
        where=(tot_solar < tot_cons),
        color=vis.deficit_color,
        alpha=0.25,
        interpolate=True,
        label="Aggregate Net Shortfall",
    )
    ax1.set_title(
        f"Neighbourhood Energy Profile on Sunniest Day ({sunny_day.isoformat()}, "
        f"rule: max daily total GG = {daily_solar.loc[sunny_day]:.1f} kWh)"
    )
    ax1.set_ylabel(f"Aggregate Energy ({cfg.energy.unit}/{cfg.slot_minutes}min)")
    ax1.legend(loc="upper right")

    ax2.fill_between(t_idx, 0.0, tot_surplus, color=vis.surplus_color, alpha=0.65, label="Summed Sellers' Surplus")
    ax2.fill_between(t_idx, 0.0, -tot_deficit, color=vis.deficit_color, alpha=0.55, label="Summed Buyers' Deficit (-)")
    ax2.axhline(0.0, color=vis.net_color, linewidth=1.0)
    ax2.set_title("Peer-to-Peer Tradable Surplus vs Buyer Deficit per Slot")
    ax2.set_xlabel("Time of Day")
    ax2.set_ylabel(f"Energy ({cfg.energy.unit}/{cfg.slot_minutes}min)")
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax2.legend(loc="upper right")

    fig.tight_layout()
    return _save_fig(fig, "fig03_neighbourhood_day", cfg)


def plot_fig04_average_daily_profile(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    net_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> Path:
    """Mean neighbourhood profile by time of day across window with interquartile band."""
    vis = cfg.visualization
    tot_solar = generation_df.sum(axis=1)
    tot_cons = consumption_df.sum(axis=1)
    tot_net = net_df.sum(axis=1)

    tod_mins = generation_df.index.hour * 60 + generation_df.index.minute
    unique_mins, labels = _time_of_day_labels(generation_df.index)
    x = np.arange(len(unique_mins))

    def _stats(series: pd.Series) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        grp = series.groupby(tod_mins)
        mean = grp.mean().reindex(unique_mins).to_numpy()
        q25 = grp.quantile(0.25).reindex(unique_mins).to_numpy()
        q75 = grp.quantile(0.75).reindex(unique_mins).to_numpy()
        return mean, q25, q75

    s_mean, s_q25, s_q75 = _stats(tot_solar)
    c_mean, c_q25, c_q75 = _stats(tot_cons)
    n_mean, n_q25, n_q75 = _stats(tot_net)

    fig, ax = plt.subplots(figsize=vis.figsize_wide)
    ax.plot(x, s_mean, color=vis.solar_color, linewidth=2.2, label="Mean Solar Generation")
    ax.fill_between(x, s_q25, s_q75, color=vis.solar_color, alpha=0.2, label="Solar IQR (25th-75th)")

    ax.plot(x, c_mean, color=vis.consumption_color, linewidth=2.2, label="Mean Consumption")
    ax.fill_between(x, c_q25, c_q75, color=vis.consumption_color, alpha=0.2, label="Consumption IQR (25th-75th)")

    ax.plot(x, n_mean, color=vis.net_color, linewidth=1.8, linestyle="--", label="Mean Aggregate Net")
    ax.fill_between(x, n_q25, n_q75, color=vis.net_color, alpha=0.12)
    ax.axhline(0.0, color="gray", linewidth=0.8)

    step = max(1, len(x) // 12)
    ax.set_xticks(x[::step])
    ax.set_xticklabels(labels[::step])
    ax.set_title("Average Neighbourhood Daily Profile Across Window (Mean & IQR)")
    ax.set_xlabel("Time of Day (Slot Start)")
    ax.set_ylabel(f"Neighbourhood Energy ({cfg.energy.unit}/{cfg.slot_minutes}min)")
    ax.legend(ncol=2)
    fig.tight_layout()
    return _save_fig(fig, "fig04_average_daily_profile", cfg)


def plot_fig05_surplus_heatmap(
    net_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> Path:
    """Heatmap of households (rows) x time of day (cols) showing mean net energy."""
    vis = cfg.visualization
    tod_mins = net_df.index.hour * 60 + net_df.index.minute
    unique_mins, labels = _time_of_day_labels(net_df.index)

    mean_by_tod = net_df.groupby(tod_mins).mean().reindex(unique_mins).T  # households x tod
    vmax = float(np.nanmax(np.abs(mean_by_tod.to_numpy()))) or 1.0

    fig, ax = plt.subplots(figsize=vis.figsize_tall)
    im = ax.imshow(
        mean_by_tod.to_numpy(),
        aspect="auto",
        cmap="RdYlGn",
        vmin=-vmax,
        vmax=vmax,
        interpolation="nearest",
    )
    cbar = fig.colorbar(im, ax=ax, pad=0.02)
    cbar.set_label(f"Mean Net Energy ({cfg.energy.unit}/{cfg.slot_minutes}min)")

    step_x = max(1, len(labels) // 12)
    ax.set_xticks(np.arange(0, len(labels), step_x))
    ax.set_xticklabels(labels[::step_x], rotation=45, ha="right")

    hh_names = list(mean_by_tod.index)
    step_y = max(1, len(hh_names) // 25)
    ax.set_yticks(np.arange(0, len(hh_names), step_y))
    ax.set_yticklabels(hh_names[::step_y], fontsize=8)

    ax.set_title("Mean Net Energy Heatmap (Households x Time of Day)")
    ax.set_xlabel("Time of Day (Slot Start)")
    ax.set_ylabel("Household ID (SOL = Solar, NSL = Non-Solar)")
    fig.tight_layout()
    return _save_fig(fig, "fig05_surplus_heatmap", cfg)


def plot_fig06_daily_energy_balance(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    surplus_df: pd.DataFrame,
    deficit_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> Path:
    """Daily totals: solar generation, consumption, summed surplus, and summed deficit."""
    vis = cfg.visualization
    dates = pd.Index(sorted(np.unique(consumption_df.index.date)))

    daily_gen = generation_df.sum(axis=1).groupby(generation_df.index.date).sum().reindex(dates)
    daily_cons = consumption_df.sum(axis=1).groupby(consumption_df.index.date).sum().reindex(dates)
    daily_surplus = surplus_df.sum(axis=1).groupby(surplus_df.index.date).sum().reindex(dates)
    daily_deficit = deficit_df.sum(axis=1).groupby(deficit_df.index.date).sum().reindex(dates)

    x = np.arange(len(dates))
    width = 0.2

    fig, ax = plt.subplots(figsize=vis.figsize_wide)
    ax.bar(x - 1.5 * width, daily_gen.values, width=width, color=vis.solar_color, label="Total Solar GG")
    ax.bar(x - 0.5 * width, daily_cons.values, width=width, color=vis.consumption_color, label="Total Consumption")
    ax.bar(x + 0.5 * width, daily_surplus.values, width=width, color=vis.surplus_color, label="Summed Surplus (Sellable)")
    ax.bar(x + 1.5 * width, daily_deficit.values, width=width, color=vis.deficit_color, label="Summed Deficit (Needed)")

    step = max(1, len(dates) // 15)
    ax.set_xticks(x[::step])
    ax.set_xticklabels([d.strftime("%d-%b") for d in dates[::step]], rotation=45, ha="right")
    ax.set_title("Daily Neighbourhood Energy Balance Across Window")
    ax.set_xlabel("Date")
    ax.set_ylabel(f"Daily Energy ({cfg.energy.unit}/day)")
    ax.legend(ncol=4, loc="upper right")
    fig.tight_layout()
    return _save_fig(fig, "fig06_daily_energy_balance", cfg)


def plot_fig07_supply_demand_by_time_of_day(
    surplus_df: pd.DataFrame,
    deficit_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> Path:
    """Mean sellable surplus vs buyer deficit by time of day, highlighting P2P matchable overlap."""
    vis = cfg.visualization
    tod_mins = surplus_df.index.hour * 60 + surplus_df.index.minute
    unique_mins, labels = _time_of_day_labels(surplus_df.index)
    x = np.arange(len(unique_mins))

    mean_supply = surplus_df.sum(axis=1).groupby(tod_mins).mean().reindex(unique_mins).to_numpy()
    mean_demand = deficit_df.sum(axis=1).groupby(tod_mins).mean().reindex(unique_mins).to_numpy()
    matchable = np.minimum(mean_supply, mean_demand)

    fig, ax = plt.subplots(figsize=vis.figsize_wide)
    ax.plot(x, mean_supply, color=vis.surplus_color, linewidth=2.4, label="Mean Sellable Supply (Surplus)")
    ax.plot(x, mean_demand, color=vis.deficit_color, linewidth=2.4, label="Mean Buyer Demand (Deficit)")
    ax.fill_between(
        x,
        0.0,
        matchable,
        color=vis.net_color,
        alpha=0.22,
        label="Potential Local P2P Matched Energy",
    )

    step = max(1, len(x) // 12)
    ax.set_xticks(x[::step])
    ax.set_xticklabels(labels[::step])
    ax.set_title("Mean Sellable Supply vs Needed Demand by Time of Day")
    ax.set_xlabel("Time of Day (Slot Start)")
    ax.set_ylabel(f"Mean Neighbourhood Energy ({cfg.energy.unit}/{cfg.slot_minutes}min)")
    ax.legend()
    fig.tight_layout()
    return _save_fig(fig, "fig07_supply_demand_by_time_of_day", cfg)


def plot_fig08_data_quality_summary(
    audit_report: dict[str, Any] | None,
    cleaning_summary: dict[str, Any],
    manifest_df: pd.DataFrame,
    cfg: PipelineConfig,
) -> Path:
    """Summarize customer filtering funnel, quality flags, and monthly peak GG hour."""
    vis = cfg.visualization
    fig, axes = plt.subplots(1, 3, figsize=vis.figsize_wide)

    # Panel 1: Customer filter funnel
    funnel = cleaning_summary.get("filter_funnel", {})
    stage_labels = [
        "In File",
        "In Window",
        "After NA Policy",
        "No NaN",
        "GG > 0",
        "Neighbourhood",
    ]
    stage_vals = [
        int(funnel.get("total_customers_in_file", 0)),
        int(funnel.get("customers_in_window", 0)),
        int(funnel.get("after_na_policy", 0)),
        int(funnel.get("after_no_nan_completeness", 0)),
        int(funnel.get("after_nonzero_gg", 0)),
        int(len(manifest_df)),
    ]
    y_pos = np.arange(len(stage_labels))
    axes[0].barh(y_pos, stage_vals, color=vis.consumption_color, alpha=0.85)
    axes[0].set_yticks(y_pos)
    axes[0].set_yticklabels(stage_labels)
    axes[0].invert_yaxis()
    for y, val in zip(y_pos, stage_vals):
        axes[0].text(val + max(stage_vals, default=1) * 0.02, y, str(val), va="center", fontsize=9)
    axes[0].set_xlim(0, max(stage_vals, default=1) * 1.18)
    axes[0].set_title("Customer Filtering Funnel")
    axes[0].set_xlabel("Customers")

    # Panel 2: Quality & plausibility flags
    pf_win = cleaning_summary.get("plausibility_flags_in_window", {})
    na_rows = int(audit_report.get("na_quality_rows", 0)) if audit_report else 0
    flag_labels = [
        "NA Quality Rows (file)",
        "NA Custs (window)",
        "Cons < Min (win)",
        "Cons > Max (win)",
        "Solar > Max (win)",
    ]
    flag_vals = [
        na_rows,
        int(funnel.get("customers_with_na_in_window", 0)),
        int(pf_win.get("consumption_below_min_slots", 0)),
        int(pf_win.get("consumption_above_max_slots", 0)),
        int(pf_win.get("solar_above_max_slots", 0)),
    ]
    x_pos = np.arange(len(flag_labels))
    axes[1].bar(x_pos, flag_vals, color=vis.deficit_color, alpha=0.8)
    axes[1].set_xticks(x_pos)
    axes[1].set_xticklabels(flag_labels, rotation=30, ha="right", fontsize=8)
    for x, val in zip(x_pos, flag_vals):
        axes[1].text(x, val + max(flag_vals, default=1) * 0.02, str(val), ha="center", fontsize=8)
    axes[1].set_ylim(0, max(max(flag_vals, default=1) * 1.18, 1))
    axes[1].set_title("Data Quality & Plausibility Flags")
    axes[1].set_ylabel("Count")

    # Panel 3: Peak GG hour by month (DST check)
    peak_recs = audit_report.get("peak_gg_hour_by_month", []) if audit_report else []
    if peak_recs:
        months = [r["year_month"] for r in peak_recs]
        hours = [r["peak_hour_decimal"] for r in peak_recs]
        axes[2].plot(range(len(months)), hours, marker="o", color=vis.solar_color, linewidth=2.0)
        axes[2].set_xticks(range(len(months)))
        axes[2].set_xticklabels(months, rotation=45, ha="right", fontsize=8)
        axes[2].set_ylim(9.0, 15.0)
        axes[2].set_ylabel("Hour of Day (Local Time)")
    else:
        axes[2].text(0.5, 0.5, "No audit peak-GG data", ha="center", va="center", transform=axes[2].transAxes)
    axes[2].set_title("Peak Mean GG Hour by Month (DST Check)")

    fig.suptitle("Data Quality & Audit Summary", fontsize=13)
    fig.tight_layout()
    return _save_fig(fig, "fig08_data_quality_summary", cfg)


def run_all_plots(
    cfg: PipelineConfig,
    *,
    cleaned: dict[str, Any] | None = None,
    nb: dict[str, Any] | None = None,
    surplus_bundle: dict[str, pd.DataFrame] | None = None,
    audit_report: dict[str, Any] | None = None,
) -> list[Path]:
    """Generate and save all 8 figures in cfg.figures_dir."""
    apply_plot_style(cfg.visualization.style)

    if cleaned is None:
        cleaned = load_cleaned_outputs(cfg)
    if nb is None:
        nb = load_neighbourhood_outputs(cfg)
    if surplus_bundle is None:
        surplus_bundle = load_surplus_outputs(cfg)
    if audit_report is None:
        audit_path = cfg.reports_dir / "data_audit.json"
        if audit_path.is_file():
            audit_report = read_json(audit_path)

    cons_df = nb["consumption_kwh"]
    gen_df = nb["generation_kwh"]
    manifest_df = nb["manifest"]
    net_df = surplus_bundle["net_kwh"]
    surplus_df = surplus_bundle["surplus_kwh"]
    deficit_df = surplus_bundle["deficit_kwh"]

    paths = [
        plot_fig01_solar_capacity_distribution(cleaned["customer_metadata"], manifest_df, cfg),
        plot_fig02_sample_household_profiles(cons_df, gen_df, net_df, manifest_df, cfg),
        plot_fig03_neighbourhood_day(cons_df, gen_df, surplus_df, deficit_df, cfg),
        plot_fig04_average_daily_profile(cons_df, gen_df, net_df, cfg),
        plot_fig05_surplus_heatmap(net_df, cfg),
        plot_fig06_daily_energy_balance(cons_df, gen_df, surplus_df, deficit_df, cfg),
        plot_fig07_supply_demand_by_time_of_day(surplus_df, deficit_df, cfg),
        plot_fig08_data_quality_summary(audit_report, cleaned["summary"], manifest_df, cfg),
    ]
    logger.info("Generated %d figures in %s.", len(paths), cfg.figures_dir)
    return paths
