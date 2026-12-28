"""Wide (dates x stocks) features. Row t uses only data up to the close of t."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

INDIA_DRIVERS = {"^INDIAVIX": "vix", "INR=X": "usdinr"}
# these close after NSE does, so only the previous day's value is known at the Indian close
LATE_DRIVERS = {"BZ=F": "brent", "GC=F": "gold", "HG=F": "copper", "^GSPC": "sp500"}


@dataclass(frozen=True)
class Prices:
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame
    nifty_open: pd.Series
    nifty: pd.Series
    drivers: pd.DataFrame


def tradable(p: Prices, *, min_history: int = 260, min_turnover: float = 5e7, min_price: float = 20.0) -> pd.DataFrame:
    turnover = (p.close * p.volume).rolling(20).median()
    return (p.close.notna().cumsum() >= min_history) & (turnover >= min_turnover) & (p.close >= min_price)


def residual_returns(p: Prices, window: int = 120) -> pd.DataFrame:
    """Daily returns with the stock's NIFTY exposure removed, so stocks that merely fall together do not look linked."""
    r = p.close.pct_change(fill_method=None).clip(-0.25, 0.25)
    m = p.nifty.pct_change(fill_method=None)
    beta = r.rolling(window, min_periods=60).cov(m).div(m.rolling(window, min_periods=60).var(), axis=0).shift(1)
    return r.sub(beta.mul(m, axis=0))


def stock_features(p: Prices) -> dict[str, pd.DataFrame]:
    c, v = p.close, p.volume
    r = c.pct_change(fill_method=None).clip(-0.25, 0.25)
    m = p.nifty.pct_change(fill_method=None)
    d = c.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / 14, min_periods=14).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14).mean()
    macd = c.ewm(span=12, min_periods=26).mean() - c.ewm(span=26, min_periods=26).mean()
    resid = residual_returns(p)
    f = {f"ret{w}": c.pct_change(w, fill_method=None) for w in (1, 5, 10, 20, 60, 120)}
    f["mom12_1"] = c.shift(20) / c.shift(250) - 1
    f["vol20"], f["vol60"] = r.rolling(20).std(), r.rolling(60).std()
    f["vol_change"] = f["vol20"] / f["vol60"] - 1
    f["downside"] = r.clip(upper=0).rolling(60).std()
    f["skew60"] = r.rolling(60).skew()
    f["rsi14"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    f["macd_hist"] = (macd - macd.ewm(span=9, min_periods=9).mean()) / c
    for w in (20, 50, 200):
        f[f"vs_sma{w}"] = c / c.rolling(w).mean() - 1
    f["high52"], f["low52"] = c / c.rolling(250).max() - 1, c / c.rolling(250).min() - 1
    f["range20"] = ((p.high - p.low) / c).rolling(20).mean()
    f["close_in_range"] = ((c - p.low) / (p.high - p.low).replace(0, np.nan)).rolling(5).mean()
    f["gap5"] = (p.open / c.shift(1) - 1).rolling(5).sum()
    f["volume5"] = v.rolling(5).mean() / v.rolling(60).mean().replace(0, np.nan)
    f["illiquid"] = (r.abs() / (c * v).replace(0, np.nan)).rolling(20).mean()
    f["size"] = (c * v).rolling(60).median()
    f["beta"] = r.rolling(120, min_periods=60).cov(m).div(m.rolling(120, min_periods=60).var(), axis=0)
    f["resid5"], f["resid20"] = resid.rolling(5).sum(), resid.rolling(20).sum()
    f["resid_vol"] = resid.rolling(60).std()
    return f


def market_features(p: Prices) -> pd.DataFrame:
    out = pd.DataFrame({"mkt5": p.nifty.pct_change(5), "mkt20": p.nifty.pct_change(20), "mkt200": p.nifty / p.nifty.rolling(200).mean() - 1,
                        "mktvol": p.nifty.pct_change().rolling(20).std()})
    for col, name in (INDIA_DRIVERS | LATE_DRIVERS).items():
        s = p.drivers[col].ffill()
        s = s.shift(1) if col in LATE_DRIVERS else s
        out[f"{name}5"] = s.pct_change(5)
    return out


def ranked(f: pd.DataFrame, mask: pd.DataFrame) -> pd.DataFrame:
    """Same-day rank in [-0.5, 0.5] among tradable stocks: robust to bad ticks and comparable across years."""
    return f.where(mask).rank(axis=1, pct=True) - 0.5


def forward_excess(p: Prices, sessions: int) -> pd.DataFrame:
    """Buy at the next open, sell at the close `sessions` days after the decision; minus NIFTY over the same hours."""
    stock = p.close.shift(-sessions) / p.open.shift(-1) - 1
    bench = p.nifty.shift(-sessions) / p.nifty_open.shift(-1) - 1
    return stock.clip(-0.5, 0.5).sub(bench, axis=0)
