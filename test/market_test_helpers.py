import csv
from random import Random


def read_csv_rows(path, required_fields=()):
    with path.open(encoding="utf-8", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        missing_fields = set(required_fields).difference(reader.fieldnames or ())
        if missing_fields:
            raise ValueError(f"Missing columns in {path.name}: {', '.join(sorted(missing_fields))}.")
        yield from reader


def load_matches(path, offers_by_period, *, allow_other_periods=False):
    # Le CSV fournit les paires dans l'ordre où le contrat doit les régler.
    matches = {period: [] for period in offers_by_period}
    remaining_by_period = {
        period: {offer.household_id: offer.quantity_wh for offer in offers.values()}
        for period, offers in offers_by_period.items()
    }
    for row in read_csv_rows(path, required_fields=("period", "seller_id", "buyer_id")):
        period = int(row["period"])
        if period not in offers_by_period:
            if allow_other_periods:
                continue
            raise ValueError(f"Match for period {period} is outside the selected day.")

        seller = row["seller_id"]
        buyer = row["buyer_id"]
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


def build_matches(offers_by_period, random_seed):
    matches = {}
    for period, offers in offers_by_period.items():
        # Le tirage départage les prix égaux et ne dépend pas de l'ordre du CSV.
        shuffled = sorted(offers.values(), key=lambda offer: offer.household_id)
        Random(f"{random_seed}:{period}").shuffle(shuffled)
        sellers = sorted(
            (offer for offer in shuffled if offer.operation == "sell"), key=lambda offer: offer.price_per_wh
        )
        buyers = sorted(
            (offer for offer in shuffled if offer.operation == "buy"), key=lambda offer: -offer.price_per_wh
        )
        remaining = {offer.household_id: offer.quantity_wh for offer in shuffled}
        period_matches = []
        seller_index = buyer_index = 0
        while seller_index < len(sellers) and buyer_index < len(buyers):
            seller = sellers[seller_index]
            buyer = buyers[buyer_index]
            if seller.price_per_wh > buyer.price_per_wh:
                break

            # Une offre partiellement remplie continue avec le ménage suivant.
            seller_id = seller.household_id
            buyer_id = buyer.household_id
            quantity_wh = min(remaining[seller_id], remaining[buyer_id])
            period_matches.append((seller_id, buyer_id, quantity_wh))
            remaining[seller_id] -= quantity_wh
            remaining[buyer_id] -= quantity_wh
            if remaining[seller_id] == 0:
                seller_index += 1
            if remaining[buyer_id] == 0:
                buyer_index += 1
        matches[period] = period_matches
    return matches


def settle_match(web3, contract, seller, buyer, quantity_wh):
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
    expected_price = (seller["price_per_wh"] + buyer["price_per_wh"]) // 2
    if trade["pricePerWh"] != expected_price or trade["totalCredits"] != expected_price * quantity_wh:
        raise SystemExit(f"Unexpected settlement price for offers {sell_id} and {buy_id}.")
    return trade, receipt, transaction


def settle_period(web3, contract, published, matches, *, record_trade=None):
    remaining = {name: offer["quantity_wh"] for name, offer in published.items()}
    settled_households = set()
    local_wh = gas_used = fee_wei = 0
    settled_trades = []
    for seller, buyer, quantity_wh in matches:
        trade, receipt, transaction = settle_match(web3, contract, published[seller], published[buyer], quantity_wh)
        trade_gas = receipt["gasUsed"]
        trade_fee = trade_gas * receipt["effectiveGasPrice"]
        if record_trade is not None:
            record_trade({
                "seller": seller,
                "buyer": buyer,
                "sell_offer_id": trade["sellOfferId"],
                "buy_offer_id": trade["buyOfferId"],
                "block_number": receipt["blockNumber"],
                "quantity_wh": trade["quantityWh"],
                "price_credits_per_wh": trade["pricePerWh"],
                "total_credits": trade["totalCredits"],
                "gas_used": trade_gas,
                "fee_wei": trade_fee,
                "transaction_hash": web3.to_hex(transaction),
            })
        local_wh += quantity_wh
        gas_used += trade_gas
        fee_wei += trade_fee
        remaining[seller] -= quantity_wh
        remaining[buyer] -= quantity_wh
        settled_households.update((seller, buyer))
        expected_price = (published[seller]["price_per_wh"] + published[buyer]["price_per_wh"]) // 2
        settled_trades.append((seller, buyer, quantity_wh, expected_price))

    # Relit les quantités restantes sur Anvil après les règlements.
    for name in settled_households:
        offer_id = published[name]["offer_id"]
        on_chain_remaining = contract.functions.offers(offer_id).call()[2]
        if on_chain_remaining != remaining[name]:
            raise SystemExit(f"Unexpected remaining quantity for offer {offer_id} from {name}.")
    return local_wh, gas_used, fee_wei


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
