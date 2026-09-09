"""Target-weight simulator: an out-of-sample signal series + a daily
price frame -> a trade blotter and a daily equity curve, net of costs
(Wave 9, spec section 5).

Design, per the wave's approach discussion:

* **Daily-rebalanced target weight.** Every session's prediction updates
  one target weight for one position. There is never more than one open
  position per ticker, so overlapping hold-to-horizon tranches -- and the
  autocorrelated-return / inflated-Sharpe problem they create -- cannot
  arise by construction.
* **The rebalance band is the turnover control** (§5): a trade is placed
  only when the target weight differs from the currently held weight by
  more than `rebalance_band`. Turnover pays costs, so the band is a
  first-class parameter, not buried.
* **No same-bar fill** (Wave 9 invariant S3). A signal is known at
  session *t*'s close; the resulting trade fills at session *t+1*'s
  **open**. A signal on the last available session is never fillable and
  is dropped. `test_simulator.py` asserts the fill price is the *t+1*
  open and fails if it is ever the *t* close.
* **Long-only, no leverage, no shorting** (S1/S5): target weight is
  clamped to `[0, max_position_weight]` and a cash floor is always held.
* Slippage is booked as an explicit cost line (see `costs.py`) rather
  than by nudging the fill price -- economically identical over a round
  trip and it keeps `open[t+1]` as the single reference price.

Shares are continuous (no lot-size / integer-share model -- the data
does not carry lot sizes and the flat DP charge, which is what actually
hurts small positions, is unaffected by rounding).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

import pandas as pd

from app.forecasting.ml.strategy.costs import CostBreakdown, IndianEquityCostModel
from app.forecasting.ml.strategy.rules import BinaryThresholdRule

logger = logging.getLogger(__name__)


class OhlcvIntegrityError(ValueError):
    """Raised when the price frame's open equals its close on every row
    -- the signature of a provider that duplicates the daily close across
    OHLCV fields (master brief I8). A *t+1* open fill is only honest with
    real opens; without them S3 silently degrades to a same-bar close
    fill, so the simulator refuses to run."""


@dataclass(frozen=True)
class Trade:
    ticker: str
    entry_date: pd.Timestamp
    entry_price: float
    exit_date: pd.Timestamp | None
    exit_price: float | None
    quantity: float
    holding_days: int | None
    entry_costs: CostBreakdown
    exit_costs: CostBreakdown | None
    gross_pnl: float  # (exit_price - entry_price) * quantity, or mark-to-market if still open
    net_pnl: float  # gross_pnl minus entry and exit costs

    @property
    def is_open(self) -> bool:
        return self.exit_date is None

    @property
    def total_costs(self) -> float:
        return self.entry_costs.total + (self.exit_costs.total if self.exit_costs else 0.0)


@dataclass
class SimulationConfig:
    starting_capital: float = 1_000_000.0
    rebalance_band: float = 0.10  # trade only when |target_w - held_w| exceeds this
    cash_floor_fraction: float = 0.02  # never deploy the last 2% of equity


@dataclass
class SimulationResult:
    ticker: str
    equity_curve: pd.Series  # index: date, value: total equity at that session's close
    trades: list[Trade]
    config: SimulationConfig
    starting_capital: float
    ending_equity: float
    total_costs: float
    cost_components: dict[str, float] = field(default_factory=dict)
    exposure_days: int = 0
    total_days: int = 0
    traded_notional: float = 0.0  # sum of |fill notional| across every buy and sell

    @property
    def net_profit(self) -> float:
        return self.ending_equity - self.starting_capital

    @property
    def gross_profit(self) -> float:
        """Net profit plus every rupee of cost paid -- the P&L the same
        fills would have produced under a zero-cost model, to first
        order (exact for the rupee attribution the report needs)."""
        return self.net_profit + self.total_costs

    @property
    def net_return(self) -> float:
        return self.net_profit / self.starting_capital if self.starting_capital else 0.0

    @property
    def gross_return(self) -> float:
        return self.gross_profit / self.starting_capital if self.starting_capital else 0.0

    @property
    def daily_returns(self) -> pd.Series:
        return self.equity_curve.pct_change().dropna()


_COST_FIELDS = (
    "brokerage",
    "stt",
    "exchange_txn",
    "sebi_turnover",
    "ipft",
    "stamp_duty",
    "gst",
    "dp_charge",
    "slippage",
)


def _assert_real_ohlcv(prices: pd.DataFrame) -> None:
    if prices.empty:
        return
    if bool((prices["open"] == prices["close"]).all()):
        raise OhlcvIntegrityError(
            "open == close on every row: this price source does not provide real opens, "
            "so a t+1-open fill cannot be simulated honestly (master brief I8)."
        )


def simulate(
    *,
    ticker: str,
    prices: pd.DataFrame,
    signals: pd.Series,
    rule: BinaryThresholdRule | None = None,
    cost_model: IndianEquityCostModel | None = None,
    config: SimulationConfig | None = None,
) -> SimulationResult:
    """`prices` is indexed by tz-naive date with at least `open` and
    `close` columns (an `MlPriceHistoryService` frame). `signals` is
    indexed by date; each value is the model's out-of-sample predicted
    forward return known at that session's close. Dates in `signals` that
    are absent from `prices` are ignored."""
    rule = rule or BinaryThresholdRule()
    cost_model = cost_model or IndianEquityCostModel()
    config = config or SimulationConfig()

    _assert_real_ohlcv(prices)

    if rule.max_position_weight > 1.0 - config.cash_floor_fraction + 1e-9:
        raise ValueError("rule.max_position_weight leaves less than the configured cash floor")

    trading_dates = list(prices.index)
    date_pos = {d: i for i, d in enumerate(trading_dates)}
    signal_dates = [d for d in signals.index if d in date_pos]

    cash = config.starting_capital
    shares = 0.0
    avg_cost = 0.0
    open_trade: dict | None = None

    equity_by_date: dict[pd.Timestamp, float] = {}
    trades: list[Trade] = []
    cost_totals = dict.fromkeys(_COST_FIELDS, 0.0)
    traded_notional = 0.0
    exposure_days = 0

    if not signal_dates:
        curve = pd.Series(dtype=float)
        return SimulationResult(
            ticker=ticker, equity_curve=curve, trades=[], config=config,
            starting_capital=config.starting_capital, ending_equity=config.starting_capital,
            total_costs=0.0, cost_components=cost_totals, exposure_days=0, total_days=0,
        )

    start_i = date_pos[signal_dates[0]]
    end_i = date_pos[signal_dates[-1]]

    for i in range(start_i, end_i + 1):
        today = trading_dates[i]
        close_today = float(prices["close"].iloc[i])

        # --- fill any trade decided at yesterday's close, at today's open ---
        if i > start_i:
            prev = trading_dates[i - 1]
            target_w = _target_weight(signals, prev, rule)
            equity_at_decision = equity_by_date[prev]
            held_w = (shares * float(prices["close"].iloc[i - 1])) / equity_at_decision if equity_at_decision > 0 else 0.0
            if abs(target_w - held_w) > config.rebalance_band:
                fill_price = float(prices["open"].iloc[i])
                target_value = target_w * equity_at_decision
                target_shares = target_value / fill_price if fill_price > 0 else 0.0
                delta_shares = target_shares - shares
                notional = abs(delta_shares) * fill_price
                if notional > 0 and fill_price > 0:
                    if delta_shares > 0:
                        breakdown = cost_model.buy_cost(notional)
                        cash -= notional + breakdown.total
                        avg_cost = (
                            (avg_cost * shares + notional) / (shares + delta_shares)
                            if shares + delta_shares > 0
                            else fill_price
                        )
                        shares += delta_shares
                        if open_trade is None:
                            open_trade = {
                                "entry_date": today, "entry_price": fill_price,
                                "quantity": delta_shares, "entry_costs": breakdown,
                                "entry_index": i,
                            }
                    else:
                        sold = -delta_shares
                        breakdown = cost_model.sell_cost(notional)
                        cash += notional - breakdown.total
                        shares += delta_shares
                        if open_trade is not None:
                            realized_gross = (fill_price - open_trade["entry_price"]) * open_trade["quantity"]
                            trades.append(
                                Trade(
                                    ticker=ticker,
                                    entry_date=open_trade["entry_date"],
                                    entry_price=open_trade["entry_price"],
                                    exit_date=today,
                                    exit_price=fill_price,
                                    quantity=open_trade["quantity"],
                                    holding_days=i - open_trade["entry_index"],
                                    entry_costs=open_trade["entry_costs"],
                                    exit_costs=breakdown,
                                    gross_pnl=realized_gross,
                                    net_pnl=realized_gross
                                    - open_trade["entry_costs"].total
                                    - breakdown.total,
                                )
                            )
                            open_trade = None
                        if abs(shares) < 1e-9:
                            shares = 0.0
                            avg_cost = 0.0
                    traded_notional += notional
                    for f in _COST_FIELDS:
                        cost_totals[f] += getattr(breakdown, f)

        equity = cash + shares * close_today
        equity_by_date[today] = equity
        if shares > 0:
            exposure_days += 1

    # --- mark any still-open position to the last close ---
    last_date = trading_dates[end_i]
    last_close = float(prices["close"].iloc[end_i])
    if open_trade is not None and shares > 0:
        unrealized_gross = (last_close - open_trade["entry_price"]) * open_trade["quantity"]
        trades.append(
            Trade(
                ticker=ticker,
                entry_date=open_trade["entry_date"],
                entry_price=open_trade["entry_price"],
                exit_date=None,
                exit_price=None,
                quantity=open_trade["quantity"],
                holding_days=None,
                entry_costs=open_trade["entry_costs"],
                exit_costs=None,
                gross_pnl=unrealized_gross,
                net_pnl=unrealized_gross - open_trade["entry_costs"].total,
            )
        )

    equity_curve = pd.Series(equity_by_date).sort_index()
    total_costs = sum(cost_totals.values())
    return SimulationResult(
        ticker=ticker,
        equity_curve=equity_curve,
        trades=trades,
        config=config,
        starting_capital=config.starting_capital,
        ending_equity=float(equity_curve.iloc[-1]) if not equity_curve.empty else config.starting_capital,
        total_costs=total_costs,
        cost_components=cost_totals,
        exposure_days=exposure_days,
        total_days=len(equity_curve),
        traded_notional=traded_notional,
    )


def _target_weight(signals: pd.Series, on_date: pd.Timestamp, rule: BinaryThresholdRule) -> float:
    if on_date not in signals.index:
        return 0.0
    value = signals.loc[on_date]
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return 0.0
    return rule.target_weight(float(value))
