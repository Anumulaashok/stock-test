"""How good the calls were, in numbers a decision can rest on.

- rank IC: does the order of predicted scores match the order of
  outcomes on the same day (Spearman, averaged across days)?
- hit rate against base rate: picked stocks beating the benchmark only
  means skill if they did so more often than all stocks did.
- excess after costs: what following the picks would have added.
- deflated Sharpe: the chance the strategy's Sharpe is truly above zero
  after allowing for how many variants were tried (Bailey and López de
  Prado, 2014); trying many ideas makes a lucky one look good."""

import math
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np
import pandas as pd

_N = NormalDist()
EULER = 0.5772156649


def spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    m = np.isfinite(a) & np.isfinite(b)
    if m.sum() < 5:
        return None
    # ties share their average rank, so a constant input has no order to correlate
    ra = pd.Series(a[m]).rank().to_numpy()
    rb = pd.Series(b[m]).rank().to_numpy()
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def probabilistic_sharpe(returns: np.ndarray, benchmark_sharpe: float = 0.0) -> float | None:
    """P(true Sharpe > benchmark_sharpe), corrected for skew and fat tails."""
    r = returns[np.isfinite(returns)]
    n = len(r)
    if n < 10 or r.std(ddof=1) == 0:
        return None
    sr = r.mean() / r.std(ddof=1)
    z = (r - r.mean()) / r.std(ddof=0)
    skew, kurt = float(np.mean(z**3)), float(np.mean(z**4))
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr**2))
    return _N.cdf((sr - benchmark_sharpe) * math.sqrt(n - 1) / denom)


def deflated_sharpe(returns: np.ndarray, trials: int, trial_sharpe_std: float) -> float | None:
    """`trials` is how many strategy variants were tested and
    `trial_sharpe_std` the spread of their (per-period) Sharpe ratios.
    The bar a lucky best-of-`trials` would clear is subtracted first."""
    if trials < 1:
        raise ValueError("trials must be at least 1")
    if trials == 1:
        return probabilistic_sharpe(returns)
    expected_max = trial_sharpe_std * ((1 - EULER) * _N.inv_cdf(1 - 1 / trials) + EULER * _N.inv_cdf(1 - 1 / (trials * math.e)))
    return probabilistic_sharpe(returns, expected_max)


@dataclass(frozen=True)
class Scorecard:
    days: int
    rank_ic: float | None
    hit_rate: float | None
    base_rate: float | None
    excess_per_trade: float | None
    excess_after_costs: float | None
    coverage: float | None


def score_days(days: list[tuple[np.ndarray, np.ndarray]], *, top_fraction: float = 0.2, cost: float = 0.0,
               ranges: list[tuple[np.ndarray, np.ndarray, np.ndarray]] | None = None) -> Scorecard:
    """`days` holds (predicted score, realised excess return) per stock
    for each decision date. The top `top_fraction` by score are the picks."""
    ics, hits, bases, spreads = [], [], [], []
    for pred, outcome in days:
        m = np.isfinite(pred) & np.isfinite(outcome)
        if m.sum() < 5:
            continue
        p, y = pred[m], outcome[m]
        ic = spearman(p, y)
        if ic is not None:
            ics.append(ic)
        k = max(1, int(len(p) * top_fraction))
        picked = y[np.argsort(-p)[:k]]
        hits.append(float((picked > 0).mean()))
        bases.append(float((y > 0).mean()))
        spreads.append(float(picked.mean()))
    coverage = None
    if ranges:
        inside = [((y >= lo) & (y <= hi))[np.isfinite(y)] for lo, hi, y in ranges]
        flat = np.concatenate(inside) if inside else np.array([])
        coverage = float(flat.mean()) if flat.size else None
    mean = lambda xs: float(np.mean(xs)) if xs else None
    excess = mean(spreads)
    return Scorecard(len(hits), mean(ics), mean(hits), mean(bases), excess,
                     None if excess is None else excess - cost, coverage)
