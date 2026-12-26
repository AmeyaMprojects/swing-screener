# Multi-Market Swing Trading Screener

An automated, multi-factor quantitative screening engine designed for cross-market equity analysis. The system leverages volatility-adjusted pricing models, momentum indicators, and a probabilistic scoring matrix to identify short-term mean-reversion and trend-continuation setups across user-defined market indices.

![Python](https://img.shields.io/badge/Python-3.12+-blue?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.109+-009688?logo=fastapi&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

---
## **🔗 Live dashboard:** [Live Website](https://s501e59h91.execute-api.ap-south-1.amazonaws.com)

## System Architecture

The application is modularized into data ingestion, quantitative analysis, routing, and presentation layers. State is managed via a lightweight relational cache to optimize network payload execution.

```text
src/swing/
├── analysis/         # Core quantitative logic (Indicators, Signal Matrix, Risk Models)
├── data/             # I/O layer (Data fetching, SQLite caching, Index parsing)
├── utils/            # Shared utilities (Logging, formatting)
├── web/              # FastAPI application and ASGI routing
├── config.py         # Global parameterization environment
└── main.py           # CLI entry point and execution runner
```

---

## Core Engine Mechanics

The screening pipeline executes a sequential, multi-stage filtering process to isolate statistically viable equities. 

### 1. Pre-Screening Heuristics
Equities are initially processed through baseline technical filters to ensure liquidity and systemic stability.
*   **Trend Qualification:** Price relative to long-term moving averages.
*   **Liquidity Threshold:** Minimum average daily trading volume requirements.
*   **Nominal Price Floor:** Exclusion of micro-cap or penny stock equivalents based on regional fiat thresholds.

### 2. Signal Generation Matrix
The engine computes a confluence of momentum, trend, and volume indicators. Assets must trigger a minimum aggregate signal density to proceed.
*   **Moving Average Alignment:** Evaluates hierarchical short, medium, and long-term exponential moving averages to confirm bullish structural integrity.
*   **Momentum State Shifts:** Tracks oscillator recovery from oversold thresholds.
*   **Trend-Following Convergence/Divergence:** Analyzes MACD histogram shifts and signal line crossovers.
*   **Market Structure Proximity:** Calculates price delta relative to historical support/resistance nodes.
*   **Relative Volume Anomalies:** Detects statistically significant volume surges correlated with positive price action.

### 3. Dynamic Risk Modeling
Static percentages are discarded in favor of dynamic, volatility-anchored risk management models.
*   **Volatility Baseline:** Standardized using the Average True Range (ATR) over a defined lookback period.
*   **Stop-Loss Formulation:** Anchored below the entry price via an ATR multiplier to absorb standard systemic noise.
*   **Multi-Tiered Profit Targets:** Computed via escalating ATR multipliers to define core and extended exit vectors.
*   **Expected Value Constraint:** Enforces a strict minimum risk-to-reward (R:R) ratio threshold before a candidate is validated.

### 4. Algorithmic Scoring
Valid candidates are normalized and ranked through a 0–100 weighted multifactor scoring algorithm. Variables include:
*   Signal density (aggregate indicator confluence).
*   Risk-to-reward efficiency.
*   Relative volume strength.
*   Hierarchical trend structure.
*   Momentum oscillator positioning.

---

## Environment & Execution

The system supports dual-mode execution (CLI and ASGI Web Server) and relies on centralized configuration for hyperparameter tuning.

### Deployment

```bash
# Clone the repository
git clone https://github.com/AmeyaMprojects/swing-screener.git
cd swing-screener

# Resolve dependencies
uv sync
```

### Execution Interfaces

**Web Dashboard (FastAPI)**
Initializes the local ASGI server for real-time, interactive data visualization.
```bash
uv run swing --web
```

**Command-Line Interface (CLI)**
Executes the screening pipeline directly in the terminal, rendering formatted output tables. Supports runtime arguments for market targeting and execution limits.
```bash
# Execute standard quantitative scan
uv run swing

# Execute scan against a specific regional or global index
uv run swing -m [target_index]

# Limit execution payload for rapid testing
uv run swing -n [integer_limit]
```

**Trade Outcome Tracker**
Follows every pick at its listed entry until it hits T2, the stop, or a 20-day time-out, then reports P&L by dashboard score, so you can see above which score picks are profitable. Data lives in `~/.swing/tracker.db` (override with `SWING_DATA_DIR`).
```bash
# Replay the screener on every past day and track each pick
uv run swing backtest -m nifty_500 --years 5

# P&L by score threshold (latest backtest run); change costs with --cost-pct
uv run swing report

# Live: every CLI / local web scan records its picks; update and report them
uv run swing track
uv run swing report --source live
```
The report assumes you buy at the next day's open (scans run after the close) and pay a round-trip cost (0.25% India, 0.10% US). "vs market" is the net return minus the market over the same days: the equal-weight average of the tested stocks for a backtest, the matching index for live picks. A score threshold only passes if it both makes money and beats the market.

Daily automatic run: `scripts/daily_track.sh` runs the `nifty_500` scan, `swing track`, then `swing journal`, logging to `~/.swing/daily.log`; it skips itself during NSE hours so entries are closing prices. On macOS a LaunchAgent (`~/Library/LaunchAgents/com.swing.daily-track.plist`) starts it on weekdays at 16:00 IST.

**Trade Journal**
Log the trades you actually take with "Log trade" on the dashboard. They are stored in `~/.swing/trades.db` (survives reboots; override with `SWING_DATA_DIR`). Open trades are marked to the latest close (P&L, R, days held, distance to target and stop) and auto-close on the day they hit target or stop.
```bash
uv run swing journal
```

---

## Configuration Parameterization

The quantitative logic is decoupled from the execution engine. All indicator lookback periods, oscillator thresholds, ATR multipliers, and risk-to-reward constraints are exposed as configurable constants within `src/swing/config.py`, allowing operators to tune the pipeline to specific market conditions or volatility regimes.