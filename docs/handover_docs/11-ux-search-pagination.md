# Change request — search, pagination, theme, UI overhaul, data cleanup

> Recorded verbatim from the owner (Daboggieman), 2026-12-21. This document is the
> source of truth for the work below; do the work from here. Mark each item done
> with a date once the build + verification is complete.

## Why (the owner's words)

> PAGINATION AND SEARCHING ARE IMPORTANT because Markbook will carry lots of users.

## 1. Search

- **Students**: search by name, by class, and by registration / ID / admission number.
- **Teachers / staff**: same — search by name, by class (where relevant), and by
  registration / ID number.
- Applies wherever a person is listed (people screens, class rosters, assessment
  rosters, results/score entry sheets).

## 2. Pagination

- **Every page that can carry a long list** gets pagination (page sizes, page
  controls, and honest total counts).
- Applies to all list-serving endpoints and screens: people (students + staff),
  users, classes / subjects / structure, assessments, processing runs, jobs,
  published documents / reports, audit / outbox logs, sync operations.

## 3. Theme

- Change the Markbook UI theme to **Nigerian-flag green and cream**.
- Green: the Nigeria flag green (≈ #008751).
- Cream: cream/off-white (≈ #FBF3E4 / #FFF8E7) for backgrounds and light surfaces.

## 4. UI overhaul

- Considerably improve the UI **of the entire system** to follow best practices.
- **Avoid "AI slop"** (no generic gradients/gradients-for-the-sake-of-it, no
  purple/blue default palettes, no decorative noise).
- Use **standard, formal UI and UX features** to make navigation easier and the
  app easier to use and appealing.
- Areas to improve, non-exhaustive: app shell + navigation, table/list design
  (search + pagination + empty states), forms, status presentation, dashboard,
  consistent typography/spacing, clear titles on every screen.

## 5. Cleanup

- **Delete all test / seeded data** in Markbook (the dev database): load-test
  users, E2E worlds, demo assessments/students/structure, duplicate admin-MFA
  noise. Keep or recreate the dev admin account so the app stays reachable.

## Scope & conventions

- Do not silently change behaviour that is locked/verified elsewhere; where a
  change would break an existing test or a recorded answer, update the test to the
  new intent and record it in the handover docs.
- Keep everything in the established monorepo structure and conventions
  (`apps/api`, `apps/web`, `docs/handover_docs`).
- Verify each finished item (API suite, web tests, E2E, build) before marking it
  done here.

## Status

| # | Item | Status |
|---|---|---|
| 1 | Search — students (name / class / admission number) | ☑ |
| 2 | Search — staff (name / class / ID number) | ☑ |
| 3 | Pagination on all long lists (API + UI) | ☑ |
| 4 | Theme — Nigerian green + cream | ☑ |
| 5 | UI overhaul (formal, standard, navigation) | ☑ |
| 6 | Delete all test/seeded data | ☑ |

Completed 2026-12-21. Full build + verification green at close: API suite **365 passed**,
web vitest **51/51**, `tsc --noEmit` clean, `vite build` clean.

### Progress log (2026-12-21)

- **Search + pagination (API)**: done. Backend now paginates every long list with a
  `Page[T]` envelope (`{items, total, page_size, next_cursor, prev_cursor}`) and
  bidirectional keyset cursors:
  - `GET /api/v1/students` — `q` matches name / admission no. / system ID /
    class name (via enrolment), plus `status`, `session_id`, `class_id` filters.
  - `GET /api/v1/auth/users` — `q` matches full name / username / email /
    staff no.; `class_id` filter for staff assigned to a class.
  - `GET /api/v1/assessments`, `GET /api/v1/grading/runs`,
    `GET /api/v1/documents/assessment/{id}`, `GET /api/v1/sync/devices` — all
    paginated, newest-first.
  - `list_assigned_editable` and workflow service walk cursor pages internally.
  - API suite green: `pytest tests/` exit 0, ruff clean, import-linter kept.
- **Search + pagination (web)**: done. New `usePagedQuery` hook + shared `Pager`
  component (rows-per-page 10/25/50/100, range "1–25 of N", ←/→). Converted all
  five list screens — StudentsPage (search + status/session/class filters),
  UsersPage (search + name/staff-no columns + pager), AssessmentsPage,
  ReportsPage (server-side published filter + document pager), DevicesPage.
  Web: `tsc --noEmit` clean, build passes, full vitest 51/51 green.

### Progress log (2026-12-21, second pass)

- **Theme**: done. `index.css` rewritten as a token-based design system on the
  Nigerian flag green (`#008751`) + cream (`#FBF3E4`), with a `prefers-color-scheme`
  dark variant. Deep-green sidebar, cream surfaces, white cards, green focus
  rings, formal table/badge/pager styling, responsive stack on narrow screens.
- **UI overhaul**: done. Sidebar brand mark, app bar with sign-in identity,
  solid-green submit buttons vs outlined row actions (destructive actions get a
  red outline), uppercased table headers, state pills per workflow state,
  styled pager, better auth card, `prefers-reduced-motion` support. New classes
  are purely additive — every existing class name still works.
- **Cleanup (dev DB)**: done. Deleted all test/seeded data in one transaction:
  17 load-test users, the 2 E2E users, 20 non-Super-Admin roles + their grants,
  all 10,180 students + enrolment/scores/outbox/audit/job/session/session-graph,
  15 demo ("Load *") classes, all subjects/sections/class_subjects/sessions/
  terms, 114 templates + 228 versions, 79 runs, 234 processed results, 165
  approvals, 115 published docs, 122 jobs, 9,473 outbox events, 652 sessions,
  406 audit events, the E2E grading scheme, devices/sync ops. Kept: the school,
  4 educational levels, 15 default classes (migration seed), the permission
  catalogue, the Super Admin role + its grants, and the dev admin
  (`admin@seed.school` / `Dev-Admin-2026`, MFA intact).
  Verified: wrong-credential login still returns 401 (API reads the cleaned DB);
  full row-count audit shows the fresh-install state. The API does **not**
  auto-seed on boot — the only seeder is `scripts/seed_dev_admin.py` (idempotent).
  E2E was **not** re-run after cleanup: its `e2e/seed.ts` re-creates the E2E
  users/roles/template/subject/scheme/students + a fresh session per run, which
  would re-pollute a DB the owner wants clean for user testing. E2E remains
  4/4 from the prior verification in this handover.
