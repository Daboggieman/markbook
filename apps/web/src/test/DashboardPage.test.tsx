import { render, screen } from "@testing-library/react";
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

type Summary = components["schemas"]["DashboardSummary"];

const fullSummary: Summary = {
  current_session: {
    id: "00000000-0000-7000-8000-0000000000s1",
    school_id: "00000000-0000-7000-8000-0000000000aa",
    name: "2026/2027",
    start_date: "2026-09-07",
    end_date: null,
    is_current: true,
    created_at: "2026-09-01T00:00:00Z",
    updated_at: "2026-09-01T00:00:00Z",
    version: 1,
  },
  students_total: 47,
  guardians_total: 18,
  classes_total: 6,
  subjects_total: 12,
  assessments_total: 3,
  pending_reviews: { submitted: 2, under_review: 1 },
  things_to_review: [
    {
      key: "review",
      label: "Assessments ready to start review",
      href: "/assessments",
      workflow_state: "submitted",
      count: 2,
    },
    {
      key: "devices",
      label: "Devices awaiting approval",
      href: "/devices",
      workflow_state: null,
      count: 1,
    },
  ],
  recent_activity: [
    {
      at: "2026-12-27T09:30:00Z",
      action: "workflow.publish",
      label: "Published results",
      actor_name: "Ada Admin",
      entity_type: "assessment",
    },
  ],
};

/** Only teach GET("dashboard/summary") — the page must make exactly one call. */
function mockSummary(body: Summary) {
  mockedGet.mockImplementation((path: never) => {
    const p = path as string;
    if (p === "/api/v1/dashboard/summary") {
      return Promise.resolve({
        data: body,
        error: undefined,
        response: new Response(),
      } as never);
    }
    return Promise.reject(new Error(`unexpected GET ${p}`));
  });
}

const sparseSummary: Summary = {
  current_session: null,
  students_total: null,
  guardians_total: null,
  classes_total: null,
  subjects_total: null,
  assessments_total: null,
  pending_reviews: null,
  things_to_review: [],
  recent_activity: null,
};

function renderPage() {
  const auth: AuthState = {
    profile: {
      user_id: "00000000-0000-7000-8000-0000000000aa",
      school_id: "00000000-0000-7000-8000-0000000000aa",
      email: "admin@seed.school",
      username: "admin",
      is_super_admin: false,
      roles: [],
      effective_permissions: [],
    } as Profile,
    booting: false,
    login: async () => {},
    logout: async () => {},
  };
  return render(
    <AuthContext.Provider value={auth}>
      <DashboardPage />
    </AuthContext.Provider>,
  );
}

describe("DashboardPage (owner brief F1/F2 enriched)", () => {
  it("renders totals, pending reviews, things to review and activity from one summary call", async () => {
    mockSummary(fullSummary);
    renderPage();

    // stat tiles
    await screen.findByText("47"); // students
    expect(screen.getByText("2026/2027")).toBeTruthy(); // current session
    expect(screen.getByText("18")).toBeTruthy(); // guardians

    // pending reviews panel
    expect(screen.getByText("Pending reviews")).toBeTruthy();
    expect(screen.getByText("Awaiting review start")).toBeTruthy();

    // things to review links (counts + workflow-state href)
    expect(screen.getByText("Assessments ready to start review")).toBeTruthy();
    const reviewLink = screen.getByRole("link", {
      name: /Assessments ready to start review/,
    });
    expect(reviewLink.getAttribute("href")).toBe("/assessments?state=submitted");
    expect(screen.getByRole("link", { name: /Devices awaiting approval/ }).getAttribute("href")).toBe(
      "/devices",
    );

    // latest activity with a human label + actor
    expect(screen.getByText("Published results")).toBeTruthy();
    expect(screen.getByText("Ada Admin")).toBeTruthy();
    expect(screen.getByText(/27\/12\/2026 \d\d:\d\d/)).toBeTruthy();
  });

  it("renders only the panels the summary provides and no dev placeholder", async () => {
    mockSummary(sparseSummary);
    renderPage();

    await screen.findByText("Dashboard");
    expect(screen.queryByText("Recent assessments")).toBeNull();
    expect(screen.queryByText("Pending reviews")).toBeNull();
    expect(screen.queryByText("Things to review")).toBeNull();
    expect(screen.queryByText("Latest activity")).toBeNull();
    // The dev placeholder must be gone (owner brief F1).
    expect(screen.queryByText(/effective permissions/)).toBeNull();
    expect(screen.queryByText(/Signed in as/)).toBeNull();
  });

  it("shows an all-caught-up line when the actor's queues are all empty", async () => {
    mockSummary({
      ...fullSummary,
      things_to_review: [
        { key: "review", label: "Assessments ready to start review", href: "/assessments", workflow_state: "submitted", count: 0 },
      ],
      recent_activity: null,
    });
    renderPage();

    await screen.findByText("Things to review");
    expect(screen.getByText(/nothing is waiting on you/i)).toBeTruthy();
  });
});
