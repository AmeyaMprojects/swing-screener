"""Score-threshold report."""

import pytest

from swing.tracker.report import bucket_table, find_threshold, losing_bands, threshold_table


def pick(score, return_pct, status="closed", exit_reason="target", days=5):
    # entry 100, stop 90 → risk 10% → R = return / 10
    return {"score": score, "return_pct": return_pct, "status": status,
            "exit_reason": exit_reason, "days_held": days, "entry": 100.0, "stop": 90.0,
            "currency": "₹"}


PICKS = [
    pick(45, -10, exit_reason="stop"),
    pick(55, -10, exit_reason="stop"),
    pick(65, 20),
    pick(75, 20),
    pick(85, -10, exit_reason="stop", days=3),
    pick(90, 5, status="open"),  # open: excluded from stats
]


def row(rows, s):
    return next(r for r in rows if r["s"] == s)


def test_threshold_rows_use_closed_picks_with_score_at_or_above_s():
    rows = threshold_table(PICKS)
    r0, r60, r80 = row(rows, 0), row(rows, 60), row(rows, 80)
    assert r0["n"] == 5
    assert r0["win_rate"] == pytest.approx(40.0)
    assert r0["avg_return"] == pytest.approx(2.0)
    assert r0["avg_r"] == pytest.approx(0.2)
    assert r0["total_pnl"] == pytest.approx(10_000.0)  # (−10−10+20+20−10)% of ₹1L
    assert r60["n"] == 3
    assert r60["avg_r"] == pytest.approx(1.0)
    assert r60["target_rate"] == pytest.approx(200 / 3)
    assert r80["n"] == 1
    assert r80["avg_days"] == pytest.approx(3.0)


def test_cost_reduces_every_return():
    rows = threshold_table(PICKS, cost_pct=0.5)
    assert row(rows, 0)["avg_return"] == pytest.approx(1.5)
    assert row(rows, 0)["avg_r"] == pytest.approx(0.15)


def test_empty_input_gives_zero_rows_without_errors():
    rows = threshold_table([])
    assert all(r["n"] == 0 and r["avg_r"] is None for r in rows)
    assert all(b["n"] == 0 for b in bucket_table([]))
    assert find_threshold(rows, min_trades=1) is None


def test_buckets_split_by_score_band():
    buckets = {b["label"]: b for b in bucket_table(PICKS)}
    assert buckets["60–70"]["n"] == 1
    assert buckets["80–90"]["avg_r"] == pytest.approx(-1.0)
    assert buckets["90–100"]["n"] == 0  # the 90 pick is still open


def test_find_threshold_is_lowest_s_with_enough_trades_and_positive_avg_r():
    rows = [
        {"s": 40, "n": 100, "avg_r": -0.1},
        {"s": 50, "n": 80, "avg_r": 0.05},
        {"s": 60, "n": 50, "avg_r": -0.02},
        {"s": 70, "n": 10, "avg_r": 0.2},  # too few trades to count
    ]
    assert find_threshold(rows, min_trades=30) == 50
    assert find_threshold(rows, min_trades=90) is None


def test_negative_top_bucket_does_not_hide_profitable_threshold():
    # Regression: a small losing top band must not wipe out the verdict for lower S.
    rows = [{"s": 0, "n": 20000, "avg_r": 0.14}, {"s": 80, "n": 40, "avg_r": -0.21}]
    assert find_threshold(rows, min_trades=30) == 0


def test_losing_bands_need_enough_trades():
    buckets = [
        {"label": "60–70", "n": 500, "avg_r": 0.1},
        {"label": "80–90", "n": 40, "avg_r": -0.2},
        {"label": "90–100", "n": 3, "avg_r": -1.0},
    ]
    assert [b["label"] for b in losing_bands(buckets, min_trades=30)] == ["80–90"]
