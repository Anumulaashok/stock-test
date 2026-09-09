"""Wave 9 — strategy backtest & cost model.

A measurement instrument, not a feature: it converts walk-forward
out-of-sample ML predictions into a simulated equity curve net of
realistic Indian delivery costs and reports whether that beats simply
buying and holding. A negative result is a successful outcome.

No execution, no broker adapter, no order placement anywhere in this
package (invariant S1).
"""

from app.forecasting.ml.strategy.costs import CostBreakdown, IndianEquityCostModel
from app.forecasting.ml.strategy.metrics import PerformanceMetrics, compute_metrics
from app.forecasting.ml.strategy.rules import BinaryThresholdRule
from app.forecasting.ml.strategy.simulator import (
    OhlcvIntegrityError,
    SimulationConfig,
    SimulationResult,
    Trade,
    simulate,
)

__all__ = [
    "BinaryThresholdRule",
    "CostBreakdown",
    "IndianEquityCostModel",
    "OhlcvIntegrityError",
    "PerformanceMetrics",
    "SimulationConfig",
    "SimulationResult",
    "Trade",
    "compute_metrics",
    "simulate",
]
