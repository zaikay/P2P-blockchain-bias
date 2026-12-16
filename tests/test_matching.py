import sys
import unittest
from pathlib import Path

_TEST_DIR = Path(__file__).resolve().parent
if str(_TEST_DIR) not in sys.path:
    sys.path.insert(0, str(_TEST_DIR))

from market_test_helpers import build_matches
from test_submit_period_offers import Offer


class MatchingTest(unittest.TestCase):
    def test_price_priority_partial_fills_and_incompatible_prices(self):
        offers = {
            "buyer_c": Offer("buyer_c", "buy", 100, 150, 150),
            "seller_c": Offer("seller_c", "sell", 60, 200, 200),
            "seller_b": Offer("seller_b", "sell", 80, 120, 120),
            "buyer_b": Offer("buyer_b", "buy", 90, 240, 240),
            "seller_a": Offer("seller_a", "sell", 100, 80, 80),
            "buyer_a": Offer("buyer_a", "buy", 70, 300, 300),
        }

        self.assertEqual(build_matches({16: offers}, random_seed=42), {16: [
            ("seller_a", "buyer_a", 70),
            ("seller_a", "buyer_b", 30),
            ("seller_b", "buyer_b", 60),
            ("seller_b", "buyer_c", 20),
        ]})

    def test_equal_prices_use_reproducible_priorities(self):
        offers = {"seller": Offer("seller", "sell", 7, 300, 300)}
        for name in ("buyer_a", "buyer_b", "buyer_c"):
            offers[name] = Offer(name, "buy", 10, 300, 300)
        reversed_offers = dict(reversed(list(offers.items())))

        matches = build_matches({16: offers}, random_seed=42)
        self.assertEqual(matches, build_matches({16: reversed_offers}, random_seed=42))
        self.assertEqual(len(matches[16]), 1)
        seller, buyer, quantity_wh = matches[16][0]
        self.assertEqual(seller, "seller")
        self.assertTrue(buyer.startswith("buyer_"))
        self.assertEqual(quantity_wh, 7)

    def test_orders_from_different_periods_do_not_trade(self):
        sellers = {"seller": Offer("seller", "sell", 7, 80, 80)}
        buyers = {"buyer": Offer("buyer", "buy", 10, 300, 300)}

        self.assertEqual(build_matches({16: sellers, 17: buyers}, random_seed=42), {16: [], 17: []})


if __name__ == "__main__":
    unittest.main()
