"""Integration tests for upgraded EnergyMarket.sol running on a live Anvil node."""

from __future__ import annotations

import socket
import subprocess
import time

import pytest
from web3 import Web3
from web3.exceptions import ContractLogicError

from biaschain.experiments.runner import run_single_simulation
from biaschain.market.chain import AnvilMarketBackend, find_anvil_executable
from biaschain.scenario import load_scenario


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def anvil_rpc_url():
    anvil_exe = find_anvil_executable()
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [anvil_exe, "--host", "127.0.0.1", "--port", str(port), "--chain-id", "31337", "--accounts", "50"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        w3 = Web3(Web3.HTTPProvider(url))
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if w3.is_connected() and w3.eth.chain_id == 31337:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Ephemeral Anvil failed to start in time.")
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=5)


@pytest.mark.anvil
def test_contract_enrolment_pricing_modes_period_isolation_and_transparency(anvil_rpc_url: str) -> None:
    hh_ids = ["SOL-001", "NSL-001", "NSL-002"]

    # 1. Opt-in default blocks offers until optIn(), PairMidpoint settles at midpoint, publishes stats
    backend = AnvilMarketBackend(
        rpc_url=anvil_rpc_url,
        household_ids=hh_ids,
        initial_credits=1_000_000,
        default_enrolment="opt_in",
        pricing_mode="pair_midpoint",
        fixed_price_per_wh=190,
        initial_local_price_per_wh=190,
    )
    assert backend.enrolled_map() == {"SOL-001": False, "NSL-001": False, "NSL-002": False}
    share, price = backend.get_transparency()
    assert share == pytest.approx(0.0)
    assert price == 190

    with pytest.raises((ContractLogicError, ValueError, RuntimeError)):
        backend.submit_offer(period=0, hh_id="SOL-001", side="sell", quantity_wh=100, price_per_wh=80)

    backend.opt_in("SOL-001")
    backend.opt_in("NSL-001")
    pub_sell = backend.submit_offer(period=0, hh_id="SOL-001", side="sell", quantity_wh=200, price_per_wh=80)
    pub_buy_p0 = backend.submit_offer(period=0, hh_id="NSL-001", side="buy", quantity_wh=150, price_per_wh=300)
    pub_buy_p1 = backend.submit_offer(period=1, hh_id="NSL-001", side="buy", quantity_wh=150, price_per_wh=300)

    # Cross-period settlement must revert
    with pytest.raises((ContractLogicError, ValueError, RuntimeError)):
        backend.settle_pair(pub_sell, pub_buy_p1, 150)

    trade = backend.settle_pair(pub_sell, pub_buy_p0, 150)
    assert trade["price_per_wh"] == 190
    assert trade["total_credits"] == 150 * 190

    # Publish day 0 stats from chain
    day0_share, day0_avg_price, _, _ = backend.publish_daily_stats(0)
    assert day0_share == pytest.approx(6666 / 10_000)
    assert day0_avg_price == 190

    # 2. Opt-out default starts everyone enrolled, Fixed pricing ignores offered limit prices
    fixed_backend = AnvilMarketBackend(
        rpc_url=anvil_rpc_url,
        household_ids=hh_ids,
        initial_credits=1_000_000,
        default_enrolment="opt_out",
        pricing_mode="fixed",
        fixed_price_per_wh=210,
        initial_local_price_per_wh=190,
    )
    assert fixed_backend.enrolled_map() == {"SOL-001": True, "NSL-001": True, "NSL-002": True}
    fixed_backend.opt_out("NSL-002")
    assert not fixed_backend.is_enrolled("NSL-002")

    # Even with sell=280 > buy=100, Fixed mode settles at 210
    s_pub = fixed_backend.submit_offer(period=0, hh_id="SOL-001", side="sell", quantity_wh=100, price_per_wh=280)
    b_pub = fixed_backend.submit_offer(period=0, hh_id="NSL-001", side="buy", quantity_wh=100, price_per_wh=100)
    fixed_trade = fixed_backend.settle_pair(s_pub, b_pub, 100)
    assert fixed_trade["price_per_wh"] == 210
    assert fixed_trade["total_credits"] == 21_000

    day0_share_f, day0_avg_f, _, _ = fixed_backend.publish_daily_stats(0)
    assert day0_share_f == pytest.approx(6666 / 10_000)
    assert day0_avg_f == 210


@pytest.mark.anvil
def test_50_household_mixed_scenario_on_anvil(anvil_rpc_url: str, tmp_path: Path) -> None:
    """Run 50 households with mixed biases on live Anvil and verify conservation + gas logging."""
    from dataclasses import replace
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]
    base_scen = load_scenario(repo_root / "configs" / "demo_mixed_anvil.yaml")
    # Run 1 full day (48 periods) on ephemeral Anvil with updated RPC URL
    scen = replace(
        base_scen,
        neighbourhood=replace(base_scen.neighbourhood, end_date=base_scen.neighbourhood.start_date),
        execution=replace(base_scen.execution, rpc_url=anvil_rpc_url),
    )
    period_csv = tmp_path / "anvil_day.csv"
    res = run_single_simulation(
        scen,
        seed=42,
        backend_name="anvil",
        cache_dir=tmp_path / "cache",
        period_csv_path=period_csv,
    )
    assert res["backend"] == "anvil"
    assert res["n_periods"] == 48
    assert res["conservation_verified"] is True
    assert res["total_gas"] > 0
    assert res["offers_total"] > 0
    assert res["trades_total"] > 0
    assert period_csv.is_file()
