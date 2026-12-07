"""Lightweight web server & simulation API for the BiasChain live market visualizer."""

from __future__ import annotations

import json
import mimetypes
import os
import sys
from datetime import date, datetime, time, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pandas as pd
from web3 import Web3

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_DIR = PROJECT_ROOT / "test"
for _p in (PROJECT_ROOT, TEST_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from biaschain.conservation import (
    SettledTradeRecord,
    verify_period_energy_conservation,
    verify_period_money_conservation,
)
from biaschain.households import Household, RationalPriceRule
from market_test_helpers import build_matches, energy_totals
from test_submit_period_offers import Offer, WH_PER_KWH, to_credits_per_wh


STATIC_DIR = Path(__file__).resolve().parent / "static"
DATA_OUTPUTS = PROJECT_ROOT / "data" / "outputs"
PROCESSED_DIR = PROJECT_ROOT / "data" / "data" / "processed"
INITIAL_CREDITS = 1_000_000_000
AVG_SUBMIT_GAS = 102_087
AVG_SETTLE_GAS = 52_800
AVG_GAS_PRICE_WEI = 1_000_000_000  # 1 gwei default Anvil base fee


class SimulationDataStore:
    """Loads processed Ausgrid neighbourhood matrices and market metadata once at startup."""

    def __init__(self) -> None:
        manifest_path = DATA_OUTPUTS / "reports" / "neighbourhood_manifest.csv"
        cons_path = PROCESSED_DIR / "neighbourhood_consumption_kwh.parquet"
        gen_path = PROCESSED_DIR / "neighbourhood_generation_kwh.parquet"
        params_path = DATA_OUTPUTS / "offers" / "market_params.json"
        pmap_path = DATA_OUTPUTS / "offers" / "period_map.csv"

        missing = [p for p in (manifest_path, cons_path, gen_path, params_path, pmap_path) if not p.is_file()]
        if missing:
            raise FileNotFoundError(
                "Processed pipeline outputs missing. Run `python run_pipeline.py --stage all` first. "
                f"Missing: {[str(p) for p in missing]}"
            )

        self.manifest = pd.read_csv(manifest_path, dtype={"postcode": str})
        self.cons_kwh = pd.read_parquet(cons_path)
        self.gen_kwh = pd.read_parquet(gen_path)
        self.market_params = json.loads(params_path.read_text(encoding="utf-8"))
        pmap = pd.read_csv(pmap_path)
        self.period_map = {int(r["period"]): str(r["slot_start"]) for _, r in pmap.iterrows()}
        self.slot_to_period = {
            datetime.fromisoformat(str(r["slot_start"])): int(r["period"])
            for _, r in pmap.iterrows()
        }
        self.available_days = sorted({ts[:10] for ts in self.period_map.values()})

        # Optional recorded Anvil run summary for reference
        self.recorded_anvil_day: dict[int, dict[str, Any]] = {}
        anvil_csv = PROJECT_ROOT / "test" / "results" / "market_day_2012-12-01_grid.csv"
        if anvil_csv.is_file():
            anvil_df = pd.read_csv(anvil_csv)
            for _, r in anvil_df.iterrows():
                self.recorded_anvil_day[int(r["period"])] = {
                    "gas_used": int(r["gas_used"]),
                    "fee_wei": int(r["fee_wei"]),
                }

    def anvil_status(self) -> dict[str, Any]:
        rpc_url = os.environ.get("BIASCHAIN_RPC_URL", "http://127.0.0.1:8545")
        addr_file = PROJECT_ROOT / ".biaschain" / "market-address.txt"
        artifact_file = PROJECT_ROOT / ".biaschain" / "forge" / "out" / "EnergyMarket.sol" / "EnergyMarket.json"
        connected = False
        contract_deployed = False
        address = None
        try:
            w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 1.5}))
            connected = bool(w3.is_connected() and w3.eth.chain_id == 31337)
            if connected and addr_file.is_file() and artifact_file.is_file():
                address = addr_file.read_text(encoding="utf-8").strip()
                artifact = json.loads(artifact_file.read_text(encoding="utf-8"))
                expected_code = Web3.to_bytes(hexstr=artifact["deployedBytecode"]["object"])
                contract_deployed = w3.eth.get_code(Web3.to_checksum_address(address)) == expected_code
        except Exception:
            connected = False
        return {
            "rpc_url": rpc_url,
            "connected": connected,
            "contract_deployed": contract_deployed,
            "contract_address": address,
        }

    def metadata_payload(self) -> dict[str, Any]:
        households = [
            {
                "household_id": str(r["household_id"]),
                "ausgrid_customer": int(r["ausgrid_customer"]),
                "has_solar": bool(r["has_solar"]),
                "generator_capacity_kwp": float(r["generator_capacity_kwp"]),
                "postcode": str(r["postcode"]),
                "has_controlled_load": bool(r["has_controlled_load"]),
            }
            for _, r in self.manifest.iterrows()
        ]
        scale = int(self.market_params["integer_price_scale"])
        return {
            "available_days": self.available_days,
            "default_day": self.available_days[0],
            "households": households,
            "defaults": {
                "feed_in_tariff_per_wh": to_credits_per_wh(int(self.market_params["feed_in_tariff_int"]), scale),
                "retail_price_per_wh": to_credits_per_wh(int(self.market_params["retail_price_int"]), scale),
                "expected_local_price_per_wh": to_credits_per_wh(int(self.market_params["local_price_int"]), scale),
                "integer_price_scale": scale,
                "random_seed": int(self.market_params["random_seed"]),
                "initial_credits": INITIAL_CREDITS,
            },
            "anvil": self.anvil_status(),
        }

    def run_simulation(self, params: dict[str, Any]) -> dict[str, Any]:
        day_str = str(params.get("day") or self.available_days[0])
        day = date.fromisoformat(day_str)
        preset = str(params.get("preset") or "demo_midday")
        fit_per_wh = int(params.get("feed_in_tariff_per_wh", 80))
        retail_per_wh = int(params.get("retail_price_per_wh", 300))
        local_price_param = params.get("expected_local_price_per_wh", 190)
        expected_local_per_wh = int(local_price_param) if local_price_param is not None else None
        grid_enabled = bool(params.get("grid_enabled", True))
        seed = int(params.get("seed", self.market_params["random_seed"]))

        if fit_per_wh <= 0 or retail_per_wh <= 0 or fit_per_wh >= retail_per_wh:
            raise ValueError("Require 0 < feed_in_tariff_per_wh < retail_price_per_wh.")

        # Select 48 slots for the requested day
        midnight = datetime.combine(day, time.min)
        day_slots = [midnight + timedelta(minutes=30 * k) for k in range(48)]
        missing_slots = [s for s in day_slots if s not in self.slot_to_period]
        if missing_slots:
            raise ValueError(f"Day {day_str} does not have all 48 half-hour periods in Ausgrid window.")

        if preset == "demo_midday":
            # Periods 16..35 (08:00 to 17:30): 20 half-hour slots capturing all solar generation & P2P trading
            slot_indices = list(range(16, 36))
        elif preset == "full_day":
            slot_indices = list(range(48))
        else:
            start_idx = max(0, int(params.get("start_slot", 16)))
            end_idx = min(47, int(params.get("end_slot", 35)))
            slot_indices = list(range(start_idx, end_idx + 1))

        selected_periods = {self.slot_to_period[day_slots[k]]: day_slots[k] for k in slot_indices}

        min_kwh = float(self.market_params["min_offer_energy_kwh"])
        min_wh = max(1, int(round(min_kwh * WH_PER_KWH)))

        # Build the 50 rational Household agents
        agents: dict[str, Household] = {}
        has_solar: dict[str, bool] = {}
        for _, row in self.manifest.iterrows():
            hh_id = str(row["household_id"])
            solar_flag = bool(row["has_solar"])
            has_solar[hh_id] = solar_flag
            agents[hh_id] = Household(
                name=hh_id,
                has_solar=solar_flag,
                feed_in_tariff_per_wh=fit_per_wh,
                retail_price_per_wh=retail_per_wh,
                min_offer_wh=min_wh,
                policy=RationalPriceRule(),
            )

        # Evaluate each period with the rational Household decision chain
        offers_by_period: dict[int, dict[str, Offer]] = {}
        period_meta: dict[int, dict[str, Any]] = {}

        for period, slot_start in selected_periods.items():
            cons_row = self.cons_kwh.loc[slot_start]
            gen_row = self.gen_kwh.loc[slot_start]

            period_offers: dict[str, Offer] = {}
            hh_snapshots: dict[str, dict[str, Any]] = {}
            surplus_by_hh: dict[str, int] = {}
            deficit_by_hh: dict[str, int] = {}
            gen_by_hh: dict[str, int] = {}

            for hh_id, agent in agents.items():
                c_kwh = float(cons_row[hh_id])
                g_kwh = float(gen_row[hh_id])
                c_wh = int(round(c_kwh * WH_PER_KWH))
                g_wh = int(round(g_kwh * WH_PER_KWH)) if has_solar[hh_id] else 0
                net_kwh = g_kwh - c_kwh
                net_wh = int(round(net_kwh * WH_PER_KWH))
                active = abs(net_kwh) >= min_kwh and net_wh != 0

                gen_by_hh[hh_id] = g_wh
                surplus_by_hh[hh_id] = net_wh if (active and net_wh > 0) else 0
                deficit_by_hh[hh_id] = -net_wh if (active and net_wh < 0) else 0

                # Pass net_wh decomposed cleanly for exact parity with Stage 5 rounding
                dec_c_wh, dec_g_wh = (0, net_wh) if net_wh >= 0 else (-net_wh, 0)
                decision = agent.decide_offer(
                    consumption_wh=dec_c_wh,
                    generation_wh=dec_g_wh,
                    expected_local_price_per_wh=expected_local_per_wh,
                )

                if not active:
                    choice = "IDLE"
                    reason = f"|net| = {abs(net_wh)} Wh < {min_wh} Wh threshold; no trade needed."
                elif decision is None:
                    choice = "ABSTAIN_GRID"
                    if net_wh > 0:
                        reason = (
                            f"Surplus +{net_wh} Wh, but expected local price "
                            f"({expected_local_per_wh}) <= FiT ({fit_per_wh}); exporting to grid."
                        )
                    else:
                        reason = (
                            f"Deficit {-net_wh} Wh, but expected local price "
                            f"({expected_local_per_wh}) >= retail ({retail_per_wh}); importing from grid."
                        )
                elif decision.side == "sell":
                    choice = "SELL"
                    reason = (
                        f"Surplus +{decision.quantity_wh} Wh & local price "
                        f"({expected_local_per_wh}) > FiT ({fit_per_wh}) -> SELL @ {decision.price_per_wh} cr/Wh."
                    )
                    period_offers[hh_id] = Offer(
                        household_id=hh_id,
                        operation="sell",
                        quantity_wh=decision.quantity_wh,
                        limit_price=decision.price_per_wh,
                        price_per_wh=decision.price_per_wh,
                    )
                else:
                    choice = "BUY"
                    reason = (
                        f"Deficit {decision.quantity_wh} Wh & local price "
                        f"({expected_local_per_wh}) < retail ({retail_per_wh}) -> BUY @ {decision.price_per_wh} cr/Wh."
                    )
                    period_offers[hh_id] = Offer(
                        household_id=hh_id,
                        operation="buy",
                        quantity_wh=decision.quantity_wh,
                        limit_price=decision.price_per_wh,
                        price_per_wh=decision.price_per_wh,
                    )

                hh_snapshots[hh_id] = {
                    "household_id": hh_id,
                    "has_solar": has_solar[hh_id],
                    "consumption_wh": c_wh,
                    "generation_wh": g_wh,
                    "net_wh": net_wh,
                    "surplus_wh": surplus_by_hh[hh_id],
                    "deficit_wh": deficit_by_hh[hh_id],
                    "choice": choice,
                    "choice_reason": reason,
                    "offer_wh": decision.quantity_wh if decision else 0,
                    "limit_price_per_wh": decision.price_per_wh if decision else 0,
                }

            offers_by_period[period] = period_offers
            period_meta[period] = {
                "slot_start": slot_start.strftime("%Y-%m-%d %H:%M"),
                "time_label": slot_start.strftime("%H:%M"),
                "hh_snapshots": hh_snapshots,
                "surplus_by_hh": surplus_by_hh,
                "deficit_by_hh": deficit_by_hh,
                "gen_by_hh": gen_by_hh,
            }

        matches_by_period = build_matches(offers_by_period, seed)

        # Simulate settlement, conservation, ledger balances, and gas telemetry
        credits: dict[str, int] = {hh_id: INITIAL_CREDITS for hh_id in agents}
        cumulative_savings_credits: dict[str, int] = {hh_id: 0 for hh_id in agents}
        block_cursor = 2
        offer_id_cursor = 0

        timeline: list[dict[str, Any]] = []
        cum_local_wh = 0
        cum_grid_import_wh = 0
        cum_grid_export_wh = 0
        cum_gas = 0
        cum_trades = 0
        cum_offers = 0

        for period in selected_periods:
            meta = period_meta[period]
            offers = offers_by_period[period]
            period_matches = matches_by_period[period]
            credits_before = dict(credits)

            # Build OfferSubmitted packet descriptors
            submitted_packets: list[dict[str, Any]] = []
            offer_ids_map: dict[str, int] = {}
            for hh_id, off in offers.items():
                offer_ids_map[hh_id] = offer_id_cursor
                submitted_packets.append(
                    {
                        "offer_id": offer_id_cursor,
                        "block_number": block_cursor,
                        "household_id": hh_id,
                        "side": off.operation,
                        "quantity_wh": off.quantity_wh,
                        "price_per_wh": off.price_per_wh,
                        "gas_used": AVG_SUBMIT_GAS,
                    }
                )
                offer_id_cursor += 1
                block_cursor += 1

            # Settle matched P2P trades using EnergyMarket.sol integer midpoint rule
            settled_packets: list[dict[str, Any]] = []
            settled_records: list[SettledTradeRecord] = []
            local_sold_by_hh: dict[str, int] = {hh_id: 0 for hh_id in agents}
            local_bought_by_hh: dict[str, int] = {hh_id: 0 for hh_id in agents}
            local_wh = 0

            for seller_id, buyer_id, qty_wh in period_matches:
                p_sell = offers[seller_id].price_per_wh
                p_buy = offers[buyer_id].price_per_wh
                trade_price = p_sell + (p_buy - p_sell) // 2
                total_credits = qty_wh * trade_price

                credits[seller_id] += total_credits
                credits[buyer_id] -= total_credits
                local_sold_by_hh[seller_id] += qty_wh
                local_bought_by_hh[buyer_id] += qty_wh
                cumulative_savings_credits[seller_id] += qty_wh * (trade_price - fit_per_wh)
                cumulative_savings_credits[buyer_id] += qty_wh * (retail_per_wh - trade_price)
                local_wh += qty_wh

                settled_records.append(SettledTradeRecord(seller_id, buyer_id, qty_wh, trade_price))
                settled_packets.append(
                    {
                        "block_number": block_cursor,
                        "sell_offer_id": offer_ids_map[seller_id],
                        "buy_offer_id": offer_ids_map[buyer_id],
                        "seller_id": seller_id,
                        "buyer_id": buyer_id,
                        "quantity_wh": qty_wh,
                        "price_per_wh": trade_price,
                        "total_credits": total_credits,
                        "gas_used": AVG_SETTLE_GAS,
                    }
                )
                block_cursor += 1

            totals = energy_totals(offers.values(), local_wh, grid_enabled, retail_per_wh, fit_per_wh)

            # When rational agents abstain because expected_local_price fails their tariff bound,
            # compute true period energy totals directly from household surpluses/deficits.
            surplus_by_hh = meta["surplus_by_hh"]
            deficit_by_hh = meta["deficit_by_hh"]
            total_surplus = sum(surplus_by_hh.values())
            total_deficit = sum(deficit_by_hh.values())
            true_grid_export_wh = (total_surplus - local_wh) if grid_enabled else 0
            true_grid_import_wh = (total_deficit - local_wh) if grid_enabled else 0

            verify_period_energy_conservation(
                surplus_wh_by_hh=surplus_by_hh,
                deficit_wh_by_hh=deficit_by_hh,
                has_solar_by_hh=has_solar,
                generation_wh_by_hh=meta["gen_by_hh"],
                trades=settled_records,
                grid_enabled=grid_enabled,
                grid_import_wh=true_grid_import_wh,
                grid_export_wh=true_grid_export_wh,
            )
            money_check = verify_period_money_conservation(
                credits_before_by_hh=credits_before,
                credits_after_p2p_by_hh=credits,
                trades=settled_records,
            )

            # Gas telemetry: use exact recorded Anvil gas for 2012-12-01 default settings when available
            use_recorded = (
                day_str == "2012-12-01"
                and fit_per_wh == 80
                and retail_per_wh == 300
                and expected_local_per_wh == 190
                and period in self.recorded_anvil_day
            )
            if use_recorded:
                period_gas = self.recorded_anvil_day[period]["gas_used"]
                period_fee_wei = self.recorded_anvil_day[period]["fee_wei"]
            else:
                period_gas = len(submitted_packets) * AVG_SUBMIT_GAS + len(settled_packets) * AVG_SETTLE_GAS
                period_fee_wei = period_gas * AVG_GAS_PRICE_WEI

            # Build per-household enriched state + residual grid flow packets
            grid_packets: list[dict[str, Any]] = []
            hh_list: list[dict[str, Any]] = []
            for hh_id in agents:
                snap = dict(meta["hh_snapshots"][hh_id])
                sold = local_sold_by_hh[hh_id]
                bought = local_bought_by_hh[hh_id]
                rem_surplus = snap["surplus_wh"] - sold
                rem_deficit = snap["deficit_wh"] - bought
                grid_export_hh = rem_surplus if grid_enabled else 0
                grid_import_hh = rem_deficit if grid_enabled else 0

                if grid_export_hh > 0:
                    grid_packets.append(
                        {"household_id": hh_id, "direction": "export", "quantity_wh": grid_export_hh}
                    )
                elif grid_import_hh > 0:
                    grid_packets.append(
                        {"household_id": hh_id, "direction": "import", "quantity_wh": grid_import_hh}
                    )

                snap.update(
                    {
                        "local_sold_wh": sold,
                        "local_bought_wh": bought,
                        "grid_export_wh": grid_export_hh,
                        "grid_import_wh": grid_import_hh,
                        "credits_before": credits_before[hh_id],
                        "credits_after": credits[hh_id],
                        "credits_delta": credits[hh_id] - credits_before[hh_id],
                        "cumulative_p2p_savings_credits": cumulative_savings_credits[hh_id],
                    }
                )
                hh_list.append(snap)

            cum_local_wh += local_wh
            cum_grid_import_wh += true_grid_import_wh
            cum_grid_export_wh += true_grid_export_wh
            cum_gas += period_gas
            cum_trades += len(settled_packets)
            cum_offers += len(submitted_packets)

            timeline.append(
                {
                    "period": period,
                    "slot_start": meta["slot_start"],
                    "time_label": meta["time_label"],
                    "summary": {
                        "supply_wh": total_surplus,
                        "demand_wh": total_deficit,
                        "local_wh": local_wh,
                        "grid_import_wh": true_grid_import_wh,
                        "grid_export_wh": true_grid_export_wh,
                        "offer_count": len(submitted_packets),
                        "trade_count": len(settled_packets),
                        "gas_used": period_gas,
                        "fee_eth": round(period_fee_wei / 1e18, 6),
                        "cum_local_wh": cum_local_wh,
                        "cum_grid_import_wh": cum_grid_import_wh,
                        "cum_grid_export_wh": cum_grid_export_wh,
                        "cum_gas": cum_gas,
                        "cum_trades": cum_trades,
                        "cum_offers": cum_offers,
                    },
                    "conservation": {
                        "energy_valid": True,
                        "money_valid": True,
                        "total_credits": money_check["total_credits_after_p2p"],
                        "zero_sum_delta": money_check["total_credits_after_p2p"] - money_check["total_credits_before"],
                        "p2p_turnover_credits": money_check["p2p_turnover_credits"],
                    },
                    "households": hh_list,
                    "offers": submitted_packets,
                    "trades": settled_packets,
                    "grid_flows": grid_packets,
                }
            )

        return {
            "config": {
                "day": day_str,
                "preset": preset,
                "n_periods": len(timeline),
                "feed_in_tariff_per_wh": fit_per_wh,
                "retail_price_per_wh": retail_per_wh,
                "expected_local_price_per_wh": expected_local_per_wh,
                "grid_enabled": grid_enabled,
                "seed": seed,
            },
            "timeline": timeline,
        }

    def execute_live_anvil_period(self, period: int) -> dict[str, Any]:
        """Submit and settle one real period directly against the running Anvil node."""
        from test_submit_sell_offer import load_contract, submit_offer
        from test_submit_period_offers import load_registered_households
        from market_test_helpers import settle_period

        status = self.anvil_status()
        if not status["connected"] or not status["contract_deployed"]:
            raise RuntimeError(
                "Live Anvil node or EnergyMarket contract is unavailable. "
                "Start Anvil and deploy EnergyMarket.sol first."
            )

        scale = int(self.market_params["integer_price_scale"])
        fit_per_wh = to_credits_per_wh(int(self.market_params["feed_in_tariff_int"]), scale)
        retail_per_wh = to_credits_per_wh(int(self.market_params["retail_price_int"]), scale)
        local_per_wh = to_credits_per_wh(int(self.market_params["local_price_int"]), scale)
        min_kwh = float(self.market_params["min_offer_energy_kwh"])
        min_wh = max(1, int(round(min_kwh * WH_PER_KWH)))

        slot_str = self.period_map[period]
        slot_start = datetime.fromisoformat(slot_str)
        cons_row = self.cons_kwh.loc[slot_start]
        gen_row = self.gen_kwh.loc[slot_start]

        web3, contract = load_contract()
        hh_ids = [str(r["household_id"]) for _, r in self.manifest.iterrows()]
        onchain_households = load_registered_households(web3, contract, hh_ids)

        offers: dict[str, Offer] = {}
        for _, row in self.manifest.iterrows():
            hh_id = str(row["household_id"])
            agent = Household(
                name=hh_id,
                address=onchain_households[hh_id].address,
                contract=contract,
                has_solar=bool(row["has_solar"]),
                feed_in_tariff_per_wh=fit_per_wh,
                retail_price_per_wh=retail_per_wh,
                min_offer_wh=min_wh,
            )
            net_kwh = float(gen_row[hh_id]) - float(cons_row[hh_id])
            net_wh = int(round(net_kwh * WH_PER_KWH))
            if abs(net_kwh) < min_kwh or net_wh == 0:
                continue
            dec_c, dec_g = (0, net_wh) if net_wh >= 0 else (-net_wh, 0)
            dec = agent.decide_offer(dec_c, dec_g, expected_local_price_per_wh=local_per_wh)
            if dec is not None:
                offers[hh_id] = Offer(hh_id, dec.side, dec.quantity_wh, dec.price_per_wh, dec.price_per_wh)

        credits_before = {hh_id: onchain_households[hh_id].credit_balance() for hh_id in hh_ids}
        published: dict[str, dict[str, Any]] = {}
        offer_gas = 0
        offer_fee_wei = 0
        for hh_id, off in offers.items():
            res = submit_offer(
                web3,
                contract,
                household=onchain_households[hh_id],
                operation=off.operation,
                quantity_wh=off.quantity_wh,
                price_per_wh=off.price_per_wh,
            )
            published[hh_id] = res
            offer_gas += res["gas_used"]
            offer_fee_wei += res["gas_used"] * res["gas_price_wei"]

        matches = build_matches({period: offers}, int(self.market_params["random_seed"]))[period]
        local_wh, trade_gas, trade_fee_wei = settle_period(web3, contract, published, matches)
        credits_after = {hh_id: onchain_households[hh_id].credit_balance() for hh_id in hh_ids}

        return {
            "period": period,
            "slot_start": slot_str,
            "offers_submitted": len(published),
            "trades_settled": len(matches),
            "local_wh": local_wh,
            "total_gas": offer_gas + trade_gas,
            "total_fee_eth": round((offer_fee_wei + trade_fee_wei) / 1e18, 6),
            "total_credits_before": sum(credits_before.values()),
            "total_credits_after": sum(credits_after.values()),
            "zero_sum_verified": sum(credits_before.values()) == sum(credits_after.values()),
            "sample_tx_hashes": [published[k]["transaction_hash"] for k in list(published)[:5]],
        }


def make_handler(store: SimulationDataStore) -> type[BaseHTTPRequestHandler]:
    class BiasChainWebHandler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, file_path: Path) -> None:
            if not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/api/meta":
                self._send_json(HTTPStatus.OK, store.metadata_payload())
                return
            if parsed.path == "/api/health":
                self._send_json(HTTPStatus.OK, {"status": "ok", "anvil": store.anvil_status()})
                return
            rel = "index.html" if parsed.path in ("/", "") else parsed.path.lstrip("/")
            target = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            self._send_file(target)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw_body.decode("utf-8"))
            except json.JSONDecodeError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
                return

            if parsed.path == "/api/simulate":
                try:
                    result = store.run_simulation(body)
                except (KeyError, ValueError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, result)
                return

            if parsed.path == "/api/anvil_step":
                try:
                    period = int(body["period"])
                    result = store.execute_live_anvil_period(period)
                except (KeyError, ValueError, RuntimeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, result)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def log_message(self, format: str, *args: Any) -> None:
            # Keep console output clean
            return

    return BiasChainWebHandler


def serve(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    store = SimulationDataStore()
    server = ThreadingHTTPServer((host, port), make_handler(store))
    return server
