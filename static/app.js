const state = {
  page: "Welcome",
  overview: null,
  chatHistory: [],
  predictClicked: false,
  selectedYear: null,
  selectedMonth: 1,
  allTransactions: null,
};

const SUGGESTIONS = [
  "Summarise the overall spend trend",
  "Which category has the highest risk?",
  "Who are the top 3 suppliers?",
  "What does the forecast say next quarter?",
  "Are there anomalies in spend data?",
  "How can we reduce procurement costs?",
];

const PIE_COLORS = ["#f97316", "#fb923c", "#fdba74", "#1d4ed8", "#3b82f6", "#93c5fd"];

function esc(val) {
  return String(val ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function fmtCurrency(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "N/A";
  if (v >= 1e7) return `Rs ${(v / 1e7).toFixed(2)} Cr`;
  if (v >= 1e5) return `Rs ${(v / 1e5).toFixed(2)}L`;
  if (v >= 1e3) return `Rs ${(v / 1e3).toFixed(1)}k`;
  return `Rs ${Math.round(v).toLocaleString("en-IN")}`;
}

async function apiJson(url, opts = {}) {
  const res = await fetch(url, opts);
  return await res.json();
}

// ── Mouse Follower & Card Spotlight ──────────────────────────────────────────
function initMouseFollower() {
  const glow = document.getElementById("cursor-glow");
  if (!glow) return;
  if (window.matchMedia("(hover: none), (prefers-reduced-motion: reduce)").matches) return;

  let mouseX = -999, mouseY = -999;
  let glowX = -999, glowY = -999;
  let visible = false;

  document.addEventListener("mousemove", (e) => {
    mouseX = e.clientX;
    mouseY = e.clientY;
    if (!visible) {
      glowX = mouseX; glowY = mouseY;
      glow.style.opacity = "1";
      visible = true;
    }

    // Per-card radial spotlight coordinates
    const card = e.target.closest(".spotlight-card");
    if (card) {
      const rect = card.getBoundingClientRect();
      card.style.setProperty("--mx", `${e.clientX - rect.left}px`);
      card.style.setProperty("--my", `${e.clientY - rect.top}px`);
    }
  });

  document.addEventListener("mouseleave", () => {
    visible = false;
    glow.style.opacity = "0";
  });

  function tick() {
    if (visible) {
      glowX += (mouseX - glowX) * 0.09;
      glowY += (mouseY - glowY) * 0.09;
      glow.style.transform = `translate3d(${glowX - 260}px, ${glowY - 260}px, 0)`;
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

// ── Tooltip ──────────────────────────────────────────────────────────────────
function showTooltip(evt, html) {
  const tt = document.getElementById("chart-tooltip");
  tt.innerHTML = html;
  tt.classList.remove("hidden");
  tt.style.left = `${Math.min(window.innerWidth - 200, evt.clientX + 14)}px`;
  tt.style.top = `${Math.max(10, evt.clientY - 34)}px`;
}

function hideTooltip() {
  document.getElementById("chart-tooltip").classList.add("hidden");
}

function attachHover(el, html) {
  el.style.cursor = "pointer";
  el.addEventListener("mouseenter", (e) => showTooltip(e, html));
  el.addEventListener("mousemove", (e) => showTooltip(e, html));
  el.addEventListener("mouseleave", hideTooltip);
}

// ── Loading / Transition Overlay ────────────────────────────────────────────
const LOADER_LABELS = {
  Welcome: "Loading ProcureAI workspace...",
  Dashboard: "Loading spend analytics & forecast...",
  Data: "Loading transactions & feature dataset...",
  "AI Agent": "Connecting procurement AI assistant...",
  Model: "Loading LightGBM benchmarks...",
};

function showLoader(label = "Loading...") {
  const loader = document.getElementById("page-loader");
  const status = document.getElementById("loader-status");
  if (status) status.textContent = label;
  if (loader) loader.classList.remove("is-hidden");
}

function hideLoader() {
  const loader = document.getElementById("page-loader");
  if (loader) loader.classList.add("is-hidden");
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// ── Navigation & Tabs ────────────────────────────────────────────────────────
async function setPage(page, withTransition = true) {
  if (withTransition) {
    showLoader(LOADER_LABELS[page] || `Opening ${page}...`);
  }

  state.page = page;
  document.querySelectorAll(".page").forEach((el) => {
    el.classList.toggle("active", el.id === `page-${page}`);
  });
  document.getElementById("sidebar").classList.toggle("hidden", page === "Welcome");
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.page === page);
  });

  const tasks = [];
  if (page === "Welcome") renderWelcome();
  if (page === "Dashboard") tasks.push(loadDashboard());
  if (page === "Data") tasks.push(loadDataPage());
  if (page === "Model") tasks.push(loadModelPage());

  if (withTransition) {
    tasks.push(sleep(380));
  }
  await Promise.all(tasks);
  hideLoader();
}

function setupTabs() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const group = btn.dataset.tabGroup;
      const tab = btn.dataset.tab;
      document
        .querySelectorAll(`.tab-btn[data-tab-group="${group}"]`)
        .forEach((b) => b.classList.toggle("active", b === btn));
      document
        .querySelectorAll(`.tab-panel[data-panel-group="${group}"]`)
        .forEach((p) => p.classList.toggle("active", p.dataset.panel === tab));
    });
  });
}

// ── Overview & Welcome ───────────────────────────────────────────────────────
async function refreshOverview() {
  const ov = await apiJson("/api/overview");
  state.overview = ov;

  const fcWrap = document.getElementById("forecast-controls");
  fcWrap.classList.toggle("hidden", !ov.has_forecast);
  if (ov.has_forecast) {
    const yrSel = document.getElementById("sel-year");
    const moSel = document.getElementById("sel-month");
    if (!state.selectedYear || !ov.years.includes(state.selectedYear)) {
      state.selectedYear = ov.default_year;
    }
    yrSel.innerHTML = ov.years
      .map((y) => `<option value="${y}" ${y === state.selectedYear ? "selected" : ""}>${y}</option>`)
      .join("");
    moSel.innerHTML = ov.months
      .map((m, idx) => `<option value="${idx + 1}" ${idx + 1 === state.selectedMonth ? "selected" : ""}>${m}</option>`)
      .join("");
  }

  const rangePill = document.getElementById("dash-range-pill");
  if (rangePill && ov.has_data) {
    rangePill.textContent = `${ov.data_source || "SQL"} · ${ov.date_range} · ${ov.total_orders.toLocaleString()} orders`;
  }
  const dbLabel = document.getElementById("db-status-label");
  if (dbLabel) {
    dbLabel.textContent = ov.db_connected ? "PostgreSQL · LightGBM" : "CSV · LightGBM";
  }
  renderWelcome();
}

function renderWelcome() {
  const ov = state.overview;
  if (!ov) return;
  const kpiWrap = document.getElementById("welcome-kpis");
  const emptyWrap = document.getElementById("welcome-empty");

  if (ov.has_data) {
    emptyWrap.classList.add("hidden");
    kpiWrap.classList.remove("hidden");
    kpiWrap.innerHTML = `
      <div class="welcome-card spotlight-card">
        <div class="welcome-val">${esc(ov.total_spend_fmt)}</div>
        <div class="welcome-lbl">Total spend</div>
      </div>
      <div class="welcome-card spotlight-card">
        <div class="welcome-val">${ov.real_months} mo</div>
        <div class="welcome-lbl">Real data</div>
      </div>
      <div class="welcome-card spotlight-card">
        <div class="welcome-val">${ov.total_orders.toLocaleString()}</div>
        <div class="welcome-lbl">Orders</div>
      </div>
    `;
  } else {
    kpiWrap.classList.add("hidden");
    emptyWrap.classList.remove("hidden");
  }
}

// ── Animated SVG Charts ──────────────────────────────────────────────────────
function svgEl(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  return el;
}

function renderSpendTrendChart(container, trend) {
  container.innerHTML = "";
  if (!trend || !trend.points || trend.points.length === 0) {
    container.innerHTML = '<div class="muted-caption">No forecast time-series data available.</div>';
    return;
  }

  const pts = [...trend.points];
  const allPoints = trend.forecast_point
    ? [...pts, { ...trend.forecast_point, label: trend.forecast_point.date.slice(0, 7), is_forecast: true }]
    : pts;

  const W = 900, H = 370;
  const pad = { l: 78, r: 28, t: 28, b: 48 };
  const pw = W - pad.l - pad.r;
  const ph = H - pad.t - pad.b;

  const times = allPoints.map((p) => new Date(p.date).getTime());
  const vals = allPoints.map((p) => p.value);
  const minT = Math.min(...times), maxT = Math.max(...times);
  const maxV = Math.max(...vals, 1) * 1.12;
  const xOf = (t) => pad.l + (maxT === minT ? pw / 2 : ((t - minT) / (maxT - minT)) * pw);
  const yOf = (v) => pad.t + ph - (v / maxV) * ph;

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}` });

  // Gradient fill under spend line
  const defs = svgEl("defs");
  const grad = svgEl("linearGradient", { id: "spendAreaGrad", x1: "0", y1: "0", x2: "0", y2: "1" });
  grad.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#f97316", "stop-opacity": "0.26" }));
  grad.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#f97316", "stop-opacity": "0.0" }));
  defs.appendChild(grad);
  svg.appendChild(defs);

  // Horizontal grid + Y labels
  for (let i = 0; i <= 4; i++) {
    const val = (maxV / 4) * i;
    const y = yOf(val);
    svg.appendChild(svgEl("line", { x1: pad.l, x2: W - pad.r, y1: y, y2: y, stroke: "rgba(255,255,255,0.06)", "stroke-width": 1 }));
    const lbl = svgEl("text", { x: pad.l - 10, y: y + 4, fill: "#8b92a5", "font-size": 11, "text-anchor": "end" });
    lbl.textContent = fmtCurrency(val);
    svg.appendChild(lbl);
  }

  // X labels
  const step = Math.max(1, Math.floor(pts.length / 6));
  pts.forEach((p, idx) => {
    if (idx % step === 0 || idx === pts.length - 1) {
      const x = xOf(new Date(p.date).getTime());
      const lbl = svgEl("text", { x, y: H - 16, fill: "#8b92a5", "font-size": 11, "text-anchor": "middle" });
      lbl.textContent = p.label;
      svg.appendChild(lbl);
    }
  });

  // Area fill
  const firstX = xOf(new Date(pts[0].date).getTime());
  const lastX = xOf(new Date(pts[pts.length - 1].date).getTime());
  const baseLineY = pad.t + ph;
  const lineSegs = pts
    .map((p, i) => `${i === 0 ? "M" : "L"} ${xOf(new Date(p.date).getTime()).toFixed(1)} ${yOf(p.value).toFixed(1)}`)
    .join(" ");
  const areaD = `${lineSegs} L ${lastX.toFixed(1)} ${baseLineY} L ${firstX.toFixed(1)} ${baseLineY} Z`;
  svg.appendChild(svgEl("path", { d: areaD, fill: "url(#spendAreaGrad)" }));

  // Train/test split line
  if (trend.train_end) {
    const tx = xOf(new Date(trend.train_end).getTime());
    svg.appendChild(svgEl("line", {
      x1: tx, x2: tx, y1: pad.t, y2: baseLineY,
      stroke: "#ef4444", "stroke-width": 1.5, "stroke-dasharray": "5,5",
    }));
    const tlbl = svgEl("text", { x: tx + 6, y: pad.t + 14, fill: "#ef4444", "font-size": 11 });
    tlbl.textContent = "Train / test";
    svg.appendChild(tlbl);
  }

  // Animated main trend line
  svg.appendChild(svgEl("path", {
    d: lineSegs, fill: "none", stroke: "#d1d5db", "stroke-width": 2.2, class: "anim-line",
  }));

  // Dots
  pts.forEach((p, idx) => {
    const cx = xOf(new Date(p.date).getTime());
    const cy = yOf(p.value);
    const dot = svgEl("circle", {
      cx, cy, r: p.is_real ? 4.5 : 5.5,
      fill: p.is_real ? "#f3f4f6" : "#f97316",
      stroke: "#13161e", "stroke-width": 1.5,
      class: "anim-dot",
      style: `animation-delay: ${Math.min(0.7, idx * 0.04)}s`,
    });
    attachHover(dot, `<b>${esc(p.label)}</b><br/>${fmtCurrency(p.value)} · ${p.is_real ? "Real" : "Imputed"}`);
    svg.appendChild(dot);
  });

  // Forecast target marker
  if (trend.forecast_point) {
    const fp = trend.forecast_point;
    const fx = xOf(new Date(fp.date).getTime());
    const fy = yOf(fp.value);
    svg.appendChild(svgEl("circle", { cx: fx, cy: fy, r: 13, fill: "rgba(249,115,22,0.2)" }));
    const star = svgEl("circle", { cx: fx, cy: fy, r: 7.5, fill: "#f97316", stroke: "#fff", "stroke-width": 2 });
    attachHover(star, `<b>Forecast (${esc(fp.date.slice(0, 7))})</b><br/>${fmtCurrency(fp.value)}`);
    svg.appendChild(star);
  }

  container.appendChild(svg);
}

function renderHorizontalBars(container, items, labelKey, valKey, formatVal = fmtCurrency) {
  container.innerHTML = "";
  if (!items || items.length === 0) {
    container.innerHTML = '<div class="muted-caption">No data available.</div>';
    return;
  }
  const rowH = 29;
  const W = 540;
  const pad = { l: 155, r: 76, t: 10, b: 14 };
  const H = Math.max(220, items.length * rowH + pad.t + pad.b);
  const pw = W - pad.l - pad.r;
  const maxV = Math.max(...items.map((d) => d[valKey]), 1);

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}` });
  const ordered = [...items].reverse();

  ordered.forEach((item, idx) => {
    const y = pad.t + idx * rowH;
    const barW = Math.max(3, (item[valKey] / maxV) * pw);
    const name = String(item[labelKey]);
    const shortName = name.length > 20 ? name.slice(0, 19) + "…" : name;

    const lbl = svgEl("text", { x: pad.l - 10, y: y + 17, fill: "#cfd5e2", "font-size": 11, "text-anchor": "end" });
    lbl.textContent = shortName;
    svg.appendChild(lbl);

    svg.appendChild(svgEl("rect", {
      x: pad.l, y: y + 5, width: pw, height: 17, rx: 4, fill: "rgba(255,255,255,0.03)",
    }));

    const rect = svgEl("rect", {
      x: pad.l, y: y + 5, width: barW, height: 17, rx: 4, fill: "#f97316",
      class: "anim-bar-h",
      style: `animation-delay: ${idx * 0.03}s`,
    });
    attachHover(rect, `<b>${esc(name)}</b><br/>${formatVal(item[valKey])}`);
    svg.appendChild(rect);

    const valTxt = svgEl("text", { x: pad.l + barW + 8, y: y + 17, fill: "#9ca3af", "font-size": 10.5 });
    valTxt.textContent = formatVal(item[valKey]);
    svg.appendChild(valTxt);
  });

  container.appendChild(svg);
}

function renderVerticalBars(container, items, labelKey, valKey, colorFn, formatVal = fmtCurrency) {
  container.innerHTML = "";
  if (!items || items.length === 0) {
    container.innerHTML = '<div class="muted-caption">No data available.</div>';
    return;
  }
  const W = 680, H = 310;
  const pad = { l: 74, r: 24, t: 28, b: 42 };
  const pw = W - pad.l - pad.r;
  const ph = H - pad.t - pad.b;
  const maxV = Math.max(...items.map((d) => d[valKey]), 1) * 1.14;
  const slot = pw / items.length;
  const barW = Math.min(72, slot * 0.54);

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}` });
  for (let i = 0; i <= 4; i++) {
    const val = (maxV / 4) * i;
    const y = pad.t + ph - (val / maxV) * ph;
    svg.appendChild(svgEl("line", { x1: pad.l, x2: W - pad.r, y1: y, y2: y, stroke: "rgba(255,255,255,0.06)", "stroke-width": 1 }));
    const lbl = svgEl("text", { x: pad.l - 10, y: y + 4, fill: "#8b92a5", "font-size": 11, "text-anchor": "end" });
    lbl.textContent = formatVal(val);
    svg.appendChild(lbl);
  }

  items.forEach((item, idx) => {
    const h = (item[valKey] / maxV) * ph;
    const x = pad.l + idx * slot + (slot - barW) / 2;
    const y = pad.t + ph - h;
    const rect = svgEl("rect", {
      x, y, width: barW, height: h, rx: 5, fill: colorFn(item, idx),
      class: "anim-bar-v",
      style: `animation-delay: ${idx * 0.06}s`,
    });
    attachHover(rect, `<b>${esc(item[labelKey])}</b><br/>${formatVal(item[valKey])}`);
    svg.appendChild(rect);

    const topLbl = svgEl("text", { x: x + barW / 2, y: y - 7, fill: "#d1d5db", "font-size": 11, "text-anchor": "middle" });
    topLbl.textContent = formatVal(item[valKey]);
    svg.appendChild(topLbl);

    const xLbl = svgEl("text", { x: x + barW / 2, y: H - 16, fill: "#a1a9bb", "font-size": 11.5, "text-anchor": "middle" });
    xLbl.textContent = String(item[labelKey]);
    svg.appendChild(xLbl);
  });

  container.appendChild(svg);
}

function renderDonutChart(container, items) {
  container.innerHTML = "";
  if (!items || items.length === 0) {
    container.innerHTML = '<div class="muted-caption">No category data available.</div>';
    return;
  }
  const total = items.reduce((acc, d) => acc + d.total_spend, 0) || 1;
  const W = 520, H = 300;
  const cx = 148, cy = 150, r = 96, rIn = 52;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}` });

  let angle = -Math.PI / 2;
  items.forEach((item, idx) => {
    const slice = (item.total_spend / total) * Math.PI * 2;
    const a1 = angle;
    const a2 = angle + slice;
    angle = a2;
    const large = slice > Math.PI ? 1 : 0;

    const x1 = cx + r * Math.cos(a1), y1 = cy + r * Math.sin(a1);
    const x2 = cx + r * Math.cos(a2), y2 = cy + r * Math.sin(a2);
    const xi1 = cx + rIn * Math.cos(a2), yi1 = cy + rIn * Math.sin(a2);
    const xi2 = cx + rIn * Math.cos(a1), yi2 = cy + rIn * Math.sin(a1);

    const d = [
      `M ${x1} ${y1}`,
      `A ${r} ${r} 0 ${large} 1 ${x2} ${y2}`,
      `L ${xi1} ${yi1}`,
      `A ${rIn} ${rIn} 0 ${large} 0 ${xi2} ${yi2}`,
      "Z",
    ].join(" ");
    const color = PIE_COLORS[idx % PIE_COLORS.length];
    const path = svgEl("path", { d, fill: color, stroke: "#13161e", "stroke-width": 2.2 });
    const pct = ((item.total_spend / total) * 100).toFixed(1);
    attachHover(path, `<b>${esc(item.category)}</b><br/>${fmtCurrency(item.total_spend)} (${pct}%)`);
    svg.appendChild(path);

    const ly = 44 + idx * 28;
    svg.appendChild(svgEl("rect", { x: 282, y: ly - 10, width: 12, height: 12, rx: 3, fill: color }));
    const ltxt = svgEl("text", { x: 302, y: ly, fill: "#cfd5e2", "font-size": 12 });
    ltxt.textContent = `${item.category} (${pct}%)`;
    svg.appendChild(ltxt);
  });

  // Center total label
  const cTop = svgEl("text", { x: cx, y: cy - 4, fill: "#8b92a5", "font-size": 10.5, "text-anchor": "middle" });
  cTop.textContent = "TOTAL";
  svg.appendChild(cTop);
  const cVal = svgEl("text", { x: cx, y: cy + 14, fill: "#fff", "font-size": 13.5, "font-weight": 700, "text-anchor": "middle" });
  cVal.textContent = fmtCurrency(total);
  svg.appendChild(cVal);

  container.appendChild(svg);
}

// ── Dashboard Page ───────────────────────────────────────────────────────────
async function loadDashboard() {
  const q = new URLSearchParams({
    year: String(state.selectedYear || new Date().getFullYear() + 1),
    month: String(state.selectedMonth || 1),
    predict: state.predictClicked ? "1" : "0",
  });
  const data = await apiJson(`/api/dashboard?${q}`);
  const emptyEl = document.getElementById("dash-empty");
  const bodyEl = document.getElementById("dash-body");

  if (!data.has_data) {
    emptyEl.classList.remove("hidden");
    bodyEl.classList.add("hidden");
    return;
  }
  emptyEl.classList.add("hidden");
  bodyEl.classList.remove("hidden");

  const k = data.kpis;
  const badge = k.pct_chg < 0 ? "badge-red" : "badge-green";
  const arrow = k.pct_chg < 0 ? "↓" : "↑";

  document.getElementById("dash-kpis").innerHTML = `
    <div class="kpi-blk spotlight-card">
      <div class="kpi-lbl">Total real spend</div>
      <div class="kpi-val">${esc(k.total_spend_fmt)}</div>
    </div>
    <div class="kpi-blk spotlight-card">
      <div class="kpi-lbl">Avg monthly spend</div>
      <div class="kpi-val">${esc(k.avg_monthly_fmt)}</div>
      <span class="badge ${badge}">${arrow} ${Math.abs(k.pct_chg).toFixed(1)}%</span>
    </div>
    <div class="kpi-blk spotlight-card">
      <div class="kpi-lbl">Total orders</div>
      <div class="kpi-val">${k.total_orders.toLocaleString()}</div>
    </div>
    <div class="kpi-blk spotlight-card">
      <div class="kpi-lbl">Real / total months</div>
      <div class="kpi-val">${k.real_months} / 60</div>
    </div>
  `;

  renderSpendTrendChart(document.getElementById("chart-spend-trend"), data.spend_trend);
  renderHorizontalBars(document.getElementById("chart-suppliers"), data.top_suppliers, "supplier", "total_spend");
  renderDonutChart(document.getElementById("chart-categories"), data.categories);
  renderVerticalBars(
    document.getElementById("chart-yearly"),
    data.yearly,
    "year",
    "total_spend",
    () => "#f97316"
  );

  const fcEl = document.getElementById("forecast-cards");
  if (data.forecast) {
    const f = data.forecast;
    const fBadge = f.diff_pct < 0 ? "badge-red" : "badge-green";
    const fArrow = f.diff_pct < 0 ? "↓" : "↑";
    fcEl.innerHTML = `
      <div class="fc-card spotlight-card">
        <div class="fc-month">${esc(f.month_name.toUpperCase())} ${f.year}</div>
        <div class="fc-amount">${esc(f.pred_fmt)}</div>
        <div class="fc-sub">${esc(f.pred_exact)}</div>
      </div>
      <div class="fc-card spotlight-card">
        <div class="fc-lbl">vs historical avg</div>
        <div class="fc-val">${esc(f.hist_avg_fmt)}</div>
        <span class="badge ${fBadge}">${fArrow} ${Math.abs(f.diff_pct).toFixed(1)}%</span>
        <div class="fc-sm">3-month rolling<br><b>${esc(f.rolling_3m_fmt)}</b></div>
      </div>
      <div class="fc-card spotlight-card">
        <div class="fc-lbl">Last month actual</div>
        <div class="fc-val">${esc(f.last_month_fmt)}</div>
        <div class="fc-sm">Quarter<br><b style="font-size:1.1rem">Q${f.quarter}</b></div>
      </div>
    `;
  } else {
    fcEl.innerHTML = '<div class="alert alert-info">Run <code>python train_model.py</code> to enable live forecasting.</div>';
  }

  const anom = data.anomalies;
  if (anom) {
    document.getElementById("anomaly-kpis").innerHTML = `
      <div class="welcome-card spotlight-card">
        <div class="welcome-val">${anom.count}</div>
        <div class="welcome-lbl">Flagged orders</div>
      </div>
      <div class="welcome-card spotlight-card">
        <div class="welcome-val">${anom.pct}%</div>
        <div class="welcome-lbl">Anomaly rate</div>
      </div>
      <div class="welcome-card spotlight-card">
        <div class="welcome-val">${esc(anom.total_flagged_spend_fmt)}</div>
        <div class="welcome-lbl">Flagged spend</div>
      </div>
    `;
    renderTable(
      document.getElementById("anomaly-table-wrap"),
      ["ID", "Date", "Item", "Category", "Supplier", "Spend", "Signal"],
      anom.top.map((a) => ({
        ID: a.id,
        Date: a.date,
        Item: a.item,
        Category: a.category,
        Supplier: a.supplier,
        Spend: a.total_spend_fmt,
        Signal: a.reason,
      }))
    );
  }
}

// ── Data Page ────────────────────────────────────────────────────────────────
function renderTable(container, columns, records) {
  if (!records || records.length === 0) {
    container.innerHTML = '<div class="muted-caption" style="padding: 16px;">No rows match the current filter.</div>';
    return;
  }
  const head = columns.map((c) => `<th>${esc(c)}</th>`).join("");
  const rows = records
    .map((r) => `<tr>${columns.map((c) => `<td>${esc(r[c])}</td>`).join("")}</tr>`)
    .join("");
  container.innerHTML = `<table class="data-table"><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table>`;
}

function applyTransactionSearch() {
  const data = state.allTransactions;
  if (!data || !data.has_data) return;
  const term = (document.getElementById("filter-search").value || "").trim().toLowerCase();
  const filtered = term
    ? data.records.filter((r) =>
        Object.values(r).some((v) => String(v ?? "").toLowerCase().includes(term))
      )
    : data.records;

  const total = filtered.reduce((acc, r) => acc + (Number(r.Total_Spend) || 0), 0);
  const avg = filtered.length ? total / filtered.length : 0;

  document.getElementById("tx-metrics").innerHTML = `
    <div class="welcome-card spotlight-card"><div class="welcome-val">${filtered.length.toLocaleString()}</div><div class="welcome-lbl">Rows</div></div>
    <div class="welcome-card spotlight-card"><div class="welcome-val">${esc(fmtCurrency(total))}</div><div class="welcome-lbl">Total Spend</div></div>
    <div class="welcome-card spotlight-card"><div class="welcome-val">${esc(filtered.length ? fmtCurrency(avg) : "Rs 0")}</div><div class="welcome-lbl">Avg Order</div></div>
  `;
  renderTable(document.getElementById("tx-table-wrap"), data.columns, filtered);
}

async function loadTransactions() {
  const cat = document.getElementById("filter-cat").value || "All";
  const sup = document.getElementById("filter-sup").value || "All";
  const q = new URLSearchParams({ category: cat, supplier: sup });
  const data = await apiJson(`/api/data/transactions?${q}`);
  state.allTransactions = data;

  if (!data.has_data) {
    document.getElementById("data-empty").classList.remove("hidden");
    document.getElementById("data-body").classList.add("hidden");
    return;
  }
  document.getElementById("data-empty").classList.add("hidden");
  document.getElementById("data-body").classList.remove("hidden");

  const catSel = document.getElementById("filter-cat");
  const supSel = document.getElementById("filter-sup");
  catSel.innerHTML = data.categories.map((c) => `<option value="${esc(c)}" ${c === cat ? "selected" : ""}>${esc(c)}</option>`).join("");
  supSel.innerHTML = data.suppliers.map((s) => `<option value="${esc(s)}" ${s === sup ? "selected" : ""}>${esc(s)}</option>`).join("");

  document.getElementById("btn-dl-tx").href = `/api/data/transactions/download?${q}`;
  applyTransactionSearch();
}

async function loadForecastTable() {
  const data = await apiJson("/api/data/forecast");
  if (!data.has_data) {
    document.getElementById("fc-caption").textContent = "No forecast dataset found.";
    document.getElementById("fc-table-wrap").innerHTML = "";
    return;
  }
  document.getElementById("fc-caption").textContent = `${data.rows_count.toLocaleString()} daily rows · ${data.cols_count} feature columns`;
  renderTable(document.getElementById("fc-table-wrap"), data.columns, data.records);
}

async function loadDataPage() {
  await Promise.all([loadTransactions(), loadForecastTable()]);
}

// ── AI Agent & Left Floating Chatbot ────────────────────────────────────────
function renderSuggestions() {
  const wrap = document.getElementById("ai-suggestions");
  wrap.innerHTML = SUGGESTIONS.map((s, i) => `<button class="btn-secondary" data-sug="${i}">${esc(s)}</button>`).join("");
  wrap.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => sendChat(SUGGESTIONS[Number(btn.dataset.sug)]));
  });

  const leftSugs = document.getElementById("left-chat-sugs");
  if (leftSugs) {
    leftSugs.innerHTML = SUGGESTIONS.slice(0, 3)
      .map((s, i) => `<button type="button" class="left-sug-chip" data-sug="${i}">${esc(s)}</button>`)
      .join("");
    leftSugs.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => sendChat(SUGGESTIONS[Number(btn.dataset.sug)]));
    });
  }
}

function buildChatHtml(isTyping, emptyText) {
  if (state.chatHistory.length === 0 && !isTyping) {
    return `<div class="chat-empty-hint">${esc(emptyText)}</div>`;
  }
  let html = state.chatHistory
    .map((m) =>
      m.role === "user"
        ? `<div class="chat-user"><b>You:</b> ${esc(m.content)}</div>`
        : `<div class="chat-bot"><b>ProcureAI:</b> ${esc(m.content)}</div>`
    )
    .join("");
  if (isTyping) {
    html += `<div class="chat-bot"><b>ProcureAI:</b> <span class="typing-dots"><span></span><span></span><span></span></span></div>`;
  }
  return html;
}

function renderChatHistory(isTyping = false) {
  const box = document.getElementById("chat-messages");
  if (box) {
    box.innerHTML = buildChatHtml(
      isTyping,
      "Select a prompt above or ask any question about spend, suppliers, or risks."
    );
    box.scrollTop = box.scrollHeight;
  }

  const leftBox = document.getElementById("left-chat-messages");
  if (leftBox) {
    leftBox.innerHTML = buildChatHtml(isTyping, "Hi! Ask me anything about your procurement data.");
    leftBox.scrollTop = leftBox.scrollHeight;
  }
}

async function sendChat(text) {
  const content = text.trim();
  if (!content) return;
  state.chatHistory.push({ role: "user", content });
  renderChatHistory(true);

  const sendBtn = document.getElementById("chat-send");
  const leftSendBtn = document.getElementById("left-chat-send");
  if (sendBtn) {
    sendBtn.disabled = true;
    sendBtn.textContent = "Thinking...";
  }
  if (leftSendBtn) {
    leftSendBtn.disabled = true;
    leftSendBtn.textContent = "...";
  }
  try {
    const res = await apiJson("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: state.chatHistory }),
    });
    state.chatHistory.push({ role: "assistant", content: res.reply || res.error || "No response" });
  } catch (err) {
    state.chatHistory.push({ role: "assistant", content: `Error: ${err.message}` });
  } finally {
    if (sendBtn) {
      sendBtn.disabled = false;
      sendBtn.textContent = "Send";
    }
    if (leftSendBtn) {
      leftSendBtn.disabled = false;
      leftSendBtn.textContent = "Send";
    }
    renderChatHistory(false);
  }
}

function toggleLeftChat(forceOpen = null) {
  const panel = document.getElementById("left-chat-panel");
  const toggle = document.getElementById("left-chat-toggle");
  if (!panel || !toggle) return;
  const shouldOpen = forceOpen !== null ? forceOpen : panel.classList.contains("hidden");
  panel.classList.toggle("hidden", !shouldOpen);
  toggle.setAttribute("aria-expanded", String(shouldOpen));
  if (shouldOpen) {
    renderChatHistory(false);
    const inp = document.getElementById("left-chat-input");
    if (inp) setTimeout(() => inp.focus(), 60);
  }
}

// ── Model Page ───────────────────────────────────────────────────────────────
async function loadModelPage() {
  const data = await apiJson("/api/model");
  const emptyEl = document.getElementById("model-empty");
  const bodyEl = document.getElementById("model-body");

  if (!data.has_comparison && !data.has_model) {
    emptyEl.classList.remove("hidden");
    bodyEl.classList.add("hidden");
    return;
  }
  emptyEl.classList.add("hidden");
  bodyEl.classList.remove("hidden");

  if (data.has_comparison) {
    renderVerticalBars(
      document.getElementById("chart-model-comp"),
      data.comparison,
      "model",
      "mae",
      (_item, idx) => (idx === 0 ? "#f97316" : "#4b5563"),
      (v) => Math.round(v).toLocaleString("en-IN")
    );
    renderTable(
      document.getElementById("model-comp-table"),
      ["Model", "MAE", "RMSE", "R2"],
      data.comparison.map((c) => ({
        Model: c.model,
        MAE: c.mae.toFixed(2),
        RMSE: c.rmse !== null && c.rmse !== undefined ? c.rmse.toFixed(2) : "—",
        R2: c.r2 !== null && c.r2 !== undefined ? c.r2.toFixed(3) : "—",
      }))
    );
    const bestEl = document.getElementById("model-best-banner");
    if (data.best) {
      bestEl.classList.remove("hidden");
      const rmseTxt = data.best.rmse !== null && data.best.rmse !== undefined ? ` · RMSE = ${data.best.rmse.toLocaleString("en-IN", { maximumFractionDigits: 2 })}` : "";
      const r2Txt = data.best.r2 !== null && data.best.r2 !== undefined ? ` · R² = ${data.best.r2.toFixed(3)}` : "";
      bestEl.textContent = `Best: ${data.best.model} — MAE = ${data.best.mae.toLocaleString("en-IN", { maximumFractionDigits: 2 })}${rmseTxt}${r2Txt}`;
    }
  }

  if (data.has_model) {
    renderHorizontalBars(
      document.getElementById("chart-feat-imp"),
      data.feature_importance,
      "feature",
      "importance",
      (v) => String(Math.round(v))
    );
  }
}

// ── Init ─────────────────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", async () => {
  initMouseFollower();
  setupTabs();
  renderSuggestions();

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => setPage(btn.dataset.page));
  });
  document.getElementById("brand-home").addEventListener("click", () => setPage("Welcome"));
  document.getElementById("btn-launch").addEventListener("click", () => setPage("Dashboard"));

  document.getElementById("sel-year").addEventListener("change", (e) => {
    state.selectedYear = Number(e.target.value);
    if (state.page === "Dashboard") loadDashboard();
  });
  document.getElementById("sel-month").addEventListener("change", (e) => {
    state.selectedMonth = Number(e.target.value);
    if (state.page === "Dashboard") loadDashboard();
  });
  document.getElementById("btn-run-prediction").addEventListener("click", () => {
    state.predictClicked = true;
    setPage("Dashboard");
  });

  document.getElementById("filter-cat").addEventListener("change", loadTransactions);
  document.getElementById("filter-sup").addEventListener("change", loadTransactions);
  document.getElementById("filter-search").addEventListener("input", applyTransactionSearch);

  document.getElementById("btn-clear-chat").addEventListener("click", () => {
    state.chatHistory = [];
    renderChatHistory(false);
  });

  document.getElementById("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = document.getElementById("chat-input");
    const val = inp.value;
    inp.value = "";
    sendChat(val);
  });

  // Left-side floating chatbot controls
  document.getElementById("left-chat-toggle").addEventListener("click", () => toggleLeftChat());
  document.getElementById("left-chat-close").addEventListener("click", () => toggleLeftChat(false));
  document.getElementById("left-chat-clear").addEventListener("click", () => {
    state.chatHistory = [];
    renderChatHistory(false);
  });
  document.getElementById("left-chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = document.getElementById("left-chat-input");
    const val = inp.value;
    inp.value = "";
    sendChat(val);
  });

  renderChatHistory(false);
  await refreshOverview();
  await setPage("Welcome", false);
});
