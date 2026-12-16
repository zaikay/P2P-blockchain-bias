import argparse
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from biaschain.market.chain import (
    OFFER_SIDES,
    PROJECT_ROOT,
    WH_PER_KWH,
    append_result,
    load_contract,
    load_household_ids,
    load_market_params,
    load_offers_by_period,
    load_period_starts,
    load_registered_households,
    submit_offer,
    to_credits_per_wh,
)
from biaschain.market.matching import build_matches, load_matches
from biaschain.market.settlement import energy_totals, settle_period

DEFAULT_PERIOD = 16


def main():
    parser = argparse.ArgumentParser(description="Submit the Ausgrid offers for one period to local Anvil.")
    parser.add_argument("--period", type=int, default=DEFAULT_PERIOD, help="Period number (default: 16).")
    matching = parser.add_mutually_exclusive_group()
    matching.add_argument("--auto-match", action="store_true", help="Choose matching offers automatically by price.")
    matching.add_argument("--matches", type=Path, help="CSV with period,seller_id,buyer_id columns.")
    parser.add_argument("--grid", action="store_true", help="Use simulated grid trades for the remaining energy.")
    parser.add_argument("--dry-run", action="store_true", help="Check the offers without sending transactions.")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "outputs")
    args = parser.parse_args()
    if args.grid and not args.auto_match and args.matches is None:
        parser.error("--grid requires --auto-match or --matches.")

    try:
        household_ids = load_household_ids()
        slot_start = load_period_starts()[args.period]
        market_params = load_market_params()
        price_scale = market_params["integer_price_scale"]
        offers_by_period = load_offers_by_period([args.period], set(household_ids), price_scale)
        offers = offers_by_period[args.period].values()
        if not offers:
            raise ValueError(f"No offers found for period {args.period}.")
        matches = None
        if args.auto_match:
            matches = build_matches(offers_by_period, market_params["random_seed"])[args.period]
        elif args.matches is not None:
            matches = load_matches(args.matches, offers_by_period, allow_other_periods=True)[args.period]
        if matches is not None:
            retail_price = to_credits_per_wh(market_params["retail_price_int"], price_scale)
            feed_in_price = to_credits_per_wh(market_params["feed_in_tariff_int"], price_scale)
    except (OSError, KeyError, ValueError) as error:
        raise SystemExit(f"Cannot prepare offers: {error}") from error

    web3, contract = load_contract()
    households = load_registered_households(web3, contract, household_ids)

    # Simule chaque offre pour vérifier que le contrat l'accepterait.
    for offer in offers:
        contract.functions.submitOffer(OFFER_SIDES[offer.operation], offer.quantity_wh, offer.price_per_wh).call(
            {"from": households[offer.household_id].address}
        )

    counts = Counter(offer.operation for offer in offers)
    print(f"Period {args.period} ({slot_start}) — {len(households)} households mapped to Anvil accounts.")
    print(f"Checked {counts['buy']} buy offers and {counts['sell']} sell offers.")
    if args.auto_match:
        print(f"Automatic matching used seed {market_params['random_seed']}.")
    if matches is not None:
        print(f"Checked {len(matches)} pairs for settlement.")
        for seller, buyer, quantity_wh in matches:
            print(f"{seller} sells {quantity_wh} Wh to {buyer}.")
    # Avec --dry-run, le script s'arrête après les vérifications.
    if args.dry_run:
        return

    # Envoie chaque offre et garde son résultat dans le CSV, avec les soldes et les frais.
    csv_path = args.output_dir / "submit_period_offers.csv"
    run_id = uuid4().hex
    published = {}
    for offer in offers:
        result = submit_offer(
            web3,
            contract,
            household=households[offer.household_id],
            operation=offer.operation,
            quantity_wh=offer.quantity_wh,
            price_per_wh=offer.price_per_wh,
        )
        published[offer.household_id] = result
        # Les résultats d'un même lancement partagent un identifiant.
        append_result(csv_path, {
            "run_id": run_id,
            "period": args.period,
            "slot_start": slot_start,
            "limit_price": offer.limit_price,
            **result,
        })

    print(f"Results saved to {csv_path}")
    if matches is None:
        return

    # Règle les paires reçues et calcule le bilan à partir des Wh restants.
    local_wh, trade_gas, trade_fee_wei = settle_period(web3, contract, published, matches)
    totals = energy_totals(offers, local_wh, args.grid, retail_price, feed_in_price)
    summary_path = args.output_dir / "market_period.csv"
    append_result(summary_path, {
        "run_id": run_id,
        "period": args.period,
        "slot_start": slot_start,
        "grid_enabled": args.grid,
        "offer_count": len(published),
        "trade_count": len(matches),
        **totals,
        "gas_used": trade_gas + sum(result["gas_used"] for result in published.values()),
        "fee_wei": trade_fee_wei + sum(
            result["gas_used"] * result["gas_price_wei"] for result in published.values()
        ),
    })
    print(f"Settled {len(matches)} pairs for {local_wh} Wh. Market results saved to {summary_path}")


if __name__ == "__main__":
    main()
