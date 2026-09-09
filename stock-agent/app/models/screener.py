"""API models for the universe screener (`GET /api/v1/screener/universe`).

Every row is a projection of one ticker's latest persisted research
snapshot -- `overall_score`, `band`, per-category sub-scores, and the
worst risk severity -- for the whole tracked universe, not just tickers
a user happened to open. The nightly universe re-analysis job
(`app/scheduler/universe_refresh.py`) is what makes a row exist for
every ticker every day; before it has run for a ticker, `has_snapshot`
is False and the score fields are `None` (never a fabricated
placeholder -- I1).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel


class ScreenerUniverseRow(BaseModel):
    ticker: str
    company_name: str | None
    sector: str | None
    has_snapshot: bool
    research_date: date | None
    last_researched_at: datetime | None
    overall_score: Decimal | None
    band: str | None
    # category name -> 0-100 sub-score, only categories the run actually scored
    sub_scores: dict[str, Decimal] = {}
    # worst RiskIndicator severity present on the run, e.g. "HIGH"; None if no
    # risk indicator was evaluable
    highest_risk_severity: str | None = None


class ScreenerUniverseResponse(BaseModel):
    generated_at: datetime
    universe_size: int
    covered: int  # rows with has_snapshot True
    rows: list[ScreenerUniverseRow]
