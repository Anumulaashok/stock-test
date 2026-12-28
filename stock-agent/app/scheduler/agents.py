"""Schedules the data, news and buy-timing agents inside the API process.
The orchestrator gives every job its own session and time limit, so one
broken feed or a slow model never stops the next run."""

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import orchestrator
from app.core.config import Settings
from app.datascout.service import DataScoutService
from app.edge.prices import YFinancePrices
from app.llm.local_provider import LocalLLMProvider
from app.newsdesk.reader import NewsReader
from app.newsdesk.service import NewsDeskService
from app.quant.live import refresh
from app.signals import practice
from app.signals.service import SignalService

logger = logging.getLogger(__name__)
TZ = "Asia/Kolkata"


def build_newsdesk(settings: Settings) -> NewsDeskService:
    reader = None
    if settings.newsdesk_llm_base_url:
        reader = NewsReader(LocalLLMProvider(settings.newsdesk_llm_base_url, settings.newsdesk_llm_model, timeout_seconds=60, json_mode=True))
    return NewsDeskService(DataScoutService(), reader)


def start_agent_scheduler(session_factory: async_sessionmaker[AsyncSession], settings: Settings) -> AsyncIOScheduler | None:
    if not settings.agents_enabled:
        logger.info("agents_disabled")
        return None
    newsdesk = build_newsdesk(settings)
    prices = YFinancePrices()
    signals = SignalService(prices)
    scout = DataScoutService()

    team = orchestrator.current = orchestrator.Orchestrator(session_factory)
    poll = team.agent("news", newsdesk.poll, signals.make_calls, limit_seconds=600)
    score = team.agent("scoring", signals.score_open, limit_seconds=300)
    probe = team.agent("sources", scout.probe_all, limit_seconds=300)
    universe = team.agent("universe", newsdesk.refresh_universe, limit_seconds=300)
    discover = team.agent("discovery", refresh, limit_seconds=900)
    trade = team.agent("practice", lambda db: practice.run(db, prices), limit_seconds=180)

    scheduler = AsyncIOScheduler(timezone=TZ)
    common = dict(misfire_grace_time=300, coalesce=True, max_instances=1)
    scheduler.add_job(poll, CronTrigger(day_of_week="mon-fri", hour="8-15", minute="*/3", timezone=TZ), id="news_poll_market", **common)
    scheduler.add_job(poll, CronTrigger(day_of_week="mon-fri", hour="0-7,16-23", minute="*/15", timezone=TZ), id="news_poll_off_hours", **common)
    scheduler.add_job(poll, CronTrigger(day_of_week="sat,sun", minute="*/15", timezone=TZ), id="news_poll_weekend", **common)
    scheduler.add_job(score, CronTrigger(day_of_week="mon-fri", hour=16, minute=15, timezone=TZ), id="signals_score", **common)
    scheduler.add_job(probe, CronTrigger(minute=5, timezone=TZ), id="sources_probe", **common)
    scheduler.add_job(universe, CronTrigger(day_of_week="mon", hour=8, minute=0, timezone=TZ), id="universe_refresh", **common)
    scheduler.add_job(discover, CronTrigger(day_of_week="mon-fri", hour="8-14", minute=20, timezone=TZ), id="model_picks", **common)
    scheduler.add_job(trade, CronTrigger(day_of_week="mon-fri", hour="9-15", minute="1-59/10", timezone=TZ), id="practice", **common)
    scheduler.start()
    logger.info("agents_scheduler_started")
    return scheduler
