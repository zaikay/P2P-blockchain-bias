"""Version 1 cognitive bias modules, nudge interactions, and mixed-population assignment."""

from __future__ import annotations

import random

from biaschain.behaviours.base import BehaviouralPolicy, MarketContext
from biaschain.scenario import BiasDials, PopulationCohort

CREDITS_PER_AUD = 1_000_000
WH_PER_KWH = 1_000
CREDITS_PER_WH_PER_AUD_KWH = CREDITS_PER_AUD // WH_PER_KWH


class StatusQuoHerdingParticipation:
    """Step 1 bias: status quo switching threshold lowered by on-chain herding & neighbour comparison.

    - When ``currently_enrolled`` is False, joins iff ``expected_gain_credits > T_eff``.
    - When ``currently_enrolled`` is True (e.g. opt-out default), stays enrolled iff ``expected_gain_credits > 0``.
    - Effective threshold: ``T_eff = threshold_credits * max(0, 1 - k * h * enrolled_share)``.
    - Neutral dial: ``threshold_credits = 0`` and ``herding_h = 0`` (always joins when gain > 0).
    """

    def __init__(self, *, threshold_credits: int = 0, herding_h: float = 0.0) -> None:
        if threshold_credits < 0:
            raise ValueError(f"threshold_credits must be >= 0, got {threshold_credits}")
        if not (0.0 <= herding_h <= 1.0):
            raise ValueError(f"herding_h must be in [0, 1], got {herding_h}")
        self.threshold_credits = int(threshold_credits)
        self.herding_h = float(herding_h)

    def should_participate(self, expected_gain_credits: int, ctx: MarketContext) -> bool:
        if expected_gain_credits <= 0:
            return False
        if ctx.currently_enrolled:
            return True
        social_multiplier = max(0.0, 1.0 - ctx.neighbour_comparison_k * self.herding_h * ctx.enrolled_share)
        effective_threshold = self.threshold_credits * social_multiplier
        return expected_gain_credits > effective_threshold


class LossAversionQuantity:
    """Step 2 bias: prospect-theoretic loss aversion + endowment on sell-side surplus.

    - Sellers offer full surplus locally iff
      ``(p - feed_in) - (lambda - 1) * max(0, r_framed - p) > 0``,
      where ``p = expected_local_price_per_wh`` and
      ``r_framed = prev_day_local_price - phi * (prev_day_local_price - feed_in)``.
    - Neutral dial: ``loss_aversion_lambda = 1.0`` (reduces to ``p > feed_in``).
    """

    def __init__(self, *, loss_aversion_lambda: float = 1.0) -> None:
        if loss_aversion_lambda < 1.0:
            raise ValueError(f"loss_aversion_lambda must be >= 1.0, got {loss_aversion_lambda}")
        self.loss_aversion_lambda = float(loss_aversion_lambda)

    def decide_quantity(self, net_wh: int, ctx: MarketContext) -> int:
        if abs(net_wh) < ctx.min_offer_wh:
            return 0

        if net_wh < 0:
            if ctx.expected_local_price_per_wh >= ctx.retail_price_per_wh:
                return 0
            return int(-net_wh)

        # net_wh > 0 (surplus)
        p = float(ctx.expected_local_price_per_wh)
        fit = float(ctx.feed_in_tariff_per_wh)
        r = float(ctx.prev_day_local_price_per_wh)
        r_framed = r - ctx.loss_framing_phi * (r - fit)

        utility = (p - fit) - (self.loss_aversion_lambda - 1.0) * max(0.0, r_framed - p)
        if utility <= 0.0:
            return 0
        return int(net_wh)


class AnchoringPrice:
    """Step 3 bias: offered price anchored toward a reference tariff.

    - ``price = round((1 - w) * rational_price + w * anchor)``
    - Seller rational price = ``feed_in_tariff``; default anchor = ``retail_price``.
    - Buyer rational price = ``retail_price``; default anchor = ``feed_in_tariff``.
    - Neutral dial: ``anchoring_w = 0.0``.
    """

    def __init__(
        self,
        *,
        anchoring_w: float = 0.0,
        seller_anchor_per_wh: int | None = None,
        buyer_anchor_per_wh: int | None = None,
    ) -> None:
        if not (0.0 <= anchoring_w <= 1.0):
            raise ValueError(f"anchoring_w must be in [0, 1], got {anchoring_w}")
        self.anchoring_w = float(anchoring_w)
        self.seller_anchor_per_wh = seller_anchor_per_wh
        self.buyer_anchor_per_wh = buyer_anchor_per_wh

    def decide_price(self, side: str, ctx: MarketContext) -> int:
        if side == "sell":
            rational = ctx.feed_in_tariff_per_wh
            anchor = self.seller_anchor_per_wh if self.seller_anchor_per_wh is not None else ctx.retail_price_per_wh
        elif side == "buy":
            rational = ctx.retail_price_per_wh
            anchor = self.buyer_anchor_per_wh if self.buyer_anchor_per_wh is not None else ctx.feed_in_tariff_per_wh
        else:
            raise ValueError(f"Unsupported offer side: {side!r}")

        blended = (1.0 - self.anchoring_w) * rational + self.anchoring_w * anchor
        return max(1, int(round(blended)))


def build_policy_from_dials(dials: BiasDials) -> BehaviouralPolicy:
    """Construct a 3-step BehaviouralPolicy from YAML BiasDials."""
    threshold_credits = int(round(dials.status_quo_threshold_aud * CREDITS_PER_AUD))
    seller_anchor = (
        int(round(dials.anchoring_seller_anchor_aud_per_kwh * CREDITS_PER_WH_PER_AUD_KWH))
        if dials.anchoring_seller_anchor_aud_per_kwh is not None
        else None
    )
    buyer_anchor = (
        int(round(dials.anchoring_buyer_anchor_aud_per_kwh * CREDITS_PER_WH_PER_AUD_KWH))
        if dials.anchoring_buyer_anchor_aud_per_kwh is not None
        else None
    )
    return BehaviouralPolicy(
        participation=StatusQuoHerdingParticipation(
            threshold_credits=threshold_credits,
            herding_h=dials.herding_h,
        ),
        quantity=LossAversionQuantity(loss_aversion_lambda=dials.loss_aversion_lambda),
        price=AnchoringPrice(
            anchoring_w=dials.anchoring_w,
            seller_anchor_per_wh=seller_anchor,
            buyer_anchor_per_wh=buyer_anchor,
        ),
    )


def _allocate_counts(total: int, shares: list[float]) -> list[int]:
    """Allocate integer counts summing to ``total`` via largest-remainder apportionment."""
    raw = [s * total for s in shares]
    counts = [int(x) for x in raw]
    remainder = total - sum(counts)
    order = sorted(range(len(shares)), key=lambda i: -(raw[i] - counts[i]))
    for i in order[:remainder]:
        counts[i] += 1
    return counts


def assign_population_policies(
    household_ids: list[str],
    has_solar_by_hh: dict[str, bool],
    cohorts: list[PopulationCohort],
    seed: int,
) -> tuple[dict[str, BehaviouralPolicy], dict[str, str]]:
    """Assign each household a BehaviouralPolicy stratified by solar ownership."""
    if not cohorts:
        raise ValueError("At least one population cohort is required.")

    shares = [c.share for c in cohorts]
    solar_ids = sorted(hh for hh in household_ids if has_solar_by_hh[hh])
    non_solar_ids = sorted(hh for hh in household_ids if not has_solar_by_hh[hh])

    rng = random.Random(seed)
    rng.shuffle(solar_ids)
    rng.shuffle(non_solar_ids)

    # Round the neighbourhood totals first so rounding each solar group cannot distort cohort sizes.
    cohort_counts = _allocate_counts(len(household_ids), shares)
    solar_counts = (
        _allocate_counts(len(solar_ids), [count / len(household_ids) for count in cohort_counts])
        if solar_ids
        else [0] * len(cohorts)
    )
    non_solar_counts = [total - solar for total, solar in zip(cohort_counts, solar_counts)]

    policies: dict[str, BehaviouralPolicy] = {}
    cohort_labels: dict[str, str] = {}

    for group_ids, counts in ((solar_ids, solar_counts), (non_solar_ids, non_solar_counts)):
        cursor = 0
        for cohort, count in zip(cohorts, counts):
            for hh_id in group_ids[cursor : cursor + count]:
                policies[hh_id] = build_policy_from_dials(cohort.biases)
                cohort_labels[hh_id] = cohort.name
            cursor += count

    return policies, cohort_labels
