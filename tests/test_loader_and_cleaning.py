"""Tests for Ausgrid CSV loading, ragged rows, timestamps, and Stage 2 cleaning."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from biaschain.data.ausgrid_loader import load_ausgrid_csv, parse_ausgrid_dates, slot_start_timestamps
from biaschain.data.cleaning import clean_and_window
from biaschain.data.config import PipelineConfig, load_config
from biaschain.data.synthetic import make_fake_ausgrid_csv
from biaschain.data.utils import SLOT_LABELS


def test_ragged_row_parsing_preserves_na_without_column_shift(tmp_path: Path) -> None:
    csv_path = tmp_path / "ragged.csv"
    make_fake_ausgrid_csv(
        csv_path,
        n_customers=5,
        n_days=5,
        include_na_customers=(2,),
        zero_gg_customer=None,
        incomplete_customer=None,
    )
    df, info = load_ausgrid_csv(csv_path)

    assert info["has_title_line"] is True
    assert info["header_field_count"] == 53
    # Both 53-field and 54-field data rows exist in the same file
    assert set(info["field_count_distribution"].keys()) == {"53", "54"}

    na_rows = df[df["row_quality"] == "NA"]
    assert len(na_rows) == 1
    assert int(na_rows.iloc[0]["customer"]) == 2
    assert na_rows.iloc[0]["category"] == "GC"
    # Verify last slot column '0:00' is numeric float, NOT 'NA'
    assert pd.api.types.is_float_dtype(df["0:00"])
    assert df["0:00"].notna().all()


def test_date_parsing_both_ausgrid_formats_and_errors() -> None:
    s1 = parse_ausgrid_dates(pd.Series(["1-Jul-10", "30-Jun-11"]))
    assert list(s1.dt.strftime("%Y-%m-%d")) == ["2010-07-01", "2011-06-30"]

    s2 = parse_ausgrid_dates(pd.Series(["1/07/2012", "30/06/2013"]))
    assert list(s2.dt.strftime("%Y-%m-%d")) == ["2012-07-01", "2013-06-30"]

    with pytest.raises(ValueError, match="Failed to parse"):
        parse_ausgrid_dates(pd.Series(["2012-12-01", "not-a-date"]))


def test_slot_start_timestamps_0_00_belongs_to_same_date() -> None:
    dates = pd.Series([pd.Timestamp("2012-12-01")])
    stamps = slot_start_timestamps(dates)
    assert len(stamps) == 48
    # First slot ("0:30") starts at 00:00 on 2012-12-01
    assert stamps[0] == pd.Timestamp("2012-12-01 00:00:00")
    # Last slot ("0:00") starts at 23:30 on the SAME date (2012-12-01)
    assert stamps[-1] == pd.Timestamp("2012-12-01 23:30:00")
    assert SLOT_LABELS[0] == "0:30"
    assert SLOT_LABELS[-1] == "0:00"


def test_cleaning_filters_and_60min_aggregation(fake_workspace: dict[str, Path], fake_config: PipelineConfig) -> None:
    raw_df, _ = load_ausgrid_csv(fake_config.raw_csv_path)
    cleaned_30 = clean_and_window(raw_df, fake_config)
    funnel = cleaned_30["summary"]["filter_funnel"]

    # Customers 2 & 5 have NA in window; customer 4 is incomplete; customer 3 has zero GG
    assert funnel["total_customers_in_file"] == 65
    assert funnel["customers_with_na_in_window"] == 2
    assert funnel["after_na_policy"] == 63
    assert funnel["after_no_nan_completeness"] == 62
    assert funnel["after_nonzero_gg"] == 61

    cons_30 = cleaned_30["consumption_kwh"]
    gen_30 = cleaned_30["generation_kwh"]
    assert len(cons_30) == 30 * 48  # Dec 1..30 inclusive
    assert cons_30.index[0] == pd.Timestamp("2012-12-01 00:00:00")
    assert cons_30.index[-1] == pd.Timestamp("2012-12-30 23:30:00")
    assert not cons_30.isna().any().any()
    assert not gen_30.isna().any().any()

    # Verify 60min resolution sums adjacent 30min slots exactly
    import yaml
    raw_cfg = yaml.safe_load(fake_workspace["config"].read_text(encoding="utf-8"))
    raw_cfg["simulation"]["time_resolution"] = "60min"
    cfg_60_path = fake_workspace["root"] / "configs" / "config_60.yaml"
    cfg_60_path.write_text(yaml.safe_dump(raw_cfg, sort_keys=False), encoding="utf-8")
    cfg_60 = load_config(cfg_60_path, project_root=fake_workspace["root"])

    cleaned_60 = clean_and_window(raw_df, cfg_60)
    cons_60 = cleaned_60["consumption_kwh"]
    assert len(cons_60) == 30 * 24
    assert cons_60.sum().sum() == pytest.approx(cons_30.sum().sum())
    assert cons_60.iloc[0].equals(cons_30.iloc[0] + cons_30.iloc[1])
