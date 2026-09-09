"""Equity curve -> performance statistics (Wave 9, spec section 5).

All formulas are closed-form numpy/pandas -- no `empyrical`, `quantstats`
or similar (the wave explicitly forbids adding one). Every statistic is
computed over whatever equity curve it is handed; the caller decides
whether that is one ticker, one walk-forward fold pooled across the
universe, or the aggregate.

The number that matters most here is **cost drag**: total rupees paid in
costs, and that figure as a percentage of the gross (pre-cost) profit.
A strategy that grosses 14% and pays 11% of it back in costs has to show
that, not footnote it (master brief I10 -- the degraded case must look
degraded).

Risk-free rate default: India's 91-day T-bill implicit yield was ~5.26%
p.a. as of 2026-09 (CEIC / RBI auction data, retrieved 2026-09-09). It is
a constructor argument -- state the value used in any report.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.forecasting.ml.strategy.simulator import Trade

TRADING_DAYS_PER_YEAR = 252
DEFAULT_RISK_FREE_RATE = 0.0526


@dataclass(frozen=True)
class PerformanceMetrics:
    sample_days: int
    n_trades: int
    cagr: float | None
    annual_volatility: float | None
    sharpe: float | None
    sortino: float | None
    calmar: float | None
    max_drawdown: float | None  # negative fraction, e.g. -0.23
    max_drawdown_days: int | None
    hit_rate: float | None
    avg_win: float | None
    avg_loss: float | None
    profit_factor: float | None
    exposure: float | None  # fraction of sessions with a position on
    annual_turnover: float | None  # gross traded notional / mean equity, annualised
    gross_return: float
    net_return: float
    total_cost_rupees: float
    cost_drag_fraction: float | None  # total_cost / gross_profit


def _cagr(equity: pd.Series, periods_per_year: int) -> float | None:
    if len(equity) < 2:
        return None
    start, end = float(equity.iloc[0]), float(equity.iloc[-1])
    if start <= 0 or end <= 0:
        return None
    years = (len(equity) - 1) / periods_per_year
    if years <= 0:
        return None
    return (end / start) ** (1 / years) - 1


def _max_drawdown(equity: pd.Series) -> tuple[float | None, int | None]:
    if len(equity) < 2:
        return None, None
    running_peak = equity.cummax()
    drawdown = equity / running_peak - 1
    trough = float(drawdown.min())

    longest = 0
    current = 0
    for eq, peak in zip(equity.to_numpy(), running_peak.to_numpy()):
        if eq < peak:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return trough, longest


def _trade_stats(trades: list[Trade]) -> tuple[float | None, float | None, float | None, float | None]:
    if not trades:
        return None, None, None, None
    pnls = np.array([t.net_pnl for t in trades], dtype=float)
    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]
    hit_rate = float(len(wins) / len(pnls))
    avg_win = float(wins.mean()) if len(wins) else 0.0
    avg_loss = float(losses.mean()) if len(losses) else 0.0
    gross_win = float(wins.sum())
    gross_loss = float(-losses.sum())
    profit_factor = (gross_win / gross_loss) if gross_loss > 0 else (math.inf if gross_win > 0 else None)
    return hit_rate, avg_win, avg_loss, profit_factor


def compute_metrics(
    *,
    equity_curve: pd.Series,
    trades: list[Trade],
    total_cost_rupees: float,
    gross_return: float,
    net_return: float,
    starting_capital: float,
    traded_notional: float,
    exposure_days: int,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
    risk_free_rate: float = DEFAULT_RISK_FREE_RATE,
) -> PerformanceMetrics:
    equity_curve = equity_curve.dropna().sort_index()
    n = len(equity_curve)
    if n < 2:
        return PerformanceMetrics(
            sample_days=n, n_trades=len(trades), cagr=None, annual_volatility=None,
            sharpe=None, sortino=None, calmar=None, max_drawdown=None, max_drawdown_days=None,
            hit_rate=None, avg_win=None, avg_loss=None, profit_factor=None, exposure=None,
            annual_turnover=None, gross_return=gross_return, net_return=net_return,
            total_cost_rupees=total_cost_rupees, cost_drag_fraction=None,
        )

    daily = equity_curve.pct_change().dropna()
    rf_daily = (1 + risk_free_rate) ** (1 / periods_per_year) - 1
    excess = daily - rf_daily

    vol = float(daily.std(ddof=1)) if len(daily) > 1 else 0.0
    annual_vol = vol * math.sqrt(periods_per_year) if vol else 0.0
    sharpe = (
        float(excess.mean() / daily.std(ddof=1) * math.sqrt(periods_per_year))
        if len(daily) > 1 and daily.std(ddof=1) > 0
        else None
    )
    downside = daily[daily < 0]
    downside_dev = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    sortino = (
        float(excess.mean() / downside_dev * math.sqrt(periods_per_year)) if downside_dev > 0 else None
    )

    cagr = _cagr(equity_curve, periods_per_year)
    max_dd, max_dd_days = _max_drawdown(equity_curve)
    calmar = (cagr / abs(max_dd)) if (cagr is not None and max_dd not in (None, 0)) else None

    hit_rate, avg_win, avg_loss, profit_factor = _trade_stats(trades)

    mean_equity = float(equity_curve.mean())
    years = (n - 1) / periods_per_year
    annual_turnover = (
        (traded_notional / mean_equity / years) if (mean_equity > 0 and years > 0) else None
    )

    gross_profit_rupees = gross_return * starting_capital
    cost_drag_fraction = (
        (total_cost_rupees / gross_profit_rupees) if gross_profit_rupees > 0 else None
    )

    return PerformanceMetrics(
        sample_days=n,
        n_trades=len(trades),
        cagr=cagr,
        annual_volatility=annual_vol,
        sharpe=sharpe,
        sortino=sortino,
        calmar=calmar,
        max_drawdown=max_dd,
        max_drawdown_days=max_dd_days,
        hit_rate=hit_rate,
        avg_win=avg_win,
        avg_loss=avg_loss,
        profit_factor=profit_factor,
        exposure=(exposure_days / n) if n else None,
        annual_turnover=annual_turnover,
        gross_return=gross_return,
        net_return=net_return,
        total_cost_rupees=total_cost_rupees,
        cost_drag_fraction=cost_drag_fraction,
    )
