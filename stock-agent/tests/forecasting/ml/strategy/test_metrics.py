"""compute_metrics — closed-form checks on hand-built equity curves, plus
the degenerate inputs (empty, single point, no trades, all-wins)."""

import numpy as np
import pandas as pd
import pytest

from app.forecasting.ml.strategy.costs import IndianEquityCostModel
from app.forecasting.ml.strategy.metrics import compute_metrics
from app.forecasting.ml.strategy.simulator import Trade

_CB = IndianEquityCostModel().buy_cost(0.0)  # a zero CostBreakdown for building Trades


def _trade(net_pnl: float) -> Trade:
    return Trade(
        ticker="T", entry_date=pd.Timestamp("2024-01-01"), entry_price=100.0,
        exit_date=pd.Timestamp("2024-01-10"), exit_price=100.0 + net_pnl / 10,
        quantity=10.0, holding_days=9, entry_costs=_CB, exit_costs=_CB,
        gross_pnl=net_pnl, net_pnl=net_pnl,
    )


def _curve(values: list[float]) -> pd.Series:
    return pd.Series(values, index=pd.bdate_range("2024-01-01", periods=len(values)))


def test_straight_line_growth_has_zero_drawdown_and_positive_sharpe() -> None:
    curve = _curve([100.0 * (1.001**i) for i in range(300)])
    m = compute_metrics(
        equity_curve=curve, trades=[], total_cost_rupees=0.0, gross_return=0.0, net_return=0.0,
        starting_capital=100.0, traded_notional=0.0, exposure_days=300,
    )
    assert m.max_drawdown == pytest.approx(0.0)
    assert m.max_drawdown_days == 0
    assert m.sharpe is not None and m.sharpe > 0
    assert m.cagr is not None and m.cagr > 0


def test_max_drawdown_value_and_duration() -> None:
    # peak 120 at idx 2, trough 90 at idx 5, recovers above 120 at idx 8
    curve = _curve([100, 110, 120, 110, 100, 90, 100, 115, 125, 130])
    m = compute_metrics(
        equity_curve=curve, trades=[], total_cost_rupees=0.0, gross_return=0.3, net_return=0.3,
        starting_capital=100.0, traded_notional=0.0, exposure_days=10,
    )
    assert m.max_drawdown == pytest.approx(90 / 120 - 1)  # -0.25
    assert m.max_drawdown_days == 5  # idx 3,4,5,6,7 below the 120 peak


def test_cost_drag_fraction_is_costs_over_gross_profit() -> None:
    curve = _curve([100_000, 105_000, 110_000])
    m = compute_metrics(
        equity_curve=curve, trades=[], total_cost_rupees=4_000.0,
        gross_return=0.14, net_return=0.10, starting_capital=100_000.0,
        traded_notional=0.0, exposure_days=3,
    )
    # gross profit = 0.14 * 100_000 = 14_000; drag = 4_000 / 14_000
    assert m.cost_drag_fraction == pytest.approx(4_000 / 14_000)


def test_profit_factor_all_wins_is_infinite_no_trades_is_none() -> None:
    curve = _curve([100, 101, 102])
    all_wins = compute_metrics(
        equity_curve=curve, trades=[_trade(10), _trade(5)], total_cost_rupees=0.0,
        gross_return=0.02, net_return=0.02, starting_capital=100.0, traded_notional=0.0, exposure_days=3,
    )
    assert all_wins.profit_factor == float("inf")
    assert all_wins.hit_rate == 1.0

    none_trades = compute_metrics(
        equity_curve=curve, trades=[], total_cost_rupees=0.0, gross_return=0.0, net_return=0.0,
        starting_capital=100.0, traded_notional=0.0, exposure_days=0,
    )
    assert none_trades.profit_factor is None
    assert none_trades.hit_rate is None


def test_mixed_trades_profit_factor() -> None:
    curve = _curve([100, 90, 105])
    m = compute_metrics(
        equity_curve=curve, trades=[_trade(30), _trade(-10), _trade(-5)], total_cost_rupees=0.0,
        gross_return=0.05, net_return=0.05, starting_capital=100.0, traded_notional=0.0, exposure_days=3,
    )
    assert m.profit_factor == pytest.approx(30 / 15)
    assert m.hit_rate == pytest.approx(1 / 3)
    assert m.avg_loss == pytest.approx(-7.5)


@pytest.mark.parametrize("values", [[], [100.0]])
def test_degenerate_curves_return_none_without_crashing(values: list[float]) -> None:
    m = compute_metrics(
        equity_curve=pd.Series(values, dtype=float), trades=[], total_cost_rupees=0.0,
        gross_return=0.0, net_return=0.0, starting_capital=100.0, traded_notional=0.0, exposure_days=0,
    )
    assert m.sharpe is None and m.cagr is None and m.max_drawdown is None


def test_turnover_scales_with_traded_notional() -> None:
    curve = _curve([1_000_000] * 253)  # ~1 year, flat
    low = compute_metrics(
        equity_curve=curve, trades=[], total_cost_rupees=0.0, gross_return=0.0, net_return=0.0,
        starting_capital=1_000_000.0, traded_notional=1_000_000.0, exposure_days=253,
    )
    high = compute_metrics(
        equity_curve=curve, trades=[], total_cost_rupees=0.0, gross_return=0.0, net_return=0.0,
        starting_capital=1_000_000.0, traded_notional=8_000_000.0, exposure_days=253,
    )
    assert high.annual_turnover == pytest.approx(8 * low.annual_turnover, rel=1e-6)
    assert low.annual_turnover == pytest.approx(1.0, abs=0.02)
