# BiasChain User Manual

This guide explains **what you need to provide**, **how to install BiasChain**, and **how to run simulations and interpret the outputs**—without editing any source code.

---

## 1. Prerequisites

| Requirement | Needed For | Notes |
|---|---|---|
| **Python `>= 3.10`** | Everything | Required for CLI, data pipeline, offline simulator, tests, and plots. |
| **Foundry (`anvil` + `forge`)** or **Docker Compose** | On-chain runs (`backend: anvil`) | Only needed when running transactions against a real local Ethereum EVM node. Not needed for `backend: python`. |
| **Ausgrid CSV** *(optional)* | Real-world data (`data.source: ausgrid`) | Download `Solar home 2012-2013.csv` and place it in `data/data/raw/`. Built-in `demo_*.yaml` configs use `data.source: synthetic` and run without any external download. |

---

## 2. Installation

Clone the repository and install BiasChain in editable mode:

```bash
git clone https://github.com/zaikay/P2P-blockchain-bias.git
cd P2P-blockchain-bias
pip install -e ".[dev]"
```

Verify the CLI and offline test suite:

```bash
biaschain --help
pytest -v
```

---

## 3. Running Built-In Scenarios

The installed package includes the example YAML files. Commands such as `biaschain run configs/demo_status_quo_default.yaml` work from a separate working directory. For an Anvil run, install Forge to compile the bundled Solidity contract and start a local Anvil node.

### Option A — Fast Offline Mode (`backend: python`)
Uses the in-process EVM-parity simulator (`PythonMarketBackend`) and generates all results and charts in seconds:

```bash
# Four bias-nudge comparison sweeps (outputs CSV + 2-panel PNG chart per sweep)
biaschain run configs/demo_status_quo_default.yaml
biaschain run configs/demo_herding_neighbour.yaml
biaschain run configs/demo_anchoring_fixed_price.yaml
biaschain run configs/demo_loss_aversion_framing.yaml

# Or run the mixed-population demo offline using the --backend override
biaschain run configs/demo_mixed_anvil.yaml --backend python
```

### Option B — Live Ethereum / Anvil Mode (`backend: anvil`)
Executes every `optIn`, `optOut`, `submitOffer`, `settle`, and `publishDailyStats` call as real transactions on `contracts/EnergyMarket.sol` and logs gas & test ETH fees.

1. **Start a 50-account Anvil node** (keep it running in a separate terminal):
   ```bash
   # Local Foundry:
   anvil --host 127.0.0.1 --port 8545 --chain-id 31337 --accounts 50

   # Or via Docker Compose:
   docker compose up -d --wait anvil
   ```
2. **Run a scenario on Anvil:**
   ```bash
   biaschain run configs/demo_mixed_anvil.yaml

   # You can also override any YAML config to run on Anvil:
   biaschain run configs/demo_anchoring_fixed_price.yaml --backend anvil
   ```
   > **Timing note:** A 50-household, 2-day (`96`-period) run submits ~`4,000–5,500` sequential RPC transactions and takes ~35–45 minutes on Anvil. Start with 1–2 days (`end_date == start_date` or `+1` day) when testing on-chain.

### Option C — Real Ausgrid Dataset
1. Place `Solar home 2012-2013.csv` in `data/data/raw/`.
2. Run:
   ```bash
   biaschain run configs/ausgrid_mixed_population.yaml
   ```

---

## 4. What You Need to Provide for Your Own Scenario

Run `biaschain init` to configure `scenario.yaml` in your current directory. Press Enter to keep the value shown in brackets. The defaults give you 10 households, including 4 with solar panels, for one day of synthetic data using the offline Python backend and trading with the electricity grid enabled.

```bash
biaschain init my_experiment.yaml
biaschain run my_experiment.yaml
```

The prompts cover the dates, households, data, grid trading, tariffs, price rule, enrolment, biases and execution settings. Selecting Ausgrid requires the path to a local CSV. Choose a new filename for each scenario. Use `biaschain init --defaults` to create the starter scenario without prompts. You can edit the YAML using the settings below.

### Household groups

Choose the number of groups and give each group a name, percentage and profile. The last group receives the remaining percentage so the shares add up to 100%. The simulator rounds the shares to whole households and uses the simulation seed to make the assignment reproducible.

| Profile | Behaviour |
| --- | --- |
| `rational` | Joins when the expected saving is positive and sets offers based on price. |
| `status_quo` | Requires a minimum expected saving before joining the market. |
| `loss_aversion` | Is more reluctant to sell below the previous day's reference price. |
| `anchoring` | Adjusts the offered price towards a reference tariff. |
| `herding` | Takes the share of enrolled households into account. |
| `custom` | Combines selected biases. |

For example, configure 50% as `rational`, 30% as `loss_aversion` and 20% as `status_quo`. The wizard asks for the intensity of each selected bias. The generated YAML stores the groups under `population`.

```yaml
name: my_experiment
description: "Custom 50-household P2P energy experiment"

data:
  source: synthetic          # "synthetic" (built-in generator) or "ausgrid" (requires CSV)
  raw_csv_path: "data/data/raw/Solar home 2012-2013.csv"  # used only if source == "ausgrid"
  time_resolution: "30min"   # native "30min" or coarser multiples ("60min", "90min"); <30min rejected
  na_row_policy: "exclude_customer"
  include_controlled_load: true
  synthetic_customers: 65    # must exceed n_solar + n_non_solar + filtered test customers
  synthetic_seed: 123

neighbourhood:
  start_date: "2012-12-01"   # YYYY-MM-DD; must NOT cross NSW DST (1st Sun of April / October)
  end_date: "2012-12-02"     # inclusive, >= start_date
  n_solar_households: 30     # >= 1 (on 50-account Anvil, n_solar + n_non_solar <= 50)
  n_non_solar_households: 20 # >= 0

market:
  feed_in_tariff_aud_per_kwh: 0.08     # > 0 and < retail_price
  retail_price_aud_per_kwh: 0.30       # > feed_in_tariff
  pricing_mode: pair_midpoint          # "pair_midpoint" or "fixed"
  fixed_price_aud_per_kwh: 0.19        # in (feed_in_tariff, retail_price]
  default_enrolment: opt_in            # "opt_in" or "opt_out"
  review_period_days: 1                # >= 1
  initial_local_price_aud_per_kwh: 0.26 # > 0 (initial reference price r on day 0)
  expected_local_price_aud_per_kwh: 0.19 # optional (> 0); defaults to midpoint or fixed_price
  min_offer_energy_kwh: 0.001          # > 0 (1 Wh)
  currency: AUD
  integer_price_scale: 1000
  initial_credits: 1000000000          # > 0 (1 credit = 1e-6 AUD)
  grid_enabled: true                   # true = leftover energy settles with grid

population:                            # cohort shares must sum to 1.0
  - name: rational
    share: 0.50
    biases: {}                         # all dials default to neutral (T=0, h=0, w=0, lambda=1)
  - name: biased_group
    share: 0.50
    biases:
      status_quo_threshold_aud: 2.0    # T >= 0 (AUD per review period)
      herding_h: 0.5                   # h in [0, 1]
      anchoring_w: 0.3                 # w in [0, 1]
      loss_aversion_lambda: 3.0        # lambda >= 1.0

nudges:
  neighbour_comparison_k: 1.0          # k >= 1.0 (1.0 = off)
  loss_framing_phi: 0.0                # phi in [0.0, 1.0] (0.0 = off)

execution:
  backend: python                      # "python" (fast) or "anvil" (live EVM)
  rpc_url: "http://127.0.0.1:8545"
  seeds: [42]                          # list of one or more integer seeds
  output_dir: outputs/my_experiment
  generate_plots: true
  verify_conservation: true
```

### Adding a Bias–Nudge Comparison Sweep (Optional)
Add a `sweep:` block to automatically test a dial across values with a nudge **off** vs **on** and generate a 2-panel comparison chart:

```yaml
sweep:
  parameter: loss_aversion_lambda      # bias dial to sweep
  values: [1.0, 1.5, 2.0, 2.5, 3.0]
  nudge_parameter: loss_framing_phi    # "default_enrolment", "pricing_mode", "neighbour_comparison_k", or "loss_framing_phi"
  nudge_off_value: 0.0
  nudge_on_value: 0.6
  title: "Loss Aversion vs. Loss Framing Nudge"
  xlabel: "Loss Aversion Weight (lambda)"
```

---

## 5. CLI Flags

```bash
biaschain --version
biaschain validate [SCENARIO]
biaschain run [SCENARIO] [OPTIONS]
```

`biaschain --version` prints the installed package version. The `validate` and `run` commands use `scenario.yaml` in the current directory by default. Pass a path to select a different file. `biaschain validate` checks the scenario settings and whether the Ausgrid CSV is present when required. It returns a nonzero exit code if a check fails. Use `biaschain run` to execute the simulation and generate results.

Progress messages show the current run, seed and simulation day. Anvil runs also show progress within each day. The final message gives the output directory. Progress goes to standard error, and the JSON summary goes to standard output.

- `--backend {anvil,python}`: Override `execution.backend` without editing the YAML file.
- `--output-dir PATH`: Override `execution.output_dir`.
- `--no-plots`: Skip figure generation.

---

## 6. Outputs Produced

All outputs are written into `execution.output_dir` (default `outputs/<scenario_name>/`):

- **Single scenario runs:**
  - `run_summary.json` — Configuration hash, seed, `is_synthetic_data` flag, `households_by_group`, total offers/trades, `participation_rate_pct`, `mean_enrolled_pct`, `local_traded_kwh`, grid import/export, `total_gas`, `total_fee_eth`, `runtime_seconds`, and `conservation_verified`.
  - `periods_seed_<seed>.csv` — Per-30-min-period log (`enrolled_households`, `active_households`, `offer_count`, `trade_count`, `supply_wh`, `demand_wh`, `local_wh`, `grid_import_wh`, `grid_export_wh`, `gas_used`, `fee_wei`).
- **Sweep runs (when `sweep:` is present):**
  - `run_summary.json` — Aggregate run count, total gas/runtime, and conservation check status across all runs.
  - `sweep_results.csv` — One row per `(nudge_state, dial_value, seed)`.
  - `<scenario>_bias_nudge.png` — Two-panel chart plotting `dial_value` against **Offer Participation Rate (%)** and **Local P2P Traded Energy (kWh)**, with and without the nudge.

---

## 7. Running Tests & Data Pipeline Standalone

```bash
# Offline unit & behavioural verification suite
pytest -v

# Live Anvil smart-contract & 50-household on-chain tests (requires Foundry installed)
pytest -m anvil -v

# Standalone Ausgrid data preparation & 8 exploratory figures
python run_pipeline.py --config data/configs/config.yaml --stage all --force
```
