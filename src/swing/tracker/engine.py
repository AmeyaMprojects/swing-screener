"""Outcome engine — decide how a pick exits, given the daily bars after it.

Pure functions, no I/O. Shared by the backtest and the forward tracker so both
apply exactly the same trade rules:

- Entry is the listed entry price (close of the pick-date bar).
- Exit at T2 or stop; T1 is only recorded.
- A bar that opens beyond a level fills at the open (gaps).
- A bar touching both stop and T2 counts as a stop (conservative).
- No exit after ``max_hold`` trading days → exit at that day's close.
"""

from __future__ import annotations

import pandas as pd

from swing.config import TRACK_MAX_HOLD_DAYS, TRACK_MAX_ENTRY_GAP

_HALF_DAY = pd.Timedelta(hours=12)


def bar_date(ts: pd.Timestamp) -> str:
    """Calendar date of a daily bar, as YYYY-MM-DD.

    Daily bars are stamped at local midnight, but the OHLCV cache round-trips them
    through UTC (IST midnight comes back as 18:30Z the previous day). Shifting by
    12h lands inside the right local day for any offset within ±12h.
    """
    return (ts + _HALF_DAY).date().isoformat()


def bars_after(df: pd.DataFrame, pick_date: str) -> pd.DataFrame:
    """Bars strictly after the pick date."""
    dates = [bar_date(ts) for ts in df.index]
    mask = [d > pick_date for d in dates]
    return df[mask]


def in_entry_prices(df: pd.DataFrame, entry_date: str, entry: float) -> pd.DataFrame | None:
    """Bars in the same price terms as a level stored on ``entry_date``.

    Yahoo divides all older prices when a stock splits, but stored entry, stop and
    targets stay as listed. Undo every split dated after the entry so they compare.
    Returns None when the entry-day close still doesn't match the entry (a split
    Yahoo hasn't listed or applied yet, a demerger): the outcome can't be trusted.
    """
    dates = [bar_date(ts) for ts in df.index]
    factor = 1.0
    if "Stock Splits" in df.columns:
        for day, ratio in zip(dates, df["Stock Splits"]):
            if day > entry_date and ratio > 0:
                factor *= float(ratio)
    if factor != 1.0:
        df = df.copy()
        prices = ["Open", "High", "Low", "Close"]
        df[prices] = df[prices] * factor

    if entry_date in dates:
        close = float(df["Close"].iloc[dates.index(entry_date)])
        if abs(close / entry - 1) > TRACK_MAX_ENTRY_GAP:
            return None
    return df


def _pct(price: float, entry: float) -> float:
    return round((price - entry) / entry * 100, 4)


def _r_multiple(price: float, entry: float, risk: float) -> float | None:
    """Return in units of initial risk; undefined (None) when stop is at or above entry."""
    return round((price - entry) / risk, 4) if risk > 0 else None


def simulate(
    entry: float,
    stop: float,
    t1: float,
    t2: float,
    bars: pd.DataFrame,
    max_hold: int = TRACK_MAX_HOLD_DAYS,
) -> dict:
    """Walk ``bars`` (strictly after the pick date) and return the pick's outcome.

    Keys: status ('closed'|'open'), exit_reason ('target'|'stop'|'timeout'|None),
    exit_date, exit_price, days_held, t1_hit_date, mfe_pct, mae_pct, return_pct,
    r_multiple. Those measure from the listed entry. fill_price / fill_date /
    fill_return_pct measure from the first bar's open, the earliest real fill after an
    after-close scan; mark_date is the exit day, or the last bar. Open picks report unrealized return at the last close.
    r_multiple is None when there is no risk to measure (stop at or above entry).
    """
    risk = entry - stop
    max_high = entry
    min_low = entry
    t1_hit_date = None
    last_close = entry
    days = 0
    last_date = None
    fill_price = fill_date = None
    if len(bars):
        fill_price, fill_date = float(bars["Open"].iloc[0]), bar_date(bars.index[0])

    def from_fill(price: float, mark_date: str | None) -> dict:
        return {
            "fill_price": fill_price,
            "fill_date": fill_date,
            "mark_date": mark_date,
            "fill_return_pct": _pct(price, fill_price) if fill_price else None,
        }

    for days, (ts, bar) in enumerate(bars.iloc[:max_hold].iterrows(), start=1):
        o, h, l, c = float(bar["Open"]), float(bar["High"]), float(bar["Low"]), float(bar["Close"])
        max_high = max(max_high, h)
        min_low = min(min_low, l)
        last_close = c
        last_date = bar_date(ts)

        exit_reason = exit_price = None
        if o <= stop:
            exit_reason, exit_price = "stop", o
        elif o >= t2:
            exit_reason, exit_price = "target", o
        elif l <= stop:
            exit_reason, exit_price = "stop", stop
        elif h >= t2:
            exit_reason, exit_price = "target", t2
        elif days == max_hold:
            exit_reason, exit_price = "timeout", c

        if t1_hit_date is None and h >= t1 and exit_reason != "stop":
            t1_hit_date = bar_date(ts)

        if exit_reason is not None:
            return {
                "status": "closed",
                "exit_reason": exit_reason,
                "exit_date": bar_date(ts),
                "exit_price": exit_price,
                "days_held": days,
                "t1_hit_date": t1_hit_date,
                "mfe_pct": _pct(max_high, entry),
                "mae_pct": _pct(min_low, entry),
                "return_pct": _pct(exit_price, entry),
                "r_multiple": _r_multiple(exit_price, entry, risk),
                **from_fill(exit_price, bar_date(ts)),
            }

    return {
        "status": "open",
        "exit_reason": None,
        "exit_date": None,
        "exit_price": None,
        "days_held": days,
        "t1_hit_date": t1_hit_date,
        "mfe_pct": _pct(max_high, entry),
        "mae_pct": _pct(min_low, entry),
        "return_pct": _pct(last_close, entry),
        "r_multiple": _r_multiple(last_close, entry, risk),
        **from_fill(last_close, last_date),
    }
