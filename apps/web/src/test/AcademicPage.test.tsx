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

const levelGets = (): number =>
  mockedGet.mock.calls.filter((c) => c[0] === "/api/v1/educational-levels").length;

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
  it("deletes a level through the no-body DELETE, refreshes, and never alerts", async () => {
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

    const rowsBefore = screen.getAllByRole("row").length;
    const getsBeforeClick = levelGets();
    // G2: the delete now lives behind the "…" row menu (RowMenu) —
    // open it, then pick "Delete level" (window.confirm is mocked to accept).
    await userEvent.click(within(card).getByRole("button", { name: "Level actions" }));
    await userEvent.click(
      within(card).getByRole("button", { name: "Delete level" }),
    );

    await waitFor(() => {
      expect(mockedDelete).toHaveBeenCalledWith(
        "/api/v1/educational-levels/{level_id}",
        expect.objectContaining({ params: { path: { level_id: L1 } } }),
      );
    });
    // the list refetches after a successful delete…
    await waitFor(() => {
      expect(levelGets()).toBeGreaterThan(getsBeforeClick);
    });
    // …and the bug's symptom never appears: no error alert, row still rendered
    await waitFor(() => {
      expect(window.alert).not.toHaveBeenCalled();
      expect(screen.getAllByRole("row").length).toBe(rowsBefore);
    });
  });

  it("hides the delete menu from a user without academic.manage", async () => {
    mockGets();
    renderAcademic([["academic.view", "school"]]);

    // "JSS" appears both in the levels row and the classes level picker
    await waitFor(async () => {
      expect((await screen.findAllByText("JSS")).length).toBeGreaterThan(0);
    });
    // non-managers get no "…" menu at all (G2: permission-gated in the UI)
    expect(screen.queryByRole("button", { name: "Level actions" })).toBeNull();
  });
});
