"""A pretend Rs 2,000 that follows the ranking model's list at real prices and Groww's real charges. No money moves and
nothing here can reach a broker. Two shares at a time; a share is sold when a newer list no longer has it."""

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ModelPickRow, PracticeTradeRow
from app.edge.costs import GST, SEBI, STAMP_BUY, STT
from app.edge.prices import BENCHMARK, PriceFeed
from app.models.signals import PracticeAccount, PracticeTrade

logger = logging.getLogger(__name__)
START = 2000.0
SLOTS = 2
REVIEW_DAYS = 90
LIST_FRESH = timedelta(days=10)
SLIPPAGE = 0.0005
# groww.in/pricing, read 25 Dec 2026
NSE_TXN = 0.0000307
IPFT = 0.000001
DP_PER_SALE = 20.0
DP_FREE_BELOW = 100.0


def fees(value: float, *, selling: bool) -> float:
    taxed = max(5.0, min(20.0, value * 0.001)) + value * (NSE_TXN + SEBI + IPFT)
    if selling and value >= DP_FREE_BELOW:
        taxed += DP_PER_SALE
    return round(taxed * (1 + GST) + value * (STT + SLIPPAGE + (0 if selling else STAMP_BUY)), 2)


def affordable(budget: float, price: float) -> int:
    """Whole shares that fit in `budget` with their charges."""
    n = int(budget // price)
    while n > 0 and n * price + fees(n * price, selling=False) > budget:
        n -= 1
    return n


def _money(x: float) -> Decimal:
    return Decimal(str(round(x, 4)))


def _cash(trades: list[PracticeTradeRow]) -> float:
    spent = sum(float(t.buy_price) * t.quantity + float(t.buy_fees) for t in trades)
    back = sum(float(t.sell_price) * t.quantity - float(t.sell_fees) for t in trades if t.sold_at)
    return START - spent + back


async def _apply_splits(open_trades: list[PracticeTradeRow], prices: PriceFeed) -> None:
    """After a split or bonus the adjusted price of the buying day no longer matches what was paid; shares and price are restated."""
    start = min(t.bought_at for t in open_trades) - timedelta(days=5)
    closes = await prices.daily_closes(sorted({t.symbol for t in open_trades}), start)
    for t in open_trades:
        s = closes[t.symbol].dropna() if t.symbol in closes else closes[:0]
        day = s[s.index.date <= t.bought_at.date()]
        if not len(day):
            continue
        factor = float(t.buy_price) / float(day.iloc[-1])
        shares = round(t.quantity * factor)
        if factor > 1.3 and abs(shares / t.quantity / factor - 1) < 0.25:
            t.buy_price = _money(float(t.buy_price) * t.quantity / shares)
            t.quantity = shares


async def run(db: AsyncSession, prices: PriceFeed, now: datetime | None = None) -> int:
    """Sells what the newest list dropped, then buys the best listed shares that fit. Returns trades made."""
    now = now or datetime.now(timezone.utc)
    as_of = await db.scalar(select(func.max(ModelPickRow.as_of)))
    if not as_of or not await prices.trading_now():
        return 0
    picks = [r.symbol for r in (await db.scalars(select(ModelPickRow).where(ModelPickRow.as_of == as_of).order_by(ModelPickRow.rank))).all()]
    trades = list((await db.scalars(select(PracticeTradeRow))).all())
    held = [t for t in trades if not t.sold_at]
    if held:
        await _apply_splits(held, prices)
    made = 0
    nifty = await prices.last_price(BENCHMARK)
    if nifty is None:
        return 0
    for t in held:
        price = None if t.symbol in picks else await prices.last_price(t.symbol)
        if price is None:
            continue
        t.sell_price, t.sold_at, t.nifty_sold = _money(price), now, _money(nifty)
        t.sell_fees = _money(fees(price * t.quantity, selling=True))
        made += 1
    held = [t for t in held if not t.sold_at]
    if now.date() - as_of <= LIST_FRESH:
        for symbol in picks:
            free = SLOTS - len(held)
            if free <= 0:
                break
            if any(t.symbol == symbol and (not t.sold_at or t.list_date == as_of) for t in trades):
                continue
            budget = _cash(trades) / free
            price = await prices.last_price(symbol)
            n = affordable(budget, price) if price else 0
            if not n:
                continue
            t = PracticeTradeRow(symbol=symbol, quantity=n, buy_price=_money(price), buy_fees=_money(fees(n * price, selling=False)), bought_at=now, list_date=as_of, nifty_bought=_money(nifty))
            db.add(t)
            trades.append(t)
            held.append(t)
            made += 1
    await db.commit()
    if made:
        logger.info("practice_trades_made count=%d", made)
    return made


async def account(db: AsyncSession, prices: PriceFeed, now: datetime | None = None) -> PracticeAccount:
    now = now or datetime.now(timezone.utc)
    trades = list((await db.scalars(select(PracticeTradeRow).order_by(PracticeTradeRow.bought_at, PracticeTradeRow.id))).all())
    cash = _cash(trades)
    rows, value, known = [], cash, True
    for t in trades:
        price = float(t.sell_price) if t.sold_at else await prices.last_price(t.symbol)
        paid = float(t.buy_price) * t.quantity + float(t.buy_fees)
        got = None
        if price is not None:
            charge = float(t.sell_fees) if t.sold_at else fees(price * t.quantity, selling=True)
            got = price * t.quantity - charge
        if not t.sold_at:
            known = known and got is not None
            value += got or 0
        rows.append(PracticeTrade(id=t.id, symbol=t.symbol, quantity=t.quantity, buy_price=float(t.buy_price), bought_at=t.bought_at, sell_price=float(t.sell_price) if t.sold_at else None,
                                  sold_at=t.sold_at, price_now=price, profit=None if got is None else round(got - paid, 2)))
    first = trades[0] if trades else None
    nifty = await prices.last_price(BENCHMARK) if first else None
    started = first.bought_at.date() if first else None
    return PracticeAccount(
        start=START, cash=round(cash, 2), value=round(value, 2) if known else None, result=value / START - 1 if known else None,
        nifty=nifty / float(first.nifty_bought) - 1 if first and nifty else None,
        fees=round(sum(float(t.buy_fees) + float(t.sell_fees or 0) for t in trades), 2),
        started=started, days=(now.date() - started).days if started else 0, review_days=REVIEW_DAYS, trades=rows,
    )
