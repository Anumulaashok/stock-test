"""Nightly universe re-analysis — guarantees one research snapshot per
day for every ticker in `SECTOR_UNIVERSE`, whether or not a user opened
it.

`research_refresh.py` only recomputes tickers a user has *already*
researched in the last 30 days, so today's score for a ticker nobody
looked at simply doesn't exist. That makes score history a function of
usage, not time, which is the whole reason standing decision D2 (score
sparklines, score-efficacy lab) is blocked. This job closes that gap:
after market close and provider settle (default 18:30 IST) it walks the
whole tracked universe and ensures each ticker has a snapshot dated
today.

It reuses the exact on-demand path (`build_research_snapshot_service`
-> `run_research`). A nightly run of one ticker is shape-identical to a
user hitting `POST /research/ticker`; the only difference is the
trigger. There is no second scoring path.

`force_refresh=False` is deliberate and does two things at once:
idempotency (a ticker already analysed today — by a user or an earlier
partial pass — is reused, not recomputed) and resumability (a pass that
died mid-universe to a crash or provider-quota exhaustion picks up from
the unfinished tickers on the next trigger, never from zero).

Live requests always win: a ticker currently being recomputed by a
user's own request raises `ResearchInProgressError` here and is
skipped, and concurrency is bounded so the batch never monopolises the
provider/LLM budget a foreground request needs.
"""

import asyncio
import logging
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.dependencies import build_research_snapshot_service
from app.core.config import Settings
from app.data.factory import get_financial_data_provider
from app.db.models import ResearchRunRow
from app.models.research_run import ResearchRunRequest, ResearchRunStatus
from app.sectors.universe import SECTOR_UNIVERSE
from app.snapshot.exceptions import ResearchInProgressError

logger = logging.getLogger(__name__)


def universe_tickers() -> list[str]:
    """Every distinct ticker across `SECTOR_UNIVERSE`, sorted for a
    stable pass order (so a resumed run covers the same early tickers
    first and the tail is what gets retried)."""
    return sorted({ticker for tickers in SECTOR_UNIVERSE.values() for ticker in tickers})


async def _tickers_missing_today(db: AsyncSession, *, as_of: date) -> list[str]:
    """Universe tickers with no COMPLETED/PARTIAL run dated `as_of` — the
    work this pass still has to do. An empty list means the universe is
    already fully covered for the day and the job is a no-op."""
    stmt = (
        select(ResearchRunRow.ticker)
        .where(
            ResearchRunRow.status.in_(
                [ResearchRunStatus.COMPLETED.value, ResearchRunStatus.PARTIAL.value]
            ),
            ResearchRunRow.research_date == as_of,
        )
        .distinct()
    )
    covered = {row for row in (await db.execute(stmt)).scalars().all()}
    return [ticker for ticker in universe_tickers() if ticker not in covered]


async def _refresh_one(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings, ticker: str
) -> None:
    async with session_factory() as db:
        try:
            service = build_research_snapshot_service(settings, db)
            await service.run_research(
                db,
                ResearchRunRequest(
                    ticker=ticker, force_refresh=False, include_price_trend_forecast=True
                ),
            )
            logger.info("universe_refresh_completed ticker=%s", ticker)
        except ResearchInProgressError:
            logger.info("universe_refresh_skipped_in_progress ticker=%s", ticker)
        except Exception:
            # One ticker's provider/LLM failure must never abort the rest
            # of the pass; it is simply re-attempted on the next trigger.
            logger.warning("universe_refresh_failed ticker=%s", ticker, exc_info=True)


async def refresh_universe(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """Entry point for the scheduled job. Concurrency is bounded by
    `settings.universe_refresh_max_concurrency` — each ticker is a full
    research run (provider calls plus up to a ~2 minute LLM call), and
    the point of a low bound is to leave headroom for foreground
    requests sharing the same provider/LLM budget."""
    try:
        get_financial_data_provider(settings)
    except ValueError as exc:
        logger.info("universe_refresh_skipped_unconfigured error=%s", exc)
        return

    async with session_factory() as db:
        pending = await _tickers_missing_today(db, as_of=date.today())

    total = len(universe_tickers())
    if not pending:
        logger.info("universe_refresh_nothing_to_do universe_size=%d", total)
        return

    logger.info(
        "universe_refresh_started universe_size=%d pending=%d", total, len(pending)
    )
    semaphore = asyncio.Semaphore(max(1, settings.universe_refresh_max_concurrency))

    async def _bounded(ticker: str) -> None:
        async with semaphore:
            await _refresh_one(session_factory, settings, ticker)

    await asyncio.gather(*(_bounded(ticker) for ticker in pending))
    logger.info("universe_refresh_finished universe_size=%d attempted=%d", total, len(pending))
