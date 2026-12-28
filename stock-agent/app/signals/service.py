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
from app.signals.trust import chance_of_profit, earned

logger = logging.getLogger(__name__)

SESSIONS = 5
TARGET_VOLS = 1.5
STOP_VOLS = 1.0
FRESH = timedelta(hours=18)
MIN_STRENGTH = 0.45
COST = round_trip_cost(brokerage_per_side=0.0005)
NORMAL_80 = 1.2816
IST = timedelta(hours=5, minutes=30)
# NSE stops most shares at 20% a day; a bigger gap between two price sources is a split or bonus
SPLIT_GAP = 0.3


class SignalError(Exception):
    """A call could not be made or scored."""


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite returns stored times without their zone; they were UTC."""
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _in_session(dt: datetime) -> bool:
    t = _utc(dt) + IST
    return t.weekday() < 5 and 555 <= t.hour * 60 + t.minute <= 930


def countable(rows: list[SignalCallRow]) -> list[SignalCallRow]:
    """Calls that could have been traded once: made while the market was open, not a repeat of a call on the same
    share still running, and not settled across a split."""
    out: list[SignalCallRow] = []
    until: dict[tuple[str, str], datetime] = {}
    for r in sorted(rows, key=lambda r: _utc(r.created_at)):
        made, key = _utc(r.created_at), (r.symbol, r.source)
        if r.status == "void" or not _in_session(made) or made < until.get(key, made):
            continue
        if r.exit_return is not None and abs(float(r.exit_return)) > SPLIT_GAP:
            continue
        until[key] = made + timedelta(days=7)
        out.append(r)
    return out


def _results(rows: list[SignalCallRow]) -> list[tuple]:
    return [(r.created_at.date(), float(r.excess_return) - COST) for r in rows if r.excess_return is not None]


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
    chance_of_profit: float | None = None
    trusted: bool = False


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
        for r in countable(rows):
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
        if not _in_session(now) or not await self._prices.trading_now():
            return []
        bench = await self._prices.daily_closes([BENCHMARK], now - timedelta(days=15))
        days = [d.date() for d in bench[BENCHMARK].dropna().index if d.date() < (now + IST).date()] if BENCHMARK in bench else []
        # news from after the last close is still new when the market opens, over weekends and holidays too
        since = datetime(days[-1].year, days[-1].month, days[-1].day, 10, 0, tzinfo=timezone.utc) if days else now - FRESH
        recent = (await db.execute(
            select(ImpactSignalRow, NewsItemRow).join(NewsItemRow, NewsItemRow.id == ImpactSignalRow.news_id)
            .where(ImpactSignalRow.detected_at >= since, ImpactSignalRow.lag_days == 0, ImpactSignalRow.strength >= MIN_STRENGTH)
            .order_by(ImpactSignalRow.strength.desc())
        )).all()
        today = now.date()
        already = set((await db.scalars(select(SignalCallRow.symbol).where(SignalCallRow.created_at >= datetime(today.year, today.month, today.day, tzinfo=timezone.utc)))).all())
        past = list((await db.scalars(select(SignalCallRow))).all())
        already |= {r.symbol for r in past if r.status == "open"}
        used = {(r.news_id, r.symbol) for r in past}
        good = countable(past)
        trusted = {s for s in {r.source for r in good} if earned(_results([r for r in good if r.source == s]))}
        held = await self._held(db)
        multiplier, calibrated = await self._multiplier(db)
        made = []
        for impact, news in recent:
            published = _utc(news.published_at or news.fetched_at)
            if published < since or news.stale or impact.symbol in already or (news.id, impact.symbol) in used:
                continue
            if impact.direction > 0:
                source = "news-direct" if impact.hops == 0 else "news-knock-on"
                action = "BUY" if source in trusted else "WATCH"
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
            if bench is not None:
                made_on, traded = (_utc(c.created_at) + IST).date(), {d.date() for d in bench.dropna().index}
                if traded and made_on < max(traded) and made_on not in traded:
                    c.status = "void"  # a holiday: nobody could have bought
                    continue
            on_day = series[series.index.date <= (_utc(c.created_at) + IST).date()]
            if len(on_day) and abs(float(on_day.iloc[-1]) / float(c.entry_price) - 1) > SPLIT_GAP:
                c.status = "void"
                continue
            path = np.concatenate([[float(c.entry_price)], after.to_numpy()])
            sign = -1 if c.action == "SELL" else 1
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
        rows = countable(list((await db.scalars(select(SignalCallRow))).all()))
        cards = []
        for source in sorted({r.source for r in rows}):
            group = [r for r in rows if r.source == source]
            closed = [r for r in group if r.status != "open"]
            mean = lambda xs: float(np.mean(xs)) if xs else None
            speed = [(_utc(r.created_at) - _utc(r.news_published_at)).total_seconds() / 60 for r in group if r.news_published_at]
            moved = [(-1 if r.action == "SELL" else 1) * (float(r.entry_price) / float(r.price_at_news) - 1) for r in group if r.price_at_news]
            cards.append(Scorecard(
                source, len(group), len(closed),
                mean([r.status == "target" for r in closed]), mean([r.status == "stop" for r in closed]),
                mean([float(r.exit_return) - COST for r in closed if r.exit_return is not None]),
                mean([float(r.excess_return) > 0 for r in closed if r.excess_return is not None]),
                mean([r.sessions_held for r in closed if r.status == "target"]),
                mean(speed), mean(moved), chance_of_profit(_results(closed))[0], earned(_results(closed)),
            ))
        return cards
