import argparse
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from market_test_helpers import build_matches, energy_totals, load_matches, read_csv_rows, settle_period
from test_submit_sell_offer import PROJECT_ROOT, append_result, load_contract, load_households, submit_offer


DATA_OUTPUTS = PROJECT_ROOT / "data" / "outputs"
HOUSEHOLD_COUNT = 50
# La période 16 va de 8 h à 8 h 30 et contient des achats et une vente.
DEFAULT_PERIOD = 16
CREDITS_PER_AUD = 1_000_000
WH_PER_KWH = 1_000
# Le contrat utilise 0 pour un achat et 1 pour une vente.
OFFER_SIDES = {"buy": 0, "sell": 1}


@dataclass(frozen=True)
class Offer:
    household_id: str
    operation: str
    quantity_wh: int
    limit_price: int
    price_per_wh: int


def load_household_ids():
    # Lit les 50 identifiants du quartier dans l'ordre du fichier.
    manifest = DATA_OUTPUTS / "reports" / "neighbourhood_manifest.csv"
    household_ids = [row["household_id"] for row in read_csv_rows(manifest)]
    if len(household_ids) != HOUSEHOLD_COUNT or len(set(household_ids)) != HOUSEHOLD_COUNT or "" in household_ids:
        raise ValueError(f"Expected {HOUSEHOLD_COUNT} distinct household IDs in {manifest.name}.")
    return household_ids


def load_market_params():
    # Les paramètres indiquent comment le prix par kWh est écrit dans le CSV.
    params_path = DATA_OUTPUTS / "offers" / "market_params.json"
    market_params = json.loads(params_path.read_text(encoding="utf-8"))
    price_scale = market_params["integer_price_scale"]
    if market_params["currency"] != "AUD" or type(price_scale) is not int or price_scale <= 0:
        raise ValueError("Expected prices in AUD with a positive integer scale.")
    return market_params


def to_credits_per_wh(limit_price, price_scale):
    # Un crédit vaut 0,000001 AUD. Avec l'échelle du CSV, 300 signifie
    # 0,30 AUD par kWh, soit 300 crédits par Wh.
    price_per_wh, remainder = divmod(limit_price * CREDITS_PER_AUD, price_scale * WH_PER_KWH)
    if price_per_wh <= 0 or remainder:
        raise ValueError(f"Price {limit_price} cannot be expressed in positive whole credits per Wh.")
    return price_per_wh


def load_period_starts():
    path = DATA_OUTPUTS / "offers" / "period_map.csv"
    return {int(row["period"]): row["slot_start"] for row in read_csv_rows(path)}


def load_offers_by_period(periods, household_ids, price_scale):
    # Lit le CSV une seule fois, même quand le test couvre toute une journée.
    offers_by_period = {period: {} for period in periods}
    for row in read_csv_rows(DATA_OUTPUTS / "offers" / "offers.csv"):
        period = int(row["period"])
        if period not in offers_by_period:
            continue

        household_id = row["household_id"]
        period_offers = offers_by_period[period]
        if household_id not in household_ids or household_id in period_offers:
            raise ValueError(f"Unknown or duplicate household {household_id} in period {period}.")

        operation = row["side"]
        quantity_wh = int(row["quantity_wh"])
        limit_price = int(row["limit_price"])
        if operation not in OFFER_SIDES or quantity_wh <= 0:
            raise ValueError(f"Invalid offer for {household_id} in period {period}.")

        price_per_wh = to_credits_per_wh(limit_price, price_scale)
        period_offers[household_id] = Offer(household_id, operation, quantity_wh, limit_price, price_per_wh)

    return offers_by_period


def load_registered_households(web3, contract, household_ids):
    # Le premier ménage du CSV reçoit la première adresse Anvil, et ainsi de suite.
    households = {household.name: household for household in load_households(web3, contract, household_ids)}
    for household in households.values():
        if not contract.functions.isHousehold(household.address).call():
            raise SystemExit(f"Anvil account for {household.name} is missing from EnergyMarket.")
    return households


def main():
    parser = argparse.ArgumentParser(description="Submit the Ausgrid offers for one period to local Anvil.")
    parser.add_argument("--period", type=int, default=DEFAULT_PERIOD, help="Period number (default: 16).")
    matching = parser.add_mutually_exclusive_group()
    matching.add_argument("--auto-match", action="store_true", help="Choose matching offers automatically by price.")
    matching.add_argument("--matches", type=Path, help="CSV with period,seller_id,buyer_id columns.")
    parser.add_argument("--grid", action="store_true", help="Use simulated grid trades for the remaining energy.")
    parser.add_argument("--dry-run", action="store_true", help="Check the offers without sending transactions.")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent / "results")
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
