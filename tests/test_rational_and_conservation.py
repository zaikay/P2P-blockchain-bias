"""Unit and synthetic-fixture integration tests for rational households and conservation."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from biaschain.conservation import (
    SettledTradeRecord,
    verify_period_energy_conservation,
    verify_period_money_conservation,
)
from biaschain.data.config import PipelineConfig
from biaschain.households import Household, RationalPriceRule, load_rational_neighbourhood
from biaschain.market.chain import (
    load_household_ids,
    load_offers_by_period,
    load_period_starts,
    to_credits_per_wh,
)
from biaschain.market.matching import Offer, build_matches
from biaschain.market.settlement import energy_totals
from biaschain.data.pipeline import execute_pipeline


def test_price_only_sell_buy_and_abstain_rules() -> None:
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

    sell_dec = solar_hh.decide_offer(consumption_wh=200, generation_wh=750, expected_local_price_per_wh=190)
    assert sell_dec is not None
    assert (sell_dec.side, sell_dec.quantity_wh, sell_dec.price_per_wh) == ("sell", 550, 80)

    assert solar_hh.decide_offer(consumption_wh=200, generation_wh=750, expected_local_price_per_wh=80) is None
    assert solar_hh.decide_offer(consumption_wh=200, generation_wh=750, expected_local_price_per_wh=60) is None

    buy_dec = non_solar_hh.decide_offer(consumption_wh=500, generation_wh=0, expected_local_price_per_wh=190)
    assert buy_dec is not None
    assert (buy_dec.side, buy_dec.quantity_wh, buy_dec.price_per_wh) == ("buy", 500, 300)

    assert non_solar_hh.decide_offer(consumption_wh=500, generation_wh=0, expected_local_price_per_wh=300) is None
    assert solar_hh.decide_offer(consumption_wh=300, generation_wh=300, expected_local_price_per_wh=190) is None

    with pytest.raises(ValueError):
        non_solar_hh.decide_offer(consumption_wh=300, generation_wh=10)


def test_rational_agents_match_pipeline_offers_and_conserve_energy_and_money(
    fake_workspace: dict[str, Path],
    fake_config: PipelineConfig,
) -> None:
    execute_pipeline(fake_config, stage="all", force=True)

    data_outputs = fake_config.offers_dir.parent
    processed_dir = fake_config.processed_dir
    agents, cons_kwh, gen_kwh, params = load_rational_neighbourhood(data_outputs, processed_dir)

    assert len(agents) == 50
    scale = int(params["integer_price_scale"])
    retail_price = to_credits_per_wh(int(params["retail_price_int"]), scale)
    feed_in_price = to_credits_per_wh(int(params["feed_in_tariff_int"]), scale)
    local_price = to_credits_per_wh(int(params["local_price_int"]), scale)

    period_starts = {
        datetime.fromisoformat(start): period
        for period, start in load_period_starts(data_outputs).items()
    }
    midnight = datetime.combine(date(2012, 12, 1), time.min)
    periods = {
        period_starts[midnight + timedelta(minutes=30 * idx)]: midnight + timedelta(minutes=30 * idx)
        for idx in range(48)
    }
    hh_ids = set(load_household_ids(data_outputs))
    csv_offers_by_period = load_offers_by_period(periods, hh_ids, scale, data_outputs)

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
        assert period_offers == csv_offers_by_period[period]

    matches_by_period = build_matches(agent_offers_by_period, int(params["random_seed"]))
    credits = {hh_id: 1_000_000_000 for hh_id in agents}
    has_solar = {hh_id: agent.has_solar for hh_id, agent in agents.items()}

    total_local_wh = 0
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

        totals = energy_totals(
            offers.values(),
            local_wh,
            True,
            retail_price,
            feed_in_price,
            total_surplus_wh=sum(surplus_by_hh.values()),
            total_deficit_wh=sum(deficit_by_hh.values()),
        )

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

        if sum(surplus_by_hh.values()) == 0:
            assert local_wh == 0
            assert len(trades) == 0

        total_local_wh += local_wh

    assert total_local_wh > 0


def test_energy_totals_accounts_for_abstaining_households() -> None:
    """Grid fallback must include surplus/deficit from households that submitted no offer."""
    offers = [Offer("SOL-001", "sell", 500, 80, 80), Offer("NSL-001", "buy", 400, 300, 300)]
    totals = energy_totals(
        offers,
        local_wh=400,
        grid_enabled=True,
        retail_price=300,
        feed_in_price=80,
        total_surplus_wh=1500,  # +1000 Wh abstaining seller
        total_deficit_wh=900,   # +500 Wh abstaining buyer
    )
    assert totals["supply_wh"] == 1500
    assert totals["demand_wh"] == 900
    assert totals["grid_export_wh"] == 1100
    assert totals["grid_import_wh"] == 500
