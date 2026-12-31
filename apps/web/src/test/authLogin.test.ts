/**
 * The real auth `login()` seam (round-1 D1 + follow-up): every password login
 * presents the device identity AND the server-issued device token, and
 * persists the token the API mints. Pins the body shape and token wiring.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as client from "../api/client";
import { login } from "../api/auth";

vi.mock("../api/client", () => ({
  api: { POST: vi.fn() },
  tokens: { access: null as string | null, refresh: null as string | null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
  deviceId: () => "test-device-id",
  deviceIdentity: vi.fn(),
  deviceToken: vi.fn(),
  saveDeviceToken: vi.fn(),
}));

const mockedPost = vi.mocked(client.api.POST);
const mockedDeviceIdentity = vi.mocked(client.deviceIdentity);
const mockedDeviceToken = vi.mocked(client.deviceToken);
const mockedSaveDeviceToken = vi.mocked(client.saveDeviceToken);

beforeEach(() => {
  vi.clearAllMocks();
  client.tokens.access = null;
  client.tokens.refresh = null;
  mockedDeviceIdentity.mockResolvedValue("test-device-id");
  mockedDeviceToken.mockReturnValue(null);
});

afterEach(() => {
  client.tokens.access = null;
  client.tokens.refresh = null;
});

describe("auth login", () => {
  it("sends the device identity and persists the returned tokens", async () => {
    mockedPost.mockResolvedValueOnce({
      data: {
        access_token: "acc-1",
        refresh_token: "ref-1",
        token_type: "bearer",
        expires_in: 900,
        user_id: "00000000-0000-7000-8000-0000000000aa",
        school_id: "00000000-0000-7000-8000-0000000000aa",
        requires_mfa: false,
      },
      error: undefined,
      response: new Response(),
    } as never);

    const result = await login("owner@school.edu", "hunter2");

    expect(result.ok).toBe(true);
    expect(mockedPost).toHaveBeenCalledWith("/api/v1/auth/login", {
      body: { email: "owner@school.edu", password: "hunter2", device_id: "test-device-id" },
    });
    expect(client.tokens.access).toBe("acc-1");
    expect(client.tokens.refresh).toBe("ref-1");
    // no stored token yet → nothing to send, nothing to save
    expect(mockedSaveDeviceToken).not.toHaveBeenCalled();
  });

  it("persists the device token the API mints on first login", async () => {
    mockedPost.mockResolvedValueOnce({
      data: {
        access_token: "acc-1",
        refresh_token: "ref-1",
        device_token: "minted-token-1",
        requires_mfa: false,
      },
      error: undefined,
      response: new Response(),
    } as never);

    await login("owner@school.edu", "hunter2");

    expect(mockedSaveDeviceToken).toHaveBeenCalledWith("minted-token-1");
  });

  it("presents a previously-minted device token on subsequent logins", async () => {
    mockedDeviceToken.mockReturnValue("minted-token-1");
    mockedPost.mockResolvedValueOnce({
      data: { access_token: "acc-2", refresh_token: "ref-2", requires_mfa: false },
      error: undefined,
      response: new Response(),
    } as never);

    await login("owner@school.edu", "hunter2");

    expect(mockedPost).toHaveBeenCalledWith("/api/v1/auth/login", {
      body: {
        email: "owner@school.edu",
        password: "hunter2",
        device_id: "test-device-id",
        device_token: "minted-token-1",
      },
    });
  });

  it("uses the machine-bound identity on the desktop", async () => {
    mockedDeviceIdentity.mockResolvedValue("machine-id-abc123");
    mockedPost.mockResolvedValueOnce({
      data: { access_token: "acc-3", refresh_token: "ref-3", requires_mfa: false },
      error: undefined,
      response: new Response(),
    } as never);

    await login("owner@school.edu", "hunter2");

    expect(mockedPost).toHaveBeenCalledWith("/api/v1/auth/login", {
      body: { email: "owner@school.edu", password: "hunter2", device_id: "machine-id-abc123" },
    });
  });

  it("surfaces the API detail when a device is rejected at login", async () => {
    mockedPost.mockResolvedValueOnce({
      data: undefined,
      error: {
        type: "https://markbook.example/problems/device_not_registered",
        title: "Device Not Registered",
        status: 403,
        code: "DEVICE_NOT_REGISTERED",
        detail: "This device is not registered for this school.",
      },
      response: new Response(),
    } as never);

    const result = await login("owner@school.edu", "hunter2");

    expect(result.ok).toBe(false);
    expect(result.detail).toContain("not registered");
  });
});
