"""Version 1 verification tests: neutral dials, nudge invariance, bias-nudge effects, conservation, and CLI."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from biaschain.behaviours.biases import assign_population_policies
from biaschain.cli import main as cli_main
from biaschain.experiments.runner import run_scenario, run_single_simulation
from biaschain.scenario import PopulationCohort, validate_scenario_dict


def _base_scenario_dict(
    *,
    n_solar: int = 20,
    n_non_solar: int = 30,
    start_date: str = "2012-12-01",
    end_date: str = "2012-12-02",
    default_enrolment: str = "opt_in",
    pricing_mode: str = "pair_midpoint",
    initial_local_price: float = 0.19,
    population: list[dict] | None = None,
    nudges: dict | None = None,
    sweep: dict | None = None,
    output_dir: str = "outputs/test",
) -> dict:
    d: dict = {
        "name": "test_v1",
        "description": "Offline V1 verification scenario",
        "data": {
            "source": "synthetic",
            "time_resolution": "30min",
            "synthetic_customers": 65,
            "synthetic_seed": 123,
        },
        "neighbourhood": {
            "start_date": start_date,
            "end_date": end_date,
            "n_solar_households": n_solar,
            "n_non_solar_households": n_non_solar,
        },
        "market": {
            "feed_in_tariff_aud_per_kwh": 0.08,
            "retail_price_aud_per_kwh": 0.30,
            "pricing_mode": pricing_mode,
            "fixed_price_aud_per_kwh": 0.19,
            "default_enrolment": default_enrolment,
            "review_period_days": 1,
            "initial_local_price_aud_per_kwh": initial_local_price,
            "min_offer_energy_kwh": 0.001,
            "currency": "AUD",
            "integer_price_scale": 1000,
            "initial_credits": 1_000_000_000,
            "grid_enabled": True,
        },
        "population": population
        or [
            {
                "name": "rational",
                "share": 1.0,
                "biases": {
                    "status_quo_threshold_aud": 0.0,
                    "herding_h": 0.0,
                    "anchoring_w": 0.0,
                    "loss_aversion_lambda": 1.0,
                },
            }
        ],
        "nudges": nudges
        or {
            "neighbour_comparison_k": 1.0,
            "loss_framing_phi": 0.0,
        },
        "execution": {
            "backend": "python",
            "seeds": [42],
            "output_dir": output_dir,
            "generate_plots": True,
            "verify_conservation": True,
        },
    }
    if sweep is not None:
        d["sweep"] = sweep
    return d


def test_neutral_dials_equal_rational_baseline(tmp_path: Path) -> None:
    """Explicit neutral bias dials must produce identical results to an empty rational cohort."""
    scen_rational = validate_scenario_dict(
        _base_scenario_dict(population=[{"name": "rational", "share": 1.0, "biases": {}}]),
        config_path=tmp_path / "rat.yaml",
    )
    scen_neutral = validate_scenario_dict(
        _base_scenario_dict(),
        config_path=tmp_path / "neu.yaml",
    )
    csv_rat = tmp_path / "rat_periods.csv"
    csv_neu = tmp_path / "neu_periods.csv"

    res_rat = run_single_simulation(scen_rational, seed=42, cache_dir=tmp_path / "c1", period_csv_path=csv_rat)
    res_neu = run_single_simulation(scen_neutral, seed=42, cache_dir=tmp_path / "c2", period_csv_path=csv_neu)

    for key in (
        "offers_total",
        "trades_total",
        "participation_rate_pct",
        "local_traded_kwh",
        "grid_import_kwh",
        "grid_export_kwh",
    ):
        assert res_neutral_val(res_neu, key) == res_neutral_val(res_rat, key)
    assert csv_neu.read_text(encoding="utf-8") == csv_rat.read_text(encoding="utf-8")


def res_neutral_val(res: dict, key: str):
    return res[key]


def test_nudges_have_zero_effect_on_rational_households(tmp_path: Path) -> None:
    """Default enrolment, neighbour comparison, fixed price (0.19), and loss framing leave rational runs unchanged."""
    base_cfg = validate_scenario_dict(
        _base_scenario_dict(
            default_enrolment="opt_in",
            pricing_mode="pair_midpoint",
            initial_local_price=0.26,
            nudges={"neighbour_comparison_k": 1.0, "loss_framing_phi": 0.0},
        ),
        config_path=tmp_path / "base.yaml",
    )
    nudged_cfg = validate_scenario_dict(
        _base_scenario_dict(
            default_enrolment="opt_out",
            pricing_mode="fixed",
            initial_local_price=0.26,
            nudges={"neighbour_comparison_k": 3.0, "loss_framing_phi": 0.8},
        ),
        config_path=tmp_path / "nudged.yaml",
    )

    csv_base = tmp_path / "base.csv"
    csv_nudged = tmp_path / "nudged.csv"
    res_base = run_single_simulation(base_cfg, seed=42, cache_dir=tmp_path / "c1", period_csv_path=csv_base)
    res_nudged = run_single_simulation(nudged_cfg, seed=42, cache_dir=tmp_path / "c2", period_csv_path=csv_nudged)

    assert res_base["offers_total"] == res_nudged["offers_total"]
    assert res_base["trades_total"] == res_nudged["trades_total"]
    assert res_base["local_traded_kwh"] == res_nudged["local_traded_kwh"]
    assert res_base["grid_import_kwh"] == res_nudged["grid_import_kwh"]
    assert res_base["grid_export_kwh"] == res_nudged["grid_export_kwh"]
    assert csv_base.read_text(encoding="utf-8") == csv_nudged.read_text(encoding="utf-8")


def test_status_quo_and_default_enrolment_nudge(tmp_path: Path) -> None:
    pop = [{"name": "sq", "share": 1.0, "biases": {"status_quo_threshold_aud": 2.0}}]
    opt_in_cfg = validate_scenario_dict(
        _base_scenario_dict(default_enrolment="opt_in", population=pop),
        config_path=tmp_path / "in.yaml",
    )
    opt_out_cfg = validate_scenario_dict(
        _base_scenario_dict(default_enrolment="opt_out", population=pop),
        config_path=tmp_path / "out.yaml",
    )

    res_in = run_single_simulation(opt_in_cfg, seed=42, cache_dir=tmp_path / "c1")
    res_out = run_single_simulation(opt_out_cfg, seed=42, cache_dir=tmp_path / "c2")

    assert res_in["participation_rate_pct"] < res_out["participation_rate_pct"]
    assert res_in["local_traded_kwh"] < res_out["local_traded_kwh"]
    assert res_in["conservation_verified"] and res_out["conservation_verified"]


def test_herding_and_neighbour_comparison_nudge(tmp_path: Path) -> None:
    pop_no_herd = [{"name": "sq", "share": 1.0, "biases": {"status_quo_threshold_aud": 1.5, "herding_h": 0.0}}]
    pop_herd = [{"name": "herd", "share": 1.0, "biases": {"status_quo_threshold_aud": 1.5, "herding_h": 0.8}}]

    res_no_herd = run_single_simulation(
        validate_scenario_dict(
            _base_scenario_dict(end_date="2012-12-03", population=pop_no_herd),
            config_path=tmp_path / "nh.yaml",
        ),
        seed=42,
        cache_dir=tmp_path / "c1",
    )
    res_herd = run_single_simulation(
        validate_scenario_dict(
            _base_scenario_dict(end_date="2012-12-03", population=pop_herd),
            config_path=tmp_path / "h.yaml",
        ),
        seed=42,
        cache_dir=tmp_path / "c2",
    )
    res_nudged = run_single_simulation(
        validate_scenario_dict(
            _base_scenario_dict(
                end_date="2012-12-03",
                population=pop_herd,
                nudges={"neighbour_comparison_k": 2.5, "loss_framing_phi": 0.0},
            ),
            config_path=tmp_path / "k.yaml",
        ),
        seed=42,
        cache_dir=tmp_path / "c3",
    )

    assert res_herd["participation_rate_pct"] > res_no_herd["participation_rate_pct"]
    assert res_nudged["participation_rate_pct"] >= res_herd["participation_rate_pct"]


def test_anchoring_and_fixed_price_nudge(tmp_path: Path) -> None:
    pop = [{"name": "anchored", "share": 1.0, "biases": {"anchoring_w": 0.7}}]
    res_mid = run_single_simulation(
        validate_scenario_dict(
            _base_scenario_dict(pricing_mode="pair_midpoint", population=pop),
            config_path=tmp_path / "mid.yaml",
        ),
        seed=42,
        cache_dir=tmp_path / "c1",
    )
    res_fixed = run_single_simulation(
        validate_scenario_dict(
            _base_scenario_dict(pricing_mode="fixed", population=pop),
            config_path=tmp_path / "fix.yaml",
        ),
        seed=42,
        cache_dir=tmp_path / "c2",
    )

    # At w=0.7, sell ask > 190 > buy bid -> zero local trades in pair_midpoint; fixed restores all trades
    assert res_mid["local_traded_kwh"] == 0.0
    assert res_fixed["local_traded_kwh"] > 0.0


def test_loss_aversion_and_loss_framing_nudge(tmp_path: Path) -> None:
    # Higher solar share (35/50) + reference r=0.26 > expected p=0.19 so sell-side bias clearly binds
    pop = [{"name": "loss_averse", "share": 1.0, "biases": {"loss_aversion_lambda": 3.0}}]
    res_biased = run_single_simulation(
        validate_scenario_dict(
            _base_scenario_dict(
                n_solar=35,
                n_non_solar=15,
                initial_local_price=0.26,
                population=pop,
                nudges={"neighbour_comparison_k": 1.0, "loss_framing_phi": 0.0},
            ),
            config_path=tmp_path / "la.yaml",
        ),
        seed=42,
        cache_dir=tmp_path / "c1",
    )
    res_framed = run_single_simulation(
        validate_scenario_dict(
            _base_scenario_dict(
                n_solar=35,
                n_non_solar=15,
                initial_local_price=0.26,
                population=pop,
                nudges={"neighbour_comparison_k": 1.0, "loss_framing_phi": 0.7},
            ),
            config_path=tmp_path / "lf.yaml",
        ),
        seed=42,
        cache_dir=tmp_path / "c2",
    )

    assert res_biased["local_traded_kwh"] == 0.0
    assert res_framed["local_traded_kwh"] > 0.0
    assert res_biased["conservation_verified"] and res_framed["conservation_verified"]


def test_offer_threshold_does_not_change_physical_energy_balance(tmp_path: Path) -> None:
    scenario = validate_scenario_dict(
        _base_scenario_dict(n_solar=4, n_non_solar=6, end_date="2012-12-01"),
        config_path=tmp_path / "scenario.yaml",
    )
    high_threshold = replace(scenario, market=replace(scenario.market, min_offer_energy_kwh=2.0))

    baseline = run_single_simulation(scenario, seed=42, cache_dir=tmp_path / "cache")
    result = run_single_simulation(high_threshold, seed=42, cache_dir=tmp_path / "cache")

    assert baseline["offers_total"] > 0
    assert result["offers_total"] == 0
    assert result["demand_kwh"] == baseline["demand_kwh"] > 0
    assert result["supply_kwh"] == baseline["supply_kwh"] > 0
    assert result["grid_import_kwh"] == result["demand_kwh"]
    assert result["grid_export_kwh"] == result["supply_kwh"]
    assert result["conservation_verified"]


def test_synthetic_profiles_change_when_the_seed_changes(tmp_path: Path) -> None:
    scenario = validate_scenario_dict(
        _base_scenario_dict(n_solar=4, n_non_solar=6, end_date="2012-12-01"),
        config_path=tmp_path / "scenario.yaml",
    )
    new_seed = replace(scenario, data=replace(scenario.data, synthetic_seed=scenario.data.synthetic_seed + 1))

    baseline = run_single_simulation(scenario, seed=42, cache_dir=tmp_path / "shared-cache")
    changed = run_single_simulation(new_seed, seed=42, cache_dir=tmp_path / "shared-cache")
    fresh = run_single_simulation(new_seed, seed=42, cache_dir=tmp_path / "fresh-cache")

    assert changed["demand_kwh"] == fresh["demand_kwh"]
    assert changed["demand_kwh"] != baseline["demand_kwh"]


def test_population_rounding_keeps_both_groups_in_small_neighbourhood() -> None:
    household_ids = ["solar", "non-solar"]
    has_solar = {"solar": True, "non-solar": False}
    groups = [PopulationCohort(name="first", share=0.5), PopulationCohort(name="second", share=0.5)]

    _, assigned = assign_population_policies(household_ids, has_solar, groups, seed=42)

    assert set(assigned) == set(household_ids)
    assert set(assigned.values()) == {"first", "second"}


def test_mixed_population_and_cli_sweep_generates_chart(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """`biaschain run <scenario>.yaml` runs a mixed-population sweep and emits CSV, JSON, and PNG."""
    out_dir = tmp_path / "cli_out"
    raw = _base_scenario_dict(
        end_date="2012-12-01",
        population=[
            {"name": "rational", "share": 0.4, "biases": {}},
            {"name": "anchored", "share": 0.6, "biases": {"anchoring_w": 0.3}},
        ],
        sweep={
            "parameter": "anchoring_w",
            "values": [0.0, 0.4, 0.8],
            "nudge_parameter": "pricing_mode",
            "nudge_off_value": "pair_midpoint",
            "nudge_on_value": "fixed",
            "title": "Anchoring vs Fixed Price",
            "xlabel": "Anchor weight w",
        },
        output_dir=str(out_dir),
    )
    scen_path = tmp_path / "scenario.yaml"
    scen_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")

    rc = cli_main(["run", str(scen_path)])
    assert rc == 0

    summary = json.loads((out_dir / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["conservation_verified_all"] is True
    assert summary["n_runs"] == 6
    assert (out_dir / "sweep_results.csv").is_file()
    assert (out_dir / summary["chart_file"]).is_file()
    assert "Run 1/6 with seed 42, anchoring_w=0.0 and nudge off." in caplog.messages
    assert "Run 6/6 with seed 42, anchoring_w=0.8 and nudge on." in caplog.messages
    assert f"Results saved in {out_dir}" in caplog.messages
