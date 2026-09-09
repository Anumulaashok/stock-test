"""Orchestration: turn walk-forward out-of-sample model predictions into
simulated equity curves for one ticker or the whole universe, and pool
the folds (Wave 9, spec sections 2/5/6).

Signal generation mirrors `app.forecasting.ml.backtest._run_ticker_backtest`
exactly -- same features, same `build_targets`, same `walk_forward_splits`
(reused, never re-implemented, per invariant S2). For every fold the
model is fit on `fold.train_mask` and predicts on `fold.test_mask`; those
test-side predictions, and only those, become the signal series. A
prediction for any date inside a training window would be a bug.

Per-fold reporting pools across the universe (the wave's chosen approach):
a fold's rows are every trade whose entry date falls in that fold's test
window, across all tickers -- so a fold statistic is computed on ~100+
trades rather than the ~6 a single ticker contributes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.forecasting.ml.data import MlPriceHistoryService
from app.forecasting.ml.features import (
    FEATURE_COLUMNS,
    RELATIVE_STRENGTH_COLUMNS,
    build_price_features,
    build_relative_strength_features,
)
from app.forecasting.ml.horizons import HORIZON_TRADING_DAYS, MlHorizon
from app.forecasting.ml.strategy.benchmarks import buy_and_hold
from app.forecasting.ml.strategy.costs import IndianEquityCostModel
from app.forecasting.ml.strategy.metrics import PerformanceMetrics, compute_metrics
from app.forecasting.ml.strategy.rules import BinaryThresholdRule
from app.forecasting.ml.strategy.simulator import SimulationConfig, SimulationResult, Trade, simulate
from app.forecasting.ml.training import MODEL_FACTORIES

logger = logging.getLogger(__name__)

ALL_FEATURE_COLUMNS = FEATURE_COLUMNS + RELATIVE_STRENGTH_COLUMNS
DEFAULT_MODEL = "gradient_boosting_quantile"
MIN_USABLE_ROWS = 150
MIN_TRAIN_ROWS = 50


@dataclass
class TickerSignals:
    ticker: str
    prices: pd.DataFrame
    signals: pd.Series  # index: date, value: OOS predicted forward return
    fold_of_date: dict[pd.Timestamp, int]
    warning: str | None = None

    @property
    def is_usable(self) -> bool:
        return not self.signals.empty


@dataclass
class FoldReport:
    fold_index: int
    start: pd.Timestamp
    end: pd.Timestamp
    strategy: PerformanceMetrics
    benchmark_ticker: PerformanceMetrics
    benchmark_nifty: PerformanceMetrics


@dataclass
class StrategyBacktestResult:
    scope: str  # "TCS" or "universe (19 tickers)"
    horizon: MlHorizon
    model_name: str
    rule: BinaryThresholdRule
    sim_config: SimulationConfig
    cost_model: IndianEquityCostModel
    tickers_used: list[str]
    tickers_skipped: dict[str, str]
    test_start: pd.Timestamp
    test_end: pd.Timestamp
    round_trip_cost_bps: float
    strategy: PerformanceMetrics
    benchmark_ticker: PerformanceMetrics
    benchmark_nifty: PerformanceMetrics
    strategy_result: SimulationResult
    benchmark_ticker_result: SimulationResult
    benchmark_nifty_result: SimulationResult
    folds: list[FoldReport] = field(default_factory=list)
    n_configs_evaluated: int = 0


async def generate_signals(
    ticker: str,
    horizon: MlHorizon,
    *,
    model_name: str = DEFAULT_MODEL,
    price_service: MlPriceHistoryService | None = None,
    n_folds: int = 5,
) -> TickerSignals:
    price_service = price_service or MlPriceHistoryService()
    price_result = await price_service.get_history(ticker, period="5y")
    if not price_result.is_usable:
        return TickerSignals(ticker, pd.DataFrame(), pd.Series(dtype=float), {}, price_result.warning)

    benchmark_result = await price_service.get_benchmark_history(period="5y")
    features = build_price_features(price_result.frame)
    if benchmark_result.is_usable:
        features = features.join(
            build_relative_strength_features(price_result.frame["close"], benchmark_result.frame["close"])
        )
    targets = build_targets_frame(price_result.frame["close"])
    merged = features.join(targets)
    merged["date"] = merged.index

    target_col = f"target_return_{horizon.value}"
    feature_columns = [c for c in ALL_FEATURE_COLUMNS if c in merged.columns]
    usable = merged.dropna(subset=feature_columns + [target_col])
    if len(usable) < MIN_USABLE_ROWS:
        return TickerSignals(
            ticker, price_result.frame, pd.Series(dtype=float), {},
            f"only {len(usable)} usable rows (need >= {MIN_USABLE_ROWS})",
        )

    folds = walk_forward(usable["date"], n_folds=n_folds)
    if not folds:
        return TickerSignals(ticker, price_result.frame, pd.Series(dtype=float), {}, "no walk-forward folds")

    factory = MODEL_FACTORIES[model_name]
    predictions: dict[pd.Timestamp, float] = {}
    fold_of_date: dict[pd.Timestamp, int] = {}
    for fold in folds:
        X_train = usable.loc[fold.train_mask, feature_columns]
        y_train = usable.loc[fold.train_mask, target_col]
        test_slice = usable.loc[fold.test_mask]
        if len(X_train) < MIN_TRAIN_ROWS or test_slice.empty:
            continue
        model = factory()
        model.fit(X_train, y_train)
        predicted = np.asarray(model.predict(test_slice[feature_columns]), dtype=float)
        for date_value, pred in zip(test_slice["date"], predicted):
            ts = pd.Timestamp(date_value)
            predictions[ts] = float(pred)
            fold_of_date[ts] = fold.fold_index

    signals = pd.Series(predictions).sort_index()
    return TickerSignals(ticker, price_result.frame, signals, fold_of_date)


# Thin indirections so the reused functions are imported in exactly one place
# and a test can see they are the real ones.
def build_targets_frame(close: pd.Series) -> pd.DataFrame:
    from app.forecasting.ml.targets import build_targets

    return build_targets(close)


def walk_forward(dates: pd.Series, *, n_folds: int = 5):
    from app.forecasting.ml.validation import walk_forward_splits

    return walk_forward_splits(dates, n_folds=n_folds)


def _aggregate_curves(curves: list[pd.Series], starting_capital_each: float) -> pd.Series:
    if not curves:
        return pd.Series(dtype=float)
    all_dates = sorted(set().union(*[set(c.index) for c in curves]))
    idx = pd.DatetimeIndex(all_dates)
    total = pd.Series(0.0, index=idx)
    for curve in curves:
        aligned = curve.reindex(idx).ffill()
        aligned = aligned.fillna(starting_capital_each)  # before this sleeve's first fill
        total = total + aligned
    return total


def _pool_trades(results: list[SimulationResult]) -> list[Trade]:
    return [t for r in results for t in r.trades]


def _sum_costs(results: list[SimulationResult]) -> tuple[float, dict[str, float]]:
    total = 0.0
    components: dict[str, float] = {}
    for r in results:
        total += r.total_costs
        for k, v in r.cost_components.items():
            components[k] = components.get(k, 0.0) + v
    return total, components


def build_result(
    *,
    scope: str,
    horizon: MlHorizon,
    model_name: str,
    signal_set: list[TickerSignals],
    tickers_skipped: dict[str, str],
    nifty_prices: pd.DataFrame,
    rule: BinaryThresholdRule,
    sim_config: SimulationConfig,
    cost_model: IndianEquityCostModel,
    risk_free_rate: float,
) -> StrategyBacktestResult:
    usable = [s for s in signal_set if s.is_usable]
    if not usable:
        raise ValueError("no usable tickers produced signals")

    n = len(usable)
    capital_each = sim_config.starting_capital / n
    sleeve_config = SimulationConfig(
        starting_capital=capital_each,
        rebalance_band=sim_config.rebalance_band,
        cash_floor_fraction=sim_config.cash_floor_fraction,
    )

    test_start = min(s.signals.index[0] for s in usable)
    test_end = max(s.signals.index[-1] for s in usable)
    window = pd.DatetimeIndex(sorted({d for s in usable for d in s.prices.index if test_start <= d <= test_end}))

    strat_results: list[SimulationResult] = []
    bh_results: list[SimulationResult] = []
    for s in usable:
        strat_results.append(
            simulate(
                ticker=s.ticker, prices=s.prices, signals=s.signals,
                rule=rule, cost_model=cost_model, config=sleeve_config,
            )
        )
        bh_results.append(
            buy_and_hold(
                ticker=s.ticker, prices=s.prices, window=window,
                starting_capital=capital_each, cost_model=cost_model,
            )
        )

    strat_curve = _aggregate_curves([r.equity_curve for r in strat_results], capital_each)
    bh_curve = _aggregate_curves([r.equity_curve for r in bh_results], capital_each)

    nifty_result = buy_and_hold(
        ticker="^NSEI", prices=nifty_prices, window=window,
        starting_capital=sim_config.starting_capital, cost_model=None, label="buy_and_hold:NIFTY 50 (gross)",
    )

    strat_costs, strat_cost_components = _sum_costs(strat_results)
    bh_costs, _ = _sum_costs(bh_results)
    strat_trades = _pool_trades(strat_results)
    bh_trades = _pool_trades(bh_results)

    strat_start_cap = sim_config.starting_capital
    strat_metrics = compute_metrics(
        equity_curve=strat_curve, trades=strat_trades, total_cost_rupees=strat_costs,
        gross_return=_ret(strat_curve, strat_start_cap) + strat_costs / strat_start_cap,
        net_return=_ret(strat_curve, strat_start_cap), starting_capital=strat_start_cap,
        traded_notional=sum(r.traded_notional for r in strat_results),
        exposure_days=_exposure_from_curve(strat_results), risk_free_rate=risk_free_rate,
    )
    bh_metrics = compute_metrics(
        equity_curve=bh_curve, trades=bh_trades, total_cost_rupees=bh_costs,
        gross_return=_ret(bh_curve, strat_start_cap) + bh_costs / strat_start_cap,
        net_return=_ret(bh_curve, strat_start_cap), starting_capital=strat_start_cap,
        traded_notional=sum(r.traded_notional for r in bh_results),
        exposure_days=len(bh_curve), risk_free_rate=risk_free_rate,
    )
    nifty_metrics = compute_metrics(
        equity_curve=nifty_result.equity_curve, trades=nifty_result.trades, total_cost_rupees=0.0,
        gross_return=_ret(nifty_result.equity_curve, sim_config.starting_capital),
        net_return=_ret(nifty_result.equity_curve, sim_config.starting_capital),
        starting_capital=sim_config.starting_capital,
        traded_notional=nifty_result.traded_notional, exposure_days=nifty_result.total_days,
        risk_free_rate=risk_free_rate,
    )

    fold_reports = _build_fold_reports(
        usable, strat_curve, bh_curve, nifty_result.equity_curve,
        strat_trades, bh_trades, strat_start_cap, sim_config.starting_capital, risk_free_rate,
    )

    example_notional = capital_each * rule.max_position_weight
    aggregated_strategy_result = SimulationResult(
        ticker=scope, equity_curve=strat_curve, trades=strat_trades, config=sim_config,
        starting_capital=strat_start_cap, ending_equity=float(strat_curve.iloc[-1]) if not strat_curve.empty else strat_start_cap,
        total_costs=strat_costs, cost_components=strat_cost_components,
        exposure_days=_exposure_from_curve(strat_results),
        total_days=len(strat_curve), traded_notional=sum(r.traded_notional for r in strat_results),
    )
    aggregated_bh_result = SimulationResult(
        ticker="buy_and_hold:ticker basket", equity_curve=bh_curve, trades=bh_trades, config=sim_config,
        starting_capital=strat_start_cap, ending_equity=float(bh_curve.iloc[-1]) if not bh_curve.empty else strat_start_cap,
        total_costs=bh_costs, cost_components={}, exposure_days=len(bh_curve), total_days=len(bh_curve),
        traded_notional=sum(r.traded_notional for r in bh_results),
    )

    return StrategyBacktestResult(
        scope=scope, horizon=horizon, model_name=model_name, rule=rule, sim_config=sim_config,
        cost_model=cost_model, tickers_used=[s.ticker for s in usable], tickers_skipped=tickers_skipped,
        test_start=test_start, test_end=test_end,
        round_trip_cost_bps=cost_model.estimate_round_trip_bps(example_notional),
        strategy=strat_metrics, benchmark_ticker=bh_metrics, benchmark_nifty=nifty_metrics,
        strategy_result=aggregated_strategy_result, benchmark_ticker_result=aggregated_bh_result,
        benchmark_nifty_result=nifty_result, folds=fold_reports,
    )


def _ret(curve: pd.Series, starting_capital: float) -> float:
    if curve.empty or starting_capital <= 0:
        return 0.0
    return float(curve.iloc[-1]) / starting_capital - 1


def _exposure_from_curve(results: list[SimulationResult]) -> int:
    return sum(r.exposure_days for r in results) // max(len(results), 1)


def _build_fold_reports(
    usable: list[TickerSignals],
    strat_curve: pd.Series,
    bh_curve: pd.Series,
    nifty_curve: pd.Series,
    strat_trades: list[Trade],
    bh_trades: list[Trade],
    strat_capital: float,
    nifty_capital: float,
    risk_free_rate: float,
) -> list[FoldReport]:
    fold_dates: dict[int, list[pd.Timestamp]] = {}
    for s in usable:
        for date_value, fold_index in s.fold_of_date.items():
            fold_dates.setdefault(fold_index, []).append(pd.Timestamp(date_value))
    reports: list[FoldReport] = []
    for fold_index in sorted(fold_dates):
        dates = sorted(fold_dates[fold_index])
        start, end = dates[0], dates[-1]

        def _seg(curve: pd.Series) -> pd.Series:
            return curve[(curve.index >= start) & (curve.index <= end)]

        def _fold_trades(trades: list[Trade]) -> list[Trade]:
            return [t for t in trades if start <= t.entry_date <= end]

        seg_strat, seg_bh, seg_nifty = _seg(strat_curve), _seg(bh_curve), _seg(nifty_curve)
        reports.append(
            FoldReport(
                fold_index=fold_index, start=start, end=end,
                strategy=compute_metrics(
                    equity_curve=seg_strat, trades=_fold_trades(strat_trades), total_cost_rupees=0.0,
                    gross_return=_ret(seg_strat, _first(seg_strat)), net_return=_ret(seg_strat, _first(seg_strat)),
                    starting_capital=_first(seg_strat), traded_notional=0.0, exposure_days=len(seg_strat),
                    risk_free_rate=risk_free_rate,
                ),
                benchmark_ticker=compute_metrics(
                    equity_curve=seg_bh, trades=_fold_trades(bh_trades), total_cost_rupees=0.0,
                    gross_return=_ret(seg_bh, _first(seg_bh)), net_return=_ret(seg_bh, _first(seg_bh)),
                    starting_capital=_first(seg_bh), traded_notional=0.0, exposure_days=len(seg_bh),
                    risk_free_rate=risk_free_rate,
                ),
                benchmark_nifty=compute_metrics(
                    equity_curve=seg_nifty, trades=[], total_cost_rupees=0.0,
                    gross_return=_ret(seg_nifty, _first(seg_nifty)), net_return=_ret(seg_nifty, _first(seg_nifty)),
                    starting_capital=_first(seg_nifty), traded_notional=0.0, exposure_days=len(seg_nifty),
                    risk_free_rate=risk_free_rate,
                ),
            )
        )
    return reports


def _first(curve: pd.Series) -> float:
    return float(curve.iloc[0]) if not curve.empty else 1.0
