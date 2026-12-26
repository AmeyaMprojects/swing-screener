"""Backtest replay: run the screener on each past day, follow each pick."""

import numpy as np
import pandas as pd
import pytest

from swing.tracker.backtest import replay_stock


@pytest.fixture(scope="module")
def uptrend():
    """Seeded synthetic stock: drifting up, liquid, with occasional volume spikes."""
    rng = np.random.default_rng(7)
    n = 420
    rets = rng.normal(0.0012, 0.018, n)
    close = 200 * np.exp(np.cumsum(rets))
    open_ = close * (1 + rng.normal(0, 0.004, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.008, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.008, n)))
    volume = rng.lognormal(np.log(400_000), 0.3, n)
    volume[rng.random(n) < 0.08] *= 2.5
    idx = pd.bdate_range("2025-01-01", periods=n).tz_localize("Asia/Kolkata")
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume}, index=idx
    )


def test_replay_finds_picks_with_outcomes(uptrend):
    picks = replay_stock(uptrend, min_price=50)
    assert len(picks) >= 3
    for p in picks:
        assert p["levels"]["entry"] > p["levels"]["stop_loss"]
        assert 0 <= p["score"] <= 100
        assert p["status"] in ("open", "closed")


def test_no_look_ahead(uptrend):
    full = replay_stock(uptrend, min_price=50)
    cut_at = full[len(full) // 2]["pick_date"]
    k = [i for i, ts in enumerate(uptrend.index) if ts.date().isoformat() == cut_at][0]
    cut = replay_stock(uptrend.iloc[: k + 1], min_price=50)

    def key(p):
        return (p["pick_date"], p["score"], p["levels"], p["signals"])

    assert [key(p) for p in cut] == [key(p) for p in full if p["pick_date"] <= cut_at]


def test_one_pick_per_stock_at_a_time(uptrend):
    picks = replay_stock(uptrend, min_price=50)
    for prev, nxt in zip(picks, picks[1:]):
        assert prev["status"] == "closed"
        assert nxt["pick_date"] >= prev["exit_date"]


def test_too_short_history_gives_no_picks(uptrend):
    assert replay_stock(uptrend.iloc[:100], min_price=50) == []


def test_price_floor_blocks_picks(uptrend):
    assert replay_stock(uptrend, min_price=10_000) == []
