import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import type { Profile } from "../api/auth";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { DevicesPage } from "../pages/DevicesPage";

type DeviceItem = components["schemas"]["DeviceListItem"];

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn() },
  tokens: { access: null, refresh: null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
  deviceId: () => "test-device-id",
  deviceIdentity: vi.fn().mockResolvedValue("test-device-id"),
}));

const mockedGet = vi.mocked(api.GET);
const mockedPost = vi.mocked(api.POST);

const D1 = "00000000-0000-7000-8000-0000000000d1";
const D2 = "00000000-0000-7000-8000-0000000000d2";

const activeDevice = {
  id: D1,
  label: "Staff laptop",
  platform: "linux",
  registered_at: "2026-12-01T09:00:00Z",
  last_seen_at: "2026-12-02T08:00:00Z",
  revoked_at: null,
} as DeviceItem;

const revokedDevice = { ...activeDevice, id: D2, label: "Old tablet", revoked_at: "2026-12-02T07:00:00Z" } as DeviceItem;

function mockGets(devices: DeviceItem[]) {
  mockedGet.mockImplementation((path: never) => {
    const p = path as string;
    if (p === "/api/v1/sync/devices")
      return Promise.resolve({
        data: {
          items: devices,
          total: devices.length,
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

function renderDevices() {
  const auth: AuthState = {
    profile: {
      user_id: "00000000-0000-7000-8000-0000000000aa",
      school_id: "00000000-0000-7000-8000-0000000000aa",
      email: "t@x.local",
      username: "teacher",
      is_super_admin: false,
      roles: [],
      effective_permissions: [],
    } as Profile,
    booting: false,
    login: async () => {},
    logout: async () => {},
  };
  render(
    <AuthContext.Provider value={auth}>
      <DevicesPage />
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

describe("DevicesPage", () => {
  it("lists devices with status and hides revoke for revoked ones", async () => {
    mockGets([activeDevice, revokedDevice]);
    renderDevices();

    expect(await screen.findByText("Staff laptop")).toBeTruthy();
    expect(screen.getByText("Old tablet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Revoke Staff laptop" })).toBeTruthy();
    // revoked devices offer no revoke button
    expect(screen.queryByRole("button", { name: "Revoke Old tablet" })).toBeNull();
  });

  it("registers a device and shows the key exactly once, with a copy warning", async () => {
    mockGets([]);
    const user = userEvent.setup();
    mockedPost.mockResolvedValue({
      data: { device_id: D1, device_key: "a".repeat(64), registered_at: "2026-12-02T09:00:00Z" },
      error: undefined,
      response: new Response(),
    } as never);
    renderDevices();

    await user.type(await screen.findByPlaceholderText("Staff laptop"), "New laptop");
    await user.click(screen.getByRole("button", { name: "Register" }));
    await waitFor(() =>
      expect(mockedPost).toHaveBeenCalledWith("/api/v1/sync/devices/register", {
        params: { header: { "Idempotency-Key": "test-key" } },
        body: { label: "New laptop", platform: undefined },
      }),
    );
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("never shown again");
    expect(screen.getByText("a".repeat(64))).toBeTruthy();
  });

  it("revokes an active device", async () => {
    mockGets([activeDevice]);
    const user = userEvent.setup();
    mockedPost.mockResolvedValue({
      data: { revoked: true },
      error: undefined,
      response: new Response(),
    } as never);
    renderDevices();

    await user.click(await screen.findByRole("button", { name: "Revoke Staff laptop" }));
    await waitFor(() =>
      expect(mockedPost).toHaveBeenCalledWith("/api/v1/sync/devices/{device_id}/revoke", {
        params: { header: { "Idempotency-Key": "test-key" }, path: { device_id: D1 } },
      }),
    );
  });

  it("surfaces a failure banner when registration fails", async () => {
    mockGets([]);
    const user = userEvent.setup();
    mockedPost.mockResolvedValue({
      data: undefined,
      error: {
        type: "https://markbook.example/problems/validation_error",
        title: "Validation Error",
        status: 400,
        code: "VALIDATION_ERROR",
        detail: "Device limit reached",
      },
      response: new Response(),
    } as never);
    renderDevices();

    await user.click(await screen.findByRole("button", { name: "Register" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Device limit reached");
  });

  it("hides approve for a pending device without devices.manage", async () => {
    const pending = {
      ...activeDevice,
      id: D2,
      label: null,
      identity: "unknown-browser-uuid",
      pending_approval: true,
    } as DeviceItem;
    mockGets([pending]);
    renderDevices();

    expect(await screen.findByRole("cell", { name: /Browser/ })).toBeTruthy();
    expect(screen.getByRole("cell", { name: /pending/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    // this browser is not registered yet — the hint says so
    expect(screen.getByText(/on browser/)).toBeTruthy();
  });

  it("allows a devices.manage holder to approve a pending browser, then it can sign in", async () => {
    const pending = {
      ...activeDevice,
      id: D2,
      label: null,
      identity: "unknown-browser-uuid",
      pending_approval: true,
    } as DeviceItem;
    mockGets([pending]);
    const auth: AuthState = {
      profile: {
        user_id: "00000000-0000-7000-8000-0000000000aa",
        school_id: "00000000-0000-7000-8000-0000000000aa",
        email: "t@x.local",
        username: "admin",
        is_super_admin: false,
        roles: [],
        effective_permissions: [{ code: "devices.manage", scope_type: "school" }],
      } as Profile,
      booting: false,
      login: async () => {},
      logout: async () => {},
    };
    const user = userEvent.setup();
    mockedPost.mockResolvedValue({
      data: { approved: true },
      error: undefined,
      response: new Response(),
    } as never);
    render(
      <AuthContext.Provider value={auth}>
        <DevicesPage />
      </AuthContext.Provider>,
    );

    await user.click(await screen.findByRole("button", { name: /Approve/ }));
    await waitFor(() =>
      expect(mockedPost).toHaveBeenCalledWith("/api/v1/sync/devices/{device_id}/approve", {
        params: { header: { "Idempotency-Key": "test-key" }, path: { device_id: D2 } },
      }),
    );
  });

  it("re-registers this browser's own revoked login device back to the queue", async () => {
    // `deviceIdentity()` resolves to "test-device-id" in this suite, so a
    // revoked login device carrying that identity is this browser.
    const revokedLogin = {
      ...activeDevice,
      id: D2,
      label: "Old browser",
      identity: "test-device-id",
      revoked_at: "2026-12-02T07:00:00Z",
    } as DeviceItem;
    mockGets([revokedLogin]);
    const user = userEvent.setup();
    mockedPost.mockResolvedValue({
      data: { pending_approval: true },
      error: undefined,
      response: new Response(),
    } as never);
    renderDevices();

    await user.click(await screen.findByRole("button", { name: /Re-register/ }));
    await waitFor(() =>
      expect(mockedPost).toHaveBeenCalledWith(
        "/api/v1/sync/devices/{device_id}/re-register",
        { params: { header: { "Idempotency-Key": "test-key" }, path: { device_id: D2 } } },
      ),
    );
  });

  it("hides re-register for someone else's device without manage, and for sync devices", async () => {
    const otherRevokedLogin = {
      ...activeDevice,
      id: D2,
      label: "Other's browser",
      identity: "someone-else",
      revoked_at: "2026-12-02T07:00:00Z",
    } as DeviceItem;
    const revokedSync = {
      ...activeDevice,
      id: "00000000-0000-7000-8000-0000000000d3",
      label: "Old sync tablet",
      revoked_at: "2026-12-02T07:00:00Z",
    } as DeviceItem;
    mockGets([otherRevokedLogin, revokedSync]);
    renderDevices();

    expect(await screen.findByText("Other's browser")).toBeTruthy();
    expect(screen.getByText("Old sync tablet")).toBeTruthy();
    // no devices.manage, not this browser → no re-register affordance
    expect(screen.queryByRole("button", { name: /Re-register/ })).toBeNull();
  });
});
