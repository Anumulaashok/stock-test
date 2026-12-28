"""Runs the stock agents. Each run has a time limit, never overlaps itself, and leaves a health record, so a stuck or
failing agent is seen instead of going quiet. Agents share state only through the database."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)
Step = Callable[[AsyncSession], Awaitable[object]]


@dataclass
class Health:
    name: str
    limit_seconds: float
    last_started: datetime | None = None
    last_ok: datetime | None = None
    seconds: float | None = None
    failures: int = 0
    error: str = ""


class Orchestrator:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions
        self._locks: dict[str, asyncio.Lock] = {}
        self.health: dict[str, Health] = {}

    def agent(self, name: str, *steps: Step, limit_seconds: float) -> Callable[[], Awaitable[bool]]:
        """Steps run in order, each in its own session; a failed step stops the ones that depend on it."""
        h = self.health[name] = Health(name, limit_seconds)
        lock = self._locks[name] = asyncio.Lock()

        async def work() -> None:
            for step in steps:
                async with self._sessions() as db:
                    await step(db)

        async def run() -> bool:
            if lock.locked():
                return False
            async with lock:
                h.last_started, began = datetime.now(timezone.utc), time.monotonic()
                try:
                    await asyncio.wait_for(work(), limit_seconds)
                    h.last_ok, h.failures, h.error = datetime.now(timezone.utc), 0, ""
                except Exception as exc:
                    h.failures += 1
                    # the kind of failure only: messages can carry addresses or keys
                    h.error = type(exc).__name__
                    logger.exception("agent_failed name=%s", name)
                h.seconds = round(time.monotonic() - began, 1)
                return not h.failures

        return run


current: Orchestrator | None = None
