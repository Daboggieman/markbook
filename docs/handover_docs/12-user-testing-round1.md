# User-testing round 1 — issues + new decisions (owner feedback)

> Recorded verbatim from the owner (Daboggieman), 2026-12-22, during user testing
> of the branch `app-pin` build (search + pagination + green/cream theme already
> landed from `11-ux-search-pagination.md`). This document is the source of truth
> for the work below. Resolve each item with best practices and due process;
> interview the owner where the desired behaviour is genuinely ambiguous instead
> of assuming. Mark each item done with a date once build + verification is
> complete.

## ACADEMIC PAGE

1. **Levels must be user-creatable.** Levels are currently seeded (Nursery,
   Primary, JSS, SS). The user should be able to create levels as they wish.
2. **Date format is wrong globally.** Dates render `mm/dd/yyyy`; they must be
   `dd/mm/yyyy` everywhere.
3. **"ordinal" is opaque.** In levels and classes the column is called
   "ordinal". Users don't understand it. If it matters (display ordering), use a
   plainer word so users understand it.
4. **New subjects aren't in the "subject taught in this class" picker.**
   After adding a subject in "Subjects", the newly added subject does not appear
   in the "subject taught in this class" dropdown until a full page refresh.
   Rename this screen/block to **"Class subjects"**.
5. **Class subjects need a "sections of selected class" selector.**
   Sections A and B of the same class may not offer the same subjects, so the
   Class-subjects picker must let the user pick a section of the selected class
   first (i.e. the subject list is scoped by class + section).

## STUDENT PAGE

1. **Date format again** — same `dd/mm/yyyy` fix.
2. **Unarchive students.** An archived student must be un-archivable.
3. **"Enroll student" modal.** Enrolling should happen in a proper modal that
   allows:
   - uploading a student image / passport, and
   - uploading other student documents, max **20** documents, each **PDF or
     image**, and
   - a **description field per document** saying what kind of document it is
     (result slip, birth certificate, testimonial, receipts…).
4. **Student detail page.**
   - Clicking a student's name in "All students" opens a detail page with all
     available details of that student.
   - The detail page is only accessible to users who have been granted the
     permission.
   - It shows the student's details plus buttons leading to uploaded material:
     school payment receipts, uploaded documents, results, certificates, etc.

## ASSESSMENT PAGE

1. **Term / Section dropdowns empty after selecting a session.** Terms are
   inputted on the Academic page, but after selecting an academic session in
   "Create assessment", the "Term" and "Section" dropdowns offer nothing to
   select. (Class options are still seeded.) — This is a live bug: the create
   form's own session/class selections must drive the term/section reference
   data.

## USER PAGE

1. **No roles to assign after creating a user.** The post-cleanup DB only has
   the Super Admin role, so a newly created user has nothing to assign, and the
   Super Admin currently cannot meaningfully grant capabilities such as:
   student creation, session creation, enrolling students, viewing student
   details, creating users, registering devices, etc. The role/permission model
   is "poorly detailed and doesn't work as it should". Needs a working role
   model the Super Admin can actually use. — INTERVIEW: staffing/role model to
   build (preset roles vs fully custom, plus which capability permissions must
   exist).

## DEVICE PAGE

1. **Device-gated access to Markbook.** A means to make the system accessible
   only from registered/approved devices, to enhance security. — INTERVIEW:
   enforcement model (approve-first-time vs registered-devices-only vs
   warn-but-allow) and how a new device becomes approved without locking the
   owner out.

## Process notes

- Save-and-reconfirm this file as changes land (owner runs all git ops).
- Use the installed rederive to lock already-working behaviour before touching
  it, so the clean steps don't silently change.
- Ambiguities are resolved by interviewing the owner first — never assumed.

## Owner decisions (interviewed 2026-12-22)

| Decision | Owner's choice |
|---|---|
| Roles model | **Preset roles + custom** — ship ready-made roles (Administrator, Teacher, Registrar/Bursar, Examiner/Reviewer…), each bundling the right capabilities, PLUS custom role creation and per-user fine-tuning. |
| Device gating | **Registered devices only** — only devices in the registered/devices list may sign in; any other device is rejected at login. Subsequent approval via Devices. |
| Levels | **Free create/edit/delete** — levels are ordinary admin-managed records; the seeded Nursery/Primary/JSS/SS can be renamed or deleted too. |
| "Ordinal" | **Relabel to "Order"** — column shows "Order" with helper "lower numbers appear first". |

## Status

| # | Area | Item | Status |
|---|---|---|---|
| A1 | Academic | Levels free CRUD | ☑ 2026-12-22 |
| A2 | Global | Dates dd/mm/yyyy everywhere | ☑ 2026-12-22 |
| A3 | Academic | "ordinal" → "Order" + helper | ☑ 2026-12-22 |
| A4 | Academic | "Class subjects" rename + subject-picker refresh | ☑ 2026-12-22 |
| A5 | Academic | Class subjects scoped by section of selected class | ☑ 2026-12-22 |
| S1 | Student | dd/mm/yyyy (shared with A2) | ☑ 2026-12-22 |
| S2 | Student | Unarchive students | ☑ 2026-12-23 |
| S3 | Student | "Enroll student" modal — passport image + ≤20 documents (PDF/image) with per-document description | ☑ 2026-12-23 |
| S4 | Student | Student detail page (permission-gated) with detail + links to documents | ☑ 2026-12-23 |
| AS1 | Assessment | Create-assessment Term/Section dropdowns driven by the form's own session/class | ☑ 2026-12-22 |
| U1 | User | Preset roles seeded + role assignment works + per-user fine-tuning | ☑ 2026-12-23 |
| D1 | Device | Login only from registered devices (registered-devices-only) | ☐ |

## Progress log

### 2026-12-22 — Academic + dates + create-assessment (A1–A5, S1, AS1)

Backend (`apps/api`):
- **A1** levels CRUD: `POST/PATCH/DELETE /api/v1/educational-levels` (+ `GET` existing).
  New `EducationalLevelCreate/Update` schemas; `updated_at` + `version` added to the
  table for optimistic locking; delete is refused (409) while any class references
  the level; duplicate names 409.
- **A5** class-subjects section scope: migration `0010_user_testing_round1` adds
  nullable `class_subjects.section_id`, replaces `UNIQUE (class_id, subject_id)`
  with `UNIQUE NULLS NOT DISTINCT (class_id, subject_id, section_id)` and drops/
  recreates around it (`NOT NULL DEFAULT` columns on `educational_levels` too).
  `ClassSubjectCreate/Response` carry `section_id` (`None` = whole class).
  The service enforces the overlap rule: a subject is offered to a class **once** —
  a whole-class row covers every section, so a section row for an already
  whole-class subject is 409 (and vice versa), while the same subject may be
  offered to two different sections independently. Enrolment now freezes
  `subject_enrolments` from the enrolment's section scope: whole-class rows always,
  plus the section's own rows; a sectionless student gets whole-class rows only
  (`list_class_subjects_for_section`). Semantic overlap rejection lives in the
  service (`get_class_subject` check) — a test caught that the raw constraint
  alone would have allowed the harmful whole-class + section duplicate.
- Schema regen (openapi + `packages/api-client`); DB migrated to head;
  `infra-api-1` restarted and serving the new endpoints.

Web (`apps/web`):
- **A2/S1** all date displays now go through `src/lib/date.ts` `fmtDate`/`fmtDateTime`
  (dd/mm/yyyy, dd/mm/yyyy hh:mm 24h) — Devices (registered/last seen), Reports
  (published), Students (DOB, both tables), Academic (session/term date ranges).
  Date-only strings are parsed as LOCAL calendar dates so timezones never shift a
  day. **These two functions are the first rederive-locked words in the markbook
  dictionary** (8 + 5 recorded answers; `rdv status` shows them LOCKED).
  4 unit tests.
- **A3** "Ordinal" → "Order" everywhere in academic setup + helper text "Order in the
  list — lower numbers appear first."
- **A4** "Subjects taught in this class" renamed **"Class subjects"**; the subjects
  query is hoisted to `AcademicPage` so adding a subject refills the "Class
  subjects" picker immediately (no page refresh).
- **A5** Class detail now has an "Offered to" selector (Whole class + each section);
  assigning a subject sends `section_id`; the table shows each row's scope.
- **AS1** create-assessment: `CreateAssessmentPanel` now owns its own
  `useReference(sessionId, classId)` so the Term/Section dropdowns follow the
  form's own selections (was reading the page filter's reference data). New
  regression test `src/test/AssessmentsPage.test.tsx` pins both halves.

Verification: API pytest **370/370** (365 prior + 5 new: levels CRUD ×3, section
scope ×1, enrolment section scope ×1); ruff clean; web vitest **57/57** (55 + 2
new AS1 tests); `tsc --noEmit` clean.

### 2026-12-23 — Student items (S2 unarchive, S3 documents, S4 detail page)

Backend (`apps/api`):
- **S2** unarchive: `POST /api/v1/students/{student_id}/unarchive` mirrors
  `archive` (same version check, `students.edit`-gated) — `repo.unarchive_student`
  sets `status='active'`, clears `archived_at`, bumps version. Never deletes.
- **S3** student documents: migration `0011_student_documents` adds
  `student_documents` (id, school_id, student_id FK CASCADE, kind
  `passport|document`, file_name, description, mime_type, size_bytes, checksum,
  storage_key, created_at) + RLS tenant policy + the new `students.view_details`
  permission + re-grant to every school's Super Admin role (the fixed SA role row,
  since `authorize()` has no super-admin bypass).
  Routes (multipart):
  - `POST /api/v1/students/{student_id}/documents` (upload; `students.edit`):
    `file` + `kind` + optional `description`. Service caps at **20 documents per
    student**, **1 passport**, each file ≤ 10 MB, PDF or image only
    (`application/octet-stream` fell back to the extension — browsers report
    generic uploads as octet-stream). `schools/{school}/{student}/docs/{doc}{ext}`
    append-only storage key (object stays after the row is deleted — same
    immutability convention as published docs, spec §10).
  - `GET .../documents` (list; `students.view_details`) — each item carries a
    5-minute presigned `download_url`.
  - `DELETE .../documents/{document_id}` (204; `students.edit`).
  - **S4**: `GET /api/v1/students/{id}` moved from `students.view` to
    `students.view_details`.
- `python-multipart` added to `pyproject.toml` (FastAPI needs it for Form/File);
  the dev API container was rebuilt so the mounted source can parse uploads.
- Migration ids in the `alembic_version` table are `varchar(32)`: the new
  migration's id was shortened to `0011_student_documents`.

Web (`apps/web`):
- **S2**: "Unarchive" button on archived roster rows / archived detail record
  (`students.edit`).
- **S3**: student-document panel on the detail page — kind picker (document or
  passport), file + description, upload as multipart, list with Download links,
  Delete (204 handled without unwrap), size labels.
- **S4**: `/students/:studentId` `StudentDetailPage` (permission-gated on
  `students.view_details`); roster names link there when the actor holds the
  permission.

Verification: API pytest **379/379** (370 prior + 9 new: unarchive ×3, documents
×6); ruff clean across `src/app/people/`, migration 0011, and the new tests; web
vitest **65/65** (57 prior + 8 new: StudentsPage ×3, StudentDetailPage ×5);
`tsc --noEmit` clean. Dev DB upgraded to head (`0011_student_documents`);
running API container (port 8001) rebuilt and serves the upload/list/delete
routes.

### 2026-12-23 — Roles item (U1 presets + custom roles, enrolments gate, level-delete bug)

The Phase-6 roles platform (role CRUD via API, per-user grant/revoke on the
Users screen) already existed, so U1's real gaps were: **preset roles**, a
**custom-role lifecycle** (rename, remove a permission, delete), a **fine-grained
enrolments code**, and the missing **Roles management page**.

Backend (`apps/api`), migration `0012_user_testing_round1_roles` (down
`0011_student_documents`; applied to dev DB):
- `roles.is_preset` column; `RoleResponse`/`RoleWithPermissions` now expose it.
- `enrolments.create` permission (catalogue + re-grant to every school's
  Super Admin role — `authorize()` has no super-admin bypass, so this is the
  established pattern).
- Four presets seeded into **every school that exists at migration time**, each
  with a `'school'`-scope bundle: **Administrator** (27 codes: users/roles/
  permissions/students/academic/assessments/scores/results/reports/transcripts/
  audit), **Teacher** (10), **Registrar** (10, incl. `enrolments.create`),
  **Examiner** (11). Bundles are fixed seed data, not a permission subset table.
  New schools (POST-migration) get no presets — the bundle belongs to U2 (school
  onboarding), per the status table this round.
- New routes: `PATCH /roles/{role_id}` (rename/describe; SA name protected,
  duplicate name 409), `DELETE /roles/{role_id}` (204; SA + preset protected
  422), `DELETE /roles/{role_id}/permissions/{permission_code}` (204; the
  counterpart of the existing attach route).
- `require_any(*permissions)` dependency (OR-gate); `POST /academic/enrolments`
  is now **`academic.manage` OR `enrolments.create`** so a Registrar holding only
  the dedicated code can enrol without the academic-management bundle.
- "Per-user fine-tuning" is delivered as custom roles + grants, not a separate
  `user_permissions` table — each school/role can be built and per-user
  grant/revoke already exists on the Users screen.
- **AcademicPage delete bug (the "do both"):** the web level-delete wrapped the
  DELETE in `unwrap()`, which throws EMPTY on 204 — every successful level
  deletion then alerted "No response body" and skipped the refresh. Now calls the
  no-body DELETE directly (only 3 `api.DELETE` calls exist in `src/pages`;
  StudentDetailPage had the same fix earlier, AcademicPage was the last one).

Web (`apps/web`):
- New **Roles** page (`/roles`, `roles.view`-gated): role cards with Preset/
  Super-admin badges and permission chips; create-custom-role form with a
  permission picker (`roles.manage`); per-role "+ Permission" and "Rename";
  per-permission detach; Delete on custom roles only (`roles.delete`); read-only
  global Permission catalogue panel (`permissions.view`). Shell nav gains "Roles"
  under Users. Scope is fixed to `'school'` in the UI — the fine
  `assigned`/`own` scoping is a later phase.
- Tests: `RolesPage.test.tsx` (5: badges+chips, catalogue gating, create with
  permission_ids, rename PATCH, detach + delete with preset/Super-admin never
  deletable) and `AcademicPage.test.tsx` (2: delete through the no-body DELETE
  refreshes and never alerts; non-manager delete is inert) — pinning the round-1
  behaviours.

Verification: API pytest **382/382** (379 prior + 3 new: enrolments OR-gate ×1,
role-lifecycle + preset-protection, preset seeding ×2 — each class a separate
test); ruff clean on `src/app/access/`, migration 0012, and the new/changed
tests; web vitest **72/72** (65 prior + 7 new); `tsc --noEmit` clean. Dev DB at
head (`0012`); running API container (port 8001) restarted and serves the new
routes + `is_preset`.

Carried over, still open: **D1** registered-devices-only (needs the owner's call
on first-device bootstrap), and the fine `assigned`/`own` scope picker.

