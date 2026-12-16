# BiasChain Decision Rules (Version 1)

Every numerical parameter in BiasChain is defined in a scenario YAML file (only physical constants—`1,000 Wh/kWh`, `30 min/slot`, `1,000,000 credits/AUD`—are fixed in code). At its **neutral dial value**, every bias module reproduces the exact **rational baseline** household.

---

## 1. Market Parameters (YAML)

| Parameter | Meaning | Example |
|---|---|---|
| `feed_in_tariff_aud_per_kwh` | Tariff paid by the grid for exported surplus | `0.08 AUD/kWh` (`80` cr/Wh) |
| `retail_price_aud_per_kwh` | Tariff charged by the grid for imported energy | `0.30 AUD/kWh` (`300` cr/Wh) |
| `pricing_mode` | On-chain settlement rule (`pair_midpoint` or `fixed`) | `pair_midpoint` |
| `fixed_price_aud_per_kwh` | Local clearing price used when `pricing_mode = fixed` | `0.19 AUD/kWh` (`190` cr/Wh) |
| `default_enrolment` | Initial contract enrolment (`opt_in` or `opt_out`) | `opt_in` |
| `review_period_days` | How often households re-evaluate market participation | `1` day (`48` periods) |
| `initial_local_price_aud_per_kwh` | Initial on-chain reference local price before day 0 trades | `0.19 AUD/kWh` |

At the end of each simulated day, `EnergyMarket.sol` executes `publishDailyStats(day)` to compute and publish on-chain:
1. **`enrolledShareBps`**: share of households currently enrolled ($s \in [0, 1]$).
2. **`avgLocalPricePerWh`**: volume-weighted mean local trade price of the day (carried forward if zero local trades occurred).

All household agents read both values directly from the chain.

---

## 2. Three-Step Household Decision Pipeline

At each review period (`day % review_period_days == 0`) and each 30-minute slot, every household evaluates three sequential hooks (`biaschain/behaviours/base.py`):

1. **Step 1 — Take part? (`evaluate_enrolment`)**: decides whether the household opts into (`optIn()`) or out of (`optOut()`) `EnergyMarket.sol` for the upcoming review window. Only enrolled households can submit offers on-chain.
2. **Step 2 — Quantity (`decide_quantity`)**: given positive surplus or deficit (`|net_wh| >= min_offer_wh`), decides how many Wh to offer locally (`0` means abstain and settle with the grid).
3. **Step 3 — Price (`decide_price`)**: sets the integer limit price (in `credits/Wh`, where `1 credit = 1e-6 AUD`) attached to the offer.

---

## 3. Cognitive Bias Modules

| Module | Step Changed | Rule | Dial & Neutral Value |
|---|---|---|---|
| **Rational baseline** | — | Join if expected gain `> 0`; sell full surplus at `feed_in_tariff` if `p_exp > feed_in_tariff`; buy full deficit at `retail_price` if `p_exp < retail_price`. | — |
| **Status quo** | Step 1 (Take part?) | If not currently enrolled, join only if `expected_gain > T_eff` over the review window. If already enrolled (e.g., via `opt_out` default), stay enrolled whenever `expected_gain > 0`. | $T \ge 0$ AUD/window (neutral: $T = 0$) |
| **Herding** | Step 1 (Take part?) | Lowers the switching threshold using the on-chain enrolled share $s \in [0, 1]$: $T_{\text{eff}} = T \times \max(0, 1 - k \cdot h \cdot s)$. | $h \in [0, 1]$ (neutral: $h = 0$) |
| **Loss aversion (incl. endowment)** | Step 2 (Quantity) | Sellers offer surplus locally only if $(p - \text{feed\_in}) - (\lambda - 1) \times \max(0, r_{\text{eff}} - p) > 0$, where $p$ is the expected local clearing price and $r_{\text{eff}}$ is the framed previous day's on-chain local price; otherwise surplus is exported to the grid. | $\lambda \ge 1$ (neutral: $\lambda = 1$) |
| **Anchoring** | Step 3 (Price) | $\text{offered\_price} = \text{round}((1 - w) \times \text{rational\_price} + w \times \text{anchor})$. Default seller anchor is `retail_price`; default buyer anchor is `feed_in_tariff` (both configurable in YAML). | $w \in [0, 1]$ (neutral: $w = 0$) |

---

## 4. Platform Nudges

| Nudge | Bias Countered | Where Implemented | Rule | Neutral Value (No Effect) |
|---|---|---|---|---|
| **Default enrolment** | Status quo | `EnergyMarket.sol` | Contract starts all households `enrolled = true` (`opt_out`) or `false` (`opt_in`). | `opt_in` |
| **Neighbour comparison** | Herding | Off-chain message (`MarketContext`) | Amplifies salience of the on-chain enrolled share $s$: multiplies $h$ by $k \ge 1$ inside $T_{\text{eff}} = T \times \max(0, 1 - k \cdot h \cdot s)$. | $k = 1$ |
| **Fixed price** | Anchoring | `EnergyMarket.sol` + matcher | All matched trades settle at `fixed_price_aud_per_kwh`; offered limit prices are ignored in both matching and settlement. | `pair_midpoint` |
| **Loss framing** | Loss aversion | Off-chain message (`MarketContext`) | Shifts the seller's reference price $r$ toward `feed_in_tariff`: $r_{\text{eff}} = r - \varphi \times (r - \text{feed\_in})$. | $\varphi = 0$ |

---

## 5. Verification Invariants (Enforced by Automated Tests)

1. **Neutrality**: Setting $T = 0, h = 0, w = 0, \lambda = 1$ produces offers and trades identical to the rational baseline.
2. **Nudge invariance on rational households**: Toggling `default_enrolment` (`opt_in` vs `opt_out`), `neighbour_comparison_k`, `pricing_mode = fixed` (at midpoint `0.19`), and `loss_framing_phi` produces zero change when $T = 0, h = 0, \lambda = 1$.
3. **Strict conservation**: In every period, across every bias/nudge combination (including abstaining and unenrolled households), total energy (`local + grid_export == surplus`, `local + grid_import == deficit`) and P2P credits (zero-sum across `creditsOf`) are strictly conserved.
