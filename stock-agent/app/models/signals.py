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
    chance_of_profit: float | None = None
    trusted: bool = False


class UrgentAlert(BaseModel):
    id: str
    symbol: str
    kind: str
    change: float
    price: float


class ModelPick(BaseModel):
    symbol: str
    rank: int
    price: float
    now: float | None = None


class ListResult(BaseModel):
    as_of: date
    sessions: int
    finished: bool
    result: float  # average share in the list, before costs
    nifty: float


class ModelPicks(BaseModel):
    as_of: date
    model: str
    hold_sessions: int
    picks: list[ModelPick]
    note: str
    record: list[ListResult] = []


class PracticeTrade(BaseModel):
    id: str
    symbol: str
    quantity: int
    buy_price: float
    bought_at: datetime
    sell_price: float | None
    sold_at: datetime | None
    price_now: float | None
    profit: float | None  # rupees after every charge, including the one for selling


class PracticeAccount(BaseModel):
    start: float
    cash: float
    value: float | None  # what would be left if everything were sold now
    result: float | None
    nifty: float | None
    fees: float
    started: date | None
    days: int
    review_days: int
    trades: list[PracticeTrade]


class AgentHealth(BaseModel):
    name: str
    limit_seconds: float
    last_started: datetime | None
    last_ok: datetime | None
    seconds: float | None
    failures: int
    error: str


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
