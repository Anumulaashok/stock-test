from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models import ModelPickRow, PracticeTradeRow
from app.signals.practice import account, affordable, fees, run

NOW = datetime(2026, 12, 28, 5, 0, tzinfo=timezone.utc)


class Feed:
    def __init__(self, last, open_=True, adjusted=None):
        self.last, self.open, self.adjusted = {"^NSEI": 25000.0, **last}, open_, adjusted or {}

    async def trading_now(self): return self.open
    async def last_price(self, s): return self.last.get(s)

    async def daily_closes(self, symbols, start):
        return pd.DataFrame({s: [self.adjusted.get(s, self.last.get(s))] for s in symbols}, index=pd.DatetimeIndex([NOW.date()]))


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


async def _list(db, as_of, *symbols):
    db.add_all(ModelPickRow(as_of=as_of, symbol=s, model="m", rank=i, price=Decimal(1)) for i, s in enumerate(symbols, 1))
    await db.commit()


def test_fees_match_growws_published_charges():
    # 1000: brokerage 5, GST 18% on it; STT 1.00; stamp 0.15; slippage 0.50; exchange 0.04
    assert fees(1000, selling=False) == pytest.approx(5.9 + 1 + 0.15 + 0.5 + 0.04, abs=0.01)
    assert fees(1000, selling=True) == pytest.approx(5.9 + 1 + 0.5 + 0.04 + 23.6, abs=0.01)
    assert fees(99, selling=True) < 7, "no demat charge below 100 rupees"
    assert fees(100_000, selling=False) == pytest.approx(20 * 1.18 + 100 + 15 + 50 + 3.86, abs=0.1), "brokerage stops at 20"


def test_the_charges_must_fit_too():
    assert affordable(1000, 500) == 1
    assert affordable(1000, 300) == 3
    assert affordable(1000, 2000) == 0


async def test_it_buys_the_best_two_it_can_afford_and_never_overspends(db):
    await _list(db, date(2026, 12, 24), "DEAR", "AAA", "NOPRICE", "BBB", "CCC")
    feed = Feed({"DEAR": 5000, "AAA": 300, "BBB": 270, "CCC": 10})
    assert await run(db, feed, NOW) == 2
    assert await run(db, feed, NOW) == 0, "a second look changes nothing"
    a = await account(db, feed, NOW)
    assert sorted((t.symbol, t.quantity) for t in a.trades) == [("AAA", 3), ("BBB", 4)] and a.cash >= 0
    assert a.value < 2000 and a.result < 0, "unchanged prices still cost the charges"
    assert a.nifty == 0


async def test_nothing_is_traded_while_the_market_is_shut_or_on_an_old_list(db):
    await _list(db, date(2026, 12, 24), "AAA")
    assert await run(db, Feed({"AAA": 300}, open_=False), NOW) == 0
    assert await run(db, Feed({"AAA": 300}), NOW + timedelta(days=15)) == 0
    a = await account(db, Feed({}), NOW)
    assert (a.value, a.started, a.trades) == (2000, None, [])


async def test_a_new_list_sells_what_it_dropped_and_keeps_the_rest(db):
    await _list(db, date(2026, 12, 24), "AAA", "BBB")
    await run(db, Feed({"AAA": 300, "BBB": 270}), NOW)
    later = NOW + timedelta(days=28)
    await _list(db, date(2027, 1, 22), "BBB", "CCC")
    feed = Feed({"AAA": 360, "BBB": 270, "CCC": 100})
    assert await run(db, feed, later) == 2
    a = await account(db, feed, later)
    assert {t.symbol for t in a.trades if t.sold_at} == {"AAA"} and {t.symbol for t in a.trades if not t.sold_at} == {"BBB", "CCC"}
    sold = next(t for t in a.trades if t.sold_at)
    assert sold.profit == pytest.approx(3 * 60 - fees(900, selling=False) - fees(1080, selling=True), abs=0.01)
    assert a.cash >= 0


async def test_a_split_changes_shares_not_value(db):
    await _list(db, date(2026, 12, 24), "AAA")
    await run(db, Feed({"AAA": 900}), NOW)
    after = Feed({"AAA": 180}, adjusted={"AAA": 180})
    await run(db, after, NOW)
    t = (await db.scalars(select(PracticeTradeRow))).one()
    assert t.quantity % 5 == 0 and float(t.buy_price) == 180


async def test_a_missing_price_is_said_to_be_missing(db):
    await _list(db, date(2026, 12, 24), "AAA")
    await run(db, Feed({"AAA": 300}), NOW)
    a = await account(db, Feed({}), NOW)
    assert a.value is None and a.result is None
