"""Turns news impacts into calls, scores them, and keeps the record.

A call is made only from fresh, immediate news: a company named in a new
item, or a group a commodity move reaches the same day (crude up ->
producers). Slow knock-ons (weeks of lag) are shown as context, never as
a one-week buy. Every call carries its exit plan from the moment it is
made: target and stop sized by the stock's own recent volatility, and a
five-session time limit. Scoring checks which came first in real closes.

Speed is recorded on every call: minutes from publication to the call,
and how far the price had already moved by then. That is the measure of
whether being fast is paying off."""

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import HoldingRow, ImpactSignalRow, NewsItemRow, PortfolioRow, SignalCallRow
from app.edge.costs import round_trip_cost
from app.edge.labels import Barrier, first_barrier
from app.edge.prices import BENCHMARK, PriceFeed
from app.edge.ranges import conformal_multiplier, ewma_volatility, price_range

logger = logging.getLogger(__name__)

SESSIONS = 5
TARGET_VOLS = 1.5
STOP_VOLS = 1.0
FRESH = timedelta(hours=18)
MIN_STRENGTH = 0.45
COST = round_trip_cost(brokerage_per_side=0.0005)
NORMAL_80 = 1.2816


class SignalError(Exception):
    """A call could not be made or scored."""


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite returns stored times without their zone; they were UTC."""
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _d(x: float | None, places: int = 6) -> Decimal | None:
    return None if x is None or not math.isfinite(x) else Decimal(str(round(x, places)))


@dataclass(frozen=True)
class Scorecard:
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


class SignalService:
    def __init__(self, prices: PriceFeed, now=lambda: datetime.now(timezone.utc)) -> None:
        self._prices = prices
        self._now = now

    async def _volatility(self, symbol: str) -> float | None:
        closes = await self._prices.daily_closes([symbol], self._now() - timedelta(days=200))
        if symbol not in closes or closes[symbol].dropna().size < 30:
            return None
        vol = ewma_volatility(np.log(closes[symbol].dropna()).diff().dropna()).iloc[-1]
        return float(vol) if math.isfinite(vol) and vol > 0 else None

    async def _multiplier(self, db: AsyncSession) -> tuple[float, bool]:
        """Range width from past calls' outcomes once there are enough of
        them; the normal-distribution 80% width until then, marked as not
        yet calibrated."""
        rows = (await db.scalars(select(SignalCallRow).where(SignalCallRow.close_at_horizon.is_not(None)))).all()
        scores = []
        for r in rows:
            # the call's own volatility band, recovered from its target
            band = float(r.target_pct) / TARGET_VOLS
            if band > 0:
                scores.append(abs(math.log(float(r.close_at_horizon) / float(r.entry_price))) / band)
        m = conformal_multiplier(np.array(scores), 0.8)
        return (m, True) if m else (NORMAL_80, False)

    async def _held(self, db: AsyncSession) -> set[str]:
        held = (await db.scalars(select(HoldingRow.ticker).join(PortfolioRow, PortfolioRow.id == HoldingRow.portfolio_id))).all()
        return {t.upper().removesuffix(".NS") for t in held}

    async def make_calls(self, db: AsyncSession) -> list[SignalCallRow]:
        now = self._now()
        recent = (await db.execute(
            select(ImpactSignalRow, NewsItemRow).join(NewsItemRow, NewsItemRow.id == ImpactSignalRow.news_id)
            .where(ImpactSignalRow.detected_at >= now - FRESH, ImpactSignalRow.lag_days == 0, ImpactSignalRow.strength >= MIN_STRENGTH)
            .order_by(ImpactSignalRow.strength.desc())
        )).all()
        today = now.date()
        already = set((await db.scalars(select(SignalCallRow.symbol).where(SignalCallRow.created_at >= datetime(today.year, today.month, today.day, tzinfo=timezone.utc)))).all())
        held = await self._held(db)
        multiplier, calibrated = await self._multiplier(db)
        made = []
        for impact, news in recent:
            published = _utc(news.published_at or news.fetched_at)
            if now - published > FRESH or news.stale or impact.symbol in already:
                continue
            if impact.direction > 0:
                action, source = "BUY", "news-direct" if impact.hops == 0 else "news-knock-on"
            elif impact.symbol in held:
                action, source = "SELL", "holding-alert"
            else:
                continue
            entry = await self._prices.last_price(impact.symbol)
            vol = await self._volatility(impact.symbol)
            if entry is None or vol is None:
                logger.info("signal_skipped_no_price symbol=%s", impact.symbol)
                continue
            band = vol * math.sqrt(SESSIONS)
            low, high = price_range(entry, vol, SESSIONS, multiplier)
            at_news = await self._prices.price_at(impact.symbol, published)
            call = SignalCallRow(
                symbol=impact.symbol, action=action, source=source, reason=impact.path[:600], news_id=news.id, created_at=now,
                news_published_at=published, entry_price=_d(entry), price_at_news=_d(at_news), target_pct=_d(TARGET_VOLS * band, 5),
                stop_pct=_d(STOP_VOLS * band, 5), max_sessions=SESSIONS, range_low=_d(low), range_high=_d(high), range_calibrated=calibrated,
                confidence=_d(float(impact.strength), 4), status="open",
            )
            db.add(call)
            made.append(call)
            already.add(impact.symbol)
        await db.commit()
        logger.info("signals_made count=%d", len(made))
        return made

    async def score_open(self, db: AsyncSession) -> int:
        """Settles every open call whose outcome the closes now decide."""
        open_calls = (await db.scalars(select(SignalCallRow).where(SignalCallRow.status == "open"))).all()
        if not open_calls:
            return 0
        start = min(_utc(c.created_at) for c in open_calls) - timedelta(days=5)
        symbols = sorted({c.symbol for c in open_calls})
        closes = await self._prices.daily_closes(symbols + [BENCHMARK], start)
        bench = closes.get(BENCHMARK.removesuffix(".NS"))
        settled = 0
        for c in open_calls:
            if c.symbol not in closes:
                continue
            series = closes[c.symbol].dropna()
            after = series[series.index.date > c.created_at.date()]
            path = np.concatenate([[float(c.entry_price)], after.to_numpy()])
            sign = 1 if c.action == "BUY" else -1
            # a sell call wins when the price falls, so score it on the mirrored path
            judged = path if sign > 0 else float(c.entry_price) ** 2 / path
            out = first_barrier(judged, target_pct=float(c.target_pct), stop_pct=float(c.stop_pct), max_sessions=c.max_sessions)
            if len(after) >= c.max_sessions and c.close_at_horizon is None:
                c.close_at_horizon = _d(float(after.iloc[c.max_sessions - 1]))
            if out.barrier == Barrier.OPEN:
                continue
            c.status = out.barrier.value
            c.sessions_held = out.sessions
            c.closed_at = after.index[out.sessions - 1].date()
            c.exit_return = _d(out.exit_return)
            if bench is not None:
                b = bench.dropna()
                b0 = b[b.index.date <= c.created_at.date()]
                b1 = b[b.index.date <= c.closed_at]
                if len(b0) and len(b1):
                    c.excess_return = _d(out.exit_return - sign * (float(b1.iloc[-1]) / float(b0.iloc[-1]) - 1))
            settled += 1
        await db.commit()
        logger.info("signals_scored settled=%d", settled)
        return settled

    async def recent(self, db: AsyncSession, *, days: int = 7) -> list[SignalCallRow]:
        return list((await db.scalars(select(SignalCallRow).where(SignalCallRow.created_at >= self._now() - timedelta(days=days)).order_by(SignalCallRow.created_at.desc()))).all())

    async def scorecard(self, db: AsyncSession) -> list[Scorecard]:
        rows = (await db.scalars(select(SignalCallRow))).all()
        cards = []
        for source in sorted({r.source for r in rows}):
            group = [r for r in rows if r.source == source]
            closed = [r for r in group if r.status != "open"]
            mean = lambda xs: float(np.mean(xs)) if xs else None
            speed = [(_utc(r.created_at) - _utc(r.news_published_at)).total_seconds() / 60 for r in group if r.news_published_at]
            moved = [(1 if r.action == "BUY" else -1) * (float(r.entry_price) / float(r.price_at_news) - 1) for r in group if r.price_at_news]
            cards.append(Scorecard(
                source, len(group), len(closed),
                mean([r.status == "target" for r in closed]), mean([r.status == "stop" for r in closed]),
                mean([float(r.exit_return) - COST for r in closed if r.exit_return is not None]),
                mean([float(r.excess_return) > 0 for r in closed if r.excess_return is not None]),
                mean([r.sessions_held for r in closed if r.status == "target"]),
                mean(speed), mean(moved),
            ))
        return cards
