"""The news agent's loop: keep the followed stocks current, read every
free feed, turn each new item into the stocks it should move and why,
and warn about holdings that bad news reaches."""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.datascout.catalog import SourceKind
from app.datascout.service import DataScoutService, SourceUnavailableError
from app.db.models import HoldingRow, ImpactSignalRow, NewsItemRow, PortfolioRow, UniverseStockRow
from app.newsdesk.feeds import FeedItem, filing_symbol, parse_feed
from app.newsdesk.graph import members, propagate
from app.newsdesk.reader import NewsReader, Reading, combine
from app.newsdesk.rules import _DRIVER_WORDS, company_polarity, driver_moves, is_opinion
from app.newsdesk.universe import Mentions, Stock, parse_index_csv

logger = logging.getLogger(__name__)

_DRIVER_HINT = "|".join(_DRIVER_WORDS.values()) + "|rupee"
DIRECT_STRENGTH = {SourceKind.FILINGS.value: 0.8, SourceKind.NEWS.value: 0.6}
# feeds keep old items; anything older than this is history, not news
MAX_AGE = timedelta(days=3)


@dataclass(frozen=True)
class Impact:
    symbol: str
    direction: int
    strength: float
    hops: int
    lag_days: int
    path: str


def rules_reading(item: FeedItem, kind: str, stocks: list[Stock], mentions: Mentions) -> Reading:
    """The model-free reading: named stocks take the wording's polarity."""
    text = f"{item.title}. {item.summary}"
    named = mentions.find(text)
    sym = filing_symbol(item.link) if kind == SourceKind.FILINGS.value else None
    if sym and sym in {s.symbol for s in stocks}:
        named.add(sym)
    if is_opinion(text):
        return Reading(False, {}, [], 0.5, opinion=True)
    polarity = company_polarity(text)
    return Reading(False, {s: polarity for s in named} if polarity else {}, driver_moves(text), 0.5)


def worth_reading(item: FeedItem, kind: str, mentions: Mentions) -> bool:
    """Only items that name a followed stock, move a driver word, or are
    exchange filings go to the model; the rest cannot produce a signal."""
    text = f"{item.title}. {item.summary}"
    return kind == SourceKind.FILINGS.value or bool(mentions.find(text)) or bool(driver_moves(text)) or bool(re.search(_DRIVER_HINT, text, re.I))


def impacts_for(item: FeedItem, kind: str, stocks: list[Stock], mentions: Mentions, reading: Reading | None = None) -> list[Impact]:
    """Stocks an item should move: those it names, and those its driver
    moves reach through the impact graph. A stock named directly keeps
    its direct reading over any knock-on one. A stale item (a report of
    a move that already happened) moves nothing."""
    reading = reading or rules_reading(item, kind, stocks, mentions)
    industries = {s.symbol: s.industry for s in stocks}
    found: dict[str, Impact] = {}
    for s, direction in reading.named.items():
        if s in industries and direction:
            found[s] = Impact(s, direction, round(DIRECT_STRENGTH.get(kind, 0.6) * (0.5 + reading.confidence / 2), 4), 0, 0, f"named in the news: {item.title[:200]}")
    for move in reading.drivers:
        for effect in propagate(move.driver, move.direction):
            for s in members(effect.node, industries):
                if s in found and found[s].hops == 0:
                    continue
                if s not in found or found[s].strength < effect.strength:
                    found[s] = Impact(s, effect.sign, round(effect.strength, 4), effect.hops, effect.lag_days, " -> ".join(effect.path)[:500])
    return list(found.values())


class NewsDeskService:
    def __init__(self, scout: DataScoutService | None = None, reader: NewsReader | None = None, now=lambda: datetime.now(timezone.utc)) -> None:
        self._scout = scout or DataScoutService()
        self._reader = reader
        self._now = now

    async def refresh_universe(self, db: AsyncSession) -> int:
        fetched = await self._scout.fetch_kind(db, SourceKind.UNIVERSE)
        count = 0
        for f in fetched:
            for s in parse_index_csv(f.body, f.source.id.removeprefix("nse-")):
                row = await db.get(UniverseStockRow, s.symbol)
                if row is None:
                    db.add(UniverseStockRow(symbol=s.symbol, name=s.name, industry=s.industry, isin=s.isin, index_name=s.index_name))
                else:
                    row.name, row.industry, row.isin, row.updated_at = s.name, s.industry, s.isin, self._now()
                count += 1
        await db.commit()
        return count

    async def _stocks(self, db: AsyncSession) -> list[Stock]:
        rows = (await db.scalars(select(UniverseStockRow))).all()
        return [Stock(r.symbol, r.name, r.industry, r.isin, r.index_name) for r in rows]

    async def poll(self, db: AsyncSession) -> dict[str, int]:
        """Reads filings and news once. Returns counts for the log."""
        stocks = await self._stocks(db)
        if not stocks:
            await self.refresh_universe(db)
            stocks = await self._stocks(db)
        mentions = Mentions(stocks)
        now = self._now()
        new_items = signals = 0
        for kind in (SourceKind.FILINGS, SourceKind.NEWS):
            try:
                fetched = await self._scout.fetch_kind(db, kind)
            except SourceUnavailableError:
                logger.warning("newsdesk_no_source kind=%s", kind.value)
                continue
            for f in fetched:
                for item in parse_feed(f.body):
                    if item.published_at and now - item.published_at > MAX_AGE:
                        continue
                    if item.published_at and item.published_at > now + timedelta(minutes=5):
                        # a feed stamping local time as UTC puts items in the future; its clock cannot be trusted
                        item = FeedItem(item.id, item.title, item.summary, item.link, None)
                    if await db.get(NewsItemRow, item.id) is not None:
                        continue
                    reading = None
                    if self._reader and worth_reading(item, kind.value, mentions):
                        model = await self._reader.read(f"{item.title}. {item.summary}", mentions)
                        reading = combine(model, rules_reading(item, kind.value, stocks, mentions), item.title) if model else None
                    db.add(NewsItemRow(id=item.id, source_id=f.source.id, kind=kind.value, title=item.title, summary=item.summary or None,
                                       link=item.link, published_at=item.published_at, fetched_at=now, analysed_at=self._now(),
                                       analysed_by="llm" if reading else "rules", stale=bool(reading and reading.stale)))
                    new_items += 1
                    for imp in impacts_for(item, kind.value, stocks, mentions, reading):
                        db.add(ImpactSignalRow(news_id=item.id, symbol=imp.symbol, direction=imp.direction, strength=Decimal(str(imp.strength)),
                                               hops=imp.hops, path=imp.path, lag_days=imp.lag_days, detected_at=now))
                        signals += 1
        await db.commit()
        logger.info("newsdesk_poll new_items=%d signals=%d", new_items, signals)
        return {"new_items": new_items, "signals": signals}

    async def recent(self, db: AsyncSession, *, hours: int = 24, direction: int | None = None, limit: int = 100) -> list[tuple[ImpactSignalRow, NewsItemRow]]:
        since = self._now() - timedelta(hours=hours)
        q = (select(ImpactSignalRow, NewsItemRow).join(NewsItemRow, NewsItemRow.id == ImpactSignalRow.news_id)
             .where(ImpactSignalRow.detected_at >= since).order_by(ImpactSignalRow.strength.desc(), ImpactSignalRow.detected_at.desc()).limit(limit))
        if direction is not None:
            q = q.where(ImpactSignalRow.direction == direction)
        return [(s, n) for s, n in (await db.execute(q)).all()]

    async def holding_warnings(self, db: AsyncSession, user_id: str, *, hours: int = 72) -> list[tuple[ImpactSignalRow, NewsItemRow]]:
        """News pointing down at something this user holds."""
        held = set((await db.scalars(select(HoldingRow.ticker).join(PortfolioRow, PortfolioRow.id == HoldingRow.portfolio_id).where(PortfolioRow.user_id == user_id))).all())
        held = {t.upper().removesuffix(".NS") for t in held}
        return [(s, n) for s, n in await self.recent(db, hours=hours, direction=-1, limit=500) if s.symbol in held]
