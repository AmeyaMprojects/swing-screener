/* ──────────────────────────────────────────────────────────────
   SwingScanner — Dashboard Logic
   ────────────────────────────────────────────────────────────── */

let allCandidates = [];
let currentCurrency = "₹";
let currentMarket = "nifty_500";
let currentSort = { key: "score", ascending: false };

// ── Helpers ──
function formatTime(utcIso) {
    const d = new Date(utcIso);
    return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", hour12: true });
}

// ── Auto-load cached results on page load ──
document.addEventListener("DOMContentLoaded", loadCachedResults);

async function loadCachedResults() {
    const scopeSelect = document.getElementById("scanScope");
    const market = scopeSelect.value;

    try {
        const response = await fetch(`/api/results?market=${market}`);
        if (!response.ok) return;
        const data = await response.json();

        if (data.cached && data.candidates) {
            displayData(data);
            const statusText = document.getElementById("statusText");
            statusText.textContent = `${data.count} candidates · scanned at ${formatTime(data.scanned_at)}`;
        }
    } catch {
        // Silently fail — user can click Scan Now manually
    }
}

// ── Scan ──
async function startScan() {
    const btn = document.getElementById("btnScan");
    const loading = document.getElementById("loadingSection");
    const empty = document.getElementById("emptyState");
    const results = document.getElementById("resultsSection");
    const statsBar = document.getElementById("statsBar");
    const pulse = document.querySelector(".pulse");
    const statusText = document.getElementById("statusText");
    const scopeSelect = document.getElementById("scanScope");
    const market = scopeSelect.value;

    btn.disabled = true;
    scopeSelect.disabled = true;
    btn.innerHTML = '<svg class="btn-icon icon spin"><use href="#icon-refresh"></use></svg><span>Scanning...</span>';
    loading.style.display = "flex";
    empty.style.display = "none";
    results.style.display = "none";
    statsBar.style.display = "none";
    pulse.classList.add("scanning");
    statusText.textContent = `Scanning ${market.replace("_", " ")} stocks...`;

    try {
        let response = await fetch(`/api/scan?market=${market}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        let data = await response.json();

        // Full-universe scans run in the background (serverless request limits) —
        // poll /api/results until the real payload (with candidates) shows up.
        if (data.status === "running") {
            data = await pollForResults(market, statusText);
        }

        displayData(data);

        if (data.cached) {
            statusText.textContent = `${data.count} candidates · scanned at ${formatTime(data.scanned_at)}`;
        } else {
            statusText.textContent = `${data.count} candidates found · scanned at ${formatTime(data.scanned_at)}`;
        }
        pulse.classList.remove("scanning");
    } catch (err) {
        console.error("Scan failed:", err);
        statusText.textContent = "Scan failed";
        pulse.classList.remove("scanning");
        empty.style.display = "flex";
        empty.querySelector("h2").textContent = "Scan Failed";
        empty.querySelector("p").innerHTML =
            `<span style="color:var(--color-danger)">Error: ${err.message}</span><br>Check that the server is running.`;
    } finally {
        loading.style.display = "none";
        btn.disabled = false;
        scopeSelect.disabled = false;
        btn.innerHTML = '<svg class="btn-icon icon"><use href="#icon-search"></use></svg><span>Scan Now</span>';
    }
}

// ── Poll /api/results until a background scan (triggered on serverless
//    deployments for full-universe scopes) finishes ──
async function pollForResults(market, statusText) {
    const POLL_INTERVAL_MS = 4000;
    const MAX_WAIT_MS = 10 * 60 * 1000; // 10 min ceiling
    const startedAt = Date.now();

    while (Date.now() - startedAt < MAX_WAIT_MS) {
        const elapsedSec = Math.round((Date.now() - startedAt) / 1000);
        statusText.textContent = `Scanning ${market.replace("_", " ")} stocks... (${elapsedSec}s)`;

        await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));

        const response = await fetch(`/api/results?market=${market}`);
        if (!response.ok) continue;
        const data = await response.json();
        if (data.cached && data.candidates) return data;
    }

    throw new Error("Scan timed out — please try again");
}

// ── Display Data (shared by auto-load and scan) ──
function displayData(data) {
    const statsBar = document.getElementById("statsBar");
    const results = document.getElementById("resultsSection");
    const empty = document.getElementById("emptyState");

    allCandidates = data.candidates || [];
    currentCurrency = data.currency || "₹";
    currentMarket = data.market || currentMarket;

    // Update table headers with currency
    document.querySelector(".col-price").textContent = `CMP (${currentCurrency}) ↕`;
    document.querySelector(".col-entry").textContent = `Entry (${currentCurrency})`;
    document.querySelector(".col-sl").textContent = `Stop Loss (${currentCurrency})`;
    document.querySelector(".col-target").textContent = `Target (${currentCurrency})`;

    // Update stats
    document.getElementById("statCandidates").textContent = data.count || 0;
    document.getElementById("statScanned").textContent = data.stats?.scanned || 0;
    document.getElementById("statFiltered").textContent = data.stats?.filtered || 0;

    if (allCandidates.length > 0) {
        const avgScore =
            allCandidates.reduce((s, c) => s + c.score, 0) / allCandidates.length;
        document.getElementById("statAvgScore").textContent = avgScore.toFixed(1);
    } else {
        document.getElementById("statAvgScore").textContent = "—";
    }

    // Populate industry filter
    populateIndustryFilter();

    // Render
    renderResults(allCandidates);

    statsBar.style.display = "grid";
    empty.style.display = "none";
    results.style.display = "block";
}

// ── Render Results ──
function renderResults(candidates) {
    const tbody = document.getElementById("resultsBody");
    tbody.innerHTML = "";

    if (candidates.length === 0) {
        tbody.innerHTML = `
            <tr>
                <td colspan="14" style="text-align:center;padding:40px;color:var(--color-muted)">
                    No candidates match your filters.
                </td>
            </tr>`;
        return;
    }

    candidates.forEach((c, idx) => {
        const tr = document.createElement("tr");
        tr.classList.add("fade-in");
        tr.style.animationDelay = `${idx * 30}ms`;
        tr.dataset.symbol = c.symbol;

        const scoreClass =
            c.score >= 70 ? "score-high" : c.score >= 50 ? "score-mid" : "score-low";

        const rsiClass =
            c.latest.rsi <= 50
                ? "rsi-cool"
                : c.latest.rsi <= 65
                    ? "rsi-warm"
                    : "rsi-hot";

        const signalNames = {
            ema_aligned: { icon: "icon-trending-up", label: "EMA" },
            rsi_recovery: { icon: "icon-bar-chart", label: "RSI" },
            macd_crossover: { icon: "icon-shuffle", label: "MACD" },
            support_bounce: { icon: "icon-refresh", label: "SUP" },
            volume_surge: { icon: "icon-volume", label: "VOL" },
        };

        let signalHTML = '<div class="signal-pills">';
        for (const [key, meta] of Object.entries(signalNames)) {
            const active = c.signals[key];
            signalHTML += `<span class="signal-pill ${active ? "" : "inactive"}"><svg class="icon"><use href="#${meta.icon}"></use></svg> ${meta.label}</span>`;
        }
        signalHTML += "</div>";

        // Canvas ID for sparkline
        const canvasId = `spark-${c.symbol}`;

        tr.innerHTML = `
            <td class="col-rank" style="text-align:center;color:var(--color-muted)">${idx + 1}</td>
            <td class="col-symbol"><span class="cell-symbol">${c.symbol}</span></td>
            <td class="col-company"><span class="cell-company">${c.company}</span></td>
            <td class="col-industry"><span class="cell-industry">${c.industry}</span></td>
            <td class="col-chart"><canvas id="${canvasId}" class="sparkline-canvas" width="110" height="36"></canvas></td>
            <td class="col-score" style="text-align:center"><span class="score-badge ${scoreClass}" onclick="toggleBreakdown('${c.symbol}')" title="Click to see score breakdown">${c.score}</span></td>
            <td class="col-price" style="text-align:right"><span class="cell-price">${currentCurrency}${c.latest.close.toFixed(2)}</span></td>
            <td class="col-entry" style="text-align:right"><span class="cell-entry">${currentCurrency}${c.levels.entry.toFixed(2)}</span></td>
            <td class="col-sl" style="text-align:right"><span class="cell-sl">${currentCurrency}${c.levels.stop_loss.toFixed(2)}</span></td>
            <td class="col-target" style="text-align:right"><span class="cell-target">${currentCurrency}${c.levels.primary_target.toFixed(2)}</span></td>
            <td class="col-rr" style="text-align:center"><span class="cell-rr">${c.levels.risk_reward.toFixed(1)}</span></td>
            <td class="col-signals">${signalHTML}</td>
            <td class="col-rsi" style="text-align:center"><span class="rsi-value ${rsiClass}">${c.latest.rsi ? c.latest.rsi.toFixed(0) : "—"}</span></td>
            <td class="col-log" style="text-align:center">
                <button class="btn-log" onclick="openLogTradeDialog('${c.symbol}')" title="Log this trade">
                    <svg class="icon"><use href="#icon-plus"></use></svg>
                </button>
            </td>
        `;

        tbody.appendChild(tr);

        // Draw sparkline after DOM insert
        requestAnimationFrame(() => drawSparkline(canvasId, c.sparkline));
    });
}

// ── Score Breakdown Toggle ──
function toggleBreakdown(symbol) {
    const existingRow = document.getElementById(`breakdown-${symbol}`);
    if (existingRow) {
        existingRow.remove();
        return;
    }

    // Close any other open breakdown
    document.querySelectorAll(".breakdown-row").forEach((r) => r.remove());

    const candidate = allCandidates.find((c) => c.symbol === symbol);
    if (!candidate || !candidate.score_breakdown) return;

    const dataRow = document.querySelector(`tr[data-symbol="${symbol}"]`);
    if (!dataRow) return;

    const breakdownTr = document.createElement("tr");
    breakdownTr.id = `breakdown-${symbol}`;
    breakdownTr.classList.add("breakdown-row");

    let factorsHTML = "";
    for (const f of candidate.score_breakdown) {
        const barClass =
            f.raw_score >= 70 ? "bar-high" : f.raw_score >= 40 ? "bar-mid" : "bar-low";
        const weightPct = (f.weight * 100).toFixed(0);

        factorsHTML += `
            <div class="factor-card">
                <div class="factor-top">
                    <span class="factor-name">${f.name}</span>
                    <div class="factor-values">
                        <span class="factor-raw">${f.raw_score}</span>
                        <span class="factor-weight-label">×${weightPct}%</span>
                        <span class="factor-weighted">= ${f.weighted}</span>
                    </div>
                </div>
                <div class="factor-bar-track">
                    <div class="factor-bar-fill ${barClass}" style="width: ${f.raw_score}%"></div>
                </div>
                <div class="factor-reason">${f.reason}</div>
            </div>
        `;
    }

    breakdownTr.innerHTML = `
        <td colspan="14">
            <div class="breakdown-panel">
                <div class="breakdown-header">
                    <svg class="icon"><use href="#icon-sliders"></use></svg>
                    Score Breakdown — ${symbol} — ${candidate.score} / 100
                </div>
                <div class="breakdown-factors">
                    ${factorsHTML}
                </div>
            </div>
        </td>
    `;

    dataRow.after(breakdownTr);
}

// ── Sparkline Drawing ──
function drawSparkline(canvasId, data) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || !data || data.length < 2) return;

    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    const padding = 2;

    const min = Math.min(...data);
    const max = Math.max(...data);
    const range = max - min || 1;

    const rootStyle = getComputedStyle(document.documentElement);
    const successColor = rootStyle.getPropertyValue("--color-success").trim();
    const dangerColor = rootStyle.getPropertyValue("--color-danger").trim();

    const isUp = data[data.length - 1] >= data[0];
    const color = isUp ? successColor : dangerColor;

    ctx.clearRect(0, 0, w, h);

    // Draw line
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";

    data.forEach((val, i) => {
        const x = padding + (i / (data.length - 1)) * (w - 2 * padding);
        const y = h - padding - ((val - min) / range) * (h - 2 * padding);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Draw gradient fill
    const lastX = padding + ((data.length - 1) / (data.length - 1)) * (w - 2 * padding);
    const lastY =
        h - padding - ((data[data.length - 1] - min) / range) * (h - 2 * padding);

    ctx.lineTo(lastX, h);
    ctx.lineTo(padding, h);
    ctx.closePath();

    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, isUp ? "oklch(78% 0.155 165 / 0.18)" : "oklch(70% 0.180 25 / 0.18)");
    grad.addColorStop(1, "oklch(78% 0.155 165 / 0)");
    ctx.fillStyle = grad;
    ctx.fill();
}

// ── Filtering ──
function filterResults() {
    const search = document.getElementById("searchInput").value.toLowerCase();
    const industry = document.getElementById("industryFilter").value;

    const filtered = allCandidates.filter((c) => {
        const matchSearch =
            !search ||
            c.symbol.toLowerCase().includes(search) ||
            c.company.toLowerCase().includes(search);
        const matchIndustry = !industry || c.industry === industry;
        return matchSearch && matchIndustry;
    });

    renderResults(filtered);
}

// ── Sorting ──
function toggleSort(key) {
    if (currentSort.key === key) {
        currentSort.ascending = !currentSort.ascending;
    } else {
        currentSort.key = key;
        currentSort.ascending = false; // default descending for numeric
    }
    sortAndRender();
}

function sortResults() {
    const sel = document.getElementById("sortBy").value;
    currentSort.key = sel;
    currentSort.ascending = false;
    sortAndRender();
}

function sortAndRender() {
    const key = currentSort.key;
    const asc = currentSort.ascending;

    const sorted = [...allCandidates].sort((a, b) => {
        let va, vb;
        if (key === "symbol") {
            va = a.symbol;
            vb = b.symbol;
            return asc ? va.localeCompare(vb) : vb.localeCompare(va);
        }
        if (key === "close") {
            va = a.latest.close;
            vb = b.latest.close;
        } else if (key === "risk_reward") {
            va = a.levels.risk_reward;
            vb = b.levels.risk_reward;
        } else if (key === "signal_count") {
            va = a.signal_count;
            vb = b.signal_count;
        } else {
            va = a[key] ?? 0;
            vb = b[key] ?? 0;
        }
        return asc ? va - vb : vb - va;
    });

    allCandidates = sorted;
    filterResults(); // re-apply search/industry filters
}

// ── Industry Filter Populate ──
function populateIndustryFilter() {
    const sel = document.getElementById("industryFilter");
    const industries = [...new Set(allCandidates.map((c) => c.industry))].sort();
    sel.innerHTML = '<option value="">All Industries</option>';
    industries.forEach((ind) => {
        if (ind) {
            const opt = document.createElement("option");
            opt.value = ind;
            opt.textContent = ind;
            sel.appendChild(opt);
        }
    });
}

// ── View switching (Scanner / Journal) ──
function switchView(view) {
    const scannerView = document.getElementById("scannerView");
    const journalView = document.getElementById("journalView");
    const tabScanner = document.getElementById("tabScanner");
    const tabJournal = document.getElementById("tabJournal");

    const showJournal = view === "journal";
    scannerView.style.display = showJournal ? "none" : "block";
    journalView.style.display = showJournal ? "block" : "none";
    tabScanner.classList.toggle("active", !showJournal);
    tabJournal.classList.toggle("active", showJournal);
    tabScanner.setAttribute("aria-selected", String(!showJournal));
    tabJournal.setAttribute("aria-selected", String(showJournal));

    if (showJournal) loadJournal();
}

// ── Dialog helpers ──
function closeDialog(id) {
    document.getElementById(id).close();
}

let pendingLogSymbol = null;

function openLogTradeDialog(symbol) {
    const c = allCandidates.find((x) => x.symbol === symbol);
    if (!c) return;
    pendingLogSymbol = symbol;

    const summary = document.getElementById("logTradeSummary");
    summary.textContent =
        `${c.symbol} · Entry ${currentCurrency}${c.levels.entry.toFixed(2)} · ` +
        `Stop ${currentCurrency}${c.levels.stop_loss.toFixed(2)} · ` +
        `Target ${currentCurrency}${c.levels.primary_target.toFixed(2)} · Score ${c.score}`;

    document.getElementById("logTradeQty").value = "";
    document.getElementById("logTradeDialog").showModal();
}

async function submitLogTrade(event) {
    event.preventDefault();
    const c = allCandidates.find((x) => x.symbol === pendingLogSymbol);
    if (!c) return false;

    const qty = Number(document.getElementById("logTradeQty").value);
    if (!qty || qty <= 0) return false;

    const payload = {
        symbol: c.symbol,
        company: c.company,
        market: currentMarket,
        currency: currentCurrency,
        yf_ticker: c.yf_ticker,
        entry_price: c.levels.entry,
        stop_loss: c.levels.stop_loss,
        target: c.levels.primary_target,
        quantity: qty,
        score_at_entry: c.score,
    };

    try {
        const response = await fetch("/api/journal/trades", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        closeDialog("logTradeDialog");
    } catch (err) {
        console.error("Log trade failed:", err);
        alert("Couldn't log trade — check the server is running.");
    }
    return false;
}

let pendingCloseTradeId = null;

function openCloseTradeDialog(tradeId, symbol) {
    pendingCloseTradeId = tradeId;
    document.getElementById("closeTradeSummary").textContent = `Closing ${symbol}`;
    document.getElementById("closeTradePrice").value = "";
    document.getElementById("closeTradeDate").value = new Date().toISOString().slice(0, 10);
    document.getElementById("closeTradeReason").value = "manual";
    document.getElementById("closeTradeDialog").showModal();
}

async function submitCloseTrade(event) {
    event.preventDefault();
    const exitPrice = Number(document.getElementById("closeTradePrice").value);
    if (!exitPrice || exitPrice <= 0) return false;

    const payload = {
        exit_price: exitPrice,
        exit_date: document.getElementById("closeTradeDate").value,
        reason: document.getElementById("closeTradeReason").value,
    };

    try {
        const response = await fetch(`/api/journal/trades/${pendingCloseTradeId}/close`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        closeDialog("closeTradeDialog");
        loadJournal();
    } catch (err) {
        console.error("Close trade failed:", err);
        alert("Couldn't close trade — check the server is running.");
    }
    return false;
}

// ── Journal load + render ──
async function loadJournal() {
    try {
        const response = await fetch("/api/journal/trades");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        renderJournal(data);
    } catch (err) {
        console.error("Failed to load journal:", err);
    }
}

function fmtMoney(value, cur) {
    const sign = value < 0 ? "-" : value > 0 ? "+" : "";
    const abs = Math.abs(value).toLocaleString("en-IN", { maximumFractionDigits: 0 });
    return `${sign}${cur}${abs}`;
}

function fmtR(r) {
    return r === null || r === undefined ? "—" : `${r > 0 ? "+" : ""}${r.toFixed(2)}R`;
}

function pnlClass(v) {
    return v > 0 ? "cell-target" : v < 0 ? "cell-sl" : "";
}

function rangeCell(t) {
    // Stop at 0%, target at 100%: entry tick + dot for the latest price.
    const span = t.target - t.stop_loss;
    const pos = (price) => Math.min(100, Math.max(0, ((price - t.stop_loss) / span) * 100));
    const labels = `
        <div class="range-labels">
            <span class="cell-sl">${t.stop_loss.toFixed(2)}</span>
            <span class="cell-target">${t.target.toFixed(2)}</span>
        </div>`;
    if (t.ltp === null || span <= 0) return `<div class="range">${labels}</div>`;
    const up = t.ltp >= t.entry_price;
    const title = `${t.to_target_pct}% to target · ${t.to_stop_pct}% above stop · ` +
        `best ${t.mfe_pct > 0 ? "+" : ""}${t.mfe_pct}% · worst ${t.mae_pct}%`;
    return `
        <div class="range" title="${title}">
            <div class="range-track">
                <span class="range-entry" style="left:${pos(t.entry_price)}%"></span>
                <span class="range-now ${up ? "range-now--up" : "range-now--down"}" style="left:${pos(t.ltp)}%"></span>
            </div>
            ${labels}
        </div>`;
}

function renderJournal(data) {
    const stats = data.stats;
    const cur = (data.open[0] || data.closed[0] || {}).currency || currentCurrency;
    document.getElementById("jStatOpen").textContent = stats.open_count;
    document.getElementById("jStatClosed").textContent = stats.closed_count;
    document.getElementById("jStatWinRate").textContent =
        stats.win_rate === null ? "—" : `${stats.win_rate}%`;
    document.getElementById("jStatTotalPnl").textContent =
        stats.closed_count ? fmtMoney(stats.total_pnl, cur) : "—";
    document.getElementById("jStatOpenPnl").textContent =
        stats.open_count ? fmtMoney(stats.unrealized_pnl, cur) : "—";
    document.getElementById("jStatAvgR").textContent = fmtR(stats.avg_r);

    const openBody = document.getElementById("openTradesBody");
    if (data.open.length === 0) {
        openBody.innerHTML = `<tr><td colspan="10" style="text-align:center;padding:32px;color:var(--color-muted)">No open positions.</td></tr>`;
    } else {
        openBody.innerHTML = data.open.map((t) => {
            const hasPrice = t.ltp !== null;
            return `
            <tr>
                <td><span class="cell-symbol">${t.symbol}</span></td>
                <td>${t.entry_date}</td>
                <td style="text-align:center">${t.held_days ?? "—"}</td>
                <td style="text-align:right">${t.currency}${t.entry_price.toFixed(2)}</td>
                <td style="text-align:right">
                    ${hasPrice ? `${t.currency}${t.ltp.toFixed(2)}<span class="cell-sub">${t.ltp_date}</span>` : "—"}
                </td>
                <td style="text-align:right" class="${hasPrice ? pnlClass(t.unrealized_pnl) : ""}">
                    ${hasPrice ? `${fmtMoney(t.unrealized_pnl, t.currency)}<span class="cell-sub">${t.return_pct > 0 ? "+" : ""}${t.return_pct}% · ${fmtR(t.r_multiple)}</span>` : "—"}
                </td>
                <td>${rangeCell(t)}</td>
                <td style="text-align:center">${t.quantity}</td>
                <td style="text-align:center">${t.score_at_entry ?? "—"}</td>
                <td style="text-align:center">
                    <button class="btn-outline btn-outline--sm" onclick="openCloseTradeDialog(${t.id}, '${t.symbol}')">Close</button>
                </td>
            </tr>`;
        }).join("");
    }

    const closedBody = document.getElementById("closedTradesBody");
    if (data.closed.length === 0) {
        closedBody.innerHTML = `<tr><td colspan="10" style="text-align:center;padding:32px;color:var(--color-muted)">No closed trades yet.</td></tr>`;
    } else {
        closedBody.innerHTML = data.closed.map((t) => `
            <tr>
                <td><span class="cell-symbol">${t.symbol}</span></td>
                <td>${t.entry_date}</td>
                <td>${t.exit_date ?? "—"}</td>
                <td style="text-align:center">${t.held_days ?? "—"}</td>
                <td style="text-align:right">${t.currency}${t.entry_price.toFixed(2)}</td>
                <td style="text-align:right">${t.currency}${t.exit_price.toFixed(2)}</td>
                <td style="text-align:center">${t.quantity}</td>
                <td style="text-align:center">${t.exit_reason ?? "—"}</td>
                <td style="text-align:right" class="${pnlClass(t.r_multiple)}">${fmtR(t.r_multiple)}</td>
                <td style="text-align:right" class="${pnlClass(t.pnl)}">
                    ${fmtMoney(t.pnl, t.currency)}<span class="cell-sub">${t.return_pct > 0 ? "+" : ""}${t.return_pct}%</span>
                </td>
            </tr>`).join("");
    }
}

function exportJournalCsv() {
    window.location.href = "/api/journal/export.csv";
}
