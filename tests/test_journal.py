"""Trade journal auto-close: same exit rules as the tracker's outcome engine."""

import pandas as pd
import pytest

from swing import journal

ENTRY_DATE = "2026-12-01"


@pytest.fixture
def bars_by_ticker(tmp_path, monkeypatch):
    """Point the journal at a temp DB and serve synthetic bars instead of yfinance."""
    monkeypatch.setattr(journal, "TRADES_DB_PATH", tmp_path / "trades.db")
    monkeypatch.setattr(journal, "LEGACY_TRADES_DB_PATH", tmp_path / "legacy" / "trades.db")
    frames: dict[str, pd.DataFrame] = {}
    monkeypatch.setattr(journal, "fetch_ohlcv", lambda ticker, use_cache=True: frames.get(ticker))
    return frames


def make_bars(rows, start=ENTRY_DATE, utc_shifted=False):
    """rows: (open, high, low, close) per trading day, starting on ``start``.

    ``utc_shifted`` mimics the OHLCV cache: IST-midnight bars come back as
    18:30Z on the previous calendar day.
    """
    idx = pd.bdate_range(start, periods=len(rows))
    if utc_shifted:
        idx = idx.tz_localize("Asia/Kolkata").tz_convert("UTC")
    return pd.DataFrame(
        [{"Open": o, "High": h, "Low": l, "Close": c, "Volume": 1000} for o, h, l, c in rows],
        index=idx,
    )


def add(symbol="TCS", entry=100.0, stop=90.0, target=120.0, entry_date=ENTRY_DATE):
    return journal.add_trade({
        "symbol": symbol, "market": "nifty_50", "currency": "₹", "yf_ticker": f"{symbol}.NS",
        "entry_price": entry, "stop_loss": stop, "target": target, "quantity": 10,
        "entry_date": entry_date,
    })


def trade(result, trade_id):
    return next(t for t in result["open"] + result["closed"] if t["id"] == trade_id)


def test_past_target_hit_closes_on_hit_day_not_today(bars_by_ticker):
    # Target hit on day 3, then price falls back; latest bar touches nothing.
    bars_by_ticker["TCS.NS"] = make_bars([
        (100, 101, 99, 100),   # 12-01 entry day
        (101, 110, 100, 108),  # 12-02
        (108, 121, 107, 118),  # 12-03 target hit
        (110, 112, 100, 105),  # 12-04
        (105, 106, 101, 103),  # 12-07 latest
    ], utc_shifted=True)
    t = add()

    got = trade(journal.list_trades(), t["id"])

    assert got["status"] == "closed"
    assert got["exit_reason"] == "target"
    assert got["exit_date"] == "2026-12-03"
    assert got["exit_price"] == 120.0
    assert got["pnl"] == 200.0


def test_stop_before_target_closes_as_stop(bars_by_ticker):
    # Stop hit on day 2; target touched later (and on the latest bar) must not win.
    bars_by_ticker["TCS.NS"] = make_bars([
        (100, 101, 99, 100),   # 12-01 entry day
        (99, 100, 89, 92),     # 12-02 stop hit
        (95, 125, 94, 122),    # 12-03 target touched after the stop
    ])
    t = add()

    got = trade(journal.list_trades(), t["id"])

    assert got["status"] == "closed"
    assert got["exit_reason"] == "stop_loss"
    assert got["exit_date"] == "2026-12-02"
    assert got["exit_price"] == 90.0


def test_bar_touching_both_levels_counts_as_stop(bars_by_ticker):
    bars_by_ticker["TCS.NS"] = make_bars([
        (100, 101, 99, 100),   # entry day
        (100, 125, 85, 100),   # touches both
    ])
    t = add()

    got = trade(journal.list_trades(), t["id"])

    assert (got["exit_reason"], got["exit_price"]) == ("stop_loss", 90.0)


def test_gap_through_stop_fills_at_open(bars_by_ticker):
    bars_by_ticker["TCS.NS"] = make_bars([
        (100, 101, 99, 100),
        (85, 88, 80, 86),      # opens below the stop
    ])
    t = add()

    got = trade(journal.list_trades(), t["id"])

    assert (got["exit_reason"], got["exit_date"], got["exit_price"]) == ("stop_loss", "2026-12-02", 85.0)


def test_entry_day_bar_is_ignored_and_untouched_trade_stays_open(bars_by_ticker):
    # Entry-day bar spans both levels, but only bars strictly after entry count.
    bars_by_ticker["TCS.NS"] = make_bars([
        (100, 125, 85, 100),   # entry day
        (100, 110, 95, 105),
        (105, 115, 100, 112),
    ])
    t = add()

    result = journal.list_trades()

    assert trade(result, t["id"])["status"] == "open"
    assert result["stats"]["open_count"] == 1


def test_open_trades_never_time_out(bars_by_ticker):
    # Many quiet bars after entry: manual trades stay open, no time-out exit.
    bars_by_ticker["TCS.NS"] = make_bars([(100, 101, 99, 100)] * 60)
    t = add()

    assert trade(journal.list_trades(), t["id"])["status"] == "open"


def test_breakeven_stop_closes_at_entry(bars_by_ticker):
    # stop == entry (zero risk) must still auto-close on the stop.
    bars_by_ticker["TCS.NS"] = make_bars([(100, 101, 99, 100), (100, 101, 95, 96)])
    t = add(stop=100.0)

    got = trade(journal.list_trades(), t["id"])

    assert (got["exit_reason"], got["exit_date"], got["exit_price"]) == ("stop_loss", "2026-12-02", 100.0)
    assert got["pnl"] == 0.0


def test_one_failing_trade_does_not_block_the_others(bars_by_ticker, monkeypatch):
    bars_by_ticker["TCS.NS"] = make_bars([(100, 101, 99, 100), (100, 121, 99, 119)])

    def fetch(ticker, use_cache=True):
        if ticker == "BAD.NS":
            raise RuntimeError("feed down")
        return bars_by_ticker.get(ticker)

    monkeypatch.setattr(journal, "fetch_ohlcv", fetch)
    bad = add(symbol="BAD")
    good = add()

    result = journal.list_trades()

    assert trade(result, bad["id"])["status"] == "open"
    assert trade(result, good["id"])["exit_reason"] == "target"


# ── How open trades are faring ──

def test_open_trade_reports_live_progress(bars_by_ticker):
    bars_by_ticker["TCS.NS"] = make_bars([
        (100, 101, 99, 100),   # 12-01 entry day
        (100, 106, 96, 104),   # 12-02
        (104, 112, 103, 110),  # 12-03 latest close 110
    ], utc_shifted=True)
    t = add()  # entry 100, stop 90, target 120, qty 10

    result = journal.list_trades()
    got = trade(result, t["id"])

    assert got["status"] == "open"
    assert got["ltp"] == 110.0
    assert got["ltp_date"] == "2026-12-03"
    assert got["unrealized_pnl"] == pytest.approx(100.0)
    assert got["return_pct"] == pytest.approx(10.0)
    assert got["r_multiple"] == pytest.approx(1.0)
    assert got["held_days"] == 2  # 12-01 → 12-03
    assert got["to_target_pct"] == pytest.approx((120 - 110) / 110 * 100, abs=0.01)
    assert got["to_stop_pct"] == pytest.approx((110 - 90) / 110 * 100, abs=0.01)
    assert got["progress"] == pytest.approx((110 - 90) / (120 - 90), abs=1e-3)
    assert got["mfe_pct"] == pytest.approx(12.0)
    assert got["mae_pct"] == pytest.approx(-4.0)
    assert result["stats"]["unrealized_pnl"] == pytest.approx(100.0)
    assert result["stats"]["capital_deployed"] == pytest.approx(1000.0)


def test_open_trade_without_price_data_has_no_progress(bars_by_ticker):
    t = add()  # no bars served for TCS.NS

    result = journal.list_trades()
    got = trade(result, t["id"])

    assert got["status"] == "open"
    assert got["ltp"] is None
    assert got["unrealized_pnl"] is None
    assert result["stats"]["unrealized_pnl"] == 0.0


def test_closed_trades_report_r_multiple_and_avg_r(bars_by_ticker):
    bars_by_ticker["TCS.NS"] = make_bars([(100, 101, 99, 100), (100, 121, 99, 119)])
    bars_by_ticker["INFY.NS"] = make_bars([(100, 101, 99, 100), (99, 100, 89, 92)])
    win = add()
    loss = add(symbol="INFY")

    result = journal.list_trades()

    assert trade(result, win["id"])["r_multiple"] == pytest.approx(2.0)
    assert trade(result, loss["id"])["r_multiple"] == pytest.approx(-1.0)
    assert trade(result, win["id"])["held_days"] == 1
    assert result["stats"]["avg_r"] == pytest.approx(0.5)
    assert result["stats"]["total_pnl"] == pytest.approx(100.0)  # +200 − 100


def test_breakeven_stop_trade_has_no_r_multiple(bars_by_ticker):
    bars_by_ticker["TCS.NS"] = make_bars([(100, 101, 99, 100), (100, 101, 95, 96)])
    t = add(stop=100.0)

    result = journal.list_trades()

    assert trade(result, t["id"])["r_multiple"] is None
    assert result["stats"]["avg_r"] is None


# ── Storage ──

def test_trades_in_old_tmp_location_are_carried_over(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy" / "trades.db"
    monkeypatch.setattr(journal, "fetch_ohlcv", lambda ticker, use_cache=True: None)
    monkeypatch.setattr(journal, "LEGACY_TRADES_DB_PATH", legacy)
    monkeypatch.setattr(journal, "TRADES_DB_PATH", legacy)
    add()  # written to the old location

    monkeypatch.setattr(journal, "TRADES_DB_PATH", tmp_path / "durable" / "trades.db")
    result = journal.list_trades()

    assert result["stats"]["open_count"] == 1
    assert (tmp_path / "durable" / "trades.db").exists()


def test_default_journal_path_is_not_tmp():
    from swing.config import TRADES_DB_PATH, TRACKER_DATA_DIR

    assert TRADES_DB_PATH == TRACKER_DATA_DIR / "trades.db"
