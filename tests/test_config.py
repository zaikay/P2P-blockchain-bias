"""Tests for configuration loading, resolution, DST window, and pricing rules."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import pytest
import yaml

from biaschain.data.config import (
    compute_local_price,
    load_config,
    nsw_dst_changeover_dates,
    parse_time_resolution_minutes,
    validate_config_dict,
    validate_window_dst,
)


def _base_raw_config() -> dict:
    repo_root = Path(__file__).resolve().parents[1]
    return yaml.safe_load((repo_root / "data" / "configs" / "config.yaml").read_text(encoding="utf-8"))


def test_load_master_config_succeeds() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = load_config(repo_root / "data" / "configs" / "config.yaml", project_root=repo_root / "data")
    assert cfg.simulation.random_seed == 42
    assert cfg.slot_minutes == 30
    assert cfg.trading.local_price_aud_per_kwh == pytest.approx(0.19)


def test_rejects_15min_and_non_multiple_resolutions() -> None:
    assert parse_time_resolution_minutes("30min") == 30
    assert parse_time_resolution_minutes("60min") == 60
    assert parse_time_resolution_minutes("90min") == 90

    for bad in ("15min", "10min", "45min", "0min", "1h", "-30min"):
        with pytest.raises(ValueError):
            parse_time_resolution_minutes(bad)


def test_config_rejects_15min(tmp_path: Path) -> None:
    raw = _base_raw_config()
    raw["simulation"]["time_resolution"] = "15min"
    with pytest.raises(ValueError, match="upsampling"):
        validate_config_dict(raw, project_root=tmp_path, config_path=tmp_path / "c.yaml")


def test_nsw_dst_dates_and_window_validation() -> None:
    apr_2012, oct_2012 = nsw_dst_changeover_dates(2012)
    assert apr_2012 == date(2012, 4, 1)
    assert oct_2012 == date(2012, 10, 7)

    apr_2013, oct_2013 = nsw_dst_changeover_dates(2013)
    assert apr_2013 == date(2013, 4, 7)
    assert oct_2013 == date(2013, 10, 6)

    # Valid December window
    validate_window_dst(date(2012, 12, 1), date(2012, 12, 30))

    # Window crossing October changeover
    with pytest.raises(ValueError, match="2012-10-07"):
        validate_window_dst(date(2012, 10, 1), date(2012, 10, 15))

    # Window ending on April changeover
    with pytest.raises(ValueError, match="2013-04-07"):
        validate_window_dst(date(2013, 4, 1), date(2013, 4, 7))

    # Reversed dates
    with pytest.raises(ValueError):
        validate_window_dst(date(2012, 12, 10), date(2012, 12, 1))


def test_pricing_mechanisms_and_bounds() -> None:
    assert compute_local_price("midpoint", 0.08, 0.30, 0.19) == pytest.approx(0.19)
    assert compute_local_price("fixed", 0.08, 0.30, 0.25) == pytest.approx(0.25)
    assert compute_local_price("fixed", 0.08, 0.30, 0.30) == pytest.approx(0.30)
    assert compute_local_price("feed_in_tariff_equivalent", 0.08, 0.30, 0.19) == pytest.approx(0.08)

    # Invalid: fixed <= feed_in
    with pytest.raises(ValueError):
        compute_local_price("fixed", 0.08, 0.30, 0.08)
    with pytest.raises(ValueError):
        compute_local_price("fixed", 0.08, 0.30, 0.05)

    # Invalid: fixed > retail
    with pytest.raises(ValueError):
        compute_local_price("fixed", 0.08, 0.30, 0.35)

    # Invalid: feed_in >= retail
    with pytest.raises(ValueError):
        compute_local_price("midpoint", 0.30, 0.30, 0.30)


def test_processed_dir_mismatch_logs_warning_and_uses_data_dir(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    raw = _base_raw_config()
    raw["data"]["processed_dir"] = "data/processed"
    raw["outputs"]["processed_dir"] = "data/other_processed"
    with caplog.at_level(logging.WARNING):
        cfg = validate_config_dict(raw, project_root=tmp_path, config_path=tmp_path / "c.yaml")
    assert cfg.outputs.processed_dir == "data/processed"
    assert any("differs from data.processed_dir" in rec.message for rec in caplog.records)
