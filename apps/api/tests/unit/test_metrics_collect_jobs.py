"""collect_jobs contract: gather DB job aggregates into gauges/counters and
NEVER raise — including across a cumulative-total reset (env reset, migration
cleanup, restore), which would otherwise feed a negative delta into
Counter.inc() and blow up the /metrics scrape."""

import pytest

from app.platform.metrics import Metrics


@pytest.mark.asyncio
async def test_first_scrape_seeds_counters_from_zero() -> None:
    m = Metrics()
    await m.collect_jobs(_gather(queued=1, running=2, succeeded=10, failed=3))
    assert m.jobs_queued._value.get() == 1
    assert m.jobs_running._value.get() == 2
    # First scrape: deltas are measured from the constructor's zero baseline.
    assert m.jobs_succeeded._value.get() == 10
    assert m.jobs_failed._value.get() == 3
    assert m.job_duration_sum._value.get() == 12.5
    assert m.job_duration_count._value.get() == 5


@pytest.mark.asyncio
async def test_subsequent_scrape_counts_only_the_delta() -> None:
    m = Metrics()
    await m.collect_jobs(_gather(queued=0, running=0, succeeded=10, failed=3))
    await m.collect_jobs(_gather(queued=2, running=1, succeeded=14, failed=5))
    assert m.jobs_queued._value.get() == 2
    assert m.jobs_running._value.get() == 1
    assert m.jobs_succeeded._value.get() == 14  # 10 + (14-10)
    assert m.jobs_failed._value.get() == 5  # 3 + (5-3)


@pytest.mark.asyncio
async def test_cumulative_reset_clamps_negative_delta_not_raises() -> None:
    m = Metrics()
    await m.collect_jobs(_gather(queued=0, running=0, succeeded=10, failed=3))
    # The jobs table is wiped (env reset): totals drop below the last scrape.
    await m.collect_jobs(_gather(queued=0, running=0, succeeded=4, failed=1))
    # Counters clamp at zero delta — they never go backwards, never raise.
    assert m.jobs_succeeded._value.get() == 10
    assert m.jobs_failed._value.get() == 3
    # But the gauges (current depth) still reflect the fresh read.
    assert m.jobs_queued._value.get() == 0


@pytest.mark.asyncio
async def test_gatherer_error_propagates_to_caller_for_logging() -> None:
    """collect_jobs itself may surface a gatherer error (the /metrics endpoint
    catches it and logs) — the 'never raises' promise is about the delta math,
    not about hiding a broken DB read."""

    m = Metrics()

    async def boom() -> tuple[int, int, int, int, float, int]:
        raise RuntimeError("db down")

    with pytest.raises(RuntimeError):
        await m.collect_jobs(boom)


def _gather(
    queued: int, running: int, succeeded: int, failed: int
) -> object:
    async def gather() -> tuple[int, int, int, int, float, int]:
        return (queued, running, succeeded, failed, 12.5, 5)

    return gather
