# BiasChain Student B — Ausgrid Solar Home Data & Household-Offer Pipeline

## 1. Project Purpose & BiasChain Architecture

**BiasChain** studies peer-to-peer (P2P) local solar energy trading on a blockchain market under rational and behaviourally biased household bidding.

This repository implements **Student B's data and offer-generation pipeline**:
1. Audits and validates raw half-hourly smart-meter data from the public **Ausgrid Solar Home Electricity Data** release.
2. Cleans and windows a daylight-saving-safe simulation period into aligned wide energy matrices.
3. Deterministically constructs a 50-household neighbourhood (20 solar, 30 constructed non-solar).
4. Computes per-period household net energy, surplus, and deficit and generates 8 diagnostic figures.
5. Converts household energy positions into **strictly integer-valued buy/sell offers** exported as JSON and CSV for **Student A's blockchain clearing and settlement component**, accompanied by a reusable `validate_offers()` validator in `src/offers.py`.

All business logic lives in `src/`. Both `run_pipeline.py` (headless CLI) and `notebooks/01..05.ipynb` invoke the exact same functions and produce byte-identical `offers.csv` outputs.

---

## 2. Data Download & Attribution

- **Dataset:** Ausgrid *Solar home electricity data* (300 rooftop-solar homes in Sydney/Ausgrid's NSW network area, 3 yearly files: 2010–2011, 2011–2012, 2012–2013, 1 July – 30 June, half-hourly kWh).
- **Licence:** Creative Commons Attribution 3.0 Australia (CC BY) — credit **Ausgrid**.
- **Academic Citation:**
  > Ratnam, E. L., Weller, S. R., Kellett, C. M., & Murray, A. T. (2017). *Residential load and rooftop PV generation: an Australian distribution network dataset.* International Journal of Sustainable Energy, 36(8), 787–806. DOI: `10.1080/14786451.2015.1100196`
- **Where to place the CSVs:**
  Download the three yearly CSVs (from Ausgrid / archived dataset mirrors such as `data.gov.au`) and place them in `data/raw/`:
  - `data/raw/Solar home 2010-2011.csv`
  - `data/raw/Solar home 2011-2012.csv`
  - `data/raw/Solar home 2012-2013.csv` *(default in `configs/config.yaml`)*

> **Note on this workspace:** The `data/raw/` directory in this repository already contains the real Ausgrid CSVs, and `data/raw/*` is git-ignored so raw data is never committed.

---

## 3. Setup

Requires **Python 3.10+**.

```bash
# Create and activate a virtual environment
python -m venv .venv

# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# Linux / macOS
# source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

---

## 4. How to Run

### Headless CLI (one-command execution)

```bash
# Run all 5 stages end-to-end (skips stages whose outputs already exist)
python run_pipeline.py --config configs/config.yaml --stage all

# Force re-run of all stages
python run_pipeline.py --config configs/config.yaml --stage all --force

# Run a single stage: audit | clean | neighbourhood | surplus | offers
python run_pipeline.py --config configs/config.yaml --stage audit --force
```

### Jupyter Notebooks

Run `notebooks/01_data_exploration_and_audit.ipynb` through `notebooks/05_offer_generation_and_export.ipynb` in order interactively, or execute them headlessly:

```bash
jupyter nbconvert --execute --to notebook --inplace notebooks/01_data_exploration_and_audit.ipynb
jupyter nbconvert --execute --to notebook --inplace notebooks/02_cleaning_and_window_selection.ipynb
jupyter nbconvert --execute --to notebook --inplace notebooks/03_neighbourhood_construction.ipynb
jupyter nbconvert --execute --to notebook --inplace notebooks/04_surplus_and_visualisation.ipynb
jupyter nbconvert --execute --to notebook --inplace notebooks/05_offer_generation_and_export.ipynb
```

### Automated Tests (`pytest`)

All tests run against an isolated synthetic Ausgrid fixture (`tests/fixtures/make_fake_ausgrid.py`) and include a full end-to-end headless-vs-notebook `offers.csv` SHA-256 parity test:

```bash
pytest -v
```

---

## 5. Output File Dictionary

### `data/processed/` (git-ignored intermediate artifacts)
| File | Description |
| --- | --- |
| `consumption_kwh.parquet` | Wide matrix (`slot_start × ausgrid_customer`) of eligible customer consumption (`kWh/slot`). |
| `generation_kwh.parquet` | Wide matrix (`slot_start × ausgrid_customer`) of eligible customer solar gross generation (`kWh/slot`). |
| `customer_metadata.parquet` | Per-customer metadata (`ausgrid_customer`, `generator_capacity_kwp`, `postcode`, `has_controlled_load`, `has_na_in_window`, `eligible`). |
| `cleaning_summary.json` | Window bounds, resolution, customer filter-funnel counts, and plausibility flag counts. |
| `neighbourhood_consumption_kwh.parquet` | Wide matrix (`slot_start × household_id`) for the 50 selected households. |
| `neighbourhood_generation_kwh.parquet` | Wide matrix (`slot_start × household_id`); strictly `0.0` for `NSL-*` households. |
| `neighbourhood_net_kwh.parquet` | `generation - consumption` (`kWh/slot`) per household. |
| `neighbourhood_surplus_kwh.parquet` | `max(net, 0)` (`kWh/slot`) per household. |
| `neighbourhood_deficit_kwh.parquet` | `max(-net, 0)` (`kWh/slot`) per household. |

### `outputs/reports/`
| File | Description |
| --- | --- |
| `data_audit.json` / `data_audit.md` | Full yearly CSV audit: row/field counts, `NA` quality rows, plausibility flags, official 2012–2013 validation table, and monthly peak GG hours. |
| `neighbourhood_manifest.csv` | Mapping of `household_id` (`SOL-001..020`, `NSL-001..030`) to `ausgrid_customer`, `has_solar`, `generator_capacity_kwp`, `postcode`, `has_controlled_load`. |
| `run_summary.json` | Run metadata: config SHA-256, seed, window, filter-funnel counts, offer totals, total offered energy (kWh), and `is_synthetic_data` flag. |

### `outputs/figures/`
| File | Description |
| --- | --- |
| `fig01_solar_capacity_distribution.png` | Generator capacity (`kWp`) distribution: full Ausgrid pool vs 20 selected solar households. |
| `fig02_sample_household_profiles.png` | 4 solar + 2 non-solar households over the first 3 days (consumption, solar, net). |
| `fig03_neighbourhood_day.png` | Sunniest day (max daily neighbourhood solar GG) showing total solar vs consumption and tradable surplus vs deficit. |
| `fig04_average_daily_profile.png` | Mean neighbourhood daily profile by time of day with 25th–75th percentile IQR bands. |
| `fig05_surplus_heatmap.png` | Heatmap (`households × time of day`) of mean net energy. |
| `fig06_daily_energy_balance.png` | Daily totals across the window: solar GG, consumption, summed surplus, summed deficit. |
| `fig07_supply_demand_by_time_of_day.png` | Mean sellable surplus vs buyer deficit by time of day, highlighting P2P matchable overlap. |
| `fig08_data_quality_summary.png` | 3-panel audit summary: customer filtering funnel, quality/plausibility flags, and monthly peak GG hour (DST check). |

### `outputs/offers/`
| File | Description |
| --- | --- |
| `offers.csv` | Flat offer table (`period, household_id, side, quantity_wh, limit_price`) sorted deterministically. |
| `offers.json` | Structured JSON wrapper (`schema_version`, `units`, `n_periods`, `slot_minutes`, `offers`). |
| `period_map.csv` | Maps 0-based integer `period` to naive local `slot_start` timestamp (`YYYY-MM-DD HH:MM:SS`). |
| `market_params.json` | Integer market tariffs (`feed_in_tariff_int`, `retail_price_int`, `local_price_int`), mechanism, currency, price scale, seed, and window. |

---

## 6. Offer Schema & Units for Student A

All quantities and prices exported for Student A's blockchain module are **strict integers** (no floating-point arithmetic on-chain):

| Field | Type | Units / Rule |
| --- | --- | --- |
| `period` | `int` | 0-based slot index over the simulation window (`0 <= period < n_periods`). Mapped to timestamps in `period_map.csv`. |
| `household_id` | `str` | Deterministic ID from `neighbourhood_manifest.csv` (`SOL-001`..`SOL-020`, `NSL-001`..`NSL-030`). |
| `side` | `str` | `"sell"` (when `net > 0`) or `"buy"` (when `net < 0`). |
| `quantity_wh` | `int` | `round(|net_kwh| * 1000)` in **Watt-hours (Wh)**, strictly `> 0`. Slots below `min_offer_energy_kwh` (`0.001` kWh = 1 Wh) or rounding to `0` are omitted. |
| `limit_price` | `int` | Integer **milli-AUD/kWh** (`round(price * integer_price_scale)`, scale = `1000`). Rational reference household rule: sellers bid `feed_in_tariff_int` (`80`), buyers bid `retail_price_int` (`300`). |

### Example `offers.json` record
```json
{
  "schema_version": "1.0.0",
  "units": {
    "quantity": "Wh",
    "limit_price": "milli-AUD/kWh",
    "integer_price_scale": 1000,
    "currency": "AUD"
  },
  "n_periods": 1440,
  "slot_minutes": 30,
  "offers": [
    {
      "period": 0,
      "household_id": "NSL-001",
      "side": "buy",
      "quantity_wh": 1000,
      "limit_price": 300
    }
  ]
}
```

### Reusing `validate_offers()` in Student A's code
```python
from src.offers import validate_offers
from src.utils import read_json
import pandas as pd

offers_payload = read_json(Path("outputs/offers/offers.json"))
manifest = pd.read_csv("outputs/reports/neighbourhood_manifest.csv")

validate_offers(
    offers_payload,
    n_periods=offers_payload["n_periods"],
    known_household_ids=manifest["household_id"],
)
```

---

## 7. Modelling Assumptions & Limitations

### Assumptions
- **Self-consumption before trading:** Ausgrid PV generation (`GG`) is **gross-metered** separately from household consumption (`GC`, `CL`). True grid export is never directly observed, so we assume each household consumes its own solar generation first:
  $$\text{net}_{i,t} = \text{GG}_{i,t} - (\text{GC}_{i,t} + \text{CL}_{i,t}), \quad \text{surplus}_{i,t} = \max(\text{net}_{i,t}, 0), \quad \text{deficit}_{i,t} = \max(-\text{net}_{i,t}, 0)$$
- **Constructed non-solar households:** All 300 Ausgrid homes have solar PV. Non-solar households (`NSL-*`) are sampled from the same eligible pool with their solar generation (`GG`) and `generator_capacity_kwp` set to `0.0` (`has_solar=False`).
- **Placeholder tariffs:** The configured tariffs (`feed_in_tariff = 0.08`, `retail = 0.30`, `fixed = 0.19` AUD/kWh) are **placeholder simulation parameters**, not historical 2012–2013 Ausgrid/NSW Solar Bonus Scheme tariffs.
- **Rational baseline agents:** Every household acts as a rational benchmark participant (selling down to feed-in tariff, buying up to retail price), providing an unbiased baseline before Student A/B behavioural-bias experiments.

### Dataset Limitations
- No electricity tariff/price records, local weather, battery storage, appliance-level sub-metering, or household socioeconomic/demographic variables exist in the Ausgrid dataset.
- The 300 homes are **not** a representative sample of NSW households: Ausgrid selected customers with full 2010–2011 actual reads and trimmed the high and low ends of household consumption and solar performance.
- Timestamps are naive local Sydney time (EST/EDT) and Ausgrid's notes do not specify how DST changeover days fit into 48 slots; therefore, simulation windows containing NSW DST transitions are rejected by validation.

---

## 8. Design Decisions

1. **Ragged 53/54-field CSV parsing & `NA` preservation (`src/ausgrid_loader.py`):** All CSVs are read with `header=None`, explicit 54-column `names`, `index_col=False`, and `keep_default_na=False`. This prevents column shifting when 54-field rows appear under a 53-field header (e.g. 2010–2011 format) and prevents pandas from silently converting `'NA'` in `Row Quality` to `NaN` (which would erase the distinction between blank actual meter reads and `'NA'` estimated rows).
2. **Dual Ausgrid date format support (`src/ausgrid_loader.py`):** While `2010-2011` uses `%d-%b-%y` (`1-Jul-10`), `2011-2012` and `2012-2013` use `%d/%m/%Y` (`1/07/2012`). `parse_ausgrid_dates()` tries both formats strictly without ambiguous `dayfirst` heuristics and raises a clear error if 100% of rows do not parse.
3. **Slot-start timestamp convention (`src/ausgrid_loader.py`, `src/cleaning.py`):** Ausgrid column `0:30` covers `00:00–00:30` and `0:00` covers `23:30–24:00` of the **same date row**. Each slot `k` (`0..47`) is indexed by `date + 30*k` minutes.
4. **NSW DST changeover validation (`src/config.py`):** NSW DST starts on the first Sunday of October and ends on the first Sunday of April. `validate_window_dst()` computes these dates dynamically for all years spanned by `[start_date, end_date]` and fails loudly if any changeover date falls inside the window.
5. **Controlled load (`CL`) completeness (`src/cleaning.py`):** When `include_controlled_load=true`, customers with zero `CL` rows in the dataset have `CL = 0.0`, while customers who *do* have `CL` rows must have complete non-NaN `CL` data throughout the window.
6. **Canonical `processed_dir` (`src/config.py`):** If `outputs.processed_dir` differs from `data.processed_dir`, `data.processed_dir` is used and a warning is logged.
7. **Pricing-mechanism bounds (`src/config.py`):** For `midpoint` and `fixed`, strict `feed_in < local_price <= retail` is enforced. For `feed_in_tariff_equivalent`, `local_price == feed_in` by definition, so `feed_in <= local_price <= retail` (with `feed_in < retail`) is enforced.
8. **Non-solar capacity in manifest (`src/neighbourhood.py`):** Constructed non-solar households (`has_solar=False`) record `generator_capacity_kwp = 0.0` in `neighbourhood_manifest.csv` alongside zero generation.
9. **Sunniest-day selection rule (`src/plotting.py`):** `fig03_neighbourhood_day` deterministically picks the window date with maximum total neighbourhood gross generation (`GG`).
10. **Strict integer validation (`src/offers.py`):** `validate_offers()` rejects `float`, `bool`, non-positive `quantity_wh` or `limit_price`, out-of-range periods, unknown household IDs, and duplicate `(period, household_id)` entries prior to every export.

---

## 9. Synthetic-Fixture Disclaimer

`tests/fixtures/make_fake_ausgrid.py` generates a small synthetic Ausgrid-formatted CSV solely for automated unit/integration testing (`pytest`). **Synthetic numbers must never be treated as empirical Ausgrid findings.** Every run writes `is_synthetic_data` and `data_source_label` (`"real_ausgrid"` vs `"synthetic_fixture"`) into `outputs/reports/run_summary.json`.

---

## 10. How to Verify on Real Data

After running `python run_pipeline.py --config configs/config.yaml --stage all --force` against `data/raw/Solar home 2012-2013.csv`:

1. **Audit Validation Table (`outputs/reports/data_audit.md`):**
   - Confirm `300` customers, `268,557` rows, `0` NaN slots, `0` negative slots, and `431` `Row Quality == 'NA'` rows across `30` customers.
   - Verify **GC + CL** annual consumption mean/median (~6,387 / ~5,862 kWh), **GG** mean/median (~2,181 / ~1,814 kWh), and generator capacity mean/median (~1.68 / 1.50 kWp) are within **5%** of the official 2012–2013 Ausgrid benchmarks (while GC-only is ~12–14% lower because the official benchmark includes CL).
   - Eyeball the monthly peak GG slot table: peak shifts from `11:00–11:30` (Apr–Sep, EST) to `12:00–13:00` (Oct–Mar, EDT).
2. **Neighbourhood Manifest (`outputs/reports/neighbourhood_manifest.csv`):**
   - Verify 50 rows: `SOL-001`..`SOL-020` (`has_solar=True`, ascending `ausgrid_customer`) and `NSL-001`..`NSL-030` (`has_solar=False`, `generator_capacity_kwp=0.0`).
3. **Diagnostic Figures (`outputs/figures/fig01..fig08.png`):**
   - Inspect `fig03_neighbourhood_day.png` (sunniest day midday surplus vs evening deficit), `fig05_surplus_heatmap.png` (midday green band for `SOL-*` vs red/neutral for `NSL-*`), and `fig08_data_quality_summary.png` (filter funnel `300 -> 299 -> 299 -> 299 -> 296 -> 50`).
4. **Offers & Parity (`outputs/offers/` & `outputs/reports/run_summary.json`):**
   - Confirm `run_summary.json` reports `"is_synthetic_data": false`, integer offers in `offers.csv` / `offers.json`, and identical `offers.csv` SHA-256 between `run_pipeline.py` and the 5 notebooks.
