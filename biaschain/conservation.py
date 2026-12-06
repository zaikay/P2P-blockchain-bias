"""Energy and money conservation verification helpers for BiasChain Week 2."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SettledTradeRecord:
    """Normalized representation of a settled P2P trade."""

    seller_id: str
    buyer_id: str
    quantity_wh: int
    price_per_wh: int

    @property
    def total_credits(self) -> int:
        return self.quantity_wh * self.price_per_wh


def verify_period_energy_conservation(
    *,
    surplus_wh_by_hh: dict[str, int],
    deficit_wh_by_hh: dict[str, int],
    has_solar_by_hh: dict[str, bool],
    generation_wh_by_hh: dict[str, int],
    trades: list[SettledTradeRecord],
    grid_enabled: bool,
    grid_import_wh: int,
    grid_export_wh: int,
) -> dict[str, int]:
    """Assert strict per-household and neighbourhood energy conservation for one period.

    Invariants enforced:
    1. Non-solar households have generation_wh == 0 and surplus_wh == 0.
    2. Mutual exclusion: surplus_wh[hh] > 0 and deficit_wh[hh] > 0 is impossible.
    3. Local sold per seller <= surplus[hh]; local bought per buyer <= deficit[hh].
    4. Sum(local_sold) == Sum(local_bought) == local_wh.
    5. Zero-surplus invariant: if Sum(surplus) == 0, then local_wh == 0 and len(trades) == 0.
    6. Exact grid conservation:
         - grid_import_wh == Sum(deficit) - local_wh (if grid_enabled else 0)
         - grid_export_wh == Sum(surplus) - local_wh (if grid_enabled else 0)
    """
    all_hh = set(surplus_wh_by_hh) | set(deficit_wh_by_hh)
    if set(has_solar_by_hh) != all_hh or set(generation_wh_by_hh) != all_hh:
        raise AssertionError("Household key mismatch across period energy maps.")

    local_sold: dict[str, int] = {hh: 0 for hh in all_hh}
    local_bought: dict[str, int] = {hh: 0 for hh in all_hh}

    for hh in all_hh:
        gen = generation_wh_by_hh[hh]
        surplus = surplus_wh_by_hh[hh]
        deficit = deficit_wh_by_hh[hh]
        if gen < 0 or surplus < 0 or deficit < 0:
            raise AssertionError(f"Negative energy quantity for {hh}: gen={gen}, surplus={surplus}, deficit={deficit}")
        if not has_solar_by_hh[hh] and (gen != 0 or surplus != 0):
            raise AssertionError(f"Non-solar household {hh} has generation={gen}, surplus={surplus}.")
        if surplus > 0 and deficit > 0:
            raise AssertionError(f"Household {hh} has both surplus ({surplus}) and deficit ({deficit}).")

    for trade in trades:
        if trade.quantity_wh <= 0:
            raise AssertionError(f"Non-positive trade quantity: {trade}")
        if trade.seller_id == trade.buyer_id:
            raise AssertionError(f"Self-trade detected for {trade.seller_id}.")
        local_sold[trade.seller_id] += trade.quantity_wh
        local_bought[trade.buyer_id] += trade.quantity_wh

    for hh in all_hh:
        if local_sold[hh] > surplus_wh_by_hh[hh]:
            raise AssertionError(
                f"Seller {hh} sold {local_sold[hh]} Wh > surplus {surplus_wh_by_hh[hh]} Wh."
            )
        if local_bought[hh] > deficit_wh_by_hh[hh]:
            raise AssertionError(
                f"Buyer {hh} bought {local_bought[hh]} Wh > deficit {deficit_wh_by_hh[hh]} Wh."
            )

    total_sold = sum(local_sold.values())
    total_bought = sum(local_bought.values())
    if total_sold != total_bought:
        raise AssertionError(f"Local trade imbalance: sold={total_sold} Wh != bought={total_bought} Wh.")

    total_supply = sum(surplus_wh_by_hh.values())
    total_demand = sum(deficit_wh_by_hh.values())
    if total_supply == 0 and (total_sold != 0 or len(trades) != 0):
        raise AssertionError(f"Zero solar surplus period had {total_sold} Wh local trades.")

    leftover_supply = total_supply - total_sold
    leftover_demand = total_demand - total_bought
    expected_export = leftover_supply if grid_enabled else 0
    expected_import = leftover_demand if grid_enabled else 0

    if grid_export_wh != expected_export:
        raise AssertionError(f"Grid export mismatch: got {grid_export_wh}, expected {expected_export}.")
    if grid_import_wh != expected_import:
        raise AssertionError(f"Grid import mismatch: got {grid_import_wh}, expected {expected_import}.")

    return {
        "supply_wh": total_supply,
        "demand_wh": total_demand,
        "local_wh": total_sold,
        "grid_import_wh": grid_import_wh,
        "grid_export_wh": grid_export_wh,
    }


def verify_period_money_conservation(
    *,
    credits_before_by_hh: dict[str, int],
    credits_after_p2p_by_hh: dict[str, int],
    trades: list[SettledTradeRecord],
    grid_import_credits: int = 0,
    grid_export_credits: int = 0,
    credits_after_grid_by_hh: dict[str, int] | None = None,
) -> dict[str, int]:
    """Assert strict credit conservation across P2P settlement and optional grid settlement.

    Invariants enforced:
    1. Every household credit balance remains >= 0.
    2. Sum of household credits is strictly conserved across P2P trades (zero-sum).
    3. Every household's exact credit delta equals (sales revenue - purchase expenditure).
    4. When grid settlement balances are provided, total delta equals (grid_export_credits - grid_import_credits).
    """
    if set(credits_before_by_hh) != set(credits_after_p2p_by_hh):
        raise AssertionError("Household set mismatch between before/after P2P credit maps.")

    expected_p2p_delta: dict[str, int] = {hh: 0 for hh in credits_before_by_hh}
    for trade in trades:
        if trade.price_per_wh <= 0 or trade.quantity_wh <= 0:
            raise AssertionError(f"Invalid trade pricing or quantity: {trade}")
        expected_p2p_delta[trade.seller_id] += trade.total_credits
        expected_p2p_delta[trade.buyer_id] -= trade.total_credits

    for hh, before in credits_before_by_hh.items():
        after = credits_after_p2p_by_hh[hh]
        if before < 0 or after < 0:
            raise AssertionError(f"Negative credit balance for {hh}: before={before}, after={after}.")
        actual_delta = after - before
        if actual_delta != expected_p2p_delta[hh]:
            raise AssertionError(
                f"Credit delta mismatch for {hh}: actual={actual_delta}, expected={expected_p2p_delta[hh]}."
            )

    total_before = sum(credits_before_by_hh.values())
    total_after_p2p = sum(credits_after_p2p_by_hh.values())
    if total_before != total_after_p2p:
        raise AssertionError(
            f"P2P credit conservation violated: before={total_before} != after={total_after_p2p}."
        )

    if credits_after_grid_by_hh is not None:
        total_after_grid = sum(credits_after_grid_by_hh.values())
        expected_net_grid_delta = grid_export_credits - grid_import_credits
        actual_net_delta = total_after_grid - total_before
        if actual_net_delta != expected_net_grid_delta:
            raise AssertionError(
                f"Grid-inclusive money conservation violated: "
                f"actual_delta={actual_net_delta} != expected={expected_net_grid_delta}."
            )

    return {
        "total_credits_before": total_before,
        "total_credits_after_p2p": total_after_p2p,
        "p2p_turnover_credits": sum(t.total_credits for t in trades),
    }
