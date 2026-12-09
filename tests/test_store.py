"""Tracker SQLite store."""

import pytest

from swing.tracker import store

LEVELS = {"entry": 100.0, "stop_loss": 90.0, "target_1": 112.0, "primary_target": 120.0}
SIGNALS = {"ema_aligned": True, "rsi_recovery": False, "macd_crossover": True,
           "support_bounce": False, "volume_surge": False}


@pytest.fixture
def conn(tmp_path):
    c = store.connect(tmp_path / "tracker.db")
    yield c
    c.close()


def candidate(symbol="RELIANCE", pick_date="2026-12-08", score=72.5):
    return {"symbol": symbol, "yf_ticker": f"{symbol}.NS", "pick_date": pick_date,
            "score": score, "signals": SIGNALS, "levels": LEVELS}


def test_make_pick_maps_levels_and_counts_signals():
    p = store.make_pick(source="backtest", market="nifty_50", currency="₹", symbol="TCS",
                        yf_ticker="TCS.NS", pick_date="2026-01-02", score=60.0,
                        signals=SIGNALS, levels=LEVELS, run_id=3)
    assert (p["entry"], p["stop"], p["t1"], p["t2"]) == (100.0, 90.0, 112.0, 120.0)
    assert p["signal_count"] == 2
    assert p["status"] == "open"
    assert p["run_id"] == 3


def test_apply_outcome_sets_gross_pnl_from_notional():
    p = store.make_pick(source="backtest", market="nifty_50", currency="₹", symbol="TCS",
                        yf_ticker="TCS.NS", pick_date="2026-01-02", score=60.0,
                        signals=SIGNALS, levels=LEVELS)
    out = store.apply_outcome(p, {"status": "closed", "exit_reason": "target",
                                  "exit_date": "2026-01-09", "exit_price": 120.0,
                                  "days_held": 5, "t1_hit_date": "2026-01-07",
                                  "mfe_pct": 21.0, "mae_pct": -2.0,
                                  "return_pct": 20.0, "r_multiple": 2.0})
    assert out["pnl"] == pytest.approx(20_000.0)  # 20% of ₹1,00,000
    assert out["exit_reason"] == "target"


def test_insert_same_key_twice_keeps_one_row(conn):
    p = store.make_pick(source="backtest", market="nifty_50", currency="₹", symbol="TCS",
                        yf_ticker="TCS.NS", pick_date="2026-01-02", score=60.0,
                        signals=SIGNALS, levels=LEVELS, run_id=1)
    assert store.insert_picks(conn, [p]) == 1
    assert store.insert_picks(conn, [p]) == 0


def test_live_scan_twice_same_day_records_once(conn):
    assert store.record_live_picks([candidate()], "nifty_50", "₹", conn=conn) == 1
    assert store.record_live_picks([candidate()], "nifty_50", "₹", conn=conn) == 0
    assert len(store.load_picks(conn, "live")) == 1


def test_repeat_pick_while_first_open_is_flagged_duplicate(conn):
    store.record_live_picks([candidate(pick_date="2026-12-07")], "nifty_50", "₹", conn=conn)
    store.record_live_picks([candidate(pick_date="2026-12-08")], "nifty_50", "₹", conn=conn)
    rows = store.load_picks(conn, "live", include_duplicates=True)
    assert sorted(r["duplicate"] for r in rows) == [0, 1]
    assert len(store.load_picks(conn, "live")) == 1


def test_same_symbol_in_other_market_is_not_duplicate(conn):
    store.record_live_picks([candidate(pick_date="2026-12-07")], "nifty_50", "₹", conn=conn)
    store.record_live_picks([candidate(pick_date="2026-12-08")], "nifty_500", "₹", conn=conn)
    assert len(store.load_picks(conn, "live")) == 2


def test_open_live_picks_and_update_outcome(conn):
    store.record_live_picks([candidate()], "nifty_50", "₹", conn=conn)
    (pick,) = store.open_live_picks(conn)
    closed = store.apply_outcome(pick, {"status": "closed", "exit_reason": "stop",
                                        "exit_date": "2026-12-10", "exit_price": 90.0,
                                        "days_held": 2, "t1_hit_date": None,
                                        "mfe_pct": 1.0, "mae_pct": -10.0,
                                        "return_pct": -10.0, "r_multiple": -1.0})
    store.update_outcome(conn, pick["id"], closed)
    assert store.open_live_picks(conn) == []
    (row,) = store.load_picks(conn, "live")
    assert row["exit_reason"] == "stop"
    assert row["pnl"] == pytest.approx(-10_000.0)


def test_latest_run_id_per_market_and_load_defaults_to_latest(conn):
    r1 = store.create_backtest_run(conn, "nifty_50", "2024-01-01", "2026-12-08", {})
    r2 = store.create_backtest_run(conn, "nifty_500", "2024-01-01", "2026-12-08", {})
    r3 = store.create_backtest_run(conn, "nifty_50", "2024-01-01", "2026-12-08", {})
    assert store.latest_run_id(conn, "nifty_50") == r3
    assert store.latest_run_id(conn) == r3
    assert store.latest_run_id(conn, "nifty_500") == r2
    for run_id in (r1, r3):
        p = store.make_pick(source="backtest", market="nifty_50", currency="₹", symbol="TCS",
                            yf_ticker="TCS.NS", pick_date="2026-01-02", score=60.0,
                            signals=SIGNALS, levels=LEVELS, run_id=run_id)
        store.insert_picks(conn, [p])
    rows = store.load_picks(conn, "backtest", market="nifty_50")
    assert [r["run_id"] for r in rows] == [r3]
