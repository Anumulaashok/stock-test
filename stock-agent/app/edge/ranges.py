"""Price ranges that mean what they say.

Spread comes from an EWMA volatility estimate (recent days weigh more);
its width is then calibrated by split conformal prediction: on past calls,
how many volatility units the outcome actually landed from the centre.
The quantile of those scores is the multiplier that gave the requested
coverage historically, so an "80% range" contained the outcome about 80%
of the time on data the multiplier was not fitted to."""

import math

import numpy as np
import pandas as pd


def ewma_volatility(returns: pd.Series, halflife: int = 20) -> pd.Series:
    """Daily volatility; NaN until `halflife` observations exist."""
    return returns.pow(2).ewm(halflife=halflife, min_periods=halflife).mean().pow(0.5)


def conformal_multiplier(scores: np.ndarray, coverage: float) -> float | None:
    """`scores` are |outcome - centre| / (daily_vol * sqrt(sessions)) from
    past calls. Returns the finite-sample conformal quantile, or None when
    there are too few scores to promise that coverage."""
    if not 0 < coverage < 1:
        raise ValueError("coverage must be between 0 and 1")
    s = np.sort(scores[np.isfinite(scores)])
    n = len(s)
    rank = math.ceil((n + 1) * coverage)
    if n < 20 or rank > n:
        return None
    return float(s[rank - 1])


def price_range(price: float, daily_vol: float, sessions: int, multiplier: float, drift: float = 0.0) -> tuple[float, float]:
    """Low and high price after `sessions`, in log space so the range is
    never negative and is wider above than below, like real prices."""
    spread = multiplier * daily_vol * math.sqrt(sessions)
    centre = math.log(price) + drift
    return math.exp(centre - spread), math.exp(centre + spread)
