"""Agent-based Household model and rational price-only decision rule for BiasChain."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pandas as pd
from web3 import Web3


@dataclass(frozen=True)
class OfferDecision:
    """Result of a household's per-period decision chain."""

    household_id: str
    side: str  # "buy" or "sell"
    quantity_wh: int
    price_per_wh: int
    net_wh: int


class DecisionPolicy(Protocol):
    """Modular decision policy interface (extensible for Week 3 behavioural biases)."""

    def decide(
        self,
        *,
        household_id: str,
        net_wh: int,
        feed_in_tariff_per_wh: int,
        retail_price_per_wh: int,
        local_price_per_wh: int | None,
        min_offer_wh: int,
    ) -> OfferDecision | None:
        ...


class RationalPriceRule:
    """Baseline price-only rational decision rule.

    - Sells locally iff ``net_wh >= min_offer_wh`` and expected local price > feed-in tariff,
      offering full surplus at reservation price ``feed_in_tariff_per_wh``.
    - Buys locally iff ``net_wh <= -min_offer_wh`` and expected local price < retail price,
      offering full deficit at reservation price ``retail_price_per_wh``.
    - Otherwise abstains from the local market (settles directly with the grid).
    """

    def decide(
        self,
        *,
        household_id: str,
        net_wh: int,
        feed_in_tariff_per_wh: int,
        retail_price_per_wh: int,
        local_price_per_wh: int | None,
        min_offer_wh: int,
    ) -> OfferDecision | None:
        if abs(net_wh) < min_offer_wh:
            return None

        if net_wh > 0:
            if local_price_per_wh is not None and local_price_per_wh <= feed_in_tariff_per_wh:
                return None
            return OfferDecision(
                household_id=household_id,
                side="sell",
                quantity_wh=int(net_wh),
                price_per_wh=int(feed_in_tariff_per_wh),
                net_wh=int(net_wh),
            )

        # net_wh < 0 -> energy deficit
        if local_price_per_wh is not None and local_price_per_wh >= retail_price_per_wh:
            return None
        return OfferDecision(
            household_id=household_id,
            side="buy",
            quantity_wh=int(-net_wh),
            price_per_wh=int(retail_price_per_wh),
            net_wh=int(net_wh),
        )


class Household:
    """Household agent supporting both offline decision-making and on-chain Web3 transactions."""

    def __init__(
        self,
        name: str,
        address: str | None = None,
        contract=None,
        *,
        has_solar: bool = False,
        feed_in_tariff_per_wh: int = 80,
        retail_price_per_wh: int = 300,
        min_offer_wh: int = 1,
        policy: DecisionPolicy | None = None,
    ):
        self.name = name
        self.address = Web3.to_checksum_address(address) if address is not None else None
        self._contract = contract
        self.has_solar = bool(has_solar)
        self.feed_in_tariff_per_wh = int(feed_in_tariff_per_wh)
        self.retail_price_per_wh = int(retail_price_per_wh)
        self.min_offer_wh = int(min_offer_wh)
        self.policy: DecisionPolicy = policy if policy is not None else RationalPriceRule()

    def decide_offer(
        self,
        consumption_wh: int,
        generation_wh: int = 0,
        expected_local_price_per_wh: int | None = None,
    ) -> OfferDecision | None:
        """Evaluate the household's period energy state and return a local offer or None."""
        if consumption_wh < 0 or generation_wh < 0:
            raise ValueError(
                f"Negative energy values for {self.name}: "
                f"consumption_wh={consumption_wh}, generation_wh={generation_wh}"
            )
        if not self.has_solar and generation_wh != 0:
            raise ValueError(
                f"Non-solar household {self.name} cannot have positive generation_wh={generation_wh}."
            )

        net_wh = int(generation_wh) - int(consumption_wh)
        return self.policy.decide(
            household_id=self.name,
            net_wh=net_wh,
            feed_in_tariff_per_wh=self.feed_in_tariff_per_wh,
            retail_price_per_wh=self.retail_price_per_wh,
            local_price_per_wh=expected_local_price_per_wh,
            min_offer_wh=self.min_offer_wh,
        )

    def submit_decision(self, decision: OfferDecision | None, *, period: int = 0):
        """Submit an OfferDecision on-chain via EnergyMarket.sol."""
        if decision is None:
            return None
        if decision.side == "buy":
            return self.submit_buy_offer(decision.quantity_wh, decision.price_per_wh, period=period)
        if decision.side == "sell":
            return self.submit_sell_offer(decision.quantity_wh, decision.price_per_wh, period=period)
        raise ValueError(f"Unsupported offer side: {decision.side!r}")

    # Contract uses 0 for buy and 1 for sell.
    def submit_buy_offer(self, quantity_wh: int, max_price_per_wh: int, *, period: int = 0):
        return self._submit_offer(0, quantity_wh, max_price_per_wh, period=period)

    def submit_sell_offer(self, quantity_wh: int, price_per_wh: int, *, period: int = 0):
        return self._submit_offer(1, quantity_wh, price_per_wh, period=period)

    def opt_in(self):
        if self._contract is None or self.address is None:
            raise RuntimeError(f"Household {self.name} is not connected to an on-chain contract.")
        return self._contract.functions.optIn().transact({"from": self.address})

    def opt_out(self):
        if self._contract is None or self.address is None:
            raise RuntimeError(f"Household {self.name} is not connected to an on-chain contract.")
        return self._contract.functions.optOut().transact({"from": self.address})

    def is_enrolled(self, block_identifier="latest") -> bool:
        if self._contract is None or self.address is None:
            raise RuntimeError(f"Household {self.name} is not connected to an on-chain contract.")
        return bool(self._contract.functions.enrolled(self.address).call(block_identifier=block_identifier))

    def credit_balance(self, block_identifier="latest") -> int:
        if self._contract is None or self.address is None:
            raise RuntimeError(f"Household {self.name} is not connected to an on-chain contract.")
        return self._contract.functions.creditsOf(self.address).call(block_identifier=block_identifier)

    def _submit_offer(self, side: int, quantity_wh: int, price_per_wh: int, *, period: int = 0):
        if self._contract is None or self.address is None:
            raise RuntimeError(f"Household {self.name} is not connected to an on-chain contract.")
        return self._contract.functions.submitOffer(period, side, quantity_wh, price_per_wh).transact(
            {"from": self.address}
        )


def load_rational_neighbourhood(
    data_outputs_dir: Path,
    processed_dir: Path,
    *,
    addresses: dict[str, str] | None = None,
    contract=None,
) -> tuple[dict[str, Household], pd.DataFrame, pd.DataFrame, dict]:
    """Instantiate 50 rational Household agents and load their Wh profiles + market params."""
    manifest = pd.read_csv(data_outputs_dir / "reports" / "neighbourhood_manifest.csv")
    cons_kwh = pd.read_parquet(processed_dir / "neighbourhood_consumption_kwh.parquet")
    gen_kwh = pd.read_parquet(processed_dir / "neighbourhood_generation_kwh.parquet")
    market_params = json.loads(
        (data_outputs_dir / "offers" / "market_params.json").read_text(encoding="utf-8")
    )

    scale = int(market_params["integer_price_scale"])
    credits_per_aud = 1_000_000
    wh_per_kwh = 1_000
    fit_per_wh = (int(market_params["feed_in_tariff_int"]) * credits_per_aud) // (scale * wh_per_kwh)
    retail_per_wh = (int(market_params["retail_price_int"]) * credits_per_aud) // (scale * wh_per_kwh)
    min_offer_wh = max(1, int(round(float(market_params["min_offer_energy_kwh"]) * wh_per_kwh)))

    agents: dict[str, Household] = {}
    for _, row in manifest.iterrows():
        hh_id = str(row["household_id"])
        addr = addresses[hh_id] if addresses is not None else None
        agents[hh_id] = Household(
            name=hh_id,
            address=addr,
            contract=contract,
            has_solar=bool(row["has_solar"]),
            feed_in_tariff_per_wh=fit_per_wh,
            retail_price_per_wh=retail_per_wh,
            min_offer_wh=min_offer_wh,
            policy=RationalPriceRule(),
        )

    return agents, cons_kwh, gen_kwh, market_params
