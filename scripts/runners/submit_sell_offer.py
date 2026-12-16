import csv
import json
import os
import sys
from pathlib import Path

from web3 import Web3

# Permet de retrouver la classe quand on lance le test depuis son fichier Python.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(PROJECT_ROOT))

from biaschain.market.chain import append_result, load_contract, load_households, submit_offer

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def main():
    web3, contract = load_contract()
    household_a = load_households(web3, contract, ("A",))[0]

    result = submit_offer(
        web3,
        contract,
        household=household_a,
        operation="sell",
        quantity_wh=2000,
        price_per_wh=2,
    )
    csv_path = PROJECT_ROOT / "outputs" / "submit_sell_offer.csv"
    append_result(csv_path, result)

    print(f"Offer #{result['offer_id']} recorded in block {result['block_number']}")
    print(f"Offer read from the chain — {result['quantity_wh']} Wh at {result['price_per_wh']} credits per Wh")
    print(f"Gas used — {result['gas_used']}")
    print(f"Fee paid — {result['fee_eth']} test ETH")
    print(f"Result saved to {csv_path}")


if __name__ == "__main__":
    main()
