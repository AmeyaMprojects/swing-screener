"""Score-threshold report: are picks with score ≥ S profitable?"""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

from swing.config import TRACK_MIN_TRADES, TRACK_NOTIONAL


def _net(pick: dict, cost_pct: float) -> tuple[float, float]:
    """(net return %, net R) after a round-trip cost."""
    net = pick["return_pct"] - cost_pct
    risk_pct = (pick["entry"] - pick["stop"]) / pick["entry"] * 100
    return net, net / risk_pct


def _stats(picks: list[dict], cost_pct: float) -> dict:
    n = len(picks)
    if n == 0:
        return {"n": 0, "win_rate": None, "target_rate": None, "avg_return": None,
                "avg_r": None, "total_pnl": 0.0, "avg_days": None}
    nets = [_net(p, cost_pct) for p in picks]
    pnl = sum(TRACK_NOTIONAL.get(p["currency"], 0) * net / 100 for p, (net, _) in zip(picks, nets))
    return {
        "n": n,
        "win_rate": 100 * sum(1 for net, _ in nets if net > 0) / n,
        "target_rate": 100 * sum(1 for p in picks if p["exit_reason"] == "target") / n,
        "avg_return": sum(net for net, _ in nets) / n,
        "avg_r": sum(r for _, r in nets) / n,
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


def find_threshold(rows: list[dict], min_trades: int = TRACK_MIN_TRADES) -> int | None:
    """Lowest S where picks with score ≥ S have positive expectancy (avg R) over at
    least ``min_trades`` closed trades. None if no such S."""
    for r in rows:
        if r["n"] >= min_trades and r["avg_r"] is not None and r["avg_r"] > 0:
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
    color = "green" if avg_r and avg_r > 0 else "red" if avg_r is not None else "dim"
    table.add_row(
        label, str(r["n"]), _fmt(r["win_rate"], ".1f", "%"), _fmt(r["target_rate"], ".1f", "%"),
        _fmt(r["avg_return"], "+.2f", "%"), f"[{color}]{_fmt(avg_r, '+.2f')}[/]",
        _money(r["total_pnl"], currency), _fmt(r["avg_days"], ".1f"),
    )


def _new_table(title: str, first_col: str):
    from rich.table import Table

    table = Table(title=title, title_style="bold", border_style="bright_blue")
    for col in (first_col, "Trades", "Win %", "Hit T2 %", "Avg ret", "Avg R", "Total P&L", "Avg days"):
        table.add_column(col, justify="right")
    return table


def print_report(picks: list[dict], cost_pct: float = 0.0, title: str = "", note: str = "") -> None:
    """Rich report, one section per market."""
    from rich.console import Console

    console = Console()
    if not picks:
        console.print("[yellow]No picks tracked yet.[/]")
        return

    by_market: dict[str, list[dict]] = defaultdict(list)
    for p in picks:
        by_market[p["market"]].append(p)

    for market, mp in sorted(by_market.items()):
        currency = mp[0]["currency"]
        closed = _closed(mp)
        notional = TRACK_NOTIONAL.get(currency, 0)
        console.rule(f"[bold cyan]{title} — {market}")
        console.print(
            f"{len(closed)} closed, {len(mp) - len(closed)} open · "
            f"P&L at {currency}{notional:,} per trade · cost {cost_pct}% round trip"
        )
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
                f"[bold red]No score threshold is profitable[/] "
                f"(needs ≥{TRACK_MIN_TRADES} closed trades with positive avg R)."
            )
        else:
            r = next(x for x in rows if x["s"] == s)
            scope = "All picks" if s == 0 else f"Picks with score ≥ {s}"
            console.print(
                f"[bold green]{scope} are profitable[/] — avg R {r['avg_r']:+.2f} over "
                f"{r['n']} trades (lowest S with ≥{TRACK_MIN_TRADES} trades and avg R > 0)."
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
