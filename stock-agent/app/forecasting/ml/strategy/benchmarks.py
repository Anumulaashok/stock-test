"""Mandatory benchmarks (Wave 9 invariant S5): no strategy result is ever
shown alone.

Two are produced for every run:

* **Buy-and-hold the same ticker** over the identical walk-forward test
  window, with the *same* `IndianEquityCostModel` applied to its two
  fills (one buy at the first session's open, one sell at the last
  session's close). This is a real, tradeable position, so it pays real
  costs -- just far fewer of them than an active strategy.

* **Buy-and-hold NIFTY 50** (`^NSEI`) over the same window, reported
  **gross**. The index is not directly tradeable (you would hold a fund
  or a basket, each with its own, different cost structure), so applying
  single-stock delivery STT and a flat per-scrip DP charge to it would be
  a category error. A two-trade hold's costs are immaterial at this
  horizon anyway (~0.2% round trip); the report states this explicitly
  rather than letting the code apply the wrong model silently.
"""

from __future__ import annotations

import pandas as pd

from app.forecasting.ml.strategy.costs import IndianEquityCostModel
from app.forecasting.ml.strategy.simulator import SimulationConfig, SimulationResult, Trade

_COST_FIELDS = (
    "brokerage", "stt", "exchange_txn", "sebi_turnover", "ipft", "stamp_duty", "gst", "dp_charge", "slippage",
)


def buy_and_hold(
    *,
    ticker: str,
    prices: pd.DataFrame,
    window: pd.DatetimeIndex,
    starting_capital: float,
    cost_model: IndianEquityCostModel | None,
    label: str | None = None,
) -> SimulationResult:
    """`window` is the set of test-period dates the active strategy was
    scored over; the benchmark is held across exactly that span. Pass
    `cost_model=None` for an untradeable index (NIFTY 50) to get a gross
    curve."""
    in_window = prices.index.intersection(window).sort_values()
    name = label or f"buy_and_hold:{ticker}"
    if len(in_window) < 2:
        empty = pd.Series(dtype=float)
        return SimulationResult(
            ticker=name, equity_curve=empty, trades=[], config=SimulationConfig(starting_capital=starting_capital),
            starting_capital=starting_capital, ending_equity=starting_capital, total_costs=0.0,
            cost_components=dict.fromkeys(_COST_FIELDS, 0.0), exposure_days=0, total_days=0,
        )

    entry_price = float(prices.loc[in_window[0], "open"])
    close = prices.loc[in_window, "close"].astype(float)

    cost_totals = dict.fromkeys(_COST_FIELDS, 0.0)
    entry_notional = starting_capital
    entry_costs = cost_model.buy_cost(entry_notional) if cost_model else None
    invested = entry_notional - (entry_costs.total if entry_costs else 0.0)
    shares = invested / entry_price if entry_price > 0 else 0.0

    equity_curve = shares * close
    equity_curve.iloc[0] = invested if cost_model else entry_notional

    exit_price = float(close.iloc[-1])
    exit_notional = shares * exit_price
    exit_costs = cost_model.sell_cost(exit_notional) if cost_model else None
    ending_equity = exit_notional - (exit_costs.total if exit_costs else 0.0)
    equity_curve.iloc[-1] = ending_equity

    total_costs = 0.0
    for bd in (entry_costs, exit_costs):
        if bd is None:
            continue
        total_costs += bd.total
        for f in _COST_FIELDS:
            cost_totals[f] += getattr(bd, f)

    gross_pnl = (exit_price - entry_price) * shares
    trade = Trade(
        ticker=name, entry_date=in_window[0], entry_price=entry_price,
        exit_date=in_window[-1], exit_price=exit_price, quantity=shares,
        holding_days=len(in_window) - 1,
        entry_costs=entry_costs or _zero(), exit_costs=exit_costs,
        gross_pnl=gross_pnl, net_pnl=gross_pnl - total_costs,
    )

    return SimulationResult(
        ticker=name,
        equity_curve=equity_curve,
        trades=[trade],
        config=SimulationConfig(starting_capital=starting_capital),
        starting_capital=starting_capital,
        ending_equity=float(ending_equity),
        total_costs=total_costs,
        cost_components=cost_totals,
        exposure_days=len(in_window),
        total_days=len(in_window),
        traded_notional=entry_notional + exit_notional,
    )


def _zero():
    from app.forecasting.ml.strategy.costs import CostBreakdown

    return CostBreakdown("buy", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
