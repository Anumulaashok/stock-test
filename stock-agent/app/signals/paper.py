"""Practice trades at real prices. Nothing here can reach a broker: a
real order is placed by the owner in their own broker app."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PaperTradeRow, SignalCallRow
from app.edge.costs import round_trip_cost
from app.edge.prices import PriceFeed

COST = round_trip_cost(brokerage_per_side=0.0005)


class PaperTradeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Position:
    trade: PaperTradeRow
    price_now: float | None
    net_return: float | None  # after round-trip costs


class PaperTradingService:
    def __init__(self, prices: PriceFeed, now=lambda: datetime.now(timezone.utc)) -> None:
        self._prices = prices
        self._now = now

    async def buy(self, db: AsyncSession, user_id: str, symbol: str, quantity: int, call_id: str | None = None) -> PaperTradeRow:
        symbol = symbol.strip().upper().removesuffix(".NS")
        if quantity < 1 or quantity > 100_000:
            raise PaperTradeError("INVALID_QUANTITY", "quantity must be between 1 and 100000")
        if call_id and await db.get(SignalCallRow, call_id) is None:
            raise PaperTradeError("CALL_NOT_FOUND", "no such call")
        price = await self._prices.last_price(symbol)
        if price is None:
            raise PaperTradeError("PRICE_UNAVAILABLE", f"no current price for {symbol}")
        trade = PaperTradeRow(user_id=user_id, symbol=symbol, quantity=quantity, buy_price=Decimal(str(round(price, 4))), bought_at=self._now(), call_id=call_id)
        db.add(trade)
        await db.commit()
        return trade

    async def sell(self, db: AsyncSession, user_id: str, trade_id: str) -> PaperTradeRow:
        trade = await db.get(PaperTradeRow, trade_id)
        if trade is None or trade.user_id != user_id:
            raise PaperTradeError("NOT_FOUND", "no such trade")
        if trade.sold_at is not None:
            raise PaperTradeError("ALREADY_SOLD", "this trade is already closed")
        price = await self._prices.last_price(trade.symbol)
        if price is None:
            raise PaperTradeError("PRICE_UNAVAILABLE", f"no current price for {trade.symbol}")
        trade.sell_price, trade.sold_at = Decimal(str(round(price, 4))), self._now()
        await db.commit()
        return trade

    async def positions(self, db: AsyncSession, user_id: str) -> list[Position]:
        trades = (await db.scalars(select(PaperTradeRow).where(PaperTradeRow.user_id == user_id).order_by(PaperTradeRow.bought_at.desc()))).all()
        out = []
        for t in trades:
            price = float(t.sell_price) if t.sell_price is not None else await self._prices.last_price(t.symbol)
            net = None if price is None else price / float(t.buy_price) - 1 - COST
            out.append(Position(t, price, net))
        return out
