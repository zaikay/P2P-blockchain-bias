"""End-to-end scenario runner for BiasChain Version 1 (single runs and bias-nudge sweeps)."""

from __future__ import annotations

import csv
import json
import logging
from collections import Counter
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Any

import pandas as pd

from biaschain.behaviours.base import MarketContext
from biaschain.behaviours.biases import assign_population_policies
from biaschain.conservation import (
    SettledTradeRecord,
    verify_period_energy_conservation,
    verify_period_money_conservation,
)
from biaschain.data.ausgrid_loader import load_ausgrid_csv
from biaschain.data.cleaning import clean_and_window
from biaschain.data.config import PipelineConfig, validate_config_dict
from biaschain.data.neighbourhood import build_neighbourhood
from biaschain.data.surplus import compute_surplus_deficit
from biaschain.data.synthetic import make_fake_ausgrid_csv
from biaschain.market.chain import AnvilMarketBackend, CREDITS_PER_AUD, WH_PER_KWH
from biaschain.market.matching import Offer, build_matches
from biaschain.market.settlement import energy_totals
from biaschain.market.simulator import PythonMarketBackend
from biaschain.plots.demo_charts import plot_bias_nudge_sweep
from biaschain.scenario import ScenarioConfig, resolve_ausgrid_csv

logger = logging.getLogger("biaschain.experiments")


def _to_credits_per_wh(aud_per_kwh: float) -> int:
    val = int(round(aud_per_kwh * CREDITS_PER_AUD / WH_PER_KWH))
    if val <= 0:
        raise ValueError(f"Tariff {aud_per_kwh} AUD/kWh converts to non-positive {val} credits/Wh.")
    return val


def _prepare_neighbourhood_data(
    scenario: ScenarioConfig,
    *,
    seed: int,
    cache_dir: Path,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, bool]:
    """Load/clean energy profiles and build the deterministic neighbourhood for ``seed``."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    if scenario.data.source == "synthetic":
        raw_dir = cache_dir / "raw"
        # Include the surrounding days so the generator's cleaning fixtures remain consistent.
        syn_start = scenario.neighbourhood.start_date - timedelta(days=2)
        n_days = (scenario.neighbourhood.end_date - syn_start).days + 2
        n_customers = max(scenario.data.synthetic_customers, scenario.neighbourhood.n_total + 15)
        synthetic_seed = scenario.data.synthetic_seed
        raw_filename = f"synthetic_ausgrid_{syn_start}_{n_days}_{n_customers}_{synthetic_seed}.csv"
        raw_csv_path = raw_dir / raw_filename
        if not raw_csv_path.is_file():
            raw_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=raw_dir) as temporary_dir:
                generated = make_fake_ausgrid_csv(
                    Path(temporary_dir) / raw_filename,
                    n_customers=n_customers,
                    start_date=syn_start,
                    n_days=n_days,
                    seed=synthetic_seed,
                )
                generated.replace(raw_csv_path)
        is_synthetic = True
    else:
        raw_path = resolve_ausgrid_csv(scenario)
        raw_dir = raw_path.parent
        raw_filename = raw_path.name
        is_synthetic = False

    # Construct PipelineConfig without magic numbers, using ScenarioConfig values
    raw_dict: dict[str, Any] = {
        "simulation": {
            "random_seed": seed,
            "n_solar_households": max(1, scenario.neighbourhood.n_solar_households),
            "n_non_solar_households": scenario.neighbourhood.n_non_solar_households,
            "time_resolution": scenario.data.time_resolution,
            "selected_year": scenario.data.ausgrid_year,
        },
        "window": {
            "start_date": scenario.neighbourhood.start_date.isoformat(),
            "end_date": scenario.neighbourhood.end_date.isoformat(),
        },
        "data": {
            "raw_dir": str(raw_dir),
            "processed_dir": str(cache_dir / "processed"),
            "ausgrid_filename": raw_filename,
            "na_row_policy": scenario.data.na_row_policy,
        },
        "households": {
            "solar_id_prefix": scenario.neighbourhood.solar_id_prefix,
            "non_solar_id_prefix": scenario.neighbourhood.non_solar_id_prefix,
            "id_zero_pad": scenario.neighbourhood.id_zero_pad,
        },
        "energy": {
            "unit": "kWh",
            "include_controlled_load": scenario.data.include_controlled_load,
            "min_plausible_consumption_kwh": 0.0,
            "max_plausible_consumption_kwh": 10.0,
            "max_plausible_solar_kwh": 6.0,
        },
        "trading": {
            "pricing_mechanism": "fixed" if scenario.market.pricing_mode == "fixed" else "midpoint",
            "feed_in_tariff_aud_per_kwh": scenario.market.feed_in_tariff_aud_per_kwh,
            "retail_price_aud_per_kwh": scenario.market.retail_price_aud_per_kwh,
            "fixed_price_aud_per_kwh": scenario.market.fixed_price_aud_per_kwh,
            "min_offer_energy_kwh": scenario.market.min_offer_energy_kwh,
            "currency": scenario.market.currency,
            "integer_price_scale": scenario.market.integer_price_scale,
        },
        "outputs": {
            "figures_dir": str(cache_dir / "figures"),
            "offers_dir": str(cache_dir / "offers"),
            "reports_dir": str(cache_dir / "reports"),
            "processed_dir": str(cache_dir / "processed"),
            "figure_dpi": 150,
            "figure_format": "png",
            "offers_json_filename": "offers.json",
            "offers_csv_filename": "offers.csv",
        },
        "visualization": {
            "style": "seaborn-v0_8-whitegrid",
            "figsize_wide": [16, 6],
            "figsize_square": [10, 8],
            "figsize_tall": [14, 10],
            "solar_color": "#F4A261",
            "consumption_color": "#2A9D8F",
            "surplus_color": "#E9C46A",
            "deficit_color": "#E76F51",
            "net_color": "#264653",
        },
    }
    pipe_cfg: PipelineConfig = validate_config_dict(
        raw_dict, project_root=cache_dir, config_path=scenario.config_path
    )
    raw_df, _ = load_ausgrid_csv(pipe_cfg.raw_csv_path)
    cleaned = clean_and_window(raw_df, pipe_cfg)
    nb = build_neighbourhood(
        cleaned["consumption_kwh"],
        cleaned["generation_kwh"],
        cleaned["customer_metadata"],
        pipe_cfg,
    )
    # Handle edge case of 0 solar households cleanly if configured
    if scenario.neighbourhood.n_solar_households == 0:
        raise ValueError("n_solar_households must be >= 1 for P2P solar trading.")

    compute_surplus_deficit(nb["consumption_kwh"], nb["generation_kwh"])
    return nb["manifest"], nb["consumption_kwh"], nb["generation_kwh"], is_synthetic


def run_single_simulation(
    scenario: ScenarioConfig,
    *,
    seed: int,
    backend_name: str | None = None,
    cache_dir: Path,
    period_csv_path: Path | None = None,
) -> dict[str, Any]:
    """Run one complete seeded simulation over the scenario window."""
    started = monotonic()
    backend_kind = backend_name or scenario.execution.backend
    manifest, cons_kwh, gen_kwh, is_synthetic = _prepare_neighbourhood_data(
        scenario, seed=seed, cache_dir=cache_dir
    )

    household_ids = [str(h) for h in manifest["household_id"]]
    has_solar = {str(r["household_id"]): bool(r["has_solar"]) for _, r in manifest.iterrows()}
    policies, cohort_labels = assign_population_policies(
        household_ids, has_solar, scenario.population, seed=seed
    )
    households_by_group = Counter(cohort_labels.values())

    fit_per_wh = _to_credits_per_wh(scenario.market.feed_in_tariff_aud_per_kwh)
    retail_per_wh = _to_credits_per_wh(scenario.market.retail_price_aud_per_kwh)
    fixed_per_wh = _to_credits_per_wh(scenario.market.fixed_price_aud_per_kwh)
    init_local_per_wh = _to_credits_per_wh(scenario.market.initial_local_price_aud_per_kwh)
    configured_exp_local = (
        _to_credits_per_wh(scenario.market.expected_local_price_aud_per_kwh)
        if scenario.market.expected_local_price_aud_per_kwh is not None
        else None
    )
    min_kwh = scenario.market.min_offer_energy_kwh
    min_wh = max(1, int(round(min_kwh * WH_PER_KWH)))

    if backend_kind == "anvil":
        backend = AnvilMarketBackend(
            rpc_url=scenario.execution.rpc_url,
            household_ids=household_ids,
            initial_credits=scenario.market.initial_credits,
            default_enrolment=scenario.market.default_enrolment,
            pricing_mode=scenario.market.pricing_mode,
            fixed_price_per_wh=fixed_per_wh,
            initial_local_price_per_wh=init_local_per_wh,
        )
    else:
        backend = PythonMarketBackend(
            household_ids=household_ids,
            initial_credits=scenario.market.initial_credits,
            default_enrolment=scenario.market.default_enrolment,
            pricing_mode=scenario.market.pricing_mode,
            fixed_price_per_wh=fixed_per_wh,
            initial_local_price_per_wh=init_local_per_wh,
        )

    periods_per_day = (24 * 60) // scenario.data.slot_minutes
    n_periods_total = len(cons_kwh)
    n_days = n_periods_total // periods_per_day
    if n_periods_total % periods_per_day != 0:
        raise ValueError("Simulation window does not contain whole days.")
    progress_interval = max(1, periods_per_day // 4)

    total_gas = backend.deploy_gas
    total_fee_wei = backend.deploy_fee_wei
    total_offers = 0
    total_trades = 0
    total_active_slots = 0
    total_local_wh = 0
    total_supply_wh = 0
    total_demand_wh = 0
    total_grid_import_wh = 0
    total_grid_export_wh = 0
    daily_enrolled_shares: list[float] = []
    period_rows: list[dict[str, Any]] = []

    slots = list(cons_kwh.index)
    cons_np = cons_kwh[household_ids].to_numpy()
    gen_np = gen_kwh[household_ids].to_numpy()

    for day_idx in range(n_days):
        day_number = day_idx + 1
        day_start_p = day_idx * periods_per_day
        day_end_p = day_start_p + periods_per_day
        logger.info("Day %d/%d (%s) started.", day_number, n_days, slots[day_start_p].date())

        enrolled_share, prev_day_local_price = backend.get_transparency()
        if scenario.market.pricing_mode == "fixed":
            expected_local_per_wh = fixed_per_wh
        elif configured_exp_local is not None:
            expected_local_per_wh = configured_exp_local
        else:
            expected_local_per_wh = (fit_per_wh + retail_per_wh) // 2

        # Step 1: Review-period enrolment decision
        if day_idx % scenario.market.review_period_days == 0:
            rev_end_p = min(n_periods_total, day_start_p + scenario.market.review_period_days * periods_per_day)
            enrolled_now = backend.enrolled_map()
            for hh_idx, hh_id in enumerate(household_ids):
                # Expected gain over the review period at expected local price
                expected_gain = 0
                for p in range(day_start_p, rev_end_p):
                    net_kwh = float(gen_np[p, hh_idx]) - float(cons_np[p, hh_idx])
                    net_wh = int(round(net_kwh * WH_PER_KWH))
                    if abs(net_kwh) < min_kwh or net_wh == 0:
                        continue
                    if net_wh > 0 and expected_local_per_wh > fit_per_wh:
                        expected_gain += net_wh * (expected_local_per_wh - fit_per_wh)
                    elif net_wh < 0 and expected_local_per_wh < retail_per_wh:
                        expected_gain += (-net_wh) * (retail_per_wh - expected_local_per_wh)

                ctx_enrol = MarketContext(
                    feed_in_tariff_per_wh=fit_per_wh,
                    retail_price_per_wh=retail_per_wh,
                    expected_local_price_per_wh=expected_local_per_wh,
                    prev_day_local_price_per_wh=prev_day_local_price,
                    enrolled_share=enrolled_share,
                    currently_enrolled=enrolled_now[hh_id],
                    min_offer_wh=min_wh,
                    neighbour_comparison_k=scenario.nudges.neighbour_comparison_k,
                    loss_framing_phi=scenario.nudges.loss_framing_phi,
                )
                want_enrolled = policies[hh_id].evaluate_enrolment(expected_gain, ctx_enrol)
                if want_enrolled and not enrolled_now[hh_id]:
                    g, f = backend.opt_in(hh_id)
                    total_gas += g
                    total_fee_wei += f
                elif not want_enrolled and enrolled_now[hh_id]:
                    g, f = backend.opt_out(hh_id)
                    total_gas += g
                    total_fee_wei += f

        enrolled_map = backend.enrolled_map()
        enrolled_share_today = sum(1 for v in enrolled_map.values() if v) / len(household_ids)
        daily_enrolled_shares.append(enrolled_share_today)

        for p in range(day_start_p, day_end_p):
            slot_ts = slots[p]
            period_offers: dict[str, Offer] = {}
            surplus_by_hh: dict[str, int] = {}
            deficit_by_hh: dict[str, int] = {}
            gen_by_hh: dict[str, int] = {}
            active_in_period = 0

            for hh_idx, hh_id in enumerate(household_ids):
                c_kwh = float(cons_np[p, hh_idx])
                g_kwh = float(gen_np[p, hh_idx]) if has_solar[hh_id] else 0.0
                net_kwh = g_kwh - c_kwh
                net_wh = int(round(net_kwh * WH_PER_KWH))
                active = abs(net_kwh) >= min_kwh and net_wh != 0

                gen_by_hh[hh_id] = int(round(g_kwh * WH_PER_KWH)) if has_solar[hh_id] else 0
                # Grid exchanges account for all net energy, including amounts below the offer threshold.
                surplus_by_hh[hh_id] = max(0, net_wh)
                deficit_by_hh[hh_id] = max(0, -net_wh)
                if active:
                    active_in_period += 1

                if not active or not enrolled_map[hh_id]:
                    continue

                ctx = MarketContext(
                    feed_in_tariff_per_wh=fit_per_wh,
                    retail_price_per_wh=retail_per_wh,
                    expected_local_price_per_wh=expected_local_per_wh,
                    prev_day_local_price_per_wh=prev_day_local_price,
                    enrolled_share=enrolled_share_today,
                    currently_enrolled=True,
                    min_offer_wh=min_wh,
                    neighbour_comparison_k=scenario.nudges.neighbour_comparison_k,
                    loss_framing_phi=scenario.nudges.loss_framing_phi,
                )
                decision = policies[hh_id].decide(household_id=hh_id, net_wh=net_wh, ctx=ctx)
                if decision is not None:
                    period_offers[hh_id] = Offer(
                        household_id=hh_id,
                        operation=decision.side,
                        quantity_wh=decision.quantity_wh,
                        limit_price=decision.price_per_wh,
                        price_per_wh=decision.price_per_wh,
                    )

            credits_before = backend.credit_balances() if scenario.execution.verify_conservation else None
            period_gas = 0
            period_fee_wei = 0
            published: dict[str, dict[str, Any]] = {}
            for hh_id, off in period_offers.items():
                pub = backend.submit_offer(
                    period=p,
                    hh_id=hh_id,
                    side=off.operation,
                    quantity_wh=off.quantity_wh,
                    price_per_wh=off.price_per_wh,
                )
                published[hh_id] = pub
                period_gas += int(pub["gas_used"])
                period_fee_wei += int(pub["fee_wei"])

            matches = build_matches({p: period_offers}, seed, pricing_mode=scenario.market.pricing_mode)[p]
            settled_records: list[SettledTradeRecord] = []
            local_wh = 0
            for seller_id, buyer_id, qty_wh in matches:
                tr = backend.settle_pair(published[seller_id], published[buyer_id], qty_wh)
                period_gas += int(tr["gas_used"])
                period_fee_wei += int(tr["fee_wei"])
                local_wh += int(tr["quantity_wh"])
                settled_records.append(
                    SettledTradeRecord(
                        seller_id=seller_id,
                        buyer_id=buyer_id,
                        quantity_wh=int(tr["quantity_wh"]),
                        price_per_wh=int(tr["price_per_wh"]),
                    )
                )

            p_supply = sum(surplus_by_hh.values())
            p_demand = sum(deficit_by_hh.values())
            totals = energy_totals(
                period_offers.values(),
                local_wh,
                scenario.market.grid_enabled,
                retail_per_wh,
                fit_per_wh,
                total_surplus_wh=p_supply,
                total_deficit_wh=p_demand,
            )

            if scenario.execution.verify_conservation and credits_before is not None:
                credits_after = backend.credit_balances()
                verify_period_energy_conservation(
                    surplus_wh_by_hh=surplus_by_hh,
                    deficit_wh_by_hh=deficit_by_hh,
                    has_solar_by_hh=has_solar,
                    generation_wh_by_hh=gen_by_hh,
                    trades=settled_records,
                    grid_enabled=scenario.market.grid_enabled,
                    grid_import_wh=totals["grid_import_wh"],
                    grid_export_wh=totals["grid_export_wh"],
                )
                verify_period_money_conservation(
                    credits_before_by_hh=credits_before,
                    credits_after_p2p_by_hh=credits_after,
                    trades=settled_records,
                )

            total_gas += period_gas
            total_fee_wei += period_fee_wei
            total_offers += len(published)
            total_trades += len(settled_records)
            total_active_slots += active_in_period
            total_local_wh += local_wh
            total_supply_wh += p_supply
            total_demand_wh += p_demand
            total_grid_import_wh += totals["grid_import_wh"]
            total_grid_export_wh += totals["grid_export_wh"]

            period_rows.append(
                {
                    "seed": seed,
                    "day": day_idx,
                    "period": p,
                    "slot_start": slot_ts.isoformat(sep=" "),
                    "enrolled_households": sum(1 for v in enrolled_map.values() if v),
                    "active_households": active_in_period,
                    "offer_count": len(published),
                    "trade_count": len(settled_records),
                    "supply_wh": p_supply,
                    "demand_wh": p_demand,
                    "local_wh": local_wh,
                    "grid_import_wh": totals["grid_import_wh"],
                    "grid_export_wh": totals["grid_export_wh"],
                    "gas_used": period_gas,
                    "fee_wei": period_fee_wei,
                }
            )

            periods_completed = p - day_start_p + 1
            if (
                backend_kind == "anvil"
                and periods_completed < periods_per_day
                and periods_completed % progress_interval == 0
            ):
                logger.info(
                    "Day %d/%d reached %d/%d periods.", day_number, n_days, periods_completed, periods_per_day
                )

        _, _, pub_gas, pub_fee = backend.publish_daily_stats(day_idx)
        total_gas += pub_gas
        total_fee_wei += pub_fee
        logger.info("Day %d/%d completed (%d periods).", day_number, n_days, periods_per_day)

    if period_csv_path is not None and period_rows:
        period_csv_path.parent.mkdir(parents=True, exist_ok=True)
        with period_csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(period_rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(period_rows)

    runtime_seconds = round(monotonic() - started, 3)
    participation_rate = (100.0 * total_offers / total_active_slots) if total_active_slots > 0 else 0.0
    mean_enrolled_pct = (100.0 * sum(daily_enrolled_shares) / len(daily_enrolled_shares)) if daily_enrolled_shares else 0.0

    return {
        "scenario": scenario.name,
        "seed": seed,
        "backend": backend_kind,
        "contract_address": backend.contract_address,
        "is_synthetic_data": is_synthetic,
        "n_days": n_days,
        "n_periods": n_periods_total,
        "households_by_group": {cohort.name: households_by_group[cohort.name] for cohort in scenario.population},
        "offers_total": total_offers,
        "trades_total": total_trades,
        "participation_rate_pct": round(participation_rate, 3),
        "mean_enrolled_pct": round(mean_enrolled_pct, 3),
        "supply_kwh": round(total_supply_wh / WH_PER_KWH, 3),
        "demand_kwh": round(total_demand_wh / WH_PER_KWH, 3),
        "local_traded_kwh": round(total_local_wh / WH_PER_KWH, 3),
        "local_share_of_surplus_pct": round(100.0 * total_local_wh / total_supply_wh, 3) if total_supply_wh > 0 else 0.0,
        "local_share_of_demand_pct": round(100.0 * total_local_wh / total_demand_wh, 3) if total_demand_wh > 0 else 0.0,
        "grid_import_kwh": round(total_grid_import_wh / WH_PER_KWH, 3),
        "grid_export_kwh": round(total_grid_export_wh / WH_PER_KWH, 3),
        "total_gas": total_gas,
        "total_fee_eth": round(total_fee_wei / 1e18, 6),
        "runtime_seconds": runtime_seconds,
        "conservation_verified": scenario.execution.verify_conservation,
    }


def _apply_override(scenario: ScenarioConfig, param: str, value: Any) -> ScenarioConfig:
    """Return a copy of ``scenario`` with one dial or nudge parameter overridden."""
    if param in ("status_quo_threshold_aud", "herding_h", "anchoring_w", "loss_aversion_lambda"):
        updated_pop = [
            replace(cohort, biases=replace(cohort.biases, **{param: float(value)}))
            for cohort in scenario.population
        ]
        return replace(scenario, population=updated_pop)
    if param == "default_enrolment":
        return replace(scenario, market=replace(scenario.market, default_enrolment=str(value)))
    if param == "pricing_mode":
        return replace(scenario, market=replace(scenario.market, pricing_mode=str(value)))
    if param == "neighbour_comparison_k":
        return replace(scenario, nudges=replace(scenario.nudges, neighbour_comparison_k=float(value)))
    if param == "loss_framing_phi":
        return replace(scenario, nudges=replace(scenario.nudges, loss_framing_phi=float(value)))
    raise ValueError(f"Unsupported sweep/nudge parameter: {param!r}")


def run_scenario(
    scenario: ScenarioConfig,
    *,
    backend_override: str | None = None,
    output_dir_override: Path | None = None,
    generate_plots_override: bool | None = None,
) -> dict[str, Any]:
    """Execute a ScenarioConfig (either a single multi-seed run or a bias-nudge sweep)."""
    out_dir = output_dir_override or Path(scenario.execution.output_dir)
    if not out_dir.is_absolute():
        out_dir = Path.cwd() / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = out_dir / "_cache"
    gen_plots = scenario.execution.generate_plots if generate_plots_override is None else generate_plots_override
    logger.info("Running scenario %s with the %s backend.", scenario.name, backend_override or scenario.execution.backend)

    if scenario.sweep is None:
        seed_runs: list[dict[str, Any]] = []
        for run_number, seed in enumerate(scenario.execution.seeds, start=1):
            logger.info("Run %d/%d with seed %d.", run_number, len(scenario.execution.seeds), seed)
            period_csv = out_dir / f"periods_seed_{seed}.csv"
            res = run_single_simulation(
                scenario,
                seed=seed,
                backend_name=backend_override,
                cache_dir=cache_dir,
                period_csv_path=period_csv,
            )
            seed_runs.append(res)

        summary = {
            "scenario": scenario.name,
            "description": scenario.description,
            "config_hash": scenario.config_hash,
            "runs": seed_runs,
        }
        (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        logger.info("Results saved in %s", out_dir)
        return summary

    # Sweep mode: run every dial value with nudge OFF and nudge ON across all seeds
    sweep = scenario.sweep
    nudge_states: list[tuple[str, Any]]
    if sweep.nudge_parameter is not None:
        nudge_states = [("off", sweep.nudge_off_value), ("on", sweep.nudge_on_value)]
    else:
        nudge_states = [("off", None)]

    total_runs = len(nudge_states) * len(sweep.values) * len(scenario.execution.seeds)
    rows: list[dict[str, Any]] = []
    for state_name, nudge_val in nudge_states:
        scen_nudge = (
            _apply_override(scenario, sweep.nudge_parameter, nudge_val)
            if sweep.nudge_parameter is not None
            else scenario
        )
        for dial_val in sweep.values:
            scen_point = _apply_override(scen_nudge, sweep.parameter, dial_val)
            for seed in scenario.execution.seeds:
                logger.info(
                    "Run %d/%d with seed %d, %s=%s and nudge %s.",
                    len(rows) + 1,
                    total_runs,
                    seed,
                    sweep.parameter,
                    dial_val,
                    state_name,
                )
                res = run_single_simulation(
                    scen_point,
                    seed=seed,
                    backend_name=backend_override,
                    cache_dir=cache_dir,
                )
                rows.append(
                    {
                        "dial_parameter": sweep.parameter,
                        "dial_value": dial_val,
                        "nudge_parameter": sweep.nudge_parameter or "",
                        "nudge_state": state_name,
                        "nudge_value": nudge_val if nudge_val is not None else "",
                        **res,
                    }
                )

    df = pd.DataFrame(rows)
    sweep_csv = out_dir / "sweep_results.csv"
    df.to_csv(sweep_csv, index=False, lineterminator="\n")

    chart_rel: str | None = None
    if gen_plots:
        chart_path = out_dir / f"{scenario.name}_bias_nudge.png"
        label_off = f"Without nudge ({sweep.nudge_parameter}={sweep.nudge_off_value})" if sweep.nudge_parameter else "Baseline"
        label_on = f"With nudge ({sweep.nudge_parameter}={sweep.nudge_on_value})" if sweep.nudge_parameter else "Nudge"
        plot_bias_nudge_sweep(
            df,
            output_path=chart_path,
            title=sweep.title or f"{scenario.name}: {sweep.parameter} vs {sweep.nudge_parameter}",
            xlabel=sweep.xlabel or sweep.parameter,
            nudge_label_off=label_off,
            nudge_label_on=label_on,
        )
        chart_rel = chart_path.name

    summary = {
        "scenario": scenario.name,
        "description": scenario.description,
        "config_hash": scenario.config_hash,
        "sweep_parameter": sweep.parameter,
        "nudge_parameter": sweep.nudge_parameter,
        "n_runs": len(rows),
        "total_gas_all_runs": int(df["total_gas"].sum()),
        "total_runtime_seconds": round(float(df["runtime_seconds"].sum()), 3),
        "conservation_verified_all": bool(df["conservation_verified"].all()),
        "results_csv": sweep_csv.name,
        "chart_file": chart_rel,
    }
    (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    logger.info("Results saved in %s", out_dir)
    return summary
