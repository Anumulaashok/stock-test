"""`app.scheduler.universe_refresh` -- the nightly job that guarantees a
snapshot dated today for every ticker in SECTOR_UNIVERSE, whether or not
a user opened it (unblocks standing decision D2). Mirrors
`test_scheduler_research_refresh.py`'s stub-service approach."""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.scheduler.universe_refresh as refresh_module
from app.core.config import Settings
from app.db.base import Base
from app.db.models import ResearchRunRow
from app.models.research_run import (
    ResearchRunRequest,
    ResearchRunResult,
    ResearchRunStatus,
    ResearchRunType,
)
from app.snapshot.exceptions import ResearchInProgressError

_UNIVERSE = ["AAA", "BBB", "CCC"]


def _settings(**overrides) -> Settings:
    defaults = dict(
        llm_provider="local", local_llm_base_url="http://test-llm:8080/v1", local_llm_model="test-model",
        financial_data_provider="fmp", fmp_api_key="test-key",
        database_url="postgresql+psycopg://user:pass@localhost/db",
    )
    defaults.update(overrides)
    return Settings(**defaults)


@pytest.fixture
async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture(autouse=True)
def _small_universe(monkeypatch):
    monkeypatch.setattr(refresh_module, "universe_tickers", lambda: list(_UNIVERSE))


@pytest.fixture(autouse=True)
def _allow_financial_provider(monkeypatch):
    monkeypatch.setattr(refresh_module, "get_financial_data_provider", lambda settings: object())


async def _seed_run(session_factory, *, ticker: str, status: str = "COMPLETED", research_date: date | None = None) -> None:
    async with session_factory() as db:
        db.add(
            ResearchRunRow(
                ticker=ticker, research_date=research_date or date.today(),
                started_at=datetime.now(timezone.utc), completed_at=datetime.now(timezone.utc),
                status=status, run_type="NORMAL", data_version="v1", calculation_version="v1",
                forecast_version="v1", prompt_version="v1", model_version="test",
            )
        )
        await db.commit()


class _StubService:
    def __init__(self, *, fail_tickers: set[str] | None = None, in_progress_tickers: set[str] | None = None) -> None:
        self.calls: list[ResearchRunRequest] = []
        self._fail = fail_tickers or set()
        self._in_progress = in_progress_tickers or set()

    async def run_research(self, db, request: ResearchRunRequest) -> ResearchRunResult:
        self.calls.append(request)
        if request.ticker in self._in_progress:
            raise ResearchInProgressError(f"{request.ticker} already running")
        if request.ticker in self._fail:
            raise RuntimeError("provider exploded")
        return ResearchRunResult(
            research_run_id="run-x", ticker=request.ticker, research_date=date.today(),
            run_type=ResearchRunType.NORMAL, status=ResearchRunStatus.COMPLETED, is_new_run=True,
            started_at=datetime.now(timezone.utc), completed_at=datetime.now(timezone.utc),
            result={"company": {"name": request.ticker, "ticker": request.ticker}, "status": "calculated", "warnings": []},
        )


def _patch_service(monkeypatch, service: _StubService) -> None:
    monkeypatch.setattr(refresh_module, "build_research_snapshot_service", lambda settings, db: service)


async def test_covers_every_universe_ticker_missing_a_snapshot_today(session_factory, monkeypatch):
    service = _StubService()
    _patch_service(monkeypatch, service)

    await refresh_module.refresh_universe(session_factory, _settings())

    assert {c.ticker for c in service.calls} == set(_UNIVERSE)
    assert all(c.force_refresh is False for c in service.calls)
    assert all(c.include_price_trend_forecast for c in service.calls)


@pytest.mark.parametrize("covered_status", ["COMPLETED", "PARTIAL"])
async def test_skips_a_ticker_already_covered_today(session_factory, monkeypatch, covered_status):
    await _seed_run(session_factory, ticker="BBB", status=covered_status)
    service = _StubService()
    _patch_service(monkeypatch, service)

    await refresh_module.refresh_universe(session_factory, _settings())

    assert {c.ticker for c in service.calls} == {"AAA", "CCC"}  # BBB already done today


async def test_a_failed_or_running_row_today_does_not_count_as_covered(session_factory, monkeypatch):
    await _seed_run(session_factory, ticker="AAA", status="FAILED")
    await _seed_run(session_factory, ticker="BBB", status="RUNNING")
    service = _StubService()
    _patch_service(monkeypatch, service)

    await refresh_module.refresh_universe(session_factory, _settings())

    assert {c.ticker for c in service.calls} == set(_UNIVERSE)


async def test_yesterdays_snapshot_does_not_count_as_covered_today(session_factory, monkeypatch):
    await _seed_run(session_factory, ticker="AAA", research_date=date.today() - timedelta(days=1))
    service = _StubService()
    _patch_service(monkeypatch, service)

    await refresh_module.refresh_universe(session_factory, _settings())

    assert "AAA" in {c.ticker for c in service.calls}


async def test_fully_covered_universe_is_a_no_op(session_factory, monkeypatch):
    for ticker in _UNIVERSE:
        await _seed_run(session_factory, ticker=ticker)
    service = _StubService()
    _patch_service(monkeypatch, service)

    await refresh_module.refresh_universe(session_factory, _settings())

    assert service.calls == []


async def test_one_tickers_failure_never_blocks_the_rest(session_factory, monkeypatch):
    service = _StubService(fail_tickers={"BBB"})
    _patch_service(monkeypatch, service)

    await refresh_module.refresh_universe(session_factory, _settings())  # must not raise

    assert {c.ticker for c in service.calls} == set(_UNIVERSE)  # all attempted


async def test_in_progress_ticker_is_skipped_not_raised(session_factory, monkeypatch):
    service = _StubService(in_progress_tickers={"AAA"})
    _patch_service(monkeypatch, service)

    await refresh_module.refresh_universe(session_factory, _settings())  # must not raise

    assert "AAA" in {c.ticker for c in service.calls}


async def test_skips_entirely_when_the_financial_provider_is_unconfigured(session_factory, monkeypatch):
    def _raise(settings):
        raise ValueError("not configured")

    monkeypatch.setattr(refresh_module, "get_financial_data_provider", _raise)
    service = _StubService()
    _patch_service(monkeypatch, service)

    await refresh_module.refresh_universe(session_factory, _settings())

    assert service.calls == []
