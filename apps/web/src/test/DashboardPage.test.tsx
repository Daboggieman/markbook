import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import type { Profile } from "../api/auth";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { DashboardPage } from "../pages/DashboardPage";

vi.mock("../api/client", () => ({
  api: { GET: vi.fn() },
  tokens: { access: null, refresh: null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
}));

const mockedGet = vi.mocked(api.GET);

const S1 = "00000000-0000-7000-8000-0000000000s1";
const T1 = "00000000-0000-7000-8000-0000000000t1";
const C1 = "00000000-0000-7000-8000-0000000000c1";
const SUBJ = "00000000-0000-7000-8000-0000000000sb";
const A1 = "00000000-0000-7000-8000-0000000000a1";

/** Set true to simulate a forbidden students fetch (no students.view). */
let rejectStudents = false;

function mockGets() {
  mockedGet.mockImplementation((path: never, opts?: never) => {
    const p = path as string;
    if (rejectStudents && p === "/api/v1/students") {
      return Promise.reject(new Error("403"));
    }
    const q = (opts as { params?: { query?: Record<string, string> } } | undefined)
      ?.params?.query;
    switch (p) {
      case "/api/v1/academic-sessions":
        return Promise.resolve({
          data: [
            { id: S1, name: "2026/2027", start_date: "2026-09-07", end_date: null, is_current: true },
          ],
          error: undefined,
          response: new Response(),
        } as never);
      case "/api/v1/terms":
        return Promise.resolve({
          data: q?.session_id === S1 ? [{ id: T1, name: "First Term", ordinal: 1 }] : [],
          error: undefined,
          response: new Response(),
        } as never);
      case "/api/v1/students":
        return Promise.resolve({
          data: { items: [], total: 47, page_size: 1, next_cursor: null, prev_cursor: null },
          error: undefined,
          response: new Response(),
        } as never);
      case "/api/v1/classes":
        return Promise.resolve({
          data: [{ id: C1, name: "JSS 1A", ordinal: 1 }],
          error: undefined,
          response: new Response(),
        } as never);
      case "/api/v1/subjects":
        return Promise.resolve({
          data: [{ id: SUBJ, name: "Mathematics", code: "MTH" }],
          error: undefined,
          response: new Response(),
        } as never);
      case "/api/v1/assessments":
        return Promise.resolve({
          data: {
            items: [
              {
                id: A1,
                term_id: T1,
                class_id: C1,
                section_id: null,
                subject_id: SUBJ,
                template_version_id: null,
                workflow_state: "draft",
                version: 1,
              },
            ],
            total: 1,
            page_size: 5,
            next_cursor: null,
            prev_cursor: null,
          },
          error: undefined,
          response: new Response(),
        } as never);
      default:
        return Promise.reject(new Error(`unexpected GET ${p}`));
    }
  });
}

function renderPage(permissions: [string, string][]) {
  const auth: AuthState = {
    profile: {
      user_id: "00000000-0000-7000-8000-0000000000aa",
      school_id: "00000000-0000-7000-8000-0000000000aa",
      email: "admin@seed.school",
      username: "admin",
      is_super_admin: false,
      roles: [],
      effective_permissions: permissions.map(([code, scope_type]) => ({ code, scope_type }) as unknown as Profile["effective_permissions"][number]),
    } as Profile,
    booting: false,
    login: async () => {},
    logout: async () => {},
  };
  render(
    <AuthContext.Provider value={auth}>
      <DashboardPage />
    </AuthContext.Provider>,
  );
}

describe("DashboardPage (owner brief F1/F2)", () => {
  it("shows counts, current session and recent assessments — no dev placeholder", async () => {
    mockGets();
    renderPage([
      ["academic.view", "school"],
      ["academic.manage", "school"],
      ["students.view", "school"],
      ["assessments.view", "school"],
    ]);

    await screen.findByText("47"); // students tile
    expect(screen.getByText("2026/2027")).toBeTruthy(); // current session
    expect(screen.getByText("Mathematics")).toBeTruthy(); // recent assessment subject
    // The dev placeholder must be gone (owner brief F1).
    expect(screen.queryByText(/effective permissions/)).toBeNull();
    expect(screen.queryByText(/Signed in as/)).toBeNull();
  });

  it("hides a tile the actor has no permission for instead of failing", async () => {
    rejectStudents = true;
    mockGets();
    renderPage([["assessments.view", "school"]]);

    await screen.findByText("Recent assessments");
    await waitFor(() => expect(screen.queryByText("47")).toBeNull());
    expect(screen.queryByText("2026/2027")).toBeTruthy(); // other tiles still load
  });
});
