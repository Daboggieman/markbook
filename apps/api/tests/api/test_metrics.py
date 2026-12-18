"""Metrics endpoint (Phase 8, spec §15 observability).

Covers the spec's metric set: latency (HTTP duration histogram), error rate
(status-class counters), queue depth (queued/running gauges from `jobs`),
job duration (finished-job sum/count), sync conflict rate (counter).

The HTTP and sync-conflict counters are in-process and need no DB; the job
gauges are read from Postgres at scrape time, so the job test is db-marked
and seeds rows in the migrated testcontainer.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.platform import db as platform_db
from app.platform.metrics import metrics

pytestmark = pytest.mark.db


@pytest.fixture
def maker(migrated_url: str):
    engine = create_async_engine(migrated_url)
    yield async_sessionmaker(engine, expire_on_commit=False)
    asyncio.run(engine.dispose())


def _counter_value(counter) -> float:
    """Public prometheus_client read: collect() → samples → value."""
    samples = [s for m in counter.collect() for s in m.samples]
    assert samples, "expected at least one sample"
    return float(samples[0].value)


async def _seed_jobs(maker) -> None:
    # Clear first so exact counts hold regardless of what other db tests
    # created (jobs is a cross-tenant log, no RLS, readable from here).
    async with maker() as s:
        await s.execute(text("DELETE FROM jobs"))
        await s.execute(
            text(
                "INSERT INTO jobs (id, school_id, type, status, created_at, finished_at) "
                "VALUES (:id1, NULL, 't', 'queued', now(), NULL), "
                "(:id2, NULL, 't', 'queued', now(), NULL), "
                "(:id3, NULL, 't', 'succeeded', now() - interval '2 seconds', now()), "
                "(:id4, NULL, 't', 'failed', now() - interval '1 second', now())"
            ).bindparams(
                id1=uuid.uuid4(),
                id2=uuid.uuid4(),
                id3=uuid.uuid4(),
                id4=uuid.uuid4(),
            )
        )
        await s.commit()


def test_job_gauges_report_queue_and_duration(migrated_url: str, maker, monkeypatch) -> None:
    """The spec's queue-depth and job-duration metrics come from the jobs
    table. Seed rows, hit /metrics, and read the numbers back out of the
    Prometheus text."""
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)
    asyncio.run(_seed_jobs(maker))

    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app())
    response = client.get("/metrics")
    assert response.status_code == 200
    body = response.text
    assert "# TYPE markbook_jobs_queued gauge" in body
    assert "markbook_jobs_queued 2.0" in body
    assert "markbook_jobs_running 0.0" in body
    assert "markbook_jobs_succeeded_total 1.0" in body
    assert "markbook_jobs_failed_total 1.0" in body
    # two finished jobs, 2s + 1s = 3s cumulative
    assert "markbook_job_duration_seconds_count 2.0" in body
    assert "markbook_job_duration_seconds_sum 3.0" in body


def test_http_metrics_tick_on_requests(migrated_url: str, maker, monkeypatch) -> None:
    """Latency histogram + status-class counters are in-process: a request
    through the app shows up in the exported text without a DB row."""
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)

    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app())
    client.get("/health")  # 200 → status_class 2xx
    body = client.get("/metrics").text
    assert 'markbook_http_requests_total{method="GET",status_class="2xx"} ' in body
    assert "# TYPE markbook_http_request_duration_seconds histogram" in body
    assert 'markbook_http_request_duration_seconds_count{method="GET"} ' in body


def test_sync_conflict_counter_is_monotonic() -> None:
    """Sync conflict rate — the counter used by SyncService on a §11.4
    VERSION_CONFLICT settle. Fully exercised via the HTTP middleware path in
    tests/sync/; here we pin the counter's monotonic behaviour directly."""
    before = _counter_value(metrics.sync_conflicts)
    metrics.record_sync_conflict()
    metrics.record_sync_conflict()
    body = metrics.render().decode()
    lines = [ln for ln in body.splitlines() if ln.startswith("markbook_sync_conflicts_total ")]
    assert len(lines) == 1
    assert float(lines[0].split()[-1]) == before + 2


def _route_coverage_is_healthy() -> None:
    """The metrics endpoint must be marked @public (scrapers have no bearer
    token), or the route-coverage guard would fail the build. This is really
    the guard's job; the assertion here documents the requirement."""
    from app.access.dependency import _PUBLIC_ATTR  # noqa: PLC2701
    from app.main import create_app

    app = create_app()
    metrics_route = next(r for r in app.routes if getattr(r, "path", None) == "/metrics")
    assert getattr(metrics_route.endpoint, _PUBLIC_ATTR, False) is True, (
        "/metrics must be @public for Prometheus scrapers"
    )


def test_metrics_endpoint_is_public(migrated_url: str, maker, monkeypatch) -> None:
    """Reachable without auth — the same contract as /health."""
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)
    _route_coverage_is_healthy()

    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app())
    response = client.get("/metrics")  # no auth header
    assert response.status_code == 200
    assert response.content.startswith(b"# HELP")


def test_error_rate_records_5xx(migrated_url: str, maker, monkeypatch) -> None:
    """Error rate = status-class counters. A route that raises before a
    response exists must still land in the 5xx bucket (the middleware re-raises
    after recording, so Starlette's handler turns it into a 500)."""
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)

    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()

    @app.get("/_boom")  # pragma: no cover — test-only route
    async def boom() -> None:
        raise RuntimeError("boom")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/_boom")
    assert response.status_code == 500
    body = client.get("/metrics").text
    assert 'markbook_http_requests_total{method="GET",status_class="5xx"} ' in body

