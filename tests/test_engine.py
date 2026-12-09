"""Outcome engine: how a pick exits given the bars after it."""

import pandas as pd
import pytest

from swing.tracker.engine import bar_date, bars_after, simulate

ENTRY, STOP, T1, T2 = 100.0, 90.0, 112.0, 120.0


def make_bars(rows, start="2026-01-02"):
    """rows: list of (open, high, low, close)."""
    idx = pd.bdate_range(start, periods=len(rows)).tz_localize("Asia/Kolkata")
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx)


FLAT = (100, 101, 99, 100)


def run(rows, max_hold=20):
    return simulate(ENTRY, STOP, T1, T2, make_bars(rows), max_hold=max_hold)


def test_target_hit_on_day_three():
    out = run([FLAT, FLAT, (101, 121, 100, 119)])
    assert out["status"] == "closed"
    assert out["exit_reason"] == "target"
    assert out["exit_price"] == 120.0
    assert out["days_held"] == 3
    assert out["exit_date"] == "2026-01-06"
    assert out["return_pct"] == pytest.approx(20.0)
    assert out["r_multiple"] == pytest.approx(2.0)


def test_stop_hit():
    out = run([FLAT, (99, 100, 89, 92)])
    assert out["exit_reason"] == "stop"
    assert out["exit_price"] == 90.0
    assert out["days_held"] == 2
    assert out["r_multiple"] == pytest.approx(-1.0)


def test_stop_and_target_same_bar_counts_as_stop():
    out = run([(100, 125, 85, 110)])
    assert out["exit_reason"] == "stop"
    assert out["exit_price"] == 90.0


def test_gap_down_through_stop_fills_at_open():
    out = run([FLAT, (85, 88, 80, 86)])
    assert out["exit_reason"] == "stop"
    assert out["exit_price"] == 85.0
    assert out["r_multiple"] == pytest.approx(-1.5)


def test_gap_up_through_target_fills_at_open():
    out = run([(125, 130, 124, 128)])
    assert out["exit_reason"] == "target"
    assert out["exit_price"] == 125.0


def test_t1_recorded_but_does_not_exit():
    out = run([FLAT, (101, 113, 100, 111), FLAT, (110, 121, 109, 120)])
    assert out["t1_hit_date"] == "2026-01-05"
    assert out["exit_reason"] == "target"
    assert out["days_held"] == 4


def test_timeout_exits_at_close_of_last_day():
    rows = [FLAT] * 19 + [(100, 102, 99, 103)]
    out = run(rows + [FLAT] * 5)
    assert out["exit_reason"] == "timeout"
    assert out["exit_price"] == 103.0
    assert out["days_held"] == 20


def test_still_open_marks_to_last_close():
    out = run([FLAT] * 4 + [(100, 106, 99, 105)])
    assert out["status"] == "open"
    assert out["exit_reason"] is None
    assert out["exit_date"] is None
    assert out["days_held"] == 5
    assert out["return_pct"] == pytest.approx(5.0)


def test_stop_at_entry_closes_with_no_r_multiple():
    # Zero risk (stop == entry, e.g. a breakeven stop): exit still works, R is undefined.
    out = simulate(ENTRY, ENTRY, T1, T2, make_bars([(100, 101, 97, 98)]))
    assert (out["exit_reason"], out["exit_price"]) == ("stop", 100.0)
    assert out["r_multiple"] is None


def test_stop_at_entry_open_pick_has_no_r_multiple():
    out = simulate(ENTRY, ENTRY, T1, T2, make_bars([(101, 103, 100.5, 102)]))
    assert out["status"] == "open"
    assert out["r_multiple"] is None


def test_no_bars_yet_is_open_with_zero_return():
    out = simulate(ENTRY, STOP, T1, T2, make_bars([]))
    assert out["status"] == "open"
    assert out["days_held"] == 0
    assert out["return_pct"] == 0.0
    assert out["mfe_pct"] == 0.0


def test_mfe_and_mae_up_to_exit_bar():
    out = run([(100, 108, 95, 104), (104, 110, 97, 105), (105, 106, 89, 90), (90, 150, 50, 100)])
    assert out["mfe_pct"] == pytest.approx(10.0)
    assert out["mae_pct"] == pytest.approx(-11.0)


def test_bar_date_handles_utc_shifted_ist_midnight():
    ist_midnight_as_utc = pd.Timestamp("2026-12-07T18:30:00Z")
    assert bar_date(ist_midnight_as_utc) == "2026-12-08"
    assert bar_date(pd.Timestamp("2026-12-08", tz="Asia/Kolkata")) == "2026-12-08"
    assert bar_date(pd.Timestamp("2026-12-08", tz="America/New_York")) == "2026-12-08"
    assert bar_date(pd.Timestamp("2026-12-08")) == "2026-12-08"


def test_bars_after_excludes_pick_day_on_utc_shifted_index():
    idx = pd.DatetimeIndex(
        ["2026-12-06T18:30:00Z", "2026-12-07T18:30:00Z", "2026-12-08T18:30:00Z"]
    )
    df = pd.DataFrame({"Open": 1, "High": 1, "Low": 1, "Close": [1, 2, 3]}, index=idx)
    after = bars_after(df, "2026-12-08")
    assert list(after["Close"]) == [3]
