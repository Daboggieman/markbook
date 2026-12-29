"""Assessment repository — templates, assessments, scores, ledger (Phase 3).

Primitives only; transactions are composed in `assessment.service`. Every
query carries an explicit school_id predicate; RLS on each table is the
second layer behind it (docs/handover_docs/02-api-conventions.md).

Academic/people read edges: `list_sheet_rows` joins Enrolment/ClassSubject
(app.academic.models) and Student (app.people.models) to build the score-sheet
roster. Models only, never another module's repository — the same precedent
people.repository set with its academic read edge in Phase 2. The sheet must
show names, and academic owns enrolments, so the join lives here rather than
duplicating a roster service method.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.academic.models import ClassSubject, Enrolment, SubjectEnrolment, TeacherAssignment, Term
from app.assessment.models import (
    Assessment,
    AssessmentTemplate,
    AssessmentTemplateVersion,
    Score,
    ScoreChange,
)
from app.grading.models import ResultProcessingRun
from app.people.models import Student
from app.platform.pagination import Cursor, page_window


class AssessmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    # ---- templates & versions ------------------------------------------------

    async def create_template(self, template: AssessmentTemplate) -> AssessmentTemplate:
        self._s.add(template)
        await self._s.flush()
        return template

    async def get_template(self, school_id: UUID, template_id: UUID) -> AssessmentTemplate | None:
        result = await self._s.execute(
            select(AssessmentTemplate).where(
                AssessmentTemplate.school_id == school_id,
                AssessmentTemplate.id == template_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_templates(self, school_id: UUID) -> list[AssessmentTemplate]:
        result = await self._s.execute(
            select(AssessmentTemplate)
            .where(AssessmentTemplate.school_id == school_id)
            .order_by(AssessmentTemplate.name)
        )
        return list(result.scalars().all())

    async def create_version(self, version: AssessmentTemplateVersion) -> AssessmentTemplateVersion:
        """Flush may raise IntegrityError on the (school, template, version_no)
        UNIQUE — the service maps it to CONFLICT."""
        self._s.add(version)
        await self._s.flush()
        return version

    async def get_version(
        self, school_id: UUID, version_id: UUID
    ) -> AssessmentTemplateVersion | None:
        result = await self._s.execute(
            select(AssessmentTemplateVersion).where(
                AssessmentTemplateVersion.school_id == school_id,
                AssessmentTemplateVersion.id == version_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_versions(
        self, school_id: UUID, template_id: UUID
    ) -> list[AssessmentTemplateVersion]:
        result = await self._s.execute(
            select(AssessmentTemplateVersion)
            .where(
                AssessmentTemplateVersion.school_id == school_id,
                AssessmentTemplateVersion.template_id == template_id,
            )
            .order_by(AssessmentTemplateVersion.version_no)
        )
        return list(result.scalars().all())

    async def get_active_version(
        self, school_id: UUID, template_id: UUID
    ) -> AssessmentTemplateVersion | None:
        result = await self._s.execute(
            select(AssessmentTemplateVersion).where(
                AssessmentTemplateVersion.school_id == school_id,
                AssessmentTemplateVersion.template_id == template_id,
                AssessmentTemplateVersion.status == "active",
            )
        )
        return result.scalar_one_or_none()

    async def set_version_status(self, version: AssessmentTemplateVersion, status: str) -> None:
        version.status = status
        await self._s.flush()

    # ---- assessments -----------------------------------------------------------

    async def create_assessment(self, assessment: Assessment) -> Assessment:
        """Flush may raise IntegrityError on the natural-key UNIQUE
        (school, term, class, subject, section) — the service maps it."""
        self._s.add(assessment)
        await self._s.flush()
        return assessment

    async def get_assessment(self, school_id: UUID, assessment_id: UUID) -> Assessment | None:
        result = await self._s.execute(
            select(Assessment).where(
                Assessment.school_id == school_id, Assessment.id == assessment_id
            )
        )
        return result.scalar_one_or_none()

    async def lock_assessment_for_scores(
        self, school_id: UUID, assessment_id: UUID
    ) -> Assessment | None:
        """SELECT ... FOR UPDATE on the assessment row — the score-write
        serialization point (spec §6.4, mirror of workflow's transition lock).

        A score write and a state transition race at the editable-state check:
        without a lock, a write validated against `draft` can commit AFTER a
        concurrent submit, landing a score in a submitted assessment ("edits
        blocked after submit" violated). Locking the assessment row queues the
        write behind the transition; the re-read then sees the new state and
        answers INVALID_STATE_TRANSITION. It also serialises the per-cell
        base_version re-check, closing the blind read→blind update lost-update
        race on the same cell.
        """
        result = await self._s.execute(
            select(Assessment)
            .where(Assessment.school_id == school_id, Assessment.id == assessment_id)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    # ---- G2 guarded delete -----------------------------------------------------
    # An assessment is deleted only when NOTHING historical references it:
    # any score, any workflow approval record, any published document or any
    # result-processing run refuses the delete (spec "history is not writable").
    # The approval/document counts are raw SQL on purpose: pulling the
    # workflow ORM models in here would make app.grading reach app.workflow
    # through this repository (layered-contract violation) — the same reason
    # academic's delete guards count with text().

    async def count_assessment_attachments(self, school_id: UUID, assessment_id: UUID) -> int:
        score_n = await self._s.execute(
            select(func.count())
            .select_from(Score)
            .where(Score.school_id == school_id, Score.assessment_id == assessment_id)
        )
        approval_n = await self._s.execute(
            text("SELECT count(*) FROM approval_records "
                 "WHERE school_id = :sid AND assessment_id = :aid"),
            {"sid": school_id, "aid": assessment_id},
        )
        doc_n = await self._s.execute(
            text("SELECT count(*) FROM published_documents "
                 "WHERE school_id = :sid AND assessment_id = :aid"),
            {"sid": school_id, "aid": assessment_id},
        )
        run_n = await self._s.execute(
            select(func.count())
            .select_from(ResultProcessingRun)
            .where(
                ResultProcessingRun.school_id == school_id,
                ResultProcessingRun.assessment_id == assessment_id,
            )
        )
        return (
            int(score_n.scalar_one())
            + int(approval_n.scalar_one())
            + int(doc_n.scalar_one())
            + int(run_n.scalar_one())
        )

    async def delete_assessment(self, assessment: Assessment) -> None:
        await self._s.delete(assessment)
        await self._s.flush()

    async def get_assessment_by_natural_key(
        self,
        school_id: UUID,
        *,
        term_id: UUID,
        class_id: UUID,
        subject_id: UUID,
        section_id: UUID | None,
    ) -> Assessment | None:
        stmt = select(Assessment).where(
            Assessment.school_id == school_id,
            Assessment.term_id == term_id,
            Assessment.class_id == class_id,
            Assessment.subject_id == subject_id,
        )
        if section_id is None:
            stmt = stmt.where(Assessment.section_id.is_(None))
        else:
            stmt = stmt.where(Assessment.section_id == section_id)
        result = await self._s.execute(stmt)
        return result.scalar_one_or_none()

    async def list_assessments(
        self,
        school_id: UUID,
        *,
        session_id: UUID | None = None,
        term_id: UUID | None = None,
        class_id: UUID | None = None,
        subject_id: UUID | None = None,
        workflow_state: str | None = None,
        teacher_user_id: UUID | None = None,
        page_size: int = 50,
        cursor: Cursor | None = None,
        backward: bool = False,
    ) -> tuple[list[Assessment], int, int, str | None, str | None]:
        """Assessments for the school, newest first, keyset-paginated.

        Returns (page_rows, total_for_filter, returned, next_cursor,
        prev_cursor). `session_id` (year group) narrows by the assessment's
        term's session. `teacher_user_id` narrows to the `assigned` scope
        (spec §7.2): the assessment's (term→session, class, section, subject)
        must be covered by one of the teacher's assignments — a NULL
        assignment section/subject means "any section/subject", mirroring
        people.repository's filter.
        """
        stmt = select(Assessment).where(Assessment.school_id == school_id)
        if session_id is not None:
            stmt = stmt.join(Term, Term.id == Assessment.term_id).where(
                Term.session_id == session_id
            )
        if term_id is not None:
            stmt = stmt.where(Assessment.term_id == term_id)
        if class_id is not None:
            stmt = stmt.where(Assessment.class_id == class_id)
        if subject_id is not None:
            stmt = stmt.where(Assessment.subject_id == subject_id)
        if workflow_state is not None:
            stmt = stmt.where(Assessment.workflow_state == workflow_state)
        if teacher_user_id is not None:
            stmt = stmt.where(
                select(TeacherAssignment.id)
                .join(Term, Term.id == Assessment.term_id)
                .where(
                    TeacherAssignment.teacher_user_id == teacher_user_id,
                    TeacherAssignment.session_id == Term.session_id,
                    TeacherAssignment.school_id == school_id,
                    TeacherAssignment.class_id == Assessment.class_id,
                    TeacherAssignment.section_id.is_(None)
                    | (TeacherAssignment.section_id == Assessment.section_id),
                    TeacherAssignment.subject_id.is_(None)
                    | (TeacherAssignment.subject_id == Assessment.subject_id),
                )
                .exists()
            )
        stmt = stmt.order_by(Assessment.created_at.desc(), Assessment.id)
        return await page_window(
            self._s,
            stmt,
            sort_col=Assessment.created_at,
            pk_col=Assessment.id,
            sort_value_of=lambda a: a.created_at.isoformat(),
            sort_value_cast=lambda s: datetime.fromisoformat(s),
            page_size=page_size,
            cursor=cursor,
            backward=backward,
            descending=True,
        )

    # ---- scores & ledger ---------------------------------------------------------

    async def get_score(self, school_id: UUID, score_id: UUID) -> Score | None:
        result = await self._s.execute(
            select(Score).where(Score.school_id == school_id, Score.id == score_id)
        )
        return result.scalar_one_or_none()

    async def get_score_for_cell(
        self,
        school_id: UUID,
        *,
        assessment_id: UUID,
        subject_enrolment_id: UUID,
        component_key: str,
    ) -> Score | None:
        result = await self._s.execute(
            select(Score).where(
                Score.school_id == school_id,
                Score.assessment_id == assessment_id,
                Score.subject_enrolment_id == subject_enrolment_id,
                Score.component_key == component_key,
            )
        )
        return result.scalar_one_or_none()

    async def list_scores(self, school_id: UUID, assessment_id: UUID) -> list[Score]:
        result = await self._s.execute(
            select(Score)
            .where(Score.school_id == school_id, Score.assessment_id == assessment_id)
            .order_by(Score.subject_enrolment_id, Score.component_key)
        )
        return list(result.scalars().all())

    async def add_score(self, score: Score) -> Score:
        self._s.add(score)
        await self._s.flush()
        return score

    async def add_score_change(self, change: ScoreChange) -> ScoreChange:
        self._s.add(change)
        await self._s.flush()
        return change

    async def list_score_changes(self, school_id: UUID, score_id: UUID) -> list[ScoreChange]:
        result = await self._s.execute(
            select(ScoreChange)
            .where(ScoreChange.school_id == school_id, ScoreChange.score_id == score_id)
            .order_by(ScoreChange.changed_at, ScoreChange.id)
        )
        return list(result.scalars().all())

    # ---- score-sheet roster (academic/people read edge) ----------------------------

    async def list_sheet_rows(
        self,
        school_id: UUID,
        *,
        session_id: UUID,
        class_id: UUID,
        section_id: UUID | None,
        subject_id: UUID,
    ) -> list[tuple[UUID, UUID, str, str, str | None]]:
        """The roster the score sheet is drawn from: one row per live
        subject enrolment, (subject_enrolment_id, student_id, first_name,
        last_name, admission_no), name-ordered. admission_no is nullable in
        the students table, so it comes back as str | None.

        An assessment without a section covers every live enrolment in the
        class; a sectioned one covers only that section's enrolments.
        """
        stmt = (
            select(
                SubjectEnrolment.id,
                Enrolment.student_id,
                Student.first_name,
                Student.last_name,
                Student.admission_no,
            )
            .join(Enrolment, Enrolment.id == SubjectEnrolment.enrolment_id)
            .join(ClassSubject, ClassSubject.id == SubjectEnrolment.class_subject_id)
            .join(Student, Student.id == Enrolment.student_id)
            .where(
                SubjectEnrolment.school_id == school_id,
                Enrolment.session_id == session_id,
                Enrolment.class_id == class_id,
                Enrolment.status == "enrolled",
                ClassSubject.class_id == class_id,
                ClassSubject.subject_id == subject_id,
            )
            .order_by(Student.last_name, Student.first_name, Student.id)
        )
        if section_id is not None:
            stmt = stmt.where(Enrolment.section_id == section_id)
        result = await self._s.execute(stmt)
        return [(row[0], row[1], row[2], row[3], row[4]) for row in result.all()]
