"""SQLAlchemy ORM models — persistence only.

Pydantic domain/API models live under `app/models/` as everywhere else
in this project; these row models are kept separate so persistence
schema changes never leak into API contracts (in particular,
`UserRow.password_hash` must never be serialized directly into a
response — API layers always map to `app.models.user.UserPublic`).
"""

import uuid
from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, text
from sqlalchemy import UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid.uuid4())


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    portfolios: Mapped[list["PortfolioRow"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    watchlist_items: Mapped[list["WatchlistItemRow"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class PortfolioRow(Base):
    __tablename__ = "portfolios"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="My Portfolio")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    user: Mapped["UserRow"] = relationship(back_populates="portfolios")
    holdings: Mapped[list["HoldingRow"]] = relationship(
        back_populates="portfolio", cascade="all, delete-orphan"
    )


class HoldingRow(Base):
    __tablename__ = "holdings"
    __table_args__ = (UniqueConstraint("portfolio_id", "ticker", name="uq_holding_portfolio_ticker"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    portfolio_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("portfolios.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    average_cost: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    portfolio: Mapped["PortfolioRow"] = relationship(back_populates="holdings")


class WatchlistItemRow(Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("user_id", "ticker", name="uq_watchlist_user_ticker"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    user: Mapped["UserRow"] = relationship(back_populates="watchlist_items")


class AlertRow(Base):
    """A user's standing condition on one ticker, checked on read
    (D6/D10) -- there is no scheduler. `last_seen_regime` exists only
    for REGIME_CHANGE alerts: evaluation needs to know what regime was
    last observed to detect a *change*, not just read the current one."""

    __tablename__ = "alerts"
    __table_args__ = (
        UniqueConstraint("user_id", "ticker", "condition_type", "threshold_value", name="uq_alert_user_ticker_condition"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), nullable=False)
    condition_type: Mapped[str] = mapped_column(String(32), nullable=False)
    threshold_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_seen_regime: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class AlertTriggerRow(Base):
    """One evaluate-on-read pass finding an alert's condition newly
    met. `observed_value` is a plain string (e.g. a formatted price or
    score) -- a human-readable record of what was actually seen, not a
    recomputation target."""

    __tablename__ = "alert_triggers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    alert_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("alerts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    observed_value: Mapped[str] = mapped_column(String(64), nullable=False)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class CacheEntryRow(Base):
    """Generic TTL cache store -- see `app/cache/`. Value is an opaque
    JSON blob (a serialized Pydantic model); this table has no
    knowledge of what it's caching, only when it expires."""

    __tablename__ = "cache_entries"

    key: Mapped[str] = mapped_column(String(512), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    cached_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class RevokedTokenRow(Base):
    """Enables real logout semantics for otherwise-stateless JWTs: the
    token's `jti` is recorded here until its natural expiry."""

    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(36), primary_key=True)
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# --- Research snapshot history (app/snapshot/) -----------------------------------------
#
# Distinct from `app/research/` (Finnhub news enrichment, stored here as
# one RawResearchDataRow of data_type=NEWS per run) and from the
# TTL-based `CacheEntryRow` above (ephemeral, overwritten on every
# refresh). These rows are a permanent, dated history: never overwritten,
# never deleted by this application, one row set per `ResearchRunRow`.
# No `user_id` anywhere in this section -- this app is a single-user,
# personal tool (see `POST /api/v1/analyze/ticker`, which is likewise
# unauthenticated), so research history is global per ticker, not scoped
# per account.


class ResearchRunRow(Base):
    """One research execution for one ticker on one logical research date.

    Uniqueness: a `run_type='NORMAL'` run only claims the
    `(ticker, research_date)` slot once it reaches a *usable* terminal
    state -- `COMPLETED` or `PARTIAL` (deterministic results succeeded
    even if the LLM narrative didn't; still a legitimate, reusable
    result, exactly like `/api/v1/analyze/ticker` already treats
    `status="partial"` as returnable, not an error). A `FAILED` or
    still-`RUNNING` row must NOT block a retry later the same day, so
    `status` is part of the partial index's predicate, not just
    `run_type`. `FORCE_REFRESH` runs are never constrained by it and may
    repeat freely (see `uq_research_run_normal_completed` below). This
    is the DB-native guarantee against two concurrent normal requests
    both doing a full provider+LLM run; it is not a general-purpose
    distributed lock (see `app/snapshot/service.py`'s docstring for the
    documented single-process limitation).
    """

    __tablename__ = "research_runs"
    __table_args__ = (
        Index(
            "uq_research_run_normal_completed",
            "ticker", "research_date",
            unique=True,
            sqlite_where=text("run_type = 'NORMAL' AND status IN ('COMPLETED', 'PARTIAL')"),
            postgresql_where=text("run_type = 'NORMAL' AND status IN ('COMPLETED', 'PARTIAL')"),
        ),
        Index("ix_research_runs_ticker_date", "ticker", "research_date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    ticker: Mapped[str] = mapped_column(String(32), nullable=False)
    research_date: Mapped[date_type] = mapped_column(Date, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # PENDING|RUNNING|COMPLETED|FAILED|PARTIAL
    run_type: Mapped[str] = mapped_column(String(16), nullable=False)  # NORMAL|FORCE_REFRESH
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_version: Mapped[str] = mapped_column(String(32), nullable=False)
    calculation_version: Mapped[str] = mapped_column(String(32), nullable=False)
    forecast_version: Mapped[str] = mapped_column(String(32), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_version: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class RawResearchDataRow(Base):
    """A provider response, stored close to verbatim (the full
    `model_dump_json()` of the fetch-result Pydantic model this app's
    provider layer already produces) -- reproducibility, not just the
    transformed values this codebase's calculations derive from it.

    `data_type` reflects this app's actual fetch granularity (see
    `app/data/`, `app/market/`, `app/research/`): financial statements
    and market quote+history are each returned as one bundled provider
    call, not split into separate balance-sheet/cash-flow/etc. requests."""

    __tablename__ = "raw_research_data"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    research_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    data_type: Mapped[str] = mapped_column(String(32), nullable=False)
    request_metadata: Mapped[str] = mapped_column(Text, nullable=False)  # JSON
    response_data: Mapped[str] = mapped_column(Text, nullable=False)  # JSON, verbatim provider-result model
    content_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchAnalysisSnapshotRow(Base):
    """The deterministic financial/valuation/scoring results for one run
    -- stored as the same Pydantic models' `model_dump_json()`, never
    recomputed values re-typed by hand. One row per research run."""

    __tablename__ = "research_analysis_snapshots"
    __table_args__ = (UniqueConstraint("research_run_id", name="uq_analysis_snapshot_run"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    research_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    analysis_version: Mapped[str] = mapped_column(String(32), nullable=False)
    financial_analysis_json: Mapped[str] = mapped_column(Text, nullable=False)
    valuation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    scoring_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ForecastSnapshotRow(Base):
    """One forecasting method's projection for one target date.

    Every point the forecasting engine produced is stored, including
    ones with `predicted_price=NULL` (an unavailable method, e.g.
    SMA-200 with too little price history) -- `metadata_json` carries
    that method's `status`/`reason` verbatim. Dropping unavailable rows
    would silently discard exactly the "which methods worked, and when"
    history this table exists to answer later."""

    __tablename__ = "forecast_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    research_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    horizon: Mapped[str] = mapped_column(String(16), index=True, nullable=False)  # DAILY|WEEKLY|MONTHLY
    method: Mapped[str] = mapped_column(String(64), nullable=False)
    prediction_date: Mapped[date_type] = mapped_column(Date, index=True, nullable=False)
    target_date: Mapped[date_type | None] = mapped_column(Date, index=True, nullable=True)
    period_index: Mapped[int] = mapped_column(Integer, nullable=False)
    predicted_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # calculated|unavailable|invalid
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False)  # {"reason": ..., "r_squared": ..., ...}
    forecast_version: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class LLMAnalysisSnapshotRow(Base):
    """One AI-analyst run. `input_hash` is a stable hash (see
    `app/snapshot/hashing.py`) of the exact deterministic inputs the
    analyst was given plus `prompt_version`/`model` -- a later request
    with an identical hash reuses `response_json` instead of calling the
    LLM again, unless force-refreshed."""

    __tablename__ = "llm_analysis_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    research_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    input_snapshot: Mapped[str] = mapped_column(Text, nullable=False)  # JSON, for debugging/audit only
    response_json: Mapped[str] = mapped_column(Text, nullable=False)  # AnalystResult
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchReportSnapshotRow(Base):
    """The final assembled result -- exactly what `/api/v1/analyze/ticker`
    returns today (a `CombinedAnalysisResult`, report attached) -- so
    replaying a historical run never re-runs any calculation."""

    __tablename__ = "research_report_snapshots"
    __table_args__ = (UniqueConstraint("research_run_id", name="uq_report_snapshot_run"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    research_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    research_date: Mapped[date_type] = mapped_column(Date, nullable=False)
    report_data: Mapped[str] = mapped_column(Text, nullable=False)  # CombinedAnalysisResult JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PredictionOutcomeRow(Base):
    """Foundation for future prediction-accuracy evaluation (Phase 11 is
    intentionally NOT built yet) -- this table is populated later, by a
    small evaluation pass that is not part of this change, comparing
    `ForecastSnapshotRow.predicted_price` against a real observed price
    on `target_date`. Every column is nullable except the identifying
    ones, since a row may be created before an outcome is known."""

    __tablename__ = "prediction_outcomes"
    __table_args__ = (UniqueConstraint("forecast_snapshot_id", name="uq_prediction_outcome_forecast"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    forecast_snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("forecast_snapshots.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    target_date: Mapped[date_type] = mapped_column(Date, index=True, nullable=False)
    predicted_price: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    actual_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    absolute_error: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    percentage_error: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    direction_correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ScreenerCompanyMappingRow(Base):
    """Maps our canonical ticker to Screener.in's opaque numeric company
    id -- Screener has no public ticker-search API. Populated either
    one-at-a-time (via `POST /api/v1/market/{ticker}/historical/import`'s
    request body) or in bulk by pasting one of Screener's own
    company-search JSON results (`POST /api/v1/market/screener-mappings/import`,
    see `app.data.mappers.screener.map_screener_company_list`) --
    `screener_company_mappings` is the reusable, queryable result of
    either path, and `GET /api/v1/market/screener-mappings` searches it
    for the ticker-input autocomplete."""

    __tablename__ = "screener_company_mappings"

    ticker: Mapped[str] = mapped_column(String(32), primary_key=True)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    screener_company_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    consolidated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class DailyPriceHistoryRow(Base):
    """One ticker's actual daily price/volume, accumulated from two
    sources: a one-time bulk backfill from Screener.in's chart API
    (`source="screener_import"`) and an ongoing daily upsert of whatever
    the configured `MarketDataProvider` returns during normal research
    (`source="yfinance_daily"`, see `app.data.daily_price_history_service`).
    This is the permanent, growing dataset `PredictionOutcomeRow`
    evaluation (`app.forecasting.accuracy_service`) reads "actual price
    on target_date" from -- distinct from `CacheEntryRow` (TTL cache)
    and `RawResearchDataRow` (one-off per-run capture), neither of which
    is meant to persist indefinitely."""

    __tablename__ = "daily_price_history"
    __table_args__ = (UniqueConstraint("ticker", "date", name="uq_daily_price_history_ticker_date"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    date: Mapped[date_type] = mapped_column(Date, index=True, nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    dma50: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    dma200: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    volume: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    delivery_percentage: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)  # screener_import | yfinance_daily
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class AppSettingRow(Base):
    """A tiny runtime-editable key/value settings store, for the one
    setting that genuinely needs to change without a server restart:
    the Screener.in session cookie (`app.core.runtime_settings`). Not a
    general config system -- `app.core.config.Settings` (env vars) stays
    the source of truth for everything else. A row here, when present,
    takes precedence over the matching env var for that one key."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class ForecastPredictionRow(Base):
    """One ML forecast for one (ticker, horizon), persisted at
    prediction time -- the basis for measuring model accuracy later
    (`app.forecasting.ml.validation`, spec section 21). Deliberately a
    new table rather than an extension of `ForecastSnapshotRow`: that
    table's grain is one deterministic-method point-price per period
    index, not a distributional ensemble forecast per horizon, and
    overloading it would risk the existing `ForecastAccuracyService`
    read path. `actual_return`/`actual_price`/etc. start `NULL` and are
    filled in later by `app.forecasting.ml.evaluation` once the horizon
    has actually elapsed."""

    __tablename__ = "forecast_predictions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    prediction_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    data_timestamp: Mapped[date_type] = mapped_column(Date, nullable=False)
    horizon: Mapped[str] = mapped_column(String(8), index=True, nullable=False)  # 14D|1M|3M|1Y
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_version: Mapped[str] = mapped_column(String(32), nullable=False)
    news_feature_version: Mapped[str] = mapped_column(String(32), nullable=False)
    current_price: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    predicted_return: Mapped[Decimal] = mapped_column(Numeric(10, 6), nullable=False)
    predicted_price: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    p10: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    p25: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    p50: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    p75: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    p90: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    probability_positive: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    regime: Mapped[str | None] = mapped_column(String(32), nullable=True)
    forecast_quality: Mapped[str | None] = mapped_column(String(16), nullable=True)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False)  # model_agreement, drivers, data_quality
    target_date: Mapped[date_type] = mapped_column(Date, index=True, nullable=False)
    actual_return: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    actual_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    absolute_error: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    direction_correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    within_prediction_interval: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ForecastModelPerformanceRow(Base):
    """Aggregated out-of-sample performance for one (model, horizon,
    scope) -- written by walk-forward validation
    (`app.forecasting.ml.validation`) and by periodic re-evaluation of
    `ForecastPredictionRow` outcomes. `scope`/`scope_value` let one table
    serve ticker-level, sector-level, regime-level, or global rows
    (spec section 22) without a wide sparse-column schema; `scope="ALL"`
    is the global row for a given model+horizon."""

    __tablename__ = "forecast_model_performance"
    __table_args__ = (
        UniqueConstraint(
            "model_name", "model_version", "horizon", "scope", "scope_value",
            name="uq_forecast_model_performance_scope",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    horizon: Mapped[str] = mapped_column(String(8), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)  # ALL|TICKER|SECTOR|REGIME
    scope_value: Mapped[str] = mapped_column(String(64), nullable=False)  # e.g. "ALL", "RELIANCE", "OVEREXTENDED"
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False)
    mae: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    rmse: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    directional_accuracy: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    brier_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    interval_coverage_80: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class NewsEventRow(Base):
    """One classified news item (spec section 8), accumulated forward
    from whichever `app.news.client.NewsClient` results are fetched
    during ticker research -- see `app.forecasting.ml.news.ingestion`.
    Distinct from `RawResearchDataRow` (verbatim Finnhub research
    capture) and unrelated to `app.news.client.NewsArticle` (the
    transient search-result shape, never persisted itself)."""

    __tablename__ = "news_events"
    __table_args__ = (UniqueConstraint("ticker", "published_at", "headline", name="uq_news_event_identity"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    ticker: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    company: Mapped[str | None] = mapped_column(String(255), nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    source: Mapped[str | None] = mapped_column(String(128), nullable=True)
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    sentiment: Mapped[str] = mapped_column(String(16), nullable=False)
    sentiment_score: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    importance_score: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    novelty_score: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    market_timing: Mapped[str] = mapped_column(String(16), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class SourceHealthRow(Base):
    """Last probe of one free data source (`app.datascout.catalog`)."""

    __tablename__ = "source_health"

    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)


class UniverseStockRow(Base):
    """A stock the agents follow, from NSE's published index lists."""

    __tablename__ = "universe_stocks"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    industry: Mapped[str] = mapped_column(String(128), nullable=False)
    isin: Mapped[str | None] = mapped_column(String(16), nullable=True)
    index_name: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class NewsItemRow(Base):
    """One headline or filing as received. `fetched_at - published_at` is
    how late the agent saw it, the first half of its speed."""

    __tablename__ = "news_items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha1 of the link
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    link: Mapped[str] = mapped_column(String(1000), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    analysed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    analysed_by: Mapped[str | None] = mapped_column(String(32), nullable=True)  # rules | llm
    stale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # reports a move that already happened


class ImpactSignalRow(Base):
    """A stock a news item should move, directly or through the impact
    graph, with the path that explains why."""

    __tablename__ = "impact_signals"
    __table_args__ = (UniqueConstraint("news_id", "symbol", name="uq_impact_news_symbol"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    news_id: Mapped[str] = mapped_column(String(64), ForeignKey("news_items.id", ondelete="CASCADE"), index=True, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    direction: Mapped[int] = mapped_column(Integer, nullable=False)  # +1 up, -1 down
    strength: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)  # 0..1
    hops: Mapped[int] = mapped_column(Integer, nullable=False)  # 0 = named in the news
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    lag_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)


class SignalCallRow(Base):
    """One buy (or sell) call with the exact exit plan it was judged by:
    target, stop and time limit, set when the call was made. The outcome
    columns fill in later; nothing about the plan changes after the fact."""

    __tablename__ = "signal_calls"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    symbol: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(8), nullable=False)  # BUY | SELL
    source: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # news-direct | news-knock-on | holding-alert
    reason: Mapped[str] = mapped_column(String(600), nullable=False)
    news_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("news_items.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    news_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    price_at_news: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    target_pct: Mapped[Decimal] = mapped_column(Numeric(8, 5), nullable=False)
    stop_pct: Mapped[Decimal] = mapped_column(Numeric(8, 5), nullable=False)
    max_sessions: Mapped[int] = mapped_column(Integer, nullable=False)
    range_low: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    range_high: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    range_calibrated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    status: Mapped[str] = mapped_column(String(8), index=True, nullable=False, default="open")  # open | target | stop | time
    closed_at: Mapped[date_type | None] = mapped_column(Date, nullable=True)
    sessions_held: Mapped[int | None] = mapped_column(Integer, nullable=True)
    exit_return: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    excess_return: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)  # versus NIFTY over the same sessions
    close_at_horizon: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)


class ModelPickRow(Base):
    """One share in one of the ranking model's monthly lists."""

    __tablename__ = "model_picks"

    as_of: Mapped[date_type] = mapped_column(Date, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    model: Mapped[str] = mapped_column(String(32), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)  # close on as_of


class PracticeTradeRow(Base):
    """One trade in the pretend Rs 2,000 account that follows the ranking model."""

    __tablename__ = "practice_trades"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    list_date: Mapped[date_type] = mapped_column(Date, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    buy_price: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    buy_fees: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    bought_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    nifty_bought: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    sell_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    sell_fees: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    sold_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    nifty_sold: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)


class PaperTradeRow(Base):
    """A practice trade at a real price. No money moves."""

    __tablename__ = "paper_trades"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    buy_price: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    bought_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sell_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    sold_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    call_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("signal_calls.id", ondelete="SET NULL"), nullable=True)
