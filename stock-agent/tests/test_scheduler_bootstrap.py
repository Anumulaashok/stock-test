"""`app.scheduler.scheduler` -- job registration only (never lets a real
job actually fire in a test process)."""

from app.core.config import Settings
from app.scheduler.scheduler import start_scheduler, stop_scheduler


def _settings(**overrides) -> Settings:
    defaults = dict(
        llm_provider="local", local_llm_base_url="http://test-llm:8080/v1", local_llm_model="test-model",
        database_url="postgresql+psycopg://user:pass@localhost/db",
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _fields(trigger) -> dict:
    return {f.name: f for f in trigger.fields}


async def test_registers_market_open_and_close_jobs_at_the_right_ist_times():
    scheduler = start_scheduler(session_factory=object(), settings=_settings(universe_refresh_enabled=False))
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
        assert set(jobs) == {"research_refresh_market_open", "research_refresh_market_close"}

        open_trigger = jobs["research_refresh_market_open"].trigger
        assert str(open_trigger.timezone) == "Asia/Kolkata"
        assert _fields(open_trigger)["hour"].expressions[0].first == 9
        assert _fields(open_trigger)["minute"].expressions[0].first == 30

        close_trigger = jobs["research_refresh_market_close"].trigger
        assert _fields(close_trigger)["hour"].expressions[0].first == 15
        assert _fields(close_trigger)["minute"].expressions[0].first == 0
    finally:
        stop_scheduler(scheduler)


async def test_registers_the_nightly_universe_job_at_the_configured_time():
    scheduler = start_scheduler(
        session_factory=object(),
        settings=_settings(universe_refresh_hour=18, universe_refresh_minute=30),
    )
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
        assert "universe_refresh_nightly" in jobs

        trigger = jobs["universe_refresh_nightly"].trigger
        assert str(trigger.timezone) == "Asia/Kolkata"
        assert _fields(trigger)["hour"].expressions[0].first == 18
        assert _fields(trigger)["minute"].expressions[0].first == 30
    finally:
        stop_scheduler(scheduler)


async def test_universe_job_still_runs_when_research_refresh_is_disabled():
    scheduler = start_scheduler(
        session_factory=object(),
        settings=_settings(research_auto_refresh_enabled=False, universe_refresh_enabled=True),
    )
    try:
        jobs = {job.id for job in scheduler.get_jobs()}
        assert jobs == {"universe_refresh_nightly"}
    finally:
        stop_scheduler(scheduler)


def test_both_flags_disabled_skips_starting_the_scheduler_entirely():
    scheduler = start_scheduler(
        session_factory=object(),
        settings=_settings(research_auto_refresh_enabled=False, universe_refresh_enabled=False),
    )
    assert scheduler is None


def test_stop_scheduler_tolerates_none():
    stop_scheduler(None)  # must not raise
