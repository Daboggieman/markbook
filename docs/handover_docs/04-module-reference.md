# Module reference

The module list, their owned tables, their service-layer public interface, and the cross-module
calls each makes. Source of record for module purpose: spec §3 and
[`../build_docs/01-architecture-and-stack.md`](../build_docs/01-architecture-and-stack.md).

## Module overview

| Module | Owns | Depends on |
| --- | --- | --- |
| `platform` | config, db session, redis, jobs, outbox, logging, errors, pagination | nothing |
| `audit` | `audit_events` | nothing |
| `identity` | `users`, `sessions`, `devices` | `platform`, `audit` |
| `access` | `roles`, `permissions`, `role_permissions`, `user_roles` | `platform`, `audit` |
| `people` | `students`, `guardians`, `student_guardians` | `platform`, `audit` |
| `academic` | `academic_sessions`, `terms`, `educational_levels`, `classes`, `sections`, `subjects`, `class_subjects`, `enrolments`, `subject_enrolments`, `teacher_assignments`, `promotion_records` | `platform`, `audit`, `people` (read) |
| `assessment` | `assessment_templates`, `assessment_template_versions`, `assessments`, `scores`, `score_changes` | `platform`, `audit`, `academic` (models), `people` (models, read) |
| `grading` | `grading_schemes`, `result_processing_runs`, `processed_results` | `platform`, `audit`, `assessment` |
| `workflow` | `workflow_definitions`, `approval_records`, `published_documents` | `platform`, `audit`, `assessment`, `grading` |
| `documents` | (storage only — PDFs live in S3) | `platform`, `audit`, `workflow` |
| `sync` | `sync_operations` | `platform`, `audit`, `identity`, `assessment` |

## Key service interfaces (Phase 1+)

*To be populated as each module is built. This file is the living reference; it is written as
modules ship.*

### identity service

- `create_user(...)` → `User`
- `authenticate(email, password)` → `(User, AccessToken, RefreshToken)`
- `refresh_access_token(refresh_token)` → `(AccessToken, RefreshToken)`  # rotates old
- `revoke_session(session_id, actor_id)`
- `register_sync_device(*, user_id, school_id, label, platform)` → `(Device, key_hex)`  # Phase 7 §11.1 — the per-device key is returned ONCE
- `get_active_device(*, user_id, school_id, device_id)` → `Device | None`  # §11.3 step 2: active + owned; touches last_seen
- `list_devices(*, user_id, school_id)` → list[`Device`]
- `revoke_device(*, user_id, school_id, device_id)` → bool
- `verify_mfa(...)`  # first success flips `mfa_enabled` and commits (Phase 6 fix)

### access service

- `authorize(actor, permission, resource)` → `Decision`  # the one function used everywhere
- `get_effective_permissions(actor)` → list[`Permission`]
- `scope_filter(actor, permission)` → `SQLExpression`  # for list queries
- `grant_role(user_id, role_id, granted_by)`
- `revoke_role(user_id, role_id)`

### assessment service (Phase 3)

- `create_template(school_id, data, actor)` → (`AssessmentTemplate`, draft v1)
- `create_template_version(school_id, template_id, data)` → `AssessmentTemplateVersion`  # editing creates a NEW version
- `activate_template_version(school_id, version_id)` → `AssessmentTemplateVersion`  # retires the previous active
- `create_assessment(school_id, data)` → `Assessment`  # requires an active template version
- `list_assessments(school_id, *, scope, actor, ...)` → list[`Assessment`]  # assigned scope → teacher assignments filter
- `get_sheet(school_id, assessment_id)` → `ScoreSheetResponse`  # roster + entered cells
- `batch_upsert_scores(school_id, assessment_id, rows, actor, *, scope, source, reason)` → list[`Score`]  # all-or-nothing; per-cell `base_version`; stale → 409 (422 when validation also failed)
- `apply_import(school_id, assessment_id, csv_text, actor)` → dict  # row-level partial success; runs in the worker job `assessment.jobs::import_scores`
- `enqueue_import(school_id, assessment_id, csv_text, actor, *, scope)` → `Job`  # scope checked at enqueue time
- `get_score_history(school_id, score_id)` → list[`ScoreChange`]
- `get_job(school_id, job_id)` → `Job`
- `get_score_cell(school_id, *, assessment_id, subject_enrolment_id, component_key)` → `ScoreCell | None`  # Phase 7 seam: the conflict view's server side
- `list_assigned_editable(actor)` → list[`Assessment`]  # Phase 7 seam: the offline cache's scope

Read edges: `assessment.repository` joins `academic.models` (Enrolment, ClassSubject,
SubjectEnrolment, Term, TeacherAssignment) and `people.models` (Student) for the score-sheet
roster — models only, never another module's repository (the Phase 2 precedent).

### grading service (Phase 4)

- `create_scheme(school_id, data, actor)` → `GradingScheme`  # new name → draft v1; same name → the NEXT version (editing never rewrites, spec §9.4)
- `list_schemes(school_id)` → list[`GradingScheme`] / `get_scheme(school_id, scheme_id)` → `GradingScheme`
- `activate_scheme(school_id, scheme_id, actor)` → `GradingScheme`  # draft → active, retires the previous active of the same name; retired can't reactivate (409)
- `enqueue_process(school_id, assessment_id, scheme_id, actor)` → (`Job`, `ResultProcessingRun`)  # scheme version must be active; run pins scheme version + the assessment's template version
- `apply_run(school_id, run_id, actor)` → dict  # the deterministic core — worker-side only (`grading.jobs::process_results`); idempotent on already-settled runs
- `list_runs(school_id, assessment_id)` → list[`ResultProcessingRun`]  # run history, newest first
- `get_results(school_id, assessment_id)` → (`ResultProcessingRun`, list[(`ProcessedResult`, `student_name`)])  # the latest SUCCEEDED run in report-card order; 404 before any

The pure engine (`grading/engine/`, mypy-strict, fenced by the `engine-is-pure` import-linter
contract): `compute(student_scores, template, scheme)` → `ComputedResult` (one student);
`rank(results, scheme)` → list[`RankedResult`] (dense/competition); `build_scheme` /
`validate_scheme` (contiguous integer bands 0..100 — the single authority on scheme validity);
`input_hash(scores)` → 64-hex SHA-256 over the canonical score serialization (spec §9.4).

*Cross-module call note:* `grading.service` consumes `AssessmentService.get_sheet()` — a
service-interface edge (legal under `no-cross-repository`), so there is one definition of
"what is on the sheet" with two consumers. `grading.repository` joins `academic.models`
(SubjectEnrolment, Enrolment) and `people.models` (Student) for display names — models only,
never another module's repository. `missing_policy=block` fails the WHOLE run (blocked
students listed in the run's `error`); a student with every component excluded is stored
with NULL total/grade/position and the `no_scoreable_components` flag.

### workflow service

- `submit(assessment_id, actor)` → `ApprovalRecord`
- `start_review(assessment_id, actor)` → `ApprovalRecord`
- `return_for_editing(assessment_id, reason, actor)` → `ApprovalRecord`
- `approve(assessment_id, actor)` → `ApprovalRecord`
- `lock(assessment_id, actor)` → `ApprovalRecord`
- `publish(assessment_id, actor)` → `PublishedDocument`
- `correct(assessment_id, reason, actor)` → `PublishedDocument`

*Cross-module call note:* `workflow.publish` / `correct` do NOT call documents directly —
they insert a `documents.report_cards` jobs row and outbox events (`results.published` /
`results.corrected`); `platform.outbox.dispatch_outbox_batch` (run by the worker) relays the
events to arq, and the worker's documents job performs the render. Phase 6 built the
dispatcher after the E2E walk found jobs stranded queued forever.

### documents service (Phase 5)

- `create_report_card_job(school_id, assessment_id, actor)` → `Job`  # §16: report cards are job-generated, never inline
- `create_transcript_job(school_id, enrolment_id, actor)` → `Job`
- `generate_report_cards(...)` / `generate_transcript(...)`  # the deterministic render core — worker-side only, versioned via `_version_and_store` (pg_advisory_xact_lock per stream, Phase 6 fix)
- `list_for_assessment(school_id, assessment_id)` → list of document metadata  # latest per (student, kind, version)

Storage: `documents/storage.py` — S3 in prod; LocalStorage (`MARKBOOK_STORAGE_BACKEND=fs`,
writes `apps/api/data/storage/`) in dev since MinIO is undistributable (2025). The API
serves files through a presigned-equivalent auth'd route, never a public path.

### sync service (Phase 7, spec §11)

- `register_device(*, actor, label, platform)` → `DeviceRegisterResponse`  # the device key is returned exactly once
- `push(*, actor, device_id, ops)` → `SyncPushResponse`  # §11.3: per-op outcome (`applied` / `conflict` / `rejected` / `duplicate`); each op runs in a savepoint, its ledger row written OUTSIDE it; results persist in `sync_operations` so retries replay identically
- `bootstrap(*, actor)` → `BootstrapResponse`  # the assigned-editable scope (§11.1: the cache is minimal by construction)
- `pull(*, actor, since)` → `PullResponse`  # `(updated_at, id)` cursor, `Z`-suffixed (a `+00:00` in a query string decodes as a space and breaks the round-trip)

Auth: push requires an active device (`x-device-id` header) whose owner matches the actor —
a revoked device gets `DEVICE_REVOKED` and the client wipes its store (§11.1 step 4). Pull
and bootstrap take NO device header: scope = the actor's own assigned-editable scope. The
client engine lives in `apps/web/src/sync/` (storage- and network-agnostic seams; SQLite
adapter for Tauri, MemoryStore for tests — ADR 006 records the at-rest encryption gap).