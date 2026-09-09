"""Simulator behaviour, with the S3 no-same-bar-fill test as the
centrepiece: it is constructed so it passes only when the fill uses the
*t+1* open, and fails on any implementation that fills at *t*'s close."""

import numpy as np
import pandas as pd
import pytest

from app.forecasting.ml.strategy.costs import IndianEquityCostModel
from app.forecasting.ml.strategy.rules import BinaryThresholdRule
from app.forecasting.ml.strategy.simulator import (
    OhlcvIntegrityError,
    SimulationConfig,
    simulate,
)

ZERO_COST = IndianEquityCostModel(
    brokerage_rate=0.0, brokerage_cap_rupees=0.0, brokerage_floor_rupees=0.0,
    stt_buy_rate=0.0, stt_sell_rate=0.0, exchange_txn_rate=0.0, sebi_turnover_rate=0.0,
    ipft_rate=0.0, stamp_duty_buy_rate=0.0, gst_rate=0.0, dp_charge_rupees=0.0,
    slippage_bps_per_side=0.0,
)


def _frame(opens: list[float], closes: list[float]) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=len(opens))
    return pd.DataFrame(
        {"open": opens, "high": [max(o, c) for o, c in zip(opens, closes)],
         "low": [min(o, c) for o, c in zip(opens, closes)], "close": closes,
         "volume": [1_000_000] * len(opens)},
        index=idx,
    )


def test_s3_signal_fills_at_next_session_open_not_this_close() -> None:
    # close[d2] = 100 is favourable and fires the signal; open[d3] gaps
    # down to 90. A t+1-open fill enters at 90; a same-bar fill would
    # (wrongly) enter at 100.
    opens = [100, 100, 100, 90, 100, 100]
    closes = [100, 100, 100, 95, 110, 110]
    prices = _frame(opens, closes)
    signals = pd.Series([0.0, 0.0, 0.05, 0.05, 0.05, 0.05], index=prices.index)

    result = simulate(
        ticker="T", prices=prices, signals=signals,
        rule=BinaryThresholdRule(), cost_model=ZERO_COST,
        config=SimulationConfig(starting_capital=1_000_000, rebalance_band=0.10),
    )

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.entry_date == prices.index[3]
    assert trade.entry_price == pytest.approx(90.0)  # open[d3]
    assert trade.entry_price != pytest.approx(float(prices["close"].iloc[2]))  # not close[d2]

    # Entering at 90 and marking to 110 is a ~22% gain on the invested
    # sleeve; a same-bar entry at 100 would show only ~10%.
    invested = result.starting_capital * BinaryThresholdRule().max_position_weight
    expected_gross = invested * (110 / 90 - 1)
    assert result.gross_profit == pytest.approx(expected_gross, rel=1e-6)


def test_signal_on_final_session_is_never_filled() -> None:
    prices = _frame([100, 101, 100], [100, 100, 100])
    signals = pd.Series([0.0, 0.0, 0.9], index=prices.index)  # only the last day is bullish
    result = simulate(ticker="T", prices=prices, signals=signals, cost_model=ZERO_COST)
    assert result.trades == []
    assert result.ending_equity == pytest.approx(result.starting_capital)


def test_flat_signal_never_trades_and_equity_is_constant() -> None:
    prices = _frame([100, 101, 102, 103], [101, 102, 103, 104])
    signals = pd.Series([-0.1, -0.2, 0.0, -0.05], index=prices.index)
    result = simulate(ticker="T", prices=prices, signals=signals, cost_model=ZERO_COST)
    assert result.trades == []
    assert (result.equity_curve == result.starting_capital).all()
    assert result.total_costs == 0.0


def test_round_trip_records_entry_exit_and_holding_period() -> None:
    opens = [100, 100, 102, 104, 106, 108, 110]
    closes = [100, 101, 103, 105, 107, 109, 111]
    prices = _frame(opens, closes)
    # bullish through d1..d3, then flips negative -> exit filled at d5 open
    signals = pd.Series([0.0, 0.05, 0.05, 0.05, -0.05, -0.05, -0.05], index=prices.index)
    result = simulate(ticker="T", prices=prices, signals=signals, cost_model=ZERO_COST)

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.entry_date == prices.index[2]  # signal at d1 -> fill d2 open
    assert trade.entry_price == pytest.approx(102.0)
    assert trade.exit_date == prices.index[5]  # signal flips at d4 -> fill d5 open
    assert trade.exit_price == pytest.approx(108.0)
    assert trade.holding_days == 3
    assert not trade.is_open
    assert trade.gross_pnl == pytest.approx(trade.quantity * (108.0 - 102.0))


def test_costs_reduce_net_return_versus_a_zero_cost_model() -> None:
    opens = [100] * 8
    closes = [100, 101, 102, 103, 104, 105, 106, 107]
    prices = _frame(opens, closes)
    signals = pd.Series([0.05] * 8, index=prices.index)

    free = simulate(ticker="T", prices=prices, signals=signals, cost_model=ZERO_COST)
    costed = simulate(ticker="T", prices=prices, signals=signals, cost_model=IndianEquityCostModel())

    assert costed.total_costs > 0
    assert costed.net_return < free.net_return
    assert costed.gross_profit == pytest.approx(costed.net_profit + costed.total_costs)


def test_rejects_a_frame_with_no_real_opens() -> None:
    prices = _frame([100, 101, 102], [100, 101, 102])  # open == close everywhere
    signals = pd.Series([0.1, 0.1, 0.1], index=prices.index)
    with pytest.raises(OhlcvIntegrityError):
        simulate(ticker="T", prices=prices, signals=signals)


def test_band_wider_than_max_weight_never_trades() -> None:
    prices = _frame([100, 101, 102, 103], [101, 102, 103, 104])
    signals = pd.Series([0.5, 0.5, 0.5, 0.5], index=prices.index)
    result = simulate(
        ticker="T", prices=prices, signals=signals, cost_model=ZERO_COST,
        config=SimulationConfig(rebalance_band=0.99),  # > max_position_weight 0.95
    )
    assert result.trades == []


def test_nan_signal_maps_to_flat() -> None:
    prices = _frame([100, 101, 100, 101], [100, 100, 100, 100])
    signals = pd.Series([np.nan, np.nan, np.nan, np.nan], index=prices.index)
    result = simulate(ticker="T", prices=prices, signals=signals, cost_model=ZERO_COST)
    assert result.trades == []
    assert result.ending_equity == pytest.approx(result.starting_capital)
