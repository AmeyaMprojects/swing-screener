"""SQLite store for tracked picks (backtest and live).

Durable user data — lives under TRACKER_DATA_DIR, never in the /tmp scan cache.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from swing.config import TRACK_NOTIONAL, TRACKER_DB_PATH

LIVE_RUN_ID = 0  # live picks share one run id: SQLite UNIQUE treats NULLs as distinct

OUTCOME_FIELDS = (
    "status", "exit_reason", "exit_date", "exit_price", "days_held", "t1_hit_date",
    "mfe_pct", "mae_pct", "return_pct", "r_multiple", "pnl", "updated_at",
    "fill_price", "fill_return_pct", "market_pct",
)
PICK_FIELDS = (
    "source", "run_id", "market", "currency", "symbol", "yf_ticker", "pick_date",
    "score", "signal_count", "signals_json", "entry", "stop", "t1", "t2", "duplicate",
) + OUTCOME_FIELDS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS backtest_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    market TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    params_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS picks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    run_id INTEGER NOT NULL,
    market TEXT NOT NULL,
    currency TEXT NOT NULL,
    symbol TEXT NOT NULL,
    yf_ticker TEXT NOT NULL,
    pick_date TEXT NOT NULL,
    score REAL NOT NULL,
    signal_count INTEGER NOT NULL,
    signals_json TEXT NOT NULL,
    entry REAL NOT NULL,
    stop REAL NOT NULL,
    t1 REAL NOT NULL,
    t2 REAL NOT NULL,
    duplicate INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open',
    exit_reason TEXT,
    exit_date TEXT,
    exit_price REAL,
    days_held INTEGER,
    t1_hit_date TEXT,
    mfe_pct REAL,
    mae_pct REAL,
    return_pct REAL,
    r_multiple REAL,
    pnl REAL,
    updated_at TEXT,
    fill_price REAL,
    fill_return_pct REAL,
    market_pct REAL,
    UNIQUE (source, run_id, market, symbol, pick_date)
);
CREATE INDEX IF NOT EXISTS idx_picks_source_run ON picks (source, run_id, market);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or TRACKER_DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    have = {r["name"] for r in conn.execute("PRAGMA table_info(picks)")}
    for col in ("fill_price", "fill_return_pct", "market_pct"):  # databases made before these
        if col not in have:
            conn.execute(f"ALTER TABLE picks ADD COLUMN {col} REAL")
    conn.commit()
    return conn


def make_pick(
    *,
    source: str,
    market: str,
    currency: str,
    symbol: str,
    yf_ticker: str,
    pick_date: str,
    score: float,
    signals: dict,
    levels: dict,
    run_id: int = LIVE_RUN_ID,
) -> dict:
    """A new, still-open pick row (no outcome yet)."""
    pick = {
        "source": source,
        "run_id": run_id,
        "market": market,
        "currency": currency,
        "symbol": symbol,
        "yf_ticker": yf_ticker,
        "pick_date": pick_date,
        "score": float(score),
        "signal_count": int(sum(bool(v) for v in signals.values())),
        "signals_json": json.dumps(signals),
        "entry": float(levels["entry"]),
        "stop": float(levels["stop_loss"]),
        "t1": float(levels["target_1"]),
        "t2": float(levels["primary_target"]),
        "duplicate": 0,
    }
    pick.update({f: None for f in OUTCOME_FIELDS})
    pick["status"] = "open"
    return pick


def apply_outcome(pick: dict, outcome: dict) -> dict:
    """Copy an engine outcome onto a pick; adds gross money P&L at fixed notional."""
    updated = dict(pick)
    for key in OUTCOME_FIELDS:
        if key in outcome:
            updated[key] = outcome[key]
    notional = TRACK_NOTIONAL.get(pick["currency"], 0)
    updated["pnl"] = round(notional * (outcome["return_pct"] or 0) / 100, 2)
    updated["updated_at"] = _now()
    return updated


def insert_picks(conn: sqlite3.Connection, picks: list[dict]) -> int:
    """INSERT OR IGNORE on (source, run_id, market, symbol, pick_date). Returns rows added."""
    cols = ", ".join(PICK_FIELDS)
    marks = ", ".join("?" for _ in PICK_FIELDS)
    before = conn.total_changes
    conn.executemany(
        f"INSERT OR IGNORE INTO picks ({cols}) VALUES ({marks})",
        [tuple(p.get(f) for f in PICK_FIELDS) for p in picks],
    )
    conn.commit()
    return conn.total_changes - before


def create_backtest_run(
    conn: sqlite3.Connection, market: str, start_date: str, end_date: str, params: dict
) -> int:
    cur = conn.execute(
        "INSERT INTO backtest_runs (market, start_date, end_date, params_json, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (market, start_date, end_date, json.dumps(params), _now()),
    )
    conn.commit()
    return int(cur.lastrowid)


def latest_run_id(conn: sqlite3.Connection, market: str | None = None) -> int | None:
    if market:
        row = conn.execute(
            "SELECT MAX(run_id) FROM backtest_runs WHERE market = ?", (market,)
        ).fetchone()
    else:
        row = conn.execute("SELECT MAX(run_id) FROM backtest_runs").fetchone()
    return row[0]


def record_live_picks(
    candidates: list[dict], market: str, currency: str, conn: sqlite3.Connection | None = None
) -> int:
    """Store a scan's candidates as live picks. Returns how many were new.

    A pick for a symbol that already has an open (non-duplicate) live pick in the
    same market is stored with duplicate=1 — a trader would not re-enter.
    """
    own_conn = conn is None
    conn = conn or connect()
    try:
        open_symbols = {
            r["symbol"]: r["pick_date"]
            for r in conn.execute(
                "SELECT symbol, pick_date FROM picks WHERE source='live' AND market=? "
                "AND status='open' AND duplicate=0",
                (market,),
            )
        }
        picks = []
        for c in candidates:
            pick = make_pick(
                source="live", market=market, currency=currency, symbol=c["symbol"],
                yf_ticker=c["yf_ticker"], pick_date=c["pick_date"], score=c["score"],
                signals=c["signals"], levels=c["levels"],
            )
            earlier = open_symbols.get(c["symbol"])
            if earlier is not None and earlier < c["pick_date"]:
                pick["duplicate"] = 1
            picks.append(pick)
        return insert_picks(conn, picks)
    finally:
        if own_conn:
            conn.close()


def open_live_picks(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM picks WHERE source='live' AND status='open' ORDER BY pick_date, id"
    )
    return [dict(r) for r in rows]


def live_picks_missing_fill(conn: sqlite3.Connection) -> list[dict]:
    """Closed live picks without a next-open fill or market comparison yet."""
    rows = conn.execute(
        "SELECT * FROM picks WHERE source='live' AND status='closed' "
        "AND (fill_price IS NULL OR market_pct IS NULL) ORDER BY pick_date, id"
    )
    return [dict(r) for r in rows]


def update_outcome(conn: sqlite3.Connection, pick_id: int, pick: dict) -> None:
    sets = ", ".join(f"{f} = ?" for f in OUTCOME_FIELDS)
    conn.execute(
        f"UPDATE picks SET {sets} WHERE id = ?",
        tuple(pick.get(f) for f in OUTCOME_FIELDS) + (pick_id,),
    )
    conn.commit()


def load_picks(
    conn: sqlite3.Connection,
    source: str,
    market: str | None = None,
    run_id: int | None = None,
    include_duplicates: bool = False,
) -> list[dict]:
    """Picks for a report. Backtest defaults to the latest run (for the market, if given)."""
    where = ["source = ?"]
    args: list = [source]
    if source == "backtest":
        run_id = run_id if run_id is not None else latest_run_id(conn, market)
        if run_id is None:
            return []
        where.append("run_id = ?")
        args.append(run_id)
    if market:
        where.append("market = ?")
        args.append(market)
    if not include_duplicates:
        where.append("duplicate = 0")
    rows = conn.execute(
        f"SELECT * FROM picks WHERE {' AND '.join(where)} ORDER BY pick_date, id", args
    )
    return [dict(r) for r in rows]
