"""Synthetic Ausgrid CSV generator imitating the real file format for tests."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np

from src.utils import SLOT_LABELS, SLOTS_PER_DAY


def format_ausgrid_short_date(d: date) -> str:
    """Format date like '1-Jul-10' cross-platform (no leading zero on day)."""
    return f"{d.day}-{d.strftime('%b-%y')}"


def _solar_bell_curve(capacity_kwp: float, rng: np.random.Generator) -> np.ndarray:
    """Half-hourly kWh solar bell curve peaking around midday (slots 14..38)."""
    slots = np.arange(SLOTS_PER_DAY, dtype=np.float64)
    # Peak around slot 25 (12:30)
    bell = np.exp(-0.5 * ((slots - 25.0) / 5.2) ** 2)
    bell[(slots < 13) | (slots > 38)] = 0.0
    noise = rng.uniform(0.85, 1.05, size=SLOTS_PER_DAY)
    # 30-min kWh ~= capacity_kwp * 0.5 * efficiency * bell
    vals = capacity_kwp * 0.42 * bell * noise
    vals[(slots < 13) | (slots > 38)] = 0.0
    return np.round(vals, 3)


def _gc_profile(rng: np.random.Generator, scale: float) -> np.ndarray:
    """Half-hourly general consumption profile with morning & evening peaks."""
    slots = np.arange(SLOTS_PER_DAY, dtype=np.float64)
    base = 0.14
    morning = 0.35 * np.exp(-0.5 * ((slots - 15.0) / 2.5) ** 2)
    evening = 0.65 * np.exp(-0.5 * ((slots - 38.0) / 3.2) ** 2)
    vals = scale * (base + morning + evening) * rng.uniform(0.7, 1.3, size=SLOTS_PER_DAY)
    return np.round(np.maximum(vals, 0.01), 3)


def _cl_profile(rng: np.random.Generator) -> np.ndarray:
    """Half-hourly overnight controlled load profile."""
    vals = np.zeros(SLOTS_PER_DAY, dtype=np.float64)
    vals[0:7] = rng.choice([0.0, 1.2], size=7, p=[0.35, 0.65])
    vals[46:48] = rng.choice([0.0, 1.0], size=2, p=[0.4, 0.6])
    return np.round(vals, 3)


def make_fake_ausgrid_csv(
    output_path: Path,
    *,
    n_customers: int = 65,
    start_date: date = date(2012, 11, 29),
    n_days: int = 33,
    seed: int = 123,
    include_na_customers: tuple[int, ...] = (2, 5),
    zero_gg_customer: int | None = 3,
    incomplete_customer: int | None = 4,
) -> Path:
    """Write a synthetic Ausgrid CSV imitating the real format (53-col header + ragged 54th NA).

    Features imitated:
    - Line 1: title line (not starting with 'Customer')
    - Line 2: 53-field header (Customer, ..., 0:00)
    - Dates formatted like '1-Dec-12' (%d-%b-%y)
    - Rows in GC / (optional CL) / GG order per customer per day
    - Some customers without CL rows
    - Some rows with a 54th field 'NA' (ragged 54 fields under 53-field header)
    - Solar bell curve in GG
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)

    title_line = (
        '"2012-2013 Solar home electricity data - Synthetic test fixture (NOT real Ausgrid data)"'
        + "," * 52
    )
    header_fields = [
        "Customer",
        "Generator Capacity",
        "Postcode",
        "Consumption Category",
        "date",
        *SLOT_LABELS,
    ]
    assert len(header_fields) == 53

    lines: list[str] = [title_line, ",".join(header_fields)]
    na_set = set(include_na_customers)

    for cust_id in range(1, n_customers + 1):
        cap = round(float(rng.uniform(1.2, 4.5)), 2)
        postcode = int(2070 + (cust_id % 30))
        has_cl = (cust_id % 3) != 0  # ~1/3 customers have NO CL rows
        load_scale = float(rng.uniform(0.7, 1.5))

        for day_offset in range(n_days):
            cur_date = start_date + timedelta(days=day_offset)
            # Optional incomplete customer skips the middle day
            if incomplete_customer is not None and cust_id == incomplete_customer and day_offset == n_days // 2:
                continue

            date_str = format_ausgrid_short_date(cur_date)
            gc_vals = _gc_profile(rng, load_scale)
            gg_vals = (
                np.zeros(SLOTS_PER_DAY, dtype=np.float64)
                if (zero_gg_customer is not None and cust_id == zero_gg_customer)
                else _solar_bell_curve(cap, rng)
            )

            rows_today: list[tuple[str, np.ndarray]] = [("GC", gc_vals)]
            if has_cl:
                rows_today.append(("CL", _cl_profile(rng)))
            rows_today.append(("GG", gg_vals))

            for cat, arr in rows_today:
                base_fields = [
                    str(cust_id),
                    f"{cap:.2f}",
                    str(postcode),
                    cat,
                    date_str,
                    *(f"{v:.3f}" for v in arr),
                ]
                # Ragged 54th field 'NA' for designated customers on day 3
                if cust_id in na_set and day_offset == 3 and cat == "GC":
                    base_fields.append("NA")
                lines.append(",".join(base_fields))

    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


if __name__ == "__main__":
    default_out = Path("tests/fixtures/synthetic_ausgrid_sample.csv")
    make_fake_ausgrid_csv(default_out)
