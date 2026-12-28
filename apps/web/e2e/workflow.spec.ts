/**
 * The Phase 6 exit walk, over the REAL app and REAL API (spec §16):
 * teacher enters + submits → reviewer starts review → admin approves,
 * locks (step-up), publishes (step-up + MFA) → correction after publish.
 *
 * Run (runbook):
 *   1. compose dev DB + `scripts/upgrade_dev.py` + `scripts/seed_dev_admin.py`
 *   2. **on a kept DB**: `scripts/seed_e2e_device.py` (pre-approves the
 *      device — a school that already holds an active device rejects any new
 *      one until an administrator approves it; a fresh DB needs no step)
 *   3. API on :8001, then `npm run e2e` in apps/web (starts Vite itself)
 *
 * Devices: the whole walk signs in as ONE E2E device (`e2e-runner`) — the
 * first seeding login mints its server-issued token, which is persisted to
 * `e2e/.e2e-device-token` (gitignored) so a re-run against the same DB still
 * presents a trusted device. Delete that file only together with the device's
 * rows — a registered device can never re-self-approve by design.
 *
 * MFA: seeding enrolls the ADMIN via /users/me/mfa/setup + /verify using
 * the local TOTP helper — the publish step then completes the real
 * reauth+TOTP dialog the spec demands.
 */
import { expect, test } from "@playwright/test";

import {
  REVIEWER,
  TEACHER,
  loginToken,
  enrollMfa,
  seedAssessmentWorld,
  type SeededWorld,
} from "./seed";
import { totpNow } from "./totp";

let world: SeededWorld;
let adminMfa: { secret: string };

test.beforeAll(async () => {
  world = await seedAssessmentWorld();
  adminMfa = await enrollMfa();
});

test("teacher enters scores in the grid and submits", async ({ page }) => {
  await loginToken(page, TEACHER.email, TEACHER.password);
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();

  await page.goto(`/assessments/${world.assessmentId}/sheet`);
  // The E4 grid is the x-data-spreadsheet widget: cells are drawn on a
  // canvas, so entry is canvas-click + keystrokes. Cell (ri, ci) sits at a
  // fixed pixel grid (index gutter 60px, 100px columns, 25px rows, 25px
  // header) inside the overlay; row 1 = first student, column 1 = component
  // CA1. Typing a digit replaces the selected cell (the widget's
  // dataSetCellText behaves like old-Excel overwrite); Enter commits and
  // walks the selection down.
  const overlay = page.locator(".excel-sheet-shell .x-spreadsheet-overlayer");
  await expect(overlay).toBeVisible();
  const clickCell = (ri: number, ci: number) =>
    overlay.click({ position: { x: 60 + ci * 100 + 50, y: 25 + ri * 25 + 12.5 } });

  await clickCell(1, 1); // student 1, First CA (CA1)
  await page.keyboard.type("9");
  await page.keyboard.press("Enter"); // commit, selection moves down a row
  await page.keyboard.type("7"); // student 2, First CA
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: /Save 2 changes/ }).click();
  await expect(page.getByRole("button", { name: "Submit for review" })).toBeVisible();
  await page.getByRole("button", { name: "Submit for review" }).click();
  await expect(page.getByText("submitted", { exact: true })).toBeVisible();
});

test("reviewer starts the review; admin approves and locks with step-up", async ({ page }) => {
  await loginToken(page, REVIEWER.email, REVIEWER.password);
  await page.goto(`/assessments/${world.assessmentId}/sheet`);
  await page.getByRole("button", { name: "Start review" }).click();
  await expect(page.getByText("under_review").first()).toBeVisible();

  await loginToken(page, "admin@seed.school", "Dev-Admin-2026");
  await page.goto(`/assessments/${world.assessmentId}/sheet`);
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("approved").first()).toBeVisible();

  // lock — step-up: password first; the admin is MFA-enrolled, so the API
  // answers MFA_REQUIRED and the authenticator field reveals (the reauth
  // contract is strict for every MFA user — publish merely requires the
  // stronger claim)
  await page.getByRole("button", { name: "Lock results" }).click();
  await page.getByLabel("Confirm password").fill("Dev-Admin-2026");
  await page.getByRole("button", { name: "Confirm" }).click();
  const lockTotp = page.getByLabel("Authenticator code");
  await expect(lockTotp).toBeVisible();
  await lockTotp.fill(totpNow(adminMfa.secret));
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByText("locked").first()).toBeVisible();
});

test("publish demands re-auth with the authenticator code", async ({ page }) => {
  await loginToken(page, "admin@seed.school", "Dev-Admin-2026");
  await page.goto(`/assessments/${world.assessmentId}/sheet`);
  await page.getByRole("button", { name: "Publish" }).click();
  await page.getByLabel("Confirm password").fill("Dev-Admin-2026");
  await page.getByRole("button", { name: "Confirm" }).click();
  // MFA_REQUIRED reveals the field; the seed enrolled the admin
  const totp = page.getByLabel("Authenticator code");
  await expect(totp).toBeVisible();
  await totp.fill(totpNow(adminMfa.secret));
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByText("published").first()).toBeVisible();
});

test("correction after publish creates a superseding document version", async ({ page }) => {
  // The superseding v2 rows are minted asynchronously by the document job and
  // WeasyPrint rendering is CPU-bound (~30-40s for the 3 report-card PDFs on
  // the 2-core dev box) — the poll below can only outlast that if the test's
  // own timeout doesn't cut it off first (default is 30s).
  test.setTimeout(180_000);
  await loginToken(page, "admin@seed.school", "Dev-Admin-2026");
  await page.goto(`/assessments/${world.assessmentId}/sheet`);
  await page.getByRole("button", { name: "Correct results" }).click();
  await page.getByLabel("Correct results reason").fill("E2E: exam recheck");
  await page.getByRole("button", { name: "Confirm Correct results" }).click();
  // the document list (Reports screen) then shows v2 rows superseding v1 —
  // minted ASYNCHRONOUSLY by the document job, so poll: reload + reselect
  // until v2 lands (a user would refresh the screen)
  await page.goto("/reports");
  await page.getByLabel("Assessment").selectOption(world.assessmentId);
  await expect(async () => {
    await page.reload();
    await page.getByLabel("Assessment").selectOption(world.assessmentId);
    await expect(page.getByRole("cell", { name: "v2" }).first()).toBeVisible();
    // The v2 rows are minted asynchronously by the document job, and
    // WeasyPrint rendering is CPU-bound: on the 2-core dev box the correction
    // job can take ~30-40s to render the 3 report-card PDFs (it runs just
    // behind the publish job's v1 render). 20s was too tight a window — the
    // poll must outlast the render, not race it.
  }).toPass({ timeout: 120_000 });
});
