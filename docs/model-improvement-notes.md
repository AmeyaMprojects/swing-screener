# Model improvement notes (2026-12-11)

Notes only — nothing here has been changed in code yet.

Prompted by the first three live picks to close (TATAELXSI, JSWINFRA, JSWSTEEL: all
picked 2026-12-09, all stopped out next day for −1R). Three trades are too few to learn
from, so each idea they suggested was checked against the backtest instead:
20,705 closed Nifty 500 backtest picks (2022-10 to 2026-12, duplicates excluded) from
`~/.swing/tracker.db`, joined to the bars in `~/.swing/bt_cache`.

"Avg R" = mean `r_multiple`. Win = exit at T2.

## What the three losers suggested — and what the backtest says

| Hypothesis from the live losers | Backtest | Verdict |
|---|---|---|
| Closing near the day's high is a weak entry | Close in top 10% of range: +0.15R, same as average | Not supported |
| Pick-day low already below the stop is bad | +0.13R vs +0.15R | Negligible |
| Avoid chasing big up days | Big up days do *better* (see momentum below) | Opposite |

TATAELXSI's low on 10 Dec was ₹0.66 under its stop before closing back above it (bad
luck). JSWINFRA (2.4× volume breakdown) and JSWSTEEL fell on a broadly weak day: 33 of
the 49 other 9 Dec picks that are still open were also down on 10 Dec.

## Findings, by importance

### 1. Edge is thin and fading

Overall +0.14R per trade, 34.4% win rate vs about 32% break-even (T2 = 2.5 ATR,
stop = 1.2 ATR, R:R ≈ 2.08).

| Year | n | Win % | Avg R |
|---|---|---|---|
| 2022 | 883 | 29.2 | +0.03 |
| 2023 | 5,463 | 43.3 | +0.42 |
| 2024 | 6,188 | 33.5 | +0.13 |
| 2025 | 4,271 | 29.4 | −0.01 |
| 2026 | 3,917 | 29.9 | −0.03 |

### 2. The backtest is optimistic

- **Entry fill.** Entry = pick-day close, but the scan runs after the close, so the real
  fill is the next open. Next open averages **+0.08R** above entry (median +0.075R),
  which eats more than half the edge.
- **No costs.** Delivery round-trip costs are roughly 0.25% of turnover, about 0.06R at
  the typical 4% stop distance.
- **Survivorship bias.** `run_backtest` uses today's Nifty 500 list (`MARKET_FETCHERS`)
  over five years of history; stocks that dropped out of the index are missing.
- **Partial last bar.** Backtest run 1 was created at 11:56 IST on 2026-12-09, during
  market hours, so its last bar is mid-session (TATAELXSI cached close 4093.4 vs final
  4180). Run backtests after the close, or drop today's bar.

Net: 0.14 − 0.08 − ~0.06 ≈ 0. As built, the strategy likely has no real edge after
realistic fills and costs.

### 3. Market regime is the biggest lever

Breadth = share of the Nifty 500 universe closing above its 50-day average on the pick
date.

| Breadth | n | Win % | Avg R |
|---|---|---|---|
| < 30% | 1,840 | 29.8 | 0.00 |
| 30–45% | 3,319 | 31.0 | +0.07 |
| 45–60% | 4,141 | 34.0 | +0.13 |
| 60–75% | 5,656 | 33.3 | +0.09 |
| > 75% | 5,766 | 39.2 | +0.29 |

Picks per day tells the same story (they move together): ≤16 picks/day −0.01R,
>36 picks/day +0.28R. Idea: only trade when breadth is above ~60–75%.

### 4. The score doesn't rank

| Score quintile | Avg R |
|---|---|
| 42–56 | +0.09 |
| 56–60 | +0.15 |
| 60–64 | +0.16 |
| 64–69 | +0.15 |
| 69–88 | +0.16 |

Only the bottom fifth is worse; above that the score is flat. This matters as soon as
trades per day are capped (point 9).

### 5. Signals are not equal, but the score counts them equally

`SCORE_WEIGHTS["signals"]` (30%) weights the signal *count*.

| Signal | Avg R with | Avg R without |
|---|---|---|
| `ema_aligned` | +0.16 | +0.10 |
| `volume_surge` | +0.16 | +0.11 |
| `macd_crossover` | +0.14 | +0.14 |
| `rsi_recovery` | +0.09 | +0.16 |
| `support_bounce` | +0.10 | +0.15 |

Trend/volume signals help; dip-buying signals hurt. Picks with 4–5 signals do worse
(n = 270, small).

### 6. Momentum works — don't add an "avoid chasing" filter

| Feature (top quintile vs bottom) | Avg R top | Avg R bottom |
|---|---|---|
| Pick-day move (> 5.5% vs < 1%) | +0.17 | +0.10 |
| Distance above 20-EMA (> 2.5 ATR vs < 0.12) | +0.18 | +0.11 |
| 5-day run-up (> 9% vs < 0.4%) | +0.18 | +0.14 |

### 7. Wider stops do better

| Stop distance | Avg R | Avg return |
|---|---|---|
| < 2.9% | +0.15 | +0.36% |
| 2.9–3.5% | +0.08 | +0.27% |
| 3.5–4.2% | +0.09 | +0.35% |
| 4.2–4.9% | +0.17 | +0.75% |
| > 4.9% | +0.22 | +1.31% |

Tight-stop picks make too little per trade to survive costs. Consider a minimum
stop-distance (ATR %) filter.

### 8. Exit rules worth testing

- 1,824 of 12,335 stop-outs (15%) reached T1 first. A breakeven stop after T1 might
  save these, but it would also cut some trades that later reach T2, so simulate it.
- Time-outs average +0.46R, and 1,003 of 1,259 reached T1. A trailing stop or a longer
  hold may help.

### 9. Not every pick can be traded

Same-day picks are correlated (52 picks on 9 Dec are not 52 independent bets). Live use
needs a cap on positions per day, which only works if the score ranks (point 4).

## Caveats

- Each split looks at one factor at a time, on one backtest, with no hold-out test.
- Standard error of the mean R over ~4,000 picks is about 0.025R, so gaps of ~0.05R
  between groups are close to noise. Breadth, the by-year trend and the next-open gap
  are large and solid.
- Factors overlap (e.g. breadth, picks per day and year are related).

## Suggested order of work

1. Make the backtest realistic: fill at next open, subtract costs, run after the close.
2. Test a breadth regime filter.
3. Re-fit score weights walk-forward: fit on 2022–24, test on 2025–26.
4. Test a breakeven stop after T1 (and a trailing stop for time-outs).
5. Add a per-day position cap with ranking.
6. Don't judge live results until at least `TRACK_MIN_TRADES` (30) picks have closed.

## Experiment: monthly momentum ranking (2026-12-26) — not adopted

**Question:** would ranking stocks by past strength beat simply holding the market?

**Result:** strong on the design years (2022–24), level with the market on the check
years (2025–26). Not good enough to use.

### Rules

- Universe: today's Nifty 500 stocks passing `MIN_PRICE` and `MIN_AVG_VOLUME` on the
  ranking date.
- On the last trading day of each month, rank by strength and hold the top N in equal
  weights. Buy and sell at the next day's open.
- Cost: 0.25% × the share of the portfolio replaced each month.
- Market = equal-weight average of all eligible stocks over the same days, no costs.
- One-day moves above 50% are treated as bad data and ignored.
- Eight variants were tried on 2022–24 only: 6-month gain, 12-month gain, the average
  rank of both, and 6-month gain divided by volatility (each skipping the latest month),
  with N = 20 or 50. All eight beat the market there, by 0.88% to 2.53% a month.
- The variant with the highest t-statistic was locked, then run once on 2025–26:
  **6-month gain skipping the latest month, top 50**.

### Results

| Per month, after costs | 2022–24 (design, 30 months) | 2025–26 (check, 23 months) |
|---|---|---|
| Top 50 by strength | +4.93% | +0.86% |
| Average stock | +3.41% | +0.79% |
| Ahead by | +1.52% (t = 2.7) | +0.06% (t = 0.1) |
| Months ahead | 67% | 52% |

Compounded over 2025–26, both made 16%. The strategy's worst drop was 13%.

### Why +0.06% is not a pass

The pass mark set beforehand was only "above zero" on the check years, so this
technically clears it. That mark was too weak:

- t = 0.1 cannot be told apart from luck.
- At 0.5% cost the lead becomes −0.04% a month; at 1% it is −0.24%.
- Without the best 2 of 23 months it is −0.40%.
- The 50 weakest stocks did better, at +1.18% a month.
- Using only the more heavily traded half of stocks, it is +0.78% (t = 1.6) on 2022–24
  and −0.51% on 2025–26.

As a filter on the screener's own picks it failed at the design stage: picks in the top
10% by strength still trailed the market by 0.11% per trade (± 0.21), although the
weakest half trailed by more (0.51%).

### Survivorship

In 2022–24 the average stock here made +3.41% a month; the real Nifty 500 index made
+1.79%. Equal weighting explains part of that gap, but stocks that left the index are
missing, which can flatter any "buy past winners" rule. Treat the 2022–24 figures as
inflated.

### What to do next

1. Do not tune this idea further on 2025–26. That period has now been used as its check.
2. Get historical index membership, including delisted stocks, before testing new
   rankings.
3. Set a stricter pass mark next time: t of at least 2 on the check period as well, and
   still ahead at double the costs.
4. Keep the live tracker running. It is the only fully clean test.
