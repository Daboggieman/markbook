import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import type { Profile } from "../api/auth";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { AcademicPage } from "../pages/AcademicPage";

type Level = components["schemas"]["EducationalLevelResponse"];

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn(), DELETE: vi.fn() },
  tokens: { access: null, refresh: null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
}));

const mockedGet = vi.mocked(api.GET);
const mockedDelete = vi.mocked(api.DELETE);

const L1 = "00000000-0000-7000-8000-00000000d001";

const level: Level = {
  id: L1,
  school_id: "00000000-0000-7000-8000-00000000d000",
  name: "JSS",
  ordinal: 2,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  version: 1,
};

function mockGets() {
  mockedGet.mockImplementation((path: never) => {
    const p = path as string;
    if (p === "/api/v1/academic-sessions")
      return Promise.resolve({ data: [], error: undefined, response: new Response() } as never);
    if (p === "/api/v1/subjects")
      return Promise.resolve({ data: [], error: undefined, response: new Response() } as never);
    if (p === "/api/v1/educational-levels")
      return Promise.resolve({
        data: [level],
        error: undefined,
        response: new Response(),
      } as never);
    return Promise.reject(new Error(`unexpected GET ${p}`));
  });
}

function profileWith(perms: [string, string][]): Profile {
  return {
    user_id: "00000000-0000-7000-8000-00000000d000",
    school_id: "00000000-0000-7000-8000-00000000d000",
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

function renderAcademic(perms: [string, string][]) {
  return render(
    <MemoryRouter initialEntries={["/academic"]}>
      <AuthContext.Provider value={baseAuth(profileWith(perms))}>
        <AcademicPage />
      </AuthContext.Provider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.spyOn(window, "alert").mockImplementation(() => {});
});

describe("AcademicPage — level delete (204)", () => {
  it("deletes a level through the no-body DELETE and never surfaces an error", async () => {
    mockGets();
    renderAcademic([["academic.view", "school"], ["academic.manage", "school"]]);

    const levelTable = (await screen.findByText("Levels and classes")).closest("section");
    expect(levelTable).toBeTruthy();
    const card = levelTable as HTMLElement;

    // A 204 response carries no body — the fix: call the API without unwrap(),
    // which would throw EMPTY and alert "No response body" after a success.
    mockedDelete.mockResolvedValue({
      data: undefined,
      error: undefined,
      response: new Response(null, { status: 204 }),
    } as never);

    const deleteButtons = await screen.findAllByRole("button", { name: "Delete" });
    await userEvent.click(
      within(card).getByRole("button", { name: "Delete" }),
    );

    const getsBeforeReload = mockedGet.mock.calls.filter(([p]) => p === "/api/v1/educational-levels").length;
    await waitFor(() => {
      expect(mockedDelete).toHaveBeenCalledWith(
        "/api/v1/educational-levels/{level_id}",
        expect.objectContaining({ params: { path: { level_id: L1 } } }),
      );
    });
    await waitFor(() => {
      const getsAfterReload = mockedGet.mock.calls.filter(
        ([p]) => p === "/api/v1/educational-levels",
      ).length;
      expect(getsAfterReload).toBeGreaterThan(getsBeforeReload);
    });

    // The bug's symptom: unwrap() on a 204 throws EMPTY → window.alert shows
    // "No response body" and the list never refreshes. The fix means no alert.
    expect(window.alert).not.toHaveBeenCalled();
    expect(deleteButtons.length).toBeGreaterThanOrEqual(1);
  });

  it("hides the delete button from a user without academic.manage", async () => {
    mockGets();
    renderAcademic([["academic.view", "school"]]);

    await screen.findByText("JSS");
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });
});
