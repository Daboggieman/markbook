import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import type { Profile } from "../api/auth";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { AssessmentsPage } from "../pages/AssessmentsPage";

type Session = components["schemas"]["AcademicSessionResponse"];
type Class = components["schemas"]["ClassResponse"];
type Subject = components["schemas"]["SubjectResponse"];
type Section = components["schemas"]["SectionResponse"];
type Term = components["schemas"]["TermResponse"];
type Template = components["schemas"]["AssessmentTemplateResponse"];
type Version = components["schemas"]["TemplateVersionResponse"];
type Assessment = components["schemas"]["AssessmentResponse"];

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn(), DELETE: vi.fn() },
  tokens: { access: null, refresh: null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
}));

const mockedGet = vi.mocked(api.GET);
const mockedDelete = vi.mocked(api.DELETE);

const S1 = "00000000-0000-7000-8000-0000000000s1";
const T1 = "00000000-0000-7000-8000-0000000000t1";
const C1 = "00000000-0000-7000-8000-0000000000c1";
const SEC_A = "00000000-0000-7000-8000-0000000000ea";
const SUBJ = "00000000-0000-7000-8000-0000000000sb";
const TPL = "00000000-0000-7000-8000-0000000000tp";
const VER = "00000000-0000-7000-8000-0000000000vr";

const session: Session = {
  id: S1,
  school_id: "00000000-0000-7000-8000-0000000000aa",
  name: "2026/2027",
  start_date: "2026-09-07",
  end_date: null,
  is_current: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  version: 1,
} as Session;
const term: Term = {
  id: T1,
  school_id: "00000000-0000-7000-8000-0000000000aa",
  session_id: S1,
  name: "First Term",
  ordinal: 1,
  start_date: "2026-09-07",
  end_date: null,
  is_current: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  version: 1,
} as Term;
const klass: Class = {
  id: C1,
  school_id: "00000000-0000-7000-8000-0000000000aa",
  level_id: "00000000-0000-7000-8000-0000000000lv",
  name: "JSS 1",
  ordinal: 1,
  created_at: "2026-01-01T00:00:00Z",
} as Class;
const section: Section = {
  id: SEC_A,
  school_id: "00000000-0000-7000-8000-0000000000aa",
  class_id: C1,
  name: "A",
  created_at: "2026-01-01T00:00:00Z",
} as Section;
const subject: Subject = {
  id: SUBJ,
  school_id: "00000000-0000-7000-8000-0000000000aa",
  name: "Mathematics",
  code: "MTH",
  created_at: "2026-01-01T00:00:00Z",
} as Subject;
const template: Template = {
  id: TPL,
  name: "Term report",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  version: 1,
} as Template;
const version: Version = {
  id: VER,
  template_id: TPL,
  version_no: 1,
  status: "active",
  created_at: "2026-01-01T00:00:00Z",
} as Version;

function mockGets() {
  mockedGet.mockImplementation((path: never, opts?: never) => {
    const p = path as string;
    const q = (opts as { params?: { query?: Record<string, string> } } | undefined)
      ?.params?.query;
    switch (p) {
      case "/api/v1/academic-sessions":
        return Promise.resolve({ data: [session], error: undefined, response: new Response() } as never);
      case "/api/v1/classes":
        return Promise.resolve({ data: [klass], error: undefined, response: new Response() } as never);
      case "/api/v1/subjects":
        return Promise.resolve({ data: [subject], error: undefined, response: new Response() } as never);
      case "/api/v1/assessment-templates":
        return Promise.resolve({ data: [template], error: undefined, response: new Response() } as never);
      case "/api/v1/terms":
        return Promise.resolve({
          data: q?.session_id === S1 ? [term] : [],
          error: undefined,
          response: new Response(),
        } as never);
      case "/api/v1/sections":
        return Promise.resolve({
          data: q?.class_id === C1 ? [section] : [],
          error: undefined,
          response: new Response(),
        } as never);
      case "/api/v1/assessment-templates/{template_id}/versions":
        return Promise.resolve({ data: [version], error: undefined, response: new Response() } as never);
      case "/api/v1/assessments":
        return Promise.resolve({
          data: { items: [], total: 0, page_size: 50, next_cursor: null, prev_cursor: null },
          error: undefined,
          response: new Response(),
        } as never);
      default:
        return Promise.reject(new Error(`unexpected GET ${p}`));
    }
  });
}

function renderPage() {
  const auth: AuthState = {
    profile: {
      user_id: "00000000-0000-7000-8000-0000000000aa",
      school_id: "00000000-0000-7000-8000-0000000000aa",
      email: "admin@x.local",
      username: "admin",
      is_super_admin: false,
      roles: [],
      effective_permissions: [
        { code: "assessments.view", scope_type: "school" },
        { code: "assessments.manage", scope_type: "school" },
      ],
    } as Profile,
    booting: false,
    login: async () => {},
    logout: async () => {},
  };
  render(
    <AuthContext.Provider value={auth}>
      <AssessmentsPage />
    </AuthContext.Provider>,
  );
}

describe("AssessmentsPage — create-panel reference data (round-1 AS1)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGets();
  });

  it("loads terms for the session chosen IN the create form, not the page filter", async () => {
    const user = userEvent.setup();
    renderPage();

    // Scope to the create panel; wait for its own Session select (ref loads).
    const create = within((await screen.findByText("Create assessment")).closest(".panel")!);
    const sessionSelect = await create.findByLabelText("Session");
    // Before choosing a session, no term appears anywhere.
    expect(screen.queryByText("First Term")).toBeNull();

    // Choose the session inside the create form.
    await user.selectOptions(sessionSelect, S1);
    // The form's own reference data must now show that session's term.
    expect(await create.findByText("First Term")).toBeTruthy();
  });

  it("loads sections for the class chosen in the create form", async () => {
    const user = userEvent.setup();
    renderPage();

    const create = within((await screen.findByText("Create assessment")).closest(".panel")!);
    const classSelect = await create.findByLabelText("Class");
    await user.selectOptions(classSelect, C1);
    expect(await create.findByText("A")).toBeTruthy();
  });

  it("creates without a template (owner brief 2026-12-27): omits template_version_id", async () => {
    const user = userEvent.setup();
    renderPage();

    const create = within((await screen.findByText("Create assessment")).closest(".panel")!);
    await user.selectOptions(await create.findByLabelText("Session"), S1);
    const termSelect = await create.findByLabelText("Term");
    await user.selectOptions(termSelect, T1);
    await user.selectOptions(await create.findByLabelText("Class"), C1);
    await user.selectOptions(await create.findByLabelText("Subject"), SUBJ);
    // Leave "Template version (active; optional)" at its default "—".
    const form = termSelect.closest("form")!;
    fireEvent.submit(form);

    const post = vi.mocked(api.POST);
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    const [, opts] = post.mock.calls[0] as unknown as [string, { body: Record<string, string> }];
    expect(opts.body).toMatchObject({
      term_id: T1,
      class_id: C1,
      subject_id: SUBJ,
    });
    expect(opts.body).not.toHaveProperty("template_version_id");
  });
});


describe("AssessmentsPage — G2 row-menu delete", () => {
  const assessment: Assessment = {
    id: "00000000-0000-7000-8000-0000000000a1",
    school_id: "00000000-0000-7000-8000-0000000000aa",
    term_id: T1,
    class_id: C1,
    section_id: null,
    subject_id: SUBJ,
    template_version_id: null,
    workflow_state: "draft",
    created_at: "2026-01-01T00:00:00.000Z",
    updated_at: "2026-01-01T00:00:00.000Z",
    version: 1,
  } as Assessment;

  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.spyOn(window, "alert").mockImplementation(() => {});
  });

  function rowsMock() {
    mockedGet.mockImplementation((path: never) => {
      const p = path as string;
      if (p === "/api/v1/assessments") {
        return Promise.resolve({
          data: {
            items: [assessment],
            total: 1,
            page_size: 50,
            next_cursor: null,
            prev_cursor: null,
          },
          error: undefined,
          response: new Response(),
        } as never);
      }
      return Promise.resolve({ data: [], error: undefined, response: new Response() } as never);
    });
  }

  it("deletes through the underlying guarded endpoint and reloads the list", async () => {
    rowsMock();
    mockedDelete.mockResolvedValue({
      data: undefined,
      error: undefined,
      response: new Response(null, { status: 204 }),
    } as never);
    renderPage();

    await screen.findByText("draft");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Assessment actions" }));
    await user.click(screen.getByRole("button", { name: "Delete assessment" }));

    await waitFor(() => {
      expect(mockedDelete).toHaveBeenCalledWith(
        "/api/v1/assessments/{assessment_id}",
        expect.objectContaining({ params: { path: { assessment_id: assessment.id } } }),
      );
    });
    // the list refetches after the 204
    await waitFor(() => {
      expect(
        mockedGet.mock.calls.filter((c) => c[0] === "/api/v1/assessments").length,
      ).toBeGreaterThan(1);
    });
  });

  it("does not offer the delete menu without assessments.manage", async () => {
    rowsMock();
    const auth: AuthState = {
      profile: {
        user_id: "00000000-0000-7000-8000-0000000000aa",
        school_id: "00000000-0000-7000-8000-0000000000aa",
        email: "t@x.local",
        username: "teacher",
        is_super_admin: false,
        roles: [],
        effective_permissions: [{ code: "assessments.view", scope_type: "school" }],
      } as Profile,
      booting: false,
      login: async () => {},
      logout: async () => {},
    };
    render(
      <AuthContext.Provider value={auth}>
        <AssessmentsPage />
      </AuthContext.Provider>,
    );

    await screen.findByText("draft");
    expect(screen.queryByRole("button", { name: "Assessment actions" })).toBeNull();
  });
});

describe("AssessmentsPage — G1 bulk delete", () => {
  const A2 = "00000000-0000-7000-8000-0000000000a2";

  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  it("select-all arms a bulk delete that fires one guarded DELETE per row", async () => {
    const a1 = {
      id: "00000000-0000-7000-8000-0000000000a1",
      school_id: "00000000-0000-7000-8000-0000000000aa",
      term_id: T1,
      class_id: C1,
      section_id: null,
      subject_id: SUBJ,
      template_version_id: null,
      workflow_state: "draft",
      created_at: "2026-01-01T00:00:00.000Z",
      updated_at: "2026-01-01T00:00:00.000Z",
      version: 1,
    } as Assessment;
    const a2 = { ...a1, id: A2 } as Assessment;

    mockedGet.mockImplementation((path: never) => {
      const p = path as string;
      if (p === "/api/v1/assessments") {
        return Promise.resolve({
          data: {
            items: [a1, a2],
            total: 2,
            page_size: 50,
            next_cursor: null,
            prev_cursor: null,
          },
          error: undefined,
          response: new Response(),
        } as never);
      }
      return Promise.resolve({ data: [], error: undefined, response: new Response() } as never);
    });
    mockedDelete.mockResolvedValue({
      data: undefined,
      error: undefined,
      response: new Response(null, { status: 204 }),
    } as never);

    renderPage();

    await screen.findByText("draft");
    const user = userEvent.setup();
    await user.click(screen.getByLabelText("Select all (this page)"));
    expect(screen.getByText("2 selected")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Delete selected" }));

    await waitFor(() => {
      expect(mockedDelete).toHaveBeenCalledTimes(2);
    });
    const paths = mockedDelete.mock.calls.map((c) => c[0]);
    expect(paths).toEqual([
      "/api/v1/assessments/{assessment_id}",
      "/api/v1/assessments/{assessment_id}",
    ]);
    const ids = mockedDelete.mock.calls.map(
      (c) => (c[1] as { params: { path: { assessment_id: string } } }).params.path.assessment_id,
    );
    expect(ids).toContain(a1.id);
    expect(ids).toContain(A2);
  });
});
