"""Tests for neighbourhood determinism, ID formatting, zero solar for NSL, and surplus math."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from biaschain.data.ausgrid_loader import load_ausgrid_csv
from biaschain.data.cleaning import clean_and_window
from biaschain.data.config import PipelineConfig, load_config
from biaschain.data.neighbourhood import build_neighbourhood
from biaschain.data.surplus import compute_surplus_deficit


def test_neighbourhood_determinism_seed_and_ids(
    fake_workspace: dict[str, Path], fake_config: PipelineConfig
) -> None:
    raw_df, _ = load_ausgrid_csv(fake_config.raw_csv_path)
    cleaned = clean_and_window(raw_df, fake_config)

    nb1 = build_neighbourhood(
        cleaned["consumption_kwh"],
        cleaned["generation_kwh"],
        cleaned["customer_metadata"],
        fake_config,
    )
    nb2 = build_neighbourhood(
        cleaned["consumption_kwh"],
        cleaned["generation_kwh"],
        cleaned["customer_metadata"],
        fake_config,
    )

    m1 = nb1["manifest"]
    m2 = nb2["manifest"]
    assert m1.equals(m2)
    assert len(m1) == 50

    sol = m1[m1["has_solar"]]
    nsl = m1[~m1["has_solar"]]
    assert list(sol["household_id"]) == [f"SOL-{i:03d}" for i in range(1, 21)]
    assert list(nsl["household_id"]) == [f"NSL-{i:03d}" for i in range(1, 31)]

    # IDs assigned in ascending Ausgrid customer order within each group
    assert list(sol["ausgrid_customer"]) == sorted(sol["ausgrid_customer"])
    assert list(nsl["ausgrid_customer"]) == sorted(nsl["ausgrid_customer"])

    # Non-solar households must have strictly zero generation everywhere
    nsl_ids = list(nsl["household_id"])
    assert (nb1["generation_kwh"][nsl_ids] == 0.0).all().all()
    assert (nsl["generator_capacity_kwp"] == 0.0).all()

    # Different seed produces a different selection
    cfg_other_text = fake_workspace["config"].read_text(encoding="utf-8").replace("random_seed: 42", "random_seed: 99")
    cfg_other_path = fake_workspace["root"] / "configs" / "config_99.yaml"
    cfg_other_path.write_text(cfg_other_text, encoding="utf-8")
    cfg_other = load_config(cfg_other_path, project_root=fake_workspace["root"])

    nb_other = build_neighbourhood(
        cleaned["consumption_kwh"],
        cleaned["generation_kwh"],
        cleaned["customer_metadata"],
        cfg_other,
    )
    assert not m1["ausgrid_customer"].equals(nb_other["manifest"]["ausgrid_customer"])


def test_surplus_equals_production_minus_consumption(fake_config: PipelineConfig) -> None:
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
    expected_net = nb["generation_kwh"] - nb["consumption_kwh"]
    np.testing.assert_allclose(net_df.to_numpy(), expected_net.to_numpy(), atol=1e-12)
    np.testing.assert_allclose(
        (surplus_df - deficit_df).to_numpy(), expected_net.to_numpy(), atol=1e-12
    )
    assert (surplus_df >= 0.0).all().all()
    assert (deficit_df >= 0.0).all().all()
    # A household cannot simultaneously have positive surplus and positive deficit in the same slot
    assert ((surplus_df > 0.0) & (deficit_df > 0.0)).sum().sum() == 0
