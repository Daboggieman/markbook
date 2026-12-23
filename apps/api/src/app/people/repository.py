"""People repository — student, guardian and junction queries (Phase 2).

Every query carries an explicit school_id predicate; RLS on each table is the
second layer behind it (docs/handover_docs/02-api-conventions.md). Archive
stamps `status`/`archived_at` only — enrolments (and the results Phase 4 will
attach to them) are never touched, which is what keeps history intact
(spec §6: archive, not delete).

The assigned-scope filter reads `enrolments`/`teacher_assignments` (academic
tables, models only — never academic's repository; see contracts.ini). This
people → academic read edge is the one exception to the module direction in
04-module-reference.md and is recorded there.
"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.academic.models import Class, Enrolment, TeacherAssignment
from app.people.models import Guardian, Student, StudentDocument, StudentGuardian
from app.platform.pagination import Cursor, page_window


class PeopleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    # ---- students ---------------------------------------------------------

    async def create_student(self, student: Student) -> Student:
        self._s.add(student)
        await self._s.flush()
        return student

    async def get_student(self, school_id: UUID, student_id: UUID) -> Student | None:
        result = await self._s.execute(
            select(Student).where(Student.school_id == school_id, Student.id == student_id)
        )
        return result.scalar_one_or_none()

    async def get_student_for_update(self, school_id: UUID, student_id: UUID) -> Student | None:
        """Row-locked read for the update/archive mutators (same discipline as
        `lock_assessment_for_scores`): serialises concurrent edits so the
        re-read sees the committed version and the stale writer gets 409
        instead of silently overwriting."""
        result = await self._s.execute(
            select(Student)
            .where(Student.school_id == school_id, Student.id == student_id)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def list_students(
        self,
        *,
        school_id: UUID,
        session_id: UUID | None = None,
        class_id: UUID | None = None,
        status: str | None = None,
        q: str | None = None,
        teacher_user_id: UUID | None = None,
        page_size: int = 50,
        cursor: Cursor | None = None,
        backward: bool = False,
    ) -> tuple[list[Student], int, int, str | None, str | None]:
        """Name-ordered roster with keyset pagination.

        Returns (page_rows, total_for_filter, returned, next_cursor,
        prev_cursor). `q` matches first/middle/last name or the student's
        admission number / system (registration) ID, case-insensitively.

        `teacher_user_id` narrows to students the teacher is assigned to for
        the session (the `assigned` scope, spec §7.2): the student must have a
        live enrolment in that session whose (class_id, section_id) matches a
        teacher assignment — a NULL assignment section means the whole class.
        """
        stmt = select(Student).where(Student.school_id == school_id)
        if status is not None:
            stmt = stmt.where(Student.status == status)
        if class_id is not None:
            if session_id is None:
                raise ValueError("class_id filter needs the session_id it belongs to")
            stmt = stmt.where(
                select(Enrolment.id)
                .where(
                    Enrolment.student_id == Student.id,
                    Enrolment.session_id == session_id,
                    Enrolment.class_id == class_id,
                    Enrolment.status == "enrolled",
                )
                .exists()
            )
        elif session_id is not None:
            stmt = stmt.where(
                select(Enrolment.id)
                .where(
                    Enrolment.student_id == Student.id,
                    Enrolment.session_id == session_id,
                    Enrolment.status == "enrolled",
                )
                .exists()
            )
        if q:
            needle = f"%{q.lower()}%"
            stmt = stmt.where(
                func.lower(Student.first_name).like(needle)
                | func.lower(Student.middle_name).like(needle)
                | func.lower(Student.last_name).like(needle)
                | func.lower(Student.admission_no).like(needle)
                | func.lower(Student.system_id).like(needle)
                | select(Enrolment.id)
                .join(Class, Class.id == Enrolment.class_id)
                .where(
                    Enrolment.student_id == Student.id,
                    Enrolment.status == "enrolled",
                    func.lower(Class.name).like(needle),
                )
                .exists()
            )
        if teacher_user_id is not None:
            if session_id is None:
                raise ValueError("assigned scope needs a session_id")
            stmt = stmt.where(
                select(Enrolment.id)
                .join(
                    TeacherAssignment,
                    (TeacherAssignment.class_id == Enrolment.class_id)
                    & (
                        TeacherAssignment.section_id.is_(None)
                        | (TeacherAssignment.section_id == Enrolment.section_id)
                    ),
                )
                .where(
                    Enrolment.student_id == Student.id,
                    Enrolment.session_id == session_id,
                    Enrolment.status == "enrolled",
                    TeacherAssignment.teacher_user_id == teacher_user_id,
                    TeacherAssignment.session_id == session_id,
                    TeacherAssignment.school_id == school_id,
                )
                .exists()
            )
        name_sort = func.concat(Student.last_name, " ", Student.first_name)
        return await page_window(
            self._s,
            stmt,
            sort_col=name_sort,
            pk_col=Student.id,
            sort_value_of=lambda s: f"{s.last_name} {s.first_name}",
            page_size=page_size,
            cursor=cursor,
            backward=backward,
        )

    async def update_student(self, student: Student) -> Student:
        student.version += 1
        self._s.add(student)
        await self._s.flush()
        return student

    async def archive_student(self, student: Student) -> Student:
        """Archive (spec §6: no hard deletes). Enrolments are untouched."""
        student.status = "archived"
        student.archived_at = datetime.now(UTC)
        student.version += 1
        await self._s.flush()
        return student

    async def unarchive_student(self, student: Student) -> Student:
        """Reverse an archive: back to 'active', clear archived_at (round-1 S2)."""
        student.status = "active"
        student.archived_at = None
        student.version += 1
        await self._s.flush()
        return student

    # ---- student documents ---------------------------------------------------

    async def create_student_document(
        self, doc: StudentDocument
    ) -> StudentDocument:
        self._s.add(doc)
        await self._s.flush()
        return doc

    async def list_student_documents(
        self, school_id: UUID, student_id: UUID
    ) -> list[StudentDocument]:
        result = await self._s.execute(
            select(StudentDocument)
            .where(
                StudentDocument.school_id == school_id,
                StudentDocument.student_id == student_id,
            )
            .order_by(StudentDocument.created_at)
        )
        return list(result.scalars().all())

    async def get_student_document(
        self, school_id: UUID, document_id: UUID
    ) -> StudentDocument | None:
        result = await self._s.execute(
            select(StudentDocument).where(
                StudentDocument.school_id == school_id,
                StudentDocument.id == document_id,
            )
        )
        return result.scalar_one_or_none()

    async def count_student_documents(
        self, school_id: UUID, student_id: UUID
    ) -> int:
        result = await self._s.execute(
            select(func.count())
            .select_from(StudentDocument)
            .where(
                StudentDocument.school_id == school_id,
                StudentDocument.student_id == student_id,
            )
        )
        return int(result.scalar_one())

    async def count_student_passports(
        self, school_id: UUID, student_id: UUID
    ) -> int:
        result = await self._s.execute(
            select(func.count())
            .select_from(StudentDocument)
            .where(
                StudentDocument.school_id == school_id,
                StudentDocument.student_id == student_id,
                StudentDocument.kind == "passport",
            )
        )
        return int(result.scalar_one())

    async def delete_student_document(
        self, doc: StudentDocument
    ) -> None:
        await self._s.delete(doc)
        await self._s.flush()

    async def find_duplicates(
        self,
        school_id: UUID,
        *,
        first_name: str,
        last_name: str,
        exclude_student_id: UUID | None = None,
        min_similarity: float = 0.6,
        limit: int = 10,
    ) -> list[tuple[Student, float]]:
        """Trigram similarity over `lower(first || ' ' || last)` — the index
        migration 0003 built. Filters with the `%` operator so the GIN trgm
        index is usable, and scores each hit with similarity() to rank."""
        full = func.lower(Student.first_name + " " + Student.last_name)
        target = func.lower(f"{first_name} {last_name}")
        score = func.similarity(full, target).label("score")
        stmt = (
            select(Student, score)
            .where(
                Student.school_id == school_id,
                full.op("%")(target),
                score > min_similarity,
            )
            .order_by(score.desc())
            .limit(limit)
        )
        if exclude_student_id is not None:
            stmt = stmt.where(Student.id != exclude_student_id)
        result = await self._s.execute(stmt)
        return [(row[0], float(row[1])) for row in result.all()]

    # ---- guardians --------------------------------------------------------

    async def create_guardian(self, guardian: Guardian) -> Guardian:
        self._s.add(guardian)
        await self._s.flush()
        return guardian

    async def get_guardian(self, school_id: UUID, guardian_id: UUID) -> Guardian | None:
        result = await self._s.execute(
            select(Guardian).where(Guardian.school_id == school_id, Guardian.id == guardian_id)
        )
        return result.scalar_one_or_none()

    async def link_student_guardian(self, link: StudentGuardian) -> None:
        self._s.add(link)
        await self._s.flush()

    async def list_guardians_for_student(self, student_id: UUID) -> list[Guardian]:
        result = await self._s.execute(
            select(Guardian)
            .join(StudentGuardian, StudentGuardian.guardian_id == Guardian.id)
            .where(StudentGuardian.student_id == student_id)
            .order_by(Guardian.name)
        )
        return list(result.scalars().all())
