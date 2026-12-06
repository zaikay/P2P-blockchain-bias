import argparse
from datetime import date, datetime, time, timedelta
from pathlib import Path
from uuid import uuid4

from web3 import Web3

from market_test_helpers import build_matches, energy_totals, load_matches, settle_period
from test_submit_period_offers import (
    WH_PER_KWH,
    load_household_ids,
    load_market_params,
    load_offers_by_period,
    load_period_starts,
    load_registered_households,
    to_credits_per_wh,
)
from test_submit_sell_offer import append_result, load_contract, submit_offer


PERIODS_PER_DAY = 48
PERIOD_MINUTES = 30
RESULTS_PATH = Path(__file__).resolve().parent / "results" / "market_day.csv"


def load_day_periods(day):
    # Une journée complète doit contenir les 48 périodes, de minuit à 23 h 30.
    period_starts = {datetime.fromisoformat(start): period for period, start in load_period_starts().items()}
    midnight = datetime.combine(day or min(period_starts).date(), time.min)
    starts = [midnight + timedelta(minutes=PERIOD_MINUTES * index) for index in range(PERIODS_PER_DAY)]
    if any(start not in period_starts for start in starts):
        raise ValueError(f"Missing half-hour periods for {midnight.date()} in period_map.csv.")
    return {period_starts[start]: start for start in starts}


def main():
    parser = argparse.ArgumentParser(description="Test one full Ausgrid market day on local Anvil.")
    parser.add_argument("--day", type=date.fromisoformat, help="Simulation date (default: first day in period_map.csv).")
    matching = parser.add_mutually_exclusive_group()
    matching.add_argument("--auto-match", action="store_true", help="Choose matching offers automatically by price.")
    matching.add_argument("--matches", type=Path, help="CSV of matches in settlement order: period,seller_id,buyer_id.")
    parser.add_argument("--grid", action="store_true", help="Use simulated grid trading for the leftover energy.")
    parser.add_argument("--dry-run", action="store_true", help="Check the day and any supplied matches offline.")
    parser.add_argument("--output", type=Path, default=RESULTS_PATH, help="Path to the daily results CSV.")
    args = parser.parse_args()
    if args.grid and not args.auto_match and args.matches is None:
        parser.error("--grid requires --auto-match or --matches.")

    try:
        household_ids = load_household_ids()
        params = load_market_params()
        scale = params["integer_price_scale"]
        periods = load_day_periods(args.day)
        offers_by_period = load_offers_by_period(periods, set(household_ids), scale)
        matches = None
        if args.auto_match:
            matches = build_matches(offers_by_period, params["random_seed"])
        elif args.matches is not None:
            matches = load_matches(args.matches, offers_by_period)
        retail_price = to_credits_per_wh(params["retail_price_int"], scale)
        feed_in_price = to_credits_per_wh(params["feed_in_tariff_int"], scale)
    except (OSError, KeyError, ValueError) as error:
        raise SystemExit(f"Cannot prepare market day: {error}") from error

    offer_count = sum(len(offers) for offers in offers_by_period.values())
    print(f"Prepared {len(periods)} periods with {offer_count} offers from {len(household_ids)} households.", flush=True)
    if args.auto_match:
        print(f"Automatic matching used seed {params['random_seed']}.", flush=True)
    if matches is None:
        print("Publication only. Use --auto-match or --matches to settle trades.", flush=True)
    if args.dry_run:
        if matches is not None:
            local_wh = sum(quantity_wh for pairs in matches.values() for _, _, quantity_wh in pairs)
            print(f"Checked {sum(map(len, matches.values()))} matches for {local_wh} Wh.")
        return

    web3, contract = load_contract()
    households = load_registered_households(web3, contract, household_ids)
    run_id = uuid4().hex
    total_gas = total_fee_wei = total_local_wh = 0

    for period, slot_start in periods.items():
        # Termine la période avant de passer aux offres de la suivante.
        offers = offers_by_period[period]
        published = {}
        gas_used = fee_wei = 0
        for name, offer in offers.items():
            result = submit_offer(
                web3,
                contract,
                household=households[name],
                operation=offer.operation,
                quantity_wh=offer.quantity_wh,
                price_per_wh=offer.price_per_wh,
            )
            published[name] = result
            gas_used += result["gas_used"]
            fee_wei += result["gas_used"] * result["gas_price_wei"]

        period_matches = matches[period] if matches is not None else []
        local_wh, trade_gas, trade_fee_wei = settle_period(web3, contract, published, period_matches)
        gas_used += trade_gas
        fee_wei += trade_fee_wei

        # Le CSV sépare les résultats de publication et le bilan du marché.
        totals = energy_totals(offers.values(), local_wh, args.grid, retail_price, feed_in_price)
        if matches is None:
            totals = dict.fromkeys(totals, "")
        append_result(args.output, {
            "run_id": run_id,
            "period": period,
            "slot_start": slot_start.isoformat(sep=" "),
            "mode": "settlement" if matches is not None else "publication",
            "grid_enabled": args.grid,
            "offer_count": len(published),
            "trade_count": len(period_matches),
            **totals,
            "gas_used": gas_used,
            "fee_wei": fee_wei,
        })
        total_gas += gas_used
        total_fee_wei += fee_wei
        total_local_wh += local_wh
        print(f"Period {period} — {len(published)} offers, {len(period_matches)} trades.", flush=True)

    total_fee_eth = Web3.from_wei(total_fee_wei, "ether")
    print(f"Day total — {total_gas} gas, {total_fee_eth:f} test ETH.")
    if total_local_wh:
        print(f"Cost per local kWh — {total_fee_eth * WH_PER_KWH / total_local_wh:f} test ETH.")
    print(f"Results saved to {args.output}")


if __name__ == "__main__":
    main()
