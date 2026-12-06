import argparse
import csv
from collections import Counter
from datetime import datetime, time, timedelta
from os.path import relpath
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from uuid import uuid4

from market_test_helpers import build_matches, energy_totals, settle_period
from test_adaptive_grid_prices import adaptive_prices, average_offer_price
from test_run_market_day import PERIOD_MINUTES, PERIODS_PER_DAY
from test_submit_period_offers import (
    WH_PER_KWH,
    load_household_ids,
    load_market_params,
    load_offers_by_period,
    load_period_starts,
    load_registered_households,
    to_credits_per_wh,
)
from test_submit_sell_offer import PROJECT_ROOT, load_contract, submit_offer


DAYS = 30
RESULTS_ROOT = PROJECT_ROOT / "test" / "results" / "market-30-days"
WEEK_REPORT = PROJECT_ROOT / "docs" / "semaines" / "week-2.md"
REPORT_START = "<!-- market-30-days:start -->"
REPORT_END = "<!-- market-30-days:end -->"
GRID = "GRID"

PERIOD_KEYS = ("run_id", "day", "period", "slot_start", "time_of_day")
ENERGY_KEYS = (
    "demand_wh", "supply_wh", "local_wh", "grid_import_wh", "grid_export_wh",
    "unmet_demand_wh", "unsold_surplus_wh", "grid_import_credits", "grid_export_credits",
)
PERIOD_FIELDS = PERIOD_KEYS + (
    "contract_address", "matching_seed", "grid_pricing", "buy_offers", "sell_offers", "local_trades",
    "grid_import_price_credits_per_wh", "grid_export_price_credits_per_wh", *ENERGY_KEYS,
    "local_credits", "offer_gas", "settlement_gas", "gas_used", "fee_wei",
)
TRANSACTION_FIELDS = PERIOD_KEYS + (
    "event", "household", "address", "seller", "buyer", "offer_id", "sell_offer_id", "buy_offer_id",
    "quantity_wh", "price_credits_per_wh", "total_credits", "credits_before", "credits_after",
    "eth_balance_before", "eth_balance_after", "block_number", "gas_used", "fee_wei", "transaction_hash",
)


def load_month_periods():
    # Exige 30 journées de 48 créneaux continus, dans l'ordre chronologique.
    periods = sorted(
        (datetime.fromisoformat(start), period) for period, start in load_period_starts().items()
    )
    if len(periods) != DAYS * PERIODS_PER_DAY or periods[0][0].time() != time.min:
        raise ValueError("Expected 30 full days in period_map.csv.")
    first_start = periods[0][0]
    for index, (start, period) in enumerate(periods):
        if start != first_start + timedelta(minutes=PERIOD_MINUTES * index):
            raise ValueError(f"Missing or duplicate time slot around period {period}.")
    return {period: start for start, period in periods}


def time_of_day(hour):
    # Les heures de nuit sont incluses dans la première barre de la journée.
    if hour < 12:
        return "morning"
    if hour < 18:
        return "afternoon"
    return "evening"


def write_grid_trades(writer, period_info, offers, matches, retail_price, feed_in_price):
    remaining = {name: offer.quantity_wh for name, offer in offers.items()}
    for seller, buyer, quantity_wh in matches:
        remaining[seller] -= quantity_wh
        remaining[buyer] -= quantity_wh

    # Le réseau fournit le manque et rachète le surplus dans le modèle Python.
    for name, quantity_wh in remaining.items():
        if quantity_wh == 0:
            continue
        is_import = offers[name].operation == "buy"
        price = retail_price if is_import else feed_in_price
        writer.writerow({
            **period_info,
            "event": "grid_import" if is_import else "grid_export",
            "household": name,
            "seller": GRID if is_import else name,
            "buyer": name if is_import else GRID,
            "quantity_wh": quantity_wh,
            "price_credits_per_wh": price,
            "total_credits": quantity_wh * price,
        })


def run_market(web3, contract, households, periods, offers_by_period, matches, *, run_dir, base_prices, pricing, seed):
    period_path = run_dir / "market_periods.csv"
    transaction_path = run_dir / "market_transactions.csv"
    daily_totals = {}
    previous_average = None
    started = monotonic()

    with (
        period_path.open("x", encoding="utf-8", newline="") as period_file,
        transaction_path.open("x", encoding="utf-8", newline="") as transaction_file,
    ):
        periods_csv = csv.DictWriter(period_file, fieldnames=PERIOD_FIELDS, lineterminator="\n")
        transactions_csv = csv.DictWriter(transaction_file, fieldnames=TRANSACTION_FIELDS, lineterminator="\n")
        periods_csv.writeheader()
        transactions_csv.writeheader()

        for index, (period, slot_start) in enumerate(periods.items()):
            day = slot_start.date()
            day_number, period_number = divmod(index, PERIODS_PER_DAY)
            if period_number == 0:
                print(f"[Jour {day_number + 1}/{DAYS}] {day:%d/%m/%Y} — démarrage", flush=True)
                daily_totals[day] = Counter()
            totals_for_day = daily_totals[day]
            band = time_of_day(slot_start.hour)
            period_info = {
                "run_id": run_dir.name,
                "day": day.isoformat(),
                "period": period,
                "slot_start": slot_start.isoformat(sep=" "),
                "time_of_day": band,
            }
            offers = offers_by_period[period]
            retail_price, feed_in_price = base_prices
            if pricing == "adaptive":
                retail_price, feed_in_price = adaptive_prices(previous_average, *base_prices)
                previous_average = average_offer_price(offers.values())

            # Envoie les offres une par une et garde leur reçu pour l'analyse des frais.
            published = {}
            offer_gas = offer_fee = 0
            for name, offer in offers.items():
                result = submit_offer(
                    web3, contract, household=households[name], operation=offer.operation,
                    quantity_wh=offer.quantity_wh, price_per_wh=offer.price_per_wh,
                )
                published[name] = result
                fee = result["gas_used"] * result["gas_price_wei"]
                offer_gas += result["gas_used"]
                offer_fee += fee
                transactions_csv.writerow({
                    **period_info,
                    "event": f"offer_{offer.operation}",
                    "household": name,
                    "address": result["household_address"],
                    "offer_id": result["offer_id"],
                    "quantity_wh": result["quantity_wh"],
                    "price_credits_per_wh": result["price_per_wh"],
                    "credits_before": result["credits_before"],
                    "credits_after": result["credits_after"],
                    "eth_balance_before": result["eth_balance_before"],
                    "eth_balance_after": result["eth_balance_after"],
                    "block_number": result["block_number"],
                    "gas_used": result["gas_used"],
                    "fee_wei": fee,
                    "transaction_hash": result["transaction_hash"],
                })

            # Anvil confirme les échanges locaux. Les Wh restants passent ensuite par le réseau simulé.
            local_trades = []

            def record_trade(trade):
                local_trades.append(trade)
                transactions_csv.writerow({**period_info, "event": "local_trade", **trade})

            period_matches = matches[period]
            local_wh, trade_gas, trade_fee = settle_period(
                web3, contract, published, period_matches, record_trade=record_trade
            )
            write_grid_trades(transactions_csv, period_info, offers, period_matches, retail_price, feed_in_price)
            energy = energy_totals(offers.values(), local_wh, True, retail_price, feed_in_price)
            counts = Counter(offer.operation for offer in offers.values())
            periods_csv.writerow({
                **period_info,
                "contract_address": contract.address,
                "matching_seed": seed,
                "grid_pricing": pricing,
                "buy_offers": counts["buy"],
                "sell_offers": counts["sell"],
                "local_trades": len(local_trades),
                "grid_import_price_credits_per_wh": retail_price,
                "grid_export_price_credits_per_wh": feed_in_price,
                **energy,
                "local_credits": sum(trade["total_credits"] for trade in local_trades),
                "offer_gas": offer_gas,
                "settlement_gas": trade_gas,
                "gas_used": offer_gas + trade_gas,
                "fee_wei": offer_fee + trade_fee,
            })
            period_file.flush()
            transaction_file.flush()
            totals_for_day.update(energy)
            totals_for_day.update(offers=len(offers), trades=len(local_trades), gas=offer_gas + trade_gas)
            totals_for_day[band] += local_wh

            if period_number == PERIODS_PER_DAY - 1:
                print(
                    f"[Jour {day_number + 1}/{DAYS}] {day:%d/%m/%Y} — terminé, "
                    f"{totals_for_day['offers']} offres, {totals_for_day['trades']} échanges locaux, "
                    f"{totals_for_day['local_wh'] / WH_PER_KWH:.3f} kWh entre voisins",
                    flush=True,
                )
    return daily_totals, timedelta(seconds=round(monotonic() - started))


def save_chart(plt, path, days, daily_totals, title, series, *, separate_panels=False):
    positions = list(range(len(days)))
    panel_count = len(series) if separate_panels else 1
    width = 0.78 if separate_panels else 0.78 / len(series)
    figure, axes = plt.subplots(
        panel_count, 1, figsize=(15, 6.5 if separate_panels else 5.5),
        sharex=True, squeeze=False, layout="constrained",
    )
    axes = axes[:, 0]
    for index, (key, label, color) in enumerate(series):
        axis = axes[index] if separate_panels else axes[0]
        offset = 0 if separate_panels else (index - (len(series) - 1) / 2) * width
        axis.bar(
            [position + offset for position in positions],
            [daily_totals[day][key] / WH_PER_KWH for day in days],
            width, label=label, color=color,
        )
        if separate_panels:
            axis.set_ylabel(f"{label}\n(kWh)")
    axes[0].set_title(title, loc="left", fontweight="bold")
    axes[-1].set_xlabel("Jour de la simulation")
    axes[-1].set_xticks(positions, [day.strftime("%d/%m") for day in days], rotation=45, ha="right")
    for axis in axes:
        axis.set_axisbelow(True)
        axis.grid(axis="y", alpha=0.25)
    if not separate_panels:
        axes[0].set_ylabel("Énergie (kWh)")
        if len(series) > 1:
            axes[0].legend(frameon=False)
    figure.savefig(path, dpi=150)
    plt.close(figure)


def save_charts(plt, run_dir, daily_totals):
    days = list(daily_totals)
    by_time = run_dir / "local_by_time_of_day.png"
    daily_local = run_dir / "local_by_day.png"
    daily_grid = run_dir / "grid_by_day.png"
    save_chart(plt, by_time, days, daily_totals, "Échanges entre ménages par moment de la journée", (
        ("morning", "Matin (0 h–12 h)", "#276FBF"),
        ("afternoon", "Après-midi (12 h–18 h)", "#208565"),
        ("evening", "Soir (18 h–24 h)", "#9A4E10"),
    ))
    save_chart(plt, daily_local, days, daily_totals, "Énergie échangée entre ménages par jour", (
        ("local_wh", "Échanges locaux", "#208565"),
    ))
    save_chart(plt, daily_grid, days, daily_totals, "Échanges avec le réseau électrique par jour", (
        ("grid_import_wh", "Achats au réseau", "#276FBF"),
        ("grid_export_wh", "Ventes au réseau", "#9A4E10"),
    ), separate_panels=True)
    return by_time, daily_local, daily_grid


def update_week_report(report, run_dir, daily_totals, duration, pricing, by_time, daily_grid):
    # Met à jour la section des résultats seulement une fois les exports terminés.
    existing = report.read_text(encoding="utf-8")
    before, marker, tail = existing.partition(REPORT_START)
    after = ""
    if marker:
        _, end, after = tail.partition(REPORT_END)
        if not end:
            raise ValueError("Missing end marker in the weekly report.")

    links = {
        path.name: Path(relpath(path, report.parent)).as_posix()
        for path in (by_time, daily_grid, run_dir / "market_periods.csv", run_dir / "market_transactions.csv")
    }
    totals = Counter()
    for day in daily_totals.values():
        totals.update(day)
    tariff = "variables" if pricing == "adaptive" else "fixes"
    section = "\n".join((
        REPORT_START,
        "## Simulation du marché sur 30 jours",
        "",
        f"Le test a publié **{totals['offers']} offres** sur Anvil et réglé **{totals['trades']} échanges locaux** "
        f"en **{duration}**. Le bilan du réseau a été calculé dans Python avec des tarifs {tariff}.",
        "",
        f"![Échanges entre ménages par moment de la journée]({links[by_time.name]})",
        "",
        f"![Achats et ventes au réseau électrique par jour]({links[daily_grid.name]})",
        "",
        f"[Bilan par période]({links['market_periods.csv']}) · "
        f"[Offres et échanges détaillés]({links['market_transactions.csv']})",
        REPORT_END,
    ))
    updated = f"{before.rstrip()}\n\n{section}\n{after}"
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=report.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(updated)
    try:
        temporary.replace(report)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Simule 30 jours d'échanges entre ménages et avec le réseau.")
    parser.add_argument("--grid-pricing", choices=("fixed", "adaptive"), default="fixed",
                        help="Tarifs du réseau. fixed par défaut, adaptive selon les offres précédentes.")
    parser.add_argument("--dry-run", action="store_true", help="Vérifie les données et le matching hors chaîne.")
    args = parser.parse_args()

    try:
        periods = load_month_periods()
        params = load_market_params()
        household_ids = load_household_ids()
        scale = params["integer_price_scale"]
        seed = params["random_seed"]
        base_prices = tuple(to_credits_per_wh(params[key], scale) for key in ("retail_price_int", "feed_in_tariff_int"))
        offers = load_offers_by_period(periods, set(household_ids), scale)
        matches = build_matches(offers, seed)
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"Impossible de préparer la simulation. {error}") from error

    print(
        f"{DAYS} jours préparés, {len(periods)} périodes, {sum(map(len, offers.values()))} offres, "
        f"{sum(map(len, matches.values()))} échanges locaux prévus.", flush=True,
    )
    if args.dry_run:
        return

    # Prépare le rendu des graphiques avant d'envoyer les transactions à Anvil.
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    web3, contract = load_contract()
    households = load_registered_households(web3, contract, household_ids)
    run_dir = RESULTS_ROOT / uuid4().hex
    run_dir.mkdir(parents=True)
    print(f"Résultats dans {run_dir}", flush=True)
    daily_totals, duration = run_market(
        web3, contract, households, periods, offers, matches,
        run_dir=run_dir, base_prices=base_prices, pricing=args.grid_pricing, seed=seed,
    )
    by_time, _, daily_grid = save_charts(plt, run_dir, daily_totals)
    update_week_report(WEEK_REPORT, run_dir, daily_totals, duration, args.grid_pricing, by_time, daily_grid)
    print(f"Simulation terminée en {duration}. Compte rendu mis à jour dans {WEEK_REPORT}.", flush=True)


if __name__ == "__main__":
    main()
