"""Version 1 bias-nudge comparison chart generator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def plot_bias_nudge_sweep(
    df: pd.DataFrame,
    *,
    output_path: Path,
    title: str,
    xlabel: str,
    nudge_label_off: str,
    nudge_label_on: str,
) -> Path:
    """Plot dial value vs participation rate and local trade (kWh), comparing nudge OFF vs ON.

    Aggregates across seeds using mean and interquartile range (25th-75th percentile).
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig, (ax_part, ax_trade) = plt.subplots(1, 2, figsize=(13, 5.2), constrained_layout=True)

    styles = [
        ("off", nudge_label_off, "#E76F51", "o", "-"),
        ("on", nudge_label_on, "#2A9D8F", "s", "--"),
    ]

    for state, label, color, marker, linestyle in styles:
        sub = df[df["nudge_state"] == state]
        if sub.empty:
            continue

        grouped = sub.groupby("dial_value", sort=True)
        xs = np.array([float(k) for k in grouped.groups.keys()])

        for ax, col, ylabel in (
            (ax_part, "participation_rate_pct", "Offer Participation Rate (%)"),
            (ax_trade, "local_traded_kwh", "Local P2P Traded Energy (kWh)"),
        ):
            means = grouped[col].mean().to_numpy()
            q25 = grouped[col].quantile(0.25).to_numpy()
            q75 = grouped[col].quantile(0.75).to_numpy()

            ax.plot(xs, means, color=color, marker=marker, linestyle=linestyle, linewidth=2.0, label=label)
            if len(sub) > len(xs):
                ax.fill_between(xs, q25, q75, color=color, alpha=0.18)

            ax.set_xlabel(xlabel)
            ax.set_ylabel(ylabel)
            ax.grid(alpha=0.3)

    ax_part.set_ylim(-3, 105)
    ax_part.set_title("Market Participation")
    ax_trade.set_title("Local P2P Energy Traded")
    ax_part.legend(loc="best", frameon=True)
    ax_trade.legend(loc="best", frameon=True)
    fig.suptitle(title, fontsize=13, fontweight="bold")

    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return output_path
