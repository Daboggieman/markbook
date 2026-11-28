# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: workflow.spec.ts >> reviewer starts the review; admin approves and locks with step-up
- Location: e2e/workflow.spec.ts:56:1

# Error details

```
Error: expect(locator).toBeVisible() failed

Locator: getByLabel('Authenticator code')
Expected: visible
Timeout: 5000ms
Error: element(s) not found

Call log:
  - Expect "toBeVisible" getByLabel('Authenticator code') with timeout 5000ms
  - waiting for getByLabel('Authenticator code')

```

```yaml
- navigation "Main":
  - list:
    - listitem:
      - link "Dashboard":
        - /url: /
    - listitem:
      - link "Academic":
        - /url: /academic
    - listitem:
      - link "Students":
        - /url: /students
    - listitem:
      - link "Assessments":
        - /url: /assessments
    - listitem:
      - link "Users":
        - /url: /users
    - listitem:
      - link "Reports":
        - /url: /reports
- main:
  - paragraph: admin · admin@seed.school
  - button "Sign out"
  - heading "Score sheet approved" [level=2]
  - paragraph: Type scores; m = missing, a = absent, e = exempt. Enter/↓ next student, ↑ back, Tab next column.
  - heading "3 students" [level=3]
  - table:
    - rowgroup:
      - row "Student First CA /10 Exam /60":
        - columnheader "Student"
        - columnheader "First CA /10"
        - columnheader "Exam /60"
    - rowgroup:
      - row "Ada E2E 9.00 28.00":
        - cell "Ada E2E"
        - cell "9.00":
          - textbox "Ada E2E First CA" [disabled]: "9.00"
        - cell "28.00":
          - textbox "Ada E2E Exam" [disabled]: "28.00"
      - row "Bayo E2E 8.00 28.00":
        - cell "Bayo E2E"
        - cell "8.00":
          - textbox "Bayo E2E First CA" [disabled]: "8.00"
        - cell "28.00":
          - textbox "Bayo E2E Exam" [disabled]: "28.00"
      - row "Chidi E2E 8.00 28.00":
        - cell "Chidi E2E"
        - cell "8.00":
          - textbox "Chidi E2E First CA" [disabled]: "8.00"
        - cell "28.00":
          - textbox "Chidi E2E Exam" [disabled]: "28.00"
  - paragraph: Scores are frozen in the approved state.
  - region "Workflow actions":
    - text: Password
    - textbox "Confirm password": Dev-Admin-2026
    - button "Confirm"
    - button "Cancel"
```

# Test source

```ts
  1   | /**
  2   |  * The Phase 6 exit walk, over the REAL app and REAL API (spec §16):
  3   |  * teacher enters + submits → reviewer starts review → admin approves,
  4   |  * locks (step-up), publishes (step-up + MFA) → correction after publish.
  5   |  *
  6   |  * Run (runbook):
  7   |  *   1. compose dev DB + `scripts/upgrade_dev.py` + `scripts/seed_dev_admin.py`
  8   |  *   2. API on :8001, then `npm run e2e` in apps/web (starts Vite itself)
  9   |  *
  10  |  * MFA: seeding enrolls the ADMIN via /users/me/mfa/setup + /verify using
  11  |  * the local TOTP helper — the publish step then completes the real
  12  |  * reauth+TOTP dialog the spec demands.
  13  |  */
  14  | import { expect, test } from "@playwright/test";
  15  | 
  16  | import {
  17  |   REVIEWER,
  18  |   TEACHER,
  19  |   loginToken,
  20  |   enrollMfa,
  21  |   seedAssessmentWorld,
  22  |   type SeededWorld,
  23  | } from "./seed";
  24  | import { totpNow } from "./totp";
  25  | 
  26  | let world: SeededWorld;
  27  | let adminMfa: { secret: string };
  28  | 
  29  | test.beforeAll(async () => {
  30  |   world = await seedAssessmentWorld();
  31  |   adminMfa = await enrollMfa();
  32  | });
  33  | 
  34  | test("teacher enters scores in the grid and submits", async ({ page }) => {
  35  |   await page.goto("/login");
  36  |   await page.getByLabel("Email").fill(TEACHER.email);
  37  |   await page.getByLabel("Password").fill(TEACHER.password);
  38  |   await page.getByRole("button", { name: "Sign in" }).click();
  39  |   await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  40  | 
  41  |   await page.goto(`/assessments/${world.assessmentId}/sheet`);
  42  |   // keyboard entry: focus the first CA1 cell, replace its value, Enter walks
  43  |   // down (fill() replaces — keyboard.type would append to the seeded value)
  44  |   const firstCell = page.getByLabel(new RegExp(`${world.rows[0]!.student_name} First CA`));
  45  |   await firstCell.fill("9");
  46  |   await firstCell.press("Enter");
  47  |   const secondCell = page.getByLabel(new RegExp(`${world.rows[1]!.student_name} First CA`));
  48  |   await expect(secondCell).toBeFocused();
  49  |   await secondCell.fill("8");
  50  |   await page.getByRole("button", { name: /Save \d+ change/ }).click();
  51  |   await expect(page.getByRole("button", { name: "Submit for review" })).toBeVisible();
  52  |   await page.getByRole("button", { name: "Submit for review" }).click();
  53  |   await expect(page.getByText("submitted", { exact: true })).toBeVisible();
  54  | });
  55  | 
  56  | test("reviewer starts the review; admin approves and locks with step-up", async ({ page }) => {
  57  |   await loginToken(page, REVIEWER.email, REVIEWER.password);
  58  |   await page.goto(`/assessments/${world.assessmentId}/sheet`);
  59  |   await page.getByRole("button", { name: "Start review" }).click();
  60  |   await expect(page.getByText("under_review").first()).toBeVisible();
  61  | 
  62  |   await loginToken(page, "admin@seed.school", "Dev-Admin-2026");
  63  |   await page.goto(`/assessments/${world.assessmentId}/sheet`);
  64  |   await page.getByRole("button", { name: "Approve" }).click();
  65  |   await expect(page.getByText("approved").first()).toBeVisible();
  66  | 
  67  |   // lock — step-up: password first; the admin is MFA-enrolled, so the API
  68  |   // answers MFA_REQUIRED and the authenticator field reveals (the reauth
  69  |   // contract is strict for every MFA user — publish merely requires the
  70  |   // stronger claim)
  71  |   await page.getByRole("button", { name: "Lock results" }).click();
  72  |   await page.getByLabel("Confirm password").fill("Dev-Admin-2026");
  73  |   await page.getByRole("button", { name: "Confirm" }).click();
  74  |   const lockTotp = page.getByLabel("Authenticator code");
> 75  |   await expect(lockTotp).toBeVisible();
      |                          ^ Error: expect(locator).toBeVisible() failed
  76  |   await lockTotp.fill(totpNow(adminMfa.secret));
  77  |   await page.getByRole("button", { name: "Confirm" }).click();
  78  |   await expect(page.getByText("locked").first()).toBeVisible();
  79  | });
  80  | 
  81  | test("publish demands re-auth with the authenticator code", async ({ page }) => {
  82  |   await loginToken(page, "admin@seed.school", "Dev-Admin-2026");
  83  |   await page.goto(`/assessments/${world.assessmentId}/sheet`);
  84  |   await page.getByRole("button", { name: "Publish" }).click();
  85  |   await page.getByLabel("Confirm password").fill("Dev-Admin-2026");
  86  |   await page.getByRole("button", { name: "Confirm" }).click();
  87  |   // MFA_REQUIRED reveals the field; the seed enrolled the admin
  88  |   const totp = page.getByLabel("Authenticator code");
  89  |   await expect(totp).toBeVisible();
  90  |   await totp.fill(totpNow(adminMfa.secret));
  91  |   await page.getByRole("button", { name: "Confirm" }).click();
  92  |   await expect(page.getByText("published").first()).toBeVisible();
  93  | });
  94  | 
  95  | test("correction after publish creates a superseding document version", async ({ page }) => {
  96  |   await loginToken(page, "admin@seed.school", "Dev-Admin-2026");
  97  |   await page.goto(`/assessments/${world.assessmentId}/sheet`);
  98  |   await page.getByRole("button", { name: "Correct results" }).click();
  99  |   await page.getByLabel("Correct results reason").fill("E2E: exam recheck");
  100 |   await page.getByRole("button", { name: "Confirm Correct results" }).click();
  101 |   // the document list (Reports screen) then shows v2 rows superseding v1
  102 |   await page.goto("/reports");
  103 |   await page.getByLabel("Assessment").selectOption(world.assessmentId);
  104 |   await expect(page.getByRole("cell", { name: "v2" }).first()).toBeVisible();
  105 | });
  106 | 
```