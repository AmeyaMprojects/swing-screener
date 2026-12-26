"""Backtest: replay the screener on every past trading day and follow each pick.

A pick on day t only sees bars up to and including t. Indicators are computed
once on the full series — EMA/RSI/MACD/ATR/volume-SMA are causal, so the value at
t is the same as if the series ended at t.

Known gap: the live screener computes indicators on ~1 year of data, so its
EMA-200 is less converged than here; scores can differ slightly from what the
dashboard showed that day.
"""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, timedelta

import pandas as pd

from swing.analysis.indicators import compute_indicators
from swing.analysis.levels import compute_levels
from swing.analysis.scorer import compute_score
from swing.analysis.signals import detect_signals
from swing.config import BACKTEST_CACHE_DIR, MIN_AVG_VOLUME, TRACK_MAX_HOLD_DAYS, WARMUP_DAYS
from swing.tracker.engine import bar_date, simulate
from swing.utils.logger import get_logger

log = get_logger(__name__)


def replay_stock(
    df: pd.DataFrame, min_price: float, max_hold: int = TRACK_MAX_HOLD_DAYS
) -> list[dict]:
    """Every pick the screener would have listed for this stock, with its outcome.

    One pick at a time: after a pick, later days are skipped until it exits
    (a new pick may start on the exit day). An open pick blocks the rest.
    """
    if df is None or len(df) < WARMUP_DAYS:
        return []

    df = compute_indicators(df)
    eligible = (
        (df["Close"] > df["EMA_200"])
        & (df["Close"] >= min_price)
        & (df["Volume_SMA"] >= MIN_AVG_VOLUME)
    ).fillna(False).to_numpy()

    picks: list[dict] = []
    next_allowed = WARMUP_DAYS - 1  # live scans need ≥ WARMUP_DAYS bars

    for t in range(WARMUP_DAYS - 1, len(df)):
        if t < next_allowed or not eligible[t]:
            continue

        result = detect_signals(df.iloc[: t + 1], min_price=min_price)
        if not result.get("passed"):
            continue
        levels = compute_levels(result)
        if levels is None:
            continue
        score = compute_score(result, levels)["total"]

        outcome = simulate(
            levels["entry"], levels["stop_loss"], levels["target_1"],
            levels["primary_target"], df.iloc[t + 1 :], max_hold=max_hold,
        )
        picks.append({
            "pick_date": bar_date(df.index[t]),
            "score": score,
            "signals": result["signals"],
            "levels": levels,
            **outcome,
        })

        if outcome["status"] == "open":
            break
        next_allowed = t + outcome["days_held"]

    return picks


def fetch_history(ticker: str, years: int) -> pd.DataFrame | None:
    """Daily OHLCV for ``years`` back, cached per day as a pickle.

    Bypasses the 1-year OHLCV cache, which is keyed by ticker + day, not period.
    """
    import yfinance as yf

    BACKTEST_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    path = BACKTEST_CACHE_DIR / f"{ticker}_{years}y_{today}.pkl"
    if path.exists():
        return pd.read_pickle(path)

    try:
        start = date.today() - timedelta(days=int(years * 365.25))
        df = yf.Ticker(ticker).history(start=start.isoformat(), interval="1d")
    except Exception as exc:
        log.warning("History fetch failed for %s: %s", ticker, exc)
        return None
    if df is None or df.empty:
        return None

    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    for old in BACKTEST_CACHE_DIR.glob(f"{ticker}_{years}y_*.pkl"):
        old.unlink(missing_ok=True)
    df.to_pickle(path)
    return df


def _replay_one(stock_info: dict, years: int, min_price: float, max_hold: int) -> tuple:
    """Worker: fetch one stock's history and replay it. Returns (stock, picks, open/close
    prices for the market average). Never raises."""
    try:
        df = fetch_history(stock_info["yf_ticker"], years)
        picks = replay_stock(df, min_price=min_price, max_hold=max_hold)
        return stock_info, picks, None if df is None else df[["Open", "Close"]]
    except Exception as exc:  # one bad ticker must not kill the run
        log.warning("Backtest failed for %s: %s", stock_info.get("symbol"), exc)
        return stock_info, [], None


def run_backtest(
    market: str,
    years: int = 5,
    max_stocks: int | None = None,
    max_hold: int = TRACK_MAX_HOLD_DAYS,
    workers: int | None = None,
) -> int:
    """Replay the screener over ``years`` of history for a market. Returns the run id."""
    from rich.console import Console
    from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn

    from swing.data.markets import MARKET_FETCHERS, currency_for, min_price_for
    from swing.tracker import store
    from swing.tracker.market import universe_curve

    console = Console()
    if market not in MARKET_FETCHERS:
        raise ValueError(f"Unknown market: {market}. Available: {', '.join(MARKET_FETCHERS)}")

    stocks = MARKET_FETCHERS[market]()
    if max_stocks:
        stocks = stocks[:max_stocks]
    if not stocks:
        raise RuntimeError(f"Could not load stock list for {market}")

    currency = currency_for(market)
    min_price = min_price_for(market)
    workers = workers or min(8, os.cpu_count() or 1)
    end = date.today()
    start = end - timedelta(days=int(years * 365.25))

    conn = store.connect()
    run_id = store.create_backtest_run(
        conn, market, start.isoformat(), end.isoformat(),
        {"years": years, "max_hold": max_hold, "max_stocks": max_stocks,
         "exit": "T2 or stop; same bar = stop; gap fills at open",
         "benchmark": "equal-weight average of the tested stocks"},
    )
    console.print(
        f"[bold cyan]Backtest run {run_id}[/] — {market}, {len(stocks)} stocks, "
        f"{years}y, max hold {max_hold}d, {workers} workers"
    )

    rows, frames = [], []
    with Progress(
        TextColumn("[bold blue]{task.fields[ticker]}"), BarColumn(bar_width=40),
        MofNCompleteColumn(), TimeElapsedColumn(), console=console,
    ) as progress, ProcessPoolExecutor(max_workers=workers) as pool:
        task = progress.add_task("Replaying", total=len(stocks), ticker="")
        futures = [pool.submit(_replay_one, s, years, min_price, max_hold) for s in stocks]
        for fut in as_completed(futures):
            info, replayed, prices = fut.result()
            if prices is not None:
                frames.append(prices)
            for p in replayed:
                pick = store.make_pick(
                    source="backtest", market=market, currency=currency,
                    symbol=info["symbol"], yf_ticker=info["yf_ticker"],
                    pick_date=p["pick_date"], score=p["score"], signals=p["signals"],
                    levels=p["levels"], run_id=run_id,
                )
                rows.append((pick, p))
            progress.update(task, advance=1, ticker=info["symbol"])

    # The market average needs every stock, so picks are stored once all are replayed.
    curve = universe_curve(frames)
    total_picks = store.insert_picks(conn, [
        store.apply_outcome(
            pick, {**p, "market_pct": curve.move(p["fill_date"], p["mark_date"])}
        )
        for pick, p in rows
    ])
    conn.close()
    console.print(f"[green]✓[/] {total_picks} picks stored in run {run_id}")
    return run_id
