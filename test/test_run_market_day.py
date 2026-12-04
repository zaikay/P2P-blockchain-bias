import argparse
from datetime import date, datetime, time, timedelta
from pathlib import Path
from uuid import uuid4

from web3 import Web3

from test_submit_period_offers import (
    WH_PER_KWH,
    load_household_ids,
    load_market_params,
    load_offers_by_period,
    load_period_starts,
    load_registered_households,
    read_csv_rows,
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


def load_matches(path, offers_by_period):
    # Le fichier donne les paires dans leur ordre de règlement, pour chaque période.
    matches = {period: [] for period in offers_by_period}
    remaining_by_period = {
        period: {offer.household_id: offer.quantity_wh for offer in offers.values()}
        for period, offers in offers_by_period.items()
    }
    for row in read_csv_rows(path, required_fields=("period", "seller_id", "buyer_id")):
        period = int(row["period"])
        seller = row["seller_id"]
        buyer = row["buyer_id"]
        if period not in offers_by_period:
            raise ValueError(f"Match for period {period} is outside the selected day.")
        sell_offer = offers_by_period[period].get(seller)
        buy_offer = offers_by_period[period].get(buyer)
        if not sell_offer or sell_offer.operation != "sell" or not buy_offer or buy_offer.operation != "buy":
            raise ValueError(f"Expected a sell offer from {seller} and a buy offer from {buyer} in period {period}.")
        if sell_offer.price_per_wh > buy_offer.price_per_wh:
            raise ValueError(f"The prices of {seller} and {buyer} are incompatible in period {period}.")

        # Une offre peut servir à plusieurs échanges tant qu'il lui reste des Wh.
        remaining = remaining_by_period[period]
        quantity_wh = min(remaining[seller], remaining[buyer])
        if quantity_wh == 0:
            raise ValueError(f"Match in period {period} reuses a filled offer from {seller} or {buyer}.")
        remaining[seller] -= quantity_wh
        remaining[buyer] -= quantity_wh
        matches[period].append((seller, buyer, quantity_wh))
    return matches


def settle_match(web3, contract, seller, buyer, quantity_wh):
    # Le contrat règle les offres publiées pendant cette période.
    sell_id = seller["offer_id"]
    buy_id = buyer["offer_id"]
    transaction = contract.functions.settle(sell_id, buy_id).transact({"from": buyer["household_address"]})
    receipt = web3.eth.wait_for_transaction_receipt(transaction)
    if receipt["status"] != 1:
        raise SystemExit(f"Settlement failed for offers {sell_id} and {buy_id}.")

    events = contract.events.TradeSettled().process_receipt(receipt)
    if len(events) != 1 or events[0]["address"] != contract.address:
        raise SystemExit("Expected one TradeSettled event from EnergyMarket.")
    trade = events[0]["args"]
    if (trade["sellOfferId"], trade["buyOfferId"], trade["quantityWh"]) != (sell_id, buy_id, quantity_wh):
        raise SystemExit(f"Unexpected settlement for offers {sell_id} and {buy_id}.")
    price = trade["pricePerWh"]
    if not seller["price_per_wh"] <= price <= buyer["price_per_wh"] or trade["totalCredits"] != price * quantity_wh:
        raise SystemExit(f"Unexpected settlement price for offers {sell_id} and {buy_id}.")
    return receipt["gasUsed"], receipt["gasUsed"] * receipt["effectiveGasPrice"]


def energy_totals(offers, local_wh, grid_enabled, retail_price, feed_in_price):
    supply_wh = sum(offer.quantity_wh for offer in offers if offer.operation == "sell")
    demand_wh = sum(offer.quantity_wh for offer in offers if offer.operation == "buy")
    surplus_wh = supply_wh - local_wh
    deficit_wh = demand_wh - local_wh
    if min(surplus_wh, deficit_wh) < 0:
        raise ValueError("Local trade exceeds the supply or demand of the period.")

    # Dans la simulation, le réseau achète le surplus et fournit ce qui manque.
    grid_import_wh = deficit_wh if grid_enabled else 0
    grid_export_wh = surplus_wh if grid_enabled else 0
    return {
        "demand_wh": demand_wh,
        "supply_wh": supply_wh,
        "local_wh": local_wh,
        "grid_import_wh": grid_import_wh,
        "grid_export_wh": grid_export_wh,
        "unmet_demand_wh": deficit_wh - grid_import_wh,
        "unsold_surplus_wh": surplus_wh - grid_export_wh,
        "grid_import_credits": grid_import_wh * retail_price,
        "grid_export_credits": grid_export_wh * feed_in_price,
    }


def main():
    parser = argparse.ArgumentParser(description="Test one full Ausgrid market day on local Anvil.")
    parser.add_argument("--day", type=date.fromisoformat, help="Simulation date (default: first day in period_map.csv).")
    parser.add_argument("--matches", type=Path, help="CSV of matches in settlement order: period,seller_id,buyer_id.")
    parser.add_argument("--grid", action="store_true", help="Use simulated grid trading for the leftover energy.")
    parser.add_argument("--dry-run", action="store_true", help="Check the day and any supplied matches offline.")
    parser.add_argument("--output", type=Path, default=RESULTS_PATH, help="Path to the daily results CSV.")
    args = parser.parse_args()
    if args.grid and args.matches is None:
        parser.error("--grid requires --matches so that grid trading uses the energy left after local settlement.")

    try:
        household_ids = load_household_ids()
        params = load_market_params()
        scale = params["integer_price_scale"]
        periods = load_day_periods(args.day)
        offers_by_period = load_offers_by_period(periods, set(household_ids), scale)
        matches = load_matches(args.matches, offers_by_period) if args.matches is not None else None
        retail_price = to_credits_per_wh(params["retail_price_int"], scale)
        feed_in_price = to_credits_per_wh(params["feed_in_tariff_int"], scale)
    except (OSError, KeyError, ValueError) as error:
        raise SystemExit(f"Cannot prepare market day: {error}") from error

    offer_count = sum(len(offers) for offers in offers_by_period.values())
    print(f"Prepared {len(periods)} periods with {offer_count} offers from {len(household_ids)} households.", flush=True)
    if matches is None:
        print("Publication only. Supply --matches to settle trades and calculate the energy balance.", flush=True)
    if args.dry_run:
        if matches is not None:
            print(f"Checked {sum(map(len, matches.values()))} matches.")
        return

    web3, contract = load_contract()
    households = load_registered_households(web3, contract, household_ids)
    run_id = uuid4().hex
    total_gas = total_fee_wei = total_local_wh = 0

    for period, slot_start in periods.items():
        # Termine la période avant de passer aux offres de la suivante.
        offers = offers_by_period[period]
        published = {}
        gas_used = fee_wei = local_wh = 0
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
        for seller, buyer, quantity_wh in period_matches:
            trade_gas, trade_fee_wei = settle_match(web3, contract, published[seller], published[buyer], quantity_wh)
            gas_used += trade_gas
            fee_wei += trade_fee_wei
            local_wh += quantity_wh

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
