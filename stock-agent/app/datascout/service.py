"""The data agent: probes every free source, records how each answered,
and hands callers the ones that work, best first."""

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.datascout.catalog import BY_ID, CATALOG, FreeSource, SourceKind
from app.db.models import SourceHealthRow

logger = logging.getLogger(__name__)

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36",
    "Accept": "*/*",
}


@dataclass(frozen=True)
class Fetched:
    source: FreeSource
    body: bytes
    latency_ms: int


class SourceUnavailableError(Exception):
    """No source of the requested kind answered."""


async def fetch(source: FreeSource, client: httpx.AsyncClient) -> Fetched:
    started = time.monotonic()
    response = await client.get(source.url, headers=BROWSER_HEADERS, follow_redirects=True)
    response.raise_for_status()
    if not response.content:
        raise httpx.HTTPError("empty response")
    return Fetched(source, response.content, int((time.monotonic() - started) * 1000))


class DataScoutService:
    def __init__(self, client_factory=lambda: httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0))) -> None:
        self._client_factory = client_factory

    async def _record(self, db: AsyncSession, source: FreeSource, *, ok: bool, latency_ms: int | None, error: str | None) -> None:
        row = await db.get(SourceHealthRow, source.id)
        now = datetime.now(timezone.utc)
        if row is None:
            row = SourceHealthRow(source_id=source.id, kind=source.kind.value, consecutive_failures=0)
            db.add(row)
        row.checked_at = now
        row.latency_ms = latency_ms
        if ok:
            row.last_ok_at = now
            row.consecutive_failures = 0
            row.last_error = None
        else:
            row.consecutive_failures = (row.consecutive_failures or 0) + 1
            row.last_error = (error or "")[:300]

    async def probe_all(self, db: AsyncSession) -> list[SourceHealthRow]:
        async with self._client_factory() as client:
            for source in CATALOG:
                try:
                    fetched = await fetch(source, client)
                    await self._record(db, source, ok=True, latency_ms=fetched.latency_ms, error=None)
                except httpx.HTTPError as exc:
                    logger.warning("datascout_probe_failed source=%s error=%s", source.id, exc)
                    await self._record(db, source, ok=False, latency_ms=None, error=str(exc))
        await db.commit()
        return list((await db.scalars(select(SourceHealthRow).order_by(SourceHealthRow.kind, SourceHealthRow.source_id))).all())

    async def fetch_kind(self, db: AsyncSession, kind: SourceKind, *, all_working: bool = True) -> list[Fetched]:
        """Every source of `kind` that answers (or the first one, when
        `all_working` is False), recording each attempt. Sources failing
        repeatedly are tried last rather than dropped, so one comes back
        on its own once it recovers."""
        health = {r.source_id: r for r in (await db.scalars(select(SourceHealthRow))).all()}
        ordered = sorted((s for s in CATALOG if s.kind == kind), key=lambda s: (health[s.id].consecutive_failures if s.id in health else 0))
        got: list[Fetched] = []
        async with self._client_factory() as client:
            for source in ordered:
                try:
                    fetched = await fetch(source, client)
                except httpx.HTTPError as exc:
                    logger.warning("datascout_fetch_failed source=%s error=%s", source.id, exc)
                    await self._record(db, source, ok=False, latency_ms=None, error=str(exc))
                    continue
                await self._record(db, source, ok=True, latency_ms=fetched.latency_ms, error=None)
                got.append(fetched)
                if not all_working:
                    break
        await db.commit()
        if not got:
            raise SourceUnavailableError(f"no {kind.value} source answered")
        return got


def source(source_id: str) -> FreeSource:
    return BY_ID[source_id]
