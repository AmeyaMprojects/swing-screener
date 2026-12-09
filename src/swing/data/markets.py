"""Market name → stock-list loader, and per-market currency/price floor."""

from __future__ import annotations

from swing.config import MIN_PRICE, MIN_PRICE_US
from swing.data.nifty_indices import (
    get_nifty100_stocks,
    get_nifty200_stocks,
    get_nifty50_stocks,
    get_nifty500_stocks,
)
from swing.data.us_stocks import get_dow30_stocks, get_nasdaq100_stocks, get_sp500_stocks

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


def currency_for(market: str) -> str:
    return "$" if market in US_MARKETS else "₹"


def min_price_for(market: str) -> float:
    return MIN_PRICE_US if market in US_MARKETS else MIN_PRICE
