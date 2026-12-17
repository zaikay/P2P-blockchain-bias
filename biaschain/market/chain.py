"""Ethereum / Anvil contract loading, deployment, household binding, and market driver."""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from web3 import Web3

from biaschain.households import Household
from biaschain.market.matching import Offer, read_csv_rows
from biaschain.resources import find_installed_asset

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_OUTPUTS = PROJECT_ROOT / "data" / "outputs"
HOUSEHOLD_COUNT = 50
CREDITS_PER_AUD = 1_000_000
WH_PER_KWH = 1_000
OFFER_SIDES = {"buy": 0, "sell": 1}
ENROLMENT_CODES = {"opt_in": 0, "opt_out": 1}
PRICING_MODE_CODES = {"pair_midpoint": 0, "fixed": 1}


def find_forge_executable() -> str:
    """Locate the Forge binary on PATH or in ~/.foundry/bin."""
    found = shutil.which("forge")
    if found:
        return found
    candidate = Path.home() / ".foundry" / "bin" / ("forge.exe" if os.name == "nt" else "forge")
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError("Foundry `forge` executable not found on PATH or in ~/.foundry/bin.")


def find_anvil_executable() -> str:
    """Locate the Anvil binary on PATH or in ~/.foundry/bin."""
    found = shutil.which("anvil")
    if found:
        return found
    candidate = Path.home() / ".foundry" / "bin" / ("anvil.exe" if os.name == "nt" else "anvil")
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError("Foundry `anvil` executable not found on PATH or in ~/.foundry/bin.")


def compile_energy_market(project_root: Path | None = None) -> dict[str, Any]:
    """Compile contracts/EnergyMarket.sol using Forge and return the parsed JSON artifact."""
    root = project_root or PROJECT_ROOT
    sol_path = root / "contracts" / "EnergyMarket.sol"
    if project_root is None and not sol_path.is_file():
        sol_path = find_installed_asset("contracts", sol_path.name) or sol_path
        root = Path.cwd()
    if not sol_path.is_file():
        raise FileNotFoundError(f"Smart contract not found: {sol_path}")

    forge_dir = root / ".biaschain" / "forge"
    src_dir = forge_dir / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    target_sol = src_dir / "EnergyMarket.sol"
    artifact_path = forge_dir / "out" / "EnergyMarket.sol" / "EnergyMarket.json"

    needs_build = (
        not artifact_path.is_file()
        or not target_sol.is_file()
        or target_sol.read_bytes() != sol_path.read_bytes()
    )
    if needs_build:
        shutil.copy2(sol_path, target_sol)
        forge_exe = find_forge_executable()
        res = subprocess.run(
            [forge_exe, "build", "--use", "0.8.24", "--root", ".", "--out", "out"],
            cwd=str(forge_dir),
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Forge compilation failed:\n{res.stderr}\n{res.stdout}")

    return json.loads(artifact_path.read_text(encoding="utf-8"))


def load_contract(project_root: Path | None = None, rpc_url: str | None = None):
    """Connect to local Anvil and return (web3, deployed EnergyMarket contract)."""
    root = project_root or PROJECT_ROOT
    local_dir = root / ".biaschain"
    artifact_path = local_dir / "forge" / "out" / "EnergyMarket.sol" / "EnergyMarket.json"
    address_path = local_dir / "market-address.txt"
    if not artifact_path.is_file() or not address_path.is_file():
        raise RuntimeError("Contract artifacts missing; run scripts/start.sh or scripts/start.ps1 first.")

    url = rpc_url or os.environ.get("BIASCHAIN_RPC_URL", "http://127.0.0.1:8545")
    web3 = Web3(Web3.HTTPProvider(url))
    if not web3.is_connected() or web3.eth.chain_id != 31337:
        raise RuntimeError(f"The local Anvil network is unavailable at {url}.")

    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    address = Web3.to_checksum_address(address_path.read_text(encoding="utf-8").strip())
    expected_bytecode = Web3.to_bytes(hexstr=artifact["deployedBytecode"]["object"])
    if web3.eth.get_code(address) != expected_bytecode:
        raise RuntimeError("EnergyMarket bytecode mismatch on this chain; redeploy the contract.")
    contract = web3.eth.contract(address=address, abi=artifact["abi"])
    return web3, contract


def deploy_energy_market(
    web3: Web3,
    *,
    accounts: list[str],
    initial_credits: int,
    default_enrolment: str,
    pricing_mode: str,
    fixed_price_per_wh: int,
    initial_local_price_per_wh: int,
    project_root: Path | None = None,
):
    """Compile and deploy a fresh EnergyMarket instance on Anvil, returning (contract, deploy_receipt)."""
    artifact = compile_energy_market(project_root=project_root)
    contract_factory = web3.eth.contract(
        abi=artifact["abi"],
        bytecode=artifact["bytecode"]["object"],
    )
    enrolment_code = ENROLMENT_CODES[default_enrolment]
    pricing_code = PRICING_MODE_CODES[pricing_mode]

    tx_hash = contract_factory.constructor(
        accounts,
        int(initial_credits),
        enrolment_code,
        pricing_code,
        int(fixed_price_per_wh),
        int(initial_local_price_per_wh),
    ).transact({"from": accounts[0]})
    receipt = web3.eth.wait_for_transaction_receipt(tx_hash)
    if receipt["status"] != 1:
        raise RuntimeError("EnergyMarket deployment transaction failed.")

    contract = web3.eth.contract(
        address=Web3.to_checksum_address(receipt["contractAddress"]),
        abi=artifact["abi"],
    )
    return contract, receipt


class AnvilMarketBackend:
    """Real on-chain Anvil driver executing EnergyMarket.sol transactions."""

    def __init__(
        self,
        *,
        rpc_url: str,
        household_ids: list[str],
        initial_credits: int,
        default_enrolment: str,
        pricing_mode: str,
        fixed_price_per_wh: int,
        initial_local_price_per_wh: int,
        project_root: Path | None = None,
    ) -> None:
        self.web3 = Web3(Web3.HTTPProvider(rpc_url))
        if not self.web3.is_connected() or self.web3.eth.chain_id != 31337:
            raise RuntimeError(f"Anvil node not reachable at {rpc_url} (expected chain_id=31337).")

        all_accounts = list(self.web3.eth.accounts)
        if len(all_accounts) < len(household_ids):
            raise RuntimeError(
                f"Anvil provides {len(all_accounts)} accounts, need {len(household_ids)}."
            )
        self.accounts = [Web3.to_checksum_address(a) for a in all_accounts[: len(household_ids)]]
        self.household_ids = list(household_ids)
        self.addr_by_hh = dict(zip(self.household_ids, self.accounts))
        self.hh_by_addr = {addr.lower(): hh for hh, addr in self.addr_by_hh.items()}
        self.pricing_mode = pricing_mode
        self.fixed_price_per_wh = int(fixed_price_per_wh)

        self.contract, deploy_receipt = deploy_energy_market(
            self.web3,
            accounts=self.accounts,
            initial_credits=initial_credits,
            default_enrolment=default_enrolment,
            pricing_mode=pricing_mode,
            fixed_price_per_wh=fixed_price_per_wh,
            initial_local_price_per_wh=initial_local_price_per_wh,
            project_root=project_root,
        )
        self.deploy_gas = int(deploy_receipt["gasUsed"])
        self.deploy_fee_wei = int(deploy_receipt["gasUsed"]) * int(deploy_receipt["effectiveGasPrice"])

    @property
    def contract_address(self) -> str:
        return str(self.contract.address)

    def opt_in(self, hh_id: str) -> tuple[int, int]:
        tx = self.contract.functions.optIn().transact({"from": self.addr_by_hh[hh_id]})
        receipt = self.web3.eth.wait_for_transaction_receipt(tx)
        if receipt["status"] != 1:
            raise RuntimeError(f"optIn failed for {hh_id}")
        gas = int(receipt["gasUsed"])
        return gas, gas * int(receipt["effectiveGasPrice"])

    def opt_out(self, hh_id: str) -> tuple[int, int]:
        tx = self.contract.functions.optOut().transact({"from": self.addr_by_hh[hh_id]})
        receipt = self.web3.eth.wait_for_transaction_receipt(tx)
        if receipt["status"] != 1:
            raise RuntimeError(f"optOut failed for {hh_id}")
        gas = int(receipt["gasUsed"])
        return gas, gas * int(receipt["effectiveGasPrice"])

    def is_enrolled(self, hh_id: str) -> bool:
        return bool(self.contract.functions.enrolled(self.addr_by_hh[hh_id]).call())

    def enrolled_map(self) -> dict[str, bool]:
        return {hh_id: self.is_enrolled(hh_id) for hh_id in self.household_ids}

    def get_transparency(self) -> tuple[float, int]:
        """Read (enrolled_share in [0, 1], last_local_price_per_wh) directly from the contract."""
        share_bps = int(self.contract.functions.enrolledShareBps().call())
        last_price = int(self.contract.functions.lastLocalPricePerWh().call())
        return share_bps / 10_000.0, last_price

    def submit_offer(
        self,
        *,
        period: int,
        hh_id: str,
        side: str,
        quantity_wh: int,
        price_per_wh: int,
    ) -> dict[str, Any]:
        side_code = OFFER_SIDES[side]
        addr = self.addr_by_hh[hh_id]
        tx = self.contract.functions.submitOffer(
            int(period), side_code, int(quantity_wh), int(price_per_wh)
        ).transact({"from": addr})
        receipt = self.web3.eth.wait_for_transaction_receipt(tx)
        if receipt["status"] != 1:
            raise RuntimeError(f"submitOffer failed for {hh_id} in period {period}")

        event = self.contract.events.OfferSubmitted().process_receipt(receipt)[0]
        gas = int(receipt["gasUsed"])
        fee_wei = gas * int(receipt["effectiveGasPrice"])
        return {
            "household": hh_id,
            "household_address": addr,
            "offer_id": int(event["args"]["offerId"]),
            "operation": side,
            "quantity_wh": int(quantity_wh),
            "price_per_wh": int(price_per_wh),
            "gas_used": gas,
            "fee_wei": fee_wei,
            "block_number": int(receipt["blockNumber"]),
            "transaction_hash": self.web3.to_hex(tx),
        }

    def settle_pair(
        self,
        seller_pub: dict[str, Any],
        buyer_pub: dict[str, Any],
        expected_qty_wh: int,
    ) -> dict[str, Any]:
        sell_id = int(seller_pub["offer_id"])
        buy_id = int(buyer_pub["offer_id"])
        tx = self.contract.functions.settle(sell_id, buy_id).transact(
            {"from": buyer_pub["household_address"]}
        )
        receipt = self.web3.eth.wait_for_transaction_receipt(tx)
        if receipt["status"] != 1:
            raise RuntimeError(f"settle failed for sell={sell_id}, buy={buy_id}")

        events = self.contract.events.TradeSettled().process_receipt(receipt)
        if len(events) != 1:
            raise RuntimeError("Expected exactly one TradeSettled event.")
        args = events[0]["args"]
        if int(args["quantityWh"]) != expected_qty_wh:
            raise RuntimeError(f"Quantity mismatch on-chain: {args['quantityWh']} != {expected_qty_wh}")

        gas = int(receipt["gasUsed"])
        fee_wei = gas * int(receipt["effectiveGasPrice"])
        return {
            "seller": seller_pub["household"],
            "buyer": buyer_pub["household"],
            "sell_offer_id": sell_id,
            "buy_offer_id": buy_id,
            "quantity_wh": int(args["quantityWh"]),
            "price_per_wh": int(args["pricePerWh"]),
            "total_credits": int(args["totalCredits"]),
            "gas_used": gas,
            "fee_wei": fee_wei,
            "block_number": int(receipt["blockNumber"]),
            "transaction_hash": self.web3.to_hex(tx),
        }

    def publish_daily_stats(self, day_index: int) -> tuple[float, int, int, int]:
        """Call publishDailyStats on-chain and return (enrolled_share, avg_local_price, gas, fee_wei)."""
        tx = self.contract.functions.publishDailyStats(int(day_index)).transact(
            {"from": self.accounts[0]}
        )
        receipt = self.web3.eth.wait_for_transaction_receipt(tx)
        if receipt["status"] != 1:
            raise RuntimeError(f"publishDailyStats failed for day {day_index}")
        event = self.contract.events.DailyStatsPublished().process_receipt(receipt)[0]["args"]
        gas = int(receipt["gasUsed"])
        fee_wei = gas * int(receipt["effectiveGasPrice"])
        return (
            int(event["enrolledShareBps"]) / 10_000.0,
            int(event["avgLocalPricePerWh"]),
            gas,
            fee_wei,
        )

    def credit_balances(self) -> dict[str, int]:
        return {
            hh_id: int(self.contract.functions.creditsOf(addr).call())
            for hh_id, addr in self.addr_by_hh.items()
        }


def load_households(web3, contract, names) -> list[Household]:
    """Bind distinct Anvil accounts to Household instances."""
    accounts = web3.eth.accounts[: len(names)]
    if len({address.lower() for address in accounts}) != len(names):
        raise RuntimeError(f"Expected {len(names)} distinct Anvil accounts.")
    return [Household(name, address, contract) for name, address in zip(names, accounts)]


def load_registered_households(web3, contract, household_ids) -> dict[str, Household]:
    """Bind household IDs to Anvil accounts and verify on-chain registration."""
    households = {household.name: household for household in load_households(web3, contract, household_ids)}
    for household in households.values():
        if not contract.functions.isHousehold(household.address).call():
            raise RuntimeError(f"Anvil account for {household.name} is missing from EnergyMarket.")
    return households


def submit_offer(
    web3,
    contract,
    *,
    household: Household,
    operation: str,
    quantity_wh: int,
    price_per_wh: int,
    period: int = 0,
) -> dict[str, Any]:
    """Submit a buy/sell offer on-chain and return its verified receipt metadata."""
    side, send_offer = {
        "buy": (0, household.submit_buy_offer),
        "sell": (1, household.submit_sell_offer),
    }[operation]
    transaction_hash = send_offer(quantity_wh, price_per_wh, period=period)

    receipt = web3.eth.wait_for_transaction_receipt(transaction_hash)
    if receipt["status"] != 1:
        raise RuntimeError("Offer submission failed.")

    event = contract.events.OfferSubmitted().process_receipt(receipt)[0]
    offer_id = event["args"]["offerId"]
    block_number = receipt["blockNumber"]
    recorded_address, recorded_side, recorded_quantity, recorded_price, recorded_period = (
        contract.functions.offers(offer_id).call(block_identifier=block_number)
    )
    if (recorded_address.lower(), recorded_side, recorded_quantity, recorded_price, recorded_period) != (
        household.address.lower(),
        side,
        quantity_wh,
        price_per_wh,
        period,
    ):
        raise RuntimeError("The offer recorded on-chain differs from the submitted offer.")

    previous_block = block_number - 1
    credits_before = household.credit_balance(block_identifier=previous_block)
    credits_after = household.credit_balance(block_identifier=block_number)
    eth_before_wei = web3.eth.get_balance(household.address, block_identifier=previous_block)
    eth_after_wei = web3.eth.get_balance(household.address, block_identifier=block_number)

    gas_used = receipt["gasUsed"]
    gas_price_wei = receipt["effectiveGasPrice"]
    fee_wei = gas_used * gas_price_wei
    return {
        "operation": operation,
        "household": household.name,
        "household_address": household.address,
        "offer_id": offer_id,
        "period": recorded_period,
        "block_number": block_number,
        "quantity_wh": recorded_quantity,
        "price_per_wh": recorded_price,
        "credits_before": credits_before,
        "credits_after": credits_after,
        "eth_balance_before": format(Web3.from_wei(eth_before_wei, "ether"), "f"),
        "eth_balance_after": format(Web3.from_wei(eth_after_wei, "ether"), "f"),
        "gas_used": gas_used,
        "gas_price_wei": gas_price_wei,
        "fee_eth": format(Web3.from_wei(fee_wei, "ether"), "f"),
        "transaction_hash": Web3.to_hex(transaction_hash),
    }


def append_result(csv_path: Path, result: dict[str, Any]) -> None:
    """Append a row dict to a CSV file, writing header if empty."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("a", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=list(result))
        if csv_file.tell() == 0:
            writer.writeheader()
        writer.writerow(result)


def load_household_ids(data_outputs: Path = DATA_OUTPUTS, count: int = HOUSEHOLD_COUNT) -> list[str]:
    """Read ordered household IDs from neighbourhood_manifest.csv."""
    manifest = data_outputs / "reports" / "neighbourhood_manifest.csv"
    household_ids = [row["household_id"] for row in read_csv_rows(manifest)]
    if len(household_ids) != count or len(set(household_ids)) != count or "" in household_ids:
        raise ValueError(f"Expected {count} distinct household IDs in {manifest.name}.")
    return household_ids


def load_market_params(data_outputs: Path = DATA_OUTPUTS) -> dict[str, Any]:
    """Load and validate market_params.json from data pipeline outputs."""
    params_path = data_outputs / "offers" / "market_params.json"
    market_params = json.loads(params_path.read_text(encoding="utf-8"))
    price_scale = market_params["integer_price_scale"]
    if market_params["currency"] != "AUD" or type(price_scale) is not int or price_scale <= 0:
        raise ValueError("Expected prices in AUD with a positive integer scale.")
    return market_params


def to_credits_per_wh(limit_price: int, price_scale: int) -> int:
    """Convert integer milli-AUD/kWh price into integer credits/Wh (1 credit = 1e-6 AUD)."""
    price_per_wh, remainder = divmod(limit_price * CREDITS_PER_AUD, price_scale * WH_PER_KWH)
    if price_per_wh <= 0 or remainder:
        raise ValueError(f"Price {limit_price} cannot be expressed in positive whole credits per Wh.")
    return price_per_wh


def load_period_starts(data_outputs: Path = DATA_OUTPUTS) -> dict[int, str]:
    """Load period-to-timestamp mapping from period_map.csv."""
    path = data_outputs / "offers" / "period_map.csv"
    return {int(row["period"]): row["slot_start"] for row in read_csv_rows(path)}


def load_offers_by_period(
    periods,
    household_ids: set[str],
    price_scale: int,
    data_outputs: Path = DATA_OUTPUTS,
) -> dict[int, dict[str, Offer]]:
    """Read scripted offers.csv for the requested period keys."""
    offers_by_period: dict[int, dict[str, Offer]] = {period: {} for period in periods}
    for row in read_csv_rows(data_outputs / "offers" / "offers.csv"):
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
