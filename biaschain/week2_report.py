"""Week 2 demo report & chart generator: Local vs Grid energy and Gas cost metrics."""

from __future__ import annotations

import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RESULTS_CSV = PROJECT_ROOT / "docs" / "semaines" / "artifacts" / "week-2" / "market_day_2012-12-01_grid.csv"
DEFAULT_FIGURES = (
    PROJECT_ROOT / "docs" / "semaines" / "figures" / "local-vs-grid-energy.png",
    PROJECT_ROOT / "data" / "outputs" / "figures" / "fig09_local_vs_grid_energy.png",
)
DEFAULT_SUMMARY_JSON = PROJECT_ROOT / "outputs" / "week2_demo_metrics.json"


def summarize_and_plot_market_day(
    results_csv: Path = DEFAULT_RESULTS_CSV,
    figure_paths: tuple[Path, ...] = DEFAULT_FIGURES,
    summary_json: Path = DEFAULT_SUMMARY_JSON,
) -> dict:
    """Compute Week 2 energy/gas metrics and save the local-vs-grid energy chart."""
    with results_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"No rows found in {results_csv}")

    periods = [int(r["period"]) for r in rows]
    labels = [r["slot_start"][11:16] for r in rows]
    local_kwh = np.array([int(r["local_wh"]) / 1000.0 for r in rows])
    grid_import_kwh = np.array([int(r["grid_import_wh"]) / 1000.0 for r in rows])
    grid_export_kwh = np.array([int(r["grid_export_wh"]) / 1000.0 for r in rows])
    demand_kwh = np.array([int(r["demand_wh"]) / 1000.0 for r in rows])
    supply_kwh = np.array([int(r["supply_wh"]) / 1000.0 for r in rows])
    gas_used = np.array([int(r["gas_used"]) for r in rows])
    fee_wei = [int(r["fee_wei"]) for r in rows]
    trade_counts = [int(r["trade_count"]) for r in rows]
    offer_counts = [int(r["offer_count"]) for r in rows]

    total_local_kwh = float(local_kwh.sum())
    total_import_kwh = float(grid_import_kwh.sum())
    total_export_kwh = float(grid_export_kwh.sum())
    total_demand_kwh = float(demand_kwh.sum())
    total_supply_kwh = float(supply_kwh.sum())
    total_gas = int(gas_used.sum())
    total_fee_eth = float(Decimal(sum(fee_wei)) / Decimal(10**18))
    total_trades = int(sum(trade_counts))
    total_offers = int(sum(offer_counts))

    gas_per_local_kwh = (total_gas / total_local_kwh) if total_local_kwh > 0 else None
    eth_per_local_kwh = (total_fee_eth / total_local_kwh) if total_local_kwh > 0 else None

    try:
        source_csv_str = results_csv.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        source_csv_str = results_csv.name

    metrics = {
        "source_csv": source_csv_str,
        "n_periods": len(rows),
        "offers_total": total_offers,
        "trades_total": total_trades,
        "energy_kwh": {
            "demand_total": round(total_demand_kwh, 3),
            "supply_total": round(total_supply_kwh, 3),
            "local_traded": round(total_local_kwh, 3),
            "grid_import": round(total_import_kwh, 3),
            "grid_export": round(total_export_kwh, 3),
            "local_share_of_demand_pct": round(100.0 * total_local_kwh / total_demand_kwh, 2)
            if total_demand_kwh > 0
            else 0.0,
            "local_share_of_surplus_pct": round(100.0 * total_local_kwh / total_supply_kwh, 2)
            if total_supply_kwh > 0
            else 0.0,
        },
        "gas_and_fees": {
            "total_gas_day": total_gas,
            "total_fee_eth_day": round(total_fee_eth, 6),
            "gas_per_local_kwh": round(gas_per_local_kwh, 2) if gas_per_local_kwh is not None else None,
            "eth_per_local_kwh": round(eth_per_local_kwh, 6) if eth_per_local_kwh is not None else None,
            "mean_gas_per_period": round(total_gas / len(rows), 1),
        },
    }

    # --- Plot: 2-panel Week 2 Demo Figure ------------------------------------
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(14, 8), sharex=True, gridspec_kw={"height_ratios": [2.2, 1]})

    x = np.arange(len(periods))
    ax1.bar(x, local_kwh, width=0.8, color="#2A9D8F", label=f"Local P2P Traded ({total_local_kwh:.2f} kWh)")
    ax1.bar(
        x,
        grid_import_kwh,
        bottom=local_kwh,
        width=0.8,
        color="#E76F51",
        alpha=0.85,
        label=f"Grid Import ({total_import_kwh:.2f} kWh)",
    )
    if total_export_kwh > 0:
        ax1.bar(
            x,
            -grid_export_kwh,
            width=0.8,
            color="#E9C46A",
            label=f"Grid Export ({total_export_kwh:.2f} kWh)",
        )
    ax1.axhline(0, color="black", linewidth=0.8)
    ax1.set_ylabel("Energy (kWh / 30 min)")
    ax1.set_title(
        f"BiasChain Week 2 Market Day (2012-12-01): Local P2P vs Grid Energy\n"
        f"{total_trades} P2P trades | {total_local_kwh:.3f} kWh local "
        f"({metrics['energy_kwh']['local_share_of_surplus_pct']:.1f}% of solar surplus) | "
        f"Gas: {total_gas:,} ({total_fee_eth:.6f} test ETH)"
    )
    ax1.legend(loc="upper left")
    ax1.grid(axis="y", alpha=0.35)

    # Panel 2: Gas used per 30-min period
    ax2.plot(x, gas_used / 1e6, color="#264653", linewidth=1.8, marker="o", markersize=3, label="Gas used per period")
    ax2.set_ylabel("Gas (Millions)")
    ax2.set_xlabel("Time of Day (30-min Slot Start)")
    gas_str = f"{gas_per_local_kwh:,.0f} gas/kWh" if gas_per_local_kwh else "N/A"
    eth_str = f"{eth_per_local_kwh:.6f} ETH/kWh" if eth_per_local_kwh else "N/A"
    ax2.legend(title=f"Daily total: {total_gas:,} gas | {gas_str} | {eth_str}", loc="upper left")
    ax2.grid(alpha=0.35)

    tick_step = 4  # Every 2 hours
    ax2.set_xticks(x[::tick_step])
    ax2.set_xticklabels(labels[::tick_step], rotation=45, ha="right")

    fig.tight_layout()
    for out_path in figure_paths:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

    summary_json.parent.mkdir(parents=True, exist_ok=True)
    summary_json.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate Week 2 local-vs-grid demo chart and gas metrics.")
    parser.add_argument("--results-csv", type=Path, default=DEFAULT_RESULTS_CSV)
    args = parser.parse_args()
    m = summarize_and_plot_market_day(args.results_csv)
    print(json.dumps(m, indent=2))
