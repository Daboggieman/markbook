"""Prometheus metrics (spec §15 observability) — the `/metrics` endpoint.

The spec's metric set: latency, error rate, queue depth, job duration, sync
conflict rate. HTTP-side latency/status counters and the sync-conflict counter
are in-process (prometheus_client collectors); queue depth and job duration
are durable in the `jobs` table, so they are re-read from Postgres on every
scrape (the worker is a separate process and cannot share the API's registry —
the DB is the single source of truth).

Module lives in `platform` but holds no app-layer imports (import-linter:
platform depends on nothing). The DB collection callback is injected by the
router, which owns the session.

Exposed names (see also docs/threat-model.md §15):
  markbook_http_requests_total{method,status_class}
  markbook_http_request_duration_seconds{method}
  markbook_sync_conflicts_total
  markbook_jobs_queued
  markbook_jobs_running
  markbook_jobs_succeeded_total
  markbook_jobs_failed_total
  markbook_job_duration_seconds_sum/_count
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# A scrape-time DB gatherer: opens/uses a session and returns job-aggregate
# numbers that `Metrics.collect_jobs` posts into the gauges. Injected by the
# router so `platform` keeps zero app imports.
JobAggregates = tuple[int, int, int, int, float, int]
# (queued, running, succeeded, failed, duration_sum_seconds, duration_count)
JobGatherer = Callable[[], Awaitable[JobAggregates]]


class Metrics:
    """Process-local collector set. One instance per process; the registry is
    never reset during the process lifetime (monotonic counters)."""

    def __init__(self) -> None:
        self._registry = CollectorRegistry()
        self._last_succeeded = 0
        self._last_failed = 0
        self.http_requests = Counter(
            "markbook_http_requests_total",
            "HTTP requests by method and status class (2xx/3xx/4xx/5xx).",
            ("method", "status_class"),
            registry=self._registry,
        )
        self.http_duration = Histogram(
            "markbook_http_request_duration_seconds",
            "HTTP request latency by method.",
            ("method",),
            registry=self._registry,
            buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, float("inf")),
        )
        self.sync_conflicts = Counter(
            "markbook_sync_conflicts_total",
            "Sync operations settled as VERSION_CONFLICT (§11.4).",
            registry=self._registry,
        )
        self.audit_chain_breaks = Counter(
            "markbook_audit_chain_breaks_total",
            "Audit hash-chain verification failures (one per school per nightly pass).",
            registry=self._registry,
        )
        self.jobs_queued = Gauge(
            "markbook_jobs_queued", "Jobs in status=queued.", registry=self._registry
        )
        self.jobs_running = Gauge(
            "markbook_jobs_running", "Jobs in status=running.", registry=self._registry
        )
        self.jobs_succeeded = Counter(
            "markbook_jobs_succeeded_total",
            "Jobs ever reaching status=succeeded (DB total at scrape).",
            registry=self._registry,
        )
        self.jobs_failed = Counter(
            "markbook_jobs_failed_total",
            "Jobs ever reaching status=failed (DB total at scrape).",
            registry=self._registry,
        )
        self.job_duration_sum = Gauge(
            "markbook_job_duration_seconds_sum",
            "Cumulative finished-job duration seconds (DB total at scrape).",
            registry=self._registry,
        )
        self.job_duration_count = Gauge(
            "markbook_job_duration_seconds_count",
            "Count of finished jobs (DB total at scrape).",
            registry=self._registry,
        )

    def observe_request(self, method: str, status: int) -> None:
        self.http_requests.labels(method=method, status_class=f"{status // 100}xx").inc()

    def observe_duration(self, method: str, seconds: float) -> None:
        self.http_duration.labels(method=method).observe(seconds)

    def record_sync_conflict(self) -> None:
        self.sync_conflicts.inc()

    async def collect_jobs(self, gatherer: JobGatherer) -> None:
        """Gather DB job aggregates into the gauges. Errors are the gatherer's
        responsibility (it may choose to report zeroes on failure so a scrape
        still renders); this method itself never raises."""
        queued, running, succeeded, failed, dsum, dcount = await gatherer()
        self.jobs_queued.set(queued)
        self.jobs_running.set(running)
        # Clamp the deltas: the jobs table is durable and can be reset (env
        # reset, migration cleanup, restore) between scrapes, which would drop
        # the cumulative totals. Counter.inc() raises on a negative value, so
        # clamp to 0 — and this method's contract is that it never raises.
        delta_succeeded = max(0, succeeded - self._last_succeeded)
        delta_failed = max(0, failed - self._last_failed)
        self.jobs_succeeded.inc(delta_succeeded)
        self.jobs_failed.inc(delta_failed)
        self.job_duration_sum.set(dsum)
        self.job_duration_count.set(dcount)
        self._last_succeeded = succeeded
        self._last_failed = failed

    def render(self) -> bytes:
        return generate_latest(self._registry)


metrics = Metrics()
