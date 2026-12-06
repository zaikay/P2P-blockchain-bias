"""Shared pytest fixtures for BiasChain Student B tests."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
for _p in (_REPO_ROOT, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from src.config import PipelineConfig, load_config
from tests.fixtures.make_fake_ausgrid import make_fake_ausgrid_csv


@pytest.fixture()
def fake_workspace(tmp_path: Path) -> dict[str, Path]:
    """Create an isolated temporary workspace with synthetic Ausgrid data and config."""
    raw_dir = tmp_path / "data" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    csv_path = raw_dir / "Solar home 2012-2013.csv"
    make_fake_ausgrid_csv(
        csv_path,
        n_customers=65,
        start_date=date(2012, 11, 29),
        n_days=33,
        seed=123,
    )

    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    repo_root = Path(__file__).resolve().parents[1]
    base_cfg = yaml.safe_load((repo_root / "configs" / "config.yaml").read_text(encoding="utf-8"))
    cfg_path = cfg_dir / "config.yaml"
    cfg_path.write_text(yaml.safe_dump(base_cfg, sort_keys=False), encoding="utf-8")

    return {
        "root": tmp_path,
        "config": cfg_path,
        "raw_csv": csv_path,
    }


@pytest.fixture()
def fake_config(fake_workspace: dict[str, Path]) -> PipelineConfig:
    """Return validated PipelineConfig bound to fake_workspace."""
    return load_config(fake_workspace["config"], project_root=fake_workspace["root"])
