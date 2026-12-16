import argparse
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from uuid import uuid4

from web3 import Web3

PROJECT_ROOT = Path(__file__).resolve().parents[2]

from biaschain.conservation import (
    SettledTradeRecord,
    verify_period_energy_conservation,
    verify_period_money_conservation,
)
from biaschain.households import load_rational_neighbourhood
from biaschain.market.chain import (
    WH_PER_KWH,
    append_result,
    load_contract,
    load_household_ids,
    load_market_params,
    load_offers_by_period,
    load_period_starts,
    load_registered_households,
    submit_offer,
    to_credits_per_wh,
)
from biaschain.market.matching import Offer, build_matches, load_matches
from biaschain.market.settlement import energy_totals, settle_period


PERIODS_PER_DAY = 48
PERIOD_MINUTES = 30
RESULTS_PATH = PROJECT_ROOT / "outputs" / "market_day.csv"


def load_day_periods(day):
    # Une journée complète doit contenir les 48 périodes, de minuit à 23 h 30.
    period_starts = {datetime.fromisoformat(start): period for period, start in load_period_starts().items()}
    midnight = datetime.combine(day or min(period_starts).date(), time.min)
    starts = [midnight + timedelta(minutes=PERIOD_MINUTES * index) for index in range(PERIODS_PER_DAY)]
    if any(start not in period_starts for start in starts):
        raise ValueError(f"Missing half-hour periods for {midnight.date()} in period_map.csv.")
    return {period_starts[start]: start for start in starts}


def build_rational_offers_by_period(periods, scale):
    """Build per-period Offer objects dynamically using the rational Household agent."""
    data_outputs = PROJECT_ROOT / "data" / "outputs"
    processed_dir = PROJECT_ROOT / "data" / "data" / "processed"
    agents, cons_kwh, gen_kwh, params = load_rational_neighbourhood(data_outputs, processed_dir)
    local_price = to_credits_per_wh(int(params["local_price_int"]), scale)
    min_kwh = float(params["min_offer_energy_kwh"])

    offers_by_period = {}
    profiles_by_period = {}
    has_solar = {hh_id: agent.has_solar for hh_id, agent in agents.items()}

    for period, slot_start in periods.items():
        cons_row = cons_kwh.loc[slot_start]
        gen_row = gen_kwh.loc[slot_start]
        period_offers = {}
        surplus_by_hh = {}
        deficit_by_hh = {}
        gen_by_hh = {}

        for hh_id, agent in agents.items():
            c_kwh = float(cons_row[hh_id])
            g_kwh = float(gen_row[hh_id])
            net_kwh = g_kwh - c_kwh
            net_wh = int(round(net_kwh * WH_PER_KWH))
            active = abs(net_kwh) >= min_kwh and net_wh != 0

            gen_by_hh[hh_id] = int(round(g_kwh * WH_PER_KWH))
            surplus_by_hh[hh_id] = net_wh if (active and net_wh > 0) else 0
            deficit_by_hh[hh_id] = -net_wh if (active and net_wh < 0) else 0

            c_wh, g_wh = (0, net_wh) if net_wh >= 0 else (-net_wh, 0)
            decision = agent.decide_offer(
                consumption_wh=c_wh,
                generation_wh=g_wh,
                expected_local_price_per_wh=local_price,
            )
            if decision is not None:
                limit_price = (
                    int(params["feed_in_tariff_int"])
                    if decision.side == "sell"
                    else int(params["retail_price_int"])
                )
                period_offers[hh_id] = Offer(
                    household_id=hh_id,
                    operation=decision.side,
                    quantity_wh=decision.quantity_wh,
                    limit_price=limit_price,
                    price_per_wh=decision.price_per_wh,
                )

        offers_by_period[period] = period_offers
        profiles_by_period[period] = (surplus_by_hh, deficit_by_hh, gen_by_hh)

    return offers_by_period, profiles_by_period, has_solar


def main():
    parser = argparse.ArgumentParser(description="Test one full Ausgrid market day on local Anvil.")
    parser.add_argument("--day", type=date.fromisoformat, help="Simulation date (default: first day in period_map.csv).")
    matching = parser.add_mutually_exclusive_group()
    matching.add_argument("--auto-match", action="store_true", help="Choose matching offers automatically by price.")
    matching.add_argument("--matches", type=Path, help="CSV of matches in settlement order: period,seller_id,buyer_id.")
    parser.add_argument("--grid", action="store_true", help="Use simulated grid trading for the leftover energy.")
    parser.add_argument("--use-rational-agents", action="store_true", help="Generate offers dynamically via rational Household agents instead of offers.csv.")
    parser.add_argument("--verify-conservation", action="store_true", help="Assert energy and on-chain money conservation for every period.")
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
        profiles_by_period = None
        has_solar = None
        if args.use_rational_agents or args.verify_conservation:
            offers_by_period, profiles_by_period, has_solar = build_rational_offers_by_period(periods, scale)
            if not args.use_rational_agents:
                offers_by_period = load_offers_by_period(periods, set(household_ids), scale)
        else:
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
    source_label = "rational Household agents" if args.use_rational_agents else "scripted offers.csv"
    print(f"Prepared {len(periods)} periods with {offer_count} offers from {len(household_ids)} households ({source_label}).", flush=True)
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
        credits_before = (
            {name: hh.credit_balance() for name, hh in households.items()}
            if args.verify_conservation
            else None
        )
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
        if profiles_by_period is not None:
            surplus_by_hh, deficit_by_hh, gen_by_hh = profiles_by_period[period]
            totals = energy_totals(
                offers.values(),
                local_wh,
                args.grid,
                retail_price,
                feed_in_price,
                total_surplus_wh=sum(surplus_by_hh.values()),
                total_deficit_wh=sum(deficit_by_hh.values()),
            )
        else:
            totals = energy_totals(offers.values(), local_wh, args.grid, retail_price, feed_in_price)

        if args.verify_conservation and profiles_by_period is not None and has_solar is not None and credits_before is not None:
            credits_after = {name: hh.credit_balance() for name, hh in households.items()}
            settled_records = [
                SettledTradeRecord(
                    seller_id=seller,
                    buyer_id=buyer,
                    quantity_wh=qty_wh,
                    price_per_wh=(offers[seller].price_per_wh + offers[buyer].price_per_wh) // 2,
                )
                for seller, buyer, qty_wh in period_matches
            ]
            verify_period_energy_conservation(
                surplus_wh_by_hh=surplus_by_hh,
                deficit_wh_by_hh=deficit_by_hh,
                has_solar_by_hh=has_solar,
                generation_wh_by_hh=gen_by_hh,
                trades=settled_records,
                grid_enabled=args.grid,
                grid_import_wh=totals["grid_import_wh"],
                grid_export_wh=totals["grid_export_wh"],
            )
            verify_period_money_conservation(
                credits_before_by_hh=credits_before,
                credits_after_p2p_by_hh=credits_after,
                trades=settled_records,
            )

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

    if args.verify_conservation:
        print("Energy and on-chain money conservation verified across all 48 periods.", flush=True)
    total_fee_eth = Web3.from_wei(total_fee_wei, "ether")
    print(f"Day total — {total_gas} gas, {total_fee_eth:f} test ETH.")
    if total_local_wh:
        print(f"Cost per local kWh — {total_fee_eth * WH_PER_KWH / total_local_wh:f} test ETH.")
    print(f"Results saved to {args.output}")


if __name__ == "__main__":
    main()
