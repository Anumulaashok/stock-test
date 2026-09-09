"""Signal rule: one out-of-sample predicted return -> one target
position weight (Wave 9, spec section 3).

The rule is a **binary threshold** by deliberate choice (recorded in the
wave's approach discussion): full weight when the model's predicted
forward return clears a threshold, flat otherwise. The alternative rules
(weight proportional to predicted magnitude; cross-sectional rank) both
lean on the models' *return calibration*, which the accuracy record does
not support -- directional accuracy is the only property those models
have demonstrated, and a binary threshold is the rule that uses only
that.

Long-only, no leverage: the output is always in `[0, max_position_weight]`
(delivery cannot short, Wave 9 invariant S1/S5). A `NaN` prediction (a
fold with no valid model output for that row) maps to weight 0, never to
a held position by default.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class BinaryThresholdRule:
    entry_threshold: float = 0.0  # predicted forward return above this -> take the position
    max_position_weight: float = 0.95  # leaves a cash buffer; see simulator cash floor

    def __post_init__(self) -> None:
        if not 0.0 < self.max_position_weight <= 1.0:
            raise ValueError("max_position_weight must be in (0, 1]")

    def target_weight(self, predicted_return: float) -> float:
        if predicted_return is None or math.isnan(predicted_return):
            return 0.0
        return self.max_position_weight if predicted_return > self.entry_threshold else 0.0
