"""FastAPI web application for the swing trading dashboard."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from swing.analysis.indicators import compute_indicators
from swing.analysis.levels import compute_levels
from swing.analysis.scorer import compute_score, rank_candidates
from swing.analysis.signals import detect_signals
from swing.data.cache import (
    clear_old_cache,
    get_cached_results,
    save_scan_results,
)
from swing.data.fetcher import fetch_ohlcv
from swing.config import MIN_PRICE, MIN_PRICE_US, SCAN_CACHE_TTL_MINUTES, WARMUP_DAYS
from swing import journal
from swing.tracker.engine import bar_date
from swing.tracker.store import record_live_picks
from swing.data.nifty_indices import (
    get_nifty100_stocks,
    get_nifty200_stocks,
    get_nifty50_stocks,
    get_nifty500_stocks,
)
from swing.data.us_stocks import get_dow30_stocks, get_nasdaq100_stocks, get_sp500_stocks
from swing.utils.logger import get_logger

log = get_logger(__name__)

# On Lambda, requests arrive through API Gateway which hard-caps the request/response
# cycle at 30s — too short for full-universe scans (nifty_500, sp_500 can take minutes).
# Detect Lambda via the env var the runtime always sets, and run those scans as an
# async self-invoke instead, with the frontend polling /api/results for completion.
ON_LAMBDA = "AWS_LAMBDA_FUNCTION_NAME" in os.environ

MARKET_FETCHERS = {
    "nifty_50": get_nifty50_stocks,
    "nifty_100": get_nifty100_stocks,
    "nifty_200": get_nifty200_stocks,
    "nifty_500": get_nifty500_stocks,
    "dow_30": get_dow30_stocks,
    "nasdaq_100": get_nasdaq100_stocks,
    "sp_500": get_sp500_stocks,
}
US_MARKETS = {"dow_30", "nasdaq_100", "sp_500"}

app = FastAPI(title="Swing Trading Screener", version="0.1.0")

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def index():
    """Serve the dashboard."""
    html_path = STATIC_DIR / "index.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


def _cache_is_fresh(scanned_at: str | None) -> bool:
    """True if scanned_at is within SCAN_CACHE_TTL_MINUTES of now."""
    if not scanned_at:
        return False
    try:
        scanned = datetime.fromisoformat(scanned_at.removesuffix("Z")).replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    age_minutes = (datetime.now(timezone.utc) - scanned).total_seconds() / 60
    return age_minutes < SCAN_CACHE_TTL_MINUTES


@app.get("/api/results")
async def results(market: str = "nifty_500", scope: int = 500):
    """Return cached scan results for today, or null if none exist."""
    cache_key = f"{market}_{scope}"
    cached = get_cached_results(cache_key)
    if cached:
        return JSONResponse(cached)
    return JSONResponse({"cached": False})


def _run_and_save_scan(market: str, max_stocks: int | None) -> dict:
    """Run the screener for a market and cache the results. Can take minutes for
    full-universe scopes — callers on Lambda must invoke this outside the
    request/response cycle (API Gateway hard-caps that at 30s)."""
    scope = max_stocks if max_stocks else 500
    cache_key = f"{market}_{scope}"

    fetcher = MARKET_FETCHERS[market]
    stocks = fetcher()
    if not stocks:
        raise RuntimeError(f"Could not load stock list for {market}")

    if max_stocks:
        stocks = stocks[:max_stocks]

    clear_old_cache()

    candidates = []
    stats = {"total": len(stocks), "scanned": 0, "filtered": 0, "skipped": 0}

    for stock_info in stocks:
        ticker = stock_info["yf_ticker"]
        symbol = stock_info["symbol"]

        df = fetch_ohlcv(ticker)
        if df is None or len(df) < WARMUP_DAYS:
            stats["skipped"] += 1
            stats["scanned"] += 1
            continue

        df = compute_indicators(df)
        min_price = MIN_PRICE_US if market in US_MARKETS else MIN_PRICE
        result = detect_signals(df, min_price=min_price)

        if not result.get("passed"):
            stats["filtered"] += 1
            stats["scanned"] += 1
            continue

        levels = compute_levels(result)
        if levels is None:
            stats["filtered"] += 1
            stats["scanned"] += 1
            continue

        score_result = compute_score(result, levels)

        # Get sparkline data (last 30 closes)
        sparkline = df["Close"].tail(30).tolist()

        candidates.append(
            {
                "symbol": symbol,
                "yf_ticker": ticker,
                "pick_date": bar_date(df.index[-1]),
                "company": stock_info["company"],
                "industry": stock_info["industry"],
                "score": score_result["total"],
                "score_breakdown": score_result["factors"],
                "signals": result["signals"],
                "signal_count": result["signal_count"],
                "latest": result["latest"],
                "levels": levels,
                "sparkline": [round(v, 2) for v in sparkline],
            }
        )
        stats["scanned"] += 1

    candidates = rank_candidates(candidates)

    # Build response and cache it
    currency = "$" if market in US_MARKETS else "₹"

    # Record picks for the outcome tracker. Skipped on Lambda (its /tmp and home dir
    # are ephemeral); a recording failure must never break the scan.
    if not ON_LAMBDA:
        try:
            record_live_picks(candidates, market, currency)
        except Exception as exc:
            log.warning("Could not record picks for tracker: %s", exc)
    response_data = {
        "candidates": candidates,
        "stats": stats,
        "count": len(candidates),
        "market": market,
        "currency": currency,
    }

    scanned_at = save_scan_results(cache_key, response_data)
    response_data["scanned_at"] = scanned_at
    response_data["cached"] = False
    return response_data


def _self_invoke_background_scan(market: str, max_stocks: int | None) -> None:
    """Fire an async (Event) invocation of this same Lambda function to run the
    scan outside API Gateway's 30s request timeout."""
    import boto3

    boto3.client("lambda").invoke(
        FunctionName=os.environ["AWS_LAMBDA_FUNCTION_NAME"],
        InvocationType="Event",
        Payload=json.dumps({"_background_scan": {"market": market, "max_stocks": max_stocks}}),
    )


@app.get("/api/scan")
async def scan(market: str = "nifty_500", max_stocks: int | None = None):
    """Run the screener and return JSON results. Caches results for the day.

    On Lambda, full-universe scans can't finish inside API Gateway's 30s cap, so
    the scan is kicked off asynchronously and this returns a "running" status
    immediately — the frontend polls /api/results until it completes.
    """
    scope = max_stocks if max_stocks else 500
    cache_key = f"{market}_{scope}"

    if market not in MARKET_FETCHERS:
        return JSONResponse({"error": f"Unknown market: {market}"}, status_code=400)

    # Check cache first (per market) — only reuse it inside the TTL window
    cached = get_cached_results(cache_key)
    if cached and _cache_is_fresh(cached.get("scanned_at")):
        return JSONResponse(cached)

    if not ON_LAMBDA:
        try:
            response_data = _run_and_save_scan(market, max_stocks)
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=500)
        return JSONResponse(response_data)

    # Note: the fresh-cache check above already covers "a scan is already running
    # and still within the freshness window" — it returns that running status as-is.

    started_at = save_scan_results(cache_key, {"status": "running", "market": market})
    _self_invoke_background_scan(market, max_stocks)
    return JSONResponse({"status": "running", "market": market, "scanned_at": started_at})


@app.get("/api/health")
async def health():
    return {"status": "ok"}


# ── Trade journal ──

@app.post("/api/journal/trades")
async def journal_add_trade(request: Request):
    trade = await request.json()
    required = ["symbol", "market", "currency", "yf_ticker", "entry_price", "stop_loss", "target", "quantity"]
    missing = [f for f in required if trade.get(f) in (None, "")]
    if missing:
        return JSONResponse({"error": f"Missing fields: {', '.join(missing)}"}, status_code=400)
    record = journal.add_trade(trade)
    return JSONResponse(record)


@app.get("/api/journal/trades")
async def journal_list_trades():
    return JSONResponse(journal.list_trades())


@app.patch("/api/journal/trades/{trade_id}/close")
async def journal_close_trade(trade_id: int, request: Request):
    body = await request.json()
    exit_price = body.get("exit_price")
    if exit_price in (None, ""):
        return JSONResponse({"error": "exit_price is required"}, status_code=400)
    record = journal.close_trade(
        trade_id,
        exit_price=float(exit_price),
        exit_date=body.get("exit_date"),
        reason=body.get("reason", "manual"),
    )
    if record is None:
        return JSONResponse({"error": "Trade not found or already closed"}, status_code=404)
    return JSONResponse(record)


@app.get("/api/journal/export.csv")
async def journal_export_csv():
    csv_text = journal.export_csv()
    return PlainTextResponse(
        csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=trade_log.csv"},
    )


def start_server():
    """Start the uvicorn server."""
    import uvicorn
    from swing.config import WEB_HOST, WEB_PORT

    print(f"\n🌐 Dashboard starting at http://localhost:{WEB_PORT}\n")
    uvicorn.run(app, host=WEB_HOST, port=WEB_PORT, log_level="info")


# AWS Lambda entrypoint (via Function URL / API Gateway)
from mangum import Mangum  # noqa: E402

_asgi_handler = Mangum(app)


def handler(event, context):
    """Lambda entrypoint. Background-scan events (self-invoked async by /api/scan
    to escape API Gateway's 30s cap) are handled directly here; everything else
    is a normal HTTP request routed through Mangum/FastAPI."""
    background_scan = event.get("_background_scan")
    if background_scan is not None:
        try:
            _run_and_save_scan(background_scan["market"], background_scan.get("max_stocks"))
        except RuntimeError as exc:
            log.warning("Background scan failed: %s", exc)
        return {"ok": True}
    return _asgi_handler(event, context)
