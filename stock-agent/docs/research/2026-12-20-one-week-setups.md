# Do one-week price setups give an early lift? (2026-12-20)

Universe: 213 NSE stocks from today's NIFTY 100 and Midcap 150 with 6+ years of history
(today's members, so results for older years are slightly flattered: survivorship bias).
Data: yfinance, adjusted daily prices, Dec 2014 to Dec 2026.
Rule: enter at the next day's open; exit at whichever comes first of +1.5 x 5-day volatility,
-1.0 x 5-day volatility, or 5 sessions. Cost 0.44% per round trip (STT, stamp, exchange, GST,
0.05% brokerage and 0.05% slippage per side). Script: `scripts/edge_setups_study.py`.

| setup | period | trades | target first | stop first | days to target | net per trade | beat NIFTY | P(real edge, 7 tried) |
|---|---|---|---|---|---|---|---|---|
| random day (baseline) | 2015-22 | 18146 | 9.7% | 17.6% | 3.6 | -0.2% | 44.9% | 0.00 |
| random day (baseline) | 2023-26 | 10838 | 10.0% | 17.3% | 3.6 | n/a | 48.2% | 0.00 |
| pullback in uptrend | 2015-22 | 16296 | 8.1% | 14.9% | 3.6 | -0.2% | 46.5% | 0.00 |
| pullback in uptrend | 2023-26 | 11302 | 7.5% | 14.1% | 3.7 | -0.2% | 48.5% | 0.00 |
| 52-week-high breakout on volume | 2015-22 | 4702 | 12.9% | 20.2% | 3.2 | -0.2% | 44.6% | 0.00 |
| 52-week-high breakout on volume | 2023-26 | 2961 | 11.8% | 20.8% | 3.3 | -0.3% | 47.0% | 0.00 |
| squeeze breakout | 2015-22 | 6117 | 12.9% | 17.9% | 3.4 | 0.0% | 45.8% | 0.00 |
| squeeze breakout | 2023-26 | 3786 | 10.6% | 21.2% | 3.5 | -0.4% | 45.4% | 0.00 |
| leader dips | 2015-22 | 5176 | 10.8% | 17.3% | 3.5 | 0.0% | 49.2% | 0.00 |
| leader dips | 2023-26 | 2877 | 9.4% | 12.5% | 3.7 | +0.4% | 52.3% | 0.52 |
| gap up on volume | 2015-22 | 1058 | 11.6% | 21.4% | 3.0 | -0.6% | 41.7% | 0.00 |
| gap up on volume | 2023-26 | 513 | 9.9% | 18.7% | 3.1 | -0.5% | 47.2% | 0.00 |
| oversold in uptrend (RSI2<10) | 2015-22 | 19522 | 10.6% | 18.3% | 3.5 | 0.0% | 48.2% | 0.00 |
| oversold in uptrend (RSI2<10) | 2023-26 | 12686 | 9.8% | 16.0% | 3.7 | n/a | 50.4% | 0.00 |

Finding: no price-only setup earns a reliable one-week edge after costs. "Leader dips" (a top-decile
3-month performer falling 3%+ in a week) was positive in 2023-26 only, and its deflated Sharpe
(0.52) is a coin flip, so it is watched, not traded. Short-term lift therefore has to come from new
information (news, results, orders, policy), which is what the news agent is for; every price setup
stays in the ledger as a candidate and must earn its place there.
