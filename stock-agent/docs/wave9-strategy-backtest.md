# Wave 9 — Strategy Backtest & Cost Model

_Generated 2026-09-09 18:36 UTC · git `e58b89ff80ba` · scope: universe (19 tickers) · horizon: 1M (45.7 bps round-trip cost on a typical position)_

## Verdict

The strategy's net-of-cost Sharpe (-0.51) did **not** clear both benchmarks (buy-and-hold ticker basket -0.07, buy-and-hold NIFTY 50 -0.39). It beat the ticker benchmark in 1 of 4 folds.

**Finding: no exploitable edge at this horizon with these features and this cost structure.** Per §7 this is the wave delivering what it was built to measure. No tuning pass follows. Pursuing this further means a new hypothesis with a stated economic rationale, tested on data held out from everything above.

> This is configuration **#1** evaluated against this dataset.

## Setup

- **Signal**: `gradient_boosting_quantile` walk-forward out-of-sample predicted 1M forward return; test-side of `walk_forward_splits` only (invariant S2).
- **Rule**: binary threshold — full weight (95%) when predicted return > 0.00%, else flat.
- **Sizing**: fixed-fractional, 2% cash floor, rebalance band 10% (the turnover control).
- **Fills**: signal known at session *t* close, filled at session *t+1* open (S3). No same-bar fill.
- **Costs (NSE delivery, Groww schedule retrieved 2026-09-09)**: brokerage min(₹20, 0.10%); STT 0.10% each side; exchange txn 0.00297%; SEBI 0.0001%; IPFT 0.0001%; stamp 0.015% buy-side; GST 18%; DP ₹20 flat per scrip per sell day; slippage 5 bps/side.
- **Test window**: 2024-08-29 → 2026-08-10.
- **Tickers used** (18): APOLLOHOSP, BAJAJ-AUTO, BEL, DRREDDY, HAL, HDFCBANK, HINDALCO, ICICIBANK, INFY, M&M, NTPC, POWERGRID, SBIN, SUNPHARMA, TATAPOWER, TCS, TITAN, WIPRO.
- **Skipped**: TATAMOTORS (no historical data returned).

## Aggregate — strategy vs mandatory benchmarks

| Series | Net return | CAGR | Ann. vol | Sharpe | Sortino | Calmar | Max DD | DD days | Exposure | Ann. turnover | Trades |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **Strategy (net of costs)** | -0.65% | -0.34% | 9.77% | -0.51 | -0.72 | -0.02 | -13.98% | 464 | 68.93% | 25.10 | 453 |
| Buy & hold — ticker basket (net) | 6.24% | 3.31% | 13.60% | -0.07 | -0.10 | 0.18 | -18.03% | 313 | 100.00% | 1.08 | 18 |
| Buy & hold — NIFTY 50 (gross) | -1.80% | -0.95% | 13.31% | -0.39 | -0.58 | -0.06 | -15.77% | 314 | 100.00% | 1.06 | 1 |

_NIFTY 50 is shown gross: the index is not directly tradeable and a two-trade hold's costs are immaterial (~0.2% round trip). The ticker basket buy & hold pays the full cost model on its own (far smaller) trade count._

## Cost attribution (strategy)

Total costs paid: **₹107,617** — **106.46% of gross profit** (gross return 10.11% → net -0.65%).

| Component | Rupees | Share of cost |
|---|---|---|
| brokerage | ₹17,920 | 16.65% |
| stt | ₹47,124 | 43.79% |
| exchange_txn | ₹1,400 | 1.30% |
| sebi_turnover | ₹47 | 0.04% |
| ipft | ₹47 | 0.04% |
| stamp_duty | ₹3,568 | 3.32% |
| gst | ₹5,089 | 4.73% |
| dp_charge | ₹8,860 | 8.23% |
| slippage | ₹23,562 | 21.89% |

## Per-fold breakdown

_Pooled across every ticker in scope: a fold's trade count is every position opened in that fold's test window across all of them. A fold that wins where others lose is not a strategy — read the row spread, not just the aggregate._

| Fold | Window | Strat net | Strat Sharpe | B&H ticker Sharpe | NIFTY Sharpe | Strat trades |
|---|---|---|---|---|---|---|
| 1 | 2024-08-29→2025-02-18 | -9.32% | -2.10 | -1.71 | -1.79 | 86 |
| 2 | 2025-02-18→2025-08-14 | 6.82% | 0.96 | 0.95 | 0.77 | 94 |
| 3 | 2025-08-14→2026-02-10 | 3.86% | 0.39 | 1.07 | 0.68 | 130 |
| 4 | 2026-02-10→2026-08-10 | -1.25% | -0.77 | -0.27 | -0.90 | 144 |

## Trade summary (strategy)

- Hit rate: 52.76% · avg win ₹1,565 · avg loss ₹-1,778 · profit factor 0.98
- Round-trip cost hurdle on a typical position: **45.7 bps** — the strategy must clear this per trade before it earns a rupee.
