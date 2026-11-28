# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: workflow.spec.ts >> correction after publish creates a superseding document version
- Location: e2e/workflow.spec.ts:95:1

# Error details

```
Error: expect(locator).toBeVisible() failed

Locator: getByRole('cell', { name: 'v2' }).first()
Expected: visible
Timeout: 5000ms
Error: element(s) not found

Call log:
  - Expect "toBeVisible" getByRole('cell', { name: 'v2' }).first() with timeout 5000ms
  - waiting for getByRole('cell', { name: 'v2' }).first()


Call Log:
- Timeout 20000ms exceeded while waiting on the predicate
```

# Page snapshot

```yaml
- generic [ref=f6e3]:
  - navigation "Main" [ref=f6e4]:
    - list [ref=f6e5]:
      - listitem [ref=f6e6]:
        - link "Dashboard" [ref=f6e7] [cursor=pointer]:
          - /url: /
      - listitem [ref=f6e8]:
        - link "Academic" [ref=f6e9] [cursor=pointer]:
          - /url: /academic
      - listitem [ref=f6e10]:
        - link "Students" [ref=f6e11] [cursor=pointer]:
          - /url: /students
      - listitem [ref=f6e12]:
        - link "Assessments" [ref=f6e13] [cursor=pointer]:
          - /url: /assessments
      - listitem [ref=f6e14]:
        - link "Users" [ref=f6e15] [cursor=pointer]:
          - /url: /users
      - listitem [ref=f6e16]:
        - link "Reports" [ref=f6e17] [cursor=pointer]:
          - /url: /reports
  - main [ref=f6e18]:
    - generic [ref=f6e19]:
      - paragraph [ref=f6e20]: admin · admin@seed.school
      - button "Sign out" [ref=f6e21] [cursor=pointer]
    - generic [ref=f6e22]:
      - heading "Reports" [level=2] [ref=f6e23]
      - generic [ref=f6e24]:
        - heading "Published assessments" [level=3] [ref=f6e26]
        - generic [ref=f6e27]:
          - generic [ref=f6e28]: Assessment
          - combobox "Assessment" [ref=f6e29]:
            - option "—"
            - option "06b0ae04… (published)" [selected]
            - option "06b0adec… (published)"
            - option "06b0add7… (published)"
            - option "06b0ad66… (published)"
        - button "Generate report cards" [ref=f6e30] [cursor=pointer]
      - paragraph [ref=f6e31]: No documents yet for this assessment.
```

# Test source

```ts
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
  75  |   await expect(lockTotp).toBeVisible();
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
  101 |   // the document list (Reports screen) then shows v2 rows superseding v1 —
  102 |   // minted ASYNCHRONOUSLY by the document job, so poll: reload + reselect
  103 |   // until v2 lands (a user would refresh the screen)
  104 |   await page.goto("/reports");
  105 |   await page.getByLabel("Assessment").selectOption(world.assessmentId);
  106 |   await expect(async () => {
  107 |     await page.reload();
  108 |     await page.getByLabel("Assessment").selectOption(world.assessmentId);
  109 |     await expect(page.getByRole("cell", { name: "v2" }).first()).toBeVisible();
> 110 |   }).toPass({ timeout: 20_000 });
      |      ^ Error: expect(locator).toBeVisible() failed
  111 | });
  112 | 
```