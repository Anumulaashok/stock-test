"""How one stock's move reaches another. Everything here is fitted on
training dates only and then applied forward."""

import numpy as np
import pandas as pd
from scipy import stats


def benjamini_hochberg(p: np.ndarray, rate: float) -> np.ndarray:
    """Which tests survive when a share `rate` of the survivors may be false."""
    n = len(p)
    if not n:
        return np.zeros(0, bool)
    order = np.argsort(p)
    ok = p[order] <= rate * np.arange(1, n + 1) / n
    keep = np.zeros(n, bool)
    if ok.any():
        keep[order[: np.nonzero(ok)[0].max() + 1]] = True
    return keep


def granger_edges(resid: pd.DataFrame, candidate: np.ndarray, rate: float = 0.05) -> np.ndarray:
    """Lag-one Granger test for each candidate pair (leader j -> follower i): does yesterday's j help predict
    today's i once yesterday's i is known? Returns a signed matrix W[i, j], zero where not significant."""
    x = resid.to_numpy(float)
    x = np.where(np.isfinite(x), x, np.nan)
    enough = np.isfinite(x).mean(axis=0) > 0.8
    x = np.nan_to_num((x - np.nanmean(x, axis=0)) / np.nanstd(x, axis=0))
    x = np.clip(x, -4, 4)
    now, lag = x[1:], x[:-1]
    n = len(now)
    z = lambda a: (a - a.mean(0)) / np.where(a.std(0) > 0, a.std(0), 1)
    now, lag = z(now), z(lag)
    c_yx, c_xx = now.T @ lag / n, lag.T @ lag / n
    own = np.diag(c_yx)[:, None]
    partial = (c_yx - own * c_xx) / np.sqrt(np.clip((1 - own**2) * (1 - c_xx**2), 1e-9, None))
    t = partial * np.sqrt((n - 3) / np.clip(1 - partial**2, 1e-9, None))
    test = candidate & enough[:, None] & enough[None, :] & ~np.eye(len(enough), dtype=bool)
    p = 2 * stats.t.sf(np.abs(t[test]), n - 3)
    w = np.zeros_like(partial)
    w[test] = np.where(benjamini_hochberg(p, rate), partial[test], 0.0)
    return w


def normalised(adjacency: np.ndarray) -> np.ndarray:
    """D^-1/2 (A + I) D^-1/2, the propagation matrix of a graph convolution."""
    a = np.abs(adjacency)
    a = np.maximum(a, a.T) + np.eye(len(a))
    d = 1 / np.sqrt(a.sum(1))
    return a * d[:, None] * d[None, :]


def fit_var(series: pd.DataFrame, max_lag: int = 5) -> tuple[np.ndarray, np.ndarray]:
    """Vector autoregression by least squares; lag chosen by BIC. Returns (intercept, coefficients[lag, to, from])."""
    x = series.dropna().to_numpy(float)
    k = x.shape[1]
    best = None
    for p in range(1, max_lag + 1):
        y = x[max_lag:]
        z = np.hstack([np.ones((len(y), 1))] + [x[max_lag - i : len(x) - i] for i in range(1, p + 1)])
        b, *_ = np.linalg.lstsq(z, y, rcond=None)
        e = y - z @ b
        _, logdet = np.linalg.slogdet(e.T @ e / len(y))
        bic = logdet + np.log(len(y)) * p * k * k / len(y)
        if best is None or bic < best[0]:
            best = (bic, b[0], np.stack([b[1 + i * k : 1 + (i + 1) * k].T for i in range(p)]))
    return best[1], best[2]


def var_forecast(series: pd.DataFrame, model: tuple[np.ndarray, np.ndarray], steps: int) -> pd.DataFrame:
    """Sum of the next `steps` forecasts made at every date."""
    c, a = model
    x = np.nan_to_num(series.to_numpy(float))
    lags = [np.vstack([np.zeros((i, x.shape[1])), x[: len(x) - i]]) for i in range(len(a))]
    total = np.zeros_like(x)
    for _ in range(steps):
        nxt = c + sum(lags[i] @ a[i].T for i in range(len(a)))
        total += nxt
        lags = [nxt] + lags[:-1]
    return pd.DataFrame(total, index=series.index, columns=series.columns)


def ar_forecast(resid: pd.DataFrame, train: np.ndarray, steps: int, lags: int = 5) -> pd.DataFrame:
    """One autoregression per stock, fitted on training rows, forecast `steps` days ahead at every date."""
    x = resid.to_numpy(float)
    out = np.full_like(x, np.nan)
    for j in range(x.shape[1]):
        s = x[:, j]
        z = np.column_stack([np.ones(len(s))] + [np.r_[np.full(i, np.nan), s[: len(s) - i]] for i in range(1, lags + 1)])
        ok = train & np.isfinite(s) & np.isfinite(z).all(1)
        if ok.sum() < 250:
            continue
        b, *_ = np.linalg.lstsq(z[ok], s[ok], rcond=None)
        cur = np.column_stack([np.r_[np.full(i, np.nan), s[: len(s) - i]] for i in range(lags)])
        total = np.zeros(len(s))
        for _ in range(steps):
            nxt = b[0] + cur @ b[1:]
            total += nxt
            cur = np.column_stack([nxt, cur[:, :-1]])
        out[:, j] = total
    return pd.DataFrame(out, index=resid.index, columns=resid.columns)
