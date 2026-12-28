"""Candidate ripple pairs taken from the news graph."""

import numpy as np

from app.newsdesk.graph import DRIVERS, GROUPS, members, propagate


def driver_links(cols: list[str], ind: dict[str, str]) -> np.ndarray:
    """Stocks that the same driver reaches in the news graph."""
    at, out = {c: i for i, c in enumerate(cols)}, np.zeros((len(cols), len(cols)), bool)
    for d in DRIVERS:
        hit = sorted({at[s] for e in propagate(d, 1) if e.node in GROUPS for s in members(e.node, ind) if s in at})
        out[np.ix_(hit, hit)] = True
    return out
