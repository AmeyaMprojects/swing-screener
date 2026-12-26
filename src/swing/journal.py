"""Trade journal — log candidates you actually traded, track them to close.

Stored in TRADES_DB_PATH (~/.swing/trades.db), apart from cache.db (rows purged on
a schedule) since trade records are durable user data, not disposable scan cache.
"""

from __future__ import annotations

import csv
import io
import shutil
import sqlite3
from datetime import date

from swing.config import LEGACY_TRADES_DB_PATH, TRADES_DB_PATH
from swing.data.fetcher import fetch_ohlcv
from swing.tracker.engine import bar_date, bars_after, in_entry_prices, simulate
from swing.utils.logger import get_logger

log = get_logger(__name__)


def _migrate_legacy_db() -> None:
    """One-time copy of a journal from its old /tmp home into the durable location."""
    if (
        TRADES_DB_PATH != LEGACY_TRADES_DB_PATH
        and not TRADES_DB_PATH.exists()
        and LEGACY_TRADES_DB_PATH.exists()
    ):
        TRADES_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(LEGACY_TRADES_DB_PATH, TRADES_DB_PATH)
        log.info("Moved journal from %s to %s", LEGACY_TRADES_DB_PATH, TRADES_DB_PATH)


def _get_conn() -> sqlite3.Connection:
    _migrate_legacy_db()
    TRADES_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(TRADES_DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            company TEXT,
            market TEXT NOT NULL,
            currency TEXT NOT NULL,
            yf_ticker TEXT NOT NULL,
            entry_price REAL NOT NULL,
            stop_loss REAL NOT NULL,
            target REAL NOT NULL,
            quantity REAL NOT NULL,
            entry_date TEXT NOT NULL,
            score_at_entry REAL,
            status TEXT NOT NULL DEFAULT 'open',
            exit_price REAL,
            exit_date TEXT,
            exit_reason TEXT,
            notes TEXT
        )
    """)
    conn.commit()
    return conn


def add_trade(trade: dict) -> dict:
    """Insert a new open trade. Returns the stored record."""
    conn = _get_conn()
    try:
        cur = conn.execute(
            """INSERT INTO trades
               (symbol, company, market, currency, yf_ticker, entry_price,
                stop_loss, target, quantity, entry_date, score_at_entry, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open')""",
            (
                trade["symbol"],
                trade.get("company", ""),
                trade["market"],
                trade["currency"],
                trade["yf_ticker"],
                trade["entry_price"],
                trade["stop_loss"],
                trade["target"],
                trade["quantity"],
                trade.get("entry_date") or date.today().isoformat(),
                trade.get("score_at_entry"),
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM trades WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)
    finally:
        conn.close()


# Engine exit reasons -> journal's own vocabulary (matches the manual-close options).
_AUTOCLOSE_REASONS = {"target": "target", "stop": "stop_loss"}


_NO_PROGRESS = {
    "ltp": None, "ltp_date": None, "unrealized_pnl": None, "return_pct": None,
    "r_multiple": None, "held_days": None, "to_target_pct": None, "to_stop_pct": None,
    "progress": None, "mfe_pct": None, "mae_pct": None,
}


def _r(price: float, entry: float, stop: float) -> float | None:
    """Move in units of initial risk; undefined when the stop is at or above entry."""
    return round((price - entry) / (entry - stop), 2) if entry > stop else None


def _progress(t: sqlite3.Row, df, bars, outcome: dict) -> dict:
    """How a still-open trade is faring, marked to the latest close."""
    entry, stop, target, qty = t["entry_price"], t["stop_loss"], t["target"], t["quantity"]
    ltp = float(df["Close"].iloc[-1])
    span = target - stop
    return {
        "ltp": round(ltp, 2),
        "ltp_date": bar_date(df.index[-1]),
        "unrealized_pnl": round((ltp - entry) * qty, 2),
        "return_pct": round((ltp - entry) / entry * 100, 2),
        "r_multiple": _r(ltp, entry, stop),
        "held_days": _held_days(t["entry_date"], bar_date(df.index[-1])),  # calendar days
        "to_target_pct": round((target - ltp) / ltp * 100, 2),
        "to_stop_pct": round((ltp - stop) / ltp * 100, 2),
        # where price sits between stop (0) and target (1)
        "progress": round(min(1.0, max(0.0, (ltp - stop) / span)), 4) if span > 0 else None,
        "mfe_pct": outcome["mfe_pct"],
        "mae_pct": outcome["mae_pct"],
    }


def _refresh_open_trades(conn: sqlite3.Connection) -> dict[int, dict]:
    """Close open trades that hit stop-loss or target on any bar since entry, and
    return live progress for the ones still open, keyed by trade id.

    Uses the tracker's outcome engine so the journal and tracker agree: only bars
    strictly after the entry date count, gaps through a level fill at the open,
    a bar touching both levels is a stop, and the exit is dated on the hit bar.
    Manual trades never time out.
    """
    progress: dict[int, dict] = {}
    open_trades = conn.execute("SELECT * FROM trades WHERE status = 'open'").fetchall()
    for t in open_trades:
        try:
            df = fetch_ohlcv(t["yf_ticker"])
            if df is None or df.empty:
                continue
            df = in_entry_prices(df, t["entry_date"], t["entry_price"])
            if df is None:
                log.warning(
                    "%s: %s close doesn't match entry %.2f (split or demerger?); left as is",
                    t["symbol"], t["entry_date"], t["entry_price"],
                )
                continue
            bars = bars_after(df, t["entry_date"])
            outcome = simulate(
                t["entry_price"], t["stop_loss"], t["target"], t["target"], bars,
                max_hold=len(bars) + 1,  # never reach the time-out bar
            )
        except Exception:
            log.warning("Auto-close check failed for trade %s (%s)", t["id"], t["symbol"], exc_info=True)
            continue

        reason = _AUTOCLOSE_REASONS.get(outcome["exit_reason"])
        if outcome["status"] != "closed" or reason is None:
            progress[t["id"]] = _progress(t, df, bars, outcome)
            continue
        conn.execute(
            """UPDATE trades SET status='closed', exit_price=?, exit_date=?,
               exit_reason=? WHERE id=?""",
            (outcome["exit_price"], outcome["exit_date"], reason, t["id"]),
        )
    conn.commit()
    return progress


def _held_days(entry_date: str, exit_date: str | None) -> int | None:
    if not exit_date:
        return None
    return (date.fromisoformat(exit_date) - date.fromisoformat(entry_date)).days


def list_trades() -> dict:
    """Return open trades (with live progress) + closed trades, plus stats.

    Runs the auto-close check first, so anything that hit its target or stop since
    the last look is closed on the day it hit.
    """
    conn = _get_conn()
    try:
        progress = _refresh_open_trades(conn)
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM trades ORDER BY entry_date DESC, id DESC"
        ).fetchall()]
    finally:
        conn.close()

    open_trades = [r for r in rows if r["status"] == "open"]
    closed_trades = [r for r in rows if r["status"] == "closed"]

    for r in open_trades:
        r.update(progress.get(r["id"], _NO_PROGRESS))

    for r in closed_trades:
        r["pnl"] = round((r["exit_price"] - r["entry_price"]) * r["quantity"], 2)
        r["return_pct"] = round((r["exit_price"] - r["entry_price"]) / r["entry_price"] * 100, 2)
        r["r_multiple"] = _r(r["exit_price"], r["entry_price"], r["stop_loss"])
        r["held_days"] = _held_days(r["entry_date"], r["exit_date"])

    total_pnl = round(sum(r["pnl"] for r in closed_trades), 2) if closed_trades else 0.0
    wins = [r for r in closed_trades if r["pnl"] > 0]
    win_rate = round(100 * len(wins) / len(closed_trades), 1) if closed_trades else None
    avg_pnl = round(total_pnl / len(closed_trades), 2) if closed_trades else 0.0
    rs = [r["r_multiple"] for r in closed_trades if r["r_multiple"] is not None]
    unrealized = round(sum(r["unrealized_pnl"] or 0 for r in open_trades), 2)

    return {
        "open": open_trades,
        "closed": closed_trades,
        "stats": {
            "open_count": len(open_trades),
            "closed_count": len(closed_trades),
            "win_rate": win_rate,
            "total_pnl": total_pnl,  # realized
            "avg_pnl": avg_pnl,
            "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
            "unrealized_pnl": unrealized,
            "net_pnl": round(total_pnl + unrealized, 2),
            "capital_deployed": round(
                sum(r["entry_price"] * r["quantity"] for r in open_trades), 2
            ),
        },
    }


def close_trade(trade_id: int, exit_price: float, exit_date: str | None, reason: str) -> dict | None:
    """Manually close an open trade."""
    conn = _get_conn()
    try:
        row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
        if row is None or row["status"] != "open":
            return None
        conn.execute(
            """UPDATE trades SET status='closed', exit_price=?, exit_date=?,
               exit_reason=? WHERE id=?""",
            (exit_price, exit_date or date.today().isoformat(), reason, trade_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
        result = dict(row)
        result["pnl"] = round((result["exit_price"] - result["entry_price"]) * result["quantity"], 2)
        return result
    finally:
        conn.close()


def export_csv() -> str:
    """Return all trades as CSV text, in the shape of a manual trade_log.csv."""
    conn = _get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM trades ORDER BY entry_date, id"
        ).fetchall()]
    finally:
        conn.close()

    fieldnames = [
        "id", "symbol", "company", "market", "currency", "entry_date", "entry_price",
        "stop_loss", "target", "quantity", "score_at_entry", "status",
        "exit_date", "exit_price", "exit_reason", "notes",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    return buf.getvalue()
