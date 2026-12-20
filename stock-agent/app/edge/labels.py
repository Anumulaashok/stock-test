"""How a call is judged.

A call is right when it beats the benchmark over the same sessions, not
when the price merely rises: over a year most large stocks rise, so
"went up" is a base rate, not skill. Trades are scored by which barrier
the price touches first: target, stop, or the time limit."""

from dataclasses import dataclass
from enum import StrEnum

import numpy as np
import pandas as pd


def excess_return(close: pd.DataFrame, benchmark: pd.Series, sessions: int) -> pd.DataFrame:
    """Forward return of each column minus the benchmark's over the same
    `sessions` trading rows. The last `sessions` rows are NaN: the
    outcome is not known yet."""
    stock = close.shift(-sessions) / close - 1
    bench = benchmark.shift(-sessions) / benchmark - 1
    return stock.sub(bench, axis=0)


class Barrier(StrEnum):
    TARGET = "target"
    STOP = "stop"
    TIME = "time"
    OPEN = "open"


@dataclass(frozen=True)
class BarrierOutcome:
    barrier: Barrier
    sessions: int | None
    exit_return: float | None


def first_barrier(path: np.ndarray, *, target_pct: float, stop_pct: float, max_sessions: int) -> BarrierOutcome:
    """`path` is the entry close followed by the closes after it. Returns
    which of target (`+target_pct`), stop (`-stop_pct`) or the time limit
    is reached first, after how many sessions, and the return at exit.
    A path shorter than `max_sessions` that touched neither price barrier
    is still open: its outcome is not known, so it is not a loss."""
    if target_pct <= 0 or stop_pct <= 0 or max_sessions < 1:
        raise ValueError("target_pct, stop_pct and max_sessions must be positive")
    if len(path) < 2 or not np.isfinite(path[0]) or path[0] <= 0:
        return BarrierOutcome(Barrier.OPEN, None, None)
    entry = path[0]
    later = path[1 : max_sessions + 1]
    for i, price in enumerate(later, start=1):
        if not np.isfinite(price):
            continue
        r = price / entry - 1
        if r >= target_pct:
            return BarrierOutcome(Barrier.TARGET, i, float(r))
        if r <= -stop_pct:
            return BarrierOutcome(Barrier.STOP, i, float(r))
    if len(later) < max_sessions:
        return BarrierOutcome(Barrier.OPEN, None, None)
    return BarrierOutcome(Barrier.TIME, max_sessions, float(later[-1] / entry - 1))
