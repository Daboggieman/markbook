/**
 * E2E seeding — everything the §16 walk needs, via the REAL API (no SQL,
 * no shortcuts: the E2E proves the HTTP path end to end).
 *
 * Prerequisites (runbook):
 *   1. compose dev DB up + `scripts/upgrade_dev.py` migrated
 *   2. `scripts/seed_dev_admin.py` — admin@seed.school / Dev-Admin-2026
 *   3. API on :8001, Vite on :5173
 *
 * The teacher and reviewer start as bare users; this module creates a role
 * per persona through the roles API and grants it — the same path an
 * admin's first day in the UI would take.
 */
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

import { API_BASE_URL, newIdempotencyKey, tokens } from "../src/api/client";
import { totpNow } from "./totp";

/**
 * The device the E2E signs in as (round-1 D1): a STABLE identity registered
 * by the run's first seeding login (the fresh-school bootstrap on a clean DB,
 * or pre-approved by `scripts/seed_e2e_device.py` on a kept DB) and recognised
 * thereafter by its server-issued token. BOTH the API seed calls and — via
 * localStorage — the UI form logins present this one device, exactly as how a
 * returning browser presents its stored device. Playwright gives each test a
 * fresh, device-less context; registering a brand-new identity per context
 * would land every login in pending (403), so the runner itself owns the
 * single device.
 */
const E2E_DEVICE_ID = "e2e-runner";
/** Where the E2E device's minted token lives between runs (gitignored — it is
 * a live device credential). A re-run against a kept DB still presents the
 * same token the first run minted; a fresh DB re-bootstraps and re-mints. */
const E2E_TOKEN_FILE = path.join(process.cwd(), "e2e", ".e2e-device-token");

function loadDeviceToken(): string | null {
  try {
    const raw = readFileSync(E2E_TOKEN_FILE, "utf8").trim();
    return raw || null;
  } catch {
    return null; // first run on a fresh DB — the first login bootstraps + mints
  }
}

function persistDeviceToken(token: string): void {
  e2eDeviceToken = token;
  writeFileSync(E2E_TOKEN_FILE, `${token}\n`, { mode: 0o600 });
}

let e2eDeviceToken: string | null = loadDeviceToken();

const ADMIN = { email: "admin@seed.school", password: "Dev-Admin-2026" };
const SCHOOL = "00000000-0000-7000-8000-000000000001";

export const TEACHER = { email: "e2e-teacher@seed.school", password: "E2E-Teacher-1" };
export const REVIEWER = { email: "e2e-reviewer@seed.school", password: "E2E-Reviewer-1" };

async function call(
  method: "GET" | "POST" | "PUT" | "DELETE",
  path: string,
  body?: unknown,
): Promise<Response> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {}),
      // Every create/transition POST requires an Idempotency-Key (spec §8).
      ...(method === "POST" ? { "Idempotency-Key": newIdempotencyKey() } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 409 || res.status === 422) {
    // idempotent re-seeds are fine; anything else is a setup bug
    const problem = (await res.json()) as { detail?: string };
    if (res.status === 409) return res;
    throw new Error(`seed call failed: ${method} ${path} ${res.status} ${problem.detail ?? ""}`);
  }
  return res;
}

/**
 * A paginated list endpoint (Page envelope: `{items, total, ...}`) — unwrap
 * the `items` array, the shape the seed's callers actually iterate.
 */
async function listPageItems<T>(path: string): Promise<T[]> {
  const body = (await (await call("GET", path)).json()) as { items: T[] };
  return body.items;
}

async function loginAs(email: string, password: string): Promise<void> {
  const res = await call("POST", "/api/v1/auth/login", {
    email,
    password,
    device_id: E2E_DEVICE_ID,
    ...(e2eDeviceToken ? { device_token: e2eDeviceToken } : {}),
  });
  if (!res.ok) throw new Error(`login ${email} failed: ${res.status}`);
  const body = (await res.json()) as {
    access_token: string;
    device_token?: string;
  };
  tokens.access = body.access_token;
  // The E2E device's first credentialled login mints its server token; keep
  // it (and persist it across runs) — the token, not the identity, is what
  // an already-registered device must present from then on.
  if (body.device_token) persistDeviceToken(body.device_token);
}

/**
 * Created (or already existing) user's id, for role grants.
 * Create a fresh persona; when it already exists, fall back to the roster.
 */
async function ensureUser(email: string, password: string): Promise<string> {
  const id = (await createUserIfNew(email, password)) ?? (await userIdByEmail(email));
  if (id === null) throw new Error(`user ${email} neither created nor found`);
  return id;
}

/** Try to create the user; its id, or null when the school already has it. */
async function createUserIfNew(email: string, password: string): Promise<string | null> {
  const res = await call("POST", "/api/v1/auth/users", {
    email,
    username: email.split("@")[0],
    password,
  });
  if (res.status !== 201) return null;
  return ((await res.json()) as { id: string }).id;
}

/** The id of the school user with this email, or null when absent. */
async function userIdByEmail(email: string): Promise<string | null> {
  const list = await listPageItems<{ id: string; email: string }>("/api/v1/auth/users");
  return (list.find((u) => u.email === email)?.id) ?? null;
}

async function ensureRoleWith(name: string, permissions: [string, string][]): Promise<string> {
  const roles = (await (await call("GET", "/api/v1/roles")).json()) as {
    id: string;
    name: string;
  }[];
  const existing = roles.find((r) => r.name === name);
  if (existing) return existing.id;
  const res = await call("POST", "/api/v1/roles", {
    name,
    permission_ids: permissions,
  });
  const body = (await res.json()) as { id: string };
  return body.id;
}

/** One permission grant per call — assign_permission_to_role upserts scope. */
async function grant(roleId: string, code: string, scope: string): Promise<void> {
  await call("POST", `/api/v1/roles/${roleId}/permissions`, {
    permission_codes: [code],
    scope_type: scope,
  });
}

export interface SeededWorld {
  templateVersionId: string;
  assessmentId: string;
  componentKeys: string[];
  /** subject_enrolment_id per student name, from the sheet. */
  rows: { student_name: string; subject_enrolment_id: string }[];
}

/**
 * Build the full Phase 3-4 structure for one class+subject: template +
 * active version + term + assessment + three students with all-entered
 * scores. Re-running advances nothing: the assessment is found by its
 * stable label and returned as-is.
 */
export async function seedAssessmentWorld(): Promise<SeededWorld> {
  await loginAs(ADMIN.email, ADMIN.password);

  // Fresh session per run — the downstream chain (term, enrolments,
  // assessment) hangs off it, so repeated walks never collide.
  const sessionName = `E2E ${new Date().toISOString().replace("T", " ").slice(0, 19)}`;

  const teacherId = await ensureUser(TEACHER.email, TEACHER.password);
  const reviewerId = await ensureUser(REVIEWER.email, REVIEWER.password);
  const teacherRole = await ensureRoleWith("E2E Teacher", [["scores.enter", "assigned"]]);
  await grant(teacherRole, "assessments.view", "school");
  await grant(teacherRole, "scores.submit", "assigned");
  const reviewerRole = await ensureRoleWith("E2E Reviewer", [["scores.review", "school"]]);
  await grant(reviewerRole, "assessments.view", "school");
  await call("POST", `/api/v1/users/${teacherId}/roles`, { role_id: teacherRole });
  await call("POST", `/api/v1/users/${reviewerId}/roles`, { role_id: reviewerRole });

  // template + version (unique name → idempotent via 409 skip + list lookup)
  const definition = {
    components: [
      { key: "CA1", label: "First CA", max_score: "10.00", weight: "10", required: true },
      { key: "Exam", label: "Exam", max_score: "60.00", weight: "60", required: true },
    ],
  };
  const tRes = await call("POST", "/api/v1/assessment-templates", {
    name: "E2E Template",
    definition,
  });
  let versionId: string;
  if (tRes.status === 201) {
    const t = (await tRes.json()) as { id: string };
    const vRes = await call("POST", `/api/v1/assessment-templates/${t.id}/versions`, {
      definition,
    });
    const v = (await vRes.json()) as { id: string };
    await call("POST", `/api/v1/template-versions/${v.id}/activate`, {});
    versionId = v.id;
  } else {
    const templates = (await (await call("GET", "/api/v1/assessment-templates")).json()) as {
      id: string;
      name: string;
    }[];
    const t = templates.find((x) => x.name === "E2E Template");
    if (!t) throw new Error("E2E Template neither created nor found");
    const versions = (await (
      await call("GET", `/api/v1/assessment-templates/${t.id}/versions`)
    ).json()) as { id: string; status: string }[];
    const active = versions.find((v) => v.status === "active");
    if (!active) throw new Error("no active version on the E2E template");
    versionId = active.id;
  }

  // --- academic structure: fresh SESSION per run → everything downstream
  // (term, assessment) is new each run, so the walk is rerun-safe; the
  // class/subject/template are shared and found-or-created.
  const classes = (await (await call("GET", "/api/v1/classes")).json()) as { id: string }[];
  const classId = classes[0]!.id;

  async function findOrCreate<T>(
    listPath: string,
    match: (x: T) => boolean,
    create: () => Promise<Response>,
  ): Promise<T> {
    const existing = (await (await call("GET", listPath)).json()) as T[];
    const found = existing.find(match);
    if (found) return found;
    const res = await create();
    if (res.status !== 201) throw new Error(`create failed: ${listPath} → ${res.status}`);
    return (await res.json()) as T;
  }

  const session = await findOrCreate<{ id: string; name: string }>(
    "/api/v1/academic-sessions",
    (s) => s.name === sessionName,
    () => call("POST", "/api/v1/academic-sessions", { name: sessionName, is_current: true }),
  );
  const term = await findOrCreate<{ id: string; name: string }>(
    `/api/v1/terms?session_id=${session.id}`,
    (t) => t.name === "First Term",
    () =>
      call("POST", "/api/v1/terms", {
        session_id: session.id,
        name: "First Term",
        ordinal: 1,
        is_current: true,
      }),
  );
  const subject = await findOrCreate<{ id: string; name: string }>(
    "/api/v1/subjects",
    (s) => s.name === "E2E Subject",
    () => call("POST", "/api/v1/subjects", { name: "E2E Subject", code: "E2E" }),
  );
  await findOrCreate<{ id: string; subject_id: string }>(
    `/api/v1/class-subjects?class_id=${classId}`,
    (cs) => cs.subject_id === subject.id,
    () => call("POST", "/api/v1/class-subjects", { class_id: classId, subject_id: subject.id }),
  );

  // three students (shared across runs), enrolled into the fresh session —
  // enrol_student creates one subject_enrolment per class subject
  const allStudents = await listPageItems<{ id: string; admission_no: string | null }>(
    "/api/v1/students?limit=200",
  );
  const studentIds: string[] = [];
  for (const [first, adm] of [
    ["Ada", "E2E-ADA"],
    ["Bayo", "E2E-BAYO"],
    ["Chidi", "E2E-CHIDI"],
  ] as const) {
    const existing = allStudents.find((s) => s.admission_no === adm);
    const studentId =
      existing?.id ??
      (await (async () => {
        const res = await call("POST", "/api/v1/students", {
          first_name: first,
          last_name: "E2E",
          admission_no: adm,
        });
        if (res.status !== 201) throw new Error(`student create failed: ${res.status}`);
        return ((await res.json()) as { id: string }).id;
      })());
    await call("POST", "/api/v1/enrolments", {
      student_id: studentId,
      session_id: session.id,
      class_id: classId,
    }); // 409 on re-run within the same session — fine either way
    studentIds.push(studentId);
  }

  // the teacher's assigned-scope cover (scores.enter/submit re-check this)
  await call("POST", "/api/v1/teacher-assignments", {
    teacher_user_id: teacherId,
    session_id: session.id,
    class_id: classId,
    subject_id: subject.id,
    role: "subject",
  });

  const aRes = await call("POST", "/api/v1/assessments", {
    term_id: term.id,
    class_id: classId,
    subject_id: subject.id,
    template_version_id: versionId,
  });
  if (aRes.status !== 201) throw new Error(`assessment create failed: ${aRes.status}`);
  const assessmentId = ((await aRes.json()) as { id: string }).id;

  // the sheet: enter every cell as the TEACHER (assigned scope path)
  await loginAs(TEACHER.email, TEACHER.password);
  const sheet = (await (await call("GET", `/api/v1/assessments/${assessmentId}/sheet`)).json()) as {
    rows: { subject_enrolment_id: string; student_name: string; scores: Record<string, unknown> }[];
  };
  const rows = sheet.rows.map((r) => ({
    student_name: r.student_name,
    subject_enrolment_id: r.subject_enrolment_id,
  }));
  if (sheet.rows.every((r) => Object.keys(r.scores).length === 0)) {
    const put = await call("PUT", `/api/v1/assessments/${assessmentId}/scores`, {
      rows: sheet.rows.flatMap((r) =>
        ["CA1", "Exam"].map((component_key, i) => ({
          subject_enrolment_id: r.subject_enrolment_id,
          component_key,
          status: "entered",
          value: 8 + i * 20,
        })),
      ),
    });
    if (!put.ok) throw new Error(`score entry failed: ${put.status}`);
  }

  // the approval guard needs a CURRENT SUCCESSFUL processing run: create
  // (or find) the scheme, fire the process job, and wait for the worker
  // to consume it — no worker means the walk dead-ends at Approve.
  // Back to the ADMIN: scheme create/activate (assessments.manage) and
  // process (results.process) are admin permissions the teacher lacks.
  await loginAs(ADMIN.email, ADMIN.password);
  const scheme = await findOrCreate<{ id: string; name: string }>(
    "/api/v1/grading-schemes",
    (s) => s.name === "E2E Scheme",
    () => call("POST", "/api/v1/grading-schemes", { name: "E2E Scheme", definition: SCHEME_DEFINITION }),
  );
  // activating an already-active version 409s — harmless, call() passes it
  await call("POST", `/api/v1/grading-schemes/${scheme.id}/activate`, {});
  const procRes = await call("POST", `/api/v1/assessments/${assessmentId}/process`, {
    scheme_id: scheme.id,
  });
  if (procRes.status !== 202 && procRes.status !== 200) {
    throw new Error(`process enqueue failed: ${procRes.status}`);
  }
  const procJob = ((await procRes.json()) as { job_id?: string }).job_id;
  if (procJob) {
    for (let i = 0; i < 60; i++) {
      const job = (await (await call("GET", `/api/v1/jobs/${procJob}`)).json()) as {
        status: string;
      };
      if (job.status === "succeeded") break;
      if (job.status === "failed") throw new Error("process run failed");
      await new Promise((r) => setTimeout(r, 500));
    }
  }

  return { templateVersionId: versionId, assessmentId, componentKeys: ["CA1", "Exam"], rows };
}

const SCHEME_DEFINITION = {
  rounding_mode: "ROUND_HALF_UP",
  precision: 0,
  missing_policy: "flag_incomplete",
  absent_policy: "treat_zero",
  exempt_policy: "exclude_and_renormalise",
  boundaries: [
    { grade: "A", min: 70, max: 100 },
    { grade: "B", min: 60, max: 69 },
    { grade: "C", min: 50, max: 59 },
    { grade: "D", min: 45, max: 49 },
    { grade: "E", min: 40, max: 44 },
    { grade: "F", min: 0, max: 39 },
  ],
  tie_policy: "dense",
};

/** UI login for a test's own browser context (the honest path — the form). */
export async function loginToken(
  page: import("@playwright/test").Page,
  email: string,
  password: string,
): Promise<void> {
  await signOutIfSignedIn(page);
  await page.goto("/login");
  await rememberE2EDevice(page);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("heading", { name: "Dashboard" }).waitFor();
}

/**
 * Sign out through the app itself — the honest path; it revokes the session
 * server-side AND clears the client tokens. Tests reuse one page across users
 * (reviewer → admin): a lingering session would make /login bounce to the
 * dashboard before the form renders. A no-op when nobody is signed in.
 */
async function signOutIfSignedIn(page: import("@playwright/test").Page): Promise<void> {
  const signOut = page.getByRole("button", { name: "Sign out" });
  if (await signOut.isVisible().catch(() => false)) {
    await signOut.click();
    await page.getByLabel("Email").waitFor();
  }
}

/**
 * Present the E2E run's trusted device (stored identity + server token) so
 * the browser looks exactly like one returning from a previous session.
 * Playwright gives each test a fresh, device-less context — a device-less
 * sign-in is 403 by design, so the runner writes its registered device into
 * the context's storage before the form posts.
 */
async function rememberE2EDevice(page: import("@playwright/test").Page): Promise<void> {
  await page.evaluate(
    ({ deviceId, token }: { deviceId: string; token: string | null }) => {
      localStorage.setItem("markbook.deviceId", deviceId);
      if (token) localStorage.setItem("markbook.deviceToken", token);
    },
    { deviceId: E2E_DEVICE_ID, token: e2eDeviceToken },
  );
}

/** Enroll the dev admin in MFA through the API; returns the base32 secret. */
export async function enrollMfa(): Promise<{ secret: string }> {
  await loginAs(ADMIN.email, ADMIN.password);
  const setup = await call("GET", "/api/v1/auth/users/me/mfa/setup");
  if (!setup.ok) throw new Error(`mfa setup failed: ${setup.status}`);
  const body = (await setup.json()) as { secret: string };
  const verify = await call("POST", "/api/v1/auth/users/me/mfa/verify", {
    totp_code: totpNow(body.secret),
  });
  if (!verify.ok) throw new Error(`mfa verify failed: ${verify.status}`);
  return { secret: body.secret };
}
