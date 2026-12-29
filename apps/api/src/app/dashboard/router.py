"""Dashboard router — the school summary (Phase 8, owner brief 2026-12-27).

The route is `authenticated()` (no single permission covers the aggregation);
the service nulls the parts the actor cannot see. This satisfies the
route-coverage guard like /users/me.
"""
# ruff: noqa: B008  — Depends(...) in defaults is the FastAPI idiom.

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.access.dependency import authenticated, get_actor_db
from app.access.service import Actor
from app.dashboard.schemas import DashboardSummary
from app.dashboard.service import DashboardService

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard/summary", response_model=DashboardSummary)
async def dashboard_summary(
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> DashboardSummary:
    """The signed-in user's school dashboard, permission-gated per component."""
    return await DashboardService(session).summary(actor)
