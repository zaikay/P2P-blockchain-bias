<p align="center">
  <img
    src="assets/BiasChain.gif"
    alt="BiasChain — P2P Solar Energy Trading"
    width="60%"
  />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Docker_Compose-2496ED?style=flat-square&amp;logo=docker&amp;logoColor=white" alt="Docker Compose" />
  <img src="https://img.shields.io/badge/Ethereum-3C3C3D?style=flat-square&amp;logo=ethereum&amp;logoColor=white" alt="Ethereum" />
  <img src="https://img.shields.io/badge/Foundry-Anvil_%2B_Forge-30363D?style=flat-square" alt="Foundry (Anvil and Forge)" />
  <img src="https://img.shields.io/badge/Solidity-363636?style=flat-square&amp;logo=solidity&amp;logoColor=white" alt="Solidity" />
  <img src="https://img.shields.io/badge/Python-3776AB?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/web3.py-02823B?style=flat-square" alt="web3.py" />
  <br />
  <img src="https://img.shields.io/badge/YAML-CB171E?style=flat-square&amp;logo=yaml&amp;logoColor=white" alt="YAML" />
  <img src="https://img.shields.io/badge/CSV_%2F_JSON-545D68?style=flat-square" alt="CSV and JSON" />
  <img src="https://img.shields.io/badge/License-MIT-green?style=flat-square" alt="MIT License" />
</p>

<p align="center">
  <img
    src="assets/BiasChain-title.svg"
    alt="BiasChain | Peer-to-peer solar energy trading on blockchain with household cognitive biases"
  />
</p>

<p align="center">
  <img src="./assets/BiasChain.webp"
        alt="BiasChain | P2P Solar Energy Trading"
        width="100%">
</p>


# BiasChain (Version 1)

**BiasChain** is an open-source research testbed combining a local Ethereum smart-contract market (**Layer 1**, `contracts/EnergyMarket.sol` on Foundry Anvil) with configurable household cognitive biases and platform nudges (**Layer 2**), driven by Ausgrid half-hourly smart-meter data and reproducible YAML scenario files.

## Quickstart

### 1. Install
Requires **Python 3.10+** and (for on-chain Anvil runs) **Foundry** (`forge` + `anvil`) or **Docker Compose**.

```bash
pip install -e ".[dev]"
```

### 2. Run a Scenario

Create and run a starter scenario with 10 households and one day of synthetic data. By default, `biaschain run` uses `scenario.yaml` in the current directory. The starter scenario runs offline.

```bash
biaschain init
biaschain run
```

During a run, the terminal shows the current run and day, then the directory where the results were saved.

`biaschain init` prompts for the scenario settings. Press Enter to keep each proposed value. Use `biaschain init my-scenario.yaml` to choose a different filename, or `biaschain init --defaults` to generate the starter scenario without prompts. The `configs/` directory also provides ready-to-run demos.

The scenario wizard can create several household groups with their own shares and bias settings. The default is one rational group.

After editing the YAML, use `biaschain validate` to check `scenario.yaml`, or `biaschain validate my-scenario.yaml` to check a different file.

Start a local 50-account Anvil node (or use Docker Compose):

```bash
# Option A — Local Foundry Anvil (Windows/Linux/macOS)
anvil --host 127.0.0.1 --port 8545 --chain-id 31337 --accounts 50

# Option B — Docker Compose Anvil
docker compose up -d --wait anvil
```

Then run any scenario YAML with zero code edits:

```bash
# 50-household mixed-population run on live Anvil (logs gas, runtime, and conservation)
biaschain run configs/demo_mixed_anvil.yaml

# Four bias-nudge comparison sweeps (fast EVM-parity backend by default; add --backend anvil for on-chain sweeps)
biaschain run configs/demo_status_quo_default.yaml
biaschain run configs/demo_herding_neighbour.yaml
biaschain run configs/demo_anchoring_fixed_price.yaml
biaschain run configs/demo_loss_aversion_framing.yaml
```

> **Note on Ausgrid vs. synthetic data:** `configs/demo_*.yaml` use `data.source: synthetic` so any user can reproduce results and figures immediately without downloading the 80 MB Ausgrid CSV. Every output records `"is_synthetic_data": true`. To run against real Ausgrid data, place `Solar home 2012-2013.csv` in `data/data/raw/` and run `biaschain run configs/ausgrid_mixed_population.yaml`.

### 3. Run Tests

```bash
# Offline unit & integration suite (data pipeline, matching, biases, nudges, conservation)
pytest -v

# Live Anvil smart-contract & 50-household on-chain tests (requires Foundry installed)
pytest -m anvil -v
```

## Architecture & Repository Layout

- `contracts/EnergyMarket.sol` — Solidity `^0.8.24` P2P market contract supporting `opt_in`/`opt_out` default enrolment, `optIn()`/`optOut()`, `pair_midpoint`/`fixed` clearing modes, period-scoped offers, and on-chain daily transparency (`publishDailyStats`).
- `biaschain/data/` — Ausgrid data audit, cleaning, 50-household neighbourhood construction, surplus/deficit calculation, integer offer export, and synthetic Ausgrid generator.
- `biaschain/market/` — Deterministic seeded matching (`pair_midpoint` and `fixed`), grid-fallback settlement, Anvil driver (`AnvilMarketBackend`), and EVM-parity offline simulator (`PythonMarketBackend`).
- `biaschain/behaviours/` — Modular 3-step household decision pipeline (`take part? → quantity → price`), 4 bias modules (status quo, herding, anchoring, loss aversion), and 4 platform nudges (default enrolment, neighbour comparison, fixed price, loss framing).
- `biaschain/experiments/` & `biaschain/plots/` — YAML scenario runner and bias–nudge comparison chart generator.
- `configs/` — Ready-to-run Version 1 YAML scenarios.
- `tests/` — Unified `pytest` suite.

## Documentation

- [User Manual](docs/user_manual.md) — Prerequisites, YAML parameters, CLI usage, and output reference.
- [Decision Rules (Version 1)](docs/decision_rules.md) — Exact equations, dial definitions, neutral baselines, and nudge mechanisms.
- [Version 1 Assumptions & Scope Controls](docs/assumptions.md) — Includes the rationale for the 30-minute trading period and model boundaries.
- [Ausgrid Data Pipeline Details](data/README.md) — Raw data citation, cleaning funnel, and schema documentation.
- Weekly development logs: [Week 1](docs/semaines/week-1.md) · [Week 2](docs/semaines/week-2.md)
