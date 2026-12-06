"""Week 2 unit & simulation tests: rational baseline Household + energy/money conservation."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "test") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "test"))

from biaschain.conservation import (
    SettledTradeRecord,
    verify_period_energy_conservation,
    verify_period_money_conservation,
)
from biaschain.households import Household, RationalPriceRule, load_rational_neighbourhood
from market_test_helpers import build_matches, energy_totals
from test_run_market_day import load_day_periods
from test_submit_period_offers import (
    Offer,
    load_household_ids,
    load_market_params,
    load_offers_by_period,
    to_credits_per_wh,
)


class RationalHouseholdTest(unittest.TestCase):
    def test_price_only_sell_buy_and_abstain_rules(self) -> None:
        solar_hh = Household(
            "SOL-001",
            has_solar=True,
            feed_in_tariff_per_wh=80,
            retail_price_per_wh=300,
            min_offer_wh=1,
            policy=RationalPriceRule(),
        )
        non_solar_hh = Household(
            "NSL-001",
            has_solar=False,
            feed_in_tariff_per_wh=80,
            retail_price_per_wh=300,
            min_offer_wh=1,
            policy=RationalPriceRule(),
        )

        # Surplus + favorable local price (> 80) -> SELL at FiT reservation price
        sell_dec = solar_hh.decide_offer(consumption_wh=200, generation_wh=750, expected_local_price_per_wh=190)
        self.assertIsNotNone(sell_dec)
        assert sell_dec is not None
        self.assertEqual((sell_dec.side, sell_dec.quantity_wh, sell_dec.price_per_wh), ("sell", 550, 80))

        # Surplus + unfavorable local price (<= 80) -> abstain (grid export only)
        self.assertIsNone(
            solar_hh.decide_offer(consumption_wh=200, generation_wh=750, expected_local_price_per_wh=80)
        )
        self.assertIsNone(
            solar_hh.decide_offer(consumption_wh=200, generation_wh=750, expected_local_price_per_wh=60)
        )

        # Deficit + favorable local price (< 300) -> BUY at retail reservation price
        buy_dec = non_solar_hh.decide_offer(consumption_wh=500, generation_wh=0, expected_local_price_per_wh=190)
        self.assertIsNotNone(buy_dec)
        assert buy_dec is not None
        self.assertEqual((buy_dec.side, buy_dec.quantity_wh, buy_dec.price_per_wh), ("buy", 500, 300))

        # Deficit + unfavorable local price (>= 300) -> abstain (grid import only)
        self.assertIsNone(
            non_solar_hh.decide_offer(consumption_wh=500, generation_wh=0, expected_local_price_per_wh=300)
        )

        # Zero net or below threshold -> no offer
        self.assertIsNone(solar_hh.decide_offer(consumption_wh=300, generation_wh=300, expected_local_price_per_wh=190))

        # Non-solar household cannot have positive generation
        with self.assertRaises(ValueError):
            non_solar_hh.decide_offer(consumption_wh=300, generation_wh=10)

    def test_rational_agents_match_ausgrid_market_day_offers_and_conserve_energy_and_money(self) -> None:
        data_outputs = PROJECT_ROOT / "data" / "outputs"
        processed_dir = PROJECT_ROOT / "data" / "data" / "processed"
        agents, cons_kwh, gen_kwh, params = load_rational_neighbourhood(data_outputs, processed_dir)

        self.assertEqual(len(agents), 50)
        scale = int(params["integer_price_scale"])
        retail_price = to_credits_per_wh(int(params["retail_price_int"]), scale)
        feed_in_price = to_credits_per_wh(int(params["feed_in_tariff_int"]), scale)
        local_price = to_credits_per_wh(int(params["local_price_int"]), scale)

        periods = load_day_periods(date(2012, 12, 1))
        csv_offers_by_period = load_offers_by_period(periods, set(load_household_ids()), scale)

        # Generate offers dynamically from rational Household agents across all 48 periods
        agent_offers_by_period: dict[int, dict[str, Offer]] = {}
        period_profiles: dict[int, tuple[dict[str, int], dict[str, int], dict[str, int]]] = {}

        for period, slot_start in periods.items():
            cons_row = cons_kwh.loc[slot_start]
            gen_row = gen_kwh.loc[slot_start]
            surplus_by_hh: dict[str, int] = {}
            deficit_by_hh: dict[str, int] = {}
            gen_by_hh: dict[str, int] = {}
            period_offers: dict[str, Offer] = {}

            for hh_id, agent in agents.items():
                # Net energy rounded identically to Stage 5 (offers.py)
                c_kwh = float(cons_row[hh_id])
                g_kwh = float(gen_row[hh_id])
                net_kwh = g_kwh - c_kwh
                net_wh = int(round(net_kwh * 1000))
                if net_wh >= 0:
                    c_wh, g_wh = 0, net_wh
                    surplus_by_hh[hh_id] = net_wh if abs(net_kwh) >= params["min_offer_energy_kwh"] else 0
                    deficit_by_hh[hh_id] = 0
                else:
                    c_wh, g_wh = -net_wh, 0
                    surplus_by_hh[hh_id] = 0
                    deficit_by_hh[hh_id] = -net_wh if abs(net_kwh) >= params["min_offer_energy_kwh"] else 0

                gen_by_hh[hh_id] = int(round(g_kwh * 1000))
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

            agent_offers_by_period[period] = period_offers
            period_profiles[period] = (surplus_by_hh, deficit_by_hh, gen_by_hh)
            self.assertEqual(period_offers, csv_offers_by_period[period])

        # Auto-match and simulate P2P + grid settlement across all 48 periods
        matches_by_period = build_matches(agent_offers_by_period, int(params["random_seed"]))
        credits = {hh_id: 1_000_000_000 for hh_id in agents}
        has_solar = {hh_id: agent.has_solar for hh_id, agent in agents.items()}

        total_local_wh = 0
        total_grid_import_wh = 0
        total_grid_export_wh = 0

        for period in periods:
            offers = agent_offers_by_period[period]
            surplus_by_hh, deficit_by_hh, gen_by_hh = period_profiles[period]
            credits_before = dict(credits)

            trades: list[SettledTradeRecord] = []
            local_wh = 0
            for seller_id, buyer_id, qty_wh in matches_by_period[period]:
                p_sell = offers[seller_id].price_per_wh
                p_buy = offers[buyer_id].price_per_wh
                trade_price = p_sell + (p_buy - p_sell) // 2
                total_credits = qty_wh * trade_price
                credits[seller_id] += total_credits
                credits[buyer_id] -= total_credits
                local_wh += qty_wh
                trades.append(SettledTradeRecord(seller_id, buyer_id, qty_wh, trade_price))

            totals = energy_totals(offers.values(), local_wh, True, retail_price, feed_in_price)

            verify_period_energy_conservation(
                surplus_wh_by_hh=surplus_by_hh,
                deficit_wh_by_hh=deficit_by_hh,
                has_solar_by_hh=has_solar,
                generation_wh_by_hh=gen_by_hh,
                trades=trades,
                grid_enabled=True,
                grid_import_wh=totals["grid_import_wh"],
                grid_export_wh=totals["grid_export_wh"],
            )
            verify_period_money_conservation(
                credits_before_by_hh=credits_before,
                credits_after_p2p_by_hh=credits,
                trades=trades,
            )

            # Night periods (no solar surplus) must never produce local trades
            if sum(surplus_by_hh.values()) == 0:
                self.assertEqual(local_wh, 0)
                self.assertEqual(len(trades), 0)

            total_local_wh += local_wh
            total_grid_import_wh += totals["grid_import_wh"]
            total_grid_export_wh += totals["grid_export_wh"]

        self.assertEqual(total_local_wh, 30_202)
        self.assertEqual(total_grid_export_wh, 0)
        self.assertGreater(total_grid_import_wh, 0)


if __name__ == "__main__":
    unittest.main()
