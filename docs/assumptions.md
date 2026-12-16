# BiasChain Version 1 Assumptions & Scope Controls

1. **30-Minute Trading Period (Deliberate Choice)**:
   BiasChain operates at **30-minute resolution** (`48` periods/day) because the Ausgrid *Solar Home Electricity Data* is natively half-hourly. Upsampling to 15-minute intervals is intentionally forbidden in `biaschain/data/config.py` to avoid fabricating intra-slot consumption or PV variance. Coarser integer multiples (e.g., `60min`) are supported by exact summation.

2. **Gross-Metered Solar & Self-Consumption First**:
   Ausgrid records gross PV generation (`GG`) separately from general consumption (`GC`) and controlled load (`CL`). Each household is assumed to self-consume its own solar generation before trading net surplus (`max(GG - (GC + CL), 0)`) or deficit (`max((GC + CL) - GG, 0)`).

3. **Constructed Non-Solar Households**:
   All 300 homes in the Ausgrid release have rooftop PV. Non-solar households (`NSL-*`) are sampled from the eligible pool with `GG` and `generator_capacity_kwp` set to `0.0`.

4. **Placeholder Tariffs & Integer On-Chain Credits**:
   Configured tariffs (`0.08 AUD/kWh` feed-in tariff, `0.30 AUD/kWh` retail price, `0.19 AUD/kWh` fixed price) are stylized simulation parameters, not historical 2012–2013 NSW Solar Bonus Scheme tariffs. All on-chain quantities are integer **Watt-hours (Wh)** and prices are integer **credits/Wh** (`1 credit = 1e-6 AUD`).

5. **Grid Fallback Outside the Contract**:
   Peer-to-peer offers and bilateral settlements execute on-chain in `EnergyMarket.sol`. Unmatched household surplus/deficit (including energy from unenrolled or abstaining households) settles with the simulated grid in Python (`biaschain/market/settlement.py`), preserving exact period-level energy conservation.

6. **Stylized Behavioural Parameters**:
   Bias dials ($T, h, w, \lambda$) and nudge parameters ($k, \varphi$) are exogenous YAML inputs grounded in behavioural economics literature (status quo, herding, anchoring, prospect-theoretic loss aversion), not empirically estimated from Ausgrid survey data. Simulation outputs illustrate software and mechanism behaviour rather than empirical predictions of real households.

7. **NSW Daylight-Saving Safety**:
   Ausgrid timestamps are naive local Sydney time (`EST`/`EDT`). Windows spanning NSW DST transitions (first Sunday of April / first Sunday of October) are rejected by `validate_window_dst()`.

8. **Version 1 Scope Boundaries**:
   Version 1 excludes real monetary settlement, physical AC/DC power-flow grid constraints, household batteries, price forecasting / ML, adaptive grid tariffs, and a web dashboard (kept on `feature/web-and-adaptive-tariffs` for future integration).
