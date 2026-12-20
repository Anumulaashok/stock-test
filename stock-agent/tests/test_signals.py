from datetime import datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models import HoldingRow, ImpactSignalRow, NewsItemRow, PortfolioRow, UserRow
from app.signals.paper import PaperTradeError, PaperTradingService
from app.signals.service import SignalService

NOW = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)


class FakePrices:
    def __init__(self, future=None, last=100.0, at_news=98.0):
        rng = np.random.default_rng(0)
        days = pd.bdate_range(end=NOW.date() - timedelta(days=1), periods=120)
        hist = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, len(days))))
        hist = hist / hist[-1] * 100
        self.closes = pd.DataFrame({"ZENTEC": hist, "BPCL": hist, "^NSEI": np.full(len(days), 20000.0)}, index=days)
        if future:
            fdays = pd.bdate_range(start=NOW.date() + timedelta(days=1), periods=len(future["ZENTEC"]))
            self.closes = pd.concat([self.closes, pd.DataFrame(future, index=fdays)])
        self.last, self.at_news = last, at_news

    async def daily_closes(self, symbols, start):
        return self.closes[[s for s in symbols if s in self.closes]]

    async def last_price(self, symbol):
        return self.last

    async def price_at(self, symbol, when):
        return self.at_news


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def _news(db, symbol, direction, *, hops=0, lag=0, strength="0.8", published=NOW - timedelta(minutes=30), stale=False, nid="n1"):
    db.add(NewsItemRow(id=nid, source_id="nse-announcements", kind="filings", title="Zen bags order", link="https://x", published_at=published, fetched_at=published, stale=stale))
    db.add(ImpactSignalRow(news_id=nid, symbol=symbol, direction=direction, strength=Decimal(strength), hops=hops, path="named in the news", lag_days=lag, detected_at=NOW))
    await db.commit()


async def test_fresh_direct_good_news_becomes_a_buy_with_an_exit_plan_and_speed(db):
    await _news(db, "ZENTEC", +1)
    [call] = await SignalService(FakePrices(), now=lambda: NOW).make_calls(db)
    assert (call.symbol, call.action, call.source, call.status) == ("ZENTEC", "BUY", "news-direct", "open")
    assert 0 < call.stop_pct < call.target_pct
    assert call.range_low < call.entry_price < call.range_high and call.range_calibrated is False
    assert call.price_at_news == Decimal("98.0")
    again = await SignalService(FakePrices(), now=lambda: NOW).make_calls(db)
    assert again == [], "one call per stock per day"


async def test_stale_old_slow_or_weak_news_makes_no_call(db):
    await _news(db, "ZENTEC", +1, stale=True, nid="a")
    await _news(db, "BPCL", +1, lag=30, nid="b")
    assert await SignalService(FakePrices(), now=lambda: NOW).make_calls(db) == []


async def test_bad_news_only_calls_sell_for_something_held(db):
    await _news(db, "BPCL", -1)
    svc = SignalService(FakePrices(), now=lambda: NOW)
    assert await svc.make_calls(db) == []
    db.add(UserRow(id="u1", email="a@b.c", password_hash="x"))
    db.add(PortfolioRow(id="p1", user_id="u1"))
    db.add(HoldingRow(portfolio_id="p1", ticker="BPCL.NS", quantity=Decimal(1), average_cost=Decimal(90)))
    await db.commit()
    await _news(db, "BPCL", -1, nid="n2")
    [call] = await svc.make_calls(db)
    assert (call.action, call.source) == ("SELL", "holding-alert")


async def test_scoring_records_which_barrier_came_first_and_the_track_record(db):
    await _news(db, "ZENTEC", +1)
    prices = FakePrices()
    svc = SignalService(prices, now=lambda: NOW)
    [call] = await svc.make_calls(db)
    assert await svc.score_open(db) == 0, "no closes after the call yet: still open"
    up = 100 * (1 + float(call.target_pct) + 0.01)
    prices.closes = FakePrices(future={"ZENTEC": [100.5, up, 99], "BPCL": [100, 100, 100], "^NSEI": [20000, 20100, 20100]}).closes
    assert await svc.score_open(db) == 1
    assert (call.status, call.sessions_held) == ("target", 2)
    assert float(call.excess_return) == pytest.approx(float(call.exit_return) - 0.005, abs=1e-6)
    [card] = await svc.scorecard(db)
    assert (card.calls, card.closed, card.target_first) == (1, 1, 1.0)
    assert card.avg_minutes_to_call == pytest.approx(30)
    assert card.avg_move_before_call == pytest.approx(100 / 98 - 1)


async def test_a_call_that_drifts_is_closed_by_the_time_limit(db):
    await _news(db, "ZENTEC", +1)
    prices = FakePrices()
    svc = SignalService(prices, now=lambda: NOW)
    [call] = await svc.make_calls(db)
    prices.closes = FakePrices(future={"ZENTEC": [100.1] * 6, "BPCL": [100] * 6, "^NSEI": [20000] * 6}).closes
    await svc.score_open(db)
    assert (call.status, call.sessions_held) == ("time", 5)
    assert call.close_at_horizon == Decimal("100.1")


async def test_paper_trades_use_real_prices_stay_with_their_owner_and_close_once(db):
    db.add(UserRow(id="u1", email="a@b.c", password_hash="x"))
    db.add(UserRow(id="u2", email="d@e.f", password_hash="x"))
    await db.commit()
    paper = PaperTradingService(FakePrices(last=100.0), now=lambda: NOW)
    t = await paper.buy(db, "u1", "zentec.ns", 10)
    assert (t.symbol, t.buy_price) == ("ZENTEC", Decimal("100.0"))
    with pytest.raises(PaperTradeError) as e:
        await paper.sell(db, "u2", t.id)
    assert e.value.code == "NOT_FOUND"
    await paper.sell(db, "u1", t.id)
    with pytest.raises(PaperTradeError):
        await paper.sell(db, "u1", t.id)
    [pos] = await paper.positions(db, "u1")
    assert pos.net_return < 0, "flat price still costs the round trip"
    with pytest.raises(PaperTradeError):
        await paper.buy(db, "u1", "ZENTEC", 0)
    with pytest.raises(PaperTradeError):
        await PaperTradingService(FakePrices(last=None)).buy(db, "u1", "ZENTEC", 1)
