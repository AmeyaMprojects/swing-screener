# Trade Outcome Tracker — Design

Date: 2026-12-09
Status: draft, awaiting approval

## Intent

Find the dashboard score (0–100) threshold **S** above which the screener's picks are
profitable. To answer that, every pick the screener lists is treated as a trade taken
at the listed entry price, followed bar by bar until it exits, and stored with its
outcome. A report then groups outcomes by score.

## Goals

- One **outcome engine**: given a pick (entry, stop, T1, T2) and the daily bars after the
  pick date, decide exit reason, exit date, exit price, days held, return, R multiple,
  P&L, best/worst move while open.
- **Backtest**: replay the screener on every past trading day for a market, record each
  pick, run it through the engine. Answers the threshold question immediately.
- **Forward tracker**: every real scan (CLI and local web) records its picks; a command
  updates open picks with new bars using the same engine. Confirms whether the
  threshold holds live.
- **Report**: per score threshold, win rate, average return, expectancy, total P&L,
  sample size. Flags the lowest S with positive expectancy and enough trades.
- Durable storage (SQLite) plus CSV export.

## Non-goals (v1)

- Dashboard UI for the report (CLI only for now).
- Persisting picks on the live Lambda deployment (its `/tmp` is ephemeral; would need S3).
- Automatic daily scans (user runs scans; scheduling can come later).
- Changing the existing manual journal (`src/swing/journal.py`).
- Changing scoring or level logic.

## Anti-goals

- Look-ahead: a backtest pick on day *t* may only use bars up to and including *t*.
- Optimistic fills: ambiguous bars must resolve against the trade, not for it.

## Approaches considered

| | What | Trade-off |
|---|---|---|
| A | Forward tracking only | Real picks, but months before score buckets have enough trades; needs daily scans and durable storage |
| B | Backtest only | Answer today with thousands of trades; survivorship bias (today's index members), not live |
| **C (chosen)** | Shared engine, backtest + forward tracker | Answer now from backtest, live confirmation over time. Slightly more to build |

User picked C. Build order: engine + backtest + report first, forward tracker second.

## Trade rules

Proposed defaults, all in `config.py`:

- **Entry**: listed entry price = close of the pick-date bar (what the dashboard shows).
- **Bars evaluated**: strictly after the pick date.
- **Exit**: whole position exits at **T2** (`primary_target`, +2.5 ATR) or **stop**
  (−1.2 ATR). T1 (+1.5 ATR) is recorded as "T1 hit on date X" but does not exit.
- **Time-out**: if neither is hit within `TRACK_MAX_HOLD_DAYS = 20` trading days, exit at
  that day's close.
- **Same bar touches stop and T2**: count as stop (conservative).
- **Gaps**: if a bar opens beyond a level, fill at the open (gap below stop = worse fill,
  gap above T2 = better fill).
- **One pick per stock at a time**: while a stock's earlier pick is still open, later
  picks of the same stock are skipped (a trader would not re-enter; also avoids counting
  one move many times). Applies to backtest; for live, a pick for a symbol with an open
  live pick is stored but flagged `duplicate=1` and excluded from the report by default.
- **P&L units**: return %, R multiple (return ÷ initial risk), and money P&L at a fixed
  notional per trade (`TRACK_NOTIONAL_INR = 100_000`, `TRACK_NOTIONAL_USD = 1_000`).
- **Costs**: gross by default; `--cost-pct` flag subtracts a round-trip cost from each
  trade's return.

## Components

### `src/swing/tracker/engine.py`
`simulate(entry, stop, t1, t2, bars: DataFrame, max_hold: int) -> dict`
Pure function, no I/O. Returns: `status` (`closed`/`open`), `exit_reason`
(`target`/`stop`/`timeout`/None), `exit_date`, `exit_price`, `days_held`,
`t1_hit_date`, `mfe_pct`, `mae_pct`, `return_pct`, `r_multiple`. Open picks return
unrealized values marked to the last close.

### `src/swing/tracker/store.py`
SQLite at `TRACKER_DB_PATH` (default `~/.swing/tracker.db`, overridable by env
`SWING_DATA_DIR`). Not `/tmp`: macOS clears it on reboot.

Table `picks`: `id, source ('backtest'|'live'), run_id, market, currency, symbol,
yf_ticker, pick_date, score, signal_count, signals_json, entry, stop, t1, t2,
status, exit_reason, exit_date, exit_price, days_held, t1_hit_date, mfe_pct, mae_pct,
return_pct, r_multiple, pnl, duplicate, updated_at`.
Unique on `(source, run_id, market, symbol, pick_date)`.

Table `backtest_runs`: `run_id, market, start_date, end_date, params_json, created_at`.
Re-running a backtest creates a new run; report defaults to latest run.

### `src/swing/tracker/backtest.py`
For each stock in the market: fetch long history (`--years`, default 5) bypassing the
1-year OHLCV cache (cache is keyed by ticker + day, not period). Compute indicators once
on the full series (EMA/RSI/MACD/ATR/volume SMA are causal). For each day *t* after
warm-up: `detect_signals(df.iloc[:t+1])` → `compute_levels` → `compute_score`; if it
passes, simulate on `df.iloc[t+1:]`. Parallel over stocks. Progress bar via rich.

Known gap: live screener computes indicators on ~1 year of data, so its EMA-200 is less
converged than the backtest's; scores can differ slightly from what the dashboard
showed on that day.

### Forward tracking
- `run_screener` (CLI) and `_run_and_save_scan` (web) call `store.record_live_picks()`.
- Candidates gain `pick_date` = date of the last bar (not today: weekend scans use
  Friday's bar).
- On Lambda (`ON_LAMBDA`), recording is skipped (non-goal).
- `uv run swing track` refetches bars for open live picks and updates them.

### `src/swing/tracker/report.py`
`uv run swing report [--source backtest|live] [-m market] [--cost-pct X] [--csv path]`

Two tables:
1. **Score ≥ S** for S = 0, 5, 10 … 95: trades, win rate, avg return %, avg R,
   expectancy (avg R), total P&L, avg days held.
2. **Score buckets** (40–50, 50–60 …): same columns, to see whether higher is actually
   better or just smaller samples.

Highlights the lowest S with expectancy > 0 and at least 30 trades. Prints a
survivorship-bias note for backtest results.

### CLI
`main.py` switches to subcommands while keeping current behaviour as default:
`swing` (scan, unchanged), `swing --web`, `swing backtest`, `swing track`, `swing report`.

## Testing

- Engine unit tests on synthetic bars: T2 hit, stop hit, both on same bar, gap through
  stop, gap through T2, T1 then T2, time-out, still open.
- Backtest no-look-ahead test: a pick on day *t* is identical whether the series ends at
  *t* or continues.
- Store round-trip and duplicate handling.
- Smoke run: `swing backtest -m nifty_50 --years 2` then `swing report`.
- Adds `pytest` as a dev dependency.

## Left to the builder

Parallelism mechanism, exact table formatting, module-internal helpers.

## Notes

- Every pick has the same R:R (2.5 / 1.2 ≈ 2.08), so the score's R:R factor (25% weight)
  is constant across picks. Not changed here; worth knowing when reading results.
- Existing journal auto-close checks only the latest bar; out of scope, could reuse the
  engine later.
