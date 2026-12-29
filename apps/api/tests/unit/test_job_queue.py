"""enqueue_job contract: trigger an arq job by name, best-effort, and — under
pytest — a no-op. The test flag exists because the pytest suite shares this
process's Redis URL but keeps its `jobs` rows in an ephemeral testcontainers
Postgres that no worker services: pushing them would orphan arq jobs the live
dev/prod worker must fetch and drop (recurring `process_job_missing` log
noise in worker logs, see tests/conftest.py)."""


import pytest

from app.platform import job_queue


@pytest.mark.asyncio
async def test_enqueue_is_noop_under_testing(monkeypatch) -> None:
    monkeypatch.setenv("MARKBOOK_TESTING", "1")

    async def boom(*args, **kwargs) -> None:
        raise AssertionError("enqueue must not touch Redis under Markbook_TESTING")

    monkeypatch.setattr(job_queue, "create_pool", boom)
    assert await job_queue.enqueue_job(1234, "process_results") is True


@pytest.mark.asyncio
async def test_enqueue_still_pushes_when_not_testing(monkeypatch) -> None:
    monkeypatch.delenv("MARKBOOK_TESTING", raising=False)
    recorded: list[tuple[str, dict]] = []

    class FakePool:
        async def enqueue_job(self, function_name: str, **kwargs) -> None:
            recorded.append((function_name, kwargs))

        async def aclose(self) -> None:
            pass

    async def fake_create(*args, **kwargs) -> FakePool:
        return FakePool()

    monkeypatch.setattr(job_queue, "create_pool", fake_create)
    result = await job_queue.enqueue_job(1234, "process_results")
    assert result is True
    assert recorded == [("process_results", {"job_id": "1234"})]


@pytest.mark.asyncio
async def test_enqueue_is_best_effort_when_redis_unreachable(monkeypatch) -> None:
    monkeypatch.delenv("MARKBOOK_TESTING", raising=False)

    async def fake_create(*args, **kwargs):
        raise OSError("redis down")

    monkeypatch.setattr(job_queue, "create_pool", fake_create)
    assert await job_queue.enqueue_job(1234, "process_results") is False


def test_redis_settings_from_url_parses_all_parts() -> None:
    s = job_queue.redis_settings_from_url("redis://:sekrit@cache.example.com:6380/3")
    assert s.host == "cache.example.com"
    assert s.port == 6380
    assert s.database == 3
    assert s.password == "sekrit"


def test_redis_settings_from_url_defaults() -> None:
    s = job_queue.redis_settings_from_url("redis://localhost:6379")
    assert s.host == "localhost"
    assert s.port == 6379
    assert s.database == 0
