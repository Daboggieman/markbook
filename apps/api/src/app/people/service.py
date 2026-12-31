"""People service — student and guardian business logic (Phase 2).

Duplicate detection: creation is blocked at a high similarity threshold
(POSSIBLE_DUPLICATE 409 with the candidates attached); `allow_duplicate`
bypasses it once the operator has eyeballed the candidates. The looser
0.6 threshold is what POST /students/check-duplicates reports.
"""

from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.people import schemas
from app.people.models import Guardian, Student, StudentDocument, StudentGuardian
from app.people.repository import PeopleRepository
from app.platform.errors import (
    NOT_FOUND,
    POSSIBLE_DUPLICATE,
    VALIDATION_ERROR,
    VERSION_CONFLICT,
    ProblemError,
)
from app.platform.pagination import Cursor

CHECK_SIMILARITY = 0.6  # report threshold (check-duplicates endpoint)
BLOCK_SIMILARITY = 0.85  # creation block threshold

# Student uploads (round-1 S3): at most 20 documents per student, at most one
# passport, each file ≤ 10 MB.
MAX_DOCUMENTS_PER_STUDENT = 20
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


def document_storage_key(
    school_id: UUID, student_id: UUID, document_id: UUID, file_name: str
) -> str:
    """Append-only storage key for one student document (immutability, spec §10)."""
    suffix = Path(file_name).suffix.lower() or ""
    return f"schools/{school_id}/students/{student_id}/docs/{document_id}{suffix}"


class PeopleService:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session
        self._repo = PeopleRepository(session)

    # ---- students ---------------------------------------------------------

    async def create_student(self, school_id: UUID, data: schemas.StudentCreate) -> Student:
        if not data.allow_duplicate:
            hits = await self._repo.find_duplicates(
                school_id,
                first_name=data.first_name,
                last_name=data.last_name,
                min_similarity=BLOCK_SIMILARITY,
            )
            if hits:
                candidates = [
                    schemas.DuplicateCandidate(
                        student_id=hit.id,
                        first_name=hit.first_name,
                        last_name=hit.last_name,
                        dob=hit.dob,
                        admission_no=hit.admission_no,
                        similarity=round(score, 3),
                    ).model_dump(mode="json")
                    for hit, score in hits
                ]
                raise ProblemError(
                    POSSIBLE_DUPLICATE,
                    "A very similar student already exists; re-send with "
                    "allow_duplicate=true if this is genuinely a new student",
                    extra={"candidates": candidates},
                )
        student = Student(
            school_id=school_id,
            first_name=data.first_name,
            middle_name=data.middle_name,
            last_name=data.last_name,
            dob=data.dob,
            sex=data.sex,
            admission_no=data.admission_no,
            system_id=data.system_id,
        )
        return await self._repo.create_student(student)

    async def get_student(self, school_id: UUID, student_id: UUID) -> Student:
        student = await self._repo.get_student(school_id, student_id)
        if student is None:
            raise ProblemError(NOT_FOUND, "Student not found", status=404)
        return student

    async def _get_student_locked(self, school_id: UUID, student_id: UUID) -> Student:
        student = await self._repo.get_student_for_update(school_id, student_id)
        if student is None:
            raise ProblemError(NOT_FOUND, "Student not found", status=404)
        return student

    async def list_students(
        self,
        *,
        scope: str,
        school_id: UUID,
        teacher_user_id: UUID | None = None,
        session_id: UUID | None = None,
        class_id: UUID | None = None,
        status: str | None = None,
        q: str | None = None,
        page_size: int = 50,
        cursor: Cursor | None = None,
        backward: bool = False,
    ) -> tuple[list[Student], int, int, str | None, str | None]:
        """`scope` comes from access.scope_filter(grants, "students.view").

        - school → the whole school
        - assigned → only students in the teacher's own assignments
        - own → students have no created_by; treated as empty

        Returns (page_rows, total, returned, next_cursor, prev_cursor).
        """
        if session_id is None and (scope == "assigned" or class_id is not None):
            raise ProblemError(
                VALIDATION_ERROR,
                "session_id is required when scope is 'assigned' or filtering by class_id",
            )
        if scope == "own":
            return [], 0, 0, None, None
        if scope == "assigned":
            return await self._repo.list_students(
                school_id=school_id,
                session_id=session_id,
                class_id=class_id,
                status=status,
                q=q,
                teacher_user_id=teacher_user_id,
                page_size=page_size,
                cursor=cursor,
                backward=backward,
            )
        return await self._repo.list_students(
            school_id=school_id,
            session_id=session_id,
            class_id=class_id,
            status=status,
            q=q,
            page_size=page_size,
            cursor=cursor,
            backward=backward,
        )

    async def update_student(
        self, school_id: UUID, student_id: UUID, data: schemas.StudentUpdate
    ) -> Student:
        student = await self._get_student_locked(school_id, student_id)
        if student.version != data.version:
            raise ProblemError(
                VERSION_CONFLICT,
                "Student was modified by someone else; reload and retry",
            )
        for field in (
            "first_name",
            "middle_name",
            "last_name",
            "dob",
            "sex",
            "admission_no",
            "system_id",
        ):
            value = getattr(data, field)
            if value is not None:
                setattr(student, field, value)
        return await self._repo.update_student(student)

    async def archive_student(self, school_id: UUID, student_id: UUID, version: int) -> Student:
        """Archive, never delete (spec §6). Enrolments and any results
        attached to them are untouched — that is the history invariant."""
        student = await self._get_student_locked(school_id, student_id)
        if student.version != version:
            raise ProblemError(
                VERSION_CONFLICT,
                "Student was modified by someone else; reload and retry",
            )
        return await self._repo.archive_student(student)

    async def unarchive_student(self, school_id: UUID, student_id: UUID, version: int) -> Student:
        """Reverse an archive (round-1 S2). Same version discipline as archive."""
        student = await self._get_student_locked(school_id, student_id)
        if student.version != version:
            raise ProblemError(
                VERSION_CONFLICT,
                "Student was modified by someone else; reload and retry",
            )
        return await self._repo.unarchive_student(student)

    # ---- student documents ---------------------------------------------------

    async def upload_student_document(
        self,
        school_id: UUID,
        student_id: UUID,
        *,
        kind: str,
        file_name: str,
        mime_type: str,
        content: bytes,
        description: str | None,
        storage,
    ) -> schemas.StudentDocumentUploaded:
        """Store one student file (round-1 S3). Product cap: at most 20
        documents per student and at most one passport image.

        The cap checks and the insert race without a lock (no DB constraint
        backs "≤20 docs per student"), so concurrent uploads can both pass the
        count check and exceed the cap. The per-student advisory lock — the
        same pattern as the audit chain head read — serializes uploads for
        one student inside the same transaction, restoring the cap exactly."""
        await self.get_student(school_id, student_id)  # 404 when absent
        from sqlalchemy import text as _text

        await self._s.execute(
            _text("SELECT pg_advisory_xact_lock(hashtext(:lock))"),
            {"lock": f"student-docs:{school_id}:{student_id}"},
        )
        if kind not in ("passport", "document"):
            raise ProblemError(VALIDATION_ERROR, "kind must be 'passport' or 'document'")
        if mime_type.split("/")[0] not in ("image",) and mime_type != "application/pdf":
            raise ProblemError(
                VALIDATION_ERROR,
                "Only PDF or image files may be uploaded",
            )
        if not content:
            raise ProblemError(VALIDATION_ERROR, "Uploaded file is empty")
        if len(content) > MAX_DOCUMENT_BYTES:
            raise ProblemError(
                VALIDATION_ERROR,
                f"File exceeds the {MAX_DOCUMENT_BYTES // (1024 * 1024)} MB upload limit",
            )
        total = await self._repo.count_student_documents(school_id, student_id)
        if total >= MAX_DOCUMENTS_PER_STUDENT:
            raise ProblemError(
                VALIDATION_ERROR,
                f"Maximum of {MAX_DOCUMENTS_PER_STUDENT} documents per student reached",
            )
        if kind == "passport":
            if await self._repo.count_student_passports(school_id, student_id) >= 1:
                raise ProblemError(VALIDATION_ERROR, "A passport image is already uploaded")

        doc = StudentDocument(
            school_id=school_id,
            student_id=student_id,
            kind=kind,
            file_name=file_name[:255] or "document",
            description=(description or "").strip()[:500] or None,
            mime_type=mime_type,
            size_bytes=len(content),
            checksum="",
            storage_key="",
        )
        # checksum + key need the id: flush to mint it, then put bytes.
        doc = await self._repo.create_student_document(doc)
        key = document_storage_key(school_id, student_id, doc.id, file_name)
        doc.storage_key = key
        doc.checksum = storage.put(key, content)
        await self._s.flush()
        return schemas.StudentDocumentUploaded(
            document_id=doc.id, checksum=doc.checksum, size_bytes=doc.size_bytes
        )

    async def list_student_documents(
        self, school_id: UUID, student_id: UUID, *, storage
    ) -> list[schemas.StudentDocumentItem]:
        await self.get_student(school_id, student_id)  # 404 when absent
        docs = await self._repo.list_student_documents(school_id, student_id)
        out = []
        for d in docs:
            out.append(
                schemas.StudentDocumentItem(
                    id=d.id,
                    kind=d.kind,
                    file_name=d.file_name,
                    description=d.description,
                    mime_type=d.mime_type,
                    size_bytes=d.size_bytes,
                    checksum=d.checksum,
                    created_at=d.created_at,
                    download_url=storage.presigned_get(d.storage_key, expires_in=300),
                )
            )
        return out

    async def delete_student_document(
        self, school_id: UUID, student_id: UUID, document_id: UUID
    ) -> None:
        await self.get_student(school_id, student_id)  # 404 when absent
        doc = await self._repo.get_student_document(school_id, document_id)
        if doc is None:
            raise ProblemError(NOT_FOUND, "Document not found", status=404)
        await self._repo.delete_student_document(doc)

    async def check_duplicates(
        self, school_id: UUID, data: schemas.DuplicateCheckRequest
    ) -> schemas.DuplicateCheckResponse:
        hits = await self._repo.find_duplicates(
            school_id,
            first_name=data.first_name,
            last_name=data.last_name,
            exclude_student_id=data.exclude_student_id,
            min_similarity=CHECK_SIMILARITY,
        )
        return schemas.DuplicateCheckResponse(
            candidates=[
                schemas.DuplicateCandidate(
                    student_id=hit.id,
                    first_name=hit.first_name,
                    last_name=hit.last_name,
                    dob=hit.dob,
                    admission_no=hit.admission_no,
                    similarity=round(score, 3),
                )
                for hit, score in hits
            ]
        )

    # ---- guardians --------------------------------------------------------

    async def create_guardian(self, school_id: UUID, data: schemas.GuardianCreate) -> Guardian:
        guardian = Guardian(
            school_id=school_id,
            name=data.name,
            phone=data.phone,
            email=data.email,
            address=data.address,
        )
        return await self._repo.create_guardian(guardian)

    async def link_guardian(
        self, school_id: UUID, student_id: UUID, data: schemas.GuardianLinkRequest
    ) -> None:
        student = await self.get_student(school_id, student_id)
        guardian = await self._repo.get_guardian(school_id, data.guardian_id)
        if guardian is None:
            raise ProblemError(NOT_FOUND, "Guardian not found", status=404)
        await self._repo.link_student_guardian(
            StudentGuardian(
                student_id=student.id,
                guardian_id=guardian.id,
                school_id=school_id,
                relationship=data.relationship,
                is_primary=data.is_primary,
            )
        )

    async def mark_graduated(self, school_id: UUID, student_id: UUID) -> None:
        """Called by academic's promotion run (service→service, same session)."""
        student = await self.get_student(school_id, student_id)
        student.status = "graduated"
        await self._repo.update_student(student)

    async def list_guardians(self, student_id: UUID) -> list[Guardian]:
        return await self._repo.list_guardians_for_student(student_id)
