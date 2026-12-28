"""Whether a source of calls has earned the word BUY.

Bayes: before any evidence a source is assumed to lose the trading cost, give or take. Each week's average result moves
that belief. Results are measured against NIFTY, so a rising market earns nothing. Calls made in one week overlap, so a
week counts once however many calls it held."""

import math
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from statistics import NormalDist

PRIOR_MEAN = -0.004
PRIOR_SD = 0.01
MIN_WEEKS = 12
NEEDED = 0.9


def chance_of_profit(results: Iterable[tuple[date, float]]) -> tuple[float, int]:
    """(P(average result after costs > 0), weeks of evidence)."""
    by_week: dict[tuple[int, int], list[float]] = defaultdict(list)
    for day, net in results:
        by_week[day.isocalendar()[:2]].append(net)
    x = [sum(v) / len(v) for v in by_week.values()]
    n = len(x)
    mean = sum(x) / n if n else 0.0
    # a floor on the spread keeps a few similar weeks from looking certain
    sd = max(0.02, math.sqrt(sum((v - mean) ** 2 for v in x) / (n - 1))) if n > 1 else 0.05
    weight = 1 / PRIOR_SD**2 + n / sd**2
    post = (PRIOR_MEAN / PRIOR_SD**2 + n * mean / sd**2) / weight
    return 1 - NormalDist(post, math.sqrt(1 / weight)).cdf(0), n


def earned(results: Iterable[tuple[date, float]]) -> bool:
    p, weeks = chance_of_profit(results)
    return weeks >= MIN_WEEKS and p >= NEEDED
