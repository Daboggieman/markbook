"""FastAPI app factory and request lifecycle (Phase 0 deliverable).

Exits:
  - docker compose up works
  - health endpoint passes
  - OpenAPI served at /openapi.json (FastAPI default)
"""

import asyncio
import sys
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from app.access.dependency import public
from app.platform import db as platform_db
from app.platform.config import get_settings
from app.platform.errors import (
    ProblemError,
    problem_exception_handler,
)
from app.platform.logging import configure_logging, set_request_context
from app.platform.metrics import metrics

if sys.platform == "win32":
    # psycopg async cannot run on Windows' default ProactorEventLoop; the
    # selector loop is the documented fix and is inert on Linux (prod).
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(
        level=get_settings().log_level,
        fmt=get_settings().log_format,
    )
    yield
    await platform_db.dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/openapi",
        redoc_url="/redoc",
    )

    # CORS — strict allowlist per spec §13.1 (origins from settings so prod
    # can list its web origin; Phase 8 hardening).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    # Security headers on every response (spec §13.1). HSTS only when TLS
    # terminates in front of this process; the load balancer sets TLS.
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if settings.environment != "dev":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    # Request timing + status metrics (spec §15) — outer of the middleware
    # stack so it sees the widest request set. Unhandled exceptions (500s)
    # never produce a normal response, so record them explicitly here.
    @app.middleware("http")
    async def observe_metrics(request: Request, call_next):
        started = time.perf_counter()
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            metrics.observe_request(request.method, 500)
            metrics.observe_duration(request.method, time.perf_counter() - started)
            raise
        else:
            metrics.observe_request(request.method, status)
            metrics.observe_duration(request.method, time.perf_counter() - started)
            return response

    # Exception handler for our typed errors.
    # (Cast needed: starlette's registry is typed for Exception, the handler
    # is deliberately narrower — FastAPI dispatches by exception class.)
    app.add_exception_handler(
        ProblemError,
        problem_exception_handler,  # type: ignore[arg-type]
    )

    # Request logging middleware — sets request context for every log line
    # and echoes the X-Request-Id back on the response (spec §8).
    @app.middleware("http")
    async def log_request(request: Request, call_next):
        import uuid

        rid = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        set_request_context(request_id=rid)

        from app.platform.logging import get_logger

        log = get_logger("http")
        log.info("request_started", method=request.method, path=request.url.path)

        try:
            response = await call_next(request)
        except Exception as exc:
            log.error(
                "request_failed",
                method=request.method,
                path=request.url.path,
                error=str(exc),
            )
            raise
        else:
            log.info(
                "request_finished",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
            )
        response.headers["X-Request-Id"] = rid
        return response

    # Health endpoint — used by the load balancer and docker healthcheck.
    # @public: load balancer/healthcheck traffic carries no bearer token.
    @public
    @app.get("/health", tags=["health"])
    async def health() -> dict[str, Any]:

        db_status = {"database": "unknown"}
        try:
            db_status = await platform_db.check_db_ready()
        except Exception as exc:
            db_status = {"database": f"error: {exc!r}"}

        return {
            "status": "ok",
            "environment": settings.environment,
            **db_status,
        }

    # Prometheus metrics (spec §15) — `@public`: scrapers carry no bearer
    # token, exactly like /health. Job gauges are read from Postgres at
    # scrape time (the worker is a separate process; the jobs table is the
    # durable truth for queue depth and duration).
    @public
    @app.get("/metrics", tags=["health"], response_class=PlainTextResponse)
    async def metrics_endpoint() -> Any:

        async def gather() -> tuple[int, int, int, int, float, int]:
            from sqlalchemy import text

            async with platform_db.get_sessionmaker()() as session:
                row = (
                    await session.execute(
                        text(
                            """
                            SELECT
                              COUNT(*) FILTER (WHERE status = 'queued'),
                              COUNT(*) FILTER (WHERE status = 'running'),
                              COUNT(*) FILTER (WHERE status = 'succeeded'),
                              COUNT(*) FILTER (WHERE status = 'failed'),
                              COALESCE(SUM(EXTRACT(EPOCH FROM (finished_at - created_at))), 0),
                              COUNT(finished_at)
                            FROM jobs
                            """
                        )
                    )
                ).one()
                return (
                    row[0],
                    row[1],
                    row[2],
                    row[3],
                    row[4],
                    row[5],
                )

        # A DB blip must not 500 the scrape — the whole point of /metrics is
        # that it renders. On failure we log and render the (stale) collectors.
        try:
            await metrics.collect_jobs(gather)
        except Exception:
            from app.platform.logging import get_logger

            get_logger("metrics").exception("metrics_collect_failed")
        response = PlainTextResponse(metrics.render())
        response.headers["Content-Type"] = "text/plain; version=0.0.4; charset=utf-8"
        return response

    # Import and include routers here. Phase 2 adds people and academic;
    # Phase 3 adds assessment; Phase 4 adds grading; Phase 5 adds workflow
    # and documents; Phase 7 adds sync; Phase 8 adds the dashboard summary.
    from app.academic.router import router as academic_router
    from app.access.router import router as access_router
    from app.assessment.router import router as assessment_router
    from app.audit.router import router as audit_router
    from app.dashboard.router import router as dashboard_router
    from app.documents.router import router as documents_router
    from app.grading.router import router as grading_router
    from app.identity.router import router as identity_router
    from app.people.router import router as people_router
    from app.sync.router import router as sync_router
    from app.system.router import router as system_router
    from app.workflow.router import router as workflow_router

    app.include_router(identity_router, prefix="/api/v1", tags=["identity"])
    app.include_router(access_router, prefix="/api/v1", tags=["access"])
    app.include_router(audit_router, prefix="/api/v1")
    app.include_router(system_router, prefix="/api/v1")
    app.include_router(people_router, prefix="/api/v1")
    app.include_router(academic_router, prefix="/api/v1")
    app.include_router(assessment_router, prefix="/api/v1")
    app.include_router(dashboard_router, prefix="/api/v1")
    app.include_router(grading_router, prefix="/api/v1")
    app.include_router(workflow_router, prefix="/api/v1")
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(sync_router, prefix="/api/v1")

    return app


app = create_app()
