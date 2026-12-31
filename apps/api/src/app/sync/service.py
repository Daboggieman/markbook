"""Sync service — the offline push/pull protocol (Phase 7, spec §11).

Owns the §11.3 per-op pipeline. Other modules are called through their
service interfaces only: identity (devices), assessment (the score apply,
the scope check, and the conflict read).

Per-op result statuses (§11.3), persisted in sync_operations so retries
return identical responses:
  applied   — the op mutated the score (new_version returned)
  conflict  — the server score's version ≠ base_version; never overwritten
              (server value + version returned for the §11.4 view)
  rejected  — validation / state / permission failure (detail returned)
  duplicate — idempotency_key seen before; the stored result replayed

Savepoint discipline: the op's apply runs inside a SAVEPOINT (begin_nested);
its ledger row is written OUTSIDE the savepoint, in the outer transaction —
otherwise a rollback would erase the very record of the failure. One op's
failure rolls back that op alone; the batch continues.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.access.service import Actor
from app.assessment.schemas import ScoreRowInput
from app.assessment.service import AssessmentService
from app.identity.service import IdentityService
from app.platform.errors import VERSION_CONFLICT, ProblemError
from app.platform.metrics import metrics
from app.sync import schemas
from app.sync.models import SYNC_OP_TYPES, SyncOperation
from app.sync.repository import SyncRepository


def _parse_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """(updated_at, id) cursor from "<ISO>|<id>"; anything unparseable (an
    empty string, an epoch marker) means "from the beginning" — epoch-0 UTC
    sorts before every real timestamp, the nil UUID before every uuid7."""
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    nil = uuid.UUID(int=0)
    if "|" in cursor:
        at_part, id_part = cursor.split("|", 1)
        try:
            return datetime.fromisoformat(at_part.replace("Z", "+00:00")), uuid.UUID(id_part)
        except ValueError:
            return epoch, nil
    try:
        return datetime.fromisoformat(cursor.replace("Z", "+00:00")), nil
    except ValueError:
        return epoch, nil


class SyncService:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session
        self._repo = SyncRepository(session)

    # ---- push (§11.3) ---------------------------------------------------------

    async def push(
        self,
        *,
        actor: Actor,
        device_id: uuid.UUID | None,
        ops: list[schemas.SyncOpIn],
    ) -> list[schemas.SyncOpResult]:
        """An ordered batch; each op settles independently (§11.3)."""
        return [await self._push_one(actor, device_id, op) for op in ops]

    async def _push_one(
        self, actor: Actor, device_id: uuid.UUID | None, op: schemas.SyncOpIn
    ) -> schemas.SyncOpResult:
        # 1. Duplicate check FIRST (§11.3 step 1): the stored result replays —
        # no re-apply, no state change, identical response.
        existing = await self._repo.get_by_idempotency_key(op.idempotency_key)
        if existing is not None:
            stored = existing.result or {}
            return schemas.SyncOpResult(
                idempotency_key=op.idempotency_key,
                status="duplicate",
                new_version=stored.get("new_version"),
                server_value=stored.get("server_value"),
                server_version=stored.get("server_version"),
                detail=stored.get("detail"),
            )

        if op.op_type not in SYNC_OP_TYPES:
            return await self._settle(
                actor, device_id, op, "rejected", {"detail": f"Unknown op_type: {op.op_type}"}
            )

        # 2. Device check (§11.3 step 2): active + belongs to the user. A
        # revoked or foreign device answers DEVICE_REVOKED — the client wipes
        # its local data on this response (§11.1 step 4).
        if device_id is None:
            return await self._settle(
                actor,
                device_id,
                op,
                "rejected",
                {"detail": "A registered device is required for sync", "http_status": 403},
            )
        device = await IdentityService(self._s).get_active_device(
            user_id=actor.user_id, school_id=actor.school_id, device_id=device_id
        )
        if device is None:
            return await self._settle(
                actor,
                device_id,
                op,
                "rejected",
                {"detail": "DEVICE_REVOKED", "http_status": 403},
            )

        status, result_payload = await self._apply_op(actor, op)
        return await self._settle(actor, device_id, op, status, result_payload)

    async def _apply_op(self, actor: Actor, op: schemas.SyncOpIn) -> tuple[str, dict[str, Any]]:
        """Steps 3–7 (§11.3): re-authorise (scores.enter, assigned scope),
        state check, validate against the pinned template, version check,
        apply — one op is one batch of one, so the assessment service's
        all-or-nothing batch IS the per-op unit, wrapped in a savepoint."""
        # The op's value arrives as a string and stays exact through coercion
        # (spec rule 6) — but a malformed string must settle THIS op as
        # `rejected`, never escape as a 500 that kills the whole batch
        # (§11.3 per-op contract).
        try:
            value = Decimal(op.value) if op.value not in (None, "") else None
        except (InvalidOperation, ValueError):
            return "rejected", {"detail": "value is not a decimal", "http_status": 422}
        row = ScoreRowInput(
            subject_enrolment_id=op.subject_enrolment_id,
            component_key=op.component_key,
            status=op.status,  # type: ignore[arg-type]
            value=value,
        )
        try:
            async with self._s.begin_nested():
                applied = await AssessmentService(self._s).batch_upsert_scores(
                    actor.school_id,
                    op.assessment_id,
                    [row],
                    actor,
                    scope="assigned",
                    source="desktop_sync",
                    reason=op.reason,
                )
        except ProblemError as exc:
            if exc.code == VERSION_CONFLICT:
                return await self._conflict_outcome(actor, op, exc)
            detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
            return "rejected", {"detail": detail, "http_status": exc.status}
        return "applied", {"new_version": applied[0].version if applied else None}

    async def _conflict_outcome(
        self, actor: Actor, op: schemas.SyncOpIn, exc: ProblemError
    ) -> tuple[str, dict[str, Any]]:
        """§11.3 step 6 + §11.4: never overwrite — return the server's current
        value and version so the client can show both sides."""
        metrics.record_sync_conflict()
        cell = await AssessmentService(self._s).get_score_cell(
            actor.school_id,
            assessment_id=op.assessment_id,
            subject_enrolment_id=op.subject_enrolment_id,
            component_key=op.component_key,
        )
        server_value = str(cell.value) if cell is not None and cell.value is not None else None
        server_version = cell.version if cell is not None else None
        detail = exc.detail if isinstance(exc.detail, str) else "Score version conflict"
        return "conflict", {
            "server_value": server_value,
            "server_version": server_version,
            "detail": detail,
        }

    async def _settle(
        self,
        actor: Actor,
        device_id: uuid.UUID | None,
        op: schemas.SyncOpIn,
        status: str,
        result_payload: dict[str, Any],
    ) -> schemas.SyncOpResult:
        """Persist the ledger row (the dedupe record) in the OUTER
        transaction — it survives any savepoint rollback above."""
        op_row = SyncOperation(
            school_id=actor.school_id,
            device_id=device_id,
            user_id=actor.user_id,
            idempotency_key=op.idempotency_key,
            op_type=op.op_type,
            payload={
                "assessment_id": str(op.assessment_id),
                "subject_enrolment_id": str(op.subject_enrolment_id),
                "component_key": op.component_key,
                "status": op.status,
                "value": op.value,
                "base_version": op.base_version,
                "client_time": op.client_time.isoformat() if op.client_time else None,
            },
            base_version=op.base_version,
            status=status,
            result=result_payload,
            processed_at=datetime.now(UTC),
        )
        await self._repo.add(op_row)
        return schemas.SyncOpResult(
            idempotency_key=op.idempotency_key,
            status=status,
            new_version=result_payload.get("new_version"),
            server_value=result_payload.get("server_value"),
            server_version=result_payload.get("server_version"),
            detail=result_payload.get("detail"),
        )

    # ---- device lifecycle (§11.1) ---------------------------------------------

    async def register_device(
        self, *, actor: Actor, label: str | None, platform: str | None
    ) -> schemas.DeviceRegisterResponse:
        device, key_hex = await IdentityService(self._s).register_sync_device(
            user_id=actor.user_id, school_id=actor.school_id, label=label, platform=platform
        )
        return schemas.DeviceRegisterResponse(
            device_id=device.id,
            device_key=key_hex,
            registered_at=device.registered_at,
        )

    # ---- bootstrap (§11.1 step 2) ----------------------------------------------

    async def bootstrap(
        self, *, actor: Actor, device_id: uuid.UUID | None
    ) -> schemas.BootstrapResponse:
        """The minimum data for the user's scope: ASSIGNED assessments in
        EDITABLE states, their rosters, template definitions, and current
        score rows with versions (spec §11.1 step 2). Offline is limited to
        entering CA scores (§11) — nothing else is cached."""

        assessments_service = AssessmentService(self._s)
        assigned = await assessments_service.list_assigned_editable(actor)
        out: list[schemas.BootstrapAssessment] = []
        for assessment in assigned:
            sheet = await assessments_service.get_sheet(actor.school_id, assessment.id)
            out.append(self._sheet_to_bootstrap(assessment, sheet))
        return schemas.BootstrapResponse(device_id=device_id, assessments=out)

    def _sheet_to_bootstrap(self, assessment: Any, sheet: Any) -> schemas.BootstrapAssessment:
        """The sheet response already carries everything §11.1 lists — the
        roster (subject enrolments), the template's component definitions,
        and the current scores with versions. Map, don't re-query; the
        class/subject ids come from the assessment row."""
        rows = [
            schemas.BootstrapRow(
                subject_enrolment_id=row.subject_enrolment_id,
                student_id=row.student_id,
                student_name=row.student_name,
                admission_no=row.admission_no,
                scores={
                    key: schemas.BootstrapScore(
                        component_key=key,
                        status=cell.status,
                        value=str(cell.value) if cell.value is not None else None,
                        version=cell.version,
                    )
                    for key, cell in row.scores.items()
                },
            )
            for row in sheet.rows
        ]
        return schemas.BootstrapAssessment(
            assessment_id=sheet.assessment_id,
            class_id=assessment.class_id,
            subject_id=assessment.subject_id,
            workflow_state=sheet.workflow_state,
            template_version_id=assessment.template_version_id,
            template_definition={"components": [c.model_dump() for c in sheet.components]},
            rows=rows,
        )

    # ---- pull (§11.5) ------------------------------------------------------------

    async def pull(self, *, actor: Actor, since: str) -> schemas.PullResponse:
        """Changed score rows within scope since the (updated_at, id) cursor.

        Tombstones: assignments have no tombstone ledger at launch — the
        response carries the CURRENT assigned assessment set, and the client
        drops cached data for anything absent from it (the same guarantee the
        tombstones would give, via reconciliation)."""
        assessments_service = AssessmentService(self._s)
        assigned = await assessments_service.list_assigned_editable(actor)
        assessment_ids = [a.id for a in assigned]

        # cursor format: "<ISO updated_at>|<score id>"; a bare ISO or epoch-0
        # means "everything in scope"
        since_updated_at, since_id = _parse_cursor(since)
        scores = await self._repo.scores_changed_since_cursor(
            actor.school_id,
            since_updated_at,
            since_id,
            assessment_ids=assessment_ids,
        )
        # 'Z', not '+00:00': a '+' in a query string decodes as a SPACE and
        # the round-tripped cursor would fail to parse back into a timestamp.
        cursor = (
            f"{scores[-1].updated_at.isoformat().replace('+00:00', 'Z')}|{scores[-1].id}"
            if scores
            else since
        )
        return schemas.PullResponse(
            since=since,
            cursor=cursor,
            scores=[
                schemas.PullScore(
                    assessment_id=s.assessment_id,
                    subject_enrolment_id=s.subject_enrolment_id,
                    component_key=s.component_key,
                    status=s.status,
                    value=str(s.value) if s.value is not None else None,
                    version=s.version,
                    updated_at=s.updated_at,
                )
                for s in scores
            ],
            tombstones=[],
        )
