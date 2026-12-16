"""Deterministic price-priority and fixed-price offer matching for BiasChain."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from random import Random


@dataclass(frozen=True)
class Offer:
    """Normalized household market offer."""

    household_id: str
    operation: str
    quantity_wh: int
    limit_price: int
    price_per_wh: int


def read_csv_rows(path: Path, required_fields: tuple[str, ...] = ()):
    """Yield CSV rows after validating required header columns."""
    with path.open(encoding="utf-8", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        missing_fields = set(required_fields).difference(reader.fieldnames or ())
        if missing_fields:
            raise ValueError(f"Missing columns in {path.name}: {', '.join(sorted(missing_fields))}.")
        yield from reader


def load_matches(path: Path, offers_by_period: dict[int, dict[str, Offer]], *, allow_other_periods: bool = False):
    """Load pre-defined settlement pairs from a CSV file."""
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

        remaining = remaining_by_period[period]
        quantity_wh = min(remaining[seller], remaining[buyer])
        if quantity_wh == 0:
            raise ValueError(f"Match in period {period} reuses a filled offer from {seller} or {buyer}.")
        remaining[seller] -= quantity_wh
        remaining[buyer] -= quantity_wh
        matches[period].append((seller, buyer, quantity_wh))
    return matches


def build_matches(
    offers_by_period: dict[int, dict[str, Offer]],
    random_seed: int,
    *,
    pricing_mode: str = "pair_midpoint",
) -> dict[int, list[tuple[str, str, int]]]:
    """Match sell and buy offers per period with seeded deterministic tie-breaking.

    In ``pair_midpoint`` mode, sellers are ordered ascending by price and buyers descending,
    stopping once ``seller.price_per_wh > buyer.price_per_wh``.
    In ``fixed`` mode, offered prices are ignored and all pairs clear at the contract fixed price.
    """
    if pricing_mode not in ("pair_midpoint", "fixed"):
        raise ValueError(f"Unsupported pricing_mode: {pricing_mode!r}")

    matches: dict[int, list[tuple[str, str, int]]] = {}
    for period, offers in offers_by_period.items():
        shuffled = sorted(offers.values(), key=lambda offer: offer.household_id)
        Random(f"{random_seed}:{period}").shuffle(shuffled)

        if pricing_mode == "pair_midpoint":
            sellers = sorted(
                (offer for offer in shuffled if offer.operation == "sell"),
                key=lambda offer: offer.price_per_wh,
            )
            buyers = sorted(
                (offer for offer in shuffled if offer.operation == "buy"),
                key=lambda offer: -offer.price_per_wh,
            )
        else:
            sellers = [offer for offer in shuffled if offer.operation == "sell"]
            buyers = [offer for offer in shuffled if offer.operation == "buy"]

        remaining = {offer.household_id: offer.quantity_wh for offer in shuffled}
        period_matches: list[tuple[str, str, int]] = []
        seller_index = buyer_index = 0
        while seller_index < len(sellers) and buyer_index < len(buyers):
            seller = sellers[seller_index]
            buyer = buyers[buyer_index]
            if pricing_mode == "pair_midpoint" and seller.price_per_wh > buyer.price_per_wh:
                break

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
