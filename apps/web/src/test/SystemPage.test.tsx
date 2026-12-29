import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import type { Profile } from "../api/auth";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { SystemPage } from "../pages/SystemPage";

type SystemAlertItem = components["schemas"]["SystemAlertItem"];
type SchoolRegistryItem = components["schemas"]["SchoolRegistryItem"];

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

const SCHOOL = "00000000-0000-7000-8000-0000000000ba";

const chainBreakAlert = {
  id: "00000000-0000-7000-8000-0000000000c1",
  school_id: SCHOOL,
  at: "2026-12-29T02:00:00Z",
  severity: "critical",
  code: "audit.chain_break",
  seen: false,
  details: { error_count: 1, errors: ["tamper detected"], job: "audit.verify_chains" },
} as SystemAlertItem;

const noticeAlert = {
  id: "00000000-0000-7000-8000-0000000000c2",
  school_id: null,
  at: "2026-12-29T03:00:00Z",
  severity: "info",
  code: "update.available",
  seen: false,
  details: { min_version: "1.2.0" },
} as unknown as SystemAlertItem;

const schools: SchoolRegistryItem[] = [
  {
    id: SCHOOL,
    name: "Brightfield College",
    created_at: "2026-12-28T10:00:00Z",
  },
];

function makeProfile(superAdmin: boolean): Profile {
  return {
    user_id: "00000000-0000-7000-8000-0000000000aa",
    school_id: "00000000-0000-7000-8000-0000000000aa",
    email: "ops@markbook.example",
    username: "operator",
    is_super_admin: superAdmin,
    roles: [],
    effective_permissions: [],
  } as Profile;
}

function renderSystem(superAdmin: boolean) {
  const auth: AuthState = {
    profile: makeProfile(superAdmin),
    booting: false,
    login: async () => {},
    logout: async () => {},
  };
  render(
    <AuthContext.Provider value={auth}>
      <SystemPage />
    </AuthContext.Provider>,
  );
}

/** Alerts page envelope + the registry and its footing, as the API returns them. */
function mockGets() {
  mockedGet.mockImplementation((path: never, init?: never) => {
    const p = path as string;
    if (p === "/api/v1/system/alerts")
      return Promise.resolve({
        data: {
          items: [noticeAlert, chainBreakAlert],
          total: 2,
          page_size: 50,
          next_cursor: null,
          prev_cursor: null,
        },
        error: undefined,
        response: new Response(),
      } as never);
    if (p === "/api/v1/system/schools")
      return Promise.resolve({
        data: schools,
        error: undefined,
        response: new Response(),
      } as never);
    if (p === "/api/v1/system/schools/{school_id}/footing")
      return Promise.resolve({
        data: { device_count: 3, active_user_count: 12 },
        error: undefined,
        response: new Response(),
      } as never);
    return Promise.reject(new Error(`unexpected GET ${p}`));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

describe("SystemPage", () => {
  it("shows the operator gate for a non-super-admin and fires no system calls", () => {
    renderSystem(false);

    expect(
      screen.getByText("The universal governing console is for markbook's system administrator."),
    ).toBeTruthy();
    expect(mockedGet).not.toHaveBeenCalled();
  });

  it("renders the alert box with the audit chain-break row and the registry with footing", async () => {
    mockGets();
    renderSystem(true);

    // the nightly audit-chain break is visible with its details
    expect(await screen.findByText("audit.chain_break")).toBeTruthy();
    expect(screen.getByText(/"error_count"/)).toBeTruthy();
    expect(screen.getByText(/"tamper detected"/)).toBeTruthy();

    // the registry lists the school with its footing
    expect(await screen.findByText("Brightfield College")).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByText(/· 3 devices · 12 active users/)).toBeTruthy(),
    );
  });

  it("posts a system-wide notice and refreshes the feed", async () => {
    mockGets();
    mockedPost.mockResolvedValue({
      data: {
        id: "00000000-0000-7000-8000-0000000000c3",
        school_id: null,
        at: "2026-12-29T04:00:00Z",
        severity: "info",
        code: "upgrade.pending",
        seen: false,
        details: {},
      } as SystemAlertItem,
      error: undefined,
      response: new Response(),
    } as never);
    const user = userEvent.setup();
    renderSystem(true);

    await waitFor(() => expect(screen.getByRole("button", { name: "Post notice" })).toBeTruthy());
    await user.clear(screen.getByPlaceholderText(/min_version/));
    await user.clear(screen.getByLabelText("Details (JSON)"));
    // placeholder targets the code input
    const codeInput = screen.getByRole("textbox", { name: "Code" });
    await user.clear(codeInput);
    await user.type(codeInput, "upgrade.pending");
    await user.click(screen.getByRole("button", { name: "Post notice" }));

    await waitFor(() =>
      expect(screen.getByText("Notice posted — the alert box now shows it at the top.")).toBeTruthy(),
    );
    expect(mockedPost).toHaveBeenCalledWith(
      "/api/v1/system/alerts",
      expect.objectContaining({
        body: expect.objectContaining({
          code: "upgrade.pending",
          severity: "info",
          details: {},
        }),
      }),
    );
  });

  it("registers a school into the registry", async () => {
    mockGets();
    mockedPost.mockResolvedValue({
      data: {
        id: "00000000-0000-7000-8000-0000000000bd",
        name: "Willowbrook Prep",
        created_at: "2026-12-29T05:00:00Z",
      } as SchoolRegistryItem,
      error: undefined,
      response: new Response(),
    } as never);
    const user = userEvent.setup();
    renderSystem(true);

    await waitFor(() => expect(screen.getByRole("button", { name: "Register school" })).toBeTruthy());
    await user.type(screen.getByPlaceholderText("Brightfield College"), "Willowbrook Prep");
    await user.click(screen.getByRole("button", { name: "Register school" }));

    await waitFor(() =>
      expect(screen.getByText("School registered into the universal system.")).toBeTruthy(),
    );
    expect(mockedPost).toHaveBeenCalledWith(
      "/api/v1/system/schools",
      expect.objectContaining({
        params: expect.objectContaining({
          header: expect.objectContaining({ "Idempotency-Key": "test-key" }),
        }),
        body: { name: "Willowbrook Prep" },
      }),
    );
  });
});
