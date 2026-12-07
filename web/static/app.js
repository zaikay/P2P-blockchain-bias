(() => {
  const state = {
    meta: null,
    sim: null,
    idx: -1,
    playing: false,
    periodProgress: 0,
    lastFrameTs: 0,
    periodDurationMs: 3000,
    selectedHh: "SOL-004",
    nodeCoords: {},
    anvilStatus: null,
  };

  const els = {
    daySelect: document.getElementById("day-select"),
    presetSelect: document.getElementById("preset-select"),
    fitInput: document.getElementById("fit-input"),
    retailInput: document.getElementById("retail-input"),
    localPriceInput: document.getElementById("local-price-input"),
    gridToggle: document.getElementById("grid-toggle"),
    applyBtn: document.getElementById("apply-btn"),
    speedSlider: document.getElementById("speed-slider"),
    speedLabel: document.getElementById("speed-label"),
    playBtn: document.getElementById("play-btn"),
    stepBtn: document.getElementById("step-btn"),
    resetBtn: document.getElementById("reset-btn"),
    anvilStepBtn: document.getElementById("anvil-step-btn"),
    anvilPill: document.getElementById("anvil-pill"),
    conservationPill: document.getElementById("conservation-pill"),
    phaseBanner: document.getElementById("phase-banner"),
    kpiPeriod: document.getElementById("kpi-period"),
    kpiPeriodSub: document.getElementById("kpi-period-sub"),
    kpiLocal: document.getElementById("kpi-local"),
    kpiLocalSub: document.getElementById("kpi-local-sub"),
    kpiGrid: document.getElementById("kpi-grid"),
    kpiGridSub: document.getElementById("kpi-grid-sub"),
    kpiChoices: document.getElementById("kpi-choices"),
    kpiChoicesSub: document.getElementById("kpi-choices-sub"),
    kpiGas: document.getElementById("kpi-gas"),
    kpiGasSub: document.getElementById("kpi-gas-sub"),
    kpiCredits: document.getElementById("kpi-credits"),
    kpiCreditsSub: document.getElementById("kpi-credits-sub"),
    txFeed: document.getElementById("tx-feed"),
    anvilLiveBanner: document.getElementById("anvil-live-banner"),
    hhSelect: document.getElementById("hh-select"),
    hhInspectorBody: document.getElementById("hh-inspector-body"),
    ledgerTbody: document.getElementById("ledger-tbody"),
    chartSummary: document.getElementById("chart-summary"),
    netCanvas: document.getElementById("network-canvas"),
    energyChart: document.getElementById("energy-chart"),
    hhSpark: document.getElementById("hh-sparkline"),
  };

  async function apiGet(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  async function apiPost(url, payload) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || res.statusText);
    return data;
  }

  function setupTabs() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
        if (btn.dataset.tab === "inspector") drawHouseholdSparkline();
      });
    });
  }

  function computeNodeCoordinates(width, height) {
    const coords = {};
    const cx = width * 0.44;
    const cy = height * 0.50;
    coords["CONTRACT"] = { x: cx, y: cy, kind: "contract", label: "EnergyMarket.sol" };
    coords["GRID"] = { x: width * 0.89, y: cy, kind: "grid", label: "Utility Grid" };

    if (!state.meta) return coords;
    const solar = state.meta.households.filter((h) => h.has_solar);
    const nonSolar = state.meta.households.filter((h) => !h.has_solar);

    const rx = width * 0.34;
    const ry = height * 0.39;

    // 20 solar homes on the top arc (-165 deg to -15 deg)
    solar.forEach((h, i) => {
      const t = solar.length === 1 ? 0.5 : i / (solar.length - 1);
      const angle = (-166 + t * 152) * (Math.PI / 180);
      coords[h.household_id] = {
        x: cx + rx * Math.cos(angle),
        y: cy + ry * Math.sin(angle),
        kind: "solar",
        label: h.household_id,
      };
    });

    // 30 non-solar homes split across two lower/outer arcs for clean spacing
    const innerN = 14;
    const outerN = nonSolar.length - innerN;
    nonSolar.forEach((h, i) => {
      if (i < innerN) {
        const t = i / (innerN - 1);
        const angle = (165 - t * 150) * (Math.PI / 180);
        coords[h.household_id] = {
          x: cx + (rx * 0.72) * Math.cos(angle),
          y: cy + (ry * 0.72) * Math.sin(angle),
          kind: "non_solar",
          label: h.household_id,
        };
      } else {
        const j = i - innerN;
        const t = j / (outerN - 1);
        const angle = (170 - t * 160) * (Math.PI / 180);
        coords[h.household_id] = {
          x: cx + (rx * 1.07) * Math.cos(angle),
          y: cy + (ry * 1.05) * Math.sin(angle),
          kind: "non_solar",
          label: h.household_id,
        };
      }
    });

    return coords;
  }

  function currentFrame() {
    if (!state.sim || state.idx < 0 || state.idx >= state.sim.timeline.length) return null;
    return state.sim.timeline[state.idx];
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function quadPoint(p0, p1, p2, t) {
    const mt = 1 - t;
    return {
      x: mt * mt * p0.x + 2 * mt * t * p1.x + t * t * p2.x,
      y: mt * mt * p0.y + 2 * mt * t * p1.y + t * t * p2.y,
    };
  }

  function drawNetwork() {
    const canvas = els.netCanvas;
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;

    if (canvas.width !== Math.round(rect.width * dpr) || canvas.height !== Math.round(rect.height * dpr)) {
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
    }

    const ctx = canvas.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);
    const W = rect.width;
    const H = rect.height;
    ctx.clearRect(0, 0, W, H);

    const coords = computeNodeCoordinates(W, H);
    state.nodeCoords = coords;
    const frame = currentFrame();
    const p = state.periodProgress;

    const contractPt = coords["CONTRACT"];
    const gridPt = coords["GRID"];

    // Subtle structural links from households to Contract
    Object.entries(coords).forEach(([id, pt]) => {
      if (id === "CONTRACT" || id === "GRID") return;
      ctx.beginPath();
      ctx.moveTo(pt.x, pt.y);
      ctx.lineTo(contractPt.x, contractPt.y);
      ctx.strokeStyle = "rgba(148, 163, 184, 0.09)";
      ctx.lineWidth = 1;
      ctx.stroke();
    });

    // Link Contract -> Grid
    ctx.beginPath();
    ctx.setLineDash([4, 4]);
    ctx.moveTo(contractPt.x, contractPt.y);
    ctx.lineTo(gridPt.x, gridPt.y);
    ctx.strokeStyle = "rgba(148, 163, 184, 0.25)";
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.setLineDash([]);

    const hhMap = {};
    if (frame) {
      frame.households.forEach((h) => { hhMap[h.household_id] = h; });
    }

    // Active phase determination
    let phaseText = "Ready — press Play Demo or Step +1";
    if (frame) {
      if (p < 0.35) {
        phaseText = `Period ${frame.period} (${frame.time_label}) · Phase 1/3: Households evaluate rational rule & submit ${frame.offers.length} OfferSubmitted packets`;
      } else if (p < 0.78) {
        phaseText = `Period ${frame.period} (${frame.time_label}) · Phase 2/3: EnergyMarket settles ${frame.trades.length} P2P trades (${(frame.summary.local_wh / 1000).toFixed(3)} kWh) & transfers credits`;
      } else {
        phaseText = `Period ${frame.period} (${frame.time_label}) · Phase 3/3: Grid fallback settles residual ${(frame.summary.grid_import_wh / 1000).toFixed(2)} kWh import / ${(frame.summary.grid_export_wh / 1000).toFixed(2)} kWh export`;
      }
    }
    els.phaseBanner.textContent = phaseText;

    // Draw animated packets for active frame
    if (frame) {
      // Phase 1: OfferSubmitted packets -> Contract
      if (p < 0.40) {
        const t = Math.min(1, p / 0.35);
        frame.offers.forEach((off) => {
          const src = coords[off.household_id];
          if (!src) return;
          const isSell = off.side === "sell";
          ctx.beginPath();
          ctx.moveTo(src.x, src.y);
          ctx.lineTo(contractPt.x, contractPt.y);
          ctx.strokeStyle = isSell ? "rgba(244, 162, 97, 0.45)" : "rgba(231, 111, 81, 0.20)";
          ctx.lineWidth = isSell ? 1.8 : 0.9;
          ctx.stroke();

          const px = lerp(src.x, contractPt.x, t);
          const py = lerp(src.y, contractPt.y, t);
          ctx.beginPath();
          ctx.arc(px, py, isSell ? 4.2 : 2.6, 0, Math.PI * 2);
          ctx.fillStyle = isSell ? "#f4a261" : "#e76f51";
          ctx.fill();
        });
      }

      // Phase 2: Direct P2P TradeSettled packets (Energy Seller->Buyer, Credits Buyer->Seller)
      if (p >= 0.30 && p <= 0.85 && frame.trades.length > 0) {
        const t = Math.max(0, Math.min(1, (p - 0.35) / 0.43));
        frame.trades.forEach((tr, idx) => {
          const sPt = coords[tr.seller_id];
          const bPt = coords[tr.buyer_id];
          if (!sPt || !bPt) return;

          const midX = (sPt.x + bPt.x) / 2;
          const midY = (sPt.y + bPt.y) / 2 - 28;
          const ctrl = { x: midX, y: midY };

          ctx.beginPath();
          ctx.moveTo(sPt.x, sPt.y);
          ctx.quadraticCurveTo(ctrl.x, ctrl.y, bPt.x, bPt.y);
          ctx.strokeStyle = "rgba(42, 157, 143, 0.85)";
          ctx.lineWidth = 2.4;
          ctx.stroke();

          // Energy packet (teal): Seller -> Buyer
          const ePt = quadPoint(sPt, ctrl, bPt, t);
          ctx.beginPath();
          ctx.arc(ePt.x, ePt.y, 5.2, 0, Math.PI * 2);
          ctx.fillStyle = "#2dd4bf";
          ctx.fill();

          // Credit packet (gold): Buyer -> Seller
          const cPt = quadPoint(bPt, ctrl, sPt, t);
          ctx.beginPath();
          ctx.arc(cPt.x, cPt.y, 4.0, 0, Math.PI * 2);
          ctx.fillStyle = "#e9c46a";
          ctx.fill();

          if (idx < 6) {
            ctx.font = "600 10px Inter, sans-serif";
            ctx.fillStyle = "#e2e8f0";
            ctx.fillText(`${tr.quantity_wh} Wh`, ePt.x + 7, ePt.y - 4);
          }
        });
      }

      // Phase 3: Grid Fallback packets
      if (p >= 0.72) {
        const t = Math.min(1, (p - 0.75) / 0.25);
        frame.grid_flows.forEach((gf, idx) => {
          const hhPt = coords[gf.household_id];
          if (!hhPt) return;
          const isExport = gf.direction === "export";
          const start = isExport ? hhPt : gridPt;
          const end = isExport ? gridPt : hhPt;

          if (idx % 2 === 0 || isExport) {
            ctx.beginPath();
            ctx.setLineDash([3, 3]);
            ctx.moveTo(start.x, start.y);
            ctx.lineTo(end.x, end.y);
            ctx.strokeStyle = isExport ? "rgba(233, 196, 106, 0.35)" : "rgba(148, 163, 184, 0.22)";
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.setLineDash([]);

            const gx = lerp(start.x, end.x, t);
            const gy = lerp(start.y, end.y, t);
            ctx.beginPath();
            ctx.arc(gx, gy, 2.5, 0, Math.PI * 2);
            ctx.fillStyle = isExport ? "#e9c46a" : "#94a3b8";
            ctx.fill();
          }
        });
      }
    }

    // Draw central EnergyMarket.sol hexagon
    const hexR = 38;
    ctx.beginPath();
    for (let k = 0; k < 6; k++) {
      const a = (Math.PI / 3) * k - Math.PI / 6;
      const hx = contractPt.x + hexR * Math.cos(a);
      const hy = contractPt.y + hexR * Math.sin(a);
      if (k === 0) ctx.moveTo(hx, hy);
      else ctx.lineTo(hx, hy);
    }
    ctx.closePath();
    ctx.fillStyle = frame && frame.trades.length > 0 && p >= 0.35 && p <= 0.78 ? "#134e4a" : "#1e293b";
    ctx.fill();
    ctx.lineWidth = 2.5;
    ctx.strokeStyle = frame && frame.trades.length > 0 ? "#2a9d8f" : "#38bdf8";
    ctx.stroke();

    ctx.textAlign = "center";
    ctx.fillStyle = "#f8fafc";
    ctx.font = "700 11px Inter, sans-serif";
    ctx.fillText("EnergyMarket", contractPt.x, contractPt.y - 4);
    ctx.font = "600 10px Inter, sans-serif";
    ctx.fillStyle = "#94a3b8";
    const midPrice = frame ? Math.floor((state.sim.config.feed_in_tariff_per_wh + state.sim.config.retail_price_per_wh) / 2) : 190;
    ctx.fillText(`Clearing ${midPrice} cr`, contractPt.x, contractPt.y + 11);

    // Draw Utility Grid node
    ctx.beginPath();
    ctx.roundRect(gridPt.x - 42, gridPt.y - 28, 84, 56, 10);
    ctx.fillStyle = "#1e293b";
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = "#64748b";
    ctx.stroke();
    ctx.fillStyle = "#e2e8f0";
    ctx.font = "700 11px Inter, sans-serif";
    ctx.fillText("Utility Grid", gridPt.x, gridPt.y - 5);
    ctx.fillStyle = "#94a3b8";
    ctx.font = "600 10px Inter, sans-serif";
    const fitV = state.sim ? state.sim.config.feed_in_tariff_per_wh : 80;
    const retV = state.sim ? state.sim.config.retail_price_per_wh : 300;
    ctx.fillText(`${retV} / ${fitV} cr`, gridPt.x, gridPt.y + 11);

    // Draw all 50 household nodes
    Object.entries(coords).forEach(([id, pt]) => {
      if (id === "CONTRACT" || id === "GRID") return;
      const h = hhMap[id];
      const isSelected = id === state.selectedHh;
      const isSolar = pt.kind === "solar";
      const r = isSolar ? 14 : 11;

      // Halo for active seller or buyer
      if (h && (h.local_sold_wh > 0 || h.local_bought_wh > 0)) {
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, r + 5, 0, Math.PI * 2);
        ctx.fillStyle = h.local_sold_wh > 0 ? "rgba(244, 162, 97, 0.25)" : "rgba(42, 157, 143, 0.25)";
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(pt.x, pt.y, r, 0, Math.PI * 2);
      if (h && h.choice === "SELL") ctx.fillStyle = "#f4a261";
      else if (h && h.choice === "BUY") ctx.fillStyle = isSolar ? "#fb7185" : "#e76f51";
      else if (h && h.choice === "ABSTAIN_GRID") ctx.fillStyle = "#64748b";
      else ctx.fillStyle = isSolar ? "#78350f" : "#1e293b";
      ctx.fill();

      ctx.lineWidth = isSelected ? 3 : 1.5;
      ctx.strokeStyle = isSelected ? "#ffffff" : isSolar ? "#fdba74" : "#475569";
      ctx.stroke();

      ctx.fillStyle = "#f8fafc";
      ctx.font = "700 8.5px Inter, sans-serif";
      ctx.fillText(id.replace("SOL-", "S").replace("NSL-", "N"), pt.x, pt.y + 3);
    });

    ctx.restore();
  }

  function updateUIForFrame() {
    const frame = currentFrame();
    if (!frame) {
      els.kpiPeriod.textContent = "--:--";
      els.kpiPeriodSub.textContent = `0 / ${state.sim ? state.sim.timeline.length : 0} periods`;
      els.kpiLocal.textContent = "0.000 kWh";
      els.kpiLocalSub.textContent = "0 trades";
      els.kpiGrid.textContent = "0.000 / 0.000";
      els.kpiChoices.textContent = "0 S · 0 B";
      els.kpiGas.textContent = "0";
      els.kpiGasSub.textContent = "0.000000 test ETH";
      els.txFeed.innerHTML = `<div class="tx-meta">Press <strong>Play Demo</strong> or <strong>Step +1</strong> to begin streaming periods.</div>`;
      drawEnergyChart();
      return;
    }

    const s = frame.summary;
    const totalPeriods = state.sim.timeline.length;
    els.kpiPeriod.textContent = frame.time_label;
    els.kpiPeriodSub.textContent = `Period ${frame.period} (${state.idx + 1} / ${totalPeriods})`;
    els.kpiLocal.textContent = `${(s.cum_local_wh / 1000).toFixed(3)} kWh`;

    const cumSupply = state.sim.timeline.slice(0, state.idx + 1).reduce((a, f) => a + f.summary.supply_wh, 0);
    const pctSurplus = cumSupply > 0 ? ((s.cum_local_wh / cumSupply) * 100).toFixed(1) : "0.0";
    els.kpiLocalSub.textContent = `${s.cum_trades} P2P trades · ${pctSurplus}% of surplus`;
    els.kpiGrid.textContent = `${(s.cum_grid_import_wh / 1000).toFixed(2)} / ${(s.cum_grid_export_wh / 1000).toFixed(2)}`;

    const counts = { SELL: 0, BUY: 0, ABSTAIN_GRID: 0, IDLE: 0 };
    frame.households.forEach((h) => { counts[h.choice] = (counts[h.choice] || 0) + 1; });
    els.kpiChoices.textContent = `${counts.SELL} S · ${counts.BUY} B`;
    els.kpiChoicesSub.textContent = `${counts.ABSTAIN_GRID} grid-only · ${counts.IDLE} idle`;

    els.kpiGas.textContent = s.cum_gas.toLocaleString();
    const cumEth = state.sim.timeline.slice(0, state.idx + 1).reduce((a, f) => a + f.summary.fee_eth, 0);
    const ethPerKwh = s.cum_local_wh > 0 ? (cumEth / (s.cum_local_wh / 1000)).toFixed(5) : "0.00000";
    els.kpiGasSub.textContent = `${cumEth.toFixed(5)} ETH · ${ethPerKwh} ETH/kWh`;

    const c = frame.conservation;
    els.kpiCredits.textContent = `${(c.total_credits / 1e9).toFixed(2)}B cr`;
    els.kpiCreditsSub.textContent = `Zero-sum Δ = ${c.zero_sum_delta} cr · Energy ${c.energy_valid ? "OK" : "ERR"}`;
    els.conservationPill.textContent = `Period ${frame.period} Conservation Verified (Δ=${c.zero_sum_delta})`;

    // Update Transaction & Block feed
    const items = [];
    frame.trades.forEach((tr) => {
      items.push(`
        <div class="tx-item trade">
          <div class="tx-top">
            <span>TradeSettled · ${tr.seller_id} → ${tr.buyer_id}</span>
            <span>+${tr.quantity_wh} Wh @ ${tr.price_per_wh} cr</span>
          </div>
          <div class="tx-meta">Block #${tr.block_number} · Offers #${tr.sell_offer_id}/#${tr.buy_offer_id} · Paid ${tr.total_credits.toLocaleString()} cr · Gas ${tr.gas_used.toLocaleString()}</div>
        </div>
      `);
    });
    if (frame.trades.length === 0) {
      items.push(`
        <div class="tx-item">
          <div class="tx-top"><span>Period ${frame.period} (${frame.time_label}) — No P2P Overlap</span><span>0 trades</span></div>
          <div class="tx-meta">${s.offer_count} offers submitted · ${(s.grid_import_wh / 1000).toFixed(2)} kWh supplied by Utility Grid</div>
        </div>
      `);
    }
    frame.offers.slice(0, 14).forEach((off) => {
      items.push(`
        <div class="tx-item offer-${off.side}">
          <div class="tx-top">
            <span>OfferSubmitted #${off.offer_id} · ${off.household_id} (${off.side.toUpperCase()})</span>
            <span>${off.quantity_wh} Wh @ ${off.price_per_wh} cr</span>
          </div>
          <div class="tx-meta">Block #${off.block_number} · Gas ${off.gas_used.toLocaleString()}</div>
        </div>
      `);
    });
    els.txFeed.innerHTML = items.join("");

    // Update 50-home ledger table
    const sorted = [...frame.households].sort((a, b) => (b.local_sold_wh + b.local_bought_wh) - (a.local_sold_wh + a.local_bought_wh));
    els.ledgerTbody.innerHTML = sorted.map((h) => `
      <tr class="clickable" data-hh="${h.household_id}">
        <td><strong>${h.household_id}</strong> ${h.has_solar ? "☀" : ""}</td>
        <td><span class="badge ${h.choice}">${h.choice}</span></td>
        <td>${h.net_wh >= 0 ? "+" : ""}${h.net_wh}</td>
        <td>${h.local_sold_wh > 0 ? `+${h.local_sold_wh}` : h.local_bought_wh > 0 ? `${h.local_bought_wh}` : "0"}</td>
        <td>${h.credits_after.toLocaleString()}</td>
        <td>${h.cumulative_p2p_savings_credits.toLocaleString()}</td>
      </tr>
    `).join("");

    els.ledgerTbody.querySelectorAll("tr.clickable").forEach((tr) => {
      tr.addEventListener("click", () => {
        state.selectedHh = tr.dataset.hh;
        els.hhSelect.value = state.selectedHh;
        updateInspector();
      });
    });

    updateInspector();
    drawEnergyChart();
  }

  function updateInspector() {
    const id = state.selectedHh;
    const hhMeta = state.meta ? state.meta.households.find((h) => h.household_id === id) : null;
    const frame = currentFrame();
    const h = frame ? frame.households.find((x) => x.household_id === id) : null;

    if (!hhMeta) return;
    if (!h) {
      els.hhInspectorBody.innerHTML = `
        <div class="decision-box">
          <strong>${hhMeta.household_id}</strong> (${hhMeta.has_solar ? `${hhMeta.generator_capacity_kwp} kWp Solar` : "Non-Solar"}) · Postcode ${hhMeta.postcode}
          <div class="tx-meta" style="margin-top:6px;">Advance simulation to inspect live period choices and energy balance.</div>
        </div>
      `;
      return;
    }

    els.hhInspectorBody.innerHTML = `
      <div class="decision-box">
        <div class="tx-top">
          <span>${hhMeta.household_id} (${hhMeta.has_solar ? `${hhMeta.generator_capacity_kwp} kWp Solar` : "Non-Solar"})</span>
          <span class="badge ${h.choice}">${h.choice}</span>
        </div>
        <div class="tx-meta">Postcode ${hhMeta.postcode} · Ausgrid #${hhMeta.ausgrid_customer} · Credits: ${h.credits_after.toLocaleString()}</div>
        <div class="decision-step"><strong>1. Energy Balance:</strong> Solar ${h.generation_wh} Wh − Load ${h.consumption_wh} Wh = <strong>${h.net_wh >= 0 ? "+" : ""}${h.net_wh} Wh</strong></div>
        <div class="decision-step"><strong>2. Rational Price Rule:</strong> ${h.choice_reason}</div>
        <div class="decision-step"><strong>3. Settlement:</strong> Local Sold ${h.local_sold_wh} Wh · Local Bought ${h.local_bought_wh} Wh · Grid ${h.grid_import_wh > 0 ? `Import ${h.grid_import_wh}` : `Export ${h.grid_export_wh}`} Wh</div>
      </div>
    `;
    drawHouseholdSparkline();
  }

  function drawHouseholdSparkline() {
    const canvas = els.hhSpark;
    if (!canvas || !state.sim) return;
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    const W = rect.width;
    const H = rect.height;
    ctx.clearRect(0, 0, W, H);

    const series = state.sim.timeline.map((f) => {
      const x = f.households.find((h) => h.household_id === state.selectedHh);
      return { label: f.time_label, cons: x.consumption_wh, gen: x.generation_wh };
    });
    const maxV = Math.max(100, ...series.map((d) => Math.max(d.cons, d.gen)));
    const bw = Math.max(3, (W - 20) / series.length - 2);

    series.forEach((d, i) => {
      const x = 10 + i * ((W - 20) / series.length);
      const hc = (d.cons / maxV) * (H - 25);
      const hg = (d.gen / maxV) * (H - 25);
      ctx.fillStyle = i === state.idx ? "#38bdf8" : "rgba(231, 111, 81, 0.7)";
      ctx.fillRect(x, H - 15 - hc, bw * 0.48, hc);
      ctx.fillStyle = "rgba(244, 162, 97, 0.85)";
      ctx.fillRect(x + bw * 0.5, H - 15 - hg, bw * 0.48, hg);
    });
    ctx.fillStyle = "#94a3b8";
    ctx.font = "10px Inter, sans-serif";
    ctx.fillText(`${state.selectedHh} Load (coral) vs Solar (amber) across window`, 10, 11);
  }

  function drawEnergyChart() {
    const canvas = els.energyChart;
    if (!canvas || !state.sim) return;
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    const W = rect.width;
    const H = rect.height;
    ctx.clearRect(0, 0, W, H);

    const tl = state.sim.timeline;
    const maxKwh = Math.max(5, ...tl.map((f) => (f.summary.local_wh + f.summary.grid_import_wh) / 1000));
    const padL = 42, padR = 14, padT = 12, padB = 24;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const step = plotW / tl.length;
    const barW = Math.max(4, step * 0.72);

    // Y-axis ticks
    ctx.strokeStyle = "rgba(148, 163, 184, 0.15)";
    ctx.fillStyle = "#94a3b8";
    ctx.font = "10px Inter, sans-serif";
    for (let k = 0; k <= 3; k++) {
      const y = padT + (plotH * k) / 3;
      const val = ((maxKwh * (3 - k)) / 3).toFixed(0);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(W - padR, y);
      ctx.stroke();
      ctx.fillText(`${val}`, 6, y + 3);
    }

    tl.forEach((f, i) => {
      const played = i <= state.idx;
      const x = padL + i * step + (step - barW) / 2;
      const locH = ((f.summary.local_wh / 1000) / maxKwh) * plotH;
      const impH = ((f.summary.grid_import_wh / 1000) / maxKwh) * plotH;

      ctx.fillStyle = played ? "#2a9d8f" : "rgba(42, 157, 143, 0.15)";
      ctx.fillRect(x, padT + plotH - locH, barW, locH);

      ctx.fillStyle = played ? "rgba(231, 111, 81, 0.85)" : "rgba(231, 111, 81, 0.14)";
      ctx.fillRect(x, padT + plotH - locH - impH, barW, impH);

      if (i === state.idx) {
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.5;
        ctx.strokeRect(x - 1, padT, barW + 2, plotH);
      }

      if (i % Math.max(1, Math.floor(tl.length / 10)) === 0) {
        ctx.fillStyle = "#94a3b8";
        ctx.fillText(f.time_label, x, H - 6);
      }
    });

    if (state.idx >= 0) {
      const f = tl[state.idx];
      els.chartSummary.textContent = `Up to ${f.time_label}: ${(f.summary.cum_local_wh / 1000).toFixed(3)} kWh local P2P vs ${(f.summary.cum_grid_import_wh / 1000).toFixed(2)} kWh grid import`;
    }
  }

  function animate(ts) {
    if (!state.lastFrameTs) state.lastFrameTs = ts;
    const dt = ts - state.lastFrameTs;
    state.lastFrameTs = ts;

    if (state.playing && state.sim) {
      if (state.idx < 0) {
        state.idx = 0;
        state.periodProgress = 0;
        updateUIForFrame();
      } else {
        state.periodProgress += dt / state.periodDurationMs;
        if (state.periodProgress >= 1) {
          if (state.idx + 1 < state.sim.timeline.length) {
            state.idx += 1;
            state.periodProgress = 0;
            updateUIForFrame();
          } else {
            state.periodProgress = 1;
            state.playing = false;
            els.playBtn.textContent = "Replay Demo";
          }
        }
      }
    }

    drawNetwork();
    requestAnimationFrame(animate);
  }

  async function loadSimulation() {
    state.playing = false;
    els.playBtn.textContent = "Play Demo";
    const payload = {
      day: els.daySelect.value,
      preset: els.presetSelect.value,
      feed_in_tariff_per_wh: Number(els.fitInput.value),
      retail_price_per_wh: Number(els.retailInput.value),
      expected_local_price_per_wh: Number(els.localPriceInput.value),
      grid_enabled: els.gridToggle.checked,
    };
    state.sim = await apiPost("/api/simulate", payload);
    state.idx = -1;
    state.periodProgress = 0;
    updateUIForFrame();
  }

  async function init() {
    setupTabs();
    state.meta = await apiGet("/api/meta");
    state.anvilStatus = state.meta.anvil;

    if (state.anvilStatus.connected && state.anvilStatus.contract_deployed) {
      els.anvilPill.className = "pill ok";
      els.anvilPill.textContent = `Anvil Live (${state.anvilStatus.contract_address.slice(0, 8)}...)`;
      els.anvilStepBtn.disabled = false;
    } else {
      els.anvilPill.className = "pill warn";
      els.anvilPill.textContent = "Fast EVM Simulation Mode (Anvil offline)";
      els.anvilStepBtn.disabled = true;
    }

    state.meta.available_days.forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d;
      opt.textContent = d;
      els.daySelect.appendChild(opt);
    });
    els.daySelect.value = state.meta.default_day;

    state.meta.households.forEach((h) => {
      const opt = document.createElement("option");
      opt.value = h.household_id;
      opt.textContent = `${h.household_id} (${h.has_solar ? `${h.generator_capacity_kwp} kWp Solar` : "Non-Solar"})`;
      els.hhSelect.appendChild(opt);
    });
    els.hhSelect.value = state.selectedHh;
    els.hhSelect.addEventListener("change", () => {
      state.selectedHh = els.hhSelect.value;
      updateInspector();
    });

    els.speedSlider.addEventListener("input", () => {
      const sec = Number(els.speedSlider.value);
      state.periodDurationMs = sec * 1000;
      els.speedLabel.textContent = `${sec.toFixed(1)}s`;
    });

    els.applyBtn.addEventListener("click", () => {
      loadSimulation().catch((err) => alert(err.message));
    });

    els.playBtn.addEventListener("click", () => {
      if (!state.sim) return;
      if (state.idx >= state.sim.timeline.length - 1 && state.periodProgress >= 1) {
        state.idx = 0;
        state.periodProgress = 0;
        updateUIForFrame();
      }
      state.playing = !state.playing;
      els.playBtn.textContent = state.playing ? "Pause" : "Play Demo";
    });

    els.stepBtn.addEventListener("click", () => {
      if (!state.sim) return;
      state.playing = false;
      els.playBtn.textContent = "Play Demo";
      if (state.idx + 1 < state.sim.timeline.length) {
        state.idx += 1;
        state.periodProgress = 0.55; // Show active P2P trades immediately on step
        updateUIForFrame();
      }
    });

    els.resetBtn.addEventListener("click", () => {
      state.playing = false;
      els.playBtn.textContent = "Play Demo";
      state.idx = -1;
      state.periodProgress = 0;
      els.anvilLiveBanner.style.display = "none";
      updateUIForFrame();
    });

    els.anvilStepBtn.addEventListener("click", async () => {
      const frame = currentFrame() || (state.sim && state.sim.timeline[0]);
      if (!frame) return;
      els.anvilStepBtn.disabled = true;
      els.anvilStepBtn.textContent = "Executing on Anvil...";
      try {
        const res = await apiPost("/api/anvil_step", { period: frame.period });
        els.anvilLiveBanner.style.display = "block";
        els.anvilLiveBanner.innerHTML = `
          <div class="tx-top"><span>Live Anvil Period ${res.period} Executed</span><span>${res.trades_settled} trades · ${res.local_wh} Wh</span></div>
          <div class="tx-meta">Offers: ${res.offers_submitted} · Gas: ${res.total_gas.toLocaleString()} (${res.total_fee_eth} ETH) · Zero-sum credits: ${res.zero_sum_verified ? "VERIFIED" : "FAILED"}</div>
        `;
      } catch (err) {
        alert(err.message);
      } finally {
        els.anvilStepBtn.disabled = false;
        els.anvilStepBtn.textContent = "Run Period on Live Anvil";
      }
    });

    els.netCanvas.addEventListener("click", (ev) => {
      const rect = els.netCanvas.getBoundingClientRect();
      const mx = ev.clientX - rect.left;
      const my = ev.clientY - rect.top;
      let bestId = null;
      let bestDist = 22;
      Object.entries(state.nodeCoords).forEach(([id, pt]) => {
        if (id === "CONTRACT" || id === "GRID") return;
        const d = Math.hypot(mx - pt.x, my - pt.y);
        if (d < bestDist) {
          bestDist = d;
          bestId = id;
        }
      });
      if (bestId) {
        state.selectedHh = bestId;
        els.hhSelect.value = bestId;
        document.querySelector('[data-tab="inspector"]').click();
        updateInspector();
      }
    });

    await loadSimulation();
    // Pre-step to first active solar period (16) visually paused or ready
    requestAnimationFrame(animate);
  }

  init().catch((err) => {
    console.error(err);
    els.phaseBanner.textContent = `Initialization error: ${err.message}`;
  });
})();
