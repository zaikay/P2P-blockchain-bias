import argparse
import csv
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from tempfile import NamedTemporaryFile

from market_test_helpers import energy_totals, read_csv_rows
from test_run_market_day import load_day_periods
from test_submit_period_offers import (
    CREDITS_PER_AUD,
    load_household_ids,
    load_market_params,
    load_offers_by_period,
    to_credits_per_wh,
)


RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_MARKET_RESULTS = RESULTS_DIR / "market_day_2012-12-01_grid.csv"
DEFAULT_OUTPUT = RESULTS_DIR / "adaptive_grid_prices_2012-12-01.csv"


def average_offer_price(offers):
    # Une offre de 1 000 Wh compte plus dans la moyenne qu'une offre de 1 Wh.
    total_wh = sum(offer.quantity_wh for offer in offers)
    if total_wh == 0:
        return None
    return Fraction(sum(offer.price_per_wh * offer.quantity_wh for offer in offers), total_wh)


def adaptive_prices(previous_average, retail_price, feed_in_price):
    # En début de journée ou après une période sans offre, on reprend les prix fixes.
    if previous_average is None:
        return retail_price, feed_in_price
    reference_price = Fraction(retail_price + feed_in_price, 2)
    factor = previous_average / reference_price
    return max(1, round(retail_price * factor)), max(1, round(feed_in_price * factor))


def compare_grid_prices(market_results):
    fields = ("run_id", "period", "slot_start", "offer_count", "grid_enabled", "local_wh")
    market_rows = list(read_csv_rows(market_results, required_fields=fields))
    if len({row["run_id"] for row in market_rows}) != 1:
        raise ValueError("Expected one completed Anvil market day.")

    day = datetime.fromisoformat(market_rows[0]["slot_start"]).date()
    periods = load_day_periods(day)
    if [int(row["period"]) for row in market_rows] != list(periods):
        raise ValueError("Expected all 48 periods in chronological order.")

    params = load_market_params()
    scale = params["integer_price_scale"]
    retail_price = to_credits_per_wh(params["retail_price_int"], scale)
    feed_in_price = to_credits_per_wh(params["feed_in_tariff_int"], scale)
    offers_by_period = load_offers_by_period(periods, set(load_household_ids()), scale)

    results = []
    previous_average = None
    for market_row, (period, slot_start) in zip(market_rows, periods.items()):
        offers = offers_by_period[period].values()
        local_wh = int(market_row["local_wh"])
        if local_wh < 0:
            raise ValueError(f"Negative local trade quantity for period {period}.")
        fixed = energy_totals(offers, local_wh, True, retail_price, feed_in_price)
        if (
            market_row["slot_start"] != slot_start.isoformat(sep=" ")
            or market_row["grid_enabled"] != "True"
            or int(market_row["offer_count"]) != len(offers)
            or any(int(market_row[key]) != value for key, value in fixed.items())
        ):
            raise ValueError(f"The offers and saved Anvil results for period {period} do not match.")

        # Les offres de cette période servent à calculer le prix de la suivante.
        adaptive_retail, adaptive_feed_in = adaptive_prices(previous_average, retail_price, feed_in_price)
        recorded_average = "" if previous_average is None else f"{float(previous_average):.3f}"
        results.append({
            "source_run_id": market_row["run_id"],
            "period": period,
            "slot_start": market_row["slot_start"],
            "previous_offer_average_credits_per_wh": recorded_average,
            "local_wh": local_wh,
            "grid_import_wh": fixed["grid_import_wh"],
            "grid_export_wh": fixed["grid_export_wh"],
            "fixed_import_price_credits_per_wh": retail_price,
            "fixed_export_price_credits_per_wh": feed_in_price,
            "adaptive_import_price_credits_per_wh": adaptive_retail,
            "adaptive_export_price_credits_per_wh": adaptive_feed_in,
            "fixed_import_credits": fixed["grid_import_credits"],
            "fixed_export_credits": fixed["grid_export_credits"],
            "adaptive_import_credits": fixed["grid_import_wh"] * adaptive_retail,
            "adaptive_export_credits": fixed["grid_export_wh"] * adaptive_feed_in,
        })
        previous_average = average_offer_price(offers)
    return results


def write_results(path, results):
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False)
    temporary_path = Path(stream.name)
    try:
        with stream:
            writer = csv.DictWriter(stream, fieldnames=list(results[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(results)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Compare fixed and adaptive grid prices for a recorded market day.")
    parser.add_argument("--market-results", type=Path, default=DEFAULT_MARKET_RESULTS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if args.market_results.resolve() == args.output.resolve():
        parser.error("Choose an output path different from the Anvil results.")

    try:
        results = compare_grid_prices(args.market_results)
        write_results(args.output, results)
    except (OSError, KeyError, ValueError) as error:
        raise SystemExit(f"Cannot compare grid prices: {error}") from error

    print(f"Verified {len(results)} periods against the saved Anvil run.")
    for label in ("fixed", "adaptive"):
        imports = sum(row[f"{label}_import_credits"] for row in results)
        exports = sum(row[f"{label}_export_credits"] for row in results)
        net_aud = Decimal(imports - exports) / CREDITS_PER_AUD
        print(f"{label.title()} grid prices — net household cost: {net_aud:.6f} AUD.")
    print(f"Results saved to {args.output}")


if __name__ == "__main__":
    main()
