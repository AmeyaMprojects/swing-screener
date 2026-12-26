"""Score-threshold report: are picks with score ≥ S profitable?"""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

from swing.config import TRACK_COST_PCT, TRACK_MIN_TRADES, TRACK_NOTIONAL


def _net(pick: dict, cost_pct: float) -> tuple[float, float]:
    """(net return %, net R) after a round-trip cost, bought at the next open.

    Picks without a fill (old backtest runs) fall back to the listed entry."""
    gross = pick.get("fill_return_pct")
    net = (pick["return_pct"] if gross is None else gross) - cost_pct
    risk_pct = (pick["entry"] - pick["stop"]) / pick["entry"] * 100
    return net, net / risk_pct


def _stats(picks: list[dict], cost_pct: float) -> dict:
    n = len(picks)
    if n == 0:
        return {"n": 0, "win_rate": None, "target_rate": None, "avg_return": None,
                "avg_r": None, "avg_excess": None, "total_pnl": 0.0, "avg_days": None}
    nets = [_net(p, cost_pct) for p in picks]
    excess = [net - p["market_pct"] for p, (net, _) in zip(picks, nets)
              if p.get("market_pct") is not None]
    pnl = sum(TRACK_NOTIONAL.get(p["currency"], 0) * net / 100 for p, (net, _) in zip(picks, nets))
    return {
        "n": n,
        "win_rate": 100 * sum(1 for net, _ in nets if net > 0) / n,
        "target_rate": 100 * sum(1 for p in picks if p["exit_reason"] == "target") / n,
        "avg_return": sum(net for net, _ in nets) / n,
        "avg_r": sum(r for _, r in nets) / n,
        "avg_excess": sum(excess) / len(excess) if excess else None,  # vs market, same days
        "total_pnl": round(pnl, 2),
        "avg_days": sum(p["days_held"] for p in picks) / n,
    }


def _closed(picks: list[dict]) -> list[dict]:
    return [p for p in picks if p["status"] == "closed"]


def threshold_table(picks: list[dict], cost_pct: float = 0.0, step: int = 5) -> list[dict]:
    """One row per S = 0, step, … < 100: stats over closed picks with score ≥ S."""
    closed = _closed(picks)
    return [
        {"s": s, **_stats([p for p in closed if p["score"] >= s], cost_pct)}
        for s in range(0, 100, step)
    ]


def bucket_table(picks: list[dict], cost_pct: float = 0.0, width: int = 10) -> list[dict]:
    """One row per score band [lo, lo+width); the top band includes 100."""
    closed = _closed(picks)
    rows = []
    for lo in range(0, 100, width):
        hi = lo + width
        band = [p for p in closed if lo <= p["score"] < hi or (hi >= 100 and p["score"] == 100)]
        rows.append({"label": f"{lo}–{hi}", "lo": lo, **_stats(band, cost_pct)})
    return rows


def find_threshold(
    rows: list[dict], min_trades: int = TRACK_MIN_TRADES, beat_market: bool = True
) -> int | None:
    """Lowest S where picks with score ≥ S have positive expectancy (avg R) over at
    least ``min_trades`` closed trades, and also beat the market over the same days
    (where that is known) unless ``beat_market`` is False. None if no such S."""
    for r in rows:
        if r["n"] >= min_trades and r["avg_r"] is not None and r["avg_r"] > 0:
            excess = r.get("avg_excess")
            if beat_market and excess is not None and excess <= 0:
                continue
            return r["s"]
    return None


def losing_bands(buckets: list[dict], min_trades: int = TRACK_MIN_TRADES) -> list[dict]:
    """Score bands with negative expectancy over at least ``min_trades`` trades."""
    return [b for b in buckets if b["n"] >= min_trades and b["avg_r"] is not None and b["avg_r"] < 0]


# ── Rendering ──

def _fmt(v, spec: str, suffix: str = "") -> str:
    return "—" if v is None else f"{v:{spec}}{suffix}"


def _money(v: float, currency: str) -> str:
    return f"{'-' if v < 0 else ''}{currency}{abs(v):,.0f}"


def _add_row(table, label: str, r: dict, currency: str) -> None:
    avg_r = r["avg_r"]
    excess = r["avg_excess"]
    ex_color = "green" if excess and excess > 0 else "red" if excess is not None else "dim"
    color = "green" if avg_r and avg_r > 0 else "red" if avg_r is not None else "dim"
    table.add_row(
        label, str(r["n"]), _fmt(r["win_rate"], ".1f", "%"), _fmt(r["target_rate"], ".1f", "%"),
        _fmt(r["avg_return"], "+.2f", "%"), f"[{color}]{_fmt(avg_r, '+.2f')}[/]",
        f"[{ex_color}]{_fmt(excess, '+.2f', '%')}[/]",
        _money(r["total_pnl"], currency), _fmt(r["avg_days"], ".1f"),
    )


def _new_table(title: str, first_col: str):
    from rich.table import Table

    table = Table(title=title, title_style="bold", border_style="bright_blue")
    for col in (first_col, "Trades", "Win %", "T2 %", "Avg net", "Avg R", "vs mkt", "P&L", "Days"):
        table.add_column(col, justify="right")
    return table


def print_report(
    picks: list[dict], cost_pct: float | None = None, title: str = "", note: str = ""
) -> None:
    """Rich report, one section per market. ``cost_pct`` None = the market's default."""
    from rich.console import Console

    console = Console()
    if not picks:
        console.print("[yellow]No picks tracked yet.[/]")
        return

    by_market: dict[str, list[dict]] = defaultdict(list)
    for p in picks:
        by_market[p["market"]].append(p)

    cost_override = cost_pct
    for market, mp in sorted(by_market.items()):
        currency = mp[0]["currency"]
        cost_pct = TRACK_COST_PCT.get(currency, 0.0) if cost_override is None else cost_override
        closed = _closed(mp)
        notional = TRACK_NOTIONAL.get(currency, 0)
        console.rule(f"[bold cyan]{title} — {market}")
        console.print(
            f"{len(closed)} closed, {len(mp) - len(closed)} open · "
            f"P&L at {currency}{notional:,} per trade · bought next open · "
            f"cost {cost_pct}% round trip"
        )
        no_fill = sum(1 for p in closed if p.get("fill_return_pct") is None)
        if no_fill:
            console.print(f"[yellow]{no_fill} closed picks have no next-open fill; "
                          f"listed entry used for them.[/]")
        still_open = [p for p in mp if p["status"] == "open" and p.get("fill_return_pct") is not None]
        if still_open:
            o = _stats(still_open, cost_pct)
            console.print(f"Open picks at last close: avg {o['avg_return']:+.2f}%, "
                          f"vs market {_fmt(o['avg_excess'], '+.2f', '%')} (not in the tables)")
        if not closed:
            console.print("[yellow]No closed picks yet — nothing to score.[/]")
            if note:
                console.print(f"[dim]{note}[/]")
            console.print()
            continue

        rows = threshold_table(mp, cost_pct)
        t = _new_table("Score ≥ S", "S")
        prev_n = None
        for r in rows:
            if r["n"] == 0 or r["n"] == prev_n:
                continue  # identical to the row above, or empty
            _add_row(t, "all" if prev_n is None else str(r["s"]), r, currency)
            prev_n = r["n"]
        console.print(t)

        buckets = bucket_table(mp, cost_pct)
        b = _new_table("Score bands", "Score")
        for r in buckets:
            if r["n"]:
                _add_row(b, r["label"], r, currency)
        console.print(b)

        s = find_threshold(rows)
        if s is None:
            console.print(
                f"[bold red]No score threshold makes money and beats the market[/] "
                f"after costs (needs ≥{TRACK_MIN_TRADES} closed trades)."
            )
            absolute = find_threshold(rows, beat_market=False)
            if absolute is not None:
                r = next(x for x in rows if x["s"] == absolute)
                console.print(
                    f"[yellow]Score ≥ {absolute} makes money (avg R {r['avg_r']:+.2f}) but trails "
                    f"the market by {-r['avg_excess']:.2f}% per trade over the same days.[/]"
                )
        else:
            r = next(x for x in rows if x["s"] == s)
            scope = "All picks" if s == 0 else f"Picks with score ≥ {s}"
            console.print(
                f"[bold green]{scope} are profitable[/] — avg R {r['avg_r']:+.2f} over "
                f"{r['n']} trades (lowest S with ≥{TRACK_MIN_TRADES} trades, avg R > 0 "
                f"and ahead of the market)."
            )
        for band in losing_bands(buckets):
            console.print(
                f"[red]Losing band {band['label']}[/]: avg R {band['avg_r']:+.2f} over {band['n']} trades."
            )
        if note:
            console.print(f"[dim]{note}[/]")
        console.print()


def export_csv(picks: list[dict], path: Path | str) -> None:
    if not picks:
        Path(path).write_text("")
        return
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(picks[0].keys()))
        writer.writeheader()
        writer.writerows(picks)
