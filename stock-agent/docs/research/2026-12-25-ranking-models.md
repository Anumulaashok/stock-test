# Which model ranks NSE shares best after costs? (2026-12-25)

477 of today's NIFTY 500 with enough history, daily prices 2014-2026, refitted every year on the previous six years. Buy at the next open, equal
weight in the top 15, 0.44% per round trip. "Average share" is every tradable share in the list on the same days.
Run: `python -m scripts.quant_study <price folder>`.

## Selection, 2019-24: per year against the average share
| model | hold 5 days | hold 20 days | chance of skill, 20 days, after 31 tries |
|---|---|---|---|
| 12-month momentum, no learning | +16.6% | +16.8% | 0.50 |
| AR time series | -5.1% | +11.2% | 0.28 |
| VAR on sectors | -14.4% | +2.5% | 0.02 |
| Granger leaders | -5.2% | -2.2% | 0.00 |
| linear regression (ridge) | -0.4% | +11.4% | 0.41 |
| Bayesian regression | +0.6% | +8.1% | 0.17 |
| **naive Bayes** | +1.5% | **+26.2%** | **0.97** |
| logistic regression | -6.1% | +5.8% | 0.11 |
| graph convolution (two-step, no hidden layer) | -14.7% | +4.3% | 0.05 |
| boosted trees, class | -10.6% | +7.6% | 0.17 |
| boosted trees, return | +3.4% | +15.9% | 0.54 |
| ensemble | -5.0% | +9.0% | 0.22 |

That table is one start week. Over all four, naive Bayes averaged +22%.

## Final test, 2025-26, looked at once
Rule set beforehand: naive Bayes, 20 days, top 15, mean of four start weeks above the average share, in all shares and in the 200 most traded.

| | all shares | 200 most traded |
|---|---|---|
| naive Bayes | +11.4% | +8.1% |
| 12-month momentum | +20.6% | +12.3% |
| linear regression | +8.9% | -7.0% |
| ensemble | +5.5% | -3.8% |

It passed, weakly. About 24 periods per start week is too few to exclude luck (t 0.7 to 2.2 after market exposure), its exposure was about twice the
average share's, and most of the gain came in 2026: among the 200 most traded it lost about 18% to the average share in 2025, at all four start weeks. Momentum was not the chosen rule, so its better result is a lead, not a finding.

## Limits
- Only companies in the index today are included, which flatters every row, momentum most of all.
- News is stored only from 17 Dec 2026, so no news model could be tested on the past.
- The 2025-26 period is now used. Any later change must be judged on new days.
