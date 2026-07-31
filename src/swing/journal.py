"""Trade journal — log candidates you actually traded, track them to close.

Stored separately from cache.db (which gets rows purged on a schedule) since
trade records are durable user data, not disposable scan cache.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date

from swing.config import TRADES_DB_PATH
from swing.data.fetcher import fetch_ohlcv
from swing.utils.logger import get_logger

log = get_logger(__name__)


def _get_conn() -> sqlite3.Connection:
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


def _check_and_autoclose(conn: sqlite3.Connection) -> None:
    """Close open trades whose latest daily bar crossed stop-loss or target."""
    open_trades = conn.execute("SELECT * FROM trades WHERE status = 'open'").fetchall()
    today = date.today().isoformat()
    for t in open_trades:
        df = fetch_ohlcv(t["yf_ticker"])
        if df is None or df.empty:
            continue
        latest = df.iloc[-1]
        high, low = float(latest["High"]), float(latest["Low"])

        exit_price = None
        exit_reason = None
        if high >= t["target"]:
            exit_price, exit_reason = t["target"], "target"
        elif low <= t["stop_loss"]:
            exit_price, exit_reason = t["stop_loss"], "stop_loss"

        if exit_price is not None:
            conn.execute(
                """UPDATE trades SET status='closed', exit_price=?, exit_date=?,
                   exit_reason=? WHERE id=?""",
                (exit_price, today, exit_reason, t["id"]),
            )
    conn.commit()


def list_trades() -> dict:
    """Return open + closed trades (running the auto-close check first) plus stats."""
    conn = _get_conn()
    try:
        _check_and_autoclose(conn)
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM trades ORDER BY entry_date DESC, id DESC"
        ).fetchall()]
    finally:
        conn.close()

    open_trades = [r for r in rows if r["status"] == "open"]
    closed_trades = [r for r in rows if r["status"] == "closed"]

    for r in closed_trades:
        r["pnl"] = round((r["exit_price"] - r["entry_price"]) * r["quantity"], 2)

    total_pnl = round(sum(r["pnl"] for r in closed_trades), 2) if closed_trades else 0.0
    wins = [r for r in closed_trades if r["pnl"] > 0]
    win_rate = round(100 * len(wins) / len(closed_trades), 1) if closed_trades else None
    avg_pnl = round(total_pnl / len(closed_trades), 2) if closed_trades else 0.0

    return {
        "open": open_trades,
        "closed": closed_trades,
        "stats": {
            "open_count": len(open_trades),
            "closed_count": len(closed_trades),
            "win_rate": win_rate,
            "total_pnl": total_pnl,
            "avg_pnl": avg_pnl,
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
