"""What the market did over the days a pick was held.

A pick is bought at the open of its first bar and marked at a close, so the market
is measured the same way: open of the fill day to close of the exit (or last) day.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from swing.tracker.engine import bar_date

# A one-day move beyond this is a data error (missed corporate action), not a return.
_MAX_DAY_MOVE = 0.5


@dataclass
class MarketCurve:
    opens: dict[str, float]
    closes: dict[str, float]

    def move(self, fill_date: str | None, mark_date: str | None) -> float | None:
        """Market return in %, or None when either day is missing."""
        start, end = self.opens.get(fill_date), self.closes.get(mark_date)
        if not start or not end:
            return None
        return round((end / start - 1) * 100, 4)


def index_curve(df: pd.DataFrame | None) -> MarketCurve:
    """Curve of a published index (used for live picks)."""
    if df is None or df.empty:
        return MarketCurve({}, {})
    dates = [bar_date(ts) for ts in df.index]
    return MarketCurve(
        dict(zip(dates, df["Open"].astype(float))), dict(zip(dates, df["Close"].astype(float)))
    )


def universe_curve(frames: list[pd.DataFrame]) -> MarketCurve:
    """Equal-weight average of the backtested stocks themselves.

    Used for the backtest because it shares the backtest's survivorship bias; a
    published index does not, and would make the picks look better than they are.
    """
    opens, closes = {}, {}
    for i, df in enumerate(frames):
        dates = [bar_date(ts) for ts in df.index]
        opens[i] = pd.Series(df["Open"].to_numpy(), index=dates).groupby(level=0).last()
        closes[i] = pd.Series(df["Close"].to_numpy(), index=dates).groupby(level=0).last()
    if not closes:
        return MarketCurve({}, {})
    o, c = pd.DataFrame(opens).sort_index(), pd.DataFrame(closes).sort_index()

    def average(moves: pd.DataFrame) -> pd.Series:
        return moves.where(moves.abs() <= _MAX_DAY_MOVE).mean(axis=1).fillna(0.0)

    close_level = (1 + average(c.pct_change(fill_method=None))).cumprod()
    open_level = close_level / (1 + average(c / o - 1))
    return MarketCurve(open_level.to_dict(), close_level.to_dict())
