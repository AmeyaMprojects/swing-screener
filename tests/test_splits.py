"""Stock splits: Yahoo rewrites older prices, stored entry levels stay as listed."""

import pandas as pd
import pytest

from swing import journal
from swing.data import cache, fetcher
from swing.tracker import live, store
from swing.tracker.engine import in_entry_prices

PICK_DATE = "2026-12-11"


def split_bars(split_day=4, ratio=2.0, closes=(50, 51, 52, 51, 52, 53), column=True):
    """Bars from the pick date on, already split-adjusted as Yahoo serves them."""
    idx = pd.bdate_range(PICK_DATE, periods=len(closes), tz="Asia/Kolkata").tz_convert("UTC")
    df = pd.DataFrame(
        {"Open": closes, "High": [c + 1 for c in closes], "Low": [c - 1 for c in closes],
         "Close": closes, "Volume": 1000},
        index=idx,
    ).astype(float)
    if column:
        df["Stock Splits"] = [ratio if i == split_day else 0.0 for i in range(len(closes))]
    return df


def test_split_after_entry_scales_bars_back_to_entry_prices():
    out = in_entry_prices(split_bars(), PICK_DATE, 100.0)
    assert out["Close"].tolist() == [100, 102, 104, 102, 104, 106]
    assert out["Low"].iloc[0] == 98


def test_split_on_or_before_entry_day_is_already_in_the_entry():
    df = split_bars(split_day=0)
    pd.testing.assert_frame_equal(in_entry_prices(df, PICK_DATE, 50.0), df)


def test_unexplained_price_jump_is_refused():
    # Prices halved but no split listed (stale cache, demerger, late Yahoo data).
    assert in_entry_prices(split_bars(column=False), PICK_DATE, 100.0) is None


def candidate():
    return {"symbol": "ABC", "yf_ticker": "ABC.NS", "pick_date": PICK_DATE, "score": 60.0,
            "signals": {"ema_aligned": True},
            "levels": {"entry": 100.0, "stop_loss": 95.0, "target_1": 106.0,
                       "primary_target": 110.0}}


@pytest.mark.parametrize("column, updated, ret", [(True, 1, 6.0), (False, 0, None)])
def test_live_pick_is_not_stopped_out_by_a_split(tmp_path, monkeypatch, column, updated, ret):
    conn = store.connect(tmp_path / "tracker.db")
    store.record_live_picks([candidate()], "nifty_500", "₹", conn=conn)
    monkeypatch.setattr(live, "fetch_ohlcv", lambda t: split_bars(column=column))

    assert live.update_live_picks(conn) == (updated, 0)
    (pick,) = store.load_picks(conn, "live")
    assert pick["status"] == "open"
    assert pick["return_pct"] == ret
    conn.close()


def test_journal_trade_is_not_stopped_out_by_a_split(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "TRADES_DB_PATH", tmp_path / "trades.db")
    monkeypatch.setattr(journal, "LEGACY_TRADES_DB_PATH", tmp_path / "none.db")
    monkeypatch.setattr(journal, "fetch_ohlcv", lambda t: split_bars())
    journal.add_trade({"symbol": "ABC", "market": "nifty_500", "currency": "₹",
                       "yf_ticker": "ABC.NS", "entry_price": 100.0, "stop_loss": 95.0,
                       "target": 110.0, "quantity": 10, "entry_date": PICK_DATE})

    (t,) = journal.list_trades()["open"]
    assert t["unrealized_pnl"] == 60.0


def test_fetch_keeps_splits_through_the_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "DB_PATH", tmp_path / "cache.db")
    raw = split_bars(split_day=58, closes=[50] * 60)
    raw["Dividends"] = 0.0

    class FakeTicker:
        def __init__(self, ticker): pass
        def history(self, **kwargs): return raw

    monkeypatch.setattr(fetcher.yf, "Ticker", FakeTicker)
    fetcher.fetch_ohlcv("ABC.NS")
    cached = fetcher.fetch_ohlcv("ABC.NS")
    assert cached["Stock Splits"].iloc[58] == 2.0
    assert in_entry_prices(cached, PICK_DATE, 100.0)["Close"].iloc[0] == 100.0
