"""Thin transport for the agents: calls and their record, news impacts,
source health and practice trades. Every route needs a signed-in user;
practice trades are scoped to that user."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.db.base import get_db
from app.db.models import NewsItemRow, SignalCallRow, SourceHealthRow, UserRow
from app.edge.prices import PriceFeed, YFinancePrices
from app import orchestrator
from app.models.signals import AgentHealth, ModelPicks, PracticeAccount, UrgentAlert, ImpactEntry, NewsImpact, PaperBuyRequest, PaperPosition, ScorecardRow, SignalCall, SourceHealth
from app.newsdesk.service import NewsDeskService
from app.quant.live import latest
from app.signals.guard import urgent
from app.signals.paper import PaperTradeError, PaperTradingService, Position
from app.signals.practice import account
from app.signals.service import SignalService, _utc

router = APIRouter(prefix="/api/v1", tags=["agents"])


def get_price_feed() -> PriceFeed:
    return YFinancePrices()


def _call(c: SignalCallRow, news: NewsItemRow | None) -> SignalCall:
    entry = float(c.entry_price)
    sign = -1 if c.action == "SELL" else 1
    minutes = (_utc(c.created_at) - _utc(c.news_published_at)).total_seconds() / 60 if c.news_published_at else None
    return SignalCall(
        id=c.id, symbol=c.symbol, action=c.action, source=c.source, reason=c.reason, created_at=c.created_at, entry_price=entry,
        target_price=entry * (1 + sign * float(c.target_pct)), stop_price=entry * (1 - sign * float(c.stop_pct)), max_sessions=c.max_sessions,
        range_low=float(c.range_low) if c.range_low else None, range_high=float(c.range_high) if c.range_high else None,
        range_calibrated=c.range_calibrated, confidence=float(c.confidence), status=c.status, closed_at=c.closed_at, sessions_held=c.sessions_held,
        exit_return=float(c.exit_return) if c.exit_return is not None else None, excess_return=float(c.excess_return) if c.excess_return is not None else None,
        minutes_to_call=minutes, move_before_call=sign * (entry / float(c.price_at_news) - 1) if c.price_at_news else None,
        news_title=news.title if news else None, news_link=news.link if news else None,
    )


@router.get("/signals", response_model=list[SignalCall])
async def list_signals(days: int = Query(7, ge=1, le=90), db: AsyncSession = Depends(get_db), feed: PriceFeed = Depends(get_price_feed),
                       user: UserRow = Depends(get_current_user)) -> list[SignalCall]:
    calls = await SignalService(feed).recent(db, days=days)
    news = {n.id: n for n in (await db.scalars(select(NewsItemRow).where(NewsItemRow.id.in_([c.news_id for c in calls if c.news_id])))).all()}
    return [_call(c, news.get(c.news_id)) for c in calls]


@router.get("/signals/scorecard", response_model=list[ScorecardRow])
async def scorecard(db: AsyncSession = Depends(get_db), feed: PriceFeed = Depends(get_price_feed), user: UserRow = Depends(get_current_user)) -> list[ScorecardRow]:
    return [ScorecardRow(**card.__dict__) for card in await SignalService(feed).scorecard(db)]


@router.get("/signals/urgent", response_model=list[UrgentAlert])
async def urgent_alerts(db: AsyncSession = Depends(get_db), feed: PriceFeed = Depends(get_price_feed), user: UserRow = Depends(get_current_user)) -> list[UrgentAlert]:
    return [UrgentAlert(**u.__dict__) for u in await urgent(db, feed, user.id)]


@router.get("/signals/picks", response_model=ModelPicks | None)
async def model_picks(db: AsyncSession = Depends(get_db), feed: PriceFeed = Depends(get_price_feed), user: UserRow = Depends(get_current_user)) -> ModelPicks | None:
    return await latest(db, feed)


@router.get("/practice", response_model=PracticeAccount)
async def practice_account(db: AsyncSession = Depends(get_db), feed: PriceFeed = Depends(get_price_feed), user: UserRow = Depends(get_current_user)) -> PracticeAccount:
    return await account(db, feed)


@router.get("/agents", response_model=list[AgentHealth])
async def agents(user: UserRow = Depends(get_current_user)) -> list[AgentHealth]:
    return [AgentHealth(**h.__dict__) for h in orchestrator.current.health.values()] if orchestrator.current else []


def _group(rows) -> list[NewsImpact]:
    out: dict[str, NewsImpact] = {}
    for s, n in rows:
        item = out.setdefault(n.id, NewsImpact(news_id=n.id, title=n.title, link=n.link, source_id=n.source_id, published_at=n.published_at, fetched_at=n.fetched_at, impacts=[]))
        item.impacts.append(ImpactEntry(symbol=s.symbol, direction=s.direction, strength=float(s.strength), hops=s.hops, lag_days=s.lag_days, path=s.path))
    return list(out.values())


@router.get("/news/impacts", response_model=list[NewsImpact])
async def news_impacts(hours: int = Query(24, ge=1, le=168), db: AsyncSession = Depends(get_db), user: UserRow = Depends(get_current_user)) -> list[NewsImpact]:
    return _group(await NewsDeskService().recent(db, hours=hours, limit=500))


@router.get("/news/holding-warnings", response_model=list[NewsImpact])
async def holding_warnings(db: AsyncSession = Depends(get_db), user: UserRow = Depends(get_current_user)) -> list[NewsImpact]:
    return _group(await NewsDeskService().holding_warnings(db, user.id))


@router.get("/sources", response_model=list[SourceHealth])
async def sources(db: AsyncSession = Depends(get_db), user: UserRow = Depends(get_current_user)) -> list[SourceHealth]:
    rows = (await db.scalars(select(SourceHealthRow).order_by(SourceHealthRow.kind, SourceHealthRow.source_id))).all()
    return [SourceHealth(source_id=r.source_id, kind=r.kind, working=r.consecutive_failures == 0, checked_at=r.checked_at, last_ok_at=r.last_ok_at,
                         latency_ms=r.latency_ms, last_error=r.last_error) for r in rows]


def _paper_error(exc: PaperTradeError) -> HTTPException:
    code = {"NOT_FOUND": status.HTTP_404_NOT_FOUND, "CALL_NOT_FOUND": status.HTTP_404_NOT_FOUND, "PRICE_UNAVAILABLE": status.HTTP_503_SERVICE_UNAVAILABLE}.get(exc.code, status.HTTP_400_BAD_REQUEST)
    return HTTPException(status_code=code, detail={"code": exc.code, "message": str(exc)})


def _position(p) -> PaperPosition:
    t = p.trade
    return PaperPosition(id=t.id, symbol=t.symbol, quantity=t.quantity, buy_price=float(t.buy_price), bought_at=t.bought_at,
                         sell_price=float(t.sell_price) if t.sell_price is not None else None, sold_at=t.sold_at, price_now=p.price_now, net_return=p.net_return, call_id=t.call_id)


@router.get("/paper", response_model=list[PaperPosition])
async def paper_positions(db: AsyncSession = Depends(get_db), feed: PriceFeed = Depends(get_price_feed), user: UserRow = Depends(get_current_user)) -> list[PaperPosition]:
    return [_position(p) for p in await PaperTradingService(feed).positions(db, user.id)]


@router.post("/paper/buy", response_model=PaperPosition, status_code=status.HTTP_201_CREATED)
async def paper_buy(body: PaperBuyRequest, db: AsyncSession = Depends(get_db), feed: PriceFeed = Depends(get_price_feed), user: UserRow = Depends(get_current_user)) -> PaperPosition:
    try:
        t = await PaperTradingService(feed).buy(db, user.id, body.symbol, body.quantity, body.call_id)
    except PaperTradeError as exc:
        raise _paper_error(exc) from exc
    return _position(Position(t, float(t.buy_price), None))


@router.post("/paper/{trade_id}/sell", response_model=PaperPosition)
async def paper_sell(trade_id: str, db: AsyncSession = Depends(get_db), feed: PriceFeed = Depends(get_price_feed), user: UserRow = Depends(get_current_user)) -> PaperPosition:
    service = PaperTradingService(feed)
    try:
        await service.sell(db, user.id, trade_id)
    except PaperTradeError as exc:
        raise _paper_error(exc) from exc
    return _position(next(p for p in await service.positions(db, user.id) if p.trade.id == trade_id))
