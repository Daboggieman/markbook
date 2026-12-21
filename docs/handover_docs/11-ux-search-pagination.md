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
| 1 | Search — students (name / class / admission number) | ☐ |
| 2 | Search — staff (name / class / ID number) | ☐ |
| 3 | Pagination on all long lists (API + UI) | ☐ |
| 4 | Theme — Nigerian green + cream | ☐ |
| 5 | UI overhaul (formal, standard, navigation) | ☐ |
| 6 | Delete all test/seeded data | ☐ |
