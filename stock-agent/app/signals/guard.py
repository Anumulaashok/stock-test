"""Watches the shares the owner holds and says what is urgent enough to phone about."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import HoldingRow, PortfolioRow
from app.edge.prices import BENCHMARK, PriceFeed

DAY_DROP = -0.06
BELOW_COST = -0.12
MARKET_DROP = -0.03
# a bigger one-day move is a split or bonus until shown otherwise
IMPLAUSIBLE = -0.35


@dataclass(frozen=True)
class Urgent:
    id: str
    symbol: str
    kind: str
    change: float
    price: float


async def urgent(db: AsyncSession, prices: PriceFeed, user_id: str, now: datetime | None = None) -> list[Urgent]:
    now = now or datetime.now(timezone.utc)
    rows = (await db.scalars(select(HoldingRow).join(PortfolioRow, PortfolioRow.id == HoldingRow.portfolio_id).where(PortfolioRow.user_id == user_id))).all()
    held = {r.ticker.upper().removesuffix(".NS"): float(r.average_cost or 0) for r in rows}
    closes = await prices.daily_closes([*held, BENCHMARK], now - timedelta(days=12))
    today = (now + timedelta(hours=5, minutes=30)).date()
    out = []
    for symbol, cost in [*held.items(), (BENCHMARK, 0.0)]:
        s = closes[symbol].dropna() if symbol in closes else pd.Series(dtype=float)
        if len(s) < 2 or s.index[-1].date() != today:
            continue
        price, day = float(s.iloc[-1]), float(s.iloc[-1] / s.iloc[-2] - 1)
        if day < IMPLAUSIBLE:
            continue
        name = "NIFTY" if symbol == BENCHMARK else symbol
        if day <= (MARKET_DROP if symbol == BENCHMARK else DAY_DROP):
            out.append(Urgent(f"{name}:day:{today}", name, "day-drop", day, price))
        # only on the day it is crossed, so an old loss does not ring every morning
        elif cost > 0 and price / cost - 1 <= BELOW_COST < float(s.iloc[-2]) / cost - 1:
            out.append(Urgent(f"{name}:cost:{today}", name, "below-cost", price / cost - 1, price))
    return out
