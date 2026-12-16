"""3-step household decision pipeline (take part? -> quantity -> price) and extension protocols."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from biaschain.households import OfferDecision


@dataclass(frozen=True)
class MarketContext:
    """Per-period/review-window market context exposed to household decision rules."""

    feed_in_tariff_per_wh: int
    retail_price_per_wh: int
    expected_local_price_per_wh: int
    prev_day_local_price_per_wh: int
    enrolled_share: float
    currently_enrolled: bool
    min_offer_wh: int
    neighbour_comparison_k: float = 1.0
    loss_framing_phi: float = 0.0


class ParticipationRule(Protocol):
    """Step 1 hook: decide whether a household takes part in the local market."""

    def should_participate(self, expected_gain_credits: int, ctx: MarketContext) -> bool:
        ...


class QuantityRule(Protocol):
    """Step 2 hook: decide how many Wh to offer locally (0 means abstain / settle with grid)."""

    def decide_quantity(self, net_wh: int, ctx: MarketContext) -> int:
        ...


class PriceRule(Protocol):
    """Step 3 hook: decide the offer limit price in integer credits per Wh."""

    def decide_price(self, side: str, ctx: MarketContext) -> int:
        ...


class BehaviouralPolicy:
    """Composable 3-step decision policy: participation -> quantity -> price."""

    def __init__(
        self,
        *,
        participation: ParticipationRule,
        quantity: QuantityRule,
        price: PriceRule,
    ) -> None:
        self.participation = participation
        self.quantity = quantity
        self.price = price

    def evaluate_enrolment(self, expected_gain_credits: int, ctx: MarketContext) -> bool:
        """Step 1: evaluate whether the household should be enrolled for the review window."""
        return bool(self.participation.should_participate(expected_gain_credits, ctx))

    def decide(
        self,
        *,
        household_id: str,
        net_wh: int,
        ctx: MarketContext,
    ) -> OfferDecision | None:
        """Steps 2 & 3: given enrolment, determine offer quantity and price."""
        if not ctx.currently_enrolled:
            return None
        if abs(net_wh) < ctx.min_offer_wh:
            return None

        qty_wh = int(self.quantity.decide_quantity(net_wh, ctx))
        if qty_wh < ctx.min_offer_wh:
            return None

        side = "sell" if net_wh > 0 else "buy"
        price_per_wh = int(self.price.decide_price(side, ctx))
        if price_per_wh <= 0:
            raise ValueError(f"Non-positive offer price {price_per_wh} for {household_id}")

        return OfferDecision(
            household_id=household_id,
            side=side,
            quantity_wh=qty_wh,
            price_per_wh=price_per_wh,
            net_wh=int(net_wh),
        )
