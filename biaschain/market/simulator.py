"""Fast in-process EVM-parity mirror of EnergyMarket.sol for offline tests and sweeps."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class _SimOffer:
    household_id: str
    side: str
    remaining_wh: int
    price_per_wh: int
    period: int


class PythonMarketBackend:
    """In-process Python mirror enforcing exact EnergyMarket.sol rules without RPC overhead."""

    def __init__(
        self,
        *,
        household_ids: list[str],
        initial_credits: int,
        default_enrolment: str,
        pricing_mode: str,
        fixed_price_per_wh: int,
        initial_local_price_per_wh: int,
    ) -> None:
        if len(household_ids) < 2:
            raise ValueError("At least two households are required.")
        if initial_credits <= 0:
            raise ValueError("Initial credits must be positive.")
        if initial_local_price_per_wh <= 0:
            raise ValueError("Initial local price must be positive.")
        if pricing_mode == "fixed" and fixed_price_per_wh <= 0:
            raise ValueError("Fixed price must be positive.")

        self.household_ids = list(household_ids)
        self.total_households = len(self.household_ids)
        self.default_enrolment = default_enrolment
        self.pricing_mode = pricing_mode
        self.fixed_price_per_wh = int(fixed_price_per_wh)
        self.last_local_price_per_wh = int(initial_local_price_per_wh)
        self.current_day_local_wh = 0
        self.current_day_local_credits = 0
        self.deploy_gas = 0
        self.deploy_fee_wei = 0

        start_enrolled = default_enrolment == "opt_out"
        self.enrolled: dict[str, bool] = {hh: start_enrolled for hh in self.household_ids}
        self.credits: dict[str, int] = {hh: int(initial_credits) for hh in self.household_ids}
        self.offers: list[_SimOffer] = []
        self.published_days: set[int] = set()

    @property
    def contract_address(self) -> str:
        return "python-simulator"

    @property
    def enrolled_count(self) -> int:
        return sum(1 for v in self.enrolled.values() if v)

    def opt_in(self, hh_id: str) -> tuple[int, int]:
        if hh_id not in self.enrolled:
            raise ValueError(f"Unknown household: {hh_id}")
        self.enrolled[hh_id] = True
        return 0, 0

    def opt_out(self, hh_id: str) -> tuple[int, int]:
        if hh_id not in self.enrolled:
            raise ValueError(f"Unknown household: {hh_id}")
        self.enrolled[hh_id] = False
        return 0, 0

    def is_enrolled(self, hh_id: str) -> bool:
        return bool(self.enrolled[hh_id])

    def enrolled_map(self) -> dict[str, bool]:
        return dict(self.enrolled)

    def get_transparency(self) -> tuple[float, int]:
        share_bps = (self.enrolled_count * 10_000) // self.total_households
        return share_bps / 10_000.0, self.last_local_price_per_wh

    def submit_offer(
        self,
        *,
        period: int,
        hh_id: str,
        side: str,
        quantity_wh: int,
        price_per_wh: int,
    ) -> dict[str, Any]:
        if hh_id not in self.enrolled:
            raise ValueError(f"Unknown household: {hh_id}")
        if not self.enrolled[hh_id]:
            raise RuntimeError(f"Household not enrolled: {hh_id}")
        if quantity_wh <= 0 or price_per_wh <= 0:
            raise ValueError("Quantity and price must be positive.")

        if side == "buy":
            eff_price = self.fixed_price_per_wh if self.pricing_mode == "fixed" else int(price_per_wh)
            if quantity_wh > self.credits[hh_id] // eff_price:
                raise RuntimeError(f"Insufficient credits for {hh_id}")

        offer_id = len(self.offers)
        self.offers.append(
            _SimOffer(
                household_id=hh_id,
                side=side,
                remaining_wh=int(quantity_wh),
                price_per_wh=int(price_per_wh),
                period=int(period),
            )
        )
        return {
            "household": hh_id,
            "household_address": hh_id,
            "offer_id": offer_id,
            "operation": side,
            "quantity_wh": int(quantity_wh),
            "price_per_wh": int(price_per_wh),
            "gas_used": 0,
            "fee_wei": 0,
            "block_number": 0,
            "transaction_hash": "",
        }

    def settle_pair(
        self,
        seller_pub: dict[str, Any],
        buyer_pub: dict[str, Any],
        expected_qty_wh: int,
    ) -> dict[str, Any]:
        sell_id = int(seller_pub["offer_id"])
        buy_id = int(buyer_pub["offer_id"])
        sell_offer = self.offers[sell_id]
        buy_offer = self.offers[buy_id]
        if sell_offer.side != "sell" or buy_offer.side != "buy":
            raise RuntimeError("Expected a sell and a buy offer.")
        if sell_offer.remaining_wh <= 0 or buy_offer.remaining_wh <= 0:
            raise RuntimeError("Offer already filled.")
        if sell_offer.period != buy_offer.period:
            raise RuntimeError("Offers from different periods.")
        if sell_offer.household_id == buy_offer.household_id:
            raise RuntimeError("Households cannot trade with themselves.")

        if self.pricing_mode == "pair_midpoint":
            if buy_offer.price_per_wh < sell_offer.price_per_wh:
                raise RuntimeError("Buy price is below sell price.")
            trade_price = sell_offer.price_per_wh + (buy_offer.price_per_wh - sell_offer.price_per_wh) // 2
        else:
            trade_price = self.fixed_price_per_wh

        qty_wh = min(sell_offer.remaining_wh, buy_offer.remaining_wh)
        if qty_wh != expected_qty_wh:
            raise RuntimeError(f"Quantity mismatch: {qty_wh} != {expected_qty_wh}")

        total_credits = qty_wh * trade_price
        if qty_wh > self.credits[buy_offer.household_id] // trade_price:
            raise RuntimeError("Insufficient buyer credits.")

        sell_offer.remaining_wh -= qty_wh
        buy_offer.remaining_wh -= qty_wh
        self.credits[buy_offer.household_id] -= total_credits
        self.credits[sell_offer.household_id] += total_credits
        self.current_day_local_wh += qty_wh
        self.current_day_local_credits += total_credits

        return {
            "seller": sell_offer.household_id,
            "buyer": buy_offer.household_id,
            "sell_offer_id": sell_id,
            "buy_offer_id": buy_id,
            "quantity_wh": qty_wh,
            "price_per_wh": trade_price,
            "total_credits": total_credits,
            "gas_used": 0,
            "fee_wei": 0,
            "block_number": 0,
            "transaction_hash": "",
        }

    def publish_daily_stats(self, day_index: int) -> tuple[float, int, int, int]:
        if day_index in self.published_days:
            raise RuntimeError(f"Day {day_index} already published.")
        self.published_days.add(day_index)
        share_bps = (self.enrolled_count * 10_000) // self.total_households
        avg_price = (
            self.current_day_local_credits // self.current_day_local_wh
            if self.current_day_local_wh > 0
            else self.last_local_price_per_wh
        )
        self.last_local_price_per_wh = avg_price
        self.current_day_local_wh = 0
        self.current_day_local_credits = 0
        return share_bps / 10_000.0, avg_price, 0, 0

    def credit_balances(self) -> dict[str, int]:
        return dict(self.credits)
