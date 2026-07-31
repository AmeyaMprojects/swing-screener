"""SQLite caching layer for OHLCV data and scan results."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime

import pandas as pd

from swing.config import DB_PATH
from swing.utils.logger import get_logger

log = get_logger(__name__)

# On Lambda, scan results must be visible across concurrent invocations — a
# background scan and the request polling for it can land on different
# execution environments, each with its own private /tmp (and thus its own
# SQLite file). S3 gives a shared store instead. Local/Render deployments have
# no S3 bucket configured and keep using SQLite as before.
_SCAN_CACHE_S3_BUCKET = os.environ.get("SCAN_CACHE_S3_BUCKET")


def _get_conn() -> sqlite3.Connection:
    """Get a connection to the cache database."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ohlcv_cache (
            ticker TEXT NOT NULL,
            fetch_date TEXT NOT NULL,
            data_json TEXT NOT NULL,
            PRIMARY KEY (ticker, fetch_date)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scan_results (
            scan_date TEXT NOT NULL,
            scope INTEGER NOT NULL,
            results_json TEXT NOT NULL,
            scanned_at TEXT NOT NULL,
            PRIMARY KEY (scan_date, scope)
        )
    """)
    conn.commit()
    return conn


def get_cached_data(ticker: str) -> pd.DataFrame | None:
    """Return cached OHLCV DataFrame for ticker if fetched today, else None."""
    today = date.today().isoformat()
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT data_json FROM ohlcv_cache WHERE ticker = ? AND fetch_date = ?",
            (ticker, today),
        ).fetchone()
        if row is None:
            return None
        df = pd.read_json(row[0], orient="split")
        return df
    except Exception:
        return None
    finally:
        conn.close()


def save_to_cache(ticker: str, df: pd.DataFrame) -> None:
    """Save OHLCV DataFrame to cache for today."""
    today = date.today().isoformat()
    conn = _get_conn()
    try:
        data_json = df.to_json(orient="split", date_format="iso")
        conn.execute(
            """INSERT OR REPLACE INTO ohlcv_cache (ticker, fetch_date, data_json)
               VALUES (?, ?, ?)""",
            (ticker, today, data_json),
        )
        conn.commit()
    except Exception as exc:
        log.warning("Failed to cache data for %s: %s", ticker, exc)
    finally:
        conn.close()


def clear_old_cache(keep_days: int = 3) -> None:
    """Remove cache entries older than keep_days."""
    from datetime import timedelta

    cutoff = (date.today() - timedelta(days=keep_days)).isoformat()
    conn = _get_conn()
    try:
        conn.execute("DELETE FROM ohlcv_cache WHERE fetch_date < ?", (cutoff,))
        conn.execute("DELETE FROM scan_results WHERE scan_date < ?", (cutoff,))
        conn.commit()
    except Exception as exc:
        log.warning("Failed to clear old cache: %s", exc)
    finally:
        conn.close()


# ── Scan Results Cache ──

def _s3_key(scope: int) -> str:
    return f"scan-results/{date.today().isoformat()}/{scope}.json"


def _get_cached_results_s3(scope: int) -> dict | None:
    import boto3
    from botocore.exceptions import ClientError

    try:
        obj = boto3.client("s3").get_object(Bucket=_SCAN_CACHE_S3_BUCKET, Key=_s3_key(scope))
        results = json.loads(obj["Body"].read())
        results["cached"] = True
        return results
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
            return None
        log.warning("Failed to read scan results from S3: %s", exc)
        return None


def _save_scan_results_s3(scope: int, results: dict) -> str:
    import boto3

    scanned_at = datetime.utcnow().isoformat() + "Z"
    body = dict(results, scanned_at=scanned_at)
    boto3.client("s3").put_object(
        Bucket=_SCAN_CACHE_S3_BUCKET,
        Key=_s3_key(scope),
        Body=json.dumps(body).encode("utf-8"),
        ContentType="application/json",
    )
    return scanned_at


def get_cached_results(scope: int) -> dict | None:
    """Return cached scan results for today and given scope, or None."""
    if _SCAN_CACHE_S3_BUCKET:
        return _get_cached_results_s3(scope)

    today = date.today().isoformat()
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT results_json, scanned_at FROM scan_results "
            "WHERE scan_date = ? AND scope = ?",
            (today, scope),
        ).fetchone()
        if row is None:
            return None
        results = json.loads(row[0])
        results["scanned_at"] = row[1]
        results["cached"] = True
        return results
    except Exception:
        return None
    finally:
        conn.close()


def save_scan_results(scope: int, results: dict) -> str:
    """Save scan results to cache. Returns the scanned_at timestamp."""
    if _SCAN_CACHE_S3_BUCKET:
        return _save_scan_results_s3(scope, results)

    today = date.today().isoformat()
    scanned_at = datetime.utcnow().isoformat() + "Z"
    conn = _get_conn()
    try:
        conn.execute(
            """INSERT OR REPLACE INTO scan_results
               (scan_date, scope, results_json, scanned_at)
               VALUES (?, ?, ?, ?)""",
            (today, scope, json.dumps(results), scanned_at),
        )
        conn.commit()
    except Exception as exc:
        log.warning("Failed to cache scan results: %s", exc)
    finally:
        conn.close()
    return scanned_at
