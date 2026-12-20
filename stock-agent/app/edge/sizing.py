"""How much to put into one call.

Kelly sizing for a trade that ends at its target (gain `win`) with
probability `p` or at its stop (loss `loss`) otherwise:
f* = p / loss - (1 - p) / win. Full Kelly is far too aggressive when `p`
is itself an estimate, so a fraction of it is used and every position is
capped. A call with no positive expected value gets nothing."""


def position_fraction(p: float, win: float, loss: float, *, kelly_fraction: float = 0.25, cap: float = 0.1) -> float:
    if not 0 <= p <= 1 or win <= 0 or loss <= 0:
        raise ValueError("p must be in [0, 1] and win, loss positive")
    full = p / loss - (1 - p) / win
    return max(0.0, min(cap, kelly_fraction * full))
