"""Unit tests for deterministic price-priority and fixed-price matching."""

from __future__ import annotations

from biaschain.market.matching import Offer, build_matches


def test_price_priority_partial_fills_and_incompatible_prices() -> None:
    offers = {
        "buyer_c": Offer("buyer_c", "buy", 100, 150, 150),
        "seller_c": Offer("seller_c", "sell", 60, 200, 200),
        "seller_b": Offer("seller_b", "sell", 80, 120, 120),
        "buyer_b": Offer("buyer_b", "buy", 90, 240, 240),
        "seller_a": Offer("seller_a", "sell", 100, 80, 80),
        "buyer_a": Offer("buyer_a", "buy", 70, 300, 300),
    }

    assert build_matches({16: offers}, random_seed=42) == {
        16: [
            ("seller_a", "buyer_a", 70),
            ("seller_a", "buyer_b", 30),
            ("seller_b", "buyer_b", 60),
            ("seller_b", "buyer_c", 20),
        ]
    }


def test_equal_prices_use_reproducible_priorities() -> None:
    offers = {"seller": Offer("seller", "sell", 7, 300, 300)}
    for name in ("buyer_a", "buyer_b", "buyer_c"):
        offers[name] = Offer(name, "buy", 10, 300, 300)
    reversed_offers = dict(reversed(list(offers.items())))

    matches = build_matches({16: offers}, random_seed=42)
    assert matches == build_matches({16: reversed_offers}, random_seed=42)
    assert len(matches[16]) == 1
    seller, buyer, quantity_wh = matches[16][0]
    assert seller == "seller"
    assert buyer.startswith("buyer_")
    assert quantity_wh == 7


def test_orders_from_different_periods_do_not_trade() -> None:
    sellers = {"seller": Offer("seller", "sell", 7, 80, 80)}
    buyers = {"buyer": Offer("buyer", "buy", 10, 300, 300)}

    assert build_matches({16: sellers, 17: buyers}, random_seed=42) == {16: [], 17: []}


def test_fixed_pricing_mode_matches_ignoring_limit_prices() -> None:
    offers = {
        "seller_high": Offer("seller_high", "sell", 100, 250, 250),
        "buyer_low": Offer("buyer_low", "buy", 60, 100, 100),
    }
    assert build_matches({0: offers}, random_seed=42, pricing_mode="pair_midpoint") == {0: []}
    assert build_matches({0: offers}, random_seed=42, pricing_mode="fixed") == {
        0: [("seller_high", "buyer_low", 60)]
    }
