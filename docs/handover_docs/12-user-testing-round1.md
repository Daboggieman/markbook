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
| A1 | Academic | Levels free CRUD | ☐ |
| A2 | Global | Dates dd/mm/yyyy everywhere | ☐ |
| A3 | Academic | "ordinal" → "Order" + helper | ☐ |
| A4 | Academic | "Class subjects" rename + subject-picker refresh | ☐ |
| A5 | Academic | Class subjects scoped by section of selected class | ☐ |
| S1 | Student | dd/mm/yyyy (shared with A2) | ☐ |
| S2 | Student | Unarchive students | ☐ |
| S3 | Student | "Enroll student" modal — passport image + ≤20 documents (PDF/image) with per-document description | ☐ |
| S4 | Student | Student detail page (permission-gated) with detail + links to documents | ☐ |
| AS1 | Assessment | Create-assessment Term/Section dropdowns driven by the form's own session/class | ☐ |
| U1 | User | Preset roles seeded + role assignment works + per-user fine-tuning | ☐ |
| D1 | Device | Login only from registered devices (registered-devices-only) | ☐ |
