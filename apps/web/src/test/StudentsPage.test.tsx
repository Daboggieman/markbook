import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import type { Profile } from "../api/auth";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { StudentsPage } from "../pages/StudentsPage";

type Student = components["schemas"]["StudentResponse"];

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn() },
  tokens: { access: null, refresh: null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
}));

const mockedGet = vi.mocked(api.GET);
const mockedPost = vi.mocked(api.POST);

const S1 = "00000000-0000-7000-8000-0000000000a1";

const activeStudent = {
  id: S1,
  school_id: "00000000-0000-7000-8000-0000000000aa",
  admission_no: "ADM-1",
  first_name: "Adaeze",
  last_name: "Okafor",
  sex: "f",
  dob: "2026-01-05",
  status: "active",
  version: 1,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
} as Student;

const archivedStudent = { ...activeStudent, id: S1, status: "archived", version: 2 } as Student;

function mockGets(students: Student[]) {
  mockedGet.mockImplementation((path: never, opts?: never) => {
    const p = path as string;
    if (p === "/api/v1/academic-sessions")
      return Promise.resolve({ data: [], error: undefined, response: new Response() } as never);
    if (p === "/api/v1/classes")
      return Promise.resolve({ data: [], error: undefined, response: new Response() } as never);
    if (p === "/api/v1/students")
      return Promise.resolve({
        data: {
          items: students,
          total: students.length,
          page_size: 50,
          next_cursor: null,
          prev_cursor: null,
        },
        error: undefined,
        response: new Response(),
      } as never);
    return Promise.reject(new Error(`unexpected GET ${p}`));
  });
}

function profileWith(perms: [string, string][]): Profile {
  return {
    user_id: "00000000-0000-7000-8000-0000000000aa",
    school_id: "00000000-0000-7000-8000-0000000000aa",
    email: "t@x.local",
    username: "admin",
    is_super_admin: false,
    roles: [],
    effective_permissions: perms.map(([code, scope_type]) => ({ code, scope_type })),
  } as Profile;
}

const baseAuth = (profile: Profile | null): AuthState => ({
  profile,
  booting: false,
  login: async () => {},
  logout: async () => {},
});

function renderStudents(perms: [string, string][]) {
  return render(
    <MemoryRouter initialEntries={["/students"]}>
      <AuthContext.Provider value={baseAuth(profileWith(perms))}>
        <StudentsPage />
      </AuthContext.Provider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

describe("StudentsPage", () => {
  it("names link to the detail page only when the actor holds view_details", async () => {
    mockGets([activeStudent]);
    renderStudents([["students.view", "school"], ["students.view_details", "school"]]);

    const link = await screen.findByRole("link", { name: "Adaeze Okafor" });
    expect(link.getAttribute("href")).toBe("/students/00000000-0000-7000-8000-0000000000a1");
  });

  it("renders plain names without view_details and never offers Unarchive to a non-editor", async () => {
    mockGets([archivedStudent]);
    renderStudents([["students.view", "school"]]);

    expect(await screen.findByRole("cell", { name: "Adaeze Okafor" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Adaeze Okafor" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Unarchive" })).toBeNull();
  });

  it("offers Unarchive on an archived row and POSTs the student version", async () => {
    mockGets([archivedStudent]);
    renderStudents([
      ["students.view", "school"],
      ["students.edit", "school"],
      ["students.view_details", "school"],
    ]);

    mockedPost.mockResolvedValueOnce({
      data: { id: S1, status: "active" } as never,
      error: undefined,
      response: new Response(),
    } as never);

    const unarchive = await screen.findByRole("button", { name: "Unarchive" });
    await userEvent.click(unarchive);

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith(
        "/api/v1/students/{student_id}/unarchive",
        expect.objectContaining({
          params: expect.objectContaining({
            path: { student_id: S1 },
          }),
          body: { version: 2 },
        }),
      );
    });
  });
});
