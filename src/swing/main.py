"""CLI entry point for the swing trading screener."""

from __future__ import annotations

import time

from rich.console import Console
from rich.panel import Panel
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text

from swing.analysis.indicators import compute_indicators
from swing.analysis.levels import compute_levels
from swing.analysis.scorer import compute_score, rank_candidates
from swing.analysis.signals import detect_signals
from swing.data.cache import clear_old_cache
from swing.data.fetcher import fetch_ohlcv
from swing.config import MIN_PRICE, MIN_PRICE_US, TRACK_MAX_HOLD_DAYS
from swing.data.nifty_indices import (
    get_nifty100_stocks,
    get_nifty200_stocks,
    get_nifty50_stocks,
    get_nifty500_stocks,
)
from swing.data.us_stocks import get_dow30_stocks, get_nasdaq100_stocks, get_sp500_stocks
from swing.tracker.engine import bar_date
from swing.tracker.store import record_live_picks
from swing.utils.logger import get_logger

log = get_logger(__name__)
console = Console()


def _signal_icons(signals: dict) -> str:
    """Render signal flags as colored icons."""
    icons = {
        "ema_aligned": ("📈", "EMA"),
        "rsi_recovery": ("📊", "RSI"),
        "macd_crossover": ("🔀", "MACD"),
        "support_bounce": ("🔄", "SUP"),
        "volume_surge": ("📢", "VOL"),
    }
    parts = []
    for key, (icon, label) in icons.items():
        if signals.get(key):
            parts.append(f"{icon}{label}")
    return " ".join(parts)


def run_screener(market: str = "nifty_500", max_stocks: int | None = None) -> list[dict]:
    """Run the full screener pipeline and return ranked candidates."""
    market_fetchers = {
        "nifty_50": get_nifty50_stocks,
        "nifty_100": get_nifty100_stocks,
        "nifty_200": get_nifty200_stocks,
        "nifty_500": get_nifty500_stocks,
        "dow_30": get_dow30_stocks,
        "nasdaq_100": get_nasdaq100_stocks,
        "sp_500": get_sp500_stocks,
    }
    
    us_markets = {"dow_30", "nasdaq_100", "sp_500"}

    fetcher = market_fetchers.get(market)
    if not fetcher:
        console.print(f"[red]❌ Unknown market: {market}[/]")
        console.print(f"[dim]Available: {', '.join(market_fetchers.keys())}[/]")
        return []

    console.print(
        Panel(
            f"[bold cyan]🔍 Swing Trading Screener — {market}[/]\n"
            "[dim]Scanning for swing trade opportunities...[/]",
            border_style="cyan",
        )
    )

    # Step 1: Get stock list
    console.print(f"\n[bold yellow]Step 1:[/] Fetching {market} stock list...")
    stocks = fetcher()
    if not stocks:
        console.print("[red]❌ Could not load stock list. Exiting.[/]")
        return []
    console.print(f"  [green]✓[/] Loaded [bold]{len(stocks)}[/] stocks\n")

    if max_stocks:
        stocks = stocks[:max_stocks]

    # Step 2: Clear old cache
    clear_old_cache()

    # Step 3: Scan each stock
    console.print("[bold yellow]Step 2:[/] Scanning stocks (downloading + analyzing)...\n")
    candidates: list[dict] = []
    skipped = 0
    filtered = 0

    with Progress(
        TextColumn("[bold blue]{task.fields[ticker]}"),
        BarColumn(bar_width=40),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Scanning...", total=len(stocks), ticker="")

        for stock_info in stocks:
            ticker = stock_info["yf_ticker"]
            symbol = stock_info["symbol"]
            progress.update(task, ticker=symbol)

            # Fetch data
            df = fetch_ohlcv(ticker)
            if df is None or len(df) < 50:
                skipped += 1
                progress.advance(task)
                continue

            # Compute indicators
            df = compute_indicators(df)

            # Detect signals
            min_price = MIN_PRICE_US if market in us_markets else MIN_PRICE
            result = detect_signals(df, min_price=min_price)

            if not result.get("passed"):
                if result.get("reason") == "filter_failed":
                    filtered += 1
                else:
                    skipped += 1
                progress.advance(task)
                continue

            # Compute levels
            levels = compute_levels(result)
            if levels is None:
                filtered += 1
                progress.advance(task)
                continue

            # Score
            score_result = compute_score(result, levels)

            # Build candidate
            candidates.append(
                {
                    "symbol": symbol,
                    "company": stock_info["company"],
                    "industry": stock_info["industry"],
                    "ticker": ticker,
                    "yf_ticker": ticker,
                    "pick_date": bar_date(df.index[-1]),
                    "score": score_result["total"],
                    "score_breakdown": score_result["factors"],
                    "signals": result["signals"],
                    "signal_count": result["signal_count"],
                    "latest": result["latest"],
                    "levels": levels,
                    "supports": result.get("supports", []),
                    "resistances": result.get("resistances", []),
                }
            )

            progress.advance(task)

    # Step 4: Rank
    candidates = rank_candidates(candidates)

    console.print(
        f"\n  [green]✓[/] Scan complete: "
        f"[bold green]{len(candidates)}[/] candidates found, "
        f"{filtered} filtered, {skipped} skipped\n"
    )

    # Step 5: Record picks for the outcome tracker (never breaks the scan)
    try:
        currency = "$" if market in us_markets else "₹"
        added = record_live_picks(candidates, market, currency)
        console.print(f"  [dim]Tracker: {added} new picks recorded[/]\n")
    except Exception as exc:
        log.warning("Could not record picks for tracker: %s", exc)

    return candidates


def display_results(candidates: list[dict], currency: str = "₹") -> None:
    """Display results in a rich table."""
    if not candidates:
        console.print(
            Panel("[yellow]No swing trade candidates found today.[/]", border_style="yellow")
        )
        return

    table = Table(
        title="🎯 Swing Trade Candidates",
        title_style="bold green",
        border_style="bright_blue",
        show_lines=True,
        pad_edge=True,
    )

    table.add_column("#", style="dim", width=3, justify="right")
    table.add_column("Symbol", style="bold cyan", width=12)
    table.add_column("Company", width=20, overflow="ellipsis")
    table.add_column("Score", justify="center", width=7)
    table.add_column(f"CMP ({currency})", justify="right", width=10)
    table.add_column(f"Entry ({currency})", justify="right", width=10)
    table.add_column(f"Stop Loss ({currency})", justify="right", width=12)
    table.add_column(f"Target ({currency})", justify="right", width=10)
    table.add_column("R:R", justify="center", width=5)
    table.add_column("Signals", width=24)
    table.add_column("RSI", justify="center", width=6)

    for i, c in enumerate(candidates, 1):
        lvl = c["levels"]
        latest = c["latest"]

        # Color score
        score = c["score"]
        if score >= 70:
            score_str = f"[bold green]{score}[/]"
        elif score >= 50:
            score_str = f"[yellow]{score}[/]"
        else:
            score_str = f"[dim]{score}[/]"

        # Color R:R
        rr = lvl["risk_reward"]
        if rr >= 3:
            rr_str = f"[bold green]{rr}[/]"
        else:
            rr_str = f"[green]{rr}[/]"

        rsi_val = latest.get("rsi")
        rsi_str = f"{rsi_val:.0f}" if rsi_val else "—"

        table.add_row(
            str(i),
            c["symbol"],
            c["company"][:20],
            score_str,
            f"{latest['close']:.2f}",
            f"{lvl['entry']:.2f}",
            f"[red]{lvl['stop_loss']:.2f}[/]",
            f"[green]{lvl['primary_target']:.2f}[/]",
            rr_str,
            _signal_icons(c["signals"]),
            rsi_str,
        )

    console.print(table)

    # Legend
    console.print(
        "\n[dim]Signals: 📈 EMA Aligned  │  📊 RSI Recovery  │  "
        "🔀 MACD Crossover  │  🔄 Support Bounce  │  📢 Volume Surge[/]"
    )
    console.print(
        "[dim]CMP = Current Market Price  │  R:R = Risk:Reward Ratio  │  "
        "Min R:R = 2.0[/]\n"
    )


def _money(v: float | None, cur: str) -> str:
    if v is None:
        return "—"
    sign = "-" if v < 0 else "+" if v > 0 else ""
    color = "green" if v > 0 else "red" if v < 0 else "white"
    return f"[{color}]{sign}{cur}{abs(v):,.0f}[/]"


def _r_str(r: float | None) -> str:
    if r is None:
        return "—"
    return f"[{'green' if r > 0 else 'red' if r < 0 else 'white'}]{r:+.2f}R[/]"


def _print_journal(data: dict) -> None:
    """Rich view of the trade journal: open positions marked to market, then closed."""
    stats = data["stats"]
    cur = (data["open"] + data["closed"] or [{"currency": "₹"}])[0]["currency"]
    win = "—" if stats["win_rate"] is None else f"{stats['win_rate']}%"
    console.print(Panel(
        f"Open [bold]{stats['open_count']}[/] · capital {cur}{stats['capital_deployed']:,.0f} · "
        f"open P&L {_money(stats['unrealized_pnl'], cur)}\n"
        f"Closed [bold]{stats['closed_count']}[/] · win rate {win} · avg {_r_str(stats['avg_r'])} · "
        f"realized {_money(stats['total_pnl'], cur)}\n"
        f"[bold]Net P&L {_money(stats['net_pnl'], cur)}[/]",
        title="📒 Trade Journal", border_style="cyan",
    ))

    if data["open"]:
        t = Table(title="Open positions", border_style="bright_blue")
        for col in ("Symbol", "Entry date", "Days", "Entry", "Last", "P&L", "Return",
                    "To target", "To stop"):
            t.add_column(col, justify="right")
        for r in data["open"]:
            if r["ltp"] is None:
                t.add_row(r["symbol"], r["entry_date"], "—", f"{r['entry_price']:.2f}",
                          "no data", "—", "—", "—", "—")
                continue
            t.add_row(
                r["symbol"], r["entry_date"], str(r["held_days"]), f"{r['entry_price']:.2f}",
                f"{r['ltp']:.2f}", _money(r["unrealized_pnl"], r["currency"]),
                f"{r['return_pct']:+.2f}% {_r_str(r['r_multiple'])}",
                f"[green]{r['to_target_pct']:.1f}%[/]", f"[red]{r['to_stop_pct']:.1f}%[/]",
            )
        console.print(t)

    if data["closed"]:
        t = Table(title="Closed trades", border_style="bright_blue")
        for col in ("Symbol", "Entry date", "Exit date", "Days", "Entry", "Exit", "Reason",
                    "R", "P&L"):
            t.add_column(col, justify="right")
        for r in data["closed"]:
            t.add_row(
                r["symbol"], r["entry_date"], r["exit_date"] or "—",
                "—" if r["held_days"] is None else str(r["held_days"]),
                f"{r['entry_price']:.2f}", f"{r['exit_price']:.2f}", r["exit_reason"] or "—",
                _r_str(r["r_multiple"]), _money(r["pnl"], r["currency"]),
            )
        console.print(t)

    if not data["open"] and not data["closed"]:
        console.print("[dim]No trades logged yet — use “Log trade” on the dashboard.[/]")


def _run_tracker_command(args) -> None:
    """Dispatch `swing backtest | track | journal | report`."""
    from swing.tracker import store

    if args.command == "backtest":
        from swing.tracker.backtest import run_backtest

        start = time.time()
        run_id = run_backtest(
            args.market, years=args.years, max_stocks=args.max_stocks,
            max_hold=args.max_hold, workers=args.workers,
        )
        console.print(f"[dim]Completed in {time.time() - start:.1f}s — "
                      f"see results: swing report --run-id {run_id}[/]")

    elif args.command == "track":
        from swing.tracker.live import update_live_picks

        updated, closed = update_live_picks()
        console.print(f"[green]✓[/] Updated {updated} open live picks, {closed} closed")

    elif args.command == "journal":
        from swing import journal

        _print_journal(journal.list_trades())

    elif args.command == "report":
        from swing.tracker.report import export_csv, print_report

        conn = store.connect()
        picks = store.load_picks(conn, args.source, market=args.market, run_id=args.run_id)
        conn.close()
        if args.source == "backtest":
            title = f"Backtest run {picks[0]['run_id']}" if picks else "Backtest"
            note = ("Backtest uses today's index members — stocks that dropped out are "
                    "missing, which flatters results. Market = equal-weight average of "
                    "the same stocks.")
        else:
            title, note = "Live picks", (
                "Run `swing track` first to bring open picks up to date. Market = the "
                "matching index (price only, no dividends).")
        print_report(picks, cost_pct=args.cost_pct, title=title, note=note)
        if args.csv:
            export_csv(picks, args.csv)
            console.print(f"[green]✓[/] Wrote {len(picks)} picks to {args.csv}")


def main():
    """Main entry point."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Swing Trading Screener — Multi-Market",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-m", "--market",
        type=str,
        default="nifty_500",
        help="Market to scan: nifty_50, nifty_100, nifty_200, nifty_500, dow_30, nasdaq_100, sp_500",
    )
    parser.add_argument(
        "-n", "--max-stocks",
        type=int,
        default=None,
        help="Limit scan to first N stocks (for testing)",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Launch web dashboard instead of CLI output",
    )

    # Optional subcommands for the trade outcome tracker; plain `swing` still scans.
    sub = parser.add_subparsers(dest="command")

    bt = sub.add_parser("backtest", help="Replay the screener on past days and track every pick")
    bt.add_argument("-m", "--market", default="nifty_500")
    bt.add_argument("--years", type=int, default=5, help="Years of history (default 5)")
    bt.add_argument("-n", "--max-stocks", type=int, default=None)
    bt.add_argument("--max-hold", type=int, default=TRACK_MAX_HOLD_DAYS,
                    help=f"Time-out in trading days (default {TRACK_MAX_HOLD_DAYS})")
    bt.add_argument("--workers", type=int, default=None)

    sub.add_parser("track", help="Update open live picks with new bars")
    sub.add_parser("journal", help="How your logged trades are faring")

    rp = sub.add_parser("report", help="P&L by score threshold")
    rp.add_argument("--source", choices=["backtest", "live"], default="backtest")
    rp.add_argument("-m", "--market", default=None)
    rp.add_argument("--run-id", type=int, default=None, help="Backtest run (default latest)")
    rp.add_argument("--cost-pct", type=float, default=None,
                    help="Round-trip cost %% subtracted from each trade "
                         "(default 0.25 India, 0.10 US)")
    rp.add_argument("--csv", default=None, help="Also write the picks to this CSV path")

    args = parser.parse_args()

    if args.command:
        _run_tracker_command(args)
        return

    if args.web:
        from swing.web.app import start_server
        start_server()
        return

    start = time.time()
    candidates = run_screener(market=args.market, max_stocks=args.max_stocks)
    
    us_markets = {"dow_30", "nasdaq_100", "sp_500"}
    currency = "$" if args.market in us_markets else "₹"
    
    display_results(candidates, currency=currency)
    elapsed = time.time() - start
    console.print(f"[dim]Completed in {elapsed:.1f}s[/]")


if __name__ == "__main__":
    main()
