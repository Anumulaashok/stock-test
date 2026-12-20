"""API shapes for the agents: calls, their record, news impacts, sources,
and practice trades."""

from datetime import date, datetime

from pydantic import BaseModel, Field


class SignalCall(BaseModel):
    id: str
    symbol: str
    action: str
    source: str
    reason: str
    created_at: datetime
    entry_price: float
    target_price: float
    stop_price: float
    max_sessions: int
    range_low: float | None
    range_high: float | None
    range_calibrated: bool
    confidence: float
    status: str
    closed_at: date | None
    sessions_held: int | None
    exit_return: float | None
    excess_return: float | None
    minutes_to_call: float | None
    move_before_call: float | None
    news_title: str | None = None
    news_link: str | None = None


class ScorecardRow(BaseModel):
    source: str
    calls: int
    closed: int
    target_first: float | None
    stop_first: float | None
    avg_net_return: float | None
    beat_nifty: float | None
    avg_days_to_target: float | None
    avg_minutes_to_call: float | None
    avg_move_before_call: float | None


class ImpactEntry(BaseModel):
    symbol: str
    direction: int
    strength: float
    hops: int
    lag_days: int
    path: str


class NewsImpact(BaseModel):
    news_id: str
    title: str
    link: str
    source_id: str
    published_at: datetime | None
    fetched_at: datetime
    impacts: list[ImpactEntry]


class SourceHealth(BaseModel):
    source_id: str
    kind: str
    working: bool
    checked_at: datetime | None
    last_ok_at: datetime | None
    latency_ms: int | None
    last_error: str | None


class PaperBuyRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    quantity: int = Field(ge=1, le=100_000)
    call_id: str | None = None


class PaperPosition(BaseModel):
    id: str
    symbol: str
    quantity: int
    buy_price: float
    bought_at: datetime
    sell_price: float | None
    sold_at: datetime | None
    price_now: float | None
    net_return: float | None
    call_id: str | None
