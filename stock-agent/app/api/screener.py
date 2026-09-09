"""Universe screener API.

`GET /api/v1/screener/universe` returns the latest persisted research
snapshot for **every** ticker in `SECTOR_UNIVERSE` -- score, band,
per-category sub-scores, worst risk severity, sector -- so the frontend
Screener can filter and sort the whole tracked universe rather than only
the handful of tickers a user has opened. This is a pure read of what
`app/scheduler/universe_refresh.py` persists nightly; it never triggers
a recomputation and never fabricates a score for a ticker that has no
snapshot yet (`has_snapshot: false`, score fields `null`).
"""

import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import ResearchAnalysisSnapshotRow, ResearchRunRow
from app.models.research_run import ResearchRunStatus
from app.models.scoring import Severity
from app.models.screener import ScreenerUniverseResponse, ScreenerUniverseRow
from app.sectors.universe import SECTOR_UNIVERSE

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/screener", tags=["screener"])

_SEVERITY_RANK = {s.value: i for i, s in enumerate([Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL])}


def _ticker_to_sector() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for sector, tickers in SECTOR_UNIVERSE.items():
        for ticker in tickers:
            mapping.setdefault(ticker, sector)
    return mapping


def _highest_severity(risk_indicators: list[dict]) -> str | None:
    present = [
        r.get("severity")
        for r in risk_indicators
        if isinstance(r, dict) and r.get("severity") in _SEVERITY_RANK
    ]
    if not present:
        return None
    return max(present, key=lambda s: _SEVERITY_RANK[s])


def _parse_scoring(scoring_json: str | None, ticker: str, run_id: str) -> dict:
    if not scoring_json:
        return {}
    try:
        scoring = json.loads(scoring_json)
    except (json.JSONDecodeError, TypeError):
        logger.warning("screener_scoring_json_unparseable ticker=%s run_id=%s", ticker, run_id)
        return {}
    sub_scores = {
        c["category"]: c["score"]
        for c in scoring.get("category_scores", [])
        if isinstance(c, dict) and c.get("category") and c.get("score") is not None
    }
    return {
        "company_name": scoring.get("company_name"),
        "overall_score": scoring.get("overall_score"),
        "band": scoring.get("band"),
        "sub_scores": sub_scores,
        "highest_risk_severity": _highest_severity(scoring.get("risk_indicators", [])),
    }


@router.get("/universe")
async def get_universe_screener(db: AsyncSession = Depends(get_db)) -> ScreenerUniverseResponse:
    universe = sorted({t for tickers in SECTOR_UNIVERSE.values() for t in tickers})
    sectors = _ticker_to_sector()

    ranked = (
        select(
            ResearchRunRow.id,
            ResearchRunRow.ticker,
            ResearchRunRow.research_date,
            ResearchRunRow.completed_at,
            func.row_number()
            .over(partition_by=ResearchRunRow.ticker, order_by=ResearchRunRow.completed_at.desc())
            .label("rn"),
        )
        .where(
            ResearchRunRow.status.in_(
                [ResearchRunStatus.COMPLETED.value, ResearchRunStatus.PARTIAL.value]
            ),
            ResearchRunRow.ticker.in_(universe),
        )
        .subquery()
    )
    stmt = (
        select(ranked, ResearchAnalysisSnapshotRow.scoring_json)
        .where(ranked.c.rn == 1)
        .outerjoin(
            ResearchAnalysisSnapshotRow,
            ResearchAnalysisSnapshotRow.research_run_id == ranked.c.id,
        )
    )
    latest_by_ticker = {row.ticker: row for row in (await db.execute(stmt)).all()}

    rows: list[ScreenerUniverseRow] = []
    for ticker in universe:
        latest = latest_by_ticker.get(ticker)
        if latest is None:
            rows.append(
                ScreenerUniverseRow(
                    ticker=ticker, company_name=None, sector=sectors.get(ticker),
                    has_snapshot=False, research_date=None, last_researched_at=None,
                    overall_score=None, band=None, sub_scores={}, highest_risk_severity=None,
                )
            )
            continue
        parsed = _parse_scoring(latest.scoring_json, ticker, latest.id)
        rows.append(
            ScreenerUniverseRow(
                ticker=ticker,
                company_name=parsed.get("company_name"),
                sector=sectors.get(ticker),
                has_snapshot=True,
                research_date=latest.research_date,
                last_researched_at=latest.completed_at,
                overall_score=parsed.get("overall_score"),
                band=parsed.get("band"),
                sub_scores=parsed.get("sub_scores", {}),
                highest_risk_severity=parsed.get("highest_risk_severity"),
            )
        )

    return ScreenerUniverseResponse(
        generated_at=datetime.now(timezone.utc),
        universe_size=len(universe),
        covered=sum(1 for r in rows if r.has_snapshot),
        rows=rows,
    )
