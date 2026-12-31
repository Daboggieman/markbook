import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import type { Profile } from "../api/auth";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { RolesPage } from "../pages/RolesPage";

type RoleWithPermissions = components["schemas"]["RoleWithPermissions"];
type Permission = components["schemas"]["PermissionResponse"];

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn(), DELETE: vi.fn() },
  tokens: { access: null, refresh: null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
}));

const mockedGet = vi.mocked(api.GET);
const mockedPost = vi.mocked(api.POST);
const mockedPatch = vi.mocked(api.PATCH);
const mockedDelete = vi.mocked(api.DELETE);

const ADMIN: RoleWithPermissions = {
  id: "R-admin",
  school_id: "S1",
  name: "Administrator",
  is_super_admin: false,
  is_preset: true,
  description: "Full control of the school",
  created_at: "2026-01-01T00:00:00Z",
  permissions: [
    { code: "users.view", scope_type: "school" },
    { code: "roles.manage", scope_type: "school" },
  ],
};
const CUSTOM: RoleWithPermissions = {
  id: "R-custom",
  school_id: "S1",
  name: "LabTech",
  is_super_admin: false,
  is_preset: false,
  description: null,
  created_at: "2026-01-02T00:00:00Z",
  permissions: [{ code: "students.view", scope_type: "school" }],
};
const SUPER: RoleWithPermissions = {
  id: "R-super",
  school_id: "S1",
  name: "Super Admin",
  is_super_admin: true,
  is_preset: true,
  description: null,
  created_at: "2026-01-01T00:00:00Z",
  permissions: [],
};
const CATALOGUE: Permission[] = [
  { code: "users.view", description: "List and view users" },
  { code: "students.view", description: "List and view students" },
];

function mockGets(roles: RoleWithPermissions[], catalogue: boolean) {
  mockedGet.mockImplementation((path: never) => {
    const p = path as string;
    if (p === "/api/v1/roles")
      return Promise.resolve({
        data: roles,
        error: undefined,
        response: new Response(),
      } as never);
    if (catalogue && p === "/api/v1/permissions")
      return Promise.resolve({
        data: CATALOGUE,
        error: undefined,
        response: new Response(),
      } as never);
    return Promise.reject(new Error(`unexpected GET ${p}`));
  });
}

function profileWith(perms: [string, string][]): Profile {
  return {
    user_id: "00000000-0000-7000-8000-0000000000aa",
    school_id: "S1",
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

function renderRoles(perms: [string, string][]) {
  return render(
    <MemoryRouter initialEntries={["/roles"]}>
      <AuthContext.Provider value={baseAuth(profileWith(perms))}>
        <RolesPage />
      </AuthContext.Provider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

describe("RolesPage", () => {
  it("renders preset and super-admin badges and permission chips", async () => {
    mockGets([ADMIN, CUSTOM, SUPER], false);
    renderRoles([["roles.view", "school"]]);

    expect(await screen.findByText("Administrator")).toBeTruthy();
    // both preset roles carry the Preset badge; only Super Admin carries Super admin
    expect(screen.getAllByText("Preset")).toHaveLength(2);
    expect(screen.getByText("Super admin")).toBeTruthy();
    // permission chips
    expect(screen.getByText("users.view")).toBeTruthy();
    expect(screen.getByText("students.view")).toBeTruthy();
    // no manager/delete affordances for a plain viewer
    expect(screen.queryByRole("button", { name: "+ Permission" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });

  it("shows the permission catalogue only with permissions.view", async () => {
    mockGets([ADMIN], true);
    renderRoles([
      ["roles.view", "school"],
      ["permissions.view", "school"],
    ]);

    expect(await screen.findByText("Permission catalogue")).toBeTruthy();
    expect(screen.getByText("List and view users")).toBeTruthy();
  });

  it("creates a custom role at a chosen scope", async () => {
    mockGets([ADMIN, CUSTOM], true);
    renderRoles([
      ["roles.view", "school"],
      ["permissions.view", "school"],
      ["roles.manage", "school"],
    ]);

    mockedPost.mockResolvedValueOnce({
      data: { id: "R-new" } as never,
      error: undefined,
      response: new Response(),
    } as never);

    await userEvent.type(await screen.findByLabelText("Name"), "LabTech 2");
    await userEvent.type(screen.getByLabelText("Description"), "Labs manager");
    await userEvent.click(screen.getByText("Pick permissions"));
    await userEvent.click(await screen.findByLabelText("users.view"));
    // default scope is school-wide, but a batch can be narrowed to own records
    await userEvent.selectOptions(screen.getByLabelText("Scope"), "own — Own records");
    await userEvent.click(screen.getByRole("button", { name: "Add role" }));

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith(
        "/api/v1/roles",
        expect.objectContaining({
          params: expect.objectContaining({
            header: { "Idempotency-Key": "test-key" },
          }),
          body: {
            name: "LabTech 2",
            description: "Labs manager",
            permission_ids: [["users.view", "own"]],
          },
        }),
      );
    });
  });

  it("adds a single permission to a role at the chosen scope", async () => {
    mockGets([ADMIN, CUSTOM], true);
    renderRoles([
      ["roles.view", "school"],
      ["permissions.view", "school"],
      ["roles.manage", "school"],
    ]);

    mockedPost.mockResolvedValueOnce({
      data: { id: "R-custom" } as never,
      error: undefined,
      response: new Response(),
    } as never);

    const customCard = (await screen.findByText("LabTech")).closest(".role-card");
    expect(customCard).toBeTruthy();
    const card = customCard as HTMLElement;
    await userEvent.click(within(card).getByRole("button", { name: "+ Permission" }));
    // LabTech already holds students.view, so only users.view is on offer
    await userEvent.selectOptions(within(card).getByLabelText("Permission"), "users.view");
    await userEvent.selectOptions(within(card).getByLabelText("Scope"), "assigned — Assigned records");
    await userEvent.click(within(card).getByRole("button", { name: "Add" }));

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith(
        "/api/v1/roles/{role_id}/permissions",
        expect.objectContaining({
          params: expect.objectContaining({
            header: { "Idempotency-Key": "test-key" },
            path: { role_id: "R-custom" },
          }),
          body: { permission_codes: ["users.view"], scope_type: "assigned" },
        }),
      );
    });
  });

  it("renames a role via PATCH", async () => {
    mockGets([ADMIN, CUSTOM], true);
    renderRoles([
      ["roles.view", "school"],
      ["roles.manage", "school"],
    ]);

    mockedPatch.mockResolvedValueOnce({
      data: { id: "R-custom" } as never,
      error: undefined,
      response: new Response(),
    } as never);

    // scope to the LabTech card — every editable role has its own Rename
    const customCard = (await screen.findByText("LabTech")).closest(".role-card");
    expect(customCard).toBeTruthy();
    await userEvent.click(within(customCard as HTMLElement).getByRole("button", { name: "Rename" }));
    const input = within(customCard as HTMLElement).getByDisplayValue("LabTech");
    await userEvent.clear(input);
    await userEvent.type(input, "LabTech Sr.");
    await userEvent.click(within(customCard as HTMLElement).getByRole("button", { name: "Save name" }));

    await waitFor(() => {
      expect(mockedPatch).toHaveBeenCalledWith(
        "/api/v1/roles/{role_id}",
        expect.objectContaining({
          params: { path: { role_id: "R-custom" } },
          body: { name: "LabTech Sr." },
        }),
      );
    });
  });

  it("detaches a permission and deletes a custom role, never offering delete on presets", async () => {
    mockGets([ADMIN, CUSTOM, SUPER], true);
    renderRoles([
      ["roles.view", "school"],
      ["roles.manage", "school"],
      ["roles.delete", "school"],
    ]);
    vi.spyOn(window, "confirm").mockReturnValue(true);

    mockedDelete.mockResolvedValue({
      data: undefined,
      error: undefined,
      response: new Response(),
    } as never);

    // detach students.view from the custom role
    await userEvent.click(
      await screen.findByRole("button", { name: "Remove students.view from LabTech" }),
    );
    await waitFor(() => {
      expect(mockedDelete).toHaveBeenCalledWith(
        "/api/v1/roles/{role_id}/permissions/{permission_code}",
        expect.objectContaining({
          params: { path: { role_id: "R-custom", permission_code: "students.view" } },
        }),
      );
    });

    // delete is offered only on the custom role
    expect(screen.getAllByRole("button", { name: "Delete" })).toHaveLength(1);
    expect(screen.getByText("LabTech")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => {
      expect(mockedDelete).toHaveBeenCalledWith(
        "/api/v1/roles/{role_id}",
        expect.objectContaining({ params: { path: { role_id: "R-custom" } } }),
      );
    });
  });
});
