import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { components } from "@markbook/api-client";
import { api } from "../api/client";
import { AuthContext } from "../auth/AuthContext";
import { AcademicPage } from "../pages/AcademicPage";

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn(), DELETE: vi.fn() },
  tokens: { access: null, refresh: null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
}));
const mockedGet = vi.mocked(api.GET);
const mockedDelete = vi.mocked(api.DELETE);

const L1 = "00000000-0000-7000-8000-00000000d001";
const level = { id: L1, school_id: "x", name: "JSS", ordinal: 2, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", version: 1 } as components["schemas"]["EducationalLevelResponse"];

function mockGets() {
  mockedGet.mockImplementation((path: never) => {
    const p = path as string;
    if (p === "/api/v1/academic-sessions") return Promise.resolve({ data: [], error: undefined } as never);
    if (p === "/api/v1/subjects") return Promise.resolve({ data: [], error: undefined } as never);
    if (p === "/api/v1/educational-levels") return Promise.resolve({ data: [level], error: undefined } as never);
    return Promise.reject(new Error(`unexpected GET ${p}`));
  });
}

const baseAuth = (profile: unknown) => ({ profile, booting: false, login: async () => {}, logout: async () => {} });

beforeEach(() => { vi.clearAllMocks(); });

describe("debug", () => {
  it("logs GET sequence", async () => {
    mockGets();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const profile = { user_id: "x", school_id: "x", email: "e", username: "u", is_super_admin: false, roles: [], effective_permissions: [{ code: "academic.view", scope_type: "school" }, { code: "academic.manage", scope_type: "school" }] };
    render(
      <MemoryRouter initialEntries={["/academic"]}>
        <AuthContext.Provider value={baseAuth(profile)}>
          <AcademicPage />
        </AuthContext.Provider>
      </MemoryRouter>,
    );
    await new Promise(r => setTimeout(r, 300));
    console.log("AFTER MOUNT GETs:", JSON.stringify(mockedGet.mock.calls.map(c => c[0])));
    mockedDelete.mockResolvedValue({ data: undefined, error: undefined } as never);
    const btns = await screen.findAllByRole("button", { name: "Delete" });
    console.log("DELETE BUTTONS:", btns.length);
    await btns[0].click();
    await new Promise(r => setTimeout(r, 500));
    console.log("AFTER CLICK GETs:", JSON.stringify(mockedGet.mock.calls.map(c => c[0])));
    console.log("DELETE calls:", JSON.stringify(mockedDelete.mock.calls.map(c => c[0])));
    expect(true).toBe(true);
  });
});
