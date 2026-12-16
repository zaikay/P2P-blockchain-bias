"""Tests for offer generation, validation, CLI runner, and notebook/pipeline parity."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from biaschain.data.pipeline import main as cli_main
from biaschain.data.ausgrid_loader import load_ausgrid_csv
from biaschain.data.cleaning import clean_and_window
from biaschain.data.config import PipelineConfig
from biaschain.data.neighbourhood import build_neighbourhood
from biaschain.data.offers import build_offers, validate_offers
from biaschain.data.surplus import compute_surplus_deficit
from biaschain.data.utils import WH_PER_KWH, sha256_file


def test_offers_integer_threshold_energy_conservation_and_price_rule(
    fake_config: PipelineConfig,
) -> None:
    # Construct deterministic synthetic net matrix to test threshold & rounding edge cases
    idx = pd.date_range("2012-12-01 00:00", periods=3, freq="30min")
    manifest = pd.DataFrame(
        {
            "household_id": ["SOL-001", "NSL-001"],
            "ausgrid_customer": [1, 2],
            "has_solar": [True, False],
            "generator_capacity_kwp": [2.0, 0.0],
            "postcode": ["2076", "2076"],
            "has_controlled_load": [False, False],
        }
    )
    # Period 0: SOL-001 +1.2344 kWh -> sell 1234 Wh; NSL-001 -0.5000 kWh -> buy 500 Wh
    # Period 1: SOL-001 +0.0009 kWh (< min 0.001) -> no offer; NSL-001 -0.0004 -> no offer
    # Period 2: SOL-001 0.0 -> no offer; NSL-001 -2.0006 -> buy 2001 Wh
    net_df = pd.DataFrame(
        {
            "NSL-001": [-0.5000, -0.0004, -2.0006],
            "SOL-001": [1.2344, 0.0009, 0.0],
        },
        index=idx,
    )

    bundle = build_offers(net_df, manifest, fake_config)
    offers_df = bundle["offers_df"]
    mparams = bundle["market_params"]

    assert mparams["feed_in_tariff_int"] == 80
    assert mparams["retail_price_int"] == 300
    assert mparams["local_price_int"] == 190
    assert len(offers_df) == 3

    for col in ("period", "quantity_wh", "limit_price"):
        assert pd.api.types.is_integer_dtype(offers_df[col])

    # Period 1 below threshold produced zero offers
    assert (offers_df["period"] == 1).sum() == 0

    # Price rule: sell == fit_int (80), buy == retail_int (300)
    sell_rows = offers_df[offers_df["side"] == "sell"]
    buy_rows = offers_df[offers_df["side"] == "buy"]
    assert (sell_rows["limit_price"] == 80).all()
    assert (buy_rows["limit_price"] == 300).all()
    assert list(sell_rows["quantity_wh"]) == [1234]
    assert list(buy_rows["quantity_wh"]) == [500, 2001]


def test_offers_total_wh_matches_surplus_deficit_within_rounding(
    fake_config: PipelineConfig,
) -> None:
    raw_df, _ = load_ausgrid_csv(fake_config.raw_csv_path)
    cleaned = clean_and_window(raw_df, fake_config)
    nb = build_neighbourhood(
        cleaned["consumption_kwh"],
        cleaned["generation_kwh"],
        cleaned["customer_metadata"],
        fake_config,
    )
    net_df, surplus_df, deficit_df = compute_surplus_deficit(
        nb["consumption_kwh"], nb["generation_kwh"]
    )
    bundle = build_offers(net_df, nb["manifest"], fake_config)
    offers_df = bundle["offers_df"]

    sell_wh = int(offers_df.loc[offers_df["side"] == "sell", "quantity_wh"].sum())
    buy_wh = int(offers_df.loc[offers_df["side"] == "buy", "quantity_wh"].sum())

    expected_sell_wh = float(surplus_df.to_numpy().sum()) * WH_PER_KWH
    expected_buy_wh = float(deficit_df.to_numpy().sum()) * WH_PER_KWH

    # Max rounding + sub-threshold (<= 1 Wh per slot) tolerance
    n_slots = net_df.size
    assert abs(sell_wh - expected_sell_wh) <= n_slots * 1.0
    assert abs(buy_wh - expected_buy_wh) <= n_slots * 1.0


def test_validate_offers_rejects_bad_data() -> None:
    valid = [
        {"period": 0, "household_id": "SOL-001", "side": "sell", "quantity_wh": 500, "limit_price": 80}
    ]
    validate_offers(valid, n_periods=10, known_household_ids={"SOL-001"})

    # Float quantity
    with pytest.raises(ValueError):
        validate_offers(
            [{"period": 0, "household_id": "SOL-001", "side": "sell", "quantity_wh": 500.0, "limit_price": 80}],
            n_periods=10,
            known_household_ids={"SOL-001"},
        )

    # Boolean in int field
    with pytest.raises(ValueError):
        validate_offers(
            [{"period": True, "household_id": "SOL-001", "side": "sell", "quantity_wh": 500, "limit_price": 80}],
            n_periods=10,
            known_household_ids={"SOL-001"},
        )

    # Zero/negative quantity
    with pytest.raises(ValueError):
        validate_offers(
            [{"period": 0, "household_id": "SOL-001", "side": "sell", "quantity_wh": 0, "limit_price": 80}],
            n_periods=10,
            known_household_ids={"SOL-001"},
        )

    # Invalid side
    with pytest.raises(ValueError):
        validate_offers(
            [{"period": 0, "household_id": "SOL-001", "side": "short", "quantity_wh": 100, "limit_price": 80}],
            n_periods=10,
            known_household_ids={"SOL-001"},
        )

    # Period out of range
    with pytest.raises(ValueError):
        validate_offers(
            [{"period": 10, "household_id": "SOL-001", "side": "sell", "quantity_wh": 100, "limit_price": 80}],
            n_periods=10,
            known_household_ids={"SOL-001"},
        )

    # Unknown household ID
    with pytest.raises(ValueError):
        validate_offers(
            [{"period": 0, "household_id": "SOL-999", "side": "sell", "quantity_wh": 100, "limit_price": 80}],
            n_periods=10,
            known_household_ids={"SOL-001"},
        )

    # Wrong price rule
    with pytest.raises(ValueError):
        validate_offers(
            valid,
            n_periods=10,
            known_household_ids={"SOL-001"},
            expected_sell_price=90,
        )


def test_cli_fails_clearly_when_raw_csv_missing(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir(parents=True)
    shutil.copy2(repo_root / "data" / "configs" / "config.yaml", cfg_dir / "config.yaml")

    exit_code = cli_main(["--config", str(cfg_dir / "config.yaml"), "--stage", "all"])
    assert exit_code != 0


@pytest.mark.slow
def test_headless_pipeline_and_notebook_parity_offers_csv_hash(
    fake_workspace: dict[str, Path],
) -> None:
    """Execute headless CLI and all 5 notebooks on the synthetic fixture and compare offers.csv SHA-256."""
    repo_root = Path(__file__).resolve().parents[1]
    ws_root = fake_workspace["root"]

    nb_dir = ws_root / "notebooks"
    shutil.copytree(repo_root / "data" / "notebooks", nb_dir)

    # 1. Run headless pipeline
    rc = cli_main(["--config", str(fake_workspace["config"]), "--stage", "all", "--force"])
    assert rc == 0
    offers_csv = ws_root / "outputs" / "offers" / "offers.csv"
    assert offers_csv.is_file()
    headless_hash = sha256_file(offers_csv)

    # Remove generated outputs/processed so notebooks execute cleanly from scratch
    shutil.rmtree(ws_root / "outputs")
    shutil.rmtree(ws_root / "data" / "processed")

    env = os.environ.copy()
    env["BIASCHAIN_PROJECT_ROOT"] = str(ws_root)
    env["BIASCHAIN_CONFIG"] = str(fake_workspace["config"])
    env["PYTHONPATH"] = str(repo_root)

    nb_names = [
        "01_data_exploration_and_audit.ipynb",
        "02_cleaning_and_window_selection.ipynb",
        "03_neighbourhood_construction.ipynb",
        "04_surplus_and_visualisation.ipynb",
        "05_offer_generation_and_export.ipynb",
    ]
    for nb_name in nb_names:
        cmd = [
            sys.executable,
            "-m",
            "jupyter",
            "nbconvert",
            "--execute",
            "--to",
            "notebook",
            "--inplace",
            str(nb_dir / nb_name),
        ]
        res = subprocess.run(cmd, cwd=str(nb_dir), env=env, capture_output=True, text=True)
        assert res.returncode == 0, f"Notebook {nb_name} failed:\n{res.stderr}\n{res.stdout}"

    assert offers_csv.is_file()
    notebook_hash = sha256_file(offers_csv)
    assert notebook_hash == headless_hash
