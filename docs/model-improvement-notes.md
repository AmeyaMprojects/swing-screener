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
