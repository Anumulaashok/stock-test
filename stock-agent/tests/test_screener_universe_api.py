"""`GET /api/v1/screener/universe` -- latest research snapshot projected
for every SECTOR_UNIVERSE ticker, so the Screener can filter the whole
tracked universe (not just opened tickers). Pure read of what
`app/scheduler/universe_refresh.py` persists."""

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.api.screener as screener_module
from app.db.base import Base, get_db
from app.main import app

ENDPOINT = "/api/v1/screener/universe"
_UNIVERSE = {"Tech": ["AAA", "BBB"], "Pharma": ["CCC"]}


@pytest.fixture(autouse=True)
def _small_universe(monkeypatch):
    monkeypatch.setattr(screener_module, "SECTOR_UNIVERSE", _UNIVERSE)


@pytest.fixture
async def seeded_client():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


async def _seed(session_factory, *, ticker, completed_at, status="COMPLETED", scoring: dict | None = None):
    from app.db.models import ResearchAnalysisSnapshotRow, ResearchRunRow

    async with session_factory() as db:
        run = ResearchRunRow(
            ticker=ticker, research_date=completed_at.date(), started_at=completed_at,
            completed_at=completed_at, status=status, run_type="NORMAL",
            data_version="v1", calculation_version="v1", forecast_version="v1",
            prompt_version="v1", model_version="test",
        )
        db.add(run)
        await db.flush()
        if scoring is not None:
            db.add(
                ResearchAnalysisSnapshotRow(
                    research_run_id=run.id, ticker=ticker, analysis_version="v1",
                    financial_analysis_json="{}", valuation_json=None, scoring_json=json.dumps(scoring),
                )
            )
        await db.commit()
        return run.id


def _scoring(**over):
    base = {
        "company_name": "Test Co", "overall_score": "78", "band": "good",
        "category_scores": [
            {"category": "Profitability", "score": "82"},
            {"category": "Financial Health", "score": "60"},
        ],
        "risk_indicators": [
            {"name": "Leverage", "severity": "medium"},
            {"name": "Liquidity", "severity": "high"},
        ],
    }
    base.update(over)
    return base


@pytest.mark.asyncio
async def test_returns_a_row_for_every_universe_ticker_even_with_no_snapshot(seeded_client):
    client, sf = seeded_client
    await _seed(sf, ticker="AAA", completed_at=datetime(2026, 9, 3, tzinfo=timezone.utc), scoring=_scoring())

    body = client.get(ENDPOINT).json()
    assert body["universe_size"] == 3
    assert body["covered"] == 1
    by_ticker = {r["ticker"]: r for r in body["rows"]}
    assert set(by_ticker) == {"AAA", "BBB", "CCC"}

    assert by_ticker["AAA"]["has_snapshot"] is True
    assert by_ticker["AAA"]["overall_score"] == "78"
    assert by_ticker["AAA"]["sector"] == "Tech"
    assert by_ticker["AAA"]["sub_scores"] == {"Profitability": "82", "Financial Health": "60"}
    assert by_ticker["AAA"]["highest_risk_severity"] == "high"  # worst of medium/high

    assert by_ticker["BBB"]["has_snapshot"] is False
    assert by_ticker["BBB"]["overall_score"] is None
    assert by_ticker["BBB"]["sector"] == "Tech"
    assert by_ticker["CCC"]["sector"] == "Pharma"


@pytest.mark.asyncio
async def test_uses_only_the_latest_completed_run_per_ticker(seeded_client):
    client, sf = seeded_client
    await _seed(sf, ticker="AAA", completed_at=datetime(2026, 9, 1, tzinfo=timezone.utc), scoring=_scoring(overall_score="50"))
    await _seed(sf, ticker="AAA", completed_at=datetime(2026, 9, 5, tzinfo=timezone.utc), scoring=_scoring(overall_score="90"))

    row = {r["ticker"]: r for r in client.get(ENDPOINT).json()["rows"]}["AAA"]
    assert row["overall_score"] == "90"


@pytest.mark.asyncio
async def test_failed_and_running_runs_do_not_count_as_a_snapshot(seeded_client):
    client, sf = seeded_client
    await _seed(sf, ticker="AAA", completed_at=datetime(2026, 9, 3, tzinfo=timezone.utc), status="FAILED", scoring=_scoring())

    row = {r["ticker"]: r for r in client.get(ENDPOINT).json()["rows"]}["AAA"]
    assert row["has_snapshot"] is False


@pytest.mark.asyncio
async def test_missing_scoring_snapshot_yields_nulls_not_a_crash(seeded_client):
    client, sf = seeded_client
    await _seed(sf, ticker="AAA", completed_at=datetime(2026, 9, 3, tzinfo=timezone.utc), scoring=None)

    row = {r["ticker"]: r for r in client.get(ENDPOINT).json()["rows"]}["AAA"]
    assert row["has_snapshot"] is True  # the run exists
    assert row["overall_score"] is None and row["band"] is None
    assert row["sub_scores"] == {}


@pytest.mark.asyncio
async def test_no_risk_indicators_gives_null_severity(seeded_client):
    client, sf = seeded_client
    await _seed(
        sf, ticker="AAA", completed_at=datetime(2026, 9, 3, tzinfo=timezone.utc),
        scoring=_scoring(risk_indicators=[]),
    )
    row = {r["ticker"]: r for r in client.get(ENDPOINT).json()["rows"]}["AAA"]
    assert row["highest_risk_severity"] is None
