"""Realistic yardstick: next-open fills, costs, and the market over the same days."""

import sqlite3

import pandas as pd
import pytest

from swing.tracker import live, store
from swing.tracker.engine import simulate
from swing.tracker.market import index_curve, universe_curve
from swing.tracker.report import find_threshold, threshold_table


def bars(rows, start="2026-12-02"):
    idx = pd.bdate_range(start, periods=len(rows), tz="Asia/Kolkata")
    df = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).astype(float)
    df["Volume"] = 1000
    return df


def test_fill_is_next_open_and_leaves_listed_result_alone():
    out = simulate(100, 90, 110, 120, bars([(105, 108, 104, 107), (108, 121, 107, 119)]))
    assert out["return_pct"] == 20.0  # listed entry, as before
    assert (out["fill_price"], out["fill_date"], out["mark_date"]) == (105.0, "2026-12-02", "2026-12-03")
    assert out["fill_return_pct"] == pytest.approx((120 / 105 - 1) * 100, abs=1e-3)


def test_gap_through_stop_on_first_bar_costs_nothing_from_the_fill():
    assert simulate(100, 90, 110, 120, bars([(85, 86, 80, 82)]))["fill_return_pct"] == 0.0


def test_no_bars_yet_means_no_fill():
    out = simulate(100, 90, 110, 120, bars([]))
    assert out["fill_price"] is None and out["fill_return_pct"] is None


def test_index_curve_runs_from_fill_open_to_mark_close():
    curve = index_curve(bars([(100, 0, 0, 102), (103, 0, 0, 110)]))
    assert curve.move("2026-12-02", "2026-12-03") == pytest.approx(10.0)
    assert curve.move("2026-12-02", "2026-12-02") == pytest.approx(2.0)
    assert curve.move("2026-12-02", "2026-12-25") is None


def test_universe_curve_averages_stocks_and_ignores_bad_ticks():
    a = bars([(100, 0, 0, 100), (100, 0, 0, 110), (110, 0, 0, 110)])
    b = bars([(50, 0, 0, 50), (50, 0, 0, 50), (50, 0, 0, 50)])
    bad = bars([(1, 0, 0, 1), (1, 0, 0, 1), (100, 0, 0, 100)])
    curve = universe_curve([a, b, bad])
    assert curve.move("2026-12-03", "2026-12-04") == pytest.approx(10 / 3, abs=1e-3)


def pick(score, fill_ret, market, ret=50.0):
    return {"score": score, "return_pct": ret, "fill_return_pct": fill_ret, "market_pct": market,
            "status": "closed", "exit_reason": "target", "days_held": 5, "entry": 100.0,
            "stop": 90.0, "currency": "₹"}


def test_report_uses_fill_costs_and_market():
    r = threshold_table([pick(60, 5, 2), pick(60, 1, 3)], cost_pct=0.5)[0]
    assert r["avg_return"] == pytest.approx(2.5)
    assert r["avg_r"] == pytest.approx(0.25)
    assert r["avg_excess"] == pytest.approx(0.0)


def test_threshold_must_beat_the_market_too():
    rows = threshold_table([pick(50, 2, 5), pick(50, 2, 5), pick(70, 4, 1)])
    assert find_threshold(rows, min_trades=1) == 55  # only the 70 pick beats the market
    assert find_threshold(rows, min_trades=1, beat_market=False) == 0


def test_old_database_gains_new_columns(tmp_path):
    path = tmp_path / "t.db"
    conn = store.connect(path)
    for col in ("fill_price", "fill_return_pct", "market_pct"):
        conn.execute(f"ALTER TABLE picks DROP COLUMN {col}")
    conn.commit(); conn.close()
    store.connect(path).close()
    cols = [r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(picks)")]
    assert {"fill_price", "fill_return_pct", "market_pct"} <= set(cols)


def test_closed_live_pick_is_backfilled_without_changing_its_result(tmp_path, monkeypatch):
    conn = store.connect(tmp_path / "t.db")
    store.record_live_picks([{
        "symbol": "ABC", "yf_ticker": "ABC.NS", "pick_date": "2026-12-01", "score": 60.0,
        "signals": {}, "levels": {"entry": 100.0, "stop_loss": 95.0, "target_1": 106.0,
                                  "primary_target": 110.0}}], "nifty_500", "₹", conn=conn)
    conn.execute("UPDATE picks SET status='closed', exit_reason='target', exit_price=110, "
                 "exit_date='2026-12-03', return_pct=10, r_multiple=2, pnl=10000, days_held=2")
    conn.commit()
    # A later dividend shaved 2% off every older bar: the fill must be put back in entry terms.
    stock = bars([(98, 99, 97, 98), (100.94, 102, 100, 101), (102, 109, 101, 108)], "2026-12-01")
    index = bars([(100, 0, 0, 100), (100, 0, 0, 101), (101, 0, 0, 104)], "2026-12-01")
    monkeypatch.setattr(live, "fetch_ohlcv", lambda t: index if t.startswith("^") else stock)

    assert live.update_live_picks(conn) == (0, 0)
    (p,) = store.load_picks(conn, "live")
    assert (p["exit_price"], p["return_pct"], p["pnl"]) == (110, 10, 10000)
    assert p["fill_price"] == pytest.approx(103.0)
    assert p["fill_return_pct"] == pytest.approx((110 / 103 - 1) * 100, abs=1e-3)
    assert p["market_pct"] == pytest.approx(4.0)
    conn.close()
