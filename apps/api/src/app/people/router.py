"""People router — student and guardian endpoints (Phase 2).

HTTP layer only; logic in `people.service`. Every route declares `require`
or `require_with_scope` (route-coverage guard). Routes reading tenant data
use `get_actor_db`, which sets the RLS tenant context from the JWT — plain
`get_db` leaves it unset and RLS then hides every row.
"""
# ruff: noqa: B008  — Depends(require(...)) in defaults is the FastAPI idiom.

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile

from app.access.dependency import get_actor_db, require, require_with_scope
from app.access.service import Actor
from app.documents.storage import get_storage
from app.people import schemas
from app.people.service import PeopleService
from app.platform.idempotency import require_idempotency_key
from app.platform.pagination import (
    Page,
    parse_cursor_pair,
    validate_page_size,
)

router = APIRouter(tags=["people"])

# Generic fragment detection for uploads: browsers often report
# application/octet-stream; the extension decides PDF vs image then.
_EXT_MIME = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}


def _mime_of(content_type: str | None, file_name: str) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    if not ct or ct == "application/octet-stream":
        import pathlib

        ext = pathlib.Path(file_name).suffix.lower()
        return _EXT_MIME.get(ext, "application/octet-stream")
    return ct


# NOTE: literal paths (check-duplicates) precede /{student_id} so FastAPI
# does not try to parse "check-duplicates" as a UUID.


@router.get("/students", response_model=Page[schemas.StudentResponse])
async def list_students(
    auth: tuple[Actor, str] = Depends(require_with_scope("students.view")),
    session=Depends(get_actor_db),
    session_id: UUID | None = Query(default=None),
    class_id: UUID | None = Query(default=None),
    status: str | None = Query(default=None, pattern="^(active|graduated|withdrawn|archived)$"),
    q: Annotated[str | None, Query(max_length=100)] = None,
    page_size: int | None = Query(default=None, ge=1, le=200),
    cursor: str | None = Query(default=None),
    before: str | None = Query(default=None),
) -> Page[schemas.StudentResponse]:
    """Roster, name-ordered, paginated. 'assigned'-scope callers see only
    their own classes (teacher assignments, spec §7.2); requires session_id
    then. `q` matches name or admission/registration number."""
    actor, scope = auth
    walk_cursor, backward = parse_cursor_pair(cursor, before)
    service = PeopleService(session)
    students, total, returned, next_cursor, prev_cursor = await service.list_students(
        scope=scope,
        school_id=actor.school_id,
        teacher_user_id=actor.user_id,
        session_id=session_id,
        class_id=class_id,
        status=status,
        q=q,
        page_size=validate_page_size(page_size),
        cursor=walk_cursor,
        backward=backward,
    )
    return Page[schemas.StudentResponse](
        items=[schemas.StudentResponse.model_validate(s) for s in students],
        total=total,
        page_size=returned,
        next_cursor=next_cursor,
        prev_cursor=prev_cursor,
    )


@router.post(
    "/students/check-duplicates",
    response_model=schemas.DuplicateCheckResponse,
)
async def check_duplicates(
    body: schemas.DuplicateCheckRequest,
    actor: Actor = Depends(require("students.check-duplicates")),
    session=Depends(get_actor_db),
) -> schemas.DuplicateCheckResponse:
    """Trigram similarity search (spec §6.2). Looser threshold than the
    creation block — this is the eyeball tool."""
    service = PeopleService(session)
    return await service.check_duplicates(actor.school_id, body)


@router.get("/students/{student_id}", response_model=schemas.StudentResponse)
async def get_student(
    student_id: UUID,
    actor: Actor = Depends(require("students.view_details")),
    session=Depends(get_actor_db),
) -> schemas.StudentResponse:
    """Full student detail (round-1 S4): gated on the view_details capability,
    separate from the roster list (students.view)."""
    service = PeopleService(session)
    student = await service.get_student(actor.school_id, student_id)
    return schemas.StudentResponse.model_validate(student)


@router.post(
    "/students",
    response_model=schemas.StudentResponse,
    status_code=201,
)
async def create_student(
    body: schemas.StudentCreate,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("students.create")),
    session=Depends(get_actor_db),
) -> schemas.StudentResponse:
    """Create a student. Very similar names return 409 POSSIBLE_DUPLICATE
    with the candidates; re-send with allow_duplicate=true to proceed."""
    service = PeopleService(session)
    student = await service.create_student(actor.school_id, body)
    await session.commit()
    return schemas.StudentResponse.model_validate(student)


@router.patch("/students/{student_id}", response_model=schemas.StudentResponse)
async def update_student(
    student_id: UUID,
    body: schemas.StudentUpdate,
    actor: Actor = Depends(require("students.edit")),
    session=Depends(get_actor_db),
) -> schemas.StudentResponse:
    service = PeopleService(session)
    student = await service.update_student(actor.school_id, student_id, body)
    await session.commit()
    return schemas.StudentResponse.model_validate(student)


@router.post("/students/{student_id}/archive", response_model=schemas.StudentResponse)
async def archive_student(
    student_id: UUID,
    body: schemas.StudentArchive,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("students.archive")),
    session=Depends(get_actor_db),
) -> schemas.StudentResponse:
    """Archive, never delete (spec §6). Enrolments and results keep their
    context — the row is stamped, not removed."""
    service = PeopleService(session)
    student = await service.archive_student(actor.school_id, student_id, body.version)
    await session.commit()
    return schemas.StudentResponse.model_validate(student)


@router.post("/students/{student_id}/unarchive", response_model=schemas.StudentResponse)
async def unarchive_student(
    student_id: UUID,
    body: schemas.StudentArchive,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("students.edit")),
    session=Depends(get_actor_db),
) -> schemas.StudentResponse:
    """Reverse an archive (round-1 S2): status back to active, archived_at
    cleared. Same version discipline and history invariance as archive."""
    service = PeopleService(session)
    student = await service.unarchive_student(actor.school_id, student_id, body.version)
    await session.commit()
    return schemas.StudentResponse.model_validate(student)


@router.get(
    "/students/{student_id}/guardians",
    response_model=list[schemas.GuardianResponse],
)
async def list_student_guardians(
    student_id: UUID,
    actor: Actor = Depends(require("students.view")),
    session=Depends(get_actor_db),
) -> list[schemas.GuardianResponse]:
    service = PeopleService(session)
    await service.get_student(actor.school_id, student_id)  # 404 when absent
    guardians = await service.list_guardians(student_id)
    return [schemas.GuardianResponse.model_validate(g) for g in guardians]


@router.post("/guardians", response_model=schemas.GuardianResponse, status_code=201)
async def create_guardian(
    body: schemas.GuardianCreate,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("students.create")),
    session=Depends(get_actor_db),
) -> schemas.GuardianResponse:
    service = PeopleService(session)
    guardian = await service.create_guardian(actor.school_id, body)
    await session.commit()
    return schemas.GuardianResponse.model_validate(guardian)


@router.post("/students/{student_id}/guardians")
async def link_guardian(
    student_id: UUID,
    body: schemas.GuardianLinkRequest,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("students.edit")),
    session=Depends(get_actor_db),
) -> dict[str, str]:
    service = PeopleService(session)
    await service.link_guardian(actor.school_id, student_id, body)
    await session.commit()
    return {"status": "linked"}


# ---------------------------------------------------------------------------
# Student documents (round-1 S3): passport image + up to MAX_DOCUMENTS documents
# ---------------------------------------------------------------------------


@router.post(
    "/students/{student_id}/documents",
    response_model=schemas.StudentDocumentUploaded,
    status_code=201,
)
async def upload_student_document(
    student_id: UUID,
    kind: Annotated[str, Form()],
    file: UploadFile = File(...),
    description: Annotated[str | None, Form()] = None,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("students.edit")),
    session=Depends(get_actor_db),
) -> schemas.StudentDocumentUploaded:
    """Store one student file (PDF or image). Multipart form: `file` + `kind`
    ('passport' | 'document') + optional `description`."""
    from app.people.service import MAX_DOCUMENT_BYTES

    content = await file.read(MAX_DOCUMENT_BYTES + 1)
    service = PeopleService(session)
    result = await service.upload_student_document(
        actor.school_id,
        student_id,
        kind=kind,
        file_name=file.filename or "document",
        mime_type=_mime_of(file.content_type, file.filename or ""),
        content=content,
        description=description,
        storage=get_storage(),
    )
    await session.commit()
    return result


@router.get(
    "/students/{student_id}/documents",
    response_model=list[schemas.StudentDocumentItem],
)
async def list_student_documents(
    student_id: UUID,
    actor: Actor = Depends(require("students.view_details")),
    session=Depends(get_actor_db),
) -> list[schemas.StudentDocumentItem]:
    """The student's uploaded material with time-limited download URLs."""
    service = PeopleService(session)
    return await service.list_student_documents(
        actor.school_id, student_id, storage=get_storage()
    )


@router.delete("/students/{student_id}/documents/{document_id}", status_code=204)
async def delete_student_document(
    student_id: UUID,
    document_id: UUID,
    actor: Actor = Depends(require("students.edit")),
    session=Depends(get_actor_db),
) -> None:
    """Remove a document reference (the object in storage stays — append-only)."""
    service = PeopleService(session)
    await service.delete_student_document(actor.school_id, student_id, document_id)
    await session.commit()
