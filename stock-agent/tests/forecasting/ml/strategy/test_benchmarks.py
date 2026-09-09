"""buy_and_hold — the mandatory benchmark (S5). Covers the costed
single-stock hold, the gross (untradeable-index) hold, and the
too-short-window edge case."""

import pandas as pd
import pytest

from app.forecasting.ml.strategy.benchmarks import buy_and_hold
from app.forecasting.ml.strategy.costs import IndianEquityCostModel


def _frame(opens: list[float], closes: list[float]) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=len(opens))
    return pd.DataFrame({"open": opens, "high": closes, "low": opens, "close": closes,
                         "volume": [1] * len(opens)}, index=idx)


def test_costed_hold_buys_at_first_open_sells_at_last_close() -> None:
    prices = _frame([100, 101, 102, 103, 104], [100, 101, 102, 103, 110])
    result = buy_and_hold(
        ticker="TCS", prices=prices, window=prices.index, starting_capital=1_000_000,
        cost_model=IndianEquityCostModel(),
    )
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.entry_price == pytest.approx(100.0)  # open[0]
    assert trade.exit_price == pytest.approx(110.0)  # close[-1]
    assert result.total_costs > 0
    # only two fills, so cost is far below an active strategy's
    assert result.total_costs < 0.01 * result.starting_capital
    assert result.ending_equity > result.starting_capital  # +10% gross beats the cost


def test_gross_hold_has_no_costs() -> None:
    prices = _frame([100, 100, 100, 100], [100, 105, 103, 108])
    result = buy_and_hold(
        ticker="^NSEI", prices=prices, window=prices.index, starting_capital=1_000_000,
        cost_model=None, label="buy_and_hold:NIFTY 50 (gross)",
    )
    assert result.total_costs == 0.0
    assert result.ending_equity == pytest.approx(1_000_000 * 108 / 100)
    assert result.ticker == "buy_and_hold:NIFTY 50 (gross)"


def test_window_shorter_than_two_sessions_returns_empty_result() -> None:
    prices = _frame([100, 101, 102], [100, 101, 102])
    one_day = prices.index[:1]
    result = buy_and_hold(
        ticker="T", prices=prices, window=one_day, starting_capital=1_000, cost_model=None,
    )
    assert result.equity_curve.empty
    assert result.ending_equity == pytest.approx(1_000)
    assert result.trades == []


def test_window_restricts_the_hold_span() -> None:
    prices = _frame([100] * 10, list(range(100, 110)))
    mid = prices.index[3:7]
    result = buy_and_hold(ticker="T", prices=prices, window=mid, starting_capital=1_000, cost_model=None)
    assert result.trades[0].entry_date == prices.index[3]
    assert result.trades[0].exit_date == prices.index[6]
    assert result.total_days == 4
