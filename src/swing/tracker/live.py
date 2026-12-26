"""Forward tracker: update open live picks with the bars printed since."""

from __future__ import annotations

import sqlite3

from swing.data.fetcher import fetch_ohlcv
from swing.data.markets import MARKET_INDEX
from swing.tracker import store
from swing.tracker.engine import bar_date, bars_after, in_entry_prices, simulate
from swing.tracker.market import MarketCurve, index_curve
from swing.utils.logger import get_logger

log = get_logger(__name__)


def _market_curves(picks: list[dict]) -> dict[str, MarketCurve]:
    curves = {}
    for market in {p["market"] for p in picks}:
        ticker = MARKET_INDEX.get(market)
        curves[market] = index_curve(fetch_ohlcv(ticker) if ticker else None)
        if not curves[market].closes:
            log.warning("No index data for %s; market comparison left blank", market)
    return curves


def _backfill_fill(conn: sqlite3.Connection, pick: dict, curve: MarketCurve) -> None:
    """Add the next-open fill and market move to a closed pick; its result stays as is."""
    df = fetch_ohlcv(pick["yf_ticker"])
    if df is None or df.empty:
        return
    df = in_entry_prices(df, pick["pick_date"], pick["entry"])
    if df is None:
        return
    bars = bars_after(df, pick["pick_date"])
    if bars.empty:
        return
    # Dividends since the exit lower older bars; the stored exit predates that. The
    # entry was the pick-day close, so the ratio between them undoes the shift.
    entry_day = [i for i, ts in enumerate(df.index) if bar_date(ts) == pick["pick_date"]]
    scale = pick["entry"] / float(df["Close"].iloc[entry_day[0]]) if entry_day else 1.0
    fill = float(bars["Open"].iloc[0]) * scale
    fill_date = bar_date(bars.index[0])
    if fill_date == pick["exit_date"] and (fill <= pick["stop"] or fill >= pick["t2"]):
        fill = pick["exit_price"]  # gapped past a level at the open: bought and sold there
    pick["fill_price"] = round(fill, 4)
    pick["fill_return_pct"] = round((pick["exit_price"] / fill - 1) * 100, 4)
    pick["market_pct"] = curve.move(fill_date, pick["exit_date"])
    store.update_outcome(conn, pick["id"], pick)


def update_live_picks(conn: sqlite3.Connection | None = None) -> tuple[int, int]:
    """Re-run the engine on every open live pick. Returns (updated, newly closed)."""
    own_conn = conn is None
    conn = conn or store.connect()
    updated = closed = 0
    try:
        open_picks = store.open_live_picks(conn)
        missing = store.live_picks_missing_fill(conn)
        curves = _market_curves(open_picks + missing)
        for pick in missing:
            _backfill_fill(conn, pick, curves[pick["market"]])
        for pick in open_picks:
            df = fetch_ohlcv(pick["yf_ticker"])
            if df is None or df.empty:
                log.warning("No bars for %s; left as is", pick["symbol"])
                continue
            df = in_entry_prices(df, pick["pick_date"], pick["entry"])
            if df is None:
                log.warning(
                    "%s: %s close no longer matches entry %.2f (split or demerger?); left as is",
                    pick["symbol"], pick["pick_date"], pick["entry"],
                )
                continue
            outcome = simulate(
                pick["entry"], pick["stop"], pick["t1"], pick["t2"],
                bars_after(df, pick["pick_date"]),
            )
            outcome["market_pct"] = curves[pick["market"]].move(
                outcome["fill_date"], outcome["mark_date"]
            )
            store.update_outcome(conn, pick["id"], store.apply_outcome(pick, outcome))
            updated += 1
            closed += outcome["status"] == "closed"
    finally:
        if own_conn:
            conn.close()
    return updated, closed
