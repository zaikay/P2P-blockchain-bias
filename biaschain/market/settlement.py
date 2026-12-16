"""On-chain trade settlement and residual grid fallback calculations."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from biaschain.market.matching import Offer


def settle_match(web3, contract, seller: dict[str, Any], buyer: dict[str, Any], quantity_wh: int, *, fixed_price: int | None = None):
    """Execute and verify one on-chain ``settle`` transaction."""
    sell_id = seller["offer_id"]
    buy_id = buyer["offer_id"]
    transaction = contract.functions.settle(sell_id, buy_id).transact({"from": buyer["household_address"]})
    receipt = web3.eth.wait_for_transaction_receipt(transaction)
    if receipt["status"] != 1:
        raise RuntimeError(f"Settlement failed for offers {sell_id} and {buy_id}.")

    events = contract.events.TradeSettled().process_receipt(receipt)
    if len(events) != 1 or events[0]["address"] != contract.address:
        raise RuntimeError("Expected one TradeSettled event from EnergyMarket.")
    trade = events[0]["args"]
    if (trade["sellOfferId"], trade["buyOfferId"], trade["quantityWh"]) != (sell_id, buy_id, quantity_wh):
        raise RuntimeError(f"Unexpected settlement for offers {sell_id} and {buy_id}.")

    if fixed_price is not None:
        expected_price = fixed_price
    else:
        expected_price = seller["price_per_wh"] + (buyer["price_per_wh"] - seller["price_per_wh"]) // 2
    if trade["pricePerWh"] != expected_price or trade["totalCredits"] != expected_price * quantity_wh:
        raise RuntimeError(f"Unexpected settlement price for offers {sell_id} and {buy_id}.")
    return trade, receipt, transaction


def settle_period(web3, contract, published: dict[str, dict[str, Any]], matches, *, record_trade=None, fixed_price: int | None = None):
    """Settle all matched pairs for one period on-chain and verify remaining offer quantities."""
    remaining = {name: offer["quantity_wh"] for name, offer in published.items()}
    settled_households: set[str] = set()
    local_wh = gas_used = fee_wei = 0
    for seller, buyer, quantity_wh in matches:
        trade, receipt, transaction = settle_match(
            web3, contract, published[seller], published[buyer], quantity_wh, fixed_price=fixed_price
        )
        trade_gas = receipt["gasUsed"]
        trade_fee = trade_gas * receipt["effectiveGasPrice"]
        if record_trade is not None:
            record_trade(
                {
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
                }
            )
        local_wh += quantity_wh
        gas_used += trade_gas
        fee_wei += trade_fee
        remaining[seller] -= quantity_wh
        remaining[buyer] -= quantity_wh
        settled_households.update((seller, buyer))

    for name in settled_households:
        offer_id = published[name]["offer_id"]
        on_chain_remaining = contract.functions.offers(offer_id).call()[2]
        if on_chain_remaining != remaining[name]:
            raise RuntimeError(f"Unexpected remaining quantity for offer {offer_id} from {name}.")
    return local_wh, gas_used, fee_wei


def energy_totals(
    offers: Iterable[Offer],
    local_wh: int,
    grid_enabled: bool,
    retail_price: int,
    feed_in_price: int,
    *,
    total_surplus_wh: int | None = None,
    total_deficit_wh: int | None = None,
) -> dict[str, int]:
    """Compute period energy and grid-settlement totals.

    When ``total_surplus_wh`` and ``total_deficit_wh`` are supplied, residual grid import/export
    correctly includes energy from households that abstained or were not enrolled in the local market.
    """
    offers_list = list(offers)
    supply_wh = (
        int(total_surplus_wh)
        if total_surplus_wh is not None
        else sum(offer.quantity_wh for offer in offers_list if offer.operation == "sell")
    )
    demand_wh = (
        int(total_deficit_wh)
        if total_deficit_wh is not None
        else sum(offer.quantity_wh for offer in offers_list if offer.operation == "buy")
    )
    surplus_wh = supply_wh - local_wh
    deficit_wh = demand_wh - local_wh
    if min(surplus_wh, deficit_wh) < 0:
        raise ValueError("Local trade exceeds the supply or demand of the period.")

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
