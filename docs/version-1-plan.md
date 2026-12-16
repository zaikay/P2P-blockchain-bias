# BiasChain — Project Status, Audit, Refinement Plan & Version 1 Roadmap

This document summarizes what has been implemented in **BiasChain** through Weeks 1–2, identifies current problems and technical debt in the repository, and provides a step-by-step execution plan for refining the codebase and delivering **Version 1**.

---

## 1. What Is Already Done (Weeks 1–2)

### 1.1 Layer 1 — Blockchain Platform & Local Chain Stack
- **Smart contract (`contracts/EnergyMarket.sol`)**:
  - Solidity `^0.8.24` contract with `Side` (`Buy`, `Sell`), `Offer` (`household`, `side`, `remainingWh`, `pricePerWh`), `isHousehold`, `creditsOf`, and `offers`.
  - `submitOffer(Side, quantityWh, pricePerWh)` validates household registration, positive quantity/price, and buyer credit sufficiency (`quantityWh <= creditsOf[msg.sender] / pricePerWh`), and emits `OfferSubmitted`.
  - `settle(sellOfferId, buyOfferId)` enforces opposite sides, positive remaining quantities, distinct buyer/seller addresses, `buyOffer.pricePerWh >= sellOffer.pricePerWh`, integer midpoint clearing (`sellOffer.pricePerWh + (buyOffer.pricePerWh - sellOffer.pricePerWh) / 2`), partial fills, and credit transfers, emitting `TradeSettled`.
- **Docker & Foundry local infrastructure**:
  - `compose.yaml` and `Dockerfile` define an Anvil node (`chain-id 31337`, `50` accounts), a `deployer` service (compiling with Forge `0.8.24` and deploying `EnergyMarket` with `1,000,000,000` initial credits per household), and the `biaschain` Python container.
  - `scripts/start.sh` (Bash/Docker) and `scripts/start.ps1` (Windows PowerShell supporting native Windows Foundry, WSL, or Docker) automate startup and deployment, persisting artifacts under `.biaschain/`.

### 1.2 Ausgrid Data Preparation & Offer Generation Pipeline (`data/`)
- **Modular pipeline (`data/src/` + `run_pipeline.py` + `data/notebooks/01..05.ipynb`)**:
  - `ausgrid_loader.py`: Handles ragged 53/54-field Ausgrid CSVs, dual date formats (`%d-%b-%y` and `%d/%m/%Y`), and preserves `'NA'` in `Row Quality`.
  - `config.py`: Strict YAML validation (`data/configs/config.yaml`), forbidding upsampling (`<30min` or non-multiples of 30 min) and rejecting simulation windows containing NSW DST changeover dates.
  - `quality.py` & `cleaning.py`: Full yearly data audit against official 2012–2013 benchmarks and clean wide matrix construction (`slot_start x customer`).
  - `neighbourhood.py` & `surplus.py`: Deterministic 50-household neighbourhood (`SOL-001..020` solar + `NSL-001..030` non-solar, `seed=42`) over `2012-12-01` to `2012-12-30` (`1,440` half-hour periods) and surplus/deficit calculation.
  - `offers.py` & `plotting.py`: Strict integer offer generation (`quantity_wh` in Wh, `limit_price` in milli-AUD/kWh), reusable `validate_offers()`, and 8 exploratory figures.
- **Data pipeline tests (`data/tests/`)**:
  - 17 synthetic-fixture `pytest` tests (`data/tests/fixtures/make_fake_ausgrid.py`), including CLI-vs-notebook `offers.csv` SHA-256 parity. *(16 non-notebook tests passed when run; the notebook parity test executes `nbconvert` on all 5 notebooks.)*

### 1.3 Agent Model, Market Matching, Conservation & Reporting (`biaschain/`, `test/`)
- **Household & decision interface (`biaschain/households.py`)**:
  - `OfferDecision`, `DecisionPolicy` protocol, `RationalPriceRule` (sells surplus if expected local price > FiT; buys deficit if expected local price < retail; abstains otherwise), `Household` Web3 wrapper, and `load_rational_neighbourhood()`.
- **Conservation verification (`biaschain/conservation.py`)**:
  - `SettledTradeRecord`, `verify_period_energy_conservation()` (non-solar zero-generation, mutual exclusion of surplus/deficit, seller/buyer bounds, zero-surplus zero-trade invariant, grid fallback balance), and `verify_period_money_conservation()` (non-negative credits, per-household delta check, zero-sum P2P check).
- **Matching & settlement helpers (`test/market_test_helpers.py`)**:
  - Deterministic seeded price-priority matcher (`build_matches()`), `load_matches()`, `settle_match()`, `settle_period()`, and `energy_totals()`.
- **Anvil market runners & reports**:
  - `test/test_run_market_day.py`: Full 48-period Anvil simulation (`2012-12-01`) with `--auto-match`, `--grid`, `--use-rational-agents`, and `--verify-conservation` (measured: `2,399` offers, `191` trades, `30.202 kWh` local = 100% of surplus / 2.28% of demand, `255,190,627` gas, `0.255949` test ETH).
  - `test/test_run_market_30_days.py`: 30-day runner (partial run recorded 299 of 1,440 periods).
  - `biaschain/week2_report.py` and `docs/semaines/week-1.md`, `docs/semaines/week-2.md`: Week 1–2 reports and energy/gas chart generation.
  - Offline unit tests in `test/test_matching.py` (3 tests) and `test/test_rational_and_conservation.py` (2 tests).

### 1.4 Extra / Out-of-Scope Prototypes Currently on `main`
- `web/` (`web/server.py`, `web/static/`) web market visualizer.
- Adaptive grid pricing (`test/test_adaptive_grid_prices.py` and `--grid-pricing adaptive` in `test/test_run_market_30_days.py`).
-Note: remote branch `origin/feature/web-and-adaptive-tariffs` already exists, but these files are still present on `main`.

---

## 2. Problems & Technical Debt Identified

### 2.1 Packaging, Repository Layout & CI Blockers
1. **No installable package or CLI**: `pyproject.toml` and `LICENSE` are missing. `pip install -e .` and `biaschain run <scenario>.yaml` do not exist.
2. **Code organization & `sys.path` workarounds**:
   - Market matching, settlement, and grid-fallback helpers live inside `test/market_test_helpers.py` instead of `biaschain/`.
   - Data pipeline source lives under `data/src/` and requires `sys.path.insert` hacks in `run_pipeline.py`, `data/tests/conftest.py`, `test/conftest.py`, and `Dockerfile` (`PYTHONPATH=/app:/app/data:/app/test`).
3. **`.gitignore` blocks GitHub Actions CI**: `.gitignore` contains `.*/`, which ignores `.github/`. No CI workflow exists yet.
4. **Committed generated outputs & absolute host paths**:
   - `test/results/` commits large generated CSVs/PNGs/JSONs (including a 29,897-line `market_transactions.csv` under `test/results/market-30-days/`).
   - `test/results/week2_demo_metrics.json` records a hardcoded local Windows path (`"source_csv": "C:\\Users\\user\\OneDrive\\Documents\\AITopics\\latest_draft\\test\\results\\market_day_2012-12-01_grid.csv"`).

### 2.2 Broken Unified Testing & Offline Failure
1. **Offline test failure on clean checkout**: Running `python -m unittest discover -s test -p "test_*.py" -v` errors on `test_rational_and_conservation.py::test_rational_agents_match_ausgrid_market_day_offers_and_conserve_energy_and_money` (`FileNotFoundError` for `data/outputs/reports/neighbourhood_manifest.csv`) because it depends on git-ignored real Ausgrid outputs rather than a synthetic fixture.
2. **Fragmented test runners**: `data/tests/` runs via `pytest`, `test/` mixes `unittest` test cases with standalone CLI scripts (`test_submit_*.py`, `test_run_market_day.py`, `test_run_market_30_days.py`, `test_adaptive_grid_prices.py`), and no single command runs all tests cleanly.

### 2.3 Critical Research & Smart-Contract Bugs
1. **Grid-fallback conservation bug under biased abstentions (`energy_totals`)**:
   - `energy_totals()` in `test/market_test_helpers.py` calculates `supply_wh` and `demand_wh` from **submitted offers** rather than from **actual household surplus and deficit**.
   - In Week 2, rational agents submitted offers in almost every non-zero slot, masking this bug. In Version 1, biased or unenrolled households will abstain from submitting offers while still physically generating/consuming electricity; deriving grid import/export from `offers` instead of household `surplus`/`deficit` will miscount grid flows and break energy conservation.
2. **Smart-contract offer lifecycle & credit checks (`EnergyMarket.sol`)**:
   - Offers have no `period` tag or expiry, so unfilled offers from period `t` remain open in `offers[]` across periods unless tracked externally.
   - `submitOffer` checks `quantityWh <= creditsOf[msg.sender] / pricePerWh` without locking/reserving credits across multiple open buy offers.
   - `settle` hardcodes midpoint pricing (`pair_midpoint`) and has no `fixed` pricing mode or `enrolled` gating.
3. **Demo dataset regime vs sell-side biases**:
   - On `2012-12-01` with 20/50 solar households, 100% of solar surplus (`30.202 kWh`) is absorbed locally (`grid_export = 0`). Sell-side biases (such as loss aversion) may show little or no effect unless solar share and day window are configurable parameters tuned so surplus exceeds or competes with local demand.
4. **Documentation language & assumptions**:
   - `README.md`, `docs/semaines/`, and many comments/charts are in French. Version 1 requires English documentation, explicit decision rules, and explicit documentation of the 30-minute trading period choice.
5. **Scope drift on `main`**:
   - `web/` and adaptive grid pricing remain on `main` despite being out of scope for Version 1.

---

## 3. Plan to Refine the Current Codebase (Phase 0 — Carryover Fixes)

Execute these fixes **before** adding Version 1 features:

1. **Move out-of-scope features off `main`**:
   - Verify `origin/feature/web-and-adaptive-tariffs` preserves `web/` and adaptive grid pricing (including any `--grid-pricing adaptive` logic from `test_run_market_30_days.py`), then remove `web/`, `test/test_adaptive_grid_prices.py`, and adaptive tariff options from `main`.
2. **Fix `.gitignore` & clean generated results**:
   - Remove `.*/` from `.gitignore` and replace with explicit tool directories (`.vscode/`, `.idea/`, `.pytest_cache/`, `.biaschain/`).
   - Untrack committed generated files in `test/results/` (keeping `test/fixtures/`) and ignore generated result artifacts.
   - Ensure report generators (e.g., `biaschain/week2_report.py`) write repo-relative paths instead of absolute filesystem paths.
3. **Create `pyproject.toml` and `LICENSE`**:
   - Add an OSI license (`MIT` or `Apache-2.0`) and `pyproject.toml` defining the `biaschain` package, dependencies, `biaschain` CLI entry point (`biaschain = "biaschain.cli:main"`), and `pytest` configuration (`markers` for `anvil` and `slow`).
4. **Consolidate package layout**:
   - Move `data/src/` modules into `biaschain/data/` and update imports across `run_pipeline.py`, notebooks (`01..05`), and tests so no `sys.path` insertion hacks are required.
   - Move market matching, settlement, Anvil contract loading, and grid-fallback calculation from `test/market_test_helpers.py` (and helper functions in `test_submit_*.py`) into `biaschain/market/` (`matching.py`, `settlement.py`, `chain.py`).
   - Fix `compute_period_grid_totals()` in `biaschain/market/settlement.py` to compute `grid_import_wh` and `grid_export_wh` from total physical household `deficit` and `surplus` minus `local_wh` (so abstaining/unenrolled households are conserved).
   - Move CLI runner scripts (`test_run_market_day.py`, `test_run_market_30_days.py`, `test_submit_*.py`) into `scripts/` or `biaschain/experiments/`, leaving `test/` (or `tests/`) strictly for `pytest` tests.
5. **Unify test suite under `pytest` & add GitHub Actions CI**:
   - Refactor `test_rational_and_conservation.py` to generate a synthetic Ausgrid fixture in `tmp_path` via `make_fake_ausgrid_csv` instead of reading `data/outputs/`.
   - Ensure `pytest` runs all offline unit and integration tests with one command (marking live-Anvil tests with `@pytest.mark.anvil`).
   - Add `.github/workflows/ci.yml` to install `pip install -e .` and run `pytest` on every push/PR (and optionally compile `EnergyMarket.sol` / run Anvil tests).
   - Update `Dockerfile` to install via `pip install -e .` cleanly.
6. **Baseline English documentation**:
   - Translate/update `README.md` to English and document the **30-minute trading period** as a deliberate design choice matching Ausgrid's native resolution without upsampling.

---

## 4. What Is Still Needed for Version 1

### 4.1 Layer 1 — Smart Contract & Platform (`contracts/EnergyMarket.sol` + Chain Driver)
- **Household enrolment**:
  - `enrolled` mapping per household, `defaultEnrolment` (`opt_in` or `opt_out`) set at deployment, and `optIn()` / `optOut()` transactions.
  - `submitOffer` rejects offers from unenrolled households.
- **Configurable pricing mode**:
  - `pricingMode` (`pair_midpoint` or `fixed`) and `fixedPricePerWh` set at deployment.
  - In `fixed` mode, all matched trades settle at `fixedPricePerWh` regardless of offered limit prices (and buyer credit checks use `fixedPricePerWh`).
- **Period isolation**:
  - Scope offers by `period` in `EnergyMarket.sol` so unfilled offers from prior periods cannot be settled later.
- **On-chain daily transparency**:
  - Publish and expose each day's **enrolled household share** and **previous day's average local price** directly on-chain (storage/getters + event) so household agents read both from the chain.

### 4.2 Layer 2 — Behavioural Model, 4 Biases, 4 Nudges & Mixed Populations
- **3-step household decision pipeline (`take part? → quantity → price`)**:
  - Each bias module modifies exactly one step; at its neutral dial value, the household reproduces the exact rational baseline.
- **4 Bias modules** (all parameters configurable in YAML):
  1. **Status quo** (*Take part?*): Participates over `review_period` only if expected gain over `review_period > T` (`T >= 0`, neutral `0`). Triggers on-chain `optIn()`/`optOut()` when enrolment changes.
  2. **Herding** (*Take part?*): Lowers `T` using the on-chain enrolled share `s`: `T_eff = T * (1 - h * s)`, with `h in [0, 1]` (neutral `0`).
  3. **Anchoring** (*Price*): `offered_price = (1 - w) * rational_price + w * anchor`, with `w in [0, 1]` (neutral `0`), and configurable seller anchor (default `retail_price`) and buyer anchor (default `feed_in_tariff`).
  4. **Loss aversion + endowment** (*Quantity*): Sell locally only if `(p - feed_in) - (lambda - 1) * max(0, r - p) > 0`, where `lambda >= 1` (neutral `1`) and `r` is the previous day's on-chain local price (initialized to `initial_local_price`); otherwise export surplus to the grid.
- **4 Nudge modules** (zero effect on rational households `T=0, h=0, lambda=1`):
  1. **Default enrolment** (Contract): `opt_out` vs `opt_in` (neutral `opt_in`).
  2. **Neighbour comparison** (Off-chain message): Multiplies herding weight `h` by `k >= 1` (neutral `1`, clamped so `1 - k * h * s >= 0`).
  3. **Fixed price** (Contract): `fixed` pricing mode at `fixed_price` vs `pair_midpoint` (neutral `pair_midpoint`).
  4. **Loss framing** (Off-chain message): Shifts reference price `r` toward `feed_in`: `r_framed = r - phi * (r - feed_in)`, with `phi in [0, 1]` (neutral `0`).
- **Mixed populations**:
  - YAML configuration for population cohorts specifying household shares and per-bias dial values.

### 4.3 Scenario Runner, Demo, Tests & Documentation
- **Unified YAML scenario runner**: `pip install -e .` then `biaschain run <scenario>.yaml` runs the full simulation with zero code edits (every numerical parameter in YAML: tariffs, pricing mode, fixed price, default enrolment, review period, initial local price, solar share, day window, neighbourhood size, biases, nudges, seeds), logging gas and runtime.
- **V1 verification tests**:
  - Neutral bias dials == rational baseline (identical offers and trades).
  - Nudges (`opt_out`, `k > 1`, `phi > 0`) have zero effect on rational households.
  - Energy and money conservation hold in every period with every bias/nudge active.
- **Demo & charts**:
  - Parameterized demo window and solar share chosen so sell-side biases visibly affect local trade.
  - Short seeded Anvil runs with gas and runtime logged.
  - **4 charts** (one per bias–nudge pair): dial value vs participation rate and local trade, with and without the nudge.
- **English documentation**:
  - Complete `README.md`, written decision rules (`docs/decision_rules.md`), and list of Version 1 assumptions (`docs/assumptions.md`).

---

## 5. Implementation Plan for Version 1

Execute in priority order (`status quo + default + herding` → `anchoring + fixed price` → `loss aversion + framing`) after completing **Section 3 (Phase 0)**:

### Step 1 — Unified YAML Scenario Schema & CLI (`biaschain/config.py`, `biaschain/cli.py`)
- Define the scenario YAML schema holding:
  - Neighbourhood & data window (`start_date`, `end_date`, `n_solar_households`, `n_non_solar_households`, `random_seed`).
  - Market rules (`feed_in_tariff_aud_per_kwh`, `retail_price_aud_per_kwh`, `pricing_mode`, `fixed_price_aud_per_kwh`, `default_enrolment`, `review_period_days`, `initial_local_price_aud_per_kwh`, `min_offer_energy_kwh`, `integer_price_scale`).
  - Population cohorts (shares/counts + `T`, `h`, `w`, anchors, `lambda`).
  - Nudges (`neighbour_comparison_k`, `loss_framing_phi`, plus contract-level `default_enrolment` and `pricing_mode`).
  - Experiment execution settings (`seeds`, dial sweep definitions, `on_chain` toggle, `output_dir`).
- Implement `biaschain run <scenario>.yaml` in `biaschain/cli.py` to load/validate config, build or reuse matching Ausgrid matrices, deploy/run the market, verify conservation every period, log gas/runtime/metrics to CSV/JSON (relative paths only), and generate plots.

### Step 2 — Upgrade `EnergyMarket.sol` & Chain Driver (`contracts/EnergyMarket.sol`, `biaschain/market/`)
- Extend `EnergyMarket.sol` constructor with `defaultEnrolment`, `pricingMode`, `fixedPricePerWh`, and `initialLocalPricePerWh`.
- Add `enrolled` mapping, `enrolledCount`, `optIn()`, `optOut()`, and enforce `enrolled[msg.sender]` in `submitOffer`.
- Add `period` to `Offer` and enforce `sellOffer.period == buyOffer.period` in `settle`.
- Implement `PairMidpoint` vs `Fixed` settlement in `settle` (in `Fixed` mode, clear at `fixedPricePerWh` ignoring limit-price spread, and validate buyer credits against `fixedPricePerWh * quantityWh`).
- Add on-chain daily transparency tracking/publication (`publishDailyStats` + view getters / `DailyStatsPublished` event) for `enrolledShare` and `avgLocalPricePerWh`.
- Update `biaschain/market/matching.py` so `fixed` pricing mode matches buyers and sellers regardless of limit-price inequalities.
- Add contract unit tests covering enrolment, `optIn`/`optOut`, period isolation, `Fixed` vs `PairMidpoint`, and daily stats publishing.

### Step 3 — 3-Step Behavioural Pipeline, Biases & Nudges (`biaschain/behaviours/`)
- Refactor `DecisionPolicy` into a 3-step pipeline (`decide_participation` → `decide_quantity` → `decide_price`) receiving period/day market context (`expected_gain_over_review_period`, `enrolled`, `enrolled_share`, `prev_day_local_price`, `loss_framing_phi`, etc.).
- **Priority 1**: Implement **Status quo** (`T`), **Herding** (`h`), **Default enrolment**, and **Neighbour comparison** (`k`), wiring review-period re-evaluation to on-chain `optIn()`/`optOut()` calls and reading `enrolled_share` from the chain.
- **Priority 2**: Implement **Anchoring** (`w`, configurable seller/buyer anchors) and wire **Fixed price** nudge.
- **Priority 3**: Implement **Loss aversion + endowment** (`lambda`, reading `r` from the chain) and **Loss framing** (`phi` off-chain message). Explicitly document in `docs/decision_rules.md` the price `p` used in the loss-aversion inequality (expected/fixed local clearing price vs limit price) so `lambda > 1` binds cleanly and `phi` recovers participation as designed.
- Support mixed populations loaded from YAML cohorts (`biaschain/households.py`).

### Step 4 — Verification, Demo Runs, Charts & English Documentation
- Add automated `pytest` verification for all V1 acceptance gates:
  1. Neutral dials reproduce rational offers and trades identically.
  2. Nudges (`opt_out`, `k > 1`, `phi > 0`) produce zero change on rational households.
  3. Energy and money conservation hold across all periods with all biases and nudges enabled.
- Author demo scenario YAML configs (with solar share and day window tuned so sell-side biases show clear effects) and run short seeded Anvil simulations logging gas and runtime.
- Implement chart generation (`biaschain/plots/`) producing **4 bias–nudge comparison plots** (dial value vs participation rate and local trade, with and without the nudge).
- Write/finalize English documentation: `README.md`, `docs/decision_rules.md`, and `docs/assumptions.md`, and verify a clean-environment `pip install -e .` + `biaschain run <scenario>.yaml` + `pytest` pass.
