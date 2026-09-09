"""BinaryThresholdRule — the signal-to-weight mapping."""

import math

import pytest

from app.forecasting.ml.strategy.rules import BinaryThresholdRule


def test_predicted_return_above_threshold_takes_full_weight() -> None:
    rule = BinaryThresholdRule(entry_threshold=0.0, max_position_weight=0.9)
    assert rule.target_weight(0.001) == 0.9
    assert rule.target_weight(0.5) == 0.9


def test_predicted_return_at_or_below_threshold_is_flat() -> None:
    rule = BinaryThresholdRule(entry_threshold=0.02)
    assert rule.target_weight(0.02) == 0.0  # strictly greater required
    assert rule.target_weight(0.0) == 0.0
    assert rule.target_weight(-0.1) == 0.0


def test_nan_prediction_is_flat_never_held() -> None:
    assert BinaryThresholdRule().target_weight(math.nan) == 0.0


def test_rejects_out_of_range_max_weight() -> None:
    with pytest.raises(ValueError):
        BinaryThresholdRule(max_position_weight=0.0)
    with pytest.raises(ValueError):
        BinaryThresholdRule(max_position_weight=1.5)
