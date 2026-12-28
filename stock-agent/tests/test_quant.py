import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models import HoldingRow, ModelPickRow, PortfolioRow, UserRow
from app.orchestrator import Orchestrator
from app.quant.features import INDIA_DRIVERS, LATE_DRIVERS, Prices, forward_excess, market_features, stock_features
from app.quant.live import record
from app.quant.ripple import benjamini_hochberg, fit_var, granger_edges, normalised, var_forecast
from app.quant.study import COST, Study, portfolio
from app.signals.guard import urgent
from app.signals.trust import chance_of_profit, earned


def prices(days=700, n=6, seed=0):
    rng = np.random.default_rng(seed)
    idx, cols = pd.bdate_range("2023-01-02", periods=days), [f"S{i}" for i in range(n)]
    wide = lambda a, c: pd.DataFrame(a, idx, c)
    close = wide(500 * np.exp(np.cumsum(rng.normal(0, 0.015, (days, n)), 0)), cols)
    drivers = list(INDIA_DRIVERS | LATE_DRIVERS)
    nifty = pd.Series(20000 * np.exp(np.cumsum(rng.normal(0, 0.008, days))), idx)
    return Prices(close * 0.999, close * 1.01, close * 0.99, close, wide(np.full((days, n), 1e6), cols), nifty * 0.999, nifty,
                  wide(50 * np.exp(np.cumsum(rng.normal(0, 0.01, (days, len(drivers))), 0)), drivers))


def test_features_never_change_when_the_future_changes():
    p, cut = prices(), 600
    q = prices()
    for f in (q.open, q.high, q.low, q.close, q.volume, q.nifty, q.nifty_open, q.drivers):
        f.iloc[cut + 1 :] *= 3
    a, b = stock_features(p), stock_features(q)
    for k in a:
        pd.testing.assert_series_equal(a[k].iloc[cut], b[k].iloc[cut], obj=k)
    pd.testing.assert_series_equal(market_features(p).iloc[cut], market_features(q).iloc[cut])


def test_overseas_prices_are_used_a_day_late():
    p, q = prices(), prices()
    q.drivers.loc[q.drivers.index[600], list(LATE_DRIVERS)] *= 2
    pd.testing.assert_series_equal(market_features(p).iloc[600], market_features(q).iloc[600])


def test_the_trade_is_bought_at_the_next_open_and_measured_against_nifty():
    p = prices()
    want = p.close.iloc[105, 0] / p.open.iloc[101, 0] - p.nifty.iloc[105] / p.nifty_open.iloc[101]
    assert forward_excess(p, 5).iloc[100, 0] == pytest.approx(want)
    assert forward_excess(p, 5).iloc[-5:].isna().all().all()


def test_granger_finds_the_planted_leader_and_little_else():
    x = np.random.default_rng(1).normal(size=(1500, 20))
    x[1:, 3] += 0.4 * x[:-1, 7]
    w = granger_edges(pd.DataFrame(x), np.ones((20, 20), bool))
    assert w[3, 7] > 0.2 and w[7, 3] == 0
    assert (w != 0).sum() <= 3


def test_benjamini_hochberg_keeps_the_known_example():
    assert benjamini_hochberg(np.array([0.01, 0.9, 0.02, 0.04]), 0.05).tolist() == [True, False, True, False]
    assert not benjamini_hochberg(np.array([]), 0.05).size


def test_var_recovers_its_coefficients_and_forecasts_by_iterating():
    a, rng = np.array([[0.5, 0.2], [0.0, 0.3]]), np.random.default_rng(2)
    x = np.zeros((4000, 2))
    for t in range(1, 4000):
        x[t] = a @ x[t - 1] + rng.normal(size=2)
    c, coef = fit_var(pd.DataFrame(x))
    assert len(coef) == 1 and np.allclose(coef[0], a, atol=0.05)
    f = var_forecast(pd.DataFrame(x), (np.zeros(2), a[None]), 2).iloc[-1]
    assert np.allclose(f, a @ x[-1] + a @ a @ x[-1])


def test_the_graph_matrix_is_symmetric_and_stable():
    s = normalised(np.triu(np.ones((5, 5)), 1))
    assert np.allclose(s, s.T) and np.linalg.eigvalsh(s).max() <= 1 + 1e-9


def test_training_labels_end_before_the_test_starts():
    st = Study(prices(), {f"S{i}": "A" for i in range(6)})
    assert (st._training_rows(600, 20) + 20).max() < 600


def test_only_names_that_changed_pay_the_cost():
    rows = [(d, s, 0.01, -s) for d in (1, 2) for s in range(30)]
    q = portfolio(pd.DataFrame(rows, columns=["date", "symbol", "y", "m"]), "m", top=5)
    assert q.cost.tolist() == [COST, 0.0]


def test_trust_starts_below_even_and_a_busy_week_counts_once():
    assert chance_of_profit([])[0] < 0.5
    one_day = [(date(2026, 1, 1), 0.05)] * 500
    assert chance_of_profit(one_day)[1] == 1 and not earned(one_day)
    days = [date(2026, 1, 1) + timedelta(weeks=i) for i in range(15)]
    assert earned((d, 0.03) for d in days)
    assert not earned((d, 0.03) for d in days[:11])
    assert not earned((d, -0.01) for d in days)


class Feed:
    def __init__(self, closes):
        self.closes = closes

    async def daily_closes(self, symbols, start):
        return self.closes


async def test_the_guard_rings_for_sharp_falls_once_and_not_for_splits():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    now = datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)
    idx = pd.DatetimeIndex(["2026-12-17", "2026-12-18", "2026-12-21"])
    closes = pd.DataFrame({"DROP": [100, 100, 92], "CROSS": [90, 89, 87], "OLD": [80, 80, 79], "SPLIT": [100, 100, 20], "^NSEI": [100, 100, 99.0]}, idx)
    async with async_sessionmaker(engine)() as db:
        for u in ("u1", "u2"):
            db.add(UserRow(id=u, email=f"{u}@b.c", password_hash="x"))
            db.add(PortfolioRow(id=f"p{u}", user_id=u))
        for t in ("DROP", "CROSS", "OLD", "SPLIT"):
            db.add(HoldingRow(portfolio_id="pu1", ticker=f"{t}.NS", quantity=Decimal(1), average_cost=Decimal(100)))
        await db.commit()
        got = await urgent(db, Feed(closes), "u1", now)
        assert {(u.symbol, u.kind) for u in got} == {("DROP", "day-drop"), ("CROSS", "below-cost")}
        assert await urgent(db, Feed(closes), "u2", now) == [], "another user's shares stay private"
        assert await urgent(db, Feed(closes), "u1", now + timedelta(days=1)) == [], "yesterday's bar is not today's fall"
    await engine.dispose()


async def test_the_orchestrator_limits_time_never_overlaps_and_records_health():
    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    o, ran = Orchestrator(lambda: Session()), []

    async def slow(db): await asyncio.sleep(0.05); ran.append(1)
    async def stuck(db): await asyncio.sleep(5)
    async def broken(db): raise ValueError("https://secret?key=1")

    job = o.agent("slow", slow, limit_seconds=1)
    assert sorted(await asyncio.gather(job(), job())) == [False, True] and ran == [1]
    assert await o.agent("stuck", stuck, limit_seconds=0.01)() is False
    assert o.health["stuck"].error == "TimeoutError"
    after = []
    async def later(db): after.append(1)
    await o.agent("broken", broken, later, limit_seconds=1)()
    assert after == [] and o.health["broken"].error == "ValueError" and o.health["broken"].failures == 1


async def test_each_monthly_list_is_measured_against_nifty_for_its_twenty_days():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    idx = pd.bdate_range("2026-12-24", periods=30)
    closes = pd.DataFrame({"A": 100.0 + np.arange(30), "B": np.full(30, 50.0), "^NSEI": 100 + np.arange(30) / 10}, idx)
    async with async_sessionmaker(engine)() as db:
        for i, s in enumerate("AB", 1):
            db.add(ModelPickRow(as_of=date(2026, 12, 24), symbol=s, model="m", rank=i, price=Decimal(1)))
        await db.commit()
        [r] = await record(db, Feed(closes))
        assert (r.sessions, r.finished) == (20, True)
        assert r.result == pytest.approx(0.10) and r.nifty == pytest.approx(0.02)
        assert await record(db, Feed(closes[:1])) == [], "nothing to say on the first day"
    await engine.dispose()
