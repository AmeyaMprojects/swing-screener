# Trade Outcome Tracker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Track every screener pick at its listed entry, record how/when it exits, and report P&L by score threshold S.

**Architecture:** A pure outcome engine (`simulate`) shared by a backtest (replays the screener on every past day) and a forward tracker (records live scan picks, updates them later). SQLite store under `~/.swing`. Rich CLI report grouped by score.

**Tech Stack:** Python 3.12, pandas, yfinance, sqlite3, rich, argparse, pytest.

**Spec:** `docs/superpowers/specs/2026-12-09-trade-outcome-tracker-design.md`

## Global Constraints

- Entry = listed entry (`levels["entry"]`, pick-day close). Bars evaluated strictly after pick date.
- Exit at T2 (`levels["primary_target"]`) or stop; T1 recorded only. Time-out after `TRACK_MAX_HOLD_DAYS = 20` trading days at that day's close.
- Same bar touches stop and T2 → stop. Bar opens beyond a level → fill at open.
- One open pick per stock (backtest skips; live flags `duplicate=1`, excluded from report by default).
- Notional per trade: `TRACK_NOTIONAL = {"₹": 100_000, "$": 1_000}`. Costs default 0, `--cost-pct` subtracts round-trip %.
- Store: `TRACKER_DB_PATH = <SWING_DATA_DIR or ~/.swing>/tracker.db`. Never `/tmp`. No recording on Lambda.
- Threshold highlight: lowest S with avg R > 0 and ≥ `TRACK_MIN_TRADES = 30` closed trades.
- Bar dates: cached OHLCV comes back UTC-shifted (IST midnight → 18:30Z previous day). All bar dates go through `bar_date(ts) = (ts + 12h).date().isoformat()`.

## Review Focus

1. Cached-bar date shift: a pick dated 2026-12-08 must not evaluate the 12-08 bar itself. Test `bars_after` on a UTC-shifted index.
2. Re-running a scan the same day must not double-record picks (INSERT OR IGNORE on unique key). Test in store.
3. Pick with zero bars after it (scanned today) → status open, return 0, no crash. Test in engine.
4. Stock with < 220 bars or no data in backtest → skipped, not crash. Test in replay.
5. Report with no closed trades / empty bucket → rows show n=0 and no division error. Test in report.

---

### Task 1: Outcome engine

**Files:** Create `src/swing/tracker/__init__.py`, `src/swing/tracker/engine.py`; modify `src/swing/config.py`, `pyproject.toml` (dev dep pytest); test `tests/test_engine.py`.

**Interfaces — Produces:**
- `bar_date(ts: pd.Timestamp) -> str`
- `bars_after(df: pd.DataFrame, pick_date: str) -> pd.DataFrame`
- `simulate(entry: float, stop: float, t1: float, t2: float, bars: pd.DataFrame, max_hold: int = TRACK_MAX_HOLD_DAYS) -> dict` with keys `status, exit_reason, exit_date, exit_price, days_held, t1_hit_date, mfe_pct, mae_pct, return_pct, r_multiple`.

- [ ] Tests (entry 100, stop 90, t1 112, t2 120): T2 hit day 3 → target/120/days 3; stop hit → stop/90; both same bar → stop; open 85 → stop at 85; open 125 → target at 125; T1 day 2 then T2 day 4 → t1_hit_date day 2; 20 flat bars → timeout at day-20 close; 5 flat bars → open, unrealized return; 0 bars → open, return 0; r_multiple = (exit−entry)/(entry−stop); mfe/mae from max high / min low up to exit bar.
- [ ] Test `bars_after` on UTC-shifted index excludes the pick-date bar.
- [ ] Run → fail. Implement. Run → pass.

### Task 2: Store

**Files:** Create `src/swing/tracker/store.py`; test `tests/test_store.py`.

**Interfaces — Produces:**
- `connect(db_path: Path | None = None) -> sqlite3.Connection` (creates `picks`, `backtest_runs`)
- `make_pick(*, source, market, currency, symbol, yf_ticker, pick_date, score, signals: dict, levels: dict, run_id=None) -> dict`
- `apply_outcome(pick: dict, outcome: dict) -> dict` (sets outcome fields + gross `pnl` from notional)
- `insert_picks(conn, picks: list[dict]) -> int` (INSERT OR IGNORE, returns inserted count)
- `create_backtest_run(conn, market, start_date, end_date, params: dict) -> int`
- `latest_run_id(conn, market: str | None = None) -> int | None`
- `record_live_picks(candidates: list[dict], market: str, currency: str, conn=None) -> int` (sets `duplicate=1` if an open non-duplicate live pick exists for same market+symbol)
- `open_live_picks(conn) -> list[dict]`, `update_outcome(conn, pick_id: int, pick: dict) -> None`
- `load_picks(conn, source: str, market: str | None = None, run_id: int | None = None, include_duplicates: bool = False) -> list[dict]`

- [ ] Tests (tmp_path db): insert + same-key reinsert → 1 row; live record twice same day → 1 row; second live pick for same symbol while first open → duplicate=1; load_picks excludes duplicates by default; latest_run_id per market.
- [ ] Run → fail. Implement. Run → pass.

### Task 3: Backtest replay

**Files:** Create `src/swing/tracker/backtest.py`; test `tests/test_backtest.py`.

**Interfaces:**
- Consumes: `simulate`, `bar_date`, `detect_signals`, `compute_levels`, `compute_score`, `compute_indicators`, store API.
- Produces: `replay_stock(df: pd.DataFrame, min_price: float, max_hold: int = TRACK_MAX_HOLD_DAYS) -> list[dict]` (keys: `pick_date, score, signals, levels` + outcome keys); `fetch_history(ticker: str, years: int) -> pd.DataFrame | None` (pickle cache in `<data dir>/bt_cache/{ticker}_{years}y_{today}.pkl`); `run_backtest(market: str, years: int = 5, max_stocks: int | None = None, max_hold: int = TRACK_MAX_HOLD_DAYS, workers: int | None = None) -> int` (run_id).

Replay algorithm: compute indicators once on full df; candidate days t ≥ `WARMUP_DAYS − 1` where vectorized filters pass (Close > EMA_200, Close ≥ min_price, Volume_SMA ≥ MIN_AVG_VOLUME); for each t not blocked by an open earlier pick: `detect_signals(df.iloc[:t+1])`; if passed and levels not None → score, simulate on `df.iloc[t+1:]`; block until exit index (t + days_held) or forever if open. `run_backtest` uses `ProcessPoolExecutor` over stocks, rich progress, writes picks with `source="backtest"`.

- [ ] Tests on seeded synthetic uptrend (400 bars): replay yields ≥1 pick; no-look-ahead (picks with pick index ≤ k identical in score/levels when df cut at k); no overlapping picks; df with 100 bars → [].
- [ ] Run → fail. Implement. Run → pass.

### Task 4: Report

**Files:** Create `src/swing/tracker/report.py`; test `tests/test_report.py`.

**Interfaces — Produces:**
- `threshold_table(picks: list[dict], cost_pct: float = 0.0, step: int = 5) -> list[dict]` rows `{s, n, win_rate, avg_return, avg_r, total_pnl, avg_days}` over closed picks with score ≥ s.
- `bucket_table(picks, cost_pct=0.0, width=10) -> list[dict]` same columns, `label` like "60–70".
- `find_threshold(rows, min_trades=TRACK_MIN_TRADES) -> int | None`
- `print_report(picks, cost_pct, title) -> None` (rich; one section per market), `export_csv(picks, path) -> None`.

Net return = return_pct − cost_pct; net R = net return ÷ risk% where risk% = (entry−stop)/entry·100; win = net return > 0; pnl = notional·net/100.

- [ ] Tests: known picks → n, win_rate, avg_r exact; cost reduces avg_return by cost; empty input → rows with n=0; find_threshold picks lowest s with avg_r>0 and n≥min.
- [ ] Run → fail. Implement. Run → pass.

### Task 5: CLI + forward hooks

**Files:** Modify `src/swing/main.py`, `src/swing/web/app.py`; create `src/swing/tracker/live.py`.

- `live.update_live_picks(conn=None) -> tuple[int, int]` (updated, newly closed) via `fetch_ohlcv` + `bars_after` + `simulate`.
- `main.py`: optional subcommands `backtest`, `track`, `report` (default behaviour unchanged). Candidates gain `pick_date` (and CLI gains `yf_ticker`); `run_screener` records live picks after ranking.
- `app.py` `_run_and_save_scan`: add `pick_date`; record live picks when not `ON_LAMBDA`, wrapped in try/except (recording failure never breaks a scan).

- [ ] Verify: `uv run swing -m nifty_50 -n 10` records picks; `uv run swing track`; `uv run swing report --source live`.

### Task 6: Real-data run

- [ ] `uv run swing backtest -m nifty_50 --years 2` then `uv run swing report` → tables render, threshold line printed.
- [ ] Full `uv run pytest` green.
