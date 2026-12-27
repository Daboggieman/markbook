"""Documents router — report cards, transcripts, downloads (Phase 5).

Permission mapping (spec §8 documents group):
  - POST /documents/report-cards  → reports.view   (a printable report card
    is a view of published results; only published assessments generate)
  - POST /documents/transcripts   → transcripts.generate
  - GET  /documents/{id}/download → by kind: report_card → reports.view,
    transcript → transcripts.generate (re-checked through require() itself)

Downloads return a signed, short-lived URL (08-security-and-operations) and
write an audit event — every download is audited, not just the publication.
"""

# ruff: noqa: B008  — Depends(require(...)) in defaults is the FastAPI idiom.

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.dependency import get_actor_db, load_grants, require
from app.access.service import Actor, authorize
from app.audit.service import AuditService
from app.documents import schemas
from app.documents.service import DocumentService
from app.platform.errors import NOT_FOUND, ProblemError
from app.platform.idempotency import idempotent_response, require_idempotency_key
from app.platform.pagination import Page, parse_cursor_pair, validate_page_size
from app.workflow.models import DOCUMENT_KINDS, PublishedDocument

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("/report-cards", status_code=202)
async def request_report_cards(
    body: schemas.ReportCardRequest,
    key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("reports.view")),
    session: AsyncSession = Depends(get_actor_db),
) -> dict[str, str]:
    """Queue report-card generation for a published assessment (202 — async,
    spec §8). The job's progress is at GET /jobs/{job_id}; the rendered
    documents appear there as they are written.

    Idempotent: a retry with the same key and body returns the stored 202
    (the original job) instead of enqueueing a second run."""

    async def handler() -> tuple[int, dict[str, str]]:
        service = DocumentService(session)
        job = await service.create_report_card_job(actor.school_id, body.assessment_id, actor)
        await session.commit()

        from app.platform.job_queue import enqueue_job

        await enqueue_job(job.id, "report_cards")
        return 202, {"job_id": str(job.id), "status_url": f"/api/v1/jobs/{job.id}"}

    _, body_out = await idempotent_response(key, body.model_dump(mode="json"), handler)
    return body_out


@router.post("/transcripts", status_code=202)
async def request_transcript(
    body: schemas.TranscriptRequest,
    key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("transcripts.generate")),
    session: AsyncSession = Depends(get_actor_db),
) -> dict[str, str]:
    """Queue a transcript for one subject enrolment (202 — async). Idempotent:
    a retry with the same key and body returns the stored 202 (the original
    job) instead of enqueueing a second run."""

    async def handler() -> tuple[int, dict[str, str]]:
        service = DocumentService(session)
        job = await service.create_transcript_job(actor.school_id, body.enrolment_id, actor)
        await session.commit()

        from app.platform.job_queue import enqueue_job

        await enqueue_job(job.id, "transcripts")
        return 202, {"job_id": str(job.id), "status_url": f"/api/v1/jobs/{job.id}"}

    _, body_out = await idempotent_response(key, body.model_dump(mode="json"), handler)
    return body_out


@router.get("/assessment/{assessment_id}", response_model=Page[schemas.DocumentListItem])
async def list_assessment_documents(
    assessment_id: UUID,
    actor: Actor = Depends(require("reports.view")),
    session: AsyncSession = Depends(get_actor_db),
    page_size: int | None = Query(default=None, ge=1, le=200),
    cursor: str | None = Query(default=None),
    before: str | None = Query(default=None),
) -> Page[schemas.DocumentListItem]:
    """Published documents for one assessment, student-named, newest first
    (Phase 6 reports screen). Read-only over the INSERT-only table; downloads
    go through /{document_id}/download which audits."""
    walk_cursor, backward = parse_cursor_pair(cursor, before)
    service = DocumentService(session)
    items, total, returned, next_cursor, prev_cursor = await service.list_for_assessment(
        actor.school_id,
        assessment_id,
        page_size=validate_page_size(page_size),
        cursor=walk_cursor,
        backward=backward,
    )
    return Page[schemas.DocumentListItem](
        items=items,
        total=total,
        page_size=returned,
        next_cursor=next_cursor,
        prev_cursor=prev_cursor,
    )


@router.get("/{document_id}/download", response_model=schemas.DownloadResponse)
async def download_document(
    document_id: UUID,
    actor: Actor = Depends(require("reports.view")),
    session: AsyncSession = Depends(get_actor_db),
) -> schemas.DownloadResponse:
    """A signed, short-lived download URL for a published document.

    The permission follows the document's kind: transcripts demand
    transcripts.generate even when the caller holds reports.view (re-checked
    against the caller's grants below — the same session and grants the route
    authenticated with). Every download is audited
    (08-security-and-operations)."""
    document = await session.scalar(
        select(PublishedDocument).where(
            PublishedDocument.school_id == actor.school_id, PublishedDocument.id == document_id
        )
    )
    if document is None:
        raise ProblemError(NOT_FOUND, "Document not found", status=404)
    if document.kind not in DOCUMENT_KINDS:  # pragma: no cover — enum-gated
        raise ProblemError(NOT_FOUND, "Document not found", status=404)
    if document.kind == "transcript":
        # Re-check transcripts.generate against the caller's grants WITHOUT
        # re-running `require`: the route already authenticated this actor
        # (and counted the request against the default rate-limit bucket).
        # A nested require() would call _authenticate again and draw the same
        # default bucket twice — silently halving the configured per-user
        # limit for transcript downloads (see dependency.py's rate-limit
        # comment). load_grants + authorize does the permission re-check.
        grants = await load_grants(session, actor.user_id)
        authorize(grants, "transcripts.generate", actor=actor)

    from app.documents.storage import get_storage

    expires_in = 300  # signed URLs are short-lived (spec: security and ops)
    url = get_storage().presigned_get(document.storage_key, expires_in)
    await AuditService(session, actor).write(
        "documents.downloaded",
        entity_type="published_document",
        entity_id=document.id,
        after={
            "kind": document.kind,
            "doc_version": document.doc_version,
            "checksum": document.checksum,
        },
    )
    await session.commit()
    return schemas.DownloadResponse(document_id=document.id, url=url, expires_in=expires_in)
