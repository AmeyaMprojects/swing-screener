"""Forward tracker: update open live picks with the bars printed since."""

from __future__ import annotations

import sqlite3

from swing.data.fetcher import fetch_ohlcv
from swing.tracker import store
from swing.tracker.engine import bars_after, in_entry_prices, simulate
from swing.utils.logger import get_logger

log = get_logger(__name__)


def update_live_picks(conn: sqlite3.Connection | None = None) -> tuple[int, int]:
    """Re-run the engine on every open live pick. Returns (updated, newly closed)."""
    own_conn = conn is None
    conn = conn or store.connect()
    updated = closed = 0
    try:
        for pick in store.open_live_picks(conn):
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
            store.update_outcome(conn, pick["id"], store.apply_outcome(pick, outcome))
            updated += 1
            closed += outcome["status"] == "closed"
    finally:
        if own_conn:
            conn.close()
    return updated, closed
